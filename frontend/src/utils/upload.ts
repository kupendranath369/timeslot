// Multipart upload that works in BOTH runtimes. Use this for every file upload; never
// build the FormData part yourself.
//
//   import { uploadForm } from "@/src/utils/upload";
//   const res = await uploadForm(`${BACKEND_URL}/api/photos`, {
//     fields: { caption },
//     files: { image: { uri: asset.uri, name: "photo.jpg", mimeType: asset.mimeType } },
//   });
//
// Why: on a phone the global fetch is `expo/fetch` (SDK 54+), which rejects the old RN
// `{ uri, name, type }` part with "Unsupported FormDataPart implementation". The web
// preview accepts that shape, so the bug only shows on a device. Never set Content-Type:
// the runtime adds the multipart boundary. No extra dependency: `expo/fetch` reads
// `file://` on iOS and Android itself (React Native's own fetch cannot on Android).

import { Platform } from "react-native";
import { fetch as expoFetch } from "expo/fetch";

export type LocalFile = {
  uri: string; // asset.uri from expo-image-picker / expo-document-picker / expo-audio
  name?: string; // "photo.jpg"; last path segment of uri when omitted
  mimeType?: string; // asset.mimeType, e.g. "image/jpeg"
  file?: Blob | null; // native browser File/Blob provided by expo-image-picker on web
};

export type UploadOptions = {
  files: Record<string, LocalFile>; // form field name -> file
  fields?: Record<string, string>;
  method?: "POST" | "PUT";
  headers?: Record<string, string>; // auth only; never Content-Type
  signal?: AbortSignal;
};

export function fileNameFor(file: LocalFile): string {
  if (file.name) return file.name;
  if (file.uri.startsWith("data:")) {
    const mime = file.mimeType || file.uri.slice(5).split(";")[0] || "image/png";
    const ext = mime.split("/")[1]?.replace("jpeg", "jpg") || "bin";
    return `upload.${ext}`;
  }
  return file.uri.split("?")[0].split("/").pop() || "file";
}

/**
 * Decode a `data:` URI into a Blob purely in memory without calling `fetch()`.
 * Required on web under strict Content-Security-Policy (`connect-src` without `data:`),
 * where `fetch("data:...")` is blocked by the browser with `TypeError: Failed to fetch`.
 */
export function dataUriToBlob(uri: string, fallbackMimeType?: string): Blob {
  const commaIdx = uri.indexOf(",");
  if (commaIdx < 0) {
    throw new Error("Invalid data URI for file upload.");
  }
  const meta = uri.slice(5, commaIdx);
  const payload = uri.slice(commaIdx + 1);
  const isBase64 = /;base64/i.test(meta);
  const parsedMime = meta.split(";")[0]?.trim() || "";
  const mime = fallbackMimeType || parsedMime || "application/octet-stream";

  if (isBase64) {
    const binary = globalThis.atob(payload.replace(/\s+/g, ""));
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    return new Blob([bytes], { type: mime });
  }
  return new Blob([decodeURIComponent(payload)], { type: mime });
}

// Turn a local file into a part that the current runtime's fetch can serialise.
export async function toFormDataPart(file: LocalFile): Promise<Blob> {
  if (Platform.OS === "web") {
    // 1. Prefer the native browser File/Blob directly when provided by expo-image-picker (zero fetch()).
    if (typeof Blob !== "undefined" && file.file instanceof Blob) {
      const type = file.mimeType || file.file.type;
      return type && type !== file.file.type ? new Blob([file.file], { type }) : file.file;
    }
    // 2. Decode data: URIs purely in-memory so strict CSP connect-src never blocks uploads.
    if (file.uri.startsWith("data:")) {
      return dataUriToBlob(file.uri, file.mimeType);
    }
    // 3. Fallback for blob: or http(s): URIs when no native File object is attached.
    const blob = await (await fetch(file.uri)).blob();
    const type = file.mimeType || blob.type;
    return type && type !== blob.type ? new Blob([blob], { type }) : blob;
  }
  // Native: read the local file through expo/fetch (never the RN fetch) and append the Blob.
  const blob = await (await expoFetch(file.uri)).blob();
  return file.mimeType && file.mimeType !== blob.type ? new Blob([blob], { type: file.mimeType }) : blob;
}

const DEFAULT_UPLOAD_TIMEOUT_MS = 45_000;

export async function uploadForm(url: string, opts: UploadOptions): Promise<Response> {
  const form = new FormData();
  for (const [k, v] of Object.entries(opts.fields ?? {})) form.append(k, v);
  for (const [field, file] of Object.entries(opts.files)) {
    form.append(field, await toFormDataPart(file), fileNameFor(file));
  }
  const ownController = !opts.signal && typeof AbortController !== "undefined" ? new AbortController() : null;
  const timer = ownController ? setTimeout(() => ownController.abort(), DEFAULT_UPLOAD_TIMEOUT_MS) : null;
  const init = {
    method: opts.method ?? "POST",
    body: form,
    headers: opts.headers, // the runtime adds the multipart boundary
    signal: opts.signal ?? ownController?.signal,
  };
  try {
    // Branch the call, not the function reference: the two fetches have different RequestInit types.
    return await (Platform.OS === "web" ? fetch(url, init) : expoFetch(url, init));
  } finally {
    if (timer) clearTimeout(timer);
  }
}
