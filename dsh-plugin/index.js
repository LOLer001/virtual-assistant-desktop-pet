import { execFile } from 'node:child_process'
import { access, readFile } from 'node:fs/promises'
import { isAbsolute, join } from 'node:path'
import { promisify } from 'node:util'
import { defineTool } from '@deepseek-ai/dsh-tools'

const executeFile = promisify(execFile)
const actions = ['status', 'doctor', 'start', 'stop']

export const name = 'virtual-assistant-desktop-pet'
export const inject = ['tools']

async function executePet(action) {
  if (process.platform !== 'win32' || !process.env.LOCALAPPDATA) {
    return '本版桌宠运行时需要 Windows。'
  }
  if (!actions.includes(action)) return '不支持这个桌宠操作。'
  const base = join(process.env.LOCALAPPDATA, 'VirtualAssistantDesktopPet')
  let projectRoot
  try {
    const record = await readFile(join(base, 'installation.json'), 'utf8')
    projectRoot = JSON.parse(record).projectRoot
    if (typeof projectRoot !== 'string' || !isAbsolute(projectRoot)) throw new Error('Invalid project root')
    await access(join(projectRoot, 'desktop_pet', '__main__.py'))
    await access(join(base, '.venv', 'Scripts', 'python.exe'))
  } catch {
    return '请先在仓库内运行 scripts/install.ps1 -Target deepseekharness。'
  }
  try {
    const { stdout } = await executeFile(
      join(base, '.venv', 'Scripts', 'python.exe'),
      ['-m', 'desktop_pet', '--home', join(base, 'deepseekharness'), '--host', 'deepseekharness', action],
      {
        cwd: projectRoot,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
        windowsHide: true,
        encoding: 'utf8',
        maxBuffer: 32768,
        timeout: 30000,
      },
    )
    return stdout.trim().slice(0, 16000) || '操作完成。'
  } catch (error) {
    return error.killed ? '桌宠超过 30 秒没有响应。' : '执行桌宠命令失败。请在本机终端运行 doctor 查看状态。'
  }
}

export function apply(ctx) {
  return ctx.tools.register(defineTool({
    name: 'desktop_pet',
    description: '管理本机大肥鱼桌宠。读取实际状态或诊断。只有用户明确要求时才启动或停止。',
    parameters: { action: { type: 'string', enum: actions, required: true } },
    output: { schema: { type: 'string' }, render: (_args, value) => [{ type: 'text', text: value }] },
    execute: ({ action }) => executePet(action),
  }))
}
