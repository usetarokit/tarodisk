<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch, watchEffect } from 'vue'
import {
  LayoutDashboard, History, Sparkles, FolderCode, BrainCircuit, Workflow, Gamepad2,
  PanelsTopLeft, Disc3, FileChartColumn, Copy, Download, Shapes, Clock3, TrendingUp, ListChecks,
  FolderOpen, FileWarning, Settings2, Info, PanelLeft, RefreshCw, X, ShieldCheck,
  LoaderCircle, CircleAlert, Square, HardDrive, Trash2, ChevronDown, Minus
} from 'lucide-vue-next'
import {
  act, appearance, boot, error, pending, start, state, t,
  windowClose, windowDrag, windowMinimize, windowState, windowToggleMaximize
} from './bridge'
import Dashboard from './Dashboard.vue'
import Preferences from './Preferences.vue'
import Explorer from './Explorer.vue'
import Management from './Management.vue'
import HoverCard from './HoverCard.vue'
import AppDialog from './AppDialog.vue'
import SplashScreen from './SplashScreen.vue'
import logo from '../../assets/disk-inspector.png'

const pages: Record<string, any> = {
  dashboard:LayoutDashboard, history:History, quick:Sparkles, projects:FolderCode,
  ai:BrainCircuit, models:Workflow, games:Gamepad2, apps:PanelsTopLeft, overview:Disc3,
  large:FileChartColumn, dupes:Copy, downloads:Download, types:Shapes, age:Clock3, growth:TrendingUp,
  plan:ListChecks, all:FolderOpen, issues:FileWarning, settings:Settings2, about:Info
}
const groups = [
  {key:'web.find', ids:['dashboard','overview','quick','large','dupes']},
  {key:'nav.section.clean',ids:['downloads','projects','plan']},
  {key:'web.library',ids:['apps','games','ai','models']},
  {key:'web.explore',ids:['all','types','age','growth','issues']}
]
const folded = ref<Record<string,boolean>>({'web.explore':true,'web.library':true})
const management = ['quick','projects','ai','games','apps','history']
const isExplorer = (id:string) => !['dashboard','about','settings',...management].includes(id)
const title = (id:string) => t(isExplorer(id) ? 'mode.'+id+'.title' : 'nav.'+id)
const mode = computed(() => state.value?.mode ?? 'dashboard')
const active = computed(() => isExplorer(mode.value) ? state.value?.data.nav || mode.value : mode.value)
const compact = ref(false)
const maximized = ref(false)
const scroller = ref<HTMLElement>()
const resizeEdges = ['top', 'bottom', 'left', 'right', 'top-left', 'top-right', 'bottom-left', 'bottom-right'] as const
const interactiveSelector = 'button, input, select, textarea, a, [role="button"]'
// The first press starts a native window move, which takes the mouse until it is released, so the
// page never receives a dblclick. A second press soon after, close by, is the double-click instead.
let lastPress = { time: 0, x: 0, y: 0 }
function startDrag(event: MouseEvent) {
  if (event.button !== 0) return
  if (event.target instanceof Element && event.target.closest(interactiveSelector)) return
  const now = performance.now()
  const double = now - lastPress.time < 500 && Math.abs(event.screenX - lastPress.x) < 6 && Math.abs(event.screenY - lastPress.y) < 6
  lastPress = double ? { time: 0, x: 0, y: 0 } : { time: now, x: event.screenX, y: event.screenY }
  if (double) {
    void toggleMaximize()
    return
  }
  void windowDrag('caption')
}
async function toggleMaximize(event?: MouseEvent) {
  if (event?.target instanceof Element && event.target.closest(interactiveSelector)) return
  maximized.value = await windowToggleMaximize()
}
async function syncWindowState() {
  maximized.value = (await windowState()).maximized
}
const splashVisible = ref(true)
const mountedAt = performance.now()
const reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
const minDwell = boot.fastSplash || reducedMotion ? 0 : 650
let revealTimer: number | undefined
const media = window.matchMedia('(prefers-color-scheme: dark)')
const dark = ref(media.matches)
const onMediaChange = (e: MediaQueryListEvent) => { dark.value = e.matches }
media.addEventListener('change', onMediaChange)
watchEffect(() => {
  document.documentElement.dataset.theme = appearance.value === 'system'
    ? dark.value ? 'dark' : 'light' : appearance.value
})
watch(() => Boolean(state.value), ready => {
  if (!ready || !splashVisible.value) return
  const remaining = Math.max(0, minDwell - (performance.now() - mountedAt))
  if (remaining === 0) {
    splashVisible.value = false
  } else if (revealTimer === undefined) {
    revealTimer = window.setTimeout(() => {
      splashVisible.value = false
      revealTimer = undefined
    }, remaining)
  }
}, { immediate: true })
watch(active, id => {
  const group = groups.find(g => g.ids.includes(id))
  if (group) folded.value[group.key] = false
  scroller.value?.scrollTo({ top: 0 })
  requestAnimationFrame(() => document.querySelector('nav .selected')?.scrollIntoView({block:'nearest'}))
}, {immediate:true})
function navigate(id:string) { if (pages[id]) void act('navigate',{mode:id}) }
onMounted(() => {
  window.addEventListener('resize', syncWindowState)
  if ((window as any).pywebview?.api) {
    void syncWindowState()
    void start()
  } else {
    window.addEventListener('pywebviewready', () => {
      void syncWindowState()
      void start()
    }, { once: true })
  }
})
onUnmounted(() => {
  window.removeEventListener('resize', syncWindowState)
  media.removeEventListener('change', onMediaChange)
  if (revealTimer !== undefined) clearTimeout(revealTimer)
})
</script>
<template>
  <Transition name="splash-fade">
    <SplashScreen
      v-if="splashVisible"
      :error="error"
      :ready="Boolean(state)"
      :version="state?.version || boot.version"
      @retry="start"
    />
  </Transition>
  <div v-if="state" class="shell" :class="{compact, maximized}">
    <template v-if="!maximized">
      <div v-for="edge in resizeEdges" :key="edge" class="resize-edge" :class="`edge-${edge}`" @mousedown.left.prevent="windowDrag(edge)"></div>
    </template>
    <aside :inert="Boolean(state.dialog)">
      <div class="brand" @mousedown="startDrag"><img :src="logo" alt=""><strong>{{ t('app.brand_name') }}</strong></div>
      <nav>
        <section v-for="group in groups" :key="group.key">
          <button v-if="!compact" class="group-toggle" :aria-expanded="!folded[group.key]" @click="folded[group.key]=!folded[group.key]">{{ t(group.key) }}<ChevronDown/></button>
          <button v-for="id in group.ids" v-show="compact || !folded[group.key]" :key="id" :data-tip="compact?title(id):undefined" :aria-label="title(id)" @click="navigate(id)"
                  :class="{selected:active===id}" :aria-current="active===id?'page':undefined">
            <component :is="pages[id]"/><span>{{title(id)}}</span>
          </button>
        </section>
      </nav>
      <footer>
        <button v-for="id in ['history','settings','about']" :key="id" :data-tip="compact?title(id):undefined" :aria-label="title(id)" :class="{selected:active===id}" @click="navigate(id)">
          <component :is="pages[id]"/><span>{{title(id)}}</span><small v-if="id==='about'">v{{state.version}}</small>
        </button>
      </footer>
    </aside>
    <main :inert="Boolean(state.dialog)">
      <header class="top" @mousedown="startDrag">
        <button class="iconbtn" :aria-label="t(compact?'web.expand':'web.collapse')" :data-tip="t(compact?'web.expand':'web.collapse')" @click="compact=!compact"><PanelLeft/></button>
        <h1>{{title(active)}}</h1>
        <span v-if="state.admin" class="admin-badge" :data-tip="t('admin.title_badge')"><ShieldCheck/></span>
        <div class="spacer"/>
        <button v-if="mode==='dashboard'" class="btn refresh" :disabled="pending || (state.busy && !state.data.refreshing)"
                @click="act(state.data.refreshing?'stop_refresh':'refresh')">
          <Square v-if="state.data.refreshing"/><RefreshCw v-else/>{{t(state.data.refreshing?'btn.stop':'web.refreshKinds')}}
        </button>
        <button v-if="!state.admin" class="iconbtn" :aria-label="t('admin.relaunch')" :data-tip="t('admin.relaunch')" @click="act('admin')"><ShieldCheck/></button>
        <button class="iconbtn" :aria-label="t('nav.windows_storage')" :data-tip="t('nav.windows_storage')" @click="act('storage')"><HardDrive/></button>
        <button class="iconbtn" :aria-label="t('nav.open_recycle_bin')" :data-tip="t('nav.open_recycle_bin')" @click="act('recycle')"><Trash2/></button>
        <span class="win-sep" aria-hidden="true"/>
        <div class="win-controls">
          <button class="win-btn" :aria-label="t('win.minimize')" :data-tip="t('win.minimize')" @click="windowMinimize()"><Minus/></button>
          <button class="win-btn" :aria-label="t(maximized?'win.restore':'win.maximize')" :data-tip="t(maximized?'win.restore':'win.maximize')" @click="toggleMaximize()">
            <Copy v-if="maximized" class="win-restore"/><Square v-else class="win-max"/>
          </button>
          <button class="win-btn win-close" :aria-label="t('btn.close')" :data-tip="t('btn.close')" @click="windowClose()"><X/></button>
        </div>
      </header>
      <div v-if="state.update" class="banner">
        <span>{{state.update.message}} {{state.update.notes}}</span>
        <button v-for="button in state.update.buttons" :key="button" class="btn" @click="act('update.'+button)">
          <X v-if="button==='dismiss'"/><template v-else>{{t('update.'+button)}}</template>
        </button>
      </div>
      <div v-if="error" class="banner alert" role="alert"><CircleAlert/>{{error}}<div class="spacer"/><button class="iconbtn" @click="error=''"><X/></button></div>
      <div v-if="state.measuring && mode!=='quick'" class="banner" role="status"><LoaderCircle class="spin"/><span>{{state.measuring}}</span><button class="btn" @click="act('stop_measure')">{{t('btn.stop')}}</button></div>
      <div v-if="state.cleaning" class="banner cleaning" role="status" aria-live="polite"><LoaderCircle class="spin"/><span>{{state.cleaning}}</span><button v-if="state.job==='cleanup'" class="btn" @click="act('stop')">{{t('btn.stop')}}</button></div>
      <div v-else-if="state.job && !isExplorer(mode)" class="banner"><LoaderCircle class="spin"/><span>{{state.status}}</span><button class="btn" @click="act('stop')">{{t('btn.stop')}}</button></div>
      <div class="scroll" ref="scroller">
        <div class="content" :key="mode+'-'+state.locale">
          <Dashboard v-if="mode==='dashboard'" :data="state.data" :busy="state.busy" :measuring="!!state.measuring" @navigate="navigate"/>
          <Preferences v-else-if="['settings','about'].includes(mode)" :mode="mode" :data="state.data"/>
          <Management v-else-if="management.includes(mode)" :mode="mode" :busy="state.busy" :data="state.data" @navigate="navigate"/>
          <Explorer v-else :mode="mode" :busy="state.busy" :data="state.data" @navigate="navigate"/>
        </div>
      </div>
    </main>
    <HoverCard :key="mode+'-'+state.locale"/>
    <AppDialog :dialog="state.dialog ?? null"/>
  </div>
</template>
