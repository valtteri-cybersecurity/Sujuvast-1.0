import { describe, expect, it } from 'vitest';
import {
  distanceBetweenM,
  kilometersToMeters,
  metersToKilometers,
  pathDistanceM,
  validateGeoPoint,
} from '../../../src/features/measurement/engine/geodesy';
import { MAX_PAIR_DISTANCE_M } from '../../../src/features/measurement/engine/geodesyConfig';
import {
  GEODESY_PATH_REFERENCE_CASES,
  GEODESY_REFERENCE_CASES,
  type ReferenceCase,
} from './fixtures/geodesyReference';

// Tolerance tiers follow the documented accuracy in geodesyConfig.ts.
// The reference is Vincenty (independent algorithm), not the production formula.
function toleranceM(referenceM: number, maxAbsLatDeg: number): number {
  let relative = 2e-3;
  if (referenceM <= 1000) {
    relative = 1e-5;
  } else if (referenceM <= 10000) {
    relative = 2e-5;
  } else if (maxAbsLatDeg <= 70) {
    relative = 1e-4;
  }
  const absoluteFloorM = 1e-6;
  const scaled = relative * referenceM;
  if (scaled > absoluteFloorM) {
    return scaled;
  }
  return absoluteFloorM;
}

function maxAbsLat(item: ReferenceCase): number {
  const first = Math.abs(item.latitude1Deg);
  const second = Math.abs(item.latitude2Deg);
  if (first > second) {
    return first;
  }
  return second;
}

function pointOf(latitudeDeg: number, longitudeDeg: number) {
  return { latitudeDeg, longitudeDeg };
}

describe('distanceBetweenM accuracy against independent Vincenty reference', () => {
  for (const item of GEODESY_REFERENCE_CASES) {
    if (item.vincentyDistanceM > MAX_PAIR_DISTANCE_M) {
      it(`${item.id}: above the pair limit is rejected`, () => {
        const result = distanceBetweenM(
          pointOf(item.latitude1Deg, item.longitude1Deg),
          pointOf(item.latitude2Deg, item.longitude2Deg),
        );
        expect(result).toEqual({ ok: false, code: 'pair_too_far' });
      });
    } else {
      it(`${item.id}: within documented tolerance`, () => {
        const result = distanceBetweenM(
          pointOf(item.latitude1Deg, item.longitude1Deg),
          pointOf(item.latitude2Deg, item.longitude2Deg),
        );
        expect(result.ok).toBe(true);
        if (result.ok) {
          const errorM = Math.abs(result.value - item.vincentyDistanceM);
          expect(errorM).toBeLessThanOrEqual(toleranceM(item.vincentyDistanceM, maxAbsLat(item)));
        }
      });
    }
  }
});

describe('distanceBetweenM properties', () => {
  it('identical points give exactly 0', () => {
    const result = distanceBetweenM(pointOf(65, 25), pointOf(65, 25));
    expect(result).toEqual({ ok: true, value: 0 });
  });

  it('is symmetric for every valid reference pair', () => {
    for (const item of GEODESY_REFERENCE_CASES) {
      if (item.vincentyDistanceM <= MAX_PAIR_DISTANCE_M) {
        const forward = distanceBetweenM(
          pointOf(item.latitude1Deg, item.longitude1Deg),
          pointOf(item.latitude2Deg, item.longitude2Deg),
        );
        const backward = distanceBetweenM(
          pointOf(item.latitude2Deg, item.longitude2Deg),
          pointOf(item.latitude1Deg, item.longitude1Deg),
        );
        expect(forward.ok).toBe(true);
        expect(forward).toEqual(backward);
      }
    }
  });

  it('gives the same distance across the date line in both directions', () => {
    const westEast = distanceBetweenM(pointOf(65, 179.9995), pointOf(65, -179.9995));
    const eastWest = distanceBetweenM(pointOf(65, -179.9995), pointOf(65, 179.9995));
    expect(westEast).toEqual(eastWest);
    expect(westEast.ok).toBe(true);
  });

  it('is deterministic for the same input', () => {
    const first = distanceBetweenM(pointOf(66.3, 23.1), pointOf(66.4, 23.9));
    const second = distanceBetweenM(pointOf(66.3, 23.1), pointOf(66.4, 23.9));
    expect(first).toEqual(second);
  });

  it('does not change the input objects', () => {
    const start = { latitudeDeg: 66.3, longitudeDeg: 23.1 };
    const end = { latitudeDeg: 66.4, longitudeDeg: 23.9 };
    distanceBetweenM(start, end);
    expect(start).toEqual({ latitudeDeg: 66.3, longitudeDeg: 23.1 });
    expect(end).toEqual({ latitudeDeg: 66.4, longitudeDeg: 23.9 });
  });
});

describe('validateGeoPoint rejects invalid input without a distance', () => {
  const invalidInputs: unknown[] = [
    null,
    undefined,
    42,
    'x',
    [65, 25],
    {},
    { latitudeDeg: 65 },
    { longitudeDeg: 25 },
    { latitudeDeg: 65, longitudeDeg: 25, accuracyM: 5 },
    { latitudeDeg: '65', longitudeDeg: 25 },
    { latitudeDeg: 65, longitudeDeg: true },
    { latitudeDeg: NaN, longitudeDeg: 25 },
    { latitudeDeg: Infinity, longitudeDeg: 25 },
    { latitudeDeg: 65, longitudeDeg: -Infinity },
  ];

  for (const input of invalidInputs) {
    it(`invalid shape ${String(input)} gives invalid_point`, () => {
      const result = validateGeoPoint(input);
      expect(result.ok).toBe(false);
      if (!result.ok) {
        expect(result.code).toBe('invalid_point');
      }
    });
  }

  it('latitude above 85 degrees is out of domain', () => {
    expect(validateGeoPoint(pointOf(85.1, 25))).toEqual({ ok: false, code: 'latitude_out_of_domain' });
    expect(validateGeoPoint(pointOf(-85.1, 25))).toEqual({ ok: false, code: 'latitude_out_of_domain' });
    expect(validateGeoPoint(pointOf(90, 25))).toEqual({ ok: false, code: 'latitude_out_of_domain' });
  });

  it('longitude outside -180..180 is rejected', () => {
    expect(validateGeoPoint(pointOf(65, 180.5))).toEqual({ ok: false, code: 'longitude_out_of_range' });
    expect(validateGeoPoint(pointOf(65, -180.5))).toEqual({ ok: false, code: 'longitude_out_of_range' });
  });

  it('boundary values 85, -85, 180 and -180 are accepted', () => {
    expect(validateGeoPoint(pointOf(85, 180)).ok).toBe(true);
    expect(validateGeoPoint(pointOf(-85, -180)).ok).toBe(true);
  });

  it('a pair farther apart than the limit gives pair_too_far', () => {
    const result = distanceBetweenM(pointOf(65, 25), pointOf(65.95, 25));
    expect(result).toEqual({ ok: false, code: 'pair_too_far' });
  });

  it('an invalid second point is reported and no distance is returned', () => {
    const result = distanceBetweenM(pointOf(65, 25), pointOf(91, 25));
    expect(result).toEqual({ ok: false, code: 'latitude_out_of_domain' });
  });
});

describe('pathDistanceM', () => {
  it('an empty list gives no_points', () => {
    expect(pathDistanceM([])).toEqual({ ok: false, code: 'no_points' });
  });

  it('a value that is not an array gives invalid_points_list', () => {
    expect(pathDistanceM('route')).toEqual({ ok: false, code: 'invalid_points_list' });
    expect(pathDistanceM(null)).toEqual({ ok: false, code: 'invalid_points_list' });
  });

  it('a single point gives 0', () => {
    expect(pathDistanceM([pointOf(65, 25)])).toEqual({ ok: true, value: 0 });
  });

  it('two points give the same value as one pair', () => {
    const pair = distanceBetweenM(pointOf(65, 25), pointOf(65.01, 25.02));
    const path = pathDistanceM([pointOf(65, 25), pointOf(65.01, 25.02)]);
    expect(path).toEqual(pair);
  });

  it('a route is the sum of its segments, without rounding the segments', () => {
    const points = [pointOf(65, 25), pointOf(65.001, 25), pointOf(65.002, 25.001), pointOf(65.002, 25.003)];
    const first = distanceBetweenM(points[0], points[1]);
    const second = distanceBetweenM(points[1], points[2]);
    const third = distanceBetweenM(points[2], points[3]);
    expect(first.ok).toBe(true);
    expect(second.ok).toBe(true);
    expect(third.ok).toBe(true);
    if (first.ok && second.ok && third.ok) {
      const expected = first.value + second.value + third.value;
      const path = pathDistanceM(points);
      expect(path.ok).toBe(true);
      if (path.ok) {
        expect(Math.abs(path.value - expected)).toBeLessThanOrEqual(1e-6);
      }
    }
  });

  it('a path with one invalid point gives an error and no partial total', () => {
    const result = pathDistanceM([pointOf(65, 25), pointOf(65.001, 25), pointOf(95, 25)]);
    expect(result).toEqual({ ok: false, code: 'latitude_out_of_domain' });
  });

  it('a jump longer than the pair limit inside a route gives pair_too_far', () => {
    const result = pathDistanceM([pointOf(65, 25), pointOf(65.95, 25)]);
    expect(result).toEqual({ ok: false, code: 'pair_too_far' });
  });

  for (const path of GEODESY_PATH_REFERENCE_CASES) {
    it(`${path.id}: many short segments match the Vincenty arc length`, () => {
      const points: { latitudeDeg: number; longitudeDeg: number }[] = [];
      const latitudeSpan = path.endLatitudeDeg - path.startLatitudeDeg;
      for (let index = 0; index <= path.steps; index += 1) {
        const latitudeDeg = path.startLatitudeDeg + (latitudeSpan * index) / path.steps;
        points.push(pointOf(latitudeDeg, path.startLongitudeDeg));
      }
      const result = pathDistanceM(points);
      expect(result.ok).toBe(true);
      expect(path.endLongitudeDeg).toBe(path.startLongitudeDeg);
      const pathMaxLat = Math.max(Math.abs(path.startLatitudeDeg), Math.abs(path.endLatitudeDeg));
      if (result.ok) {
        const errorM = Math.abs(result.value - path.vincentyDistanceM);
        expect(errorM).toBeLessThanOrEqual(toleranceM(path.vincentyDistanceM, pathMaxLat));
      }
    });
  }
});

describe('metric conversions', () => {
  it('converts metres to kilometres', () => {
    expect(metersToKilometers(1500)).toEqual({ ok: true, value: 1.5 });
    expect(metersToKilometers(0)).toEqual({ ok: true, value: 0 });
  });

  it('converts kilometres to metres', () => {
    expect(kilometersToMeters(0.001)).toEqual({ ok: true, value: 1 });
    expect(kilometersToMeters(12.5)).toEqual({ ok: true, value: 12500 });
  });

  it('rejects negative, non-finite and non-number distances', () => {
    expect(metersToKilometers(-1)).toEqual({ ok: false, code: 'invalid_distance' });
    expect(metersToKilometers(NaN)).toEqual({ ok: false, code: 'invalid_distance' });
    expect(kilometersToMeters(Infinity)).toEqual({ ok: false, code: 'invalid_distance' });
    expect(kilometersToMeters('1')).toEqual({ ok: false, code: 'invalid_distance' });
  });
});
