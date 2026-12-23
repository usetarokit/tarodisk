<script setup lang="ts">
import { computed } from 'vue'
import { act, pretty, state, t } from './bridge'
import { ArrowRight, ArrowUpRight, HardDrive, Gamepad2, BrainCircuit, FolderCode, ChevronRight, Copy, ChartNoAxesCombined, Play, RefreshCw, Sparkles, Zap } from 'lucide-vue-next'
import record from '../../assets/disk-inspector.png'
import DriveHealth from './DriveHealth.vue'
const props = defineProps<{data:any,busy:boolean,measuring:boolean}>()
const emit = defineEmits<{navigate:[id:string]}>()
const drives = computed(() => props.data.drives as any[])
const total = computed(() => drives.value.reduce((sum,d)=>sum+d.total,0))
const free = computed(() => drives.value.reduce((sum,d)=>sum+d.free,0))
const metrics = computed(() => [
  {id:'games',icon:Gamepad2,color:'ocean',key:'dash.usage_games',value:props.data.summary.games?.total},
  {id:'ai',icon:BrainCircuit,color:'teal',key:'dash.usage_ai',value:props.data.summary.ai?.total},
  {id:'projects',icon:FolderCode,color:'orange',key:'dash.usage_projects',value:props.data.summary.projects?.total},
  {id:'dupes',icon:Copy,color:'blue',key:'dash.metric_dupes',value:props.data.duplicates},
  ...(props.data.summary.quick ? [{id:'quick',icon:Sparkles,color:'orange',key:'dash.metric_cost',value:props.data.summary.quick.cost}] : []),
  ...(props.data.summary.projects ? [{id:'projects',icon:FolderCode,color:'blue',key:'dash.metric_stale',value:props.data.summary.projects.stale}] : [])
])
// Signed size, e.g. "+40 GB" or "−12.5 GB": how much a scan grew or shrank.
const signed = (bytes:number) => bytes ? (bytes > 0 ? '+' : '−') + pretty(Math.abs(bytes)) : '0'
const trend = computed(() => {
  const points = props.data.trend as number[][]
  if (points.length < 2) return { points: [], line: '', ticks: [], change: 0 }
  const values = points.map(p=>p[1])
  const min = Math.min(...values)
  const max = Math.max(...values)
  const range = max-min
  const first = values[0] ?? 0
  // The line fills the height between the largest (y 14) and smallest (y 94) scan.
  const y = (size:number) => range ? 94-(size-min)/range*80 : 54
  const coords = points.map(([date,size],i)=>({
    x: 4+392*i/Math.max(1,points.length-1), y:y(size),
    label:new Date(date).toLocaleDateString(),
    time:new Date(date).toLocaleString(undefined,{dateStyle:'short',timeStyle:'short'}),
    size, delta: i ? size-values[i-1] : 0
  }))
  // Axis labels say how far each gridline is from the first scan, so the swing has a size.
  const ticks = range ? [max, (max+min)/2, min].map(v=>({y:y(v), text:signed(v-first)})) : [{y:54, text:signed(0)}]
  const change = values.length ? values[values.length-1]-first : 0
  return {points:coords, line:coords.map(p=>p.x+','+p.y).join(' '), ticks, change}
})
const pointTip = (p:any, i:number) => i ? pretty(p.size)+' · '+t('dash.trend_vs_previous',{change:signed(p.delta)}) : pretty(p.size)
</script>
<template>
  <div class="home">
    <div v-if="data.status && !measuring" class="banner" role="status"><RefreshCw v-if="data.refreshing" class="spin"/>{{data.status}}</div>
    <section class="hero">
      <div class="heroText">
        <div class="eyebrow"><Sparkles/>{{t(data.summary.quick?'web.recoverable':'web.overview')}}</div>
        <div v-if="data.summary.quick" class="amount">{{pretty(data.summary.quick.safe).split(' ')[0]}} <small>{{pretty(data.summary.quick.safe).split(' ')[1]}}</small></div>
        <h2 v-else>{{t(measuring?'web.quickStart':'dash.welcome_title')}}</h2>
        <div class="heroActions">
          <button v-if="data.summary.quick" class="btn primary" @click="emit('navigate','quick')">{{t('web.review')}}<ArrowRight/></button>
          <button v-else-if="measuring" class="btn primary" @click="emit('navigate','quick')">{{t('web.review')}}<ArrowRight/></button>
          <button v-else class="btn primary" @click="emit('navigate','overview')">{{t('web.analyze')}}<ArrowRight/></button>
          <span v-if="data.freshness.quick">{{data.freshness.quick}}</span>
        </div>
      </div>
      <div class="deck" aria-hidden="true"><i class="spark one">✦</i><i class="spark two">✦</i><i class="spark three">✦</i>
        <div class="player"><div class="well"><img :src="record" alt=""></div><div class="lamp"></div><div class="switch"></div></div>
      </div>
    </section>
    <section class="driveSection">
      <div class="sectionHead"><h2>{{t('dash.drives_title')}}</h2><DriveHealth v-if="data.health" :sample="data.health"/><div class="spacer"/>
        <span v-if="total" class="muted">{{t('web.available')}} {{pretty(free)}} / {{pretty(total)}}</span>
        <div class="scanActions">
        <button v-if="data.fast && !state?.admin && drives.length" class="btn" :disabled="busy" :data-tip="t('mft.speed_generic')" @click="act('admin')"><Zap/>{{t('web.adminFastScan')}}</button>
        <button v-if="drives.length>1" class="btn primary" :disabled="!data.canScan" @click="act('scan_all')"><Play/>{{t('web.scanAllDrives')}}</button>
        </div>
      </div>
      <p v-if="!data.scan" class="muted scan-hint">{{t('web.scanHint')}}</p>
      <div class="driveGrid">
        <article v-for="(drive,i) in drives" :key="drive.root" class="panel drive" :class="{alternate:i%2,full:drive.ratio>=.9}">
          <div class="row"><div class="symbol"><HardDrive/></div>
            <strong>{{drive.label || drive.root}}<template v-if="drive.label"> ({{drive.root.slice(0,2)}})</template></strong>
            <div class="spacer"/><button class="btn drive-scan" :disabled="!data.canScan" @click="act('drive',{root:drive.root})">{{drives.length>1?t('web.scanOne',{drive:drive.root.slice(0,2)}):t('btn.start_scan')}}<ArrowUpRight/></button></div>
          <div class="capacity"><strong>{{pretty(drive.total-drive.free)}}</strong> / {{pretty(drive.total)}}<div class="spacer"/><b>{{Math.round(drive.ratio*100)}}%</b></div>
          <div class="bar" :data-tip="t('chart.drive_stats',{used:pretty(drive.total-drive.free),pct:100*drive.ratio,free:pretty(drive.free),total:pretty(drive.total)})"><i :style="{width:drive.ratio*100+'%'}"/></div>
          <div class="row foot"><span>{{t('col.disk_free')}} {{pretty(drive.free)}}</span><button class="link" :disabled="!data.canScan" @click="act('scope',{root:drive.root})">{{t('mode.overview.title')}}<ChevronRight/></button></div>
          <DriveHealth v-if="data.health" :sample="data.health" :root="drive.root"/>
        </article>
        <div v-if="!drives.length" class="panel muted">{{t('scope.no_fixed_drives')}}</div>
      </div>
    </section>
    <div class="homeGrid">
      <section class="panel usage"><h2>{{t('dash.usage_title')}}</h2>
        <button v-for="item in metrics" :key="item.key" :data-tip="data.freshness[item.id]" @click="emit('navigate',item.id)">
          <span class="symbol" :class="item.color"><component :is="item.icon"/></span>{{t(item.key,{days:data.days})}}
          <span class="spacer"/><strong>{{item.value==null?t('dash.not_measured'):pretty(item.value)}}</strong><ChevronRight/>
        </button>
        <p class="muted">{{t('dash.usage_note')}}</p>
      </section>
      <section class="panel trend">
        <div class="row"><h2>{{t('dash.trend_title')}}</h2><div class="spacer"/><button class="link" @click="emit('navigate','growth')">{{t('dash.btn_growth')}}<ChevronRight/></button></div>
        <template v-if="trend.points.length>1">
          <div class="trendHead"><strong>{{pretty(trend.points[trend.points.length-1].size)}}</strong>
            <span class="trendChange" :class="{up:trend.change>0,down:trend.change<0}">{{t('dash.trend_since',{change:signed(trend.change),when:trend.points[0].label})}}</span></div>
          <div class="plot">
            <div class="axis" aria-hidden="true"><span v-for="tick in trend.ticks" :key="tick.y" :style="{top:tick.y/112*100+'%'}">{{tick.text}}</span></div>
            <svg viewBox="0 0 400 112" preserveAspectRatio="none" class="graph" role="img" :aria-label="t('dash.trend_title')">
              <defs><linearGradient id="area" x1="0" x2="0" y1="0" y2="1"><stop stop-color="var(--accent)" stop-opacity=".24"/><stop offset="1" stop-color="var(--accent)" stop-opacity="0"/></linearGradient></defs>
              <path :d="trend.ticks.map(tick=>'M4 '+tick.y+'H396').join(' ')" stroke="var(--line)" stroke-dasharray="4 5" vector-effect="non-scaling-stroke"/>
              <polygon :points="'4,110 '+trend.line+' 396,110'" fill="url(#area)"/>
              <polyline :points="trend.line" fill="none" stroke="var(--accent)" stroke-width="3" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>
              <circle v-for="(p,i) in trend.points" :key="p.x" :cx="p.x" :cy="p.y" r="3.3" fill="var(--panel)" stroke="var(--accent)" stroke-width="2" :data-tip="pointTip(p,i)" :data-heading="p.time"/>
            </svg>
          </div>
          <div class="row foot trendFoot"><span>{{trend.points[0].label}}</span><span>{{trend.points[trend.points.length-1].label}}</span></div>
          <div v-if="data.growth?.length" class="growth">
            <p class="muted">{{t('dash.trend_growth',{when:trend.points[trend.points.length-2].label})}}</p>
            <div v-for="[path,delta] in data.growth" :key="path" class="row">
              <span :data-tip="path">{{path}}</span><b>+{{pretty(delta)}}</b>
            </div>
          </div>
        </template>
        <div v-else class="empty"><ChartNoAxesCombined/><span>{{t('dash.trend_need')}}</span><button class="btn" @click="emit('navigate','overview')">{{t('web.analyze')}}<ArrowRight/></button></div>
      </section>
    </div>
    <section v-if="data.tips.length" class="panel tips"><h2>{{t('dash.tips_title')}}</h2>
      <button v-for="tip in data.tips" :key="tip.text" @click="emit('navigate',tip.page)">{{tip.text}}<ChevronRight/></button>
    </section>
    <section class="panel tips"><h2>{{t('dash.activity_title')}}</h2>
      <button @click="emit('navigate','history')">{{data.summary.cleanup?t('dash.last_cleanup',{when:new Date(data.summary.cleanup.time*1000).toLocaleString(),size:pretty(data.summary.cleanup.bytes),done:data.summary.cleanup.completed,total:data.summary.cleanup.total}):t('dash.no_cleanup')}}<ChevronRight/></button>
      <button @click="emit('navigate','overview')">{{data.scan?t('dash.last_scan',{when:new Date(data.scan.time*1000).toLocaleString(),count:data.scan.count,size:pretty(data.scan.total)}):t('dash.no_scan')}}<ChevronRight/></button>
    </section>
  </div>
</template>
