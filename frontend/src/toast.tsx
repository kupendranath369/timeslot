import { Ionicons } from "@react-native-vector-icons/ionicons";
import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { StyleSheet, Text, View } from "react-native";
import Animated, { FadeInUp, FadeOutUp } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { font, radius, spacing, useTheme } from "@/src/theme";

type ToastType = "success" | "error" | "info";
type Toast = { id: number; message: string; type: ToastType };

const ToastContext = createContext<(message: string, type?: ToastType) => void>(() => {});
const ToastVisibleContext = createContext<boolean>(false);

const TOAST_DURATION_MS = 2800;
const DEDUPE_WINDOW_MS = 3500;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<Toast | null>(null);
  const queueRef = useRef<Toast[]>([]);
  const activeRef = useRef<Toast | null>(null);
  const lastShownRef = useRef<{ message: string; at: number } | null>(null);
  const insets = useSafeAreaInsets();
  const { colors } = useTheme();

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => {
      const next = queueRef.current.shift() ?? null;
      activeRef.current = next;
      setToast(next);
    }, TOAST_DURATION_MS);
    return () => clearTimeout(t);
  }, [toast]);

  const show = useCallback((message: string, type: ToastType = "success") => {
    const normalized = String(message || "").trim();
    if (!normalized) return;
    const now = Date.now();
    // Prevent duplicate welcome/status toasts within short window
    if (
      lastShownRef.current &&
      lastShownRef.current.message === normalized &&
      now - lastShownRef.current.at < DEDUPE_WINDOW_MS
    ) {
      return;
    }
    if (
      activeRef.current?.message === normalized ||
      queueRef.current.some((t) => t.message === normalized)
    ) {
      return;
    }
    lastShownRef.current = { message: normalized, at: now };
    const item: Toast = { id: now + Math.floor(Math.random() * 1000), message: normalized, type };
    if (!activeRef.current) {
      activeRef.current = item;
      setToast(item);
    } else {
      queueRef.current.push(item);
    }
  }, []);

  const tint = toast?.type === "error" ? colors.error : toast?.type === "info" ? colors.info : colors.success;
  const icon = toast?.type === "error" ? "alert-circle" : toast?.type === "info" ? "information-circle" : "checkmark-circle";

  return (
    <ToastContext.Provider value={show}>
      <ToastVisibleContext.Provider value={toast !== null}>
        {children}
        {toast && (
          <View
            style={[
              StyleSheet.absoluteFill,
              { paddingTop: Math.max(insets.top, spacing.xs) + spacing.sm, zIndex: 1100, pointerEvents: "none" },
            ]}
          >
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
      </ToastVisibleContext.Provider>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);
export const useToastVisible = () => useContext(ToastVisibleContext);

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
