import { defineConfig, devices } from '@playwright/test'
import os from 'node:os'
import path from 'node:path'
import { existsSync } from 'node:fs'

const python =
  process.env.CHBOT_TEST_PYTHON ||
  (process.platform === 'win32'
    ? existsSync('../.venv/Scripts/python.exe')
      ? '.venv\\Scripts\\python.exe'
      : 'python'
    : existsSync('../.venv/bin/python')
      ? '.venv/bin/python'
      : 'python3')
const baseURL = 'http://127.0.0.1:18247'
const data = path.join(os.tmpdir(), 'chbot-playwright-' + process.pid)
export default defineConfig({
  testDir: './e2e',
  workers: 1,
  timeout: 30000,
  use: {
    baseURL,
    locale: 'zh-CN',
    colorScheme: 'light',
    channel: process.env.CHBOT_TEST_CHANNEL,
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: python + ' -X utf8 main.py',
    cwd: '..',
    url: baseURL + '/health/live',
    reuseExistingServer: false,
    timeout: 90000,
    env: {
      CHBOT_MODE: 'demo',
      CHBOT_LOCAL_KNOWLEDGE: '',
      CHBOT_SYSTEM_PROMPT: '',
      PYTHON_DOTENV_DISABLED: '1',
      CHBOT_API_KEY: '',
      CHBOT_WEB_PASSWORD: '',
      CHBOT_API_PORT: '18247',
      CHBOT_API_HOST: '127.0.0.1',
      CHBOT_REDIS_ENABLED: 'false',
      CHBOT_VISION_ENABLED: 'false',
      CHBOT_SKILLS_DIR: path.join(data, 'skills'),
      CHBOT_ENABLE_WEB_TOOLS: 'false',
      CHBOT_SKILL_POLICY: '',
      CHBOT_SKILL_BLACKLIST: 'web-search',
      CHBOT_TOOL_BLACKLIST: '',
      CHBOT_BLOCKED_PHRASES: '',
      CHBOT_EAGER_LOAD: 'true',
      CHBOT_FEEDBACK_ENABLED: 'true',
      CHBOT_MEMORY_DB_PATH: path.join(data, 'memory.db'),
      CHBOT_FEEDBACK_DB_PATH: path.join(data, 'web.db'),
    },
  },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } },
    { name: 'mobile', use: { ...devices['Pixel 7'], viewport: { width: 390, height: 844 } } },
  ],
})
