<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  ArrowDown, ArrowDownUp, ArrowUp, ChevronLeft, ChevronRight, CircleHelp, ExternalLink,
  FolderOpen, FolderPlus, Gamepad2, HardDrive, History, Info, LayoutGrid, Package,
  RefreshCw, Search, ShieldCheck, Sparkles, Square, Trash2,
} from 'lucide-vue-next'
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

interface Controls {
  admin?: boolean
  canApply?: boolean
  canClear?: boolean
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
  rows: { id: string; tag: string; group: boolean; checked?: boolean; checkable?: boolean; mixed?: boolean; reason?: string; ratio?: number; cells: string[] }[]
  selected: string
  sort: { key: string; descending: boolean }
  status: string
  summary: string
  timer: string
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
    return select && typeof select === 'object' ? [{ key, label, select }] : []
  })
})

function run(name: string, value?: unknown, key?: string) {
  if (pending.value) return
  void act(`management.${name}`, { mode: props.mode, value, key })
}

function start() {
  run(props.data.primaryAction, props.mode === 'projects' ? Number(days.value) : undefined)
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
            <input v-model="query" type="search" :placeholder="t('btn.search')" :aria-label="t('btn.search')" :disabled="unavailable" @search="run('search', query)" />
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
          <button v-if="mode !== 'ai'" class="btn" :disabled="unavailable" @click="run('check', true)">{{ t(mode === 'quick' ? 'quick.btn_select_green' : 'btn.select_all') }}</button>
          <button class="btn" :disabled="unavailable" @click="run('check', false)">{{ t('btn.clear_all') }}</button>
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
              @click="!unavailable && run('select', row.id)">
              <td v-if="checkable" class="manage-check">
                <input v-if="row.checkable || (mode === 'quick' && !row.group && row.tag === 'blocked')" type="checkbox" :checked="row.checked" :indeterminate.prop="row.mixed"
                  :disabled="unavailable || !row.checkable" :aria-label="row.cells[0]" :data-tip="row.reason" @click.stop @change="run('toggle', row.id)" />
              </td>
              <td v-for="(cell, index) in row.cells" :key="index" :class="{ number: ['size', 'freed'].includes(data.columns[index]?.key), path: data.columns[index]?.key === 'path' }" :data-tip="String(cell ?? '')">
                <button v-if="index === 0" type="button" class="manage-row-name" :disabled="unavailable" @click.stop="run('select', row.id)">{{ cell }}</button>
                <span v-else-if="['level', 'state', 'idle'].includes(data.columns[index]?.key) && cell" class="manage-status-chip" :class="row.tag">{{ cell }}</span>
                <template v-else>{{ cell }}</template>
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
      <div v-if="data.detail || (mode === 'history' && data.rows?.length)" class="manage-detail">
        <Info :size="17" /><p>{{ data.detail || t('history.pick') }}</p>
      </div>
      <div v-if="mode !== 'history'" class="manage-list-actions">
        <div class="manage-caption muted"><span v-if="data.status">{{ data.status }}</span><span v-if="data.timer">{{ data.timer }}</span></div>
        <div class="manage-tools">
          <button class="btn" :disabled="unavailable || !controls.canReveal" @click="run('reveal')"><FolderOpen />{{ t('btn.open_explorer') }}</button>
          <button v-if="mode === 'apps' || mode === 'games'" class="btn" :disabled="unavailable || (mode === 'games' && !controls.canUninstall)" @click="run('settings')"><ExternalLink />{{ t(mode === 'apps' ? 'apps.btn_settings' : 'games.btn_open_settings') }}</button>
          <button v-if="mode === 'games'" class="btn" :disabled="unavailable" @click="run('guide')"><CircleHelp />{{ t('games.btn_guide') }}</button>
          <button v-if="mode === 'apps' || mode === 'games'" class="btn" :disabled="unavailable || busy || !controls.canUninstall" @click="run('uninstall')"><Trash2 />{{ t(mode === 'apps' ? 'apps.btn_uninstall' : 'games.btn_uninstall') }}</button>
          <button v-if="applyLabel" class="btn primary" :disabled="unavailable || busy || !controls.canApply" @click="run('apply')"><Trash2 />{{ t(applyLabel) }}</button>
        </div>
      </div>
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
.manage-list { min-width: 0; overflow: hidden; }
.manage-list-head, .manage-list-actions, .manage-pagination { padding: 12px 16px; font-size: 12px; }
.manage-list-head { min-height: 52px; }
.manage-list-head strong { flex: 1 0 140px; }
.manage-list-head + .table-scroll { border-top: 1px solid var(--line); }
.table-scroll { max-block-size: clamp(240px, 52vh, 550px); overflow: auto; }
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
.management td.path { max-width: 270px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: var(--muted); }
.management .manage-check { width: 35px; padding-inline: 13px 0; }
.management input[type='checkbox'] { accent-color: var(--accent); margin: 0; width: 15px; height: 15px; vertical-align: middle; }
.manage-row-name { min-width: 90px; font-weight: 650; }
.manage-row-name:hover { color: var(--accent); }
.manage-status-chip { display: inline-block; font-size: 11px; font-weight: 600; padding: 2px 6px; border-radius: 4px; color: var(--muted); background: var(--soft); }
.manage-status-chip.safe { color: #047857; background: #ecfdf5; }
.manage-status-chip.cost { color: #b45309; background: #fffbeb; }
:global([data-theme='dark']) .manage-status-chip.safe { color: #6ee7b7; background: #064e3b88; }
:global([data-theme='dark']) .manage-status-chip.cost { color: #fcd34d; background: #78350f88; }
.manage-pagination { border-top: 1px solid var(--line); }
.manage-pagination .btn { min-width: 32px; padding: 4px; justify-content: center; margin-inline-start: 5px; }
.manage-detail { display: flex; gap: 9px; align-items: flex-start; font-size: 12px; border-top: 1px solid var(--line); padding: 12px 16px; background: var(--soft); }
.manage-detail > svg { color: var(--accent); flex: none; }
.manage-detail p { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.55; }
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
