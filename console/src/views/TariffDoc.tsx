// タリフ文書の全文。請求が条項どおりか(B2)、料金変更のどれが異常に合うか(T1)を、条項そのもので確かめる画面。
// 引用や検索の結果から開いたときは、その条項を示す。
import { useEffect } from 'react';
import { href, navigate, useApi, useAsync } from '../lib/app';
import { formatAmount, formatTime } from '../lib/format';
import { Async, PageHead } from '../components/bits';

export function TariffDocView({ id, query }: { id: string; query: URLSearchParams }) {
  const api = useApi();
  const version = query.get('version') ?? undefined;
  const at = version ? undefined : (query.get('at') ?? undefined);
  const section = query.get('section');
  const state = useAsync((s) => api.tariffDocument(id, { version, at }, s), [id, version, at]);

  // 示す条項まで送る
  useEffect(() => {
    if (state.data && section) document.getElementById(`sec-${section}`)?.scrollIntoView({ block: 'center' });
  }, [state.data, section]);

  return (
    <>
      <p className="crumb">
        <a href={href('tariffs')}>Tariffs</a> / <span className="mono">{id}</span>
      </p>
      <Async state={state}>
        {(d) => (
          <>
            <PageHead
              title={
                <>
                  <span className="mono">{d.tariff_id}</span> {d.name}
                </>
              }
              sub={
                <span className="meta num">
                  {d.effective_from && `In force from ${formatTime(d.effective_from)}`}
                  {d.source_doc && <span className="mono"> · {d.source_doc}</span>}
                  {d.circles.length > 0 && ` · ${d.circles.join(', ')}`}
                </span>
              }
              right={
                d.versions.length > 1 && (
                  <div className="segmented" role="tablist" aria-label="Version">
                    {d.versions.map((v) => (
                      <button
                        key={v.version}
                        type="button"
                        role="tab"
                        aria-selected={v.version === d.version}
                        className={v.version === d.version ? 'on' : ''}
                        onClick={() => navigate(`#/tariffs/${encodeURIComponent(d.tariff_id)}?version=${encodeURIComponent(v.version)}`)}
                      >
                        v{v.version}
                      </button>
                    ))}
                  </div>
                )
              }
            />
            <section className={`block${section ? '' : ' lead'}`} aria-labelledby="h-rates">
              <h2 id="h-rates">Rates{d.pack_price !== null && <span className="tag">Pack {formatAmount(d.pack_price)}</span>}</h2>
              <table className="rows">
                <thead>
                  <tr>
                    <th scope="col">Service</th>
                    <th scope="col">Rating group</th>
                    <th scope="col" className="r">Price</th>
                  </tr>
                </thead>
                <tbody>
                  {d.rates.map((r) => (
                    <tr key={r.service + r.rating_group}>
                      <th scope="row">{r.service}</th>
                      <td>
                        {r.rating_group}
                        {d.zero_rated_groups.includes(r.rating_group) && <span className="tag">Zero-rated</span>}
                      </td>
                      <td className="r num">
                        {formatAmount(r.price_per_unit)} / {r.unit_size === 1 ? r.unit : `${r.unit_size} ${r.unit}`}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
            <section className="block" aria-labelledby="h-clauses">
              <h2 id="h-clauses">Document</h2>
              <ol className="clauses">
                {d.sections.map((x) => (
                  <li key={x.doc_id} id={`sec-${x.doc_id}`} className={x.doc_id === section ? 'picked' : undefined}>
                    <h3>{x.title}</h3>
                    <p className="clause-body">{x.body}</p>
                    {x.source_ref && <p className="mono faint small">{x.source_ref}</p>}
                  </li>
                ))}
              </ol>
            </section>
          </>
        )}
      </Async>
    </>
  );
}
