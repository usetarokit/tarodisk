import { createApp } from 'vue'
import App from './App.vue'
import './style.css'

window.addEventListener('dragover', event => event.preventDefault())
window.addEventListener('drop', event => event.preventDefault())
createApp(App).mount('#app')
