import { createApp } from 'vue'
import App from './App.vue'
import CleanupRequest from './CleanupRequest.vue'
import { boot } from './bridge'
import './style.css'

window.addEventListener('dragover', event => event.preventDefault())
window.addEventListener('drop', event => event.preventDefault())
createApp(boot.view === 'cleanup' ? CleanupRequest : App).mount('#app')
