import { ref, shallowRef } from 'vue'

export type BootConfig = {
  appearance: 'system' | 'light' | 'dark'
  resolvedTheme: 'light' | 'dark'
  locale: string
  version: string
  fastSplash: boolean
  view: 'app' | 'cleanup'
  strings: Record<string, string>
}

const DEFAULT_BOOT: BootConfig = {
  appearance: 'system',
  resolvedTheme: window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light',
  locale: 'zh-tw',
  version: '',
  fastSplash: false,
  view: 'app',
  strings: {
    'app.brand_name': 'TaroDisk',
    'app.tagline': 'RAM and SSDs are so expensive!',
    'app.splash_starting': 'Starting…',
    'app.startup_failed': 'Startup Failed',
    'web.retry': 'Retry',
    'win.minimize': 'Minimize',
    'win.maximize': 'Maximize',
    'win.restore': 'Restore',
    'btn.close': 'Close',
  },
}

function readBoot(): BootConfig {
  try {
    const raw = document.getElementById('tarodisk-boot')?.textContent
    if (!raw) return DEFAULT_BOOT
    const parsed = JSON.parse(raw)
    const mode = ['system', 'light', 'dark'].includes(parsed?.appearance) ? parsed.appearance : 'system'
    const resolvedTheme = parsed?.resolvedTheme === 'dark' || parsed?.resolvedTheme === 'light'
      ? parsed.resolvedTheme
      : (mode === 'dark' ? 'dark' : mode === 'light' ? 'light' : DEFAULT_BOOT.resolvedTheme)
    return {
      appearance: mode,
      resolvedTheme,
      locale: typeof parsed?.locale === 'string' && parsed.locale ? parsed.locale : DEFAULT_BOOT.locale,
      version: typeof parsed?.version === 'string' ? parsed.version : '',
      fastSplash: Boolean(parsed?.fastSplash),
      view: parsed?.view === 'cleanup' ? 'cleanup' : 'app',
      strings: {
        ...DEFAULT_BOOT.strings,
        ...(parsed?.strings && typeof parsed.strings === 'object' ? parsed.strings : {}),
      },
    }
  } catch {
    return DEFAULT_BOOT
  }
}

export interface AppState {
  mode: string
  data: any
  busy: boolean
  job: string | null
  cleaning: string | null
  measuring: string | null
  readingHealth: boolean
  status: string
  locale: string
  version: string
  admin: boolean
  update: { message: string; buttons: string[]; notes?: string } | null
  checking: boolean
  aiProvider: string
  aiProviders?: [string, string, boolean?][]
  dialog: any
  theme: 'system' | 'light' | 'dark' | null
}

interface BridgeReply {
  error?: string
  catalog?: Record<string, string>
  appearance?: 'system' | 'light' | 'dark'
  state?: AppState
  result?: any
  closing?: boolean
  busy?: boolean
}

interface PyWebViewApi {
  request(name: string, args: Record<string, unknown>): Promise<BridgeReply>
  window_drag?(hit?: string): Promise<boolean> | boolean
  window_minimize?(): void
  window_toggle_maximize?(): Promise<{ maximized?: boolean }> | { maximized?: boolean }
  window_state?(): Promise<{ maximized?: boolean }> | { maximized?: boolean }
  window_close?(): void
}

type PyWebViewWindow = Window & { pywebview?: { api?: PyWebViewApi } }

export const boot: BootConfig = readBoot()
export const appearance = ref(boot.appearance)
export const state = shallowRef<AppState | null>(null)
export const error = ref('')
export const pending = ref(false)
const messages = shallowRef<Record<string,string>>(boot.strings)

document.documentElement.lang = boot.locale
document.documentElement.dataset.theme = boot.resolvedTheme

// Python formats sizes and counts as en-US ("1,234.5 GB") in every language; match it so one screen never
// mixes "1,5 GB" from the browser with "1.5 GB" from Python.
function formatNumber(value: number, options?: Intl.NumberFormatOptions): string {
  return value.toLocaleString('en-US', options)
}

export function t(key: string, args: Record<string, any> = {}): string {
  const template = messages.value[key] ?? key
  return template.replace(/\{\{|\}\}|\{(\w+)(?::([^}]*))?\}/g, (raw, name, fmt) => {
    if (raw === '{{') return '{'
    if (raw === '}}') return '}'
    const value = args[name]
    if (value === undefined) return raw
    if (typeof value !== 'number' || !fmt) return String(value)
    const digits = fmt.match(/\.(\d+)f/)?.[1]
    return formatNumber(value, {
      useGrouping: fmt.includes(','),
      minimumFractionDigits: Number(digits ?? 0),
      maximumFractionDigits: Number(digits ?? 0),
    })
  })
}
export function pretty(bytes: number | null | undefined) {
  if (bytes == null || !Number.isFinite(bytes)) return '—'
  let value = bytes
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  let i = 0
  while (Math.abs(value) >= 1024 && i < units.length - 1) {
    value /= 1024
    i++
  }
  return formatNumber(value, { maximumFractionDigits: i ? 2 : 0 }) + ' ' + units[i]
}

let chain: Promise<any> = Promise.resolve()
let pendingCount = 0
let reading = false
let polling = false
let pollError = false
async function call(name: string, args: Record<string, unknown>) {
  const api = (window as PyWebViewWindow).pywebview?.api
  if (!api) throw new Error(boot.strings['app.startup_failed'] || 'Startup Failed')
  const reply = await api.request(name, args)
  if (!reply) {
    if (name === 'snapshot' && pollError) {
      error.value = ''
      pollError = false
    }
    return
  }
  if (reply.error) throw new Error(reply.error)
  if (reply.catalog) {
    messages.value = reply.catalog
    if (reply.state?.locale) document.documentElement.lang = reply.state.locale
  }
  if (reply.appearance || reply.state?.theme) appearance.value = (reply.appearance || reply.state?.theme) as 'system' | 'light' | 'dark'
  if (reply.state) state.value = reply.state
  if (name === 'snapshot' && pollError) {
    error.value = ''
    pollError = false
  }
  return reply.result
}
export function act(name: string, args: Record<string, unknown> = {}): Promise<any> {
  const action = name !== 'snapshot'
  if (action) {
    pendingCount += 1
    pending.value = true
    error.value = ''
    pollError = false
  }
  chain = chain.then(() => call(name, args)).catch(reason => {
    pollError = !action
    error.value = String(reason?.message ?? reason)
  }).finally(() => {
    if (action) {
      pendingCount = Math.max(0, pendingCount - 1)
      pending.value = pendingCount > 0
    }
  })
  return chain
}
export async function start() {
  await act('bootstrap')
  if (!state.value || polling) return
  polling = true
  async function poll() {
    if (!reading && !pending.value && !document.hidden) {
      reading = true
      await act('snapshot')
      reading = false
    }
    setTimeout(poll, state.value?.busy || state.value?.readingHealth ? 250 : 900)
  }
  void poll()
}
export function windowDrag(hit = 'caption') {
  return (window as PyWebViewWindow).pywebview?.api?.window_drag?.(hit)
}
export function windowMinimize() {
  return (window as PyWebViewWindow).pywebview?.api?.window_minimize?.()
}
export async function windowToggleMaximize(): Promise<boolean> {
  const res = await (window as PyWebViewWindow).pywebview?.api?.window_toggle_maximize?.()
  return Boolean(res?.maximized)
}
export async function windowState(): Promise<{ maximized: boolean }> {
  const res = await (window as PyWebViewWindow).pywebview?.api?.window_state?.()
  return { maximized: Boolean(res?.maximized) }
}
export function windowClose() {
  return (window as PyWebViewWindow).pywebview?.api?.window_close?.()
}
