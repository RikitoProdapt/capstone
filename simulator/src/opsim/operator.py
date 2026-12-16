"""通信会社の側の操作ページ: 障害を起こす・止める、流量を変える(デモで、人がブラウザから操作する)。

収益保証のシステム(製品の画面)の機能ではない。通信会社の側で起きることを再現するための、carrier-simulator の道具。
送り手と同じ状態の置き場(OPSIM_LIVE_STATE。Azure では共有 /state)の指示のファイルに書き、送り手が1秒以内に読む。
CLI(opsim.inject)と同じ中身なので、どちらから起こしたものも同じ一覧に並ぶ。

    OPSIM_OPERATOR_PASSWORD_FILE=<合言葉のファイル> uvicorn opsim.operator:app --port 8000   # /carrier/ に出る

合言葉(HTTP の Basic 認証。名前は何でもよい)が無ければ起きない(守りの無いまま外に出さない)。
"""

from __future__ import annotations

import base64
import json
import os
import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import inject
from .common import resolve

PREFIX = "/carrier"

# 場面の説明(docs/live-operator.md の「障害を起こす」)
SCENARIO_TEXT = {
    "GT1": "料金設定の誤り: ローミングのデータが文書の3倍で課金される(取りすぎ。苦情が来る)",
    "GT2": "中継の欠落: ゲートウェイが記録を落とし、ファイルごと消えることもある(取り漏れ)",
    "GT3": "二重課金: 直近1時間のファイルが読み直され、同じ利用が2回引かれる(苦情が来る)",
    "GT4": "相手先の欠落: ローミングが未課金で届き、翌日の精算と合わない",
    "GT5": "0円の不正: クラスタの回線が zero-rating を悪用して数 GB を流す",
    "C1": "ファイルが丸ごと消える(連番の抜け)",
    "C2": "運ぶ途中で記録が落ちる(ファイルの件数の差)",
    "C3": "中継の出口で記録が落ちる(中継の入出の差)",
    "C4": "相手先の記録が少しずつ届かない(翌日の精算の不一致)",
    "D2": "装置のファイルが30分遅れて届く",
    "D3": "装置1台のファイルが届かなくなる",
    "D4": "全部の装置のファイルが届かなくなる",
    "D5": "量が3倍になる",
    "D6": "量がゆっくり減っていく",
    "D7": "装置1台が60分止まり、溜まった分がまとめて届く",
    "D8": "装置のファイルが90分遅れて届く(判断の済んだ時間帯に後から届く)",
}


def _state() -> Path:
    return resolve(os.environ.get("OPSIM_LIVE_STATE", "data/runtime/live"))


def _password() -> str:
    f = os.environ.get("OPSIM_OPERATOR_PASSWORD_FILE")
    pw = Path(f).read_text(encoding="utf-8").strip() if f else os.environ.get("OPSIM_OPERATOR_PASSWORD", "")
    if len(pw) < 12:
        raise SystemExit("合言葉(OPSIM_OPERATOR_PASSWORD_FILE か OPSIM_OPERATOR_PASSWORD、12 文字以上)が無いので起きない")
    return pw


PASSWORD = _password()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def guard(request: Request) -> None:
    h = request.headers.get("authorization", "")
    ok = False
    if h.startswith("Basic "):
        try:
            _, _, pw = base64.b64decode(h[6:]).decode("utf-8").partition(":")
            ok = secrets.compare_digest(pw.encode(), PASSWORD.encode())
        except ValueError:
            ok = False
    if not ok:
        raise HTTPException(401, "合言葉が要る", headers={"WWW-Authenticate": 'Basic realm="carrier", charset="UTF-8"'})


class Start(BaseModel):
    scenario: str
    minutes: float | None = None


class Stop(BaseModel):
    id: str


class Rate(BaseModel):
    peak_rate: float
    flat: bool = False


@app.get(PREFIX + "/api/state", dependencies=[Depends(guard)])
def state() -> dict:
    st = _state()
    path = st / inject.CONTROL_FILE
    ctl = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"items": []}
    applied = inject.statuses(st)
    items = []
    for it in reversed(ctl["items"][-50:]):
        a = (applied.get(it["id"]) or [{}])[0]
        items.append({"id": it["id"], "scenario": it.get("scenario") or it["kind"], "kind": it["kind"],
                      "minutes": it.get("minutes"), "requested_at": it["requested_at"],
                      "status": a.get("status") or ("stop requested" if it.get("stop_requested_at") else "waiting"),
                      "started_at": a.get("started_at"), "until": a.get("until"), "counts": a.get("counts") or {},
                      "targets": a.get("targets") or {}, "error": a.get("error") or ""})
    return {"items": items, "rate": ctl.get("rate"), "flow": inject.flow(st),
            "scenarios": [{"name": k, "text": v} for k, v in SCENARIO_TEXT.items()]}


@app.post(PREFIX + "/api/start", dependencies=[Depends(guard)])
def start(body: Start) -> dict:
    if body.scenario not in inject.SCENARIOS:
        raise HTTPException(400, "場面の名前が違う")
    if body.minutes is not None and not 1 <= body.minutes <= 24 * 60:
        raise HTTPException(400, "分は 1〜1440")
    kind, base, auto = inject.SCENARIOS[body.scenario]
    minutes = body.minutes if body.minutes is not None else auto
    return inject.start(_state(), kind, dict(base), minutes, scenario=body.scenario)


@app.post(PREFIX + "/api/stop", dependencies=[Depends(guard)])
def stop(body: Stop) -> dict:
    return {"stopped": inject.stop(_state(), body.id)}


@app.post(PREFIX + "/api/rate", dependencies=[Depends(guard)])
def rate(body: Rate) -> dict:
    if not 0 <= body.peak_rate <= 100_000:
        raise HTTPException(400, "毎秒の件数は 0〜100,000")
    return inject.set_rate(_state(), body.peak_rate, body.flat)


@app.get(PREFIX + "/health")
def health() -> dict:
    return {"status": "ok"}


@app.get(PREFIX + "/", response_class=HTMLResponse, dependencies=[Depends(guard)])
def page() -> str:
    return PAGE


PAGE = """<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>通信会社の操作</title>
<style>
:root{--bg:#f6f7f9;--fg:#1d2330;--muted:#5d6676;--card:#fff;--line:#dde1e7;--accent:#c0392b;--ok:#1e7f4f;--btn:#1d2330}
@media (prefers-color-scheme:dark){:root{--bg:#14171c;--fg:#e7eaf0;--muted:#9aa3b2;--card:#1c2027;--line:#2c323c;--accent:#e5675a;--ok:#4cc38a;--btn:#e7eaf0}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI","Hiragino Sans","Noto Sans JP",sans-serif}
main{max-width:1100px;margin:0 auto;padding:20px 16px 48px}h1{font-size:20px;margin:0 0 4px}p.sub{color:var(--muted);margin:0 0 20px}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin-bottom:16px}
h2{font-size:16px;margin:0 0 12px}.row{display:flex;gap:12px;flex-wrap:wrap;align-items:center}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:10px}
.sc{border:1px solid var(--line);border-radius:8px;padding:10px;display:flex;flex-direction:column;gap:8px}
.sc b{font-size:15px}.sc span{color:var(--muted);font-size:13px;flex:1}
button{background:var(--btn);color:var(--bg);border:0;border-radius:6px;padding:7px 12px;font:inherit;cursor:pointer}
button.danger{background:var(--accent);color:#fff}button.ghost{background:transparent;color:var(--fg);border:1px solid var(--line)}
input,select{font:inherit;padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--fg)}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600}.st-active{color:var(--accent);font-weight:600}.st-stopped{color:var(--muted)}
.big{font-size:24px;font-weight:700}.muted{color:var(--muted)}#msg{min-height:1.5em;color:var(--ok)}.wrap{overflow-x:auto}
</style></head><body><main>
<h1>通信会社の操作</h1>
<p class="sub">通信会社の側(carrier-simulator)で起きることを再現する。押すと、その場で送り手に障害が起き、選んだ分だけ続いて自動で止まる。</p>
<section><h2>流量</h2>
<div class="row"><div><div class="muted">いまの流れ(実際)</div><div class="big" id="actual">-</div></div>
<div><div class="muted">設定</div><div id="setting">-</div></div></div>
<div class="row" style="margin-top:12px">
<label>山の毎秒の件数 <input id="peak" type="number" min="0" max="100000" step="100" style="width:120px"></label>
<label><input type="radio" name="shape" value="wave" checked> 1日の波</label>
<label><input type="radio" name="shape" value="flat"> 平ら(いつもこの件数)</label>
<button onclick="setRate()">変える</button></div></section>
<section><h2>障害を起こす</h2>
<div class="row" style="margin-bottom:12px"><label>続ける時間 <select id="minutes">
<option value="10">10 分</option><option value="30" selected>30 分</option><option value="60">60 分</option><option value="">止めるまで</option>
</select></label><span class="muted">押すとすぐに起きる</span></div>
<div class="grid" id="scenarios"></div></section>
<section><h2>起こしたもの</h2><div id="msg"></div><div class="wrap"><table><thead><tr>
<th>ID</th><th>場面</th><th>状態</th><th>始まり</th><th>終わり</th><th>当たった数</th><th></th></tr></thead><tbody id="items"></tbody></table></div></section>
</main><script>
const P='/carrier/api/';
const fmt=n=>n==null?'-':Number(n).toLocaleString('ja-JP');
const time=s=>s?String(s).replace('T',' ').replace('Z',' UTC'):'-';
async function call(path,body){const r=await fetch(P+path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});
if(!r.ok){throw new Error((await r.json().catch(()=>({detail:r.statusText}))).detail)}return r.json()}
function say(t){document.getElementById('msg').textContent=t}
let filled=false;
async function load(){try{const s=await call('state');
const f=s.flow;document.getElementById('actual').textContent=f?fmt(f.records_per_s)+' 件/秒':'(送り手が動いていない)';
const r=s.rate||(f?{peak_rate:f.peak_rate,flat:f.flat}:null);
document.getElementById('setting').textContent=r?('山 '+fmt(r.peak_rate)+' 件/秒・'+(r.flat?'平ら':'1日の波')):'-';
if(!filled&&r){document.getElementById('peak').value=r.peak_rate;document.querySelector('input[value='+(r.flat?'flat':'wave')+']').checked=true;filled=true}
const g=document.getElementById('scenarios');if(!g.children.length){for(const x of s.scenarios){const d=document.createElement('div');d.className='sc';
d.innerHTML='<b></b><span></span><button class="danger">起こす</button>';d.querySelector('b').textContent=x.name;d.querySelector('span').textContent=x.text;
d.querySelector('button').onclick=()=>startOne(x.name);g.appendChild(d)}}
const tb=document.getElementById('items');tb.innerHTML='';
for(const it of s.items){const tr=document.createElement('tr');
const L={records_labelled:'印の付いた記録',records_absent:'届かない記録',files_affected:'当たったファイル',files_lost:'消えたファイル',complaints:'苦情',amount_over_paise:'取りすぎ',amount_under_paise:'取り漏れ'};
const counts=Object.entries(it.counts).map(([k,v])=>(L[k]||k)+' '+(k.endsWith('_paise')?'Rs '+fmt(Math.round(v/100)):fmt(v))).join(' / ');
const cells=[it.id,it.scenario,it.status,time(it.started_at),time(it.until),counts||'-'];
for(const c of cells){const td=document.createElement('td');td.textContent=c;tr.appendChild(td)}
tr.children[2].className='st-'+it.status;const td=document.createElement('td');
if(it.status==='active'||it.status==='waiting'){const b=document.createElement('button');b.className='ghost';b.textContent='止める';b.onclick=()=>stopOne(it.id);td.appendChild(b)}
tr.appendChild(td);tb.appendChild(tr)}}catch(e){say('読めない: '+e.message)}}
async function startOne(name){const m=document.getElementById('minutes').value;
try{const r=await call('start',{scenario:name,minutes:m?Number(m):null});say(r.id+'('+name+')を起こした。送り手が1秒以内に読む');load()}catch(e){say('起こせない: '+e.message)}}
async function stopOne(id){try{await call('stop',{id});say(id+' を止めた');load()}catch(e){say('止められない: '+e.message)}}
async function setRate(){const peak=Number(document.getElementById('peak').value);const flat=document.querySelector('input[name=shape]:checked').value==='flat';
try{await call('rate',{peak_rate:peak,flat});say('流量を 山 '+fmt(peak)+' 件/秒・'+(flat?'平ら':'1日の波')+' にした(10 秒ほどで実際の流れに出る)');load()}catch(e){say('変えられない: '+e.message)}}
load();setInterval(load,5000);
</script></body></html>
"""
