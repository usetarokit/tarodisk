<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Check, ChevronDown, Sparkles } from 'lucide-vue-next'
import { state, t } from './bridge'

const props = withDefaults(defineProps<{
  disabled?: boolean
  mini?: boolean
  align?: 'left' | 'right'
}>(), {
  disabled: false,
  mini: true,
  align: 'left',
})

const emit = defineEmits<{ ask: [provider: string] }>()

const fallbackProviders = [
  { id: 'chatgpt', label: 'ChatGPT', hint: false },
  { id: 'gemini', label: 'Gemini', hint: true },
  { id: 'perplexity', label: 'Perplexity', hint: false },
  { id: 'google', label: 'Google', hint: false },
]

const providers = computed(() => {
  const raw = state.value?.aiProviders
  if (!Array.isArray(raw) || !raw.length) return fallbackProviders
  return raw.map(([id, label, prefill]) => ({ id, label, hint: prefill === false }))
})

const open = ref(false)
const wrap = ref<HTMLElement>()
const activeProvider = computed(() => {
  const current = state.value?.aiProvider
  return providers.value.some(item => item.id === current) ? String(current) : (providers.value[0]?.id ?? 'chatgpt')
})
const activeLabel = computed(() => providers.value.find(item => item.id === activeProvider.value)?.label ?? 'ChatGPT')

function run(provider: string) {
  if (props.disabled) return
  open.value = false
  emit('ask', provider)
}

function onDocClick(event: MouseEvent) {
  if (!open.value) return
  if (wrap.value && event.target instanceof Node && !wrap.value.contains(event.target)) {
    open.value = false
  }
}

function onKey(event: KeyboardEvent) {
  if (event.key === 'Escape' && open.value) open.value = false
}

onMounted(() => {
  document.addEventListener('click', onDocClick)
  document.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => {
  document.removeEventListener('click', onDocClick)
  document.removeEventListener('keydown', onKey)
})
</script>

<template>
  <div ref="wrap" class="ask-ai-wrap">
    <div class="ask-split">
      <button type="button" class="btn ask-main" :class="{ mini }" :disabled="disabled" @click="run(activeProvider)">
        <Sparkles :size="15" /> {{ t('btn.ask_ai') }} · {{ activeLabel }}
      </button>
      <button type="button" class="btn ask-caret" :class="{ mini }" :disabled="disabled"
        :aria-expanded="open" :aria-label="t('askai.choose_provider')" :data-tip="t('askai.choose_provider')"
        @click.stop="open = !open">
        <ChevronDown :size="14" />
      </button>
    </div>
    <div v-if="open && !disabled" class="panel ask-menu" :class="{ right: align === 'right' }" role="menu" @click.stop>
      <button v-for="item in providers" :key="item.id" type="button" role="menuitem"
        :class="{ active: item.id === activeProvider }" @click="run(item.id)">
        <span class="ask-menu-row">
          <span>{{ item.label }}</span>
          <Check v-if="item.id === activeProvider" :size="14" class="ask-check" />
        </span>
        <small v-if="item.hint">{{ t('askai.gemini_hint') }}</small>
      </button>
      <span class="ask-privacy">{{ t('askai.privacy_hint') }}</span>
    </div>
  </div>
</template>

<style scoped>
.ask-ai-wrap { position: relative; display: inline-flex; }
.ask-split { display: inline-flex; }
.ask-main { border-start-end-radius: 0; border-end-end-radius: 0; gap: 6px; }
.ask-caret { border-start-start-radius: 0; border-end-start-radius: 0; border-inline-start: 0; padding-inline: 7px; }
.ask-main.mini, .ask-caret.mini { min-height: 29px; font-size: 12px; }
.ask-main.mini { padding: 4px 8px; }
.ask-caret.mini { padding: 4px 6px; }
.ask-menu { position: absolute; bottom: calc(100% + 6px); inset-inline-start: 0; z-index: 20; display: grid; min-width: 245px; padding: 5px; box-shadow: 0 8px 24px #172c3d24; }
.ask-menu.right { inset-inline-start: auto; inset-inline-end: 0; }
.ask-menu button { display: flex; flex-direction: column; align-items: stretch; gap: 2px; background: transparent; border: 0; text-align: start; border-radius: 5px; padding: 7px 9px; color: var(--ink); font: inherit; font-size: 12px; font-weight: 600; }
.ask-menu button:hover, .ask-menu button.active { background: var(--soft); }
.ask-menu button.active { color: var(--accent); }
.ask-menu-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.ask-check { color: var(--accent); flex: none; }
.ask-menu button small { color: var(--muted); font-weight: 400; font-size: 11px; }
.ask-privacy { border-top: 1px solid var(--line); margin-top: 4px; padding: 6px 9px 3px; color: var(--muted); font-size: 11px; }
</style>
