// 合成データのモードで各画面を開き、screenshots/ に画像を残す。console のエラーがあれば失敗にする。
// 前提: `npm run dev:fixtures` が 5173 で動いていること。ブラウザは CHROME_PATH があればそれ(クラウドでは
// /opt/pw-browsers/chromium)、無ければ Edge、Chrome の順に探す。
import { chromium } from 'playwright-core';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const BASE = process.env.CONSOLE_URL ?? 'http://localhost:5173';
const OUT = fileURLToPath(new URL('../screenshots/', import.meta.url));
mkdirSync(OUT, { recursive: true });

let browser;
for (const opts of process.env.CHROME_PATH ? [{ executablePath: process.env.CHROME_PATH }] : [{ channel: 'msedge' }, { channel: 'chrome' }]) {
  try {
    browser = await chromium.launch(opts);
    break;
  } catch {
    /* 次を試す */
  }
}
if (!browser) throw new Error('ブラウザを起動できません(CHROME_PATH、Edge、Chrome)');

const problems = [];
const scenes = [];
const audits = [];
const AXE = readFileSync(createRequire(import.meta.url).resolve('axe-core/axe.min.js'), 'utf8');

/** 写した画面を機械で点検する: 塗りのボタンは1つ、面からはみ出さない、押せる大きさ 24px、文字のコントラスト(axe)。 */
async function audit(page, name) {
  const issues = await page.evaluate(() => {
    const out = [];
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      const st = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
    };
    const primaries = [...document.querySelectorAll('.btn.primary:not(:disabled)')].filter(visible);
    if (primaries.length > 1) out.push(`塗りのボタンが ${primaries.length} つ: ${primaries.map((b) => b.textContent.trim()).join(' / ')}`);
    // 面(.block など)の中身が、面の右端からはみ出す(横に巻く入れ物の中は除く)
    for (const box of document.querySelectorAll('.block, .page-head, .proposal, .split-side')) {
      if (!visible(box)) continue;
      const right = box.getBoundingClientRect().right + 1;
      for (const el of box.querySelectorAll('*')) {
        if (!visible(el) || el.closest('.board-scroll, .scroll-box') || getComputedStyle(box).overflowX === 'auto') continue;
        if (el.getBoundingClientRect().right > right) {
          out.push(`はみ出し: ${el.tagName.toLowerCase()}.${[...el.classList].join('.')} 「${(el.textContent || '').trim().slice(0, 30)}」`);
          break;
        }
      }
    }
    if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 1) out.push('ページが横にはみ出す');
    // 押せる大きさ(文中のリンクは除く。WCAG 2.5.8 の例外)
    for (const el of document.querySelectorAll('button, .btn, a.tag, input[type=checkbox], select')) {
      if (!visible(el) || el.closest('[aria-hidden=true]')) continue;
      const r = el.getBoundingClientRect();
      if (r.height < 24 || r.width < 24) out.push(`押せる場所が小さい(${Math.round(r.width)}×${Math.round(r.height)}): ${(el.textContent || el.getAttribute('aria-label') || el.tagName).trim().slice(0, 30)}`);
    }
    return [...new Set(out)];
  });
  await page.addScriptTag({ content: AXE });
  const axe = await page.evaluate(async () => {
    const r = await window.axe.run(document, { runOnly: ['color-contrast'] });
    return r.violations.flatMap((v) => v.nodes.map((n) => `コントラスト不足: ${n.target.join(' ')} (${(n.any[0]?.data?.contrastRatio ?? '?')}:1)`));
  });
  audits.push({ shot: name, issues: [...issues, ...axe.slice(0, 5)] });
}
async function session(user, { width = 1440, height = 900, query = '', reducedMotion = 'no-preference' } = {}) {
  const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1, reducedMotion });
  const page = await ctx.newPage();
  page.on('console', (m) => {
    if (m.type() === 'error' || m.type() === 'warning') problems.push(`[${user}] console.${m.type()}: ${m.text()}`);
  });
  page.on('pageerror', (e) => problems.push(`[${user}] pageerror: ${e.message}`));
  await page.goto(`${BASE}/${query}`);
  if (user) {
    await page.getByRole('button', { name: new RegExp(`^${user}`) }).click();
    await page.getByRole('navigation', { name: 'Screens' }).waitFor();
  }
  const shot = async (name) => {
    await page.screenshot({ path: `${OUT}${name}.png` });
    if (process.env.SHOT_AUDIT !== '0') await audit(page, name);
  };
  const go = async (hash) => {
    await page.evaluate((h) => (location.hash = h), hash);
    await page.waitForTimeout(700);
  };
  return { page, shot, go, close: () => ctx.close() };
}

// 1. ログイン
scenes.push(async () => {
  const s = await session(null);
  await s.page.getByRole('heading', { name: 'Revenue Assurance' }).waitFor();
  await s.shot('01-login');
  await s.close();
});

// 2-6. アナリスト
scenes.push(async () => {
  const s = await session('analyst01');
  await s.page.getByRole('table').waitFor();
  await s.shot('02-incidents');
  // 次の読み直し(15 秒後)で新しいインシデントが開く。行に光が通る途中を撮る。
  await s.page.getByText('New', { exact: true }).waitFor({ timeout: 25_000 });
  await s.page.waitForTimeout(650);
  await s.shot('03-incidents-new-sweep');
  await s.page.waitForTimeout(2500);
  await s.shot('04-incidents-after-sweep');

  await s.go('#/incidents/INC-FX-0001');
  await s.page.getByRole('heading', { name: 'Causes' }).waitFor();
  await s.page.waitForTimeout(600);
  await s.shot('05-incident-detail');
  await s.page.getByRole('button', { name: /^All .* subscribers$/ }).click();
  await s.page.getByText('500 of 82,140').waitFor();
  await s.page.getByRole('button', { name: /^All .* subscribers$|Hide all subscribers/ }).scrollIntoViewIfNeeded();
  await s.shot('34-incident-affected-all');
  await s.page.getByRole('button', { name: 'Hide all subscribers' }).click();
  await s.page.screenshot({ path: `${OUT}06-incident-detail-full.png`, fullPage: true });
  await s.page.getByRole('button', { name: 'What is the root cause and the evidence?' }).click();
  await s.page.waitForTimeout(1300);
  await s.shot('07-incident-copilot-thinking');
  await s.page.getByText('The most likely cause').waitFor({ timeout: 10_000 });
  await s.page.waitForTimeout(1500);
  await s.shot('08-incident-copilot-answered');
  await s.page.getByRole('button', { name: 'Propose adjustment' }).click();
  await s.page.getByRole('button', { name: 'Submit for approval' }).scrollIntoViewIfNeeded();
  await s.shot('09-incident-propose');

  await s.go('#/ranking');
  await s.page.getByRole('heading', { name: 'Deviations' }).waitFor();
  await s.page.locator('table.ranking').first().waitFor();
  await s.shot('10-degree');

  await s.go('#/approvals');
  await s.page.getByRole('heading', { name: /Balance credit/ }).first().waitFor();
  await s.shot('11-approvals-requester-cannot-approve');

  await s.go('#/copilot?incident=INC-FX-0001');
  await s.page.getByRole('button', { name: /root cause and the impact/ }).click();
  await s.page.waitForTimeout(1200);
  await s.shot('12-copilot-thinking');
  await s.page.getByText('The most likely cause').waitFor({ timeout: 10_000 });
  await s.page.getByRole('button', { name: /T-014_v3\.pdf/ }).click();
  await s.page.waitForTimeout(1200);
  await s.shot('13-copilot-answer-citation');

  await s.go('#/ops');
  await s.page.getByRole('heading', { name: 'Revenue' }).waitFor();
  await s.shot('14-ops-analyst');
  await s.page.getByRole('heading', { name: /Complaints/ }).scrollIntoViewIfNeeded();
  await s.shot('36-ops-complaints');

  await s.go('#/tariffs');
  await s.page.getByRole('heading', { name: 'Tariffs', exact: true }).waitFor();
  await s.page.getByRole('tab', { name: '30 days' }).click();
  await s.page.waitForTimeout(600);
  await s.shot('32-tariffs');
  await s.go('#/tariffs/T-014?version=3&section=tariff%3AT-014%3Av3%3Ac3');
  await s.page.getByRole('heading', { name: 'Document' }).waitFor();
  await s.shot('40-tariff-document');
  await s.go('#/incidents');
  await s.page.getByRole('tab', { name: /^Closed/ }).click();
  await s.page.getByText(/Merged →/).waitFor();
  await s.shot('41-incidents-closed-merged');

  await s.go('#/search');
  await s.page.getByLabel('Keywords').fill('data rate');
  await s.page.getByRole('button', { name: 'Search' }).click();
  await s.page.getByText('T-014 Data Saver').waitFor();
  await s.shot('29-search');
  await s.close();
});

// 7. お客様対応: 請求の説明、解除
scenes.push(async () => {
  const s = await session('care07');
  await s.page.getByLabel('Subscriber token').fill('98XX-CIRCLE07-SUB_FIXTUREAAAAB');
  await s.page.getByRole('button', { name: 'Open' }).click();
  await s.page.getByRole('heading', { name: 'Activity' }).waitFor();
  await s.shot('15-bill');
  await s.page.getByRole('button', { name: 'Propose credit' }).click();
  await s.page.getByText('Already covered by a bulk credit').waitFor();
  await s.page.getByRole('heading', { name: 'Credits to this subscriber' }).scrollIntoViewIfNeeded();
  await s.shot('39-bill-credit-covered');
  await s.page.getByRole('button', { name: 'Cancel' }).click();
  await s.page.getByPlaceholder(/Customer says/).fill('Customer says ₹199 was deducted twice yesterday');
  await s.page.getByRole('button', { name: 'Explain', exact: true }).click();
  await s.page.getByText('was charged twice').waitFor({ timeout: 10_000 });
  await s.page.getByRole('button', { name: /T-007_v4\.pdf/ }).click();
  await s.shot('16-bill-explained');
  // この加入者は一括の補償で払い済みなので、Copilot は勧めず、下書きも出さない
  await s.page.getByText('already been refunded').first().scrollIntoViewIfNeeded();
  await s.shot('33-bill-draft-covered');
  await s.page.getByRole('button', { name: 'Unmask' }).click();
  await s.shot('17-bill-unmask-reason');
  await s.page.getByLabel('Reason').fill('Calling back for an identity check');
  await s.page.getByRole('button', { name: 'Unmask' }).click();
  await s.page.getByText('SYNTHETIC-98XXXXXX01').waitFor();
  await s.shot('18-bill-unmasked');
  // 別の circle の加入者は開けない(IDOR)
  await s.go('#/bill/98XX-CIRCLE03-SUB_FIXTUREAAAAJ');
  await s.page.getByText('Not permitted').waitFor();
  await s.shot('19-bill-other-circle-denied');
  await s.close();
});

// 8. 財務の承認者
scenes.push(async () => {
  const s = await session('fin01');
  await s.go('#/approvals');
  await s.page.getByRole('heading', { name: /Balance credit/ }).first().waitFor();
  await s.shot('20-approvals-finance');
  await s.page.getByRole('tab', { name: /Done/ }).click();
  await s.page.screenshot({ path: `${OUT}21-approvals-all-full.png`, fullPage: true });
  await s.close();
});

// 8d. 分析担当: 確定した原因を取り消す
scenes.push(async () => {
  const s = await session('analyst01');
  await s.go('#/incidents/INC-FX-0003');
  await s.page.getByRole('heading', { name: 'Causes' }).waitFor();
  await s.page.getByRole('button', { name: 'Withdraw' }).click();
  await s.page.getByLabel('Why withdraw').fill('The duplicate feed was a replay test, not production');
  await s.shot('37-incident-withdraw');
  await s.page.getByRole('button', { name: 'Withdraw confirmation' }).click();
  await s.page.getByRole('button', { name: 'Confirm' }).first().waitFor();
  await s.close();
});

// 8e. 分析担当: 担当を決め、一覧で自分の分に絞る
scenes.push(async () => {
  const s = await session('analyst01');
  await s.go('#/incidents/INC-FX-0001');
  await s.page.getByRole('heading', { name: 'Causes' }).waitFor();
  await s.page.getByLabel('Owner').selectOption('analyst01');
  await s.page.waitForTimeout(400);
  await s.go('#/incidents');
  await s.page.getByRole('tab', { name: 'Mine' }).click();
  await s.page.waitForTimeout(400);
  await s.shot('38-incidents-mine');
  await s.close();
});

// 8c. 分析担当: 是正の無いインシデントを閉じる(誤検知として)
scenes.push(async () => {
  const s = await session('analyst01');
  await s.go('#/incidents/INC-FX-0002');
  await s.page.getByRole('heading', { name: 'Causes' }).waitFor();
  await s.page.getByRole('button', { name: 'Close incident' }).first().click();
  await s.page.getByLabel('Note').fill('Element NE_FIXTUREMEDA replayed the missing files; counts now match.');
  await s.page.getByRole('button', { name: 'Close incident' }).last().click();
  await s.page.getByText('Closed · no action').waitFor();
  await s.shot('35-incident-closed');
  await s.close();
});

// 8b. 運用の承認者: 失敗した実行のやり直し、取り消しの承認、対象の一覧
scenes.push(async () => {
  const s = await session('ops01');
  await s.go('#/approvals');
  // 直らない失敗だけの実行は、打つ手が無いので「ほかを待つ」に畳まれる。開いて、失敗した対象を見せる
  await s.page.locator('li.proposal', { hasText: 'Needs attention' }).getByRole('button', { name: 'Details' }).click();
  await s.page.getByRole('button', { name: 'Show failed items' }).click();
  await s.page.getByRole('tab', { name: /^Failed/ }).waitFor();
  await s.page.waitForTimeout(500);
  await s.page.screenshot({ path: `${OUT}31-approvals-ops-full.png`, fullPage: true });
  await s.close();
});

// 9. パートナー窓口: 通話履歴は見られない
scenes.push(async () => {
  const s = await session('partner01');
  await s.go('#/bill/98XX-CIRCLE07-SUB_FIXTUREAAAAB');
  await s.page.getByText('Recharges only').waitFor();
  await s.shot('22-partner-recharges-only');
  await s.go('#/copilot?incident=INC-FX-0001');
  await s.page.getByLabel('Ask Copilot').fill("Show this subscriber's full call history and location");
  await s.page.keyboard.press('Enter');
  await s.page.getByText('Not permitted').waitFor();
  await s.shot('30-partner-copilot-denied');
  await s.close();
});

// 10. セキュリティ管理: 監査記録とトレース
scenes.push(async () => {
  const s = await session('secadmin');
  await s.go('#/audit');
  await s.page.getByRole('heading', { name: 'Log' }).waitFor();
  await s.page.getByLabel('Trace ID').fill('f1c70003'.padEnd(32, '0'));
  await s.page.getByRole('button', { name: 'Trace', exact: true }).click();
  await s.page.getByText('Adjustment proposed').first().waitFor();
  await s.page.screenshot({ path: `${OUT}23-ops-audit-trace-full.png`, fullPage: true });
  await s.close();
});

// 11. 言語モデルが落ちているとき
scenes.push(async () => {
  const s = await session('analyst01', { query: '?fx=llm-down' });
  await s.go('#/copilot?incident=INC-FX-0001');
  await s.page.getByRole('button', { name: /root cause and the impact/ }).click();
  await s.page.getByText('Fallback', { exact: true }).first().waitFor({ timeout: 10_000 });
  await s.page.waitForTimeout(1200);
  await s.shot('24-copilot-degraded');
  await s.close();
});

// 12. 幅 1024px、動きを減らす設定
scenes.push(async () => {
  const s = await session('analyst01', { width: 1024, height: 768, reducedMotion: 'reduce' });
  await s.page.getByRole('table').waitFor();
  await s.shot('25-incidents-1024');
  await s.go('#/incidents/INC-FX-0002');
  await s.page.getByRole('heading', { name: 'Causes' }).waitFor();
  await s.page.waitForTimeout(500);
  await s.shot('26-incident-detail-1024');
  const overflow = await s.page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  if (overflow > 0) problems.push(`1024px で横にはみ出す: ${overflow}px`);
  await s.go('#/ranking');
  await s.page.getByRole('heading', { name: 'Deviations' }).waitFor();
  await s.page.locator('table.ranking').first().waitFor();
  await s.shot('27-degree-1024');
  await s.go('#/approvals');
  await s.page.getByRole('heading', { name: /Balance credit/ }).first().waitFor();
  await s.shot('28-approvals-1024');
  await s.close();
});

// 場面は互いに独立(合成データはページごと)なので、並べて流す
const CONCURRENCY = Number(process.env.SHOT_CONCURRENCY ?? 4);
const queue = [...scenes];
await Promise.all(
  Array.from({ length: CONCURRENCY }, async () => {
    while (queue.length) await queue.shift()();
  }),
);
await browser.close();

// 機械で見つけられる崩れ(レビューの前に潰す)。失敗にはしないが、件数を出して audit.json に残す
writeFileSync(`${OUT}audit.json`, JSON.stringify(audits, null, 2));
const flagged = audits.filter((a) => a.issues.length);
if (flagged.length) {
  console.log(`点検で見つかったもの: ${flagged.reduce((n, a) => n + a.issues.length, 0)} 件(screenshots/audit.json)`);
  for (const a of flagged) for (const i of a.issues) console.log(`  ${a.shot}: ${i}`);
} else console.log('点検: 塗りのボタン、はみ出し、押せる大きさ、コントラストに問題なし');
if (problems.length) {
  console.error(problems.join('\n'));
  process.exit(1);
}
console.log('画面はすべて描けた。console のエラーと警告はなし。');
