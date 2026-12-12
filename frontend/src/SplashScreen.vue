<script setup lang="ts">
import { CircleAlert, RefreshCw, X } from 'lucide-vue-next'
import { pending, t, windowClose, windowDrag } from './bridge'
import logo from '../../assets/disk-inspector.png'

defineProps<{
  error: string
  ready: boolean
  version?: string
}>()

const emit = defineEmits<{
  retry: []
}>()

function startDrag(event: MouseEvent) {
  if (event.button !== 0) return
  if (event.target instanceof Element && event.target.closest('button, a, [role="button"]')) return
  void windowDrag('caption')
}
</script>

<template>
  <div class="splash-screen" role="dialog" aria-modal="true" :aria-label="t('app.brand_name')" @mousedown="startDrag">
    <button class="splash-close" :aria-label="t('btn.close')" :data-tip="t('btn.close')" @click="windowClose()">
      <X :size="16" />
    </button>
    <div class="splash-card" :class="{ ready, failed: Boolean(error) }">
      <div class="splash-emblem" aria-hidden="true">
        <svg class="splash-ring" viewBox="0 0 112 112" fill="none">
          <circle class="splash-ring-track" cx="56" cy="56" r="51" stroke-width="2.5" />
          <circle class="splash-ring-arc" cx="56" cy="56" r="51" stroke-width="3" stroke-linecap="round" />
        </svg>
        <div class="splash-plinth">
          <img :src="logo" alt="" />
        </div>
      </div>

      <div class="splash-brand-row">
        <span class="splash-maker">TaroKit</span>
        <span v-if="version" class="splash-version">v{{ version }}</span>
      </div>

      <h1 class="splash-title">{{ t('app.brand_name') }}</h1>
      <p class="splash-tagline">{{ t('app.tagline') }}</p>

      <div v-if="!error" class="splash-progress" role="status" aria-live="polite">
        <div class="splash-track">
          <i :class="{ ready }"></i>
        </div>
        <div class="splash-status">
          <span class="splash-dot" :class="{ ready }" aria-hidden="true"></span>
          <span>{{ t('app.splash_starting') }}</span>
        </div>
      </div>

      <div v-else class="splash-error" role="alert">
        <div class="splash-error-head">
          <CircleAlert :size="17" />
          <span>{{ t('app.startup_failed') }}</span>
        </div>
        <p class="splash-error-msg">{{ error }}</p>
        <button class="btn primary splash-retry" :disabled="pending" @click="emit('retry')">
          <RefreshCw :size="15" :class="{ spin: pending }" />
          <span>{{ t('web.retry') }}</span>
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.splash-screen {
  position: fixed;
  inset: 0;
  z-index: 50;
  display: grid;
  place-items: center;
  padding: 24px;
  overflow: hidden;
  isolation: isolate;
  background:
    radial-gradient(circle at 82% 18%, color-mix(in srgb, var(--teal) 14%, transparent) 0%, transparent 45%),
    radial-gradient(circle at 18% 84%, color-mix(in srgb, var(--accent) 14%, transparent) 0%, transparent 48%),
    var(--canvas);
}

.splash-screen::before,
.splash-screen::after {
  content: "";
  position: absolute;
  border-radius: 50%;
  border: 1px solid color-mix(in srgb, var(--accent) 14%, transparent);
  pointer-events: none;
  z-index: -1;
}

.splash-screen::before {
  width: 680px;
  height: 680px;
  right: -180px;
  top: -220px;
}

.splash-screen::after {
  width: 520px;
  height: 520px;
  left: -160px;
  bottom: -210px;
  border-color: color-mix(in srgb, var(--teal) 15%, transparent);
}

.splash-card {
  position: relative;
  width: min(432px, calc(100vw - 40px));
  padding: 36px 32px 30px;
  border-radius: 24px;
  background: color-mix(in srgb, var(--panel) 95%, var(--canvas));
  border: 1px solid var(--line);
  box-shadow: 0 24px 64px #0e243818, 0 4px 16px #0e24380a;
  overflow: hidden;
  display: grid;
  justify-items: center;
  text-align: center;
  animation: card-in .26s cubic-bezier(.22, 1, .36, 1);
}

:global([data-theme=dark]) .splash-card {
  box-shadow: 0 26px 72px #02081066, 0 4px 18px #02081040;
}

.splash-card::before {
  content: "";
  position: absolute;
  inset: 0 0 auto;
  height: 3px;
  background: linear-gradient(90deg, var(--accent), var(--teal));
}

.splash-card.failed::before {
  background: linear-gradient(90deg, var(--danger), var(--warm));
}

.splash-emblem {
  position: relative;
  width: 112px;
  height: 112px;
  display: grid;
  place-items: center;
  margin-bottom: 18px;
}

.splash-ring {
  position: absolute;
  inset: 0;
  width: 112px;
  height: 112px;
  transform: rotate(-90deg);
}

.splash-ring-track {
  stroke: color-mix(in srgb, var(--line) 85%, transparent);
}

.splash-ring-arc {
  stroke: var(--accent);
  stroke-dasharray: 84 240;
  transform-origin: 56px 56px;
  animation: orbit 1.6s linear infinite;
  transition: stroke .2s ease, stroke-dasharray .25s ease;
}

.splash-card.ready .splash-ring-arc {
  stroke: var(--teal);
  stroke-dasharray: 324 0;
  animation: none;
}

.splash-card.failed .splash-ring-arc {
  stroke: var(--danger);
  stroke-dasharray: 324 0;
  animation: none;
}

.splash-plinth {
  width: 88px;
  height: 88px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: radial-gradient(
    circle at 32% 28%,
    color-mix(in srgb, var(--soft) 88%, var(--panel)),
    color-mix(in srgb, var(--accent) 9%, var(--canvas))
  );
  border: 1px solid color-mix(in srgb, var(--accent) 16%, var(--line));
  box-shadow: inset 0 1px 0 #ffffff88, 0 8px 20px #12335212;
}

:global([data-theme=dark]) .splash-plinth {
  box-shadow: inset 0 1px 0 #ffffff14, 0 10px 24px #030a1255;
}

.splash-plinth img {
  width: 70px;
  height: 70px;
  object-fit: contain;
  filter: drop-shadow(0 4px 10px #112e4722);
}

.splash-brand-row {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.splash-maker {
  font-size: 12px;
  font-weight: 700;
  letter-spacing: .08em;
  text-transform: uppercase;
  color: var(--accent);
}

.splash-version {
  font-size: 11px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  padding: 2px 8px;
  border-radius: 999px;
  color: var(--muted);
  background: var(--soft);
  border: 1px solid color-mix(in srgb, var(--accent) 18%, var(--line));
}

.splash-title {
  font-family: "Segoe UI Variable Display", "Segoe UI", "Microsoft JhengHei UI", sans-serif;
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -.6px;
  line-height: 1.22;
  color: var(--ink);
}

.splash-tagline {
  margin-top: 6px;
  font-size: 13.5px;
  font-weight: 560;
  color: var(--teal);
  line-height: 1.45;
}

.splash-progress {
  width: 100%;
  margin-top: 24px;
  display: grid;
  gap: 11px;
}

.splash-track {
  position: relative;
  height: 4px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--accent) 12%, var(--canvas));
  overflow: hidden;
}

.splash-track i {
  display: block;
  width: 38%;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--accent), var(--teal));
  animation: beam 1.45s cubic-bezier(.45, .05, .55, .95) infinite;
}

.splash-track i.ready {
  width: 100%;
  animation: none;
  background: var(--teal);
  transition: width .18s ease-out;
}

.splash-status {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--muted);
}

.splash-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--accent);
  animation: pulse 1.2s ease-in-out infinite;
}

.splash-dot.ready {
  background: var(--teal);
  animation: none;
}

.splash-error {
  width: 100%;
  margin-top: 22px;
  padding: 14px 16px;
  border-radius: 14px;
  background: color-mix(in srgb, var(--danger) 8%, var(--panel));
  border: 1px solid color-mix(in srgb, var(--danger) 28%, var(--line));
  display: grid;
  justify-items: center;
  gap: 9px;
}

.splash-error-head {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--danger);
  font-size: 13.5px;
  font-weight: 650;
}

.splash-error-msg {
  font-size: 12.5px;
  color: var(--muted);
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.splash-retry {
  margin-top: 3px;
  padding: 7px 16px;
}

.splash-close {
  position: fixed;
  top: 14px;
  right: 16px;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  color: var(--muted);
  display: grid;
  place-items: center;
}

.splash-close:hover {
  background: #e11d48;
  color: #fff;
}

@keyframes card-in {
  from {
    opacity: 0;
    transform: translateY(8px) scale(.985);
  }
}

@keyframes orbit {
  to {
    transform: rotate(360deg);
  }
}

@keyframes beam {
  0% {
    transform: translateX(-110%);
  }
  100% {
    transform: translateX(300%);
  }
}

@keyframes pulse {
  0%, 100% {
    opacity: .45;
    transform: scale(.9);
  }
  50% {
    opacity: 1;
    transform: scale(1.1);
  }
}

@media (prefers-reduced-motion: reduce) {
  .splash-card,
  .splash-ring-arc,
  .splash-track i,
  .splash-dot {
    animation: none;
  }
  .splash-ring-arc {
    stroke-dasharray: 324 0;
  }
  .splash-track i {
    width: 100%;
    transform: none;
  }
}
</style>
