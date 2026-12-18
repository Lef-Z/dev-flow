import json
import logging
import time
import http.client
import urllib.request
import urllib.error
import webbrowser
import threading
import yaml

from langchain_openai import ChatOpenAI
from pathlib import Path

from llm.base_llm import BaseLLM

BASE    = "https://cannbot.hicann.cn/gateway/compatible-mode/v1"
APP     = "https://cannbot.hicann.cn/cannbot"

logger = logging.getLogger(__name__)

# config.yaml 的读写和 token 刷新必须串行：并发刷新会互相覆盖配置文件，
# 且部分 OAuth 服务的 refreshToken 是一次性的，重复使用会导致登录失效
_config_lock = threading.Lock()

class CANNBOT(BaseLLM):

    # 配置文件路径基于本文件位置，保证不受启动时工作目录的影响
    CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"

    @staticmethod
    def _load_config() -> dict:
        if CANNBOT.CONFIG_PATH.exists():
            with open(CANNBOT.CONFIG_PATH, "r", encoding="utf-8") as f:
                config = yaml.safe_load(f)
        else:
            config = {}

        # 如果cannbot不存在，或者它的值不是字典（比如是 None），就初始化为空字典
        if not isinstance(config.get("cannbot"), dict):
            config["cannbot"] = {}

        return config

    @staticmethod
    def _save_config(config: dict) -> None:
        with open(CANNBOT.CONFIG_PATH, "w", encoding="utf-8") as f:
            # allow_unicode=True 可以确保中文字符正常写入而不被转义为 Unicode 编码
            yaml.safe_dump(config, f, allow_unicode=True, sort_keys=False, width=1000)

    def _ensure_credentials(self, config: dict) -> None:
        """检查凭据是否齐全，缺失时刷新并写回配置文件。调用方必须持有 _config_lock。"""
        access_token = config.get("cannbot").get("access_token")
        vk            = config.get("cannbot").get("vk")
        allow_models  = config.get("cannbot").get("allow_models")

        # 只要有一个不存在就全都刷新
        if not any(not x for x in (access_token, vk, allow_models)):
            return

        refresh_token = config.get("cannbot").get("refresh_token")
        if not refresh_token:
            access_token, refresh_token = self._oauth_login()        # 首次：走浏览器授权
        else:
            access_token, refresh_token = self._refresh_jwt(refresh_token)        # 以后：直接刷新

        vk, allow_models = self._get_vk(access_token)

        # 新值写回配置文件
        config["cannbot"]["access_token"]   = access_token
        config["cannbot"]["refresh_token"]  = refresh_token
        config["cannbot"]["vk"]             = vk
        config["cannbot"]["allow_models"]   = allow_models

        self._save_config(config)

    # ── 首次登录：OAuth + SSE ──────────────────────────────────────
    def _listen_sse(self, state, timeout=600):
        conn = http.client.HTTPSConnection("cannbot.hicann.cn", timeout=timeout)
        conn.request(
            "GET", f"/cannbot/api/oauth/sse/connect?state={state}",
            headers={"Accept": "text/event-stream", "Cache-Control": "no-cache"},
        )
        resp = conn.getresponse()
        if resp.status != 200:
            raise RuntimeError(f"SSE HTTP {resp.status}")

        event, data, deadline = "message", [], time.time() + timeout
        while time.time() < deadline:
            line = resp.fp.readline()
            if not line:
                break
            line = line.decode("utf-8").rstrip("\r\n")

            if line == "":                      # 空行 = 一个事件结束
                if event == "success":
                    conn.close()
                    return json.loads("\n".join(data))
                if event in ("error", "timeout"):
                    conn.close()
                    raise RuntimeError(f"OAuth {event}: {data}")
                event, data = "message", []
            elif line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif line.startswith("{"):
                # 有时候抽风会把data: 和里面的内容放到两行
                data.append(line.lstrip())

        conn.close()
        raise TimeoutError("等待授权超时")


    def _oauth_login(self, ide_type="codearts"):
        req = urllib.request.Request(f"{APP}/api/oauth/authorize?ideType={ide_type}")
        with urllib.request.urlopen(req, timeout=10) as r:
            j = json.loads(r.read().decode("utf-8"))

        authorize_url, state = j["authorizeUrl"], j["state"]
        print("请在浏览器中用 GitCode 完成授权：\n", authorize_url)
        webbrowser.open(authorize_url)          # 打不开就手动复制上面的 URL

        tok = self._listen_sse(state)                 # 阻塞等待，授权成功后自动返回
        logger.info("登录成功，accessToken 长度 = %s", len(tok["accessToken"]))
        return tok["accessToken"], tok["refreshToken"]


    # ── 后续刷新：只用 refreshToken，彻底脱离 VS Code ──────────────
    def _refresh_jwt(self, refresh_token):
        body = json.dumps({
            "refreshToken": refresh_token,
            "ideType": "codearts",
        }).encode("utf-8")

        req = urllib.request.Request(
            f"{APP}/api/oauth/refresh", data=body, method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                tok = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403):
                raise RuntimeError("refreshToken 失效，请重新运行 oauth_login()") from e
            raise

        logger.info("JWT 已刷新")
        return tok["accessToken"], tok.get("refreshToken") or refresh_token


    # ── 顺带拿 VK（调大模型需要）──────────────────────────────────
    def _get_vk(self, access_token):
        req = urllib.request.Request(
            f"{APP}/api/ai-keys/vk/my",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))["data"]
        return data["vk"], data.get("modelAllowList")


    def get_llm(self, temperature: float = 0.3, max_tokens: int = 4096) -> ChatOpenAI:
        # 1. 从配置取 JWT 与 VK。读配置、刷新 token、写回配置全程持锁，
        #    避免并发请求同时刷新、互相覆盖 config.yaml
        with _config_lock:
            # 拿到锁后重新读取配置：可能在等锁期间已被其他线程刷新完成
            config = self._load_config()
            self._ensure_credentials(config)

        access_token    = config.get("cannbot").get("access_token")
        vk              = config.get("cannbot").get("vk")
        allow_models    = config.get("cannbot").get("allow_models")

        # 确保确实都获取到了
        if not access_token:
            raise RuntimeError("缺少access_token")
        if not vk:
            raise RuntimeError("缺少vk")
        if not allow_models:
            raise RuntimeError("缺少allow_models")

        default_model = config.get("cannbot").get("model") or "glm-5.4"
        model = default_model if default_model in allow_models else allow_models[0]

        # 2. 调用大模型（OpenAI 兼容）
        return ChatOpenAI(
            model=model,
            base_url=BASE,
            api_key="EMPTY",  # 不需要api_key，这里只占位
            default_headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {access_token}",  # JWT
                "x-api-vkey": vk,
            },
            temperature=temperature,           # 生成温度
            max_completion_tokens=max_tokens,
        )
