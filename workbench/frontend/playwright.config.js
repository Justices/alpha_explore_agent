import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir:'./e2e',
  testMatch:'**/*.spec.js',
  fullyParallel:false,
  workers:1,
  retries:process.env.CI?1:0,
  reporter:'list',
  use:{
    baseURL:'http://127.0.0.1:4173',
    trace:'retain-on-failure'
  },
  webServer:{
    command:'npm run preview -- --host 127.0.0.1 --port 4173 --strictPort',
    url:'http://127.0.0.1:4173/vue/',
    reuseExistingServer:!process.env.CI,
    timeout:30_000
  }
})
