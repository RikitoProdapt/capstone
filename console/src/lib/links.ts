// 画面の間のリンク(部品と画面の両方から使う)。

/** 引用の doc_id(tariff:T-014:v3:c3)から、開く先。 */
export function tariffDocHref(docId: string): string | null {
  const m = /^tariff:([^:]+):v([^:]+)(?::.*)?$/.exec(docId);
  return m ? `#/tariffs/${encodeURIComponent(m[1]!)}?version=${encodeURIComponent(m[2]!)}&section=${encodeURIComponent(docId)}` : null;
}
