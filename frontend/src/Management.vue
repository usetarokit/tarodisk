<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import {
  ArrowDown, ArrowDownUp, ArrowUp, ChevronDown, ChevronLeft, ChevronRight, ChevronsDownUp, ChevronsUpDown,
  CircleHelp, ExternalLink, ListChecks,
  FileText, FolderOpen, FolderPlus, Gamepad2, HardDrive, History, Info, LayoutGrid, Package,
  RefreshCw, Search, ShieldCheck, Sparkles, Square, Trash2,
} from 'lucide-vue-next'
import AskAiButton from './AskAiButton.vue'
import { act, pending, t } from './bridge'

interface Point {
  id: string | null
  label: string
  valueText: string
  subtitle: string
  color: string
  tooltip: string
  ratio: number
  active: boolean
  rect?: [number, number, number, number]
}

interface Options {
  value: string
  options: { value: string; label: string }[]
}

interface Preset {
  id: string
  label: string
  detail: string
  active: boolean
}

interface Controls {
  admin?: boolean
  allCollapsed?: boolean
  hiddenCount?: number
  presets?: Preset[]
  showEmpty?: boolean
  canApply?: boolean
  canAskAi?: boolean
  canClear?: boolean
  canPreview?: boolean
  canReveal?: boolean
  canUninstall?: boolean
  days?: string
  drive?: Options
  filter?: Options
  group?: Options
  grouped?: boolean
  hideComfy?: boolean
  lookup?: boolean
  lookupLabel?: string
  note?: string
  platform?: Options
  query?: string
  scope?: string
  view?: Options
}

interface ManagementData {
  mode: string
  busy: boolean
  chart: { kind: 'stacked' | 'bars' | 'treemap'; title: string; summary: string; empty: string; highlight: number | null; points: Point[] } | null
  columns: { key: string; label: string; sortable: boolean }[]
  controls: Controls
  detail: string
  empty: string
  page: number
  pages: number
  pageLabel: string
  primary: string
  primaryAction: string
  rows: { id: string; tag: string; group: boolean; collapsed?: boolean; checked?: boolean; checkable?: boolean; mixed?: boolean; reason?: string; note?: string; ratio?: number; cells: string[] }[]
  selected: string
  sort: { key: string; descending: boolean }
  status: string
  summary: string
  timer: string
}

interface PreviewItem {
  id: string
  path: string
  size: string
  mtime: string
  isDir: boolean
}

interface PreviewData {
  focus: string
  totalFiles: number
  totalSize: string
  truncated: boolean
  items: PreviewItem[]
}

const props = defineProps<{ data: ManagementData; mode: string; busy: boolean }>()
const emit = defineEmits<{ navigate: [mode: string] }>()
const unavailable = computed(() => Boolean(props.data?.busy || pending.value))
const controls = computed<Controls>(() => props.data?.controls ?? {})
const chart = computed(() => props.data?.chart)
const checkable = computed(() => ['quick', 'projects', 'ai'].includes(props.mode))
const applyLabel = computed(() => ({ quick: 'quick.btn_clean', projects: 'projects.btn_delete', ai: 'ai.btn_remove' })[props.mode])
const emptyIcon = computed(() => ({ projects: FolderOpen, ai: Sparkles, games: Gamepad2, apps: Package, history: History })[props.mode] ?? HardDrive)
const query = ref('')
const days = ref('30')
const preview = ref<PreviewData | null>(null)
const previewLoading = ref(false)
const detailEl = ref<HTMLElement>()
const actionsEl = ref<HTMLElement>()
const askNotice = ref('')
const presetMenu = ref(false)
const presetEl = ref<HTMLElement>()
let askNoticeTimer = 0

const selectedRow = computed(() => props.data?.rows?.find(row => row.id === props.data?.selected))
const detailHeader = computed(() => {
  const row = selectedRow.value
  const cols = props.data?.columns ?? []
  const tag = row?.tag ?? ''
  const tone = tag === 'safe' ? 'green' : tag === 'cost' ? 'amber' : (tag === 'blocked' || tag === 'muted') ? 'muted' : 'info'
  if (!row || row.group || props.mode === 'history') {
    return { tone, badge: '', tag, title: '', size: '' }
  }
  const badgeIndex = cols.findIndex(col => ['level', 'state', 'idle'].includes(col.key))
  const sizeIndex = cols.findIndex(col => ['size', 'freed'].includes(col.key))
  return {
    tone,
    badge: badgeIndex >= 0 ? String(row.cells[badgeIndex] ?? '') : '',
    tag,
    title: String(row.cells[0] ?? ''),
    size: sizeIndex >= 0 ? String(row.cells[sizeIndex] ?? '') : '',
  }
})

watch([() => props.mode, () => props.data?.selected], () => {
  preview.value = null
  askNotice.value = ''
})
watch([() => props.mode, () => controls.value.query], ([, value]) => { query.value = value ?? '' }, { immediate: true })
watch([() => props.mode, () => controls.value.days], ([, value]) => { days.value = value ?? '30' }, { immediate: true })

const selects = computed(() => {
  const groups: Record<string, [keyof Controls, string][]> = {
    apps: [['filter', 'apps.label_show']],
    ai: [['filter', 'label.show'], ['group', 'kind.group_by']],
    games: [['platform', 'games.label_platform'], ['drive', 'games.label_drive'], ['view', 'games.label_chart']],
  }
  return (groups[props.mode] ?? []).flatMap(([key, label]) => {
    const select = controls.value[key]
    return select && typeof select === 'object' && !Array.isArray(select) ? [{ key, label, select }] : []
  })
})

function pickPreset(id: string) {
  presetMenu.value = false
  run('preset', id)
}

function closePresetMenu(event: Event) {
  if (presetMenu.value && !presetEl.value?.contains(event.target as Node)) presetMenu.value = false
}
document.addEventListener('pointerdown', closePresetMenu)

function nameClick(row: ManagementData['rows'][number]) {
  if (props.mode === 'quick' && row.group) run('collapse', row.id)
  else void selectRow(row.id)
}

function run(name: string, value?: unknown, key?: string) {
  if (pending.value) return
  void act(`management.${name}`, { mode: props.mode, value, key })
}

async function scrollDetailIntoView() {
  await nextTick()
  ;(actionsEl.value ?? detailEl.value)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
}

async function selectRow(id: string) {
  if (unavailable.value) return
  await act('management.select', { mode: props.mode, value: id })
  await scrollDetailIntoView()
}

async function loadPreview(scroll = true) {
  if (previewLoading.value) return
  previewLoading.value = true
  try {
    const result = await act('management.preview', { mode: props.mode })
    if (result && result.focus === props.data?.selected) {
      preview.value = result as PreviewData
      if (scroll) {
        await scrollDetailIntoView()
      }
    }
  } finally {
    previewLoading.value = false
  }
}

function fileName(path: string) {
  return path.slice(path.lastIndexOf('\\') + 1) || path
}

function folderOf(path: string) {
  return path.slice(0, Math.max(0, path.lastIndexOf('\\')))
}

function togglePreview() {
  if (preview.value) {
    preview.value = null
  } else {
    void loadPreview(true)
  }
}

async function toggleRow(row: ManagementData['rows'][number]) {
  if (pending.value) return
  const checking = !row.checked && !row.group
  await act('management.toggle', { mode: props.mode, value: row.id })
  if (checking && controls.value.canPreview) {
    await loadPreview(true)
  }
}

function showAskNotice(result: any) {
  if (!result?.notice) return
  askNotice.value = result.notice
  clearTimeout(askNoticeTimer)
  askNoticeTimer = window.setTimeout(() => { askNotice.value = '' }, 6000)
}

async function askAi(provider: string) {
  if (unavailable.value) return
  showAskNotice(await act('management.askAi', { mode: props.mode, provider }))
}

async function askAiPreview(id: string) {
  if (unavailable.value) return
  showAskNotice(await act('management.askAiPreview', { mode: props.mode, value: id }))
}

onUnmounted(() => {
  clearTimeout(askNoticeTimer)
  document.removeEventListener('pointerdown', closePresetMenu)
})

function start() {
  if (props.mode === 'projects') {
    const trimmed = days.value.trim()
    const parsed = Number(trimmed)
    if (!trimmed || !Number.isInteger(parsed) || parsed < 0) return
    run(props.data.primaryAction, parsed)
    return
  }
  run(props.data.primaryAction)
}

function pointStyle(point: Point) {
  if (!point.rect) return {}
  const [x, y, width, height] = point.rect
  return { left: `${x * 100}%`, top: `${y * 100}%`, width: `${width * 100}%`, height: `${height * 100}%`, '--tile': point.color }
}

function rowStyle(row: ManagementData['rows'][number]) {
  const ratio = row.ratio ?? 0
  if (row.group || ratio <= 0) return undefined
  const color = row.tag === 'safe' ? 'var(--bar-teal)' : row.tag === 'cost' ? 'var(--bar-warm)' : 'var(--bar-accent)'
  return { '--fill': `${(ratio * 100).toFixed(1)}%`, '--row-bar': color }
}
</script>

<template>
  <section v-if="data?.mode === mode" class="management">
    <div v-if="mode === 'projects' || selects.length || data.primary" class="panel manage-controls">
      <div class="manage-toolbar">
        <div class="manage-options">
          <template v-if="mode === 'projects'">
            <button class="btn" :disabled="unavailable" @click="run('scope', 'add')"><FolderPlus />{{ t('projects.btn_add_folder') }}</button>
            <button class="btn" :disabled="unavailable" @click="run('scope', 'one')"><FolderOpen />{{ t('projects.btn_one_folder') }}</button>
            <button class="btn" :disabled="unavailable" @click="run('scope', 'auto')"><LayoutGrid />{{ t('projects.btn_auto_scope') }}</button>
          </template>
          <label v-for="field in selects" :key="field.key" class="manage-field">
            <span>{{ t(field.label) }}</span>
            <select :value="field.select.value" :disabled="unavailable" @change="run('filter', ($event.target as HTMLSelectElement).value, field.key)">
              <option v-for="option in field.select.options" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
          </label>
          <form v-if="mode === 'apps'" class="manage-search" @submit.prevent="run('search', query)">
            <Search :size="16" aria-hidden="true" />
            <input v-model="query" type="search" :placeholder="t('btn.search')" :aria-label="t('btn.search')" :disabled="unavailable" @search="!query && run('search', '')" />
            <button class="btn" :disabled="unavailable" type="submit">{{ t('btn.search') }}</button>
          </form>
          <label v-if="mode === 'ai'" class="manage-choice">
            <input type="checkbox" :checked="controls.hideComfy" :disabled="unavailable" @change="run('hideComfy', ($event.target as HTMLInputElement).checked)" />
            {{ t('ai.hide_comfy') }}
          </label>
          <strong v-if="mode === 'history' && controls.canClear" class="manage-history"><History :size="17" />{{ data.summary }}</strong>
          <div v-if="mode === 'quick'" class="manage-safety muted">
            <span class="manage-status-chip safe">{{ t('level.safe') }}</span>
            <span class="manage-status-chip cost">{{ t('level.cost') }}</span>
            <span class="manage-status-chip">{{ t('level.info') }}</span>
            <span>{{ t('level.blocked_legend') }}</span>
          </div>
        </div>
        <div class="manage-tools">
          <button v-if="mode === 'quick' && !controls.admin" class="btn" :disabled="unavailable || busy" @click="run('admin')"><ShieldCheck />{{ t('quick.btn_admin') }}</button>
          <button v-if="mode === 'ai'" class="btn" @click="emit('navigate', 'models')"><ExternalLink />{{ t('mode.models.title') }}</button>
          <button v-if="mode === 'games'" class="btn" :disabled="unavailable || !controls.lookup" @click="run('lookup')"><Search />{{ controls.lookupLabel }}</button>
          <button v-if="mode === 'apps' && !controls.admin" class="btn" :disabled="unavailable || busy" @click="run('admin')"><ShieldCheck />{{ t('apps.btn_admin') }}</button>
          <button v-if="data.busy" class="btn" :disabled="pending" @click="run('stop')"><Square />{{ t('btn.stop') }}</button>
          <button v-else class="btn" :class="{ primary: mode !== 'history' }" :disabled="unavailable || (mode === 'history' && !controls.canClear)" @click="start">
            <component :is="mode === 'history' ? Trash2 : mode === 'projects' ? Search : RefreshCw" />{{ t(data.primary) }}
          </button>
        </div>
      </div>
      <div v-if="mode === 'projects'" class="manage-scope">
        <FolderOpen :size="17" /><strong>{{ t('projects.label_scope') }}</strong><span>{{ controls.scope }}</span>
      </div>
      <div v-if="mode === 'apps'" class="manage-scope"><Info :size="17" /><span>{{ controls.note }}</span></div>
    </div>

    <section v-if="chart" class="panel manage-chart">
      <div class="manage-chart-heading">
        <h2>{{ chart.title }}</h2>
        <button v-if="mode === 'ai' && controls.grouped" class="btn" :disabled="unavailable" @click="run('back')">{{ t('kind.back') }}</button>
        <span v-if="chart.summary" class="muted">{{ chart.summary }}</span>
      </div>
      <div v-if="!chart.points.length" class="manage-chart-empty muted">{{ chart.empty }}</div>
      <template v-else-if="chart.kind === 'stacked'">
        <div class="manage-stacked split-meter">
          <component :is="point.id === null ? 'span' : 'button'" v-for="(point,index) in chart.points" :key="index"
            :style="{width: point.ratio*100+'%', '--segment':point.color}" :aria-label="point.label"
            :data-tip="point.tooltip" :data-heading="point.label" :data-color="point.color"
            :disabled="point.id !== null && unavailable ? true : undefined" @click="point.id !== null && run('chart',point.id)">
            <b v-if="point.ratio>.12">{{(point.ratio*100).toFixed(1)}}%</b>
          </component>
        </div>
        <div v-if="chart.highlight !== null" class="manage-highlight" aria-hidden="true"><span :style="{ width: `${chart.highlight * 100}%` }" /></div>
        <div class="manage-legend">
          <component :is="point.id === null ? 'span' : 'button'" v-for="(point, index) in chart.points" :key="index"
            :data-tip="point.tooltip || point.subtitle || point.valueText" :data-heading="point.label" :data-color="point.color" :disabled="point.id !== null && unavailable ? true : undefined"
            :class="{ active: point.active }" @click="point.id !== null && run('chart', point.id)">
            <i :style="{ background: point.color }" />{{ point.label }}
          </component>
        </div>
      </template>
      <div v-else-if="chart.kind === 'treemap'" class="manage-treemap">
        <component :is="point.id === null ? 'div' : 'button'" v-for="(point, index) in chart.points" :key="index" class="manage-tile map-cell"
          :style="pointStyle(point)" :data-tip="point.tooltip || point.subtitle || point.valueText" :data-heading="point.label" :data-color="point.color" :aria-label="point.tooltip"
          :disabled="point.id !== null && unavailable ? true : undefined" @click="point.id !== null && run('chart', point.id)">
          <span v-if="point.rect && point.rect[2] >= 0.09 && point.rect[3] >= 0.15" class="manage-tile-copy map-caption">
            <strong>{{ point.label }}</strong><small v-if="point.rect[3] >= 0.26">{{ point.subtitle || point.valueText }}</small>
          </span>
        </component>
      </div>
      <div v-else class="manage-bars chart-bars">
        <component :is="point.id === null ? 'div' : 'button'" v-for="(point, index) in chart.points" :key="index" :data-tip="point.tooltip || point.subtitle || point.valueText" :data-heading="point.label" :data-color="point.color"
          :disabled="point.id !== null && unavailable ? true : undefined" @click="point.id !== null && run('chart', point.id)">
          <span>{{ point.label }}</span><i><i :style="{ width: `${point.ratio * 100}%`, backgroundColor: point.color }" /></i><strong>{{ point.valueText }}</strong>
        </component>
      </div>
    </section>

    <section class="panel manage-list" :aria-busy="Boolean(data.busy)">
      <div v-if="mode !== 'history'" class="manage-list-head">
        <strong>{{ data.summary }}</strong>
        <div v-if="checkable" class="manage-options">
          <form v-if="mode === 'projects'" class="manage-stale" @submit.prevent="run('stale', Number(days))">
            <label><span>{{ t('projects.label_over') }}</span><input v-model="days" type="number" min="0" max="999999" required :disabled="unavailable" /><span>{{ t('projects.label_stale_days') }}</span></label>
            <button type="submit" class="btn" :disabled="unavailable">{{ t('projects.btn_check_stale') }}</button>
          </form>
          <template v-if="mode === 'quick'">
            <label v-if="controls.hiddenCount || controls.showEmpty" class="manage-choice">
              <input type="checkbox" :checked="controls.showEmpty" :disabled="unavailable" @change="run('showEmpty', ($event.target as HTMLInputElement).checked)" />
              {{ t('quick.show_empty', { count: controls.hiddenCount ?? 0 }) }}
            </label>
            <button class="btn" :disabled="unavailable" @click="run('collapseAll', !controls.allCollapsed)">
              <component :is="controls.allCollapsed ? ChevronsUpDown : ChevronsDownUp" />{{ t(controls.allCollapsed ? 'quick.expand_all' : 'quick.collapse_all') }}
            </button>
            <div ref="presetEl" class="manage-menu">
              <button class="btn primary" :disabled="unavailable" aria-haspopup="menu" :aria-expanded="presetMenu" @click="presetMenu = !presetMenu">
                <ListChecks />{{ t('quick.pick') }}<ChevronDown />
              </button>
              <div v-if="presetMenu" class="manage-menu-list" role="menu">
                <button v-for="preset in controls.presets" :key="preset.id" type="button" role="menuitemradio" :aria-checked="preset.active"
                  :class="{ active: preset.active }" @click="pickPreset(preset.id)">
                  <strong>{{ preset.label }}</strong><span v-if="preset.detail" class="muted">{{ preset.detail }}</span>
                </button>
              </div>
            </div>
          </template>
          <template v-else>
            <button v-if="mode !== 'ai'" class="btn" :disabled="unavailable" @click="run('check', true)">{{ t('btn.select_all') }}</button>
            <button class="btn" :disabled="unavailable" @click="run('check', false)">{{ t('btn.clear_all') }}</button>
          </template>
        </div>
      </div>
      <div class="table-scroll" v-if="data.rows?.length">
        <table>
          <thead>
            <tr>
              <th v-if="checkable" class="manage-check"><span class="manage-sr-only">{{ t('btn.select_all') }}</span></th>
              <th v-for="column in data.columns" :key="column.key" :class="{ number: ['size', 'freed'].includes(column.key) }"
                :aria-sort="data.sort.key === column.key ? (data.sort.descending ? 'descending' : 'ascending') : undefined">
                <button v-if="column.sortable" type="button" :disabled="unavailable" @click="run('sort', column.key)">
                  {{ column.label }}<component :size="13" :is="data.sort.key !== column.key ? ArrowDownUp : data.sort.descending ? ArrowDown : ArrowUp" />
                </button>
                <template v-else>{{ column.label }}</template>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in data.rows" :key="row.id"
              :class="{ selected: row.id === data.selected, group: row.group, dimmed: row.tag === 'blocked' || row.tag === 'muted', 'has-fill': !row.group && (row.ratio ?? 0) > 0 }"
              :style="rowStyle(row)"
              @click="nameClick(row)">
              <td v-if="checkable" class="manage-check">
                <input v-if="row.checkable || (mode === 'quick' && !row.group && row.tag === 'blocked')" type="checkbox" :checked="row.checked" :indeterminate.prop="row.mixed"
                  :disabled="unavailable || !row.checkable" :aria-label="row.cells[0]" :data-tip="row.reason" @click.stop @change="toggleRow(row)" />
              </td>
              <td v-for="(cell, index) in row.cells" :key="index" :class="{ number: ['size', 'freed'].includes(data.columns[index]?.key), path: data.columns[index]?.key === 'path', where: data.columns[index]?.key === 'where', 'quick-item': mode === 'quick' && index === 0 }" :data-tip="String(cell ?? '')">
                <button v-if="index === 0" type="button" class="manage-row-name" :class="{ 'manage-group-name': mode === 'quick' && row.group }"
                  :aria-expanded="mode === 'quick' && row.group ? !row.collapsed : undefined" :disabled="unavailable" @click.stop="nameClick(row)">
                  <component :is="row.collapsed ? ChevronRight : ChevronDown" v-if="mode === 'quick' && row.group" :size="14" aria-hidden="true" />{{ cell }}
                </button>
                <p v-if="index === 0 && row.note" class="manage-row-note">{{ row.note }}</p>
                <span v-else-if="index > 0 && row.group && cell" class="muted">{{ cell }}</span>
                <span v-else-if="index > 0 && ['level', 'state', 'idle'].includes(data.columns[index]?.key) && cell" class="manage-status-chip" :class="row.tag">{{ cell }}</span>
                <template v-else-if="index > 0">{{ cell }}</template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else class="manage-empty"><component :is="emptyIcon" :size="27" /><p>{{ data.empty }}</p></div>
      <div v-if="mode !== 'quick' && data.rows?.length" class="manage-pagination">
        <span class="muted">{{ data.pageLabel }}</span>
        <div>
          <button class="btn" :disabled="unavailable || data.page <= 0" :aria-label="t('btn.prev_page')" @click="run('page', data.page - 1)"><ChevronLeft /></button>
          <button class="btn" :disabled="unavailable || data.page + 1 >= data.pages" :aria-label="t('btn.next_page')" @click="run('page', data.page + 1)"><ChevronRight /></button>
        </div>
      </div>
      <div v-if="data.detail || controls.canPreview || (mode === 'history' && data.rows?.length)" ref="detailEl" class="manage-detail" :class="`tone-${detailHeader.tone}`">
        <div class="manage-detail-head">
          <div class="manage-detail-copy">
            <div v-if="detailHeader.badge || detailHeader.title || detailHeader.size" class="manage-detail-titlebar">
              <span v-if="detailHeader.badge" class="manage-status-chip" :class="detailHeader.tag">{{ detailHeader.badge }}</span>
              <strong v-if="detailHeader.title">{{ detailHeader.title }}</strong>
              <span v-if="detailHeader.size" class="manage-detail-size">{{ detailHeader.size }}</span>
            </div>
            <div class="manage-detail-text">
              <Info :size="16" />
              <p>{{ data.detail || t('history.pick') }}</p>
            </div>
          </div>
          <button v-if="controls.canPreview" type="button" class="btn mini preview-toggle" :disabled="unavailable || previewLoading" @click="togglePreview">
            <FileText :size="14" />{{ t(preview ? 'manage.btn_hide_preview' : 'manage.btn_preview') }}
          </button>
        </div>
        <div v-if="preview" class="preview-box">
          <div class="preview-summary muted">
            <span>{{ t('manage.preview_summary', { count: preview.totalFiles, size: preview.totalSize }) }}</span>
            <span v-if="preview.truncated">{{ t('manage.preview_truncated', { shown: preview.items.length }) }}</span>
          </div>
          <div v-if="preview.items.length" class="preview-list">
            <div v-for="item in preview.items" :key="item.id" class="preview-row">
              <span class="preview-size">{{ item.size }}</span>
              <span class="preview-date muted">{{ item.mtime }}</span>
              <span class="preview-path"><strong>{{ fileName(item.path) }}</strong><small class="muted">{{ folderOf(item.path) }}</small></span>
              <span class="preview-actions">
                <button type="button" class="preview-open" :aria-label="t('btn.ask_ai')" :data-tip="t('btn.ask_ai')" @click="askAiPreview(item.id)">
                  <Sparkles :size="14" />
                </button>
                <button type="button" class="preview-open" :aria-label="t('btn.open_explorer')" :data-tip="t('btn.open_explorer')" @click="run('revealPreview', item.id)">
                  <FolderOpen :size="14" />
                </button>
              </span>
            </div>
          </div>
          <p v-else class="muted preview-empty">{{ t('manage.preview_empty') }}</p>
        </div>
      </div>
      <div v-if="mode !== 'history'" ref="actionsEl" class="manage-list-actions">
        <div class="manage-caption muted"><span v-if="data.status">{{ data.status }}</span><span v-if="data.timer">{{ data.timer }}</span></div>
        <div class="manage-tools">
          <AskAiButton align="right" :mini="false" :disabled="unavailable || !controls.canAskAi" @ask="askAi" />
          <button class="btn" :disabled="unavailable || !controls.canReveal" @click="run('reveal')"><FolderOpen />{{ t('btn.open_explorer') }}</button>
          <button v-if="mode === 'apps' || mode === 'games'" class="btn" :disabled="unavailable || (mode === 'games' && !controls.canUninstall)" @click="run('settings')"><ExternalLink />{{ t(mode === 'apps' ? 'apps.btn_settings' : 'games.btn_open_settings') }}</button>
          <button v-if="mode === 'games'" class="btn" :disabled="unavailable" @click="run('guide')"><CircleHelp />{{ t('games.btn_guide') }}</button>
          <button v-if="mode === 'apps' || mode === 'games'" class="btn" :disabled="unavailable || busy || !controls.canUninstall" @click="run('uninstall')"><Trash2 />{{ t(mode === 'apps' ? 'apps.btn_uninstall' : 'games.btn_uninstall') }}</button>
          <button v-if="applyLabel" class="btn primary" :disabled="unavailable || busy || !controls.canApply" @click="run('apply')"><Trash2 />{{ t(applyLabel) }}</button>
        </div>
      </div>
      <p v-if="askNotice" class="ask-notice" role="status">{{ askNotice }}</p>
      <div v-if="data.busy" class="manage-working" role="progressbar" :aria-label="data.status || t('label.loading')" />
    </section>
  </section>
</template>

<style scoped>
.management { display: grid; gap: 16px; min-width: 0; }
.manage-controls, .manage-chart { padding: 16px 18px; min-width: 0; }
.manage-toolbar, .manage-list-head, .manage-list-actions, .manage-chart-heading, .manage-pagination { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.manage-tools, .manage-options, .manage-field, .manage-choice, .manage-history, .manage-stale, .manage-stale label { display: flex; align-items: center; gap: 8px; }
.manage-tools, .manage-options, .manage-stale { flex-wrap: wrap; }
.manage-safety { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 11px; }
.manage-tools { margin-inline-start: auto; }
.management .btn { display: inline-flex; gap: 7px; align-items: center; }
.management .btn svg { width: 15px; height: 15px; flex: none; }
.manage-field, .manage-choice, .manage-stale label { font-size: 12px; color: var(--muted); font-weight: 600; }
.manage-history svg { color: var(--accent); flex: none; }
.manage-field select, .manage-search input, .manage-stale input { min-width: 0; max-width: 100%; height: 34px; border: 1px solid var(--line); background: var(--panel, white); border-radius: 7px; color: var(--ink); font: inherit; padding: 0 9px; }
.manage-search { display: flex; align-items: center; gap: 6px; color: var(--muted); }
.manage-search input { width: 140px; }
.manage-stale input { width: 63px; }
.manage-scope { display: flex; gap: 8px; align-items: flex-start; margin-top: 12px; color: var(--muted); font-size: 12px; word-break: break-word; }
.manage-scope svg { flex: none; color: var(--accent); }
.manage-chart-heading { margin-bottom: 12px; }
.manage-chart-heading h2 { font-size: 14px; line-height: 1.4; margin: 0; }
.manage-chart-heading > span, .manage-chart-empty { font-size: 12px; }
.manage-chart-empty { padding: 14px; border: 1px dashed var(--line); border-radius: 8px; }
.manage-highlight > span { display: block; }
.manage-highlight { margin-top: 5px; height: 4px; border-radius: 8px; background: var(--canvas); }
.manage-highlight > span { height: 100%; border-radius: 2px; background: var(--accent); }
.manage-legend { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.manage-legend > *, .manage-bars > * { color: var(--ink); background: none; border: 0; border-radius: 5px; text-align: start; font: inherit; font-size: 12px; }
.manage-legend > * { display: flex; align-items: center; gap: 5px; padding: 5px 7px; }
.manage-legend button:hover, .manage-legend .active, .manage-bars button:hover { background: var(--soft); }
.manage-legend i { width: 10px; height: 10px; border-radius: 50%; }
.manage-treemap { position: relative; min-width: 0; height: clamp(165px, 21vw, 275px); border-radius: 12px; overflow: hidden; background: var(--panel); }
.manage-tile { position: absolute; container-type: size; }
.manage-tile-copy > * { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.manage-bars { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 16px; }
.manage-bars > * { display: grid; grid-template-columns: minmax(0, 1fr) minmax(35px, .65fr) minmax(58px, auto); align-items: center; gap: 12px; padding: 7px 9px; }
.manage-bars span { white-space: nowrap; text-overflow: ellipsis; overflow: hidden; }
.manage-bars i { height: 10px; border-radius: 3px; display: block; background: var(--soft); }
.manage-bars strong { font-size: 11px; text-align: end; }
.manage-list { min-width: 0; overflow-x: clip; overflow-y: visible; }
.manage-list-head, .manage-list-actions, .manage-pagination { padding: 12px 16px; font-size: 12px; }
.manage-list-head { min-height: 52px; }
.manage-list-head strong { flex: 1 0 140px; }
.manage-list-head + .table-scroll { border-top: 1px solid var(--line); }
.table-scroll { max-block-size: clamp(210px, 42vh, 410px); overflow: auto; }
.management table { width: 100%; border-collapse: collapse; text-align: start; font-size: 12px; }
.management thead { position: sticky; z-index: 1; top: 0; }
.management th { background: var(--soft); color: var(--muted); font-weight: 600; text-align: start; white-space: nowrap; }
.management th, .management td { padding: 9px 12px; vertical-align: middle; }
.management th button, .manage-row-name { color: inherit; border: 0; background: none; font: inherit; padding: 0; text-align: start; }
.management th button { display: inline-flex; align-items: center; gap: 5px; }
.management th[aria-sort] button { color: var(--accent); }
.management td { border-bottom: 1px solid var(--line); }
.management tr:last-child td { border-bottom: 0; }
.management tbody tr.has-fill {
  background-image: linear-gradient(
    90deg,
    color-mix(in srgb, var(--row-bar, var(--bar-accent)) 14%, transparent) 0%,
    color-mix(in srgb, var(--row-bar, var(--bar-accent)) 7%, transparent) var(--fill, 0%),
    transparent var(--fill, 0%)
  );
}
:global([data-theme='dark']) .management tbody tr.has-fill {
  background-image: linear-gradient(
    90deg,
    color-mix(in srgb, var(--row-bar, var(--bar-accent)) 22%, transparent) 0%,
    color-mix(in srgb, var(--row-bar, var(--bar-accent)) 12%, transparent) var(--fill, 0%),
    transparent var(--fill, 0%)
  );
}
.management tr.selected td { background: color-mix(in srgb, var(--accent) 16%, transparent); }
.management tr:not(.selected):not(.group):hover td { background: color-mix(in srgb, var(--accent) 8%, transparent); }
.management tr.group td { background: color-mix(in srgb, var(--accent) 9%, var(--panel)); font-weight: 700; }
.management tr.dimmed td { color: var(--muted); }
.management th.number, .management td.number { text-align: end; white-space: nowrap; font-variant-numeric: tabular-nums; }
.management td.path { min-width: 220px; max-width: clamp(300px, 46vw, 740px); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: var(--muted); }
.management .manage-check { width: 35px; padding-inline: 13px 0; }
.management input[type='checkbox'] { accent-color: var(--accent); margin: 0; width: 15px; height: 15px; vertical-align: middle; }
.manage-row-name { min-width: 90px; max-width: clamp(130px, 18vw, 240px); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: block; font-weight: 650; }
.management td.quick-item { min-width: 260px; }
.management td.quick-item .manage-row-name { max-width: none; white-space: normal; overflow: visible; font-size: 13px; }
.manage-row-note { margin: 3px 0 0; color: var(--muted); font-size: 12px; line-height: 1.5; font-weight: 400; }
.management .manage-status-chip { white-space: nowrap; }
.management td.where { width: 32%; min-width: 200px; white-space: pre-line; overflow-wrap: anywhere; line-height: 1.5; color: var(--muted); }
.manage-row-name:hover { color: var(--accent); }
.manage-group-name { display: inline-flex; align-items: center; gap: 5px; max-width: none; }
.manage-menu { position: relative; }
.manage-menu .btn svg:last-child { width: 13px; height: 13px; }
.manage-menu-list { position: absolute; z-index: 5; inset-inline-end: 0; top: calc(100% + 4px); min-width: 250px; display: grid; padding: 5px;
  background: var(--panel); border: 1px solid var(--line); border-radius: 9px; box-shadow: 0 8px 24px rgb(0 0 0 / .14); }
.manage-menu-list button { display: grid; gap: 2px; text-align: start; padding: 8px 10px; border: 0; border-radius: 6px; background: none; color: var(--ink); font: inherit; font-size: 12px; }
.manage-menu-list button:hover, .manage-menu-list button:focus-visible { background: var(--soft); }
.manage-menu-list button.active { background: color-mix(in srgb, var(--accent) 12%, transparent); }
.manage-menu-list span { font-size: 11px; }
.manage-status-chip { display: inline-block; font-size: 11px; font-weight: 600; padding: 2px 6px; border-radius: 4px; color: var(--muted); background: var(--soft); }
.manage-status-chip.safe { color: #047857; background: #ecfdf5; }
.manage-status-chip.cost { color: #b45309; background: #fffbeb; }
:global([data-theme='dark']) .manage-status-chip.safe { color: #6ee7b7; background: #064e3b88; }
:global([data-theme='dark']) .manage-status-chip.cost { color: #fcd34d; background: #78350f88; }
.manage-pagination { border-top: 1px solid var(--line); }
.manage-pagination .btn { min-width: 32px; padding: 4px; justify-content: center; margin-inline-start: 5px; }
.manage-detail { --card-tone: var(--accent); display: grid; gap: 10px; font-size: 13px; margin: 10px 16px 4px; border-radius: 10px; border: 1px solid color-mix(in srgb, var(--card-tone) 26%, var(--line)); border-inline-start: 4px solid var(--card-tone); padding: 12px 14px; background: color-mix(in srgb, var(--card-tone) 7%, var(--panel)); user-select: text; }
:global([data-theme='dark']) .manage-detail { background: color-mix(in srgb, var(--card-tone) 12%, var(--panel)); }
.manage-detail.tone-green { --card-tone: var(--teal); }
.manage-detail.tone-amber { --card-tone: var(--warm); }
.manage-detail.tone-muted { --card-tone: var(--muted); }
.manage-detail.tone-info { --card-tone: var(--accent); }
.manage-detail-head { display: flex; gap: 12px; align-items: flex-start; }
.manage-detail-copy { flex: 1; min-width: 0; display: grid; gap: 6px; }
.manage-detail-titlebar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.manage-detail-titlebar strong { font-size: 13.5px; color: var(--ink); line-height: 1.35; }
.manage-detail-size { margin-inline-start: auto; font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
.manage-detail-text { display: flex; gap: 8px; align-items: flex-start; }
.manage-detail-text > svg { color: var(--card-tone); flex: none; margin-top: 3px; }
.manage-detail-text p { margin: 0; flex: 1; color: var(--ink); white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.55; }
.preview-toggle { flex: none; padding: 5px 10px; font-size: 12px; }
.preview-box { display: grid; gap: 8px; padding-top: 8px; border-top: 1px solid var(--line); }
.preview-summary { display: flex; gap: 6px; flex-wrap: wrap; font-size: 11px; }
.preview-list { max-height: 210px; overflow-y: auto; display: grid; gap: 4px; padding-inline-end: 4px; }
.preview-row { display: grid; grid-template-columns: 78px 82px minmax(0, 1fr) auto; gap: 10px; align-items: center; padding: 5px 8px; border-radius: 6px; background: var(--panel); border: 1px solid var(--line); }
.preview-actions { display: inline-flex; gap: 4px; }
.preview-size { text-align: end; font-variant-numeric: tabular-nums; font-weight: 600; white-space: nowrap; }
.preview-date { font-variant-numeric: tabular-nums; white-space: nowrap; }
.preview-path { overflow-wrap: anywhere; line-height: 1.4; }
.preview-path strong, .preview-path small { display: block; }
.preview-path small { font-size: 11px; }
.preview-open { display: inline-grid; place-items: center; width: 24px; height: 24px; border: 1px solid var(--line); border-radius: 5px; background: transparent; color: var(--muted); padding: 0; }
.preview-open:hover { color: var(--accent); border-color: var(--accent); }
.preview-empty { margin: 0; font-size: 12px; }
.ask-notice { margin: 0 16px 10px; color: var(--accent); font-size: 12px; }
.manage-list-actions { border-top: 1px solid var(--line); }
.manage-working { height: 3px; background: var(--soft); overflow: hidden; }
.manage-working::after { content: ''; display: block; width: 32%; height: 100%; background: var(--accent); animation: manage-slide 1.6s ease-in-out infinite alternate; }
@keyframes manage-slide { from { transform: translateX(-100%); } to { transform: translateX(315%); } }
@media (prefers-reduced-motion: reduce) { .manage-working::after { animation: none; } }
.manage-caption { display: flex; gap: 7px; flex-wrap: wrap; white-space: pre-wrap; overflow-wrap: anywhere; }
.manage-empty { display: grid; place-items: center; gap: 8px; padding: 46px 14px; color: var(--muted); text-align: center; }
.manage-empty svg { color: var(--accent); }
.manage-empty p { margin: 0; font-size: 13px; }
.management button:not(:disabled) { cursor: pointer; }
.management button:focus-visible, .management input:focus-visible, .management select:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.manage-sr-only { position: absolute; clip-path: inset(50%); width: 1px; height: 1px; overflow: hidden; white-space: nowrap; }
@media (max-width: 760px) {
  .manage-bars { grid-template-columns: minmax(0, 1fr); }
  .manage-tools { margin-inline-start: 0; }
  .manage-list-head { align-items: flex-start; }
  .manage-toolbar, .manage-list-actions { align-items: flex-start; }
  .manage-controls, .manage-chart { padding: 13px; }
}
</style>
