import { describe, expect, it } from 'vitest';
import {
  DEFAULT_MEASUREMENT_CONFIG,
  type MeasurementConfig,
  validateMeasurementConfig,
} from '../../../src/features/measurement/engine/measurementConfig';

// Documented ranges of the GPS-03 configuration. Written out here on purpose,
// so a silent change of a range in the source code makes these tests fail.
interface ExpectedRange {
  key: keyof MeasurementConfig;
  min: number;
  max: number;
}

const EXPECTED_RANGES: ExpectedRange[] = [
  { key: 'maxAccuracyM', min: 10, max: 200 },
  { key: 'minMoveM', min: 2, max: 50 },
  { key: 'accuracyFactor', min: 0.5, max: 3.0 },
  { key: 'maxSpeedMps', min: 20, max: 100 },
  { key: 'maxConsecutiveOutliers', min: 2, max: 50 },
  { key: 'minIntervalMs', min: 0, max: 10000 },
  { key: 'maxGapMs', min: 5000, max: 600000 },
  { key: 'gapMinDistanceM', min: 20, max: 2000 },
  { key: 'maxSegmentLengthM', min: 200, max: 10000 },
  { key: 'signalLostAfterMs', min: 5000, max: 300000 },
  { key: 'stationaryAfterMs', min: 30000, max: 1800000 },
  { key: 'maxClockSkewMs', min: 1000, max: 3600000 },
  { key: 'maxDurationMs', min: 3600000, max: 86400000 },
  { key: 'shortTripWarnM', min: 0, max: 5000 },
  { key: 'maxAbsLatitudeDeg', min: 60, max: 85 },
];

const INVALID_CONFIG_JSON = '{"ok":false,"code":"invalid_config"}';

function withValue(key: string, value: unknown): Record<string, unknown> {
  const config: Record<string, unknown> = { ...DEFAULT_MEASUREMENT_CONFIG };
  config[key] = value;
  return config;
}

function isAccepted(input: unknown): boolean {
  return validateMeasurementConfig(input).ok;
}

describe('measurement config validation', () => {
  it('accepts the defaults and returns a new object with the same values', () => {
    const result = validateMeasurementConfig(DEFAULT_MEASUREMENT_CONFIG);
    expect(result.ok).toBe(true);
    if (!result.ok) {
      return;
    }
    expect(result.value).toEqual(DEFAULT_MEASUREMENT_CONFIG);
    expect(result.value).not.toBe(DEFAULT_MEASUREMENT_CONFIG);
  });

  it('every default lies inside its documented range', () => {
    for (const range of EXPECTED_RANGES) {
      const value = DEFAULT_MEASUREMENT_CONFIG[range.key];
      expect(value).toBeGreaterThanOrEqual(range.min);
      expect(value).toBeLessThanOrEqual(range.max);
    }
  });

  it('accepts each bound at its minimum and maximum', () => {
    for (const range of EXPECTED_RANGES) {
      expect(isAccepted(withValue(range.key, range.min))).toBe(true);
      expect(isAccepted(withValue(range.key, range.max))).toBe(true);
    }
  });

  it('rejects each bound below its minimum and above its maximum', () => {
    for (const range of EXPECTED_RANGES) {
      expect(isAccepted(withValue(range.key, range.min - 1))).toBe(false);
      expect(isAccepted(withValue(range.key, range.max + 1))).toBe(false);
      const stepOutside = (range.max - range.min) * 1e-6;
      expect(isAccepted(withValue(range.key, range.min - stepOutside))).toBe(false);
      expect(isAccepted(withValue(range.key, range.max + stepOutside))).toBe(false);
    }
  });

  it('rejects non-finite and non-number values for every key', () => {
    const badValues: unknown[] = [NaN, Infinity, -Infinity, '50', null, undefined, true, {}, [5]];
    for (const range of EXPECTED_RANGES) {
      for (const value of badValues) {
        expect(isAccepted(withValue(range.key, value))).toBe(false);
      }
    }
  });

  it('rejects a configuration with a missing key', () => {
    for (const range of EXPECTED_RANGES) {
      const config: Record<string, unknown> = { ...DEFAULT_MEASUREMENT_CONFIG };
      delete config[range.key];
      expect(isAccepted(config)).toBe(false);
    }
  });

  it('rejects a non-integer maxConsecutiveOutliers', () => {
    expect(isAccepted(withValue('maxConsecutiveOutliers', 5.5))).toBe(false);
    expect(isAccepted(withValue('maxConsecutiveOutliers', 2.000001))).toBe(false);
  });

  it('rejects arrays, null and other non-object input', () => {
    const inputs: unknown[] = [[], [DEFAULT_MEASUREMENT_CONFIG], null, undefined, 'config', 42, true];
    for (const input of inputs) {
      expect(JSON.stringify(validateMeasurementConfig(input))).toBe(INVALID_CONFIG_JSON);
    }
  });

  it('error result contains only the error code and no coordinate-like values', () => {
    const outOfRange = withValue('maxAbsLatitudeDeg', 91.123456);
    outOfRange.latitudeDeg = 60.654321;
    expect(JSON.stringify(validateMeasurementConfig(outOfRange))).toBe(INVALID_CONFIG_JSON);
    expect(JSON.stringify(validateMeasurementConfig(withValue('minMoveM', 20.987654e3)))).toBe(INVALID_CONFIG_JSON);
  });

  it('drops unknown keys and does not change the caller object', () => {
    const input = withValue('maxSpeedMps', 30);
    input.latitudeDeg = 60.654321;
    const before = JSON.stringify(input);
    const result = validateMeasurementConfig(input);
    expect(result.ok).toBe(true);
    if (!result.ok) {
      return;
    }
    expect(result.value.maxSpeedMps).toBe(30);
    expect(Object.keys(result.value).sort()).toEqual(Object.keys(DEFAULT_MEASUREMENT_CONFIG).sort());
    expect(JSON.stringify(input)).toBe(before);
  });
});
