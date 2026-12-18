// Fixed-size accuracy histogram for the median accuracy of accepted fixes (GPS-03).
// Buckets are 5 m wide: 0-5, 5-10, ..., 45-50 m, plus one overflow bucket for 50 m and above.
// The histogram always has ACCURACY_BUCKET_COUNT counters, so memory does not grow with the route.

export const ACCURACY_BUCKET_WIDTH_M = 5;
export const ACCURACY_BUCKET_COUNT = 11;

export function createAccuracyHistogram(): number[] {
  const histogram: number[] = [];
  for (let index = 0; index < ACCURACY_BUCKET_COUNT; index += 1) {
    histogram.push(0);
  }
  return histogram;
}

export function copyAccuracyHistogram(histogram: number[]): number[] {
  const copy: number[] = [];
  for (let index = 0; index < ACCURACY_BUCKET_COUNT; index += 1) {
    copy.push(histogram[index]);
  }
  return copy;
}

// Returns a new histogram with one more fix in the bucket of accuracyM. The input is not changed.
export function addAccuracyToHistogram(histogram: number[], accuracyM: number): number[] {
  const copy = copyAccuracyHistogram(histogram);
  let bucket = Math.floor(accuracyM / ACCURACY_BUCKET_WIDTH_M);
  if (bucket >= ACCURACY_BUCKET_COUNT) {
    bucket = ACCURACY_BUCKET_COUNT - 1;
  }
  copy[bucket] += 1;
  return copy;
}

// Index of the bucket that contains the median, or -1 when the histogram is empty.
// The result has bucket resolution (5 m): it does not give an exact median.
export function medianBucketIndex(histogram: number[]): number {
  let total = 0;
  for (let index = 0; index < ACCURACY_BUCKET_COUNT; index += 1) {
    total += histogram[index];
  }
  if (total === 0) {
    return -1;
  }

  const targetRank = Math.ceil(total / 2);
  let cumulative = 0;
  for (let index = 0; index < ACCURACY_BUCKET_COUNT; index += 1) {
    cumulative += histogram[index];
    if (cumulative >= targetRank) {
      return index;
    }
  }
  return ACCURACY_BUCKET_COUNT - 1;
}
