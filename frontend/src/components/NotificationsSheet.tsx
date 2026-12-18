import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Pressable, StyleSheet, View } from "react-native";

import { api } from "@/src/api";
import { Button, Sheet, T } from "@/src/components/ui";
import { fmtShort } from "@/src/format";
import { radius, spacing, useTheme } from "@/src/theme";

export function NotificationBell() {
  const { colors } = useTheme();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);

  const q = useQuery({
    queryKey: ["notifications"],
    queryFn: () => api<{ unread_count: number; items: any[] }>("/notifications"),
    refetchInterval: 30000,
  });

  const markRead = useMutation({
    mutationFn: (id: string) => api(`/notifications/${id}/read`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const markAll = useMutation({
    mutationFn: () => api("/notifications/read-all", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const unread = q.data?.unread_count ?? 0;
  const items = q.data?.items ?? [];

  return (
    <>
      <Pressable
        onPress={() => {
          setOpen(true);
          q.refetch();
        }}
        testID="notifications-bell-btn"
        style={[styles.bellBtn, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
      >
        <Ionicons name="notifications-outline" size={20} color={colors.onSurface} />
        {unread > 0 && (
          <View style={[styles.badge, { backgroundColor: colors.brandPrimary }]}>
            <T variant="caption" color="#FFFFFF" style={{ fontSize: 10, lineHeight: 12 }}>
              {unread > 9 ? "9+" : unread}
            </T>
          </View>
        )}
      </Pressable>

      <Sheet
        visible={open}
        onClose={() => setOpen(false)}
        title={`Notifications${unread ? ` (${unread} unread)` : ""}`}
        testID="notifications-sheet"
        footer={
          unread > 0 ? (
            <Button
              title="Mark All as Read"
              small
              variant="secondary"
              loading={markAll.isPending}
              onPress={() => markAll.mutate()}
            />
          ) : undefined
        }
      >
        {items.length === 0 ? (
          <T variant="body" color="muted">
            No notifications yet. Leave updates, approvals, and announcements will appear here.
          </T>
        ) : (
          <View style={{ gap: spacing.sm }}>
            {items.map((n) => (
              <Pressable
                key={n.id}
                onPress={() => !n.read && markRead.mutate(n.id)}
                style={[
                  styles.item,
                  {
                    backgroundColor: n.read ? colors.surfaceSecondary : colors.infoPanel,
                    borderColor: n.read ? colors.border : colors.brandPrimary,
                  },
                ]}
              >
                <View style={{ flexDirection: "row", justifyContent: "space-between", gap: 8 }}>
                  <T variant="bodyMedium" style={{ flex: 1 }}>
                    {n.title}
                  </T>
                  <T variant="caption" color="muted">
                    {fmtShort(n.created_at)}
                  </T>
                </View>
                <T variant="caption" color="onSurfaceTertiary">
                  {n.body}
                </T>
              </Pressable>
            ))}
          </View>
        )}
      </Sheet>
    </>
  );
}

const styles = StyleSheet.create({
  bellBtn: {
    width: 40,
    height: 40,
    borderRadius: 20,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  badge: {
    position: "absolute",
    top: -2,
    right: -2,
    minWidth: 18,
    height: 18,
    borderRadius: 9,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 4,
  },
  item: {
    padding: spacing.md,
    borderRadius: radius.md,
    borderWidth: StyleSheet.hairlineWidth,
    gap: 4,
  },
});
