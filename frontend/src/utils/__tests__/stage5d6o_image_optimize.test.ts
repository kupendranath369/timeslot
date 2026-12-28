import {
  computeBoundedDimensions,
  inferImageMime,
  isUnsupportedExplicitMime,
  PROFILE_PHOTO_HARD_LIMIT_BYTES,
  PROFILE_PHOTO_MAX_DIMENSION,
  PROFILE_PHOTO_TARGET_BYTES,
} from "../image-optimize";

const assert = {
  equal<T>(actual: T, expected: T, msg?: string): void {
    if (actual !== expected) throw new Error(msg || `Expected ${String(expected)}, got ${String(actual)}`);
  },
  ok(cond: unknown, msg?: string): void {
    if (!cond) throw new Error(msg || "Assertion failed");
  },
};

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`  PASS: ${name}`);
}

console.log("Stage 5D.6O — Mobile Profile Photo Optimisation Unit Tests");

test("Constants match 1024px max dimension, 500KB target, and 3MB backend limit", () => {
  assert.equal(PROFILE_PHOTO_MAX_DIMENSION, 1024);
  assert.equal(PROFILE_PHOTO_TARGET_BYTES, 500 * 1024);
  assert.equal(PROFILE_PHOTO_HARD_LIMIT_BYTES, 3 * 1024 * 1024);
});

test("computeBoundedDimensions preserves aspect ratio for large landscape and portrait camera photos", () => {
  const land = computeBoundedDimensions(4000, 3000);
  assert.equal(land.width, 1024);
  assert.equal(land.height, 768);
  assert.equal(land.resized, true);

  const port = computeBoundedDimensions(3000, 4000);
  assert.equal(port.width, 768);
  assert.equal(port.height, 1024);
  assert.equal(port.resized, true);

  const small = computeBoundedDimensions(640, 480);
  assert.equal(small.width, 640);
  assert.equal(small.height, 480);
  assert.equal(small.resized, false);
});

test("inferImageMime handles Android empty file.type via filename extension and normalizes image/jpg", () => {
  assert.equal(inferImageMime("image/jpg", "photo.jpg"), "image/jpeg");
  assert.equal(inferImageMime("", "IMG_20261228.JPG"), "image/jpeg");
  assert.equal(inferImageMime("", "avatar.png"), "image/png");
  assert.equal(inferImageMime("", "pic.webp"), "image/webp");
  assert.equal(inferImageMime("", "IMG_001.HEIC"), "image/heic");
  assert.equal(inferImageMime("application/pdf", "doc.pdf"), "application/pdf");
});

test("isUnsupportedExplicitMime rejects non-image files while allowing image/* for canvas decoding", () => {
  assert.equal(isUnsupportedExplicitMime("application/pdf"), true);
  assert.equal(isUnsupportedExplicitMime("text/plain"), true);
  assert.equal(isUnsupportedExplicitMime("video/mp4"), true);
  assert.equal(isUnsupportedExplicitMime("image/jpeg"), false);
  assert.equal(isUnsupportedExplicitMime("image/png"), false);
  assert.equal(isUnsupportedExplicitMime("image/webp"), false);
  assert.equal(isUnsupportedExplicitMime("image/heic"), false);
  assert.equal(isUnsupportedExplicitMime(""), false);
});

console.log(`ALL ${passed} Stage 5D.6O mobile image optimisation tests PASSED.`);
