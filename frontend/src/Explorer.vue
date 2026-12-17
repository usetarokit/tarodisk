<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import {
  ArrowDown, ArrowDownUp, ArrowUp, ChevronDown, ChevronLeft, ChevronRight, CircleAlert,
  Copy, Database, Download, File, Files, Folder, FolderOpen, HardDrive,
  ListFilter, Play, RefreshCw, Search, ShieldCheck, Square, Trash2, X, Zap,
} from 'lucide-vue-next'
import AskAiButton from './AskAiButton.vue'
import { act, pretty, t } from './bridge'

const props = defineProps<{ data: any; mode: string; busy: boolean }>()
const emit = defineEmits<{ navigate: [mode: string] }>()

type Option = { id: string | number; label: string }
type Row = {
  id: string
  display: Record<string, string | number | null>
  tone?: string
  value: number
  share: number
  path: string
  reason: string
  keep: string
  newer: string
  workflows: string
  reveal: boolean
  recycle: boolean
  tickable: boolean
  ticked: boolean
  memory: boolean
}
type Tile = {
  id?: string
  reveal?: string
  files?: string
  browse?: string
  label: string
  title?: string
  value?: number
  delta?: number
  value_text?: string
  tooltip?: string
  path?: string
  subtitle?: string
  note?: string
  caption?: string
  active?: boolean
  color?: string
  rect?: number[]
}
type Drive = Omit<Tile, 'value'> & {
  id: string
  open: boolean
  toggles: boolean
  total: number
  used: number
  scanned: number
  right: string
  tiles: Tile[]
  narrowTiles: Tile[]
}

const metricKeys = ['card.scanned_files', 'card.total_size', 'card.deletable', 'card.duplicates']
const metricIcons = [Files, Database, ShieldCheck, Copy]
const numeric = new Set(['size', 'count', 'share', 'disk_pct', 'disk_total', 'disk_used',
  'disk_free', 'reclaim', 'delta', 'previous', 'estimate', 'rank', 'refs'])
const scope = ref('all')
const query = ref('')
const threshold = ref('')
const target = ref('')
const volume = ref('')
// Ticks and the clicked row are separate: clicking a row only moves the focus, so a stray
// click never clears the ticks. Actions use the ticked rows, or the clicked row when none.
const selected = ref<string[]>([])
const focusId = ref('')
const detailText = ref('')
const askNotice = ref('')
let askNoticeTimer = 0
const references = ref<HTMLDialogElement>()
const context = ref<{ tile: Tile; x: number; y: number }>()
const largeMap = ref(false)
const tableScroll = ref<HTMLDivElement>()
const footerEl = ref<HTMLElement>()
const detailEl = ref<HTMLElement>()
const mode = computed(() => props.data?.mode || props.mode)
const inputMode = computed(() => ['old', 'large', 'dupes'].includes(mode.value))
const verdictMode = computed(() => ['all', 'large', 'old', 'dupes', 'downloads'].includes(mode.value))
const working = computed(() => !!props.data?.job)
const mft = computed<string[]>(() => props.data?.mft ?? [])
const metrics = computed<{ value: string; ratio: number }[]>(() => props.data?.metrics ?? [])
const trail = computed<{ label: string; id: string | null }[]>(() => props.data?.trail ?? [])
const rows = computed<Row[]>(() => props.data?.rows ?? [])
const maxRowValue = computed(() => Math.max(0, ...rows.value.map(row => row.value || 0)))
const tickedRows = computed(() => rows.value.filter(row => selected.value.includes(row.id)))
const focusRow = computed(() => rows.value.find(row => row.id === focusId.value))
const activeRows = computed(() => tickedRows.value.length ? tickedRows.value : focusRow.value ? [focusRow.value] : [])
const active = computed(() => focusRow.value ?? (tickedRows.value.length === 1 ? tickedRows.value[0] : undefined))
const chart = computed(() => props.data?.chart)
const chartItems = computed<Tile[]>(() => chart.value?.items ?? [])
const chartMax = computed(() => Math.max(1, ...chartItems.value.map(item => Math.abs(item.delta ?? item.value ?? 0))))
const stackSize = computed(() => Math.max(1, chart.value?.total ?? 0,
  chartItems.value.reduce((total, item) => total + (item.value ?? 0), 0)))
const maps = computed(() => {
  if (chart.value?.kind === 'drives') {
    return (chart.value.drives as Drive[]).map(drive => ({
      id: drive.id, drive, items: drive.open ? drive.tiles : [], narrow: drive.narrowTiles,
    }))
  }
  return chart.value?.kind === 'treemap'
    ? [{ id: 'main', drive: undefined, items: chartItems.value, narrow: (chart.value.narrowItems ?? []) as Tile[] }]
    : []
})
const detailCard = computed(() => {
  if (!focusRow.value && tickedRows.value.length > 1) {
    return {
      tone: 'info',
      badge: '',
      title: t('detail.multi_selected', {
        count: activeRows.value.length,
        size: pretty(activeRows.value.reduce((total, row) => total + row.value, 0)),
      }),
      meta: '',
      body: '',
      notes: [] as string[],
      path: '',
    }
  }
  const row = active.value
  if (!row) return null
  const badge = String(row.display.advice || row.display.status || '')
  const title = String(row.display.what || row.display.name || row.display.path || '')
  const name = row.display.name ? String(row.display.name) : ''
  const size = row.display.size ? String(row.display.size) : ''
  const meta = [name && name !== title ? name : '', size].filter(Boolean).join(' · ')
  const body = detailText.value || row.reason || ''
  const notes = [
    row.keep && t('detail.keep', { path: row.keep }),
    row.newer && t('detail.newer_model', { path: row.newer }),
  ].filter(Boolean) as string[]
  const path = row.path || ''
  if (!badge && !title && !body && !notes.length && !path) return null
  return { tone: row.tone || 'info', badge, title, meta, body, notes, path }
})

watch(() => props.data?.scope, value => { if (value != null) scope.value = value }, { immediate: true })
watch([selected, focusId], () => {
  askNotice.value = ''
})
watch([mode, () => props.data?.query], ([, value]) => { query.value = value ?? '' }, { immediate: true })
watch([mode, () => props.data?.threshold], ([, value]) => { threshold.value = value ?? '' }, { immediate: true })
watch(() => props.data?.planVolume, value => { volume.value = value ?? '' }, { immediate: true })
watch(() => props.data?.target, value => { target.value = value ?? '' }, { immediate: true })
watch([mode, () => props.data?.page, () => props.data?.tableKey?.[0]], () => {
  selected.value = []
  focusId.value = ''
  detailText.value = ''
  if (tableScroll.value) tableScroll.value.scrollTop = 0
})
watch(() => props.data?.revision, () => { context.value = undefined })
watch(active, row => {
  if (!row?.workflows) references.value?.close()
})
onUnmounted(() => {
  clearTimeout(askNoticeTimer)
})
watch(() => props.data?.focusedRow, id => {
  if (!id) return
  focusId.value = id
  detailText.value = ''
  requestAnimationFrame(() => {
    const scroll = tableScroll.value
    const row = scroll?.querySelector<HTMLElement>(`[data-row="${CSS.escape(id)}"]`)
    if (scroll && row) {
      const offset = row.offsetTop - scroll.scrollTop
      if (offset < 32 || offset + row.offsetHeight > scroll.clientHeight) scroll.scrollTop = row.offsetTop - 32
    }
    void scrollDetailIntoView()
  })
})

async function invoke(action: string, args: Record<string, unknown> = {}) {
  const result = await act(`explorer.${action}`, args)
  return result
}

function setScope(event: Event) {
  const next = (event.target as HTMLSelectElement).value
  scope.value = next
  return invoke('scope', { scope: next })
}

function filter(extra: Record<string, unknown> = {}) {
  return invoke('filter', { search: query.value, threshold: threshold.value, ...extra })
}

function applyThreshold() {
  if (mode.value === 'dupes') return invoke('compare', { threshold: threshold.value })
  return filter()
}

function targetAction(id?: string) {
  context.value = undefined
  if (id !== undefined) return invoke('target', { id, revision: props.data?.revision })
}

function setContext(event: MouseEvent, tile: Tile) {
  if (!tile.browse && !tile.files && !tile.reveal) return
  event.preventDefault()
  context.value = {
    tile,
    x: Math.max(8, Math.min(event.clientX, window.innerWidth - 234)),
    y: Math.max(8, Math.min(event.clientY, window.innerHeight - 140)),
  }
}

async function scrollDetailIntoView() {
  await nextTick()
  ;(detailEl.value ?? footerEl.value)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
}

function tickRow(row: Row) {
  if (!props.data?.supportsMulti) return
  selected.value = selected.value.includes(row.id)
    ? selected.value.filter(id => id !== row.id)
    : [...selected.value, row.id]
}

// A click focuses the row; Ctrl/Shift+click or the checkbox ticks it.
async function selectRow(row: Row, tick = false) {
  if (tick && props.data?.supportsMulti) tickRow(row)
  if (focusId.value === row.id && !tick) return
  focusId.value = row.id
  detailText.value = ''
  void scrollDetailIntoView()
  if (row.memory) {
    const result = await invoke('memoryInfo', { ids: [row.id] })
    if (focusId.value === row.id) {
      detailText.value = result?.detail ?? ''
      if (detailText.value) void scrollDetailIntoView()
    }
  }
}

function selectAll() {
  selected.value = selected.value.length === rows.value.length ? [] : rows.value.map(row => row.id)
  detailText.value = ''
}

function rowAction(action: string, ids = activeRows.value.map(row => row.id)) {
  return invoke(action, { ids })
}

async function askAi(provider: string) {
  const row = active.value
  if (!row) return
  const result = await invoke('askAi', { ids: [row.id], provider })
  if (result?.notice) {
    askNotice.value = result.notice
    clearTimeout(askNoticeTimer)
    askNoticeTimer = window.setTimeout(() => { askNotice.value = '' }, 6000)
  }
}

function ratio(value: number | null | undefined) {
  return `${Math.max(0, Math.min(100, (value ?? 0) * 100))}%`
}

function tileGeometry(item: Tile, narrow: Tile[]) {
  const bounds = item.rect ?? [0, 0, 0, 0]
  const smaller = narrow.find(tile => tile.id === item.id && tile.label === item.label)?.rect ?? bounds
  return {
    '--x': `${bounds[0]}%`, '--y': `${bounds[1]}%`, '--w': `${bounds[2]}%`, '--h': `${bounds[3]}%`,
    '--nx': `${smaller[0]}%`, '--ny': `${smaller[1]}%`, '--nw': `${smaller[2]}%`, '--nh': `${smaller[3]}%`,
    '--tile': item.color ?? 'var(--accent)',
  }
}

function rowFill(row: Row): number {
  if (row.display.disk_pct != null) return Math.max(0, Math.min(1, Number(row.display.disk_pct)))
  if (['overview', 'types', 'age'].includes(mode.value) && row.share > 0) return Math.max(0, Math.min(1, row.share))
  if (row.value > 0 && maxRowValue.value > 0) return Math.min(0.92, (row.value / maxRowValue.value) * 0.92)
  return 0
}

function rowStyle(row: Row) {
  const fill = rowFill(row)
  if (fill <= 0) return undefined
  const color = row.tone === 'green' ? 'var(--bar-teal)'
    : row.tone === 'amber' ? 'var(--bar-warm)'
    : row.tone === 'red' ? 'var(--bar-danger)'
    : 'var(--bar-accent)'
  return { '--fill': `${(fill * 100).toFixed(1)}%`, '--row-bar': color }
}
</script>

<template>
  <div v-if="data" class="explorer" @click="context = undefined" @keydown.esc="context = undefined">
    <section class="panel scan-controls">
      <div class="scan-first">
        <label class="field scope">
          <span>{{ t('scope.label') }}</span>
          <select :value="scope" :disabled="working || busy" @change="setScope">
            <option v-for="item in data.scopes as Option[]" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </label>
        <button class="btn" :disabled="working || busy" @click="invoke('chooseFolder')">
          <FolderOpen :size="16" /> {{ t('scope.choose_folder') }}
        </button>
        <button v-if="!working" class="btn primary" :disabled="busy" @click="invoke('scan')">
          <Play :size="16" /> {{ t('btn.start_scan') }}
        </button>
        <button v-else class="btn stop" :disabled="!data.canStop" @click="invoke('stop')">
          <Square :size="14" /> {{ t('btn.stop') }}
        </button>
        <label class="fast">
          <input type="checkbox" :checked="data.fast" :disabled="working || busy"
            @change="invoke('fast', { value: ($event.target as HTMLInputElement).checked })">
          {{ t('scope.fast_scan') }}
        </label>
      </div>
      <div class="scan-meta">
        <span class="scope-info" :data-tip="data.scopeInfo">{{ data.scopeInfo }}</span>
        <span v-for="(chip, index) in mft" :key="chip" class="scan-chip" :class="{ hint: index > 0 }">{{ chip }}</span>
        <button v-if="data.fast && !data.admin" class="inline-link" :disabled="working || busy"
          @click="invoke('elevate')"><Zap :size="13" /> {{ t('admin.relaunch') }}</button>
      </div>
      <div v-if="data.status" class="scan-status" :class="{ running: working }" role="status">
        <span v-if="working" class="status-dot"></span>
        <span>{{ data.status }}</span>
      </div>
      <div v-if="working" class="progress-track" role="progressbar" :aria-label="data.status"><i></i></div>
    </section>

    <div v-if="metrics.length" class="explorer-metrics">
      <div v-for="(metric, index) in metrics" :key="metricKeys[index]" class="panel explorer-metric"
        :class="`metric-${index}`">
        <component :is="metricIcons[index]" :size="18" class="metric-icon" />
        <div><span>{{ t(metricKeys[index]!) }}</span><strong>{{ metric.value }}</strong></div>
        <small v-if="metric.ratio > 0" class="metric-rule"><i :style="{ width: ratio(metric.ratio) }"></i></small>
      </div>
    </div>

    <section v-if="data.nextSteps" class="panel next-steps">
      <strong>{{ t('next_steps.title') }}</strong>
      <div class="flow">
        <button v-for="destination in ['plan', 'large', 'dupes', 'dashboard']" :key="destination"
          class="btn mini" @click="emit('navigate', destination)">{{ t(`next_steps.${destination}`) }}</button>
      </div>
      <button class="icon-action" :aria-label="t('btn.close')" @click="invoke('dismissNextSteps')"><X :size="16" /></button>
    </section>

    <div v-if="trail.length" class="breadcrumbs">
      <button class="btn mini" @click="invoke('up')"><ChevronLeft :size="15" /> {{ t('btn.up_level').replace(/^↑\s*/, '') }}</button>
      <template v-for="(crumb, index) in trail" :key="index">
        <ChevronRight v-if="index > 0" :size="15" aria-hidden="true" />
        <button v-if="crumb.id !== null && index < trail.length - 1" class="inline-link"
          @click="targetAction(crumb.id)">{{ crumb.label }}</button>
        <strong v-else :data-tip="crumb.label">{{ crumb.label }}</strong>
      </template>
      <button v-if="data.folderFiles" class="btn mini folder-files" @click="invoke('folderFiles')">
        <Files :size="15" /> {{ t('btn.view_folder_files') }}
      </button>
    </div>

    <section v-if="chart && (chart.kind !== 'treemap' || data.scanReady || data.preview || mode === 'models')"
      class="panel explorer-chart">
      <header v-if="chart.title" class="panel-title">
        <h2>{{ chart.title }}</h2>
        <span v-if="chart.right" class="chart-right">{{ chart.right }}</span>
        <button v-if="chart.expandable && chartItems.length" class="btn mini"
          @click="largeMap = !largeMap">{{ t(largeMap ? 'chart.collapse' : 'chart.expand') }}</button>
      </header>
      <template v-if="maps.length">
        <div v-for="section in maps" :key="section.id" class="map-section">
          <button v-if="section.drive" class="drive-heading"
            :aria-expanded="section.drive.toggles ? section.drive.open : undefined"
            @click="targetAction(section.drive.id)" @contextmenu="setContext($event, section.drive)">
            <span class="drive-name"><HardDrive :size="18" /> {{ section.drive.label }}</span>
            <span class="drive-stats">{{ section.drive.right }}</span>
            <component :is="section.drive.toggles && section.drive.open ? ChevronDown : ChevronRight" :size="17" />
          </button>
          <div v-if="section.drive" class="drive-meter">
            <i class="used" :style="{ width: ratio(section.drive.used / section.drive.total) }"></i>
            <i class="scanned" :style="{ width: ratio(section.drive.scanned / section.drive.total) }"></i>
          </div>
          <div v-if="section.items.length" class="treemap" :class="{ expanded: largeMap, 'drive-map': section.drive }">
            <component :is="tile.id === undefined || tile.id === null ? 'div' : 'button'"
              v-for="(tile, index) in section.items" :key="index" class="tile map-cell"
              :style="tileGeometry(tile, section.narrow)" :data-tip="tile.tooltip || tile.subtitle || tile.label" :data-heading="tile.label" :data-path="tile.path" :data-color="tile.color" :aria-label="tile.label"
              @click="targetAction(tile.id ?? undefined)" @contextmenu="setContext($event, tile)">
              <span class="tile-copy map-caption"><strong>{{ tile.label }}</strong><small v-if="tile.subtitle">{{ tile.subtitle }}</small></span>
            </component>
          </div>
        </div>
        <ul v-if="chart.kind === 'drives'" class="legend">
          <li v-for="name in ['scanned', 'other', 'free']" :key="name">
            <i :class="name"></i>{{ t(`chart.legend_${name}`) }}
          </li>
        </ul>
        <p v-else-if="!chartItems.length" class="empty-chart">{{ chart.empty }}</p>
      </template>
      <template v-else-if="chartItems.length && ['stacked', 'gauge'].includes(chart.kind)">
        <div class="stack split-meter">
          <component :is="item.id == null ? 'span' : 'button'" v-for="(item, index) in chartItems" :key="item.id ?? `${item.label}-${index}`"
            class="segment" :style="{ '--segment': item.color, width: ratio((item.value ?? 0) / stackSize) }"
            :data-tip="item.tooltip || item.value_text || item.label" :data-heading="item.label" :data-color="item.color" :aria-label="item.label" @click="targetAction(item.id ?? undefined)"></component>
        </div>
        <ul class="legend">
          <li v-for="(item, index) in chartItems" :key="item.id ?? `${item.label}-${index}`">
            <component :is="item.id == null ? 'span' : 'button'" class="legend-label"
              :class="{ chosen: item.active }" :data-tip="item.tooltip || item.value_text || item.label" :data-heading="item.label" :data-color="item.color" @click="targetAction(item.id ?? undefined)">
              <i :style="{ background: item.color }"></i>{{ item.label }}
            </component>
          </li>
        </ul>
      </template>
      <div v-else-if="chartItems.length" class="bars chart-bars">
        <component :is="item.id == null ? 'div' : 'button'" v-for="(item, index) in chartItems" :key="item.id ?? `${item.label}-${index}`"
          class="chart-row" :data-tip="item.tooltip || item.value_text || item.label" :data-heading="item.label" :data-color="item.color" @click="targetAction(item.id ?? undefined)">
          <span class="bar-label">{{ item.label }}</span>
          <span class="bar-track" :class="{ diverging: chart.kind === 'diverging' }">
            <i :class="{ negative: (item.delta ?? 0) < 0, positive: chart.kind === 'diverging' && (item.delta ?? 0) >= 0 }"
              :style="{ width: ratio(Math.abs(item.delta ?? item.value ?? 0) / chartMax / (chart.kind === 'diverging' ? 2 : 1)),
                backgroundColor: item.color }"></i>
          </span>
          <strong>{{ item.value_text }}</strong>
        </component>
      </div>
      <p v-else class="empty-chart">{{ chart.empty }}</p>
    </section>

    <section class="panel explorer-results">
      <div class="results-top">
        <form class="flow" @submit.prevent="filter()">
          <label class="search">
            <Search :size="17" />
            <input v-model="query" :aria-label="t('btn.search')" :placeholder="t('btn.search')" type="search">
          </label>
          <button class="btn" type="submit">{{ t('btn.search') }}</button>
          <label v-if="inputMode" class="field number">
            <span>{{ t(mode === 'old' ? 'label.min_days' : 'label.min_gb') }}</span>
            <input v-model="threshold" :inputmode="mode === 'old' ? 'numeric' : 'decimal'"
              @keydown.enter.prevent="applyThreshold">
          </label>
          <button v-if="inputMode && mode !== 'dupes'" type="submit" class="btn">{{ t('btn.apply') }}</button>
          <button v-if="mode === 'dupes'" type="button" class="btn primary" :disabled="working || !data.scanReady"
            @click="applyThreshold">{{ t('btn.compare_content') }}</button>
          <label v-if="verdictMode" class="field filter">
            <span>{{ t('label.show') }}</span>
            <select :value="data.verdict" @change="filter({ verdict: ($event.target as HTMLSelectElement).value })">
              <option v-for="option in data.verdicts as Option[]" :key="option.id" :value="option.id">{{ option.label }}</option>
            </select>
          </label>
        </form>
        <button class="btn csv" :disabled="working || (mode !== 'models' && !data.scanReady)" @click="invoke('export')">
          <Download :size="16" /> {{ t('btn.export_csv') }}
        </button>
      </div>

      <div v-if="mode === 'growth'" class="criteria flow">
        <label class="field">
          <span>{{ t('label.baseline') }}</span>
          <select :value="data.baselines?.length ? data.baseline : ''"
            :disabled="working || data.partial || !data.baselines?.length"
            @change="invoke('baseline', { index: Number(($event.target as HTMLSelectElement).value) })">
            <option v-if="!data.baselines?.length" value="">{{ t('growth.no_baselines') }}</option>
            <option v-for="option in data.baselines as Option[]" :key="option.id" :value="option.id">{{ option.label }}</option>
          </select>
        </label>
        <button class="btn" :disabled="working || !data.scanReady || data.partial" @click="invoke('exportBaseline')">
          {{ t('btn.export_baseline') }}
        </button>
        <button class="btn" :disabled="working || !data.scanReady || data.partial" @click="invoke('importBaseline')">
          {{ t('btn.import_baseline') }}
        </button>
      </div>
      <form v-if="mode === 'plan'" class="criteria flow"
        @submit.prevent="invoke('makePlan', { volume, size: target })">
        <select v-model="volume" :aria-label="t('scope.label')">
          <option v-for="option in data.volumes as Option[]" :key="option.id" :value="option.id">{{ option.label }}</option>
        </select>
        <label class="field number"><span>{{ t('label.target_gb') }}</span><input v-model="target" inputmode="decimal"></label>
        <button class="btn primary" type="submit" :disabled="working || !data.scanReady">{{ t('btn.make_plan') }}</button>
      </form>
      <div v-if="mode === 'models'" class="criteria flow">
        <button class="btn primary" :disabled="working" @click="invoke('modelRescan')">
          <RefreshCw :size="16" :class="{ rotating: data.job === 'models' }" /> {{ t('comfy.rescan') }}
        </button>
        <button class="btn" :disabled="working" @click="invoke('modelFolders')">
          <FolderOpen :size="16" /> {{ t('btn.model_scope') }}
        </button>
        <label class="field">
          <span>{{ t('label.show') }}</span>
          <select :value="data.modelFilter" @change="filter({ modelFilter: ($event.target as HTMLSelectElement).value })">
            <option v-for="option in data.modelFilters as Option[]" :key="option.id" :value="option.id">{{ option.label }}</option>
          </select>
        </label>
        <label class="field">
          <span>{{ t('kind.group_by') }}</span>
          <select :value="data.modelGrouping" @change="invoke('modelGroup', { group: ($event.target as HTMLSelectElement).value })">
            <option v-for="option in data.modelGroups as Option[]" :key="option.id" :value="option.id">{{ option.label }}</option>
          </select>
        </label>
        <button v-if="data.modelGroup" class="btn" @click="invoke('modelBack')">{{ t('kind.back') }}</button>
      </div>
      <p v-if="mode === 'models' && data.job === 'models'" class="results-note" role="status">{{ data.status }}</p>
      <p v-else-if="mode === 'models' && data.modelAuditStale" class="results-note audit-warning" role="status">
        <CircleAlert :size="16" aria-hidden="true" /> {{ t('comfy.rescan_needed') }}
      </p>
      <p v-if="data.subtitle" class="results-note">{{ data.subtitle }}</p>

      <div ref="tableScroll" class="table-scroll" :aria-busy="data.busyTable">
        <table v-if="data.columns?.length">
          <thead>
            <tr>
              <th v-if="mode === 'models' || data.supportsMulti" class="selection-col">
                <input v-if="data.supportsMulti && rows.length" type="checkbox"
                  :checked="selected.length === rows.length" :indeterminate="selected.length > 0 && selected.length < rows.length"
                  :aria-label="t('btn.select_all')" @change="selectAll">
              </th>
              <th v-for="column in data.columns" :key="column.key" scope="col"
                :class="[{ numeric: numeric.has(column.key) }, `column-${column.key}`]"
                :aria-sort="data.sort?.[0] === column.key ? (data.sort[1] ? 'descending' : 'ascending') : undefined">
                <span v-if="mode === 'issues' || column.key === 'model_kind'">{{ column.label }}</span>
                <button v-else :disabled="data.busyTable" @click="invoke('sort', { key: column.key })">
                  {{ column.label }}
                  <component :is="data.sort?.[0] === column.key ? (data.sort[1] ? ArrowDown : ArrowUp) : ArrowDownUp" :size="13" />
                </button>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.id" :data-row="row.id"
              :class="{ selected: selected.includes(row.id), focused: focusId === row.id, 'has-fill': rowFill(row) > 0 }"
              :style="rowStyle(row)"
              tabindex="0" @click="selectRow(row, $event.shiftKey || $event.ctrlKey || $event.metaKey)"
              @dblclick="rowAction('activate', [row.id])" @keydown.enter.self="rowAction('activate', [row.id])"
              @keydown.space.self.prevent="tickRow(row)">
              <td v-if="mode === 'models' || data.supportsMulti" class="selection-col">
                <input v-if="data.supportsMulti" type="checkbox" :checked="selected.includes(row.id)"
                  :aria-label="row.display.name?.toString() || row.path" @click.stop @change="tickRow(row)">
                <input v-else-if="row.tickable" type="checkbox" :checked="row.ticked" :disabled="working"
                  :aria-label="row.display.name?.toString() || row.path" @click.stop
                  @change="rowAction('modelTick', [row.id])">
              </td>
              <td v-for="column in data.columns" :key="column.key"
                :class="[{ numeric: numeric.has(column.key) }, `column-${column.key}`]">
                <span v-if="['share', 'disk_pct'].includes(column.key)" class="row-meter">
                  <i :style="{ '--ratio': ratio(row.display[column.key] as number) }"></i>
                  <span>{{ row.display[column.key] == null ? '—' : `${(Number(row.display[column.key]) * 100).toFixed(1)}%` }}</span>
                </span>
                <span v-else-if="['advice', 'status'].includes(column.key)" class="tone" :class="row.tone">
                  <i></i>{{ row.display[column.key] }}
                </span>
                <button v-else-if="mode === 'overview' && column.key === 'path'" class="filename row-link"
                  :data-tip="row.path" @click.stop="rowAction('activate', [row.id])">
                  <component :is="row.display.disk_total == null ? Folder : HardDrive" :size="17" /> {{ row.display.path }}
                </button>
                <span v-else-if="column.key === 'path' && row.reveal" class="cell-text path-cell">
                  <button class="open-folder" :aria-label="t('btn.reveal_explorer')" :data-tip="t('btn.reveal_explorer')"
                    @click.stop="rowAction('open', [row.id])" @dblclick.stop><FolderOpen :size="15" /></button>
                  <span :data-tip="String(row.display[column.key] ?? '')">{{ row.display[column.key] }}</span>
                </span>
                <span v-else class="cell-text" :class="{ filename: column.key === 'name' }"
                  :data-tip="String(row.display[column.key] ?? '')">
                  <File v-if="column.key === 'name'" :size="15" />{{ row.display[column.key] }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-if="!rows.length && data.message" class="results-empty">
          <span :class="{ rotating: data.busyTable }"><component :is="data.busyTable ? ArrowDownUp : ListFilter" :size="21" /></span>
          <p>{{ data.message }}</p>
        </div>
      </div>

      <footer ref="footerEl" class="results-footer">
        <div class="flow row-actions">
          <span v-if="tickedRows.length" class="ticked-count">{{ t('detail.multi_selected', { count: tickedRows.length, size: pretty(tickedRows.reduce((total, row) => total + row.value, 0)) }) }}</span>
          <button v-if="active?.reveal" class="btn mini" @click="rowAction('open', [active.id])">
            <FolderOpen :size="15" /> {{ t('btn.reveal_explorer') }}
          </button>
          <button v-if="activeRows.length && activeRows.every(row => row.recycle)" class="btn mini recycle"
            :disabled="working" @click="rowAction('previewRecycle')"><Trash2 :size="15" /> {{ t('btn.preview_recycle') }}</button>
          <button v-if="active?.keep" class="btn mini" @click="rowAction('keep', [active.id])">{{ t('btn.view_keep_copy') }}</button>
          <AskAiButton v-if="active?.reveal && active?.path" @ask="askAi" />
          <button v-if="active?.memory && active.display.name?.toString().toLowerCase() === 'pagefile.sys'" class="btn mini"
            @click="rowAction('virtualMemory', [active.id])">{{ t('btn.virtual_memory') }}</button>
          <button v-if="mode === 'models' && active" class="btn mini" @click="references?.showModal()">{{ t('btn.view_references') }}</button>
          <template v-if="mode === 'models'">
            <button class="btn mini" :disabled="working" @click="invoke('modelSelectUnused')">{{ t('comfy.clean.select_unused') }}</button>
            <button class="btn mini" :disabled="working || !data.modelCount" @click="invoke('modelClear')">{{ t('btn.clear_all') }}</button>
            <button v-if="data.modelCount" class="btn mini recycle" :disabled="working" @click="invoke('modelRecycle')">
              <Trash2 :size="15" /> {{ data.modelAction }}
            </button>
          </template>
        </div>
        <div v-if="data.pageLabel || data.previous || data.next" class="pagination">
          <button class="icon-action" :disabled="!data.previous" :aria-label="t('btn.prev_page')"
            @click="invoke('page', { direction: -1 })"><ChevronLeft :size="18" /></button>
          <span>{{ data.pageLabel }}</span>
          <button class="icon-action" :disabled="!data.next" :aria-label="t('btn.next_page')"
            @click="invoke('page', { direction: 1 })"><ChevronRight :size="18" /></button>
        </div>
      </footer>
      <p v-if="askNotice" class="ask-notice" role="status">{{ askNotice }}</p>
      <section v-if="detailCard" ref="detailEl" class="detail-card" :class="`tone-${detailCard.tone}`">
        <div v-if="detailCard.badge || detailCard.title || detailCard.meta" class="detail-head">
          <span v-if="detailCard.badge" class="tone detail-badge" :class="detailCard.tone"><i></i>{{ detailCard.badge }}</span>
          <strong v-if="detailCard.title" class="detail-title">{{ detailCard.title }}</strong>
          <span v-if="detailCard.meta" class="detail-meta">{{ detailCard.meta }}</span>
        </div>
        <p v-if="detailCard.body" class="detail-body">{{ detailCard.body }}</p>
        <p v-for="note in detailCard.notes" :key="note" class="detail-note">{{ note }}</p>
        <div v-if="detailCard.path" class="detail-path"><Folder :size="13" aria-hidden="true" /><code>{{ detailCard.path }}</code></div>
      </section>
    </section>

    <dialog ref="references" class="panel references" @click.self="references?.close()">
      <header class="panel-title">
        <h2>{{ active?.display.name }}</h2>
        <button class="icon-action" :aria-label="t('btn.close')" @click="references?.close()"><X :size="18" /></button>
      </header>
      <p>{{ active?.workflows }}</p>
    </dialog>
    <div v-if="context" class="context-overlay" @click="context = undefined" @contextmenu.prevent="context = undefined">
      <div class="panel context-menu" :style="{ top: `${context.y}px`, left: `${context.x}px` }" @click.stop>
        <button v-if="context.tile.browse" @click="targetAction(context.tile.browse)"><Folder :size="15" /> {{ t('gamejump.browse') }}</button>
        <button v-if="context.tile.reveal" @click="targetAction(context.tile.reveal)"><FolderOpen :size="15" /> {{ t('btn.open_explorer') }}</button>
        <button v-if="context.tile.files" @click="targetAction(context.tile.files)"><Files :size="15" /> {{ t('btn.view_folder_files') }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.explorer { display: grid; gap: 14px; min-width: 0; color: var(--ink); --neutral: color-mix(in srgb, var(--muted) 11%, var(--panel)); }
.scan-controls { padding: 14px 18px 12px; position: relative; overflow: hidden; }
.scan-first, .flow, .scan-meta, .results-top, .pagination, .row-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.field { display: inline-flex; align-items: center; gap: 7px; color: var(--muted); font-size: 12px; font-weight: 650; }
.scope { color: var(--ink); font-size: 13px; gap: 12px; }
select, input:not([type=checkbox]) {
  color: var(--ink);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 7px;
  min-height: 34px;
  padding: 5px 9px;
  font: inherit;
  font-size: 13px;
}
select { max-width: min(260px, 100%); }
select:disabled { opacity: .65; }
input[type=checkbox] { accent-color: var(--accent); width: 15px; height: 15px; margin: 0; vertical-align: middle; }
.fast { display: flex; align-items: center; gap: 7px; margin-inline-start: auto; font-size: 12px; font-weight: 600; }
.scan-meta { color: var(--muted); font-size: 11.5px; margin-top: 9px; row-gap: 4px; }
.scope-info { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; min-width: 0; }
.scan-chip { background: var(--neutral); color: var(--muted); padding: 3px 7px; border-radius: 5px; }
.scan-chip.hint { background: var(--soft); color: var(--accent); }
.inline-link { display: inline-flex; align-items: center; gap: 5px; border: 0; padding: 3px 0; background: transparent; color: var(--accent); font: inherit; font-weight: 650; cursor: pointer; }
.inline-link:hover:not(:disabled) { text-decoration: underline; }
.inline-link:disabled { opacity: .6; cursor: default; }
.scan-status { color: var(--muted); font-size: 12px; line-height: 1.5; margin-top: 8px; white-space: pre-line; overflow-wrap: anywhere; }
.scan-status.running { display: flex; gap: 7px; align-items: baseline; color: var(--accent); }
.status-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--accent); flex: 0 0 auto; }
.progress-track { position: absolute; inset: auto 0 0; height: 3px; background: var(--soft); overflow: hidden; }
.progress-track i { display: block; background: var(--accent); width: 26%; height: 100%; animation: scan 2.1s ease-in-out infinite; }
@keyframes scan { from { transform: translateX(-120%); } to { transform: translateX(475%); } }
.stop { color: var(--danger); }
.explorer-metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.explorer-metric { --metric: var(--accent); --metric-bg: color-mix(in srgb, var(--metric) 14%, var(--panel)); display: flex; gap: 10px; align-items: center; padding: 12px; position: relative; overflow: hidden; min-height: 68px; }
.explorer-metric.metric-1 { --metric: var(--muted); }
.explorer-metric.metric-2 { --metric: var(--teal); }
.explorer-metric.metric-3 { --metric: var(--warm); }
.metric-icon { box-sizing: content-box; width: 17px; height: 17px; padding: 8px; border-radius: 9px; color: var(--metric); background: var(--metric-bg); flex-shrink: 0; }
.explorer-metric div { display: grid; gap: 1px; min-width: 0; }
.explorer-metric span { font-size: 11px; color: var(--muted); line-height: 1.35; }
.explorer-metric strong { font-size: clamp(16px, 2.2vw, 22px); line-height: 1.25; letter-spacing: -.025em; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.metric-rule { position: absolute; height: 2px; inset: auto 0 0; background: var(--metric-bg); }
.metric-rule i { display: block; height: 100%; background: var(--metric); }
.next-steps, .breadcrumbs { display: flex; flex-wrap: wrap; gap: 7px; align-items: center; font-size: 12.5px; }
.next-steps { padding: 9px 12px; background: var(--soft); }
.next-steps .icon-action, .folder-files { margin-inline-start: auto; }
.breadcrumbs { min-width: 0; color: var(--muted); }
.breadcrumbs strong { white-space: nowrap; text-overflow: ellipsis; overflow: hidden; color: var(--ink); }
.mini { min-height: 29px; font-size: 12px; padding: 4px 8px; }
.explorer-chart { padding: 13px 16px; min-width: 0; container-type: inline-size; }
.panel-title { display: flex; flex-wrap: wrap; align-items: center; gap: 9px; margin-bottom: 9px; }
.panel-title h2 { font-size: 14px; margin: 0 auto 0 0; line-height: 1.35; letter-spacing: -.01em; }
.chart-right { color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.empty-chart { margin: 7px 0 1px; color: var(--muted); font-size: 13px; }
.map-section + .map-section { margin-top: 12px; }
.drive-heading { display: flex; gap: 8px; align-items: center; width: 100%; border: 0; border-radius: 6px; padding: 3px 0; background: transparent; color: var(--ink); text-align: left; font: inherit; cursor: pointer; }
.drive-heading:hover { color: var(--accent); }
.drive-name { display: flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 700; }
.drive-name svg { flex-shrink: 0; color: var(--accent); }
.drive-stats { font-variant-numeric: tabular-nums; font-size: 11.5px; color: var(--muted); margin-inline-start: auto; }
.drive-meter, .stack { position: relative; width: 100%; height: 12px; background: var(--neutral); border-radius: 5px; overflow: hidden; margin: 5px 0 7px; }
.drive-meter i { position: absolute; inset: 0 auto 0 0; }
.drive-meter .used, .legend .other { background: #cbd5e1; }
:global([data-theme='dark']) .drive-meter .used,
:global([data-theme='dark']) .legend .other { background: #475569; }
.drive-meter .scanned, .legend .scanned { background: var(--bar-accent); }
.legend .free { background: var(--neutral); border: 1px solid var(--line); }
.treemap { position: relative; height: clamp(165px, 19vw, 255px); margin: 3px -1px 0; overflow: hidden; border-radius: 12px; background: var(--panel); }
.treemap.expanded { height: clamp(240px, 31vw, 390px); }
.treemap.drive-map { height: clamp(115px, 14vw, 185px); }
.tile { position: absolute; left: var(--x); top: var(--y); width: var(--w); height: var(--h); container-type:size; }
button.tile { cursor: pointer; }
.tile-copy strong, .tile-copy small { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
@container (max-width: 26px) { .tile-copy { visibility: hidden; } }
@container (max-height: 29px) { .tile-copy small { display: none; } }
.legend { display: flex; flex-wrap: wrap; gap: 6px 11px; align-items: center; padding: 0; margin: 8px 0 0; list-style: none; color: var(--muted); font-size: 11.5px; }
.legend li, .legend-label { display: inline-flex; align-items: center; gap: 5px; }
.legend i { display: inline-block; width: 10px; height: 10px; border-radius: 50%; }
.legend-label { border: 1px solid transparent; color: inherit; background: transparent; border-radius: 5px; padding: 2px 4px; font: inherit; }
button.legend-label:hover, .legend-label.chosen { border-color: var(--line); color: var(--accent); background: var(--soft); }
.stack { height: 26px; gap: 4px; border-radius: 10px; background: var(--panel); }
.segment { min-width: 0; border: 0; padding: 0; }
.bars { display: grid; gap: 4px; }
.chart-row { display: grid; align-items: center; grid-template-columns: minmax(85px, 1fr) minmax(56px, 2fr) minmax(78px, auto); gap: 12px; border: 0; padding: 7px 9px; border-radius: 5px; text-align: start; background: transparent; color: var(--ink); font: inherit; font-size: 12px; width: 100%; }
.chart-row:hover { background: var(--soft); }
.chart-row strong { text-align: end; font-variant-numeric: tabular-nums; }
.bar-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bar-track { display: block; height: 10px; background: var(--neutral); border-radius: 3px; position: relative; }
.bar-track i { position: absolute; inset: 0 auto 0 0; background: var(--accent); border-radius: 3px; }
.bar-track.diverging::after { content: ''; position: absolute; inset: -2px auto -2px 50%; border-left: 1px solid var(--muted); }
.bar-track i.negative { left: auto; right: 50%; background: var(--bar-teal); }
.bar-track i.positive { left: 50%; background: var(--bar-danger); }
.explorer-results { min-width: 0; overflow-x: clip; overflow-y: visible; }
.results-top { justify-content: space-between; padding: 12px 14px 7px; gap: 6px; }
.results-top form { min-width: 0; }
.search { display: flex; position: relative; align-items: center; color: var(--muted); max-width: 100%; }
.search svg { position: absolute; left: 9px; pointer-events: none; }
.search input { padding-inline-start: 32px; width: 178px; max-width: 100%; }
.field.number input { width: 66px; }
.criteria { padding: 2px 14px 7px; }
.results-note { color: var(--muted); margin: 2px 14px 9px; font-size: 12px; line-height: 1.45; }
.audit-warning { display: flex; align-items: center; gap: 7px; padding: 8px 10px; border-radius: 7px;
  color: var(--ink); background: color-mix(in srgb, var(--warm) 10%, var(--panel)); }
.audit-warning svg { color: var(--warm); flex: none; }
.table-scroll { max-height: min(49vh, 520px); overflow: auto; scrollbar-width: thin; position: relative; }
.table-scroll table { border-collapse: collapse; width: 100%; text-align: start; font-size: 12px; }
.table-scroll thead { position: sticky; top: 0; z-index: 2; background: var(--neutral); }
.table-scroll thead th { background: var(--neutral); border-block: 1px solid var(--line); height: 32px; color: var(--muted); white-space: nowrap; font-weight: 650; text-align: start; }
.table-scroll th, .table-scroll td { padding: 0 10px; }
.table-scroll th:first-child, .table-scroll td:first-child { padding-inline-start: 14px; }
.table-scroll th:last-child, .table-scroll td:last-child { padding-inline-end: 14px; }
.table-scroll th.numeric, .table-scroll td.numeric { text-align: end; font-variant-numeric: tabular-nums; white-space: nowrap; }
.table-scroll th button { display: inline-flex; align-items: center; gap: 4px; background: transparent; border: none; padding: 2px 0; font: inherit; color: inherit; }
.table-scroll th button svg { opacity: .38; }
.table-scroll th[aria-sort] button { color: var(--accent); }
.table-scroll th[aria-sort] button svg, .table-scroll th button:hover svg { opacity: 1; }
.table-scroll td { height: 35px; border-bottom: 1px solid var(--line); color: var(--ink); white-space: nowrap; }
.table-scroll tr:last-child td { border-bottom: 0; }
.table-scroll tbody tr.has-fill {
  background-image: linear-gradient(
    90deg,
    color-mix(in srgb, var(--row-bar, var(--bar-accent)) 14%, transparent) 0%,
    color-mix(in srgb, var(--row-bar, var(--bar-accent)) 7%, transparent) var(--fill, 0%),
    transparent var(--fill, 0%)
  );
}
:global([data-theme='dark']) .table-scroll tbody tr.has-fill {
  background-image: linear-gradient(
    90deg,
    color-mix(in srgb, var(--row-bar, var(--bar-accent)) 22%, transparent) 0%,
    color-mix(in srgb, var(--row-bar, var(--bar-accent)) 12%, transparent) var(--fill, 0%),
    transparent var(--fill, 0%)
  );
}
.table-scroll tr:nth-child(even):not(.has-fill) td { background: color-mix(in srgb, var(--muted) 3%, transparent); }
.table-scroll tr:hover td, .table-scroll tr:focus-visible td { background: color-mix(in srgb, var(--accent) 8%, transparent); }
.table-scroll tr.selected td { background: color-mix(in srgb, var(--accent) 16%, transparent); }
.table-scroll tr.focused td { box-shadow: inset 0 1px 0 var(--accent), inset 0 -1px 0 var(--accent); }
.table-scroll tr.focused td:first-child { box-shadow: inset 3px 0 0 var(--accent), inset 0 1px 0 var(--accent), inset 0 -1px 0 var(--accent); }
.path-cell { display: inline-flex; align-items: center; gap: 6px; }
.open-folder { flex: none; display: inline-grid; place-items: center; width: 24px; height: 24px; padding: 0;
  border: 1px solid var(--line); border-radius: 6px; background: var(--panel); color: var(--muted); }
.open-folder:hover { color: var(--accent); background: var(--soft); }
.ticked-count { align-self: center; font-size: 13px; font-weight: 600; color: var(--accent); margin-right: 4px; }
.table-scroll td.selection-col, .table-scroll th.selection-col { text-align: center; width: 32px; padding-inline: 8px; }
.column-name { max-width: clamp(135px, 15vw, 210px); }
.column-model_kind { max-width: 250px; }
.column-model_kind .cell-text { white-space: normal; padding-block: 4px; }
.column-what, .column-reason { max-width: clamp(120px, 15vw, 210px); }
.column-path, .column-folder { min-width: 240px; max-width: clamp(320px, 46vw, 780px); }
.cell-text { display: block; overflow: hidden; text-overflow: ellipsis; }
.filename { font-weight: 600; color: var(--ink); }
.filename svg { vertical-align: -3px; margin-inline-end: 5px; color: var(--accent); }
.row-link { display: block; width: 100%; padding: 0; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; text-align: start; border: 0; background: transparent; font: inherit; font-weight: 650; }
.row-link:hover { color: var(--accent); }
.row-meter { display: inline-flex; align-items: center; gap: 5px; }
.row-meter > i { width: clamp(28px, 5vw, 70px); height: 5px; background: var(--neutral); border-radius: 4px; overflow: hidden; }
.row-meter > i::after { content: ''; display: block; height: 100%; width: var(--ratio); background: var(--bar-accent); border-radius: inherit; }
.row-meter span { min-width: 44px; }
.tone { --tone: var(--muted); display: inline-flex; align-items: center; gap: 4px; background: color-mix(in srgb, var(--tone) 12%, var(--panel)); color: color-mix(in srgb, var(--tone) 76%, var(--ink)); padding: 3px 6px; font-size: 11px; font-weight: 650; border-radius: 5px; }
.tone.green { --tone: var(--teal); }
.tone.red { --tone: var(--danger); }
.tone.amber { --tone: var(--warm); }
.tone i { width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
.results-empty { min-height: 118px; display: grid; place-content: center; justify-items: center; text-align: center; color: var(--muted); font-size: 13px; padding: 15px; }
.results-empty span { background: var(--soft); color: var(--accent); padding: 8px; border-radius: 10px; display: grid; }
.results-empty p { margin: 8px 0 0; }
.rotating svg, svg.rotating { animation: rotating 1.5s linear infinite; }
@keyframes rotating { to { transform: rotate(360deg); } }
.results-footer { padding: 8px 13px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; }
.results-footer:has(.row-actions:empty):not(:has(.pagination)) { display: none; }
.pagination { margin-inline-start: auto; color: var(--muted); font-size: 12px; }
.icon-action { display: inline-grid; place-items: center; border: 1px solid var(--line); border-radius: 6px; background: var(--panel); width: 28px; height: 28px; padding: 0; color: var(--muted); }
.icon-action:not(:disabled):hover { color: var(--accent); border-color: var(--accent); }
.icon-action:disabled { opacity: .43; }
.recycle { color: var(--danger); border-color: color-mix(in srgb, var(--danger) 35%, var(--line)); background: color-mix(in srgb, var(--danger) 6%, var(--panel)); }
.ask-notice { margin: 0 14px 8px; color: var(--accent); font-size: 12px; }
.detail-card { --card-tone: var(--accent); margin: 0 14px 12px; padding: 12px 14px; border-radius: 10px; border: 1px solid color-mix(in srgb, var(--card-tone) 28%, var(--line)); border-inline-start: 4px solid var(--card-tone); background: color-mix(in srgb, var(--card-tone) 7%, var(--panel)); display: grid; gap: 7px; user-select: text; }
:global([data-theme='dark']) .detail-card { background: color-mix(in srgb, var(--card-tone) 12%, var(--panel)); }
.detail-card.tone-green { --card-tone: var(--teal); }
.detail-card.tone-amber { --card-tone: var(--warm); }
.detail-card.tone-red { --card-tone: var(--danger); }
.detail-card.tone-info { --card-tone: var(--accent); }
.detail-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.detail-badge { font-size: 12px; padding: 3px 8px; }
.detail-title { font-size: 13.5px; font-weight: 700; color: var(--ink); line-height: 1.35; }
.detail-meta { margin-inline-start: auto; font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; max-width: 100%; overflow-wrap: anywhere; }
.detail-body { margin: 0; font-size: 13px; line-height: 1.55; color: var(--ink); white-space: pre-line; overflow-wrap: anywhere; }
.detail-note { margin: 0; font-size: 12px; line-height: 1.45; color: var(--muted); overflow-wrap: anywhere; }
.detail-path { display: flex; align-items: flex-start; gap: 6px; padding: 5px 8px; border-radius: 6px; background: color-mix(in srgb, var(--ink) 5%, transparent); color: var(--muted); font-size: 11.5px; line-height: 1.45; }
.detail-path svg { flex: none; margin-top: 2px; color: var(--card-tone); }
.detail-path code { font-family: ui-monospace, "Cascadia Mono", Consolas, monospace; overflow-wrap: anywhere; }
.references { width: min(570px, 92vw); padding: 17px; color: var(--ink); }
.references::backdrop { background: #10233669; }
.references p { font-size: 13px; max-height: 45vh; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.context-overlay { position: fixed; inset: 0; z-index: 12; }
.context-menu { position: fixed; z-index: 13; display: grid; padding: 5px; min-width: 210px; box-shadow: 0 8px 24px #172c3d24; }
.context-menu button { display: flex; align-items: center; gap: 7px; background: transparent; border: 0; text-align: start; border-radius: 5px; padding: 8px; color: var(--ink); font: inherit; font-size: 12px; }
.context-menu button:hover { background: var(--soft); }
@container (max-width: 550px) {
  .tile { left: var(--nx); top: var(--ny); width: var(--nw); height: var(--nh); }
  .drive-stats { font-size: 10px; text-align: end; }
}
@media (max-width: 820px) {
  .fast { margin-inline-start: 0; }
  .explorer-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 450px) {
  .scan-controls, .explorer-chart { padding-inline: 10px; }
  .scan-meta { align-items: start; }
  .drive-meter { height: 8px; }
  .scope { flex-wrap: wrap; gap: 4px; }
  .search input { width: 155px; }
}
@media (prefers-reduced-motion: reduce) {
  .progress-track i, .rotating svg, svg.rotating { animation: none; }
}
</style>
