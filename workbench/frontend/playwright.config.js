import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir:'./e2e',
  testMatch:'**/*.spec.js',
  fullyParallel:false,
  workers:1,
  retries:process.env.CI?1:0,
  reporter:'list',
  use:{
    baseURL:'http://127.0.0.1:5173',
    trace:'retain-on-failure'
  },
  webServer:{
    command:'npm run dev -- --host 127.0.0.1',
    url:'http://127.0.0.1:5173/vue/',
    reuseExistingServer:!process.env.CI,
    timeout:30_000
  }
})
