// Design tokens for Clock-iN. Keys match the "color" block of /app/design_guidelines.json,
// plus attendance-status tokens. Light + dark, with an in-app override (Profile → Appearance).
import { useMemo, useSyncExternalStore } from "react";
import { Appearance, ImageStyle, StyleSheet, TextStyle, useColorScheme, ViewStyle } from "react-native";

export type ColorScheme = "light" | "dark";

const light = {
  surface: "#FAFBF9",
  onSurface: "#0F2942",
  surfaceSecondary: "#FFFFFF",
  onSurfaceSecondary: "#0F2942",
  surfaceTertiary: "#F1F4F2",
  onSurfaceTertiary: "#3A4E63",
  surfaceInverse: "#0F2942",
  onSurfaceInverse: "#FFFFFF",
  muted: "#6B7C8F",

  brand: "#1D8A56",
  onBrand: "#FFFFFF",
  brandPrimary: "#1D8A56",
  onBrandPrimary: "#FFFFFF",
  brandSecondary: "#16804E",
  onBrandSecondary: "#FFFFFF",
  brandTertiary: "#E7F6EE",
  onBrandTertiary: "#0F4C2E",

  saffron: "#E88C43",
  saffronSoft: "#FDF1E6",
  onSaffronSoft: "#8F4A14",

  success: "#1D8A56",
  onSuccess: "#FFFFFF",
  warning: "#E88C43",
  onWarning: "#FFFFFF",
  error: "#DC3545",
  onError: "#FFFFFF",
  info: "#2563EB",
  onInfo: "#FFFFFF",

  border: "#E2E8E4",
  borderStrong: "#CBD5E1",
  divider: "#EAEFEA",

  // attendance calendar
  present: "#1D8A56",
  late: "#E88C43",
  wfh: "#0D9488",
  absent: "#DC3545",
  holiday: "#9333EA",
  leave: "#2563EB",
  // soft fills for badges
  successSoft: "#E7F6EE",
  warningSoft: "#FDF1E6",
  errorSoft: "#FDECEC",
  infoSoft: "#E8F1FF",
  backdrop: "rgba(15,41,66,0.42)",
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
  brandTertiary: "#123C27",
  onBrandTertiary: "#D8F3DC",

  saffron: "#F39C52",
  saffronSoft: "#362211",
  onSaffronSoft: "#F8C291",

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
export const radius = { sm: 6, md: 12, lg: 20, pill: 999 };
export const font = {
  regular: "Geist-Regular",
  medium: "Geist-Medium",
  semibold: "Geist-SemiBold",
  bold: "Geist-Bold",
};
export const THEME_KEY = "theme_pref";
