import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Redirect } from "expo-router";
import { useState } from "react";
import { Platform, Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { API_BASE, api, authHeaders } from "@/src/api";
import { useAuth } from "@/src/auth";
import { StackHeader } from "@/src/components/StackHeader";
import { Button, Card, EmptyState, Field, Segmented, StatusBadge, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

type EduTab = "overview" | "timetable" | "substitutions" | "workload" | "on_duty" | "exams" | "calendar";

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
  const { user, ready } = useAuth();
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
  const subQ = useQuery({
    queryKey: ["edu-subs"],
    queryFn: () => api<any[]>("/edu/substitutions"),
    enabled: !!user && eduOn,
  });
  const isApproverEarly = !!user && ["hod", "hr_admin", "org_admin", "principal"].includes(user.role);
  const facListQ = useQuery({
    queryKey: ["edu-fac-list"],
    queryFn: () => api<any[]>("/edu/faculty"),
    enabled: isApproverEarly && eduOn,
  });

  const [ttEditId, setTtEditId] = useState<string | null>(null);
  const [ttFacultyId, setTtFacultyId] = useState<string>("");
  const [ttImportBusy, setTtImportBusy] = useState(false);
  const [ttImportReport, setTtImportReport] = useState<any>(null);
  const [subSlotId, setSubSlotId] = useState<string>("");
  const [subFacId, setSubFacId] = useState<string>("");
  const [subDate, setSubDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [subAction, setSubAction] = useState<"substitute" | "reschedule" | "cancel">("substitute");
  const [subReason, setSubReason] = useState("");

  const [calTitle, setCalTitle] = useState("");
  const [calDate, setCalDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [calType, setCalType] = useState<"academic_event" | "university_holiday" | "exam_date" | "workshop_conference">("academic_event");
  const [exName, setExName] = useState("");
  const [exDate, setExDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [exSession, setExSession] = useState<"morning" | "afternoon">("morning");
  const [exRoom, setExRoom] = useState("");
  const [ttSub, setTtSub] = useState("");
  const [ttCode, setTtCode] = useState("");
  const [ttRoom, setTtRoom] = useState("LH-101");
  const [ttDay, setTtDay] = useState<"mon" | "tue" | "wed" | "thu" | "fri" | "sat">("mon");
  const [ttStart, setTtStart] = useState("09:00");
  const [ttEnd, setTtEnd] = useState("10:00");

  const addTtSlot = useMutation({
    mutationFn: () =>
      api(ttEditId ? `/edu/timetable/${ttEditId}` : "/edu/timetable", {
        method: ttEditId ? "PUT" : "POST",
        body: {
          academic_year: "2026-27",
          semester: "Odd",
          department: user?.department || "General",
          programme: "B.Tech",
          subject: ttSub.trim(),
          subject_code: ttCode.trim() || "SUB101",
          faculty_id: ttFacultyId || user?.id,
          classroom: ttRoom.trim() || "LH-101",
          section: "A",
          day_of_week: ttDay,
          period_number: 1,
          start_time: ttStart,
          end_time: ttEnd,
          session_type: "theory",
        },
      }),
    onSuccess: () => {
      setTtEditId(null);
      setTtSub("");
      setTtCode("");
      qc.invalidateQueries({ queryKey: ["edu-tt"] });
      qc.invalidateQueries({ queryKey: ["edu-wl"] });
      toast(ttEditId ? "Timetable slot updated" : "Timetable slot added");
    },
    onError: (e: any) => toast(e.message ?? "Conflict or invalid timetable slot", "error"),
  });

  async function importTimetableCsvWeb() {
    if (Platform.OS !== "web" || typeof document === "undefined") {
      toast("Open the Academic Portal on web to import timetable CSV files");
      return;
    }
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".csv";
    input.onchange = async () => {
      const f = input.files?.[0];
      if (!f) return;
      setTtImportBusy(true);
      try {
        const fd = new FormData();
        fd.append("file", f);
        const res = await fetch(`${API_BASE}/edu/timetable/import`, {
          method: "POST",
          headers: authHeaders(),
          body: fd,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data?.detail || "Timetable import failed");
        setTtImportReport(data);
        qc.invalidateQueries({ queryKey: ["edu-tt"] });
        qc.invalidateQueries({ queryKey: ["edu-wl"] });
        toast(`Imported ${data.created ?? 0} timetable slot(s)`);
      } catch (e: any) {
        toast(e.message ?? "Timetable import failed", "error");
      } finally {
        setTtImportBusy(false);
      }
    };
    input.click();
  }

  const assignSubstitution = useMutation({
    mutationFn: () =>
      api("/edu/substitutions", {
        method: "POST",
        body: {
          timetable_slot_id: subSlotId || (ttQ.data?.[0]?.id ?? ""),
          target_date: subDate,
          action: subAction,
          substitute_faculty_id: subAction === "substitute" ? (subFacId || undefined) : undefined,
          reason: subReason.trim() || "Faculty on leave",
        },
      }),
    onSuccess: () => {
      setSubReason("");
      qc.invalidateQueries({ queryKey: ["edu-subs"] });
      qc.invalidateQueries({ queryKey: ["edu-dash"] });
      toast("Faculty substitution recorded");
    },
    onError: (e: any) => toast(e.message ?? "Could not record substitution", "error"),
  });

  const addExamDuty = useMutation({
    mutationFn: () =>
      api("/edu/exam-duties", {
        method: "POST",
        body: {
          exam_name: exName.trim(),
          exam_date: exDate,
          session: exSession,
          duty_role: "invigilation",
          faculty_id: user?.id,
          department: user?.department || "General",
          room: exRoom.trim() || "LH-101",
        },
      }),
    onSuccess: () => {
      setExName("");
      setExRoom("");
      qc.invalidateQueries({ queryKey: ["edu-exams"] });
      toast("Examination duty assigned");
    },
    onError: (e: any) => toast(e.message ?? "Could not assign exam duty", "error"),
  });

  const addCalEvent = useMutation({
    mutationFn: () =>
      api("/edu/calendar", {
        method: "POST",
        body: {
          academic_year: "2026-27",
          semester: "Odd",
          title: calTitle.trim(),
          event_type: calType,
          from_date: calDate,
          to_date: calDate,
        },
      }),
    onSuccess: () => {
      setCalTitle("");
      qc.invalidateQueries({ queryKey: ["edu-cal"] });
      toast("Academic calendar event saved");
    },
    onError: (e: any) => toast(e.message ?? "Could not save calendar event", "error"),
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

  if (!ready) return null;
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
                { key: "substitutions", label: "Substitutions" },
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
              <View style={{ gap: spacing.lg }}>
                {isApprover && (
                  <Card style={{ gap: spacing.sm }} testID="timetable-form-card">
                    <T variant="h3">{ttEditId ? "Edit Timetable Slot" : "Add Timetable Slot (Conflict-Checked)"}</T>
                    <Field label="Subject" value={ttSub} onChangeText={setTtSub} placeholder="Data Structures" />
                    <Field label="Subject Code" value={ttCode} onChangeText={setTtCode} placeholder="CS201" />
                    <Field label="Classroom" value={ttRoom} onChangeText={setTtRoom} placeholder="LH-101" />
                    {(facListQ.data ?? []).length > 0 && (
                      <View style={{ gap: 4 }}>
                        <T variant="label">Assigned Faculty</T>
                        <View style={styles.rowWrap}>
                          {(facListQ.data ?? []).slice(0, 12).map((f: any) => {
                            const active = (ttFacultyId || user.id) === f.id;
                            return (
                              <Pressable key={f.id} onPress={() => setTtFacultyId(f.id)} style={[styles.pill, { backgroundColor: active ? colors.brandPrimary : colors.surfaceSecondary }]}>
                                <T variant="caption" color={active ? "#FFFFFF" : "onSurface"}>{f.name}</T>
                              </Pressable>
                            );
                          })}
                        </View>
                      </View>
                    )}
                    <View style={styles.rowWrap}>
                      {(["mon", "tue", "wed", "thu", "fri", "sat"] as const).map((d) => (
                        <Pressable key={d} onPress={() => setTtDay(d)} style={[styles.pill, { backgroundColor: ttDay === d ? colors.brandPrimary : colors.surfaceSecondary }]}>
                          <T variant="caption" color={ttDay === d ? "#FFFFFF" : "onSurface"}>{d.toUpperCase()}</T>
                        </Pressable>
                      ))}
                    </View>
                    <View style={{ flexDirection: "row", gap: spacing.sm }}>
                      <View style={{ flex: 1 }}><Field label="Start (HH:MM)" value={ttStart} onChangeText={setTtStart} /></View>
                      <View style={{ flex: 1 }}><Field label="End (HH:MM)" value={ttEnd} onChangeText={setTtEnd} /></View>
                    </View>
                    <View style={styles.rowWrap}>
                      <Button small title={ttEditId ? "Save Changes" : "Add Period"} disabled={ttSub.trim().length < 2} loading={addTtSlot.isPending} onPress={() => addTtSlot.mutate()} />
                      {ttEditId && (
                        <Button small variant="secondary" title="Cancel Edit" onPress={() => { setTtEditId(null); setTtSub(""); setTtCode(""); }} />
                      )}
                      <Button small variant="secondary" icon="cloud-upload-outline" title="Import Timetable CSV" loading={ttImportBusy} onPress={importTimetableCsvWeb} />
                    </View>
                    {ttImportReport && (
                      <T variant="caption" color="muted">
                        CSV Import: Created {ttImportReport.created ?? 0} slot(s) · Errors: {(ttImportReport.errors ?? []).length}
                      </T>
                    )}
                  </Card>
                )}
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
                        {isApprover && (
                          <Button
                            small
                            variant="secondary"
                            title="Edit"
                            onPress={() => {
                              setTtEditId(s.id);
                              setTtSub(s.subject);
                              setTtCode(s.subject_code);
                              setTtRoom(s.classroom);
                              setTtDay(s.day_of_week);
                              setTtStart(s.start_time);
                              setTtEnd(s.end_time);
                              setTtFacultyId(s.faculty_id);
                            }}
                          />
                        )}
                      </View>
                    ))
                  )}
                </Card>
              </View>
            )}

            {tab === "substitutions" && (
              <View style={{ gap: spacing.lg }}>
                {isApprover && (
                  <Card style={{ gap: spacing.sm }} testID="substitution-form-card">
                    <T variant="h3">Assign Faculty Substitution</T>
                    <T variant="label">Affected Class Slot</T>
                    <View style={styles.rowWrap}>
                      {(ttQ.data ?? []).map((s: any) => {
                        const sel = (subSlotId || ttQ.data?.[0]?.id) === s.id;
                        return (
                          <Pressable key={s.id} onPress={() => setSubSlotId(s.id)} style={[styles.pill, { backgroundColor: sel ? colors.brandPrimary : colors.surfaceSecondary }]}>
                            <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>{s.day_of_week?.toUpperCase()} {s.subject} ({s.faculty_name})</T>
                          </Pressable>
                        );
                      })}
                    </View>
                    <Field label="Target Date (YYYY-MM-DD)" value={subDate} onChangeText={setSubDate} />
                    <View style={styles.rowWrap}>
                      {(["substitute", "reschedule", "cancel"] as const).map((a) => (
                        <Pressable key={a} onPress={() => setSubAction(a)} style={[styles.pill, { backgroundColor: subAction === a ? colors.brandPrimary : colors.surfaceSecondary }]}>
                          <T variant="caption" color={subAction === a ? "#FFFFFF" : "onSurface"}>{a.toUpperCase()}</T>
                        </Pressable>
                      ))}
                    </View>
                    {subAction === "substitute" && (
                      <View style={{ gap: 4 }}>
                        <T variant="label">Substitute Faculty</T>
                        <View style={styles.rowWrap}>
                          {(facListQ.data ?? []).slice(0, 12).map((f: any) => {
                            const active = subFacId === f.id;
                            return (
                              <Pressable key={f.id} onPress={() => setSubFacId(f.id)} style={[styles.pill, { backgroundColor: active ? colors.brandPrimary : colors.surfaceSecondary }]}>
                                <T variant="caption" color={active ? "#FFFFFF" : "onSurface"}>{f.name}</T>
                              </Pressable>
                            );
                          })}
                        </View>
                      </View>
                    )}
                    <Field label="Reason" value={subReason} onChangeText={setSubReason} placeholder="Faculty on approved leave" />
                    <Button
                      small
                      title="Save Substitution"
                      disabled={(ttQ.data ?? []).length === 0 || (subAction === "substitute" && !subFacId)}
                      loading={assignSubstitution.isPending}
                      onPress={() => assignSubstitution.mutate()}
                    />
                  </Card>
                )}
                <Card style={{ gap: spacing.sm }}>
                  <T variant="h3">Substitution History ({(subQ.data ?? []).length})</T>
                  {(subQ.data ?? []).length === 0 ? (
                    <T variant="caption" color="muted">No substitutions recorded yet.</T>
                  ) : (
                    (subQ.data ?? []).map((sub: any) => (
                      <View key={sub.id} style={[styles.itemRow, { borderBottomColor: colors.divider }]}>
                        <View style={{ flex: 1 }}>
                          <T variant="bodyMedium">{sub.subject} · {sub.target_date} ({sub.action})</T>
                          <T variant="caption" color="muted">
                            Original: {sub.original_faculty_name} {sub.substitute_faculty_name ? `→ Substitute: ${sub.substitute_faculty_name}` : ""} · {sub.reason}
                          </T>
                        </View>
                        <StatusBadge status="approved" />
                      </View>
                    ))
                  )}
                </Card>
              </View>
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
              <View style={{ gap: spacing.lg }}>
                {isApprover && (
                  <Card style={{ gap: spacing.sm }}>
                    <T variant="h3">Assign Examination Duty</T>
                    <Field label="Examination Name" value={exName} onChangeText={setExName} placeholder="End Semester Dec 2026" />
                    <Field label="Exam Date (YYYY-MM-DD)" value={exDate} onChangeText={setExDate} />
                    <Field label="Room" value={exRoom} onChangeText={setExRoom} placeholder="Hall A" />
                    <View style={styles.rowWrap}>
                      {(["morning", "afternoon"] as const).map((sess) => (
                        <Pressable key={sess} onPress={() => setExSession(sess)} style={[styles.pill, { backgroundColor: exSession === sess ? colors.brandPrimary : colors.surfaceSecondary }]}>
                          <T variant="caption" color={exSession === sess ? "#FFFFFF" : "onSurface"}>{sess.toUpperCase()}</T>
                        </Pressable>
                      ))}
                    </View>
                    <Button small title="Assign Duty" disabled={exName.trim().length < 2} loading={addExamDuty.isPending} onPress={() => addExamDuty.mutate()} />
                  </Card>
                )}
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
              </View>
            )}

            {tab === "calendar" && (
              <View style={{ gap: spacing.lg }}>
                {isApprover && (
                  <Card style={{ gap: spacing.sm }}>
                    <T variant="h3">Add Academic Calendar Event</T>
                    <Field label="Event Title" value={calTitle} onChangeText={setCalTitle} placeholder="University Convocation Holiday" />
                    <Field label="Date (YYYY-MM-DD)" value={calDate} onChangeText={setCalDate} />
                    <View style={styles.rowWrap}>
                      {([
                        ["academic_event", "Academic Event"],
                        ["university_holiday", "University Holiday"],
                        ["exam_date", "Exam Date"],
                        ["workshop_conference", "Workshop"],
                      ] as const).map(([k, lbl]) => (
                        <Pressable key={k} onPress={() => setCalType(k)} style={[styles.pill, { backgroundColor: calType === k ? colors.brandPrimary : colors.surfaceSecondary }]}>
                          <T variant="caption" color={calType === k ? "#FFFFFF" : "onSurface"}>{lbl}</T>
                        </Pressable>
                      ))}
                    </View>
                    <Button small title="Add Calendar Event" disabled={calTitle.trim().length < 2} loading={addCalEvent.isPending} onPress={() => addCalEvent.mutate()} />
                  </Card>
                )}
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
              </View>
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
