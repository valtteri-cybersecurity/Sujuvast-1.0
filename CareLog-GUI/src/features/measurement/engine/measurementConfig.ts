// Configuration and documented limits of the GPS signal processing engine (GPS-03).
// The engine refuses to run with a value outside these ranges. Values are fixed defaults,
// not user settings, and they are never sent anywhere.
// Field-test calibration (GPS-08) may change the defaults, but not the ranges without a new decision.

export interface MeasurementConfig {
  maxAccuracyM: number;
  minMoveM: number;
  accuracyFactor: number;
  maxSpeedMps: number;
  maxConsecutiveOutliers: number;
  minIntervalMs: number;
  maxGapMs: number;
  gapMinDistanceM: number;
  maxSegmentLengthM: number;
  signalLostAfterMs: number;
  stationaryAfterMs: number;
  maxClockSkewMs: number;
  maxDurationMs: number;
  shortTripWarnM: number;
  maxAbsLatitudeDeg: number;
}

export type MeasurementErrorCode = 'invalid_config' | 'invalid_snapshot';

export type MeasurementResult<T> = { ok: true; value: T } | { ok: false; code: MeasurementErrorCode };

export const DEFAULT_MEASUREMENT_CONFIG: MeasurementConfig = {
  maxAccuracyM: 50,
  minMoveM: 10,
  accuracyFactor: 2.0,
  maxSpeedMps: 55.6,
  maxConsecutiveOutliers: 5,
  minIntervalMs: 500,
  maxGapMs: 30000,
  gapMinDistanceM: 100,
  maxSegmentLengthM: 2000,
  signalLostAfterMs: 20000,
  stationaryAfterMs: 120000,
  maxClockSkewMs: 120000,
  maxDurationMs: 43200000,
  shortTripWarnM: 500,
  // Capped at 85 degrees, the domain of the GPS-02 distance engine. 08 allowed up to 89,
  // but a fix above 85 degrees could not be measured, so the upper limit is 85 here.
  maxAbsLatitudeDeg: 85,
};

interface ConfigRange {
  key: keyof MeasurementConfig;
  min: number;
  max: number;
  mustBeInteger: boolean;
}

const CONFIG_RANGES: ConfigRange[] = [
  { key: 'maxAccuracyM', min: 10, max: 200, mustBeInteger: false },
  { key: 'minMoveM', min: 2, max: 50, mustBeInteger: false },
  { key: 'accuracyFactor', min: 0.5, max: 3.0, mustBeInteger: false },
  { key: 'maxSpeedMps', min: 20, max: 100, mustBeInteger: false },
  { key: 'maxConsecutiveOutliers', min: 2, max: 50, mustBeInteger: true },
  { key: 'minIntervalMs', min: 0, max: 10000, mustBeInteger: false },
  { key: 'maxGapMs', min: 5000, max: 600000, mustBeInteger: false },
  { key: 'gapMinDistanceM', min: 20, max: 2000, mustBeInteger: false },
  { key: 'maxSegmentLengthM', min: 200, max: 10000, mustBeInteger: false },
  { key: 'signalLostAfterMs', min: 5000, max: 300000, mustBeInteger: false },
  { key: 'stationaryAfterMs', min: 30000, max: 1800000, mustBeInteger: false },
  { key: 'maxClockSkewMs', min: 1000, max: 3600000, mustBeInteger: false },
  { key: 'maxDurationMs', min: 3600000, max: 86400000, mustBeInteger: false },
  { key: 'shortTripWarnM', min: 0, max: 5000, mustBeInteger: false },
  { key: 'maxAbsLatitudeDeg', min: 60, max: 85, mustBeInteger: false },
];

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

// Validates an untrusted configuration. Every field must be present, finite and inside its range.
// Returns a new object, so the caller's object is never changed.
export function validateMeasurementConfig(input: unknown): MeasurementResult<MeasurementConfig> {
  if (typeof input !== 'object' || input === null || Array.isArray(input)) {
    return { ok: false, code: 'invalid_config' };
  }

  const source = input as Record<string, unknown>;
  const config: MeasurementConfig = { ...DEFAULT_MEASUREMENT_CONFIG };
  for (const range of CONFIG_RANGES) {
    const value = source[range.key];
    if (!isFiniteNumber(value)) {
      return { ok: false, code: 'invalid_config' };
    }
    if (value < range.min || value > range.max) {
      return { ok: false, code: 'invalid_config' };
    }
    if (range.mustBeInteger && !Number.isInteger(value)) {
      return { ok: false, code: 'invalid_config' };
    }
    config[range.key] = value;
  }

  return { ok: true, value: config };
}
