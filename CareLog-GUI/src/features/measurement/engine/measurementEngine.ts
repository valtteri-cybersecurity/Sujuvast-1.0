// GPS signal processing engine (GPS-03).
// Pure functions: every step takes a state and returns a new state. No clock reads, no randomness,
// no I/O. Time comes only from the input. The state keeps the last accepted fix and the movement
// anchor, and fixed-size counters. Memory does not grow with the length of the measurement.
// Coordinates exist only inside EngineState. They never appear in a snapshot, an error code or a log.

import { distanceBetweenM, GeoPoint } from './geodesy';
import {
  ACCURACY_BUCKET_COUNT,
  addAccuracyToHistogram,
  copyAccuracyHistogram,
  createAccuracyHistogram,
  medianBucketIndex,
} from './accuracyHistogram';
import {
  DEFAULT_MEASUREMENT_CONFIG,
  MeasurementConfig,
  MeasurementResult,
  validateMeasurementConfig,
} from './measurementConfig';
import { classifyQuality, MeasurementQuality, QualityReason } from './qualityModel';

export type RejectReason =
  | 'invalid'
  | 'out_of_order'
  | 'duplicate'
  | 'clock_skew'
  | 'inaccurate'
  | 'throttled'
  | 'speed_outlier';

export type RejectedCounts = Record<RejectReason, number>;

const REJECT_REASONS: RejectReason[] = [
  'invalid',
  'out_of_order',
  'duplicate',
  'clock_skew',
  'inaccurate',
  'throttled',
  'speed_outlier',
];

// Shape of one location fix as the platform delivers it. The engine validates it again.
export interface LocationFix {
  latitudeDeg: number;
  longitudeDeg: number;
  accuracyM: number;
  // Acquisition time from the source, epoch milliseconds.
  timestampMs: number;
  // Monotonic receive time, milliseconds. Used for all time differences.
  monotonicMs: number;
}

// A simultaneous reading supplied by the trusted caller, not derived from a location fix.
export interface TrustedClockPair {
  timestampMs: number;
  monotonicMs: number;
}

// The last accepted fix or the movement anchor. Contains coordinates: never stored or sent.
export interface TrackPoint {
  point: GeoPoint;
  accuracyM: number;
  timestampMs: number;
  monotonicMs: number;
}

// A previous leg needs only geometry, uncertainty and elapsed time.
type MotionReference = readonly [point: GeoPoint, accuracyM: number, monotonicMs: number];

function motionReference(fix: TrackPoint): MotionReference {
  return [fix.point, fix.accuracyM, fix.monotonicMs];
}

// Opaque for callers. Only the engine functions in this file read and write it.
export interface EngineState {
  readonly config: MeasurementConfig;
  // Last accepted fix. Used for ordering, timing, clock checks and speed.
  readonly last: TrackPoint | null;
  // Movement reference. It moves only when the device really moves, not on noise.
  readonly anchor: TrackPoint | null;
  readonly lastAcquisitionMs: number | null;
  readonly pendingMovement: boolean;
  // Last fix is the endpoint of a tentative leg from the confirmed anchor.
  readonly pendingLeg: boolean;
  readonly reversalEndpoint: MotionReference | null;
  readonly confinedCandidate: Pick<TrackPoint, 'point' | 'accuracyM'> | null;
  readonly uncertainMotion: boolean;
  // Displacement from the anchor that is not confirmed yet. Cleared when confirmed movement
  // moves the anchor, because the next confirmed leg starts from the anchor and includes it.
  // A boundary (pause, interruption, signal loss, gap) turns it into uncertainMotion.
  readonly unconfirmedDisplacement: boolean;
  readonly motionReference: MotionReference | null;
  readonly anchorMovedMonotonicMs: number;
  // True after an interruption or a restore: the next accepted fix starts a new segment.
  readonly segmentBreak: boolean;
  readonly interruptionEndMs: number | null;
  readonly interruptionEndTimestampMs: number | null;
  readonly awaitingResumeClock: boolean;
  // True after resumeAfterInterruption refused a clock pair because the wall clock and the
  // monotonic clock disagree. Only then are fixes rejected by the resume gate clock faults.
  readonly resumeClockRefused: boolean;
  // True once any clock-unreliable observation was rejected, including a backwards wall clock
  // that is counted as out_of_order. Drives the clock_skew quality reason. Sticky.
  readonly clockFaultSeen: boolean;
  readonly consecutiveRejections: number;
  // Monotonic receive time of the first rejection caused by an unreliable clock since the
  // last accepted fix. A single bad timestamp starts it; the next accepted fix clears it.
  readonly clockFaultStartMs: number | null;
  // True once unreliable clock observations lasted longer than signalLostAfterMs.
  // Coverage of that period cannot be confirmed, so the measurement is incomplete. Sticky.
  readonly clockCoverageLost: boolean;
  // Reference fix of an open run of unobserved steps without displacement evidence. Later
  // unobserved steps are compared with it, so slow movement adds up instead of being forgotten.
  // It is only an accounting reference: it never adds distance. Contains coordinates.
  readonly coverageReference: TrackPoint | null;
  // True from an unobserved step until the next covered step or the first fix after a boundary.
  readonly awaitingCoverage: boolean;
  // True once two unobserved intervals followed each other without a covered step or a boundary
  // between them. The fix between them is an isolated sample: coverage cannot be shown. Sticky.
  readonly coverageLost: boolean;
  readonly distanceM: number;
  readonly gapChordM: number;
  readonly acceptedCount: number;
  readonly rejectedCounts: RejectedCounts;
  readonly gapCount: number;
  readonly gapDurationMs: number;
  readonly interruptionCount: number;
  readonly interruptedDurationMs: number;
  readonly durationMs: number;
  readonly observedMonotonicMs: number | null;
  readonly signalLost: boolean;
  readonly accuracyHistogram: number[];
}

// Safe to store and show: contains no coordinates.
export interface MeasurementSnapshot {
  distanceM: number;
  gapChordM: number;
  acceptedCount: number;
  rejectedCounts: RejectedCounts;
  gapCount: number;
  gapDurationMs: number;
  interruptionCount: number;
  interruptedDurationMs: number;
  durationMs: number;
  isStationary: boolean;
  isSignalLost: boolean;
  accuracyHistogram: number[];
  quality: MeasurementQuality;
  qualityReasons: QualityReason[];
}

interface TimeAdvance {
  durationMs: number;
  observedMonotonicMs: number;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function createRejectedCounts(): RejectedCounts {
  return {
    invalid: 0,
    out_of_order: 0,
    duplicate: 0,
    clock_skew: 0,
    inaccurate: 0,
    throttled: 0,
    speed_outlier: 0,
  };
}

function copyRejectedCounts(counts: RejectedCounts): RejectedCounts {
  return {
    invalid: counts.invalid,
    out_of_order: counts.out_of_order,
    duplicate: counts.duplicate,
    clock_skew: counts.clock_skew,
    inaccurate: counts.inaccurate,
    throttled: counts.throttled,
    speed_outlier: counts.speed_outlier,
  };
}

// Reads and checks an untrusted fix once. Returns null for any invalid field.
function readFix(input: unknown, maxAbsLatitudeDeg: number): TrackPoint | null {
  if (typeof input !== 'object' || input === null || Array.isArray(input)) {
    return null;
  }

  const source = input as Record<string, unknown>;
  const latitudeDeg = source.latitudeDeg;
  const longitudeDeg = source.longitudeDeg;
  const accuracyM = source.accuracyM;
  const timestampMs = source.timestampMs;
  const monotonicMs = source.monotonicMs;

  if (!isFiniteNumber(latitudeDeg) || !isFiniteNumber(longitudeDeg)) {
    return null;
  }
  if (!isFiniteNumber(accuracyM) || !isFiniteNumber(timestampMs) || !isFiniteNumber(monotonicMs)) {
    return null;
  }
  if (latitudeDeg < -maxAbsLatitudeDeg || latitudeDeg > maxAbsLatitudeDeg) {
    return null;
  }
  if (longitudeDeg < -180 || longitudeDeg > 180) {
    return null;
  }
  if (accuracyM <= 0) {
    return null;
  }
  if (timestampMs < 0 || monotonicMs < 0) {
    return null;
  }

  return {
    point: { latitudeDeg, longitudeDeg },
    accuracyM,
    timestampMs,
    monotonicMs,
  };
}

function createInitialState(config: MeasurementConfig): EngineState {
  return {
    config,
    last: null,
    lastAcquisitionMs: null,
    anchor: null,
    pendingMovement: false,
    pendingLeg: false,
    reversalEndpoint: null,
    motionReference: null,
    confinedCandidate: null,
    uncertainMotion: false,
    unconfirmedDisplacement: false,
    anchorMovedMonotonicMs: 0,
    segmentBreak: false,
    interruptionEndMs: null,
    interruptionEndTimestampMs: null,
    awaitingResumeClock: false,
    resumeClockRefused: false,
    clockFaultSeen: false,
    consecutiveRejections: 0,
    clockFaultStartMs: null,
    clockCoverageLost: false,
    coverageReference: null,
    awaitingCoverage: false,
    coverageLost: false,
    distanceM: 0,
    gapChordM: 0,
    acceptedCount: 0,
    rejectedCounts: createRejectedCounts(),
    gapCount: 0,
    gapDurationMs: 0,
    interruptionCount: 0,
    interruptedDurationMs: 0,
    durationMs: 0,
    observedMonotonicMs: null,
    signalLost: false,
    accuracyHistogram: createAccuracyHistogram(),
  };
}

// Adds the time from the last observed monotonic time to monotonicMs. Time never goes backwards.
function advanceTime(state: EngineState, monotonicMs: number): TimeAdvance {
  if (state.observedMonotonicMs === null) {
    return { durationMs: state.durationMs, observedMonotonicMs: monotonicMs };
  }
  if (monotonicMs <= state.observedMonotonicMs) {
    return { durationMs: state.durationMs, observedMonotonicMs: state.observedMonotonicMs };
  }
  const addedMs = monotonicMs - state.observedMonotonicMs;
  return { durationMs: state.durationMs + addedMs, observedMonotonicMs: monotonicMs };
}

// Creates the engine state. Returns an error for an invalid configuration, so the engine never runs outside its ranges.
export function createEngine(configInput: unknown): MeasurementResult<EngineState> {
  const config = validateMeasurementConfig(configInput);
  if (!config.ok) {
    return { ok: false, code: config.code };
  }
  return { ok: true, value: createInitialState(config.value) };
}

// Creates the engine state with the documented default configuration.
export function createDefaultEngine(): EngineState {
  return createInitialState(DEFAULT_MEASUREMENT_CONFIG);
}

// Counts a rejection that does not change the anchor or the consecutive counter.
function countRejection(state: EngineState, reason: RejectReason, consecutiveRejections: number): EngineState {
  const counts = copyRejectedCounts(state.rejectedCounts);
  counts[reason] += 1;
  return { ...state, rejectedCounts: counts, consecutiveRejections };
}

// Counts a rejection caused by an unreliable clock: a source clock that disagrees with the
// monotonic clock, a source clock that went backwards, or a fix that keeps arriving after
// the resume clock pair was refused because the clocks disagree. The anchor and the last fix never change here.
// One such rejection only degrades quality. If they continue for longer than signalLostAfterMs
// (the same limit that defines a signal loss), coverage of that period cannot be confirmed:
// the measurement becomes incomplete, the confirmation window closes and the next accepted
// fix starts a new segment, so no unobserved distance is ever added.
function rejectUnreliableClock(state: EngineState, reason: 'clock_skew' | 'out_of_order', fix: TrackPoint): EngineState {
  const counted = { ...countRejection(state, reason, state.consecutiveRejections), clockFaultSeen: true };
  let faultStartMs = fix.monotonicMs;
  if (state.clockFaultStartMs !== null) {
    faultStartMs = state.clockFaultStartMs;
  }
  if (state.clockCoverageLost) {
    return { ...counted, clockFaultStartMs: faultStartMs };
  }
  if (fix.monotonicMs - faultStartMs <= state.config.signalLostAfterMs) {
    return { ...counted, clockFaultStartMs: faultStartMs };
  }
  return {
    ...discardPending(settleOpenSignalLoss(counted, counted.observedMonotonicMs)),
    clockFaultStartMs: faultStartMs,
    clockCoverageLost: true,
    segmentBreak: true,
  };
}

// Applies one accepted fix. The anchor and the added distance are given by the caller.
function commitAccepted(
  state: EngineState,
  fix: TrackPoint,
  anchor: TrackPoint,
  anchorMovedMonotonicMs: number,
  addedDistanceM: number,
): EngineState {
  const time = advanceTime(state, fix.monotonicMs);
  return {
    ...state,
    last: fix,
    anchor,
    anchorMovedMonotonicMs,
    segmentBreak: false,
    consecutiveRejections: 0,
    clockFaultStartMs: null,
    awaitingCoverage: false,
    distanceM: state.distanceM + addedDistanceM,
    acceptedCount: state.acceptedCount + 1,
    accuracyHistogram: addAccuracyToHistogram(state.accuracyHistogram, fix.accuracyM),
    durationMs: time.durationMs,
    observedMonotonicMs: time.observedMonotonicMs,
    signalLost: false,
  };
}

// Starts a new segment at fix. No distance is added between the previous fix and this one.
function acceptAsNewSegment(state: EngineState, fix: TrackPoint): EngineState {
  return commitAccepted(discardPending(state), fix, fix, fix.monotonicMs, 0);
}

// A boundary closes the confirmation window without adding an unresolved leg.
function discardPending(state: EngineState): EngineState {
  return {
    ...state,
    uncertainMotion: hasUnconfirmedMotion(state),
    unconfirmedDisplacement: false,
    pendingLeg: false,
    pendingMovement: false,
    reversalEndpoint: null,
    motionReference: null,
    confinedCandidate: null,
  };
}

function hasUnconfirmedMotion(state: EngineState): boolean {
  if (state.uncertainMotion || state.unconfirmedDisplacement) {
    return true;
  }
  return state.pendingLeg || state.pendingMovement || state.reversalEndpoint !== null;
}

// Counts a rejection of a fix that breaks the time or speed rules.
// After maxConsecutiveOutliers such rejections in a row, the engine assumes the anchor was wrong
// (for example a ferry or a long jump). It moves the anchor to the newest accurate fix and counts a gap.
// Without this rule one bad fix could block all later fixes.
function rejectCounted(state: EngineState, fix: TrackPoint, reason: 'speed_outlier'): EngineState {
  const attempts = state.consecutiveRejections + 1;
  if (attempts < state.config.maxConsecutiveOutliers) {
    return countRejection(state, reason, attempts);
  }
  if (fix.accuracyM > state.config.maxAccuracyM) {
    return countRejection(state, reason, attempts);
  }
  return rebaseOnFix(state, fix);
}

// Moves the anchor to fix and counts a gap. The time since the last accepted fix is gap time, not distance.
function rebaseOnFix(state: EngineState, fix: TrackPoint): EngineState {
  let gapAddedMs = 0;
  if (state.last !== null) {
    if (fix.monotonicMs > state.last.monotonicMs) {
      gapAddedMs = fix.monotonicMs - state.last.monotonicMs;
    }
  }
  const accepted = acceptAsNewSegment(state, fix);
  const rebased: EngineState = {
    ...accepted,
    coverageReference: null,
    gapCount: state.gapCount + 1,
    gapDurationMs: state.gapDurationMs + gapAddedMs,
  };
  if (gapAddedMs > state.config.maxGapMs || state.signalLost) {
    return markUnobservedInterval(state, rebased);
  }
  // A short run of rejected jumps is a position fault, not an unobserved interval of the
  // coverage chain. Its time is still gap time and it is a counted gap, but it neither
  // starts nor ends a wait for coverage.
  return { ...rebased, awaitingCoverage: state.awaitingCoverage };
}

// Records that the interval that ended with the fix accepted in `accepted` was not observed.
// One unobserved interval between covered steps is only a gap. A second one that follows
// without a covered step or a boundary in between leaves an isolated fix, which cannot show
// any movement state: coverage is lost and stays lost.
function markUnobservedInterval(before: EngineState, accepted: EngineState): EngineState {
  let coverageLost = before.coverageLost;
  if (before.awaitingCoverage) {
    coverageLost = true;
  }
  return { ...accepted, awaitingCoverage: true, coverageLost };
}

// Handles a fix whose step from the last accepted fix is not observed: the interval is longer
// than maxGapMs, a signal loss was detected, or the chord is a gap. A new segment starts at the
// fix and nothing is added to distanceM. The elapsed time is always gap time. A gap is counted
// only when the positions show real displacement.
function acceptUnobservedStep(
  state: EngineState,
  fix: TrackPoint,
  last: TrackPoint,
  chordM: number,
  elapsedMs: number,
  isGap: boolean,
): EngineState {
  // Two tests look for real displacement, and either one is enough. The first test compares the
  // fix with the last fix. The second test compares the fix with the start of the open unobserved
  // run, so slow movement over several unobserved steps adds up. Both distances are straight-line
  // lower bounds of the same unobserved stretch: the larger one is used and the stretch is counted
  // once. Neither test adds anything to distanceM.
  let hasDisplacement = isGap;
  let displacementM = chordM;
  let lastFixEvidence = false;
  if (chordM > movementThresholdM(state.config, last.accuracyM, fix.accuracyM)) {
    hasDisplacement = true;
    lastFixEvidence = true;
  }
  let reference = last;
  if (!isGap && state.coverageReference !== null) {
    const fromReference = distanceBetweenM(state.coverageReference.point, fix.point);
    if (fromReference.ok) {
      reference = state.coverageReference;
      if (fromReference.value > movementThresholdM(state.config, reference.accuracyM, fix.accuracyM)) {
        hasDisplacement = true;
        if (!lastFixEvidence || fromReference.value > chordM) {
          displacementM = fromReference.value;
        }
      }
    }
  }

  const accepted = acceptAsNewSegment(state, fix);
  let next: EngineState = { ...accepted, gapDurationMs: state.gapDurationMs + elapsedMs };
  if (hasDisplacement) {
    next = {
      ...next,
      coverageReference: null,
      gapCount: state.gapCount + 1,
      gapChordM: state.gapChordM + displacementM,
    };
  } else {
    next = { ...next, coverageReference: reference };
  }
  return markUnobservedInterval(state, next);
}

// Time after the last accepted fix that a detected signal loss has left without any fix.
// Zero during a pause and before a segment has started.
function openUnobservedMs(state: EngineState, untilMs: number | null): number {
  if (!state.signalLost || state.segmentBreak || state.last === null || untilMs === null) {
    return 0;
  }
  if (untilMs <= state.last.monotonicMs) {
    return 0;
  }
  return untilMs - state.last.monotonicMs;
}

// A boundary (pause or interruption) ends an open signal loss without a closing fix.
// Its time is accounted here once, because the next accepted fix starts a new segment.
function settleOpenSignalLoss(state: EngineState, untilMs: number | null): EngineState {
  const openMs = openUnobservedMs(state, untilMs);
  if (openMs === 0) {
    return state;
  }
  let coverageLost = state.coverageLost;
  if (state.awaitingCoverage) {
    coverageLost = true;
  }
  return { ...state, gapDurationMs: state.gapDurationMs + openMs, coverageLost };
}

// Minimum movement that counts as real movement, accounting for both accuracy radii.
function movementThresholdM(config: MeasurementConfig, anchorAccuracyM: number, fixAccuracyM: number): number {
  const scaledM = config.accuracyFactor * Math.hypot(anchorAccuracyM, fixAccuracyM);
  if (scaledM > config.minMoveM) {
    return scaledM;
  }
  return config.minMoveM;
}

// Compare the observation with forward motion extrapolated from two accepted points.
// The cosine rule uses short geodesic chords, including crossings of the date line.
function followsMotion(from: MotionReference, via: TrackPoint, to: TrackPoint,
  firstM: number, secondM: number, diagonalM: number): boolean {
  if (firstM === 0) {
    return false;
  }
  const timeRatio = (to.monotonicMs - via.monotonicMs) / (via.monotonicMs - from[2]);
  // Slowing down on the established course does not require travelling to the
  // predicted endpoint. Compare to the nearest point on that forward segment.
  const twiceDot = diagonalM ** 2 - firstM ** 2 - secondM ** 2;
  const ratio = Math.max(0, Math.min(timeRatio, twiceDot / (2 * firstM ** 2)));
  const residualSquared = secondM ** 2 + ratio ** 2 * firstM ** 2 - ratio * twiceDot;
  const tolerance = Math.min(timeRatio * firstM / 2,
    Math.hypot(ratio * from[1], (1 + ratio) * via.accuracyM, to.accuracyM));
  return residualSquared <= tolerance ** 2;
}

// Handles a fix that follows an accepted fix in the same segment: speed, gap, then movement.
function acceptContinuation(
  state: EngineState,
  fix: TrackPoint,
  last: TrackPoint,
  anchor: TrackPoint,
): EngineState {
  const config = state.config;
  const chord = distanceBetweenM(last.point, fix.point);
  if (!chord.ok) {
    // Longer than one pair can measure: not a plausible single step.
    return rejectCounted(state, fix, 'speed_outlier');
  }

  // Accuracy of both fixes is allowed as slack, so noisy fixes are not rejected as jumps.
  const slackM = last.accuracyM + fix.accuracyM;
  const effectiveM = Math.max(0, chord.value - slackM);
  const elapsedMs = fix.monotonicMs - last.monotonicMs;
  const speedMps = effectiveM / (elapsedMs / 1000);
  if (speedMps > config.maxSpeedMps) {
    return rejectCounted(state, fix, 'speed_outlier');
  }

  let isGap = false;
  if (chord.value > config.maxSegmentLengthM) {
    isGap = true;
  }
  if (elapsedMs > config.maxGapMs && chord.value > config.gapMinDistanceM) {
    isGap = true;
  }
  if (isGap || elapsedMs > config.maxGapMs || state.signalLost) {
    // The step from the last fix is not observed.
    return acceptUnobservedStep(state, fix, last, chord.value, elapsedMs, isGap);
  }

  // An agreed position on the far side of the anchor confirms a reversal. A
  // return to the anchor followed by a stop leaves the excursion unconfirmed.
  if (state.reversalEndpoint !== null) {
    const peak = state.reversalEndpoint;
    const outbound = distanceBetweenM(anchor.point, peak[0]);
    const returnLeg = distanceBetweenM(peak[0], fix.point);
    const fromAnchor = distanceBetweenM(anchor.point, fix.point);
    state = { ...state, reversalEndpoint: null };
    if (outbound.ok && returnLeg.ok && fromAnchor.ok && outbound.value > 0) {
      const reverseProgress = (returnLeg.value ** 2 - outbound.value ** 2 - fromAnchor.value ** 2) /
        (2 * outbound.value);
      // The recovery fix corroborates the turn and the preceding return fix.
      const priorReturn = distanceBetweenM(peak[0], last.point);
      if (reverseProgress > Math.hypot(anchor.accuracyM, fix.accuracyM) && priorReturn.ok) {
        return commitAccepted({ ...state, pendingLeg: true, motionReference: peak, unconfirmedDisplacement: false },
          fix, last, last.monotonicMs, outbound.value + priorReturn.value);
      }
    }
  }

  if (state.pendingLeg) {
    const previous = distanceBetweenM(anchor.point, last.point);
    const diagonal = distanceBetweenM(anchor.point, fix.point);
    state = { ...state, pendingLeg: false };
    if (previous.ok && diagonal.ok) {
      // An onward or lateral fix, or a fresh fix within the endpoint's
      // uncertainty region, supports the previous leg. A return to the
      // anchor does not corroborate that leg.
      const nearEndpoint = chord.value <= Math.min(previous.value / 2, Math.hypot(last.accuracyM, fix.accuracyM));
      const onward = diagonal.value ** 2 >= previous.value ** 2 + chord.value ** 2;
      if (nearEndpoint || onward) {
        const reference = motionReference(anchor);
        state = { ...state, distanceM: state.distanceM + previous.value, motionReference: reference,
          anchorMovedMonotonicMs: last.monotonicMs, unconfirmedDisplacement: false };
        anchor = last;
      } else {
        const returnToAnchor = diagonal.value <= previous.value / 2;
        if (returnToAnchor) {
          return commitAccepted({ ...state, reversalEndpoint: motionReference(last), motionReference: null },
            fix, anchor, state.anchorMovedMonotonicMs, 0);
        }
      }
    }
  }

  const moved = distanceBetweenM(anchor.point, fix.point);
  if (!moved.ok) {
    return rejectCounted(state, fix, 'speed_outlier');
  }
  const thresholdM = movementThresholdM(config, anchor.accuracyM, fix.accuracyM);
  if (state.motionReference !== null) {
    const previousStep = distanceBetweenM(state.motionReference[0], anchor.point);
    const total = distanceBetweenM(state.motionReference[0], fix.point);
    if (previousStep.ok && total.ok && moved.value > Math.hypot(anchor.accuracyM, fix.accuracyM) &&
        followsMotion(state.motionReference, anchor, fix, previousStep.value, moved.value, total.value) &&
        total.value * total.value > previousStep.value * previousStep.value + moved.value * moved.value) {
      return commitAccepted({ ...state, pendingLeg: true, pendingMovement: false }, fix, anchor, state.anchorMovedMonotonicMs, 0);
    }
    state = { ...state, motionReference: null };
  }
  // Repeated samples in one uncertainty region are not independent evidence of
  // travel. Hold the first crossing until a subsequent distinct region supports
  // onward progress. A small real loop can consequently be underreported.
  if (state.confinedCandidate !== null) {
    const crossing = state.confinedCandidate;
    const onward = distanceBetweenM(crossing.point, fix.point);
    const first = distanceBetweenM(anchor.point, crossing.point);
    if (moved.value <= thresholdM) {
      state = { ...state, confinedCandidate: null, pendingMovement: false };
    } else if (first.ok && onward.ok &&
        onward.value > movementThresholdM(config, crossing.accuracyM, fix.accuracyM) &&
        moved.value > thresholdM + movementThresholdM(config, crossing.accuracyM, fix.accuracyM) &&
        moved.value ** 2 >= first.value ** 2 + onward.value ** 2) {
      state = { ...state, confinedCandidate: null };
    } else {
      return commitAccepted(state, fix, anchor, state.anchorMovedMonotonicMs, 0);
    }
  } else if (!state.pendingMovement && moved.value > thresholdM &&
      chord.value <= Math.hypot(last.accuracyM, fix.accuracyM)) {
    const candidate = { point: fix.point, accuracyM: fix.accuracyM };
    return commitAccepted({ ...state, confinedCandidate: candidate, unconfirmedDisplacement: true },
      fix, anchor, state.anchorMovedMonotonicMs, 0);
  }
  if (fix.monotonicMs - anchor.monotonicMs >= config.stationaryAfterMs &&
      moved.value > fix.accuracyM) {
    state = { ...state, unconfirmedDisplacement: true };
  }
  if (moved.value > thresholdM) {
    if (state.pendingMovement) {
      const previousMoved = distanceBetweenM(anchor.point, last.point);
      const between = distanceBetweenM(last.point, fix.point);
      if (previousMoved.ok && between.ok &&
          moved.value * moved.value >= previousMoved.value * previousMoved.value + between.value * between.value) {
        const reference = motionReference(anchor);
        const pendingLeg = between.value > Math.hypot(last.accuracyM, fix.accuracyM) &&
          followsMotion(reference, last, fix, previousMoved.value, between.value, moved.value);
        const pendingMovement = !pendingLeg && between.value > movementThresholdM(config, last.accuracyM, fix.accuracyM);
        return commitAccepted({ ...state, pendingLeg, pendingMovement, motionReference: reference,
          unconfirmedDisplacement: false }, fix, last, last.monotonicMs, previousMoved.value);
      }
    }
    return commitAccepted({ ...state, pendingMovement: true }, fix, anchor, state.anchorMovedMonotonicMs, 0);
  }
  // Noise or standing still: the anchor stays, so slow drift adds no distance.
  return commitAccepted({ ...state, pendingMovement: false }, fix, anchor, state.anchorMovedMonotonicMs, 0);
}

// Feeds one platform fix into the engine. Invalid or rejected fixes only change the rejection counters.
// Returns a new state. The input value is never stored in the state unless it is accepted.
// The caller may attest acquisition on the same monotonic clock as receipt. Required
// after recovery: an epoch timestamp alone cannot disambiguate a wall-clock rollback.
export function addFix(state: EngineState, input: unknown, acquiredMonotonicMs?: number): EngineState {
  const fix = readFix(input, state.config.maxAbsLatitudeDeg);
  if (fix === null) {
    return countRejection(state, 'invalid', state.consecutiveRejections);
  }
  if (state.awaitingResumeClock) {
    // Fixes delivered before a resume (for example during a pause or before a late resume)
    // are not clock faults. After a resume refused for clock disagreement they are.
    if (state.resumeClockRefused) {
      return rejectUnreliableClock(state, 'clock_skew', fix);
    }
    return countRejection(state, 'clock_skew', state.consecutiveRejections);
  }
  if (state.interruptionEndMs !== null && fix.monotonicMs < state.interruptionEndMs) {
    return countRejection(state, 'out_of_order', state.consecutiveRejections);
  }
  if (state.interruptionEndTimestampMs !== null && fix.timestampMs < state.interruptionEndTimestampMs) {
    return countRejection(state, 'out_of_order', state.consecutiveRejections);
  }
  if (state.observedMonotonicMs !== null && fix.monotonicMs < state.observedMonotonicMs) {
    return countRejection(state, 'out_of_order', state.consecutiveRejections);
  }

  const last = state.last;
  const lateCallback = last !== null && fix.monotonicMs - last.monotonicMs > state.config.signalLostAfterMs;
  if (acquiredMonotonicMs !== undefined || lateCallback || state.interruptionEndTimestampMs !== null) {
    if (!isFiniteNumber(acquiredMonotonicMs) || acquiredMonotonicMs < 0 ||
        acquiredMonotonicMs > fix.monotonicMs || fix.monotonicMs - acquiredMonotonicMs > state.config.signalLostAfterMs) {
      return countRejection(state, 'clock_skew', state.consecutiveRejections);
    }
    // A buffered callback cannot retroactively fill the loss interval, even
    // when it is delivered before the caller's next signal-loss tick.
    if (lateCallback && last !== null &&
        acquiredMonotonicMs < last.monotonicMs + state.config.signalLostAfterMs) {
      return countRejection(state, 'clock_skew', state.consecutiveRejections);
    }
    if ((state.interruptionEndMs !== null && acquiredMonotonicMs < state.interruptionEndMs) ||
        (last !== null && state.lastAcquisitionMs !== null && acquiredMonotonicMs <= state.lastAcquisitionMs &&
         fix.timestampMs > last.timestampMs)) {
      return countRejection(state, 'out_of_order', state.consecutiveRejections);
    }
  }
  if (last !== null) {
    if (fix.timestampMs === last.timestampMs) {
      return countRejection(state, 'duplicate', state.consecutiveRejections);
    }
    if (fix.monotonicMs <= last.monotonicMs) {
      return countRejection(state, 'out_of_order', state.consecutiveRejections);
    }
    if (fix.timestampMs < last.timestampMs) {
      // Received in order, but the source clock is behind the last accepted fix.
      return rejectUnreliableClock(state, 'out_of_order', fix);
    }
    const deltaTimestampMs = fix.timestampMs - last.timestampMs;
    const deltaMonotonicMs = fix.monotonicMs - last.monotonicMs;
    const skewMs = Math.abs(deltaTimestampMs - deltaMonotonicMs);
    if (skewMs > state.config.maxClockSkewMs) {
      return rejectUnreliableClock(state, 'clock_skew', fix);
    }
  }

  if (fix.accuracyM > state.config.maxAccuracyM) {
    return countRejection(state, 'inaccurate', state.consecutiveRejections);
  }

  if (last !== null) {
    if (fix.monotonicMs - last.monotonicMs < state.config.minIntervalMs) {
      return countRejection(state, 'throttled', state.consecutiveRejections);
    }
  }

  const prior = state;
  // A defined acquisition time passed the checks above, so it is a finite number here.
  let lastAcquisitionMs: number | null = null;
  if (acquiredMonotonicMs !== undefined) {
    lastAcquisitionMs = acquiredMonotonicMs;
  }
  state = { ...state, lastAcquisitionMs };
  const anchor = state.anchor;
  if (last === null || anchor === null || state.segmentBreak) {
    // A pause, an interruption or a restore separates the parts of a measurement.
    return acceptAsNewSegment({ ...state, coverageReference: null }, fix);
  }
  const next = acceptContinuation(state, fix, last, anchor);
  if (next.last === last) {
    return { ...next, lastAcquisitionMs: prior.lastAcquisitionMs };
  }
  if (next.coverageReference !== null && next.distanceM > prior.distanceM) {
    // Confirmed movement is measured again: the open unobserved run is closed.
    return { ...next, coverageReference: null };
  }
  return next;
}

// Records a time without a valid fix, for example when the app was paused or the location permission was revoked.
// The interrupted time is kept apart from the measured distance. The next accepted fix starts a new segment.
export function markInterruption(state: EngineState, fromMs: number, toMs: number): EngineState {
  if (!isFiniteNumber(fromMs) || !isFiniteNumber(toMs)) {
    return state;
  }
  if (fromMs < 0 || toMs < fromMs) {
    return state;
  }
  let previousEndMs = 0;
  if (state.interruptionEndMs !== null) {
    previousEndMs = state.interruptionEndMs;
  }
  let openUntilMs = state.observedMonotonicMs;
  if (openUntilMs !== null && openUntilMs > fromMs) {
    openUntilMs = fromMs;
  }
  return {
    ...discardPending(settleOpenSignalLoss(state, openUntilMs)),
    segmentBreak: true,
    interruptionEndMs: Math.max(previousEndMs, toMs),
    interruptionEndTimestampMs: null,
    awaitingResumeClock: true,
    resumeClockRefused: false,
    interruptionCount: state.interruptionCount + 1,
    interruptedDurationMs: state.interruptedDurationMs + (toMs - fromMs),
  };
}

// The pair must be sampled simultaneously by the trusted caller at or after interruption end.
// Missing, invalid or contradictory readings leave the engine unable to accept fixes.
export function resumeAfterInterruption(state: EngineState, clock: TrustedClockPair): EngineState {
  if (!state.awaitingResumeClock || state.interruptionEndMs === null ||
      typeof clock !== 'object' || clock === null ||
      !isFiniteNumber(clock.timestampMs) || !isFiniteNumber(clock.monotonicMs) ||
      clock.timestampMs < 0 || clock.monotonicMs < state.interruptionEndMs) {
    return state;
  }
  if (state.last !== null && clock.monotonicMs <= state.last.monotonicMs) {
    return state;
  }
  if (state.last !== null && clock.timestampMs <= state.last.timestampMs) {
    // The wall clock is behind the last accepted fix: the clocks disagree.
    return { ...state, resumeClockRefused: true };
  }
  if (state.observedMonotonicMs !== null && clock.monotonicMs < state.observedMonotonicMs) {
    return state;
  }
  if (state.last !== null) {
    let lastObservedMs = state.last.monotonicMs;
    if (state.lastAcquisitionMs !== null) {
      lastObservedMs = state.lastAcquisitionMs;
    }
    const elapsed = clock.monotonicMs - lastObservedMs;
    // Allow millisecond rounding and 100 ppm relative clock drift. Ambiguous latency
    // can keep the gate closed when no monotonic acquisition was available.
    if (Math.abs(clock.timestampMs - state.last.timestampMs - elapsed) > 2 + elapsed / 10000) {
      return { ...state, resumeClockRefused: true };
    }
  }
  return {
    ...state,
    interruptionEndMs: clock.monotonicMs,
    interruptionEndTimestampMs: clock.timestampMs,
    awaitingResumeClock: false,
    resumeClockRefused: false,
  };
}

// Requests a new segment, for example after a resume. The next accepted fix adds no distance.
export function startSegment(state: EngineState): EngineState {
  return { ...discardPending(settleOpenSignalLoss(state, state.observedMonotonicMs)), segmentBreak: true };
}

// Advances the time without a fix. Used to detect a signal loss and to keep the duration up to date.
export function tick(state: EngineState, monotonicMs: number): EngineState {
  if (!isFiniteNumber(monotonicMs) || monotonicMs < 0) {
    return state;
  }
  const time = advanceTime(state, monotonicMs);
  // A signal loss lasts until the next accepted fix.
  let signalLost = state.signalLost;
  if (state.last !== null) {
    // After an interruption, signal loss is measured from the interruption end, not from
    // the last fix before it. Otherwise a tick after a valid resume would lock the gate again.
    let referenceMs = state.last.monotonicMs;
    if (state.interruptionEndMs !== null && state.interruptionEndMs > referenceMs) {
      referenceMs = state.interruptionEndMs;
    }
    if (time.observedMonotonicMs - referenceMs > state.config.signalLostAfterMs) {
      signalLost = true;
    }
  }
  const newSignalLoss = signalLost && !state.signalLost;
  // A new signal loss closes the confirmation window and requires a trusted resume clock.
  let base = state;
  let interruptionEndMs = state.interruptionEndMs;
  let interruptionEndTimestampMs = state.interruptionEndTimestampMs;
  let resumeClockRefused = state.resumeClockRefused;
  if (newSignalLoss) {
    base = discardPending(state);
    interruptionEndMs = time.observedMonotonicMs;
    interruptionEndTimestampMs = null;
    resumeClockRefused = false;
  }
  return {
    ...base,
    durationMs: time.durationMs,
    observedMonotonicMs: time.observedMonotonicMs,
    signalLost,
    awaitingResumeClock: state.awaitingResumeClock || newSignalLoss,
    interruptionEndMs,
    interruptionEndTimestampMs,
    resumeClockRefused,
  };
}

// True when the device has not moved beyond its threshold for stationaryAfterMs.
function isStationary(state: EngineState): boolean {
  if (state.last === null || state.observedMonotonicMs === null) {
    return false;
  }
  const stillForMs = state.observedMonotonicMs - state.anchorMovedMonotonicMs;
  return stillForMs >= state.config.stationaryAfterMs;
}

// Share of rejected fixes. Throttled fixes are ignored by design and do not count.
function rejectedRatio(counts: RejectedCounts, acceptedCount: number): number {
  const rejected =
    counts.invalid +
    counts.out_of_order +
    counts.duplicate +
    counts.clock_skew +
    counts.inaccurate +
    counts.speed_outlier;
  const total = acceptedCount + rejected;
  if (total === 0) {
    return 0;
  }
  return rejected / total;
}

// Builds the safe summary of the current state. It contains no coordinates.
export function snapshot(state: EngineState): MeasurementSnapshot {
  const durationMs = Math.round(state.durationMs);
  const distanceM = Math.round(state.distanceM);
  // A signal loss that is still open has no closing fix yet. Its time is unobserved time.
  const openMs = openUnobservedMs(state, state.observedMonotonicMs);
  const gapDurationMs = state.gapDurationMs + openMs;
  let coverageLost = state.coverageLost;
  if (openMs > 0 && state.awaitingCoverage) {
    coverageLost = true;
  }
  const quality = classifyQuality({
    acceptedCount: state.acceptedCount,
    rejectedRatio: rejectedRatio(state.rejectedCounts, state.acceptedCount),
    interruptionCount: state.interruptionCount,
    durationMs,
    maxDurationMs: state.config.maxDurationMs,
    gapCount: state.gapCount,
    gapDurationMs,
    coverageLost,
    uncertainMotion: hasUnconfirmedMotion(state),
    clockSkewCount: state.rejectedCounts.clock_skew,
    clockFaultSeen: state.clockFaultSeen,
    clockCoverageLost: state.clockCoverageLost,
    medianBucket: medianBucketIndex(state.accuracyHistogram),
    distanceM,
    shortTripWarnM: state.config.shortTripWarnM,
  });

  return {
    distanceM,
    gapChordM: Math.round(state.gapChordM),
    acceptedCount: state.acceptedCount,
    rejectedCounts: copyRejectedCounts(state.rejectedCounts),
    gapCount: state.gapCount,
    gapDurationMs: Math.round(gapDurationMs),
    interruptionCount: state.interruptionCount,
    interruptedDurationMs: Math.round(state.interruptedDurationMs),
    durationMs,
    isStationary: isStationary(state),
    isSignalLost: state.signalLost,
    accuracyHistogram: copyAccuracyHistogram(state.accuracyHistogram),
    quality: quality.quality,
    qualityReasons: quality.reasons,
  };
}

function readNonNegativeNumber(source: Record<string, unknown>, key: string): number | null {
  const value = source[key];
  if (!isFiniteNumber(value)) {
    return null;
  }
  if (value < 0) {
    return null;
  }
  return value;
}

// Rebuilds an engine state from a stored snapshot. No anchor is restored, so the first fix after a restore starts a new segment.
// Distances are restored at snapshot precision (whole metres), so one restore can change the total by at most 0.5 m.
export function restoreFromSnapshot(snapshotInput: unknown, configInput: unknown): MeasurementResult<EngineState> {
  const config = validateMeasurementConfig(configInput);
  if (!config.ok) {
    return { ok: false, code: 'invalid_config' };
  }
  if (typeof snapshotInput !== 'object' || snapshotInput === null || Array.isArray(snapshotInput)) {
    return { ok: false, code: 'invalid_snapshot' };
  }

  const source = snapshotInput as Record<string, unknown>;
  const distanceM = readNonNegativeNumber(source, 'distanceM');
  const gapChordM = readNonNegativeNumber(source, 'gapChordM');
  const acceptedCount = readNonNegativeNumber(source, 'acceptedCount');
  const gapCount = readNonNegativeNumber(source, 'gapCount');
  const gapDurationMs = readNonNegativeNumber(source, 'gapDurationMs');
  const interruptionCount = readNonNegativeNumber(source, 'interruptionCount');
  const interruptedDurationMs = readNonNegativeNumber(source, 'interruptedDurationMs');
  const durationMs = readNonNegativeNumber(source, 'durationMs');
  if (
    distanceM === null ||
    gapChordM === null ||
    acceptedCount === null ||
    gapCount === null ||
    gapDurationMs === null ||
    interruptionCount === null ||
    interruptedDurationMs === null ||
    durationMs === null
  ) {
    return { ok: false, code: 'invalid_snapshot' };
  }

  const rawCounts = source.rejectedCounts;
  if (typeof rawCounts !== 'object' || rawCounts === null || Array.isArray(rawCounts)) {
    return { ok: false, code: 'invalid_snapshot' };
  }
  const countsSource = rawCounts as Record<string, unknown>;
  const rejectedCounts = createRejectedCounts();
  for (const reason of REJECT_REASONS) {
    const count = readNonNegativeNumber(countsSource, reason);
    if (count === null) {
      return { ok: false, code: 'invalid_snapshot' };
    }
    rejectedCounts[reason] = count;
  }

  const rawHistogram = source.accuracyHistogram;
  if (!Array.isArray(rawHistogram) || rawHistogram.length !== ACCURACY_BUCKET_COUNT) {
    return { ok: false, code: 'invalid_snapshot' };
  }
  const histogram = createAccuracyHistogram();
  for (let index = 0; index < ACCURACY_BUCKET_COUNT; index += 1) {
    const value = rawHistogram[index];
    if (!isFiniteNumber(value) || value < 0) {
      return { ok: false, code: 'invalid_snapshot' };
    }
    histogram[index] = value;
  }

  // An interrupted or signal-lost measurement must wait for a trusted resume clock.
  const needsResumeClock = interruptionCount > 0 || source.isSignalLost === true;
  let interruptionEndMs: number | null = null;
  if (needsResumeClock) {
    interruptionEndMs = 0;
  }

  const initial = createInitialState(config.value);
  return {
    ok: true,
    value: {
      ...initial,
      distanceM,
      gapChordM,
      acceptedCount,
      rejectedCounts,
      gapCount,
      gapDurationMs,
      interruptionCount,
      interruptedDurationMs,
      durationMs,
      accuracyHistogram: histogram,
      uncertainMotion: Array.isArray(source.qualityReasons) && source.qualityReasons.includes('uncertain_motion'),
      clockCoverageLost: Array.isArray(source.qualityReasons) && source.qualityReasons.includes('clock_coverage_lost'),
      clockFaultSeen: Array.isArray(source.qualityReasons) && source.qualityReasons.includes('clock_skew'),
      coverageLost: Array.isArray(source.qualityReasons) && source.qualityReasons.includes('coverage_lost'),
      awaitingResumeClock: needsResumeClock,
      interruptionEndMs,
    },
  };
}
