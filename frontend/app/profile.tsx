import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as ImagePicker from "expo-image-picker";
import { router, useLocalSearchParams } from "expo-router";
import { ComponentProps, createElement, useState } from "react";
import { Platform, Pressable, ScrollView, StyleSheet, Text, useWindowDimensions, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import Svg, { Circle, Path } from "react-native-svg";

import { api, API_BASE, authHeaders, clearResourceTokenCache } from "@/src/api";
import { useAuth } from "@/src/auth";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { Avatar, Button, Field, T } from "@/src/components/ui";
import { radius, serifFont, spacing, useTheme } from "@/src/theme";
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

function ProfileBannerArtwork() {
  return (
    <Svg width={56} height={56} viewBox="0 0 56 56" fill="none" style={{ opacity: 0.7 }}>
      <Circle cx={34} cy={22} r={18} fill="#C6F0E8" />
      <Path d="M10 46C14 36 22 32 32 32C42 32 48 36 52 46" stroke="#0F766E" strokeWidth={1.4} strokeLinecap="round" />
      <Circle cx={32} cy={20} r={7} stroke="#0F766E" strokeWidth={1.4} />
    </Svg>
  );
}

function InfoRow({
  icon,
  label,
  value,
  last = false,
}: {
  icon: IconName;
  label: string;
  value: string;
  last?: boolean;
}) {
  return (
    <View
      style={[
        styles.infoRow,
        !last && { borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: "#E2E8F0" },
      ]}
    >
      <View style={styles.rowIcon}>
        <Ionicons name={icon} size={17} color="#2563EB" />
      </View>
      <View style={{ flex: 1, gap: 2 }}>
        <Text style={{ fontFamily: serifFont, fontSize: 12, color: "#64748B" }}>{label}</Text>
        <Text style={{ fontFamily: serifFont, fontSize: 15, fontWeight: "700", color: "#0F172A" }} numberOfLines={2}>
          {value || "—"}
        </Text>
      </View>
    </View>
  );
}

export default function Profile() {
  const { user, logout, refreshUser } = useAuth();
  const { colors } = useTheme();
  const { width } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();
  const params = useLocalSearchParams<{ tab?: string }>();

  const [activeTab, setActiveTab] = useState<ProfileTab>(() =>
    params.tab === "official" ? "official" : "personal",
  );
  const [prevParamTab, setPrevParamTab] = useState(params.tab);
  if (params.tab !== prevParamTab) {
    setPrevParamTab(params.tab);
    if (params.tab === "official" || params.tab === "personal") {
      setActiveTab(params.tab);
    }
  }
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

  const showMobileBottomBar = width < 900;

  return (
    <View style={{ flex: 1, backgroundColor: "#F8FAFC" }} testID="profile-screen">
      <AuthenticatedHeader
        title={activeTab === "official" ? "Official Profile" : "Personal Profile"}
        showBack
        right={
          <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
            <NotificationBell />
            <Avatar name={pUser?.name} email={pUser?.email} photoUrl={currentPhoto} size={36} />
          </View>
        }
      />
      <ScrollView
        contentContainerStyle={[
          styles.scrollContent,
          { paddingBottom: insets.bottom + (showMobileBottomBar ? 88 : spacing.xl) },
        ]}
      >
        {/* Light Aqua Illustrated Header Banner: Photograph, Full Name, Designation */}
        <View style={styles.aquaBanner} testID="profile-aqua-banner">
          <View style={styles.headerTop}>
            <Pressable onPress={pickAndUploadPhoto} disabled={photoBusy} testID="profile-photo-upload-btn">
              <Avatar
                name={pUser?.name}
                email={pUser?.email}
                photoUrl={currentPhoto}
                size={80}
              />
              <View style={styles.cameraBadge}>
                <Ionicons name="camera-outline" size={14} color="#FFFFFF" />
              </View>
            </Pressable>
            <View style={{ flex: 1, gap: 3 }}>
              <Text
                testID="profile-name"
                numberOfLines={2}
                style={{ fontFamily: serifFont, fontSize: 22, fontWeight: "700", color: "#0F172A" }}
              >
                {displayFullName || pUser?.name}
              </Text>
              <Text
                testID="profile-designation"
                numberOfLines={1}
                style={{ fontFamily: serifFont, fontSize: 15, color: "#475569" }}
              >
                {pUser?.designation || "Employee"}
              </Text>
              <Text
                testID="profile-emp-code"
                numberOfLines={1}
                style={{ fontFamily: serifFont, fontSize: 13, color: "#64748B" }}
              >
                {pUser?.employee_code}{pUser?.department ? ` · ${pUser.department}` : ""}
              </Text>
              {photoBusy ? (
                <Text testID="profile-photo-uploading" style={{ fontFamily: serifFont, fontSize: 12, color: "#2563EB", marginTop: 2 }}>
                  Optimising &amp; uploading photo...
                </Text>
              ) : (
                !!currentPhoto && (
                  <Pressable onPress={removePhoto} disabled={photoBusy} testID="remove-photo-button" style={{ alignSelf: "flex-start", marginTop: 2 }}>
                    <Text style={{ fontFamily: serifFont, fontSize: 12, color: "#DC2626" }}>
                      Remove photo
                    </Text>
                  </Pressable>
                )
              )}
            </View>
            <ProfileBannerArtwork />
          </View>
        </View>

        {/* Two Horizontal Tabs (White Card + Royal Blue Active) */}
        <View style={styles.tabBar} testID="profile-tab-bar">
          {(
            [
              ["personal", "Personal Profile", "person-outline"],
              ["official", "Official Profile", "briefcase-outline"],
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
                  active && { backgroundColor: "#2563EB" },
                ]}
              >
                <Ionicons
                  name={icon}
                  size={16}
                  color={active ? "#FFFFFF" : "#2563EB"}
                />
                <Text
                  style={{
                    fontFamily: serifFont,
                    fontSize: 14,
                    fontWeight: "700",
                    color: active ? "#FFFFFF" : "#0F172A",
                  }}
                  numberOfLines={1}
                >
                  {label}
                </Text>
              </Pressable>
            );
          })}
        </View>

        {/* TAB 1: PERSONAL INFORMATION */}
        {activeTab === "personal" && (
          <View style={{ gap: spacing.md }} testID="personal-info-tab">
            {/* Personal Details White Card */}
            <View style={styles.whiteCard}>
              <View style={styles.sectionHeader}>
                <Text style={styles.cardHeading}>Personal Details</Text>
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
                      title="Save"
                      loading={saveProfile.isPending}
                      onPress={() => saveProfile.mutate()}
                      testID="save-profile-button"
                    />
                  </View>
                )}
              </View>

              {!editing ? (
                <View>
                  <InfoRow icon="ribbon-outline" label="Prefix" value={pUser?.prefix || "—"} />
                  <InfoRow icon="person-outline" label="Full Name" value={pUser?.name || "—"} />
                  <InfoRow icon="male-female-outline" label="Gender" value={pUser?.gender || "—"} />
                  <InfoRow icon="calendar-outline" label="Date of Birth" value={fmtDDMMYYYY(pUser?.date_of_birth)} />
                  <InfoRow icon="water-outline" label="Blood Group" value={normalizeBloodGroup(pUser?.blood_group) || "—"} last />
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
            </View>

            {/* Emergency Contact White Card */}
            <View style={styles.whiteCard}>
              <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
                <Ionicons name="medkit-outline" size={18} color="#2563EB" />
                <Text style={styles.cardHeading}>Emergency Contact</Text>
              </View>
              {!editing ? (
                <View>
                  <InfoRow icon="person-circle-outline" label="Contact Name" value={pUser?.emergency_contact?.name || "—"} />
                  <InfoRow icon="people-outline" label="Relationship" value={pUser?.emergency_contact?.relation || "—"} />
                  <InfoRow icon="call-outline" label="Mobile Number" value={pUser?.emergency_contact?.phone || "—"} last />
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
            </View>

            {/* Current Residential Address White Card */}
            <View style={styles.whiteCard}>
              <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
                <Ionicons name="home-outline" size={18} color="#2563EB" />
                <Text style={styles.cardHeading}>Current Residential Address</Text>
              </View>
              {!editing ? (
                <View>
                  <InfoRow icon="location-outline" label="Address" value={formattedAddress} last={!addr.house_flat && !addr.street_locality && !addr.city_town_village && !addr.district && !addr.state && !addr.pin_code} />
                  {!!addr.house_flat && <InfoRow icon="business-outline" label="House / Flat Number" value={addr.house_flat} />}
                  {!!addr.street_locality && <InfoRow icon="map-outline" label="Street / Locality" value={addr.street_locality} />}
                  {!!addr.city_town_village && <InfoRow icon="navigate-outline" label="City / Town / Village" value={addr.city_town_village} />}
                  {!!addr.district && <InfoRow icon="compass-outline" label="District" value={addr.district} />}
                  {!!addr.state && <InfoRow icon="flag-outline" label="State" value={addr.state} />}
                  {!!addr.pin_code && <InfoRow icon="pin-outline" label="PIN Code" value={addr.pin_code} last />}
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
            </View>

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
          <View style={styles.whiteCard} testID="official-info-tab">
            <View style={styles.sectionHeader}>
              <Text style={styles.cardHeading}>Official Details</Text>
              <View style={styles.readonlyBadge}>
                <Ionicons name="lock-closed-outline" size={12} color="#2563EB" />
                <Text style={{ fontFamily: serifFont, fontSize: 12, color: "#475569" }}>
                  Managed by HR
                </Text>
              </View>
            </View>
            <View>
              <InfoRow icon="business-outline" label="Organisation Name" value={org?.name || "—"} />
              <InfoRow icon="mail-outline" label="Institutional Email" value={pUser?.email || "—"} />
              <InfoRow icon="id-card-outline" label="Employee ID" value={pUser?.employee_code || "—"} />
              <InfoRow icon="layers-outline" label="Department" value={pUser?.department || "—"} />
              <InfoRow icon="briefcase-outline" label="Designation" value={pUser?.designation || "—"} />
              <InfoRow icon="calendar-outline" label="Joining Date" value={fmtDDMMYYYY(pUser?.joining_date)} />
              <InfoRow icon="time-outline" label="Employment Type" value={pUser?.employment_type || "Full-time"} last />
            </View>
          </View>
        )}

        {/* Blue Outlined Sign Out Button */}
        <Pressable
          testID="logout-button"
          accessibilityRole="button"
          onPress={async () => {
            await logout();
            toast("Signed out", "info");
            router.replace("/login");
          }}
          style={({ pressed }) => [styles.signOutBtn, { opacity: pressed ? 0.8 : 1 }]}
        >
          <Ionicons name="log-out-outline" size={20} color="#2563EB" />
          <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: "#2563EB" }}>
            Sign Out
          </Text>
        </Pressable>
      </ScrollView>

      {/* Mobile Bottom Navigation (Home | Attendance | More — More highlighted) */}
      {showMobileBottomBar && (
        <View style={[styles.bottomBar, { paddingBottom: Math.max(insets.bottom, 8) }]} testID="profile-bottom-nav">
          <Pressable style={styles.bottomTab} onPress={() => router.replace("/(tabs)/" as any)}>
            <Ionicons name="home-outline" size={22} color="#0F172A" />
            <Text style={styles.bottomTabText}>Home</Text>
          </Pressable>
          <Pressable style={styles.bottomTab} onPress={() => router.replace("/(tabs)/attendance" as any)}>
            <Ionicons name="calendar-outline" size={22} color="#0F172A" />
            <Text style={styles.bottomTabText}>Attendance</Text>
          </Pressable>
          <Pressable style={styles.bottomTab} onPress={() => router.replace("/(tabs)/settings" as any)}>
            <Ionicons name="grid" size={22} color="#2563EB" />
            <Text style={[styles.bottomTabText, { color: "#2563EB" }]}>More</Text>
          </Pressable>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  scrollContent: {
    padding: spacing.lg,
    gap: spacing.md,
    maxWidth: 720,
    width: "100%",
    alignSelf: "center",
  },
  aquaBanner: {
    backgroundColor: "#DDF8F5",
    borderColor: "#C5ECE5",
    borderWidth: 1,
    borderRadius: 18,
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
    borderColor: "#FFFFFF",
    backgroundColor: "#2563EB",
    alignItems: "center",
    justifyContent: "center",
  },
  tabBar: {
    flexDirection: "row",
    padding: 4,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: "#E2E8F0",
    backgroundColor: "#FFFFFF",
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
    borderRadius: 10,
  },
  whiteCard: {
    backgroundColor: "#FFFFFF",
    borderColor: "#E2E8F0",
    borderWidth: 1,
    borderRadius: 16,
    padding: spacing.md,
    gap: spacing.sm,
  },
  cardHeading: {
    fontFamily: serifFont,
    fontSize: 18,
    fontWeight: "700",
    color: "#0F172A",
  },
  sectionHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacing.sm,
    paddingBottom: 4,
  },
  infoRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm + 2,
    paddingVertical: 10,
  },
  rowIcon: {
    width: 34,
    height: 34,
    borderRadius: 10,
    backgroundColor: "#EFF6FF",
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
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: radius.pill,
    backgroundColor: "#EFF6FF",
  },
  signOutBtn: {
    minHeight: 50,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: "#2563EB",
    backgroundColor: "#FFFFFF",
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
  bottomBar: {
    position: "absolute",
    left: 0,
    right: 0,
    bottom: 0,
    flexDirection: "row",
    backgroundColor: "#FFFFFF",
    borderTopWidth: 1,
    borderTopColor: "#E2E8F0",
    paddingTop: 8,
  },
  bottomTab: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    gap: 2,
  },
  bottomTabText: {
    fontFamily: serifFont,
    fontSize: 12,
    fontWeight: "700",
    color: "#0F172A",
  },
});
