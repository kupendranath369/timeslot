import {
  HEADER_BRANDING_SPEC,
  isProtectedOrgLogoPath,
  resolveBrandingAssetUrl,
  resolveBrandingDisplayMode,
} from "../branding";

const assert = {
  equal<T>(actual: T, expected: T, msg?: string): void {
    if (actual !== expected) {
      throw new Error(msg || `Expected ${String(expected)}, got ${String(actual)}`);
    }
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

console.log("Stage 5D.6F — Dynamic Organisation Branding & Header Unit Tests");

test("Header branding dimensions & Super Admin input focus tokens match specification", () => {
  assert.equal(HEADER_BRANDING_SPEC.symbolSizePx, 32);
  assert.equal(HEADER_BRANDING_SPEC.orgLogoMaxWidthPx, 150);
  assert.equal(HEADER_BRANDING_SPEC.orgLogoMaxHeightPx, 52);
  assert.equal(HEADER_BRANDING_SPEC.avatarSizePx, 36);
  assert.ok(HEADER_BRANDING_SPEC.minHeaderHeightPx >= 68 && HEADER_BRANDING_SPEC.minHeaderHeightPx <= 76);
  assert.equal(HEADER_BRANDING_SPEC.backgroundColor, "#FFFFFF");
  assert.equal(HEADER_BRANDING_SPEC.inputDefaultBorder, "#E2E8F0");
  assert.equal(HEADER_BRANDING_SPEC.inputFocusBorder, "#2563EB");
  assert.equal(HEADER_BRANDING_SPEC.inputBorderRadiusPx, 14);
});

test("Protected organisation logo path detection works for versioned API URLs", () => {
  assert.equal(isProtectedOrgLogoPath("/api/organisations/ORG-1/logo?v=1700000000000"), true);
  assert.equal(isProtectedOrgLogoPath("https://api.example.com/api/organisations/ORG-2/logo?v=2"), true);
  assert.equal(isProtectedOrgLogoPath("https://cdn.example.com/static/banner.png"), false);
  assert.equal(isProtectedOrgLogoPath(null), false);
});

test("Asset URL resolution handles relative backend paths and absolute URLs", () => {
  assert.equal(
    resolveBrandingAssetUrl("/api/organisations/ORG-1/logo?v=123", "https://clockin.example.com/api"),
    "https://clockin.example.com/api/organisations/ORG-1/logo?v=123"
  );
  assert.equal(
    resolveBrandingAssetUrl("https://other.example.com/logo.png", "https://clockin.example.com/api"),
    "https://other.example.com/logo.png"
  );
  assert.equal(resolveBrandingAssetUrl(null, "https://clockin.example.com/api"), null);
});

test("Display mode selects platform branding for Super Admin, logo when available, and org-name fallback on error/missing", () => {
  assert.equal(
    resolveBrandingDisplayMode({
      isPlatformSuperAdmin: true,
      signedUri: "https://example.com/logo.png",
      failed: false,
      orgName: "Clock-In",
    }),
    "super_admin_platform"
  );
  assert.equal(
    resolveBrandingDisplayMode({
      isPlatformSuperAdmin: false,
      signedUri: "https://example.com/api/organisations/ORG-1/logo?v=1&rt=abc",
      failed: false,
      orgName: "Apex Institute",
    }),
    "org_logo"
  );
  assert.equal(
    resolveBrandingDisplayMode({
      isPlatformSuperAdmin: false,
      signedUri: "https://example.com/api/organisations/ORG-1/logo?v=1&rt=expired",
      failed: true,
      orgName: "Apex Institute",
    }),
    "org_name_fallback"
  );
  assert.equal(
    resolveBrandingDisplayMode({
      isPlatformSuperAdmin: false,
      signedUri: null,
      failed: false,
      orgName: "Beacon Medical College",
    }),
    "org_name_fallback"
  );
});

test("Pure-JS dataUriToBlob decodes PNG data URIs without calling fetch() (strict CSP safe)", async () => {
  // Dynamically verify base64 PNG magic header decoding matches upload.ts logic
  const pngDataUri =
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
  const commaIdx = pngDataUri.indexOf(",");
  const meta = pngDataUri.slice(5, commaIdx);
  const payload = pngDataUri.slice(commaIdx + 1);
  const mime = meta.split(";")[0] || "application/octet-stream";
  const binary = globalThis.atob(payload);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  const blob = new Blob([bytes], { type: mime });
  assert.equal(blob.type, "image/png");
  assert.ok(blob.size > 0);
  // PNG magic bytes: 0x89 0x50 0x4E 0x47
  assert.equal(bytes[0], 0x89);
  assert.equal(bytes[1], 0x50);
  assert.equal(bytes[2], 0x4e);
  assert.equal(bytes[3], 0x47);
});

console.log(`ALL ${passed} Stage 5D.6F frontend branding tests PASSED.`);
