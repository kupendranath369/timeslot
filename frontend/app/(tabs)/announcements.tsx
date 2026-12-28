import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useEffect, useMemo, useState } from "react";
import { Modal, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { Button, Card, ChipRow, EmptyState, Field, Skeleton } from "@/src/components/ui";
import { serifFont, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import { storage } from "@/src/utils/storage";

type AnnFilter = "all" | "important" | "department" | "event";

function classifyAnnouncement(a: any): { key: AnnFilter; label: string; bg: string; fg: string; icon: string } {
  const tag = String(a?.tag ?? a?.category ?? "").toLowerCase();
  if (tag.includes("important") || tag.includes("urgent") || tag.includes("alert")) {
    return { key: "important", label: a.tag || "Important", bg: "#FEF3C7", fg: "#B45309", icon: "alert-circle-outline" };
  }
  if (tag.includes("event")) {
    return { key: "event", label: a.tag || "Event", bg: "#E9E5FF", fg: "#6D28D9", icon: "sparkles-outline" };
  }
  if (tag.includes("dept") || tag.includes("department") || a?.department) {
    return { key: "department", label: a.tag || "Department", bg: "#DDF8EF", fg: "#047857", icon: "people-outline" };
  }
  return { key: "all", label: a.tag || "Notice", bg: "#DDF0FF", fg: "#1D4ED8", icon: "megaphone-outline" };
}

export default function AnnouncementsScreen() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const toast = useToast();

  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [filter, setFilter] = useState<AnnFilter>("all");
  const [selectedAnn, setSelectedAnn] = useState<any | null>(null);
  const [readIds, setReadIds] = useState<string[]>([]);
  const readKey = `clockin_read_anns_${user?.id ?? "anon"}`;

  const canPost =
    user?.role === "hr_admin" ||
    user?.role === "org_admin" ||
    user?.role === "hod" ||
    user?.role === "principal";

  useEffect(() => {
    storage.getItem<string>(readKey, "[]").then((raw) => {
      try {
        const parsed = JSON.parse(raw || "[]");
        if (Array.isArray(parsed)) setReadIds(parsed);
      } catch {
        setReadIds([]);
      }
    });
  }, [readKey]);

  const markRead = (id: string) => {
    if (!id || readIds.includes(id)) return;
    const next = [...readIds, id];
    setReadIds(next);
    storage.setItem(readKey, JSON.stringify(next));
  };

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

  const items = useMemo(() => annsQ.data ?? [], [annsQ.data]);
  const filtered = useMemo(() => {
    if (filter === "all") return items;
    return items.filter((a) => classifyAnnouncement(a).key === filter);
  }, [items, filter]);

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="announcements-screen">
      <AuthenticatedHeader title="Announcements" right={<NotificationBell />} />

      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xxl,
          maxWidth: 760,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl refreshing={annsQ.isRefetching} onRefresh={() => { annsQ.refetch(); }} />
        }
      >
        {canPost && (
          <Card style={{ gap: spacing.sm, borderRadius: 16, backgroundColor: "#FFFFFF" }}>
            <Text style={{ fontFamily: serifFont, fontSize: 18, fontWeight: "700", color: colors.onSurface }}>
              Publish Announcement
            </Text>
            <Field label="Title" value={title} onChangeText={setTitle} placeholder="e.g. Semester Exam Schedule" />
            <Field label="Message" value={body} onChangeText={setBody} placeholder="Write the announcement details..." multiline />
            <Button
              small
              title="Publish Announcement"
              icon="megaphone-outline"
              disabled={!title.trim() || !body.trim() || post.isPending}
              loading={post.isPending}
              onPress={() => post.mutate()}
            />
          </Card>
        )}

        <ChipRow
          testID="announcements-filter"
          value={filter}
          onChange={setFilter}
          options={[
            { key: "all", label: `All (${items.length})` },
            { key: "important", label: "Important" },
            { key: "department", label: "Department" },
            { key: "event", label: "Events" },
          ]}
        />

        {annsQ.isLoading ? (
          <View style={{ gap: spacing.sm }}>
            <Skeleton h={104} r={16} />
            <Skeleton h={104} r={16} />
          </View>
        ) : filtered.length === 0 ? (
          <EmptyState
            icon="megaphone-outline"
            title="No announcements yet"
            subtitle="Institutional notices and updates will appear here."
            testID="announcements-empty"
          />
        ) : (
          <View style={{ gap: spacing.md }}>
            {filtered.map((a) => {
              const cat = classifyAnnouncement(a);
              const isRead = readIds.includes(a.id);
              const hasAttachment = Boolean(a.attachment_url || (Array.isArray(a.attachments) && a.attachments.length > 0));
              const published = a.created_at ? dayjs(a.created_at).format("DD MMM YYYY, h:mm A") : "";
              return (
                <Card
                  key={a.id}
                  testID={`announcement-item-${a.id}`}
                  onPress={() => {
                    markRead(a.id);
                    setSelectedAnn(a);
                  }}
                  style={{
                    gap: 8,
                    borderRadius: 16,
                    backgroundColor: isRead ? "#FFFFFF" : "#F5FEFC",
                    borderColor: isRead ? colors.border : "#B8E4DC",
                  }}
                >
                  <View style={styles.rowBetween}>
                    <View style={{ flexDirection: "row", alignItems: "center", gap: 10, flex: 1 }}>
                      <View style={[styles.iconPill, { backgroundColor: cat.bg }]}>
                        <Ionicons name={cat.icon as any} size={18} color={cat.fg} />
                      </View>
                      <Text
                        numberOfLines={2}
                        style={{
                          fontFamily: serifFont,
                          fontSize: 17,
                          fontWeight: "700",
                          color: colors.onSurface,
                          flex: 1,
                        }}
                      >
                        {a.title}
                      </Text>
                    </View>
                    <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                      {!isRead && <View style={styles.unreadDot} testID={`announcement-unread-${a.id}`} />}
                      <View style={{ backgroundColor: cat.bg, paddingHorizontal: 10, paddingVertical: 3, borderRadius: 999 }}>
                        <Text style={{ fontFamily: serifFont, fontSize: 12, fontWeight: "700", color: cat.fg }}>
                          {cat.label}
                        </Text>
                      </View>
                    </View>
                  </View>

                  <Text
                    numberOfLines={2}
                    style={{ fontFamily: serifFont, fontSize: 14, color: colors.onSurfaceTertiary, lineHeight: 20 }}
                  >
                    {a.body}
                  </Text>

                  <View style={styles.rowBetween}>
                    <Text style={{ fontFamily: serifFont, fontSize: 12, color: colors.muted }}>
                      {a.posted_by ? `${a.posted_by} · ` : ""}
                      {published}
                    </Text>
                    {hasAttachment && (
                      <View style={{ flexDirection: "row", alignItems: "center", gap: 4 }}>
                        <Ionicons name="attach-outline" size={15} color={colors.brandPrimary} />
                        <Text style={{ fontFamily: serifFont, fontSize: 12, color: colors.brandPrimary }}>
                          Attachment
                        </Text>
                      </View>
                    )}
                  </View>
                </Card>
              );
            })}
          </View>
        )}
      </ScrollView>

      {/* Complete Announcement Detail Modal */}
      <Modal
        visible={!!selectedAnn}
        transparent
        animationType="fade"
        onRequestClose={() => setSelectedAnn(null)}
      >
        <View style={styles.modalBackdrop}>
          <Pressable style={StyleSheet.absoluteFill} onPress={() => setSelectedAnn(null)} />
          {selectedAnn && (
            <View
              testID="announcement-detail-modal"
              style={[styles.modalCard, { backgroundColor: "#FFFFFF", borderColor: colors.border }]}
            >
              <View style={styles.rowBetween}>
                <Text style={{ fontFamily: serifFont, fontSize: 20, fontWeight: "700", color: colors.onSurface, flex: 1 }}>
                  {selectedAnn.title}
                </Text>
                <Pressable onPress={() => setSelectedAnn(null)} hitSlop={10}>
                  <Ionicons name="close" size={22} color={colors.muted} />
                </Pressable>
              </View>
              <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>
                {selectedAnn.posted_by ? `By ${selectedAnn.posted_by} · ` : ""}
                {selectedAnn.created_at ? dayjs(selectedAnn.created_at).format("DD MMM YYYY, h:mm A") : ""}
              </Text>
              <ScrollView style={{ maxHeight: 320 }}>
                <Text style={{ fontFamily: serifFont, fontSize: 15, color: colors.onSurface, lineHeight: 23 }}>
                  {selectedAnn.body}
                </Text>
              </ScrollView>
              <Button title="Close" variant="secondary" onPress={() => setSelectedAnn(null)} />
            </View>
          )}
        </View>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  rowBetween: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  iconPill: { width: 34, height: 34, borderRadius: 12, alignItems: "center", justifyContent: "center" },
  unreadDot: { width: 8, height: 8, borderRadius: 4, backgroundColor: "#2563EB" },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(15,23,42,0.45)",
    justifyContent: "center",
    alignItems: "center",
    padding: spacing.lg,
  },
  modalCard: {
    width: "100%",
    maxWidth: 480,
    borderRadius: 18,
    borderWidth: 1,
    padding: spacing.lg,
    gap: spacing.md,
  },
});
