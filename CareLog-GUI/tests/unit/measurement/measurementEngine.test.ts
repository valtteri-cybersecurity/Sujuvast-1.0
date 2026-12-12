import { describe, expect, it } from 'vitest';
import {
  addFix,
  createDefaultEngine,
  createEngine,
  type EngineState,
  markInterruption,
  resumeAfterInterruption,
  type MeasurementSnapshot,
  restoreFromSnapshot,
  snapshot,
  startSegment,
  tick,
} from '../../../src/features/measurement/engine/measurementEngine';
import { DEFAULT_MEASUREMENT_CONFIG } from '../../../src/features/measurement/engine/measurementConfig';
import { distanceBetweenM } from '../../../src/features/measurement/engine/geodesy';
import {
  jitteredTimes,
  type LocalPoint,
  offsetPoint,
  type Origin,
  polylineTrack,
  SEA_ORIGIN,
  shiftTime,
  stationary,
  straightTrack,
  type SyntheticFix,
  trackAtTimes,
  withGap,
  withNoise,
  withSpike,
} from './trackFactory';

// Expected values come from the synthetic ground truth in trackFactory.ts, never from the engine output.

const ALLOWED_REASONS: string[] = [
  'interrupted',
  'max_duration',
  'too_few_points',
  'gaps',
  'gap_ratio',
  'rejected_ratio',
  'low_accuracy',
  'clock_skew',
  'clock_coverage_lost',
  'coverage_lost',
  'short_trip',
  'uncertain_motion',
];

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

function relativeError(measuredM: number, truthM: number): number {
  return Math.abs(measuredM - truthM) / truthM;
}

function lastOf(fixes: SyntheticFix[]): SyntheticFix {
  return fixes[fixes.length - 1];
}

// Appends piece so that its first fix comes intervalMs after the last fix of target.
function appendAfter(target: SyntheticFix[], piece: SyntheticFix[], intervalMs: number): SyntheticFix[] {
  const offsetMs = lastOf(target).monotonicMs + intervalMs - piece[0].monotonicMs;
  const result: SyntheticFix[] = [];
  for (const fix of target) {
    result.push(fix);
  }
  for (const fix of shiftTime(piece, offsetMs)) {
    result.push(fix);
  }
  return result;
}

// A second synthetic acquisition during a one-second dwell. Use the clean
// endpoint as ground truth so noise in the preceding observation is independent.
function withEndpointReading(fixes: SyntheticFix[], endpoint: Origin): SyntheticFix[] {
  const last = lastOf(fixes);
  return fixes.concat({
    ...last,
    ...offsetPoint(endpoint, 0.5, -0.5),
    timestampMs: last.timestampMs + 1000,
    monotonicMs: last.monotonicMs + 1000,
  });
}

function completionInput(fixes: SyntheticFix[], endpoint: Origin, confirmed: boolean): SyntheticFix[] {
  if (confirmed) {
    return withEndpointReading(fixes, endpoint);
  }
  return fixes;
}

function geoDistance(first: SyntheticFix, second: SyntheticFix): number {
  const result = distanceBetweenM(
    { latitudeDeg: first.latitudeDeg, longitudeDeg: first.longitudeDeg },
    { latitudeDeg: second.latitudeDeg, longitudeDeg: second.longitudeDeg },
  );
  if (!result.ok) {
    throw new Error('test distance failed');
  }
  return result.value;
}

// Zigzag route: segments of equal length with the given bearings in degrees.
function zigzag(bearingsDeg: number[], segmentM: number): LocalPoint[] {
  const points: LocalPoint[] = [{ eastM: 0, northM: 0 }];
  for (const bearingDeg of bearingsDeg) {
    const previous = points[points.length - 1];
    const bearingRad = (bearingDeg * Math.PI) / 180;
    points.push({
      eastM: previous.eastM + segmentM * Math.sin(bearingRad),
      northM: previous.northM + segmentM * Math.cos(bearingRad),
    });
  }
  return points;
}

function containsDigit(text: string): boolean {
  for (const character of text) {
    if (character >= '0' && character <= '9') {
      return true;
    }
  }
  return false;
}

describe('measurement engine distance scenarios', () => {
  it('S01 straight 10 km known length has error at most 0.1 % with confirmed completion', () => {
    const track = straightTrack(10000, 0, 12.5, 1000);
    const fixes = appendAfter(track.fixes, [lastOf(track.fixes)], 1000);
    const result = run(fixes);
    expect(result.acceptedCount).toBe(fixes.length);
    expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.001);
  });

  it('S01 keeps only confirmed distance if the last observation is unconfirmed', () => {
    const track = straightTrack(10000, 0, 12.5, 1000);
    const result = run(track.fixes);
    const lastLegM = geoDistance(track.fixes[track.fixes.length - 2], lastOf(track.fixes));
    expect(result.acceptedCount).toBe(track.fixes.length);
    expect(result.distanceM).toBe(Math.round(track.lengthM - lastLegM));
    expect(result.qualityReasons).toContain('uncertain_motion');
  });

  it('S02 winding 15 km route with 40 turns, sigma 5 m, 2 s, 60 km/h has error at most 3 %', () => {
    const bearings: number[] = [];
    for (let index = 0; index < 41; index += 1) {
      if (index % 2 === 0) {
        bearings.push(30);
      } else {
        bearings.push(-30);
      }
    }
    const track = polylineTrack(zigzag(bearings, 15000 / 41), 60 / 3.6, 2000);
    const result = run(withNoise(track.fixes, 5, 2));
    expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.03);
  });

  it('S03 out-and-back 2 x 5 km has error at most 3 %', () => {
    const waypoints: LocalPoint[] = [
      { eastM: 0, northM: 0 },
      { eastM: 0, northM: 5000 },
      { eastM: 0, northM: 0 },
    ];
    const track = polylineTrack(waypoints, 20, 2000);
    const result = run(withNoise(track.fixes, 5, 3));
    expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.03);
  });

  it('S04 several stops with stationary noise sigma 10 m add at most 30 m each', () => {
    let fixes: SyntheticFix[] = [];
    let truthM = 0;
    let seed = 40;
    for (let leg = 0; leg < 4; leg += 1) {
      let start: Origin = SEA_ORIGIN;
      if (fixes.length > 0) {
        start = { latitudeDeg: lastOf(fixes).latitudeDeg, longitudeDeg: lastOf(fixes).longitudeDeg };
      }
      if (leg > 0) {
        fixes = appendAfter(fixes, stationary(600000, 1000, 10, seed, start), 1000);
        seed += 1;
      }
      const drive = straightTrack(2000, 0, 12.5, 1000, start);
      truthM += drive.lengthM;
      if (fixes.length === 0) {
        fixes = drive.fixes;
      } else {
        fixes = appendAfter(fixes, drive.fixes, 1000);
      }
    }
    const result = run(fixes);
    expect(result.distanceM).toBeLessThanOrEqual(truthM + 3 * 30);
    expect(relativeError(result.distanceM, truthM)).toBeLessThanOrEqual(0.03);
  });

  it('S05 stationary phone 60 min, sigma 10 m, 1 s stays at most 50 m', () => {
    const result = run(stationary(3600000, 1000, 10, 5));
    expect(result.distanceM).toBeLessThanOrEqual(50);
  });

  it('F13 stationary phone 30 min stays within 100 m', () => {
    const result = run(stationary(1800000, 1000, 10, 130));
    expect(result.distanceM).toBeLessThanOrEqual(100);
  });

  it('F14 correlated stationary noise over 30 minutes stays within 100 m', () => {
    const base = stationary(1800000, 1000, 1, 140);
    const fixes: SyntheticFix[] = [];
    for (let index = 0; index < base.length; index += 1) {
      const fix = base[index];
      const phase = index / 37;
      const point = offsetPoint(fix, 8 * Math.sin(phase), 8 * Math.cos(phase));
      fixes.push({ ...fix, ...point, accuracyM: 5 });
    }
    const result = run(fixes);
    expect(result.distanceM).toBeLessThanOrEqual(100);
  });

  it('repeated clock-skew observations never rebase the movement anchor', () => {
    const track = straightTrack(2000, 0, 10, 1000);
    let state = feed(createDefaultEngine(), track.fixes.slice(0, 20));
    const anchorBeforeSkew = state.anchor;
    const skewedFixes: SyntheticFix[] = [];
    for (let index = 20; index < track.fixes.length; index += 1) {
      const fix = track.fixes[index];
      skewedFixes.push({ ...fix, timestampMs: fix.timestampMs + 3600000 });
    }

    state = feed(state, skewedFixes);

    expect(state.rejectedCounts.clock_skew).toBe(skewedFixes.length);
    expect(state.anchor).toEqual(anchorBeforeSkew);
  });

  it('does not add distance for a plausible 20 m spike that returns to established motion', () => {
    const track = straightTrack(300, 0, 10, 1000);
    const spikeIndex = 10;
    const spiked = track.fixes.slice();
    const spike = spiked[spikeIndex];
    spiked[spikeIndex] = { ...spike, ...offsetPoint(spike, 0, 20) };

    const result = run(spiked);

    expect(result.distanceM).toBeLessThanOrEqual(track.lengthM + 10);
  });

  it('keeps the F14 confined movement interpretation uncertain without confirmed distance', () => {
    const base = stationary(1800000, 1000, 1, 140);
    const fixes: SyntheticFix[] = [];
    for (let index = 0; index < base.length; index += 1) {
      const fix = base[index];
      const phase = index / 37;
      const point = offsetPoint(fix, 8 * Math.sin(phase), 8 * Math.cos(phase));
      fixes.push({ ...fix, ...point, accuracyM: 5 });
    }

    const result = run(fixes);

    expect(result.distanceM).toBeLessThanOrEqual(100);
    expect(result.qualityReasons).toContain('short_trip');
    expect(result.qualityReasons).toContain('uncertain_motion');
    expect(result.quality).toBe('degraded');
  });

  it('keeps correlated uncertainty degraded across strengths, seeds and periods', () => {
    const strengths = [4, 8, 12];
    const seeds = [141, 142, 143];
    const periods = [23, 37, 61];
    for (const strength of strengths) {
      for (const seed of seeds) {
        for (const period of periods) {
          const base = stationary(1800000, 1000, 1, seed);
          const fixes: SyntheticFix[] = [];
          for (let index = 0; index < base.length; index += 1) {
            const fix = base[index];
            const phase = index / period;
            const point = offsetPoint(fix, strength * Math.sin(phase), strength * Math.cos(phase));
            fixes.push({ ...fix, ...point, accuracyM: 5 });
          }
          const result = run(fixes);
          expect(result.quality).toBe('degraded');
          expect(result.qualityReasons).toContain('short_trip');
    expect(result.qualityReasons).toContain('uncertain_motion');
          expect(result.distanceM).toBeLessThanOrEqual(100);
        }
      }
    }
  });

  it('F15 leaves the last unconfirmed noise point out of distance', () => {
    const first = stationary(0, 1000, 1, 150)[0];
    const noisyPoint = offsetPoint(first, 20, 0);
    const last = {
      ...first,
      ...noisyPoint,
      timestampMs: first.timestampMs + 1000,
      monotonicMs: first.monotonicMs + 1000,
    };
    const result = run([first, last]);
    expect(result.acceptedCount).toBe(2);
    expect(result.distanceM).toBe(0);
  });

  it('F16 rejects an isolated spike when the next point returns to the route', () => {
    const track = straightTrack(1000, 0, 10, 1000);
    const spiked = withSpike(track.fixes, 20, 250);
    const result = run(spiked);
    expect(result.rejectedCounts.speed_outlier).toBeGreaterThanOrEqual(1);
    expect(result.distanceM).toBeLessThanOrEqual(track.lengthM + 20);
  });

  it.each([false, true])('F17 out-and-back route, endpoint confirmed=%s', (confirmed) => {
    const track = polylineTrack(
      [
        { eastM: 0, northM: 0 },
        { eastM: 0, northM: 300 },
        { eastM: 0, northM: 0 },
      ],
      10,
      1000,
    );
    const fixes = completionInput(track.fixes, SEA_ORIGIN, confirmed);
    const result = run(fixes);
    expect(result.acceptedCount).toBe(fixes.length);
    if (confirmed) {
      expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.01);
      expect(result.qualityReasons).not.toContain('uncertain_motion');
    } else {
      const pendingM = geoDistance(fixes[fixes.length - 2], lastOf(fixes));
      expect(result.distanceM).toBe(Math.round(track.lengthM - pendingM));
      expect(result.qualityReasons).toContain('uncertain_motion');
    }
  });

  it('F18 does not create a gap for stationary fixes over 30 seconds', () => {
    const result = run(withGap(stationary(60000, 1000, 2, 180), 10000, 50000));
    expect(result.gapCount).toBe(0);
    expect(result.distanceM).toBeLessThanOrEqual(100);
  });

  it('F19 creates a gap for real displacement over 100 m after more than 30 seconds', () => {
    const first = stationary(0, 1000, 1, 190)[0];
    const destination = offsetPoint(first, 150, 0);
    const second = {
      ...first,
      ...destination,
      timestampMs: first.timestampMs + 31000,
      monotonicMs: first.monotonicMs + 31000,
    };
    const result = run([first, second]);
    expect(result.acceptedCount).toBe(2);
    expect(result.gapCount).toBe(1);
    expect(result.distanceM).toBe(0);
    expect(result.gapChordM).toBeGreaterThan(100);
  });

  it('preserves counters and distance for a partial wall-clock rollback pair', () => {
    const fixes = straightTrack(300, 0, 10, 1000).fixes;
    const before = feed(createDefaultEngine(), fixes.slice(0, 3));
    const last = fixes[2];
    const paused = markInterruption(before, last.monotonicMs, last.monotonicMs + 30000);
    const ready = resumeAfterInterruption(paused, {
      timestampMs: last.timestampMs + 20000, monotonicMs: last.monotonicMs + 30000,
    });
    expect(ready.awaitingResumeClock).toBe(true);
    const rollback = { ...last, timestampMs: last.timestampMs + 25000, monotonicMs: last.monotonicMs + 31000 };
    const after = addFix(ready, rollback, last.monotonicMs + 25000);
    expect(after.rejectedCounts.clock_skew).toBe(1);
    expect(after.acceptedCount).toBe(before.acceptedCount);
    expect(after.anchor).toBe(before.anchor);
    expect(snapshot(after).distanceM).toBe(snapshot(before).distanceM);
  });

  it('keeps the spatial counters stable for a forward and reverse excursion', () => {
    const base = straightTrack(700, 0, 10, 1000);
    const offsets = [0, 10, 20, 30, 40, 60, 40, 40];
    const fixes: SyntheticFix[] = [];
    for (let index = 0; index < offsets.length; index += 1) {
      const source = base.fixes[index];
      fixes.push({ ...source, ...offsetPoint(base.fixes[0], 0, offsets[index]) });
    }
    const result = run(fixes);
    expect(result.rejectedCounts.speed_outlier).toBe(0);
    expect(result.rejectedCounts.out_of_order).toBe(0);
    expect(result.rejectedCounts.duplicate).toBe(0);
    expect(result.acceptedCount).toBe(fixes.length);
    expect(result.distanceM).toBe(40);
  });

  it.each([false, true])('lateral isolated excursion, endpoint confirmed=%s', (confirmed) => {
    const base = straightTrack(700, 0, 10, 1000);
    const offsets = [0, 0, 0, 0, 0, 20, 0, 0];
    const fixes: SyntheticFix[] = [];
    for (let index = 0; index < offsets.length; index += 1) {
      const source = base.fixes[index];
      fixes.push({ ...source, ...offsetPoint(source, offsets[index], 0) });
    }
    const result = run(completionInput(fixes, base.fixes[7], confirmed));
    expect(result.rejectedCounts.speed_outlier).toBe(0);
    expect(result.rejectedCounts.out_of_order).toBe(0);
    if (confirmed) {
      expect(result.distanceM).toBe(70);
      expect(result.qualityReasons).not.toContain('uncertain_motion');
    } else {
      expect(result.distanceM).toBe(Math.round(geoDistance(base.fixes[0], base.fixes[6])));
      expect(result.qualityReasons).toContain('uncertain_motion');
    }
  });

  it('S06 slow drift 2 m/min plus sigma 8 m over 30 min stays within real drift + 50 m', () => {
    const drift = straightTrack(60, 90, 2 / 60, 1000);
    const result = run(withNoise(drift.fixes, 8, 6));
    expect(result.distanceM).toBeLessThanOrEqual(drift.lengthM + 50);
  });

  it('S07 single 2 km sideways spike in a 10 km track is rejected and error stays at most 1 %', () => {
    const track = straightTrack(10000, 0, 12.5, 1000);
    const result = run(withSpike(track.fixes, 400, 2000));
    expect(result.rejectedCounts.speed_outlier).toBeGreaterThanOrEqual(1);
    expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.01);
  });

  it('S08 six consecutive speed rejections reset the anchor, count a gap and do not lock up', () => {
    const track = straightTrack(10000, 0, 12.5, 1000);
    let fixes = track.fixes;
    for (let index = 400; index < 406; index += 1) {
      fixes = withSpike(fixes, index, 5000);
    }
    let state = feed(createDefaultEngine(), fixes.slice(0, fixes.length - 20));
    const result = snapshot(state);
    expect(result.rejectedCounts.speed_outlier).toBeGreaterThanOrEqual(1);
    expect(result.gapCount).toBeGreaterThanOrEqual(1);
    // No lock-up: every one of the last 20 regular fixes is accepted.
    for (const fix of fixes.slice(fixes.length - 20)) {
      const acceptedBefore = state.acceptedCount;
      state = addFix(state, fix, fix.monotonicMs);
      expect(state.acceptedCount).toBe(acceptedBefore + 1);
    }
    const final = snapshot(state);
    expect(final.distanceM).toBeLessThanOrEqual(track.lengthM + 100);
    expect(relativeError(final.distanceM, track.lengthM)).toBeLessThanOrEqual(0.03);
  });

  it.each([false, true])('S09 tunnel, endpoints confirmed=%s', (confirmed) => {
    const track = straightTrack(9000, 0, 22.5, 1000);
    const original = withGap(track.fixes, 200000, 260000);
    let approach = original.slice(0, 201);
    let departure = original.slice(201);
    if (confirmed) {
      approach = withEndpointReading(approach, lastOf(approach));
      departure = withEndpointReading(departure, lastOf(departure));
      departure = shiftTime(departure, 1000);
    }
    const beforeGap = feed(createDefaultEngine(), approach);
    const recovered = feed(beforeGap, [departure[0]]);
    expect(recovered.distanceM).toBe(beforeGap.distanceM);
    const chordM = geoDistance(lastOf(approach), departure[0]);
    expect(departure[0].monotonicMs - lastOf(approach).monotonicMs).toBe(60000);
    const result = snapshot(feed(recovered, departure.slice(1)));
    expect(relativeError(result.gapChordM, chordM)).toBeLessThanOrEqual(0.02);
    expect(result.gapCount).toBe(1);
    expect(result.quality).toBe('degraded');
    if (confirmed) {
      expect(Math.abs(result.distanceM - (track.lengthM - chordM))).toBeLessThanOrEqual(0.001 * track.lengthM);
    } else {
      const withheld = geoDistance(approach[199], approach[200]) +
        geoDistance(departure[departure.length - 2], lastOf(departure));
      expect(result.distanceM).toBe(Math.round(track.lengthM - chordM - withheld));
      expect(result.qualityReasons).toContain('uncertain_motion');
    }
  });

  it('S10 inaccurate fixes with accuracy 60 m are counted as inaccurate', () => {
    const track = straightTrack(2000, 0, 12.5, 1000);
    const fixes: SyntheticFix[] = [];
    for (const fix of withNoise(track.fixes, 40, 10)) {
      fixes.push({ ...fix, accuracyM: 60 });
    }
    const result = run(fixes);
    expect(result.rejectedCounts.inaccurate).toBe(fixes.length);
    expect(['degraded', 'incomplete']).toContain(result.quality);
  });

  it('S11 walking 3 km at 5 km/h with sigma 5 m has error at most 5 %', () => {
    const waypoints: LocalPoint[] = [
      { eastM: 0, northM: 0 },
      { eastM: 0, northM: 1000 },
      { eastM: 1000, northM: 1000 },
      { eastM: 1000, northM: 2000 },
    ];
    const track = polylineTrack(waypoints, 5 / 3.6, 1000);
    const result = run(withNoise(track.fixes, 5, 11));
    expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.05);
  });

  it('S12 car 30 km at 80 km/h with sigma 5 m and 2 s interval has error at most 2 %', () => {
    const waypoints: LocalPoint[] = [
      { eastM: 0, northM: 0 },
      { eastM: 0, northM: 10000 },
      { eastM: 10000, northM: 10000 },
      { eastM: 10000, northM: 20000 },
    ];
    const track = polylineTrack(waypoints, 80 / 3.6, 2000);
    const result = run(withNoise(track.fixes, 5, 12));
    expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.02);
  });

  it('S13 5 % of consecutive pairs swapped are counted as out_of_order with error at most 3 %', () => {
    const track = straightTrack(10000, 0, 20, 2000);
    const fixes = withNoise(track.fixes, 5, 13);
    let swapCount = 0;
    for (let index = 1; index + 2 < fixes.length; index += 20) {
      const first = fixes[index];
      fixes[index] = fixes[index + 1];
      fixes[index + 1] = first;
      swapCount += 1;
    }
    const result = run(fixes);
    expect(result.rejectedCounts.out_of_order).toBeGreaterThanOrEqual(1);
    expect(result.rejectedCounts.out_of_order).toBe(swapCount);
    expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.03);
  });

  it('S14 10 % duplicated fixes are counted and give the same result as the run without duplicates', () => {
    const fixes = withNoise(straightTrack(10000, 0, 20, 2000).fixes, 5, 14);
    const duplicated: SyntheticFix[] = [];
    let duplicateCount = 0;
    for (let index = 0; index < fixes.length; index += 1) {
      duplicated.push(fixes[index]);
      if (index % 10 === 5) {
        duplicated.push({ ...fixes[index] });
        duplicateCount += 1;
      }
    }
    const clean = run(fixes);
    const withDuplicates = run(duplicated);
    expect(withDuplicates.rejectedCounts.duplicate).toBe(duplicateCount);
    const comparable = { ...withDuplicates, rejectedCounts: { ...withDuplicates.rejectedCounts, duplicate: 0 } };
    expect(comparable).toEqual(clean);
  });

  it('S22 date line crossing over about 2 m never measures around the globe', () => {
    const longitudes: number[] = [179.99996, 179.99998, -179.99998, -179.99996];
    const fixes: SyntheticFix[] = [];
    for (let index = 0; index < longitudes.length; index += 1) {
      fixes.push({
        latitudeDeg: 60.5,
        longitudeDeg: longitudes[index],
        accuracyM: 5,
        timestampMs: 1700000000000 + index * 1000,
        monotonicMs: 1000 + index * 1000,
      });
    }
    const result = run(fixes);
    expect(result.acceptedCount).toBe(4);
    expect(result.distanceM).toBeLessThan(10);
  });

  it('S22 date line 179.999 to -179.999 measures about 110 m, not 40 000 km', () => {
    // Independent value: 0.002 degrees of longitude at 60.5 N is about 110 m on the ellipsoid.
    const fixes: SyntheticFix[] = [
      { latitudeDeg: 60.5, longitudeDeg: 179.999, accuracyM: 5, timestampMs: 1700000000000, monotonicMs: 1000 },
      { latitudeDeg: 60.5, longitudeDeg: -179.999, accuracyM: 5, timestampMs: 1700000010000, monotonicMs: 11000 },
    ];
    fixes.push({ ...fixes[1], timestampMs: 1700000011000, monotonicMs: 12000 });
    const result = run(fixes);
    expect(result.distanceM).toBeGreaterThanOrEqual(100);
    expect(result.distanceM).toBeLessThanOrEqual(120);
  });

  it('S23 irregular intervals 0.2-25 s have error at most 3 % and fixes under 500 ms are throttled', () => {
    const waypoints = zigzag([0, 30, 0, -30, 0], 8000);
    const times = jitteredTimes(40000000 / 15, 200, 25000, 23);
    let shortIntervals = 0;
    for (let index = 1; index < times.length; index += 1) {
      if (times[index] - times[index - 1] < 500) {
        shortIntervals += 1;
      }
    }
    expect(shortIntervals).toBeGreaterThanOrEqual(1);
    const track = trackAtTimes(waypoints, 15, times, { latitudeDeg: 60.2, longitudeDeg: 20.3 });
    const result = run(withNoise(track.fixes, 5, 230));
    expect(result.rejectedCounts.throttled).toBeGreaterThanOrEqual(1);
    expect(result.rejectedCounts.throttled).toBeLessThanOrEqual(shortIntervals);
    expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.03);
  });
});

describe('measurement engine input handling', () => {
  it('S18 long run of 8 h at 1 s keeps the state bounded', () => {
    const track = straightTrack(28799, 0, 1, 1000);
    expect(track.fixes.length).toBe(28800);
    const shortState = feed(createDefaultEngine(), track.fixes.slice(0, 100));
    const longState = feed(createDefaultEngine(), track.fixes);
    const result = snapshot(longState);
    expect(result.acceptedCount).toBe(28800);
    expect(result.durationMs).toBe(28799000);
    expect(result.accuracyHistogram.length).toBe(11);
    expect(JSON.stringify(result).length).toBeLessThanOrEqual(2048);
    expect(JSON.stringify(longState).length).toBeLessThanOrEqual(JSON.stringify(shortState).length + 100);
    expect(result.qualityReasons).not.toContain('max_duration');
  });

  it('S18 measurement reaching maxDurationMs becomes incomplete', () => {
    const fixes = straightTrack(100, 0, 12.5, 1000).fixes;
    const state = tick(feed(createDefaultEngine(), fixes), fixes[0].monotonicMs + 43200000);
    const result = snapshot(state);
    expect(result.qualityReasons).toContain('max_duration');
    expect(result.quality).toBe('incomplete');
  });

  it('S19 empty input gives distance 0 and incomplete quality without an exception', () => {
    const result = snapshot(createDefaultEngine());
    expect(result.distanceM).toBe(0);
    expect(result.quality).toBe('incomplete');
    expect(result.qualityReasons).toContain('too_few_points');
  });

  it('S20 invalid input is counted as invalid and leaves the rest of the state unchanged', () => {
    const fixes = straightTrack(1000, 0, 12.5, 1000).fixes;
    const base = feed(createDefaultEngine(), fixes);
    const baseSnapshot = snapshot(base);
    const next = lastOf(fixes);
    const template = { ...next, timestampMs: next.timestampMs + 1000, monotonicMs: next.monotonicMs + 1000 };
    const invalidInputs: unknown[] = [
      { ...template, latitudeDeg: NaN },
      { ...template, latitudeDeg: Infinity },
      { ...template, longitudeDeg: -Infinity },
      { ...template, timestampMs: NaN },
      { ...template, monotonicMs: Infinity },
      { ...template, latitudeDeg: 91 },
      { ...template, latitudeDeg: -91 },
      { ...template, longitudeDeg: 181 },
      { ...template, accuracyM: 0 },
      { ...template, accuracyM: -1 },
      { ...template, latitudeDeg: '60.5' },
      {
        latitudeDeg: template.latitudeDeg,
        longitudeDeg: template.longitudeDeg,
        timestampMs: template.timestampMs,
        monotonicMs: template.monotonicMs,
      },
      null,
      undefined,
      'fix',
      42,
      true,
      [],
      [60.5, 20.5],
    ];
    for (const input of invalidInputs) {
      const after = addFix(base, input);
      expect(after.rejectedCounts.invalid).toBe(base.rejectedCounts.invalid + 1);
      expect(after.last).toBe(base.last);
      expect(after.anchor).toBe(base.anchor);
      const afterSnapshot = snapshot(after);
      const comparable = { ...afterSnapshot, rejectedCounts: { ...afterSnapshot.rejectedCounts, invalid: 0 } };
      expect(comparable).toEqual(baseSnapshot);
    }
    expect(snapshot(base)).toEqual(baseSnapshot);
  });

  // GPS-03-V-R2: acceptance changed on purpose from 'degraded' to 'incomplete'. After the jump
  // every later fix is rejected, so half of the route is unmeasured and coverage is lost.
  it('S21 clock jump of +1 h mid-track is counted as clock_skew and makes quality incomplete', () => {
    const fixes: SyntheticFix[] = [];
    const track = straightTrack(5000, 0, 12.5, 1000);
    for (let index = 0; index < track.fixes.length; index += 1) {
      const fix = track.fixes[index];
      if (index >= 200) {
        fixes.push({ ...fix, timestampMs: fix.timestampMs + 3600000 });
      } else {
        fixes.push(fix);
      }
    }
    const result = run(fixes);
    expect(result.rejectedCounts.clock_skew).toBeGreaterThanOrEqual(1);
    expect(result.qualityReasons).toContain('clock_skew');
    expect(result.qualityReasons).toContain('clock_coverage_lost');
    expect(result.quality).toBe('incomplete');
  });
});

describe('measurement engine restore, privacy and errors', () => {
  it.each([false, true])('S24 snapshot, restore and continue, endpoints confirmed=%s', (confirmed) => {
    const track = straightTrack(6000, 0, 20, 2000);
    const fixes = withNoise(track.fixes, 5, 24);
    const parts: SyntheticFix[][] = [fixes.slice(0, 50), fixes.slice(50, 100), fixes.slice(100)];
    if (confirmed) {
      let dwellMs = 0;
      let endIndex = -1;
      for (let index = 0; index < parts.length; index += 1) {
        endIndex += parts[index].length;
        parts[index] = withEndpointReading(shiftTime(parts[index], dwellMs), track.fixes[endIndex]);
        dwellMs += 1000;
      }
    }
    const continuous = run(parts.flat());
    let state = createDefaultEngine();
    for (let index = 0; index < parts.length; index += 1) {
      if (index > 0) {
        expect(state.pendingLeg).toBe(!confirmed);
        const saved = JSON.parse(JSON.stringify(snapshot(state)));
        const restored = restoreFromSnapshot(saved, DEFAULT_MEASUREMENT_CONFIG);
        expect(restored.ok).toBe(true);
        if (!restored.ok) {
          return;
        }
        expect(Math.abs(restored.value.distanceM - state.distanceM)).toBeLessThanOrEqual(0.5);
        expect(snapshot(restored.value)).toEqual(saved);
        expect(restored.value.distanceM).toBe(saved.distanceM);
        state = feed(restored.value, [parts[index][0]]);
        expect(state.distanceM).toBe(restored.value.distanceM);
        expect(state.acceptedCount).toBe(restored.value.acceptedCount + 1);
        state = feed(state, parts[index].slice(1));
      } else {
        state = feed(state, parts[index]);
      }
    }
    const result = snapshot(state);
    const stepM = 20 * 2;
    const allowedM = 2 * (stepM + DEFAULT_MEASUREMENT_CONFIG.minMoveM + 1);
    if (confirmed) {
      expect(Math.abs(result.distanceM - continuous.distanceM)).toBeLessThanOrEqual(allowedM);
    } else {
      let unobservedM = 0;
      let unconfirmedM = 0;
      for (const cut of [50, 100]) {
        unobservedM += geoDistance(fixes[cut - 1], fixes[cut]);
        unconfirmedM += geoDistance(fixes[cut - 2], fixes[cut - 1]);
      }
      // Two restores and two final snapshots each round once to whole metres.
      expect(Math.abs(continuous.distanceM - result.distanceM - unobservedM - unconfirmedM)).toBeLessThanOrEqual(2);
      expect(result.qualityReasons).toContain('uncertain_motion');
    }
    expect(result.acceptedCount).toBe(continuous.acceptedCount);
    expect(result.rejectedCounts).toEqual(continuous.rejectedCounts);
  });

  it('S24 restored state starts a new segment', () => {
    const fixes = straightTrack(1000, 0, 12.5, 1000).fixes;
    const saved = snapshot(feed(createDefaultEngine(), fixes));
    const restored = restoreFromSnapshot(saved, DEFAULT_MEASUREMENT_CONFIG);
    expect(restored.ok).toBe(true);
    if (!restored.ok) {
      return;
    }
    const far = offsetPoint(lastOf(fixes), 0, 1500);
    const next = { ...lastOf(fixes), ...far, timestampMs: lastOf(fixes).timestampMs + 60000, monotonicMs: 5000 };
    const result = snapshot(addFix(restored.value, next, next.monotonicMs));
    expect(result.distanceM).toBe(saved.distanceM);
    expect(result.acceptedCount).toBe(saved.acceptedCount + 1);
  });

  it('restore of an interrupted snapshot requires a trusted clock before accepting a GPS fix', () => {
    const fixes = straightTrack(100, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    const interrupted = markInterruption(
      feed(createDefaultEngine(), fixes),
      last.monotonicMs,
      last.monotonicMs + 30000,
    );
    const restored = restoreFromSnapshot(snapshot(interrupted), DEFAULT_MEASUREMENT_CONFIG);
    expect(restored.ok).toBe(true);
    if (!restored.ok) {
      return;
    }
    const next = {
      ...last,
      timestampMs: last.timestampMs + 31000,
      monotonicMs: last.monotonicMs + 31000,
    };
    const blocked = addFix(restored.value, next);
    expect(blocked.acceptedCount).toBe(interrupted.acceptedCount);
    const resumed = resumeAfterInterruption(restored.value, {
      timestampMs: next.timestampMs,
      monotonicMs: next.monotonicMs,
    });
    expect(addFix(resumed, next, next.monotonicMs).acceptedCount).toBe(interrupted.acceptedCount + 1);
  });

  it('P1 snapshot JSON contains no coordinate keys and no input coordinate values', () => {
    const fixes = withNoise(straightTrack(5000, 30, 15, 1000).fixes, 5, 99);
    const snapshots: string[] = [JSON.stringify(run(fixes.slice(0, 150))), JSON.stringify(run(fixes))];
    const forbiddenKeys: string[] = ['lat', 'lon', 'latitude', 'longitude', 'latitudeDeg', 'longitudeDeg', 'coords', 'accuracy'];
    for (const json of snapshots) {
      for (const key of forbiddenKeys) {
        expect(json.includes('"' + key + '"')).toBe(false);
      }
      for (let index = 0; index < fixes.length; index += 25) {
        const fix = fixes[index];
        const values: string[] = [
          String(fix.latitudeDeg),
          String(fix.longitudeDeg),
          fix.latitudeDeg.toFixed(4),
          fix.longitudeDeg.toFixed(4),
        ];
        for (const value of values) {
          expect(json.includes(value)).toBe(false);
        }
      }
    }
  });

  it('errors from createEngine and restoreFromSnapshot contain only the error code', () => {
    const invalidConfigs: unknown[] = [null, [], 'config', {}, { ...DEFAULT_MEASUREMENT_CONFIG, maxSpeedMps: 1000 }];
    for (const config of invalidConfigs) {
      expect(JSON.stringify(createEngine(config))).toBe('{"ok":false,"code":"invalid_config"}');
    }
    const valid = snapshot(feed(createDefaultEngine(), straightTrack(1000, 0, 12.5, 1000).fixes));
    const invalidSnapshots: unknown[] = [
      null,
      [],
      'snapshot',
      { ...valid, distanceM: undefined },
      { ...valid, distanceM: -1 },
      { ...valid, distanceM: NaN },
      { ...valid, acceptedCount: '81' },
      { ...valid, rejectedCounts: null },
      { ...valid, rejectedCounts: { ...valid.rejectedCounts, speed_outlier: undefined } },
      { ...valid, accuracyHistogram: [0, 0, 0] },
      { ...valid, accuracyHistogram: [-1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0] },
    ];
    for (const input of invalidSnapshots) {
      const result = restoreFromSnapshot(input, DEFAULT_MEASUREMENT_CONFIG);
      expect(JSON.stringify(result)).toBe('{"ok":false,"code":"invalid_snapshot"}');
    }
    expect(JSON.stringify(restoreFromSnapshot(valid, {}))).toBe('{"ok":false,"code":"invalid_config"}');
    const withCoordinates = { ...valid, latitudeDeg: 60.512345, longitudeDeg: 20.654321 };
    const restored = restoreFromSnapshot(withCoordinates, DEFAULT_MEASUREMENT_CONFIG);
    expect(restored.ok).toBe(true);
    expect(JSON.stringify(restored).includes('60.512345')).toBe(false);
    expect(JSON.stringify(restored).includes('20.654321')).toBe(false);
  });

  it('same input twice gives an identical snapshot', () => {
    const fixes = withNoise(straightTrack(3000, 45, 15, 1000).fixes, 5, 7);
    expect(JSON.stringify(run(fixes))).toBe(JSON.stringify(run(fixes)));
  });

  it('separately created engine states do not affect each other and are not mutated', () => {
    const fixes = straightTrack(1000, 0, 12.5, 1000).fixes;
    const first = createDefaultEngine();
    const second = createDefaultEngine();
    const emptySnapshot = snapshot(second);
    const fed = feed(first, fixes);
    expect(fed.acceptedCount).toBe(fixes.length);
    expect(snapshot(first)).toEqual(emptySnapshot);
    expect(snapshot(second)).toEqual(emptySnapshot);
    // A caller changing its fix object later must not change the stored state.
    const input = { ...fixes[0] };
    let state = addFix(createDefaultEngine(), input);
    input.latitudeDeg = 60.9;
    state = addFix(state, fixes[1]);
    expect(state.acceptedCount).toBe(2);
    expect(state.rejectedCounts.speed_outlier).toBe(0);
  });

  it('quality reasons are codes from the fixed list without coordinates', () => {
    const tunnel = withGap(straightTrack(9000, 0, 22.5, 1000).fixes, 200000, 260000);
    const results: MeasurementSnapshot[] = [run([]), run(tunnel), run(withSpike(tunnel, 50, 5000))];
    const interrupted = markInterruption(feed(createDefaultEngine(), tunnel), 1000, 2000);
    results.push(snapshot(interrupted));
    for (const result of results) {
      for (const reason of result.qualityReasons) {
        expect(ALLOWED_REASONS).toContain(reason);
        expect(containsDigit(reason)).toBe(false);
      }
    }
  });
});

describe('measurement engine interruptions and signal', () => {
  it('does not confirm a movement candidate across a long signal gap', () => {
    const origin = SEA_ORIGIN;
    const first = {
      latitudeDeg: origin.latitudeDeg,
      longitudeDeg: origin.longitudeDeg,
      accuracyM: 5,
      timestampMs: 1700000000000,
      monotonicMs: 1000,
    };
    const candidatePoint = offsetPoint(origin, 30, 0);
    const candidate = {
      ...candidatePoint,
      accuracyM: 5,
      timestampMs: 1700000001000,
      monotonicMs: 2000,
    };
    const destinationPoint = candidatePoint;
    const destination = {
      ...destinationPoint,
      accuracyM: 5,
      timestampMs: 1700000032000,
      monotonicMs: 33000,
    };
    const result = run([first, candidate, destination]);
    expect(result.distanceM).toBe(0);
  });

  it('does not use pending movement from before signal loss to measure resumed movement', () => {
    const first = {
      ...SEA_ORIGIN,
      accuracyM: 5,
      timestampMs: 1700000000000,
      monotonicMs: 1000,
    };
    const candidatePoint = offsetPoint(SEA_ORIGIN, 30, 0);
    const candidate = {
      ...candidatePoint,
      accuracyM: 5,
      timestampMs: first.timestampMs + 1000,
      monotonicMs: first.monotonicMs + 1000,
    };
    const resumedPoint = offsetPoint(SEA_ORIGIN, 30, 0);
    const resumed = {
      ...resumedPoint,
      accuracyM: 5,
      timestampMs: first.timestampMs + 32000,
      monotonicMs: first.monotonicMs + 32000,
    };
    const movedPoint = offsetPoint(SEA_ORIGIN, 60, 0);
    const moved = {
      ...movedPoint,
      accuracyM: 5,
      timestampMs: first.timestampMs + 33000,
      monotonicMs: first.monotonicMs + 33000,
    };
    let state = addFix(createDefaultEngine(), first);
    state = addFix(state, candidate);
    state = tick(state, first.monotonicMs + DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs + 1);
    state = addFix(state, resumed, resumed.monotonicMs);
    state = addFix(state, moved, moved.monotonicMs);
    expect(snapshot(state).distanceM).toBe(0);

    const secondMovedPoint = offsetPoint(SEA_ORIGIN, 90, 0);
    const secondMoved = {
      ...secondMovedPoint,
      accuracyM: 5,
      timestampMs: first.timestampMs + 34000,
      monotonicMs: first.monotonicMs + 34000,
    };
    state = addFix(state, secondMoved, secondMoved.monotonicMs);
    expect(snapshot(state).distanceM).toBeGreaterThan(0);
    expect(snapshot(state).distanceM).toBeLessThanOrEqual(61);
  });

  it('does not measure a delayed fix from an interrupted interval', () => {
    const first = straightTrack(100, 0, 12.5, 1000);
    const last = lastOf(first.fixes);
    const delayedPoint = offsetPoint(last, 500, 0);
    const delayed = {
      ...delayedPoint,
      accuracyM: 5,
      timestampMs: last.timestampMs + 29000,
      monotonicMs: last.monotonicMs + 29000,
    };
    const resumedPoint = offsetPoint(last, 600, 0);
    const resumed = {
      ...resumedPoint,
      accuracyM: 5,
      timestampMs: last.timestampMs + 31000,
      monotonicMs: last.monotonicMs + 31000,
    };
    let state = feed(createDefaultEngine(), first.fixes);
    const distanceBeforeInterruption = snapshot(state).distanceM;
    state = markInterruption(state, last.monotonicMs, last.monotonicMs + 30000);
    state = resumeAfterInterruption(state, {
      timestampMs: last.timestampMs + 30000,
      monotonicMs: last.monotonicMs + 30000,
    });
    state = addFix(state, delayed, delayed.monotonicMs);
    state = addFix(state, resumed, resumed.monotonicMs);
    const result = snapshot(state);
    expect(result.distanceM).toBe(distanceBeforeInterruption);
    expect(result.rejectedCounts.out_of_order).toBe(1);
    expect(result.interruptionCount).toBe(1);
  });

  it('does not let a paused acquisition become the resumed anchor', () => {
    const first = straightTrack(100, 0, 12.5, 1000);
    const last = lastOf(first.fixes);
    const delayedPoint = offsetPoint(last, 500, 0);
    const delayed = {
      ...delayedPoint,
      accuracyM: 5,
      timestampMs: last.timestampMs + 10000,
      monotonicMs: last.monotonicMs + 30500,
    };
    const resumedPoint = offsetPoint(last, 500, 0);
    const resumed = {
      ...resumedPoint,
      accuracyM: 5,
      timestampMs: last.timestampMs + 31000,
      monotonicMs: last.monotonicMs + 31000,
    };
    const movementOne = {
      ...offsetPoint(last, 530, 0),
      accuracyM: 5,
      timestampMs: last.timestampMs + 32000,
      monotonicMs: last.monotonicMs + 32000,
    };
    const movementTwo = {
      ...offsetPoint(last, 560, 0),
      accuracyM: 5,
      timestampMs: last.timestampMs + 33000,
      monotonicMs: last.monotonicMs + 33000,
    };
    let state = feed(createDefaultEngine(), first.fixes);
    const distanceBeforeInterruption = snapshot(state).distanceM;
    state = markInterruption(state, last.monotonicMs, last.monotonicMs + 30000);
    state = resumeAfterInterruption(state, {
      timestampMs: last.timestampMs + 31000,
      monotonicMs: last.monotonicMs + 31000,
    });
    state = addFix(state, delayed, delayed.monotonicMs);
    state = addFix(state, resumed, resumed.monotonicMs);
    state = addFix(state, movementOne, movementOne.monotonicMs);
    state = addFix(state, movementTwo, movementTwo.monotonicMs);
    const result = snapshot(state);
    expect(result.rejectedCounts.out_of_order).toBe(1);
    expect(result.distanceM - distanceBeforeInterruption).toBeGreaterThan(0);
    expect(result.distanceM - distanceBeforeInterruption).toBeLessThan(100);
  });

  it.each([false, true])('markInterruption keeps interrupted movement out of distanceM, endpoints confirmed=%s', (confirmed) => {
    const first = straightTrack(1000, 0, 12.5, 1000);
    const firstPart = completionInput(first.fixes, lastOf(first.fixes), confirmed);
    const lastFirst = lastOf(firstPart);
    const pauseMs = 600000;
    const resumeStart = offsetPoint(lastOf(first.fixes), 0, 5000);
    const second = straightTrack(1000, 0, 12.5, 1000, resumeStart);
    const secondPart = completionInput(second.fixes, lastOf(second.fixes), confirmed);
    let state = feed(createDefaultEngine(), firstPart);
    const confirmedBeforePause = state.distanceM;
    state = markInterruption(state, lastFirst.monotonicMs, lastFirst.monotonicMs + pauseMs);
    state = resumeAfterInterruption(state, {
      timestampMs: lastFirst.timestampMs + pauseMs,
      monotonicMs: lastFirst.monotonicMs + pauseMs,
    });
    const resumed = appendAfter([lastFirst], secondPart, pauseMs).slice(1);
    state = feed(state, [resumed[0]]);
    expect(state.distanceM).toBe(confirmedBeforePause);
    state = feed(state, resumed.slice(1));
    const result = snapshot(state);
    expect(result.quality).toBe('incomplete');
    expect(result.qualityReasons).toContain('interrupted');
    expect(result.interruptionCount).toBe(1);
    expect(result.interruptedDurationMs).toBe(pauseMs);
    if (confirmed) {
      expect(Math.abs(result.distanceM - (first.lengthM + second.lengthM))).toBeLessThanOrEqual(2);
    } else {
      const withheld = geoDistance(firstPart[firstPart.length - 2], lastFirst) +
        geoDistance(secondPart[secondPart.length - 2], lastOf(secondPart));
      expect(result.distanceM).toBe(Math.round(first.lengthM + second.lengthM - withheld));
      expect(result.qualityReasons).toContain('uncertain_motion');
    }
  });

  it('does not resume when the trusted clock pair is missing or contradictory', () => {
    const fixes = straightTrack(100, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    const interrupted = markInterruption(feed(createDefaultEngine(), fixes), last.monotonicMs, last.monotonicMs + 30000);
    expect(resumeAfterInterruption(interrupted, undefined as never)).toBe(interrupted);
    expect(resumeAfterInterruption(interrupted, { timestampMs: last.timestampMs + 30000, monotonicMs: last.monotonicMs + 29999 })).toBe(interrupted);
    expect(interrupted.awaitingResumeClock).toBe(true);
  });

  it('does not accept a fix after interruption until the trusted clock pair resumes it', () => {
    const fixes = straightTrack(100, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    const interrupted = markInterruption(feed(createDefaultEngine(), fixes), last.monotonicMs, last.monotonicMs + 30000);
    const next = { ...last, timestampMs: last.timestampMs + 31000, monotonicMs: last.monotonicMs + 31000 };
    const blocked = addFix(interrupted, next);
    expect(snapshot(blocked).acceptedCount).toBe(snapshot(interrupted).acceptedCount);
    const resumed = resumeAfterInterruption(interrupted, { timestampMs: next.timestampMs, monotonicMs: next.monotonicMs });
    expect(snapshot(addFix(resumed, next, next.monotonicMs)).acceptedCount).toBe(snapshot(resumed).acceptedCount + 1);
  });

  it('rejects delayed GPS acquisition delivered after resume', () => {
    const fixes = straightTrack(100, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    let state = markInterruption(feed(createDefaultEngine(), fixes), last.monotonicMs, last.monotonicMs + 30000);
    state = resumeAfterInterruption(state, { timestampMs: last.timestampMs + 30000, monotonicMs: last.monotonicMs + 30000 });
    const delayed = { ...last, timestampMs: last.timestampMs + 10000, monotonicMs: last.monotonicMs + 30500 };
    const result = snapshot(addFix(state, delayed, delayed.monotonicMs));
    expect(result.rejectedCounts.out_of_order).toBe(1);
    expect(result.distanceM).toBe(snapshot(state).distanceM);
  });

  it('does not resume when wall clock rolls back on resume', () => {
    const fixes = straightTrack(100, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    let state = markInterruption(feed(createDefaultEngine(), fixes), last.monotonicMs, last.monotonicMs + 30000);
    state = resumeAfterInterruption(state, { timestampMs: last.timestampMs - 1000, monotonicMs: last.monotonicMs + 30000 });
    expect(state.awaitingResumeClock).toBe(true);
    const next = { ...last, timestampMs: last.timestampMs + 100, monotonicMs: last.monotonicMs + 31000 };
    expect(snapshot(addFix(state, next)).acceptedCount).toBe(snapshot(state).acceptedCount);
  });

  it('requires a trusted resume clock even before the first fix', () => {
    let state = markInterruption(createDefaultEngine(), 1000, 30000);
    const fix = straightTrack(100, 0, 12.5, 1000).fixes[0];
    const delayed = { ...fix, timestampMs: 1700000001000, monotonicMs: 31000 };
    state = resumeAfterInterruption(state, { timestampMs: 1700000005000, monotonicMs: 30000 });
    expect(addFix(state, delayed, delayed.monotonicMs).acceptedCount).toBe(0);
  });

  it('markInterruption ignores invalid time ranges', () => {
    const state = feed(createDefaultEngine(), straightTrack(100, 0, 12.5, 1000).fixes);
    expect(markInterruption(state, NaN, 1000)).toBe(state);
    expect(markInterruption(state, 2000, 1000)).toBe(state);
    expect(markInterruption(state, -1, 1000)).toBe(state);
  });

  it('startSegment makes the next accepted fix add no distance', () => {
    const fixes = straightTrack(1000, 0, 12.5, 1000).fixes;
    const state = startSegment(feed(createDefaultEngine(), fixes));
    const before = snapshot(state).distanceM;
    const ahead = offsetPoint(lastOf(fixes), 0, 200);
    const last = lastOf(fixes);
    const next = { ...last, ...ahead, timestampMs: last.timestampMs + 20000, monotonicMs: last.monotonicMs + 20000 };
    const result = snapshot(addFix(state, next));
    expect(result.distanceM).toBe(before);
    expect(result.acceptedCount).toBe(fixes.length + 1);
  });

  it('tick reports signal loss after signalLostAfterMs and the next accepted fix clears it', () => {
    const fixes = straightTrack(125, 0, 12.5, 1000).fixes;
    const state = feed(createDefaultEngine(), fixes);
    const last = lastOf(fixes);
    const lostAfterMs = DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs;
    expect(snapshot(tick(state, last.monotonicMs + lostAfterMs)).isSignalLost).toBe(false);
    const lost = tick(state, last.monotonicMs + lostAfterMs + 1);
    expect(snapshot(lost).isSignalLost).toBe(true);
    expect(snapshot(lost).durationMs).toBe(snapshot(state).durationMs + lostAfterMs + 1);
    expect(tick(lost, NaN)).toBe(lost);
    const elapsedMs = lostAfterMs + 1000;
    const ahead = offsetPoint(last, 0, (12.5 * elapsedMs) / 1000);
    const next = { ...last, ...ahead, timestampMs: last.timestampMs + elapsedMs, monotonicMs: last.monotonicMs + elapsedMs };
    const ready = resumeAfterInterruption(lost, {
      timestampMs: last.timestampMs + lostAfterMs + 1,
      monotonicMs: last.monotonicMs + lostAfterMs + 1,
    });
    const recovered = snapshot(addFix(ready, next, next.monotonicMs));
    expect(recovered.isSignalLost).toBe(false);
    expect(recovered.acceptedCount).toBe(fixes.length + 1);
  });

  it('does not accept a stale acquisition delivered after a 21 second signal loss as an anchor', () => {
    const fixes = straightTrack(125, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    let state = feed(createDefaultEngine(), fixes);
    state = tick(state, last.monotonicMs + 21000);
    state = resumeAfterInterruption(state, {
      timestampMs: last.timestampMs + 21000,
      monotonicMs: last.monotonicMs + 21000,
    });
    const stale = {
      ...offsetPoint(last, 500, 0),
      accuracyM: 5,
      timestampMs: last.timestampMs + 20000,
      monotonicMs: last.monotonicMs + 22000,
    };
    const result = snapshot(addFix(state, stale, stale.monotonicMs));
    expect(result.isSignalLost).toBe(true);
    expect(result.acceptedCount).toBe(fixes.length);
    expect(result.rejectedCounts.out_of_order).toBe(1);
  });

  it('requires separate acquisition evidence after resume across a signal-loss interval', () => {
    const fixes = straightTrack(125, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    let state = feed(createDefaultEngine(), fixes);
    state = tick(state, last.monotonicMs + DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs + 1);
    state = resumeAfterInterruption(state, {
      timestampMs: last.timestampMs + DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs + 1,
      monotonicMs: last.monotonicMs + DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs + 1,
    });
    const next = {
      ...offsetPoint(last, 0, 20),
      accuracyM: 5,
      timestampMs: last.timestampMs + 22000,
      monotonicMs: last.monotonicMs + 22000,
    };
    const result = snapshot(addFix(state, next));
    expect(result.acceptedCount).toBe(fixes.length);
    expect(result.rejectedCounts.clock_skew).toBe(1);
    expect(result.distanceM).toBe(snapshot(state).distanceM);
  });

  it('rejects a buffered callback whose trusted acquisition predates its receive time', () => {
    const fixes = straightTrack(125, 0, 12.5, 1000).fixes;
    const state = feed(createDefaultEngine(), fixes);
    const last = lastOf(fixes);
    const buffered = {
      ...offsetPoint(last, 0, 20),
      accuracyM: 5,
      timestampMs: last.timestampMs + 10000,
      monotonicMs: last.monotonicMs + 21000,
    };
    const result = addFix(state, buffered, last.monotonicMs + 10000);
    expect(result.anchor).toBe(state.anchor);
    expect(result.last).toBe(state.last);
    expect(result.consecutiveRejections).toBe(state.consecutiveRejections);
    expect(result.rejectedCounts.clock_skew).toBe(1);
    expect(result.acceptedCount).toBe(state.acceptedCount);
    expect(result.distanceM).toBe(state.distanceM);
    expect(result.rejectedCounts.speed_outlier).toBe(state.rejectedCounts.speed_outlier);
  });

  it('does not count a plausible forward spike that immediately returns to the track', () => {
    const track = straightTrack(300, 0, 10, 1000);
    const spikeIndex = 10;
    const spike = track.fixes[spikeIndex];
    const spiked = track.fixes.slice();
    spiked[spikeIndex] = { ...spike, ...offsetPoint(spike, 0, 25) };
    const result = run(spiked);
    expect(result.distanceM).toBeLessThanOrEqual(track.lengthM + 10);
  });
});

describe('GPS-AD-05 confirmed endpoint and uncertain motion', () => {
  function endpointTrack(offsets: LocalPoint[]): SyntheticFix[] {
    const base = straightTrack(1000, 0, 10, 1000).fixes;
    return offsets.map((point, index) => ({
      ...base[index],
      ...offsetPoint(SEA_ORIGIN, point.eastM, point.northM),
    }));
  }

  function northbound(offsetsM: number[]): SyntheticFix[] {
    return endpointTrack(offsetsM.map(northM => ({ eastM: 0, northM })));
  }

  it('discards 40 → 50 → 40 → 40 without counting the excursion twice', () => {
    const result = run(northbound([0, 10, 20, 30, 40, 50, 40, 40]));
    expect(result.distanceM).toBe(40);
    expect(result.rejectedCounts.speed_outlier).toBe(0);
  });

  it('reports 40 m confirmed and an isolated 50 m endpoint as uncertain motion', () => {
    const result = run(northbound([0, 10, 20, 30, 40, 50]));
    expect(result.distanceM).toBe(40);
    expect(result.qualityReasons).toContain('uncertain_motion');
  });

  it('confirms the endpoint after another stationary reading without double counting', () => {
    const result = run(northbound([0, 10, 20, 30, 40, 50, 50, 50]));
    expect(result.distanceM).toBe(50);
    expect(result.qualityReasons).not.toContain('uncertain_motion');
  });

  it('discards an isolated lateral excursion on a confirmed route', () => {
    const fixes = northbound([0, 10, 20, 30, 40, 50, 60, 70, 70]);
    const lateral = offsetPoint(fixes[5], 20, 0);
    fixes[5] = { ...fixes[5], ...lateral };
    expect(run(fixes).distanceM).toBe(70);
  });

  it('keeps a genuine turn and return without double counting', () => {
    const result = run(northbound([0, 10, 20, 30, 40, 50, 40, 30, 20, 10, 0, 0]));
    expect(result.distanceM).toBe(100);
    expect(result.qualityReasons).not.toContain('uncertain_motion');
  });

  it('confirms both legs of a right-angle turn', () => {
    const fixes = endpointTrack([
      { eastM: 0, northM: 0 },
      { eastM: 0, northM: 10 },
      { eastM: 0, northM: 20 },
      { eastM: 0, northM: 30 },
      { eastM: 0, northM: 40 },
      { eastM: 10, northM: 40 },
      { eastM: 20, northM: 40 },
      { eastM: 30, northM: 40 },
      { eastM: 30, northM: 40 },
    ]);
    expect(run(fixes).distanceM).toBe(70);
  });

  it('discards the pending endpoint at pause, interruption and signal-loss boundaries', () => {
    const fixes = northbound([0, 10, 20, 30, 40, 50]);
    const state = feed(createDefaultEngine(), fixes);
    const last = lastOf(fixes);
    const stoppedAt = last.monotonicMs + 31000;
    const boundaries = [startSegment(state), markInterruption(state, last.monotonicMs, stoppedAt), tick(state, stoppedAt)];
    for (const boundary of boundaries) {
      expect(snapshot(boundary).distanceM).toBe(40);
      expect(snapshot(boundary).qualityReasons).toContain('uncertain_motion');
    }
    const afterGap = shiftTime([last], 31000)[0];
    const after = addFix(state, afterGap, afterGap.monotonicMs);
    expect(snapshot(after).distanceM).toBe(40);
    expect(snapshot(after).qualityReasons).toContain('uncertain_motion');
  });

  it('does not charge the 50 m endpoint excursion on lateral departure', () => {
    const fixes = endpointTrack([
      { eastM: 0, northM: 0 },
      { eastM: 0, northM: 10 },
      { eastM: 0, northM: 20 },
      { eastM: 0, northM: 30 },
      { eastM: 0, northM: 40 },
      { eastM: 0, northM: 50 },
      { eastM: 0, northM: 40 },
      { eastM: 30, northM: 39 },
      { eastM: 40, northM: 39 },
      { eastM: 40, northM: 39 },
    ]);
    const immediate = run(fixes.slice(0, 8));
    const result = run(fixes);
    expect(immediate.distanceM).toBe(40);
    expect(result.distanceM).toBeGreaterThanOrEqual(40);
    expect(result.distanceM).toBeLessThanOrEqual(80);
  });
});

describe('GPS-03-V regressions', () => {
  // Standing still, then constant acceleration to cruise speed, then cruise on a straight
  // northbound line. Noise-free. Returns the fixes and the true travelled length.
  function acceleratingStart(standingS: number, accelerationMps2: number, cruiseMps: number,
    lengthM: number): { fixes: SyntheticFix[]; lengthM: number } {
    const fixes: SyntheticFix[] = [];
    const accelerationS = cruiseMps / accelerationMps2;
    const accelerationM = 0.5 * accelerationMps2 * accelerationS * accelerationS;
    let travelledM = 0;
    let second = 0;
    while (travelledM < lengthM) {
      const movingS = second - standingS;
      if (movingS <= 0) {
        travelledM = 0;
      } else if (movingS <= accelerationS) {
        travelledM = 0.5 * accelerationMps2 * movingS * movingS;
      } else {
        travelledM = accelerationM + cruiseMps * (movingS - accelerationS);
      }
      fixes.push({
        ...offsetPoint(SEA_ORIGIN, 0, travelledM),
        accuracyM: 5,
        timestampMs: 1700000000000 + second * 1000,
        monotonicMs: 1000 + second * 1000,
      });
      second += 1;
    }
    return { fixes, lengthM: travelledM };
  }

  it('classifies a confirmed trip that accelerates from standstill as good', () => {
    const trip = acceleratingStart(10, 1, 12.5, 1000);
    const fixes = withEndpointReading(trip.fixes, lastOf(trip.fixes));
    const result = run(fixes);
    expect(result.acceptedCount).toBe(fixes.length);
    expect(result.qualityReasons).not.toContain('uncertain_motion');
    expect(result.quality).toBe('good');
    expect(relativeError(result.distanceM, trip.lengthM)).toBeLessThanOrEqual(0.01);
  });

  it('does not keep a noisy mid-trip stop as uncertain motion after confirmed departure', () => {
    const before = straightTrack(2000, 0, 12.5, 1000);
    const stopAt = { latitudeDeg: lastOf(before.fixes).latitudeDeg, longitudeDeg: lastOf(before.fixes).longitudeDeg };
    const after = straightTrack(2000, 0, 12.5, 1000, stopAt);
    let fixes = appendAfter(before.fixes, stationary(180000, 1000, 3, 31, stopAt), 1000);
    fixes = appendAfter(fixes, after.fixes, 1000);
    fixes = withEndpointReading(fixes, lastOf(after.fixes));
    const truthM = before.lengthM + after.lengthM;
    const result = run(fixes);
    expect(result.qualityReasons).not.toContain('uncertain_motion');
    expect(result.quality).toBe('good');
    expect(relativeError(result.distanceM, truthM)).toBeLessThanOrEqual(0.03);
  });

  it('keeps a resumed measurement open when tick runs before the first fresh fix', () => {
    const fixes = straightTrack(100, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    let state = markInterruption(feed(createDefaultEngine(), fixes), last.monotonicMs, last.monotonicMs + 30000);
    state = resumeAfterInterruption(state, {
      timestampMs: last.timestampMs + 30000,
      monotonicMs: last.monotonicMs + 30000,
    });
    state = tick(state, last.monotonicMs + 31000);
    expect(state.awaitingResumeClock).toBe(false);
    expect(snapshot(state).isSignalLost).toBe(false);

    const next = {
      ...offsetPoint(last, 0, 20),
      accuracyM: 5,
      timestampMs: last.timestampMs + 32000,
      monotonicMs: last.monotonicMs + 32000,
    };
    const after = addFix(state, next, next.monotonicMs);
    expect(after.acceptedCount).toBe(state.acceptedCount + 1);
    expect(after.rejectedCounts.clock_skew).toBe(0);
    expect(snapshot(after).distanceM).toBe(snapshot(state).distanceM);
  });

  it('still reports signal loss when no fix arrives within signalLostAfterMs of a resume', () => {
    const fixes = straightTrack(100, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    const resumedAtMs = last.monotonicMs + 30000;
    let state = markInterruption(feed(createDefaultEngine(), fixes), last.monotonicMs, resumedAtMs);
    state = resumeAfterInterruption(state, { timestampMs: last.timestampMs + 30000, monotonicMs: resumedAtMs });
    const lostAfterMs = DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs;
    expect(snapshot(tick(state, resumedAtMs + lostAfterMs)).isSignalLost).toBe(false);
    const lost = tick(state, resumedAtMs + lostAfterMs + 1);
    expect(snapshot(lost).isSignalLost).toBe(true);
    expect(lost.awaitingResumeClock).toBe(true);
  });

  it('counts a gap when a signal-loss segment break drops real displacement', () => {
    const fixes = straightTrack(125, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    const lostAtMs = last.monotonicMs + DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs + 1;
    let state = feed(createDefaultEngine(), fixes);
    state = tick(state, lostAtMs);
    state = resumeAfterInterruption(state, {
      timestampMs: last.timestampMs + DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs + 1,
      monotonicMs: lostAtMs,
    });
    const next = {
      ...offsetPoint(last, 0, 300),
      accuracyM: 5,
      timestampMs: last.timestampMs + 25000,
      monotonicMs: last.monotonicMs + 25000,
    };
    const result = snapshot(addFix(state, next, next.monotonicMs));
    expect(result.acceptedCount).toBe(fixes.length + 1);
    expect(result.distanceM).toBe(snapshot(state).distanceM);
    expect(result.gapCount).toBe(1);
    expect(result.gapDurationMs).toBe(25000);
    expect(relativeError(result.gapChordM, geoDistance(last, next))).toBeLessThanOrEqual(0.02);
    expect(result.quality).toBe('degraded');
  });

  it('counts a gap for displacement under 100 m after more than 30 seconds', () => {
    const first = stationary(0, 1000, 1, 191)[0];
    const second = {
      ...first,
      ...offsetPoint(first, 60, 0),
      timestampMs: first.timestampMs + 35000,
      monotonicMs: first.monotonicMs + 35000,
    };
    const result = run([first, second]);
    expect(result.acceptedCount).toBe(2);
    expect(result.distanceM).toBe(0);
    expect(result.gapCount).toBe(1);
    expect(result.gapDurationMs).toBe(35000);
    expect(relativeError(result.gapChordM, geoDistance(first, second))).toBeLessThanOrEqual(0.02);
  });
});

describe('GPS-03-V-R2 clock integrity and measurement completeness', () => {
  const HOUR_MS = 3600000;

  // Copies fixes and shifts the source timestamp of indexes fromIndex..toIndex-1 by offsetMs.
  // Monotonic receive times stay correct, as they do when only the wall clock changes.
  function withClockOffset(fixes: SyntheticFix[], fromIndex: number, toIndex: number, offsetMs: number): SyntheticFix[] {
    const result: SyntheticFix[] = [];
    for (let index = 0; index < fixes.length; index += 1) {
      const fix = fixes[index];
      if (index >= fromIndex && index < toIndex) {
        result.push({ ...fix, timestampMs: fix.timestampMs + offsetMs });
      } else {
        result.push(fix);
      }
    }
    return result;
  }

  it('a single invalid timestamp is rejected without making the measurement incomplete', () => {
    const track = straightTrack(1000, 0, 12.5, 1000);
    const fixes = withEndpointReading(withClockOffset(track.fixes, 40, 41, HOUR_MS), lastOf(track.fixes));
    const result = run(fixes);
    expect(result.rejectedCounts.clock_skew).toBe(1);
    expect(result.qualityReasons).toContain('clock_skew');
    expect(result.qualityReasons).not.toContain('clock_coverage_lost');
    expect(result.quality).toBe('degraded');
    expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.01);
  });

  it('isolated invalid timestamps with accepted fixes between them keep coverage confirmed', () => {
    const track = straightTrack(1000, 0, 12.5, 1000);
    let fixes = withClockOffset(track.fixes, 20, 21, HOUR_MS);
    fixes = withClockOffset(fixes, 45, 46, -HOUR_MS);
    fixes = withClockOffset(fixes, 70, 71, HOUR_MS);
    const result = run(withEndpointReading(fixes, lastOf(track.fixes)));
    expect(result.rejectedCounts.clock_skew).toBe(2);
    expect(result.rejectedCounts.out_of_order).toBe(1);
    expect(result.qualityReasons).not.toContain('clock_coverage_lost');
    expect(result.quality).toBe('degraded');
    expect(relativeError(result.distanceM, track.lengthM)).toBeLessThanOrEqual(0.01);
  });

  it('a forward clock step during confirmed movement keeps measured distance and the anchor', () => {
    const fixes = withClockOffset(straightTrack(5000, 0, 12.5, 1000).fixes, 200, 401, HOUR_MS);
    const before = feed(createDefaultEngine(), fixes.slice(0, 200));
    const state = feed(before, fixes.slice(200));
    const result = snapshot(state);
    expect(result.rejectedCounts.clock_skew).toBe(fixes.length - 200);
    expect(result.acceptedCount).toBe(before.acceptedCount);
    expect(result.distanceM).toBe(snapshot(before).distanceM);
    expect(state.anchor).toEqual(before.anchor);
    expect(state.last).toEqual(before.last);
    expect(result.qualityReasons).toContain('clock_coverage_lost');
    expect(result.qualityReasons).toContain('uncertain_motion');
    expect(result.quality).toBe('incomplete');
  });

  it('a backward clock step keeps measured distance and the anchor and makes quality incomplete', () => {
    const fixes = withClockOffset(straightTrack(5000, 0, 12.5, 1000).fixes, 200, 401, -HOUR_MS);
    const before = feed(createDefaultEngine(), fixes.slice(0, 200));
    const state = feed(before, fixes.slice(200));
    const result = snapshot(state);
    expect(result.rejectedCounts.out_of_order).toBe(fixes.length - 200);
    expect(result.rejectedCounts.clock_skew).toBe(0);
    expect(result.acceptedCount).toBe(before.acceptedCount);
    expect(result.distanceM).toBe(snapshot(before).distanceM);
    expect(state.anchor).toEqual(before.anchor);
    expect(result.qualityReasons).toContain('clock_coverage_lost');
    expect(result.quality).toBe('incomplete');
  });

  it('a short clock fault at the end of the measurement degrades but keeps coverage', () => {
    const track = straightTrack(5000, 0, 12.5, 1000).fixes;
    const fixes = withClockOffset(track, track.length - 10, track.length, HOUR_MS);
    const before = feed(createDefaultEngine(), fixes.slice(0, fixes.length - 10));
    const result = snapshot(feed(before, fixes.slice(fixes.length - 10)));
    expect(result.rejectedCounts.clock_skew).toBe(10);
    expect(result.distanceM).toBe(snapshot(before).distanceM);
    expect(result.qualityReasons).not.toContain('clock_coverage_lost');
    expect(result.quality).toBe('degraded');
  });

  it('a long clock fault at the end of the measurement makes quality incomplete', () => {
    const track = straightTrack(5000, 0, 12.5, 1000).fixes;
    const fixes = withClockOffset(track, track.length - 60, track.length, HOUR_MS);
    const before = feed(createDefaultEngine(), fixes.slice(0, fixes.length - 60));
    const result = snapshot(feed(before, fixes.slice(fixes.length - 60)));
    expect(result.rejectedCounts.clock_skew).toBe(60);
    expect(result.distanceM).toBe(snapshot(before).distanceM);
    expect(result.qualityReasons).toContain('clock_coverage_lost');
    expect(result.quality).toBe('incomplete');
  });

  it('never adds the unobserved interval when the clock recovers after a coverage loss', () => {
    const track = straightTrack(5000, 0, 12.5, 1000);
    const fixes = withClockOffset(track.fixes, 200, 230, HOUR_MS);
    const before = feed(createDefaultEngine(), fixes.slice(0, 200));
    const result = snapshot(feed(before, withEndpointReading(fixes.slice(200), lastOf(track.fixes))));
    const resumedM = geoDistance(fixes[230], lastOf(track.fixes));
    expect(result.rejectedCounts.clock_skew).toBe(30);
    expect(result.gapCount).toBe(0);
    expect(Math.abs(result.distanceM - (snapshot(before).distanceM + resumedM))).toBeLessThanOrEqual(3);
    expect(result.qualityReasons).toContain('clock_coverage_lost');
    expect(result.quality).toBe('incomplete');
  });

  it('a refused resume clock after signal loss is a coverage loss when fixes keep arriving', () => {
    const track = straightTrack(3000, 0, 12.5, 1000);
    let state = feed(createDefaultEngine(), track.fixes.slice(0, 100));
    const before = snapshot(state);
    const anchorBefore = state.anchor;
    for (const fix of track.fixes.slice(100, 160)) {
      const skewed = { ...fix, timestampMs: fix.timestampMs + HOUR_MS };
      state = tick(state, fix.monotonicMs);
      state = resumeAfterInterruption(state, { timestampMs: skewed.timestampMs, monotonicMs: fix.monotonicMs });
      state = addFix(state, skewed, fix.monotonicMs);
    }
    const result = snapshot(state);
    expect(result.isSignalLost).toBe(true);
    expect(result.acceptedCount).toBe(before.acceptedCount);
    expect(result.distanceM).toBe(before.distanceM);
    expect(state.anchor).toEqual(anchorBefore);
    expect(result.qualityReasons).toContain('clock_coverage_lost');
    expect(result.quality).toBe('incomplete');
  });

  it('fixes delivered during a user pause are not reported as a clock fault', () => {
    const fixes = straightTrack(1000, 0, 12.5, 1000).fixes;
    const last = fixes[19];
    let state = markInterruption(feed(createDefaultEngine(), fixes.slice(0, 20)), last.monotonicMs, last.monotonicMs + 60000);
    state = feed(state, fixes.slice(20, 50));
    const result = snapshot(state);
    expect(result.rejectedCounts.clock_skew).toBe(30);
    expect(result.qualityReasons).toContain('interrupted');
    expect(result.qualityReasons).not.toContain('clock_coverage_lost');
  });

  it('restores coverage loss from a stored snapshot', () => {
    const fixes = withClockOffset(straightTrack(5000, 0, 12.5, 1000).fixes, 200, 401, HOUR_MS);
    const stored = run(fixes);
    const restored = restoreFromSnapshot(stored, DEFAULT_MEASUREMENT_CONFIG);
    expect(restored.ok).toBe(true);
    if (restored.ok) {
      expect(snapshot(restored.value).qualityReasons).toContain('clock_coverage_lost');
      expect(snapshot(restored.value).quality).toBe('incomplete');
    }
  });
});

describe('GPS-03-V-R2 gap accounting', () => {
  it('a user pause is not counted as a gap and its time is not gap time', () => {
    const fixes = straightTrack(500, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    const pauseMs = 600000;
    let state = markInterruption(feed(createDefaultEngine(), fixes), last.monotonicMs, last.monotonicMs + pauseMs);
    state = resumeAfterInterruption(state, { timestampMs: last.timestampMs + pauseMs, monotonicMs: last.monotonicMs + pauseMs });
    const next = {
      ...offsetPoint(last, 0, 500),
      accuracyM: 5,
      timestampMs: last.timestampMs + pauseMs + 1000,
      monotonicMs: last.monotonicMs + pauseMs + 1000,
    };
    const result = snapshot(addFix(state, next, next.monotonicMs));
    expect(result.acceptedCount).toBe(fixes.length + 1);
    expect(result.gapCount).toBe(0);
    expect(result.gapDurationMs).toBe(0);
    expect(result.gapChordM).toBe(0);
    expect(result.distanceM).toBe(snapshot(state).distanceM);
    expect(result.qualityReasons).toContain('interrupted');
  });

  it('a signal loss longer than maxGapMs with real displacement is counted as one gap', () => {
    const fixes = straightTrack(125, 0, 12.5, 1000).fixes;
    const last = lastOf(fixes);
    const lostAtMs = last.monotonicMs + DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs + 1;
    let state = feed(createDefaultEngine(), fixes);
    state = tick(state, lostAtMs);
    state = resumeAfterInterruption(state, {
      timestampMs: last.timestampMs + DEFAULT_MEASUREMENT_CONFIG.signalLostAfterMs + 1,
      monotonicMs: lostAtMs,
    });
    const next = {
      ...offsetPoint(last, 0, 400),
      accuracyM: 5,
      timestampMs: last.timestampMs + 35000,
      monotonicMs: last.monotonicMs + 35000,
    };
    const result = snapshot(addFix(state, next, next.monotonicMs));
    expect(result.gapCount).toBe(1);
    expect(result.gapDurationMs).toBe(35000);
    expect(relativeError(result.gapChordM, geoDistance(last, next))).toBeLessThanOrEqual(0.02);
    expect(result.distanceM).toBe(snapshot(state).distanceM);
  });
});

describe('GPS-03-V-R2 clock fault sources', () => {
  it('a single backwards wall-clock fix adds the clock_skew reason and degrades quality', () => {
    const track = straightTrack(1000, 0, 12.5, 1000);
    const fixes: SyntheticFix[] = [];
    for (let index = 0; index < track.fixes.length; index += 1) {
      const fix = track.fixes[index];
      if (index === 40) {
        fixes.push({ ...fix, timestampMs: fix.timestampMs - 3600000 });
      } else {
        fixes.push(fix);
      }
    }
    const result = run(withEndpointReading(fixes, lastOf(track.fixes)));
    expect(result.rejectedCounts.out_of_order).toBe(1);
    expect(result.rejectedCounts.clock_skew).toBe(0);
    expect(result.qualityReasons).toContain('clock_skew');
    expect(result.qualityReasons).not.toContain('clock_coverage_lost');
    expect(result.quality).toBe('degraded');
  });

  it('a short backwards wall-clock streak mid-trip degrades but keeps coverage', () => {
    const track = straightTrack(2000, 0, 12.5, 1000);
    const fixes: SyntheticFix[] = [];
    for (let index = 0; index < track.fixes.length; index += 1) {
      const fix = track.fixes[index];
      if (index >= 60 && index < 70) {
        fixes.push({ ...fix, timestampMs: fix.timestampMs - 3600000 });
      } else {
        fixes.push(fix);
      }
    }
    const result = run(withEndpointReading(fixes, lastOf(track.fixes)));
    expect(result.rejectedCounts.out_of_order).toBe(10);
    expect(result.qualityReasons).toContain('clock_skew');
    expect(result.qualityReasons).not.toContain('clock_coverage_lost');
    expect(result.quality).toBe('degraded');
  });

  it('fixes delivered during a pause with ticks running are not a clock fault', () => {
    const fixes = straightTrack(1000, 0, 12.5, 1000).fixes;
    const last = fixes[19];
    let state = markInterruption(feed(createDefaultEngine(), fixes.slice(0, 20)), last.monotonicMs, last.monotonicMs);
    for (const fix of fixes.slice(20, 75)) {
      state = tick(state, fix.monotonicMs);
      state = addFix(state, fix, fix.monotonicMs);
    }
    const result = snapshot(state);
    expect(result.acceptedCount).toBe(20);
    expect(result.qualityReasons).toContain('interrupted');
    expect(result.qualityReasons).not.toContain('clock_coverage_lost');
  });

  it('fixes delivered before a late but valid resume after signal loss are not a clock fault', () => {
    const fixes = straightTrack(2000, 0, 12.5, 1000).fixes;
    let state = feed(createDefaultEngine(), fixes.slice(0, 20));
    // Fixes 20..44 are missing (signal loss), 45..69 arrive before the app resumes.
    for (const fix of fixes.slice(45, 70)) {
      state = tick(state, fix.monotonicMs);
      state = addFix(state, fix, fix.monotonicMs);
    }
    expect(state.awaitingResumeClock).toBe(true);
    const resumeFix = fixes[70];
    state = tick(state, resumeFix.monotonicMs);
    state = resumeAfterInterruption(state, { timestampMs: resumeFix.timestampMs, monotonicMs: resumeFix.monotonicMs });
    expect(state.awaitingResumeClock).toBe(false);
    const acceptedBefore = state.acceptedCount;
    for (const fix of fixes.slice(71, 80)) {
      state = tick(state, fix.monotonicMs);
      state = addFix(state, fix, fix.monotonicMs);
    }
    const result = snapshot(state);
    expect(result.acceptedCount).toBe(acceptedBefore + 9);
    expect(result.qualityReasons).not.toContain('clock_coverage_lost');
    expect(result.quality).not.toBe('incomplete');
  });
});
