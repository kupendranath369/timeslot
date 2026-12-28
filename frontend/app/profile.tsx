import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as ImagePicker from "expo-image-picker";
import { router } from "expo-router";
import { ComponentProps, createElement, useState } from "react";
import { Platform, Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, API_BASE, authHeaders, clearResourceTokenCache } from "@/src/api";
import { useAuth } from "@/src/auth";
import { StackHeader } from "@/src/components/StackHeader";
import { Avatar, Button, Card, Field, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import { optimizeProfilePhotoWeb, pickImageFileWeb } from "@/src/utils/image-optimize";
import { uploadForm } from "@/src/utils/upload";

type IconName = ComponentProps<typeof Ionicons>["name"];
type ProfileTab = "personal" | "official";

const PREFIX_OPTIONS = ["Prof.", "Dr.", "Mr.", "Ms.", "Mrs."] as const;
const GENDER_OPTIONS = ["Male", "Female", "Other", "Prefer not to disclose"] as const;
const BLOOD_GROUP_OPTIONS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-", "Unknown"] as const;

function normalizeBloodGroup(val?: string | null): string {
  if (!val) return "";
  const cleaned = val.trim().replace(/[\u2212\u2013\u2014]/g, "-");
  if (!cleaned) return "";
  if (/^(unknown|n\/a|na|none)$/i.test(cleaned)) return "Unknown";
  const compact = cleaned
    .replace(/\s+/g, "")
    .replace(/positive|\+ve/gi, "+")
    .replace(/negative|-ve/gi, "-")
    .toUpperCase();
  return (BLOOD_GROUP_OPTIONS as readonly string[]).includes(compact) ? compact : cleaned;
}

function fmtDDMMYYYY(iso?: string | null): string {
  if (!iso) return "—";
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (m) return `${m[3]}/${m[2]}/${m[1]}`;
  return iso;
}

function toIsoDate(val: string): string {
  const s = val.trim();
  if (!s) return "";
  const dmy = s.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
  if (dmy) return `${dmy[3]}-${dmy[2]}-${dmy[1]}`;
  return s;
}

function OptionChips({
  label,
  options,
  value,
  onSelect,
  optional = false,
}: {
  label: string;
  options: readonly string[];
  value: string;
  onSelect: (v: string) => void;
  optional?: boolean;
}) {
  const { colors } = useTheme();
  return (
    <View style={{ gap: 6 }}>
      <T variant="caption" color="muted">
        {label}
      </T>
      <View style={styles.chipWrap}>
        {options.map((opt) => {
          const active = value === opt;
          return (
            <Pressable
              key={opt}
              onPress={() => onSelect(active && optional ? "" : opt)}
              style={[
                styles.chip,
                {
                  backgroundColor: active ? colors.brandPrimary : colors.surfaceTertiary,
                  borderColor: active ? colors.brandPrimary : colors.border,
                },
              ]}
            >
              <T variant="caption" color={active ? "#FFFFFF" : "onSurface"}>
                {opt}
              </T>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

function InfoRow({ icon, label, value }: { icon: IconName; label: string; value: string }) {
  const { colors } = useTheme();
  return (
    <View style={styles.infoRow}>
      <View style={[styles.rowIcon, { backgroundColor: colors.surfaceTertiary }]}>
        <Ionicons name={icon} size={16} color={colors.brandPrimary} />
      </View>
      <View style={{ flex: 1 }}>
        <T variant="caption" color="muted">
          {label}
        </T>
        <T variant="bodyMedium" numberOfLines={2}>
          {value || "—"}
        </T>
      </View>
    </View>
  );
}

export default function Profile() {
  const { user, logout, refreshUser } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();

  const [activeTab, setActiveTab] = useState<ProfileTab>("personal");
  const [editing, setEditing] = useState(false);
  const [photoBusy, setPhotoBusy] = useState(false);
  const [localPhoto, setLocalPhoto] = useState<string | null>(null);

  // Edit draft state (initialized on Edit click)
  const [prefix, setPrefix] = useState("");
  const [fullName, setFullName] = useState("");
  const [gender, setGender] = useState("");
  const [dob, setDob] = useState(""); // YYYY-MM-DD for web date picker / DD/MM/YYYY accepted
  const [bloodGroup, setBloodGroup] = useState("");
  const [ecName, setEcName] = useState("");
  const [ecRelation, setEcRelation] = useState("");
  const [ecPhone, setEcPhone] = useState("");
  const [houseFlat, setHouseFlat] = useState("");
  const [streetLocality, setStreetLocality] = useState("");
  const [cityTownVillage, setCityTownVillage] = useState("");
  const [district, setDistrict] = useState("");
  const [stateName, setStateName] = useState("");
  const [pinCode, setPinCode] = useState("");

  const profileQ = useQuery({
    queryKey: ["my-profile"],
    queryFn: () => api<any>("/me/profile"),
    enabled: !!user,
  });

  const pUser = profileQ.data?.user ?? user;
  const org = profileQ.data?.organisation;

  const startEdit = () => {
    const addr = pUser?.address ?? {};
    setPrefix(pUser?.prefix ?? "");
    setFullName(pUser?.name ?? "");
    setGender(pUser?.gender ?? "");
    setDob(pUser?.date_of_birth ?? "");
    setBloodGroup(normalizeBloodGroup(pUser?.blood_group));
    setEcName(pUser?.emergency_contact?.name ?? "");
    setEcRelation(pUser?.emergency_contact?.relation ?? "");
    setEcPhone(pUser?.emergency_contact?.phone ?? "");
    setHouseFlat(addr.house_flat ?? "");
    setStreetLocality(addr.street_locality ?? pUser?.residential_address ?? "");
    setCityTownVillage(addr.city_town_village ?? "");
    setDistrict(addr.district ?? "");
    setStateName(addr.state ?? "");
    setPinCode(addr.pin_code ?? "");
    setEditing(true);
  };

  const saveProfile = useMutation({
    mutationFn: () =>
      api<any>("/me/profile", {
        method: "PATCH",
        body: {
          prefix,
          name: fullName.trim() || undefined,
          gender,
          date_of_birth: toIsoDate(dob),
          blood_group: normalizeBloodGroup(bloodGroup),
          emergency_contact: {
            name: ecName.trim(),
            relation: ecRelation.trim(),
            phone: ecPhone.trim(),
          },
          address: {
            house_flat: houseFlat.trim(),
            street_locality: streetLocality.trim(),
            city_town_village: cityTownVillage.trim(),
            district: district.trim(),
            state: stateName.trim(),
            pin_code: pinCode.trim(),
          },
        },
      }),
    onSuccess: async () => {
      setEditing(false);
      await refreshUser();
      qc.invalidateQueries({ queryKey: ["my-profile"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      toast("Personal information updated");
    },
    onError: (e: any) => toast(e.message ?? "Could not update profile", "error"),
  });

  const pickAndUploadPhoto = async () => {
    if (photoBusy) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | null = null;
    try {
      let uploadUri = "";
      let uploadName = "avatar.jpg";
      let uploadMime = "image/jpeg";
      let uploadBlob: Blob | null = null;

      if (Platform.OS === "web") {
        // Trigger direct synchronous <input type="file"> within user gesture (Android Chrome & iOS Safari safe)
        const pickedFile = await pickImageFileWeb();
        if (!pickedFile) return;

        setPhotoBusy(true);
        const optimized = await optimizeProfilePhotoWeb(pickedFile, pickedFile.name);
        uploadBlob = optimized.blob;
        uploadName = optimized.fileName;
        uploadMime = optimized.mimeType;
        uploadUri = "";
      } else {
        const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
        if (!perm.granted) {
          toast("Please allow photo library access to upload your profile picture", "error");
          return;
        }
        const picked = await ImagePicker.launchImageLibraryAsync({
          mediaTypes: ["images"],
          allowsEditing: true,
          aspect: [1, 1],
          quality: 0.75,
        });
        if (picked.canceled || !picked.assets?.length) return;
        const asset = picked.assets[0];
        const mime = (asset.mimeType || "").toLowerCase().split(";")[0].trim();
        const allowedMimes = ["image/jpeg", "image/jpg", "image/png", "image/webp"];
        if (mime && !allowedMimes.includes(mime)) {
          toast("Please upload a JPG, PNG, or WebP image.", "error");
          return;
        }
        if ((asset.fileSize ?? 0) > 3 * 1024 * 1024) {
          toast("Profile photo is too large (maximum 3 MB).", "error");
          return;
        }
        setPhotoBusy(true);
        const ext = mime === "image/png" ? "png" : mime === "image/webp" ? "webp" : "jpg";
        uploadUri = asset.uri;
        uploadName = asset.fileName || `avatar.${ext}`;
        uploadMime = mime || "image/jpeg";
      }

      if (Platform.OS === "web" && typeof navigator !== "undefined" && navigator.onLine === false) {
        throw new Error("You appear to be offline. Please check your mobile data or Wi-Fi and try again.");
      }

      timer = setTimeout(() => controller.abort(), 45_000);
      const res = await uploadForm(`${API_BASE}/me/photo`, {
        headers: authHeaders(),
        files: {
          file: {
            uri: uploadUri,
            name: uploadName,
            mimeType: uploadMime,
            file: uploadBlob,
          },
        },
        signal: controller.signal,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (res.status === 401 || res.status === 403) {
          throw new Error(data.detail ?? "Session expired. Please sign in again.");
        }
        if (res.status === 413) {
          throw new Error("Profile photo is too large (maximum 3 MB).");
        }
        throw new Error(data.detail ?? `Photo upload failed (HTTP ${res.status}).`);
      }
      clearResourceTokenCache();
      setLocalPhoto(data.profile_photo_url);
      await refreshUser();
      qc.invalidateQueries({ queryKey: ["my-profile"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["dashboard-summary"] });
      toast("Profile photo updated");
    } catch (e: any) {
      if (e?.name === "AbortError") {
        toast("Photo upload timed out on a slow connection. Please try again.", "error");
      } else if (typeof e?.message === "string" && /failed to fetch|network request failed/i.test(e.message)) {
        toast("Network error while uploading photo. Please check your connection and try again.", "error");
      } else {
        toast(e?.message ?? "Could not upload photo", "error");
      }
    } finally {
      if (timer) clearTimeout(timer);
      setPhotoBusy(false);
    }
  };

  const removePhoto = async () => {
    try {
      setPhotoBusy(true);
      await api("/me/photo", { method: "DELETE" });
      clearResourceTokenCache();
      setLocalPhoto(null);
      await refreshUser();
      qc.invalidateQueries({ queryKey: ["my-profile"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["dashboard-summary"] });
      toast("Profile photo removed", "info");
    } catch (e: any) {
      toast(e.message ?? "Could not remove photo", "error");
    } finally {
      setPhotoBusy(false);
    }
  };

  if (!user) return null;

  const currentPhoto = localPhoto !== null ? localPhoto : (pUser?.profile_photo_url ?? null);
  const displayFullName = [pUser?.prefix, pUser?.name].filter(Boolean).join(" ");
  const addr = pUser?.address ?? {};
  const formattedAddress =
    [addr.house_flat, addr.street_locality, addr.city_town_village, addr.district, addr.state]
      .filter((x) => x && String(x).trim())
      .join(", ") +
    (addr.pin_code ? ` - ${addr.pin_code}` : "") ||
    pUser?.residential_address ||
    "—";

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="profile-screen">
      <StackHeader title="Profile" />
      <ScrollView
        contentContainerStyle={[
          styles.scrollContent,
          { paddingBottom: insets.bottom + spacing.xl },
        ]}
      >
        {/* Top Header Card: Photograph, Full Name, Designation */}
        <Card style={styles.headerCard}>
          <View style={styles.headerTop}>
            <Pressable onPress={pickAndUploadPhoto} disabled={photoBusy} testID="profile-photo-upload-btn">
              <Avatar
                name={pUser?.name}
                email={pUser?.email}
                photoUrl={currentPhoto}
                size={84}
              />
              <View
                style={[
                  styles.cameraBadge,
                  { backgroundColor: colors.brandPrimary, borderColor: colors.surfaceSecondary },
                ]}
              >
                <Ionicons name="camera" size={14} color="#FFFFFF" />
              </View>
            </Pressable>
            <View style={{ flex: 1, gap: 3 }}>
              <T variant="h2" testID="profile-name" numberOfLines={2}>
                {displayFullName || pUser?.name}
              </T>
              <T variant="body" color="muted" testID="profile-designation" numberOfLines={1}>
                {pUser?.designation || "Employee"}
              </T>
              <T variant="caption" color="muted" testID="profile-emp-code" numberOfLines={1}>
                {pUser?.employee_code}{pUser?.department ? ` · ${pUser.department}` : ""}
              </T>
              {photoBusy ? (
                <T variant="caption" color="brandPrimary" testID="profile-photo-uploading" style={{ marginTop: 2 }}>
                  Optimising &amp; uploading photo...
                </T>
              ) : (
                !!currentPhoto && (
                  <Pressable onPress={removePhoto} disabled={photoBusy} testID="remove-photo-button" style={{ alignSelf: "flex-start", marginTop: 2 }}>
                    <T variant="caption" color="error">
                      Remove photo
                    </T>
                  </Pressable>
                )
              )}
            </View>
          </View>
        </Card>

        {/* Two Horizontal Tabs */}
        <View
          style={[
            styles.tabBar,
            { backgroundColor: colors.surfaceSecondary, borderColor: colors.border },
          ]}
          testID="profile-tab-bar"
        >
          {(
            [
              ["personal", "Personal Information", "person-outline"],
              ["official", "Official Information", "briefcase-outline"],
            ] as [ProfileTab, string, IconName][]
          ).map(([key, label, icon]) => {
            const active = activeTab === key;
            return (
              <Pressable
                key={key}
                onPress={() => {
                  setActiveTab(key);
                  if (key === "official") setEditing(false);
                }}
                testID={`profile-tab-${key}`}
                style={[
                  styles.tabBtn,
                  active && { backgroundColor: colors.brandPrimary },
                ]}
              >
                <Ionicons
                  name={icon}
                  size={16}
                  color={active ? "#FFFFFF" : colors.muted}
                />
                <T
                  variant="bodyMedium"
                  color={active ? "#FFFFFF" : "onSurface"}
                  style={{ fontSize: 13 }}
                  numberOfLines={1}
                >
                  {label}
                </T>
              </Pressable>
            );
          })}
        </View>

        {/* TAB 1: PERSONAL INFORMATION */}
        {activeTab === "personal" && (
          <View style={{ gap: spacing.md }} testID="personal-info-tab">
            {/* Personal Details Card */}
            <Card style={{ gap: spacing.md }}>
              <View style={styles.sectionHeader}>
                <T variant="bodyMedium">Personal Details</T>
                {!editing ? (
                  <Button
                    small
                    variant="secondary"
                    icon="create-outline"
                    title="Edit"
                    onPress={startEdit}
                    testID="edit-profile-button"
                  />
                ) : (
                  <View style={{ flexDirection: "row", gap: spacing.xs }}>
                    <Button
                      small
                      variant="secondary"
                      title="Cancel"
                      onPress={() => setEditing(false)}
                      testID="cancel-edit-profile-button"
                    />
                    <Button
                      small
                      icon="checkmark-outline"
                      title="Save Changes"
                      loading={saveProfile.isPending}
                      onPress={() => saveProfile.mutate()}
                      testID="save-profile-button"
                    />
                  </View>
                )}
              </View>

              {!editing ? (
                <View style={styles.gridRows}>
                  <InfoRow icon="ribbon-outline" label="Prefix" value={pUser?.prefix || "—"} />
                  <InfoRow icon="person-outline" label="Full Name" value={pUser?.name || "—"} />
                  <InfoRow icon="male-female-outline" label="Gender" value={pUser?.gender || "—"} />
                  <InfoRow icon="calendar-outline" label="Date of Birth" value={fmtDDMMYYYY(pUser?.date_of_birth)} />
                  <InfoRow icon="water-outline" label="Blood Group" value={normalizeBloodGroup(pUser?.blood_group) || "—"} />
                </View>
              ) : (
                <View style={{ gap: spacing.md }}>
                  <OptionChips
                    label="Prefix"
                    options={PREFIX_OPTIONS}
                    value={prefix}
                    onSelect={setPrefix}
                    optional
                  />
                  <View style={{ gap: 4 }}>
                    <Field
                      label="Full Name"
                      value={fullName}
                      onChangeText={setFullName}
                      placeholder="Full Name"
                      testID="input-full-name"
                    />
                  </View>
                  <OptionChips
                    label="Gender"
                    options={GENDER_OPTIONS}
                    value={gender}
                    onSelect={setGender}
                    optional
                  />
                  <View style={{ gap: 6 }}>
                    <T variant="caption" color="muted">
                      Date of Birth (DD/MM/YYYY)
                    </T>
                    {Platform.OS === "web" ? (
                      createElement("input", {
                        type: "date",
                        value: toIsoDate(dob),
                        onChange: (e: any) => setDob(e.target.value),
                        "data-testid": "input-dob",
                        style: {
                          width: "100%",
                          padding: "10px 12px",
                          borderRadius: 12,
                          border: `1px solid ${colors.border}`,
                          backgroundColor: colors.surfaceTertiary,
                          color: colors.onSurface,
                          fontSize: 14,
                          boxSizing: "border-box",
                        },
                      })
                    ) : (
                      <Field
                        label="Date of Birth"
                        value={dob}
                        onChangeText={setDob}
                        placeholder="DD/MM/YYYY"
                        testID="input-dob"
                      />
                    )}
                  </View>
                  <OptionChips
                    label="Blood Group (Optional)"
                    options={BLOOD_GROUP_OPTIONS}
                    value={bloodGroup}
                    onSelect={setBloodGroup}
                    optional
                  />
                </View>
              )}
            </Card>

            {/* Emergency Contact Card */}
            <Card style={{ gap: spacing.md }}>
              <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                <Ionicons name="medkit-outline" size={16} color={colors.brandPrimary} />
                <T variant="bodyMedium">Emergency Contact</T>
              </View>
              {!editing ? (
                <View style={styles.gridRows}>
                  <InfoRow icon="person-circle-outline" label="Contact Name" value={pUser?.emergency_contact?.name || "—"} />
                  <InfoRow icon="people-outline" label="Relationship" value={pUser?.emergency_contact?.relation || "—"} />
                  <InfoRow icon="call-outline" label="Mobile Number" value={pUser?.emergency_contact?.phone || "—"} />
                </View>
              ) : (
                <View style={{ gap: spacing.sm }}>
                  <Field
                    label="Emergency Contact Name (Optional)"
                    value={ecName}
                    onChangeText={setEcName}
                    placeholder="Full name"
                    testID="input-ec-name"
                  />
                  <Field
                    label="Relationship (Optional)"
                    value={ecRelation}
                    onChangeText={setEcRelation}
                    placeholder="e.g. Spouse, Parent, Sibling"
                    testID="input-ec-relation"
                  />
                  <Field
                    label="Emergency Contact Mobile Number (Optional)"
                    value={ecPhone}
                    onChangeText={setEcPhone}
                    keyboardType="phone-pad"
                    placeholder="+91 98..."
                    testID="input-ec-phone"
                  />
                </View>
              )}
            </Card>

            {/* Current Residential Address Card */}
            <Card style={{ gap: spacing.md }}>
              <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                <Ionicons name="home-outline" size={16} color={colors.brandPrimary} />
                <T variant="bodyMedium">Current Residential Address</T>
              </View>
              {!editing ? (
                <View style={styles.gridRows}>
                  <InfoRow icon="location-outline" label="Address" value={formattedAddress} />
                  {!!addr.house_flat && <InfoRow icon="business-outline" label="House / Flat Number" value={addr.house_flat} />}
                  {!!addr.street_locality && <InfoRow icon="map-outline" label="Street / Locality" value={addr.street_locality} />}
                  {!!addr.city_town_village && <InfoRow icon="navigate-outline" label="City / Town / Village" value={addr.city_town_village} />}
                  {!!addr.district && <InfoRow icon="compass-outline" label="District" value={addr.district} />}
                  {!!addr.state && <InfoRow icon="flag-outline" label="State" value={addr.state} />}
                  {!!addr.pin_code && <InfoRow icon="pin-outline" label="PIN Code" value={addr.pin_code} />}
                </View>
              ) : (
                <View style={{ gap: spacing.sm }}>
                  <Field
                    label="House / Flat Number"
                    value={houseFlat}
                    onChangeText={setHouseFlat}
                    placeholder="e.g. Flat 402, Plot 12"
                    testID="input-addr-house"
                  />
                  <Field
                    label="Street / Locality"
                    value={streetLocality}
                    onChangeText={setStreetLocality}
                    placeholder="Street name, colony, landmark"
                    testID="input-addr-street"
                  />
                  <Field
                    label="City / Town / Village"
                    value={cityTownVillage}
                    onChangeText={setCityTownVillage}
                    placeholder="City / Town / Village"
                    testID="input-addr-city"
                  />
                  <Field
                    label="District"
                    value={district}
                    onChangeText={setDistrict}
                    placeholder="District"
                    testID="input-addr-district"
                  />
                  <Field
                    label="State"
                    value={stateName}
                    onChangeText={setStateName}
                    placeholder="State"
                    testID="input-addr-state"
                  />
                  <Field
                    label="PIN Code"
                    value={pinCode}
                    onChangeText={setPinCode}
                    keyboardType="number-pad"
                    placeholder="6-digit PIN code"
                    testID="input-addr-pin"
                  />
                </View>
              )}
            </Card>

            {editing && (
              <Button
                title="Save Changes"
                icon="checkmark-circle-outline"
                loading={saveProfile.isPending}
                onPress={() => saveProfile.mutate()}
                testID="save-profile-bottom-button"
              />
            )}
          </View>
        )}

        {/* TAB 2: OFFICIAL INFORMATION (Strictly Read-Only for Employees) */}
        {activeTab === "official" && (
          <Card style={{ gap: spacing.md }} testID="official-info-tab">
            <View style={styles.sectionHeader}>
              <T variant="bodyMedium">Official Information</T>
              <View style={[styles.readonlyBadge, { backgroundColor: colors.surfaceTertiary }]}>
                <Ionicons name="lock-closed-outline" size={12} color={colors.muted} />
                <T variant="caption" color="muted">
                  Managed by HR
                </T>
              </View>
            </View>
            <View style={styles.gridRows}>
              <InfoRow icon="business-outline" label="Organisation Name" value={org?.name || "—"} />
              <InfoRow icon="mail-outline" label="Employee Email ID" value={pUser?.email || "—"} />
              <InfoRow icon="id-card-outline" label="Employee ID" value={pUser?.employee_code || "—"} />
              <InfoRow icon="layers-outline" label="Department" value={pUser?.department || "—"} />
              <InfoRow icon="briefcase-outline" label="Designation" value={pUser?.designation || "—"} />
              <InfoRow icon="calendar-outline" label="Joining Date" value={fmtDDMMYYYY(pUser?.joining_date)} />
              <InfoRow icon="time-outline" label="Employment Type" value={pUser?.employment_type || "Full-time"} />
            </View>
          </Card>
        )}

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
    </View>
  );
}

const styles = StyleSheet.create({
  scrollContent: {
    padding: spacing.lg,
    gap: spacing.md,
    maxWidth: 680,
    width: "100%",
    alignSelf: "center",
  },
  headerCard: {
    padding: spacing.md,
  },
  headerTop: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
  },
  cameraBadge: {
    position: "absolute",
    right: -2,
    bottom: -2,
    width: 28,
    height: 28,
    borderRadius: 14,
    borderWidth: 2,
    alignItems: "center",
    justifyContent: "center",
  },
  tabBar: {
    flexDirection: "row",
    padding: 4,
    borderRadius: radius.lg,
    borderWidth: 1,
    gap: 4,
  },
  tabBtn: {
    flex: 1,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 6,
    paddingVertical: 10,
    paddingHorizontal: 10,
    borderRadius: radius.md,
  },
  sectionHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacing.sm,
  },
  gridRows: {
    gap: spacing.sm,
  },
  infoRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
  },
  rowIcon: {
    width: 34,
    height: 34,
    borderRadius: 10,
    alignItems: "center",
    justifyContent: "center",
  },
  chipWrap: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 6,
  },
  chip: {
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: radius.pill,
    borderWidth: 1,
  },
  readonlyBadge: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: radius.pill,
  },
});
