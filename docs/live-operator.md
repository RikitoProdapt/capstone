# Stand-in for the operator (what keeps sending records throughout the demo)

_Japanese version below: [日本語](#japanese)_

2026-12-14 (moved to Rust and Container Apps the same evening). The component that makes records keep arriving from a real operator, even during the live demo.
It does not exist in production (in production, this is the real operator).

## What it does

A sender that produces the past 14 days and their **continuation**. The core is the Rust `opsim-engine` (`simulator/engine/`). What is built only once (the world,
the incident schedule, the tariff PDFs, complaints, the ground-truth tables) is handled by Python's `opsim.generate`.

**The past and "now" are one stream** (decided by the user on 2026-12-14). The past 14 days are made by running this sender for 14 days on a fake clock.
Because it uses the same mechanism, the same volume (`peak_rate`; kept in `world.json` and the manifest) and the same daily wave, the order of magnitude of volume matches when the deviation side compares
with "the same time on the previous day or the previous week". The sender starts from the state at the end of the past 14 days (`live_state.json` and `live_state.bin`), fills in, without waiting, from that time
(2026-12-14 00:00 UTC) up to "now", and then advances on the wall clock. The arrival times of the filled-in part are each set to their own proper time
(file times, Kafka record times). Any period while it was stopped is filled in the same way when it is restarted.

Delivery follows a real operator (`docs/contracts.md` 4.0; on 2026-12-14 the user chose the "file hypothesis").
The operator side (the sender) runs on Azure Container Apps, and the receiving side on the VM. All data goes through the receiving side's entry points.

| Item | How it arrives |
|---|---|
| Usage records | Written into a file open per network element; the file is closed when its interval ends (10 minutes for the data gateway, 60 minutes for voice, SMS and roaming) or when it reaches the per-file limit (`file_records`). Files closed at the interval are placed 20–90 seconds later in the receiving side's SFTP drop (`inbox/usage/<element>/`) (written under a hidden name, then renamed; the rename time is the arrival time). The collector picks them up and puts them into `op.*`. Sequence numbers and record_id are numbered per element, continuing from the past 14 days |
| Recharges | Made shortly before usage that would exceed the balance. Separately, habitual recharges (0.05 per subscriber per day; the ratio matching 4 million per day for the brief's 50 million subscribers). Streamed one at a time to Kafka `op.recharge` |
| Logs | File-close records (`FILE_CLOSE`), tariff configuration version change records (`TARIFF_RELEASE`), partner syncs (every 6 hours), everyday noise (heartbeats, lines mixed with credentials, and so on; 3% of usage). Streamed one at a time to `op.log` |
| Settlement | Per partner and per usage day, the count and amount the partner counted, placed as one file in the drop (`inbox/settlement/`) at 02:00 UTC the next day |
| Subscriber register, reference tables, tariff documents, complaints | Placed in SFTP `landing/` when the past 14 days are built (the receiving side's docintake ingests them) |
| Initial state of the OCS stub, ground truth for evaluation | Likewise placed in SFTP `generated/` |

- **Volume**: the setting is "records per second in the busiest hour of the week" (`PEAK_RATE`). The daily wave follows the Milan aggregate (`data/derived/milano_pattern.json`). It is proportional to the activity for the hour of the week (India time), per subscriber home cluster and per type (voice, SMS, data). Night-time in India is about 20% of the peak, and the average is about 60% of the peak.
- **Subscribers**: 7,043 people built from public data are used as "templates" and expanded by computation from the number (`SUBSCRIBERS`; 50 million in production). The only per-person state is the balance and the last usage time (8 bytes each). The replica's number, IMSI, IMEI, name, address and so on are derived from the number (`Population` in `simulator/engine/src/world.rs`. Number ranges are added from unused leading 4 digits and listed in `number_series.csv`).
- **Network elements**: `REPLICAS` units of each mediation element (replicas are named like `med-gw-01-r1`). History building is split and run in parallel by this count (shard s takes subscribers whose replica number satisfies `k % S == s` and elements with `r % S == s`). The shards advance in step every 10 minutes of fake clock, and settlement is placed after summing all of them. The live sender is a single instance that handles everything.
- **Rating**: the live sender rates with the OCS stub's "currently active version" (re-read every 10 seconds). History building switches by time using the version history (the same as the OCS initial state). If a version differs from the tariff document, those records are over-charged. The bad version of incident 1 in the past 14 days stays in effect until rolled back (marker `INC-GT-1`).
- **Balance**: each subscriber continues from the balance at the end of the past 14 days. Balance continuity (the `BALANCE_CONTINUITY` formula) connects from the past 14 days.
- **Everyday behaviour (realism for production)**. Even when no fault is injected, things that happen every day in the field are mixed in (no cleanliness that would favour the tests):
  - When the balance is short, half of the people recharge before using. The rest can use only up to their balance (if they cannot buy even one unit, they cannot use it and there is no record),
    and then do not use for a while (median 6 hours, sometimes many days. In a small world this is divided by each person's density so the share of idle time stays the same).
    Usage that could not happen is given to another person, so the records per second stay the same. Recharges are at that person's usual denomination (mostly ₹79–299).
  - 3% of templates are heavy users: one data session is 25 times larger at the median, capped at 10 times (tens of GB). Their volume overlaps with large fraud records.
  - SMS are sent in bursts (after one message, another follows with 45% probability, 5–90 seconds later; up to 5 messages). Records of the same person are only spaced at least 1 second apart.
  - 3% of files are delayed by a stuck transfer (median 5 minutes, up to 2 hours). Transfers run in parallel, so a delayed file does not
    block later files, and the arrival order changes. 0.2% of files arrive again with the same name and content (a resend because no acknowledgement came back).
  - Clocks on switches, SMSCs and gateways are mostly within ±2 seconds, and 15% stay off by ±60 seconds (this shows in record times, file creation times and logs.
    Charging, configuration and roaming mediation are correct). The skew is kept as ground truth in the manifest's `clock_skew_s`.
  - 0.02% of lines are broken (cut off midway, empty number, non-numeric volume, wrong time format; not mixed into fault records).
  - Settlement amounts differ by ±0.4% per partner and day, due to conversion from the partner's currency and rounding (counts match).
  - At production subscriber counts, cells are also multiplied to match (about 1,250 people per cell, up to 100 times. Names are the original name + 2 digits, also listed in the reference table
    `cells.csv`). The same person always uses a replica of the same cell.
- **State** (sequence numbers, balances, settlement in progress, faults being injected, how far it has produced) is written to the shared state (`state.json` and `state.bin` under `/state`) every 10 seconds (a copy is taken and written in the background, so production does not stop; the next write waits until the previous one finishes). On restart, it continues from there. If there is no state, it starts from the end of the past 14 days.
- **Speed**: on a local 4-core machine, 10 minutes' worth at 50 million subscribers, 4 units per element and a peak of 20,000 records per second (8.28 million records) were produced in 6.7 seconds (about 1.24 million records per second, including file writes). About 60 times the production peak. Writing the subscriber register (50 million rows, 11GB) takes a separate 105 seconds. The past 14 days at production volume are about 21 billion records and about 3TB of usage files alone, so they are not stored locally but delivered directly to the receiving side, at the receiving side's speed.

The incidents in the past 14 days are built as sender faults that happened at fixed times (`simulator/src/opsim/incidents.py`).
2–5 (mediation loss, duplicate charging, partner, fraud) end within the period (they do not happen in the continuation). 1 (the bad tariff configuration version) continues
as long as it remains in the OCS. In the demo, faults are triggered now with the fault commands below.

## Rebuilding and starting (`deploy/azure/rebuild.sh`, `deploy/azure/sender-aca.sh`)

```bash
deploy/azure/sender-aca.sh build <git ref>       # build the image opsim-simulator:<short SHA> (a Container Apps job)
PEAK_RATE=50 deploy/azure/rebuild.sh <tag>          # empty the receiving side and rebuild from the past 14 days (only with the user's permission)
deploy/azure/sender-aca.sh logs                      # sender status (one line every 60 seconds)
deploy/azure/sender-aca.sh down | up <tag>          # stop / start (no cost while stopped)
```

The `rebuild.sh` sequence: to start streaming, all that is needed is a running receiving side, the reference tables, the rate tables and the sender settings (all small).
The subscriber register (50 million rows, 11GB at production counts) is not used by the check flow, so it is loaded in the background after streaming starts.
Stop the sender, and **at the same time** empty and start the receiving side, and in a job build the source of the simulated data (sender settings, register, reference tables, tariff documents) →
place the reference tables and tariff documents in `landing/`, run the receiving side's seed and docintake (rate tables only; `DOCINTAKE_PARTS=tariffs`) →
**at the same time**, build the past 14 days in a job and deliver them directly to the drop and Kafka (wait when usage files piled up in the drop exceed `MAX_BACKLOG`), and
place the register and run docintake (register only; in parallel, in bulk) → build and place complaints, ground truth and the OCS initial state in a job →
run the receiving side's docintake (complaints; after the register, since it uses the names in the register) and restart the OCS stub → start the sender from the end of the past.

## Running locally (when the receiving side is started with the local compose)

Locally, too, the same sequence delivers to the same entry points. Only the following two things differ from Azure. Do not build new compose overrides
or separate tools to produce input.

- The sender is not made into an image. The prebuilt binary `simulator/engine/target/release/opsim-engine` (built by `dev/setup.sh`) is
  run as is. `opsim.generate` also calls it.
- No SFTP. Usage records and settlement are placed directly in `data/runtime/inbox`, the directory the collector reads. Kafka is `127.0.0.1:29092`,
  the OCS stub is `127.0.0.1:8090` (compose opens on 127.0.0.1 if `VNET_IP` is unset; no configuration needed).

From the repository root:

```bash
export DEV_NOFILE=$(ulimit -Hn)
C="docker compose -f deploy/compose.yaml -f dev/compose.test.yaml"   # same setup as the VM. The only difference is ClickHouse's open-file limit
dev/images.sh                                              # 0. images for the receiving side (dev/setup.sh does this when the container is created. Rebuild after changing code)
mkdir -p data/runtime/inbox data/runtime/rejected && $C up -d --wait               # start the receiving side
G="uv run --directory simulator python -m opsim.generate --seed 7"
Q=""                                                       # volume. Production is "--subscribers 50000000 --replicas 4 --file-records 5000 --peak-rate 20000"

$G $Q --phase prepare                                      # 1. world, register, reference tables, tariff documents (data/generated, data/landing)
$C --profile jobs run --rm seed && $C --profile jobs run --rm -e DOCINTAKE_PARTS=tariffs docintake   # 2. rate tables first (the rating check needs them)
$C --profile jobs run --rm -e DOCINTAKE_PARTS=subscribers docintake &           #    register in the background (the check flow does not use it)
$G $Q --phase history --inbox data/runtime/inbox --kafka 127.0.0.1:29092 --max-backlog 2000
                                                           # 3. deliver the past period at the receiving side's speed
$G $Q --phase finish                                       # 4. complaints, ground truth, OCS initial state
$C --profile jobs run --rm docintake                       # 5. ingest complaints and restart the OCS stub with the new initial state
$C rm -sf ocs && docker volume rm -f racopilot_ocs && $C up -d ocs
simulator/engine/target/release/opsim-engine live --world data/generated/world.json --init data/generated \
  --state data/runtime/live --inbox data/runtime/inbox --kafka 127.0.0.1:29092 --ocs http://127.0.0.1:8090
                                                           # 6. the continuation in "now" (faults via opsim.inject; the default --state is the same place)
```

- **When measuring how much the receiving side can take**, steps 1–3 are enough. Step 3 waits when usage files piled up in the drop exceed `--max-backlog`,
  so the sender advances at the receiving side's speed. Setting the volume to production (`Q`) also makes the number of subscribers and the per-person density match production.
  The past 14 days at production volume (about 21 billion records) cannot be streamed to the end locally, so stop once measured (Ctrl-C. Usage files are written under the hidden name
  `.*.part` and then renamed, so partial files are not picked up by the collector).
- **When running from the past through to "now"**, use a volume that can be streamed to the end (`Q` empty; 50 records per second at the peak, 7,043 subscribers).
- Before step 0, stop the test PostgreSQL and ClickHouse from `dev/up.sh` if they are running (they open the same ports). The OCS stub keeps restarting until step 5
  because it has no initial state, but works once restarted in step 5.
- Before rebuilding, empty the receiving side (the same as step 1 of `rebuild.sh`: the compose volumes and `data/runtime`). Otherwise the continuation of the previous world gets mixed in.
- To test only the sender without the receiving side: running without `--phase` writes a dataset to `data/generated`.
  `live` runs without Kafka with `--dry-run <file>`, and the clock can be advanced with `--clock-start <epoch seconds> --speed <multiplier>` (`simulator/tests/test_live.py`).

## Injecting faults (one command during the demo)

```bash
I="deploy/azure/sender-aca.sh inject"
$I start GT5                         # zero-rated fraud. Start by kind, or by a scenario name below
$I start drop --element med-gw-02 --minutes 20    # --minutes runs it for that long, then stops it automatically
$I list                              # what was started, with its current status and counts
$I stop INJ-0003                     # stop (all stops everything)
$I report                            # how many minutes after starting it was found
```

In the demo, faults can also be started and stopped, and the flow rate changed, from the operator page in the browser (`https://<receiving side's name>/carrier/`).
Pressing a button triggers it immediately, and it stops automatically after the chosen duration (10, 30, 60 minutes, or until stopped). The flow rate changes the peak records per second and whether the daily wave or a flat rate is used,
without stopping the sender (the same as `opsim.inject rate <count> [--flat]`). The page is not the product (console); it is `opsim.operator`, which runs in the same
Container Apps environment as the sender (`deploy/azure/sender-aca.sh operator <tag>`), and the receiving side's caddy
passes `/carrier/` inside the VNet. The password (HTTP Basic authentication; any user name) is `opsim-operator-password` in the key vault
(read it in the Azure portal; never put it in chat or records). Faults started from the CLI appear in the same list.
**Background faults**: like a real operator, even without anyone pressing a button, the operator page keeps starting small faults (chosen from D2, D3, C1–C4), up to 2 at a time, each for 10–20 minutes, with 5–12 minutes between starts. The "Started by" column in the list distinguishes them from faults started by a person (Manual). To keep things quiet, turn it Off on the page (faults already running continue to the end). This is kept in `background.enabled` in the instruction file.

The page refreshes every second. Every second the sender writes the actual records per second (last 3 seconds) to `flow.json`, and the damage per fault (records hit,
amount over-charged and so on) to `status.json`, so the effect of a flow rate change and the growth of the damage show up within seconds.

Instructions are written to the sender's shared state (`/state/injections.json`) (a short job runs `opsim.inject`; it takes about 1 minute to return).
The sender reads the instructions every second and writes what it hit (elements, tariffs, partners, number of lines) to `status.json`. The start time is
the time the sender applied it, so the job's waiting time is not included in "how many minutes until it was found".

### Kinds

| Kind | What happens | Label (`gt_incident_id`) | Main values (defaults) |
|---|---|---|---|
| `tariff` | Publishes a version to the OCS with a higher unit price than the document. Records from then on are over-charged. Stopping it restores the previous version. If a person rolls it back as remediation, the sender sees that and treats it as stopped | Over-charged records | `--tariff` (the currently correct tariff with the most subscribers) `--rating-group` (roam-data) `--factor` (3) |
| `drop` | The element drops records. Whole files can also disappear (only the sequence number advances, with a `COLLECT_TIMEOUT` log) | None (they never arrive, so there is nothing to label) | `--element` (gateways in 4 circles) `--fraction` (0.9) `--lost-files` (0.1) `--stage` (both) |
| `duplicate` | Due to a collection redo, recent files (`--lookback-minutes`, 60 minutes) and files closed until it is stopped arrive again with new sequence numbers and record_id. The balance is also charged twice | Duplicate records | `--element` (one voice element and one gateway) |
| `partner-gap` | The partner sync stops, and that roaming arrives unrated (70% with `RATING_ERROR`). Some never arrive and do not match the next day's settlement | Unrated records | `--partner` (the largest partner) `--missing` (0.15) `--no-unrated` |
| `fraud` | Lines in a cluster stream several GB of zr-social per session. Lines on tariffs that are not zero-rated are also charged 0 | Fraud records | `--cluster` (C-118) `--lines` (8; of which 5 are on tariffs that are not zero-rated) `--per-hour` (12) |
| `delay` | The element's files arrive late (creation time unchanged) | None | `--element` `--minutes-late` (30) |
| `stall` | The element's files stop arriving. When stopped, the backlog arrives all at once | None | `--element` (`all` for all) |
| `surge` | Volume multiplies | The added part | `--element` `--service` `--circle` `--factor` (3) |
| `decline` | Volume falls slowly (by `--per-hour` every hour) | None | `--element` `--service` `--circle` `--per-hour` (0.05) |

`drop --stage`: `both` shows both the mediation in/out difference and the file count difference (the same as incident 2 in the past 14 days).
`mediation` drops at the mediation output (in/out difference only; the file trailer line has the count that was output). `transit` drops in transit
(count difference only; the mediation log says everything was output).

### Scenario names (`_scratch/arrival-scenarios.md`)

| Name | What it starts | Where it shows |
|---|---|---|
| GT1–GT5 | `tariff` `drop` `duplicate` `partner-gap` `fraud` (same kinds as incidents 1–5 in the past 14 days) | Confirmed side |
| C1 | `drop --fraction 0 --lost-files 0.5` (whole files disappear) | `FILE_SEQUENCE_GAP` |
| C2 | `drop --stage transit --fraction 0.3` | `FILE_COUNT_MISMATCH` |
| C3 | `drop --stage mediation --fraction 0.3` | `MEDIATION_IN_OUT_DIFF` |
| C4 | `partner-gap --no-unrated --missing 0.02` (a little goes missing at a time) | `SETTLEMENT_MISMATCH` at 02:00 the next day |
| D1 | (everyday behaviour; nothing is started. Interval length and arrival time differ per element) | |
| D2 | `delay --minutes-late 30` | Deviation side (time to arrive) |
| D3 | `stall` (one unit) | Deviation side (record count, file count) |
| D4 | `stall --element all` | Deviation side (everything at 0) |
| D5 | `surge --factor 3` | Deviation side (volume compared with the same weekday of the previous week) |
| D6 | `decline --per-hour 0.05` | Deviation side (viewed with a one-day window) |
| D7 | `stall` stopped automatically after 60 minutes (the backlog arrives all at once) | Deviation side (from creation to arrival) |
| D8 | `delay --minutes-late 90` (arrives later, in a time window already judged) | Deviation side (changes on re-evaluation) |

## Complaints (the continuously streaming sender)

Complaints that subscribers hit by a fault make after noticing it are placed in the receiving side's SFTP `landing/complaints/` (`--landing`).
The format is the same as the past ones (headers `complaint_id`, `msisdn`, `received_at`, `channel`, `circle`, `plan`; emails also have headers such as `From`).
Numbers start at `CMP-L0000001` (no overlap with the past `CMP-000001`). The receiving side's `complaint-intake` (the watcher form of docintake; every 30 seconds) ingests newly placed ones, and `dispute-triage-agent` (`disputes`) adds them as candidates to incidents whose cause has been confirmed (ADR 0012). Built in `simulator/engine/src/complaints.rs`.

Which complaint came from which fault is streamed to the evaluation-only `eval.label` (`{"event": "complaint", "injection_id", "complaint_id",
"source_file", "kind"}`; `kind` is tariff / duplicate / partner-gap / followup). It is not put in the body or headers. It is not streamed for everyday complaints.

Counts and times are not made neat. The values are provisional (to be replaced once field numbers are available):

| | How it is decided (provisional values) | Basis |
|---|---|---|
| Whether to complain | Increases as the over-charged amount X accumulates: probability of complaining at some point `pmax × (1 − e^(−X/A))`. For tariff errors A = ₹40, pmax = 0.25 × temperament. Duplicates are noticeable as "the same line twice", so A = ₹15, pmax = 0.35 × temperament. Temperament is log-normal per person (σ 0.8), so for the same amount some write right away and some never do | Brief: "over-charging floods the contact centre with complaints". Small amounts are less likely to be noticed |
| Under-charging (unrated due to partner gap) | About 3% of those hit only ask "my usage is not showing" | Subscribers are not harmed (brief: "under-charging leaks for days without anyone noticing") |
| What does not become a complaint | Dropped records, delays, stalls, volume changes, fraud | The subscriber's balance does not change |
| Time to notice | Log-normal. Median 10 hours for tariff errors, 6 hours for duplicates (σ 1.0, 15 minutes to 10 days) | Noticed from balance notifications or the app |
| Arrival time | Thinned by intake-volume weights: many at 10–12 and 18–21 India time, almost none at night. More on Mondays, fewer on Sundays. More during festivals (October–November) and at the start of the month (days 1–5). Varies by about ±25% per day | The intake shape of a contact centre |
| Arrival channel | Phone (IVR) and stores increase during the day, the app and email at night | |
| Writing again | 20% of fault complaints write again 1–3 days later, quoting the earlier number | When there is no reply |
| Everyday complaints | 0.0007 per person per day (about 2% per month). Matched to the intake weights. 12% have content similar to fault complaints (roaming is expensive, charged twice, balance runs out fast) but are unrelated to faults. 0.6% contain prompt injection | So we can test whether matching gets caught by "complaints that only look similar" |
| Body text | Accurate writers (45%), approximate writers (40%), people who slightly misremember dates or amounts (15%). Some contain personal information (callback number, name, ID, email) | |

## Evaluation-only topic `eval.label`

The detection side does not read it (`pipeline/README.md`). The sender writes the following three. Per-record labels are written by ingestion, as before.

| When | Key | Value |
|---|---|---|
| Started | Fault ID | `{"injection_id","event":"start","kind","at","params","targets"}` |
| A file was hit | File name | `{"injection_id","event":"file","source_file"}`. Files with losses or duplicates, the file after a missing file (where the sequence gap is visible), and settlement files that include unrated or missing parts |
| Stopped | Fault ID | `{"injection_id","event":"stop","kind","at","counts","rolled_back_by_system"}`. `counts` are the number of labelled records, the number not delivered, the over-charged and under-charged amounts, and the number of files hit |

Subscriber numbers are not written (so that clear identifiers are not passed downstream; only the number of lines is written).

### How many minutes until it was found (`opsim.inject report`)

Reads `eval.label` and `ra.finding` from the beginning and, for each fault, outputs the earliest finding and its time.
Whether it was hit is decided by whether the finding's `ref_id` points at a record labelled with that fault or at a file that fault hit
(being close in time alone does not count). Faults seen on the deviation side (delay, stall, surge, decline) are not caught by the confirmed-side checks, so
they show as "not found". Note down the time the watcher agent or a person found them.

## Changing the volume to measure the receiving side

To load the system with production volume and a real daily wave, use the continuously streaming sender (history building is a tool for finishing the past, and
its delivery speed is throttled only by the backlog in the receiving side's drop). The sender runs on the wall clock, and the arrival rate follows the daily wave, reaching
`--peak-rate` records at peak hours. Even from a world without a built past (only `--phase prepare`), it starts now, from the balances at the start of the period
(the schedule of past faults is not used). In a production-volume world a file holds 5,000 records, so even at 20,000 records per second it is 4 files per second, and
one SFTP connection is enough. Before starting without a past, run `opsim.generate --phase fresh --out /data` (this builds the OCS stub's initial state with the balances the sender starts from and
the tariff versions that match the documents, and deletes the end-of-past state. If world.json has no complaint material, it adds it). For the OCS stub, place this
`ocs_seed.json` and `ocs_subscribers.csv` in the receiving side's `generated/`, empty the volume and restart it (about 7 minutes for 50 million people).
Also empty the sender's state (`/state`). To hold the peak rate for hours (without the daily wave), use `--flat-rate N` instead of `--peak-rate`
(always N records per second). Example: `deploy/azure/sender-aca.sh up <tag> --flat-rate 20000`.

Measuring how much volume the receiving side (collector → Kafka → ingestion → checks → ClickHouse) can fully take is the job of the receiving side's owner
(the ClickHouse thread). The sender is the side that produces the volume it is told to (decided with the user on 2026-12-14).

```bash
deploy/azure/sender-aca.sh up <tag> --peak-rate 2000    # restart at 2,000 records per second at the peak (daily wave unchanged)
deploy/azure/sender-aca.sh logs                          # watch records_per_s and behind_s
deploy/azure/sender-aca.sh up <tag>                     # return to the same volume as the past 14 days
```

- The sender's status line: `records_per_s` (usage records produced), `messages_per_s` (recharges and logs sent to Kafka), `level` (the current volume as a share
  of the peak), `behind_s` (how many seconds behind now it is producing), `errors` (number that could not be sent to Kafka). If `behind_s` does not grow,
  the sender is producing the volume it was told to.
- Sequence numbers and balances continue as they are (only the volume changes). While the measured volume differs from the past 14 days' volume, the deviation side's comparison baseline does not match in order of magnitude.
  Once the demo volume is decided, rebuild at that volume (`PEAK_RATE=… SUBSCRIBERS=50000000 REPLICAS=4 FILE_RECORDS=5000 rebuild.sh`).
- Records produced while the volume was raised for a trial also remain on the receiving side as real records.

## What is decided and what remains

- The default volume is 50 records per second at the peak (about 2.5 million per day, about 35 million over the past 14 days). This is a value I (Claude) set; the user wants production volume
  (20,000 records per second at the peak, 50 million subscribers). Whether the past 14 days at production volume can be fully taken depends on the receiving side's speed
  (measured by the ClickHouse thread).
- Remediation credits (adding to the OCS balance) are not reflected in the sender's balances. After a credit, the subscriber's next recharge
  triggers `BALANCE_CONTINUITY` (`_scratch/to-confirm.md`).
- What is built only once (the world, complaints, PDFs, the ground-truth tables) stays in Python. The world the sender reads is handed over in `world.json`.

### Correcting balances from outside (after losing the state)

Recovery when the sender's state (`state.bin`) is corrupted and part of the balances is lost. Get "the correct balances at time T" from the receiving side and
load them when restarting the sender.

1. With `deploy/azure/sender-aca.sh snap`, take a copy of the current state to `/state/rebase/base.*` and tell the receiving side its time T.
2. The receiving side makes a CSV of each subscriber's balance at time T (`msisdn,balance`; raw 10 digits, in rupees). Recharges up to ts ≤ T,
   charges up to start_time ≤ T, built after late-arriving files from before T have all arrived.
3. Place it in the shared state with `deploy/azure/sender-aca.sh pull <CSV on the VM> /state/rebase/want.csv`.
4. Restart with `up <tag> … --rebase-csv /state/rebase/want.csv --rebase-base /state/rebase/base.bin`. The sender
   loads "the CSV value + (current balance − balance at T)" (keeping what was used after T). The number of people corrected appears in the `rebase` line of the log.
   The correction is applied only once (after correcting, it writes the state and puts a marker at `/state/rebase.applied`; restarting with the arguments still set does not apply it again).

---

<a id="japanese"></a>

# 通信会社の代わり(デモの間ずっと記録を送り続けるもの)

2026-12-14(Rust と Container Apps に移したのは同じ日の夜)。ライブデモの最中も、本物の通信会社から記録が届き続けている状態を作るためのコンポーネント。
本番には無い(本番では、ここが本物の通信会社になる)。

## 何をするか

過去14日と、その**続き**を作る送り手。本体は Rust の `opsim-engine`(`simulator/engine/`)。1回だけ作るもの(世界、
インシデントの段取り、タリフの PDF、苦情、正解の表)は Python の `opsim.generate` が受け持つ。

**過去と「いま」は1本の流れ**(2026-12-14 に本人が決めた)。過去14日は、この送り手を偽の時計で14日ぶん回して作る。
同じ仕組み、同じ量(`peak_rate`。`world.json` と manifest に残る)、同じ1日の波なので、程度側が「前の日・前の週の同じ時刻」と
比べても、量の桁がそろう。送り手は過去14日の終わりの状態(`live_state.json` と `live_state.bin`)から始め、その時刻
(2026-12-14 00:00 UTC)から「いま」までを待たずに埋めてから、壁時計で進む。埋めた分の届いた時刻は、それぞれの本来の時刻
にする(ファイルの時刻、Kafka の記録の時刻)。止めていた間も、起こし直すと同じように埋める。

届け方は本物の通信会社に合わせる(`docs/contracts.md` 4.0。2026-12-14 に本人が「ファイルの仮説」に決めた)。
事業者側(送り手)は Azure Container Apps、受ける側は VM。データはどれも受ける側の入り口を通る。

| もの | 届き方 |
|---|---|
| 利用記録 | 装置ごとに開いたファイルに入れ、区切り(データのゲートウェイは10分、音声・SMS・ローミングは60分)が終わるか、1ファイルの上限(`file_records`)になったら閉じる。区切りで閉じたファイルは 20〜90 秒後に、受ける側の SFTP の受け口(`inbox/usage/<装置>/`)に置く(隠した名前で書いてから付け替える。付け替えた時が届いた時)。collector が拾って `op.*` に入れる。連番と record_id は装置ごとに、過去14日の続きから通しで振る |
| チャージ | 残高が足りなくなる利用の少し前に入る。それとは別に、習慣のチャージ(加入者1人あたり1日 0.05 回。課題文の 5,000 万人で1日 400 万件に合わせた比)。1件ずつ Kafka の `op.recharge` に流す |
| ログ | ファイルを閉じた記録(`FILE_CLOSE`)、料金設定の版が変わった記録(`TARIFF_RELEASE`)、相手先との同期(6時間ごと)、ふだんの雑音(心拍、資格情報の混ざった行など。利用の 3%)。1件ずつ `op.log` に流す |
| 精算 | 相手先ごと・利用日ごとに、相手先が数えた件数と金額を、翌日 02:00 UTC に1ファイル、受け口(`inbox/settlement/`)に置く |
| 台帳・参照表・タリフの文書・苦情 | 過去14日を作る時に、SFTP の `landing/` に置く(受ける側の docintake が取り込む) |
| OCS の代役の初期状態、評価用の正解 | 同じく SFTP の `generated/` に置く |

- **量**: 設定は「週でいちばん多い時間の毎秒の件数」(`PEAK_RATE`)。1日の波はミラノの集計(`data/derived/milano_pattern.json`)に合わせる。加入者の住むクラスタと種類(音声・SMS・データ)ごとに、週の中の時間(インド時間)の活動量に比例させる。インド時間の夜中は山の 2 割ほど、平均は山の 6 割ほど。
- **加入者**: 公開データから作った 7,043 人を「型」にし、番号から計算で広げる(`SUBSCRIBERS`。本番は 5,000 万人)。1 人ずつ持つのは残高と最後に使った時刻(8 バイトずつ)だけ。写しの番号、IMSI、IMEI、氏名、住所などは番号から作る(`simulator/engine/src/world.rs` の `Population`。番号帯は使っていない先頭4桁から足し、`number_series.csv` に載せる)。
- **装置**: 中継の装置は `REPLICAS` 台ずつ(写しは `med-gw-01-r1` のような名前)。過去づくりは、この数に分けて並べる(受け持ち s は写しの番号 `k % S == s` の加入者と、`r % S == s` の装置)。偽の時計の 10 分ごとにそろえて進め、精算は全員分を足してから置く。生きた送り手は 1 つで全部を受け持つ。
- **料金**: 生きた送り手は OCS の代役の「いま有効な版」で計算する(10秒ごとに読み直す)。過去づくりは版の履歴(OCS の初期状態と同じもの)で時刻ごとに替える。タリフ文書と違えば、その記録は取りすぎ。過去14日のインシデント1の悪い版は、巻き戻されるまで効き続ける(印は `INC-GT-1`)。
- **残高**: 加入者ごとに、過去14日の終わりの残高から続ける。残高の連続(`BALANCE_CONTINUITY` の式)は過去14日からつながる。
- **ふだんの姿(本番らしさ)**。障害を起こしていない時も、現場で毎日起きることを混ぜる(試験に有利なきれいさを作らない):
  - 残高が足りないとき、半分の人は使う前にチャージする。残りの人は残高の分だけ使えて(1単位も買えなければ使えずに、記録は無い)、
    しばらく使わない(中央値6時間、長いと何日も。小さい世界では人ごとの濃さで割って、休む時間の割合をそろえる)。
    使えなかった利用は別の人に回し、毎秒の件数はそろえる。チャージはその人のふだんの額面(79〜299 ルピーが中心)。
  - 型の 3% はたくさん使う人で、データの1回の量が中央値で 25 倍、上限 10 倍(数十 GB)。不正の大きな記録と量が重なる。
  - SMS は続けて送られる(1通のあとに 45% で次が続き、5〜90 秒あと。最大 5 通)。同じ人の記録は1秒以上ずらすだけ。
  - ファイルの 3% は転送が詰まって遅れる(中央値5分、最大2時間)。転送は並べて走るので、遅れたファイルは後のファイルを
    止めず、届く順番が入れ替わる。0.2% のファイルは、同じ名前・同じ中身でもう一度届く(受け取りの確認が返らなかった再送)。
  - 交換機・SMSC・ゲートウェイの時計は、多くは ±2 秒、15% は ±60 秒ずれたまま(記録の時刻、ファイルの作成時刻、ログに乗る。
    課金・設定・ローミングの中継は合っている)。ずれは正解として manifest の `clock_skew_s` に残す。
  - 0.02% の行は壊れている(途中で切れる、番号が空、量が数でない、時刻の形が違う。障害の記録には混ぜない)。
  - 精算の額は、相手先の通貨からの換算と端数で、相手先・日ごとに ±0.4% ずれる(件数は合う)。
  - 本番の人数では、セルも人数に合わせて増やす(1セルあたり約 1,250 人、最大 100 倍。名前は元の名前 + 2桁で、参照表
    `cells.csv` にも載せる)。同じ人はいつも同じセルの写しを使う。
- **状態**(連番、残高、精算の途中、起こしている障害、どこまで作ったか)は、状態の共有(`/state` の `state.json` と `state.bin`)に10秒ごとに書く(写しを取って裏で書くので、作るのは止まらない。前の書き込みが終わるまで次は書かない)。起こし直すと、続きから作る。状態が無ければ、過去14日の終わりから始める。
- **速さ**: 手元の 4 コアで、加入者 5,000 万人・装置 4 台ずつ・山で毎秒 2 万件の 10 分ぶん(828 万件)を 6.7 秒で作った(毎秒約 124 万件。ファイルを書く分込み)。本番の山の約 60 倍。台帳(5,000 万行、11GB)を書くのは別に 105 秒。本番の量の過去14日は約 210 億件・利用ファイルだけで約 3TB になるので、手元に貯めずに受ける側へ直接届け、受ける側の速さに合わせる。

過去14日のインシデントは、決まった時刻に起きた送り手の障害として作ってある(`simulator/src/opsim/incidents.py`)。
2〜5(中継の欠落、二重課金、相手先、不正)は期間の中で終わっている(続きでは起きない)。1(料金設定の悪い版)は
OCS に残っている限り続く。デモでは、下の障害のコマンドで、いま起こす。

## 作り直しと起こし方(`deploy/azure/rebuild.sh`、`deploy/azure/sender-aca.sh`)

```bash
deploy/azure/sender-aca.sh build <git の参照>       # イメージ opsim-simulator:<短い SHA> を作る(Container Apps のジョブ)
PEAK_RATE=50 deploy/azure/rebuild.sh <タグ>          # 受ける側を空にして、過去14日から作り直す(本人の許可を得てから)
deploy/azure/sender-aca.sh logs                      # 送り手の様子(60秒ごとに1行)
deploy/azure/sender-aca.sh down | up <タグ>          # 止める・起こす(止めている間は費用が出ない)
```

`rebuild.sh` の段取り: 流し始めるのに要るのは、受ける側が動いていること・参照表・料金表・送り手の設定だけ(どれも小さい)。
加入者台帳(本番の人数で 5,000 万行・11GB)は検査の流れが使わないので、流し始めた後に裏で入れる。
送り手を止め、**同時に**受ける側を空にして起こす・ジョブで模擬データの元(送り手の設定・台帳・参照表・タリフの文書)を作る →
参照表とタリフの文書を `landing/` に置き、受ける側の seed と docintake(料金表だけ。`DOCINTAKE_PARTS=tariffs`)→
**同時に**ジョブで過去14日を作って受け口と Kafka に直接届ける(受け口に溜まった利用ファイルが `MAX_BACKLOG` を超えたら待つ)・
台帳を置いて docintake(台帳だけ。並列に、まとめて入れる)→ ジョブで苦情・正解・OCS の初期状態を作って置く →
受ける側の docintake(苦情。台帳の氏名を使うので台帳の後)と OCS の代役の起こし直し → 送り手を過去の終わりから起こす。

## 手元で動かす(受ける側を手元の compose で起こしたとき)

手元でも、上と同じ段取りで、同じ入り口に届ける。Azure と違うのは次の2つだけ。新しい compose の重ね書きや、
入力を作る別の道具は作らない。

- 送り手はイメージにしない。ビルド済みのバイナリ `simulator/engine/target/release/opsim-engine`(`dev/setup.sh` が作る)を
  そのまま動かす。`opsim.generate` もこれを呼ぶ。
- SFTP は通らない。利用記録と精算は collector が読むディレクトリ `data/runtime/inbox` に直接置く。Kafka は `127.0.0.1:29092`、
  OCS の代役は `127.0.0.1:8090`(compose は `VNET_IP` が無ければ 127.0.0.1 に開く。設定は要らない)。

リポジトリの直下で:

```bash
export DEV_NOFILE=$(ulimit -Hn)
C="docker compose -f deploy/compose.yaml -f dev/compose.test.yaml"   # VM と同じ構成。違うのは ClickHouse の開けるファイル数だけ
dev/images.sh                                              # 0. 受ける側のイメージ(コンテナを作るときに dev/setup.sh が済ませる。コードを変えたら作り直す)
mkdir -p data/runtime/inbox data/runtime/rejected && $C up -d --wait               # 受ける側を起こす
G="uv run --directory simulator python -m opsim.generate --seed 7"
Q=""                                                       # 量。本番は "--subscribers 50000000 --replicas 4 --file-records 5000 --peak-rate 20000"

$G $Q --phase prepare                                      # 1. 世界・台帳・参照表・タリフの文書(data/generated、data/landing)
$C --profile jobs run --rm seed && $C --profile jobs run --rm -e DOCINTAKE_PARTS=tariffs docintake   # 2. 料金表を先に(料金の検査が要る)
$C --profile jobs run --rm -e DOCINTAKE_PARTS=subscribers docintake &           #    台帳は裏で(検査の流れは使わない)
$G $Q --phase history --inbox data/runtime/inbox --kafka 127.0.0.1:29092 --max-backlog 2000
                                                           # 3. 過去の期間を、受ける側の速さに合わせて届ける
$G $Q --phase finish                                       # 4. 苦情・正解・OCS の初期状態
$C --profile jobs run --rm docintake                       # 5. 苦情を取り込み、OCS の代役を新しい初期状態で起こし直す
$C rm -sf ocs && docker volume rm -f racopilot_ocs && $C up -d ocs
simulator/engine/target/release/opsim-engine live --world data/generated/world.json --init data/generated \
  --state data/runtime/live --inbox data/runtime/inbox --kafka 127.0.0.1:29092 --ocs http://127.0.0.1:8090
                                                           # 6. 続きを「いま」で(障害は opsim.inject。--state の既定が同じ場所)
```

- **受ける側がどこまで受けられるかを測るとき**は、1〜3 だけでよい。3 は受け口に溜まった利用ファイルが `--max-backlog` を
  超えると待つので、送り手は受ける側の速さで進む。量を本番(`Q`)にすれば、加入者の数と1人あたりの濃さも本番どおりになる。
  本番の量の過去14日(約 210 億件)は手元では流し切れないので、測れたら止める(Ctrl-C。利用ファイルは隠した名前
  `.*.part` で書いてから付け替えるので、半端なファイルは collector に拾われない)。
- **過去から「いま」まで通すとき**は、流し切れる量で(`Q` は空。山で毎秒 50 件、加入者 7,043 人)。
- 0 の前に `dev/up.sh` のテスト用の PostgreSQL・ClickHouse が動いていたら止める(同じポートを開ける)。OCS の代役は 5 までは
  初期状態が無いので起き直しを繰り返すが、5 で起こし直せば動く。
- 作り直す前は、受ける側を空にする(`rebuild.sh` の 1 と同じ: compose の volume と `data/runtime`)。前の世界の続きが混ざる。
- 受ける側を通さずに送り手だけ試すとき: `--phase` を付けずに流すと `data/generated` にデータセットとして書く。
  `live` は `--dry-run <ファイル>` で Kafka なし、`--clock-start <エポック秒> --speed <倍率>` で時計を進められる(`simulator/tests/test_live.py`)。

## 障害を起こす(デモ中に1コマンドで)

```bash
I="deploy/azure/sender-aca.sh inject"
$I start GT5                         # 0円の不正。種類か、下の場面の名前で起こす
$I start drop --element med-gw-02 --minutes 20    # --minutes で、その分だけ続けて自動で止める
$I list                              # 起こしたものと、いまの状態・数
$I stop INJ-0003                     # 止める(all で全部)
$I report                            # 起こしてから何分で見つかったか
```

デモでは、ブラウザの操作ページ(`https://<受ける側の名前>/carrier/`)から起こす・止める・流量を変えることもできる。
押すとその場で起き、選んだ分(10・30・60 分、止めるまで)で自動で止まる。流量は山の毎秒の件数と、1日の波か平らかを、
送り手を止めずに変える(`opsim.inject rate <件数> [--flat]` と同じ)。ページは製品(console)ではなく、送り手と同じ
Container Apps の環境にいる `opsim.operator`(`deploy/azure/sender-aca.sh operator <タグ>`)で、受ける側の caddy が
`/carrier/` を VNet の中で渡す。合言葉(HTTP の Basic 認証。名前は何でもよい)は金庫の `opsim-operator-password`
(Azure portal で読む。チャットや記録には出さない)。CLI から起こしたものも、同じ一覧に並ぶ。
**背景の障害**: 本物の通信会社のように、人が押さなくても、操作ページが小さな障害(D2・D3・C1〜C4 から選ぶ)を同時に 2 個まで、1 つ 10〜20 分、起こしてから 5〜12 分の間を空けて起こし続ける。一覧の「Started by」で人が起こしたもの(Manual)と見分けられる。静かにしたいときはページで Off にする(起きているものは終わりまで続く)。指示のファイルの `background.enabled` に残る。

ページは毎秒読み直す。送り手は毎秒、実際の毎秒の件数(直近 3 秒)を `flow.json` に、障害ごとの被害の数(当たった記録、
取りすぎた額など)を `status.json` に書くので、流量を変えた結果も被害の増え方も、数秒で見える。

指示は送り手の状態の共有(`/state/injections.json`)に書く(短いジョブが `opsim.inject` を流す。返ってくるまで 1 分ほど)。
送り手は1秒ごとに指示を読み、何に当たったか(装置、タリフ、相手先、回線の数)を `status.json` に書く。起こした時刻は
送り手が当てた時刻なので、ジョブの待ち時間は「何分で見つかったか」に入らない。

### 種類

| 種類 | 起きること | ラベル(`gt_incident_id`) | 主な値(既定) |
|---|---|---|---|
| `tariff` | OCS に、文書より高い単価の版を出す。以後の記録は取りすぎ。止めると前の版に戻す。人が是正で巻き戻しても、送り手はそれを見て止まったことにする | 取りすぎの記録 | `--tariff`(加入者がいちばん多い、いま正しいタリフ)`--rating-group`(roam-data)`--factor`(3) |
| `drop` | 装置が記録を落とす。ファイルごと消えることもある(連番だけ進み、`COLLECT_TIMEOUT` のログ) | なし(届かないので付けようがない) | `--element`(4サークルのゲートウェイ)`--fraction`(0.9)`--lost-files`(0.1)`--stage`(both) |
| `duplicate` | 収集のやり直しで、直近のファイル(`--lookback-minutes`、60分)と、止めるまでに閉じるファイルが、新しい連番と record_id でもう一度届く。残高からも2回引かれる | 写しの記録 | `--element`(音声の装置1台とゲートウェイ1台) |
| `partner-gap` | 相手先との同期が止まり、そのローミングは未課金で届く(7割に `RATING_ERROR`)。一部は届かず、翌日の精算と合わない | 未課金の記録 | `--partner`(いちばん多い相手先)`--missing`(0.15)`--no-unrated` |
| `fraud` | クラスタの回線が zr-social を1回あたり数 GB 流す。zero-rated でないタリフの回線も 0 円 | 不正の記録 | `--cluster`(C-118)`--lines`(8。うち5は zero-rated でないタリフ)`--per-hour`(12) |
| `delay` | 装置のファイルが遅れて届く(作られた時刻は元のまま) | なし | `--element` `--minutes-late`(30) |
| `stall` | 装置のファイルが届かなくなる。止めると溜まっていた分がまとめて届く | なし | `--element`(`all` で全部) |
| `surge` | 量が何倍かになる | 増えた分 | `--element` `--service` `--circle` `--factor`(3) |
| `decline` | 量がゆっくり減る(1時間ごとに `--per-hour` ずつ) | なし | `--element` `--service` `--circle` `--per-hour`(0.05) |

`drop --stage`: `both` は中継の入出の差と、ファイルの件数の差の両方が出る(過去14日のインシデント2と同じ)。
`mediation` は中継の出口で落ちる(入出の差だけ。ファイルの締めの行は出た件数)。`transit` は運ぶ途中で落ちる
(件数の差だけ。中継のログは全部出したと言う)。

### 場面の名前(`_scratch/arrival-scenarios.md`)

| 名前 | 起こすもの | 見える所 |
|---|---|---|
| GT1〜GT5 | `tariff` `drop` `duplicate` `partner-gap` `fraud`(過去14日のインシデント1〜5と同じ種類) | 確定側 |
| C1 | `drop --fraction 0 --lost-files 0.5`(ファイルが丸ごと消える) | `FILE_SEQUENCE_GAP` |
| C2 | `drop --stage transit --fraction 0.3` | `FILE_COUNT_MISMATCH` |
| C3 | `drop --stage mediation --fraction 0.3` | `MEDIATION_IN_OUT_DIFF` |
| C4 | `partner-gap --no-unrated --missing 0.02`(少しずつ届かない) | 翌日 02:00 の `SETTLEMENT_MISMATCH` |
| D1 | (ふだんの姿。起こすものはない。装置ごとに区切りの長さと届く時刻が違う) | |
| D2 | `delay --minutes-late 30` | 程度側(届くまでの時間) |
| D3 | `stall`(1台) | 程度側(件数・ファイル数) |
| D4 | `stall --element all` | 程度側(全体が 0) |
| D5 | `surge --factor 3` | 程度側(前の週の同じ曜日と比べた量) |
| D6 | `decline --per-hour 0.05` | 程度側(幅を1日にして見る) |
| D7 | `stall` を 60 分で自動で止める(溜まっていた分がまとめて届く) | 程度側(作られてから届くまで) |
| D8 | `delay --minutes-late 90`(判断の済んだ時間帯に後から届く) | 程度側(見直すと変わる) |

## 苦情(流し続けの送り手)

障害に当たった加入者が、気づいてから問い合わせる苦情を、受ける側の SFTP の `landing/complaints/` に置く(`--landing`)。
形は過去の分と同じ(頭の `complaint_id`、`msisdn`、`received_at`、`channel`、`circle`、`plan`。メールは `From` などの頭も)。
番号は `CMP-L0000001` から(過去の分の `CMP-000001` と重ならない)。受ける側の `complaint-intake`(docintake の見張りの形。30 秒ごと)が新しく置かれたものを取り込み、`dispute-triage-agent`(`disputes`)が、原因の確定したインシデントの候補に足す(ADR 0012)。作り方は `simulator/engine/src/complaints.rs`。

どの苦情がどの障害から来たかは、評価専用の `eval.label` に流す(`{"event": "complaint", "injection_id", "complaint_id",
"source_file", "kind"}`。`kind` は tariff / duplicate / partner-gap / followup)。本文と頭には入れない。ふだんの苦情には流さない。

数と時刻はきれいに揃えない。値は仮(現場の数字を得たら置き換える):

| | 決め方(仮の値) | 根拠 |
|---|---|---|
| 問い合わせるか | 取りすぎの額 X が積もるほど増える: いつか問い合わせる確からしさ `pmax × (1 − e^(−X/A))`。料金の誤りは A = 40 ルピー、pmax = 0.25 × 気質。重複は「同じ行が2つ」で目に付くので A = 15 ルピー、pmax = 0.35 × 気質。気質は人ごとに対数正規(σ 0.8)で、同じ額でもすぐ書く人と書かない人がいる | 課題文「取りすぎはコンタクトセンターを苦情で溢れさせる」。小さい額は気づかれにくい |
| 取り漏れ(相手先の欠落で未課金) | 当たった人の約 3% が「利用が出ていない」と聞くだけ | 加入者は困らない(課題文「取り漏れは誰も気づかないまま何日も漏れる」) |
| 苦情にならないもの | 落ちた記録、遅れ、止まり、量の増減、不正 | 加入者の残高が変わらない |
| 気づくまで | 対数正規。料金の誤りは中央値 10 時間、重複は 6 時間(σ 1.0、15 分〜10 日) | 残高の通知やアプリを見て気づく |
| 届く時刻 | 受け付けの多さの重みで間引く: インド時間の 10〜12 時と 18〜21 時が多く、夜中はほとんど無い。月曜が多く日曜が少ない。祭り(10〜11 月)と月初め(1〜5 日)は多い。日ごとに ±25% ほどぶれる | コンタクトセンターの受け付けの形 |
| 届く経路 | 昼は電話(IVR)と店が増え、夜はアプリとメールが増える | |
| もう一度書く | 障害の苦情の 2 割は、1〜3 日後に前の番号を添えてもう一度書く | 返事が無いとき |
| ふだんの苦情 | 1人1日 0.0007 件(月に約 2%)。受け付けの重みに合わせる。12% は障害の苦情に似た内容(ローミングが高い、2回引かれた、残高がすぐ無くなる)だが障害とは関係ない。0.6% に指示の注入が混ざる | 照合が「似ているだけの苦情」に引っかからないかを試せるように |
| 本文 | 正確に書く人(45%)、だいたいで書く人(40%)、日付や額を少し覚え違える人(15%)。個人の情報(折り返しの番号、名前、身分証、メール)が一部に混ざる | |

## 評価専用のトピック `eval.label`

検知の側は読まない(`pipeline/README.md`)。送り手が書くのは次の3つ。記録1件ごとのラベルは、これまで通り取り込みが書く。

| いつ | キー | 値 |
|---|---|---|
| 起こした | 障害の ID | `{"injection_id","event":"start","kind","at","params","targets"}` |
| 当たったファイル | ファイル名 | `{"injection_id","event":"file","source_file"}`。欠落・二重のファイル、消えたファイルの次のファイル(連番の飛びが見える所)、未課金や届かない分を含む精算ファイル |
| 止めた | 障害の ID | `{"injection_id","event":"stop","kind","at","counts","rolled_back_by_system"}`。`counts` はラベルを付けた件数、届かなかった件数、取りすぎ・取り漏れの額、当たったファイルの数 |

加入者の番号は書かない(平文の識別子を下流に出さないため。回線の数だけ書く)。

### 何分で見つかったか(`opsim.inject report`)

`eval.label` と `ra.finding` を頭から読み、障害ごとに、いちばん早い finding とその時刻を出す。
当たったかどうかは、finding の `ref_id` が、その障害のラベルの付いた記録か、その障害が当たったファイルを指しているかで決める
(時刻が近いだけでは数えない)。程度側で見る障害(delay、stall、surge、decline)は確定側の検査に掛からないので、
「見つかっていない」になる。見張りのエージェントか人が見つけた時刻を控える。

## 量を変えて、受ける側を測る

本番の量・本物の1日の波で負荷をかけるときは、流し続けの送り手を使う(過去づくりは過去を作り終えるための道具で、
届ける速さは受ける側の受け口の溜まりでしか絞らない)。送り手は壁時計で動き、届く速さは1日の波のまま、山の時間に
`--peak-rate` の件数になる。過去を作っていない世界(`--phase prepare` だけ)からでも、いまから、期間の始まりの残高で始める
(過去の障害の段取りは使わない)。本番の量の世界では1ファイル 5,000 件なので、毎秒 2 万件でもファイルは毎秒 4 個で、
SFTP の接続1本で足りる。過去なしで始める前に `opsim.generate --phase fresh --out /data` を流す(OCS の代役の初期状態を、送り手が始める残高と
文書どおりの料金の版で作り、過去の終わりの状態を消す。world.json に苦情の材料が無ければ足す)。OCS の代役は、この
`ocs_seed.json` と `ocs_subscribers.csv` を受ける側の `generated/` に置いて、volume を空にして起こし直す(5,000 万人で約7分)。
送り手の状態(`/state`)も空にしておく。山の速さを何時間も保つ(1日の波を使わない)ときは `--peak-rate` の代わりに `--flat-rate N`
(いつも毎秒 N 件)。例: `deploy/azure/sender-aca.sh up <タグ> --flat-rate 20000`。

受ける側(collector → Kafka → 取り込み → 検査 → ClickHouse)がどの量まで受け切れるかを測るのは、受ける側の担当
(ClickHouse のスレッド)。送り手は、言われた量を出す側(2026-12-14 に本人と決めた)。

```bash
deploy/azure/sender-aca.sh up <タグ> --peak-rate 2000    # 山で毎秒 2,000 件にして起こし直す(1日の波はそのまま)
deploy/azure/sender-aca.sh logs                          # records_per_s、behind_s を見る
deploy/azure/sender-aca.sh up <タグ>                     # 過去14日と同じ量に戻す
```

- 送り手の様子の1行: `records_per_s`(作った利用記録)、`messages_per_s`(Kafka に送ったチャージとログ)、`level`(いまの量の、
  山に対する割合)、`behind_s`(いまより何秒遅れて作っているか)、`errors`(Kafka に送れなかった数)。`behind_s` が増えなければ、
  送り手は言われた量を出せている。
- 連番と残高は続きのまま(量だけ変わる)。測った量が過去14日の量と違う間は、程度側の比べる相手と量の桁が合わない。
  デモの量が決まったら、その量で作り直す(`PEAK_RATE=… SUBSCRIBERS=50000000 REPLICAS=4 FILE_RECORDS=5000 rebuild.sh`)。
- 試しに量を上げた間の記録も、受ける側には本物の記録として残る。

## 決めたことと、残っていること

- 量の既定は、山で毎秒 50 件(1日に約 250 万件、過去14日で約 3,500 万件)。私(Claude)が置いた値で、本人は本番の量
  (山で毎秒 2 万件、加入者 5,000 万人)を求めている。本番の量の過去14日を受け切れるかは、受ける側の速さで決まる
  (ClickHouse のスレッドが測る)。
- 是正のクレジット(OCS の残高を足す)は、送り手の残高には入らない。クレジットの後、その加入者の次のチャージで
  `BALANCE_CONTINUITY` が鳴る(`_scratch/to-confirm.md`)。
- 1回だけ作るもの(世界、苦情、PDF、正解の表)は Python のまま。送り手が読む世界は `world.json` で受け渡す。

### 残高を外から直す(状態を失ったあと)

送り手の状態(`state.bin`)が壊れて残高の一部を失ったときの立て直し。受ける側から「時刻 T のあるべき残高」をもらい、
送り手を起こし直すときに入れる。

1. `deploy/azure/sender-aca.sh snap` で、いまの状態の写しを `/state/rebase/base.*` に取り、その時刻 T を受ける側に伝える。
2. 受ける側が、T の時点の加入者ごとの残高(`msisdn,balance`。生の 10 桁、ルピー)を CSV にする。チャージは ts ≤ T、
   課金は start_time ≤ T までで、T より前の遅れて届くファイルが届き切ってから作る。
3. `deploy/azure/sender-aca.sh pull <VM の上の CSV> /state/rebase/want.csv` で共有に置く。
4. `up <タグ> … --rebase-csv /state/rebase/want.csv --rebase-base /state/rebase/base.bin` で起こし直す。送り手は
   「CSV の値 +(いまの残高 − T の残高)」を入れる(T のあとに使った分を保つ)。直した人数はログの `rebase` の行に出る。
   直しは 1 度だけかかる(直したら状態を書き、`/state/rebase.applied` に印を置く。引数を付けたまま起き直しても重ねない)。
