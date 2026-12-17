// 画面の写しと点検(e2e/screens.spec.mjs)。合成データの開発サーバー(5173)が動いていること。
// 使い方: npm run shots(並べて流す。結果は playwright-report/、写しは screenshots/、点検は screenshots/audit.jsonl)
import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: 'e2e',
  fullyParallel: true,
  workers: Number(process.env.SHOT_WORKERS ?? 4),
  timeout: 90_000,
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    trace: 'off',
    launchOptions: process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  },
});
