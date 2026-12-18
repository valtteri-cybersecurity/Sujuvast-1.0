// Constants and documented limits of the distance engine (GPS-02).
// These values are fixed. They are not user settings and not sent anywhere.

// WGS84 ellipsoid parameters.
export const WGS84_SEMI_MAJOR_AXIS_M = 6378137.0;
export const WGS84_INVERSE_FLATTENING = 298.257223563;

// Supported domain. Outside it the engine returns an error and never a distance.
// Latitudes above 85 degrees are rejected because the cosine of the mean latitude
// becomes small near the pole and the local approximation is no longer checked there.
export const MAX_ABS_LATITUDE_DEG = 85;

// Largest distance between two points accepted by one pair calculation.
// A longer jump is treated as an invalid input (for example a teleport in GPS data).
// Long routes are measured as a sequence of short segments.
export const MAX_PAIR_DISTANCE_M = 100000;

// Accuracy of the local WGS84 approximation against an independent Vincenty reference.
// These are upper bounds. The reference fixture covers only some bearings and latitudes
// (mostly north-south routes and a few east-west and diagonal cases), so the bounds are
// not a proof for every geometry.
//   distance up to 1 km, |latitude| up to 85 deg:     relative error <= 1e-5
//   distance up to 10 km, |latitude| up to 85 deg:    relative error <= 2e-5
//   distance up to 100 km, |latitude| up to 70 deg:   relative error <= 1e-4
//   distance up to 100 km, |latitude| up to 85 deg:   relative error <= 2e-3
// Errors grow with distance and with latitude. Measurement segments of up to a few
// kilometres keep the error far below 1 m.
