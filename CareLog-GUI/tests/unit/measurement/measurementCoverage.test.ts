import { describe, expect, it } from 'vitest';
import {
  addFix,
  createDefaultEngine,
  type EngineState,
  markInterruption,
  resumeAfterInterruption,
  type MeasurementSnapshot,
  restoreFromSnapshot,
  snapshot,
  startSegment,
  tick,
  type TrustedClockPair,
} from '../../../src/features/measurement/engine/measurementEngine';
import { DEFAULT_MEASUREMENT_CONFIG } from '../../../src/features/measurement/engine/measurementConfig';
import { distanceBetweenM } from '../../../src/features/measurement/engine/geodesy';
import {
  BASE_MONOTONIC_MS,
  BASE_TIMESTAMP_MS,
  CLEAN_ACCURACY_M,
  offsetPoint,
  type Origin,
  SeededRandom,
  SEA_ORIGIN,
  stationary,
  straightTrack,
  type SyntheticFix,
  trackAtTimes,
  withGap,
  withNoise,
} from './trackFactory';

// Regression tests for GPS-03-V-R3 finding M3: an unobserved interval (longer than maxGapMs or
// after a detected signal loss) must never disappear silently. Expected values come from the
// synthetic ground truth (track geometry, speeds and sampling intervals), never from engine output.

const MAX_GAP_MS = DEFAULT_MEASUREMENT_CONFIG.maxGapMs;
const SIGNAL_LOST_MS = DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs;
const SECOND_MS = 1000;
// Wall clock minus monotonic clock of every synthetic fix.
const CLOCK_OFFSET_MS = BASE_TIMESTAMP_MS - BASE_MONOTONIC_MS;

function feed(state: EngineState, fixes: SyntheticFix[]): EngineState {
  let current = state;
  for (const fix of fixes) {
    // Synthetic delivery is instantaneous, so monotonicMs is trusted acquisition evidence.
    current = addFix(current, fix, fix.monotonicMs);
  }
  return current;
}

function run(fixes: SyntheticFix[]): MeasurementSnapshot {
  return snapshot(feed(createDefaultEngine(), fixes));
}

function lastOf(fixes: SyntheticFix[]): SyntheticFix {
  return fixes[fixes.length - 1];
}

function endOf(fixes: SyntheticFix[]): Origin {
  const last = lastOf(fixes);
  return { latitudeDeg: last.latitudeDeg, longitudeDeg: last.longitudeDeg };
}

function relativeError(measuredM: number, truthM: number): number {
  return Math.abs(measuredM - truthM) / truthM;
}

function geoDistance(first: Origin, second: Origin): number {
  const result = distanceBetweenM(
    { latitudeDeg: first.latitudeDeg, longitudeDeg: first.longitudeDeg },
    { latitudeDeg: second.latitudeDeg, longitudeDeg: second.longitudeDeg },
  );
  if (!result.ok) {
    throw new Error('test distance failed');
  }
  return result.value;
}

// A fix at eastM and northM metres from origin, elapsedMs after the start of the measurement.
function makeFixAt(origin: Origin, eastM: number, northM: number, elapsedMs: number, accuracyM: number): SyntheticFix {
  const point = offsetPoint(origin, eastM, northM);
  return {
    latitudeDeg: point.latitudeDeg,
    longitudeDeg: point.longitudeDeg,
    accuracyM,
    timestampMs: BASE_TIMESTAMP_MS + elapsedMs,
    monotonicMs: BASE_MONOTONIC_MS + elapsedMs,
  };
}

function withAccuracy(fixes: SyntheticFix[], accuracyM: number): SyntheticFix[] {
  const result: SyntheticFix[] = [];
  for (const fix of fixes) {
    result.push({ ...fix, accuracyM });
  }
  return result;
}

// Elapsed times startMs, startMs + stepMs, ... up to and including endMs.
function sampleTimes(startMs: number, stepMs: number, endMs: number): number[] {
  const times: number[] = [];
  for (let elapsedMs = startMs; elapsedMs <= endMs; elapsedMs += stepMs) {
    times.push(elapsedMs);
  }
  return times;
}

// Motionless fixes at one point, without noise.
function standingFixes(origin: Origin, durationMs: number, intervalMs: number, accuracyM: number): SyntheticFix[] {
  const fixes: SyntheticFix[] = [];
  for (const elapsedMs of sampleTimes(0, intervalMs, durationMs)) {
    fixes.push(makeFixAt(origin, 0, 0, elapsedMs, accuracyM));
  }
  return fixes;
}

// Northbound fixes at constant speed at the given elapsed times.
function northboundAt(speedMps: number, timesMs: number[], accuracyM: number): SyntheticFix[] {
  const fixes: SyntheticFix[] = [];
  for (const elapsedMs of timesMs) {
    fixes.push(makeFixAt(SEA_ORIGIN, 0, (speedMps * elapsedMs) / 1000, elapsedMs, accuracyM));
  }
  return fixes;
}

// Appends piece so that its first fix comes intervalMs after the last fix of target.
function appendAfter(target: SyntheticFix[], piece: SyntheticFix[], intervalMs: number): SyntheticFix[] {
  const offsetMs = lastOf(target).monotonicMs + intervalMs - piece[0].monotonicMs;
  const result: SyntheticFix[] = [];
  for (const fix of target) {
    result.push(fix);
  }
  for (const fix of piece) {
    result.push({
      ...fix,
      timestampMs: fix.timestampMs + offsetMs,
      monotonicMs: fix.monotonicMs + offsetMs,
    });
  }
  return result;
}

function clockPairAt(monotonicMs: number): TrustedClockPair {
  return { timestampMs: monotonicMs + CLOCK_OFFSET_MS, monotonicMs };
}

// Ticks once per second after fromMs up to and including toMs.
function tickEverySecond(state: EngineState, fromMs: number, toMs: number): EngineState {
  let current = state;
  for (let tickMs = fromMs + SECOND_MS; tickMs <= toMs; tickMs += SECOND_MS) {
    current = tick(current, tickMs);
  }
  return current;
}

// Feeds fixes with a tick every second in between. A signal loss that the ticks detect is
// closed by a trusted resume clock reading taken at the arrival of the next fix.
function feedWithTicks(state: EngineState, fixes: SyntheticFix[]): EngineState {
  let current = state;
  for (const fix of fixes) {
    if (current.observedMonotonicMs !== null) {
      current = tickEverySecond(current, current.observedMonotonicMs, fix.monotonicMs);
    }
    if (current.awaitingResumeClock) {
      current = resumeAfterInterruption(current, clockPairAt(fix.monotonicMs));
    }
    current = addFix(current, fix, fix.monotonicMs);
  }
  return current;
}

function expectNoCoverageReasons(result: MeasurementSnapshot): void {
  expect(result.qualityReasons).not.toContain('gaps');
  expect(result.qualityReasons).not.toContain('gap_ratio');
  expect(result.qualityReasons).not.toContain('coverage_lost');
}

function expectCoverageLost(result: MeasurementSnapshot): void {
  expect(result.quality).toBe('incomplete');
  expect(result.qualityReasons).toContain('coverage_lost');
}

function qualityRank(quality: MeasurementSnapshot['quality']): number {
  if (quality === 'good') {
    return 0;
  }
  if (quality === 'degraded') {
    return 1;
  }
  return 2;
}

interface GapModel {
  count: number;
  chordM: number;
}

// Independent model of the specified gap accounting for noise-free collinear tracks without any
// confirmed distance. A step is unobserved when its elapsed time is above unobservedAfterMs
// (maxGapMs without ticks, signalLostAfterMs with a tick every second). The displacement is measured
// from the start of the open run of unobserved steps (the last fix before the first unobserved
// step), and a gap is counted when it exceeds the movement threshold of the constant accuracy.
// Covered steps between unobserved ones do not close the run. Steps shorter than 100 m only.
function modelGaps(fixes: SyntheticFix[], accuracyM: number, unobservedAfterMs: number): GapModel {
  const config = DEFAULT_MEASUREMENT_CONFIG;
  const thresholdM = Math.max(config.minMoveM, config.accuracyFactor * Math.hypot(accuracyM, accuracyM));
  let count = 0;
  let chordM = 0;
  let referenceIndex = -1;
  for (let index = 1; index < fixes.length; index += 1) {
    const elapsedMs = fixes[index].monotonicMs - fixes[index - 1].monotonicMs;
    if (elapsedMs > unobservedAfterMs) {
      if (referenceIndex < 0) {
        referenceIndex = index - 1;
      }
      const displacementM = geoDistance(fixes[referenceIndex], fixes[index]);
      if (displacementM > thresholdM) {
        count += 1;
        chordM += displacementM;
        referenceIndex = -1;
      }
    }
  }
  return { count, chordM };
}

interface SparseWalkCase {
  speedMps: number;
  accuracyM: number;
  bearingDeg: number;
  intervalMs: number;
}

describe('R3-01 slow real movement with a sampling interval above 30 s', () => {
  const cases: SparseWalkCase[] = [
    { speedMps: 0.4, accuracyM: 5, bearingDeg: 0, intervalMs: 31000 },
    { speedMps: 0.4, accuracyM: 5, bearingDeg: 45, intervalMs: 45000 },
    { speedMps: 0.4, accuracyM: 5, bearingDeg: 90, intervalMs: 60000 },
    { speedMps: 1.5, accuracyM: 20, bearingDeg: 0, intervalMs: 31000 },
    { speedMps: 1.5, accuracyM: 20, bearingDeg: 135, intervalMs: 45000 },
    { speedMps: 1.5, accuracyM: 20, bearingDeg: 270, intervalMs: 60000 },
  ];

  for (const testCase of cases) {
    const label = `${testCase.speedMps} m/s, accuracy ${testCase.accuracyM} m, every ${testCase.intervalMs} ms`;

    it(`R3-01 keeps the real length as gap chord and reports incomplete: ${label}`, () => {
      const lengthM = testCase.speedMps * 1800;
      const track = straightTrack(lengthM, testCase.bearingDeg, testCase.speedMps, testCase.intervalMs);
      const fixes = withAccuracy(track.fixes, testCase.accuracyM);
      const result = run(fixes);
      expect(result.acceptedCount).toBe(fixes.length);
      expect(result.distanceM).toBe(0);
      // Exact gap count and chord from the geometry: a gap on every k-th step, k * step length > threshold.
      const expected = modelGaps(fixes, testCase.accuracyM, MAX_GAP_MS);
      expect(expected.count).toBeGreaterThan(10);
      expect(result.gapCount).toBe(expected.count);
      expect(Math.abs(result.gapChordM - expected.chordM)).toBeLessThanOrEqual(1);
      expect(result.gapChordM).toBeLessThanOrEqual(track.lengthM + 2);
      expect(relativeError(result.gapChordM, track.lengthM)).toBeLessThanOrEqual(0.03);
      expect(result.gapDurationMs).toBe(result.durationMs);
      expect(result.quality).toBe('incomplete');
      expect(result.qualityReasons).toContain('gaps');
      expect(result.qualityReasons).toContain('gap_ratio');
      expect(result.qualityReasons).toContain('coverage_lost');
    });

    it(`R3-01 guard: the same movement sampled every 5 s has no coverage accounting: ${label}`, () => {
      const track = straightTrack(testCase.speedMps * 1800, testCase.bearingDeg, testCase.speedMps, 5000);
      const result = run(withAccuracy(track.fixes, testCase.accuracyM));
      expect(result.gapCount).toBe(0);
      expect(result.gapChordM).toBe(0);
      expect(result.gapDurationMs).toBe(0);
      expectNoCoverageReasons(result);
    });
  }
});

describe('R3-02 slow movement that stays below the movement threshold', () => {
  const cases: SparseWalkCase[] = [
    { speedMps: 3 / 1800, accuracyM: 5, bearingDeg: 0, intervalMs: 31000 },
    { speedMps: 7 / 1800, accuracyM: 5, bearingDeg: 90, intervalMs: 31000 },
    { speedMps: 12 / 1800, accuracyM: 5, bearingDeg: 200, intervalMs: 45000 },
    { speedMps: 25 / 1800, accuracyM: 20, bearingDeg: 45, intervalMs: 60000 },
  ];

  for (const testCase of cases) {
    const totalM = testCase.speedMps * 1800;
    const label = `a total of ${Math.round(totalM)} m, every ${testCase.intervalMs} ms`;
    it(`R3-02 accounts the time without a gap for ${label}`, () => {
      const track = straightTrack(totalM, testCase.bearingDeg, testCase.speedMps, testCase.intervalMs);
      const result = run(withAccuracy(track.fixes, testCase.accuracyM));
      expect(result.distanceM).toBe(0);
      expect(result.gapCount).toBe(0);
      expect(result.gapChordM).toBe(0);
      expect(result.gapDurationMs).toBe(result.durationMs);
      expect(result.gapDurationMs).toBeGreaterThan(1500000);
      expect(result.qualityReasons).not.toContain('gaps');
      expect(result.qualityReasons).toContain('gap_ratio');
      expectCoverageLost(result);
    });
  }
});

describe('R3-03 long sampling interval with unknown true distance', () => {
  const intervals: number[] = [31000, 60000, 600000];

  for (const intervalMs of intervals) {
    it(`R3-03 two fixes at the same point ${intervalMs} ms apart are degraded, not incomplete`, () => {
      const result = run(standingFixes(SEA_ORIGIN, intervalMs, intervalMs, 5));
      expect(result.acceptedCount).toBe(2);
      expect(result.gapDurationMs).toBe(intervalMs);
      expect(result.gapCount).toBe(0);
      expect(result.gapChordM).toBe(0);
      expect(result.distanceM).toBe(0);
      expect(result.qualityReasons).toContain('gap_ratio');
      expect(result.qualityReasons).not.toContain('coverage_lost');
      expect(result.quality).toBe('degraded');
    });

    it(`R3-03 three fixes at the same point ${intervalMs} ms apart lose coverage`, () => {
      const result = run(standingFixes(SEA_ORIGIN, 2 * intervalMs, intervalMs, 5));
      expect(result.acceptedCount).toBe(3);
      expect(result.gapDurationMs).toBe(2 * intervalMs);
      expect(result.gapCount).toBe(0);
      expect(result.distanceM).toBe(0);
      expectCoverageLost(result);
    });
  }
});

describe('R3-04 reliably measured standing still', () => {
  const sigmas: number[] = [2, 4, 6];
  const seeds: number[] = [41, 42, 43];

  for (const sigmaM of sigmas) {
    for (const seed of seeds) {
      it(`R3-04 dense stationary noise sigma ${sigmaM} m, seed ${seed}, 30 min has no coverage accounting`, () => {
        const result = run(stationary(1800000, 1000, sigmaM, seed));
        expect(result.acceptedCount).toBeGreaterThan(1700);
        expect(result.gapDurationMs).toBe(0);
        expect(result.gapCount).toBe(0);
        expect(result.gapChordM).toBe(0);
        expectNoCoverageReasons(result);
        expect(result.distanceM).toBeLessThanOrEqual(100);
      });
    }
  }
});

describe('R3-05 uncertain standing still with sparse sampling', () => {
  const intervals: number[] = [31000, 45000, 60000];
  const sigmas: number[] = [3, 6];
  const seeds: number[] = [51, 52, 53];

  for (const intervalMs of intervals) {
    for (const sigmaM of sigmas) {
      for (const seed of seeds) {
        it(`R3-05 stationary noise sigma ${sigmaM} m every ${intervalMs} ms, seed ${seed}, is incomplete`, () => {
          const result = run(stationary(1800000, intervalMs, sigmaM, seed));
          expect(result.acceptedCount).toBeGreaterThan(25);
          expect(result.distanceM).toBe(0);
          expect(result.gapDurationMs).toBe(result.durationMs);
          expect(result.qualityReasons).toContain('gap_ratio');
          expectCoverageLost(result);
        });
      }
    }
  }
});

describe('R3-06 correlated GPS drift', () => {
  // A slow circular wander around the start point with a little noise, reported accuracy 5 m.
  function wanderFixes(radiusM: number, periodMs: number, intervalMs: number, seed: number): SyntheticFix[] {
    const clean: SyntheticFix[] = [];
    for (const elapsedMs of sampleTimes(0, intervalMs, 1800000)) {
      const phase = (2 * Math.PI * elapsedMs) / periodMs;
      clean.push(makeFixAt(SEA_ORIGIN, radiusM * Math.sin(phase), radiusM * Math.cos(phase), elapsedMs, 5));
    }
    return withAccuracy(withNoise(clean, 1, seed), 5);
  }

  const radii: number[] = [4, 8];
  const intervals: number[] = [31000, 45000, 60000];

  for (const radiusM of radii) {
    for (const intervalMs of intervals) {
      it(`R3-06 sparse wander radius ${radiusM} m every ${intervalMs} ms adds no distance and loses coverage`, () => {
        const result = run(wanderFixes(radiusM, 600000, intervalMs, 61));
        expect(result.distanceM).toBe(0);
        expect(result.gapDurationMs).toBe(result.durationMs);
        expectCoverageLost(result);
      });
    }

    it(`R3-06 dense control: wander radius ${radiusM} m every second has no coverage reason`, () => {
      const result = run(wanderFixes(radiusM, 600000, 1000, 62));
      expect(result.gapDurationMs).toBe(0);
      expect(result.gapCount).toBe(0);
      expectNoCoverageReasons(result);
      expect(result.distanceM).toBeLessThanOrEqual(100);
    });
  }
});

describe('R3-07 alternating movement and standing still', () => {
  const seeds: number[] = [71, 72, 73];

  for (const seed of seeds) {
    const first = straightTrack(2000, 0, 12.5, 1000);
    const stopOrigin = endOf(first.fixes);
    const second = straightTrack(2000, 0, 12.5, 1000, stopOrigin);
    const truthM = first.lengthM + second.lengthM;

    it(`R3-07 a stop sampled every 45 s keeps both drives and accounts the stop, seed ${seed}`, () => {
      const stop = stationary(300000, 45000, 3, seed, stopOrigin);
      const fixes = appendAfter(appendAfter(first.fixes, stop, 1000), second.fixes, 1000);
      const result = run(fixes);
      const denseStop = stationary(300000, 1000, 3, seed, stopOrigin);
      const dense = run(appendAfter(appendAfter(first.fixes, denseStop, 1000), second.fixes, 1000));
      expect(result.acceptedCount).toBe(fixes.length);
      expect(relativeError(result.distanceM, truthM)).toBeLessThanOrEqual(0.03);
      expect(result.distanceM).toBeLessThanOrEqual(truthM + 40);
      expect(Math.abs(result.distanceM - dense.distanceM)).toBeLessThanOrEqual(60);
      // Six intervals of 45 s lie inside the stop.
      expect(result.gapDurationMs).toBe(270000);
      expectCoverageLost(result);
    });

    it(`R3-07 dense control: the same stop sampled every second has no coverage reason, seed ${seed}`, () => {
      const stop = stationary(300000, 1000, 3, seed, stopOrigin);
      const result = run(appendAfter(appendAfter(first.fixes, stop, 1000), second.fixes, 1000));
      expect(relativeError(result.distanceM, truthM)).toBeLessThanOrEqual(0.03);
      expect(result.gapDurationMs).toBe(0);
      expectNoCoverageReasons(result);
    });
  }
});

describe('R3-08 several consecutive gaps', () => {
  it('R3-08 two tunnels separated by dense driving are two gaps and degraded', () => {
    const track = straightTrack(9000, 0, 22.5, 1000);
    const fixes = withGap(withGap(track.fixes, 100000, 160000), 250000, 310000);
    const result = run(fixes);
    expect(result.gapCount).toBe(2);
    // Two tunnels of 60 s with 22.5 m/s are 2 x 1350 m of gap chord.
    expect(relativeError(result.gapChordM, 2700)).toBeLessThanOrEqual(0.02);
    expect(result.gapDurationMs).toBe(120000);
    expect(result.qualityReasons).toContain('gaps');
    expect(result.qualityReasons).not.toContain('coverage_lost');
    expect(result.quality).toBe('degraded');
    // The measured distance and the gap chords together account for the whole route.
    expect(relativeError(result.distanceM + result.gapChordM, track.lengthM)).toBeLessThanOrEqual(0.06);
    expect(result.distanceM + result.gapChordM).toBeLessThanOrEqual(track.lengthM + 2);
  });

  it('R3-08 one tunnel with a single stray fix in the middle is two gaps and loses coverage', () => {
    const track = straightTrack(9000, 0, 22.5, 1000);
    const fixes = withGap(withGap(track.fixes, 100000, 140000), 140000, 180000);
    const result = run(fixes);
    expect(result.gapCount).toBe(2);
    expect(relativeError(result.gapChordM, 1800)).toBeLessThanOrEqual(0.02);
    expect(result.gapDurationMs).toBe(80000);
    expect(result.qualityReasons).toContain('gaps');
    expectCoverageLost(result);
  });

  it('R3-08 a tunnel without a stray fix stays a single degraded gap', () => {
    const track = straightTrack(9000, 0, 22.5, 1000);
    const result = run(withGap(track.fixes, 100000, 180000));
    expect(result.gapCount).toBe(1);
    expect(result.gapDurationMs).toBe(80000);
    expect(result.qualityReasons).not.toContain('coverage_lost');
    expect(result.quality).toBe('degraded');
  });
});

describe('R3-09 a gap at a change of the motion state', () => {
  it('R3-09 moving, silence, then standing at the same point is one degraded interval', () => {
    const drive = straightTrack(1000, 0, 12.5, 1000);
    const standing = standingFixes(endOf(drive.fixes), 120000, 1000, 5);
    const result = run(appendAfter(drive.fixes, standing, 60000));
    expect(result.gapDurationMs).toBe(60000);
    expect(result.gapCount).toBe(0);
    expect(result.gapChordM).toBe(0);
    expect(relativeError(result.distanceM, drive.lengthM)).toBeLessThanOrEqual(0.03);
    expect(result.distanceM).toBeLessThanOrEqual(drive.lengthM + 2);
    expect(result.qualityReasons).toContain('gap_ratio');
    expect(result.qualityReasons).not.toContain('coverage_lost');
    expect(result.quality).toBe('degraded');
  });

  it('R3-09 standing, silence with 200 m displacement, then moving counts the displacement once', () => {
    const standing = standingFixes(SEA_ORIGIN, 60000, 1000, 5);
    const start = offsetPoint(SEA_ORIGIN, 0, 200);
    const drive = straightTrack(1000, 0, 12.5, 1000, start);
    const result = run(appendAfter(standing, drive.fixes, 60000));
    expect(result.gapCount).toBe(1);
    expect(relativeError(result.gapChordM, geoDistance(SEA_ORIGIN, start))).toBeLessThanOrEqual(0.02);
    expect(result.gapDurationMs).toBe(60000);
    expect(relativeError(result.distanceM, drive.lengthM)).toBeLessThanOrEqual(0.03);
    expect(result.distanceM).toBeLessThanOrEqual(drive.lengthM + 2);
    expect(result.qualityReasons).not.toContain('coverage_lost');
    expect(result.quality).toBe('degraded');
  });

  it('R3-09 standing, silence with 60 m displacement, then moving counts the displacement once', () => {
    const standing = standingFixes(SEA_ORIGIN, 60000, 1000, 5);
    const start = offsetPoint(SEA_ORIGIN, 60, 0);
    const drive = straightTrack(1000, 0, 12.5, 1000, start);
    const result = run(appendAfter(standing, drive.fixes, 60000));
    expect(result.gapCount).toBe(1);
    expect(relativeError(result.gapChordM, geoDistance(SEA_ORIGIN, start))).toBeLessThanOrEqual(0.02);
    expect(result.gapDurationMs).toBe(60000);
    expect(result.qualityReasons).not.toContain('coverage_lost');
    expect(result.quality).toBe('degraded');
  });
});

describe('R3-10 recovery after a gap', () => {
  it('R3-10 distance grows again only from covered steps and a later single gap stays degraded', () => {
    const track = straightTrack(9000, 0, 22.5, 1000);
    const fixes = withGap(withGap(track.fixes, 100000, 160000), 250000, 310000);
    let state = createDefaultEngine();
    const phases: SyntheticFix[][] = [[], [], [], [], []];
    for (const fix of fixes) {
      const elapsedMs = fix.monotonicMs - BASE_MONOTONIC_MS;
      if (elapsedMs <= 100000) {
        phases[0].push(fix);
      } else if (elapsedMs === 160000) {
        phases[1].push(fix);
      } else if (elapsedMs <= 250000) {
        phases[2].push(fix);
      } else if (elapsedMs === 310000) {
        phases[3].push(fix);
      } else {
        phases[4].push(fix);
      }
    }
    state = feed(state, phases[0]);
    const beforeFirstGap = snapshot(state);
    expect(beforeFirstGap.distanceM).toBeGreaterThan(1500);

    // The first fix after the tunnel starts a new segment and adds nothing.
    state = feed(state, phases[1]);
    const afterFirstGapFix = snapshot(state);
    expect(afterFirstGapFix.distanceM).toBe(beforeFirstGap.distanceM);
    expect(afterFirstGapFix.gapCount).toBe(1);
    expect(afterFirstGapFix.qualityReasons).not.toContain('coverage_lost');

    // Covered steps after the tunnel add distance again: 90 s at 22.5 m/s, minus the unconfirmed tail.
    state = feed(state, phases[2]);
    const recovered = snapshot(state);
    expect(recovered.distanceM).toBeGreaterThan(beforeFirstGap.distanceM + 1900);
    expect(recovered.distanceM).toBeLessThanOrEqual(beforeFirstGap.distanceM + 2025 + 2);
    expect(recovered.gapCount).toBe(1);

    // A second single gap later is degraded, not incomplete.
    state = feed(state, phases[3]);
    const afterSecondGapFix = snapshot(state);
    expect(afterSecondGapFix.distanceM).toBe(recovered.distanceM);
    expect(afterSecondGapFix.gapCount).toBe(2);
    state = feed(state, phases[4]);
    const result = snapshot(state);
    expect(result.gapCount).toBe(2);
    expect(result.distanceM).toBeGreaterThan(recovered.distanceM + 1900);
    expect(result.qualityReasons).not.toContain('coverage_lost');
    expect(result.quality).toBe('degraded');
  });
});

describe('R3-11 earlier confirmed distance is preserved', () => {
  const walks: SparseWalkCase[] = [
    { speedMps: 0.4, accuracyM: 5, bearingDeg: 90, intervalMs: 31000 },
    { speedMps: 1.5, accuracyM: 5, bearingDeg: 45, intervalMs: 45000 },
  ];

  for (const walkCase of walks) {
    it(`R3-11 dense drive, sparse walk ${walkCase.speedMps} m/s every ${walkCase.intervalMs} ms, dense drive`, () => {
      const first = straightTrack(2000, 0, 12.5, 1000);
      const walk = straightTrack(walkCase.speedMps * 900, walkCase.bearingDeg, walkCase.speedMps,
        walkCase.intervalMs, endOf(first.fixes));
      const third = straightTrack(2000, 0, 12.5, 1000, endOf(walk.fixes));
      const afterFirst = appendAfter(first.fixes, walk.fixes, walkCase.intervalMs);
      const all = appendAfter(afterFirst, third.fixes, 1000);
      const truthM = first.lengthM + third.lengthM;

      const beforeWalk = run(first.fixes);
      const afterWalk = run(afterFirst);
      expect(afterWalk.distanceM).toBe(beforeWalk.distanceM);
      expect(afterWalk.gapChordM).toBeLessThanOrEqual(walk.lengthM + 2);
      expect(relativeError(afterWalk.gapChordM, walk.lengthM)).toBeLessThanOrEqual(0.06);
      expectCoverageLost(afterWalk);

      const result = run(all);
      expect(relativeError(result.distanceM, truthM)).toBeLessThanOrEqual(0.03);
      expect(result.distanceM).toBeLessThanOrEqual(truthM + 2);
      expect(result.distanceM).toBeGreaterThan(afterWalk.distanceM + 1900);
      expectCoverageLost(result);
    });

    it(`R3-11 stays incomplete after 10 more minutes of driving and after a restore: ${walkCase.speedMps} m/s`, () => {
      const first = straightTrack(2000, 0, 12.5, 1000);
      const walk = straightTrack(walkCase.speedMps * 900, walkCase.bearingDeg, walkCase.speedMps,
        walkCase.intervalMs, endOf(first.fixes));
      const third = straightTrack(2000, 0, 12.5, 1000, endOf(walk.fixes));
      const afterThird = appendAfter(appendAfter(first.fixes, walk.fixes, walkCase.intervalMs), third.fixes, 1000);
      const longDrive = straightTrack(7500, 0, 12.5, 1000, endOf(third.fixes));
      const all = appendAfter(afterThird, longDrive.fixes, 1000);

      const result = run(all);
      expectCoverageLost(result);
      expect(result.durationMs).toBeGreaterThan(600000);

      const restored = restoreFromSnapshot(run(afterThird), DEFAULT_MEASUREMENT_CONFIG);
      expect(restored.ok).toBe(true);
      if (restored.ok) {
        expectCoverageLost(snapshot(restored.value));
        const moreDriving = straightTrack(3000, 0, 12.5, 1000, endOf(longDrive.fixes));
        const afterRestore = appendAfter(all, moreDriving.fixes, 1000).slice(all.length);
        const continued = snapshot(feed(restored.value, afterRestore));
        expect(continued.distanceM).toBeGreaterThan(snapshot(restored.value).distanceM + 2500);
        expectCoverageLost(continued);
      }
    });
  }
});

describe('R3-12 deliberate user pause and resume', () => {
  // Drive of 1000 m, pause, and a second drive of 1000 m that starts 500 m further on.
  const first = straightTrack(1000, 0, 12.5, 1000);
  const secondStart = offsetPoint(endOf(first.fixes), 0, 500);
  const second = straightTrack(1000, 0, 12.5, 1000, secondStart);
  const truthM = first.lengthM + second.lengthM;
  const pauses: number[] = [30000, 300000, 3600000];

  function expectBothPartsMeasured(result: MeasurementSnapshot): void {
    expect(result.gapDurationMs).toBe(0);
    expect(result.gapCount).toBe(0);
    expect(result.gapChordM).toBe(0);
    expectNoCoverageReasons(result);
    expect(relativeError(result.distanceM, truthM)).toBeLessThanOrEqual(0.03);
    expect(result.distanceM).toBeLessThanOrEqual(truthM + 2);
  }

  for (const pauseMs of pauses) {
    it(`R3-12 startSegment at the start of a ${pauseMs} ms pause without ticks adds no gap`, () => {
      const state = startSegment(feed(createDefaultEngine(), first.fixes));
      const result = snapshot(feed(state, appendAfter(first.fixes, second.fixes, pauseMs).slice(first.fixes.length)));
      expect(result.acceptedCount).toBe(first.fixes.length + second.fixes.length);
      expectBothPartsMeasured(result);
    });

    it(`R3-12 startSegment at the start of a ${pauseMs} ms pause with ticks adds no gap`, () => {
      let state = startSegment(feed(createDefaultEngine(), first.fixes));
      const secondFixes = appendAfter(first.fixes, second.fixes, pauseMs).slice(first.fixes.length);
      state = feedWithTicks(state, secondFixes);
      const result = snapshot(state);
      expect(result.acceptedCount).toBe(first.fixes.length + second.fixes.length);
      expectBothPartsMeasured(result);
    });
  }

  // Fixes at 0..3 s, then a fix 60 s later (first gap), a fix after the pause point (boundary fix),
  // and a fix 60 s after that (second gap). A pause can lie between the first gap and the boundary fix.
  const gapTimes: number[] = [0, 1000, 2000, 3000, 63000, 123000, 183000];

  it('R3-12 a pause between two single gaps does not lose coverage', () => {
    const track = northboundAt(22.5, gapTimes, 5);
    let state = feed(createDefaultEngine(), track.slice(0, 5));
    expect(snapshot(state).gapCount).toBe(1);
    state = startSegment(state);
    state = feed(state, track.slice(5));
    const result = snapshot(state);
    expect(result.gapCount).toBe(2);
    expect(result.gapDurationMs).toBe(120000);
    expect(result.qualityReasons).toContain('gaps');
    expect(result.qualityReasons).not.toContain('coverage_lost');
    expect(result.quality).toBe('degraded');
  });

  it('R3-12 control: the same fixes without the pause lose coverage', () => {
    const result = run(northboundAt(22.5, gapTimes, 5));
    expect(result.gapCount).toBe(3);
    expect(result.gapDurationMs).toBe(180000);
    expectCoverageLost(result);
  });
});

describe('R3-13 ending the measurement during an uncertain period', () => {
  const quietCases: { quietS: number; gapMs: number; lost: boolean }[] = [
    { quietS: 15, gapMs: 0, lost: false },
    { quietS: 25, gapMs: 25000, lost: true },
    { quietS: 600, gapMs: 600000, lost: true },
  ];

  for (const quietCase of quietCases) {
    it(`R3-13 dense, then ${quietCase.quietS} s of ticks only`, () => {
      const dense = straightTrack(500, 0, 12.5, 1000);
      const lastMs = lastOf(dense.fixes).monotonicMs;
      const state = tickEverySecond(feed(createDefaultEngine(), dense.fixes), lastMs, lastMs + quietCase.quietS * 1000);
      const result = snapshot(state);
      expect(result.gapDurationMs).toBe(quietCase.gapMs);
      expect(result.isSignalLost).toBe(quietCase.lost);
      expect(result.gapCount).toBe(0);
      expect(result.qualityReasons).not.toContain('gaps');
      expect(result.qualityReasons).not.toContain('coverage_lost');
      // gap_ratio means open time / duration > 0.05.
      if (result.gapDurationMs / result.durationMs > 0.05) {
        expect(result.qualityReasons).toContain('gap_ratio');
      } else {
        expect(result.qualityReasons).not.toContain('gap_ratio');
      }
    });
  }

  it('R3-13 dense, a 60 s gap, one fix and then the end is degraded', () => {
    const track = straightTrack(9000, 0, 22.5, 1000);
    const result = run(track.fixes.slice(0, 101).concat(track.fixes[160]));
    expect(result.gapCount).toBe(1);
    expect(result.gapDurationMs).toBe(60000);
    expect(result.qualityReasons).not.toContain('coverage_lost');
    expect(result.quality).toBe('degraded');
  });

  it('R3-13 the same ending followed by 60 s of ticks has lost coverage', () => {
    const track = straightTrack(9000, 0, 22.5, 1000);
    const fixes = track.fixes.slice(0, 101).concat(track.fixes[160]);
    let state = feed(createDefaultEngine(), fixes);
    const lastMs = lastOf(fixes).monotonicMs;
    state = tickEverySecond(state, lastMs, lastMs + 60000);
    const result = snapshot(state);
    expect(result.isSignalLost).toBe(true);
    expect(result.gapCount).toBe(1);
    expect(result.gapDurationMs).toBe(120000);
    expectCoverageLost(result);
  });

  const closings: { closeM: number; gaps: number }[] = [
    { closeM: 0, gaps: 0 },
    { closeM: 400, gaps: 1 },
  ];

  for (const closing of closings) {
    it(`R3-13 a closing fix ${closing.closeM} m away does not count the open signal loss twice`, () => {
      const dense = straightTrack(500, 0, 12.5, 1000);
      const last = lastOf(dense.fixes);
      let state = tickEverySecond(feed(createDefaultEngine(), dense.fixes), last.monotonicMs, last.monotonicMs + 40000);
      const before = snapshot(state);
      expect(before.gapDurationMs).toBe(40000);
      expect(before.isSignalLost).toBe(true);

      const closeMs = last.monotonicMs + 40000;
      state = resumeAfterInterruption(state, clockPairAt(closeMs));
      const closeAt = offsetPoint(last, 0, closing.closeM);
      const closeFix: SyntheticFix = {
        ...last,
        ...closeAt,
        timestampMs: closeMs + CLOCK_OFFSET_MS,
        monotonicMs: closeMs,
      };
      state = addFix(state, closeFix, closeFix.monotonicMs);
      const after = snapshot(state);
      expect(after.acceptedCount).toBe(before.acceptedCount + 1);
      expect(after.gapDurationMs).toBe(40000);
      expect(after.gapCount).toBe(closing.gaps);
      expect(after.distanceM).toBe(before.distanceM);
      expect(after.isSignalLost).toBe(false);
      expect(after.qualityReasons).not.toContain('coverage_lost');
    });
  }
});

describe('R3-14 sampling interval boundary values', () => {
  const walks: { speedMps: number; bearingDeg: number }[] = [
    { speedMps: 1.5, bearingDeg: 0 },
    { speedMps: 3, bearingDeg: 120 },
  ];

  for (const walk of walks) {
    it(`R3-14 ${walk.speedMps} m/s sampled every 30000 ms is measured normally`, () => {
      const track = straightTrack(walk.speedMps * 1800, walk.bearingDeg, walk.speedMps, 30000);
      const result = run(track.fixes);
      expect(result.acceptedCount).toBe(track.fixes.length);
      expect(result.gapDurationMs).toBe(0);
      expect(result.gapCount).toBe(0);
      expectNoCoverageReasons(result);
      expect(result.distanceM).toBeGreaterThan(track.lengthM * 0.93);
      expect(result.distanceM).toBeLessThanOrEqual(track.lengthM + 2);
    });

    it(`R3-14 ${walk.speedMps} m/s sampled every 30001 ms is not measured and loses coverage`, () => {
      const track = straightTrack(walk.speedMps * 1800, walk.bearingDeg, walk.speedMps, 30001);
      const result = run(track.fixes);
      expect(result.acceptedCount).toBe(track.fixes.length);
      expect(result.distanceM).toBe(0);
      expect(result.gapDurationMs).toBe(result.durationMs);
      const expected = modelGaps(track.fixes, CLEAN_ACCURACY_M, MAX_GAP_MS);
      expect(expected.count).toBe(track.fixes.length - 1);
      expect(result.gapCount).toBe(expected.count);
      expect(Math.abs(result.gapChordM - expected.chordM)).toBeLessThanOrEqual(1);
      expectCoverageLost(result);
    });
  }

  it('R3-14 a covered step: 20000 ms with a tick every second is not a signal loss', () => {
    const track = straightTrack(1.5 * 1200, 0, 1.5, SIGNAL_LOST_MS);
    const state = feedWithTicks(createDefaultEngine(), track.fixes);
    const result = snapshot(state);
    expect(result.acceptedCount).toBe(track.fixes.length);
    expect(result.gapDurationMs).toBe(0);
    expect(result.gapCount).toBe(0);
    expectNoCoverageReasons(result);
    expect(result.distanceM).toBeGreaterThan(track.lengthM * 0.9);
    expect(result.distanceM).toBeLessThanOrEqual(track.lengthM + 2);
  });

  it('R3-14 an unobserved step: 21000 ms with a tick every second is a signal loss', () => {
    const track = straightTrack(1.5 * 1260, 0, 1.5, SIGNAL_LOST_MS + 1000);
    const state = feedWithTicks(createDefaultEngine(), track.fixes);
    const result = snapshot(state);
    expect(result.acceptedCount).toBe(track.fixes.length);
    expect(result.distanceM).toBe(0);
    expect(result.gapDurationMs).toBe(result.durationMs);
    // With a tick every second, 21 s is above the signal loss limit: every step is unobserved.
    const expected = modelGaps(track.fixes, CLEAN_ACCURACY_M, SIGNAL_LOST_MS);
    expect(expected.count).toBe(track.fixes.length - 1);
    expect(result.gapCount).toBe(expected.count);
    expect(Math.abs(result.gapChordM - expected.chordM)).toBeLessThanOrEqual(1);
    expectCoverageLost(result);
  });
});

interface PropertySeriesOptions {
  allowSparse: boolean;
  noiseOn: boolean;
}

// Phases of dense (1-3 s) and sparse (31-120 s) sampling at several speeds and accuracies.
function buildMixedTrack(seed: number, options: PropertySeriesOptions): SyntheticFix[] {
  const random = new SeededRandom(seed);
  const speeds: number[] = [0, 0.4, 1.5, 12.5, 22.5];
  const accuracies: number[] = [5, 10, 20];
  const fixes: SyntheticFix[] = [makeFixAt(SEA_ORIGIN, 0, 0, 0, 5)];
  let elapsedMs = 0;
  let eastM = 0;
  let northM = 0;
  const phaseCount = 4 + Math.floor(random.next() * 4);
  for (let phase = 0; phase < phaseCount; phase += 1) {
    const speedMps = speeds[Math.floor(random.next() * speeds.length)];
    const accuracyM = accuracies[Math.floor(random.next() * accuracies.length)];
    const bearingRad = random.next() * 2 * Math.PI;
    let sparse = false;
    if (options.allowSparse && random.next() < 0.5) {
      sparse = true;
    }
    let phaseMs = 60000 + random.next() * 240000;
    if (sparse) {
      phaseMs = 300000 + random.next() * 900000;
    }
    const phaseEndMs = elapsedMs + phaseMs;
    while (elapsedMs < phaseEndMs) {
      let intervalMs = 1000 + Math.round(random.next() * 2000);
      if (sparse) {
        intervalMs = 31000 + Math.round(random.next() * 89000);
      }
      elapsedMs += intervalMs;
      eastM += (speedMps * intervalMs * Math.sin(bearingRad)) / 1000;
      northM += (speedMps * intervalMs * Math.cos(bearingRad)) / 1000;
      let noiseEastM = 0;
      let noiseNorthM = 0;
      if (options.noiseOn) {
        noiseEastM = (random.gaussian() * accuracyM) / 1.51;
        noiseNorthM = (random.gaussian() * accuracyM) / 1.51;
      }
      fixes.push(makeFixAt(SEA_ORIGIN, eastM + noiseEastM, northM + noiseNorthM, elapsedMs, accuracyM));
    }
  }
  return fixes;
}

describe('R3-15 confirmed and uncertain segments together', () => {
  const seeds: number[] = [];
  for (let seed = 1; seed <= 40; seed += 1) {
    seeds.push(seed);
  }

  for (const seed of seeds) {
    it(`R3-15 clean mixed sampling keeps every accounting invariant after each fix, seed ${seed}`, () => {
      const fixes = buildMixedTrack(seed, { allowSparse: true, noiseOn: false });
      let state = createDefaultEngine();
      let before: MeasurementSnapshot | null = null;
      let previous: SyntheticFix | null = null;
      let previousUnobserved = false;
      let expectedGapMs = 0;
      let expectedCoverageLost = false;
      for (const fix of fixes) {
        state = addFix(state, fix, fix.monotonicMs);
        const current = snapshot(state);
        if (previous !== null) {
          const elapsedMs = fix.monotonicMs - previous.monotonicMs;
          if (elapsedMs > MAX_GAP_MS) {
            expectedGapMs += elapsedMs;
            if (previousUnobserved) {
              expectedCoverageLost = true;
            }
            previousUnobserved = true;
          } else {
            previousUnobserved = false;
          }
        }
        expect(current.gapDurationMs).toBe(expectedGapMs);
        expect(current.gapDurationMs).toBeLessThanOrEqual(current.durationMs);
        expect(current.qualityReasons.includes('coverage_lost')).toBe(expectedCoverageLost);
        if (current.acceptedCount >= 2) {
          expect(current.quality === 'incomplete').toBe(expectedCoverageLost);
        }
        if (before !== null) {
          expect(current.distanceM).toBeGreaterThanOrEqual(before.distanceM);
          expect(current.gapDurationMs).toBeGreaterThanOrEqual(before.gapDurationMs);
          expect(current.gapCount - before.gapCount).toBeLessThanOrEqual(1);
          expect(current.gapCount).toBeGreaterThanOrEqual(before.gapCount);
          expect(current.gapChordM).toBeGreaterThanOrEqual(before.gapChordM);
        }
        before = current;
        previous = fix;
      }
      expect(state.acceptedCount).toBe(fixes.length);
    });

    it(`R3-15 noisy mixed sampling never improves an incomplete quality, seed ${seed}`, () => {
      const fixes = buildMixedTrack(seed, { allowSparse: true, noiseOn: true });
      let state = createDefaultEngine();
      let before: MeasurementSnapshot | null = null;
      for (const fix of fixes) {
        state = addFix(state, fix, fix.monotonicMs);
        const current = snapshot(state);
        expect(current.gapDurationMs).toBeLessThanOrEqual(current.durationMs);
        if (before !== null) {
          expect(current.distanceM).toBeGreaterThanOrEqual(before.distanceM);
          expect(current.gapDurationMs).toBeGreaterThanOrEqual(before.gapDurationMs);
          expect(current.gapCount - before.gapCount).toBeLessThanOrEqual(1);
          if (before.acceptedCount >= 2 && before.quality === 'incomplete') {
            expect(qualityRank(current.quality)).toBe(2);
          }
          if (before.qualityReasons.includes('coverage_lost')) {
            expect(current.qualityReasons).toContain('coverage_lost');
          }
        }
        before = current;
      }
    });

    it(`R3-15 a fully dense run has no coverage accounting, seed ${seed}`, () => {
      const fixes = buildMixedTrack(seed, { allowSparse: false, noiseOn: false });
      const result = run(fixes);
      expect(result.acceptedCount).toBe(fixes.length);
      expect(result.gapDurationMs).toBe(0);
      expect(result.gapCount).toBe(0);
      expect(result.gapChordM).toBe(0);
      expectNoCoverageReasons(result);
    });
  }
});

describe('R3-16 burst sampling', () => {
  const cases: SparseWalkCase[] = [
    { speedMps: 0.4, accuracyM: 5, bearingDeg: 0, intervalMs: 31000 },
    { speedMps: 0.4, accuracyM: 5, bearingDeg: 60, intervalMs: 45000 },
    { speedMps: 1.5, accuracyM: 20, bearingDeg: 180, intervalMs: 31000 },
    { speedMps: 1.5, accuracyM: 20, bearingDeg: 300, intervalMs: 60000 },
  ];

  for (const testCase of cases) {
    // Pairs of fixes one second apart. The silence between two pairs lasts intervalMs.
    it(`R3-16 pairs of fixes, ${testCase.speedMps} m/s, silence of ${testCase.intervalMs} ms between pairs`, () => {
      const waypoints = [
        { eastM: 0, northM: 0 },
        {
          eastM: 3000 * Math.sin((testCase.bearingDeg * Math.PI) / 180),
          northM: 3000 * Math.cos((testCase.bearingDeg * Math.PI) / 180),
        },
      ];
      const times: number[] = [];
      let startMs = 0;
      while (startMs <= 1800000) {
        times.push(startMs);
        times.push(startMs + 1000);
        startMs += 1000 + testCase.intervalMs;
      }
      const track = trackAtTimes(waypoints, testCase.speedMps, times, SEA_ORIGIN);
      const fixes = withAccuracy(track.fixes, testCase.accuracyM);
      const lastFix = lastOf(fixes);
      const truthM = geoDistance(fixes[0], lastFix);
      const result = run(fixes);
      expect(result.acceptedCount).toBe(fixes.length);
      expect(result.distanceM).toBe(0);
      // The covered one-second steps do not close the open run, so the gap model is exact here too.
      const expected = modelGaps(fixes, testCase.accuracyM, MAX_GAP_MS);
      expect(expected.count).toBeGreaterThan(10);
      expect(result.gapCount).toBe(expected.count);
      expect(Math.abs(result.gapChordM - expected.chordM)).toBeLessThanOrEqual(1);
      expect(result.gapChordM).toBeLessThanOrEqual(truthM + 2);
      expect(relativeError(result.gapChordM, truthM)).toBeLessThanOrEqual(0.06);
      expect(result.gapDurationMs).toBeGreaterThan(result.durationMs * 0.9);
      expect(result.quality).not.toBe('good');
      expect(result.qualityReasons).toContain('gaps');
    });
  }
});

describe('R3-17 signal loss followed by a pause', () => {
  it('R3-17 dense, 300 s of ticks, startSegment, resume and a fix keep 300000 ms as gap time', () => {
    const dense = straightTrack(500, 0, 12.5, 1000);
    const last = lastOf(dense.fixes);
    let state = tickEverySecond(feed(createDefaultEngine(), dense.fixes), last.monotonicMs, last.monotonicMs + 300000);
    expect(snapshot(state).gapDurationMs).toBe(300000);
    state = startSegment(state);
    expect(snapshot(state).gapDurationMs).toBe(300000);
    const resumeMs = last.monotonicMs + 301000;
    state = tick(state, resumeMs);
    state = resumeAfterInterruption(state, clockPairAt(resumeMs));
    const next = makeFixAt(endOf(dense.fixes), 0, 100, resumeMs - BASE_MONOTONIC_MS, 5);
    state = addFix(state, next, next.monotonicMs);
    const result = snapshot(state);
    expect(result.acceptedCount).toBe(dense.fixes.length + 1);
    expect(result.gapDurationMs).toBe(300000);
    expect(result.gapCount).toBe(0);
    expect(result.distanceM).toBe(snapshot(feed(createDefaultEngine(), dense.fixes)).distanceM);
    expect(result.qualityReasons).not.toContain('coverage_lost');
  });

  it('R3-17 an open signal loss of 90 s and markInterruption from +40 s keeps only 40 s as gap time', () => {
    const dense = straightTrack(500, 0, 12.5, 1000);
    const last = lastOf(dense.fixes);
    let state = tickEverySecond(feed(createDefaultEngine(), dense.fixes), last.monotonicMs, last.monotonicMs + 90000);
    expect(snapshot(state).gapDurationMs).toBe(90000);
    state = markInterruption(state, last.monotonicMs + 40000, last.monotonicMs + 90000);
    const interrupted = snapshot(state);
    expect(interrupted.gapDurationMs).toBe(40000);
    expect(interrupted.interruptedDurationMs).toBe(50000);
    expect(interrupted.interruptionCount).toBe(1);

    state = resumeAfterInterruption(state, clockPairAt(last.monotonicMs + 90000));
    const dense2 = straightTrack(500, 0, 12.5, 1000, endOf(dense.fixes));
    const resumed = appendAfter(dense.fixes, dense2.fixes, 91000).slice(dense.fixes.length);
    state = feed(state, resumed);
    const result = snapshot(state);
    expect(result.acceptedCount).toBe(dense.fixes.length + dense2.fixes.length);
    expect(result.gapDurationMs).toBe(40000);
    expect(result.interruptedDurationMs).toBe(50000);
    expect(result.gapCount).toBe(0);
    expect(result.qualityReasons).toContain('interrupted');
    expect(result.qualityReasons).not.toContain('coverage_lost');
  });
});

describe('R3-18 short outlier rebase', () => {
  // Moves count fixes starting at fromIndex 5 km to the east.
  function withOutliers(fixes: SyntheticFix[], fromIndex: number, count: number): SyntheticFix[] {
    const result: SyntheticFix[] = [];
    for (let index = 0; index < fixes.length; index += 1) {
      const fix = fixes[index];
      if (index >= fromIndex && index < fromIndex + count) {
        result.push({ ...fix, ...offsetPoint(fix, 5000, 0) });
      } else {
        result.push(fix);
      }
    }
    return result;
  }

  const counts: number[] = [5, 6];

  for (const count of counts) {
    it(`R3-18 ${count} consecutive far outliers inside a dense track are a counted gap without lost coverage`, () => {
      const track = straightTrack(3000, 0, 12.5, 1000);
      const result = run(withOutliers(track.fixes, 100, count));
      expect(result.gapCount).toBeGreaterThanOrEqual(1);
      expect(result.rejectedCounts.speed_outlier).toBeGreaterThanOrEqual(count - 1);
      expect(result.qualityReasons).toContain('gaps');
      expect(result.qualityReasons).not.toContain('coverage_lost');
      expect(result.quality).toBe('degraded');
    });
  }

  it('R3-18 a permanent jump of 5 km is exactly one counted gap that is degraded', () => {
    const track = straightTrack(3000, 0, 12.5, 1000);
    const result = run(withOutliers(track.fixes, 100, track.fixes.length - 100));
    expect(result.gapCount).toBe(1);
    expect(result.rejectedCounts.speed_outlier).toBe(4);
    expect(result.qualityReasons).not.toContain('coverage_lost');
    expect(result.quality).toBe('degraded');
  });
});

interface ReferenceCase {
  stepBearingDeg: number;
  stepM: number;
  smallBearingDeg: number;
  referenceAlonePasses: boolean;
}

describe('R3-19 F1: a reference with poor accuracy must not hide a real displacement', () => {
  const poorAccuracyM = 45;
  const config = DEFAULT_MEASUREMENT_CONFIG;
  // Threshold of the reference test: the reference has accuracy 45 m, the fix 5 m.
  const referenceThresholdM = config.accuracyFactor * Math.hypot(poorAccuracyM, CLEAN_ACCURACY_M);
  // Threshold of the last-fix test: both fixes have accuracy 5 m.
  const lastFixThresholdM = config.accuracyFactor * Math.hypot(CLEAN_ACCURACY_M, CLEAN_ACCURACY_M);

  // The reference is the last stop fix. The step after the first silence is 5 m, so the reference
  // distance of the 60 m and 80 m steps is about 65 m and 80 m, below 90.6 m: the reference test
  // alone would NOT pass, only the last-fix test (14.1 m) sees the displacement. For 95 m the
  // reference test passes too: the larger of the two distances is counted, once.
  const cases: ReferenceCase[] = [
    { stepBearingDeg: 30, stepM: 60, smallBearingDeg: 30, referenceAlonePasses: false },
    { stepBearingDeg: 140, stepM: 80, smallBearingDeg: 230, referenceAlonePasses: false },
    { stepBearingDeg: 300, stepM: 80, smallBearingDeg: 300, referenceAlonePasses: false },
    { stepBearingDeg: 300, stepM: 95, smallBearingDeg: 300, referenceAlonePasses: true },
    { stepBearingDeg: 75, stepM: 95, smallBearingDeg: 165, referenceAlonePasses: true },
  ];

  for (const testCase of cases) {
    it(`R3-19 ${testCase.stepM} m step at bearing ${testCase.stepBearingDeg} after a 45 m accuracy stop fix`, () => {
      const drive = straightTrack(300, 0, 12.5, 1000);
      const stopOrigin = endOf(drive.fixes);
      const stopFixes = standingFixes(stopOrigin, 20000, 1000, CLEAN_ACCURACY_M);
      stopFixes[stopFixes.length - 1] = { ...lastOf(stopFixes), accuracyM: poorAccuracyM };
      const smallRad = (testCase.smallBearingDeg * Math.PI) / 180;
      const afterStop = offsetPoint(stopOrigin, 5 * Math.sin(smallRad), 5 * Math.cos(smallRad));
      const standing = standingFixes(afterStop, 10000, 1000, CLEAN_ACCURACY_M);
      const stepRad = (testCase.stepBearingDeg * Math.PI) / 180;
      const movedTo = offsetPoint(afterStop, testCase.stepM * Math.sin(stepRad), testCase.stepM * Math.cos(stepRad));
      const secondDrive = straightTrack(300, 0, 12.5, 1000, movedTo);

      let fixes = appendAfter(drive.fixes, stopFixes, 1000);
      fixes = appendAfter(fixes, standing, 40000);
      fixes = appendAfter(fixes, secondDrive.fixes, 40000);

      const target = secondDrive.fixes[0];
      const chordM = geoDistance(lastOf(standing), target);
      const referenceM = geoDistance(lastOf(stopFixes), target);
      expect(chordM).toBeGreaterThan(lastFixThresholdM);
      expect(referenceM > referenceThresholdM).toBe(testCase.referenceAlonePasses);
      let expectedM = chordM;
      if (testCase.referenceAlonePasses && referenceM > chordM) {
        expectedM = referenceM;
      }

      const result = run(fixes);
      expect(result.acceptedCount).toBe(fixes.length);
      expect(result.gapCount).toBe(1);
      expect(Math.abs(result.gapChordM - expectedM)).toBeLessThanOrEqual(1);
      expect(result.gapDurationMs).toBe(80000);
      expect(result.qualityReasons).toContain('gaps');
      expect(result.qualityReasons).not.toContain('coverage_lost');
      expect(result.quality).toBe('degraded');
    });
  }
});

describe('R3-20 F1: out and back around the reference', () => {
  // Three fixes 40 s apart on a line with the given positions in metres along the bearing.
  function lineFixes(bearingDeg: number, positionsM: number[]): SyntheticFix[] {
    const bearingRad = (bearingDeg * Math.PI) / 180;
    const fixes: SyntheticFix[] = [];
    for (let index = 0; index < positionsM.length; index += 1) {
      const eastM = positionsM[index] * Math.sin(bearingRad);
      const northM = positionsM[index] * Math.cos(bearingRad);
      fixes.push(makeFixAt(SEA_ORIGIN, eastM, northM, index * 40000, CLEAN_ACCURACY_M));
    }
    return fixes;
  }

  // Positions at accuracy 5 m (threshold 14.1 m), expected gap chord and the reason for it.
  const cases: { name: string; positionsM: number[]; chordM: number }[] = [
    { name: '12 m out, then 24 m back past the reference', positionsM: [0, 12, -12], chordM: 24 },
    { name: '8 m out, then 16 m back past the reference', positionsM: [0, 8, -8], chordM: 16 },
    { name: 'both tests pass, reference distance 32 m beats chord 20 m', positionsM: [0, 12, 32], chordM: 32 },
    { name: 'only the reference test passes: 8 m, then 8 m further', positionsM: [0, 8, 16], chordM: 16 },
  ];
  const bearings: number[] = [0, 110, 250];

  for (const testCase of cases) {
    for (const bearingDeg of bearings) {
      it(`R3-20 ${testCase.name}, bearing ${bearingDeg}`, () => {
        const result = run(lineFixes(bearingDeg, testCase.positionsM));
        expect(result.acceptedCount).toBe(3);
        expect(result.distanceM).toBe(0);
        expect(result.gapCount).toBe(1);
        expect(Math.abs(result.gapChordM - testCase.chordM)).toBeLessThanOrEqual(1);
        expect(result.gapDurationMs).toBe(80000);
        expectCoverageLost(result);
      });
    }
  }
});

interface PathOptions {
  reverseChance: number;
  detourChance: number;
}

interface PathTrack {
  fixes: SyntheticFix[];
  // True path length travelled up to and including each fix.
  pathM: number[];
}

// Noise-free mix of dense (1-3 s) and sparse (31-120 s) steps with a random accuracy per fix. The
// heading can reverse (out and back) and a sparse step can take a detour between two fixes.
function buildPathTrack(seed: number, options: PathOptions): PathTrack {
  const random = new SeededRandom(seed);
  const speeds: number[] = [0.1, 0.4, 1.5, 5, 12.5];
  const accuracies: number[] = [3, 5, 5, 10, 20, 45];
  const fixes: SyntheticFix[] = [makeFixAt(SEA_ORIGIN, 0, 0, 0, 5)];
  const pathM: number[] = [0];
  let elapsedMs = 0;
  let eastM = 0;
  let northM = 0;
  let travelledM = 0;
  const phaseCount = 5 + Math.floor(random.next() * 4);
  for (let phase = 0; phase < phaseCount; phase += 1) {
    const speedMps = speeds[Math.floor(random.next() * speeds.length)];
    let headingRad = random.next() * 2 * Math.PI;
    const sparse = random.next() < 0.6;
    let phaseMs = 30000 + random.next() * 90000;
    if (sparse) {
      phaseMs = 300000 + random.next() * 600000;
    }
    const phaseEndMs = elapsedMs + phaseMs;
    while (elapsedMs < phaseEndMs) {
      let intervalMs = 1000 + Math.round(random.next() * 2000);
      if (sparse) {
        intervalMs = 31000 + Math.round(random.next() * 89000);
      }
      if (random.next() < options.reverseChance) {
        headingRad += Math.PI;
      }
      const detour = random.next() < options.detourChance;
      const along = 0.5 + random.next() * 1.5;
      const aside = random.next() - 0.5;
      const accuracyM = accuracies[Math.floor(random.next() * accuracies.length)];
      const stepM = (speedMps * intervalMs) / 1000;
      const stepEastM = stepM * Math.sin(headingRad);
      const stepNorthM = stepM * Math.cos(headingRad);
      const previous = fixes[fixes.length - 1];
      elapsedMs += intervalMs;
      const fix = makeFixAt(SEA_ORIGIN, eastM + stepEastM, northM + stepNorthM, elapsedMs, accuracyM);
      if (sparse && detour) {
        const waypoint = offsetPoint(
          SEA_ORIGIN,
          eastM + stepEastM * along - stepNorthM * aside,
          northM + stepNorthM * along + stepEastM * aside,
        );
        travelledM += geoDistance(previous, waypoint) + geoDistance(waypoint, fix);
      } else {
        travelledM += geoDistance(previous, fix);
      }
      eastM += stepEastM;
      northM += stepNorthM;
      fixes.push(fix);
      pathM.push(travelledM);
    }
  }
  return { fixes, pathM };
}

describe('R3-21 old-rule oracle', () => {
  const seeds: number[] = [];
  for (let seed = 201; seed <= 260; seed += 1) {
    seeds.push(seed);
  }

  for (const seed of seeds) {
    it(`R3-21 the engine never counts fewer gaps or less chord than the pre-R3 rule, seed ${seed}`, () => {
      const config = DEFAULT_MEASUREMENT_CONFIG;
      const track = buildPathTrack(seed, { reverseChance: 0.3, detourChance: 0 });
      let state = createDefaultEngine();
      let oracleCount = 0;
      let oracleChordM = 0;
      for (let index = 0; index < track.fixes.length; index += 1) {
        const fix = track.fixes[index];
        state = addFix(state, fix, fix.monotonicMs);
        expect(state.acceptedCount).toBe(index + 1);
        if (index > 0) {
          const previous = track.fixes[index - 1];
          const chordM = geoDistance(previous, fix);
          const thresholdM = Math.max(
            config.minMoveM,
            config.accuracyFactor * Math.hypot(previous.accuracyM, fix.accuracyM),
          );
          let oracleGap = false;
          if (chordM > config.maxSegmentLengthM) {
            oracleGap = true;
          }
          if (fix.monotonicMs - previous.monotonicMs > config.maxGapMs) {
            if (chordM > config.gapMinDistanceM || chordM > thresholdM) {
              oracleGap = true;
            }
          }
          if (oracleGap) {
            oracleCount += 1;
            oracleChordM += chordM;
          }
        }
        expect(state.gapCount).toBeGreaterThanOrEqual(oracleCount);
        expect(state.gapChordM + 0.000001).toBeGreaterThanOrEqual(oracleChordM);
      }
    });
  }
});

describe('R3-22 lower bound of the measured length', () => {
  const optionSets: PathOptions[] = [
    { reverseChance: 0, detourChance: 0 },
    { reverseChance: 0.3, detourChance: 0 },
    { reverseChance: 0.2, detourChance: 0.5 },
  ];
  const seeds: number[] = [];
  for (let seed = 301; seed <= 330; seed += 1) {
    seeds.push(seed);
  }

  for (const seed of seeds) {
    it(`R3-22 distance and gap chord never exceed the true path length, seed ${seed}`, () => {
      for (const options of optionSets) {
        const track = buildPathTrack(seed, options);
        let state = createDefaultEngine();
        for (let index = 0; index < track.fixes.length; index += 1) {
          const fix = track.fixes[index];
          state = addFix(state, fix, fix.monotonicMs);
          expect(state.distanceM).toBeLessThanOrEqual(track.pathM[index] + 0.05);
          expect(state.distanceM + state.gapChordM).toBeLessThanOrEqual(track.pathM[index] + 0.05);
        }
      }
    });
  }
});

describe('R3-23 F4: open signal loss settled when persistent clock faults break the segment', () => {
  const HOUR_MS = 3600000;

  it('R3-23 gap time never drops and coverage_lost never disappears during the clock faults', () => {
    const dense = straightTrack(500, 0, 12.5, 1000);
    const last = lastOf(dense.fixes);
    let state = feed(createDefaultEngine(), dense.fixes);
    const gapFix = makeFixAt(endOf(dense.fixes), 0, 400, last.monotonicMs - BASE_MONOTONIC_MS + 40000, 5);
    state = addFix(state, gapFix, gapFix.monotonicMs);
    expect(snapshot(state).gapDurationMs).toBe(40000);
    expect(snapshot(state).gapCount).toBe(1);

    state = tickEverySecond(state, gapFix.monotonicMs, gapFix.monotonicMs + 60000);
    const open = snapshot(state);
    expect(open.isSignalLost).toBe(true);
    expect(open.gapDurationMs).toBe(100000);
    expect(open.qualityReasons).toContain('coverage_lost');

    for (let second = 1; second <= 25; second += 1) {
      const nowMs = gapFix.monotonicMs + 60000 + second * SECOND_MS;
      state = tick(state, nowMs);
      expect(snapshot(state).gapDurationMs).toBeGreaterThanOrEqual(100000);
      expect(snapshot(state).qualityReasons).toContain('coverage_lost');
      // The wall clock disagrees with the monotonic clock by one hour: the resume is refused.
      state = resumeAfterInterruption(state, { timestampMs: nowMs + CLOCK_OFFSET_MS + HOUR_MS, monotonicMs: nowMs });
      expect(snapshot(state).gapDurationMs).toBeGreaterThanOrEqual(100000);
      const skewed = makeFixAt(gapFix, 0, 10 * second, nowMs - BASE_MONOTONIC_MS, 5);
      state = addFix(state, { ...skewed, timestampMs: skewed.timestampMs + HOUR_MS }, nowMs);
      const result = snapshot(state);
      expect(result.gapDurationMs).toBeGreaterThanOrEqual(100000);
      expect(result.qualityReasons).toContain('coverage_lost');
      expect(result.acceptedCount).toBe(dense.fixes.length + 1);
    }
    const final = snapshot(state);
    expect(final.rejectedCounts.clock_skew).toBe(25);
    expect(final.qualityReasons).toContain('clock_coverage_lost');
    expect(final.qualityReasons).toContain('coverage_lost');
    expect(final.quality).toBe('incomplete');
  });
});

describe('R3-24 restore during an open signal loss', () => {
  function restoreAndContinue(openState: EngineState): void {
    const saved: MeasurementSnapshot = JSON.parse(JSON.stringify(snapshot(openState)));
    const restored = restoreFromSnapshot(saved, DEFAULT_MEASUREMENT_CONFIG);
    expect(restored.ok).toBe(true);
    if (!restored.ok) {
      return;
    }
    // The restored gap time is exactly the saved one, including the open signal loss time.
    expect(snapshot(restored.value).gapDurationMs).toBe(saved.gapDurationMs);
    if (saved.qualityReasons.includes('coverage_lost')) {
      expect(snapshot(restored.value).qualityReasons).toContain('coverage_lost');
    }
    // The restored engine needs a trusted resume clock reading, as the open signal loss was saved.
    const resumeMs = openState.observedMonotonicMs;
    expect(resumeMs).not.toBeNull();
    if (resumeMs === null) {
      return;
    }
    let state = resumeAfterInterruption(restored.value, clockPairAt(resumeMs + 5000));
    let previousGapMs = snapshot(state).gapDurationMs;
    expect(previousGapMs).toBe(saved.gapDurationMs);
    const dense = straightTrack(300, 0, 12.5, 1000);
    const anchorFix = makeFixAt(SEA_ORIGIN, 0, 0, resumeMs - BASE_MONOTONIC_MS, 5);
    const continued = appendAfter([anchorFix], dense.fixes, 5000).slice(1);
    for (const fix of continued) {
      state = addFix(state, fix, fix.monotonicMs);
      const current = snapshot(state);
      expect(current.gapDurationMs).toBeGreaterThanOrEqual(previousGapMs);
      expect(current.gapDurationMs).toBeGreaterThanOrEqual(saved.gapDurationMs);
      if (saved.qualityReasons.includes('coverage_lost')) {
        expect(current.qualityReasons).toContain('coverage_lost');
      }
      previousGapMs = current.gapDurationMs;
    }
    expect(state.acceptedCount).toBe(saved.acceptedCount + dense.fixes.length);
  }

  it('R3-24 dense drive, 90 s of ticks only, snapshot, restore and continue', () => {
    const dense = straightTrack(500, 0, 12.5, 1000);
    const lastMs = lastOf(dense.fixes).monotonicMs;
    const state = tickEverySecond(feed(createDefaultEngine(), dense.fixes), lastMs, lastMs + 90000);
    expect(snapshot(state).gapDurationMs).toBe(90000);
    restoreAndContinue(state);
  });

  it('R3-24 the same after an unobserved step that had reported coverage_lost', () => {
    const dense = straightTrack(500, 0, 12.5, 1000);
    const last = lastOf(dense.fixes);
    let state = feed(createDefaultEngine(), dense.fixes);
    const gapFix = makeFixAt(endOf(dense.fixes), 0, 400, last.monotonicMs - BASE_MONOTONIC_MS + 40000, 5);
    state = addFix(state, gapFix, gapFix.monotonicMs);
    state = tickEverySecond(state, gapFix.monotonicMs, gapFix.monotonicMs + 90000);
    const reported = snapshot(state);
    expect(reported.gapDurationMs).toBe(130000);
    expect(reported.qualityReasons).toContain('coverage_lost');
    restoreAndContinue(state);
  });
});

describe('R3-25 long and short rebase', () => {
  // Fixes of a northbound drive at 12.5 m/s, one per second, optionally moved 20 km east.
  function driveFix(second: number, farEastM: number): SyntheticFix {
    return makeFixAt(SEA_ORIGIN, farEastM, 12.5 * second, second * 1000, 5);
  }

  function denseBase(): SyntheticFix[] {
    const fixes: SyntheticFix[] = [];
    for (let second = 0; second <= 100; second += 1) {
      fixes.push(driveFix(second, 0));
    }
    return fixes;
  }

  it('R3-25 a rebase after a silence above 30 s counts as an unobserved interval', () => {
    // Outliers 40 s to 44 s after the last accepted fix: speeds of about 500 m/s are rejected, the
    // fifth consecutive one forces the rebase.
    const fixes = denseBase();
    for (let second = 140; second <= 144; second += 1) {
      fixes.push(driveFix(second, 20000));
    }
    let state = feed(createDefaultEngine(), fixes);
    const afterRebase = snapshot(state);
    expect(afterRebase.rejectedCounts.speed_outlier).toBe(4);
    expect(afterRebase.acceptedCount).toBe(102);
    expect(afterRebase.gapCount).toBe(1);
    expect(afterRebase.gapDurationMs).toBe(44000);
    expect(afterRebase.qualityReasons).not.toContain('coverage_lost');

    // A second unobserved interval right after it, without a covered step.
    state = addFix(state, driveFix(184, 20000), driveFix(184, 20000).monotonicMs);
    const result = snapshot(state);
    expect(result.gapCount).toBe(2);
    expect(result.gapDurationMs).toBe(84000);
    expectCoverageLost(result);
  });

  it('R3-25 a covered step after the long rebase keeps the next gap a single gap', () => {
    const fixes = denseBase();
    for (let second = 140; second <= 144; second += 1) {
      fixes.push(driveFix(second, 20000));
    }
    fixes.push(driveFix(145, 20000));
    fixes.push(driveFix(185, 20000));
    const result = run(fixes);
    expect(result.gapCount).toBe(2);
    expect(result.gapDurationMs).toBe(84000);
    expect(result.qualityReasons).not.toContain('coverage_lost');
  });

  it('R3-25 the short rebase of R3-18 does not start a wait for coverage', () => {
    const fixes = denseBase();
    for (let second = 101; second <= 105; second += 1) {
      fixes.push(driveFix(second, 20000));
    }
    fixes.push(driveFix(145, 20000));
    const result = run(fixes);
    expect(result.rejectedCounts.speed_outlier).toBe(4);
    expect(result.gapCount).toBe(2);
    expect(result.gapDurationMs).toBe(45000);
    expect(result.qualityReasons).toContain('gaps');
    expect(result.qualityReasons).not.toContain('coverage_lost');
  });
});

describe('R3-26 a single silence inside a long trip', () => {
  it('R3-26 90 s silence at a stop without displacement is reported as unobserved time only', () => {
    const first = straightTrack(13500, 0, 12.5, 1000);
    const stopOrigin = endOf(first.fixes);
    const standingBefore = standingFixes(stopOrigin, 60000, 1000, CLEAN_ACCURACY_M);
    const standingAfter = standingFixes(stopOrigin, 60000, 1000, CLEAN_ACCURACY_M);
    const second = straightTrack(13500, 0, 12.5, 1000, stopOrigin);
    let fixes = appendAfter(first.fixes, standingBefore, 1000);
    fixes = appendAfter(fixes, standingAfter, 90000);
    fixes = appendAfter(fixes, second.fixes, 1000);
    const result = run(fixes);
    const truthM = first.lengthM + second.lengthM;
    expect(result.acceptedCount).toBe(fixes.length);
    expect(result.durationMs).toBeGreaterThan(2300000);
    expect(result.gapCount).toBe(0);
    expect(result.gapChordM).toBe(0);
    expect(result.gapDurationMs).toBe(90000);
    expect(result.qualityReasons).not.toContain('coverage_lost');
    expect(result.qualityReasons).not.toContain('gaps');
    // 90 s of 2370 s is below the 5 % limit of gap_ratio.
    expect(result.qualityReasons).not.toContain('gap_ratio');
    expect(relativeError(result.distanceM, truthM)).toBeLessThanOrEqual(0.03);
    expect(result.distanceM).toBeLessThanOrEqual(truthM + 2);
  });
});

describe('R3-27 an interruption declared from before the last accepted fix', () => {
  const fromOffsetsMs: number[] = [0, -5000, -30000];

  for (const fromOffsetMs of fromOffsetsMs) {
    it(`R3-27 interruption from ${fromOffsetMs} ms relative to the last fix is incomplete and stays so`, () => {
      const dense = straightTrack(500, 0, 12.5, 1000);
      const last = lastOf(dense.fixes);
      let state = tickEverySecond(feed(createDefaultEngine(), dense.fixes), last.monotonicMs, last.monotonicMs + 60000);
      expect(snapshot(state).gapDurationMs).toBe(60000);

      const fromMs = last.monotonicMs + fromOffsetMs;
      const toMs = last.monotonicMs + 60000;
      state = markInterruption(state, fromMs, toMs);
      const interrupted = snapshot(state);
      expect(interrupted.quality).toBe('incomplete');
      expect(interrupted.qualityReasons).toContain('interrupted');
      expect(interrupted.interruptedDurationMs).toBe(toMs - fromMs);
      // Only the part of the open loss before the declared start is gap time: nothing here.
      expect(interrupted.gapDurationMs).toBe(0);

      state = resumeAfterInterruption(state, clockPairAt(toMs));
      const next = straightTrack(500, 0, 12.5, 1000, endOf(dense.fixes));
      const resumed = appendAfter(dense.fixes, next.fixes, 61000).slice(dense.fixes.length);
      for (const fix of resumed) {
        state = addFix(state, fix, fix.monotonicMs);
        const current = snapshot(state);
        expect(qualityRank(current.quality)).toBe(2);
        expect(current.qualityReasons).toContain('interrupted');
        expect(current.interruptedDurationMs).toBe(toMs - fromMs);
      }
      expect(state.acceptedCount).toBe(dense.fixes.length + next.fixes.length);
    });
  }
});

describe('R3-28 sampling with a tick every second', () => {
  const walkCases: SparseWalkCase[] = [
    { speedMps: 0.4, accuracyM: 5, bearingDeg: 0, intervalMs: 31000 },
    { speedMps: 0.4, accuracyM: 5, bearingDeg: 90, intervalMs: 60000 },
    { speedMps: 1.5, accuracyM: 20, bearingDeg: 135, intervalMs: 45000 },
  ];

  // Every interval used here is above 30 s, so it is above the 20 s signal loss limit as well and
  // all numbers equal the ones without ticks (the unobserved steps are the same steps).
  for (const testCase of walkCases) {
    const label = `${testCase.speedMps} m/s, accuracy ${testCase.accuracyM} m, every ${testCase.intervalMs} ms`;
    it(`R3-28 slow walk ${label}`, () => {
      const lengthM = testCase.speedMps * 1800;
      const track = straightTrack(lengthM, testCase.bearingDeg, testCase.speedMps, testCase.intervalMs);
      const fixes = withAccuracy(track.fixes, testCase.accuracyM);
      const result = snapshot(feedWithTicks(createDefaultEngine(), fixes));
      const expected = modelGaps(fixes, testCase.accuracyM, MAX_GAP_MS);
      expect(result.acceptedCount).toBe(fixes.length);
      expect(result.distanceM).toBe(0);
      expect(result.gapCount).toBe(expected.count);
      expect(Math.abs(result.gapChordM - expected.chordM)).toBeLessThanOrEqual(1);
      expect(result.gapDurationMs).toBe(result.durationMs);
      expect(result.qualityReasons).toContain('gaps');
      expect(result.qualityReasons).toContain('gap_ratio');
      expectCoverageLost(result);
    });
  }

  const standingIntervals: number[] = [31000, 45000, 60000];
  for (const intervalMs of standingIntervals) {
    it(`R3-28 sparse standing still every ${intervalMs} ms`, () => {
      const result = snapshot(feedWithTicks(createDefaultEngine(), stationary(1800000, intervalMs, 3, 281)));
      expect(result.distanceM).toBe(0);
      expect(result.gapDurationMs).toBe(result.durationMs);
      expect(result.qualityReasons).toContain('gap_ratio');
      expectCoverageLost(result);
    });
  }

  it('R3-28 a stop sampled every 45 s between two drives', () => {
    const first = straightTrack(2000, 0, 12.5, 1000);
    const stopOrigin = endOf(first.fixes);
    const second = straightTrack(2000, 0, 12.5, 1000, stopOrigin);
    const truthM = first.lengthM + second.lengthM;
    const stop = stationary(300000, 45000, 3, 282, stopOrigin);
    const fixes = appendAfter(appendAfter(first.fixes, stop, 1000), second.fixes, 1000);
    const result = snapshot(feedWithTicks(createDefaultEngine(), fixes));
    expect(result.acceptedCount).toBe(fixes.length);
    expect(relativeError(result.distanceM, truthM)).toBeLessThanOrEqual(0.03);
    expect(result.distanceM).toBeLessThanOrEqual(truthM + 40);
    expect(result.gapDurationMs).toBe(270000);
    expectCoverageLost(result);

    const denseStop = stationary(300000, 1000, 3, 282, stopOrigin);
    const control = snapshot(feedWithTicks(
      createDefaultEngine(),
      appendAfter(appendAfter(first.fixes, denseStop, 1000), second.fixes, 1000),
    ));
    expect(control.gapDurationMs).toBe(0);
    expectNoCoverageReasons(control);
  });

  it('R3-28 dense drive, sparse walk, dense drive keeps the earlier distance', () => {
    const first = straightTrack(2000, 0, 12.5, 1000);
    const walk = straightTrack(0.4 * 900, 90, 0.4, 31000, endOf(first.fixes));
    const third = straightTrack(2000, 0, 12.5, 1000, endOf(walk.fixes));
    const afterFirst = appendAfter(first.fixes, walk.fixes, 31000);
    const all = appendAfter(afterFirst, third.fixes, 1000);
    const truthM = first.lengthM + third.lengthM;

    const beforeWalk = snapshot(feedWithTicks(createDefaultEngine(), first.fixes));
    const afterWalk = snapshot(feedWithTicks(createDefaultEngine(), afterFirst));
    expect(afterWalk.distanceM).toBe(beforeWalk.distanceM);
    expectCoverageLost(afterWalk);

    const result = snapshot(feedWithTicks(createDefaultEngine(), all));
    expect(relativeError(result.distanceM, truthM)).toBeLessThanOrEqual(0.03);
    expect(result.distanceM).toBeLessThanOrEqual(truthM + 2);
    expect(result.distanceM).toBeGreaterThan(afterWalk.distanceM + 1900);
    expectCoverageLost(result);
  });
});

describe('R3-29 the open reference of unobserved steps is cleared when it must be', () => {
  // Fixes of a northbound drive at 12.5 m/s with one fix per second, from second 0 to second 100.
  function denseDrive(): SyntheticFix[] {
    const fixes: SyntheticFix[] = [];
    for (let second = 0; second <= 100; second += 1) {
      fixes.push(makeFixAt(SEA_ORIGIN, 0, 12.5 * second, second * 1000, CLEAN_ACCURACY_M));
    }
    return fixes;
  }

  // Standing fixes at one point, one per second from fromSecond to toSecond.
  function standingBetween(eastM: number, northM: number, fromSecond: number, toSecond: number): SyntheticFix[] {
    const fixes: SyntheticFix[] = [];
    for (let second = fromSecond; second <= toSecond; second += 1) {
      fixes.push(makeFixAt(SEA_ORIGIN, eastM, northM, second * 1000, CLEAN_ACCURACY_M));
    }
    return fixes;
  }

  // Five fixes one second apart that are 20 km away from the track: the fifth one forces a rebase.
  function outliersAfter(lastSecond: number, northM: number): SyntheticFix[] {
    return standingBetween(20000, northM, lastSecond + 1, lastSecond + 5);
  }

  it('R3-29 a pause clears the reference: no gap from the position before the pause', () => {
    // Second 140 is 40 s after the drive ended at the same point: unobserved, no displacement, so
    // a reference opens at that point. The pause starts, the first fix after it is 500 m away.
    const before = denseDrive().concat(makeFixAt(SEA_ORIGIN, 0, 1250, 140000, CLEAN_ACCURACY_M));
    let state = feed(createDefaultEngine(), before);
    expect(snapshot(state).gapCount).toBe(0);
    expect(snapshot(state).gapDurationMs).toBe(40000);
    state = startSegment(state);
    let after = standingBetween(0, 1750, 200, 210);
    // 40 s of silence that ends 5 m from the last fix: far from the pre-pause point only.
    after = after.concat(makeFixAt(SEA_ORIGIN, 0, 1755, 250000, CLEAN_ACCURACY_M));
    state = feed(state, after);
    const result = snapshot(state);
    expect(result.acceptedCount).toBe(before.length + after.length);
    expect(result.gapCount).toBe(0);
    expect(result.gapChordM).toBe(0);
    expect(result.gapDurationMs).toBe(80000);
    expect(result.qualityReasons).not.toContain('gaps');
    expect(result.qualityReasons).not.toContain('coverage_lost');
  });

  it('R3-29 a short rebase clears the reference: only the rebase gap is counted', () => {
    const fixes = denseDrive().concat(makeFixAt(SEA_ORIGIN, 0, 1250, 140000, CLEAN_ACCURACY_M));
    const withOutliers = fixes.concat(outliersAfter(140, 1250));
    const settled = withOutliers.concat(standingBetween(20000, 1250, 146, 156));
    const result = run(settled.concat(makeFixAt(SEA_ORIGIN, 20005, 1250, 196000, CLEAN_ACCURACY_M)));
    expect(result.rejectedCounts.speed_outlier).toBe(4);
    // The rebase is the only gap. The 20 km from the old reference is not displacement.
    expect(result.gapCount).toBe(1);
    expect(result.gapChordM).toBe(0);
    // 40 s before the rebase, 5 s of rebase interval and 40 s at the end.
    expect(result.gapDurationMs).toBe(85000);
    expect(result.qualityReasons).not.toContain('coverage_lost');
  });

  it('R3-29 a short rebase keeps the wait for coverage: the next unobserved step loses coverage', () => {
    const fixes = denseDrive().concat(makeFixAt(SEA_ORIGIN, 0, 1250, 140000, CLEAN_ACCURACY_M));
    const rebased = fixes.concat(outliersAfter(140, 1250));
    const result = run(rebased.concat(makeFixAt(SEA_ORIGIN, 20005, 1250, 185000, CLEAN_ACCURACY_M)));
    expect(result.gapCount).toBe(1);
    expect(result.gapDurationMs).toBe(85000);
    expectCoverageLost(result);
  });

  it('R3-29 control: one covered step after the short rebase keeps coverage', () => {
    const fixes = denseDrive().concat(makeFixAt(SEA_ORIGIN, 0, 1250, 140000, CLEAN_ACCURACY_M));
    const rebased = fixes.concat(outliersAfter(140, 1250)).concat(standingBetween(20000, 1250, 146, 146));
    const result = run(rebased.concat(makeFixAt(SEA_ORIGIN, 20005, 1250, 186000, CLEAN_ACCURACY_M)));
    expect(result.gapCount).toBe(1);
    expect(result.gapDurationMs).toBe(85000);
    expect(result.qualityReasons).not.toContain('coverage_lost');
  });

  const bearings: number[] = [0, 100, 215];

  for (const bearingDeg of bearings) {
    it(`R3-29 a gap step by the old rule counts its chord, not the reference distance, bearing ${bearingDeg}`, () => {
      // Reference fix with accuracy 45 m: its threshold is 2 * hypot(45, 5) = 90.6 m. The second fix is
      // 80 m away (no evidence, the reference stays open). The third fix is 120 m further on: the chord
      // is 120 m (above 100 m, a gap), the distance from the reference is 200 m. The chord is counted.
      const bearingRad = (bearingDeg * Math.PI) / 180;
      const along = [0, 80, 200];
      const accuracies = [45, 5, 5];
      const fixes: SyntheticFix[] = [];
      for (let index = 0; index < along.length; index += 1) {
        const eastM = along[index] * Math.sin(bearingRad);
        const northM = along[index] * Math.cos(bearingRad);
        fixes.push(makeFixAt(SEA_ORIGIN, eastM, northM, index * 40000, accuracies[index]));
      }
      const chordM = geoDistance(fixes[1], fixes[2]);
      const referenceM = geoDistance(fixes[0], fixes[2]);
      expect(referenceM - chordM).toBeGreaterThan(20);
      const result = run(fixes);
      expect(result.acceptedCount).toBe(3);
      expect(result.gapCount).toBe(1);
      expect(Math.abs(result.gapChordM - chordM)).toBeLessThanOrEqual(1);
      expect(result.gapDurationMs).toBe(80000);
    });
  }
});
