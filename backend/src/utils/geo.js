/**
 * Haversine distance between two GPS coordinates in meters.
 */
function haversineDistanceMeters(lat1, lng1, lat2, lng2) {
  const toRad = (deg) => (deg * Math.PI) / 180;
  const R = 6371000; // Earth radius in meters
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos(toRad(lat1)) *
      Math.cos(toRad(lat2)) *
      Math.sin(dLng / 2) *
      Math.sin(dLng / 2);
  const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  return Math.round(R * c);
}

function checkGeofence(lat, lng, branch) {
  if (
    lat === null ||
    lat === undefined ||
    lng === null ||
    lng === undefined ||
    !branch
  ) {
    return { withinGeofence: true, distanceMeters: null };
  }
  const distanceMeters = haversineDistanceMeters(
    Number(lat),
    Number(lng),
    Number(branch.lat),
    Number(branch.lng)
  );
  const radius = Number(branch.geofenceRadiusMeters || 150);
  return {
    withinGeofence: distanceMeters <= radius,
    distanceMeters,
  };
}

module.exports = { haversineDistanceMeters, checkGeofence };
