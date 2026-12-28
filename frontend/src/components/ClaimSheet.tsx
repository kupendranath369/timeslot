import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { Image } from "expo-image";
import * as ImagePicker from "expo-image-picker";
import { useState } from "react";
import { Linking, Platform, Pressable, StyleSheet, View } from "react-native";

import { api, API_BASE, authHeaders } from "@/src/api";
import { DateField } from "@/src/components/calendar";
import { Button, ChipRow, Field, Sheet, T } from "@/src/components/ui";
import { useToast } from "@/src/toast";
import { radius, spacing, useTheme } from "@/src/theme";
import { uploadForm } from "@/src/utils/upload";

type Cat = "Travel" | "Food" | "Internet" | "Medical";

export function ClaimSheet({ visible, onClose }: { visible: boolean; onClose: () => void }) {
  const { colors } = useTheme();
  const toast = useToast();
  const qc = useQueryClient();
  const [cat, setCat] = useState<Cat>("Travel");
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState(dayjs().format("YYYY-MM-DD"));
  const [desc, setDesc] = useState("");
  const [asset, setAsset] = useState<ImagePicker.ImagePickerAsset | null>(null);
  const [error, setError] = useState("");
  const [blocked, setBlocked] = useState<null | "camera" | "library">(null);

  const [prevVisible, setPrevVisible] = useState(visible);
  if (visible !== prevVisible) {
    setPrevVisible(visible);
    if (visible) {
      setAmount("");
      setDesc("");
      setAsset(null);
      setError("");
      setBlocked(null);
      setDate(dayjs().format("YYYY-MM-DD"));
    }
  }

  async function pick(source: "camera" | "library") {
    setBlocked(null);
    if (Platform.OS !== "web") {
      const get = source === "camera" ? ImagePicker.getCameraPermissionsAsync : ImagePicker.getMediaLibraryPermissionsAsync;
      const req = source === "camera" ? ImagePicker.requestCameraPermissionsAsync : ImagePicker.requestMediaLibraryPermissionsAsync;
      let p = await get();
      if (!p.granted && p.canAskAgain) p = await req();
      if (!p.granted) {
        setBlocked(source);
        return;
      }
    }
    const opts: ImagePicker.ImagePickerOptions = { mediaTypes: ["images"], quality: 0.6 };
    const r = source === "camera" ? await ImagePicker.launchCameraAsync(opts) : await ImagePicker.launchImageLibraryAsync(opts);
    if (!r.canceled && r.assets[0]) setAsset(r.assets[0]);
  }

  const m = useMutation({
    mutationFn: async () => {
      let receipt_path: string | null = null;
      if (asset) {
        const nativeFile = (asset as any).file as Blob | undefined;
        const res = await uploadForm(`${API_BASE}/upload`, {
          headers: authHeaders(),
          files: {
            file: {
              uri: asset.uri,
              name: asset.fileName ?? (nativeFile as any)?.name ?? "receipt.jpg",
              mimeType: asset.mimeType ?? nativeFile?.type ?? "image/jpeg",
              file: nativeFile ?? null,
            },
          },
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(body?.detail ?? "Receipt upload failed");
        receipt_path = body.path;
      }
      return api("/claims", { body: { category: cat, amount: Number(amount), date, description: desc, receipt_path } });
    },
    onSuccess: () => {
      toast("Claim submitted");
      qc.invalidateQueries({ queryKey: ["claims"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      onClose();
    },
    onError: (e: Error) => setError(e.message),
  });

  const amt = Number(amount);
  const valid = amt > 0 && amt <= 500000;

  return (
    <Sheet
      visible={visible}
      onClose={onClose}
      title="New expense claim"
      testID="claim-sheet"
      footer={<Button testID="claim-submit-button" title="Submit claim" icon="send" disabled={!valid} loading={m.isPending} onPress={() => m.mutate()} />}
    >
      <ChipRow
        testID="claim-category"
        value={cat}
        onChange={setCat}
        options={[
          { key: "Travel", label: "Travel", icon: "car-outline" },
          { key: "Food", label: "Food", icon: "restaurant-outline" },
          { key: "Internet", label: "Internet", icon: "wifi-outline" },
          { key: "Medical", label: "Medical", icon: "medkit-outline" },
        ]}
      />
      <Field label="Amount (₹)" testID="claim-amount-input" value={amount} onChangeText={(t) => setAmount(t.replace(/[^0-9.]/g, ""))} keyboardType="decimal-pad" placeholder="0" />
      <DateField label="Expense date" value={date} onChange={setDate} testID="claim-date" isDisabled={(d) => d > dayjs().format("YYYY-MM-DD")} />
      <Field label="Description" testID="claim-description-input" value={desc} onChangeText={setDesc} placeholder="e.g. Cab to client office" />
      <View style={{ gap: spacing.xs }}>
        <T variant="label">Receipt</T>
        {asset ? (
          <View style={[styles.preview, { backgroundColor: colors.surfaceSecondary }]}>
            <Image source={{ uri: asset.uri }} style={styles.thumb} contentFit="cover" testID="claim-receipt-preview" />
            <View style={{ flex: 1 }}>
              <T variant="bodyMedium" numberOfLines={1}>
                {asset.fileName ?? "receipt.jpg"}
              </T>
              <T variant="caption">Ready to upload</T>
            </View>
            <Pressable testID="claim-remove-receipt" onPress={() => setAsset(null)} hitSlop={8}>
              <Ionicons name="trash-outline" size={20} color={colors.error} />
            </Pressable>
          </View>
        ) : (
          <View style={{ flexDirection: "row", gap: spacing.sm }}>
            {Platform.OS !== "web" && <Button testID="claim-camera-button" variant="secondary" icon="camera-outline" title="Camera" onPress={() => pick("camera")} style={{ flex: 1 }} />}
            <Button testID="claim-gallery-button" variant="secondary" icon="image-outline" title="Gallery" onPress={() => pick("library")} style={{ flex: 1 }} />
          </View>
        )}
        {blocked && (
          <View style={[styles.blocked, { backgroundColor: colors.warningSoft }]}>
            <T variant="caption" color="onSurface" style={{ flex: 1 }}>
              {blocked === "camera" ? "Camera" : "Photo"} access is off. Allow it to attach receipts.
            </T>
            <Button small testID="claim-open-settings-button" variant="secondary" title="Open Settings" onPress={() => Linking.openSettings()} />
          </View>
        )}
      </View>
      {!!error && (
        <T variant="bodyMedium" color="error" testID="claim-error">
          {error}
        </T>
      )}
    </Sheet>
  );
}

const styles = StyleSheet.create({
  preview: { flexDirection: "row", alignItems: "center", gap: spacing.md, padding: spacing.sm, borderRadius: radius.md },
  thumb: { width: 56, height: 56, borderRadius: radius.sm },
  blocked: { flexDirection: "row", alignItems: "center", gap: spacing.sm, padding: spacing.md, borderRadius: radius.md },
});
