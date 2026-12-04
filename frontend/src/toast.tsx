import { Ionicons } from "@react-native-vector-icons/ionicons";
import { createContext, ReactNode, useCallback, useContext, useRef, useState } from "react";
import { StyleSheet, Text, View } from "react-native";
import Animated, { FadeInUp, FadeOutUp } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { font, radius, spacing, useTheme } from "@/src/theme";

type ToastType = "success" | "error" | "info";
type Toast = { id: number; message: string; type: ToastType };

const ToastContext = createContext<(message: string, type?: ToastType) => void>(() => {});

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<Toast | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const insets = useSafeAreaInsets();
  const { colors } = useTheme();

  const show = useCallback((message: string, type: ToastType = "success") => {
    if (timer.current) clearTimeout(timer.current);
    setToast({ id: Date.now(), message, type });
    timer.current = setTimeout(() => setToast(null), 2800);
  }, []);

  const tint = toast?.type === "error" ? colors.error : toast?.type === "info" ? colors.info : colors.success;
  const icon = toast?.type === "error" ? "alert-circle" : toast?.type === "info" ? "information-circle" : "checkmark-circle";

  return (
    <ToastContext.Provider value={show}>
      {children}
      {toast && (
        <View style={[StyleSheet.absoluteFill, { paddingTop: insets.top + spacing.sm, pointerEvents: "none" }]}>
          <Animated.View
            key={toast.id}
            entering={FadeInUp.springify().damping(18)}
            exiting={FadeOutUp.duration(180)}
            testID="toast"
            style={[styles.toast, { backgroundColor: colors.surfaceInverse }]}
          >
            <Ionicons name={icon} size={20} color={tint} />
            <Text style={[styles.text, { color: colors.onSurfaceInverse }]} numberOfLines={3} testID="toast-message">
              {toast.message}
            </Text>
          </Animated.View>
        </View>
      )}
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);

const styles = StyleSheet.create({
  toast: {
    marginHorizontal: spacing.lg,
    alignSelf: "center",
    maxWidth: 480,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.md,
    borderRadius: radius.md,
    shadowColor: "#000",
    shadowOpacity: 0.18,
    shadowRadius: 16,
    shadowOffset: { width: 0, height: 6 },
    elevation: 6,
  },
  text: { fontFamily: font.medium, fontSize: 14, flexShrink: 1 },
});
