import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir:'./e2e-backend',
  testMatch:'**/*.spec.js',
  fullyParallel:false,
  workers:1,
  retries:process.env.CI?1:0,
  reporter:'list',
  use:{
    baseURL:'http://127.0.0.1:18765',
    trace:'retain-on-failure'
  },
  webServer:{
    command:'python tests/e2e_workbench_server.py',
    cwd:'../..',
    url:'http://127.0.0.1:18765/vue/',
    reuseExistingServer:!process.env.CI,
    timeout:60_000,
    env:{
      BRAIN_USERNAME:'',
      BRAIN_PASSWORD:'',
      BRAIN_API_TOKEN:'',
      BRAIN_CREDENTIALS_FILE:'',
      OPENAI_API_KEY:'',
      GEMINI_API_KEY:'',
      DEEPSEEK_API_KEY:'',
      ZAI_API_KEY:'',
      MOONSHOT_API_KEY:'',
      ANTHROPIC_API_KEY:''
    }
  }
})
