/**
 * Pure branding & header specification helpers shared across Clock-In
 * authenticated screens and unit tests.
 */

export const HEADER_BRANDING_SPEC = {
  symbolSizePx: 32,
  orgLogoMaxWidthPx: 150,
  orgLogoMaxHeightPx: 52,
  avatarSizePx: 36,
  minHeaderHeightPx: 70,
  backgroundColor: "#FFFFFF",
  inputDefaultBorder: "#E2E8F0",
  inputFocusBorder: "#2563EB",
  inputFocusGlow: "rgba(37, 99, 235, 0.12)",
  inputBorderRadiusPx: 14,
} as const;

export interface OrgBrandingPayload {
  org_id: string | null;
  org_name: string;
  logo_url: string | null;
  logo_version: string | null;
  has_logo: boolean;
  is_super_admin?: boolean;
}

export function isProtectedOrgLogoPath(rawLogoUrl: string | null | undefined): boolean {
  if (!rawLogoUrl) return false;
  return rawLogoUrl.includes("/organisations/") && rawLogoUrl.includes("/logo");
}

export function resolveBrandingAssetUrl(
  rawLogoUrl: string | null | undefined,
  apiBase: string
): string | null {
  if (!rawLogoUrl) return null;
  if (/^https?:\/\//i.test(rawLogoUrl)) return rawLogoUrl;
  const origin = apiBase.replace(/\/api\/?$/, "");
  return `${origin}${rawLogoUrl.startsWith("/") ? rawLogoUrl : `/${rawLogoUrl}`}`;
}

export function resolveBrandingDisplayMode(input: {
  isPlatformSuperAdmin: boolean;
  signedUri: string | null;
  failed: boolean;
  orgName: string;
}): "super_admin_platform" | "org_logo" | "org_name_fallback" | "empty" {
  if (input.isPlatformSuperAdmin) return "super_admin_platform";
  if (input.signedUri && !input.failed) return "org_logo";
  if (input.orgName.trim().length > 0) return "org_name_fallback";
  return "empty";
}
