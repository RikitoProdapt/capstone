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
import random
import secrets
import threading
import time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import inject
from .common import resolve

PREFIX = "/carrier"

# 場面の題と説明(docs/reference/live-operator.md の「障害を起こす」)。画面は製品の画面(console)に合わせて英語
SCENARIOS_SHOWN = {
    "GT1": ("Tariff misconfiguration", "Roaming data is rated at 3x the documented price. Overcharge; complaints follow."),
    "GT2": ("Mediation drop", "A gateway drops records, sometimes whole files. Leakage."),
    "GT3": ("Duplicate charging", "The last hour of files is read again; the same usage is charged twice. Complaints follow."),
    "GT4": ("Partner gap", "Roaming arrives unrated and does not match next day's settlement."),
    "GT5": ("Zero-rating fraud", "A cluster of lines abuses zero-rating to move several GB."),
    "C1": ("File lost", "A whole file disappears (gap in the sequence)."),
    "C2": ("Records lost in transfer", "Records drop on the way (file count mismatch)."),
    "C3": ("Records lost at mediation exit", "Records drop at mediation output (in/out mismatch)."),
    "C4": ("Partner records trickle away", "Partner records slowly stop arriving (settlement mismatch next day)."),
    "D2": ("Late files (30 min)", "One device's files arrive 30 minutes late."),
    "D3": ("Device silent", "One device stops sending files."),
    "D4": ("All devices silent", "Every device stops sending files."),
    "D5": ("Volume x3", "Traffic triples."),
    "D6": ("Slow decline", "Traffic slowly falls."),
    "D7": ("Outage then burst", "One device stops for 60 minutes, then sends the backlog at once."),
    "D8": ("Very late files (90 min)", "Files arrive 90 minutes late, after their hour was already judged."),
}


def _state() -> Path:
    return resolve(os.environ.get("OPSIM_LIVE_STATE", "data/runtime/live"))


# 背景の障害: 本物の通信会社では、いつもどこかで小さな障害が起きている。人が押さなくても、操作ページが自分で
# 1〜2 個を起こし続ける。量の小さいもの(装置の遅れ・止まり、ファイルや記録の欠け、相手先の欠け)だけにし、
# 人が起こす主な場面(GT1〜GT5)の邪魔をしない。終わったら間を空けて次が起きる
BACKGROUND_POOL = ["D2", "D3", "C1", "C2", "C3", "C4"]
BACKGROUND_MAX = 2
BACKGROUND_MINUTES = (10, 20)      # 1つが続く分
BACKGROUND_GAP_MINUTES = (5, 12)   # 1つ起こしてから次を起こせるまでの分


def _live_background(st: Path) -> list[dict]:
    path = st / inject.CONTROL_FILE
    ctl = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"items": []}
    applied = inject.statuses(st)
    out = []
    for it in ctl["items"]:
        if it.get("origin") != "background" or it.get("stop_requested_at"):
            continue
        a = (applied.get(it["id"]) or [{}])[0]
        if a.get("status") in (None, "active"):   # まだ送り手が読んでいない(None)か、起きている
            out.append(it)
    return out


def background_tick(st: Path, now: float, next_at: float, rng: random.Random) -> float:
    """1回分の見回り。起こしたら、次に起こせる時刻を返す。"""
    if not inject.background_enabled(st) or now < next_at:
        return next_at
    live = _live_background(st)
    if len(live) >= BACKGROUND_MAX:
        return next_at
    busy = {it.get("scenario") for it in live}
    name = rng.choice([n for n in BACKGROUND_POOL if n not in busy])
    kind, base, _ = inject.SCENARIOS[name]
    inject.start(st, kind, dict(base), float(rng.randint(*BACKGROUND_MINUTES)), scenario=name, origin="background")
    return now + rng.uniform(*BACKGROUND_GAP_MINUTES) * 60


def _background_loop() -> None:
    rng, next_at = random.Random(), 0.0
    while True:
        try:
            next_at = background_tick(_state(), time.time(), next_at, rng)
        except Exception as e:  # noqa: BLE001  見回りは止めない(共有が一時的に読めないときなど)
            print(f"背景の障害の見回りに失敗: {e}", flush=True)
        time.sleep(15)


def _password() -> str:
    f = os.environ.get("OPSIM_OPERATOR_PASSWORD_FILE")
    pw = Path(f).read_text(encoding="utf-8").strip() if f else os.environ.get("OPSIM_OPERATOR_PASSWORD", "")
    if len(pw) < 8:
        raise SystemExit("合言葉(OPSIM_OPERATOR_PASSWORD_FILE か OPSIM_OPERATOR_PASSWORD、8 文字以上)が無いので起きない")
    return pw


PASSWORD = _password()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.on_event("startup")
def _start_background() -> None:
    if os.environ.get("OPSIM_BACKGROUND", "1") != "0":
        threading.Thread(target=_background_loop, daemon=True).start()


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


class Background(BaseModel):
    enabled: bool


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
                      "targets": a.get("targets") or {}, "error": a.get("error") or "",
                      "origin": it.get("origin") or "manual"})
    return {"items": items, "rate": ctl.get("rate"), "flow": inject.flow(st),
            "background": {"enabled": bool((ctl.get("background") or {}).get("enabled", True)),
                           "pool": BACKGROUND_POOL, "max": BACKGROUND_MAX},
            "scenarios": [{"name": k, "title": t, "text": d} for k, (t, d) in SCENARIOS_SHOWN.items()]}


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


@app.post(PREFIX + "/api/background", dependencies=[Depends(guard)])
def background(body: Background) -> dict:
    return inject.set_background(_state(), body.enabled)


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
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Carrier simulator</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Google+Sans+Flex:wght@300..700&display=swap">
<style>
/* 製品の画面(console)と同じ作り: 同じ字、角(札 8・入力 12・まとまり 28)、全丸のボタン、主役の青(#4285F4 から作った明るい版)。
   白いテーマだけ。色は意味にだけ使う: 青 = 主な操作と流れ、赤 = 障害(起こす・起きている)、黄 = 待っている、灰 = 終わった */
:root{
  --surface:#f8fafd;--container:#ffffff;--container-high:#eef2f9;--outline:#747775;--outline-variant:#d7dbe2;
  --text:#1f1f1f;--text-2:#444746;--text-3:#5f6368;
  --primary:#0b57d0;--on-primary:#ffffff;--primary-container:#d3e3fd;--on-primary-container:#041e49;
  --error:#b3261e;--error-container:#fbe3e1;--on-error-container:#601410;
  --warning-container:#ffefc9;--on-warning-container:#5c4300;
  --r-s:8px;--r-m:12px;--r-xl:28px;
  --font:'Google Sans Flex','Google Sans',system-ui,-apple-system,'Segoe UI','Hiragino Sans','Noto Sans JP',sans-serif;
  --mono:ui-monospace,'Cascadia Mono','SF Mono',Consolas,monospace;
  color-scheme:light;
}
*{box-sizing:border-box}
body{margin:0;background:var(--surface);color:var(--text);font:15px/1.5 var(--font);font-variation-settings:'ROND' 100}
main{max-width:1180px;margin:0 auto;padding:28px 24px 64px;display:grid;gap:20px}
header{display:flex;align-items:end;justify-content:space-between;gap:16px;flex-wrap:wrap}
h1{font-size:32px;line-height:1.15;font-weight:600;margin:0}
.sub{color:var(--text-2);margin:6px 0 0;max-width:68ch}
.tag{display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:var(--r-s);font-size:12.5px;font-weight:600;
  background:var(--container-high);color:var(--text-2);white-space:nowrap}
.tag.run{background:var(--error-container);color:var(--on-error-container)}
.tag.run::before{content:'';width:7px;height:7px;border-radius:50%;background:var(--error);animation:blink 1.2s ease-in-out infinite}
.tag.wait{background:var(--warning-container);color:var(--on-warning-container)}
@keyframes blink{50%{opacity:.25}}
.block{background:var(--container);border-radius:var(--r-xl);padding:24px 28px;box-shadow:0 1px 2px rgba(31,31,31,.06),0 0 0 1px var(--outline-variant)}
h2{font-size:18px;font-weight:600;margin:0 0 16px}
.flow{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:28px;align-items:center;
  background:radial-gradient(80% 140% at 0% 0%,var(--primary-container),transparent 60%),var(--container)}
.big{font-size:clamp(40px,5vw,64px);font-weight:700;line-height:1.05;color:var(--primary);font-variant-numeric:tabular-nums}
.big small{font-size:18px;font-weight:600;color:var(--text-2);margin-left:6px}
.label{font-size:12.5px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--text-2)}
.dim{color:var(--text-3)}
.form{display:grid;gap:14px}
.fields{display:flex;gap:14px;flex-wrap:wrap;align-items:end}
.field{display:grid;gap:5px;font-size:13px;color:var(--text-2)}
input[type=number]{font:inherit;font-size:16px;width:150px;padding:10px 14px;border-radius:var(--r-m);border:1px solid var(--outline-variant);
  background:var(--container);color:var(--text);font-variant-numeric:tabular-nums}
input:focus-visible,button:focus-visible{outline:2px solid var(--primary);outline-offset:2px}
.seg{display:inline-flex;border:1px solid var(--outline);border-radius:999px;overflow:hidden}
.seg label{position:relative;cursor:pointer}
.seg input{position:absolute;opacity:0;inset:0;margin:0;cursor:pointer}
.seg span{display:block;padding:8px 16px;font-size:14px;font-weight:600;color:var(--text-2);border-left:1px solid var(--outline)}
.seg label:first-child span{border-left:0}
.seg input:checked+span{background:var(--primary-container);color:var(--on-primary-container)}
.seg input:focus-visible+span{outline:2px solid var(--primary);outline-offset:-2px}
button{font:inherit;font-size:14px;font-weight:600;border:0;border-radius:999px;padding:10px 20px;cursor:pointer;min-height:40px}
button.primary{background:var(--primary);color:var(--on-primary)}
button.danger{background:var(--error-container);color:var(--on-error-container)}
button.danger:hover{background:#f6d3cf}
button.quiet{background:transparent;color:var(--primary);box-shadow:inset 0 0 0 1px var(--outline)}
button:disabled{opacity:.5;cursor:default}
.head-row{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:16px}
.head-row h2{margin:0}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px}
#scenarios-main{grid-template-columns:repeat(auto-fill,minmax(196px,1fr))}
.sc{display:flex;flex-direction:column;align-items:flex-start;gap:8px;padding:16px;border-radius:var(--r-m);background:var(--container-high)}
.sc .name{display:flex;gap:8px;align-items:baseline}
.sc .code{font-family:var(--mono);font-size:12.5px;color:var(--text-3)}
.sc b{font-size:15px}
.sc p{margin:0;font-size:13.5px;color:var(--text-2);flex:1;align-self:stretch}
.sc button{justify-self:start}
.sc.live{box-shadow:inset 0 0 0 2px var(--error)}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--outline-variant);vertical-align:top}
th{font-size:12.5px;font-weight:600;color:var(--text-2)}
td.num{font-variant-numeric:tabular-nums}
.mono{font-family:var(--mono);font-size:13px;white-space:nowrap}
h3{font-size:13px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--text-2);margin:20px 0 10px}
h3:first-of-type{margin-top:0}
.sc .tag.run{justify-self:start}
.empty{color:var(--text-3);padding:12px 0}
.wrap{overflow-x:auto}
#msg{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:#303030;color:#f2f2f2;padding:12px 20px;border-radius:var(--r-m);
  font-size:14px;box-shadow:0 6px 20px rgba(0,0,0,.18);opacity:0;transition:opacity .2s;pointer-events:none;max-width:min(640px,90vw)}
#msg.show{opacity:1}
@media (max-width:820px){.flow{grid-template-columns:1fr}}
@media (prefers-reduced-motion:reduce){.tag.run::before{animation:none}#msg{transition:none}}
</style></head><body><main>
<header><div><h1>Carrier simulator</h1>
<p class="sub">Plays the telecom operator's side: the switches and mediation that send usage files. Start a failure here and watch it reach the Revenue Assurance console within minutes.</p></div>
<span class="tag">Demo tool · not part of the product</span></header>

<section class="block flow" aria-labelledby="h-flow">
<div><div class="label" id="h-flow">Traffic now</div><div class="big" id="actual">—</div><div class="dim" id="setting">—</div></div>
<form class="form" id="rate-form"><div class="fields">
<label class="field">Peak records / s<input id="peak" type="number" min="0" max="100000" step="100" required></label>
<div class="field"><span>Shape</span><div class="seg" role="radiogroup" aria-label="Shape">
<label><input type="radio" name="shape" value="wave" checked><span>Daily wave</span></label>
<label><input type="radio" name="shape" value="flat"><span>Flat</span></label></div></div>
<button class="primary" type="submit">Apply</button></div>
<span class="dim" style="font-size:13px">Shows in the traffic within a few seconds.</span></form>
</section>

<section class="block" aria-labelledby="h-bg">
<div class="head-row"><div><h2 id="h-bg">Background failures</h2>
<p class="dim" style="margin:4px 0 0;font-size:13px">Like a real operator, one or two small failures (late or silent devices, lost files or records, partner gaps) run on their own, 10–20 minutes each, with a gap before the next. Turn off for a quiet demo; running ones finish on their own.</p></div>
<div class="seg" role="radiogroup" aria-label="Background failures">
<label><input type="radio" name="bg" value="on"><span>On</span></label>
<label><input type="radio" name="bg" value="off"><span>Off</span></label></div></div>
</section>

<section class="block" aria-labelledby="h-sc">
<div class="head-row"><h2 id="h-sc">Start a failure</h2>
<div style="display:flex;gap:10px;align-items:center"><span class="dim" style="font-size:13px">Runs for</span>
<div class="seg" role="radiogroup" aria-label="Runs for">
<label><input type="radio" name="minutes" value="10"><span>10 min</span></label>
<label><input type="radio" name="minutes" value="30" checked><span>30 min</span></label>
<label><input type="radio" name="minutes" value="60"><span>60 min</span></label>
<label><input type="radio" name="minutes" value=""><span>Until stopped</span></label></div></div></div>
<h3>Main scenarios</h3><div class="grid" id="scenarios-main"></div>
<h3>Other failures</h3><div class="grid" id="scenarios-other"></div></section>

<section class="block" aria-labelledby="h-items"><h2 id="h-items">Started</h2>
<div class="wrap"><table><thead><tr><th>ID</th><th>Failure</th><th>Started by</th><th>Status</th><th>Started</th><th>Ends</th><th>Effect so far</th><th></th></tr></thead>
<tbody id="items"></tbody></table><p class="empty" id="none" hidden>Nothing started yet.</p></div></section>
</main><div id="msg" role="status" aria-live="polite"></div>
<script>
const P='/carrier/api/';
const fmt=n=>n==null?'—':Number(n).toLocaleString('en-US');
const time=s=>s?String(s).slice(5,16).replace('T',' ')+' UTC':'—';
const STATUS={active:['Running','run'],waiting:['Starting','wait'],'stop requested':['Stopping','wait'],stopped:['Stopped',''],done:['Ended',''],error:['Failed','run']};
const COUNT={records_labelled:'records hit',records_absent:'records missing',files_affected:'files hit',files_lost:'files lost',complaints:'complaints',amount_over_paise:'overcharged',amount_under_paise:'undercharged'};
let titles={},msgTimer=0,filled=false,bgBusy=false;const rows=new Map();
const set=(e,t)=>{if(e.textContent!==t)e.textContent=t};
async function call(path,body){const r=await fetch(P+path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});
if(!r.ok){throw new Error((await r.json().catch(()=>({detail:r.statusText}))).detail)}return r.json()}
function say(t){const m=document.getElementById('msg');m.textContent=t;m.classList.add('show');clearTimeout(msgTimer);msgTimer=setTimeout(()=>m.classList.remove('show'),4000)}
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e}
async function load(){try{const s=await call('state');
const f=s.flow;const a=document.getElementById('actual');a.textContent=f?fmt(f.records_per_s):'Sender not running';
if(f){a.appendChild(el('small',null,'records / s'))}
const r=s.rate||(f?{peak_rate:f.peak_rate,flat:f.flat}:null);
document.getElementById('setting').textContent=r?('Set to peak '+fmt(r.peak_rate)+' records / s · '+(r.flat?'flat':'daily wave')):'';
const bg=s.background;if(bg&&!bgBusy){const v=bg.enabled?'on':'off';const x=document.querySelector('input[name=bg][value='+v+']');if(!x.checked)x.checked=true}
if(!filled&&r){document.getElementById('peak').value=r.peak_rate;document.querySelector('input[name=shape][value='+(r.flat?'flat':'wave')+']').checked=true;filled=true}
const running=new Map();for(const i of [...s.items].reverse()){if(i.status==='active'||i.status==='waiting')running.set(i.scenario,i.status)}
const gm=document.getElementById('scenarios-main'),go=document.getElementById('scenarios-other');
if(!gm.children.length){for(const x of s.scenarios){titles[x.name]=x.title||x.name;const d=el('div','sc');d.dataset.name=x.name;
const n=el('div','name');n.append(el('span','code',x.name),el('b',null,x.title||x.name));
const b=el('button','danger','Start');b.type='button';b.onclick=()=>startOne(x.name,b);d.append(n,el('p',null,x.text),b);
(x.name.startsWith('GT')?gm:go).appendChild(d)}}
for(const d of [...gm.children,...go.children]){const st=running.get(d.dataset.name);d.classList.toggle('live',!!st);
d.querySelector('.tag')?.remove();if(st){const [lab,cls]=STATUS[st];d.querySelector('.name').after(el('span','tag '+cls,lab))}}
const tb=document.getElementById('items');document.getElementById('none').hidden=s.items.length>0;
// 行は id ごとに使い回し、中身だけ書き換える(毎秒作り直すと、押しかけた Stop が消える)
const keep=new Set();let prev=null;
for(const it of s.items){keep.add(it.id);let tr=rows.get(it.id);
if(!tr){tr=el('tr');for(let k=0;k<8;k++)tr.appendChild(el('td'));tr.cells[0].className='mono';tr.cells[0].textContent=it.id;
for(const k of [4,5,6])tr.cells[k].className='num';rows.set(it.id,tr)}
const [lab,cls]=STATUS[it.status]||[it.status,''];
const counts=Object.entries(it.counts).map(([k,v])=>(k.endsWith('_paise')?'₹'+fmt(Math.round(v/100)):fmt(v))+' '+(COUNT[k]||k)).join(' · ');
set(tr.cells[1],(titles[it.scenario]||it.scenario)+' ('+it.scenario+')');
set(tr.cells[2],it.origin==='background'?'Background':'Manual');
const tag=tr.cells[3].firstChild;if(!tag||tag.textContent!==lab||tag.className!=='tag '+cls)tr.cells[3].replaceChildren(el('span','tag '+cls,lab));
set(tr.cells[4],time(it.started_at));set(tr.cells[5],time(it.until));set(tr.cells[6],counts||'—');
const live=it.status==='active'||it.status==='waiting',td=tr.cells[7];
if(live&&!td.firstChild){const b=el('button','quiet','Stop');b.type='button';b.onclick=()=>stopOne(it.id,b);td.appendChild(b)}
if(!live&&td.firstChild)td.replaceChildren();
const want=prev?prev.nextSibling:tb.firstChild;if(want!==tr)tb.insertBefore(tr,want);prev=tr}
for(const [id,tr] of rows)if(!keep.has(id)){tr.remove();rows.delete(id)}}catch(e){say('Could not read the state: '+e.message)}}
async function startOne(name,b){const m=document.querySelector('input[name=minutes]:checked').value;b.disabled=true;
try{const r=await call('start',{scenario:name,minutes:m?Number(m):null});say('Started '+(titles[name]||name)+' ('+r.id+'). The sender picks it up within a second.');await load()}
catch(e){say('Could not start: '+e.message)}finally{b.disabled=false}}
async function stopOne(id,b){b.disabled=true;try{await call('stop',{id});say('Stopped '+id);await load()}catch(e){say('Could not stop: '+e.message);b.disabled=false}}
for(const x of document.querySelectorAll('input[name=bg]'))x.onchange=async()=>{bgBusy=true;const on=x.value==='on';
try{await call('background',{enabled:on});say(on?'Background failures on':'Background failures off. Running ones finish on their own.');await load()}
catch(e){say('Could not change: '+e.message)}finally{bgBusy=false}};
document.getElementById('rate-form').onsubmit=async e=>{e.preventDefault();const peak=Number(document.getElementById('peak').value);
const flat=document.querySelector('input[name=shape]:checked').value==='flat';
try{await call('rate',{peak_rate:peak,flat});say('Traffic set to peak '+fmt(peak)+' records / s · '+(flat?'flat':'daily wave'));await load()}catch(e){say('Could not change: '+e.message)}};
// 毎秒読み直す(前の読み込みが終わってから次を始める。画面が隠れている間は止める)
async function tick(){if(!document.hidden)await load();setTimeout(tick,1000)}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)void load()});
tick();
</script></body></html>
"""
