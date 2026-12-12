# GPS-04A – Measurement lifecycle: architecture and integration contract

Base: `wip/gps-engine` @ 34300ec (GPS-03 FINAL). Design only: no production code and no engine change are part of GPS-04A.
This document is the single normative GPS-04A design. Evidence, experiment data and the prototype diff are in `docs/gps/12-gps-04a-r1-analysis.md` (doc 12), which is cited by section and experiment ID and is not repeated here.

## 1. Scope, status and binding decisions

### 1.1 Status

- Normative for GPS-04B (state machine and controller with fakes), GPS-05a/05b (location providers), GPS-06 (sync), GPS-07 (UI) and GPS-08 (field verification).
- Every rule uses MUST, MUST NOT, SHOULD or MAY. The traceability table of §14.5 links every rule to a test ID or states why it is not testable in GPS-04B.
- **GPS-04A is COMPLETE (GPS-04A-CLOSE, 12.12.2026).** Owner decisions are recorded in §18.1; they override the DECISION REQUIRED wording elsewhere in this document. Items not listed there keep the safe default of §18.
- Engine changes GPS-03-E1, E2 and E3 are APPROVED, NOT IMPLEMENTED (§13). Starting the implementation needs a separate owner permission.

### 1.2 Binding owner decisions (R1)

1. Architecture B: a pure reducer and a separate impure controller. No XState, no new dependency.
2. The measurement engine is the only authority for distance, measured time and quality. The state machine, the controller, the record and the UI MUST NOT compute, add, remove or override a quality class or reason.
3. GPS-AD-05 (doc 03 ch. 7) is unchanged. Wall-clock-derived evidence alone never proves freshness.
4. No raw coordinates are persisted or sent; no new persistent storage mechanism.
5. No measurement-time counter in the state machine. D-R3-1 is solved in the engine by GPS-03-E1. Recovery with request-bracket evidence is defined but disabled by default (§8.5).
6. GPS-03-E1, E2 and E3 are planned engine changes, each separately approved (§13).
7. Two source profiles share one capability contract: A Browser/PWA, B Native. Capacitor is evaluated as a future option only (§3.5).

### 1.3 Engine feature modes

The design runs in two modes. The controller reads a constant `engineFeatures = { e1, e2, e3 }` set at build time to match the engine version.

| Mode | Engine | Effect on the lifecycle |
| --- | --- | --- |
| Target | E1, E2 and E3 approved and implemented | recovery is possible for profiles with acquisition evidence (§3.3) |
| Baseline | unchanged GPS-03 engine (532/532 tests) | no recovery for any profile: no PAUSE, a signal loss over `signalLostAfterMs` or any interruption ends measuring (§8.5) |

Mixed states (for example E2 without E1) follow the capability rules of §3.3. Every place where the modes differ is marked "Target" and "Baseline".

### 1.4 Evidence legend

- **[V]** VERIFIED: shown by an experiment in doc 12 (non-authoritative gjs harness, doc 12 §0) or by specification text cited in doc 02 §2.1.
- **[A]** ASSUMED: platform behaviour not verified. Every [A] item maps to a GPS-08 field item F-1 … F-11 (§16.2).
- Identifiers from doc 12: experiments A1–A7, C1–C6, D1–D4, H1, H2, X1–X9; engine rules E-1 … E-11 (doc 12 T1.1); controller rules CR-1 … CR-9 (doc 12 T1.4); premise P-1 (doc 12 T1.3). Identifiers defined here: rows R01–R58 and precedence rules PR-1 … PR-4 (§6), call steps CS1–CS13 (§7), gates G1–G7 (§8.1), tests L-, G-, E1-, E2-, E3- (§14), acceptance criteria A1–A11 (§15, always cited as "criterion An").

### 1.5 Sources

doc 02 §2.1–2.3, §3.1–3.2; doc 03 ch. 3.6, 7, 8, 9.2, 9.3; doc 04 §3, §5; doc 05 T1, T22, T23; doc 07 S15–S19; doc 12 (all chapters); `measurementEngine.ts` at 34300ec.

## 2. Architecture B

### 2.1 Modules (`features/measurement/`)

| Module | Phase | Responsibility |
| --- | --- | --- |
| `lifecycle/tripStateMachine.ts` | GPS-04B | pure `transition(session, event) → { session, effects }`; calls the pure engine functions; reducer gate G6 (§8.1); no I/O |
| `lifecycle/measurementRecord.ts` | GPS-04B | `MeasurementRecord` type, `toRecord(session)`, schema guard (§10.5) |
| `lifecycle/measurementController.ts` | GPS-04B (fakes), GPS-05 (real ports) | event queue, stamping (§5.2), controller fix gates G1–G5 and G7 (§8.1), effect runner, timers, ports |
| `location/*Provider.ts` | GPS-05a / 05b | implements `LocationProvider` (§3.1) |
| UI | GPS-07 | reads `MeasurementView`, sends user events only |
| Sync | GPS-06 | sends a REVIEWED record summary |

`Session` (memory only) = `{ lifecycle, phase, interruptionReason, endReason, engine: EngineState | null, generation, marks, record }`. `marks` holds lifecycle stamps only (start stamp, resume stamp, last accepted receipt, floor, `rebaseCount`, `rebaseOnResume`). `MeasurementRecord` (persisted) is derived from `Session` by the pure `toRecord`.

### 2.2 Purity and ownership rules

- The reducer MUST NOT read clocks, timers, storage, network or platform APIs (lint and grep gate, criterion A3).
- Engine functions are pure and are called only inside the reducer. `EngineState` never leaves the reducer's `Session`.
- The controller owns the provider, the tick timer, the Web Lock, the Wake Lock, persistence and sync; it is the only owner of the Wake Lock (the provider never requests or releases it). It runs effects after the reducer has committed and feeds their results back as events.
- One controller, one FIFO queue; each event runs to completion before the next.

### 2.3 Effects and outputs

Effects: `startSource(gen)`, `stopSource(gen)`, `reRequest(gen)`, `persist(record)`, `deleteRecord(id)`, `releaseLock()`, `notify(code)`, `enqueueSync(id)`. When the controller executes `startSource(gen)` it also starts the tick timer (profile A) and requests the screen Wake Lock when `cap.wakeLock`; when it executes `stopSource(gen)` it stops the timer and releases the Wake Lock. Wake Lock and timer therefore exist exactly while a source is starting or running (RO-2, RO-4). "Stop all" in R43 and R44 means: `stopSource(gen)` when a source is starting or running, and discard the engine. The Web Lock is acquired by the controller before START is dispatched, and before APP_RESTORED only for a record stored in an active state (result in the event, RO-3).

Notify codes (closed set): the fatal source codes `permission_denied`, `unsupported`, `insecure_context`, `source_stopped`; `buffer_overflow`; `not_visible`; `lock_held`; `record_limit`; `hidden_before_start`; `acquire_slow`; `no_fix`; `source_timeout`; `signal_lost`; `clock_rebased`; `interrupted` (with the reason); `finished`; `persist_stalled`; `record_invalid`; `record_old`; `record_changed`; `invalid_correction`. A notification carries the code and, for `interrupted`, the reason, nothing else.

`MeasurementView` = `{ lifecycle, interruptionReason, distanceM, durationMs, quality, qualityReasons, gapDurationMs, gapCount, gapChordM, pausedDurationMs (E1), interruptedSpanMs, messages[] }`. Quality fields are copied from the engine snapshot unchanged. The signal indicator comes from the lifecycle state SIGNAL_LOST, never from `snapshot.isSignalLost`, which is true during PAUSED and INTERRUPTED (Appendix A). `interruptedSpanMs` is a lifecycle display value (§9), never stored, never sent.

Sync payload (GPS-06, only from REVIEWED): `{ client_measurement_id, distance_m, corrected_distance_m?, quality, started_at, ended_at }`, times at minute precision. No gap fields, reasons or coordinates (doc 02 §3.1).

Future features (not implemented): Omat reitit / reittiyhdistelmät and Työtila MAY host the control; the machine produces one measured total, stays one active measurement per device and is only user-started. A saved route is never merged into `distanceM`.

## 3. Source profiles and capability contract

### 3.1 Provider interface

```ts
type EvidenceLevel = 'native_monotonic' | 'request_bracket' | 'none';
type SourceError = 'permission_denied' | 'position_unavailable' | 'timeout' | 'unsupported'
                 | 'insecure_context' | 'source_stopped' | 'buffer_overflow';
interface ProfileDescriptor {          // constant per provider instance
  profile: 'browser' | 'native';
  evidence: EvidenceLevel;             // level the provider attests on every fix
  measuresWhenHidden: boolean;
  tickOrigin: 'js_timer' | 'provider';
  maxBufferedFixes: number;            // 0 for the browser
  needsScreenWakeLock: boolean;
}
interface ClockPort { now(): { monotonicMs: number; wallMs: number }; }
interface ProviderFix {                // memory only
  generation: number; latitudeDeg: number; longitudeDeg: number; accuracyM: number;
  receivedMonotonicMs: number; receivedWallMs: number;
  acquiredMonotonicMs: number | null;  // null if and only if evidence is 'none'
  evidence: EvidenceLevel;
  positionTimestampMs: number | null;  // rejection gate G4 only, never an engine input
}
interface LocationProvider {
  readonly descriptor: ProfileDescriptor;
  start(generation: number, sink: ProviderSink): void;
  stop(generation: number): void;      // idempotent, safe for unknown generations
  reRequest(generation: number): void; // request_bracket: cancel and issue a new request
  dispose(): void;
}
interface ProviderSink {
  started(gen: number): void; startFailed(gen: number, code: SourceError): void;
  fix(fix: ProviderFix): void; error(gen: number, code: SourceError): void;
  tick?(gen: number, stamp: { monotonicMs: number; wallMs: number }): void;
}
```

Provider rules:

- PV-1 `started(gen)` MUST precede every `fix(gen)` and every transient `error(gen)`. Profile A has no start callback: the browser provider MUST emit `started(gen)` immediately before it delivers the first callback of generation gen that is not `permission_denied`; a `permission_denied` callback before that is reported as `startFailed(gen, permission_denied)`. Profile A therefore stays in STARTING or RESUMING until the first callback (bounded by R54, R56, R57). Profile B emits `started(gen)` when the native session runs. `stop(gen)` before `started(gen)` MUST cancel the pending start. A provider that stops delivering after an error MUST report `source_stopped`.
- PV-2 `fix.acquiredMonotonicMs` MUST be on the same monotonic clock as `receivedMonotonicMs`.
- PV-3 A provider MUST NOT log, store or forward coordinates; errors carry codes only.
- PV-4 Error classes: `position_unavailable`, `timeout`, `buffer_overflow` are transient; all other codes are fatal.

The identifier `request_bracket` is the level that doc 12 T6.1 calls `generation_bound`. It means one request per fix (doc 12 T1.3); a single bound per watch generation is NOT POSSIBLE (doc 12 T1.2, T1-F1) [V].

### 3.2 Evidence levels

| Level | `acquiredMonotonicMs` | Status |
| --- | --- | --- |
| `none` | never passed | default for profile A and for iOS |
| `request_bracket` | monotonic time when the controller issued the request answered by this fix (lower bound) | DISABLED until R1-D1 and GPS-08 F-1…F-6 (§8.5); browser and iOS only |
| `native_monotonic` | platform monotonic acquisition time on the native clock | Android native after GPS-08 F-10 [A] |

The effective level is `none` when the configured level is not enabled for this browser or device, or when the timer resolution check fails (§5.3 CK-8).

### 3.3 Effective capabilities

The reducer derives capabilities with one pure function from the effective evidence level and `engineFeatures`. There is no second reducer.

| Capability | Rule | Effect when false |
| --- | --- | --- |
| `cap.lossRecovery` | evidence ≠ `none` AND E2 | a loss tick ends measuring: INTERRUPTED(no_acquisition_evidence) (R16) |
| `cap.pause` | evidence ≠ `none` AND E1 AND E2 | PAUSE is an InvalidTransition and is not offered in the UI |
| `cap.interruptRecovery` | evidence ≠ `none` AND E1 AND E2 | RESUME from INTERRUPTED is an InvalidTransition and is not offered |
| `cap.hiddenInterrupts` | NOT `measuresWhenHidden` | PAGE_HIDDEN and FROZEN are no-ops in source-on states |
| `cap.wakeLock` | `needsScreenWakeLock` | the controller requests no Wake Lock |

Rationale: without E2 the controller can learn a refused resume pair only by copying the engine rule or inferring it from counters, which duplicates engine logic (doc 12 T3.1, T7.1 row 14). Without E1 the wait after RESUME is not accounted (D-R3-1, doc 12 X1b) and no engine floor exists after a pause under 20 s (doc 12 A6, X7). Recovery is therefore never enabled without them.

### 3.4 Profile table

| Row | A. Browser / PWA (GPS-05a) | B. Native (GPS-05b, future) |
| --- | --- | --- |
| Evidence level | `none`; `request_bracket` only after R1-D1 and GPS-08 | Android `native_monotonic` after GPS-08 F-10 [A]; iOS `none` (or `request_bracket` under the same decision as the browser) |
| Timestamp origin | `position.timestamp` = acquisition time per W3C §8.2 [V by citation]; its clock relative to `Date.now()` [A F-4]; used only by gate G4 | Android elapsed-realtime acquisition time [A F-10]; iOS wall-clock timestamp only [A]; platform GNSS time never passed |
| Background | none: updates only for a visible, fully active document [V] | foreground service / background location mode [A] |
| Screen lock, app hidden | INTERRUPTED(hidden) | continues |
| Suspend | page frozen without events; `performance.now()` during sleep [A F-5]; detector CK-6 | native clock includes sleep [A F-10]; OS may delay updates [A F-7] |
| Permissions | prompt at START; secure context required [V]; revocation as `permission_denied` | while-in-use location, notification (Android 13+), foreground-service type; never "always" |
| Event buffering | none | bounded `maxBufferedFixes` = 30, memory only, oldest dropped with `buffer_overflow`, watchdog (§11) |
| Tick origin | JS timer, 1 s, only while the source runs | provider (native timer) |
| User-event stamps | ClockPort in the callback turn | native layer answers each command with a native stamp (no cross-clock mapping) |
| Recovery | none by default; with `request_bracket`: §8.5 variant | Android with E1+E2: pause, loss and interruption recovery; iOS as browser |
| Resource release | `stop(gen)`: cancel the request or `clearWatch`, clear the watch id and provider timers; idempotent (Wake Lock and tick timer belong to the controller, §2.3) | `stop(gen)`: stop updates and the foreground service, remove the notification, clear the buffer; idempotent; native watchdog |
| Errors | `permission_denied`, `position_unavailable`, `timeout`, `unsupported`, `insecure_context`, `source_stopped` | the same, plus `buffer_overflow` |

### 3.5 Capacitor (future option only)

Nothing is installed or implemented. Before any implementation the owner decides D-02, D-04, D-05, D-13, the iOS evidence level, buffer size and overflow rule, backup exclusion and the GPS-08 protocol. Requirements known now (doc 12 T6.4): an own thin plugin (`@capacitor/geolocation` has no background location, doc 02 §2.3); Android foreground service of type location; native ownership of the clock, ticks, fix stamps and user-command stamps; a bounded in-memory buffer with a watchdog; app data excluded from cloud backup; mock-location flag handling (doc 05 T1, see §18 open item O-1). Risks: per-device acquisition timestamps [A]; no monotonic acquisition time on iOS; OS power management; a frozen WebView with a running native source; two native code bases; a new dependency needing its own decision.

## 4. States

There are 12 states. ACQUIRING has two phases, so this table, the transition table and the test matrix use 13 state rows.

| State | Meaning | Source | Engine | Persisted lifecycle |
| --- | --- | --- | --- | --- |
| IDLE | no record in the active slot | off | none | – |
| STARTING | START accepted; provider start, permission prompt or (profile A) first callback pending | starting | none | not stored |
| ACQUIRING(initial) | source runs; no fix of the measurement accepted yet | on | none (a fresh engine per callback, §7 CS2) | not stored |
| ACQUIRING(segment) | after RESUME: waiting for the first accepted fix of the new segment | on | live | ACQUIRING |
| MEASURING | accepted fixes arriving | on | live | MEASURING |
| SIGNAL_LOST | engine reports a signal loss; recovery in progress (`cap.lossRecovery` only) | on | live | SIGNAL_LOST |
| PAUSED | user pause (`cap.pause` only) | off | live (memory) | PAUSED |
| RESUMING | RESUME accepted; source starting; `origin` ∈ {PAUSED, INTERRUPTED} | starting | unchanged | the origin state |
| INTERRUPTED(reason) | measuring stopped by the system; interruption declared to the engine at entry | off | discarded; stored snapshot | INTERRUPTED |
| FINISHED(endReason) | stopped; final snapshot; awaits review | off | discarded | FINISHED |
| REVIEWED(sync) | accepted or corrected; `sync` ∈ {pending, sending, retry_wait, conflict} | off | none | REVIEWED |
| SAVED | server acknowledged; terminal; record deleted | off | none | deleted |
| CANCELLED | discarded by the user or session loss; terminal; record deleted | off | none | deleted |

- ST-1 A record is created at the first accepted fix (R07). STARTING and ACQUIRING(initial) store nothing, so no FINISHED record with `acceptedCount` = 0 can exist (the former rule "STOP without any fix deletes the attempt" is structural).
- ST-2 GPS-04B implements ONE record: `Session` holds one record, IDLE means that no record is stored, and a FINISHED or REVIEWED record keeps the session in that state until SAVED or CANCELLED (then IDLE, N-1). R49 loads a closed record into the session from IDLE at app start. The queue variant of §10.8 is implemented only if R1-D6 decides it; it then adds a list of closed records, each driven by the same reducer, and IDLE then means that no record is active. FINISHED, REVIEWED, SAVED and CANCELLED leave the active slot; the slot is IDLE afterwards. The lifecycle table (§6) is per record.
- ST-3 End reasons: `user_stop`, `max_duration`, `max_duration_wall`. Interruption reasons: §8.4. Both are lifecycle fields; neither is a quality reason.

## 5. Events, stamping and the clock-domain contract

### 5.1 Events

| Group | Events |
| --- | --- |
| User | START(env), PAUSE, RESUME(env), STOP, ACCEPT, CORRECT(m), CANCEL |
| Session | LOGOUT_CONFIRMED, SESSION_LOST |
| Provider | SOURCE_STARTED(gen), SOURCE_START_FAILED(gen, code), SOURCE_ERROR(gen, code), FIX(gen, fix), TICK(gen) |
| Platform | PAGE_HIDDEN, PAGE_VISIBLE, FROZEN, SUSPEND_DETECTED, APP_RESTORED(record, env) |
| Sync (GPS-06) | SYNC_OK, SYNC_RETRYABLE, SYNC_CONFLICT, SYNC_TIMER |

The UI sends CANCEL and LOGOUT_CONFIRMED only after the user has confirmed them. `env` is attached only to START, RESUME and APP_RESTORED and carries the controller checks: secure context, provider supported, Web Lock acquired, permission state, document visible and the stored-record count of §10.8. Every event carries a stamp `t = { monotonicMs, wallMs }` taken per SO-1.

### 5.2 Stamping and ordering

- SO-1 Every event MUST be stamped at enqueue: in the same JS turn as the platform callback (profile A), or by the native clock (profile B). On profile B this covers every event: ticks, fixes and provider events at origin; user commands, platform events, sync events and SESSION_LOST through the native stamp round trip of CK-5.
- SO-2 Events MUST be processed in FIFO order, which equals stamp order. A fix cannot carry an earlier stamp than a processed tick; an earlier-stamped fix after a tick would be rejected `out_of_order` (Appendix A) [V].
- SO-3 Provider events (SOURCE_STARTED, SOURCE_START_FAILED, SOURCE_ERROR, FIX, TICK) whose generation is not the current one, FIX in a state other than ACQUIRING, MEASURING and SIGNAL_LOST, and TICK in a state without a starting or running source (STARTING, ACQUIRING, MEASURING, SIGNAL_LOST, RESUMING), MUST be dropped when the event is dequeued, using the state at that moment and not at enqueue, before the reducer runs, and counted as `dropped_stale` (gate G1). A stale SOURCE_STARTED also makes the controller emit `stopSource(gen)` again.

### 5.3 Clock-domain contract

- CK-1 `ClockPort.now()` MUST read the monotonic clock and then the wall clock in one synchronous statement. It is the only time source of the controller. Profile A: `performance.now()`, `Date.now()`. Profile B: one native clock for monotonic time (Android elapsed realtime [A F-10]) and its wall time.
- CK-2 One wall clock: every `timestampMs` passed to the engine, for a fix or a trusted pair, MUST come from ClockPort stamps. A fix time is derived as `timestampMs = t.wallMs − (t.monotonicMs − a)`, where `t` is the receipt stamp and `a` is `acquiredMonotonicMs`, or the receipt monotonic time when evidence is `none`. `position.timestamp` and platform GNSS time MUST NOT be passed to the engine. Reason: the resume pair is compared with the last fix through its acquisition time with a tolerance of 2 ms + elapsed/10 000; a raw timestamp with a lower bound is REFUSED at the next resume (doc 12 A5, T1.1 consequence 2) [V].
- CK-3 A trusted pair is the stamp of the event being processed, used without arithmetic.
- CK-4 `request_bracket`: a request MUST be issued at least `clockJitterMarginMs` (3 ms) after the latest pair; the lower bound `L` is never raised, the request is delayed (doc 12 CR-3, A5) [V].
- CK-5 Profile B: user commands are stamped by the native layer (the controller sends the command, the native side answers with the stamp). JS MUST NOT map JS stamps to the native clock.
- CK-6 Clock and suspend detector: for each stamped event the controller compares with the previous stamp; when `|Δwall − Δmono| > suspendToleranceMs` (5 s) it enqueues SUSPEND_DETECTED with the same stamp ahead of the event. The detector does not need to catch steps under 5 s: those are harmless for distance or bounded by `suspendToleranceMs` × speed (doc 12 T1.7 rows "+1 s", "3 s") [V engine; A F-5, F-6 platform].
- CK-7 Profile A visibility: `visibilitychange → hidden` and `pagehide` give PAGE_HIDDEN; `freeze` gives FROZEN; `visibilitychange → visible` and `pageshow` give PAGE_VISIBLE (the session survives a bfcache restore and is already INTERRUPTED(hidden)). On every TICK, FIX and PAGE_VISIBLE the controller reads `document.visibilityState` and enqueues PAGE_HIDDEN first when hidden. Reliability of these events is [A F-8].
- CK-8 Timer resolution: at START the controller measures the smallest positive step of ClockPort monotonic time. When it is coarser than 1 ms, the effective evidence level is `none` (E-11 tolerance is 2 ms + elapsed/10 000, doc 12 T1.4) [A F-5].
- CK-9 Wall time is used only for minute-precision stored and displayed times, the wall guard for maximum duration (§9), the downtime display after restore and gate G4. It MUST NOT be used for distance, engine duration or acquisition evidence (GPS-AD-05).

## 6. Lifecycle transition table

### 6.1 Notation and row selection

`t` = event stamp; `r` = resume stamp stored at RESUME; `cap.*` = §3.3; GP = gate procedure (§8.2); wall guard = `t.wallMs − startedAtWall ≥ maxDurationMs` (§9).

- EP (interruption entry, to INTERRUPTED(reason)): CS9 engine calls; `stopSource(gen)`; `persist` the INTERRUPTED record; `notify(interrupted)`. The Web Lock stays held because the record is still active.
- SP (stop procedure, to FINISHED(endReason)): CS12 engine calls; `stopSource(gen)` when a source is starting or running; `persist` the FINISHED record and wait for its acknowledgement (§10.2); `releaseLock` when held; `notify(finished)`.

Row selection: rows for the same state and event are evaluated in ID order unless PR-1 … PR-4 say otherwise; the first row whose guard holds applies. A row marked "fall-through" applies when no other row for that state and event applies. Every (state, event) pair without an applicable row is an InvalidTransition: no state change, no effects, counted. SO-3 drops and controller gate drops (§8.1) never reach the table.

- PR-1 TICK, and the tick of CS3, in ACQUIRING(segment), MEASURING, SIGNAL_LOST: R17, then R16 or R15 (GP inside R15 may end in R19), then R18, then R14 (fall-through). After R15 or R14 a FIX continues with PR-4; after any other row the fix is not fed.
- PR-2 R33 is evaluated before R26, R31, R34, R35 and R36.
- PR-3 TICK in STARTING: R56, R54, R58 (fall-through). TICK in RESUMING: R57, R54, R58. TICK in ACQUIRING(initial): R10, R09, R52 (fall-through).
- PR-4 FIX in ACQUIRING(segment), MEASURING, SIGNAL_LOST after PR-1, in the order of CS3: R53 (G6), then R55 (missing evidence), then R13 (fall-through: the fix is fed).

### 6.2 Table

| ID | From | Event | Guard | To | Effects / engine |
| --- | --- | --- | --- | --- | --- |
| R01 | IDLE | START | secure context, supported, lock acquired, record limit of §10.8 not reached | STARTING | gen+1; new `clientMeasurementId` (UUID v4); `startSource(gen)` (with timer and Wake Lock, §2.3) |
| R02 | IDLE | START | any check fails | IDLE | `releaseLock` if acquired; `notify(insecure_context | unsupported | lock_held | record_limit)` |
| R03 | STARTING | SOURCE_STARTED(gen) | – | ACQUIRING(initial) | none; no engine, no record |
| R04 | STARTING | SOURCE_START_FAILED, SOURCE_ERROR(fatal) | – | IDLE | `stopSource(gen)`; `releaseLock`; `notify(code)` |
| R05 | STARTING | STOP, CANCEL | – | IDLE | `stopSource(gen)`; `releaseLock` |
| R06 | STARTING | PAGE_HIDDEN, FROZEN | `cap.hiddenInterrupts` | IDLE | `stopSource(gen)`; `releaseLock`; `notify(hidden_before_start)` |
| R07 | ACQUIRING(initial) | FIX | a fresh engine accepts it (CS2) | MEASURING | engine := that engine; `startedAt` := fix time; `persist` (record created) |
| R08 | ACQUIRING(initial) | FIX | the fresh engine does not accept it | ACQUIRING(initial) | discard the fresh engine |
| R09 | ACQUIRING(initial) | TICK | `acquireTimeoutMs` (60 s) since the START stamp reached and not yet notified | ACQUIRING(initial) | `notify(acquire_slow)` |
| R10 | ACQUIRING(initial) | TICK | `sourceOnTimeoutMs` (10 min) since the START stamp | IDLE | `stopSource(gen)`; `releaseLock`; `notify(no_fix)` |
| R11 | ACQUIRING(initial) | STOP, CANCEL, SOURCE_ERROR(fatal), PAGE_HIDDEN or FROZEN with `cap.hiddenInterrupts` | – | IDLE | as R10; `notify(no_fix)` or `notify(code)` |
| R12 | ACQUIRING(initial) | SUSPEND_DETECTED | – | ACQUIRING(initial) | none (no engine exists) |
| R13 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | FIX | fall-through (PR-4) | MEASURING when `acceptedCount` grew, else unchanged | CS3; `persist` per §10.2 |
| R14 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | TICK | fall-through (PR-1) | unchanged | GP (CS4); no other effect |
| R15 | MEASURING | TICK (or the tick of CS3) | snapshot `isSignalLost` after the tick; `cap.lossRecovery` | SIGNAL_LOST | CS7 Target; `notify(signal_lost)`; `persist` |
| R16 | MEASURING | TICK (or the tick of CS3) | snapshot `isSignalLost` after the tick; NOT `cap.lossRecovery` | INTERRUPTED(no_acquisition_evidence) | EP (its CS9 tick at the same stamp is a no-op; `markInterruption` once); the fix of CS3 is not fed |
| R17 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | TICK (or the tick of CS3) | snapshot `durationMs` ≥ `maxDurationMs` | FINISHED(max_duration) | SP |
| R18 | ACQUIRING(segment), SIGNAL_LOST | TICK | no accepted fix for ≥ `sourceOnTimeoutMs` since `r` or the loss tick | INTERRUPTED(source_timeout) | EP |
| R19 | ACQUIRING(segment), MEASURING, SIGNAL_LOST, RESUMING (in R27) | any event that runs GP | GP fails closed (§8.2): `clock_refused` with `rebaseCount` = `rebaseRetryMax`, or `awaiting_clock` after a pair | INTERRUPTED(clock_unreliable) | EP |
| R20 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | PAGE_HIDDEN / FROZEN | `cap.hiddenInterrupts` | INTERRUPTED(hidden) / INTERRUPTED(suspended) | EP |
| R21 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | SUSPEND_DETECTED | – | INTERRUPTED(suspended) | EP at `t`, before the event that revealed it |
| R22 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | SOURCE_ERROR(`permission_denied`) | – | INTERRUPTED(permission_revoked) | EP |
| R23 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | SOURCE_ERROR(other fatal) | – | INTERRUPTED(source_error) | EP |
| R24 | STARTING, ACQUIRING(initial), ACQUIRING(segment), MEASURING, SIGNAL_LOST, RESUMING | SOURCE_ERROR(transient) | – | unchanged | count; for `buffer_overflow` only: `notify(buffer_overflow)` once per measurement |
| R25 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | PAUSE | `cap.pause` | PAUSED | CS5; `stopSource(gen)`; `persist` |
| R26 | PAUSED | RESUME | permission not denied; visible (A) | RESUMING(origin PAUSED) | gen+1; `r` := `t`; `startSource(gen)` (with timer and Wake Lock) |
| R27 | RESUMING | SOURCE_STARTED(gen) | – | ACQUIRING(segment), or FINISHED(max_duration) when the snapshot after CS6 or CS10 has `durationMs` ≥ `maxDurationMs` (R17 check) | CS6 (origin PAUSED) or CS10 (origin INTERRUPTED) at `r`; then the R17 check (SP when it holds); otherwise `persist` |
| R28 | RESUMING | SOURCE_START_FAILED, SOURCE_ERROR(fatal) | – | origin | `stopSource(gen)`; `notify(code)`; engine and record unchanged |
| R29 | RESUMING | PAGE_HIDDEN or FROZEN with `cap.hiddenInterrupts`; SUSPEND_DETECTED | – | origin | `stopSource(gen)`; origin PAUSED: `rebaseOnResume` := true |
| R30 | RESUMING | STOP | – | FINISHED(user_stop) | SP for the origin (CS12) |
| R31 | PAUSED | STOP | – | FINISHED(user_stop) | SP |
| R32 | PAUSED | SUSPEND_DETECTED, FROZEN | – | PAUSED | `rebaseOnResume` := true |
| R33 | PAUSED, INTERRUPTED | RESUME, STOP, PAGE_VISIBLE | wall guard | FINISHED(max_duration_wall) | SP; adds no quality reason |
| R34 | PAUSED, INTERRUPTED | RESUME | permission denied or page not visible | unchanged | `notify(permission_denied | not_visible)` |
| R35 | INTERRUPTED | RESUME | `cap.interruptRecovery`; reason resumable (§8.4); permission granted; visible (A) | RESUMING(origin INTERRUPTED) | gen+1; `r` := `t`; `startSource(gen)` (with timer and Wake Lock) |
| R36 | INTERRUPTED | STOP | – | FINISHED(user_stop) | SP (final snapshot per CS12) |
| R37 | FINISHED | ACCEPT | – | REVIEWED(pending) | `reportedDistanceM` := `distanceM`; `persist`; `enqueueSync` |
| R38 | FINISHED | CORRECT(m) | integer, 0 ≤ m ≤ `maxDistanceM` | REVIEWED(pending) | `correctedDistanceM` := m; `distanceM` kept; `persist`; `enqueueSync` |
| R39 | FINISHED | CORRECT(m) | invalid m | FINISHED | `notify(invalid_correction)` |
| R40 | REVIEWED | SYNC_OK (final step) | – | SAVED | `deleteRecord` |
| R41 | REVIEWED | SYNC_OK (step), SYNC_RETRYABLE, SYNC_CONFLICT, SYNC_TIMER | – | REVIEWED(sub-state) | per GPS-06; before the first request is issued, `everSent` := true is persisted and acknowledged (write-ahead, N-2) |
| R42 | ACQUIRING(segment), MEASURING, SIGNAL_LOST, PAUSED, RESUMING, INTERRUPTED, FINISHED, REVIEWED(pending), REVIEWED(conflict), REVIEWED(retry_wait) | CANCEL | REVIEWED(retry_wait) only while `everSent` is false (N-2) | CANCELLED | `stopSource(gen)` if starting or running (releases timer and Wake Lock); discard engine; `deleteRecord`; `releaseLock` if held |
| R43 | any | LOGOUT_CONFIRMED | – | active record: CANCELLED; STARTING or ACQUIRING(initial): IDLE | stop all (§2.3); `deleteRecord` for every record of the user; `releaseLock` |
| R44 | any | SESSION_LOST | – | active record: CANCELLED (no review); STARTING or ACQUIRING(initial): IDLE; closed records unchanged | stop all (§2.3); `deleteRecord` for the active record after the in-flight write (§11); `releaseLock` |
| R45 | IDLE | APP_RESTORED(rec) | schema guard fails, restore gives `invalid_snapshot`, or `rec` belongs to another user or organisation | IDLE | `deleteRecord`; `releaseLock` if acquired; `notify(record_invalid)` only for an own record |
| R46 | IDLE | APP_RESTORED(rec) | `rec` stored as ACQUIRING, MEASURING, SIGNAL_LOST or PAUSED; lock acquired | INTERRUPTED(app_restored), or FINISHED(max_duration_wall) when the wall guard holds | CS11; `persist`; `notify(interrupted)`; with the wall guard: SP after CS11 |
| R47 | IDLE | APP_RESTORED(rec) | `rec` stored as INTERRUPTED(x); lock acquired | INTERRUPTED(x), or FINISHED(max_duration_wall) when the wall guard holds | no mark and no engine call (CS11); with the wall guard: SP, whose only engine call is the final `snapshot(restoreFromSnapshot(stored, config))` (CS12) |
| R48 | IDLE | APP_RESTORED(rec) | `rec` active and lock not acquired (second tab) | IDLE | record untouched; `notify(lock_held)` |
| R49 | IDLE | APP_RESTORED(rec) | `rec` FINISHED or REVIEWED (no lock is taken) | the same closed state | REVIEWED(sending) becomes REVIEWED(retry_wait) with `everSent` true; older than `localRecordMaxAgeDays`: `notify(record_old)`, the user decides |
| R50 | any | PAGE_HIDDEN, PAGE_VISIBLE, FROZEN, SUSPEND_DETECTED | fall-through (in source-on states PAGE_HIDDEN and FROZEN fall here only when NOT `cap.hiddenInterrupts`) | unchanged | none (platform noise, not an InvalidTransition) |
| R51 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | STOP | – | FINISHED(user_stop) | SP |
| R52 | ACQUIRING(initial) | TICK | fall-through (PR-3) | unchanged | none |
| R53 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | FIX | G6 drops the fix (PR-4) | unchanged | the CS3 tick and its PR-1 result only; the fix is not fed |
| R54 | STARTING, RESUMING | TICK | `acquireTimeoutMs` since the START stamp or `r` reached and not yet notified | unchanged | `notify(acquire_slow)` |
| R55 | ACQUIRING(segment), MEASURING, SIGNAL_LOST | FIX | E2: `acquisitionEvidenceRequired` is true and the fix has no `a` | INTERRUPTED(no_acquisition_evidence) | EP; the fix is not fed |
| R56 | STARTING | TICK | `sourceOnTimeoutMs` since the START stamp | IDLE | `stopSource(gen)`; `releaseLock`; `notify(no_fix)` |
| R57 | RESUMING | TICK | `sourceOnTimeoutMs` since `r` | origin | `stopSource(gen)`; `notify(source_timeout)`; engine and record unchanged |
| R58 | STARTING, RESUMING | TICK | fall-through (PR-3) | unchanged | none |

### 6.3 Notes

- N-1 SAVED and CANCELLED are terminal for the record; the active slot is IDLE afterwards.
- N-2 CANCEL is not accepted in REVIEWED(sending), nor in REVIEWED(retry_wait) once a request may have been sent (`everSent`), because the server may already hold the row. `everSent` is persisted and acknowledged before the first request is issued (write-ahead, R41), so a crash during the send cannot leave `everSent` false. Such a record waits for sync; deleting a sent measurement on the server is GPS-06 scope.
- N-3 PAUSE outside R25, RESUME outside R26/R35, START outside R01/R02, ACCEPT and CORRECT outside FINISHED, and STOP in IDLE, FINISHED, REVIEWED, SAVED, CANCELLED are InvalidTransitions.
- N-4 START, STOP, PAUSE and RESUME are idempotent by state; the UI also disables buttons, but the machine does not rely on it.

## 7. Engine call order

All calls are pure engine functions inside the reducer. `a` = `acquiredMonotonicMs` (absent when evidence is `none`).

| ID | Scenario (rows) | Target (E1, E2, E3) | Baseline (unchanged engine) | Evidence |
| --- | --- | --- | --- | --- |
| CS1 | Initial START (R01, R03) | none | none | – |
| CS2 | First fix (R07, R08) | for each callback: `e = addFix(createEngine(config), fix, a)`; keep `e` only when its `acceptedCount` is 1; no tick before the first accepted fix | same | [V] H2: `durationMs` 0 at the first fix; rejected waiting fixes do not reach the counters (doc 12 T2.4) |
| CS3 | Later fix (R13, R53, R55) | `tick(t.mono)`; PR-1; G6 against `marks.floor` (R53); R55 check with `engineStatus`; `addFix(state, fix, a)`; GP | `tick(t.mono)`; PR-1; G6 when evidence ≠ `none` (R53); `addFix(state, fix, a)` | [V] harness pattern "tick, then fix at the same time" (doc 12 §0) |
| CS4 | Periodic TICK (R14–R18) | `tick(t.mono)`; the rows of PR-1 then decide on this tick; when R14 applies: GP | `tick(t.mono)`; the rows of PR-1 decide | – |
| CS5 | PAUSE (R25) | `pauseSegment(state, t.mono)` | not offered | [V prototype] X1, X9 |
| CS6 | RESUME from PAUSED, at SOURCE_STARTED (R27) | `tick(r.mono)`; `resumeAfterInterruption(state, r)` (unconditional, a no-op when the gate is open); GP with `r` (§8.2); `startSegment(state, r.mono)`; then the R17 check of R27. When `rebaseOnResume`: CS8 with `r` instead of the resume call | not offered | [V] A1, A4b; [V prototype] X1–X7 |
| CS7 | Signal loss tick (R15, R16) | `resumeAfterInterruption(state, t)`; GP; `reRequest(gen)` | no call in CS7: R16 applies EP, whose CS9 calls `markInterruption` once | [V] A2 (gap accounted, distance unchanged); H1 |
| CS8 | Rebase (GP refusal, `rebaseOnResume`) | with `u` = `r` in a RESUME path (CS6, CS10) and `u` = `t` otherwise: `s = snapshot(state)`; `state = restoreFromSnapshot(s, config)`; `markInterruption(state, u.mono, u.mono)`; `resumeAfterInterruption(state, u)`; in a RESUME path then `startSegment(state, r.mono)`; `rebaseCount` + 1; `notify(clock_rebased)`; persist | not reachable (no pair is presented) | [V] doc 12 C4, D1 (T1.8) |
| CS9 | INTERRUPTED entry, EP (R16, R18–R23, R55) | `tick(t.mono)`; `markInterruption(state, t.mono, t.mono)`; `s = snapshot(state)`; keep `s` in memory for the view; persist `s`; discard engine | same | [V] H1: stored snapshot already `incomplete ["interrupted"]`, `interruptionCount` = 1 |
| CS10 | RESUME from INTERRUPTED, at SOURCE_STARTED (R27) | `state = restoreFromSnapshot(stored, config)`; `resumeAfterInterruption(state, r)`; GP with `r` (§8.2); `startSegment(state, r.mono)`; then the R17 check of R27. No second `markInterruption` | not offered | [V] H1 (a second mark gives `interruptionCount` = 2); [V prototype] X6 |
| CS11 | APP_RESTORED (R46, R47) | stored active: `restoreFromSnapshot`; `markInterruption(state, t.mono, t.mono)`; `snapshot`; persist; discard. Stored INTERRUPTED: no call | same | [V] H1; a mark with wall-estimated bounds on a new epoch is a silent no-op (doc 12 T7.1 row 10) |
| CS12 | STOP, SP (R17, R30, R31, R33, R36, R46, R47, R51) | live engine (ACQUIRING(segment), MEASURING, SIGNAL_LOST, PAUSED, RESUMING from PAUSED): `tick(t.mono)`; final `snapshot`; discard. No live engine (INTERRUPTED, RESUMING from INTERRUPTED, R46/R47 with the wall guard): final snapshot = `snapshot(restoreFromSnapshot(stored, config))`, with no tick, no mark and no resume, so class and reasons come from the engine and not from stored fields (MI-1). STARTING and ACQUIRING(initial): none (R05, R11). E3 reports a trailing open interval as `unobserved_open` | same calls; trailing silence of up to 5 % of the duration stays `good` with no reason (documented limit D-R3-2) | [V] T4.1; [V prototype] T4.2 |
| CS13 | Maximum duration (R17, R27, R33) | PR-1 checks R17 after every tick, including the tick of CS3, and R27 checks it after CS6 or CS10; the wall guard in PAUSED, INTERRUPTED and restore gives SP with end reason `max_duration_wall` | same | – |

Rules:

- EO-0 The Baseline column also applies in Target mode to every step whose capability (§3.3) is false, for example CS7 for a profile with evidence `none`.
- EO-1 Fixes MUST NOT be fed before SOURCE_STARTED and the RESUME calls of CS6 or CS10 have run.
- EO-2 `markInterruption` MUST be called exactly once per interruption: in CS9, CS11 (stored active) or CS8. It MUST NOT be called after restoring a record stored as INTERRUPTED, including the restore of CS12.
- EO-3 The final `tick` before the final `snapshot` of a live engine is mandatory (doc 03 §9.2 rule 1); without it the engine cannot see trailing silence (doc 12 T4.1 "no tick" column) [V].

## 8. Interruption and recovery contract

### 8.1 Fix gates

A fix that fails a gate MUST NOT be fed to the engine: one fed failure adds `clock_skew` and makes the class `degraded` (doc 12 A7) [V]. Controller gates run before the reducer; a fix they drop produces no FIX event, no tick and no engine call, and is counted only in the local diagnostic counter `dropped_gate` (memory only, not a quality input, D-04A-4). The reducer gate G6 runs inside CS3 after the tick, because it needs `marks.floor`, which the tick's GP may raise; a fix it drops has had its tick applied (R53).

| Gate | Where | Applies to | Rule |
| --- | --- | --- | --- |
| G1 | controller, at dequeue | all | current generation and a source-on state at processing time (SO-3) |
| G2 | controller | profile A | document visible (CK-7) |
| G3 | controller | evidence ≠ `none` | `a` finite, `0 ≤ a ≤ receipt`; `receipt − a ≤ maxBracketMs` (10 s) for `request_bracket`, `≤ signalLostAfterMs` for `native_monotonic` |
| G4 | controller | `request_bracket` | `position.timestamp` within `[wallAtRequest − wallToleranceMs, receivedWall + wallToleranceMs]` and later than the previous one; a rejection gate only, never proof (doc 12 CR-6) |
| G5 | controller | `request_bracket` | optional policy: drop the first callback of every generation (doc 12 CR-8; R1-D8) |
| G6 | reducer (CS3) | evidence ≠ `none` | `a ≥ marks.floor`, where `marks.floor` = mono of the latest accepted pair or resume stamp + `clockJitterMarginMs`. With CS3 ticking first, this also enforces the late-callback rule (doc 12 E-7, CR-5) |
| G7 | controller | all | the fix's evidence level equals the effective level; `a` present if and only if the level is not `none` (doc 12 CR-2) |

### 8.2 Gate procedure (GP, Target only)

GP runs after every `tick`, every `addFix` and every `resumeAfterInterruption`, but only while the event has not already left the source-on states through PR-1. It reads `engineStatus(state)` (E2):

1. `awaiting_clock`: call `resumeAfterInterruption(state, t)` once with the stamp of the current event; set `marks.floor` := `t.mono + clockJitterMarginMs`; emit `reRequest(gen)`; read the status again. If it is still `awaiting_clock` (the engine ignored the pair, for example because it is not later than the last fix), the machine MUST fail closed: R19. It MUST NOT try another pair in the same event.
2. `open`: continue.
In the RESUME path (CS6, CS10) the pair is `r` and was already presented once, so step 1 presents no further pair: `awaiting_clock` there fails closed (R19).
3. `clock_refused`: when `rebaseCount < rebaseRetryMax` (2) run CS8 and read the status again; anything other than `open` after CS8 fails closed (R19). When `rebaseCount = rebaseRetryMax`: R19.

`acquisitionEvidenceRequired` is read before every `addFix` in CS3: when it is true and the fix has no `a`, the fix is not fed and R55 applies. By construction this cannot occur (a profile with evidence `none` never presents a pair); the check is defensive and tested (L-09).

The controller MUST NOT copy the engine's pair tolerance rule or infer the gate from counters (doc 12 T3.1). When `cap.lossRecovery` is false (always in Baseline, and in Target for evidence `none`), a loss leaves the source-on states through R16 before GP runs, so GP always finds `open` and has no effect.

### 8.3 Rebase

A rebase replaces a stale clock reference after a refused pair or a suspected suspend in PAUSED (R32). It is an interruption: the class becomes `incomplete ["interrupted"]`, a pending leg is lost (doc 12 D4), and the evidence requirement stays (doc 12 D1) [V]. It is not a way around GPS-AD-05. `rebaseCount` is memory only and resets after an app restore, so the bound applies per running session of a measurement.

### 8.4 Interruption reasons

| Reason | Entered by | RESUME offered when `cap.interruptRecovery` |
| --- | --- | --- |
| `hidden` | R20 | yes |
| `suspended` | R20 (FROZEN), R21 | yes |
| `permission_revoked` | R22 | yes, after a new grant |
| `source_error` | R23 | yes |
| `source_timeout` | R18 | yes |
| `app_restored` | R46 | yes |
| `no_acquisition_evidence` | R16, R55 | no |
| `clock_unreliable` | R19 | no |

- IR-1 At INTERRUPTED entry the engine is told (CS9). The stored snapshot is the engine's own `incomplete ["interrupted"]` result; no overlay exists anywhere (doc 12 T1.8 H1) [V].
- IR-2 In INTERRUPTED the user MAY: STOP and review (accept or correct the confirmed distance), CANCEL, or RESUME when offered. PAGE_VISIBLE MUST NOT restart measuring.
- IR-3 A new measurement after an interruption is a separate record with its own `clientMeasurementId`; the application never merges records.

### 8.5 Safe default and browser recovery decision table

Safe default (in force until R1-D1, GPS-08 and E1+E2): a gap over 20 s, a hidden page or a restore on a profile with evidence `none` ends measuring as INTERRUPTED with the confirmed distance kept; the stored result is `incomplete ["interrupted"]`; PAUSE is not offered (doc 12 T1.9).

| Situation | Default (evidence `none`, either mode) | Variant `request_bracket`, DISABLED (needs R1-D1, GPS-08 F-1…F-6, E1, E2) | Status |
| --- | --- | --- | --- |
| Gap over 20 s while measuring | INTERRUPTED(no_acquisition_evidence) | SIGNAL_LOST; pair at the loss tick; re-request; gap in `gapDurationMs`, `gaps`, `gap_ratio` | [V] A2, H1; [A] P-1 = F-1 |
| PAUSE | not offered | CS5, CS6 with E1 accounting | [V] A1, X1; [A] F-1, F-3 |
| Hidden page, screen lock | INTERRUPTED(hidden); RESUME not offered | INTERRUPTED(hidden); RESUME by CS10 | [V] H1, D1 |
| App closed, restore | INTERRUPTED(app_restored); RESUME not offered | RESUME by CS10 | [V] H1 |
| Wall-clock step during a pause or loss | – | pair REFUSED in all eight tested steps (−1 h … +1 h) → CS8 → `incomplete`; after 2 rebases `clock_unreliable` | [V] doc 12 C4 |
| Device sleeps during a pause | – | CK-6 sets `rebaseOnResume` → CS8 → `incomplete` | [V] engine; [A] F-5 |
| Stale or re-stamped first position | – | G4, G5 reduce it; residual up to about 1 000 m per recovery with class `good` (bound ≈ 55.6 m/s × min(interval, 20 s)) | [V] doc 12 C2; NOT CAUGHT residual |
| Stationary stop without updates | gap over 20 s → INTERRUPTED | gap accounted | [A] F-7 |
| Slow first fix after a request | – | dropped by G3, re-requested; never fed | [V] A3, A4 |

Recovery without evidence is FORBIDDEN: restoring a "clean pause snapshot" or stripping `isSignalLost` before a restore makes a 5 min outage leave no trace (`good []`) and bypasses doc 03 §9.2 rules 3 and 5 and GPS-AD-05 (doc 12 D2, D3) [V]. Because `restoreFromSnapshot` trusts its input, the schema guard of §10.5 is mandatory.

### 8.6 Platform scenarios

| Scenario | Profile A | Profile B |
| --- | --- | --- |
| Screen locked, app in background | INTERRUPTED(hidden) [V W3C] | continues; provider ticks |
| Page frozen | FROZEN or CK-6 → INTERRUPTED(suspended); nothing from the frozen period is fed | WebView may pause; bounded buffer and watchdog |
| OS throttles location | silence → R16 (default) or R15 | R15; R18 after `sourceOnTimeoutMs` |
| Tunnel | as above | R15; engine accounts the gap [V A2] |
| Permission revoked | R22 | R22 |
| STOP during signal loss | CS12 with final tick | CS12 |
| App closed unexpectedly | R46 at next start; distance since the last acknowledged write is lost (§10.1) | same; foreground service stopped by the OS or the plugin |
| Fix interval | never assumed; longer intervals are unobserved time [A F-7] | same |

### 8.7 What request-bracket evidence proves

Proven by construction: the callback belongs to request k of generation g; `L_k ≤ receipt_k`, `receipt_k − L_k ≤ maxBracketMs`, `L_k ≥ receipt_(k−1)`, `L_k` later than the resume pair; nothing from `position.timestamp` or the wall clock is used as proof. Proven only under P-1 [A F-1]: the position was obtained inside `[L_k, receipt_k]`. Not proven: that the browser honours `maximumAge: 0`; the physical measurement instant; anything when the monotonic clock stood still for under 5 s. It is a reception-side interval bound, weaker than the evidence GPS-AD-05 describes (doc 12 T1.5). Hence R1-D1. Variant V2 (watch with `L_k = receipt_(k−1)`) MUST NOT be used; V1 (chained one-shot) or V3 (watch as keep-warm, one-shot fed) only.

## 9. Time model

| Class | Definition | Accounted by |
| --- | --- | --- |
| Initial wait | START until the first accepted fix | nowhere; not measurement time (CS2) |
| Active measurement | from the first accepted fix, minus pauses | engine: `durationMs − pausedDurationMs` (E1) |
| User pause | PAUSE stamp to RESUME stamp | engine `pausedDurationMs` (E1); a boundary, never unobserved |
| Resume wait | RESUME stamp to the first accepted fix of the segment | engine `gapDurationMs` when longer than `signalLostAfterMs` (E1) |

- TM-1 `startedAt` = derived time of the first accepted fix; `endedAt` = stamp of STOP or of the finishing tick; both stored at minute precision.
- TM-2 `maxDurationMs` (12 h) is measured by the engine on `durationMs`, pauses included. In PAUSED, INTERRUPTED and at restore, where no periodic ticks run, the wall guard ends the measurement (R33, R46, R47). The wall guard adds no quality reason.
- TM-3 The interrupted span is a lifecycle display value: from the INTERRUPTED entry stamp to the RESUME stamp, or after a restore from `savedAt` (minute precision). The engine's `interruptedDurationMs` stays 0 with `markInterruption(t, t)` (accepted residual, R1-D5).
- TM-4 Baseline: classes 3 and 4 do not occur because PAUSE and RESUME are not offered. Without E1, `gap_ratio` uses `durationMs` including pauses (dilution, doc 12 X8: 1.5 % instead of 5.8 %); this matters only if pauses existed, which Baseline excludes.
- TM-5 D-R3-1 is split. The initial wait is neither measurement time nor unobserved time in either mode (CS2); this deviates from the safe default wording of doc 03 §9.3 D-R3-1 and is an owner decision (D-R3-1, §18; amendment §17.1). The resume wait is unobserved time only with E1 (R1-D2). Input selection: fixes rejected by the fresh engines of CS2 and fixes dropped by controller gates never reach `rejectedCounts`, so they produce neither `rejected_ratio` nor `clock_skew` (doc 12 H2, A7); this is decision D-04A-4.

## 10. Persistence and privacy of the stored record

### 10.1 Guarantee and target

- PE-1 Guarantee: the restored distance equals the snapshot of the last acknowledged write and is never above the true confirmed distance (doc 04 §5 invariant 1; whole metres). The worst-case loss is everything confirmed since that write; it is bounded only while writes are acknowledged.
- PE-2 "15 s / 250 m" is a write TARGET, not a guarantee: a frozen or discarded page gets no event, IndexedDB commits are asynchronous, writes can fail (doc 12 T5.1) [A F-8, F-9]. Documents and UI MUST use the word "target".
- PE-3 Every restore is an interruption: `incomplete ["interrupted"]`, the chord across the outage is unobserved, a pending leg is lost.

### 10.2 Write triggers

| Trigger | Rule |
| --- | --- |
| Time | every `persistIntervalMs` (15 s) while measuring |
| Distance | every 250 m of `snapshot.distanceM` growth (no coordinates) |
| Immediate | every lifecycle transition; every change of class or sticky reason; every rebase |
| Acknowledgement watch | no acknowledged write for `persistStallMs` (45 s) while measuring, or unsaved distance above 500 m: `notify(persist_stalled)` once; measuring continues in memory |
| STOP | the final write MUST be acknowledged before the record is shown as stored |
| Ordering | writes carry `recordVersion`; latest wins; `deleteRecord` waits for the in-flight write and cancels queued ones; a late completion for a deleted record is discarded |

### 10.3 Record fields

| Field | Needed for | Reveals |
| --- | --- | --- |
| `schemaVersion`, `recordVersion` | migration, ordering | nothing |
| `clientMeasurementId` | idempotent sync | links local record and server row |
| `userId`, `organizationId` | ownership at restore | who used the device |
| `lifecycle`, `interruptionReason`, `endReason`, `syncState`, `syncStep`, `everSent` | restore, N-2 | app usage (weak) |
| `startedAt`, `endedAt`, `savedAt` (minute precision) | review, sync, downtime display, maximum age | when the user travelled |
| `snapshot.distanceM`, `durationMs`, `pausedDurationMs` (E1) | review, sync, restore | trip length; destination inference with a known customer set |
| `snapshot.gapCount`, `gapDurationMs`, `gapChordM` | review view | route fingerprint (tunnels, garages) |
| `snapshot.interruptionCount`, `interruptedDurationMs`, `acceptedCount`, `rejectedCounts` (7 keys) | restore, `rejected_ratio` | weak |
| `snapshot.accuracyHistogram` (11 buckets) | restore, `low_accuracy` | environment and device class |
| `snapshot.isSignalLost`, sticky reasons | restore | weak |
| `correctedDistanceM`, `reportedDistanceM` | sync | as `distanceM` |

Minimisation (all restore-valid [V], doc 12 T5.3):

- MI-1 Records stored in ACQUIRING(segment), MEASURING, SIGNAL_LOST, PAUSED or INTERRUPTED (restore-capable) store only the keys `restoreFromSnapshot` requires (`distanceM`, `gapChordM`, `acceptedCount`, `rejectedCounts`, `gapCount`, `gapDurationMs`, `interruptionCount`, `interruptedDurationMs`, `durationMs`, `accuracyHistogram`), plus `isSignalLost`, the reasons that `restoreFromSnapshot` reads back and `pausedDurationMs` with E1. The reasons read back are the sticky reasons `uncertain_motion`, `clock_skew`, `clock_coverage_lost`, `coverage_lost` and, with E3, the non-sticky `unobserved_open`, which is restored as an open tail and cleared by the next accepted fix (§13.3). `quality`, `isStationary` and all other reasons are not stored; the engine recomputes them (441 → 382 bytes, identical restored class and reasons, doc 12 T5.3) [V]. The class and reasons of such a record are always the engine's: in memory from the last snapshot, otherwise `snapshot(restoreFromSnapshot(stored, config))` (CS12).
- MI-2 `accuracyHistogram` MAY be stored collapsed to the median bucket only for INTERRUPTED records with reason `no_acquisition_evidence` or `clock_unreliable`, which never continue; their final snapshot keeps `low_accuracy` (doc 12 T5.3 item 2) [V]. Every record that may continue MUST store the full histogram, because a collapsed one changes later engine reasons.
- MI-3 FINISHED and later keep only what review and sync use: `distanceM`, the class and reasons of the final engine snapshot, `gapDurationMs`, `gapCount`, `gapChordM`, times, ids; histogram, `rejectedCounts` and `acceptedCount` are dropped.

### 10.4 Never persisted

Coordinates, `EngineState`, `ProviderFix`, `position.timestamp`, per-fix accuracy, speed, heading, monotonic stamps, wall-minus-monotonic offsets, generations, `rebaseCount`, `EngineStatus`, `interruptedSpanMs`.

### 10.5 Schema guard (on every read)

- SG-1 Key allowlist per lifecycle; any unknown key, and any coordinate-like key (`lat`, `lon`, `lng`, `latitude`, `longitude`, `coords`, `position`), rejects the record.
- SG-2 Value bounds, because the engine sets none (`distanceM: 1e12` restores, doc 12 T5.3) [V]: `distanceM`, `gapChordM`, `correctedDistanceM` integers in `[0, maxDistanceM]` with `maxDistanceM` = 2 000 000; `durationMs` a non-negative integer, and for records stored in ACQUIRING(segment), MEASURING or SIGNAL_LOST also ≤ `maxDurationMs` + `durationToleranceMs` (60 s), because every engine time advance before a write in those states is checked by R17 (PR-1 for ticks and fixes, R27 after CS6 and CS10); records in PAUSED, INTERRUPTED, FINISHED and REVIEWED have no upper bound on `durationMs`, because STOP after a long pause (CS12 final tick) or an interruption entry after a freeze (CS9) legitimately exceeds `maxDurationMs` (for example STOP in PAUSED about 30 h after START), a larger value cannot raise distance, and its only quality effect, dilution of `gap_ratio`, needs a record edit the device user can always make (doc 05 T1); `gapDurationMs ≤ durationMs − pausedDurationMs`; `interruptedDurationMs ≤ durationMs`; counters non-negative integers; histogram 11 non-negative integers with sum ≤ `acceptedCount`; reasons and enums from the known sets; times minute-precision and not later than now + 5 min.
- SG-3 A rejected record is never restored or sent (R45). The guard cannot stop a plausible edit by the device's user (doc 05 T1).

### 10.6 Lifecycle and deletion

Created at the first accepted fix; updated per §10.2; deleted at SAVED and CANCELLED; SESSION_LOST deletes the active record; logout deletes all records of the user after confirmation; records older than `localRecordMaxAgeDays` (7) are shown for a decision and never sent automatically. Deletion is logical: old values can remain in storage files until compaction [A F-9]; minute-precision times limit what a series of old versions shows.

### 10.7 Exposure

- Place: IndexedDB database `sujuvast-measurement` (A); app sandbox (B). No new mechanism.
- Backup: profile B MUST exclude the record from cloud backup (doc 05 T22). Profile A: browser profile backup or sync is outside the application's control [A F-11].
- Shared device: the record is bound to `userId` + `organizationId`; a foreign record is deleted unseen. Another person using the same OS account and browser profile can read IndexedDB with developer tools.
- XSS (doc 05 T23): a same-origin script can read aggregates and ids (no coordinates) and edit the record; §10.5 bounds the effect.
- Eviction: site storage may be evicted, including an unsent REVIEWED record [A F-9]; GPS-05a SHOULD request persistent storage.

### 10.8 Record limit: one record or a queue (DECISION REQUIRED R1-D6)

Let `stored` be the number of records of the current user in the store, active and closed (SAVED and CANCELLED records are deleted and not counted). R01 requires that no record is active and `stored < maxStoredRecords`; otherwise R02 with `notify(record_limit)`. Because START is the only way to add a record, at most `maxStoredRecords` records exist at any time, of which at most one is active.

- Variant one record (doc 02 §3.2 as written): `maxStoredRecords` = 1. After FINISHED the closed record blocks START until it is SAVED or CANCELLED.
- Variant bounded queue (recommended): `maxStoredRecords` = 5. An offline worker can start the next trip while earlier ones wait for review or sync; all records follow the same binding, deletion and age rules. Doc 02 §3.2 is amended (§17.2).

The safe default until the decision is the variant with the strictest privacy: `maxStoredRecords` = 1, which is what GPS-04B implements (ST-2).

### 10.9 Residual privacy risks without coordinates

Presence and travel pattern from start and end times; destination inference from distance; route fingerprint from gap counts and durations; environment fingerprint from the histogram; linkability through `clientMeasurementId` and user ids; retention of unsent records up to the maximum age.

## 11. Resource ownership and bounds

- RO-1 The source is on if and only if the lifecycle is STARTING (after `startSource`), ACQUIRING, MEASURING, SIGNAL_LOST or RESUMING. Every transition out of these states MUST emit `stopSource(gen)`.
- RO-2 Profile A: the tick timer runs only while the source is starting or running (from `startSource` to `stopSource`). Profile B: the provider sends `tick(gen)` from `start(gen)` on, so ticks also arrive in STARTING and RESUMING (R54, R56–R58); the JS controller originates no ticks while a native source is starting or running.
- RO-3 The Web Lock (`sujuvast-measurement`, A; in-process mutex, B) is held while the active slot holds a record in STARTING … INTERRUPTED, and during APP_RESTORED of a record stored in an active state. Every row that leaves these states without INTERRUPTED releases it: R02, R04–R06, R10, R11, R42–R45, R56 and SP. A second tab shows "Mittaus käynnissä toisessa ikkunassa".
- RO-4 Profile A with `cap.wakeLock`: the controller requests the Wake Lock when it executes `startSource` (R01, R26, R35) and releases it when it executes `stopSource`; every exit from a source-on state emits `stopSource` (RO-1).
- RO-5 `sourceOnTimeoutMs` (10 min) bounds a running source without an accepted fix (R10, R18).
- RO-6 Native buffer ≤ `maxBufferedFixes` (30), memory only, oldest dropped with `buffer_overflow`; a native watchdog stops the source when the WebView does not consume within `sourceOnTimeoutMs`.
- RO-7 `dispose()` on logout or unmount stops the provider, timers and locks, and waits for in-flight writes.
- RO-8 `EngineState` is discarded at INTERRUPTED, FINISHED and CANCELLED, which also ends the in-memory lifetime of coordinates. Session size is O(1).
- RO-9 Closed records across tabs (profile A): each reducer step on a FINISHED or REVIEWED record (R37–R42, R49, sync steps) runs under a second Web Lock `sujuvast-measurement-records`, requested with `ifAvailable` and held for the step and its write; a tab that cannot take it does nothing and shows `lock_held`. Under the lock the tab re-reads the record and proceeds only when the stored `recordVersion` equals the version it last read; any mismatch, including an equal version number written by another tab from a stale copy, rejects the step with `notify(record_changed)` and reloads the record. A write MUST carry exactly the stored version + 1.

## 12. Security and privacy invariants

| ID | Invariant |
| --- | --- |
| P1 | No coordinate leaves `EngineState` or `ProviderFix`: not in the record, view, effects, notifications, errors, InvalidTransition payloads, logs, telemetry or sync payload. `Session`, `EngineState`, `ProviderFix` and FIX events are private to the controller module (never in React state, stores, context or devtools hooks) |
| P2 | Source on if and only if the state is in the RO-1 set; stale generations are dropped (SO-3) |
| P3 | No fix is fed outside a source-on state with a live engine; no distance across PAUSE, INTERRUPTED, restore or rebase (engine) |
| P4 | Distance, class and reasons in the record, view and sync payload are exactly the engine snapshot values. The machine adds, removes and overrides none. Interruption and end reasons are separate lifecycle fields |
| P5 | Only user-started: no auto-start, no auto-resume after PAGE_VISIBLE or restore; no "always" permission |
| P6 | Records are bound to `userId` + `organizationId`; a foreign record is deleted unseen; logout deletes after confirmation; maximum age per §10.6 |
| P7 | The record holds no coordinates and is excluded from cloud backup on profile B (doc 05 T22, T23) |
| P8 | Failures never create kilometres: every error path ends in INTERRUPTED or FINISHED with engine-confirmed distance only. Wall-clock-derived values never make a fix acceptable (GPS-AD-05) |

Canary method (criterion A6): feed fixes with unique sentinel coordinates (for example latitude 61.123456789, longitude 24.987654321, accuracy 7.654321), then deep-scan every persisted record, view, effect, notification, error, InvalidTransition payload, spied console argument and sync payload for the sentinel numbers and their decimal string forms; check every record and view against the key allowlist; ESLint forbids `console` in `features/measurement/`. The former "numeric pairs in coordinate ranges" scan is dropped as unmeasurable.

## 13. Engine change plans (APPROVED, NOT IMPLEMENTED)

Each change is approved (§18.1: R1-D2, R1-D3, R1-D4), is implemented at the start of GPS-04B in `measurementEngine.ts` and `qualityModel.ts` only, and keeps the locked suites 532/532 unchanged. Prototype evidence is from a temporary engine copy that was not type-checked (doc 12 §0, appendix B).

### 13.1 GPS-03-E1: time accounting around PAUSE and RESUME

API (additive):

```ts
// Declares the start of a user pause at pausedMonotonicMs. Ticks first, so an open signal
// loss is detected and settled up to the pause. Invalid time: behaves as startSegment(state).
export function pauseSegment(state: EngineState, pausedMonotonicMs: number): EngineState;
// Without the argument: GPS-03 behaviour, unchanged (boundary only).
// With the argument: declares that measuring was requested again at that monotonic time (RESUME).
export function startSegment(state: EngineState, requestedMonotonicMs?: number): EngineState;
// MeasurementSnapshot gains: pausedDurationMs: number  (user pause time inside durationMs; 0 for GPS-03 callers)
```

Pause accounting is a separate function because recording the pause inside the plain `startSegment(state)` is not additive: a GPS-03 caller that pauses and never sends a resume request would have all later time counted as pause.

State fields added (monotonic milliseconds or counters, no coordinates): `segmentRequestedMs: number | null` (open resume request), `pauseOpenedMs: number | null` (start of the open pause), `pausedDurationMs: number` (closed pause time).

`pauseSegment(state, p)`:

- E1-R1 When `p` is not finite, is negative, or is below `observedMonotonicMs`, the call is the plain GPS-03 boundary `startSegment(state)`.
- E1-R2 Otherwise the engine applies `startSegment(tick(state, p))` and records `pauseOpenedMs = p`, unless a pause is already open or `acceptedCount` is 0 (then no pause is opened).

`startSegment(state, requested)`:

- E1-R3 The boundary (`discardPending`, `segmentBreak = true`, open signal loss settled) is always applied. Without `requested`, an open resume wait is settled at the boundary (E1-R8) and nothing else changes.
- E1-R4 The request is recorded only when all hold: `requested` finite and ≥ 0 (NaN, −5, Infinity are not recorded); ≥ `observedMonotonicMs` when that is not null; ≥ `interruptionEndMs` when that is not null; `acceptedCount` > 0 (before the first accepted fix the wait is the initial wait). Otherwise the call is the plain boundary.
- E1-R5 When recorded: the observed time and `durationMs` advance to `requested` (`advanceTime`); an open pause is closed (`pausedDurationMs += requested − pauseOpenedMs`, `pauseOpenedMs = null`); `segmentRequestedMs = requested` unless a request is already open (a double RESUME keeps the earlier request); `interruptionEndMs = requested`. Through existing rules the last assignment gives a floor for the next fix (E-2, E-8) and the reference for the next signal loss.

Accounting:

- E1-R6 First accepted fix of the segment with an open request: `waitMs = fix.monotonicMs − segmentRequestedMs`. When `waitMs > signalLostAfterMs`: `gapDurationMs += waitMs` and `awaitingCoverage = true` (one unobserved interval ending at this fix). Otherwise nothing. In both cases `segmentRequestedMs = null`; `gapCount`, `gapChordM`, `distanceM` and `coverageLost` are unchanged (no displacement evidence across a boundary, and the boundary resets the coverage chain).
- E1-R7 `snapshot` while a wait is open: `gapDurationMs` includes `observed − requested` once that exceeds `signalLostAfterMs` (same threshold as the open signal loss of doc 03 3.6 rule 6); the wait never sets `coverage_lost` by itself. `pausedDurationMs` in the snapshot includes an open pause up to the observed time. While `segmentBreak` is true `openUnobservedMs` is 0, so a tick-detected loss during the wait is never counted twice.
- E1-R8 The next boundary with the request still open (`startSegment(state)`, `pauseSegment`, `markInterruption`) settles the open wait into `gapDurationMs` (when over the threshold) and clears it. `markInterruption(from, to)` settles up to `min(observed, from)` and closes an open pause there.
- E1-R9 An accepted fix while a pause is still open (the caller forgot the resume request) drops the pause without accounting (GPS-03 behaviour).
- E1-R10 Restore: no open request and no open pause; `pausedDurationMs` is read when present (finite, ≥ 0, else `invalid_snapshot`) and is 0 when absent (old snapshots). A snapshot taken during an open wait already contains the wait in `gapDurationMs`.
- E1-R11 `gap_ratio` = `gapDurationMs / (durationMs − pausedDurationMs)`; `max_duration` stays on `durationMs` (elapsed time including pauses).
- E1-R12 Two long waits around a pause leave a fix isolated without `coverage_lost`, because doc 03 3.6 rule 5 accepts "a covered step or a boundary" in between (X4c). Recommended: keep; GPS-08 data decides. Residual: a trip made only of isolated fixes between pauses is `degraded`, not `incomplete`.

Prototype results [V prototype] (baseline trip, pause at 610.5 s): X1 pause 5 min, first fix 5 s after RESUME `gapMs=0 paused=300000 good []`; 20 000 ms `gapMs=0`; 20 001 ms `gapMs=20001 good []`; 25 s `gapMs=25000`, open-wait snapshots +10 s 0, +20 s 0, +21 s 21 000; 5 min `gapMs=300000 degraded ["gap_ratio"]`. X1b GPS-03 calls only: `gapMs=0 paused=0` (the defect). X2 30 s silence, pause, 30 s wait: `gapMs=60500 degraded`, no `coverage_lost`. X3 pause 10 s, wait 40 s: gate closes 21 000 ms after the request, `gapMs=40000` counted once. X4a and X4c: no `coverage_lost`; X4b and X4e: `coverage_lost`. X5 open wait settled once by STOP (`gapMs=60500`), PAUSE or an interruption (`incomplete ["interrupted","gap_ratio"]`). X6 invalid requests not recorded; restore with missing / `"x"` / −1 `pausedDurationMs`: ok / `invalid_snapshot` / `invalid_snapshot`. X7 fixes inside a 10 s pause rejected `out_of_order`. X8 gap/active 5.8 % gives `gap_ratio` (GPS-03: 1.5 %). X9 STOP in PAUSED after 50 min `dur=3609500 paused=3000000 good []`.

Tests E1-01 … E1-14 (§14.3). Acceptance: locked suites 532/532; differential 0 mismatches (prototype: 4 000 sequences, 963 102 snapshots, 0 mismatches); new tests pass; `tsc --noEmit`, ESLint, build PASS (user run); cost per fix within the 20 µs budget; state O(1); doc 03 amended (3.6 table and rule 6, 3.6.1 limits, ch. 6, §9.2 rule 2, D-R3-1 closed); independent review GO.

### 13.2 GPS-03-E2: engine status accessor

```ts
export type ResumeGate = 'open' | 'awaiting_clock' | 'clock_refused';
export interface EngineStatus { resumeGate: ResumeGate; acquisitionEvidenceRequired: boolean; }
export function engineStatus(state: EngineState): EngineStatus;
```

A read-only accessor, not a snapshot field: the gate belongs to one monotonic epoch and would be stale after a restore, and a persisted gate flag would let an edited record set "open". `restoreFromSnapshot` is unchanged. The prototype's `awaitingSegmentStart` and `resumeWaitOpen` are not part of the proposal. Privacy: an enum and a boolean; memory only.

Tests E2-01 … E2-06 (§14.3). Acceptance: locked suites unchanged ([V prototype] 532/532); no snapshot key added; the lifecycle code contains no copy of the 2 ms + elapsed/10 000 rule and no counter-based inference.

### 13.3 GPS-03-E3: reason `unobserved_open`

New quality reason `unobserved_open`, class `degraded`. `snapshot` reports it when (1) `openUnobservedMs > 0`, that is the caller ticked more than `signalLostAfterMs` after the last accepted fix, no fix followed and no boundary intervened (`isSignalLost` alone is not sufficient: it stays true in PAUSED, where `openUnobservedMs` is 0), (2) a resume wait over `signalLostAfterMs` is open (needs E1), or (3) a boundary settled such an interval and no fix has been accepted since (state flag `unresolvedTail`). It is not sticky: the next accepted fix clears it. It is restored from a stored snapshot (`qualityReasons` contains it, MI-1), so STOP after a restore keeps it. `degraded`, not `incomplete`: the unobserved time is known and bounded. A boundary-settled interval is not counted as a gap (that would break "a gap needs real displacement").

Prototype results [V prototype]: STOP 5/19/20 s after the last fix `good []`; 21/120/181 s `degraded ["unobserved_open"]`; 600 s `degraded ["gap_ratio","unobserved_open"]`; silence then PAUSE then STOP `degraded ["unobserved_open"]`, unchanged after restore; STOP in ACQUIRING 21 s after RESUME (E1+E3) `gapMs=21000 degraded`; 60 s silence then hidden `incomplete ["interrupted","unobserved_open"]`. Fuzz: 288 925 of 963 102 snapshots gained the reason, 0 with a better class, 0 other differences.

The reason is added to `QualityReason`, to the `ALLOWED_REASONS` whitelist of `measurementEngine.test.ts` (additive, as `coverage_lost` was) and to doc 03 ch. 4 and 6. An optional helper `finishMeasurement(state, stopMonotonicMs)` returning `snapshot(tick(state, stopMonotonicMs))` MAY be added. Tests E3-01 … E3-09 (§14.3). Acceptance as E1.

## 14. Test matrix

### 14.1 Lifecycle and controller (GPS-04B, with fakes)

| ID | Content |
| --- | --- |
| L-01 | Full matrix: 13 state rows (12 states, ACQUIRING in both phases) × 23 events; every row R01–R58 gives the exact state and effects, including PR-1 … PR-4 precedence and fall-through rows; every other pair is an InvalidTransition with no effects |
| L-02 | Idempotence: double START, STOP, PAUSE, RESUME, ACCEPT; STOP during the permission prompt, then a late SOURCE_STARTED (stale generation, `stopSource` again, no record); a START after an interruption gets a new `clientMeasurementId` |
| L-03 | Ordering: state-dependent drops evaluated at dequeue (an event enqueued before a transition and processed after it is dropped); FIX after `stopSource`; previous-generation FIX and TICK; SOURCE_ERROR after STOP; FIFO equals stamp order; FIX in RESUMING before SOURCE_STARTED dropped |
| L-04 | Fix gates G1–G7: generation; hidden; `a` NaN, negative, above receipt, over `maxBracketMs`; G4 stale, future and replayed timestamps; G5 policy; G6 floor after a pause under 20 s and after a loss (tick applied, fix not fed); G7 level mismatch; a dropped fix never reaches the engine; controller drops produce no tick |
| L-05 | Clock domain: derived `timestampMs = wall − (mono − a)` for both profiles; `position.timestamp` never reaches the engine; regression of doc 12 A5 (raw timestamp + bound is refused); pair = event stamp |
| L-06 | Clock faults: wall steps −1 h, −60 s, −1 s, −40 ms, +40 ms, +1 s, +60 s, +1 h during a pause and a loss → refused → CS8 → `incomplete ["interrupted"]`; third refusal → R19; a pair ignored by the engine → R19; CK-6 in both directions; CK-8 resolution check disables evidence |
| L-07 | Target pause and resume: CS5, CS6 order; wait accounting with E1; `rebaseOnResume` after SUSPEND_DETECTED or FROZEN in PAUSED and in RESUMING |
| L-08 | Signal loss: Target CS7 with re-request and repeated gate closures; Baseline R16; a late callback is handled by the tick of CS3 |
| L-09 | INTERRUPTED: stored snapshot at entry is `incomplete ["interrupted"]` with `interruptionCount` 1; CS10 keeps the count at 1; STOP takes the final snapshot from `snapshot(restoreFromSnapshot(stored))`; every reason of §8.4; RESUME refused for `no_acquisition_evidence` and `clock_unreliable`; PAGE_VISIBLE never restarts; R55 defensive guard |
| L-10 | STOP from every state (R05, R11, R30, R31, R33, R36, R51); no record without an accepted fix (ST-1); trailing silence: Baseline `good`, Target `unobserved_open`; record and view quality equal the engine snapshot in every state (P4) |
| L-11 | Maximum duration: engine path via a TICK, via the tick of CS3 and after CS6/CS10 in R27; wall guard in PAUSED, INTERRUPTED and restore; no quality reason added |
| L-12 | Initial START: no engine and no tick before the first accepted fix; fresh engine per callback; `durationMs` 0 at the first fix; rejected waiting fixes not in the counters; `startedAt` and `endedAt` at minute precision |
| L-13 | Restore: every stored lifecycle; mark only for active-stored records; foreign user and organisation; old record; corrupted and out-of-bounds records; two tabs (R48); REVIEWED(sending) → retry_wait with `everSent`; no auto-resume |
| L-14 | Resource parity property: random event streams, ≥ 1 000 seeds; at quiescence (reducer idle, effect queue empty) source on ⇔ RO-1 state; timer and Wake Lock held ⇔ source starting or running; Web Lock balanced; the provider fake never touches the Wake Lock; distance never above the engine distance |
| L-15 | Persistence: `recordVersion` ordering; delete versus in-flight write; `persist_stalled`; final write acknowledged before "stored"; triggers of §10.2 |
| L-16 | Privacy canary and key allowlist (§12); no `console` in the module |
| L-17 | Capabilities: derivation of §3.3 for each evidence level × E1/E2 combination; PAUSE and RESUME InvalidTransitions when not capable; PAGE_HIDDEN per profile; EO-0 |
| L-18 | Timeouts: `acquire_slow` once per START or RESUME (R09, R54); R10, R18, R56, R57 |
| L-19 | RESUME failure returns to the origin with engine and record unchanged |
| L-20 | Purity gate: no `Date`, `performance`, timers or I/O in `tripStateMachine.ts` |
| L-21 | Schema guard and minimisation: allowlist, coordinate-like keys, every bound of SG-2 (including no upper bound for PAUSED and INTERRUPTED records after a 30 h pause), MI-1 key sets per lifecycle, MI-2 only for the two non-resumable reasons, MI-3 |
| L-22 | Provider contract with a fake provider: PV-1 (browser `started` emitted immediately before the first non-denied callback; `permission_denied` first gives `startFailed`; stop before started cancels), PV-2, PV-4 error classes |
| L-23 | Stamping and clocks: SO-1 stamp taken in the callback turn; profile B stamps for every event class; CK-1 order mono then wall; CK-4 request delayed ≥ 3 ms, `L` never raised; CK-5 no JS-to-native mapping; CK-9 a ±1 h wall offset leaves distance and `durationMs` unchanged |
| L-24 | Locks and limits: RO-3 acquire and release per listed row; R48; RO-9 closed-record lock and stale-version discard; the §10.8 predicate for `maxStoredRecords` 1 and 5 |
| L-25 | Disposal and lifetime: RO-7 `dispose()`; RO-8 engine null after INTERRUPTED, FINISHED and CANCELLED |
| L-26 | Notify codes: every emitted code is in the closed set of §2.3; R24 notifies only for `buffer_overflow` |
| L-27 | Review and sync: R37–R42, N-2 (`everSent` blocks CANCEL in retry_wait; write-ahead before the first request, crash between write and send), R40 deletes the record; RO-9 version re-check under the lock, including an equal version from a stale tab |
| L-28 | Visibility with a fake document: CK-7 event mapping; `visibilityState` checked before TICK, FIX and PAGE_VISIBLE |

### 14.2 Regression

| ID | Content |
| --- | --- |
| G-01 | GPS-03 locked suites unchanged: `measurementEngine` 97, `measurementCoverage` 356, `measurementConfig` 10, `geodesy` 69 = 532/532 |
| G-02 | Full frontend vitest, `tsc --noEmit`, ESLint, build |

### 14.3 Engine changes (only when approved)

- E1-01 differential: GPS-03 call sequences give identical snapshots except `pausedDurationMs` = 0 (≥ 1 000 seeds). E1-02 wait 5 s and 20 000 ms: no change. E1-03 wait 20 001 ms, 25 s, 5 min: `gapDurationMs` grows by exactly the wait; `gapCount`, `gapChordM`, `distanceM` unchanged. E1-04 open wait at +10, +20, +21 s. E1-05 no double count with a loss during the wait (X3). E1-06 loss open at the pause plus a wait (X2). E1-07 coverage chain X4a, X4b, X4c, X4e. E1-08 open wait settled by each boundary, never twice (E1-R8). E1-09 validation of E1-R1 and E1-R4, double request, fresh engine, after restore. E1-10 floor after a pause under 20 s. E1-11 `pausedDurationMs` cases (E1-R5, E1-R7, E1-R8, E1-R9) and `gapDurationMs ≤ durationMs − pausedDurationMs`. E1-12 restore with missing, invalid and open-wait snapshots (E1-R10). E1-13 `gap_ratio` on active time (X8), `max_duration` unchanged. E1-14 sentinel scan of new fields.
- E2-01 status after `createEngine` (open, false). E2-02 after `markInterruption` and after a tick-detected loss (awaiting). E2-03 after an accepted pair (open, true) and a refused pair (clock_refused). E2-04 cleared by a new interruption and a new loss. E2-05 after `restoreFromSnapshot` with and without `interruptionCount`. E2-06 returns a new object; sentinel scan.
- E3-01 thresholds 20 000 / 20 001 ms with a final tick. E3-02 no tick, no reason. E3-03 cleared by the next fix. E3-04 boundary-settled interval kept until a fix. E3-05 kept after restore. E3-06 combined with `gap_ratio`, `coverage_lost`, `interrupted`. E3-07 class never better than without E3 (differential). E3-08 open resume wait (with E1). E3-09 PAUSED with `isSignalLost` true and no open interval: no reason.

### 14.4 Field (GPS-08)

F-1 … F-11 of §16.2 on real devices, plus screen lock, background, freeze, tunnel, permission revocation, battery saver and real fix intervals while stationary.

### 14.5 Traceability

| Rules | Tests |
| --- | --- |
| R01–R58, PR-1 … PR-4, N-1, N-3, N-4, ST-3 | L-01, L-02 |
| PV-1, PV-2, PV-4 | L-22 |
| PV-3, P1, P7 (record part) | L-16 |
| SO-1, CK-1, CK-4, CK-5, CK-9 | L-23 |
| SO-2, SO-3, EO-1, P3 | L-03 |
| CK-2, CK-3 | L-05 |
| CK-6, CK-8, GP (§8.2) | L-06, L-08 |
| CK-7 | L-28 (event mapping); event reliability is not testable in GPS-04B (field item F-8) |
| §3.3, EO-0 | L-17 |
| ST-1, EO-3, P4 | L-10, L-12 |
| ST-2, RO-3, RO-9, §10.8 | L-24 |
| G1–G7 | L-04 |
| EO-2, IR-1, IR-2, P5 | L-09, L-13 |
| IR-3 | L-02 |
| N-2 | L-27 |
| TM-1, TM-5 | L-12 |
| TM-2 | L-11 |
| TM-3 | L-09 (display value from lifecycle stamps) |
| TM-4 | not testable: describes behaviour that Baseline excludes; covered indirectly by L-17 |
| PE-1, PE-3, §10.6 | L-13, L-15 |
| PE-2 | not testable: wording rule; checked in the independent review (criterion A9) |
| §10.2 | L-15 |
| MI-1 … MI-3, SG-1 … SG-3 | L-21 |
| §10.7 | not testable in GPS-04B: platform exposure; backup exclusion is a GPS-05b gate, persistent storage a GPS-05a item (F-9, F-11) |
| RO-1, RO-2, RO-4, P2, P8 | L-14 |
| RO-5 | L-18 |
| RO-6 | not testable in GPS-04B: native buffer and watchdog are GPS-05b gate tests |
| RO-7, RO-8 | L-25 |
| §2.3 notify codes | L-26 |
| P6 | L-13 |
| E1-R1 … E1-R12, §13.2, §13.3 | E1-, E2-, E3- tests of §14.3 |

## 15. GPS-04B acceptance criteria

| ID | Criterion | Measure |
| --- | --- | --- |
| A1 | Lifecycle matrix | L-01 covers 100 % of R01–R58 and all other pairs; 0 unexpected effects |
| A2 | Resource parity | L-14: 0 violations in ≥ 1 000 random streams at quiescence |
| A3 | Pure reducer | L-20 lint and grep gate: 0 findings |
| A4 | GPS-03 unchanged | G-01 532/532 in the user's official vitest run; locked test files unchanged except approved additive whitelist entries (E3) |
| A5 | Quality gates | G-02 PASS, run by the user |
| A6 | Privacy | L-16 canary: 0 findings; allowlist: 0 unknown keys |
| A7 | Cost | a benchmark script run by the user: median and p99 over 100 000 events; p99 ≤ 50 µs per event including engine calls; O(1) memory |
| A8 | Dependencies | no new runtime or dev dependency |
| A9 | Review | independent review GO |
| A10 | Scope | no GUI, backend or engine change, except engine changes approved under §13 with their own acceptance and E-tests |
| A11 | Both modes | L-17 passes with `engineFeatures` all false (Baseline) and, when approved, all true (Target) |
| A12 | Traceability | every rule in §14.5 has a passing test or an explicit not-testable reason |

## 16. Dependencies and gates

### 16.1 Phases

- GPS-04B: this document accepted; §17 amendments accepted; R1-D2/D3/D4 decided (or Baseline only).
- GPS-05a (browser): ClockPort, provider with evidence `none`, IndexedDB store, Web Lock, Wake Lock, visibility and freeze events; needs D-03 and R1-D9. A `request_bracket` provider is built only after R1-D1 and GPS-08 F-1…F-6.
- GPS-05b (native): needs D-02, D-04, D-05, D-13 and §3.5; nothing is installed now.
- GPS-06: backend summary and idempotency by `clientMeasurementId`.
- GPS-07: UI on `MeasurementView`; messages for unobserved time, interruption reasons and `coverage_lost`; no `distanceM + gapChordM` suggestion under `coverage_lost`; PAUSE and RESUME controls only when capable.
- D-03 consequence: under the safe default the browser path ends at the first gap over 20 s, a hidden page or a restore, and has no PAUSE. If a browser sends no updates while stationary [A F-7], a normal stop at a customer ends the measurement. The browser path is then a development, first-field-round and fallback tool. The owner confirms D-03 with this limitation or ties it to R1-D1 (R1-D9).

### 16.2 GPS-08 field items (every [A] in this document)

F-1 P-1: no cached or OS "last known" position for a new request with `maximumAge: 0`; first-callback behaviour. F-2 order of watch updates versus callback delivery. F-3 one-shot request rate, latency, battery; keep-warm watch. F-4 clock domain and accuracy of `position.timestamp` versus `Date.now()`; re-stamping. F-5 `performance.now()` during suspend and freeze; timer resolution. F-6 frequency and size of wall-clock adjustments during a trip. F-7 update interval while stationary. F-8 reliability of `visibilitychange`, `pagehide`, `freeze`; completion of a write started at hidden. F-9 IndexedDB durability, acknowledgement, eviction, physical deletion. F-10 Android elapsed-realtime acquisition time per device and provider; iOS absence of a monotonic acquisition time. F-11 backup and sync exposure of browser profile data. GPS-08 is the gate for enabling any recovery (GPS-AD-05: "must verify this capability before it enables recovery").

## 17. Contract amendments (accepted with R1-D7 and applied to docs 03, 04 and 07)

### 17.1 Doc 03 – new wording

§9.2:

1. "Call `tick` about every 1 s while the source is on and an engine exists, before every `addFix`, and immediately before `startSegment`, `pauseSegment`, `markInterruption` and the final `snapshot` of a live engine. Do not tick before the first accepted fix of the measurement. Do not tick periodically in PAUSED or INTERRUPTED; STOP from PAUSED ticks once before the final `snapshot`."
2. "Call `pauseSegment(state, now)` when a user pause begins and `startSegment(state, now)` at RESUME (GPS-03-E1). Feed no fixes during a pause. Without GPS-03-E1 no pause is offered."
3. "Call `resumeAfterInterruption` with a trusted clock pair at every RESUME and whenever `engineStatus` reports `awaiting_clock` (GPS-03-E2). Handle a refused pair only by a rebase (snapshot, restore, `markInterruption(t, t)`, resume), at most `rebaseRetryMax` times per running session of a measurement; a pair that leaves the gate awaiting ends recovery. Without GPS-03-E2 no pair is presented and the profile does not recover."
4. "Pass `acquiredMonotonicMs` to `addFix` on every fix from the first one when the profile's evidence level is not `none`. A profile with evidence `none` passes none and never recovers. For the level `request_bracket` the value is a request-time lower bound, used only under owner decision R1-D1 and after GPS-08 verification. Chapter 7 (GPS-AD-05) is unchanged."
5. "Call `markInterruption(t, t)` exactly once per interruption: at INTERRUPTED entry while the engine is live (after `tick(t)`), in a rebase, or once after `restoreFromSnapshot` of a record stored in an active state. Do not call it after restoring a record stored as INTERRUPTED."
6. "Never serialize, log or store `EngineState`. Store only a `MeasurementSnapshot`, or the minimised subset of its keys that `restoreFromSnapshot` accepts (GPS-04A §10.3)."
7. "Finish the measurement when snapshot `durationMs` (elapsed time including pauses) reaches `maxDurationMs`. In PAUSED, INTERRUPTED and at restore, where no ticks run, also finish when wall time since the start reaches `maxDurationMs`; this check ends the measurement and adds no quality reason."
10. "GPS-05: the location adapter aims for an accepted fix at least every 20 s while measuring (target 10 s or less). The system never assumes it; a longer interval is unobserved time by design."

§9.3 D-R3-1 (subject to decision D-R3-1, §18): "The time from START to the first accepted fix is not measurement time and is not accounted. The time from RESUME to the first accepted fix of the new segment is unobserved time when it exceeds the coverage limit (GPS-03-E1)."

Further doc 03 edits that follow only from approved E-changes: 3.6 concept table and rule 6, 3.6.1 limits 4, 7, 8 and the interruption row (`interruptedDurationMs` is 0 with `markInterruption(t, t)`), ch. 4 and 6 (`unobserved_open`, `pausedDurationMs`, `pauseSegment`, `engineStatus`), §9.3 (D-R3-2, D-R3-4 closed). Without E1, doc 03 MUST instead document pause dilution of `gap_ratio` as a limit (the former reference "03 §9.3 item 6" does not exist). Chapter 7 is not edited.

### 17.2 Doc 02 and doc 04

- Doc 02 §3.2: "yksi tietue" becomes "at most `maxStoredRecords` records, of which at most one is active" if R1-D6 adopts the queue; otherwise unchanged.
- Doc 04 §3: "≤ 15 s / 250 m vanha" becomes a write target with the guarantee of §10.1.
- Doc 04 §5 invariant 3 ("after a restore quality is at least `incomplete`") holds through CS11; no edit.

### 17.3 Doc 07

- S19 ("0 points, STOP: `distanceM = 0`, quality `incomplete`, no exception") stays valid for the engine. Added for the lifecycle: "STOP before the first accepted fix returns to IDLE without a record and without a result (`notify(no_fix)`, GPS-04A ST-1)."
- S17 ("permission revoked: INTERRUPTED, source stopped, quality `incomplete`") holds through R22 and CS9; no edit.

## 18. DECISIONS REQUIRED

| ID | Decision | Recommended safe default | Residual risk |
| --- | --- | --- | --- |
| R1-D1 | Is a per-request monotonic bracket admissible acquisition evidence for the browser (and iOS), as a separate decision beside the unchanged GPS-AD-05 (working name GPS-AD-07)? | define `request_bracket`, keep it disabled; enable per browser only after GPS-08 F-1…F-6 | enabled: up to about 1 km per recovery as `good` (stale first position); disabled: browser measuring ends at the first gap, hidden page or restore |
| R1-D2 | Approve GPS-03-E1 (closes D-R3-1) | approve | hard 20 s step; isolated fixes between pauses stay `degraded` |
| R1-D3 | Approve GPS-03-E2 | approve | none found |
| R1-D4 | Approve GPS-03-E3 (closes D-R3-2 for open intervals) | approve as a separate change | more trips `degraded`; the 5 % rule still applies to closed single intervals |
| R1-D5 | Interruption declared to the engine at entry; no quality overlay anywhere | approve with §17.1 rule 5 | `interruptedDurationMs` stays 0; the span is a display value |
| R1-D6 | Persistence wording and limits (§10.2), minimised record (§10.3), record limit (§10.8) | targets 15 s / 250 m with the acknowledgement watch; minimise; queue with `maxStoredRecords` 5 recommended, `maxStoredRecords` 1 until decided | no recoverability guarantee; eviction unverified |
| R1-D7 | Amendments of §17 | accept with this document | – |
| R1-D8 | Controller constants (below) | provisional; calibrate in GPS-08 | a wrong tolerance fails closed (measurement unusable), not open |
| R1-D9 | D-03 with the browser limitation of §16.1 | confirm, or tie to R1-D1 | product expectation |
| D-R3-1 | Time between START or RESUME and the first accepted fix | initial wait: not measurement time and not unobserved time in either mode (CS2, TM-5), which changes the doc 03 §9.3 safe default (§17.1); resume wait: unobserved time with E1 (R1-D2) | a slow cold start is invisible in quality; it is visible only as `acquire_slow` |
| D-R3-2 | Trailing unobserved period | closed by R1-D4; without E3 it stays `good` with unobserved time shown | as R1-D4 |
| D-R3-3 | Groups with a covered step each stay `degraded` | keep; GPS-08 data decides | as doc 03 §9.3 |
| D-R3-4 | No recovery without acquisition evidence | closed by this design: R16 ends as `incomplete`; former D-R3-4a closed by binding decision 3 (GPS-AD-05 unchanged); former D-R3-4b is R1-D1 | as R1-D1 |
| D-04A-1 | `maxFixAgeMs` 10 s | withdrawn together with wall-derived evidence; replaced by `maxBracketMs` (R1-D8) | – |
| D-04A-2 | `suspendToleranceMs` 5 s | accept provisionally (R1-D8) | suspends under 5 s add at most 5 s × speed |
| D-04A-3 | An attempt without an accepted fix is not stored | accept (structural, ST-1); doc 07 S19 amended (§17.3) | – |
| D-04A-4 | Input selection: fixes rejected by the fresh engines of CS2 and fixes dropped by controller gates do not reach `rejectedCounts` (TM-5) | accept: they never were observations of the measurement, and feeding them would add `clock_skew` for reasons the controller already knows (doc 12 A7) | many inaccurate fixes during a cold start do not show as `rejected_ratio` |
| O-1 | Mock-location handling (doc 05 T1, D-07: the flag lowers the class, it does not block measuring) MUST NOT become a lifecycle quality override (P4) | a future engine input (a separately approved engine change in GPS-05b) through which the engine itself lowers the class; the lifecycle never changes quality | open: no engine input exists today, so GPS-05b cannot ship mock-location handling without that change |

Provisional constants (R1-D8): `acquireTimeoutMs` 60 s; `sourceOnTimeoutMs` 10 min; `maxBracketMs` 10 s; `suspendToleranceMs` 5 s; `wallToleranceMs` 1 s; `clockJitterMarginMs` 3 ms; `rebaseRetryMax` 2; drop-first-callback policy (G5) off; timer resolution limit 1 ms; `persistIntervalMs` 15 s; distance trigger 250 m; `persistStallMs` 45 s; unsaved-distance alarm 500 m; `maxBufferedFixes` 30; `localRecordMaxAgeDays` 7; `maxStoredRecords` 1 until R1-D6 (5 recommended); `maxDistanceM` 2 000 000; `durationToleranceMs` 60 s.

### 18.1 Owner decisions (GPS-04A-CLOSE, 12.12.2026)

| ID | Decision |
| --- | --- |
| R1-D1 | `request_bracket` (`generation_bound`) is defined and stays disabled |
| R1-D2, R1-D3, R1-D4 | E1, E2 and E3 approved |
| R1-D5 | Interruption is declared directly to the engine |
| R1-D6 | One measurement record (`maxStoredRecords` = 1), no queue; an unfinished record is never silently overwritten |
| R1-D7 | §17 amendments accepted |
| R1-D8 | Controller constants accepted as provisional until GPS-08 field testing |
| R1-D9 | D-03 accepted with the browser limitation of §16.1 |
| D-R3-1 | The initial wait is not active measurement time; the RESUME wait is separated from active time; unobserved distance is never estimated |
| O-1 | Mock-location handling is moved to a later phase |
| Invariants | GPS-AD-05 unchanged; no persistent storing or sending of GPS coordinates |

### 18.2 Snapshot compatibility (E1, E3)

- New engine, old snapshot: a missing `pausedDurationMs` reads as 0 (E1-R10) and a missing `unobserved_open` leaves no open tail.
- Old engine, new snapshot: `restoreFromSnapshot` at 34300ec ignores the unknown key and the unknown reason. A rollback would therefore dilute `gap_ratio` and could restore a `degraded` trailing tail as `good`. No record is persisted before GPS-04B, and E1–E3 are implemented first, so no such record exists today. GPS-04B MUST reject, not restore, a record whose `schemaVersion` is newer than the running build.
- `unobserved_open` is not sticky (the next accepted fix clears it) but it is part of the stored snapshot reasons (MI-1). Restoring it MUST set `unresolvedTail`; this is new restore code in E3.
- An edited record with `pausedDurationMs` above `durationMs` fails the SG-2 bound `gapDurationMs ≤ durationMs − pausedDurationMs`.

## 19. Change log (versus the previous draft with chapters 1–14)

- One document voice; the chapter-13 and chapter-14 amendment layers are merged; the decision lists of former §12 and §13.1 are replaced by §18.
- One 12-state table (§6) with RESUMING, initial and segment phases of ACQUIRING, profile capability guards and E-dependent rows; pseudo-events and malformed rows removed.
- Interruption declared to the engine at INTERRUPTED entry (`tick`, `markInterruption(t, t)`, snapshot, discard); RESUME restores without a second mark (doc 12 H1). All view and record quality overlays and the overlay code `ended_unobserved` are removed; trailing unobserved time is the planned engine reason `unobserved_open` (E3).
- Machine-side `resumeWaitMs` and every other parallel time counter removed; the resume wait is E1.
- `derived_wall` evidence, `maxFixAgeMs` and the evidence-starvation rule removed; evidence levels `none`, `request_bracket` (doc 12 `generation_bound`), `native_monotonic`; recovery requires E1 and E2.
- Counter-based gate inference and the machine copy of the pair tolerance replaced by `engineStatus` (E2).
- No engine before the first accepted fix; a record is created at the first accepted fix.
- RESUME engine calls defined once (CS6, CS10) at the RESUME stamp, executed at SOURCE_STARTED.
- Events stamped at enqueue; native layer stamps user commands; clock-domain derivation instead of the "6 ms offset" test.
- Maximum duration on engine `durationMs` plus a wall guard that adds no class; persistence "15 s / 250 m" is a target; record minimisation and value bounds added; one record versus queue resolved as a recommendation.
- Independent review F1–F15: STOP, fall-through and timer rows R51–R58 with precedence PR-1 … PR-4; full EP and SP effect sets and lock release; gates assigned to controller or reducer; INTERRUPTED class taken from the engine by restore; `durationMs` bound re-derived; exact record-limit predicate (`maxStoredRecords`); §13.1 self-contained; D-R3-1 and D-04A-4 decisions; GP fails closed; `unobserved_open` non-sticky but stored; O-1 limited to an engine input; histogram collapse only for non-resumable records; doc 03 rule 6 and doc 07 S19 amendments; traceability table; browser `started`, STARTING and RESUMING bounds, profile B stamps, CANCEL after a send, cross-tab lock for closed records; notify code set.
- Delta review N1–N9: R16 is EP only; Wake Lock owned by the controller and tied to `startSource`/`stopSource`; drops at dequeue; R17 check in R27; version re-check and write-ahead `everSent`; R47 and CS8 stamps; ONE record in GPS-04B; editorial fixes.
- Wrong reference "03 §9.3 item 6" removed; source-on set includes RESUMING; test matrix and acceptance unified (§14, §15).

## Appendix A. Engine-verified facts used as design inputs

| Fact | Source |
| --- | --- |
| A refused resume pair is permanent; tolerance 2 ms + elapsed/10 000 (+32 ms accepted, +33 ms refused after 300 s) | doc 12 T1.1 E-11, A5 |
| After the first accepted resume every later fix needs evidence | doc 12 T1.1 E-5 |
| A fix failing an evidence rule is counted `clock_skew` and degrades the class | doc 12 A7 |
| One bound per watch generation supports exactly one fix within 20 000 ms | doc 12 T1.2 |
| `startSegment` sets no floor; a fix from a pause under 20 s is accepted | doc 12 A6, C1 |
| `markInterruption(t, t)` at entry stores `incomplete ["interrupted"]`; a second mark after restore doubles the count | doc 12 H1 |
| A mark with bounds on an old epoch after restore is a silent no-op; restore without a mark shows no trace | doc 12 T7.1 row 10, D2 |
| A clean pause snapshot or a stripped `isSignalLost` bypasses the evidence rule | doc 12 D2, D3 |
| `restoreFromSnapshot` ignores unknown keys and has no upper bounds | doc 12 T5.3 |
| A monotonic suspend while walking adds an unobserved chord as distance | doc 12 C6 |
| A tick before the first accepted fix inflates `durationMs` | doc 12 H2 |
| Trailing silence up to 5 % of the duration ends `good` with no reason | doc 12 T4.1 |
| `snapshot.isSignalLost` is true during PAUSED and INTERRUPTED | review pass 1 experiment (former draft F12) |
| A tick at T followed by a fix stamped before T is rejected `out_of_order` | review pass 1 experiment (former draft F11) |
