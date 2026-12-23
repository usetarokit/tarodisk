<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { CircleAlert, CircleCheck, FolderOpen, FolderPlus, Info, TriangleAlert, X } from 'lucide-vue-next'
import { act, pending, pretty, t } from './bridge'

type Item = { text: string; detail: string; size: number; checked: boolean }
type Section = { title: string; body: string }
type Group = { key: string; title: string; subtitle: string; paths: string[] }
type Card = { name: string; size: string; level: string; tag: string; note: string; caption: string; files: { path: string; size: string }[]; errors: string[] }
type Button = { key: string; label: string; busy?: boolean }
type Dialog = {
  id: number
  kind: 'confirm' | 'report' | 'info' | 'error' | 'choose' | 'guide' | 'folders'
  title: string
  heading: string
  body?: string
  warning?: string
  summary?: string
  notDone?: string
  action?: string
  alt?: string
  danger?: boolean
  cancel?: string
  actionKey?: string
  items?: Item[]
  cards?: Card[]
  sections?: Section[]
  selected?: number
  groups?: Group[]
  buttons?: Button[]
  lines: string[]
}

// Python owns the dialog: every answer goes back to it, and the next snapshot shows what is left.
const props = defineProps<{ dialog: Dialog | null }>()
const dialogEl = ref<HTMLElement>()
const cancelEl = ref<HTMLButtonElement>()
const closeEl = ref<HTMLButtonElement>()
const ticks = ref<boolean[]>([])
const tab = ref(0)
const opened = ref<boolean[]>([])
const BRIEF = 3 // files shown per card until the user asks for the rest

watch(() => props.dialog?.id, id => {
  if (!id || !props.dialog) return
  ticks.value = (props.dialog.items ?? []).map(item => item.checked)
  tab.value = props.dialog.selected ?? 0
  opened.value = (props.dialog.cards ?? []).map(() => false)
}, { immediate: true })

watch([() => props.dialog?.id, pending], async ([id, busy]) => {
  if (!id || busy || !props.dialog) return
  await nextTick()
  // Cancel is the safe default for a question; Close for everything else.
  ;(cancelEl.value ?? closeEl.value)?.focus()
}, { immediate: true })

function focusables() {
  const root = dialogEl.value
  if (!root) return []
  return Array.from(root.querySelectorAll<HTMLElement>(
    'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])',
  )).filter(el => el.offsetParent !== null)
}

function onDialogKeydown(event: KeyboardEvent) {
  if (!props.dialog) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    answer(false)
    return
  }
  if (event.key !== 'Tab') return
  const list = focusables()
  if (!list.length) {
    event.preventDefault()
    return
  }
  const active = document.activeElement as HTMLElement | null
  const idx = active ? list.indexOf(active) : -1
  const next = event.shiftKey
    ? (idx <= 0 ? list.length - 1 : idx - 1)
    : (idx === -1 || idx === list.length - 1 ? 0 : idx + 1)
  event.preventDefault()
  list[next]?.focus()
}

watch(() => Boolean(props.dialog), open => {
  document.removeEventListener('keydown', onDialogKeydown, true)
  if (open) document.addEventListener('keydown', onDialogKeydown, true)
}, { immediate: true })

onUnmounted(() => {
  document.removeEventListener('keydown', onDialogKeydown, true)
})

const picked = computed(() => ticks.value.flatMap((on, index) => on ? [index] : []))
const chooseLabel = computed(() => {
  const items = props.dialog?.items ?? []
  const size = picked.value.reduce((total, index) => total + (items[index]?.size ?? 0), 0)
  return t(props.dialog?.actionKey ?? '', { count: picked.value.length, size: pretty(size) })
})
const asks = computed(() => ['confirm', 'choose', 'folders'].includes(props.dialog?.kind ?? ''))

function splitPath(path: string) {
  const cut = path.lastIndexOf('\\')
  return { name: path.slice(cut + 1) || path, folder: path.slice(0, Math.max(0, cut)) }
}

function answer(ok: boolean, value?: unknown) {
  const dialog = props.dialog
  if (!dialog || pending.value) return
  void act('dialog.answer', { id: dialog.id, ok, value })
}

function extra(key: string, value?: unknown) {
  const dialog = props.dialog
  if (!dialog || pending.value) return
  void act('dialog.extra', { id: dialog.id, key, value })
}
</script>

<template>
  <Transition name="dialog-fade">
    <div v-if="dialog" class="dialog-backdrop" @keydown.esc.stop="answer(false)">
      <section ref="dialogEl" class="dialog panel" role="dialog" aria-modal="true" :aria-labelledby="`dialog-${dialog.id}`"
        :class="[dialog.kind, { wide: dialog.kind === 'guide' }]">
        <p class="dialog-title muted">{{ dialog.title }}</p>
        <h2 :id="`dialog-${dialog.id}`">
          <TriangleAlert v-if="dialog.danger || dialog.kind==='choose'" class="icon warn"/>
          <CircleCheck v-else-if="dialog.kind==='report' && !dialog.notDone" class="icon ok"/>
          <CircleAlert v-else-if="dialog.kind==='error' || dialog.notDone" class="icon bad"/>
          <Info v-else class="icon"/>
          <span>{{ dialog.heading }}</span>
        </h2>
        <p v-if="dialog.body" class="dialog-body">{{ dialog.body }}</p>
        <p v-if="dialog.summary" class="dialog-summary">{{ dialog.summary }}</p>
        <p v-if="dialog.warning" class="dialog-warning">{{ dialog.warning }}</p>
        <p v-if="dialog.notDone" class="dialog-warning">{{ dialog.notDone }}</p>
        <pre v-if="dialog.lines.length" class="dialog-lines">{{ dialog.lines.join('\n') }}</pre>

        <div v-if="dialog.cards?.length" class="dialog-cards" tabindex="0">
          <section v-for="(card, index) in dialog.cards" :key="index">
            <header>
              <strong>{{ card.name }}</strong><span class="card-level" :class="card.tag">{{ card.level }}</span>
              <span class="item-size">{{ card.size }}</span>
            </header>
            <p>{{ card.note }}</p>
            <p class="muted">{{ card.caption }}</p>
            <ul v-if="card.files.length">
              <li v-for="file in opened[index] ? card.files : card.files.slice(0, BRIEF)" :key="file.path">
                <span class="item-text"><b>{{ splitPath(file.path).name }}</b><small class="muted">{{ splitPath(file.path).folder }}</small></span>
                <span class="item-size">{{ file.size }}</span>
              </li>
            </ul>
            <button v-if="card.files.length > BRIEF" type="button" class="btn mini" :aria-expanded="opened[index]" @click="opened[index] = !opened[index]">
              {{ opened[index] ? t('quick.confirm_less') : t('quick.confirm_more', { count: card.files.length - BRIEF }) }}
            </button>
            <p v-for="error in card.errors" :key="error" class="card-error">{{ error }}</p>
          </section>
        </div>

        <ul v-if="dialog.kind==='choose'" class="dialog-list">
          <li v-for="(item, index) in dialog.items" :key="index">
            <label>
              <input v-model="ticks[index]" type="checkbox">
              <span class="item-text">{{ item.text }}</span>
              <span class="item-detail muted">{{ item.detail }}</span>
              <span class="item-size">{{ pretty(item.size) }}</span>
            </label>
            <button class="icon-btn" :aria-label="t('btn.open_explorer')" :data-tip="t('btn.open_explorer')"
              :disabled="pending" @click="extra('open', index)"><FolderOpen :size="15"/></button>
          </li>
        </ul>

        <template v-if="dialog.kind==='guide'">
          <div class="tabs" role="tablist">
            <button v-for="(section, index) in dialog.sections" :key="index" role="tab"
              :aria-selected="tab===index" :class="{ chosen: tab===index }" @click="tab=index">{{ section.title }}</button>
          </div>
          <p class="dialog-lines guide-body" role="tabpanel">{{ dialog.sections?.[tab]?.body }}</p>
        </template>

        <div v-if="dialog.kind==='folders'" class="folder-groups">
          <section v-for="group in dialog.groups" :key="group.key">
            <div class="group-head">
              <div><strong>{{ group.title }}</strong><p class="muted">{{ group.subtitle }}</p></div>
              <button class="btn mini" :disabled="pending" @click="extra('add', group.key)"><FolderPlus :size="15"/>{{ t('dialog.add_folder') }}</button>
            </div>
            <ul class="dialog-list">
              <li v-for="(path, index) in group.paths" :key="path">
                <span class="item-text">{{ path }}</span>
                <button class="icon-btn" :aria-label="t('dialog.remove_selected')" :data-tip="t('dialog.remove_selected')"
                  :disabled="pending" @click="extra('remove', { group: group.key, index })"><X :size="15"/></button>
              </li>
            </ul>
          </section>
        </div>

        <footer>
          <button v-for="button in dialog.buttons ?? []" :key="button.key" class="btn extra" :disabled="pending || button.busy"
            @click="extra(button.key)">{{ button.label }}</button>
          <span class="spacer"/>
          <template v-if="asks">
            <button ref="cancelEl" class="btn" :disabled="pending" @click="answer(false)">{{ dialog.cancel || t('btn.cancel') }}</button>
            <button v-if="dialog.alt" class="btn" :disabled="pending" @click="answer(true, 'alt')">{{ dialog.alt }}</button>
            <button v-if="dialog.kind==='choose'" class="btn primary danger-fill" :disabled="pending || !picked.length"
              @click="answer(true, picked)">{{ chooseLabel }}</button>
            <button v-else class="btn primary" :class="{ 'danger-fill': dialog.danger }" :disabled="pending"
              @click="answer(true)">{{ dialog.action }}</button>
          </template>
          <button v-else ref="closeEl" class="btn primary" @click="answer(false)">{{ t('btn.close') }}</button>
        </footer>
      </section>
    </div>
  </Transition>
</template>

<style scoped>
.dialog-backdrop {
  position: fixed; inset: 0; z-index: 50; display: grid; place-items: center; padding: 32px;
  background: color-mix(in srgb, #0b1220 45%, transparent);
}
.dialog {
  width: min(760px, 100%); max-height: min(680px, 100%); display: flex; flex-direction: column; gap: 10px;
  padding: 22px 24px; box-shadow: 0 24px 60px #0f172a40;
}
.dialog.wide { width: min(860px, 100%); }
.dialog-title { margin: 0; font-size: 12px; font-weight: 600; }
h2 { margin: 0; display: flex; align-items: center; gap: 10px; font-size: 18px; line-height: 1.35; overflow-wrap: anywhere; }
.icon { flex: none; width: 22px; height: 22px; color: var(--accent); }
.icon.warn { color: var(--warm); }
.icon.ok { color: var(--teal); }
.icon.bad { color: var(--danger); }
.dialog-summary { margin: 0; color: var(--muted); }
.dialog-body { margin: 0; line-height: 1.6; white-space: pre-line; overflow-wrap: anywhere; overflow: auto; min-height: 0; }
.dialog-warning { margin: 0; color: var(--warm); font-size: 13px; line-height: 1.55; white-space: pre-line; }
.dialog.error .dialog-warning { color: var(--danger); }
.dialog-lines {
  flex: 1 1 auto; min-height: 80px; margin: 4px 0 0; padding: 10px 12px; overflow: auto;
  font: 12.5px/1.6 ui-monospace, 'Cascadia Mono', Consolas, monospace; white-space: pre-wrap; overflow-wrap: anywhere;
  background: var(--canvas); border: 1px solid var(--line); border-radius: 10px;
}
.guide-body { font: inherit; font-size: 13.5px; line-height: 1.7; white-space: pre-line; min-height: 220px; }
.tabs { display: flex; flex-wrap: wrap; gap: 4px; border-bottom: 1px solid var(--line); }
.tabs button { padding: 7px 12px; border: 0; border-bottom: 2px solid transparent; background: none; color: var(--muted); font-weight: 600; }
.tabs button.chosen { color: var(--accent); border-bottom-color: var(--accent); }
.dialog-list {
  list-style: none; margin: 0; padding: 4px; overflow: auto; flex: 1 1 auto; min-height: 60px;
  background: var(--canvas); border: 1px solid var(--line); border-radius: 10px;
}
.dialog-list li { display: flex; align-items: center; gap: 8px; padding: 6px 8px; border-radius: 7px; }
.dialog-list li:hover { background: var(--soft); }
.dialog-list label { flex: 1; min-width: 0; display: flex; align-items: center; gap: 10px; cursor: pointer; }
.dialog-cards { flex: 1 1 auto; min-height: 80px; overflow: auto; display: flex; flex-direction: column; gap: 8px; }
.dialog-cards section { flex: none; padding: 10px 12px; background: var(--canvas); border: 1px solid var(--line); border-radius: 10px; }
.dialog-cards header { display: flex; align-items: center; gap: 8px; font-size: 14px; }
.dialog-cards header .item-size { margin-inline-start: auto; font-weight: 700; }
.dialog-cards p { margin: 4px 0 0; font-size: 12.5px; line-height: 1.5; overflow-wrap: anywhere; }
.dialog-cards ul { list-style: none; margin: 6px 0 0; padding: 0; }
.dialog-cards li { display: flex; align-items: flex-start; gap: 10px; padding: 5px 0; border-top: 1px solid var(--line); }
.dialog-cards small { display: block; font-size: 11.5px; }
.dialog-cards .btn.mini { margin-top: 6px; }
.card-level { font-size: 11.5px; font-weight: 600; color: var(--muted); }
.card-level.safe { color: var(--teal); }
.card-level.cost { color: var(--warm); }
.dialog-cards .card-error { color: var(--danger); }
.item-text { flex: 1; min-width: 0; overflow-wrap: anywhere; font-size: 13px; }
.item-detail { flex: none; font-size: 12px; }
.item-size { flex: none; font-size: 12.5px; font-variant-numeric: tabular-nums; min-width: 72px; text-align: right; }
.icon-btn { flex: none; display: inline-grid; place-items: center; width: 28px; height: 28px; padding: 0;
  border: 1px solid var(--line); border-radius: 7px; background: var(--panel); color: var(--muted); }
.icon-btn:hover:not(:disabled) { color: var(--accent); background: var(--soft); }
.folder-groups { display: flex; flex-direction: column; gap: 14px; overflow: auto; min-height: 0; }
.folder-groups section { display: flex; flex-direction: column; gap: 6px; }
.group-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.group-head p { margin: 2px 0 0; font-size: 12.5px; }
.folder-groups .dialog-list { min-height: 44px; max-height: 150px; }
footer { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding-top: 6px; }
footer .spacer { flex: 1; }
.btn.mini { display: inline-flex; align-items: center; gap: 5px; padding: 5px 10px; font-size: 12.5px; }
.btn.danger-fill { background: #e11d48; border-color: #be123c; box-shadow: 0 2px 5px #e11d4826; }
.btn.danger-fill:hover:not(:disabled) { background: #be123c; }
.dialog-fade-enter-active, .dialog-fade-leave-active { transition: opacity .15s ease; }
.dialog-fade-enter-from, .dialog-fade-leave-to { opacity: 0; }
</style>
