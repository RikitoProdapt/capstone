// 検索。タリフ文書・過去のインシデント・苦情を、プラン・サークル・日付で絞って探す。
import { useState, type FormEvent } from 'react';
import type { SearchQuery } from '../api/types';
import { tariffDocHref } from '../lib/links';
import { href, useApi, useAsync, useSession } from '../lib/app';
import { hasRole } from '../lib/logic';
import type { SearchResult } from '../api/types';
import { Async, PageHead } from '../components/bits';

const KIND: Record<string, string> = { tariff_clause: 'Tariff', complaint: 'Complaint', incident: 'Incident', fraud_note: 'Fraud note' };

/** 結果から開く先。インシデントは詳細、タリフは文書の全文のその条項。苦情は開く先が無い(苦情の画面が無い)。 */
function link(d: SearchResult): string | null {
  if (d.kind === 'incident') {
    const id = d.source_ref ?? d.doc_id.replace(/^incident:/, '');
    return /^INC-/.test(id) ? href('incidents', id) : null;
  }
  if (d.kind === 'tariff_clause') return tariffDocHref(d.doc_id) ?? (d.plan ? `#/tariffs?plan=${encodeURIComponent(d.plan)}` : null);
  return null;
}

export function SearchView() {
  const { me } = useSession();
  const [f, setF] = useState({ q: '', kind: '', plan: '', circle: '', date_from: '', date_to: '' });
  const [query, setQuery] = useState<SearchQuery | null>(null);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  function submit(e: FormEvent) {
    e.preventDefault();
    setQuery({ q: f.q.trim(), kind: f.kind || undefined, plan: f.plan.trim() || undefined, circle: f.circle.trim() || undefined, date_from: f.date_from || undefined, date_to: f.date_to || undefined });
  }

  return (
    <>
      <PageHead title="Search" />
      <form className="search-form" onSubmit={submit} role="search">
        <label className="grow">
          Keywords
          <input value={f.q} onChange={set('q')} required minLength={2} maxLength={300} />
        </label>
        <label>
          Type
          <select value={f.kind} onChange={set('kind')}>
            <option value="">All</option>
            <option value="tariff_clause">Tariff</option>
            <option value="incident">Incident</option>
            <option value="complaint">Complaint</option>
            {hasRole(me, 'fraud_investigator') && <option value="fraud_note">Fraud note</option>}
          </select>
        </label>
        <label>
          Plan
          <input className="mono" value={f.plan} onChange={set('plan')} placeholder="T-014" pattern="[A-Za-z0-9_.\-]{1,32}" />
        </label>
        <label>
          Circle
          <input className="mono" value={f.circle} onChange={set('circle')} placeholder="CIRCLE07" pattern="CIRCLE[0-9]{2}" />
        </label>
        <label>
          From
          <input type="date" value={f.date_from} onChange={set('date_from')} />
        </label>
        <label>
          To
          <input type="date" value={f.date_to} onChange={set('date_to')} />
        </label>
        <button type="submit" className="btn primary">
          Search
        </button>
      </form>
      {query && <Results key={JSON.stringify(query)} query={query} />}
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
              Keyword search only
            </p>
          )}
          {r.results.length === 0 ? (
            <p className="state dim">No results</p>
          ) : (
            <ul className="results">
              {r.results.map((d) => (
                <li key={d.doc_id}>
                  <p>
                    <strong>{link(d) ? <a href={link(d)!}>{d.title}</a> : d.title}</strong>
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
