/**
 * Stage 5D.6F — Dynamic Organisation Branding & Redesigned Authenticated Header.
 *
 * Specifications:
 * - White header background (#FFFFFF), subtle bottom border/shadow, ~68–76px bar height.
 * - Left: 32x32px original Clock-In brand symbol ONLY (wordmark removed on authenticated screens).
 * - Exact horizontal centre: logged-in user's organisation logo (max 150x52px, contain) or
 *   graceful organisation name fallback (never a broken image icon).
 * - Right: optional notifications/actions + 36x36px profile avatar.
 * - Strict org isolation: keyed by (user.id, user.org_id), authenticated via scoped ?rt= token,
 *   auto-refreshed on app foreground / tab visibility, and cleared on logout/account switch.
 */
import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Image } from "expo-image";
import { router } from "expo-router";
import { ReactNode, useEffect, useRef, useState } from "react";
import { AppState, Platform, Pressable, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, API_BASE, buildAuthorizedUrl } from "@/src/api";
import { useAuth } from "@/src/auth";
import { ClockInLogo } from "@/src/components/BrandMark";
import { font, spacing, useTheme } from "@/src/theme";

export type OrgBrandingData = {
  org_id: string | null;
  org_name: string;
  logo_url: string | null;
  logo_version: string | null;
  has_logo: boolean;
  is_super_admin: boolean;
};

export function resolveBackendAssetUrl(pathOrUrl: string): string {
  if (/^https?:\/\//i.test(pathOrUrl) || pathOrUrl.startsWith("data:") || pathOrUrl.startsWith("blob:")) {
    return pathOrUrl;
  }
  const backendOrigin = API_BASE.replace(/\/api\/?$/, "");
  if (pathOrUrl.startsWith("/")) return `${backendOrigin}${pathOrUrl}`;
  return `${backendOrigin}/${pathOrUrl}`;
}

export function useOrgBranding() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const userId = user?.id ?? null;
  const orgId = user?.org_id ?? null;

  const q = useQuery<OrgBrandingData>({
    queryKey: ["org-branding", userId, orgId],
    queryFn: () => api<OrgBrandingData>("/branding/me"),
    enabled: !!userId,
    staleTime: 60_000,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
  });

  // Automatically sync branding when app returns to foreground (native) or tab becomes visible (web)
  useEffect(() => {
    if (!userId) return;
    if (Platform.OS === "web" && typeof document !== "undefined") {
      const onVis = () => {
        if (document.visibilityState === "visible") {
          qc.invalidateQueries({ queryKey: ["org-branding", userId, orgId] });
        }
      };
      document.addEventListener("visibilitychange", onVis);
      return () => document.removeEventListener("visibilitychange", onVis);
    }
    const sub = AppState.addEventListener("change", (state) => {
      if (state === "active") {
        qc.invalidateQueries({ queryKey: ["org-branding", userId, orgId] });
      }
    });
    return () => sub.remove();
  }, [userId, orgId, qc]);

  return q;
}

export function OrgLogoMark({
  overrideOrgId,
  overrideOrgName,
  overrideLogoUrl,
  maxWidth = 150,
  maxHeight = 52,
  testID = "header-org-branding",
}: {
  overrideOrgId?: string | null;
  overrideOrgName?: string | null;
  overrideLogoUrl?: string | null;
  maxWidth?: number;
  maxHeight?: number;
  testID?: string;
}) {
  const { colors } = useTheme();
  const { user } = useAuth();
  const brandingQ = useOrgBranding();
  const data = brandingQ.data;

  const isOverride = overrideOrgId !== undefined || overrideOrgName !== undefined || overrideLogoUrl !== undefined;
  const orgId = isOverride ? (overrideOrgId ?? null) : (data?.org_id ?? user?.org_id ?? null);
  const orgName = isOverride ? (overrideOrgName || "Organisation") : (data?.org_name || (user?.role === "super_admin" ? "Clock-In" : ""));
  const rawLogoUrl = isOverride ? (overrideLogoUrl ?? null) : (data?.has_logo ? data?.logo_url : null);
  const isPlatformSuperAdmin = !isOverride && (data?.is_super_admin || (user?.role === "super_admin" && !user?.org_id));

  const fullUrl = rawLogoUrl ? resolveBackendAssetUrl(rawLogoUrl) : null;
  const isProtectedApiLogo = Boolean(rawLogoUrl && rawLogoUrl.includes("/organisations/") && rawLogoUrl.includes("/logo"));
  const resolveKey = `${orgId ?? ""}|${rawLogoUrl ?? ""}|${isPlatformSuperAdmin ? "sa" : "org"}`;

  const [resolved, setResolved] = useState<{ key: string; uri: string | null; failed: boolean }>({
    key: "",
    uri: null,
    failed: false,
  });
  const retriedKeyRef = useRef<string>("");

  useEffect(() => {
    if (!rawLogoUrl || !fullUrl || !orgId || isPlatformSuperAdmin || !isProtectedApiLogo) {
      return;
    }

    let active = true;
    buildAuthorizedUrl(fullUrl, "org_logo", orgId)
      .then((u) => {
        if (active) setResolved({ key: resolveKey, uri: u, failed: false });
      })
      .catch(() => {
        if (active) setResolved({ key: resolveKey, uri: null, failed: true });
      });

    return () => {
      active = false;
    };
  }, [rawLogoUrl, fullUrl, orgId, isPlatformSuperAdmin, isProtectedApiLogo, resolveKey]);

  const failed = resolved.key === resolveKey ? resolved.failed : false;
  const signedUri =
    !rawLogoUrl || !fullUrl || !orgId || isPlatformSuperAdmin
      ? null
      : isProtectedApiLogo
        ? resolved.key === resolveKey
          ? resolved.uri
          : null
        : fullUrl;

  async function handleImageError() {
    if (retriedKeyRef.current !== resolveKey && rawLogoUrl && fullUrl && orgId && isProtectedApiLogo) {
      retriedKeyRef.current = resolveKey;
      try {
        const fresh = await buildAuthorizedUrl(fullUrl, "org_logo", orgId, true);
        if (fresh) {
          setResolved({ key: resolveKey, uri: fresh, failed: false });
          return;
        }
      } catch {
        // Fall through to org name fallback
      }
    }
    setResolved({ key: resolveKey, uri: null, failed: true });
  }

  if (isPlatformSuperAdmin) {
    return (
      <View style={styles.centerInner} testID={testID}>
        <Text numberOfLines={1} style={[styles.orgNameText, { color: colors.onSurface }]}>
          Clock-In
        </Text>
      </View>
    );
  }

  if (signedUri && !failed) {
    return (
      <View style={[styles.centerInner, { maxWidth, maxHeight }]} testID={testID}>
        <Image
          source={{ uri: signedUri }}
          style={{ width: maxWidth, height: maxHeight }}
          contentFit="contain"
          transition={120}
          cachePolicy="memory-disk"
          onError={handleImageError}
          accessibilityLabel={`${orgName || "Organisation"} logo`}
          testID="header-org-logo-image"
        />
      </View>
    );
  }

  if (!orgName) {
    return <View style={styles.centerInner} testID={testID} />;
  }

  return (
    <View style={[styles.centerInner, { maxWidth: Math.max(maxWidth, 180) }]} testID={testID}>
      <Text
        numberOfLines={1}
        ellipsizeMode="tail"
        style={[styles.orgNameText, { color: colors.onSurface }]}
        testID="header-org-name-fallback"
      >
        {orgName}
      </Text>
    </View>
  );
}

export function AuthenticatedHeader({
  showBack = false,
  onBack,
  right,
  title,
  subtitle,
  maxWidth,
  testID = "authenticated-header",
}: {
  showBack?: boolean;
  onBack?: () => void;
  right?: ReactNode;
  title?: string;
  subtitle?: string;
  maxWidth?: number;
  testID?: string;
}) {
  const insets = useSafeAreaInsets();
  const { colors } = useTheme();

  return (
    <View
      testID={testID}
      style={[
        styles.wrapper,
        {
          paddingTop: insets.top,
          backgroundColor: "#FFFFFF",
          borderBottomColor: "#E2E8F0",
        },
      ]}
    >
      {/* Fixed-height 70px brand bar with exact horizontal center */}
      <View style={[styles.bar, maxWidth ? { maxWidth, alignSelf: "center", width: "100%" } : null]}>
        {/* Left: optional Back button + 32x32 Clock-In brand symbol ONLY (no wordmark) */}
        <View style={styles.sideLeft}>
          {showBack && (
            <Pressable
              testID="back-button"
              hitSlop={10}
              onPress={onBack ?? (() => (router.canGoBack() ? router.back() : router.replace("/(tabs)")))}
              style={[styles.backBtn, { backgroundColor: colors.surfaceSecondary, borderColor: "#E2E8F0" }]}
              accessibilityRole="button"
              accessibilityLabel="Go back"
            >
              <Ionicons name="chevron-back" size={18} color={colors.onSurface} />
            </Pressable>
          )}
          <View testID="header-clockin-symbol" accessibilityLabel="Clock-In">
            <ClockInLogo size={32} showWordmark={false} />
          </View>
        </View>

        {/* Exact horizontal centre: Organisation logo (max 150x52) or org name fallback */}
        <View style={styles.centerAbsolute} pointerEvents="none">
          <OrgLogoMark maxWidth={150} maxHeight={52} />
        </View>

        {/* Right: actions / notifications / 36x36 profile avatar */}
        <View style={styles.sideRight}>{right}</View>
      </View>

      {/* Optional screen title & subtitle cleanly below the 70px brand bar */}
      {(!!title || !!subtitle) && (
        <View style={[styles.titleStrip, maxWidth ? { maxWidth, alignSelf: "center", width: "100%" } : null]}>
          {!!title && (
            <Text
              numberOfLines={1}
              style={[styles.screenTitle, { color: colors.onSurface }]}
              testID="screen-title"
            >
              {title}
            </Text>
          )}
          {!!subtitle && (
            <Text numberOfLines={1} style={[styles.screenSubtitle, { color: colors.muted }]}>
              {subtitle}
            </Text>
          )}
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  wrapper: {
    borderBottomWidth: 1,
    shadowColor: "#0F172A",
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.04,
    shadowRadius: 8,
    elevation: 2,
    zIndex: 10,
  },
  bar: {
    height: 70,
    paddingHorizontal: spacing.lg,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    position: "relative",
  },
  sideLeft: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    zIndex: 2,
  },
  sideRight: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    zIndex: 2,
  },
  centerAbsolute: {
    position: "absolute",
    left: 64,
    right: 64,
    top: 0,
    bottom: 0,
    alignItems: "center",
    justifyContent: "center",
    zIndex: 1,
  },
  centerInner: {
    alignItems: "center",
    justifyContent: "center",
  },
  orgNameText: {
    fontFamily: font.semibold,
    fontSize: 16,
    letterSpacing: -0.2,
    textAlign: "center",
  },
  backBtn: {
    width: 34,
    height: 34,
    borderRadius: 17,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  titleStrip: {
    paddingHorizontal: spacing.lg,
    paddingBottom: spacing.sm + 2,
    gap: 2,
  },
  screenTitle: {
    fontFamily: font.bold,
    fontSize: 20,
    letterSpacing: -0.3,
  },
  screenSubtitle: {
    fontFamily: font.regular,
    fontSize: 13,
  },
});
