<script setup lang="ts">
// The window mcp_helper.py opens when an AI program proposes a cleanup. Python owns every decision;
// this page shows its state and sends back what the user clicks.
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { Bot, ChevronDown, CircleAlert, CircleCheck, LoaderCircle, Recycle, Trash2, TriangleAlert, Undo2 } from 'lucide-vue-next'
import { pretty, t } from './bridge'

type Item = {
  name: string; size: string; bytes: number; level: string; tag: string; note: string; caption: string
  files: { path: string; size: string }[]; errors: string[]
  ticked: boolean; empty: boolean; blocked: string; bin: boolean
}
type Done = { not_reached_bytes?: number; name: string; bytes: number; recycled: boolean; left_in_place: number; examples_left: string[] }
type View = {
  mode: 'cleanup' | 'restore'
  stage: 'preparing' | 'asking' | 'cleaning' | 'finished'
  note: string; items: Item[]; expected: number; count: number; bytes: number; toBin: boolean; caches: boolean
  progress: { name: string; bytes: number } | null
  result: { status: string; error?: string; items?: Done[]; recycled_bytes?: number; deleted_bytes?: number; restored_bytes?: number; not_reached_bytes?: number } | null
}
type Api = { cleanup(name: string, value?: unknown): Promise<View> }

const view = ref<View | null>(null)
const opened = ref<Record<number, boolean>>({})
const cancelEl = ref<HTMLButtonElement>()
let timer = 0

async function act(name: string, value?: unknown) {
  const api = (window as unknown as { pywebview?: { api?: Api } }).pywebview?.api
  if (api?.cleanup) view.value = await api.cleanup(name, value)
}
async function poll() {
  try { await act('snapshot') } finally { timer = window.setTimeout(poll, 300) }
}
void poll()
onUnmounted(() => window.clearTimeout(timer))

const busy = computed(() => !view.value || view.value.stage === 'preparing' || view.value.stage === 'cleaning')
const failed = computed(() => view.value?.result?.status === 'failed')
const stopped = computed(() => view.value?.result?.status === 'stopped')
const restore = computed(() => view.value?.mode === 'restore')
const lacking = computed(() => view.value?.items.find(item => item.blocked)?.blocked)
// Cancel is the safe default whenever there is something to decide.
watch(() => view.value?.stage, async () => { await nextTick(); cancelEl.value?.focus() })

function leaf(path: string) { return path.slice(path.lastIndexOf('\\') + 1) || path }
function parent(path: string) { return path.slice(0, Math.max(0, path.lastIndexOf('\\'))) }
function leave() { void act(view.value?.stage === 'cleaning' ? 'stop' : 'close') }
</script>

<template>
  <main class="request" @keydown.esc="leave">
    <header>
      <span class="badge"><CircleAlert v-if="failed || stopped"/><CircleCheck v-else-if="view?.stage === 'finished'"/><Bot v-else/></span>
      <div v-if="view?.stage === 'finished'">
        <h1>{{ failed ? view.result?.error : t(restore ? 'mcp.restored' : 'quick.report_freed', { freed: pretty((view.result?.recycled_bytes ?? 0) + (view.result?.deleted_bytes ?? 0) + (view.result?.restored_bytes ?? 0)) }) }}</h1>
        <p v-if="stopped" class="warn">{{ t(restore ? 'mcp.restore_stopped' : 'mcp.stopped', { size: pretty(view.result?.not_reached_bytes) }) }}</p>
        <p v-if="view.result?.recycled_bytes" class="muted">{{ t('quick.report_binned') }}</p>
      </div>
      <div v-else>
        <h1>{{ t(restore ? 'mcp.restore_title' : 'mcp.title') }}</h1>
        <p class="muted">{{ restore ? t('mcp.restore_asked', { action: t('mcp.restore_action') }) : t('mcp.asked', { action: t('quick.confirm_action') }) }}</p>
      </div>
    </header>
    <p v-if="view?.note && view.stage !== 'finished'" class="ai-note">{{ t('mcp.ai_note', { note: view.note }) }}</p>

    <section v-if="view?.stage === 'finished'" class="list panel">
      <article v-for="item in view.result?.items ?? []" :key="item.name">
        <div class="line">
          <component :is="restore ? Undo2 : item.recycled ? Recycle : Trash2" class="how"/>
          <span class="name"><b>{{ leaf(item.name) }}</b><small v-if="parent(item.name)" class="muted">{{ parent(item.name) }}</small></span>
          <strong class="size">{{ pretty(item.bytes) }}</strong>
        </div>
        <p v-if="item.not_reached_bytes !== undefined" class="detail warn">{{ t('mcp.stopped', { size: pretty(item.not_reached_bytes) }) }}</p>
        <div v-if="item.left_in_place" class="detail">
          <p class="warn">{{ t('cleanup.report_not_done', { count: item.left_in_place }) }}</p>
          <p v-for="error in item.examples_left" :key="error" class="muted path">{{ error }}</p>
        </div>
      </article>
    </section>

    <section v-else class="list panel">
      <article v-for="(item, index) in view?.items ?? []" :key="index" :class="{ off: !item.ticked }">
        <div class="line">
          <input type="checkbox" :checked="item.ticked" :disabled="view?.stage !== 'asking' || item.empty || Boolean(item.blocked)" :aria-label="item.name" @change="act('toggle', index)">
          <button type="button" class="name" :aria-expanded="Boolean(opened[index])" @click="opened[index] = !opened[index]">
            <b>{{ leaf(item.name) }}</b><small class="muted">{{ parent(item.name) || item.note }}</small>
          </button>
          <span class="level" :class="item.tag">{{ item.level }}</span>
          <strong class="size">{{ item.size }}</strong>
          <button type="button" class="icon-btn" :class="{ turned: opened[index] }" :aria-label="item.caption" @click="opened[index] = !opened[index]"><ChevronDown :size="16"/></button>
        </div>
        <p v-if="item.blocked" class="detail warn">{{ item.blocked }}</p>
        <p v-else-if="!item.empty && !restore" class="detail way" :class="{ warn: !item.bin }"><component :is="item.bin ? Recycle : Trash2" :size="13"/>{{ t(item.bin ? 'cleanup.to_recycle' : 'cleanup.permanent') }}</p>
        <div v-if="opened[index] || item.empty" class="detail">
          <p>{{ item.note }}</p><p class="muted">{{ item.caption }}</p>
          <ul><li v-for="file in item.files" :key="file.path"><span class="path">{{ file.path }}</span><span class="muted">{{ file.size }}</span></li></ul>
          <p v-for="error in item.errors" :key="error" class="warn path">{{ error }}</p>
        </div>
      </article>
      <p v-if="busy" class="working muted" role="status"><LoaderCircle class="spin" :size="16"/>
        {{ view?.stage === 'cleaning' ? restore ? t('mcp.restoring', { name: leaf(view.progress?.name ?? '') }) : t('quick.cleaning_progress', { name: leaf(view.progress?.name ?? ''), freed: pretty(view.progress?.bytes ?? 0), path: '' }) : t('mcp.preparing') }}</p>
    </section>

    <template v-if="view && view.stage !== 'finished'">
      <label v-if="view.caches" class="bin"><input type="checkbox" role="switch" :checked="view.toBin" :disabled="view.stage !== 'asking'" @change="act('to_bin', !view.toBin)">{{ t('mcp.to_bin') }}</label>
      <p v-if="view.caches && !view.toBin" class="note warn"><TriangleAlert :size="15"/>{{ t('mcp.permanent_warning') }}</p>
      <p v-else-if="lacking" class="note warn"><TriangleAlert :size="15"/>{{ lacking }}</p>
    </template>

    <footer>
      <strong v-if="view?.stage === 'asking'">{{ t(restore ? 'mcp.restore_heading' : 'quick.confirm_heading', { count: view.count, size: pretty(view.bytes) }) }}</strong>
      <span class="spacer"/>
      <button ref="cancelEl" class="btn" :class="{ primary: view?.stage === 'finished' }" @click="leave">{{ t(view?.stage === 'finished' ? 'btn.close' : view?.stage === 'cleaning' ? 'btn.stop' : 'btn.cancel') }}</button>
      <button v-if="view?.stage !== 'finished'" class="btn primary" :disabled="view?.stage !== 'asking' || !view.count" @click="act('start')">{{ t(restore ? 'mcp.restore_action' : 'quick.confirm_action') }}</button>
    </footer>
  </main>
</template>

<style scoped>
.request { height: 100vh; box-sizing: border-box; display: flex; flex-direction: column; gap: 14px; padding: 22px 24px; }
header { display: flex; gap: 14px; align-items: flex-start; }
h1 { margin: 0 0 4px; font-size: 20px; line-height: 1.35; overflow-wrap: anywhere; }
p { margin: 0; line-height: 1.55; }
.badge { flex: none; display: grid; place-items: center; width: 42px; height: 42px; border-radius: 12px; color: var(--accent); background: color-mix(in srgb, var(--accent) 13%, transparent); }
.ai-note { flex: none; max-height: 7.5em; overflow: auto; padding: 10px 14px; border-radius: 10px; background: var(--soft); font-size: 13.5px; white-space: pre-line; overflow-wrap: anywhere; }
.list { flex: 1; min-height: 0; overflow: auto; padding: 4px 16px; }
article { padding: 12px 0; border-bottom: 1px solid var(--line); }
article:last-of-type { border-bottom: 0; }
article.off .name, article.off .size { opacity: .55; }
.line { display: flex; align-items: center; gap: 12px; }
.line input { flex: none; width: 17px; height: 17px; accent-color: var(--accent); }
.name { flex: 1; min-width: 0; display: flex; flex-direction: column; align-items: flex-start; gap: 2px; padding: 0; border: 0; box-shadow: none; background: none; color: inherit; font: inherit; text-align: left; }
button.name { cursor: pointer; }
.name b, .name small { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.how { flex: none; width: 18px; color: var(--teal); }
.level { flex: none; font-size: 12px; color: var(--muted); }
.level.safe { color: var(--teal); }
.level.cost { color: var(--warm); }
.size { flex: none; min-width: 76px; text-align: right; font-variant-numeric: tabular-nums; }
.icon-btn svg { transition: transform .15s; }
.icon-btn.turned svg { transform: rotate(180deg); }
.detail { margin: 6px 0 0 29px; font-size: 13px; display: grid; gap: 4px; }
.way { display: flex; align-items: center; gap: 6px; color: var(--muted); font-size: 12px; }
.path { overflow-wrap: anywhere; }
ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 3px; }
li { display: flex; justify-content: space-between; gap: 16px; }
li .muted { flex: none; }
.warn { color: var(--warm); }
.note, .bin, .working { display: flex; align-items: center; gap: 9px; }
.note { font-size: 13px; }
.note svg { flex: none; }
.working { padding: 14px 0; }
footer { display: flex; align-items: center; gap: 10px; }
.spacer { flex: 1; }
</style>
