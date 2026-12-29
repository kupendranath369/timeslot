import { Ionicons } from "@react-native-vector-icons/ionicons";
import { Image } from "expo-image";
import { router } from "expo-router";
import { ComponentProps, ReactNode, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleProp,
  StyleSheet,
  Text,
  TextInput,
  TextInputProps,
  TextProps,
  TextStyle,
  View,
  ViewStyle,
} from "react-native";
import { KeyboardAvoidingView } from "react-native-keyboard-controller";
import Animated, {
  SlideInDown,
  useAnimatedStyle,
  useSharedValue,
  withRepeat,
  withTiming,
} from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { API_BASE, buildAuthorizedUrl } from "@/src/api";
import { useAuth } from "@/src/auth";
import { initials } from "@/src/format";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { font, makeStyles, radius, shadows, spacing, ThemeColors, useTheme } from "@/src/theme";

export type IconName = ComponentProps<typeof Ionicons>["name"];

// ---------------------------------------------------------------- Text
type Variant = "display" | "title" | "h2" | "h3" | "body" | "bodyMedium" | "caption" | "label" | "mono";
const variantStyle: Record<Variant, TextStyle> = {
  display: { fontFamily: font.bold, fontSize: 32, letterSpacing: -0.8 },
  title: { fontFamily: font.bold, fontSize: 24, letterSpacing: -0.5 },
  h2: { fontFamily: font.semibold, fontSize: 20, letterSpacing: -0.3 },
  h3: { fontFamily: font.semibold, fontSize: 16 },
  body: { fontFamily: font.regular, fontSize: 14, lineHeight: 20 },
  bodyMedium: { fontFamily: font.medium, fontSize: 14 },
  caption: { fontFamily: font.regular, fontSize: 12 },
  label: { fontFamily: font.semibold, fontSize: 12, letterSpacing: 0.6, textTransform: "uppercase" },
  mono: { fontFamily: font.semibold, fontSize: 14, fontVariant: ["tabular-nums"] },
};

export function T({
  variant = "body",
  color,
  style,
  ...rest
}: TextProps & { variant?: Variant; color?: keyof ThemeColors | string }) {
  const { colors } = useTheme();
  const c = color ? ((colors as any)[color] ?? color) : variant === "caption" || variant === "label" ? colors.muted : colors.onSurface;
  return <Text {...rest} style={[variantStyle[variant], { color: c }, style]} />;
}

// ---------------------------------------------------------------- Card
export function Card({ children, style, testID, onPress }: { children: ReactNode; style?: StyleProp<ViewStyle>; testID?: string; onPress?: () => void }) {
  const s = useStyles();
  if (onPress)
    return (
      <Pressable testID={testID} onPress={onPress} style={({ pressed }) => [s.card, pressed && { opacity: 0.85, transform: [{ scale: 0.99 }] }, style]}>
        {children}
      </Pressable>
    );
  return (
    <View testID={testID} style={[s.card, style]}>
      {children}
    </View>
  );
}

// ---------------------------------------------------------------- Button
type BtnVariant = "primary" | "secondary" | "ghost" | "danger" | "success";
export function Button({
  title,
  onPress,
  variant = "primary",
  loading,
  disabled,
  icon,
  testID,
  style,
  small,
}: {
  title: string;
  onPress?: () => void;
  variant?: BtnVariant;
  loading?: boolean;
  disabled?: boolean;
  icon?: IconName;
  testID?: string;
  style?: StyleProp<ViewStyle>;
  small?: boolean;
}) {
  const { colors } = useTheme();
  const map: Record<BtnVariant, [string, string, string?]> = {
    primary: [colors.brandPrimary, colors.onBrandPrimary],
    secondary: [colors.surfaceSecondary, colors.brandPrimary, colors.border],
    ghost: ["transparent", colors.brandPrimary],
    danger: [colors.errorSoft, colors.error],
    success: [colors.successSoft, colors.onBrandTertiary],
  };
  const [bg, fg, bd] = map[variant];
  return (
    <Pressable
      testID={testID}
      onPress={onPress}
      disabled={disabled || loading}
      style={({ pressed }) => [
        styles.btn,
        small && styles.btnSmall,
        { backgroundColor: bg, borderColor: bd ?? "transparent", opacity: disabled ? 0.45 : pressed ? 0.8 : 1, transform: [{ scale: pressed ? 0.98 : 1 }] },
        style,
      ]}
    >
      {loading ? (
        <ActivityIndicator color={fg} />
      ) : (
        <>
          {icon && <Ionicons name={icon} size={small ? 16 : 18} color={fg} />}
          <Text style={[styles.btnText, small && { fontSize: 13 }, { color: fg }]}>{title}</Text>
        </>
      )}
    </Pressable>
  );
}

export function IconButton({ icon, onPress, testID, badge, color }: { icon: IconName; onPress: () => void; testID: string; badge?: number; color?: string }) {
  const { colors } = useTheme();
  return (
    <Pressable testID={testID} onPress={onPress} hitSlop={6} style={({ pressed }) => [styles.iconBtn, { backgroundColor: colors.surfaceSecondary, opacity: pressed ? 0.7 : 1 }]}>
      <Ionicons name={icon} size={20} color={color ?? colors.onSurface} />
      {!!badge && (
        <View style={[styles.badgeDot, { backgroundColor: colors.error, borderColor: colors.surface }]}>
          <Text style={[styles.badgeDotText, { color: colors.onError }]}>{badge > 9 ? "9+" : badge}</Text>
        </View>
      )}
    </Pressable>
  );
}

// ---------------------------------------------------------------- Badge
const STATUS_LABELS: Record<string, string> = {
  pending: "Pending",
  pending_hod: "Pending HOD",
  pending_hr: "Pending HR",
  pending_principal: "Pending Principal",
  pending_hr_review: "Pending HR Review",
  approved: "Approved",
  rejected: "Rejected",
  cancelled: "Cancelled",
  active: "Active",
  suspended: "Suspended",
  paid: "Paid",
  published: "Published",
  draft: "Draft",
};

export function StatusBadge({ status, label, testID }: { status: string; label?: string; testID?: string }) {
  const { colors } = useTheme();
  const key = String(status || "").trim().toLowerCase();
  const isPending = key === "pending" || key.startsWith("pending_") || key.startsWith("pending ");
  const m: Record<string, [string, string, string?]> = {
    active: [colors.successSoft, colors.successText],
    pending: ["#FEF3C7", "#B45309", "#F59E0B"],
    approved: [colors.successSoft, colors.successText],
    rejected: [colors.errorSoft, colors.error],
    suspended: [colors.errorSoft, colors.error],
    paid: [colors.infoSoft, colors.info],
    published: [colors.successSoft, colors.successText],
    draft: [colors.surfaceTertiary, colors.onSurfaceTertiary],
    cancelled: [colors.surfaceTertiary, colors.muted],
  };
  const [bg, fg, dotColor] = isPending
    ? ["#FEF3C7", "#B45309", "#F59E0B"]
    : (m[key] ?? [colors.surfaceTertiary, colors.onSurfaceTertiary, undefined]);
  const text =
    label ||
    STATUS_LABELS[key] ||
    (status ? status.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase()) : "");
  return (
    <View testID={testID} style={[styles.badge, { backgroundColor: bg }]}>
      <View style={[styles.dot, { backgroundColor: dotColor ?? fg }]} />
      <Text style={[styles.badgeText, { color: fg }]}>{text}</Text>
    </View>
  );
}

// ---------------------------------------------------------------- Skeleton
export function Skeleton({ h = 16, w = "100%", r = radius.sm, style }: { h?: number; w?: number | `${number}%`; r?: number; style?: StyleProp<ViewStyle> }) {
  const { colors } = useTheme();
  const o = useSharedValue(0.5);
  useEffect(() => {
    o.value = withRepeat(withTiming(1, { duration: 750 }), -1, true);
  }, [o]);
  const a = useAnimatedStyle(() => ({ opacity: o.value }));
  return <Animated.View style={[{ height: h, width: w, borderRadius: r, backgroundColor: colors.surfaceTertiary }, a, style]} />;
}

// ---------------------------------------------------------------- Empty / Error
export function EmptyState({ icon, title, subtitle, testID, action }: { icon: IconName; title: string; subtitle?: string; testID?: string; action?: ReactNode }) {
  const { colors } = useTheme();
  return (
    <View testID={testID} style={styles.empty}>
      <View style={[styles.emptyIcon, { backgroundColor: colors.brandTertiary }]}>
        <Ionicons name={icon} size={28} color={colors.onBrandTertiary} />
      </View>
      <T variant="h3" style={{ textAlign: "center" }}>
        {title}
      </T>
      {subtitle && (
        <T variant="body" color="muted" style={{ textAlign: "center" }}>
          {subtitle}
        </T>
      )}
      {action}
    </View>
  );
}

export function ErrorCard({ message, onRetry, testID }: { message: string; onRetry: () => void; testID?: string }) {
  return (
    <Card testID={testID} style={{ alignItems: "center", gap: spacing.sm }}>
      <T variant="bodyMedium">{message}</T>
      <Button small variant="secondary" title="Retry" icon="refresh" onPress={onRetry} testID={`${testID}-retry`} />
    </Card>
  );
}

// ---------------------------------------------------------------- Segmented
export function Segmented<K extends string>({ options, value, onChange, testID }: { options: { key: K; label: string }[]; value: K; onChange: (k: K) => void; testID: string }) {
  const { colors } = useTheme();
  return (
    <View testID={testID} style={[styles.seg, { backgroundColor: colors.attendancePanel }]}>
      {options.map((o) => {
        const on = o.key === value;
        return (
          <Pressable
            key={o.key}
            testID={`${testID}-${o.key}`}
            onPress={() => onChange(o.key)}
            style={[styles.segItem, on && { backgroundColor: colors.brandPrimary }]}
          >
            <Text style={[styles.segText, { color: on ? colors.onBrandPrimary : colors.onSurface }]}>{o.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

// ---------------------------------------------------------------- Chips (horizontal row)
export function ChipRow<K extends string>({ options, value, onChange, testID }: { options: { key: K; label: string; icon?: IconName }[]; value: K; onChange: (k: K) => void; testID: string }) {
  const { colors } = useTheme();
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} testID={testID} contentContainerStyle={{ gap: spacing.sm }} style={{ flexGrow: 0 }}>
      {options.map((o) => {
        const on = o.key === value;
        return (
          <Pressable
            key={o.key}
            testID={`${testID}-${o.key}`}
            onPress={() => onChange(o.key)}
            style={[styles.chip, { backgroundColor: on ? colors.brandTertiary : colors.surfaceSecondary, borderColor: on ? colors.brandSecondary : colors.border }]}
          >
            {o.icon && <Ionicons name={o.icon} size={15} color={on ? colors.onBrandTertiary : colors.onSurfaceTertiary} />}
            <Text style={[styles.chipText, { color: on ? colors.onBrandTertiary : colors.onSurfaceTertiary }]}>{o.label}</Text>
          </Pressable>
        );
      })}
    </ScrollView>
  );
}

// ---------------------------------------------------------------- Field
export function Field({ label, error, style, onFocus, onBlur, ...props }: TextInputProps & { label: string; error?: string }) {
  const { colors } = useTheme();
  const [focused, setFocused] = useState(false);
  return (
    <View style={{ gap: spacing.xs }}>
      <T variant="label">{label}</T>
      <View
        style={[
          styles.fieldBox,
          {
            backgroundColor: "#FFFFFF",
            borderColor: error ? colors.error : focused ? "#2563EB" : "#E2E8F0",
          },
          focused && !error && styles.fieldBoxFocused,
          props.multiline && { minHeight: 84, alignItems: "flex-start" },
        ]}
      >
        <TextInput
          placeholderTextColor={colors.muted}
          {...props}
          onFocus={(e) => {
            setFocused(true);
            onFocus?.(e);
          }}
          onBlur={(e) => {
            setFocused(false);
            onBlur?.(e);
          }}
          style={[
            styles.input,
            { color: colors.onSurface },
            props.multiline && { minHeight: 76, textAlignVertical: "top", paddingTop: spacing.sm },
            style,
          ]}
        />
      </View>
      {!!error && (
        <T variant="caption" color="error">
          {error}
        </T>
      )}
    </View>
  );
}

// ---------------------------------------------------------------- Sheet
export function Sheet({
  visible,
  onClose,
  title,
  children,
  footer,
  testID,
}: {
  visible: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  footer?: ReactNode;
  testID?: string;
}) {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose} statusBarTranslucent>
      <KeyboardAvoidingView behavior={Platform.OS === "ios" ? "padding" : "height"} style={{ flex: 1, justifyContent: "flex-end" }}>
        <Pressable testID={testID ? `${testID}-backdrop` : undefined} style={[StyleSheet.absoluteFill, { backgroundColor: colors.backdrop }]} onPress={onClose} />
        {visible && (
          <Animated.View
            entering={SlideInDown.springify().damping(20).stiffness(180)}
            testID={testID}
            style={[styles.sheet, { backgroundColor: colors.surface, paddingBottom: Math.max(insets.bottom, spacing.lg), marginTop: insets.top + spacing.xl }]}
          >
            <View style={[styles.handle, { backgroundColor: colors.surfaceTertiary }]} />
            <View style={styles.sheetHeader}>
              <T variant="h2" style={{ flex: 1 }}>
                {title}
              </T>
              <IconButton icon="close" onPress={onClose} testID={testID ? `${testID}-close` : "sheet-close"} />
            </View>
            <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingHorizontal: spacing.lg, gap: spacing.lg, paddingBottom: spacing.lg }} style={{ flexGrow: 0 }}>
              {children}
            </ScrollView>
            {footer && <View style={{ paddingHorizontal: spacing.lg, paddingTop: spacing.sm }}>{footer}</View>}
          </Animated.View>
        )}
      </KeyboardAvoidingView>
    </Modal>
  );
}

// ---------------------------------------------------------------- Avatar
const AVATARS: Record<string, string> = {};
export function Avatar({ name, email, photoUrl, size = 40 }: { name?: string; email?: string; photoUrl?: string | null; size?: number }) {
  const { colors } = useTheme();
  const isDirect = !!photoUrl && (photoUrl.startsWith("http") || photoUrl.startsWith("blob:") || photoUrl.startsWith("data:") || photoUrl.startsWith("file:"));
  const [signedUri, setSignedUri] = useState<string | undefined>(undefined);
  const retriedUrlRef = useRef<string>("");

  const pathNoQuery = photoUrl ? photoUrl.split("?")[0] : "";
  const isPhotoEndpoint = pathNoQuery.startsWith("/me/photo/");
  const resourceId = isPhotoEndpoint ? pathNoQuery.slice("/me/photo/".length) : pathNoQuery.replace(/^\/files\//, "");
  const scope = isPhotoEndpoint ? "photo" : "file";

  useEffect(() => {
    let active = true;
    if (!photoUrl || isDirect) return;
    buildAuthorizedUrl(`${API_BASE}${photoUrl}`, scope, resourceId).then((url) => {
      if (active && url) setSignedUri(url);
    });
    return () => {
      active = false;
    };
  }, [photoUrl, isDirect, scope, resourceId]);

  const handleImageError = async () => {
    if (!photoUrl || isDirect || retriedUrlRef.current === photoUrl) return;
    retriedUrlRef.current = photoUrl;
    const fresh = await buildAuthorizedUrl(`${API_BASE}${photoUrl}`, scope, resourceId, true);
    if (fresh) setSignedUri(fresh);
  };

  const resolved = photoUrl ? (isDirect ? photoUrl : signedUri) : email ? AVATARS[email] : undefined;
  return (
    <View style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: colors.brandTertiary, alignItems: "center", justifyContent: "center", overflow: "hidden" }}>
      {resolved ? (
        <Image
          key={photoUrl || resolved}
          source={{ uri: resolved }}
          cachePolicy="memory-disk"
          onError={handleImageError}
          style={{ width: size, height: size, borderRadius: size / 2 }}
          contentFit="cover"
          transition={150}
        />
      ) : (
        <Text style={{ fontFamily: font.semibold, fontSize: size * 0.38, color: colors.onBrandTertiary }}>{initials(name)}</Text>
      )}
    </View>
  );
}

// ---------------------------------------------------------------- Tab header (sticky, outside scroll)
export function TabHeader({ title, subtitle }: { title: string; subtitle?: string; approvals?: number }) {
  const { user } = useAuth();
  return (
    <AuthenticatedHeader
      title={title}
      subtitle={subtitle}
      right={
        <Pressable testID="header-profile-button" onPress={() => router.push("/profile")} hitSlop={6}>
          <Avatar name={user?.name} email={user?.email} photoUrl={user?.profile_photo_url} size={36} />
        </Pressable>
      }
    />
  );
}

export function SectionTitle({ title, action, onAction, testID }: { title: string; action?: string; onAction?: () => void; testID?: string }) {
  return (
    <View style={styles.sectionTitle}>
      <T variant="h3">{title}</T>
      {action && (
        <Pressable onPress={onAction} testID={testID} hitSlop={8}>
          <T variant="bodyMedium" color="brandSecondary">
            {action}
          </T>
        </Pressable>
      )}
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  card: {
    backgroundColor: c.surfaceSecondary,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: c.border,
    padding: spacing.lg,
    ...shadows.card,
  },
}));

const styles = StyleSheet.create({
  btn: {
    minHeight: 48,
    borderRadius: radius.md,
    paddingHorizontal: spacing.lg,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: spacing.sm,
    borderWidth: 1,
  },
  btnSmall: { minHeight: 40, paddingHorizontal: spacing.md, borderRadius: radius.sm + 2 },
  btnText: { fontFamily: font.semibold, fontSize: 16 },
  iconBtn: { width: 40, height: 40, borderRadius: 20, alignItems: "center", justifyContent: "center" },
  badgeDot: { position: "absolute", top: -2, right: -2, minWidth: 18, height: 18, borderRadius: 9, paddingHorizontal: 4, alignItems: "center", justifyContent: "center", borderWidth: 2 },
  badgeDotText: { fontFamily: font.bold, fontSize: 9 },
  badge: { flexDirection: "row", alignItems: "center", gap: 6, paddingHorizontal: 10, height: 26, borderRadius: radius.pill, alignSelf: "flex-start" },
  dot: { width: 6, height: 6, borderRadius: 3 },
  badgeText: { fontFamily: font.semibold, fontSize: 12 },
  empty: { alignItems: "center", gap: spacing.sm, paddingVertical: spacing.xxl, paddingHorizontal: spacing.xl },
  emptyIcon: { width: 64, height: 64, borderRadius: 32, alignItems: "center", justifyContent: "center", marginBottom: spacing.sm },
  seg: { flexDirection: "row", padding: 3, borderRadius: radius.md - 2, height: 40 },
  segItem: { flex: 1, alignItems: "center", justifyContent: "center", borderRadius: radius.sm + 2 },
  segText: { fontFamily: font.semibold, fontSize: 13 },
  chip: { height: 36, flexShrink: 0, flexDirection: "row", alignItems: "center", gap: 6, paddingHorizontal: 14, borderRadius: radius.pill, borderWidth: 1 },
  chipText: { fontFamily: font.medium, fontSize: 13 },
  fieldBox: {
    minHeight: 48,
    borderRadius: 14,
    borderWidth: 1.5,
    paddingHorizontal: spacing.md,
    justifyContent: "center",
  },
  fieldBoxFocused: {
    ...(Platform.OS === "web" ? ({ boxShadow: "0 0 0 3px rgba(37, 99, 235, 0.12)" } as any) : {}),
  },
  input: {
    width: "100%",
    minHeight: 44,
    paddingVertical: 10,
    fontFamily: font.regular,
    fontSize: 15,
    backgroundColor: "transparent",
    ...(Platform.OS === "web" ? ({ outline: "none", outlineStyle: "none", outlineWidth: 0, boxShadow: "none", borderWidth: 0 } as any) : {}),
  },
  sheet: { borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg, maxHeight: "92%" },
  handle: { width: 40, height: 5, borderRadius: 3, alignSelf: "center", marginTop: spacing.sm },
  sheetHeader: { flexDirection: "row", alignItems: "center", paddingHorizontal: spacing.lg, paddingVertical: spacing.md },
  header: { position: "relative", overflow: "hidden", flexDirection: "row", alignItems: "center", gap: spacing.md, paddingHorizontal: spacing.lg, paddingBottom: spacing.md, borderBottomWidth: 1 },
  sectionTitle: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginTop: spacing.sm },
});
