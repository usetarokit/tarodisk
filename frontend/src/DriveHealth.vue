<script setup lang="ts">
import {computed, ref} from 'vue'
import {Activity, ChevronRight, RefreshCw, ShieldCheck, Thermometer, X} from 'lucide-vue-next'
import {act, state, t} from './bridge'

type Disk = {
  number:number|null; model:string; bus:string; kind:string; roots:string[]; status:string
  warning?:number; used?:number; temperature?:number; hours?:number; writes?:number; errors?:number
  pending?:number; reallocated?:number; uncorrectable?:number; reason?:string; life_reason?:string
}
const props=defineProps<{sample:{disks:Disk[];busy:boolean;timestamp:number|null};root?:string}>()
const modal=ref<HTMLDialogElement>()
const disks=computed(()=>props.sample.disks.filter(d=>!props.root || d.roots.some(r=>r.toUpperCase()===props.root?.toUpperCase())))
const drive=computed(()=>disks.value.length===1?disks.value[0]:undefined)
const left=(disk:Disk)=>disk.used==null ? null : Math.max(0,100-disk.used)
const caution=(d:Disk)=>['warning','unhealthy'].includes(d.status)||!!(d.warning||d.errors||d.pending||d.uncorrectable||d.reallocated||d.used!=null&&d.used>=100)
const format=(n:number|null|undefined,unit='')=>n==null?'—':n.toLocaleString(state.value?.locale)+unit
function formatWrites(bytes:number|null|undefined) {
  if (bytes == null) return '—'
  const locale = state.value?.locale
  if (bytes >= 1e12) return (bytes / 1e12).toLocaleString(locale, { maximumFractionDigits: 1 }) + ' TB'
  return (bytes / 1e9).toLocaleString(locale, { maximumFractionDigits: 1 }) + ' GB'
}
function rows(d:Disk) {
  const list: [string,string][]=[['temperature',format(d.temperature,' °C')],['hours',format(d.hours)]]
  if(d.kind==='ssd'||d.used!=null||d.bus==='NVMe') list.push(['remaining',format(left(d),'%')],['used',format(d.used,'%')])
  list.push(['writes',formatWrites(d.writes)])
  if(d.bus==='NVMe'||d.errors!=null) list.push(['errors',format(d.errors)])
  if(d.kind==='hdd'||d.reallocated!=null||d.pending!=null||d.uncorrectable!=null)
    list.push(['reallocated',format(d.reallocated)],['pending',format(d.pending)],['uncorrectable',format(d.uncorrectable)])
  if(d.warning) list.push(['signal','0x'+d.warning.toString(16).toUpperCase()])
  return list
}
</script>

<template>
  <button v-if="!root" class="btn" @click="modal?.showModal()"><Activity/>{{t('health.title')}}</button>
  <button v-else class="health-strip" :aria-label="t('health.title')+' '+root" @click="modal?.showModal()">
    <template v-if="drive">
      <span class="badge" :class="{warn:caution(drive),ok:drive.status==='healthy'&&!caution(drive)}"><Activity/>{{t('health.'+(caution(drive)&&drive.status!=='unhealthy'?'warning':drive.status))}}</span>
      <span v-if="drive.temperature!=null"><Thermometer/>{{drive.temperature}} °C</span>
      <span v-if="drive.used!=null">{{t('health.remaining')}} <b>{{left(drive)}}%</b></span>
      <span v-else-if="drive.reason" class="hint">{{t('health.'+drive.reason)}}</span>
    </template>
    <span v-else>{{t(sample.busy?'health.reading':disks.length?'health.title':'health.unavailable')}}</span>
    <ChevronRight/>
  </button>
  <Teleport to="body">
    <dialog ref="modal" class="health-dialog" @click.self="modal?.close()">
      <div class="health-body">
        <header class="row">
          <Activity/><h2>{{t('health.title')}} {{root}}</h2><div class="spacer"/>
          <small v-if="sample.timestamp">{{new Date(sample.timestamp*1000).toLocaleTimeString(state?.locale)}}</small>
          <button class="btn" :disabled="sample.busy" @click="act('health')"><RefreshCw :class="{spin:sample.busy}"/>{{t('health.refresh')}}</button>
          <button class="iconbtn" :aria-label="t('btn.close')" @click="modal?.close()"><X/></button>
        </header>
        <p v-if="!disks.length">{{t(sample.busy?'health.reading':'health.unavailable')}}</p>
        <article v-for="(d,i) in disks" :key="d.number??i">
          <div class="row">
            <h3>{{d.model || d.roots.join(' · ') || d.bus}} <small>{{d.bus}} {{d.roots.join(' · ')}}</small></h3>
            <div class="spacer"/>
            <span class="badge" :class="{warn:['warning','unhealthy'].includes(d.status),ok:d.status==='healthy'}">Windows · {{t('health.'+d.status)}}</span>
          </div>
          <p v-if="caution(d)" class="warning">{{t('health.backup')}}</p>
          <dl>
            <div v-for="[label,value] in rows(d)" :key="label"><dt>{{t('health.'+label)}}</dt><dd>{{value}}</dd></div>
          </dl>
          <p v-if="d.reason">{{t('health.'+d.reason)}}</p>
          <p v-if="d.life_reason && !d.reason">{{t('health.'+d.life_reason)}}</p>
          <button v-if="d.reason==='permission' && !state?.admin" class="btn" :disabled="state?.busy" @click="act('admin')"><ShieldCheck/>{{t('admin.relaunch')}}</button>
        </article>
        <p v-if="disks.some(d=>d.used!=null)">{{t('health.estimate')}}</p>
        <p v-if="disks.some(d=>rows(d).some(([,value])=>value==='—'))">{{t('health.missing')}}</p>
      </div>
    </dialog>
  </Teleport>
</template>
<style scoped>
.health-strip {width:100%;font-size:12px;gap:14px;justify-content:flex-start;border-top:1px solid var(--line);padding-top:12px;margin-top:13px;min-height:38px;text-align:left}
.health-strip>span,.badge {display:inline-flex;align-items:center;gap:5px}
.health-strip>svg {margin-left:auto;color:var(--muted)}
.health-strip svg.lucide {width:15px;height:15px}
.health-strip:hover {color:var(--accent)}
.hint {color:var(--muted);flex:1}
.badge {font-size:12px;border-radius:8px;padding:4px 8px;white-space:nowrap;color:var(--muted);background:var(--canvas)}
.ok {color:var(--teal);background:color-mix(in srgb,var(--teal) 10%,var(--panel))}
.warn,.warning {color:var(--warm);background:color-mix(in srgb,var(--warm) 10%,var(--panel))}
.health-dialog {padding:0;width:min(700px,90vw);max-height:85vh;border:1px solid var(--line);border-radius:20px;background:var(--panel);color:var(--ink);box-shadow:0 20px 80px #081d3033}
.health-dialog::backdrop {background:#0c223b59;backdrop-filter:blur(3px)}
.health-body {padding:0 26px 22px}
.health-body header {position:sticky;top:0;background:var(--panel);padding:19px 0;flex-wrap:wrap}
.health-body header>svg {color:var(--teal)}
.health-body article {border-top:1px solid var(--line);padding:17px 0 7px}
.health-body h3 {font-size:16px;overflow-wrap:anywhere}
.health-body small {margin-left:6px;font-weight:400;color:var(--muted)}
.health-body dl {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px;margin:14px 0}
.health-body dl div {background:var(--canvas);border-radius:11px;padding:12px 14px}
.health-body dt,.health-body p {font-size:12.5px;color:var(--muted);line-height:1.65}
.health-body p {margin:6px 0}
.health-body .warning {color:var(--warm);padding:8px 12px;border-radius:8px}
.health-body dd {font-size:19px;margin:3px 0 0;font-weight:620;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
</style>
