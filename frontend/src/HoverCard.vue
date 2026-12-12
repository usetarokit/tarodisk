<script setup lang="ts">
import { onMounted, onUnmounted, ref, nextTick, watch } from 'vue'
import { state } from './bridge'
import { Folder, ChartPie } from 'lucide-vue-next'

const card = ref<HTMLElement>()
const info = ref<{heading:string,body:string,path:string,color:string}>()
let target: Element | null = null
let x = 0, y = 0, frame = 0
function hide() {
  target = null
  info.value = undefined
  cancelAnimationFrame(frame)
  frame = 0
}
function place() {
  frame = 0
  const el = card.value
  if (!el || !target) return
  const w = el.offsetWidth, h = el.offsetHeight
  const left = x + w + 24 > innerWidth ? x - w - 14 : x + 14
  const top = y + h + 24 > innerHeight ? y - h - 14 : y + 14
  el.style.transform = 'translate3d(' + Math.max(8,Math.min(innerWidth-w-8,left)) + 'px,' + Math.max(8,top) + 'px,0)'
}
function show(event: Event) {
  const node = event.target instanceof Element ? event.target.closest('[data-tip]') : null
  if (!node) return hide()
  if (event.type === 'focusin' && !node.matches(':focus-visible')) return hide()
  if (node.matches('td, .cell-text, .scope-info') && node.scrollWidth <= node.clientWidth) return hide()
  if (event instanceof MouseEvent) {
    x = event.clientX
    y = event.clientY
  } else {
    const r = node.getBoundingClientRect()
    x = r.left + r.width / 2
    y = r.bottom
  }
  if (target === node) {
    if (!frame) frame = requestAnimationFrame(place)
    return
  }
  render(node)
}
function render(node: Element) {
  const text = node.getAttribute('data-tip')?.trim()
  if (!text) return hide()
  target = node
  const heading = node.getAttribute('data-heading') || ''
  const body = heading && text.startsWith(heading+'\n') ? text.slice(heading.length+1) : text === heading ? '' : text
  info.value = {heading, body, path:node.getAttribute('data-path') || '', color:node.getAttribute('data-color') || 'var(--accent)'}
  void nextTick(place)
}
watch(state, () => {
  if (!target) return
  if (target.isConnected && target.matches(':hover,:focus-visible')) render(target)
  else hide()
}, {flush:'post'})
function leave(event: MouseEvent) {
  if (!event.relatedTarget) hide()
}
const cleanup = new AbortController()
onMounted(() => {
  const options = {capture:true,signal:cleanup.signal}
  for (const type of ['pointerover','pointermove','focusin']) document.addEventListener(type,show,options)
  for (const type of ['scroll','pointerdown','focusout','keydown','pointercancel']) document.addEventListener(type,hide,options)
  document.addEventListener('mouseout',leave,options)
  window.addEventListener('blur',hide,options)
  window.addEventListener('resize',hide,options)
})
onUnmounted(() => { cleanup.abort();hide() })
</script>
<template>
  <Teleport to="body">
    <div v-if="info" ref="card" role="tooltip" class="hover-card">
      <Folder v-if="info.path" class="folder"/>
      <ChartPie v-else-if="info.heading" :style="{color:info.color}"/>
      <div>
        <strong v-if="info.heading">{{info.heading}}</strong>
        <p v-if="info.body">{{info.body}}</p>
        <small v-if="info.path">{{info.path}}</small>
      </div>
    </div>
  </Teleport>
</template>
<style scoped>
.hover-card {position:fixed;top:0;left:0;z-index:9999;pointer-events:none;display:flex;align-items:start;gap:10px;max-width:min(410px,90vw);max-height:85vh;overflow:hidden;padding:12px 15px;border-radius:13px;background:var(--panel);border:1px solid var(--line);box-shadow:0 8px 28px #12274222,0 2px 6px #1227420b;overflow-wrap:anywhere;font-size:13px;line-height:1.6}
.hover-card .folder {color:#ce8616;fill:#ffce61;width:24px;height:24px}
.hover-card strong {font-size:14px}
.hover-card p {white-space:pre-line}
.hover-card strong+p,.hover-card small {color:var(--muted)}
.hover-card small {display:block;border-top:1px solid var(--line);padding-top:5px;margin-top:5px;font-size:12px}
</style>
