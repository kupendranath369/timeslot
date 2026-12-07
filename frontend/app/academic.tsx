import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Redirect } from "expo-router";
import { useState } from "react";
import { Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { StackHeader } from "@/src/components/StackHeader";
import { Button, Card, EmptyState, Field, Segmented, StatusBadge, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

type EduTab = "overview" | "timetable" | "workload" | "on_duty" | "exams" | "calendar";

const OD_CATEGORIES = [
  { key: "university_exam", label: "University Exam" },
  { key: "external_exam", label: "External Exam" },
  { key: "internal_exam", label: "Internal Exam" },
  { key: "paper_evaluation", label: "Paper Evaluation" },
  { key: "question_paper_prep", label: "Question Paper Prep" },
  { key: "workshop", label: "Workshop" },
  { key: "conference", label: "Conference" },
  { key: "seminar", label: "Seminar" },
  { key: "research", label: "Research" },
  { key: "industrial_visit", label: "Industrial Visit" },
  { key: "academic_meeting", label: "Academic Meeting" },
  { key: "accreditation", label: "Accreditation" },
  { key: "other_institutional", label: "Other Duty" },
];

export default function AcademicPortal() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();

  const [tab, setTab] = useState<EduTab>("overview");
  const [odCat, setOdCat] = useState("university_exam");
  const [odFrom, setOdFrom] = useState(() => new Date().toISOString().slice(0, 10));
  const [odTo, setOdTo] = useState(() => new Date().toISOString().slice(0, 10));
  const [odLoc, setOdLoc] = useState("");
  const [odPurpose, setOdPurpose] = useState("");

  const indQ = useQuery({
    queryKey: ["industry-cfg"],
    queryFn: () => api<any>("/org-admin/industry-config"),
    enabled: !!user,
  });
  const eduOn = !!indQ.data?.education_mode;

  const dashQ = useQuery({
    queryKey: ["edu-dash"],
    queryFn: () => api<any>("/edu/dashboard"),
    enabled: !!user && eduOn,
  });
  const ttQ = useQuery({
    queryKey: ["edu-tt"],
    queryFn: () => api<any[]>("/edu/timetable"),
    enabled: !!user && eduOn,
  });
  const wlQ = useQuery({
    queryKey: ["edu-wl"],
    queryFn: () => api<any>("/edu/workload"),
    enabled: !!user && eduOn,
  });
  const odQ = useQuery({
    queryKey: ["edu-od"],
    queryFn: () => api<any[]>("/edu/on-duty"),
    enabled: !!user && eduOn,
  });
  const examQ = useQuery({
    queryKey: ["edu-exams"],
    queryFn: () => api<any[]>("/edu/exam-duties"),
    enabled: !!user && eduOn,
  });
  const calQ = useQuery({
    queryKey: ["edu-cal"],
    queryFn: () => api<any[]>("/edu/calendar"),
    enabled: !!user && eduOn,
  });

  const submitOd = useMutation({
    mutationFn: () =>
      api("/edu/on-duty", {
        method: "POST",
        body: { category: odCat, from_date: odFrom, to_date: odTo, location: odLoc.trim(), purpose: odPurpose.trim() },
      }),
    onSuccess: () => {
      setOdLoc("");
      setOdPurpose("");
      qc.invalidateQueries({ queryKey: ["edu-od"] });
      qc.invalidateQueries({ queryKey: ["edu-dash"] });
      toast("Academic on-duty request submitted");
    },
    onError: (e: any) => toast(e.message ?? "Could not submit on-duty", "error"),
  });

  const decideOd = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" }) =>
      api(`/edu/on-duty/${id}/decision`, { method: "POST", body: { action } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["edu-od"] });
      qc.invalidateQueries({ queryKey: ["edu-dash"] });
      toast("On-duty decision saved & synced to attendance");
    },
    onError: (e: any) => toast(e.message ?? "Action failed", "error"),
  });

  if (!user) return <Redirect href="/login" />;
  const isApprover = ["hod", "hr_admin", "org_admin", "principal"].includes(user.role);

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="academic-portal">
      <StackHeader title="Academic & Institution Portal" />
      <ScrollView contentContainerStyle={{ padding: spacing.lg, gap: spacing.lg, paddingBottom: insets.bottom + spacing.xl, maxWidth: 960, width: "100%", alignSelf: "center" }}>
        {!indQ.isLoading && !eduOn ? (
          <EmptyState
            icon="school-outline"
            title="Educational Module Disabled"
            subtitle="Enable Education Mode in Organisation Admin → Org & Methods to access timetables, faculty workload, substitutions, exam duties, and academic calendar."
          />
        ) : (
          <>
            <Segmented
              testID="edu-tabs"
              value={tab}
              onChange={setTab}
              options={[
                { key: "overview", label: "Overview" },
                { key: "timetable", label: "Timetable" },
                { key: "workload", label: "Workload" },
                { key: "on_duty", label: "On-Duty" },
                { key: "exams", label: "Exams" },
                { key: "calendar", label: "Calendar" },
              ]}
            />

            {tab === "overview" && (
              <Card style={{ gap: spacing.md }}>
                <T variant="h3">Today&apos;s Academic Summary ({dashQ.data?.date ?? ""})</T>
                <View style={styles.rowWrap}>
                  {[
                    ["Today Classes", (dashQ.data?.today_classes ?? []).length],
                    ["Exam Duties", (dashQ.data?.upcoming_exam_duties ?? []).length],
                    ["Pending On-Duty", dashQ.data?.pending_on_duty_count ?? 0],
                    ["Substitutions", dashQ.data?.today_substitutions_count ?? 0],
                  ].map(([lbl, val]) => (
                    <View key={String(lbl)} style={[styles.kpi, { backgroundColor: colors.surfaceSecondary }]}>
                      <T variant="h3">{val}</T>
                      <T variant="caption" color="muted">{lbl}</T>
                    </View>
                  ))}
                </View>
              </Card>
            )}

            {tab === "timetable" && (
              <Card style={{ gap: spacing.sm }}>
                <T variant="h3">Weekly Faculty Timetable ({(ttQ.data ?? []).length} slots)</T>
                {(ttQ.data ?? []).length === 0 ? (
                  <T variant="caption" color="muted">No timetable slots configured yet.</T>
                ) : (
                  (ttQ.data ?? []).map((s: any) => (
                    <View key={s.id} style={[styles.itemRow, { borderBottomColor: colors.divider }]}>
                      <View style={{ flex: 1 }}>
                        <T variant="bodyMedium">{s.day_of_week?.toUpperCase()} P{s.period_number} · {s.subject} ({s.subject_code})</T>
                        <T variant="caption" color="muted">
                          {s.start_time}–{s.end_time} · {s.session_type} · Room {s.classroom} · Sec {s.section} · {s.faculty_name}
                        </T>
                      </View>
                    </View>
                  ))
                )}
              </Card>
            )}

            {tab === "workload" && (
              <Card style={{ gap: spacing.sm }}>
                <T variant="h3">Faculty Weekly Workload</T>
                <T variant="caption" color="muted">{wlQ.data?.policy_note ?? "Informational only — not linked to automatic salary deductions."}</T>
                {(wlQ.data?.faculty_workload ?? []).map((w: any) => (
                  <View key={w.faculty_id} style={[styles.itemRow, { borderBottomColor: colors.divider }]}>
                    <View style={{ flex: 1 }}>
                      <T variant="bodyMedium">{w.faculty_name} ({w.department})</T>
                      <T variant="caption" color="muted">
                        Theory {w.theory_hours}h · Practical {w.practical_hours}h · Tutorial {w.tutorial_hours}h · Exam {w.exam_duty_hours}h
                      </T>
                    </View>
                    <T variant="h3" color="brandPrimary">{w.total_weekly_teaching_hours}h</T>
                  </View>
                ))}
              </Card>
            )}

            {tab === "on_duty" && (
              <View style={{ gap: spacing.lg }}>
                <Card style={{ gap: spacing.md }}>
                  <T variant="h3">Submit Academic On-Duty</T>
                  <View style={styles.rowWrap}>
                    {OD_CATEGORIES.map((c) => (
                      <Pressable
                        key={c.key}
                        onPress={() => setOdCat(c.key)}
                        style={[styles.pill, { backgroundColor: odCat === c.key ? colors.brandPrimary : colors.surfaceSecondary }]}
                      >
                        <T variant="caption" color={odCat === c.key ? "#FFFFFF" : "onSurface"}>{c.label}</T>
                      </Pressable>
                    ))}
                  </View>
                  <Field label="From Date (YYYY-MM-DD)" value={odFrom} onChangeText={setOdFrom} />
                  <Field label="To Date (YYYY-MM-DD)" value={odTo} onChangeText={setOdTo} />
                  <Field label="Institution / Venue" value={odLoc} onChangeText={setOdLoc} placeholder="University Exam Center" />
                  <Field label="Purpose" value={odPurpose} onChangeText={setOdPurpose} placeholder="External examiner / workshop details" multiline />
                  <Button
                    title="Submit On-Duty Request"
                    disabled={odLoc.trim().length < 2 || odPurpose.trim().length < 3}
                    loading={submitOd.isPending}
                    onPress={() => submitOd.mutate()}
                  />
                </Card>

                <Card style={{ gap: spacing.sm }}>
                  <T variant="h3">Academic On-Duty Requests</T>
                  {(odQ.data ?? []).map((o: any) => (
                    <View key={o.id} style={[styles.itemRow, { borderBottomColor: colors.divider }]}>
                      <View style={{ flex: 1 }}>
                        <T variant="bodyMedium">{o.user_name} · {o.category} ({o.from_date} → {o.to_date})</T>
                        <T variant="caption" color="muted">{o.location} · {o.purpose}</T>
                      </View>
                      <View style={{ flexDirection: "row", gap: 6, alignItems: "center" }}>
                        <StatusBadge status={o.status} />
                        {isApprover && o.status === "pending" && o.user_id !== user.id && (
                          <>
                            <Button small title="Approve" onPress={() => decideOd.mutate({ id: o.id, action: "approve" })} />
                            <Button small variant="danger" title="Reject" onPress={() => decideOd.mutate({ id: o.id, action: "reject" })} />
                          </>
                        )}
                      </View>
                    </View>
                  ))}
                </Card>
              </View>
            )}

            {tab === "exams" && (
              <Card style={{ gap: spacing.sm }}>
                <T variant="h3">Assigned Examination Duties</T>
                {(examQ.data ?? []).length === 0 ? (
                  <T variant="caption" color="muted">No examination duties assigned.</T>
                ) : (
                  (examQ.data ?? []).map((e: any) => (
                    <View key={e.id} style={[styles.itemRow, { borderBottomColor: colors.divider }]}>
                      <View style={{ flex: 1 }}>
                        <T variant="bodyMedium">{e.exam_name} · {e.duty_role}</T>
                        <T variant="caption" color="muted">{e.exam_date} ({e.session}) · {e.faculty_name} · Room {e.room || "TBD"}</T>
                      </View>
                      <StatusBadge status={e.status === "completed" ? "approved" : "pending"} />
                    </View>
                  ))
                )}
              </Card>
            )}

            {tab === "calendar" && (
              <Card style={{ gap: spacing.sm }}>
                <T variant="h3">Academic Calendar</T>
                {(calQ.data ?? []).length === 0 ? (
                  <T variant="caption" color="muted">No academic calendar events scheduled.</T>
                ) : (
                  (calQ.data ?? []).map((ev: any) => (
                    <View key={ev.id} style={[styles.itemRow, { borderBottomColor: colors.divider }]}>
                      <View style={{ flex: 1 }}>
                        <T variant="bodyMedium">{ev.title}</T>
                        <T variant="caption" color="muted">{ev.from_date} → {ev.to_date} · {ev.event_type} · {ev.academic_year}</T>
                      </View>
                    </View>
                  ))
                )}
              </Card>
            )}
          </>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  rowWrap: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  kpi: { padding: spacing.md, borderRadius: radius.md, minWidth: 110, gap: 2 },
  pill: { paddingHorizontal: spacing.sm + 2, paddingVertical: 6, borderRadius: radius.pill },
  itemRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm, paddingVertical: spacing.sm, borderBottomWidth: 1 },
});
