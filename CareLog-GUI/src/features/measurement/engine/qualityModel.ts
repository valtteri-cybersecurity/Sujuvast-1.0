// Deterministic quality classes of a measurement (GPS-03, document 03 chapter 4).
// The input and output contain only counters, durations and reason codes. No coordinates.
// A measurement result never accepts a customer visit, working time or travel compensation by itself.

export type MeasurementQuality = 'good' | 'degraded' | 'incomplete';

export type QualityReason =
  | 'interrupted'
  | 'max_duration'
  | 'too_few_points'
  | 'gaps'
  | 'gap_ratio'
  | 'rejected_ratio'
  | 'low_accuracy'
  | 'clock_skew'
  | 'clock_coverage_lost'
  | 'coverage_lost'
  | 'uncertain_motion'
  | 'short_trip';

export const MIN_ACCEPTED_FOR_QUALITY = 2;
export const MAX_GAP_TIME_RATIO = 0.05;
export const MAX_REJECTED_RATIO = 0.2;
// Median accuracy bucket from 25 m upwards (accuracyHistogram.ts, 5 m buckets).
export const LOW_ACCURACY_BUCKET = 5;

export interface QualityInput {
  uncertainMotion: boolean;
  acceptedCount: number;
  rejectedRatio: number;
  interruptionCount: number;
  durationMs: number;
  maxDurationMs: number;
  gapCount: number;
  gapDurationMs: number;
  clockSkewCount: number;
  // A clock-unreliable observation was rejected under another counter (backwards wall clock).
  clockFaultSeen: boolean;
  // Unreliable clock observations lasted so long that coverage cannot be confirmed (GPS-03-V-R2).
  clockCoverageLost: boolean;
  // Two unobserved intervals followed each other without a covered step between them (GPS-03 M3).
  coverageLost: boolean;
  medianBucket: number;
  distanceM: number;
  shortTripWarnM: number;
}

export interface QualityResult {
  quality: MeasurementQuality;
  reasons: QualityReason[];
}

function hasReason(reasons: QualityReason[], reason: QualityReason): boolean {
  for (const item of reasons) {
    if (item === reason) {
      return true;
    }
  }
  return false;
}

// Lists every reason that applies. The class is incomplete if any incomplete reason applies,
// otherwise degraded if any degraded reason applies, otherwise good.
// short_trip is only a hint for the user and does not change the class.
export function classifyQuality(input: QualityInput): QualityResult {
  const reasons: QualityReason[] = [];

  if (input.interruptionCount > 0) {
    reasons.push('interrupted');
  }
  if (input.durationMs >= input.maxDurationMs) {
    reasons.push('max_duration');
  }
  if (input.acceptedCount < MIN_ACCEPTED_FOR_QUALITY) {
    reasons.push('too_few_points');
  }
  if (input.gapCount > 0) {
    reasons.push('gaps');
  }
  if (input.durationMs > 0 && input.gapDurationMs / input.durationMs > MAX_GAP_TIME_RATIO) {
    reasons.push('gap_ratio');
  }
  if (input.rejectedRatio > MAX_REJECTED_RATIO) {
    reasons.push('rejected_ratio');
  }
  if (input.medianBucket >= LOW_ACCURACY_BUCKET) {
    reasons.push('low_accuracy');
  }
  if (input.uncertainMotion) {
    reasons.push('uncertain_motion');
  }
  if (input.clockSkewCount > 0 || input.clockFaultSeen) {
    reasons.push('clock_skew');
  }
  if (input.clockCoverageLost) {
    reasons.push('clock_coverage_lost');
  }
  if (input.coverageLost) {
    reasons.push('coverage_lost');
  }
  if (input.acceptedCount >= MIN_ACCEPTED_FOR_QUALITY && input.distanceM < input.shortTripWarnM) {
    reasons.push('short_trip');
  }

  const incomplete =
    hasReason(reasons, 'interrupted') ||
    hasReason(reasons, 'max_duration') ||
    hasReason(reasons, 'too_few_points') ||
    hasReason(reasons, 'clock_coverage_lost') ||
    hasReason(reasons, 'coverage_lost');
  if (incomplete) {
    return { quality: 'incomplete', reasons };
  }

  const degraded =
    hasReason(reasons, 'gaps') ||
    hasReason(reasons, 'gap_ratio') ||
    hasReason(reasons, 'rejected_ratio') ||
    hasReason(reasons, 'low_accuracy') ||
    hasReason(reasons, 'uncertain_motion') ||
    hasReason(reasons, 'clock_skew');
  if (degraded) {
    return { quality: 'degraded', reasons };
  }

  return { quality: 'good', reasons };
}
