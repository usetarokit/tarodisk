<script setup lang="ts">
import { ref, watch } from 'vue'
import { act, appearance, state, t } from './bridge'
import { ExternalLink, Monitor, Moon, Sun, Trash2, Languages, Database, SlidersHorizontal, FolderOpen, ShieldCheck, Heart } from 'lucide-vue-next'
import AiAccess from './AiAccess.vue'
import logo from '../../assets/disk-inspector.png'
const props = defineProps<{mode:string,data:any}>()
const defaults = ref<string[]>([...(props.data.values ?? [])])
watch(() => (props.data.values ?? []).join('\0'), () => {
  const values = props.data.values
  if (Array.isArray(values)) defaults.value = [...values]
})
const options = [{code:'system',icon:Monitor},{code:'light',icon:Sun},{code:'dark',icon:Moon}]
const fields = ['settings.large_gb','settings.dupe_gb','settings.old_days']
const setting = (key:string,value?:any) => act('settings.'+key, {value})
async function reset() {
  await setting('reset')
  if (Array.isArray(state.value?.data?.values)) defaults.value = [...state.value.data.values]
}
</script>
<template>
  <div v-if="mode==='settings'" class="prefs">
    <section class="panel">
      <h2><Languages/>{{t('settings.section.general')}}</h2>
      <div class="pref"><span>{{t('web.appearance')}}</span><div class="segments"><button v-for="o in options" :key="o.code" :class="{on:appearance===o.code}" @click="setting('theme',o.code)"><component :is="o.icon"/>{{t('web.'+o.code)}}</button></div></div>
      <label class="pref">{{t('lang.label')}}<select :value="data.language" :disabled="state?.busy" @change="setting('language',($event.target as HTMLSelectElement).value)">
        <option v-for="[code,label] in data.languages" :key="code" :value="code">{{label}}</option></select></label>
      <label class="pref">{{t('settings.ai_provider')}}<select :value="data.aiProvider" @change="setting('aiProvider',($event.target as HTMLSelectElement).value)">
        <option v-for="[code,label] in data.aiProviders" :key="code" :value="code">{{label}}</option></select></label>
      <label class="pref"><span>{{t('web.toTray')}}<small>{{t('web.toTrayHint')}}</small></span>
        <input type="checkbox" role="switch" :checked="data.tray" @change="setting('tray',!data.tray)">
      </label>
      <label class="pref">{{t('update.auto_check')}}<input type="checkbox" role="switch" :checked="data.auto" @change="setting('auto',!data.auto)"></label>
      <div class="pref"><p class="muted">{{t('update.privacy_note')}}</p><button class="btn" :disabled="state?.checking" @click="act('check')">{{t('update.check_now')}}</button></div>
    </section>
    <AiAccess v-if="data.assistant" :data="data.assistant"/>
    <section class="panel">
      <h2><SlidersHorizontal/>{{t('settings.section.scanning')}}</h2>
      <label class="pref"><span class="pref-lead"><ShieldCheck/><span>{{t('web.alwaysAdmin')}}<small>{{t('web.adminHint')}}</small></span></span>
        <input type="checkbox" role="switch" :checked="data.alwaysAdmin" @change="setting('alwaysAdmin',!data.alwaysAdmin)">
      </label>
      <label class="pref">{{t('settings.fast_scan_default')}}<input type="checkbox" role="switch" :checked="data.fast" :disabled="state?.busy" @change="setting('fast',!data.fast)"></label>
      <div v-if="!state?.admin" class="pref"><span class="muted">{{t('mft.status_need_admin')}}</span><button class="btn" @click="act('admin')"><ShieldCheck/>{{t('admin.relaunch')}}</button></div>
      <label class="pref" v-for="(field,i) in fields" :key="field">{{t(field)}}<input v-model="defaults[i]" inputmode="decimal"></label>
      <div class="row"><button class="btn primary" @click="setting('save',defaults)">{{t('settings.btn_save_defaults')}}</button><button class="btn" @click="reset">{{t('settings.btn_reset_defaults')}}</button><span class="muted">{{data.feedback}}</span></div>
    </section>
    <section class="panel">
      <h2><Database/>{{t('settings.section.storage')}}</h2>
      <label v-for="key in ['keep','baseline']" :key="key" class="pref">
        <span>{{t(key==='keep'?'settings.keep_scan_db':'settings.auto_baseline')}}<small>{{t(key==='keep'?'settings.keep_scan_db_hint':'settings.auto_baseline_hint')}}</small></span>
        <input type="checkbox" role="switch" :checked="data[key]" :disabled="state?.busy || (key==='baseline'&&!data.keep)" @change="setting(key,!data[key])">
      </label>
      <label class="pref"><span>{{t('settings.cache_to_bin')}}<small>{{t('settings.cache_to_bin_hint')}}</small></span>
        <input type="checkbox" role="switch" :checked="data.toBin" @change="setting('toBin',!data.toBin)">
      </label>
      <div class="pref"><span>{{data.storage}}</span><button class="btn danger" :disabled="state?.busy" @click="setting('delete')"><Trash2/>{{t('settings.btn_delete_sql')}}</button></div>
      <p v-if="data.storage_feedback">{{data.storage_feedback}}</p>
    </section>
  </div>
  <div v-else class="panel about">
    <img :src="logo" alt=""><h2>{{ t('app.brand_name') }}</h2><span class="muted">{{t('app.version',{version:state?.version})}}</span>
    <p>{{t('about.desc_1')}}</p><p>{{t('about.desc_2')}}</p>
    <div class="row"><button class="btn primary" @click="act('check')" :disabled="state?.checking">{{t('update.check_now')}}</button><button class="btn" @click="act('website')"><ExternalLink/>{{t('about.website')}}</button><button class="btn" @click="act('support')"><Heart/>{{t('about.kofi')}}</button></div>
    <p class="muted">{{t('about.desc_3',{data_dir:data.directory})}}</p>
    <button class="btn" @click="act('data_folder')"><FolderOpen/>{{t('about.open_data_dir')}}</button>
    <p class="muted">{{t('about.license')}}</p>
  </div>
</template>
<style scoped>
.pref-lead { display: flex; align-items: center; gap: 10px; min-width: 0; }
.pref-lead svg { color: var(--accent); flex-shrink: 0; }
</style>
