#!/usr/bin/env node
// Starts the MCP server of the TaroDisk installed on this PC.
const { spawn, spawnSync } = require('node:child_process')
const { existsSync } = require('node:fs')
const { homedir } = require('node:os')
const { join } = require('node:path')

const KEY = 'Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\{8E7B4F2A-6C3D-4F1E-9A5B-2D8C1E7F4A90}_is1'
const reg = join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'reg.exe')

function installed() {
  for (const hive of ['HKCU', 'HKLM']) {
    // Code page 65001 keeps folder names that are not English readable.
    const found = spawnSync(process.env.ComSpec || 'cmd.exe',
      ['/d', '/s', '/c', `"chcp 65001>nul & "${reg}" query "${hive}\\${KEY}" /v InstallLocation"`],
      { encoding: 'utf8', windowsHide: true, windowsVerbatimArguments: true })
    const folder = /InstallLocation\s+REG_SZ\s+(.+)/.exec(found.stdout || '')
    const program = folder && join(folder[1].trim(), 'TaroDiskMCP.exe')
    if (program && /^[A-Za-z]:\\/.test(program) && existsSync(program)) return program
  }
  const scoop = join(process.env.SCOOP || join(homedir(), 'scoop'), 'apps', 'tarodisk', 'current', 'TaroDiskMCP.exe')
  if (existsSync(scoop)) return scoop
}

if (process.platform !== 'win32') {
  console.error('TaroDisk requires Windows 10 or 11.')
  process.exit(1)
}
const program = installed()
if (!program) {
  console.error('TaroDisk 0.3.11 or later is not installed. Get it from https://tarokit.com/en/tarodisk/')
  process.exit(1)
}
const server = spawn(program, [], { stdio: 'inherit', windowsHide: true })
server.on('error', (error) => { console.error(String(error)); process.exit(1) })
server.on('exit', (code) => process.exit(code ?? 1))
