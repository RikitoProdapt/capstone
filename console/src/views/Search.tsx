// 検索。タリフ文書・過去のインシデント・苦情を、プラン・サークル・日付で絞って探す。
import { useState, type FormEvent } from 'react';
import type { SearchQuery } from '../api/types';
import { useApi, useAsync } from '../lib/app';
import { Async, PageHead } from '../components/bits';

const KIND: Record<string, string> = { tariff_clause: 'タリフ文書', complaint: '苦情', incident: 'インシデント', fraud_note: '不正調査のメモ' };

export function SearchView() {
  const [f, setF] = useState({ q: '', kind: '', plan: '', circle: '', date_from: '', date_to: '' });
  const [query, setQuery] = useState<SearchQuery | null>(null);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  function submit(e: FormEvent) {
    e.preventDefault();
    setQuery({ q: f.q.trim(), kind: f.kind || undefined, plan: f.plan.trim() || undefined, circle: f.circle.trim() || undefined, date_from: f.date_from || undefined, date_to: f.date_to || undefined });
  }

  return (
    <>
      <PageHead title="検索" sub="タリフ文書、過去のインシデント、苦情を探します。電話番号などの平文は入れられません(トークンで指定します)。" />
      <form className="search-form" onSubmit={submit} role="search">
        <label className="grow">
          語
          <input value={f.q} onChange={set('q')} required minLength={2} maxLength={300} />
        </label>
        <label>
          種類
          <select value={f.kind} onChange={set('kind')}>
            <option value="">すべて</option>
            <option value="tariff_clause">タリフ文書</option>
            <option value="incident">インシデント</option>
            <option value="complaint">苦情</option>
          </select>
        </label>
        <label>
          プラン
          <input className="mono" value={f.plan} onChange={set('plan')} placeholder="T-014" pattern="[A-Za-z0-9_.\-]{1,32}" />
        </label>
        <label>
          サークル
          <input className="mono" value={f.circle} onChange={set('circle')} placeholder="CIRCLE07" pattern="CIRCLE[0-9]{2}" />
        </label>
        <label>
          日付(から)
          <input type="date" value={f.date_from} onChange={set('date_from')} />
        </label>
        <label>
          日付(まで)
          <input type="date" value={f.date_to} onChange={set('date_to')} />
        </label>
        <button type="submit" className="btn primary">
          探す
        </button>
      </form>
      {query ? <Results key={JSON.stringify(query)} query={query} /> : <p className="state dim">語を入れて探します。</p>}
    </>
  );
}

function Results({ query }: { query: SearchQuery }) {
  const api = useApi();
  const state = useAsync((s) => api.search(query, s), []);
  return (
    <Async state={state}>
      {(r) => (
        <>
          {r.mode !== 'hybrid' && (
            <p className="stale" role="status">
              意味の検索が使えないため、キーワードだけで探しています。
            </p>
          )}
          {r.results.length === 0 ? (
            <p className="state dim">当てはまる文書はありません。</p>
          ) : (
            <ul className="results">
              {r.results.map((d) => (
                <li key={d.doc_id}>
                  <p>
                    <strong>{d.title}</strong>
                    <span className="tag">{KIND[d.kind] ?? d.kind}</span>
                  </p>
                  <p className="dim">{d.snippet}</p>
                  <p className="mono faint small">{[d.source_ref, d.plan, d.circle, d.doc_date].filter(Boolean).join('  ')}</p>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Async>
  );
}
