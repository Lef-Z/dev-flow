// 一键启动开发环境：同时拉起后端（FastAPI/uvicorn）和前端（Vite），并自动打开浏览器。
// 使用 Node 实现，Windows / Linux / macOS 可以共用同一份脚本。
//
// 用法（在仓库根目录执行）：
//   node scripts/start-dev.mjs                 启动前端和后端，并打开浏览器
//   node scripts/start-dev.mjs --no-browser    只启动服务，不打开浏览器
//   node scripts/start-dev.mjs --frontend-port=3000   指定前端端口
//
// 停止方式：按 Ctrl+C，会同时结束前后端进程。

import { spawn, spawnSync } from 'node:child_process'
import { existsSync, openSync, writeSync } from 'node:fs'
import { mkdir, readdir, readFile, rm } from 'node:fs/promises'
import http from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

// ---------- 常量 ----------

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const BACKEND_DIR = path.join(ROOT, 'backend')
const FRONTEND_DIR = path.join(ROOT, 'frontend')
const LOG_DIR = path.join(ROOT, '.dev-logs')

const IS_WINDOWS = process.platform === 'win32'
// 与 frontend/vite.config.ts 中的 server.port / proxy target 保持一致
const DEFAULT_BACKEND_PORT = 8000
const DEFAULT_FRONTEND_PORT = 5173
const READY_TIMEOUT_MS = 30_000

const COLORS = {
  cyan: '\x1b[36m',
  green: '\x1b[32m',
  yellow: '\x1b[33m',
  reset: '\x1b[0m'
}

function paint(text, color) {
  // 输出被重定向到文件时不上色，避免日志里出现乱码
  if (!process.stdout.isTTY) {
    return text
  }
  return `${COLORS[color]}${text}${COLORS.reset}`
}

function info(message) {
  console.log(`${paint('[INFO]', 'cyan')} ${message}`)
}

function success(message) {
  console.log(`${paint('[ OK ]', 'green')} ${message}`)
}

function warn(message) {
  console.warn(`${paint('[WARN]', 'yellow')} ${message}`)
}

// 解析 --key=value 与 --key value 两种写法；单独出现的开关项取值为 true
function parseArgs(argv) {
  const options = {}
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index]
    if (!arg.startsWith('--')) {
      continue
    }
    const eqIndex = arg.indexOf('=')
    const key = (eqIndex === -1 ? arg.slice(2) : arg.slice(2, eqIndex))
      .replace(/-([a-z])/g, (_, char) => char.toUpperCase())
    let value
    if (eqIndex !== -1) {
      value = arg.slice(eqIndex + 1)
    } else if (argv[index + 1] !== undefined && !argv[index + 1].startsWith('--')) {
      value = argv[++index]
    } else {
      value = true
    }
    options[key] = value
  }
  return options
}

function toPort(value, fallback) {
  const port = Number(value ?? fallback)
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error(`端口号必须是 1~65535 的整数，收到：${value}`)
  }
  return port
}

// ---------- 子进程 ----------

const childProcesses = []

function stopChildren() {
  for (const child of childProcesses) {
    if (child.exitCode !== null || child.signalCode !== null) {
      continue
    }
    try {
      if (IS_WINDOWS) {
        // Windows 没有 SIGTERM 语义，用 taskkill /F /T 连同 uvicorn --reload 派生的子进程一起结束
        spawnSync('taskkill', ['/F', '/T', '/PID', String(child.pid)], { stdio: 'ignore' })
      } else {
        // 给整个进程组发送 SIGTERM，负 pid 表示进程组；spawn 时通过 detached 创建独立进程组
        process.kill(-child.pid, 'SIGTERM')
      }
    } catch {
      // 进程可能已经自行退出，忽略
    }
  }
}

function forwardOutput(child, logFilePath) {
  // stdout / stderr 既原样输出到当前终端，也写入日志文件，方便事后排查
  const logFd = openSync(logFilePath, 'w')
  for (const stream of [child.stdout, child.stderr]) {
    stream.on('data', (chunk) => {
      const text = chunk.toString()
      process.stdout.write(text)
      try {
        writeSync(logFd, text)
      } catch {
        // 日志写入失败不影响服务运行
      }
    })
  }
}

function spawnService(name, command, args, cwd, env) {
  // shell: false 保证 PID 对应实际进程；Linux/macOS 上 detached 让服务拥有独立进程组，
  // 这样 Ctrl+C 时不会把信号直接发给子进程（由本脚本统一清理），也便于整组结束
  const child = spawn(command, args, {
    cwd,
    env,
    shell: false,
    detached: !IS_WINDOWS,
    stdio: ['ignore', 'pipe', 'pipe']
  })

  forwardOutput(child, path.join( LOG_DIR, `${name}.log`))
  childProcesses.push(child)
  return child
}

async function removeStaleViteLock() {
  // Vite 启动时会在 node_modules/.vite/lock/<hash>.json 记录正在运行的 dev server。
  // 上次进程被强制结束后锁文件不会自动删除，再次启动会报
  // “Found another Vite dev process for this project”并退出。
  // 这里读取锁文件中的 pid，仅当该进程已不存在时才删除，避免误删仍在运行实例的锁。
  const lockDir = path.join(FRONTEND_DIR, 'node_modules', '.vite', 'lock')
  let lockFiles
  try {
    lockFiles = await readdir(lockDir)
  } catch {
    return
  }

  for (const file of lockFiles) {
    if (!file.endsWith('.json')) {
      continue
    }
    const lockPath = path.join(lockDir, file)
    try {
      const lock = JSON.parse(await readFile(lockPath, 'utf8'))
      if (typeof lock.pid !== 'number') {
        continue
      }
      if (isProcessAlive(lock.pid)) {
        continue
      }
      await rm(lockPath, { force: true })
      info(`已清理失效的 Vite 锁文件：${file}`)
    } catch {
      // 锁文件损坏或无权限时跳过，交给 Vite 自行处理
    }
  }
}

function isProcessAlive(pid) {
  try {
    // 信号 0 不做任何操作，仅用于探测进程是否存在；Windows 上同样适用
    process.kill(pid, 0)
    return true
  } catch (error) {
    // EPERM 表示进程存在但无权限发送信号，同样视为存活
    return error.code === 'EPERM'
  }
}

async function waitForEndpoint(url, name, timeoutMs = READY_TIMEOUT_MS) {
  // 轎询服务是否就绪，避免页面先打开、后端还没起来的情况
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (await probe(url)) {
      success(`${name}已就绪：${url}`)
      return
    }
    await delay(500)
  }
  warn(`${name}在 ${Math.round(timeoutMs / 1000)} 秒内未就绪：${url}`)
}

function probe(url) {
  return new Promise((resolve) => {
    const request = http.get(url, (response) => {
      response.resume()
      // 只要求服务有响应即可，404 也说明端口已经被监听
      resolve(true)
      request.destroy()
    })
    request.setTimeout(2000, () => {
      request.destroy()
      resolve(false)
    })
    request.on('error', () => resolve(false))
  })
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function openBrowser(url) {
  // Linux 优先使用 xdg-open，macOS 使用 open，Windows 直接 start
  const command = IS_WINDOWS ? 'cmd' : process.platform === 'darwin' ? 'open' : 'xdg-open'
  const args = IS_WINDOWS ? ['/c', 'start', '', url] : [url]
  const opener = spawn(command, args, { stdio: 'ignore', shell: false, detached: true })
  opener.on('error', () => warn(`无法自动打开浏览器，请手动访问：${url}`))
  opener.unref()
}

async function main() {
  const options = parseArgs(process.argv.slice(2))
  const noBrowser = Boolean(options.noBrowser)
  const backendPort = toPort(options.backendPort, DEFAULT_BACKEND_PORT)
  const frontendPort = toPort(options.frontendPort, DEFAULT_FRONTEND_PORT)

  // 依赖检查：venv 或 node_modules 缺失时给出明确提示，而不是抛出难以理解的错误
  const pythonBinDir = IS_WINDOWS
    ? path.join(BACKEND_DIR, '.venv', 'Scripts')
    : path.join(BACKEND_DIR, '.venv', 'bin')
  const pythonPath = path.join(pythonBinDir, IS_WINDOWS ? 'python.exe' : 'python')
  const vitePath = path.join(FRONTEND_DIR, 'node_modules', 'vite', 'bin', 'vite.js')

  if (!existsSync(pythonPath)) {
    throw new Error(`未找到后端虚拟环境：${pythonPath}，请先在 backend/ 下创建 .venv 并安装依赖。`)
  }
  if (!existsSync(vitePath)) {
    throw new Error(`未找到前端依赖：${vitePath}，请先在 frontend/ 下执行 npm install。`)
  }
  await mkdir(LOG_DIR, { recursive: true })

  info('正在启动开发环境...')
  await removeStaleViteLock()

  // 后端：使用 venv 里的 python 启动 uvicorn，--reload 便于改代码后自动重载。
  // cwd 必须是 backend/，这样 main:app 与 .env 才能被正确解析。
  const backendEnv = {
    ...process.env,
    // 把 venv 的 bin 目录放到 PATH 最前面，uvicorn --reload 派生的子进程中使用 venv 解释器
    PATH: `${pythonBinDir}${path.delimiter}${process.env.PATH ?? ''}`
  }
  spawnService('backend', pythonPath, [
    '-m', 'uvicorn', 'main:app',
    '--host', '127.0.0.1',
    '--port', String(backendPort),
    '--reload'
  ], BACKEND_DIR, backendEnv)

  // 前端：直接执行 vite 的入口脚本，避免依赖 npm.cmd / npm 的平台差异。
  // --strictPort 保证端口被占用时直接报错，而不会静默切换到其他端口。
  spawnService('frontend', process.execPath, [
    vitePath,
    '--host', '127.0.0.1',
    '--port', String(frontendPort),
    '--strictPort'
  ], FRONTEND_DIR, process.env)

  const frontendUrl = `http://127.0.0.1:${frontendPort}`
  const backendUrl = `http://127.0.0.1:${backendPort}`

  await waitForEndpoint(`${backendUrl}/docs`, '后端')
  await waitForEndpoint(frontendUrl, '前端')

  if (!noBrowser) {
    openBrowser(frontendUrl)
  }

  console.log('')
  console.log(paint('开发环境已启动：', 'green'))
  console.log(`  前端：${frontendUrl}`)
  console.log(`  后端：${backendUrl}（Swagger UI：${backendUrl}/docs）`)
  console.log('  日志：.dev-logs/backend.log / .dev-logs/frontend.log')
  console.log(paint('  停止：按 Ctrl+C 结束前后端', 'yellow'))

  // 阻塞等待：任意一个服务退出就结束整个脚本（finally 中会关闭另一个服务）
  await Promise.race(childProcesses.map((child) => new Promise((resolve) => child.once('exit', resolve))))
  warn('前端或后端进程已退出')
}

// Ctrl+C 触发 SIGINT；SIGHUP 在终端关闭时出现，两者都按正常关闭处理
process.on('SIGINT', shutdown)
process.on('SIGTERM', shutdown)
if (!IS_WINDOWS) {
  process.on('SIGHUP', shutdown)
}

let shutdownStarted = false
function shutdown() {
  if (shutdownStarted) {
    return
  }
  shutdownStarted = true
  console.log('')
  info('正在停止开发服务...')
  stopChildren()
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 300)
  console.log(paint('已停止。', 'green'))
  process.exit(0)
}

main().catch((error) => {
  console.error(paint(`启动失败：${error.message}`, 'yellow'))
  stopChildren()
  process.exitCode = 1
})
