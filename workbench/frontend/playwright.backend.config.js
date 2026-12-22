import { defineConfig } from '@playwright/test'

const port = Number(process.env.WORKBENCH_TEST_PORT)
if (!Number.isInteger(port) || port < 1 || port > 65535)
  throw new Error('Run npm run test:e2e:backend to start an isolated Workbench')

export default defineConfig({
  testDir:'./e2e-backend',
  testMatch:'**/*.spec.js',
  fullyParallel:false,
  workers:1,
  retries:0,
  reporter:'list',
  use:{
    baseURL:'http://127.0.0.1:'+port,
    trace:'retain-on-failure'
  }
})
