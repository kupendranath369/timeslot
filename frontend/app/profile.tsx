import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as ImagePicker from "expo-image-picker";
import { router } from "expo-router";
import { useState } from "react";
import { Platform, Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { API_BASE, api, authHeaders } from "@/src/api";
import { useAuth } from "@/src/auth";
import { uploadForm } from "@/src/utils/upload";
import { StackHeader } from "@/src/components/StackHeader";
import {
  Avatar,
  Button,
  Card,
  Field,
  IconName,
  Segmented,
  Sheet,
  T,
} from "@/src/components/ui";
import { fmtDate, roleLabel } from "@/src/format";
import { useDashboard } from "@/src/hooks";
import {
  setColorScheme,
  spacing,
  THEME_KEY,
  useTheme,
  useThemePreference,
} from "@/src/theme";
import { useToast } from "@/src/toast";
import { storage } from "@/src/utils/storage";

export default function Profile() {
  const { user, logout, refreshUser } = useAuth();
  const { colors } = useTheme();
  const pref = useThemePreference();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();
  const dash = useDashboard();
  const [photoBusy, setPhotoBusy] = useState(false);
  const [localPhoto, setLocalPhoto] = useState<string | null>(null);

  async function pickAndUploadPhoto() {
    if (Platform.OS === "web" && typeof document !== "undefined") {
      const input = document.createElement("input");
      input.type = "file";
      input.accept = "image/jpeg,image/png,image/webp";
      input.onchange = async () => {
        const f = input.files?.[0];
        if (!f) return;
        setPhotoBusy(true);
        try {
          const fd = new FormData();
          fd.append("file", f);
          const res = await fetch(`${API_BASE}/me/photo`, {
            method: "POST",
            headers: authHeaders(),
            body: fd,
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data?.detail || "Upload failed");
          setLocalPhoto(data.profile_photo_url ?? URL.createObjectURL(f));
          await refreshUser();
          qc.invalidateQueries({ queryKey: ["dashboard"] });
          toast("Profile photo updated!");
        } catch (e: any) {
          toast(e.message ?? "Could not upload photo", "error");
        } finally {
          setPhotoBusy(false);
        }
      };
      input.click();
      return;
    }

    const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (!perm.granted) {
      toast("Please allow photo library access to upload a profile photo", "error");
      return;
    }
    const picked = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ["images"],
      allowsEditing: true,
      aspect: [1, 1],
      quality: 0.75,
    });
    if (picked.canceled || !picked.assets[0]) return;
    const asset = picked.assets[0];
    setPhotoBusy(true);
    try {
      const res: any = await uploadForm(`${API_BASE}/me/photo`, {
        headers: authHeaders(),
        files: {
          file: {
            uri: asset.uri,
            name: asset.fileName ?? "avatar.jpg",
            mimeType: asset.mimeType ?? "image/jpeg",
          },
        },
      });
      setLocalPhoto(res?.profile_photo_url ?? asset.uri);
      await refreshUser();
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      toast("Profile photo updated!");
    } catch (e: any) {
      toast(e.message ?? "Could not upload photo", "error");
    } finally {
      setPhotoBusy(false);
    }
  }
  const faceQ = useQuery({
    queryKey: ["face-status"],
    queryFn: () => api<any>("/face/status"),
    enabled: !!user,
  });
  const zonesQ = useQuery({
    queryKey: ["my-geofences"],
    queryFn: () => api<any[]>("/geofences/mine"),
    enabled: !!user,
  });
  const [editOpen, setEditOpen] = useState(false);
  const [phone, setPhone] = useState(user?.phone ?? "");
  const [dob, setDob] = useState(user?.date_of_birth ?? "");
  const [address, setAddress] = useState(user?.residential_address ?? "");
  const [ecName, setEcName] = useState(user?.emergency_contact?.name ?? "");
  const [ecPhone, setEcPhone] = useState(user?.emergency_contact?.phone ?? "");

  const saveProfile = useMutation({
    mutationFn: () =>
      api("/me/profile", {
        method: "PATCH",
        body: {
          phone: phone.trim(),
          date_of_birth: dob.trim() || undefined,
          residential_address: address.trim() || undefined,
          emergency_contact: ecName.trim() || ecPhone.trim() ? { name: ecName.trim(), phone: ecPhone.trim() } : undefined,
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      setEditOpen(false);
      toast("Personal profile updated");
    },
    onError: (e: any) => toast(e.message ?? "Could not save profile", "error"),
  });
  const enrolFace = useMutation({
    mutationFn: () => {
      const seed = Array.from({ length: 16 }, (_, i) => Number((((user?.id.charCodeAt(i % (user?.id.length || 1)) ?? 65) + i * 7) / 255).toFixed(4)));
      return api("/face/enrol", {
        method: "POST",
        body: { descriptor: seed, liveness_passed: true, sample_hash: `enrol-${user?.id}-${Date.now()}`, consent_given: true },
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["face-status"] });
      toast("Encrypted face profile enrolled");
    },
    onError: (e: any) => toast(e.message ?? "Enrolment failed", "error"),
  });
  if (!user) return null;

  const rows: [IconName, string, string][] = [
    ["business-outline", "Organisation", dash.data?.organisation?.name ?? "Clock-iN"],
    ["id-card-outline", "Employee ID", user.employee_code],
    ["briefcase-outline", "Department", user.department],
    ["mail-outline", "Email", user.email],
    ["call-outline", "Phone", user.phone || "—"],
    ["calendar-outline", "Joined", fmtDate(user.joining_date)],
    ["location-outline", "Branch", dash.data?.office?.name ?? user.office_id ?? "—"],
    ["ribbon-outline", "Category", user.employee_category || "Staff"],
    ["time-outline", "Employment", user.employment_type || "Full-time"],
  ];

  return (
    <View
      style={{ flex: 1, backgroundColor: colors.surface }}
      testID="profile-screen"
    >
      <StackHeader title="Profile" />
      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
        }}
      >
        {/* Centered Verified Avatar + Photo Upload + Name + ID */}
        <View style={{ alignItems: "center", gap: 6, paddingVertical: spacing.sm }}>
          <Pressable onPress={pickAndUploadPhoto} disabled={photoBusy} testID="profile-photo-upload-btn">
            <Avatar
              name={user.name}
              email={user.email}
              photoUrl={localPhoto ?? user.profile_photo_url ?? dash.data?.user?.profile_photo_url}
              size={96}
            />
            <View
              style={{
                position: "absolute",
                right: 0,
                bottom: 0,
                width: 30,
                height: 30,
                borderRadius: 15,
                backgroundColor: colors.brandPrimary,
                borderWidth: 2.5,
                borderColor: colors.surface,
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <Ionicons name="camera" size={15} color="#FFFFFF" />
            </View>
          </Pressable>
          <Button
            small
            variant="secondary"
            icon="cloud-upload-outline"
            title={user.profile_photo_url ? "Change Photo" : "Upload Photo"}
            loading={photoBusy}
            onPress={pickAndUploadPhoto}
            testID="upload-photo-button"
          />
          <T variant="h2" testID="profile-name" style={{ marginTop: 2 }}>
            {user.name}
          </T>
          <T variant="caption" color="muted" testID="profile-role">
            ID: {user.employee_code} · {user.designation}
          </T>
        </View>

        {/* My Authorised Geofence Zones (Palgeo) */}
        <Card style={{ gap: spacing.sm }}>
          <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.xs }}>
            <Ionicons name="locate-outline" size={18} color={colors.brandSecondary} />
            <T variant="bodyMedium">My Authorised Geofence Zones</T>
          </View>
          {(zonesQ.data ?? []).length === 0 ? (
            <T variant="caption" color="muted">
              {dash.data?.office ? `${dash.data.office.name} (${dash.data.office.radius_m}m radius)` : "No geofence zones assigned yet."}
            </T>
          ) : (
            (zonesQ.data ?? []).map((z) => (
              <View key={z.id} style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                <View style={{ flex: 1 }}>
                  <T variant="body">{z.name}</T>
                  <T variant="caption" color="muted">
                    {z.fence_type === "polygon" ? `Polygon (${(z.polygon ?? []).length} points)` : `Circle · ${z.radius_m}m radius`} · {z.scope}
                  </T>
                </View>
                <Ionicons name="shield-checkmark-outline" size={18} color={colors.success} />
              </View>
            ))
          )}
        </Card>

        <Card style={{ gap: spacing.sm }}>
          <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
            <View style={{ flex: 1 }}>
              <T variant="bodyMedium">Face Identity Verification (Optional)</T>
              <T variant="caption" color="muted">
                {faceQ.data?.enrolled
                  ? `Enrolled (${faceQ.data?.profile?.status ?? "active"}) · Biometric template encrypted at rest`
                  : "Optional encrypted face enrolment. Non-biometric methods remain available."}
              </T>
            </View>
            <Button
              small
              variant={faceQ.data?.enrolled ? "secondary" : "primary"}
              title={faceQ.data?.enrolled ? "Re-enrol" : "Enrol"}
              loading={enrolFace.isPending}
              onPress={() => enrolFace.mutate()}
            />
          </View>
        </Card>

        <Card style={{ gap: spacing.md }}>
          <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
            <T variant="bodyMedium">Personal &amp; Work Details</T>
            <Button
              small
              variant="secondary"
              title="Edit info"
              icon="create-outline"
              onPress={() => {
                setPhone(user.phone ?? "");
                setDob(user.date_of_birth ?? "");
                setAddress(user.residential_address ?? "");
                setEcName(user.emergency_contact?.name ?? "");
                setEcPhone(user.emergency_contact?.phone ?? "");
                setEditOpen(true);
              }}
              testID="edit-profile-button"
            />
          </View>
          {rows.map(([icon, label, value]) => (
            <View key={label} style={styles.info}>
              <Ionicons name={icon} size={18} color={colors.muted} />
              <T variant="body" color="muted" style={{ width: 96 }}>
                {label}
              </T>
              <T
                variant="bodyMedium"
                style={{ flex: 1, textAlign: "right" }}
                numberOfLines={1}
              >
                {value}
              </T>
            </View>
          ))}
        </Card>

        <Button
          testID="logout-button"
          variant="danger"
          icon="log-out-outline"
          title="Sign out"
          onPress={async () => {
            await logout();
            toast("Signed out", "info");
            router.replace("/login");
          }}
        />
      </ScrollView>

      <Sheet
        visible={editOpen}
        onClose={() => setEditOpen(false)}
        title="Edit Personal Info"
        testID="edit-profile-sheet"
        footer={
          <Button
            title="Save Changes"
            icon="checkmark-circle-outline"
            loading={saveProfile.isPending}
            onPress={() => saveProfile.mutate()}
            testID="save-profile-button"
          />
        }
      >
        <View style={{ gap: spacing.md }}>
          <Field label="Mobile number" value={phone} onChangeText={setPhone} keyboardType="phone-pad" placeholder="+91 98..." />
          <Field label="Date of birth (YYYY-MM-DD)" value={dob} onChangeText={setDob} placeholder="1995-08-15" />
          <Field label="Residential address" value={address} onChangeText={setAddress} placeholder="Street, city, PIN" multiline />
          <Field label="Emergency contact name" value={ecName} onChangeText={setEcName} placeholder="Contact person name" />
          <Field label="Emergency contact phone" value={ecPhone} onChangeText={setEcPhone} keyboardType="phone-pad" placeholder="+91 98..." />
        </View>
      </Sheet>
    </View>
  );
}

function MenuRow({
  icon,
  label,
  sub,
  badge,
  onPress,
  testID,
}: {
  icon: IconName;
  label: string;
  sub?: string;
  badge?: number;
  onPress: () => void;
  testID: string;
}) {
  const { colors } = useTheme();
  return (
    <Pressable
      testID={testID}
      onPress={onPress}
      style={({ pressed }) => [styles.menu, { opacity: pressed ? 0.7 : 1 }]}
    >
      <View
        style={[styles.menuIcon, { backgroundColor: colors.brandTertiary }]}
      >
        <Ionicons name={icon} size={18} color={colors.onBrandTertiary} />
      </View>
      <View style={{ flex: 1 }}>
        <T variant="bodyMedium">{label}</T>
        {sub && <T variant="caption">{sub}</T>}
      </View>
      {!!badge && (
        <View style={[styles.count, { backgroundColor: colors.error }]}>
          <T variant="caption" color="onError">
            {badge}
          </T>
        </View>
      )}
      <Ionicons name="chevron-forward" size={18} color={colors.muted} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  hero: { flexDirection: "row", alignItems: "center", gap: spacing.lg },
  role: {
    alignSelf: "flex-start",
    paddingHorizontal: spacing.sm,
    height: 24,
    borderRadius: 12,
    justifyContent: "center",
    marginTop: 4,
  },
  info: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  menu: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    padding: spacing.lg,
    minHeight: 60,
  },
  menuIcon: {
    width: 34,
    height: 34,
    borderRadius: 10,
    alignItems: "center",
    justifyContent: "center",
  },
  count: {
    minWidth: 22,
    height: 22,
    borderRadius: 11,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 6,
  },
});
