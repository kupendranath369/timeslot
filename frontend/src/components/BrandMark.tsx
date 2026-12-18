import { StyleSheet, Text, useWindowDimensions, View } from "react-native";
import Svg, { Defs, LinearGradient, Path, Stop } from "react-native-svg";

import { aquaPalette, font, useTheme } from "@/src/theme";

/**
 * Signature C-shaped Clock-In vector logo inspired by the Aqua Crystal references.
 */
export function ClockInLogo({
  size = 38,
  showWordmark = true,
  wordmarkSize = 22,
}: {
  size?: number;
  showWordmark?: boolean;
  wordmarkSize?: number;
}) {
  const { colors } = useTheme();
  return (
    <View style={styles.logoRow}>
      <Svg width={size} height={size} viewBox="0 0 40 40" accessibilityLabel="Clock-In logo">
        <Defs>
          <LinearGradient id="ciRing" x1="0" y1="0" x2="1" y2="1">
            <Stop offset="0%" stopColor="#3B82F6" />
            <Stop offset="100%" stopColor={aquaPalette.crystalBlue} />
          </LinearGradient>
        </Defs>
        <Path
          d="M 31.8 11.2 A 14.5 14.5 0 1 0 32.2 28.4"
          fill="none"
          stroke="url(#ciRing)"
          strokeWidth="5.2"
          strokeLinecap="round"
        />
        <Path
          d="M 20 11.5 V 20 L 26.8 23.2"
          fill="none"
          stroke={aquaPalette.crystalBlue}
          strokeWidth="3.2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </Svg>
      {showWordmark && (
        <Text
          style={{
            fontFamily: font.bold,
            fontSize: wordmarkSize,
            letterSpacing: -0.5,
            color: colors.onSurface,
          }}
        >
          Clock-In
        </Text>
      )}
    </View>
  );
}

/**
 * Subtle translucent aqua & crystal-blue header wave anchored in the upper-right corner.
 * Scales smoothly on desktop/tablet while staying compact on mobile, and is always non-interactive.
 */
export function AquaWave({ width, height }: { width?: number; height?: number }) {
  const { scheme } = useTheme();
  const { width: winW } = useWindowDimensions();
  const isDesktop = winW >= 1024;
  const isTablet = winW >= 768 && winW < 1024;

  const w = width ?? (isDesktop ? 440 : isTablet ? 310 : 225);
  const h = height ?? (isDesktop ? 138 : isTablet ? 104 : 86);
  const op1 = scheme === "dark" ? 0.2 : 0.42;
  const op2 = scheme === "dark" ? 0.16 : 0.32;

  return (
    <View pointerEvents="none" style={[styles.waveWrap, { width: w, height: h }]}>
      <Svg width={w} height={h} viewBox="0 0 240 92" preserveAspectRatio="none">
        <Defs>
          <LinearGradient id="aquaRibbonA" x1="0" y1="0.2" x2="1" y2="0.8">
            <Stop offset="0%" stopColor="#6EE7D8" stopOpacity={0} />
            <Stop offset="45%" stopColor="#7DE8DD" stopOpacity={op1} />
            <Stop offset="100%" stopColor="#3B82F6" stopOpacity={op1 + 0.12} />
          </LinearGradient>
          <LinearGradient id="aquaRibbonB" x1="0.1" y1="1" x2="1" y2="0">
            <Stop offset="0%" stopColor="#A5F3FC" stopOpacity={0} />
            <Stop offset="50%" stopColor="#38BDF8" stopOpacity={op2} />
            <Stop offset="100%" stopColor={aquaPalette.crystalBlue} stopOpacity={op2 + 0.14} />
          </LinearGradient>
        </Defs>
        <Path
          d="M 10 68 C 58 24, 118 82, 178 44 C 204 28, 224 14, 240 6 L 240 44 C 210 62, 162 84, 110 64 C 66 47, 36 62, 10 68 Z"
          fill="url(#aquaRibbonA)"
        />
        <Path
          d="M 48 84 C 96 42, 148 68, 206 24 C 222 12, 232 6, 240 2 L 240 30 C 206 52, 152 78, 96 70 C 74 67, 60 76, 48 84 Z"
          fill="url(#aquaRibbonB)"
        />
      </Svg>
    </View>
  );
}

const styles = StyleSheet.create({
  logoRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
  },
  waveWrap: {
    position: "absolute",
    top: 0,
    right: 0,
    overflow: "hidden",
    zIndex: 0,
  },
});
