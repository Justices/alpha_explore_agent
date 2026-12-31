import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './app/App.vue'
import { createWorkbenchRouter } from './app/router.js'
import 'element-plus/es/components/base/style/css'
import 'element-plus/es/components/button/style/css'
import 'element-plus/es/components/alert/style/css'
import 'element-plus/es/components/tag/style/css'
import 'element-plus/es/components/icon/style/css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import './styles/tokens.css'
import './styles/base.css'
import './styles/forms.css'
import './styles/element.css'
import { initTheme } from './shared/state/theme.js'

initTheme()
createApp(App).use(createPinia()).use(createWorkbenchRouter()).mount('#app')
