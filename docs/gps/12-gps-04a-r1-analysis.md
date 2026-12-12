# GPS-04A-R1 – Design analysis and engine experiments

> **HISTORICAL (12.12.2026):** analysis and evidence only. Normative text and decisions are in `11-gps-04a-lifecycle-design.md`.

Base: `wip/gps-engine` @ 34300ec (GPS-03 FINAL). Analysis only. No production code, test or other document was changed.
All experiment files live under `$TMPDIR/gps04a-r1/` (outside the worktree); the relevant code and every number are copied into this document.

Binding owner decisions (R1): architecture B (pure reducer + impure controller); no XState, no new dependency; the engine is the single authority for distance, measurement time and quality; GPS-AD-05 stays unchanged; no raw coordinates persisted or sent.

## 0. Method, legend, harness

- **VERIFIED (V)**: shown by an experiment in this phase, or by spec text already cited in `docs/gps/02` §2.1.
- **ASSUMED (A)**: general platform knowledge, not verified here. Every ASSUMED item is a GPS-08 field verification item (list in chapter 9).
- Harness: TypeScript bundled with the repo's esbuild binary (`--bundle --format=esm --platform=neutral`), run with `gjs -m`. Non-authoritative (no Node, no vitest, no `tsc`, no ESLint). The vitest shim `$TMPDIR/gjs/shim.js` exists and was reused.
- Baseline, unchanged engine, gjs harness: `measurementEngine` 97/97, `measurementCoverage` 356/356, `measurementConfig` 10/10, `geodesy` 69/69 = **532/532** (V).
- Prototype for T2–T4 (a temp copy of the engine, appendix B): **532/532** with the new reason switched off and **532/532** with it switched on (V). Differential fuzz against the unchanged engine using only GPS-03 calls: 4 000 random sequences, **963 102 compared snapshots, 0 mismatches** (V).
- The prototype was not type-checked (`tsc` unavailable). Official vitest, `tsc --noEmit`, ESLint and build runs must be done by the user before any acceptance.

Simulation model used in all T1 experiments (controller side; the engine is the real, unchanged module):

```ts
// Browser fix with request-bracket evidence.
//   L       = monotonic time when the controller issued the request (lower bound of acquisition)
//   receipt = monotonic time stamped in the callback
//   timestampMs = wallAtCallback - (receipt - L)   (wall image of L; position.timestamp is NOT passed)
function bfix(receipt, L, northM, wallOff = 0, acc = 5) {
  return { latitudeDeg: 60 + northM / 111412.0, longitudeDeg: 25, accuracyM: acc,
           timestampMs: WALL0 + receipt + wallOff - (receipt - L), monotonicMs: receipt };
}
function feed(st, receipt, L, northM, wallOff = 0) { return addFix(st, bfix(receipt, L, northM, wallOff), L); }
function pair(mono, wallOff = 0) { return { timestampMs: WALL0 + mono + wallOff, monotonicMs: mono }; }
// 1 Hz: tick(t), then a fix received at t that answers a request issued 800 ms earlier.
function drive(st, t0, t1, north0, mps = 10, bracket = 800, wallOff = 0) { /* tick + feed, p += mps */ }
// Baseline trip: 10 min at 10 m/s, then 10 s standing still. Last fix at 610 000 ms.
// Result: d=5990 acc=610 gapMs=0 dur=609000 good []
```

---

## T1. D-R3-4b: can a browser measurement continue as a new segment after a gap over 20 s?

### T1.1 Exact engine constraints (V: code reading + experiments A1–A7)

For a fix `(timestampMs, monotonicMs = receipt)` with `acquiredMonotonicMs = a`:

| # | Rule in `addFix` / `resumeAfterInterruption` | Result when violated |
| --- | --- | --- |
| E-1 | Gate closed (`awaitingResumeClock`) | `clock_skew` (a clock fault only after a refused pair) |
| E-2 | `receipt >= interruptionEndMs` | `out_of_order` |
| E-3 | `timestampMs >= interruptionEndTimestampMs` (the wall time of the accepted resume pair) | `out_of_order` |
| E-4 | `receipt >= observedMonotonicMs` | `out_of_order` |
| E-5 | Evidence is required when `a` is given, or `receipt - last.mono > 20 000`, or a resume was ever accepted in this engine state (`interruptionEndTimestampMs !== null`, stays set) | – |
| E-6 | `a` finite, `0 <= a <= receipt`, `receipt - a <= signalLostAfterMs` (20 000 inclusive) | `clock_skew` |
| E-7 | Late callback (`receipt - last.mono > 20 000`): `a >= last.mono + 20 000` | `clock_skew` |
| E-8 | `a >= interruptionEndMs` | `out_of_order` |
| E-9 | `a > lastAcquisitionMs` whenever `timestampMs > last.timestampMs` | `out_of_order` |
| E-10 | `timestampMs != last.timestampMs`, `timestampMs > last.timestampMs`, skew of wall vs monotonic delta `<= maxClockSkewMs` (120 s) | `duplicate` / clock fault |
| E-11 | Resume pair: `pair.mono >= interruptionEndMs`, `> last.mono`, `>= observedMonotonicMs`; `pair.wall > last.timestampMs`; `abs(pair.wall - last.timestampMs - (pair.mono - lastAcquisitionMs)) <= 2 + elapsed/10000` | pair ignored, or **refused** (then every fix is a clock fault) |

Consequences that shape the design:

1. Every evidence rule (E-6 to E-8) is monotone in `a`: if a lower bound `L <= true acquisition` passes, the true acquisition time would pass too. Passing a lower bound never makes the engine accept a fix that true evidence would reject (V by inspection of the four comparisons). E-9 holds by construction only when each bound is later than the previous receipt.
2. E-11 compares the pair with the last fix through **`lastAcquisitionMs`**. So `(timestampMs, a)` of every fix must describe the same instant on the controller's clocks within 2 ms + elapsed/10000. With a lower bound as `a` and the raw `position.timestamp` as `timestampMs` the next resume is **refused** (experiment A5: `gate=REFUSED`). The fix time must therefore be derived: `timestampMs = wallAtCallback - (receipt - L)`. This is the clock-domain rule of doc 11 §14.2 (B2) applied to the browser.
3. E-5: after the first accepted resume every later fix needs evidence, for the rest of the measurement.
4. An engine rejection for missing or old evidence is counted as `clock_skew`, and `rejectedCounts.clock_skew > 0` alone adds the reason `clock_skew` and the class `degraded` (experiment A7). The controller must drop such fixes before the engine, not feed them.

### T1.2 The design as specified: one bound per watch generation (V)

Design under test: RESUME starts watch g+1 with `maximumAge: 0`; `acquiredMonotonicMs` = the request time of that watch (`L`), receipt time as upper bound.

| Experiment | Result |
| --- | --- |
| A1 pause 5 min, tick, `resumeAfterInterruption(pair)`, request at pair + 5 ms, first fix 1.5 s later with `L` = request | **accepted**, new segment, no distance across the pause; after 60 s more + 10 s still: `d=6600 gapMs=0 dur=982500 good []` |
| A3 first fix 5 000 / 15 000 / 19 999 / 20 000 ms after the request | accepted |
| A3 first fix 20 001 / 30 000 ms after the request | **rejected** `clock_skew`; class `degraded ["clock_skew"]` |
| A3b second fix of the same generation with the same `L`, later wall time | **rejected** `out_of_order` (E-9) |
| A3b second fix, same `L`, derived timestamp (identical to the first) | **rejected** `duplicate` (E-10) |

**Finding T1-F1.** A generation-level bound supports **exactly one accepted fix**, and only if that fix arrives within 20 000 ms of the request. It is not a workable evidence scheme by itself: the second callback of the watch can never be accepted with the same bound, and after the first resume E-5 demands evidence for every fix. A slow first fix after RESUME (over 20 s) is unrecoverable inside that generation.

### T1.3 Variant without the cliff: one request per fix ("request bracket") (V for the engine, A for the platform)

Each fix fed to the engine answers **its own request**. The controller stamps `L_k` when it issues request k and `receipt_k` in the callback; request k+1 is issued after `receipt_k`. Then `L_k >= receipt_(k-1)`, the bound never ages beyond the request timeout, and E-9 holds by construction.

- A3b: second fix with `L` = own request issued after the previous receipt: accepted.
- A1: 60 s of 1 Hz fixes with 800 ms brackets after RESUME: all accepted (`acc 610 -> 682`).
- A4: no fix for 25 s after RESUME; requests time out and are re-issued every 10 s; the fix answers the request issued at +20 s: **accepted**. There is no cliff: a slow first fix needs only that the answering request is at most 20 s old (recommended request timeout `maxBracketMs` = 10 s). The 25 s wait is not accounted by the current engine (`gapMs=0`): that is D-R3-1 (T2).
- A2 tunnel 60 s with ticks: loss detected at +21 000 ms; `resumeAfterInterruption(pair)` at that tick; fix answering a request issued after it: accepted as an unobserved step: `gapN=1 gapMs=61000 chord=600 d` unchanged across the tunnel, class `degraded ["gaps","gap_ratio"]`. A fix answering a request issued **before** the loss tick is rejected `out_of_order` (E-8), so the controller cancels the pending request at every gate closure and issues a new one.
- A2b no updates for 60 s while standing still, then updates again: `gapN=0 gapMs=61000 degraded ["gap_ratio"]`; a second such silence later: `gapMs=122000`, still no `coverage_lost` because covered steps lie between them.
- A4b pause 10 s, then no fix for 25 s: `resumeAfterInterruption` at RESUME is a no-op (the gate was never closed); the tick 20 s after the last fix closes the gate; the controller must resume again and re-issue the request; a fix answering a request issued before that is rejected `out_of_order`.

How the per-fix request is realised in a browser is **ASSUMED** and a GPS-08 item:

| Variant | Mechanism | Bound provable by construction? |
| --- | --- | --- |
| V1 chained one-shot | `getCurrentPosition({ maximumAge: 0, timeout: 10 000, enableHighAccuracy: true })`, next request after each callback or timeout | Yes, under premise P-1 below |
| V2 watch + callback chain | `watchPosition`; `L_k = receipt_(k-1)` | **No.** A browser may acquire update k before callback k-1 has run (queued tasks, a busy main thread). Passing `receipt_(k-1)` would then attest a time later than the acquisition. Not recommended |
| V3 watch as keep-warm, one-shot for the fix | A watch keeps the positioning hardware active and triggers a one-shot request; only one-shot answers are fed | Same as V1; update rate and battery cost unknown (A) |

Premise **P-1 (A, GPS-08)**: with `maximumAge: 0` the browser returns a position that it obtained after the request. `docs/gps/02` §2.1 cites only the default value `maximumAge=0` (W3C §7) and "timestamp = acquisition time" (W3C §8.2); neither proves that a given browser never hands a cached or OS "last known" position to a new request.

### T1.4 Controller rules required by this design (V for each engine effect)

| Rule | Content | Evidence |
| --- | --- | --- |
| CR-1 | One clock domain: every fix time is `wallAtCallback - (receipt - L)`; `position.timestamp` is never passed to the engine | A5: raw timestamp + bound gives `REFUSED` at the next resume |
| CR-2 | Evidence on every fix from the first one; a profile that cannot produce it passes none and never recovers | E-5, doc 11 F13 |
| CR-3 | The pair is sampled in one synchronous statement; the request is issued at least 3 ms later than the pair (`clockJitterMarginMs`). `L` is never raised to satisfy this: the request is delayed | A5: `L` = pair time and a callback wall jitter of -1 ms gives `out_of_order` (E-3) |
| CR-4 | At RESUME: `tick(now)`, `resumeAfterInterruption(pair)`; at every later gate closure (tick-detected loss) again, then cancel the pending request and issue a new one | A2, A4b |
| CR-5 | Drop before the engine (never feed): other generation; `receipt - L > maxBracketMs`; late callback with `L < last.mono + 20 000`; `L` below the current floor | A7: one fed failure degrades the class |
| CR-6 | `position.timestamp` is a rejection gate only: drop when it is before `wallAtRequest - wallToleranceMs`, after `wallAtCallback + wallToleranceMs`, or not later than the previous one. It is never proof and never an engine input | T1.7 |
| CR-7 | Suspend / clock detector on every tick and callback: `abs(deltaWall - deltaMono) > suspendToleranceMs` (5 s) since the previous stamp gives INTERRUPTED(suspended) before anything is fed | C6 |
| CR-8 | Optional policy: drop the first callback of every generation | C2 |
| CR-9 | A refused pair leads to the rebase (T1.8), at most `rebaseRetryMax` times, then INTERRUPTED(clock_unreliable) | C4 |

Timer precision (A, GPS-08): E-11 tolerates 2 ms + elapsed/10000 (measured: after a 300 s pause an offset of +32 ms is accepted, +33 ms refused). `Date.now()` has 1 ms resolution; if `performance.now()` is coarsened beyond about 1 ms on some browser, pairs would be refused at random. The controller should measure the timer step at start and disable recovery when it is coarser than 1 ms.

### T1.5 What the evidence proves and does not prove (b)

Proven by construction (no platform premise):

- the callback belongs to request k of generation g (the callback closure carries both);
- `L_k <= receipt_k` on the monotonic clock, `receipt_k - L_k <= maxBracketMs`, `L_k >= receipt_(k-1)`, and `L_k` is later than the RESUME pair;
- nothing from `position.timestamp` or from the wall clock is used as proof.

Proven only under P-1 (A): the position was obtained inside `[L_k, receipt_k]`.

Not proven:

1. that the browser honours `maximumAge: 0` (a cached or OS "last known" position can be delivered to a new request);
2. the physical measurement instant of the fix inside or before the bracket (provider latency, fused positions);
3. anything when the monotonic clock stood still inside the bracket (CR-7 catches more than 5 s);
4. anything about V2-style bounds.

**Is this "observation-level monotonic acquisition evidence" in the sense of GPS-AD-05?** The text (doc 03 ch. 7) requires "the observation's **actual** monotonic acquisition time on the same clock as its monotonic reception time" and says "a reception timestamp, wall-clock conversion, or resume clock pair cannot substitute".

- For it: the bound is per observation, on the monotonic clock, not a wall-clock conversion, not the resume pair, and not the reception timestamp. It is conservative for every engine rule (T1.1, consequence 1).
- Against it: it is not the actual acquisition time. Both ends of the bracket are stamps taken by the receiving side (request and reception). The platform does not attest when the observation was made; the freshness claim rests on P-1, which GPS-AD-05 says must be verified ("A platform integration must verify this capability before it enables recovery").

Assessment: it is a **reception-side interval bound**, weaker than the evidence GPS-AD-05 describes. It does not satisfy the literal first sentence of GPS-AD-05. Using it therefore **requires an owner decision**. That decision cannot be taken here. Because GPS-AD-05 stays unchanged, the decision would have to be a separate one (working name GPS-AD-07) that states: "for the browser profile a per-request monotonic bracket no wider than `maxBracketMs`, with the lower bound passed as `acquiredMonotonicMs`, is accepted as acquisition evidence, per browser, only after GPS-08 has verified P-1". The owner must also rule whether that is compatible with the wording of GPS-AD-05, or whether GPS-AD-05 forbids it as written.

Recommendation: implement the evidence level `generation_bound` behind the profile descriptor (T6), **disabled by default**; enable per browser only after the owner decision and after GPS-08 verification. Residual risk when enabled: T1.7 rows marked NOT CAUGHT, in particular a stale first position (up to about 1 km added per recovery with class `good`), reduced but not removed by CR-6 and CR-8.

### T1.6 Owner conditions checked one by one

| Condition | Status |
| --- | --- |
| Freshness verifiable in an accepted way | Only under P-1 and an owner decision (T1.5). Wall-clock evidence is used for rejection only |
| No distance across the gap | V for the engine (A1, A2: `distanceM` unchanged across pause and tunnel; the tunnel chord is in `gapChordM`). Residual: stale first position (C2) |
| The gap stays in the quality data | V for signal loss (`gapDurationMs`, `gaps`, `gap_ratio`). The wait after RESUME is **not** accounted today (A4) and needs E1 (T2). A trailing gap can stay `good` (T4) |
| Deliberate pause distinguished from an unintended gap | V: pause = boundary (`startSegment`), no gap time; signal loss = unobserved time. Pause time is only inside `durationMs` today (T2 adds `pausedDurationMs`) |
| An old callback or timestamp cannot restart measuring | Measuring restarts only on the user's RESUME. Old callbacks: generation gate (controller); engine floor after a long pause (E-8); **no engine floor after a pause under 20 s** (A6, C1) until E1 adds one (T2, X7) |
| GPS-AD-05 not weakened | Text untouched. Whether a bracket bound is admissible under it is the owner's ruling (T1.5) |
| Engine invariants not broken | V: engine unchanged, 532/532; a lower bound is conservative for E-6 to E-8 |
| Wall-clock evidence alone never proves freshness | V by design: CR-1, CR-6 |

### T1.7 Attack tests (c)

Engine results are from experiments C1–C6 with the unchanged engine; "gate" results are from an executed pure model of the controller gates (code below; tolerances: suspend 5 s, bracket 15 s, wall 1 s).

```ts
function gate(c, cb, dropFirst) {            // c: generation context, cb: callback
  if (cb.gen !== c.gen) return 'G1 stale_generation';
  const div = (cb.receiptWall - c.prevWall) - (cb.receiptMono - c.prevMono);
  if (div > 5000 || div < -5000) return 'G2 clock_divergence -> INTERRUPTED(suspended)';
  if (cb.receiptMono - c.requestMono > 15000) return 'G3 bracket_too_wide (re-request)';
  if (cb.positionTimestamp < c.requestWall - 1000) return 'G4 stale_timestamp';
  if (cb.positionTimestamp > cb.receiptWall + 1000) return 'G4 future_timestamp';
  if (cb.positionTimestamp <= c.lastPosTs) return 'G5 replayed_timestamp';
  if (dropFirst && c.firstOfGen) return 'G6 first_of_generation (policy)';
  return 'PASS -> engine';
}
```

| Attack / fault | Engine alone (V) | Controller gate (V in the model) | Verdict |
| --- | --- | --- | --- |
| Callback of the old watch after RESUME, pause 5 min, fed with its old bound | rejected `out_of_order` (E-8) | G1 | caught twice |
| Same after a pause of 10 s (no gate, no floor) | **accepted** as the new anchor; the position reached during the pause adds distance (10 m in the test; bounded only by the speed filter) | G1 | caught by the controller only; engine floor comes with E1 (X7) |
| Position acquired during the pause, delivered to the new request, truthful `position.timestamp` | accepted (the bound looks fresh) | G4 | caught by the controller only |
| Same, but the browser re-stamps it with the delivery time | accepted | PASS (G6 catches it when it is the first callback) | **NOT CAUGHT** without G6. Leak measured (C2): device moved X m during the pause, next true fix 1 s later: +20, +40, +60, +70, +100 m for X = 20…100 m, class `good`. X >= 300 m: speed filter rejects 4 fixes and rebases, `gapN=1`, `degraded ["gaps"]`, no leak. With the next true fix 5 s / 15 s / 19 s later: leak 250–300 m / 800 m / **1 000 m**, class `good`. After 40 s: a gap, no leak. Bound: about 55.6 m/s x min(interval, 20 s) |
| Position cached 900 ms before the request, truthful timestamp | accepted | PASS (inside the 1 s wall tolerance) | NOT CAUGHT; error under 1 s of travel |
| Replay of the last pre-pause callback (same `position.timestamp`) | with derived times: seen as a fix at the old position (same as the stale case). With the raw timestamp: `out_of_order` | G4 / G5 | caught by the controller |
| Wall clock stepped during the pause: -1 h, -60 s, -1 s, -40 ms, +40 ms, +1 s, +60 s, +1 h | pair **REFUSED** in all eight cases; 30 fresh fixes all rejected; `incomplete ["clock_skew","clock_coverage_lost"]` | – | caught by the engine; then rebase (T1.8): `incomplete ["interrupted"]`, measuring continues (`d=6590`) |
| Wall clock stepped while measuring: -1 s / +1 s / +60 s | -1 s: one `duplicate`, otherwise accepted. +1 s, +60 s: accepted silently | G2 for 60 s; 1 s passes | harmless for distance (monotonic time is used); the next resume compares with the post-step fix |
| Wall clock stepped while measuring: -60 s, +121 s, +1 h | every fix a clock fault; at the loss tick the pair is REFUSED; `incomplete ["clock_skew","clock_coverage_lost"]` | G2 | caught twice |
| `position.timestamp` offset from `Date.now()` (B2), raw timestamps fed | pause 300 s: 0, 2, 3, ±6 ms accepted, ±300 ms REFUSED. After a 21 s signal loss: 0, 3, ±4 ms accepted, ±5 and 6 ms REFUSED (tolerance 2 ms + elapsed/10000) | – | With CR-1 the offset never reaches the engine. In the G4 gate a large offset (for example -18 s) drops every fix: fail closed, measurement unusable; GPS-08 must measure the real offset |
| Monotonic clock suspended 10 min inside a 5 s pause | no loss seen at RESUME, resume is a no-op; fixes are clock faults; at the loss tick the pair is REFUSED; `incomplete` | G2 | caught twice |
| Monotonic clock suspended 30 s or 119 s inside a short pause (no gate) | **not detected**; no effect: the pause is a boundary, added distance equals true travel (590 m), `good` | G2 fires at RESUME | harmless for distance; see the note below the table |
| Monotonic clock suspended while driving 10 m/s: 3 s | chord of 30 m added, `good` | passes (under 5 s) | NOT CAUGHT; bounded by `suspendToleranceMs` x speed |
| Same: 30 s, 90 s | speed filter: 4 rejections, rebase, `gapN=1`, `degraded ["gaps"]` | G2 | caught |
| Monotonic clock suspended while walking 1.5 m/s: 30 s / 90 s / 119 s | **chord added as distance** (+45 / +135 / +178 m), no gap, no reason from it | G2 | caught by the controller only (doc 11 F2 confirmed under evidence) |
| Same: 121 s and more | clock faults, REFUSED, `incomplete` | G2 | caught twice |
| Callback straddling a suspend (request before, delivery after): 10 min | `clock_skew` (E-10) | G2 | caught twice |
| Same: 60 s | accepted | G2 | caught by the controller only |
| Slow first fix, 25 s after its request | rejected `clock_skew` and class degraded if fed | G3 (dropped, re-request) | handled; never fed |

The gate model used a 15 s bracket limit; the recommended `maxBracketMs` is 10 s (chapter 8).

**Note: a pause during which the device sleeps.** If `performance.now()` does not advance during system sleep on a browser (A, GPS-08 item 5), the offset between the wall clock and the monotonic clock changes by the sleep time. Whenever the gate is closed at RESUME (more than 20 s of monotonic time since the last fix), the pair is then refused (V: every offset change above 2 ms + elapsed/10000 is refused, C4), and the measurement continues only through the rebase, with the class `incomplete`. On such a browser "pause, lock the phone, resume" would normally end as `incomplete` even with accepted evidence. This is safe, but it limits the value of PAUSE in the browser profile and belongs in the owner's decision R1-D1.

### T1.8 Alternative without engine change: the rebase (d)

`snapshot -> restoreFromSnapshot -> markInterruption(now, now) -> resumeAfterInterruption(pair)`.

| Experiment | Result (V) |
| --- | --- |
| D1 gate after rebase | open, `incomplete ["interrupted"]`, **evidence required** for every later fix |
| D1 60 s of fixes **without** `acquiredMonotonicMs` | all 60 rejected `clock_skew`; `incomplete ["interrupted","clock_skew"]`, distance unchanged |
| D1 60 s of fixes with request-bracket evidence | accepted; `d=6580`, `incomplete ["interrupted"]` |
| D1c rebase, resume never called | all rejected, gate `AWAIT` |
| C4 rebase after a refused pair (wall step -1 h, +1 s) | accepted afterwards; `d=6590 incomplete ["interrupted"]` |
| D4 rebase in the middle of movement | pending leg lost (10 m), `incomplete ["interrupted","uncertain_motion"]` |
| D2 "clean pause snapshot": restore of a snapshot taken in PAUSED, **no** `markInterruption`, **no** resume, **no** evidence | every fix accepted; `d=6580 good []`; a 5 min outage leaves no trace |
| D3 snapshot taken during an open signal loss, restored, no evidence | all rejected (gate needs resume, then evidence) |
| D3 same, caller strips `isSignalLost` before the restore | fixes accepted without evidence |
| H1 `tick` + `markInterruption(now, now)` at INTERRUPTED **entry**, snapshot, engine discarded; RESUME: `restoreFromSnapshot` + `resumeAfterInterruption` (no second mark) | stored snapshot is already `incomplete ["interrupted"]`, `interruptionCount=1`; fixes with evidence accepted; a second `markInterruption` after the restore gives `interruptionCount=2` |

Conclusions:

- The rebase respects doc 03 §9.2 (rules 3, 5): it is an interruption, the class is `incomplete`, and it does **not** remove the evidence requirement. It only removes the stale clock reference after a refused pair. It is the right tool for clock faults and for restore, not a way around GPS-AD-05.
- D2 and the stripped-flag variant of D3 **bypass** §9.2 rules 3 and 5 and the intent of GPS-AD-05: the engine is put in a state where it does not know that a recovery happens. Not adopted without an explicit owner decision; not recommended. They also show that `restoreFromSnapshot` trusts its input, so the persisted record needs a strict schema guard (T5).
- H1 is the form that fits the owner's rule "the engine is the single authority for quality": the interruption is declared to the engine at entry, so the stored snapshot itself says `incomplete` and no view overlay is needed (see T7).

### T1.9 Verdict (e)

| Question | Verdict |
| --- | --- |
| Does the unchanged engine accept and account a recovery with per-request bracket evidence after a pause, after a signal loss, after a hidden page (rebase) and after a restore (rebase)? | **VERIFIED POSSIBLE** in the engine, under conditions CR-1 to CR-9 |
| Does a single bound per watch generation work? | **NOT POSSIBLE** (one fix, 20 s) |
| May the browser profile enable such recovery? | **POSSIBLE ONLY AFTER A DECISION**: (1) owner ruling that a request bracket is admissible evidence beside the unchanged GPS-AD-05, and (2) GPS-08 verification of P-1 per browser. Until both exist it must stay disabled |
| Recovery without any evidence | **NOT POSSIBLE** without bypassing §9.2 and GPS-AD-05 (D2) |

Safe default (in force until the decision): a gap over 20 s, a pause, a hidden page or a restore on a profile without accepted evidence ends the measurement as **INTERRUPTED(no_acquisition_evidence)**. The engine is told (`tick`, `markInterruption(now, now)`), so the stored result is `incomplete ["interrupted"]` with the confirmed distance kept. PAUSE is not offered. The user can: stop and review (accept or correct the confirmed distance), or cancel; and then start a **new measurement**. A new measurement is a separate record with its own `client_measurement_id`; the two are never merged by the application.

---

## T2. GPS-03-E1: time accounting around START, PAUSE and RESUME (plan, not implemented)

### T2.1 The four time classes

| Class | Definition | Where it is accounted |
| --- | --- | --- |
| (1) Initial wait | START until the first accepted fix of the measurement | nowhere in the engine; not measurement time |
| (2) Active measurement time | from the first accepted fix, minus pauses | `durationMs - pausedDurationMs` |
| (3) User pause | PAUSE request to RESUME request | `pausedDurationMs` (new); a boundary, never unobserved time |
| (4) Resume wait | RESUME request to the first accepted fix of the new segment | `gapDurationMs` when longer than `signalLostAfterMs` |

### T2.2 API (additive)

```ts
// New. Declares the start of a user pause at pausedMonotonicMs. Ticks first, so an open signal
// loss is detected and settled up to the pause. Invalid time: behaves as startSegment(state).
export function pauseSegment(state: EngineState, pausedMonotonicMs: number): EngineState;

// Extended. Without the argument: GPS-03 behaviour, unchanged (boundary only).
// With the argument: declares that measuring was requested again at that monotonic time (RESUME).
export function startSegment(state: EngineState, requestedMonotonicMs?: number): EngineState;

// MeasurementSnapshot gains one field:
pausedDurationMs: number;   // user pause time inside durationMs; 0 for GPS-03 callers
```

Why `pauseSegment` is separate: the first design recorded the pause start inside the plain `startSegment(state)`. That is not additive: a GPS-03 caller that pauses and never sends a resume request would have all later time counted as pause. Pause accounting is therefore switched on only by the new function.

State fields added (monotonic milliseconds or counters, no coordinates):

| Field | Meaning |
| --- | --- |
| `segmentRequestedMs: number \| null` | open resume request; null when none |
| `pauseOpenedMs: number \| null` | start of the open pause; null when none |
| `pausedDurationMs: number` | closed pause time |

The request time is also written to the existing `interruptionEndMs`, which gives two effects through existing rules: a floor for the next fix (E-2, E-8) and the reference for the next signal loss (`tick`).

### T2.3 Validation of `requestedMonotonicMs`

The boundary (`discardPending`, `segmentBreak = true`, open signal loss settled) is **always** applied. The request is recorded only when all of these hold; otherwise the call is the plain GPS-03 boundary:

| Rule | Reason |
| --- | --- |
| finite number, `>= 0` | input hygiene (NaN, -5, Infinity tested: not recorded) |
| `>= observedMonotonicMs` when that is not null | time never goes backwards; implies "not before the last accepted fix" |
| `>= interruptionEndMs` when that is not null | the wait must not overlap an interrupted span or an earlier request |
| `acceptedCount > 0` | before the first accepted fix the wait is the initial wait, class (1) |

When recorded: the observed time advances to the request (`advanceTime`), an open pause is closed (`pausedDurationMs += requested - pauseOpenedMs`), `segmentRequestedMs = requested` unless a request is already open (double RESUME keeps the earlier one), `interruptionEndMs = requested`.

### T2.4 Accounting

- First accepted fix of the segment with an open request: `waitMs = fix.monotonicMs - segmentRequestedMs`. If `waitMs > signalLostAfterMs`: `gapDurationMs += waitMs` and `awaitingCoverage = true` (the wait is one unobserved interval that ends at this fix). Otherwise nothing. In both cases: `segmentRequestedMs = null`; `gapCount`, `gapChordM`, `distanceM` and `coverageLost` unchanged (no displacement evidence exists across a boundary, and the boundary resets the coverage chain).
- `snapshot` while the wait is open: `gapDurationMs` includes `observed - requested` once that exceeds `signalLostAfterMs` (same threshold as the open signal loss of 3.6 rule 6). It never sets `coverage_lost` by itself.
- Open signal loss: unchanged. While `segmentBreak` is true `openUnobservedMs` is 0, so a tick-detected loss during the wait is never counted twice (X3).
- Next boundary with the request still open (`startSegment(state)`, `pauseSegment`, `markInterruption`): the open wait is settled into `gapDurationMs` (if over the threshold) and the request is cleared. `markInterruption(from, to)` settles up to `min(observed, from)` and closes an open pause there.
- Restore: `restoreFromSnapshot` starts with no request and no open pause; `pausedDurationMs` is read when present (finite, `>= 0`, else `invalid_snapshot`) and is 0 when absent (old snapshots). A snapshot taken during an open wait already contains the wait in `gapDurationMs`.
- An accepted fix while a pause is still open (caller forgot the resume request): the pause is dropped without accounting (GPS-03 behaviour).
- `gap_ratio` uses active time: `gapDurationMs / (durationMs - pausedDurationMs)`. For GPS-03 callers `pausedDurationMs` is 0, so nothing changes. `max_duration` stays on `durationMs` (elapsed time including pauses, doc 11 F12).

Call order for the controller:

| Event | Engine calls |
| --- | --- |
| START | none. Each callback is fed to a fresh engine until one is accepted; that engine becomes the measurement engine. No tick before the first accepted fix |
| PAUSE | `pauseSegment(state, now)` |
| RESUME (from PAUSED) | `tick(now)`, `resumeAfterInterruption(pair)`, `startSegment(state, now)`; then start the source |
| RESUME (from INTERRUPTED / restore) | `restoreFromSnapshot`, (`markInterruption(now, now)` only if not marked at entry), `resumeAfterInterruption(pair)`, `startSegment(state, now)` |
| Signal loss | no `startSegment`: the existing unobserved-step accounting applies |

**Initial START needs no engine support.** Experiment H2: with the engine fed but not ticked before the first accepted fix, `durationMs` is 0 at that fix; with 1 Hz ticks from START it is 40 000 ms for a 40 s wait. H2 also shows that 40 fixes rejected as `inaccurate` during the wait remain in the counters and give `rejected_ratio` on a short trip; the "fresh engine per callback until the first acceptance" rule above removes both effects without any machine-side time counter.

### T2.5 Prototype results with the argument (V; prototype in appendix B)

Baseline trip, pause at 610.5 s, RESUME after the stated pause; then 60 s drive and 10 s still unless stated.

| # | Scenario | Result |
| --- | --- | --- |
| X1 | pause 5 min, first fix 5 s after RESUME | `gapMs=0 paused=300000 good []` |
| X1 | first fix 20 000 ms after RESUME | `gapMs=0 good []` |
| X1 | first fix 20 001 ms after RESUME | `gapMs=20001 good []` (2.9 % of active time) |
| X1 | first fix 25 s after RESUME | `gapMs=25000 paused=300000 good []`; open-wait snapshots: +10 s 0, +20 s 0, +21 s 21 000 |
| X1 | first fix 5 min after RESUME | `gapMs=300000 degraded ["gap_ratio"]`; open-wait snapshot at +120 s: `gapMs=120000 degraded ["gap_ratio"]` |
| X1b | same, GPS-03 calls only | `gapMs=0 paused=0 good []` (the defect D-R3-1) |
| X2 | 30 s silence, PAUSE, RESUME, 30 s wait | at pause `gapMs=30500`; after the first fix `gapMs=60500 degraded ["gap_ratio"]`; no `coverage_lost` |
| X3 | pause 10 s, wait 40 s | gate closes 21 000 ms after the request (not 10 s as today, A4b); `gapMs=40000` counted once |
| X4a | pause + 60 s wait, then covered steps | `gapMs=60000`, no `coverage_lost` |
| X4b | wait 60 s, one fix, 30 s silence, fix | `incomplete ["gaps","gap_ratio","coverage_lost"]` (isolated fix, no boundary) |
| X4c | wait 60 s, fix B, PAUSE 5 min, RESUME, wait 60 s, fix C | `gapMs=120000 paused=600000 degraded ["gap_ratio"]`, **no** `coverage_lost` |
| X4d | 40 s silence, fix A, PAUSE, RESUME, wait 60 s | `gapN=1 gapMs=100000 degraded`, no `coverage_lost` |
| X4e | 40 s silence, fix A, 25 s silence, PAUSE | `incomplete [..."coverage_lost"]` (existing settle rule) |
| X5 | RESUME, no fix for 60 s, STOP (final tick) | `gapMs=60500 degraded ["gap_ratio"]`, wait still open |
| X5 | RESUME, no fix for 60 s, PAUSE again, RESUME, fix after 2 s | wait settled once: `gapMs=60500 paused=600000` |
| X5 | RESUME, no fix for 60 s, page hidden (`tick`, `markInterruption`) | `gapMs=60500 incomplete ["interrupted","gap_ratio"]` |
| X6 | request before the last fix, before the observed time, NaN, -5, Infinity | not recorded; boundary applied |
| X6 | second request 10 s later | the first request time is kept; the floor moves to the later request |
| X6 | request on a fresh engine | not recorded; first fix 60 s later: `gapMs=0 dur=0` |
| X6 | restore, mark, resume, request; first fix 45 s later | `gapMs=45000 incomplete ["interrupted","gap_ratio"]` |
| X6 | restore of a snapshot without `pausedDurationMs` / with `"x"` / with -1 | ok / `invalid_snapshot` / `invalid_snapshot` |
| X7 | pause 10 s; fix whose bound lies inside the pause; fix stamped before the request | both rejected `out_of_order` (today: accepted, A6) |
| X8 | 10 min drive, 60 s tunnel, 5 min drive, PAUSE 50 min, 60 s drive | GPS-03 calls: gap / duration 1.5 %, no `gap_ratio`. E1 calls: gap / active 5.8 %, `gap_ratio` |
| X9 | STOP in PAUSED after 50 min (final tick) | `dur=3609500 paused=3000000 good []` |

Decision point inside E1 (X4c): two long waits with a pause between them leave fix B isolated, yet there is no `coverage_lost`, because 3.6 rule 5 says "without a covered step **or a boundary** in between". Recommendation: keep the existing boundary rule (time is accounted, `gap_ratio` applies). A stricter rule is possible later; GPS-08 data should decide. Residual: a trip made only of isolated fixes between pauses is `degraded`, not `incomplete`.

### T2.6 Regression tests and acceptance criteria

Tests (new file; locked suites untouched):

1. E1-01 differential: every GPS-03 call sequence gives identical snapshots except the new field, which is 0 (property test, at least 1 000 seeds).
2. E1-02 wait 5 s, 20 000 ms: `gapDurationMs` unchanged. E1-03 wait 20 001 ms, 25 s, 5 min: `gapDurationMs` grows by exactly the wait; `gapCount`, `gapChordM`, `distanceM` unchanged.
3. E1-04 open wait in `snapshot` at +10 s, +20 s, +21 s; equals the value after the closing fix when the fix arrives at the snapshot time.
4. E1-05 no double count with a tick-detected signal loss during the wait (X3). E1-06 signal loss open at the pause plus a wait (X2).
5. E1-07 coverage chain: X4a no `coverage_lost`; X4b `coverage_lost`; X4c none; X4e `coverage_lost`.
6. E1-08 unresolved wait settled by `startSegment(state)`, `pauseSegment`, `markInterruption`; never counted twice after a later RESUME.
7. E1-09 validation table of T2.3; double request; request on a fresh engine; request after restore.
8. E1-10 floor: fix with `acquiredMonotonicMs` below the request, and fix stamped before the request, rejected `out_of_order` after a pause under 20 s.
9. E1-11 `pausedDurationMs`: closed pause, open pause at STOP, pause closed by `markInterruption`, pause dropped by an accepted fix; `gapDurationMs <= durationMs - pausedDurationMs`.
10. E1-12 restore: old snapshot without the field; invalid field values; snapshot with an open wait.
11. E1-13 `gap_ratio` on active time (X8) and unchanged `max_duration`.
12. E1-14 no coordinates in the new state fields reach the snapshot (sentinel test).

Acceptance: locked suites 532/532 unchanged; differential 0 mismatches; new tests pass; `tsc --noEmit`, ESLint, build PASS (user run); cost per fix still within the 20 µs budget; state O(1); doc 03 amended (3.6 table and rule 6, 3.6.1 limit 8, ch. 6 interface, §9.2 rule 2, D-R3-1 closed); independent review GO.

---

## T3. GPS-03-E2: minimal gate state

### T3.1 What the controller must know

1. Is the resume gate open, waiting for a clock pair, or closed because a pair was refused?
2. Does every later fix need acquisition evidence?

Without this the controller has to mirror the engine's refusal rule (doc 11 §14.2 B3) or infer it from counters over 20 s (doc 11 §13 F4). Both duplicate engine logic outside the engine.

### T3.2 Decision: a separate read-only accessor, not a snapshot field

```ts
export type ResumeGate = 'open' | 'awaiting_clock' | 'clock_refused';
export interface EngineStatus {
  resumeGate: ResumeGate;                 // awaitingResumeClock / resumeClockRefused
  acquisitionEvidenceRequired: boolean;   // interruptionEndTimestampMs !== null
}
export function engineStatus(state: EngineState): EngineStatus;
```

Reasons for not extending `MeasurementSnapshot`:

- the snapshot is persisted and restored; the gate state belongs to one monotonic epoch and is stale after a restore (`restoreFromSnapshot` already derives the gate from `interruptionCount` and `isSignalLost`);
- a persisted gate flag would be an input that a corrupted or edited record could set to "open";
- the persisted record stays minimal (T5), and no schema change is needed.

The prototype also returns `awaitingSegmentStart` and `resumeWaitOpen`. They are not required (the lifecycle state already says ACQUIRING) and are left out of the recommendation.

`restoreFromSnapshot`: unchanged. Old snapshots are unaffected. After a restore that needs a clock the status is `awaiting_clock`.

Controller use: after every `tick` and before every `addFix`, when the status is `awaiting_clock`: sample a pair, call `resumeAfterInterruption`, read the status again. `open`: continue. `clock_refused`: rebase (T1.8), at most `rebaseRetryMax` times.

Privacy review: two values, an enum and a boolean. No coordinates, no times, no counters, no history. Not persisted, not sent, not shown; held only inside the controller module.

Tests: status after `createEngine` (open, false); after `markInterruption` (awaiting); after a tick-detected loss (awaiting); after an accepted pair (open, true); after a refused pair (clock_refused); cleared by a new interruption and by a new signal loss; after `restoreFromSnapshot` with and without `interruptionCount`; the function returns a new object and never the state; a sentinel-coordinate scan of the returned object.

Acceptance: locked suites unchanged (V in the prototype: 532/532); no snapshot key added by E2; the lifecycle code contains no copy of the 2 ms + elapsed/10000 rule and no counter-based inference.

---

## T4. D-R3-2: a trailing unobserved period at STOP

### T4.1 Current behaviour (V, unchanged engine)

1 h trip (`d=35891 good []`), last accepted fix at 3 600 s, then silence, then STOP.

| Silence before STOP | 1 Hz ticks or final tick only | No tick at all |
| --- | --- | --- |
| 5 s, 19 s, 20 s | `gapMs=0 good []` | `good []` |
| 21 s | `gapMs=21000 lost=true good []` | `gapMs=0 good []` |
| 120 s (3.2 %) | `gapMs=120000 good []` | `good []` |
| 181 s (4.8 %) | `gapMs=181000 good []` | `good []` |
| 600 s (14.3 %) | `gapMs=600000 degraded ["gap_ratio"]` | `good []` |

Other cases: 21 s or 120 s of silence, then PAUSE, then STOP: `good []`. STOP in ACQUIRING 21 s or 120 s after RESUME: `gapMs=0 good []` (the wait is not accounted at all).

So: (i) latency up to 20 s is not a defect and is not reported. (ii) A real trailing silence of up to 5 % of the duration ends as `good` with no reason, and nothing at all is seen without the final tick.

### T4.2 Engine change E3 (not a view override)

New quality reason **`unobserved_open`**, class **`degraded`**. Doc 11 used the overlay name `ended_unobserved`; a reason computed on every snapshot should describe the state, not the end, so that name is dropped.

`snapshot` reports it when any of these holds:

1. a detected signal loss is open (`openUnobservedMs > 0`): the caller ticked more than `signalLostAfterMs` after the last accepted fix and no fix followed;
2. a resume wait longer than `signalLostAfterMs` is open (needs E1);
3. a boundary (`startSegment`, `pauseSegment`, `markInterruption`, clock coverage loss) settled such an open interval and **no fix has been accepted since** (new state flag `unresolvedTail: boolean`).

It is not sticky: the next accepted fix clears it, because the interval then lies inside the trip and the ordinary rules apply (time in `gapDurationMs`, `gap_ratio`, the coverage chain). It is restored from a stored snapshot (`qualityReasons` contains it), so STOP after a restore keeps it.

Why `degraded` and not `incomplete`: the unobserved time is known and bounded, as for a gap; only its displacement is unknown. Marking a 1 h trip `incomplete` for 25 s at the end would be out of proportion. The class still becomes `incomplete` through the existing rules when it should: an open interval that is the second in a row gives `coverage_lost`; an interruption gives `interrupted`.

Consistency:

- 3.6 rule 6: unchanged; the same open time that rule 6 puts into `gapDurationMs` now also sets the reason.
- `gap_ratio`: independent; both can be present (600 s case).
- `coverage_lost`: unchanged.
- Accepted invariants: `distanceM`, counters, gap counts and every other snapshot field are identical. Fuzz with the reason switched on: 963 102 snapshots, 288 925 (30.0 % of this deliberately lossy fuzz) gained the reason, **0** snapshots with a better class than GPS-03, **0** other differences (V).
- Rejected alternative: count a boundary-settled interval as a gap (`gapCount + 1`, like the rebase of rule 7). It would break "a gap is counted only when the positions show real displacement" and change locked expectations.

Results with the prototype (V):

| Case | Result |
| --- | --- |
| STOP 5 s, 19 s, 20 s after the last fix | `good []` (unchanged) |
| STOP 21 s / 120 s / 181 s after | `degraded ["unobserved_open"]` |
| STOP 600 s after | `degraded ["gap_ratio","unobserved_open"]` |
| 21 s or 120 s silence, PAUSE, STOP | `degraded ["unobserved_open"]`; stored and restored: same |
| …then RESUME and one accepted fix | reason cleared: `good []`, `gapMs` kept |
| STOP in ACQUIRING 5 s / 19 s after RESUME | `good []` |
| STOP in ACQUIRING 21 s / 120 s after RESUME (E1 + E3) | `gapMs=21000` / `120000`, `degraded ["unobserved_open"]` |
| 60 s silence, page hidden (`markInterruption`) | `incomplete ["interrupted","unobserved_open"]` |

The final tick remains mandatory (§9.2 rule 1): without it the engine cannot see the silence. Optional helper to make it impossible to forget: `finishMeasurement(state, stopMonotonicMs)` returning `snapshot(tick(state, stopMonotonicMs))`.

### T4.3 E1 or separate E3?

**Separate E3.** E1 is purely additive (no effect without new calls). E3 changes the class of existing inputs from `good` to `degraded`; it is the answer to decision D-R3-2 and needs its own approval. Clauses 1 and 3 do not need E1; clause 2 does. No locked test fails with E3 on (V), but the reason must be added to the `ALLOWED_REASONS` whitelist of `measurementEngine.test.ts` (an additive entry, as `coverage_lost` was in R3), to the type `QualityReason`, and to doc 03 ch. 4 and 6.

Tests: E3-01 thresholds 20 000 / 20 001 ms with final tick; E3-02 no tick, no reason (documents the contract); E3-03 cleared by the next accepted fix; E3-04 boundary-settled interval keeps it until a fix; E3-05 restore keeps it; E3-06 combined with `gap_ratio`, `coverage_lost`, `interrupted`; E3-07 class never better than without E3 (differential property); E3-08 open resume wait (with E1).

---

## T5. Recoverability and persistence

### T5.1 Target is not guarantee

"At most 15 s / 250 m old" (doc 04 §3, doc 11 §3.5 and §6) is a **write target**. It is not a recoverability guarantee:

- a frozen or discarded page gets no event; `beforeunload`, `pagehide` and `freeze` are not reliable; the last event to count on is `visibilitychange -> hidden` (A);
- IndexedDB writes are asynchronous; a write that was started is not a write that was committed, and a commit reported to the page may still not be on disk after a power loss, depending on the durability mode (A);
- a write can fail or stall (quota, blocked database).

What can be guaranteed:

1. The restored distance equals the snapshot of the last **acknowledged** write (transaction completion seen by the controller). It is never above the true confirmed distance (doc 04 §5 invariant 1; whole metres, at most 0.5 m rounding per restore).
2. Worst-case loss = everything confirmed since that write. It is bounded only while writes are acknowledged: then about 250 m plus the distance travelled during one write. If acknowledgements stop, the loss is unbounded and the controller knows it.

Consequences for quality: a restore is always an interruption (`incomplete ["interrupted"]`; the engine says so only when `markInterruption` is called, doc 11 F8); the distance since the last write is lost; the chord across the outage is unobserved and usually much longer than 250 m; a pending leg is lost.

### T5.2 Recommended limits

| Item | Recommendation | Reason |
| --- | --- | --- |
| Time trigger | keep 15 s (`persistIntervalMs`) | a record is under 0.5 kB; a tighter interval buys little, because every restore is `incomplete` and the outage chord dominates the loss |
| Distance trigger | keep 250 m, computed from `snapshot.distanceM` (no coordinates) | dominates above 60 km/h; bounds the target loss at speed |
| Immediate writes | every lifecycle transition; every change of class or sticky reason | cheap, makes the stored state truthful |
| Acknowledgement watch | `persistStallMs` = 45 s without an acknowledged write while measuring, or unsaved distance above 500 m: notify `persist_stalled` once; measuring continues in memory | turns the target into a monitored bound |
| STOP | the final write must be acknowledged before the record is shown as stored | |
| Wording in documents and UI | "target" for 15 s / 250 m; guarantee = T5.1 items 1–2 | |

### T5.3 Persisted record

| Field | Source | Needed for | Can it reveal location or behaviour? |
| --- | --- | --- | --- |
| `schemaVersion` | constant | migration | no |
| `clientMeasurementId` (UUID v4) | `crypto.randomUUID` at START | idempotent sync | links the local record to the server row |
| `userId`, `organizationId` | session | ownership check at restore | who used the device |
| `lifecycle`, interruption reason code, `syncState`, `syncStep` | reducer | restore | weak (app usage) |
| `recordVersion` | controller counter | write ordering | no |
| `startedAt`, `endedAt` | wall time, **minute precision** | review, backend | **yes**: when the user travelled |
| `savedAt` | wall time, minute precision | downtime display, max age | with `distanceM`: a coarse speed sample if old versions survive on disk |
| `snapshot.distanceM`, `durationMs` | engine | review, sync | **yes**: trip length and duration; with a known customer set a distance can identify the destination |
| `snapshot.gapCount`, `gapDurationMs`, `gapChordM` | engine | review view | **yes**: number and length of tunnels or garages can fingerprint a route |
| `snapshot.interruptionCount`, `interruptedDurationMs` | engine | restore, class | weak (phone use during the trip) |
| `snapshot.acceptedCount`, `rejectedCounts` (7 keys) | engine | restore, `rejected_ratio` | weak (device and reception quality) |
| `snapshot.accuracyHistogram` (11 buckets) | engine | restore, `low_accuracy` | environment fingerprint (indoor, urban canyon, open road), device class |
| `snapshot.isSignalLost`, sticky reasons | engine | restore | weak |
| `correctedDistanceM`, `reportedDistanceM` | user | sync | as `distanceM` |

Never persisted: coordinates, `EngineState`, raw fixes, `position.timestamp`, per-fix accuracy, speed, heading, monotonic stamps, wall-minus-monotonic offsets or any other device clock offset, generation counters, `EngineStatus`.

What `restoreFromSnapshot` requires (V, probe that removed one key at a time): `distanceM`, `gapChordM`, `acceptedCount`, `rejectedCounts` (all 7 keys), `gapCount`, `gapDurationMs`, `interruptionCount`, `interruptedDurationMs`, `durationMs`, `accuracyHistogram` (11 finite non-negative numbers). Optional: `isStationary`, `isSignalLost`, `quality`, `qualityReasons`. Also observed (V): unknown keys are ignored and not copied (a `latitudeDeg` key did not survive); a string where a number is expected gives `invalid_snapshot`; **there are no upper bounds** (`distanceM: 1e12` is accepted); `quality` is recomputed, but removing sticky reasons from `qualityReasons` improves the restored result.

Data minimisation (all restore-valid, V):

1. Active states: store only the required keys, `isSignalLost`, and the sticky reasons (`uncertain_motion`, `clock_skew`, `clock_coverage_lost`, `coverage_lost`, plus `unobserved_open` with E3, plus `pausedDurationMs` with E1). Drop `quality`, `isStationary` and non-sticky reasons; they are recomputed. Measured: 441 bytes to 382 bytes, identical restored class and reasons.
2. `accuracyHistogram`: store it collapsed to the median bucket (all accepted fixes in that bucket). Restore is valid and `low_accuracy` is kept (V). The distribution is lost; after a restore the class is `incomplete` anyway. A zeroed histogram also restores but loses `low_accuracy`.
3. `rejectedCounts`: keep in active states (needed for `rejected_ratio`, low sensitivity).
4. FINISHED and later: no restore into an engine is needed. Keep only what review and sync use (`distanceM`, class, reasons, `gapDurationMs`, `gapCount`, `gapChordM`, times at minute precision, ids). Drop the histogram, `rejectedCounts` and `acceptedCount`.
5. Minute precision for all stored wall times.
6. A schema guard on read (doc 11 §7) with a key allowlist **and value bounds** (`distanceM <= 2 000 000`, `durationMs <= maxDurationMs`, integer counters), because the engine sets none.

### T5.4 Storage, lifecycle, exposure

- Place: browser IndexedDB database `sujuvast-measurement` (doc 02 §3.2); native: app sandbox. No new storage mechanism.
- Lifecycle: created at the first accepted fix (an attempt without one stores nothing); updated per T5.2; deleted at SAVED and CANCELLED; forced session loss deletes active records; logout deletes after confirmation; older than `localRecordMaxAgeDays` (7): the user decides, never sent automatically.
- Deletion semantics: a logical delete. Overwritten and deleted values can remain in the storage engine's files until it compacts them (A). A series of old versions would show distance over save time. Minute-precision times limit that; the application cannot force physical erasure.
- Backup: native: the record must be excluded from cloud backup (T22, doc 11 P7). Browser: whether profile data enters a device backup or sync is outside the application's control (A).
- Shared device: bound to `userId` + `organizationId`; a foreign record is deleted unseen. Another person with the same OS account and browser profile can read IndexedDB with developer tools.
- XSS (T23): a same-origin script can read the aggregates and ids (no coordinates) and can modify the record. The schema guard bounds what a modified record can do; it cannot stop a plausible edit (device under user control, T1).
- Eviction (A, GPS-05a/GPS-08): browsers may evict site storage (storage pressure, time limits on script-written storage for sites that are not installed). A REVIEWED record waiting for sync can disappear. Check per target browser; consider requesting persistent storage.

Privacy risks that remain without coordinates: presence and travel pattern from start and end times; destination inference from distance; route fingerprint from gap counts and durations; environment fingerprint from the histogram; linkability through `clientMeasurementId` and user ids; retention of unsent records up to the maximum age.

Open contradiction for the owner: doc 02 §3.2 says "one record"; doc 11 §14.1 rule I6 keeps "a small queue" (a FINISHED or REVIEWED record does not block a new START). One of them must be amended.

---

## T6. Two location source profiles

### T6.1 Capability contract (description, not code to commit)

```ts
type EvidenceLevel = 'native_monotonic' | 'generation_bound' | 'none';
type SourceError = 'permission_denied' | 'position_unavailable' | 'timeout' | 'unsupported'
                 | 'insecure_context' | 'source_stopped' | 'buffer_overflow';

// Consumed by the pure reducer. Constant for one provider instance.
interface ProfileCapabilities {
  profile: 'browser' | 'native';
  evidence: EvidenceLevel;               // best level the provider attests per fix
  recoversAfterPause: boolean;           // false: PAUSE is an InvalidTransition
  recoversAfterSignalLoss: boolean;      // false: loss tick -> INTERRUPTED(no_acquisition_evidence)
  recoversAfterInterruption: boolean;    // false: RESUME from INTERRUPTED is not offered
  measuresWhenHidden: boolean;           // false: PAGE_HIDDEN -> INTERRUPTED(hidden)
  tickOrigin: 'js_timer' | 'provider';
  maxBufferedFixes: number;              // 0 for the browser
  needsScreenWakeLock: boolean;
}

// One wall clock for fixes and pairs. Both stamps of a pair come from one synchronous read.
interface ClockPort { now(): { monotonicMs: number; wallMs: number }; }

interface ProviderFix {                  // memory only, never stored or logged
  generation: number;
  latitudeDeg: number; longitudeDeg: number; accuracyM: number;
  receivedMonotonicMs: number;
  acquiredMonotonicMs: number | null;    // null if and only if evidence is 'none'
  timestampMs: number;                   // derived, see "clock domain"
  evidence: EvidenceLevel;
}

interface LocationProvider {
  readonly capabilities: ProfileCapabilities;
  checkPermission(): Promise<'granted' | 'denied' | 'prompt'>;
  start(generation: number, sink: ProviderSink): void;   // result arrives as started / startFailed
  stop(generation: number): void;                        // idempotent; safe for unknown generations
  dispose(): void;
}
interface ProviderSink {
  started(generation: number): void;
  startFailed(generation: number, code: SourceError): void;
  fix(fix: ProviderFix): void;
  tick?(generation: number, stamp: { monotonicMs: number; wallMs: number }): void;  // provider ticks
  error(generation: number, code: SourceError): void;                               // codes only
}
```

| Row | A. Browser / PWA | B. Native (Capacitor-based, future) |
| --- | --- | --- |
| Timestamp origin | `position.timestamp`: acquisition time per W3C §8.2 (V by citation); its clock domain relative to `Date.now()` is A | Android: location elapsed-realtime timestamp (monotonic, includes sleep) (A). iOS: wall-clock timestamp only (A) |
| Freshness verification | request bracket per fix under P-1 (A); `position.timestamp` as rejection gate only | Android: native monotonic acquisition time compared with the native clock (A). iOS: no monotonic acquisition time; at most a delivery stamp, which is a reception timestamp (A) |
| Evidence level per fix | `none` by default; `generation_bound` only after the T1 decision and GPS-08 | Android `native_monotonic` after GPS-08; iOS `none` or `generation_bound` (same decision as the browser) |
| Background | none: updates only for a visible, fully active document (V, W3C) | foreground service / background location mode (A) |
| Screen lock | measurement ends: INTERRUPTED(hidden) | continues |
| Suspend | page frozen without events; `performance.now()` behaviour unverified (A); detector CR-7 | native clock includes sleep (A); OS may still delay updates (doze, battery saver) |
| Permissions | prompt on START; secure context required (V); revocation arrives as an error | while-in-use location, notification (Android 13+), foreground-service type; no "always" permission |
| Event buffering | none | bounded: `maxBufferedFixes` 30, memory only, oldest dropped and reported as `buffer_overflow`, watchdog stops the source |
| Recovery after interruption | default none; with `generation_bound`: rebase + bracket evidence | Android: resume with native evidence; iOS as browser |
| Resource release | `stop(gen)`: cancel request / `clearWatch`, clear watch id, release Wake Lock, clear timers; idempotent | `stop(gen)`: stop updates, stop the foreground service, remove the notification, clear the buffer; idempotent; native watchdog when the WebView is gone |
| Error codes | `permission_denied`, `position_unavailable`, `timeout`, `unsupported`, `insecure_context` | the same, plus `source_stopped`, `buffer_overflow` |
| Clock domain | pair = (`performance.now()`, `Date.now()`) in one statement; `timestampMs = wallAtCallback - (receipt - acquired)` | the native layer owns one clock for fixes, ticks and pairs; `timestampMs = pairWall - (pairMono - acquiredMono)`; platform GNSS time is never passed |
| Tick origin | JS timer, 1 s | native timer (JS timers are throttled in the background) |

### T6.2 Common and profile-specific parts of the state machine

Common (one pure reducer): the 12 states, the event set, generations, the engine call order, persistence, review and sync, privacy invariants.

Decided by the descriptor (guards, no second reducer): whether PAUSE exists; what a loss tick does; whether RESUME from INTERRUPTED exists; whether PAGE_HIDDEN interrupts; who originates ticks; whether a Wake Lock effect is emitted; which evidence level a FIX event may carry (a fix with a lower level than the descriptor's is dropped).

### T6.3 Effects

- **GPS-05a (browser)**: default `evidence: 'none'`: no PAUSE, the first gap over 20 s or a hidden page ends the measurement as `incomplete`. With the T1 decision and GPS-08: request-bracket provider (V1 or V3), gates G1–G6.
- **D-03 (browser foreground measurement)**: under the default the browser path is a development and first-field-round tool and a limited fallback (doc 02 §2.3 already says so). If a browser sends no updates while the device stands still (A), a normal stop at a customer ends the measurement. The owner should confirm D-03 with that limitation stated, or make D-03 depend on the T1 decision.
- **GPS-05b (native)**: needs D-02, D-04, D-05, D-13 first; nothing is implemented or installed now.
- **GPS-08**: gains the list of chapter 9; it becomes the gate for enabling any recovery (GPS-AD-05: "must verify this capability before it enables recovery").

### T6.4 Capacitor evaluation (future alternative only)

What it would need: an own thin plugin (doc 02 §2.3: `@capacitor/geolocation` does not support background location; a commercial plugin is rejected); Android foreground service of type location with a persistent notification; a bounded in-memory buffer; native ownership of the clock, the ticks and the fix stamps; a stamp for user commands taken natively (the JS side sends the command, the native side answers with the stamp), so no cross-clock mapping is needed; exclusion of app data from backup; mock-location flag (T1).

Risks: the Android acquisition timestamp must be verified per device and provider (fused positions, batching) (A); iOS offers no monotonic acquisition time, so iOS native has the same evidence question as the browser, only without the hidden-page limit; store review and permission justification; OS power management can still starve updates; a frozen WebView with a running native source (watchdog, buffer bound); maintenance of two native code bases; supply chain of Capacitor core (new dependency, needs its own decision).

To decide before any implementation: D-02 (distribution), D-04 (own plugin), D-05 (Android provider), D-13; the evidence level for iOS; who originates ticks; buffer size and overflow rule; the backup exclusion; the verification protocol in GPS-08.

---

## T7. Consolidation inputs

### T7.1 Rules in doc 11 that are superseded, contradicted or duplicated

| # | Where | Problem | Resolution |
| --- | --- | --- | --- |
| 1 | §3.1 states (11, "STARTING(resume)") | superseded by §14.1 (12 states, RESUMING) | one state table |
| 2 | §3.1 "ACQUIRING: engine yes"; §3.3 "STARTING -> ACQUIRING: engine = createEngine; mark segmentRequest" | contradicted by §14.2 (no engine before the first fix) | T2.4 START rule; "accepted-candidate fix" in §14.2 is ambiguous and is replaced by "fresh engine per callback until the first acceptance" |
| 3 | §3.1 "INTERRUPTED: engine yes (or restored)" | superseded by §14.2 (engine discarded at entry) | keep discard; mark at entry (row 9) |
| 4 | §3.2 "stamped at dispatch" | contradicted by §13 F11 (stamped at enqueue, in the callback turn) | enqueue |
| 5 | §3.3 loss row with `resumeAfterInterruption`; §5.4 "if refused, stays in SIGNAL_LOST" | superseded by §13 F1 and §14.2 B3 (rebase) and by §14.1 (no evidence: INTERRUPTED at the loss tick) | profile guard + E2 |
| 6 | §3.3 starvation row; §5.5; §13 F1 trigger (a); §14.2 last sentence on 5.5 | unreachable: without evidence the loss tick already interrupts; with evidence, refusal is known at once | delete the starvation rule |
| 7 | §3.3 "PAUSE in ACQUIRING ignored" vs §3.4 "InvalidTransition" | duplicate with different outcomes | one rule (InvalidTransition) |
| 8 | §3.3 RESUME rows; §4 T3 ("pause ends at SOURCE_STARTED", "request time is the RESUME event"); §13 F6; §14.1 ("segmentRequestMono = RESUME stamp"); §14.2 ("startSegment(requestedMono) is NOT used; see I4") and the I4 bullet | four mutually inconsistent descriptions of RESUME | T2.4 call order: all three calls at the RESUME stamp |
| 9 | §3.3 interruption row (`markInterruption(now, now)` at entry, end extended later); §5.6; §13 F7 (declare at exit with real bounds); §14.2 (discard at entry, restore + mark at RESUME, persisted **overlay**) | three generations of one rule; the last one needs a view/record overlay, which contradicts the R1 decision "engine is the single authority for quality" | `tick` + `markInterruption(now, now)` at entry, then snapshot, then discard; RESUME restores and resumes without a second mark (H1, V). The interrupted span is a display value of the lifecycle |
| 10 | §5.7 `markInterruption(max(0, mono - est), mono)` | superseded by §13 F8 (silent no-op on a new epoch) | `markInterruption(now, now)` after a restore of a record stored in an active state |
| 11 | §13 F9 overlay `ended_unobserved`, "stored class is the overlay class"; §13 F10 overlay; §8 P4 "the machine adds stricter outcomes" | contradict the R1 decision | E3, E1; the machine adds no class |
| 12 | §5.1 fallback `resumeWaitMs`; §13 F10 machine-side counter; §13.1 item 1 second option | forbidden by R1 (no parallel measurement-time counter) | delete |
| 13 | §5.2, §5.3, §9 M4, §12 D-04A-1: `derived_wall`, `maxFixAgeMs` | removed from the design by §13 F3 | evidence levels of T6; `maxBracketMs` |
| 14 | §13 F4 (infer the gate from counters); §14.2 B3 (machine pre-check mirroring the engine rule) | duplicated engine logic | E2 |
| 15 | §14.2 B2 test "a 6 ms offset must still resume" | ill-defined: the tolerance is 2 ms + elapsed/10000 (V: ±6 ms accepted after 300 s, refused after 21 s) | with derived timestamps the offset is 0 by construction; test the derivation instead |
| 16 | §3.3 max-duration row; §13 "further amendments"; §14.1 wall-based row; §14.5 | duplicated three times; two clocks for one limit (engine `durationMs` vs wall time) | engine `max_duration` on `durationMs` only; the wall check in PAUSED / INTERRUPTED / restore only ends the measurement and adds no class |
| 17 | §3.3 "ACQUIRING without any fix: STOP -> IDLE"; §14.1 rule M2 | duplicate | rule M2 |
| 18 | §3.5 "crash loses at most the throttle window"; §6 "≤ 15 s / 250 m"; doc 04 §3 | target stated as guarantee | T5.1 |
| 19 | §3.5 Web Lock "STARTING to FINISHED"; §14.6; §14.1 rule I6 | release point unclear once a FINISHED record does not block START | lock held while a record is in STARTING…INTERRUPTED and during restore |
| 20 | §14.1 row "PAUSED, RESUMING, INTERRUPTED + SUSPEND_DETECTED" | garbled: no target for RESUMING; "no-op for PAUSED" | PAUSED: stay, set "rebase on RESUME"; RESUMING: `stopSource`, return to the origin state; INTERRUPTED: unchanged |
| 21 | §14.1 rows "SIGNAL LOSS under disabled" and "PAUSE under disabled" | pseudo-event and malformed row | profile guards (T6.2) |
| 22 | §14.1 rule I6 "small queue" | contradicts doc 02 §3.2 "one record" | owner decision (T5.4) |
| 23 | §14.3 user-event stamps mapped from JS to the native clock | cross-clock mapping risk | native stamps user commands (T6.4) |
| 24 | §14.7 "03 §9.3 item 6 … recorded in 3.6.1" | wrong reference: pause dilution of `gap_ratio` is not documented anywhere in doc 03 (3.6.1 lists limits 1–9, none is this one) | E1 removes the dilution (X8); otherwise doc 03 must document it |
| 25 | §8 P2 source-on set | lacks RESUMING | add |
| 26 | §9 M1 "11 states", M11 numeric-pair scan; §10 A7 | superseded by §14.9 and §14.4 | one test matrix |
| 27 | §12 and §13.1 decision lists | superseded | chapter 8 of this document |
| 28 | §14.8 | consistent with T1.9; "clean pause snapshot" confirmed as a bypass (D2) | keep |

### T7.2 Proposed normative sections of the unified document

1. Scope, sources, decisions in force (R1) and decision log
2. Architecture B: modules, ownership, purity rules
3. Profiles and the capability descriptor
4. States (12): source, engine, persistence per state
5. Events, stamping and the clock-domain contract (ClockPort, derived fix time, pair sampling, margins)
6. State table: one transition table with profile guards; everything else is InvalidTransition
7. Engine call order per transition (one table)
8. Interruption and recovery contract: evidence levels, controller gates, gate handling through `engineStatus`, rebase and its retry bound, safe default
9. Time model: the four time classes, maximum duration
10. Persistence contract: record schema and bounds, write triggers, acknowledgement, guarantee statement, deletion, maximum age
11. Resource ownership and release
12. Privacy and security invariants
13. Test matrix
14. Acceptance criteria
15. Dependencies and gates for GPS-04B, 05a, 05b, 06, 07, 08
16. Amendments to doc 03 §9.2, doc 02 §3.2 and doc 04; appendix with engine-verified facts

### T7.3 Contradictions with doc 03 §9.2 that need an explicit amendment at acceptance

| Rule | Current text | Needed amendment |
| --- | --- | --- |
| 1 | tick about every 1 s while measuring and before boundaries and the final snapshot | add: no tick before the first accepted fix; no ticks in PAUSED and INTERRUPTED |
| 2 | `startSegment` when a pause begins | with E1: `pauseSegment(state, now)` at PAUSE, `startSegment(state, now)` at RESUME |
| 3 | resume after signal loss, interruption, long pause, restore after interruption or loss | with E2: whenever `engineStatus` reports `awaiting_clock`; after every restore of an active record |
| 4 | "Always pass `acquiredMonotonicMs`" | a profile with evidence `none` passes none and never recovers; with `generation_bound` the value is a lower bound, not the actual acquisition time (needs the T1 ruling) |
| 5 | `markInterruption` once per interruption and "after every restore" | once per interruption: at INTERRUPTED entry while the engine is live; after a restore only when the record was stored in an active state (otherwise the count doubles, H1) |
| 7 | finish at `maxDurationMs` | name the clock (engine `durationMs`, pauses included) and the wall-based guard |
| 10 | an accepted fix at least every 20 s, also when stationary | a target, never assumed (doc 11 §14.7) |

Further edits in doc 03 that follow from E1–E3: 3.6 concept table (deliberate pause: `pausedDurationMs`), 3.6 rule 6 (open resume wait), 3.6.1 limits 4, 7 and 8, the 3.6.1 interruption row (`interruptedDurationMs` is 0 with `markInterruption(now, now)`), ch. 4 and ch. 6 (reason `unobserved_open`, field `pausedDurationMs`, `pauseSegment`, `engineStatus`), §9.3 (D-R3-1, D-R3-2, D-R3-4 closed). Chapter 7 (GPS-AD-05) is not edited.

---

## 8. Decisions for the owner

| ID | Decision | Recommendation | Residual risk |
| --- | --- | --- | --- |
| R1-D1 | Is a per-request monotonic bracket admissible acquisition evidence for the browser (separate decision beside the unchanged GPS-AD-05)? | Define the level `generation_bound`, keep it disabled; enable per browser only after GPS-08 verifies P-1 | when enabled: stale first position adds up to about 1 km per recovery as `good`; when not enabled: the browser path ends at the first gap, pause or hidden page |
| R1-D2 | Approve E1 (`pauseSegment`, `startSegment(state, requested)`, `pausedDurationMs`, `gap_ratio` on active time) | approve; prototype is additive (0 mismatches) | hard 20 s step; isolated fixes between pauses stay `degraded` (X4c) |
| R1-D3 | Approve E2 (`engineStatus`) | approve; accessor, not a snapshot field | none found |
| R1-D4 | Approve E3 (`unobserved_open`, `degraded`); closes D-R3-2 for open intervals | approve as a separate change | more trips become `degraded`; the 5 % rule still applies to closed single intervals |
| R1-D5 | INTERRUPTED declared to the engine at entry; no quality overlay anywhere | approve; amend §9.2 rule 5 | `interruptedDurationMs` stays 0; the span is a display value |
| R1-D6 | Persistence wording and limits (T5.2), minimised record (T5.3), one record vs queue | keep 15 s / 250 m as targets; add the acknowledgement watch; minimise | no recoverability guarantee; storage eviction unverified |
| R1-D7 | Amendments to doc 03 §9.2 (T7.3) | accept together with the unified document | – |
| R1-D8 | Controller constants: `maxBracketMs` 10 s, `suspendToleranceMs` 5 s, `wallToleranceMs` 1 s, `clockJitterMarginMs` 3 ms, `rebaseRetryMax` 2, drop-first-callback policy | provisional; calibrate in GPS-08 | wrong tolerance fails closed (measurement unusable), not open |
| R1-D9 | D-03 with the browser limitation stated | confirm or tie to R1-D1 | product expectation |

## 9. ASSUMED items = GPS-08 field verification list

1. P-1: no cached or OS "last known" position is delivered to a new request with `maximumAge: 0`; first-callback behaviour after a new request, per browser and OS.
2. Order and timing of watch updates versus callback delivery (V2 is unsafe if updates are acquired before the previous callback ran).
3. One-shot request rate, latency and battery cost; whether a parallel watch keeps positioning warm (V3).
4. Clock domain and accuracy of `position.timestamp` versus `Date.now()`; re-stamping of cached positions.
5. `performance.now()` during system suspend and page freeze; timer resolution of `performance.now()`.
6. Frequency and size of wall-clock adjustments on phones during a trip (each one over 2 ms + elapsed/10000 during a pause or loss costs a rebase and the class `incomplete`).
7. Update interval while stationary (a silent stationary stop is a signal loss).
8. Reliability of `visibilitychange`, `pagehide`, `freeze`; whether a write started at `hidden` completes.
9. IndexedDB durability mode, acknowledgement semantics, eviction rules, physical deletion.
10. Android elapsed-realtime acquisition timestamp per device and provider; iOS: absence of a monotonic acquisition time.
11. Backup and sync exposure of browser profile data.

---

## Appendix A. Experiment inventory

All under `$TMPDIR/gps04a-r1/`. Unchanged engine: `t1/a.ts`, `a2.ts` (A1–A7), `c.ts`, `d.ts` (C1–C6, D1–D4), `g.ts` (gate model, D1c), `h.ts` (H1, H2), `t5.ts` (restore probe). Prototype: `proto/patch.py` (applies appendix B to a temp copy), `proto/diff.ts` (differential fuzz), `proto/e1.ts` (X1–X9), `proto/t4.ts` (T4).

Differential fuzz (per sequence 80–400 operations: 62 % fixes with random speed, noise, accuracy, gaps of 0.2–81 s, jumps, wall steps, late or missing evidence; 24 % ticks; `startSegment()`; `markInterruption`; `resumeAfterInterruption` with correct and offset pairs; snapshot + restore, including a restore of a GPS-03 snapshot by the prototype):

```
E3=false sequences 4000, compared snapshots 963102, mismatches 0, pausedDurationMs non-zero 0
E3=true  sequences 4000, compared snapshots 963102, mismatches 0, pausedDurationMs non-zero 0
  snapshots that gained unobserved_open: 288925 (30.00 %), class better than GPS-03: 0, any other difference: 0
```

Locked suites against the prototype (gjs harness, both switch positions): `measurementEngine 97/97`, `measurementCoverage 356/356`, `measurementConfig 10/10`, `geodesy 69/69`.

Selected raw lines:

```
A3  first fix 20000 ms after request: ACCEPTED ; first fix 20001 ms after request: REJECTED rej[clock_skew:1] degraded
A3b same L, later wall timestamp: rej[out_of_order:1] ; same L, synthesized ts identical: rej[duplicate:1]
A5  raw timestamp + lower bound: gate=REFUSED ; synthesized, pair offset +32 ms: open ; +33 ms: REFUSED
C2  X=1000 m, dt=19000 ms: leak 1000 m ; d=7290 ... good [] gate=open
C4  step 40 ms: resume REFUSED ; 30 s of fresh fixes -> rej[clock_skew:30] incomplete ["clock_skew","clock_coverage_lost"]
C6  walking, suspend 90000 ms: unobserved chord 135 m ; total d=1188 m (3 s suspend: 1055 m)
D2  60 s of fixes without any evidence: d=6580 acc=680 ... good []   <-- 5 min outage leaves NO trace
H1  stored at entry: incomplete ["interrupted"] interruptionCount=1 ; second mark after restore: interruptionCount=2
H2  no ticks before the first accepted fix: dur=0 ; 1 Hz ticks from START: dur=40000
T5  required: distanceM, gapChordM, acceptedCount, rejectedCounts, gapCount, gapDurationMs, interruptionCount,
    interruptedDurationMs, durationMs, accuracyHistogram ; acceptedCount 1e9 distanceM 1e12: restore ok
```

## Appendix B. Prototype diff (temp copy only; not production code)

`E3_ENABLED` is a bundler constant used only to switch the new reason on and off for the measurements above. It is not part of the proposal.

`qualityModel.ts`:

```diff
@@ -16,6 +16,7 @@
   | 'clock_coverage_lost'
   | 'coverage_lost'
   | 'uncertain_motion'
+  | 'unobserved_open'
   | 'short_trip';
 
 export const MIN_ACCEPTED_FOR_QUALITY = 2;
@@ -30,6 +31,10 @@
   rejectedRatio: number;
   interruptionCount: number;
   durationMs: number;
+  // E1. durationMs without user pauses. Used for the unobserved time ratio.
+  activeDurationMs: number;
+  // E3. An unobserved interval is open or was closed only by a boundary, and no fix followed.
+  unobservedOpen: boolean;
   maxDurationMs: number;
   gapCount: number;
   gapDurationMs: number;
@@ -77,9 +82,12 @@
   if (input.gapCount > 0) {
     reasons.push('gaps');
   }
-  if (input.durationMs > 0 && input.gapDurationMs / input.durationMs > MAX_GAP_TIME_RATIO) {
+  if (input.activeDurationMs > 0 && input.gapDurationMs / input.activeDurationMs > MAX_GAP_TIME_RATIO) {
     reasons.push('gap_ratio');
   }
+  if (input.unobservedOpen) {
+    reasons.push('unobserved_open');
+  }
   if (input.rejectedRatio > MAX_REJECTED_RATIO) {
     reasons.push('rejected_ratio');
   }
@@ -118,6 +126,7 @@
     hasReason(reasons, 'rejected_ratio') ||
     hasReason(reasons, 'low_accuracy') ||
     hasReason(reasons, 'uncertain_motion') ||
+    hasReason(reasons, 'unobserved_open') ||
     hasReason(reasons, 'clock_skew');
   if (degraded) {
     return { quality: 'degraded', reasons };
```

`measurementEngine.ts`:

```diff
@@ -20,6 +20,9 @@
 } from './measurementConfig';
 import { classifyQuality, MeasurementQuality, QualityReason } from './qualityModel';
 
+// Prototype switch for E3 (set by the bundler). Not part of the proposed API.
+declare const E3_ENABLED: boolean;
+
 export type RejectReason =
   | 'invalid'
   | 'out_of_order'
@@ -132,6 +135,25 @@
   readonly observedMonotonicMs: number | null;
   readonly signalLost: boolean;
   readonly accuracyHistogram: number[];
+  // E1. Monotonic time of an open resume request: measuring was requested and no fix of the new
+  // segment is accepted yet. Null when no request is open. Never set before the first accepted fix
+  // of the measurement, because the initial wait is not measurement time.
+  readonly segmentRequestedMs: number | null;
+  // E1. Monotonic time when the open user pause began. Null when no pause is open.
+  readonly pauseOpenedMs: number | null;
+  // E1. Closed user pause time. Part of durationMs, never unobserved time.
+  readonly pausedDurationMs: number;
+  // E3. A boundary closed an unobserved interval that no fix has closed, and no fix is accepted since.
+  readonly unresolvedTail: boolean;
+}
+
+// E2. Read-only view of the resume gate. Memory only: never stored, no times, no coordinates.
+export type ResumeGate = 'open' | 'awaiting_clock' | 'clock_refused';
+export interface EngineStatus {
+  resumeGate: ResumeGate;
+  acquisitionEvidenceRequired: boolean;
+  awaitingSegmentStart: boolean;
+  resumeWaitOpen: boolean;
 }
 
 // Safe to store and show: contains no coordinates.
@@ -145,6 +167,8 @@
   interruptionCount: number;
   interruptedDurationMs: number;
   durationMs: number;
+  // E1. User pause time inside durationMs (closed pauses and the open one up to the observed time).
+  pausedDurationMs: number;
   isStationary: boolean;
   isSignalLost: boolean;
   accuracyHistogram: number[];
@@ -263,6 +287,10 @@
     observedMonotonicMs: null,
     signalLost: false,
     accuracyHistogram: createAccuracyHistogram(),
+    segmentRequestedMs: null,
+    pauseOpenedMs: null,
+    pausedDurationMs: 0,
+    unresolvedTail: false,
   };
 }
 
@@ -350,6 +378,8 @@
     durationMs: time.durationMs,
     observedMonotonicMs: time.observedMonotonicMs,
     signalLost: false,
+    unresolvedTail: false,
+    pauseOpenedMs: null,
   };
 }
 
@@ -506,7 +536,44 @@
   if (state.awaitingCoverage) {
     coverageLost = true;
   }
-  return { ...state, gapDurationMs: state.gapDurationMs + openMs, coverageLost };
+  return { ...state, gapDurationMs: state.gapDurationMs + openMs, coverageLost, unresolvedTail: true };
+}
+
+// E1. Time from an open resume request to untilMs. A wait up to signalLostAfterMs is normal
+// acquisition latency and is not accounted. A longer wait is unobserved time as a whole.
+function openRequestWaitMs(state: EngineState, untilMs: number | null): number {
+  if (state.segmentRequestedMs === null || untilMs === null) {
+    return 0;
+  }
+  const waitMs = untilMs - state.segmentRequestedMs;
+  if (waitMs <= state.config.signalLostAfterMs) {
+    return 0;
+  }
+  return waitMs;
+}
+
+// E1. A boundary ends an open resume wait without a fix. Its time is accounted here once.
+function settleOpenRequest(state: EngineState, untilMs: number | null): EngineState {
+  if (state.segmentRequestedMs === null) {
+    return state;
+  }
+  const waitMs = openRequestWaitMs(state, untilMs);
+  if (waitMs === 0) {
+    return { ...state, segmentRequestedMs: null };
+  }
+  return { ...state, segmentRequestedMs: null, gapDurationMs: state.gapDurationMs + waitMs, unresolvedTail: true };
+}
+
+// E1. Closes an open user pause at untilMs.
+function closePause(state: EngineState, untilMs: number | null): EngineState {
+  if (state.pauseOpenedMs === null) {
+    return state;
+  }
+  let addedMs = 0;
+  if (untilMs !== null && untilMs > state.pauseOpenedMs) {
+    addedMs = untilMs - state.pauseOpenedMs;
+  }
+  return { ...state, pauseOpenedMs: null, pausedDurationMs: state.pausedDurationMs + addedMs };
 }
 
 // Minimum movement that counts as real movement, accounting for both accuracy radii.
@@ -763,7 +830,15 @@
   const anchor = state.anchor;
   if (last === null || anchor === null || state.segmentBreak) {
     // A pause, an interruption or a restore separates the parts of a measurement.
-    return acceptAsNewSegment({ ...state, coverageReference: null }, fix);
+    const started = acceptAsNewSegment({ ...state, coverageReference: null, segmentRequestedMs: null }, fix);
+    // E1. The wait from the resume request to this fix is one unobserved interval when it is
+    // longer than signalLostAfterMs. No gap is counted: there is no displacement evidence across
+    // a boundary. The boundary also resets the coverage chain, so coverageLost is not changed here.
+    const waitMs = openRequestWaitMs(prior, fix.monotonicMs);
+    if (waitMs > 0) {
+      return { ...started, gapDurationMs: prior.gapDurationMs + waitMs, awaitingCoverage: true };
+    }
+    return started;
   }
   const next = acceptContinuation(state, fix, last, anchor);
   if (next.last === last) {
@@ -794,7 +869,7 @@
     openUntilMs = fromMs;
   }
   return {
-    ...discardPending(settleOpenSignalLoss(state, openUntilMs)),
+    ...discardPending(closePause(settleOpenRequest(settleOpenSignalLoss(state, openUntilMs), openUntilMs), openUntilMs)),
     segmentBreak: true,
     interruptionEndMs: Math.max(previousEndMs, toMs),
     interruptionEndTimestampMs: null,
@@ -846,8 +921,74 @@
 }
 
 // Requests a new segment, for example after a resume. The next accepted fix adds no distance.
-export function startSegment(state: EngineState): EngineState {
-  return { ...discardPending(settleOpenSignalLoss(state, state.observedMonotonicMs)), segmentBreak: true };
+// E1. Declares the start of a user pause at pausedMonotonicMs. Ticks first, so a signal loss that
+// is open at the pause is detected and settled up to the pause. An invalid time gives the GPS-03
+// boundary without pause accounting.
+export function pauseSegment(state: EngineState, pausedMonotonicMs: number): EngineState {
+  if (!isFiniteNumber(pausedMonotonicMs) || pausedMonotonicMs < 0) {
+    return startSegment(state);
+  }
+  if (state.observedMonotonicMs !== null && pausedMonotonicMs < state.observedMonotonicMs) {
+    return startSegment(state);
+  }
+  const paused = startSegment(tick(state, pausedMonotonicMs));
+  if (paused.pauseOpenedMs !== null || paused.acceptedCount === 0) {
+    return paused;
+  }
+  return { ...paused, pauseOpenedMs: pausedMonotonicMs };
+}
+
+// E1. Without requestedMonotonicMs the call is the GPS-03 boundary, unchanged.
+// With it, the call declares that measuring was requested again at that monotonic time (RESUME).
+export function startSegment(state: EngineState, requestedMonotonicMs?: number): EngineState {
+  const boundary: EngineState = {
+    ...discardPending(settleOpenSignalLoss(state, state.observedMonotonicMs)),
+    segmentBreak: true,
+  };
+  if (requestedMonotonicMs === undefined) {
+    // A pause begins. An open resume wait ends here without a fix.
+    return settleOpenRequest(boundary, boundary.observedMonotonicMs);
+  }
+  if (!isFiniteNumber(requestedMonotonicMs) || requestedMonotonicMs < 0) {
+    return boundary;
+  }
+  if (boundary.observedMonotonicMs !== null && requestedMonotonicMs < boundary.observedMonotonicMs) {
+    return boundary;
+  }
+  if (boundary.interruptionEndMs !== null && requestedMonotonicMs < boundary.interruptionEndMs) {
+    return boundary;
+  }
+  if (boundary.acceptedCount === 0) {
+    // Initial wait for the first fix of the measurement: not measurement time, nothing is recorded.
+    return boundary;
+  }
+  const time = advanceTime(boundary, requestedMonotonicMs);
+  const resumed = closePause({ ...boundary, durationMs: time.durationMs, observedMonotonicMs: time.observedMonotonicMs },
+    requestedMonotonicMs);
+  let segmentRequestedMs = resumed.segmentRequestedMs;
+  if (segmentRequestedMs === null) {
+    segmentRequestedMs = requestedMonotonicMs;
+  }
+  // The request time is also the floor for the receipt and the acquisition of the next fix, and
+  // the reference for the next signal loss (existing interruptionEndMs rules).
+  return { ...resumed, segmentRequestedMs, interruptionEndMs: requestedMonotonicMs };
+}
+
+// E2. Tells the caller whether fixes can be accepted. Contains no coordinates and no times.
+export function engineStatus(state: EngineState): EngineStatus {
+  let resumeGate: ResumeGate = 'open';
+  if (state.awaitingResumeClock) {
+    resumeGate = 'awaiting_clock';
+    if (state.resumeClockRefused) {
+      resumeGate = 'clock_refused';
+    }
+  }
+  return {
+    resumeGate,
+    acquisitionEvidenceRequired: state.interruptionEndTimestampMs !== null,
+    awaitingSegmentStart: state.last === null || state.anchor === null || state.segmentBreak,
+    resumeWaitOpen: state.segmentRequestedMs !== null,
+  };
 }
 
 // Advances the time without a fix. Used to detect a signal loss and to keep the duration up to date.
@@ -924,7 +1065,15 @@
   const distanceM = Math.round(state.distanceM);
   // A signal loss that is still open has no closing fix yet. Its time is unobserved time.
   const openMs = openUnobservedMs(state, state.observedMonotonicMs);
-  const gapDurationMs = state.gapDurationMs + openMs;
+  // E1. An open resume wait is reported like an open signal loss, but it never extends the
+  // coverage chain: a boundary lies between it and the previous unobserved interval.
+  const openWaitMs = openRequestWaitMs(state, state.observedMonotonicMs);
+  const gapDurationMs = state.gapDurationMs + openMs + openWaitMs;
+  let pausedDurationMs = state.pausedDurationMs;
+  if (state.pauseOpenedMs !== null && state.observedMonotonicMs !== null &&
+      state.observedMonotonicMs > state.pauseOpenedMs) {
+    pausedDurationMs += state.observedMonotonicMs - state.pauseOpenedMs;
+  }
   let coverageLost = state.coverageLost;
   if (openMs > 0 && state.awaitingCoverage) {
     coverageLost = true;
@@ -934,6 +1083,8 @@
     rejectedRatio: rejectedRatio(state.rejectedCounts, state.acceptedCount),
     interruptionCount: state.interruptionCount,
     durationMs,
+    activeDurationMs: durationMs - Math.round(pausedDurationMs),
+    unobservedOpen: E3_ENABLED && (openMs > 0 || openWaitMs > 0 || state.unresolvedTail),
     maxDurationMs: state.config.maxDurationMs,
     gapCount: state.gapCount,
     gapDurationMs,
@@ -957,6 +1108,7 @@
     interruptionCount: state.interruptionCount,
     interruptedDurationMs: Math.round(state.interruptedDurationMs),
     durationMs,
+    pausedDurationMs: Math.round(pausedDurationMs),
     isStationary: isStationary(state),
     isSignalLost: state.signalLost,
     accuracyHistogram: copyAccuracyHistogram(state.accuracyHistogram),
@@ -1036,6 +1188,16 @@
     histogram[index] = value;
   }
 
+  // E1. Optional field: snapshots stored before E1 do not have it.
+  let pausedDurationMs = 0;
+  if (source.pausedDurationMs !== undefined) {
+    const stored = readNonNegativeNumber(source, 'pausedDurationMs');
+    if (stored === null) {
+      return { ok: false, code: 'invalid_snapshot' };
+    }
+    pausedDurationMs = stored;
+  }
+
   // An interrupted or signal-lost measurement must wait for a trusted resume clock.
   const needsResumeClock = interruptionCount > 0 || source.isSignalLost === true;
   let interruptionEndMs: number | null = null;
@@ -1062,6 +1224,8 @@
       clockCoverageLost: Array.isArray(source.qualityReasons) && source.qualityReasons.includes('clock_coverage_lost'),
       clockFaultSeen: Array.isArray(source.qualityReasons) && source.qualityReasons.includes('clock_skew'),
       coverageLost: Array.isArray(source.qualityReasons) && source.qualityReasons.includes('coverage_lost'),
+      unresolvedTail: Array.isArray(source.qualityReasons) && source.qualityReasons.includes('unobserved_open'),
+      pausedDurationMs,
       awaitingResumeClock: needsResumeClock,
       interruptionEndMs,
     },
```
