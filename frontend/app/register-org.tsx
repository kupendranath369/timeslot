import { Ionicons } from "@react-native-vector-icons/ionicons";
import { Redirect, router } from "expo-router";
import { useState } from "react";
import { Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { StackHeader } from "@/src/components/StackHeader";
import { Button, Card, Field, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

const CATEGORIES = [
  "School / College",
  "University",
  "IT & Corporate",
  "Hospital & Healthcare",
  "Manufacturing",
  "Government / Public Sector",
  "Private Organisation",
  "Small & Medium Business",
];

export default function RegisterOrg() {
  const { user, ready } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();

  const [name, setName] = useState("");
  const [category, setCategory] = useState("IT & Corporate");
  const [regNo, setRegNo] = useState("");
  const [gstNo, setGstNo] = useState("");
  const [officialEmail, setOfficialEmail] = useState("");
  const [contactNumber, setContactNumber] = useState("");
  const [address, setAddress] = useState("");
  const [branchName, setBranchName] = useState("");
  const [branchCity, setBranchCity] = useState("");
  const [empCount, setEmpCount] = useState("50");
  const [website, setWebsite] = useState("");
  const [timezone, setTimezone] = useState("Asia/Kolkata");
  const [adminName, setAdminName] = useState("");
  const [adminEmail, setAdminEmail] = useState("");
  const [adminPhone, setAdminPhone] = useState("");
  const [adminPassword, setAdminPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState<any>(null);

  if (!ready) return null;
  if (!user || user.role !== "super_admin") return <Redirect href="/login" />;

  const valid =
    name.trim().length >= 2 &&
    officialEmail.includes("@") &&
    contactNumber.trim().length >= 6 &&
    address.trim().length >= 4 &&
    adminName.trim().length >= 2 &&
    adminEmail.includes("@") &&
    adminPassword.length >= 8;

  async function submit() {
    setError("");
    setBusy(true);
    try {
      const res = await api<any>("/organisations/register", {
        method: "POST",
        body: {
          name: name.trim(),
          category,
          registration_number: regNo.trim() || undefined,
          gst_number: gstNo.trim() || undefined,
          official_email: officialEmail.trim(),
          contact_number: contactNumber.trim(),
          registered_address: address.trim(),
          branch_locations: [
            {
              name: branchName.trim() || `${name.trim()} HQ`,
              city: branchCity.trim(),
              address: address.trim(),
              lat: 12.9352,
              lng: 77.6245,
              radius_m: 300,
            },
          ],
          employee_count_estimate: Math.max(1, parseInt(empCount || "25", 10) || 25),
          website: website.trim() || undefined,
          timezone: timezone.trim() || "Asia/Kolkata",
          admin_name: adminName.trim(),
          admin_email: adminEmail.trim(),
          admin_phone: adminPhone.trim(),
          admin_password: adminPassword,
        },
      });
      setCreated(res.organisation);
      toast("Organisation registered! Pending Super Admin activation.");
    } catch (e: any) {
      setError(e.message ?? "Registration failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="register-org-screen">
      <StackHeader title="Register Organisation" />
      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 720,
          width: "100%",
          alignSelf: "center",
        }}
      >
        {created ? (
          <Card style={{ gap: spacing.md }}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
              <Ionicons name="checkmark-circle" size={28} color={colors.success} />
              <T variant="h3">Registration Submitted</T>
            </View>
            <T variant="body" color="muted">
              Your organisation <T variant="bodyMedium">{created.name}</T> has been registered and is awaiting activation by the Clock-iN Super Admin.
            </T>
            <View style={[styles.codeBox, { backgroundColor: colors.surfaceSecondary }]}>
              <T variant="label">Organisation ID</T>
              <T variant="h3">{created.id}</T>
              <T variant="label" style={{ marginTop: spacing.sm }}>Employee Joining Code</T>
              <T variant="display" color="brandSecondary">{created.joining_code}</T>
            </View>
            <Button title="Back to Sign In" onPress={() => router.replace("/login")} />
          </Card>
        ) : (
          <>
            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Organisation Details</T>
              <Field label="Organisation name *" value={name} onChangeText={setName} placeholder="e.g. St. Xavier's College / Acme Tech Pvt Ltd" />
              <View style={{ gap: spacing.xs }}>
                <T variant="label">Organisation category</T>
                <View style={styles.chips}>
                  {CATEGORIES.map((c) => {
                    const active = category === c;
                    return (
                      <Pressable
                        key={c}
                        onPress={() => setCategory(c)}
                        style={[
                          styles.chip,
                          {
                            backgroundColor: active ? colors.brandPrimary : colors.surfaceSecondary,
                          },
                        ]}
                      >
                        <T variant="caption" color={active ? "#FFFFFF" : "onSurface"}>
                          {c}
                        </T>
                      </Pressable>
                    );
                  })}
                </View>
              </View>
              <View style={styles.row}>
                <View style={{ flex: 1 }}>
                  <Field label="Registration number (optional)" value={regNo} onChangeText={setRegNo} placeholder="CIN / Trust / Reg No." />
                </View>
                <View style={{ flex: 1 }}>
                  <Field label="GST number (optional)" value={gstNo} onChangeText={setGstNo} placeholder="29AABCC1234F1Z5" />
                </View>
              </View>
              <View style={styles.row}>
                <View style={{ flex: 1 }}>
                  <Field label="Official email *" value={officialEmail} onChangeText={setOfficialEmail} autoCapitalize="none" keyboardType="email-address" placeholder="info@organisation.org" />
                </View>
                <View style={{ flex: 1 }}>
                  <Field label="Contact number *" value={contactNumber} onChangeText={setContactNumber} keyboardType="phone-pad" placeholder="+91 9876543210" />
                </View>
              </View>
              <Field label="Registered address *" value={address} onChangeText={setAddress} placeholder="Full street address, city, PIN" multiline />
              <View style={styles.row}>
                <View style={{ flex: 1 }}>
                  <Field label="Primary branch / campus name" value={branchName} onChangeText={setBranchName} placeholder="Main Campus / HQ" />
                </View>
                <View style={{ flex: 1 }}>
                  <Field label="City" value={branchCity} onChangeText={setBranchCity} placeholder="Bengaluru" />
                </View>
              </View>
              <View style={styles.row}>
                <View style={{ flex: 1 }}>
                  <Field label="Estimated employees" value={empCount} onChangeText={setEmpCount} keyboardType="numeric" placeholder="50" />
                </View>
                <View style={{ flex: 1 }}>
                  <Field label="Time zone" value={timezone} onChangeText={setTimezone} placeholder="Asia/Kolkata" />
                </View>
              </View>
              <Field label="Official website (optional)" value={website} onChangeText={setWebsite} autoCapitalize="none" placeholder="https://example.org" />
            </Card>

            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Organisation Administrator</T>
              <Field label="Administrator full name *" value={adminName} onChangeText={setAdminName} placeholder="Principal / HR Director / Admin" />
              <View style={styles.row}>
                <View style={{ flex: 1 }}>
                  <Field label="Admin email *" value={adminEmail} onChangeText={setAdminEmail} autoCapitalize="none" keyboardType="email-address" placeholder="admin@organisation.org" />
                </View>
                <View style={{ flex: 1 }}>
                  <Field label="Admin phone" value={adminPhone} onChangeText={setAdminPhone} keyboardType="phone-pad" placeholder="+91 98..." />
                </View>
              </View>
              <Field label="Admin password (min 8 chars) *" value={adminPassword} onChangeText={setAdminPassword} secureTextEntry placeholder="••••••••" />
              {!!error && <T variant="bodyMedium" color="error">{error}</T>}
              <Button title="Register Organisation" icon="business-outline" disabled={!valid} loading={busy} onPress={submit} testID="register-org-submit" />
            </Card>
          </>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row", gap: spacing.sm, flexWrap: "wrap" },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  chip: { paddingHorizontal: spacing.md, paddingVertical: spacing.xs, borderRadius: radius.pill },
  codeBox: { padding: spacing.lg, borderRadius: radius.md, alignItems: "center", gap: 4 },
});
