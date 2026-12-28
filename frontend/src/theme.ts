// Clock-In — Official Aqua Crystal Refined Design System Tokens
// Matches design-reference/palette.json, design-reference/ClockInTheme.ts, and all 6 reference sheets.
import { useMemo, useSyncExternalStore } from "react";
import { Appearance, ImageStyle, Platform, StyleSheet, TextStyle, useColorScheme, useWindowDimensions, ViewStyle } from "react-native";

export type ColorScheme = "light" | "dark";

export const aquaPalette = {
  crystalBlue: "#2563EB",
  crystalBlueDark: "#1D4ED8",
  aquaMint: "#DDF8F5",
  mintGreen: "#D1FAE5",
  glacierBlue: "#EAF5FF",
  softLavender: "#EDE9FE",
  softAmber: "#FEF3C7",
  midnightNavy: "#0F172A",
  jadeGreen: "#059669",
  jadeGreenDark: "#047857",
  deepTeal: "#0F766E",
  pearlWhite: "#F8FAFC",
  pureWhite: "#FFFFFF",
  slateGrey: "#64748B",
  softBorder: "#E2E8F0",
  coralRed: "#DC2626",
  amber: "#F59E0B",
  purple: "#7C3AED",
} as const;

export const clockInTheme = {
  background: aquaPalette.pearlWhite,
  text: aquaPalette.midnightNavy,
  primaryAction: aquaPalette.crystalBlue,
  onPrimaryAction: aquaPalette.pureWhite,
  attendancePanel: aquaPalette.aquaMint,
  infoPanel: aquaPalette.glacierBlue,
  successAccent: aquaPalette.jadeGreen,
  successText: aquaPalette.midnightNavy,
} as const;

const light = {
  surface: aquaPalette.pearlWhite,
  onSurface: aquaPalette.midnightNavy,
  surfaceSecondary: aquaPalette.pureWhite,
  onSurfaceSecondary: aquaPalette.midnightNavy,
  surfaceTertiary: aquaPalette.glacierBlue,
  onSurfaceTertiary: aquaPalette.midnightNavy,
  surfaceInverse: aquaPalette.midnightNavy,
  onSurfaceInverse: aquaPalette.pearlWhite,
  muted: aquaPalette.slateGrey,

  brand: aquaPalette.crystalBlue,
  onBrand: aquaPalette.pureWhite,
  brandPrimary: aquaPalette.crystalBlue,
  onBrandPrimary: aquaPalette.pureWhite,
  brandSecondary: aquaPalette.crystalBlueDark,
  onBrandSecondary: aquaPalette.pureWhite,
  brandTertiary: aquaPalette.aquaMint,
  onBrandTertiary: aquaPalette.midnightNavy,

  attendancePanel: aquaPalette.aquaMint,
  infoPanel: aquaPalette.glacierBlue,
  mintPanel: aquaPalette.mintGreen,
  lavenderPanel: aquaPalette.softLavender,
  amberPanel: aquaPalette.softAmber,
  punchOutTeal: aquaPalette.deepTeal,

  saffron: aquaPalette.amber,
  saffronSoft: aquaPalette.softAmber,
  onSaffronSoft: "#92400E",

  success: aquaPalette.jadeGreen,
  successText: aquaPalette.jadeGreenDark,
  onSuccess: aquaPalette.pureWhite,
  warning: aquaPalette.amber,
  onWarning: aquaPalette.pureWhite,
  error: aquaPalette.coralRed,
  onError: aquaPalette.pureWhite,
  info: aquaPalette.crystalBlue,
  onInfo: aquaPalette.pureWhite,
  purple: aquaPalette.purple,
  purpleSoft: aquaPalette.softLavender,

  border: aquaPalette.softBorder,
  borderStrong: "#CBD5E1",
  divider: aquaPalette.softBorder,

  // attendance calendar
  present: aquaPalette.jadeGreen,
  late: aquaPalette.amber,
  wfh: aquaPalette.crystalBlue,
  absent: aquaPalette.coralRed,
  holiday: aquaPalette.purple,
  leave: aquaPalette.amber,

  // soft fills for badges & surfaces
  successSoft: aquaPalette.mintGreen,
  warningSoft: aquaPalette.softAmber,
  errorSoft: "#FEE2E2",
  infoSoft: aquaPalette.glacierBlue,
  backdrop: "rgba(15, 23, 42, 0.42)",
};

export type ThemeColors = Record<keyof typeof light, string>;

const dark: ThemeColors = {
  surface: "#0B162C",
  onSurface: "#F1F5F9",
  surfaceSecondary: "#122240",
  onSurfaceSecondary: "#FFFFFF",
  surfaceTertiary: "#192E54",
  onSurfaceTertiary: "#E2E8F0",
  surfaceInverse: "#FAFCFF",
  onSurfaceInverse: "#0F172A",
  muted: "#94A3B8",

  brand: "#4F7BFF",
  onBrand: "#FFFFFF",
  brandPrimary: "#3B6BF2",
  onBrandPrimary: "#FFFFFF",
  brandSecondary: "#60A5FA",
  onBrandSecondary: "#0B162C",
  brandTertiary: "#103A3A",
  onBrandTertiary: "#A7F3D0",

  attendancePanel: "#10323E",
  infoPanel: "#14294D",
  mintPanel: "#0F342A",
  lavenderPanel: "#281D4B",
  amberPanel: "#3B2A0C",
  punchOutTeal: "#0D9488",

  saffron: "#F59E0B",
  saffronSoft: "#3B2608",
  onSaffronSoft: "#FDE68A",

  success: "#10B981",
  successText: "#34D399",
  onSuccess: "#06281E",
  warning: "#F59E0B",
  onWarning: "#0B162C",
  error: "#F87171",
  onError: "#0B162C",
  info: "#60A5FA",
  onInfo: "#0B162C",
  purple: "#A78BFA",
  purpleSoft: "#2E1A5C",

  border: "#223659",
  borderStrong: "#334E7B",
  divider: "#1E3152",

  present: "#10B981",
  late: "#F59E0B",
  wfh: "#60A5FA",
  absent: "#F87171",
  holiday: "#A78BFA",
  leave: "#A78BFA",

  successSoft: "#0E362D",
  warningSoft: "#3B2608",
  errorSoft: "#3F151A",
  infoSoft: "#14294D",
  backdrop: "rgba(5, 11, 24, 0.68)",
};

export const defaultScheme = "light" satisfies ColorScheme;

export const themes: { light: ThemeColors; dark: ThemeColors } = { light, dark };

// Default to bright Aqua Crystal light theme unless user explicitly chooses dark
let preference: ColorScheme | null = "light";
const listeners = new Set<() => void>();

export function setColorScheme(scheme: ColorScheme | null) {
  preference = scheme;
  listeners.forEach((l) => l());
  try {
    Appearance.setColorScheme?.(scheme ?? "unspecified");
  } catch {
    // react-native-web has no setColorScheme
  }
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
}

export function useThemePreference(): ColorScheme | null {
  return useSyncExternalStore(subscribe, () => preference, () => preference);
}

export function useTheme(): { scheme: ColorScheme; colors: ThemeColors } {
  const system = useColorScheme();
  const pref = useThemePreference();
  const scheme: ColorScheme = pref ?? (system === "dark" ? "dark" : "light");
  return { scheme, colors: themes[scheme] };
}

export function useBreakpoint() {
  const { width, height } = useWindowDimensions();
  return {
    width,
    height,
    isMobile: width < 768,
    isTablet: width >= 768 && width < 1100,
    isDesktop: width >= 1100,
  };
}

type NamedStyleMap = Record<string, ViewStyle | TextStyle | ImageStyle>;

export function makeStyles<T extends NamedStyleMap>(
  factory: (colors: ThemeColors) => T,
): () => T {
  return function useStyles(): T {
    const { colors } = useTheme();
    return useMemo(() => StyleSheet.create(factory(colors)), [colors]);
  };
}

export const spacing = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32, xxxl: 48 };
export const radius = { sm: 8, md: 12, lg: 16, xl: 20, pill: 999 };
export const shadows = {
  card: Platform.select<ViewStyle>({
    web: { boxShadow: "0 2px 10px rgba(16, 35, 72, 0.04)" } as any,
    default: {
      shadowColor: "#102348",
      shadowOpacity: 0.05,
      shadowRadius: 8,
      shadowOffset: { width: 0, height: 2 },
      elevation: 1,
    },
  })!,
  elevated: Platform.select<ViewStyle>({
    web: { boxShadow: "0 8px 28px rgba(16, 35, 72, 0.10)" } as any,
    default: {
      shadowColor: "#102348",
      shadowOpacity: 0.1,
      shadowRadius: 16,
      shadowOffset: { width: 0, height: 6 },
      elevation: 4,
    },
  })!,
};
export const font = {
  regular: "Geist-Regular",
  medium: "Geist-Medium",
  semibold: "Geist-SemiBold",
  bold: "Geist-Bold",
};

export const serifFont = Platform.select({
  web: '"Times New Roman", Times, Georgia, serif',
  ios: "Times New Roman",
  android: "serif",
  default: "serif",
}) as string;
export const THEME_KEY = "theme_pref";
