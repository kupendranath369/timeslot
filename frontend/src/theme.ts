// Design tokens for Time Mark. Keys match the "color" block of /app/design_guidelines.json,
// plus attendance-status tokens. Light + dark, with an in-app override (Profile → Appearance).
import { useMemo, useSyncExternalStore } from "react";
import { Appearance, StyleSheet, useColorScheme } from "react-native";

export type ColorScheme = "light" | "dark";

const light = {
  surface: "#FFFFFF",
  onSurface: "#1C1C1E",
  surfaceSecondary: "#F2F2F7",
  onSurfaceSecondary: "#1C1C1E",
  surfaceTertiary: "#E5E5EA",
  onSurfaceTertiary: "#3A3A3C",
  surfaceInverse: "#1C1C1E",
  onSurfaceInverse: "#FFFFFF",
  muted: "#8E8E93",

  brand: "#1B4332",
  onBrand: "#FFFFFF",
  brandPrimary: "#1B4332",
  onBrandPrimary: "#FFFFFF",
  brandSecondary: "#40916C",
  onBrandSecondary: "#FFFFFF",
  brandTertiary: "#D8F3DC",
  onBrandTertiary: "#081C15",

  success: "#34C759",
  onSuccess: "#FFFFFF",
  warning: "#FF9500",
  onWarning: "#FFFFFF",
  error: "#FF3B30",
  onError: "#FFFFFF",
  info: "#007AFF",
  onInfo: "#FFFFFF",

  border: "#C6C6C8",
  borderStrong: "#8E8E93",
  divider: "#E5E5EA",

  // attendance calendar
  present: "#34C759",
  late: "#FF9500",
  wfh: "#007AFF",
  absent: "#FF3B30",
  holiday: "#C7C7CC",
  leave: "#40916C",
  // soft fills for badges
  successSoft: "#E3F7E8",
  warningSoft: "#FFF1DC",
  errorSoft: "#FFE5E3",
  infoSoft: "#E0EEFF",
  backdrop: "rgba(0,0,0,0.4)",
};

export type ThemeColors = typeof light;

const dark: ThemeColors = {
  surface: "#000000",
  onSurface: "#F2F2F7",
  surfaceSecondary: "#1C1C1E",
  onSurfaceSecondary: "#FFFFFF",
  surfaceTertiary: "#2C2C2E",
  onSurfaceTertiary: "#EBEBF5",
  surfaceInverse: "#F2F2F7",
  onSurfaceInverse: "#1C1C1E",
  muted: "#98989D",

  brand: "#2D6A4F",
  onBrand: "#FFFFFF",
  brandPrimary: "#2D6A4F",
  onBrandPrimary: "#FFFFFF",
  brandSecondary: "#52B788",
  onBrandSecondary: "#000000",
  brandTertiary: "#1B4332",
  onBrandTertiary: "#D8F3DC",

  success: "#32D74B",
  onSuccess: "#000000",
  warning: "#FF9F0A",
  onWarning: "#000000",
  error: "#FF453A",
  onError: "#000000",
  info: "#0A84FF",
  onInfo: "#FFFFFF",

  border: "#38383A",
  borderStrong: "#636366",
  divider: "#38383A",

  present: "#32D74B",
  late: "#FF9F0A",
  wfh: "#0A84FF",
  absent: "#FF453A",
  holiday: "#48484A",
  leave: "#52B788",
  successSoft: "#0F2E17",
  warningSoft: "#33240A",
  errorSoft: "#3A1412",
  infoSoft: "#0B2340",
  backdrop: "rgba(0,0,0,0.6)",
};

export const defaultScheme = "light" satisfies ColorScheme;

export const themes: { light: ThemeColors; dark: ThemeColors } = { light, dark };

// In-app override. null = follow device.
let preference: ColorScheme | null = null;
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

export function makeStyles<T extends StyleSheet.NamedStyles<T> | StyleSheet.NamedStyles<any>>(
  factory: (colors: ThemeColors) => T & StyleSheet.NamedStyles<any>,
): () => T {
  return function useStyles(): T {
    const { colors } = useTheme();
    return useMemo(() => StyleSheet.create(factory(colors)), [colors]);
  };
}

export const spacing = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32, xxxl: 48 };
export const radius = { sm: 6, md: 12, lg: 20, pill: 999 };
export const font = {
  regular: "Geist-Regular",
  medium: "Geist-Medium",
  semibold: "Geist-SemiBold",
  bold: "Geist-Bold",
};
export const THEME_KEY = "theme_pref";
