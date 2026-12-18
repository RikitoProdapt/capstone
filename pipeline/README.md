# pipeline

_Japanese version below: [日本語](#japanese)_

Two Flink 2.3 jobs (DataStream API, Java 17). `docs/reference/contracts.md` is the source of truth for the agreements.

| Job | Where it runs | Input | Output |
|---|---|---|---|
| `intake` | clear zone | `op.usage.csv` `op.usage.fw` `op.recharge` `op.log` `op.settlement` (clear data) | `ra.usage` `ra.recharge` `ra.file` `ra.log` `ra.settlement` `ra.reject` `eval.label` |
| `checks` | masked side | `ra.usage` `ra.recharge` `ra.file` `ra.log` `ra.settlement` `ra.reject` `ra.tariff` | `ra.finding` `ra.alarm` |

## Layout

```
pipeline/
  common/    Topic names, JSON, Kafka read/write, runtime settings (checkpoints etc.). Never handles clear data
  masking/   Masking (contracts chapter 3). Masker, RefTables. No Flink dependency
  intake/    Line parsing (CSV, fixed-width, JSON, logs) → masking → ra.*. Depends on common and masking
  checks/    Checks on arrival → findings, alarms. Depends only on common (not on masking, not on the key)
  e2e/       Integration test only (GeneratedDataIT). Runs the simulator's generated data through intake and checks
```

That `checks` does not reference `masking` is verified by the Maven dependencies and by `RatingTest.checksDoesNotSeeTheMaskingModuleOrLabels`.
`checks` does not read `eval.label`, and no type in it carries `gt_incident_id`.

The pure logic (`Masker`, `UsageParsers`, `LogLineParser`, `IntakeProcessor`, `Rating`) can be unit-tested without Flink.

## Build, test, run

```bash
cd pipeline
mvn -q test       # all tests
mvn -q package    # build the jars
```

- Jars to submit to the cluster: `intake/target/intake-0.1.0-job.jar` (entry point `racopilot.pipeline.intake.IntakeJob`),
  `checks/target/checks-0.1.0-job.jar` (entry point `racopilot.pipeline.checks.ChecksJob`). They do not include Flink itself. They include the Kafka connector and Jackson.
- They run only in the container setup (`deploy/compose.yaml`).

Environment variables:

| Name | Default | Used by |
|---|---|---|
| `KAFKA_BOOTSTRAP` | `localhost:9092` | both |
| `MASK_KEY_FILE` | (required) | intake only |
| `REF_DIR` | `data/landing/ref` | intake only |
| `PIPELINE_PARALLELISM` | 1 | both |
| `CHECKPOINT_DIR` | `data/runtime/flink/checkpoints` | both (each job gets a subdirectory named after it) |
| `CHECKPOINT_INTERVAL_MS` | 10000 | both |
| `STATE_BACKEND` | `rocksdb` | both |
| `KAFKA_TRANSACTION_TIMEOUT_MS` | 900000 | both |
| `RESTORE_PATH` / `INTAKE_RESTORE_PATH` / `CHECKS_RESTORE_PATH` | none (`latest` for checks in the container) | Checkpoint to resume from. `latest` means the newest completed checkpoint in this job's directory (a fresh start if there is none) |
| `CHECKS_RETENTION_HOURS` | 168 | checks. How long per-subscriber and per-element state is kept (per-subscriber state is measured by arrival time; see "State and scale" below) |
| `CHECKS_START_FROM` | `earliest` | checks. Where to start reading when starting without state. `earliest` or `committed` (see "Starting without state" below) |
| `CHECKS_STATE_TTL_DAYS` | 30 | checks. Wall-clock TTL that cleans up state of subscribers whose records have stopped. At least twice the retention period (shorter values are refused at startup) |
| `INTAKE_MAX_CLOCK_AHEAD_SECONDS` | 300 | intake. Reject a record whose time is further ahead of its arrival time than this (tolerance for sender clock drift. This is input validation, not a detection threshold) |
| `CHECKS_SETTLEMENT_TTL_DAYS` `CHECKS_ALARM_TTL_DAYS` `CHECKS_REJECT_TTL_DAYS` | 45 / 30 / 7 | checks. Wall-clock TTLs |
| `INTAKE_FILE_CONTEXT_TTL_HOURS` | 168 | intake. Time until the context of a file whose trailer never arrives is dropped |

The key and the reference tables are not part of the job definition. The worker (TaskManager) reads them from files at startup. In the container, expose them to the worker at the same path.

## Delivery guarantees

- Checkpoints are exactly-once. Kafka read offsets are held in Flink state and are also committed to Kafka when a checkpoint completes.
- Writes use Kafka transactions (`DeliveryGuarantee.EXACTLY_ONCE`). They commit when a checkpoint completes, so downstream sees a delay of up to one checkpoint interval. Readers use `read_committed` (checks does too).
- Checkpoints are kept when the job is stopped (`RETAIN_ON_CANCELLATION`). Pass the checkpoint to resume from with `RESTORE_PATH` or `flink run -s`.
- In the container, checks runs with `CHECKS_RESTORE_PATH=latest` and continues from the newest checkpoint every time it is recreated. Before, every recreation started without state and re-read from the beginning, and each time all of Kafka became a backlog (2026-12-15, about 23 million records of usage alone). When the shape of the state changes, confirm the old state can be read before deploying (if it cannot, startup fails. In that case clear the directory and start from the beginning. Clear the directory only with the operations team's approval). Directories of old job IDs are not deleted and remain.
- Separately, if the operator resends the same record, it is dropped as a resend by `record_id` / `recharge_id` / file name / line number (no alarm).

## intake behaviour

- Usage and settlement are split by "topic + Kafka key". The content of the header line (`#HDR` / `H`) is held in per-key state, and `ne_token` `source_file` `file_seq` are added to the following lines. On the trailer line it emits the `ra.file` TRAILER (declared count and received count) and clears the state.
- The received count includes data lines that could not be parsed (rejected lines are reported separately as `PARSE_REJECT`).
- If data lines arrive with no header line, the records are not dropped. They are emitted with `ne_token` and `file_seq` set to null.
- A line that cannot be parsed produces only a reason code in `ra.reject`. The line content is not emitted. The exception (`RejectException`) carries only the reason code and does not even build a stack trace.
- Fields passed through unmasked (`record_id` `recharge_id` `tariff_id` `rating_group` `partner_id`, file names, etc.) are validated for shape; if one does not match, the whole line is rejected. IDs and file names pass only when they "have the shape of an ID and do not have the shape of an identifier": values of 7 or more digits only (phone numbers, IMSI, IMEI), IPs, host names in the reference tables or values that look like host names, and cell-ID shapes do not pass even in an ID field (a line whose columns have shifted so that another subscriber's number lands in the `record_id` position gets `BAD_RECORD_ID`).
- **Exit check**: every record emitted to `ra.*` and `eval.label` is checked field by field just before it is emitted; if even one field fails, the whole record is rejected with `LEAK_GUARD`. How a field is checked depends on its kind (`KINDS` in `IntakeProcessor`): values we created ourselves (constants, reference-table values, timestamps) and values whose ID shape was checked when read pass as is; token fields must have the shape the masking produces; code fields (partner, tariff, etc.) must not look like an identifier (digits-only value, IP, host name, cell ID, email) if they contain digits, dots or @; free-text fields (log body and attributes, including their names) must be unchanged by the free-text rules. Fields not in `KINDS` are checked as free text, so adding fields does not loosen the check. Numbers must not contain integers of 10 or more digits. It also checks that none of that line's clear identifiers remain. (Before, every field was run through the free-text rules again, which took 95% of intake time. On 2026-12-15 this was changed to per-kind checks.)
- A record whose time is ahead of its arrival time (tolerance 300 seconds) is rejected with `EVENT_TIME_IN_FUTURE`. A file whose header creation time is in the future gets `BAD_HEADER`.
- Logs: `key=value` pairs are split. Secret keys (whose name contains `api_key` `password` `passwd` `pwd` `secret` `token` `credential` `authorization` anywhere, such as `client_secret` `access_token` `db_password`) become `[REMOVED]`; `host` / `ip` become tokens; keys whose name contains `msisdn` `imsi` `imei` `cell` `account` become tokens of that kind; `file` and `record` pass as is if they have an ID shape and not an identifier shape (otherwise a token or `[REMOVED]`); other values and the body are scrubbed with the free-text rules. Key names go through the same rules.
- Free-text rules (Java side): `Authorization: <scheme> <value>` and `Bearer` / `Basic` + a long value, `name=value` / `name: value` where the name contains a secret word, emails, host names (`*.opnet.example` and those in the reference tables), IPv4, cell-ID shapes (the shape is built from the IDs in the reference tables; roaming cells not in the reference tables are also caught by shape), card numbers, and runs of 10 or more digits even when preceded or followed by letters or `_` (`msisdn_9820012345`). **The free-text rules in `services/src/racopilot/masking.py` are weaker than these (this task did not change services/). Java and Python give different results for the same input in places, so the Python side needs to be aligned.** Fragments that are neither `key=value` nor `msg` (such as `Authorization: Bearer …`) are prepended to the body and go through the same rules.
- `gt_incident_id` is emitted only to `eval.label` (only when it has a value).

## checks behaviour

Checks run when a record arrives. The only exception is balance continuity (`BALANCE_CONTINUITY`), which waits for input progress (see "Balance continuity" below). No periodic processing and no thresholds are used.

| control | Key | Check |
|---|---|---|
| `UNRATED_USAGE` `RATING_MISMATCH` `INVALID_ZERO_RATING` `DUPLICATE_CHARGE` | `sub_token` | Compute `ceil(quantity/unit_size)*price_per_unit` from the tariff (broadcast state) and compare in BigDecimal. The version is the one valid at `start_time`. `delta = actual − expected` (positive means over-charging) |
| `RECHARGE_ARITHMETIC` `BALANCE_CONTINUITY` | `sub_token` | `delta = expected balance − actual balance` (positive, i.e. over-charging, when the balance is lower) |
| `FILE_SEQUENCE_GAP` `FILE_COUNT_MISMATCH` | stream + element (or partner) | Sequence gaps; declared count vs received count. A sequence that passes its maximum (set by the number of digits of the sequence in the file name; 999999 for 6 digits) and returns to 1 is treated as continuing, and gaps across the wrap are also found. If a number in the already received range is used by a different file, it is treated as a renumbering and the new run is followed afresh (metric `sequenceResets`) |
| `MEDIATION_IN_OUT_DIFF` | `ne_token` | `records_in ≠ records_out` in `FILE_CLOSE` |
| `SETTLEMENT_MISMATCH` | partner, day (and within it per service and rating_group) | Our count and amount (sum of usage excluding resends) against the settlement lines. Multiple lines for the same (service, rating_group) are summed (the same `line_no` in the same file is a resend and is not added). When the settlement file's trailer (`ra.file` TRAILER) arrives, each (service, rating_group) with no line is compared as "partner 0 records, 0 amount" (`detail.reason = NO_SETTLEMENT_LINE`). `delta = ours − partner's` |
| `PARSE_REJECT` | file | One line of `ra.reject`. `ra.*` records that checks could not read also become this, carrying only their position |

**Revision and resolution**: findings for the same subject are re-emitted with the same `finding_id` (hash of the control and the subject's ID). `detail.status` is `open` / `revised` / `resolved`. For alarms, a revision replaces the amount and a resolution subtracts the count and amount. When the count reaches 0, `status: cleared`.

**Order of tariffs and usage**: usage is checked against the tariff present when it arrives, and the record and its check result are kept in state for the retention period. When a tariff version arrives, all usage within that version's validity period is re-checked, and only results that changed are revised, resolved or re-emitted with the same `finding_id` (resolution has `detail.reason = TARIFF_ARRIVED`). Whether the tariff or the usage arrives first, and even if a newer version arrives before an older one, the final result is the same. Usage whose `tariff_id` is not in the tariff is emitted at once as `UNRATED_USAGE`, as the contract says (it does not wait silently).

**Classifying zero charges** (contracts chapter 5): if the `rating_group` is in the document's zero-rated list, 0 is correct even with no rate line. If it is not in the list and the charge is 0, it is `INVALID_ZERO_RATING` (with a rate line, `delta = −expected amount`; with no line, `delta` is null and `detail.reason = ZERO_CHARGE_NO_RATE_FOR_GROUP`). An empty amount, a tariff not in the tariff table, or a non-zero amount with no rate line is `UNRATED_USAGE`. Whether a rate line exists does not change the control.

**Recharges at the same time**: when several recharges share the same millisecond, balance continuity is checked with them ordered by `balance_before` ascending (then `balance_after`, then `recharge_id`), not by arrival order.

**Unreadable `ra.*` records**: the event time of a `PARSE_REJECT` is the time the record arrived (the Kafka timestamp). Processing time is not used, so re-reading gives the same `alarm_id`.

**Balance continuity**: with P the recharge just before recharge R, check `P.balance_after − Σ rated_amount in (P.ts, R.ts] = R.balance_before`. The first recharge seen for a subscriber has nothing to compare with and is not checked.

- **When the check runs**: R is checked after the records that arrived before R (those with a Kafka timestamp at or before R's) have been read on all partitions of `ra.usage` and `ra.recharge` (when input progress, the watermark, reaches R's arrival time; an event-time timer). The usual delay is the few seconds until read positions line up. In a catch-up read after a stop, even if the recharge topic is read ahead, a recharge whose in-between usage "simply has not been read yet" does not raise an alarm. Before, the check ran the moment the recharge arrived, and on a VM that was reading usage 2–3 days behind, about 4.7 million stayed open where there should have been 0 (2026-12-15).
- **Usage that arrives after R** (truly late usage): when it arrives, that interval is re-checked and a revision or resolution is emitted. The same holds when recharges or usage do not arrive in time order.
- **How interval totals are held**: each recharge holds the total of charges in the interval since the previous recharge. When usage arrives, it is just added to the total of the interval it falls in (the earliest recharge at or after the usage time); the ledger is not re-read. The neighbouring recharges are found from the per-subscriber sorted list of recharge keys. Charges in the ledger are read one by one only when a recharge at a new time splits an interval in two, and when the ledger is folded. Before, each usage record re-read all of that subscriber's recharges (twice) and all charges in the retention period, so it slowed down as records per subscriber grew (in a local measurement, 90% of check time was state reads).

**Alarms**: `alarm_id` = hash of control + dimensions + 1-hour bucket (event time). The dimensions per control are only the fields that locate the cause (usage controls: service, rating_group, tariff_id, ne_token, circle, cell_cluster, partner_id. Recharge controls: circle, channel. File controls: ne_token / partner_id, stream). The alarm is re-emitted each time a finding arrives. `subscribers` is an approximate count by HyperLogLog (1024 registers).

## State and scale

| State | Key | Growth | Cleanup |
|---|---|---|---|
| Usage records and their rating result (used for resend checks, as the original for duplicate charges, and for re-checking when a tariff arrives) | subscriber | subscribers × records in the retention period. Each entry is the record itself (a few hundred bytes) | By arrival time (records that arrived before input progress − retention are removed when a record arrives). Subscribers whose records have stopped: wall-clock TTL |
| Duplicate-charge fingerprints (→ original record_id), recharge IDs seen | subscriber | same as above | same as above |
| Balance ledger (recharges and the charges after them) | subscriber | number of recharges + charges in the retention period | Charges that arrived before the retention period are folded as a total into the preceding recharge. One recharge is kept as the base. Anything with a time later than the most recently arrived record is not folded |
| Tariffs | broadcast | tariffs × versions (small) | never removed |
| Sequence numbers, open gaps, files seen | stream + element | elements × files in the retention period | By the time it arrived at that key (`arrived_at`) |
| Settlement totals (per service and rating_group), lines added, file-read-complete markers | partner, day | small | Wall-clock TTL (once the day is over, no further records come) |
| Alarms | alarm_id | locations × time buckets | Wall-clock TTL (same reason) |
| Rejected-line checks | file | number of rejected lines | Wall-clock TTL (same reason) |

- At 50 million subscribers, the per-subscriber state is what grows. The usage records themselves (a few hundred bytes each) pile up as "subscribers × records in the retention period". With 7 days of retention and 20 records a day, that is about 140 per subscriber, about 7 billion in total, on the order of several TB (an estimate, not measured). To keep results unchanged when a tariff arrives later, already-checked usage is also kept for the retention period (before, only usage waiting for a tariff was kept). It does not fit in memory, so the container uses RocksDB (incremental checkpoints) and spreads it by raising parallelism. The key is `sub_token`, so skew is small. Retention can be shortened with `CHECKS_RETENTION_HOURS`.
- **How retention is measured**: per-subscriber state is measured by "arrival time" (the timestamp Kafka put on the `ra.*` record), not by the time written in the record (`start_time` etc.). The reference is Flink's watermark, which reflects the partition furthest behind in arrival time among all partitions being read. Cleanup happens when an operator receives a record and reads that value (no timers are used for cleanup). When many days are read at once after a stop, read speed differs by topic and partition, and recharges alone can get days ahead. When it was measured by record time, state was removed while the counterpart (usage) had not been read yet, and `BALANCE_CONTINUITY` stayed open (206 in a 14-day catch-up read on real Kafka). Arrival time never goes backwards within a partition, so the result is the same as an in-order arrival regardless of catch-up length or read order.
- **Idle partitions**: progress is determined only by the partitions of `ra.usage` and `ra.recharge` (input from files, logs, settlement, rejected lines and tariffs does not hold progress back). The mechanism that "drops a partition with no records for a while from the calculation" (Flink's `withIdleness`) is not used. Dropping by wall-clock time would make progress jump when reading of one partition stalls in the middle of a catch-up read (broker failover, fetch delay), and state would be removed before the stalled partition's records arrive. Instead, if a partition receives no records at all, progress stops, and cleanup and the balance continuity check stop (other detection does not stop. Balance checks run in bulk once progress moves again. State grows and is removed by `CHECKS_STATE_TTL_DAYS`). `ra.usage` and `ra.recharge` are keyed by subscriber, so a partition staying empty in a running system is unlikely. Stopping a single partition on a real broker has not been tested.
- **Things made independent of arrival order**: for duplicate charges, if both files are from the same element, the one with the smaller sequence number (or line number within the same file) is the original and the larger one the duplicate (not decided by arrival order). Each sequence gap produces one finding per "run of missing numbers", and its subject is the file right after that run.
- Operators keyed by file, element or partner handle small volumes, and parallelism 1–2 is enough. Alarm aggregation is proportional to the volume of findings.
- intake state is only the context of files being read (proportional to the number of files; cleared on the trailer line).

## Starting without state

When resuming from a checkpoint or savepoint, read positions and state are restored from it (the settings below are not used). Behaviour when starting without state:

| Job | Default | What happens |
|---|---|---|
| checks | read all of `ra.*` from the beginning (`CHECKS_START_FROM=earliest`) | State is rebuilt and the same results are re-emitted with the same `finding_id` / `alarm_id` (downstream, the later value wins). No wrong findings are produced, but reading everything left in the topics takes time, and the same content is written once more to `ra.finding` / `ra.alarm`. During the re-read, alarm counts are visible as intermediate values that are still growing |
| checks | when `CHECKS_START_FROM=committed` is set explicitly | Reads from the group's previous position. Tariffs are always read from the beginning, so rating checks are correct, but there is no state built from earlier records: resend checks (a resend of a record that arrived before the stop is checked as a new record), originals for duplicate charges, the balance ledger (the first recharge has nothing to compare with and is not checked), sequences (one gap is missed, or seen as a renumbering), settlement totals (our total comes out smaller and **gives a wrong `SETTLEMENT_MISMATCH`**), alarm aggregation (**overwrites the downstream value with a count restarted from 0**). It can give wrong results, so it is not the default |
| intake | read from the group's previous position (from the beginning if there is none) | There is no context for files being read (header content, received count). The remaining lines of a file being read at the stop are emitted with `ne_token` `file_seq` null, and on the trailer line the received count does not match, so **one wrong `FILE_COUNT_MISMATCH` per file can be emitted**. Re-reading from the beginning gives no errors, but everything is emitted to `ra.*` again (checks drops them as resends). Do not start intake without state (keep the checkpoint and resume). This has not been fixed |

`ra.tariff` is a compacted topic keyed by `tariff_id`, so old versions disappear after compaction. Re-reading from the beginning without state turns usage in an old version's validity period into `UNRATED_USAGE` as "no version valid at that time" (wrong). Fixing it needs a contract change: make the key `tariff_id` + `doc_version` (or do not compact).

## Transaction timeout

- intake and checks write in transactions that commit when a checkpoint completes. While a job is stopped, uncommitted transactions stay open, and the broker aborts them after `transaction.timeout.ms` (`KAFKA_TRANSACTION_TIMEOUT_MS`, default 900,000 ms = 15 minutes).
- The default equals the broker's default `transaction.max.timeout.ms` (15 minutes), the upper limit that can be set without changing the broker. To go longer, raise the broker's `transaction.max.timeout.ms` first (passing a longer value without raising it makes Kafka refuse at startup). Values at or below the checkpoint interval are refused at startup.
- **Limit**: if a checkpoint completed but the job crashed before its commit reached the broker, and stayed stopped longer than the timeout, the commit on resume fails and one checkpoint interval of output is lost (read positions have advanced, so it is not re-read). Flink only logs this as a warning and the job continues.
- **What a recovery drill should confirm** (not done): crash the job right after a checkpoint completes, keep it stopped longer than the timeout, then resume. (1) Does the log show a commit failure (`ProducerFencedException` / `InvalidPidMappingException` / transaction timeout)? (2) Does the number of `op.*` lines match the number of `ra.*` records + the number in `ra.reject`? (3) If not, does resuming again from the previous checkpoint fill the gap? If stops may exceed the timeout in operation (such as overnight stops), extend the timeout together with the broker's upper limit.

## Constants

There are no detection thresholds (values a person tunes). The remaining constants are for state duration, input validation and mechanism needs.

| Constant | Value | Where | Effect |
|---|---|---|---|
| Retention period | 168 hours (`CHECKS_RETENTION_HOURS`) | checks | Counterparts that arrive later than this are not matched (resends, duplicate charges, balance, tariff re-checks, sequences). Shorter means less state and less tolerance of delay |
| Cleanup interval | 1/8 of the retention period | checks subscriber | Each time progress advances by this much, old entries for that subscriber are removed. Does not affect results (removal is delayed by at most this much) |
| Subscriber state TTL | 30 days (`CHECKS_STATE_TTL_DAYS`, at least twice the retention period) | checks subscriber | Removes state of subscribers whose records have stopped. When a record next arrives, the first recharge has nothing to compare with (same as a new subscriber). If progress stops for longer than 30 days, the ledgers of active subscribers are also discarded and one balance check is skipped |
| Settlement / alarm / rejected-line TTL | 45 / 30 / 7 days | checks | Wall-clock. Revisions and resolutions that arrive after an alarm's state is gone have nowhere to add to, so they are counted instead of emitted (metric `alarmUpdateAfterExpiryDropped`). If a new finding arrives after removal, the same `alarm_id` restarts from count 1 (only for records more than 30 days late. It overwrites the downstream value with a smaller count. Not fixed) |
| Alarm bucket | 1 hour (event time) | checks | Part of `alarm_id`. A contract value |
| Approximate subscriber count | HyperLogLog 1024 registers | checks alarm | Error in `subscribers` is about 3% |
| Recharges at the same time | up to 1000 per millisecond | checks subscriber | How the sort key is built. Exceeding it is not expected |
| Sequence wrap detection | half the maximum | checks file | When a number goes back, if the forward distance is less than half a cycle it is a wrap; otherwise it is a late file or a renumbering. Even for a number that moved forward, a jump of half a cycle or more is ignored as a file from before the wrap arriving late (metric `filesFromBeforeWrap`) |
| Clock drift tolerance | 300 seconds (`INTAKE_MAX_CLOCK_AHEAD_SECONDS`) | intake | A record whose time is further ahead of its arrival time (Kafka timestamp) than this is rejected with `EVENT_TIME_IN_FUTURE`. Usage later than the file's creation time is also rejected. The basis is the drift of NTP-synced element clocks (on the order of seconds) plus margin; it is not a detection threshold. Letting future-dated records through would stop that subscriber's balance ledger from being folded |
| File context TTL | 168 hours | intake | Removes the context of a file whose trailer never arrives |
| ID length | up to 80 characters | intake | Shape validation of `record_id` etc. |
| Digit runs | 7 or more digits (ID fields), 10 or more digits (free text) | masking | Digits-only values of this length or more are treated as identifiers and not passed / tokenised |

## Not yet verified

- Resuming on RocksDB (tests use RocksDB, the same as production; run them on Linux where RocksDB works), recovery after a crash in the middle of processing (transaction not committed), running on Kafka with parallelism 2 or more, performance with large data.

## Known limits

- If a `record_id` that arrived before the retention period arrives again, it is checked as a new record (not dropped as a resend).
- For a recharge that arrives later than the retention period, the charges before and after it cannot be separated, so balance continuity between that recharge and the next is not checked (metric `balanceUnverifiable`).
- Charges that did not arrive within the retention period after a recharge arrived do not re-run the `BALANCE_CONTINUITY` check even if they arrive later (the finding stays open. metric `balanceLateUsage`).
- For duplicate charges between records from different elements, the original cannot be decided by file sequence, so the one that arrived first is the original.
- When input has no Kafka timestamp (when tests pass a sequence directly), there is no progress, so per-subscriber state is not removed.
- When a tariff version arrives, it walks the usage held for all subscribers and re-checks those on that tariff from that version's effective start onward. This assumes tariff versions arrive rarely; the processing at the moment of arrival is heavy (the time at 50 million subscribers has not been measured). Usage that arrived before the retention period cannot be re-checked.
- If a large amount of usage is read before the tariffs, for example right after startup, a large number of `UNRATED_USAGE` are emitted at first and resolved when the tariffs arrive (48,772 when the generated data is fed with tariffs last). The final result is the same, but it is visible downstream in the meantime.
- `ra.tariff` is a compacted topic keyed by `tariff_id`, so old versions disappear after compaction ("Starting without state").
- If a sequence is renumbered below the smallest number seen so far, it cannot be told apart from "earlier numbers arriving late" rather than a renumbering, and the space in between is reported as a gap.
- The settlement file-read-complete marker is built from the `ra.file` TRAILER and the date in the file name `STL_<partner>_<YYYYMMDD>.csv`. `ra.file` has no usage-date field, so for files not named this way, settlement with dropped lines is not visible. The same applies when one file contains several days. Adding `ra.file.usage_date` (for settlement) to the contract would be better.
- A day on which the partner sends no settlement file at all is not detected, since no timers are used (it shows up as a sequence gap when the next day's file arrives).
- `ra.settlement` without line numbers (the old form) cannot tell a resend from a different line, so it is replaced by the later value instead of summed.
- A file whose trailer never arrives (a truncated file) does not become `FILE_COUNT_MISMATCH`, since no timers are used. The sequence gap is found when the next file arrives.
- The only file time in `ra.file` is `arrived_at`, so the `event_time` of file findings is the arrival time. As a result, in a catch-up read, file alarms (`FILE_SEQUENCE_GAP`, `FILE_COUNT_MISMATCH`) collect into the hour they were read (49 into 1 alarm over 14 days). Splitting them by event time needs the file creation time in `ra.file` (a contract change).
- If usage arrives after the settlement lines, a revision finding is emitted each time.
- Alarms are re-emitted for each finding, so in hours with many findings there are also many writes to `ra.alarm` (emitting in batches would need timers).
- The state shape and input uids were changed, so checks cannot resume from checkpoints made before that (start without state and re-read from the beginning).

## Addendum: log attributes and checks on generated data

- Log attributes with fixed-kind keys (`msisdn` / `*_msisdn`, `imsi`, `imei`, `cell` / `cell_id`, `account`-type) are tokenised first by key name. `cell` gets `attrs.cell_cluster` added. If the same value is written in the body or other attributes, it is replaced with the same token, and the value is also included in the final per-line check (if clear data remains, the line is rejected). `file` and `record` pass as is. The contract is `docs/reference/contracts.md` chapter 5 `ra.log`.
- `e2e/src/test/.../GeneratedDataIT` runs `data/generated` (simulator output, all 14 days) through intake and checks on a MiniCluster, and checks that there are no rejected lines, that the clear values in `seeded_sensitive.json` do not appear in the output, and that counts per control match `ground_truth.json` and `eval.label`. Counts are written to `e2e/target/generated-data-report.txt`. Skipped if `data/generated` does not exist.

---

<a id="japanese"></a>

# pipeline

Flink 2.3(DataStream API、Java 17)のジョブ2つ。取り決めは `docs/reference/contracts.md` が正。

| ジョブ | 動かす場所 | 入力 | 出力 |
|---|---|---|---|
| `intake` | clear zone | `op.usage.csv` `op.usage.fw` `op.recharge` `op.log` `op.settlement`(平文) | `ra.usage` `ra.recharge` `ra.file` `ra.log` `ra.settlement` `ra.reject` `eval.label` |
| `checks` | マスク済みの側 | `ra.usage` `ra.recharge` `ra.file` `ra.log` `ra.settlement` `ra.reject` `ra.tariff` | `ra.finding` `ra.alarm` |

## 構成

```
pipeline/
  common/    トピック名、JSON、Kafka の読み書き、実行環境の設定(チェックポイントなど)。平文は扱わない
  masking/   マスク(取り決め 3章)。Masker、RefTables。Flink に依存しない
  intake/    行の解析(CSV、固定長、JSON、ログ)→ マスク → ra.*。common と masking に依存
  checks/    到着時の検査 → finding、アラーム。common だけに依存(masking にも鍵にも依存しない)
  e2e/       結合テストだけ(GeneratedDataIT)。simulator の生成データを intake と checks に通す
```

`checks` が `masking` を参照していないことは、Maven の依存と `RatingTest.checksDoesNotSeeTheMaskingModuleOrLabels` で確かめている。
`checks` は `eval.label` を読まず、`gt_incident_id` を持つ型もない。

純粋な処理(`Masker`、`UsageParsers`、`LogLineParser`、`IntakeProcessor`、`Rating`)は Flink なしで単体テストできる。

## ビルド、テスト、実行

```bash
cd pipeline
mvn -q test       # 全テスト
mvn -q package    # jar を作る
```

- クラスタに投入する jar: `intake/target/intake-0.1.0-job.jar`(エントリポイント `racopilot.pipeline.intake.IntakeJob`)、
  `checks/target/checks-0.1.0-job.jar`(エントリポイント `racopilot.pipeline.checks.ChecksJob`)。Flink 本体は含めない。Kafka コネクタと Jackson は含む。
- 動かすのはコンテナの構成だけ(`deploy/compose.yaml`)。

環境変数:

| 名前 | 既定 | 使うジョブ |
|---|---|---|
| `KAFKA_BOOTSTRAP` | `localhost:9092` | 両方 |
| `MASK_KEY_FILE` | (必須) | intake だけ |
| `REF_DIR` | `data/landing/ref` | intake だけ |
| `PIPELINE_PARALLELISM` | 1 | 両方 |
| `CHECKPOINT_DIR` | `data/runtime/flink/checkpoints` | 両方(ジョブ名のサブディレクトリを切る) |
| `CHECKPOINT_INTERVAL_MS` | 10000 | 両方 |
| `STATE_BACKEND` | `rocksdb` | 両方 |
| `KAFKA_TRANSACTION_TIMEOUT_MS` | 900000 | 両方 |
| `RESTORE_PATH` / `INTAKE_RESTORE_PATH` / `CHECKS_RESTORE_PATH` | なし(コンテナの checks は `latest`) | 再開に使うチェックポイント。`latest` なら、このジョブの置き場で書き終えた最新のチェックポイント(無ければ新規) |
| `CHECKS_RETENTION_HOURS` | 168 | checks。加入者・装置ごとの状態を残す長さ(加入者ごとの状態は「届いた時刻」で測る。下の「状態と規模」) |
| `CHECKS_START_FROM` | `earliest` | checks。状態なしで始めるときの読み始め。`earliest` か `committed`(下の「状態なしで始めるとき」) |
| `CHECKS_STATE_TTL_DAYS` | 30 | checks。記録の来なくなった加入者の状態を片付ける実時間の TTL。保持期間の2倍以上(短い値は起動時に断る) |
| `INTAKE_MAX_CLOCK_AHEAD_SECONDS` | 300 | intake。記録の時刻が、届いた時刻よりこれ以上先なら退ける(送り手の時計のずれの許容幅。入力の検証で、検知のしきい値ではない) |
| `CHECKS_SETTLEMENT_TTL_DAYS` `CHECKS_ALARM_TTL_DAYS` `CHECKS_REJECT_TTL_DAYS` | 45 / 30 / 7 | checks。実時間の TTL |
| `INTAKE_FILE_CONTEXT_TTL_HOURS` | 168 | intake。末尾行の来ないファイルの文脈を消すまで |

鍵と参照表は、ジョブの定義には入れず、処理役(TaskManager)が起動時にファイルから読む。コンテナでは処理役に同じパスで見せること。

## 届け方の保証

- チェックポイントは exactly-once。Kafka の読み取り位置は Flink の状態に入り、チェックポイントの完了時に Kafka にも記録する。
- 書き込みは Kafka のトランザクション(`DeliveryGuarantee.EXACTLY_ONCE`)。チェックポイントが完了したときに確定するので、下流から見える遅れはチェックポイント間隔ぶんある。読む側は `read_committed`(checks もそうしている)。
- 止めてもチェックポイントは残す(`RETAIN_ON_CANCELLATION`)。再開するチェックポイントは `RESTORE_PATH` か `flink run -s` で渡す。
- コンテナの checks は `CHECKS_RESTORE_PATH=latest` で、作り直すたびに最新のチェックポイントから続ける。前は作り直すたびに状態なしで先頭から読み直していて、そのたびに Kafka の全部が溜まりになった(2026-12-15、利用だけで約 2,300万件)。状態の形を変えたときは、前の状態を読めることを確かめてから載せる(読めなければ起動に失敗する。そのときは置き場を空けてから先頭で始める。置き場を空けるのは運用の承認を得てから)。古いジョブ ID の置き場は消さずに残る。
- それとは別に、事業者が同じ記録を送り直した場合は、`record_id` / `recharge_id` / ファイル名 / 行番号で再送として捨てる(アラームにしない)。

## intake の振る舞い

- 利用と精算は「トピック + Kafka のキー」で分け、先頭行(`#HDR` / `H`)の内容をキーごとの状態に持って、後続の行に `ne_token` `source_file` `file_seq` を付ける。末尾行で `ra.file` の TRAILER(宣言した件数と届いた件数)を出して状態を消す。
- 届いた件数は、解釈できなかったデータ行も数える(退けた行は `PARSE_REJECT` で別に分かる)。
- 先頭行が無いままデータ行が届いた場合、記録は捨てずに `ne_token` と `file_seq` を null で出す。
- 解釈できない行は `ra.reject` に理由のコードだけを出す。行の中身は出さない。例外(`RejectException`)は理由のコードしか持たず、スタックトレースも作らない。
- マスクしないで通す項目(`record_id` `recharge_id` `tariff_id` `rating_group` `partner_id` ファイル名など)は形を検証し、合わなければ行ごと退ける。ID とファイル名は「ID の形で、かつ識別子の形でない」ときだけ通す: 7桁以上の数字だけの値(電話番号、IMSI、IMEI)、IP、参照表にあるホスト名やホスト名に見える値、セル ID の形は、ID の欄にあっても通さない(列がずれて別の加入者の番号が `record_id` の位置に来た行は `BAD_RECORD_ID`)。
- **出口の検査**: `ra.*` と `eval.label` に出すすべての記録は、出す直前に欄を1つずつ確かめ、1つでも外れれば記録ごと `LEAK_GUARD` で退ける。確かめ方は欄の種類で決める(`IntakeProcessor` の `KINDS`): こちらが作った値(定数、参照表の値、時刻)と、読むときに ID の形を確かめた値はそのまま、トークンの欄はマスクが作る形であること、コードの欄(相手先、タリフなど)は数字・点・@ を含むなら識別子(数字だけの値、IP、ホスト名、セル ID、メール)に見えないこと、自由文の欄(ログの本文と属性。名前も)は自由文の規則を通しても変わらないこと。`KINDS` に無い欄は自由文として確かめるので、欄が増えても確かめは緩まない。数値は10桁以上の整数が無いこと。あわせて、その行の平文の識別子が残っていないかも確かめる。(以前は全部の欄を自由文の規則にかけ直しており、取り込みの時間の 95% を使っていた。2026-12-15 に欄の種類ごとに変えた。)
- 記録の時刻が届いた時刻より先(許容幅 300 秒)なら `EVENT_TIME_IN_FUTURE` で退ける。先頭行の作成時刻が先のファイルは `BAD_HEADER`。
- ログ: `key=value` を分解し、秘密のキー(名前のどこかに `api_key` `password` `passwd` `pwd` `secret` `token` `credential` `authorization` を含むもの。`client_secret` `access_token` `db_password` など)は `[REMOVED]`、`host` / `ip` はトークン、名前に `msisdn` `imsi` `imei` `cell` `account` を含むキーはその種類のトークン、`file` と `record` は ID の形で識別子の形でなければそのまま(そうでなければトークンか `[REMOVED]`)、ほかの値と本文は自由文の規則で消し込む。キーの名前も同じ規則を通す。
- 自由文の規則(Java 側): `Authorization: <scheme> <値>` と `Bearer` / `Basic` + 長い値、名前に秘密の語を含む `name=値` / `name: 値`、メール、ホスト名(`*.opnet.example` と参照表のもの)、IPv4、セル ID の形(参照表の ID から形を作る。参照表に無いローミング先のセルも形で拾う)、カード番号、前後が英字や `_` でも 10桁以上の数字の並び(`msisdn_9820012345`)。**`services/src/racopilot/masking.py` の自由文の規則はこれより弱い(このタスクでは services/ を変えていない)。同じ入力で Java と Python の結果が違う箇所があるので、Python 側を合わせる必要がある。**`key=value` でも `msg` でもない断片(`Authorization: Bearer …` など)は本文の前に付けて同じ規則を通す。
- `gt_incident_id` は `eval.label` にだけ出す(値があるときだけ)。

## checks の振る舞い

判定は記録が届いたときに行う。例外は残高のつながり(`BALANCE_CONTINUITY`)だけで、入力の進み具合を待つ(下の「残高のつながり」)。一定間隔の処理、しきい値は使っていない。

| control | キー | 判定 |
|---|---|---|
| `UNRATED_USAGE` `RATING_MISMATCH` `INVALID_ZERO_RATING` `DUPLICATE_CHARGE` | `sub_token` | 料金表(ブロードキャスト状態)から `ceil(quantity/unit_size)*price_per_unit` を計算し、BigDecimal で比べる。版は `start_time` の時点で有効なもの。`delta = 実際 − 本来`(正は取りすぎ) |
| `RECHARGE_ARITHMETIC` `BALANCE_CONTINUITY` | `sub_token` | `delta = 本来の残高 − 実際の残高`(残高が少なければ取りすぎで正) |
| `FILE_SEQUENCE_GAP` `FILE_COUNT_MISMATCH` | 流れ + 装置(または相手) | 連番の飛び、宣言した件数と届いた件数。連番が最大値(ファイル名の連番の桁数から決める。6桁なら 999999)を越えて 1 に戻るのは続きとして扱い、またいだ抜けも見つける。既に届いた範囲の番号が別のファイルで使われたら、連番の振り直しとして新しい並びを追い直す(metric `sequenceResets`) |
| `MEDIATION_IN_OUT_DIFF` | `ne_token` | `FILE_CLOSE` の `records_in ≠ records_out` |
| `SETTLEMENT_MISMATCH` | 相手・日(その中でサービス・rating_group ごと) | こちらの件数と金額(再送を除いた利用の合計)と精算の行。同じ (サービス, rating_group) の行が複数あれば合計する(同じファイルの同じ `line_no` は再送として足さない)。精算ファイルの末尾行(`ra.file` の TRAILER)が届いたら、行の無かった (サービス, rating_group) を「相手 0件 0円」として比べる(`detail.reason = NO_SETTLEMENT_LINE`)。`delta = こちら − 相手` |
| `PARSE_REJECT` | ファイル | `ra.reject` の1行。checks が読めなかった `ra.*` の記録も、位置だけを載せてこれにする |

**訂正と解消**: 同じ対象の finding は同じ `finding_id`(control と対象の ID のハッシュ)で出し直す。`detail.status` が `open` / `revised` / `resolved`。アラームは、訂正なら金額を差し替え、解消なら件数と金額を引く。件数が 0 になれば `status: cleared`。

**料金表と利用の順序**: 利用は届いたときの料金表で判定し、記録と判定の結果を保持期間のあいだ状態に持つ。料金表の版が届いたら、その版の有効期間に入る利用を全部判定し直し、結果が変わったものだけ同じ `finding_id` で訂正・解消・出し直しをする(解消には `detail.reason = TARIFF_ARRIVED`)。料金表と利用のどちらが先に届いても、新しい版が古い版より先に届いても、最後の結果は同じ。料金表に `tariff_id` が無い利用は、取り決めどおりすぐ `UNRATED_USAGE` として出す(黙って待たない)。

**0円の課金の分け方**(取り決め 5章): `rating_group` が文書の zero-rated の一覧にあれば、料金の行が無くても 0円で正しい。一覧に無いのに 0円なら `INVALID_ZERO_RATING`(料金の行があれば `delta = −本来の金額`、行が無ければ `delta` は null で `detail.reason = ZERO_CHARGE_NO_RATE_FOR_GROUP`)。金額が空、またはタリフが料金表に無い、または行が無いのに 0円でない金額が付いている、は `UNRATED_USAGE`。料金の行の有無で control は変わらない。

**同じ時刻のチャージ**: 同じミリ秒のチャージが複数あるときは、届いた順ではなく `balance_before` の小さい順(同じなら `balance_after`、`recharge_id`)に並べて残高のつながりを確かめる。

**読めない `ra.*` の記録**: `PARSE_REJECT` の出来事の時刻は、その記録が届いた時刻(Kafka の時刻)。処理した時刻は使わないので、読み直しても同じ `alarm_id` になる。

**残高のつながり**: チャージ R の直前のチャージを P として `P.balance_after − Σ(P.ts, R.ts] の rated_amount = R.balance_before` を確かめる。その加入者で最初に見たチャージには、比べる相手が無いので判定しない。

- **判定の時機**: R の判定は、R より前に届いた記録(Kafka の時刻が R 以下のもの)を、`ra.usage` と `ra.recharge` の全パーティションで読み終えてから行う(入力の進み具合 = ウォーターマークが R の届いた時刻に達したとき。イベント時刻のタイマー)。ふだんの遅れは、読む位置が揃うまでの数秒。止まっていたあとのまとめ読みで、チャージのトピックだけが先に読まれても、「間の利用がまだ読まれていない」だけのチャージを鳴らさない。前はチャージが届いたその場で判定していて、利用を 2〜3日分遅れて読んでいた VM で、本来 0件のところに約 470万件が開いたままになった(2026-12-15)。
- **R より後に届いた利用**(本当に遅れた利用): 届いたときにその区間を判定し直し、訂正か解消を出す。チャージや利用が時刻の順に届かなくても同じ。
- **区間の合計の持ち方**: 各チャージが、直前のチャージからの区間の課金の合計を持つ。利用が届いたら、その利用が入る区間(利用の時刻以上で最も早いチャージ)の合計に足すだけで、台帳を読み直さない。前後のチャージは、加入者ごとのチャージのキーの一覧(小さい順)から探す。台帳の課金を1件ずつ読むのは、新しい時刻のチャージが区間を2つに分けるときと、台帳を畳むときだけ。前は利用1件ごとに、その加入者のチャージ全部(2回)と保持期間の課金全部を読み直していて、加入者あたりの記録が増えるほど遅くなった(手元の計測で、検査の時間の 9割が状態の読み出し)。

**アラーム**: `alarm_id` = control + 軸 + 1時間の区切り(出来事の時刻)のハッシュ。軸は control ごとに、原因の場所を表す項目だけ(利用系: service、rating_group、tariff_id、ne_token、circle、cell_cluster、partner_id。チャージ系: circle、channel。ファイル系: ne_token / partner_id、stream)。finding が1件届くたびに出し直す。`subscribers` は HyperLogLog(レジスタ 1024 個)の概数。

## 状態と規模

| 状態 | キー | 増え方 | 消し方 |
|---|---|---|---|
| 利用記録と、その料金の判定(再送の確認、重複課金の元、料金表が届いたときの判定し直しに使う) | 加入者 | 加入者 × 保持期間の記録数。1件は記録そのもの(数百バイト) | 届いた時刻で(入力の進み具合 − 保持期間 より前に届いたものを、記録が届いたときに消す)。記録の来なくなった加入者は実時間の TTL |
| 重複課金の指紋(→ 元の record_id)、見たチャージの ID | 加入者 | 同上 | 同上 |
| 残高の台帳(チャージと、その後の課金) | 加入者 | チャージ数 + 保持期間の課金 | 保持期間より前に届いた課金は、直前のチャージに合計として畳む。チャージは基準の1件を残す。最近届いた記録より後の時刻のものは畳まない |
| 料金表 | ブロードキャスト | タリフ × 版(小さい) | 消さない |
| 連番、開いている抜け、見たファイル | 流れ + 装置 | 装置数 × 保持期間のファイル数 | そのキーに届いた時刻(`arrived_at`)で |
| 精算の合計(サービス・rating_group ごと)、足し込んだ行、ファイルを読み終えたマーカー | 相手・日 | 小さい | 実時間の TTL(日が過ぎると次の記録が来ないため) |
| アラーム | alarm_id | 場所 × 時間帯 | 実時間の TTL(同上) |
| 退けた行の確認 | ファイル | 退けた行の数 | 実時間の TTL(同上) |

- 5,000万加入者で大きくなるのは加入者ごとの状態。利用記録そのもの(1件 数百バイト)が「加入者 × 保持期間の記録数」だけ並ぶ。保持期間 7日、1日 20件なら加入者あたり約 140件、合計は約 70億件で、数 TB の規模になる(概算。実測はしていない)。料金表が後から届いても結果が変わらないようにするため、判定済みの利用も保持期間のあいだ持っている(前は料金表を待つ利用だけだった)。メモリには載らないので、コンテナでは RocksDB(増分チェックポイント)を使い、並列度を上げて分ける。キーは `sub_token` なので偏りは小さい。保持期間は `CHECKS_RETENTION_HOURS` で縮められる。
- **保持期間の測り方**: 加入者ごとの状態は、記録が書いている時刻(`start_time` など)ではなく「届いた時刻」(Kafka が `ra.*` の記録に付けた時刻)で測る。基準は Flink のウォーターマークで、読んでいる全パーティションのうち、届いた時刻で最も遅れているものを表す。掃除は、演算子が記録を受けたときにその値を読んで行う(掃除のためのタイマーは使わない)。止まっていたあとに何日分もまとめて読むと、トピックやパーティションごとに読む速さが違い、チャージだけが何日も先に進むことがある。記録の時刻で測っていたときは、そこで相手(利用)がまだ読まれていないのに状態を消し、`BALANCE_CONTINUITY` が開いたまま残った(実物の Kafka での 14日分のまとめ読みで 206件)。届いた時刻はパーティションの中で前に戻らないので、まとめ読みの長さや読む順に関係なく、順に届いたときと同じ結果になる。
- **静かなパーティション**: 進み具合は `ra.usage` と `ra.recharge` のパーティションだけで決める(ファイル、ログ、精算、退けた行、料金表の入力は進み具合を縛らない)。「しばらく記録の無いパーティションを計算から外す」仕組み(Flink の `withIdleness`)は使わない。実時間で外すと、まとめ読みの途中で1つのパーティションの読み取りが止まったとき(ブローカーの切り替え、取得の遅れ)に進み具合が跳び、止まっていたパーティションの記録が届く前に状態を消してしまう。そのかわり、記録が1件も来ないパーティションがあると進み具合は止まり、掃除と残高のつながりの判定が止まる(ほかの検知は止まらない。残高の判定は、進み具合が動き出せばまとめて行う。状態は増え、`CHECKS_STATE_TTL_DAYS` で消える)。`ra.usage` と `ra.recharge` はキーが加入者なので、動いている系で空のパーティションが続くことは考えにくい。実物のブローカーで1パーティションだけを止める試験はしていない。
- **届く順で変わらないようにしてあるもの**: 重複課金は、同じ装置のファイルなら連番(同じファイルなら行番号)の小さいほうを元、大きいほうを重複とする(届いた順では決めない)。連番の抜けは「届いていない番号の続き」ごとに finding 1件で、対象はその続きのすぐ後ろのファイル。
- ファイル・装置・相手をキーにする演算子は量が小さく、並列度 1〜2 で足りる。アラームの足し込みは finding の量に比例する。
- intake の状態は読みかけのファイルの文脈だけ(ファイル数に比例。末尾行で消える)。

## 状態なしで始めるとき

チェックポイントやセーブポイントから再開するときは、読み取り位置も状態もそこから戻る(下の設定は使われない)。状態なしで始めるときの振る舞い:

| ジョブ | 既定 | 何が起きるか |
|---|---|---|
| checks | `ra.*` を全部先頭から読む(`CHECKS_START_FROM=earliest`) | 状態を作り直し、同じ `finding_id` / `alarm_id` で同じ結果を出し直す(下流は後の値が勝つ)。誤った finding は出ないが、トピックに残っている分を全部読む時間がかかり、`ra.finding` / `ra.alarm` に同じ内容がもう一度書かれる。読み直しの途中は、アラームの件数が増えていく途中の値で見える |
| checks | `CHECKS_START_FROM=committed` を明示したとき | 前回のグループの位置から読む。料金表だけは必ず先頭から読むので料金の判定は正しいが、それより前の記録で作った状態は無い: 再送の確認(止める前に届いた記録の再送を新しい記録として検査する)、重複課金の元、残高の台帳(最初のチャージは比べる相手が無く判定しない)、連番(抜けを1回見逃すか、振り直しと見る)、精算の合計(こちらの合計が小さく出て **誤った `SETTLEMENT_MISMATCH` になる**)、アラームの足し込み(**0 から数え直した件数で下流の値を上書きする**)。誤った結果を出しうるので、既定にしていない |
| intake | 前回のグループの位置から読む(位置が無ければ先頭) | 読みかけのファイルの文脈(先頭行の内容、届いた件数)が無い。止めたときに読みかけだったファイルの残りの行は `ne_token` `file_seq` が null で出て、末尾行では届いた件数が合わず **誤った `FILE_COUNT_MISMATCH` が1ファイルにつき1件出うる**。先頭から読み直せば誤りは無いが、`ra.*` に全部がもう一度出る(checks は再送として捨てる)。intake は状態なしで始めないこと(チェックポイントを残して再開する)。ここは直していない |

`ra.tariff` は `tariff_id` をキーにした圧縮トピックなので、圧縮後は古い版が消える。状態なしで先頭から読み直すと、古い版の有効期間の利用は「その時刻に有効な版が無い」として `UNRATED_USAGE` になる(誤り)。直すには取り決めの変更が要る: キーを `tariff_id` + `doc_version` にする(または圧縮しない)。

## トランザクションの期限

- intake と checks の書き込みは、チェックポイントが完了したときに確定するトランザクション。ジョブが止まっている間、確定前のトランザクションは開いたままで、`transaction.timeout.ms`(`KAFKA_TRANSACTION_TIMEOUT_MS`、既定 900,000 ms = 15分)を過ぎるとブローカーが取り消す。
- 既定値は、ブローカーの `transaction.max.timeout.ms` の既定(15分)と同じで、ブローカーを変えずに設定できる上限。これより長くするには、ブローカーの `transaction.max.timeout.ms` を先に上げる(上げずに長い値を渡すと、起動時に Kafka が断る)。チェックポイント間隔以下の値は起動時に断る。
- **限界**: チェックポイントは完了したが、その確定(コミット)がブローカーに届く前にジョブが落ち、期限より長く止まっていた場合、再開時の確定は失敗し、そのチェックポイント間隔ぶんの出力が失われる(読み取り位置は進んでいるので、読み直されない)。Flink はこれを警告のログにするだけでジョブは続く。
- **復旧の訓練で確かめること**(していない): チェックポイントの完了直後にジョブを落とし、期限より長く止めてから再開する。(1) ログに確定の失敗(`ProducerFencedException` / `InvalidPidMappingException` / transaction の timeout)が出るか、(2) `op.*` の行数と `ra.*` の記録数 + `ra.reject` の数が合うか、(3) 合わないときに、1つ前のチェックポイントから再開し直して埋まるか。止まる時間が期限を越えそうな運用(夜間の停止など)なら、ブローカーの上限と合わせて期限を延ばす。

## 定数の一覧

検知のしきい値(人が調整する値)は無い。残っている定数は、状態の長さ、入力の検証、仕組みの都合のもの。

| 定数 | 値 | どこ | 効き方 |
|---|---|---|---|
| 保持期間 | 168 時間(`CHECKS_RETENTION_HOURS`) | checks | これより遅れて届いた相手とは突き合わせない(再送、重複課金、残高、料金表の判定し直し、連番)。短くすると状態は減り、遅れに弱くなる |
| 掃除の間隔 | 保持期間の 1/8 | checks 加入者 | 進み具合がこれだけ進むごとに、その加入者の古い項目を消す。結果には効かない(消すのが最大でその分遅れる) |
| 加入者の状態の TTL | 30 日(`CHECKS_STATE_TTL_DAYS`、保持期間の2倍以上) | checks 加入者 | 記録の来なくなった加入者の状態を消す。次に記録が来たとき、最初のチャージは比べる相手が無い(新しい加入者と同じ)。進み具合が 30日より長く止まったときは、動いている加入者の台帳も捨てられ、残高の検査が1回抜ける |
| 精算 / アラーム / 退けた行の TTL | 45 / 30 / 7 日 | checks | 実時間。アラームの状態が消えたあとに届いた訂正・解消は、足し込み先が無いので出さずに数える(metric `alarmUpdateAfterExpiryDropped`)。消えたあとに新しい finding が届くと、同じ `alarm_id` が件数 1 から出直す(30日より遅れた記録だけ。下流の値を小さい件数で上書きする。直していない) |
| アラームの区切り | 1 時間(出来事の時刻) | checks | `alarm_id` の一部。取り決めの値 |
| 加入者数の概数 | HyperLogLog レジスタ 1024 個 | checks アラーム | `subscribers` の誤差は約 3% |
| 同じ時刻のチャージ | 1ミリ秒に 1000 件まで | checks 加入者 | 並びのキーの作り。越えることは想定していない |
| 連番の一巡の判定 | 最大値の半分 | checks ファイル | 番号が戻ったとき、前向きの距離が半周より短ければ一巡、そうでなければ遅れたファイルか振り直し。前に進んだ番号でも半周以上の飛びは、一巡の前のファイルが遅れて届いたものとして無視する(metric `filesFromBeforeWrap`) |
| 時計のずれの許容幅 | 300 秒(`INTAKE_MAX_CLOCK_AHEAD_SECONDS`) | intake | 記録の時刻が届いた時刻(Kafka の時刻)よりこれ以上先なら `EVENT_TIME_IN_FUTURE` で退ける。利用はファイルの作成時刻より後でも退ける。根拠は NTP で合わせた装置の時計のずれ(秒の単位)に余裕を見た値で、検知のしきい値ではない。先の日付の記録を通すと、その加入者の残高の台帳が畳めなくなる |
| ファイルの文脈の TTL | 168 時間 | intake | 末尾行の来ないファイルの文脈を消す |
| ID の長さ | 80 文字まで | intake | `record_id` などの形の検証 |
| 数字の並び | 7桁以上(ID の欄)、10桁以上(自由文) | masking | これ以上の数字だけの値は識別子と見て、通さない / トークンにする |

## まだ確かめていないこと

- RocksDB での再開(テストは本番と同じ RocksDB にした。RocksDB の動く Linux で回す)、処理の途中(トランザクション未確定)で落としたときの復旧、並列度 2 以上での Kafka 実行、大量データでの性能。

## 分かっている限界

- 保持期間より前に届いた `record_id` がもう一度届くと、新しい記録として検査される(再送として捨てられない)。
- 保持期間より遅れて届いたチャージは、前後の課金を分けられないので、そのチャージと次のチャージの残高のつながりは判定しない(metric `balanceUnverifiable`)。
- チャージが届いてから保持期間のあいだに届かなかった課金は、あとで届いても `BALANCE_CONTINUITY` の判定をやり直さない(finding は開いたまま。metric `balanceLateUsage`)。
- 装置が違う記録どうしの重複課金は、どちらが元かをファイルの連番で決められないので、先に届いたほうを元とする。
- 入力に Kafka の時刻が無いとき(テストで並びを直接渡すとき)は進み具合が無いので、加入者ごとの状態は消えない。
- 料金表の版が届くと、全加入者の保持している利用を回って、そのタリフでその版の有効開始以降のものを判定し直す。料金表の版が届くのはまれという前提で、届いた瞬間の処理は重い(5,000万加入者での時間は測っていない)。保持期間より前に届いた利用は判定し直せない。
- 起動直後など、料金表より先に大量の利用を読むと、いったん `UNRATED_USAGE` が大量に出て、料金表が届いたときに解消される(生成データで料金表を最後に渡すと 48,772件)。最後の結果は同じだが、その間は下流に見える。
- `ra.tariff` は `tariff_id` をキーにした圧縮トピックなので、圧縮後は古い版が消える(「状態なしで始めるとき」)。
- 連番が、これまでに見た最も小さい番号より下に振り直されると、振り直しではなく「前の番号が遅れて届いた」と区別できず、間が抜けとして出る。
- 精算ファイルを読み終えたマーカーは、`ra.file` の TRAILER とファイル名 `STL_<partner>_<YYYYMMDD>.csv` の日付から作っている。`ra.file` に利用日の欄は無いので、名前がこの形でないファイルでは、行を落とした精算は見えない。1つのファイルに複数の日が入る場合も同じ。取り決めに `ra.file.usage_date`(精算のとき)を足すのがよい。
- 相手が精算ファイルそのものを送ってこない日は、タイマーを使わないので分からない(次の日のファイルが届いたときに連番の抜けとして分かる)。
- 行番号の無い `ra.settlement`(古い形)は再送と別の行を区別できないので、合計せずに後の値で置き換える。
- 末尾行が来ないファイル(途中で切れたファイル)は、タイマーを使わないので `FILE_COUNT_MISMATCH` にならない。連番の抜けは、次のファイルが届いたときに分かる。
- ファイルの時刻は `ra.file` に `arrived_at` しか無いので、ファイル系の finding の `event_time` は到着時刻。 そのため、まとめ読みではファイル系のアラーム(`FILE_SEQUENCE_GAP`、`FILE_COUNT_MISMATCH`)が、読んだ時刻の1時間にまとまる(14日分で 49件が 1アラーム)。出来事の時刻で分けるには `ra.file` にファイルの作成時刻が要る(取り決めの変更)。
- 精算の行より後に利用が届くと、届くたびに訂正の finding が出る。
- アラームは finding 1件ごとに出し直すので、finding が多い時間帯は `ra.alarm` の書き込みも多い(まとめて出すにはタイマーが要る)。
- 状態の形と入力の uid を変えたので、それより前のチェックポイントからは checks を再開できない(状態なしで始めて、先頭から読み直す)。

## 追記: ログの属性と、生成データでの確認

- ログの属性は、種類の決まったキー(`msisdn` / `*_msisdn`、`imsi`、`imei`、`cell` / `cell_id`、`account` 系)を最初にキーの名前でトークンにする。`cell` には `attrs.cell_cluster` を足す。同じ値が本文やほかの属性に書かれていれば同じトークンに置き換え、行ごとの最後の確認(平文が残っていれば行を退ける)にもその値を含める。`file` と `record` はそのまま。取り決めは `docs/reference/contracts.md` 5章 `ra.log`。
- `e2e/src/test/.../GeneratedDataIT` は、`data/generated`(simulator の出力、全14日)を intake と checks に MiniCluster で通し、退けた行が無いこと、`seeded_sensitive.json` の平文が出力に無いこと、control ごとの件数が `ground_truth.json` と `eval.label` に合うことを確かめる。件数は `e2e/target/generated-data-report.txt` に出る。`data/generated` が無ければ飛ばす。
