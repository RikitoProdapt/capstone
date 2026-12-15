// screenshots/audit.jsonl(画面の点検の結果)を、種類ごとの件数と一覧にまとめて出す。
import { existsSync, readFileSync } from 'node:fs';

const file = new URL('../screenshots/audit.jsonl', import.meta.url);
const rows = existsSync(file) ? readFileSync(file, 'utf8').trim().split('\n').filter(Boolean).map((l) => JSON.parse(l)) : [];
if (!rows.length) {
  console.log('点検: 塗りのボタン、はみ出し、押せる大きさ、コントラストに問題なし');
  process.exit(0);
}
const kind = (i) => i.replace(/[(:「].*$/, '').trim();
const counts = {};
for (const r of rows) counts[kind(r.issue)] = (counts[kind(r.issue)] ?? 0) + 1;
console.log(`点検で見つかったもの: ${rows.length} 件`);
for (const [k, n] of Object.entries(counts).sort((a, b) => b[1] - a[1])) console.log(`  ${n}\t${k}`);
for (const r of rows.sort((a, b) => a.shot.localeCompare(b.shot))) console.log(`  ${r.shot}: ${r.issue}`);
