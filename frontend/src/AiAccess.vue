<script setup lang="ts">
// What AI programs may see and do, which are connected, and what they looked at. Python owns every decision.
import { Bot, CircleAlert, FolderLock, FolderPlus, History, LoaderCircle, Pin, X } from 'lucide-vue-next'
import { act, t } from './bridge'

type Client = { key: string; label: string; state: 'connected' | 'outdated' | 'available' | 'unreadable' }
type Call = { when: string; client: string; tool: string; detail: string; ok: boolean }
defineProps<{ data: {
  access: string; clients: Client[]; private: string[]; kept: { item: string; name: string; reason: string }[]
  calls: Call[]; working: string; message: string
} }>()
const set = (key: string, value?: unknown) => act('settings.' + key, { value })
</script>
<template>
  <section class="panel">
    <h2><Bot/>{{ t('assistant.title') }}</h2>
    <p class="muted">{{ t('assistant.hint') }}</p>
    <div class="pref"><span>{{ t('assistant.access') }}<small>{{ t('assistant.access_hint') }}</small></span>
      <div class="segments">
        <button :class="{ on: data.access === 'off' }" :aria-pressed="data.access === 'off'" @click="set('aiAccess', 'off')">{{ t('assistant.access_off') }}</button>
        <button :class="{ on: data.access === 'look' }" :aria-pressed="data.access === 'look'" @click="set('aiAccess', 'look')">{{ t('assistant.access_look') }}</button>
        <button :class="{ on: data.access === 'suggest' }" :aria-pressed="data.access === 'suggest'" @click="set('aiAccess', 'suggest')">{{ t('assistant.access_suggest') }}</button>
      </div>
    </div>
    <template v-if="data.access !== 'off'">
      <div v-for="client in data.clients" :key="client.key" class="pref">
        <span>{{ client.label }}<small v-if="client.state === 'connected'" class="good">{{ t('assistant.connected') }}</small>
          <small v-else-if="client.state === 'outdated'">{{ t('assistant.outdated') }}</small>
          <small v-else-if="client.state === 'unreadable'">{{ t('assistant.unreadable') }}</small></span>
        <LoaderCircle v-if="data.working === client.key" class="spin" :size="18"/>
        <button v-else-if="client.state === 'connected'" class="btn" :disabled="Boolean(data.working)" @click="set('aiDisconnect', client.key)">{{ t('assistant.disconnect') }}</button>
        <button v-else-if="client.state !== 'unreadable'" class="btn primary" :disabled="Boolean(data.working)" @click="set('aiConnect', client.key)">{{ t('assistant.connect') }}</button>
      </div>
      <p v-if="!data.clients.length" class="muted">{{ t('assistant.none') }}</p>
      <p v-if="data.message" class="message" role="status">{{ data.message }}</p>
      <div class="pref"><span class="lead"><FolderLock/><span>{{ t('assistant.private') }}<small>{{ t('assistant.private_hint') }}</small></span></span>
        <button class="btn" @click="set('aiPrivateAdd')"><FolderPlus/>{{ t('assistant.add_folder') }}</button></div>
      <ul v-if="data.private.length"><li v-for="path in data.private" :key="path"><span>{{ path }}</span>
        <button class="iconbtn" :aria-label="t('assistant.remove') + ' ' + path" @click="set('aiPrivateRemove', path)"><X :size="15"/></button></li></ul>
      <div class="pref"><span class="lead"><Pin/><span>{{ t('assistant.kept') }}<small>{{ t('assistant.kept_hint') }}</small></span></span></div>
      <ul v-if="data.kept.length"><li v-for="entry in data.kept" :key="entry.item"><span>{{ entry.name }}<small v-if="entry.reason" class="muted">{{ entry.reason }}</small></span>
        <button class="iconbtn" :aria-label="t('assistant.remove') + ' ' + entry.name" @click="set('aiForget', entry.item)"><X :size="15"/></button></li></ul>
    </template>
    <details class="log">
      <summary><History/><span>{{ t('assistant.log') }}<small>{{ t('assistant.log_hint') }}</small></span></summary>
      <p v-if="!data.calls.length" class="muted">{{ t('assistant.log_empty') }}</p>
      <template v-else>
        <ol><li v-for="(call, index) in data.calls" :key="index">
          <span class="muted">{{ call.when }}</span><b>{{ call.client }}</b><code>{{ call.tool }}</code>
          <span class="detail muted" :title="call.detail">{{ call.detail }}</span>
          <CircleAlert v-if="!call.ok" :size="14" class="bad" :aria-label="t('assistant.log_failed')"/></li></ol>
        <button class="btn" @click="set('aiClearLog')">{{ t('assistant.log_clear') }}</button>
      </template>
    </details>
  </section>
</template>
<style scoped>
.lead { display: flex; align-items: center; gap: 10px; min-width: 0; }
.lead > svg, summary > svg { color: var(--accent); flex-shrink: 0; }
.pref .btn, .pref .segments { flex-shrink: 0; }
.good { color: var(--teal) !important; }
.message { margin: 10px 0; padding: 10px 14px; border-radius: 10px; background: var(--soft); overflow-wrap: anywhere; }
ul, ol { list-style: none; margin: 0 0 12px; padding: 0; }
ul li { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 6px 12px; border-radius: 8px; background: var(--canvas); margin-top: 6px; overflow-wrap: anywhere; }
ul small { display: block; font-size: 12px; }
.log { border-top: 1px solid var(--line); padding-top: 13px; }
summary { display: flex; align-items: center; gap: 10px; cursor: pointer; }
summary small { display: block; color: var(--muted); font-size: 12px; margin-top: 5px; }
ol { max-height: 300px; overflow: auto; margin-top: 10px; font-size: 12.5px; }
ol li { display: flex; align-items: center; gap: 10px; padding: 5px 0; border-bottom: 1px solid var(--line); white-space: nowrap; }
.detail { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.bad { color: var(--warm); flex-shrink: 0; }
</style>
