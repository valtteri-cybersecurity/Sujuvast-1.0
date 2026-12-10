// WGS84 distance engine (GPS-02).
// Pure functions only: no state, no I/O, no dependencies outside this folder.
// The engine never returns a distance for invalid input. Errors are returned as codes
// and never contain coordinates, so they are safe to log or show.

import {
  MAX_ABS_LATITUDE_DEG,
  MAX_PAIR_DISTANCE_M,
  WGS84_INVERSE_FLATTENING,
  WGS84_SEMI_MAJOR_AXIS_M,
} from './geodesyConfig';

export interface GeoPoint {
  latitudeDeg: number;
  longitudeDeg: number;
}

export type GeoErrorCode =
  | 'invalid_point'
  | 'latitude_out_of_domain'
  | 'longitude_out_of_range'
  | 'pair_too_far'
  | 'invalid_points_list'
  | 'no_points'
  | 'invalid_distance';

export type GeoResult<T> = { ok: true; value: T } | { ok: false; code: GeoErrorCode };

const WGS84_FLATTENING = 1.0 / WGS84_INVERSE_FLATTENING;
// First eccentricity squared: e^2 = f * (2 - f)
const WGS84_ECCENTRICITY_SQUARED = WGS84_FLATTENING * (2.0 - WGS84_FLATTENING);
const MAX_ABS_LONGITUDE_DEG = 180;
const POINT_FIELDS: string[] = ['latitudeDeg', 'longitudeDeg'];

function fail<T>(code: GeoErrorCode): GeoResult<T> {
  return { ok: false, code };
}

function isFiniteNumber(value: unknown): boolean {
  return typeof value === 'number' && Number.isFinite(value);
}

// Validates an untrusted value. Only the two known fields are allowed, both finite numbers.
// Returns a new object, so the caller's object is never changed.
export function validateGeoPoint(point: unknown): GeoResult<GeoPoint> {
  if (typeof point !== 'object' || point === null || Array.isArray(point)) {
    return fail('invalid_point');
  }

  const keys = Object.keys(point);
  if (keys.length !== POINT_FIELDS.length) {
    return fail('invalid_point');
  }
  for (const key of keys) {
    if (!POINT_FIELDS.includes(key)) {
      return fail('invalid_point');
    }
  }

  // Each field is read exactly once, so a getter cannot return different values
  // at validation time and at use time.
  const candidate = point as { latitudeDeg?: unknown; longitudeDeg?: unknown };
  const rawLatitude = candidate.latitudeDeg;
  const rawLongitude = candidate.longitudeDeg;
  if (!isFiniteNumber(rawLatitude) || !isFiniteNumber(rawLongitude)) {
    return fail('invalid_point');
  }

  const latitudeDeg = rawLatitude as number;
  const longitudeDeg = rawLongitude as number;

  if (latitudeDeg < -MAX_ABS_LATITUDE_DEG || latitudeDeg > MAX_ABS_LATITUDE_DEG) {
    return fail('latitude_out_of_domain');
  }
  if (longitudeDeg < -MAX_ABS_LONGITUDE_DEG || longitudeDeg > MAX_ABS_LONGITUDE_DEG) {
    return fail('longitude_out_of_range');
  }

  return { ok: true, value: { latitudeDeg, longitudeDeg } };
}

// Local ellipsoidal approximation with radii M and N at the mean latitude. Input points must already be valid.
// The meridian radius M and the prime-vertical radius N are taken at the mean latitude.
// Longitude difference is normalised to (-180, 180] in degrees before conversion.
function localDistanceM(first: GeoPoint, second: GeoPoint): number {
  const phi1 = (first.latitudeDeg * Math.PI) / 180;
  const phi2 = (second.latitudeDeg * Math.PI) / 180;

  let deltaLonDeg = second.longitudeDeg - first.longitudeDeg;
  if (deltaLonDeg > 180) {
    deltaLonDeg = deltaLonDeg - 360;
  } else if (deltaLonDeg <= -180) {
    deltaLonDeg = deltaLonDeg + 360;
  }
  const deltaLambda = (deltaLonDeg * Math.PI) / 180;

  const meanPhi = (phi1 + phi2) / 2;
  const sinMean = Math.sin(meanPhi);
  const w = Math.sqrt(1.0 - WGS84_ECCENTRICITY_SQUARED * sinMean * sinMean);
  const meridianRadiusM =
    (WGS84_SEMI_MAJOR_AXIS_M * (1.0 - WGS84_ECCENTRICITY_SQUARED)) / (w * w * w);
  const primeVerticalRadiusM = WGS84_SEMI_MAJOR_AXIS_M / w;

  const northSouthM = meridianRadiusM * (phi2 - phi1);
  const eastWestM = primeVerticalRadiusM * Math.cos(meanPhi) * deltaLambda;

  return Math.hypot(eastWestM, northSouthM);
}

// Distance in metres between two points. Symmetric: distance(a, b) equals distance(b, a).
export function distanceBetweenM(first: unknown, second: unknown): GeoResult<number> {
  const validFirst = validateGeoPoint(first);
  if (!validFirst.ok) {
    return fail(validFirst.code);
  }
  const validSecond = validateGeoPoint(second);
  if (!validSecond.ok) {
    return fail(validSecond.code);
  }

  const distanceM = localDistanceM(validFirst.value, validSecond.value);
  if (distanceM > MAX_PAIR_DISTANCE_M) {
    return fail('pair_too_far');
  }

  return { ok: true, value: distanceM };
}

// Total length in metres of a route given as an ordered list of points.
// Segment lengths are not rounded. The sum uses Kahan compensated summation,
// which reduces accumulated rounding error for many segments.
// One point gives 0. An empty list is an error.
export function pathDistanceM(points: unknown): GeoResult<number> {
  if (!Array.isArray(points)) {
    return fail('invalid_points_list');
  }
  if (points.length === 0) {
    return fail('no_points');
  }

  // Single pass: only the previous valid point is kept, so memory does not grow with the route.
  // Any invalid point stops the calculation with an error and no partial total.
  let previous: GeoPoint | null = null;
  let total = 0;
  let compensation = 0;
  for (const point of points) {
    const result = validateGeoPoint(point);
    if (!result.ok) {
      return fail(result.code);
    }
    if (previous !== null) {
      const segmentM = localDistanceM(previous, result.value);
      if (segmentM > MAX_PAIR_DISTANCE_M) {
        return fail('pair_too_far');
      }
      const corrected = segmentM - compensation;
      const next = total + corrected;
      compensation = next - total - corrected;
      total = next;
    }
    previous = result.value;
  }

  return { ok: true, value: total };
}

export function metersToKilometers(meters: unknown): GeoResult<number> {
  if (!isFiniteNumber(meters) || (meters as number) < 0) {
    return fail('invalid_distance');
  }
  return { ok: true, value: (meters as number) / 1000 };
}

export function kilometersToMeters(kilometers: unknown): GeoResult<number> {
  if (!isFiniteNumber(kilometers) || (kilometers as number) < 0) {
    return fail('invalid_distance');
  }
  return { ok: true, value: (kilometers as number) * 1000 };
}
