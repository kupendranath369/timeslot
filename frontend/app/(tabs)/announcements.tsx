import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { AquaWave, ClockInLogo } from "@/src/components/BrandMark";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { Button, Card, EmptyState, Field, Skeleton, StatusBadge, T } from "@/src/components/ui";
import { fmtDate } from "@/src/format";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export default function AnnouncementsScreen() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const toast = useToast();

  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const canPost = user?.role === "hr_admin" || user?.role === "org_admin" || user?.role === "hod" || user?.role === "principal";

  const annsQ = useQuery({
    queryKey: ["announcements"],
    queryFn: () => api<any[]>("/announcements"),
  });

  const post = useMutation({
    mutationFn: () =>
      api(user?.role === "hod" ? "/hod/announcements" : "/announcements", {
        method: "POST",
        body: user?.role === "hod" ? { title, body } : { title, body, tag: "Notice" },
      }),
    onSuccess: () => {
      setTitle("");
      setBody("");
      qc.invalidateQueries({ queryKey: ["announcements"] });
      toast("Announcement published");
    },
    onError: (e: any) => toast(e.message ?? "Could not post announcement", "error"),
  });

  const items = annsQ.data ?? [];

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="announcements-screen">
      <View style={[styles.header, { paddingTop: insets.top + spacing.sm, borderBottomColor: colors.divider, position: "relative", overflow: "hidden" }]}>
        <AquaWave width={210} height={82} />
        <View style={{ flex: 1, gap: 4, zIndex: 2 }}>
          <ClockInLogo size={26} wordmarkSize={16} />
          <T variant="title">Announcements</T>
        </View>
        <View style={{ zIndex: 2 }}>
          <NotificationBell />
        </View>
      </View>

      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 720,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl refreshing={annsQ.isRefetching} onRefresh={() => { annsQ.refetch(); }} />
        }
      >
        {canPost && (
          <Card style={{ gap: spacing.sm, borderWidth: 1, borderColor: colors.border }}>
            <T variant="h3">Post New Announcement</T>
            <Field label="Title" value={title} onChangeText={setTitle} placeholder="e.g. Semester Exam Schedule" />
            <Field label="Message" value={body} onChangeText={setBody} placeholder="Write the announcement details..." multiline />
            <Button
              small
              title="Publish Announcement"
              icon="megaphone-outline"
              disabled={!title.trim() || !body.trim()}
              loading={post.isPending}
              onPress={() => post.mutate()}
            />
          </Card>
        )}

        {annsQ.isLoading ? (
          <View style={{ gap: spacing.sm }}>
            <Skeleton h={96} r={radius.md} />
            <Skeleton h={96} r={radius.md} />
          </View>
        ) : items.length === 0 ? (
          <EmptyState icon="megaphone-outline" title="No announcements yet" subtitle="Organisation notices and updates will appear here." />
        ) : (
          <View style={{ gap: spacing.md }}>
            {items.map((a) => (
              <Card key={a.id} style={{ gap: 8, backgroundColor: colors.infoPanel, borderColor: colors.border }}>
                <View style={styles.rowBetween}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 10, flex: 1 }}>
                    <View style={[styles.iconPill, { backgroundColor: colors.attendancePanel }]}>
                      <Ionicons name="megaphone-outline" size={18} color={colors.brandPrimary} />
                    </View>
                    <T variant="h3" style={{ flex: 1 }}>{a.title}</T>
                  </View>
                  {!!a.tag && <StatusBadge status={a.tag} />}
                </View>
                <T variant="body" color="onSurfaceTertiary">{a.body}</T>
                <T variant="caption" color="muted">
                  {a.posted_by ? `By ${a.posted_by} · ` : ""}
                  {fmtDate(a.created_at)}
                </T>
              </Card>
            ))}
          </View>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: "row", alignItems: "center", paddingHorizontal: spacing.lg, paddingBottom: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth },
  rowBetween: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  iconPill: { width: 32, height: 32, borderRadius: 16, alignItems: "center", justifyContent: "center" },
});
