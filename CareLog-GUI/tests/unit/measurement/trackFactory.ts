// Deterministic synthetic GPS tracks for the measurement engine tests (GPS-03, document 07 chapters 1-2).
// All coordinates are invented points in the open sea (latitude 60-61, longitude 20-21).
// No Math.random and no clock reads: the same seed always gives the same track.
// The ground-truth length is integrated over dense 1 m points before noise and sampling.

import { distanceBetweenM } from '../../../src/features/measurement/engine/geodesy';

export interface SyntheticFix {
  latitudeDeg: number;
  longitudeDeg: number;
  accuracyM: number;
  timestampMs: number;
  monotonicMs: number;
}

export interface Origin {
  latitudeDeg: number;
  longitudeDeg: number;
}

// Position in metres east and north of the track origin.
export interface LocalPoint {
  eastM: number;
  northM: number;
}

export interface SyntheticTrack {
  fixes: SyntheticFix[];
  // Ground-truth route length in metres.
  lengthM: number;
}

export const SEA_ORIGIN: Origin = { latitudeDeg: 60.3, longitudeDeg: 20.4 };
// Invented fixed epoch and monotonic start values.
export const BASE_TIMESTAMP_MS = 1700000000000;
export const BASE_MONOTONIC_MS = 1000;
// Default reported accuracy of a fix without noise.
export const CLEAN_ACCURACY_M = 5;

const EARTH_RADIUS_M = 6371000;
const DEGREES_PER_RADIAN = 180 / Math.PI;

// Seeded pseudo random numbers (mulberry32).
export class SeededRandom {
  private state: number;

  constructor(seed: number) {
    this.state = seed >>> 0;
  }

  // Uniform value in [0, 1).
  next(): number {
    this.state = (this.state + 0x6d2b79f5) >>> 0;
    let value = this.state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  }

  // Standard normal value (Box-Muller).
  gaussian(): number {
    let first = this.next();
    if (first < 1e-12) {
      first = 1e-12;
    }
    const second = this.next();
    return Math.sqrt(-2 * Math.log(first)) * Math.cos(2 * Math.PI * second);
  }
}

// Moves a geographic point by metres east and north (small offsets only).
export function offsetPoint(origin: Origin, eastM: number, northM: number): Origin {
  const latitudeDeg = origin.latitudeDeg + (northM / EARTH_RADIUS_M) * DEGREES_PER_RADIAN;
  const cosLatitude = Math.cos(origin.latitudeDeg / DEGREES_PER_RADIAN);
  const longitudeDeg = origin.longitudeDeg + (eastM / (EARTH_RADIUS_M * cosLatitude)) * DEGREES_PER_RADIAN;
  return { latitudeDeg, longitudeDeg };
}

function localDistanceM(first: LocalPoint, second: LocalPoint): number {
  return Math.hypot(second.eastM - first.eastM, second.northM - first.northM);
}

// Position on the polyline after travelling distanceM from its first point.
function positionAt(waypoints: LocalPoint[], distanceM: number): LocalPoint {
  let remainingM = distanceM;
  for (let index = 1; index < waypoints.length; index += 1) {
    const from = waypoints[index - 1];
    const to = waypoints[index];
    const segmentM = localDistanceM(from, to);
    if (remainingM <= segmentM && segmentM > 0) {
      const share = remainingM / segmentM;
      return {
        eastM: from.eastM + (to.eastM - from.eastM) * share,
        northM: from.northM + (to.northM - from.northM) * share,
      };
    }
    remainingM -= segmentM;
  }
  return waypoints[waypoints.length - 1];
}

function polylineLengthM(waypoints: LocalPoint[]): number {
  let totalM = 0;
  for (let index = 1; index < waypoints.length; index += 1) {
    totalM += localDistanceM(waypoints[index - 1], waypoints[index]);
  }
  return totalM;
}

function geoDistanceM(first: Origin, second: Origin): number {
  const result = distanceBetweenM(first, second);
  if (!result.ok) {
    throw new Error('synthetic track step could not be measured');
  }
  return result.value;
}

// Ground truth: sum of ellipsoidal distances over points at most 1 m apart along the polyline.
export function groundTruthLengthM(waypoints: LocalPoint[], origin: Origin): number {
  let totalM = 0;
  for (let index = 1; index < waypoints.length; index += 1) {
    const from = waypoints[index - 1];
    const to = waypoints[index];
    const steps = Math.max(1, Math.ceil(localDistanceM(from, to)));
    let previous = offsetPoint(origin, from.eastM, from.northM);
    for (let step = 1; step <= steps; step += 1) {
      const share = step / steps;
      const eastM = from.eastM + (to.eastM - from.eastM) * share;
      const northM = from.northM + (to.northM - from.northM) * share;
      const current = offsetPoint(origin, eastM, northM);
      totalM += geoDistanceM(previous, current);
      previous = current;
    }
  }
  return totalM;
}

function makeFix(origin: Origin, local: LocalPoint, elapsedMs: number, accuracyM: number): SyntheticFix {
  const point = offsetPoint(origin, local.eastM, local.northM);
  return {
    latitudeDeg: point.latitudeDeg,
    longitudeDeg: point.longitudeDeg,
    accuracyM,
    timestampMs: BASE_TIMESTAMP_MS + elapsedMs,
    monotonicMs: BASE_MONOTONIC_MS + elapsedMs,
  };
}

// Fixes at the given elapsed times (ms from start) for constant speed along the polyline.
export function trackAtTimes(
  waypoints: LocalPoint[],
  speedMps: number,
  elapsedTimesMs: number[],
  origin: Origin,
): SyntheticTrack {
  const totalM = polylineLengthM(waypoints);
  const fixes: SyntheticFix[] = [];
  for (const elapsedMs of elapsedTimesMs) {
    let travelledM = (speedMps * elapsedMs) / 1000;
    if (travelledM > totalM) {
      travelledM = totalM;
    }
    fixes.push(makeFix(origin, positionAt(waypoints, travelledM), elapsedMs, CLEAN_ACCURACY_M));
  }
  return { fixes, lengthM: groundTruthLengthM(waypoints, origin) };
}

// Regular sampling every intervalMs. The last fix is always the end point of the route.
export function polylineTrack(
  waypoints: LocalPoint[],
  speedMps: number,
  intervalMs: number,
  origin: Origin = SEA_ORIGIN,
): SyntheticTrack {
  const totalM = polylineLengthM(waypoints);
  const times: number[] = [];
  let elapsedMs = 0;
  while ((speedMps * elapsedMs) / 1000 < totalM) {
    times.push(elapsedMs);
    elapsedMs += intervalMs;
  }
  times.push(elapsedMs);
  return trackAtTimes(waypoints, speedMps, times, origin);
}

// Straight route of lengthM metres. bearingDeg 0 is north, 90 is east.
export function straightTrack(
  lengthM: number,
  bearingDeg: number,
  speedMps: number,
  intervalMs: number,
  start: Origin = SEA_ORIGIN,
): SyntheticTrack {
  const bearingRad = bearingDeg / DEGREES_PER_RADIAN;
  const waypoints: LocalPoint[] = [
    { eastM: 0, northM: 0 },
    { eastM: lengthM * Math.sin(bearingRad), northM: lengthM * Math.cos(bearingRad) },
  ];
  return polylineTrack(waypoints, speedMps, intervalMs, start);
}

// Elapsed times with random intervals between minMs and maxMs, up to totalMs.
export function jitteredTimes(totalMs: number, minMs: number, maxMs: number, seed: number): number[] {
  const random = new SeededRandom(seed);
  const times: number[] = [];
  let elapsedMs = 0;
  while (elapsedMs < totalMs) {
    times.push(elapsedMs);
    elapsedMs += Math.round(minMs + random.next() * (maxMs - minMs));
  }
  times.push(totalMs);
  return times;
}

// For isotropic Gaussian synthetic noise, r68 is approximately 1.51 times per-axis sigma.
// This relationship is not an assumption about real-world GPS errors.
export function withNoise(fixes: SyntheticFix[], sigmaM: number, seed: number): SyntheticFix[] {
  const random = new SeededRandom(seed);
  const noisy: SyntheticFix[] = [];
  for (const fix of fixes) {
    const eastM = random.gaussian() * sigmaM;
    const northM = random.gaussian() * sigmaM;
    const point = offsetPoint(fix, eastM, northM);
    noisy.push({ ...fix, latitudeDeg: point.latitudeDeg, longitudeDeg: point.longitudeDeg, accuracyM: 1.51 * sigmaM });
  }
  return noisy;
}

// Removes fixes whose elapsed time from the first fix is strictly between fromMs and toMs (a tunnel).
export function withGap(fixes: SyntheticFix[], fromMs: number, toMs: number): SyntheticFix[] {
  const kept: SyntheticFix[] = [];
  const startMs = fixes[0].monotonicMs;
  for (const fix of fixes) {
    const elapsedMs = fix.monotonicMs - startMs;
    if (elapsedMs <= fromMs || elapsedMs >= toMs) {
      kept.push(fix);
    }
  }
  return kept;
}

// Moves the fix at index offsetM metres east (sideways for a northbound track).
export function withSpike(fixes: SyntheticFix[], index: number, offsetM: number): SyntheticFix[] {
  const copy: SyntheticFix[] = [];
  for (let position = 0; position < fixes.length; position += 1) {
    const fix = fixes[position];
    if (position === index) {
      const point = offsetPoint(fix, offsetM, 0);
      copy.push({ ...fix, latitudeDeg: point.latitudeDeg, longitudeDeg: point.longitudeDeg });
    } else {
      copy.push({ ...fix });
    }
  }
  return copy;
}

// Adds offsetMs to both time fields of every fix.
export function shiftTime(fixes: SyntheticFix[], offsetMs: number): SyntheticFix[] {
  const shifted: SyntheticFix[] = [];
  for (const fix of fixes) {
    shifted.push({ ...fix, timestampMs: fix.timestampMs + offsetMs, monotonicMs: fix.monotonicMs + offsetMs });
  }
  return shifted;
}

// A phone lying still at start, with noise of sigmaM metres on each axis.
export function stationary(
  durationMs: number,
  intervalMs: number,
  sigmaM: number,
  seed: number,
  start: Origin = SEA_ORIGIN,
): SyntheticFix[] {
  const clean: SyntheticFix[] = [];
  for (let elapsedMs = 0; elapsedMs <= durationMs; elapsedMs += intervalMs) {
    clean.push(makeFix(start, { eastM: 0, northM: 0 }, elapsedMs, sigmaM));
  }
  return withNoise(clean, sigmaM, seed);
}
