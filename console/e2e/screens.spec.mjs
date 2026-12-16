// 画面の写しと点検。@playwright/test が場面ごとに並べて流す(npx playwright test)。
// 合成データのモード(npm run dev:fixtures、5173)を開き、各画面を screenshots/ に写す。写すたびに点検する:
// - axe(@axe-core/playwright)の色のコントラスト
// - axe の押せる場所の大きさ(WCAG 2.5.8。24px 未満でも周りに余白があれば合格、という例外を含む)
// - この画面の決まり(axe に無いもの): 塗りのボタンは1つ、面から中身がはみ出さない(参考)
// 見つかったものは screenshots/audit.jsonl に1行ずつ残す(失敗にはしない。レビューの前に潰すための一覧)。
// console のエラーと警告は失敗にする。
import { test, expect } from '@playwright/test';
import { AxeBuilder } from '@axe-core/playwright';
import { appendFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const BASE = process.env.CONSOLE_URL ?? 'http://localhost:5173';
const OUT = fileURLToPath(new URL('../screenshots/', import.meta.url));
mkdirSync(OUT, { recursive: true });
let B; // この worker のブラウザ(@playwright/test の browser)

/** この画面の決まりの点検(axe に無いもの)。 */
async function rules(page) {
  return page.evaluate(() => {
    const out = [];
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      const st = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
    };
    const primaries = [...document.querySelectorAll('.btn.primary:not(:disabled)')].filter(visible);
    if (primaries.length > 1) out.push(`塗りのボタンが ${primaries.length} つ: ${primaries.map((b) => b.textContent.trim()).join(' / ')}`);
    for (const box of document.querySelectorAll('.block, .page-head, .proposal, .split-side')) {
      if (!visible(box) || getComputedStyle(box).overflowX === 'auto') continue;
      const right = box.getBoundingClientRect().right + 1;
      for (const el of box.querySelectorAll('*')) {
        // 絶対配置・固定配置(飾りや浮かぶもの)は、意図して外に出ることがあるので数えない
        if (!visible(el) || el.closest('.board-scroll, .scroll-box') || ['absolute', 'fixed'].includes(getComputedStyle(el).position)) continue;
        if (el.getBoundingClientRect().right > right) {
          out.push(`はみ出し: ${el.tagName.toLowerCase()}.${[...el.classList].join('.')} 「${(el.textContent || '').trim().slice(0, 30)}」`);
          break;
        }
      }
    }
    if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 1) out.push('ページが横にはみ出す');
    // 行の中で、隣どうしの中身が重なる(列が潰れて文字がくっつく)
    for (const row of document.querySelectorAll('li, tr, .figures > div, .compact-line, .exec-row')) {
      if (!visible(row)) continue;
      const kids = [...row.children].filter((k) => visible(k) && (k.textContent || '').trim());
      for (let i = 0; i < kids.length; i++)
        for (let j = i + 1; j < kids.length; j++) {
          const a = kids[i].getBoundingClientRect();
          const b = kids[j].getBoundingClientRect();
          const w = Math.min(a.right, b.right) - Math.max(a.left, b.left);
          const h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
          if (w > 2 && h > 2) out.push(`重なり: 「${kids[i].textContent.trim().slice(0, 20)}」と「${kids[j].textContent.trim().slice(0, 20)}」`);
        }
    }
    // 欄の幅より中身が広い(細い列で文字がはみ出し、隣とくっつく)。省略(ellipsis)と、欄そのものが巻くものは除く(横に巻く表の中の欄は調べる)
    for (const el of document.querySelectorAll('li > *, td, th, .figures dd')) {
      if (!visible(el) || el.clientWidth === 0) continue;
      const st = getComputedStyle(el);
      if (st.overflowX !== 'visible' || st.textOverflow === 'ellipsis') continue;
      if (el.scrollWidth > el.clientWidth + 2) out.push(`欄からあふれる(${el.scrollWidth}>${el.clientWidth}): 「${(el.textContent || '').trim().slice(0, 30)}」`);
    }
    // 欄が潰れて、文が1文字ずつの縦長になる(列の幅の決め方で、残りの列が細くなりすぎたとき)
    for (const el of document.querySelectorAll('td, th, li > *, .figures dd')) {
      if (!visible(el)) continue;
      const text = (el.textContent || '').trim();
      const lh = parseFloat(getComputedStyle(el).lineHeight) || 20;
      if (text.length > 10 && el.clientWidth < 72 && el.scrollHeight > lh * 4) out.push(`欄が潰れて縦に長い(幅 ${el.clientWidth}px): 「${text.slice(0, 20)}」`);
    }
    return [...new Set(out)];
  });
}

async function audit(page, name) {
  const issues = await rules(page);
  // 判定は標準の規則に任せる(自作で WCAG より厳しくしない)
  const axe = await new AxeBuilder({ page }).withRules(['color-contrast', 'target-size']).analyze();
  for (const v of axe.violations)
    for (const n of v.nodes)
      issues.push(
        v.id === 'color-contrast'
          ? `コントラスト不足: ${n.target.join(' ')} (${n.any[0]?.data?.contrastRatio ?? '?'}:1)`
          : `押せる場所が小さい(WCAG 2.5.8): ${n.target.join(' ')}`,
      );
  for (const i of issues) appendFileSync(`${OUT}audit.jsonl`, JSON.stringify({ shot: name, issue: i }) + '\n');
}

async function session(user, { width = 1440, height = 900, query = '', reducedMotion = 'no-preference' } = {}) {
  const ctx = await B.newContext({ viewport: { width, height }, deviceScaleFactor: 1, reducedMotion });
  const page = await ctx.newPage();
  const problems = [];
  page.on('console', (m) => {
    if (m.type() === 'error' || m.type() === 'warning') problems.push(`console.${m.type()}: ${m.text()}`);
  });
  page.on('pageerror', (e) => problems.push(`pageerror: ${e.message}`));
  await page.goto(`${BASE}/${query}`);
  if (user) {
    // クイックログイン: 合言葉を入れてから選ぶ(合成データ版は何でも通る)。主の流れで使わない役割は「Other roles」に畳んである
    await page.getByLabel('Passphrase').fill('fixture');
    const pick = page.getByRole('button', { name: new RegExp(`^${user}`) });
    if (!(await pick.isVisible())) await page.getByText('Other roles').click();
    await pick.click();
    await page.getByRole('navigation', { name: 'Screens' }).waitFor();
  }
  const shot = async (name) => {
    await page.mouse.move(0, 0);
    await page.screenshot({ path: `${OUT}${name}.png` });
    if (process.env.SHOT_AUDIT !== '0') await audit(page, name);
  };
  const go = async (hash) => {
    await page.evaluate((h) => (location.hash = h), hash);
    await page.waitForTimeout(700);
  };
  return {
    page,
    shot,
    go,
    close: async () => {
      await ctx.close();
      expect(problems, 'console のエラーと警告').toEqual([]);
    },
  };
}

test('1. ログイン', async ({ browser }) => {
  B = browser;
  const s = await session(null);
  await s.page.getByRole('heading', { name: 'Revenue Assurance' }).waitFor();
  await s.shot('01-login');
  await s.close();
});

test('2-6. アナリスト', async ({ browser }) => {
  B = browser;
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
  // 一括の補償と巻き戻しは承認待ちなので、選べるのは精算の保留。要る欄を埋めた状態を写す
  await s.page.getByLabel('Partner', { exact: true }).fill('P-031');
  await s.page.getByLabel('Usage date').fill('2026-12-13');
  await s.page.getByLabel(/^Reason/).last().fill('Hold the partner settlement until the counts match.');
  await s.page.getByLabel(/^Rollback plan/).fill('Release the hold once the partner re-sends the file.');
  // 同じ相手先 × 使用日の保留が既にあることを、確かめ終えた状態を写す
  await s.page.getByText('is already held').waitFor();
  await s.page.getByRole('button', { name: 'Submit for approval' }).scrollIntoViewIfNeeded();
  await s.shot('09-incident-propose');

  await s.go('#/ranking');
  await s.page.getByRole('heading', { name: 'Deviations' }).waitFor();
  await s.page.locator('table.ranking').first().waitFor();
  await s.shot('10-degree');

  await s.go('#/approvals');
  await s.page.getByRole('heading', { name: /Balance credit/ }).first().waitFor();
  await s.shot('11-approvals-requester-cannot-approve');

  await s.go('#/ops');
  await s.page.getByRole('heading', { name: 'Revenue' }).waitFor();
  await s.shot('14-ops-analyst');
  // 苦情のまとまりを画面の上端に合わせて、中身(サークル別・プラン別)まで写す
  await s.page.getByRole('heading', { name: /Complaints/ }).evaluate((el) => el.closest('section')?.scrollIntoView({ block: 'start' }));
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

test('7. お客様対応: 請求の説明、解除', async ({ browser }) => {
  B = browser;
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

test('8. 財務の承認者', async ({ browser }) => {
  B = browser;
  const s = await session('fin01');
  await s.go('#/approvals');
  await s.page.getByRole('heading', { name: /Balance credit/ }).first().waitFor();
  await s.shot('20-approvals-finance');
  await s.page.getByRole('tab', { name: /Done/ }).click();
  await s.page.screenshot({ path: `${OUT}21-approvals-all-full.png`, fullPage: true });
  await s.close();
});

test('8d. 分析担当: 確定した原因を取り消す', async ({ browser }) => {
  B = browser;
  const s = await session('analyst01');
  await s.go('#/incidents/INC-FX-0003');
  await s.page.getByRole('heading', { name: 'Causes' }).waitFor();
  await s.page.getByRole('button', { name: 'Withdraw' }).click();
  await s.page.getByLabel('Why withdraw').fill('The duplicate feed was a replay test, not production');
  await s.shot('37-incident-withdraw');
  // この件には是正が出ているので、残ることを分かったうえでだけ取り消せる
  await s.page.getByLabel(/Withdraw anyway/).check();
  await s.page.getByRole('button', { name: 'Withdraw confirmation' }).click();
  await s.page.getByRole('button', { name: 'Confirm' }).first().waitFor();
  await s.close();
});

test('8e. 分析担当: 担当を決め、一覧で自分の分に絞る', async ({ browser }) => {
  B = browser;
  const s = await session('analyst01');
  await s.go('#/incidents/INC-FX-0001');
  await s.page.getByRole('heading', { name: 'Causes' }).waitFor();
  // 担当は、見出しの「More」の中
  await s.page.locator('.more-menu > summary').click();
  await s.page.getByLabel('Owner').selectOption('analyst01');
  await s.page.waitForTimeout(400);
  await s.go('#/incidents');
  await s.page.getByRole('tab', { name: 'Mine' }).click();
  await s.page.waitForTimeout(400);
  await s.shot('38-incidents-mine');
  await s.close();
});

test('8c. 分析担当: 是正の無いインシデントを閉じる(誤検知として)', async ({ browser }) => {
  B = browser;
  const s = await session('analyst01');
  await s.go('#/incidents/INC-FX-0002');
  await s.page.getByRole('heading', { name: 'Causes' }).waitFor();
  await s.page.locator('.more-menu > summary').click();
  await s.page.getByRole('button', { name: 'Close incident' }).first().click();
  await s.page.getByLabel('Note').fill('Element NE_FIXTUREMEDA replayed the missing files; counts now match.');
  await s.page.getByRole('button', { name: 'Close incident' }).last().click();
  await s.page.getByText('Closed · no action').waitFor();
  await s.shot('35-incident-closed');
  await s.close();
});

test('8b. 運用の承認者: 失敗した実行のやり直し、取り消しの承認、対象の一覧', async ({ browser }) => {
  B = browser;
  const s = await session('ops01');
  await s.go('#/approvals');
  // 運用の承認者に打つ手の無い要対応は畳まれる。畳んだ行から、失敗した対象を見せる
  await s.page.locator('li.proposal', { hasText: 'Needs attention' }).getByRole('button', { name: 'Show failed items' }).click();
  await s.page.getByRole('tab', { name: /^Failed/ }).waitFor();
  await s.page.waitForTimeout(500);
  await s.page.screenshot({ path: `${OUT}31-approvals-ops-full.png`, fullPage: true });
  await s.close();
});

test('9. パートナー窓口: 通話履歴は見られない', async ({ browser }) => {
  B = browser;
  const s = await session('partner01');
  await s.go('#/bill/98XX-CIRCLE07-SUB_FIXTUREAAAAB');
  await s.page.getByText('Recharges only').waitFor();
  await s.shot('22-partner-recharges-only');
  await s.close();
});

test('14. ライブ: 流れの出来事が上に足されていく', async ({ browser }) => {
  B = browser;
  const s = await session('analyst01');
  await s.go('#/live');
  await s.page.getByText('Received').first().waitFor();
  await s.page.waitForTimeout(12000);
  await s.shot('45-live');
  await s.close();
});

test('15. ライブ: 開いたままの画面は、黙って止まったつなぎを見切ってつなぎ直す', async ({ browser }) => {
  test.setTimeout(90_000);
  B = browser;
  const s = await session('analyst01', { query: '?fx=live-stall' });
  await s.go('#/live');
  const rows = s.page.locator('.live-log > li');
  await s.page.waitForTimeout(5000);
  expect(await rows.count()).toBe(0);
  // 流れ図が 15 秒来なければ見切る。つなぎ直した後は流れる
  await expect(rows.first()).toBeVisible({ timeout: 30_000 });
  await s.close();
});

test('10. セキュリティ管理: 監査記録とトレース', async ({ browser }) => {
  B = browser;
  const s = await session('secadmin');
  await s.go('#/audit');
  await s.page.getByRole('heading', { name: 'Log' }).waitFor();
  await s.page.getByLabel('Trace ID').fill('f1c70003'.padEnd(32, '0'));
  await s.page.getByRole('button', { name: 'Trace', exact: true }).click();
  await s.page.getByText('Adjustment proposed').first().waitFor();
  await s.page.screenshot({ path: `${OUT}23-ops-audit-trace-full.png`, fullPage: true });
  await s.close();
});

test('11. 言語モデルが落ちているとき', async ({ browser }) => {
  B = browser;
  const s = await session('analyst01', { query: '?fx=llm-down' });
  await s.go('#/incidents/INC-FX-0001');
  await s.page.getByRole('button', { name: /root cause and the evidence/ }).click();
  await s.page.getByText('Fallback', { exact: true }).first().waitFor({ timeout: 10_000 });
  await s.page.waitForTimeout(1200);
  await s.shot('24-copilot-degraded');
  await s.close();
});

test('13. 幅 1280px・1536px・1920px: 列の幅が変わる所', async ({ browser }) => {
  B = browser;
  for (const width of [1280, 1536, 1920]) {
    const s = await session('analyst01', { width, height: 900 });
    await s.page.getByRole('table').waitFor();
    await s.shot(`42-incidents-${width}`);
    if (width === 1280) {
      await s.go('#/incidents/INC-FX-0003');
      await s.page.getByRole('heading', { name: 'Causes' }).waitFor();
      await s.page.waitForTimeout(500);
      await s.shot('43-incident-detail-1280');
      await s.go('#/approvals');
      await s.page.getByRole('heading', { name: /Balance credit/ }).first().waitFor();
      await s.shot('44-approvals-1280');
    }
    await s.close();
  }
});

test('12. 幅 1024px、動きを減らす設定', async ({ browser }) => {
  B = browser;
  const s = await session('analyst01', { width: 1024, height: 768, reducedMotion: 'reduce' });
  await s.page.getByRole('table').waitFor();
  await s.shot('25-incidents-1024');
  await s.go('#/incidents/INC-FX-0002');
  await s.page.getByRole('heading', { name: 'Causes' }).waitFor();
  await s.page.waitForTimeout(500);
  await s.shot('26-incident-detail-1024');
  await s.go('#/ranking');
  await s.page.getByRole('heading', { name: 'Deviations' }).waitFor();
  await s.page.locator('table.ranking').first().waitFor();
  await s.shot('27-degree-1024');
  await s.go('#/approvals');
  await s.page.getByRole('heading', { name: /Balance credit/ }).first().waitFor();
  await s.shot('28-approvals-1024');
  await s.close();
});
