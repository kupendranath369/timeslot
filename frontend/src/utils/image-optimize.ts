/**
 * Client-side mobile-safe image optimisation & validation utilities.
 *
 * - Resizes large mobile camera photographs to at most 1024x1024px (preserving aspect ratio).
 * - Compresses supported images toward <= 500 KB without unnecessarily degrading quality.
 * - Preserves EXIF orientation via browser-native createImageBitmap / HTMLImageElement decoding.
 * - Operates purely in-memory on File/Blob objects (zero fetch(data:) calls; 100% strict-CSP safe).
 */

export const PROFILE_PHOTO_MAX_DIMENSION = 1024;
export const PROFILE_PHOTO_TARGET_BYTES = 500 * 1024; // 500 KB target
export const PROFILE_PHOTO_HARD_LIMIT_BYTES = 3 * 1024 * 1024; // 3 MB backend limit
export const SUPPORTED_IMAGE_MIMES = new Set(["image/jpeg", "image/jpg", "image/png", "image/webp"]);

export interface TargetDimensions {
  width: number;
  height: number;
  resized: boolean;
}

/**
 * Compute aspect-ratio-preserving dimensions bounded by `maxDim x maxDim`.
 * Never upscales images that are already within bounds.
 */
export function computeBoundedDimensions(
  srcWidth: number,
  srcHeight: number,
  maxDim: number = PROFILE_PHOTO_MAX_DIMENSION,
): TargetDimensions {
  if (srcWidth <= 0 || srcHeight <= 0) {
    return { width: 0, height: 0, resized: false };
  }
  if (srcWidth <= maxDim && srcHeight <= maxDim) {
    return { width: srcWidth, height: srcHeight, resized: false };
  }
  const scale = Math.min(maxDim / srcWidth, maxDim / srcHeight);
  return {
    width: Math.max(1, Math.round(srcWidth * scale)),
    height: Math.max(1, Math.round(srcHeight * scale)),
    resized: true,
  };
}

/**
 * Infer a normalized image MIME type from browser File.type or filename extension.
 * Android gallery content providers occasionally return an empty `file.type`.
 */
export function inferImageMime(rawType?: string | null, fileName?: string | null): string {
  const cleaned = (rawType || "").toLowerCase().split(";")[0].trim();
  if (cleaned === "image/jpg") return "image/jpeg";
  if (cleaned) return cleaned;

  const lowerName = (fileName || "").toLowerCase();
  if (lowerName.endsWith(".jpg") || lowerName.endsWith(".jpeg")) return "image/jpeg";
  if (lowerName.endsWith(".png")) return "image/png";
  if (lowerName.endsWith(".webp")) return "image/webp";
  if (lowerName.endsWith(".heic") || lowerName.endsWith(".heif")) return "image/heic";
  return "";
}

export function isUnsupportedExplicitMime(mime: string): boolean {
  if (!mime) return false;
  if (SUPPORTED_IMAGE_MIMES.has(mime)) return false;
  // Allow HEIC/HEIF/GIF/BMP to be attempted through browser decode -> JPEG conversion,
  // but reject obvious non-image formats immediately.
  if (mime.startsWith("image/")) return false;
  return true;
}

export interface OptimizedImageResult {
  blob: Blob;
  mimeType: "image/jpeg" | "image/png" | "image/webp";
  fileName: string;
  width: number;
  height: number;
  originalBytes: number;
  optimizedBytes: number;
  wasOptimized: boolean;
}

function canvasToBlob(canvas: HTMLCanvasElement, mime: string, quality: number): Promise<Blob | null> {
  return new Promise((resolve) => {
    canvas.toBlob((b) => resolve(b), mime, quality);
  });
}

async function decodeImageForCanvas(
  blob: Blob,
): Promise<{ width: number; height: number; draw: (ctx: CanvasRenderingContext2D, w: number, h: number) => void; cleanup: () => void }> {
  // Prefer createImageBitmap (respects EXIF orientation automatically in modern Chrome/Safari/Firefox
  // and does not require creating a blob: URL).
  if (typeof globalThis.createImageBitmap === "function") {
    try {
      const bmp = await globalThis.createImageBitmap(blob);
      return {
        width: bmp.width,
        height: bmp.height,
        draw: (ctx, w, h) => ctx.drawImage(bmp, 0, 0, w, h),
        cleanup: () => {
          try {
            bmp.close();
          } catch {
            // ignore
          }
        },
      };
    } catch {
      // Fall through to HTMLImageElement fallback
    }
  }

  return new Promise((resolve, reject) => {
    const objectUrl = URL.createObjectURL(blob);
    const img = new Image();
    img.onload = () => {
      resolve({
        width: img.naturalWidth || img.width,
        height: img.naturalHeight || img.height,
        draw: (ctx, w, h) => ctx.drawImage(img, 0, 0, w, h),
        cleanup: () => URL.revokeObjectURL(objectUrl),
      });
    };
    img.onerror = () => {
      URL.revokeObjectURL(objectUrl);
      reject(new Error("UNSUPPORTED_IMAGE_DECODE"));
    };
    img.src = objectUrl;
  });
}

/**
 * Optimise a browser File/Blob for profile photograph upload:
 * - Resizes to <= 1024x1024 preserving aspect ratio & EXIF orientation.
 * - Compresses toward <= 500 KB using iterative JPEG quality steps.
 * - Preserves small PNG/WebP files already within dimensions and target size.
 */
export async function optimizeProfilePhotoWeb(
  file: Blob,
  originalFileName?: string,
  options?: {
    maxDimension?: number;
    targetBytes?: number;
    hardLimitBytes?: number;
  },
): Promise<OptimizedImageResult> {
  const maxDim = options?.maxDimension ?? PROFILE_PHOTO_MAX_DIMENSION;
  const targetBytes = options?.targetBytes ?? PROFILE_PHOTO_TARGET_BYTES;
  const hardLimitBytes = options?.hardLimitBytes ?? PROFILE_PHOTO_HARD_LIMIT_BYTES;

  const mime = inferImageMime(file.type, originalFileName);
  if (isUnsupportedExplicitMime(mime)) {
    throw new Error("Unsupported file format. Please select a JPG, PNG, or WebP image.");
  }

  const baseName = (originalFileName || "avatar").replace(/\.[^.]+$/, "") || "avatar";
  let decoded;
  try {
    decoded = await decodeImageForCanvas(file);
  } catch {
    if (mime === "image/heic" || mime === "image/heif") {
      throw new Error("HEIC images are not supported by this browser. Please select a JPG, PNG, or WebP photo.");
    }
    throw new Error("Could not read this image file. Please choose a valid JPG, PNG, or WebP photo.");
  }

  try {
    const { width, height, resized } = computeBoundedDimensions(decoded.width, decoded.height, maxDim);
    if (width <= 0 || height <= 0) {
      throw new Error("Could not determine image dimensions. Please choose another photo.");
    }

    // Fast path: already supported format, within 1024x1024 and <= 500 KB (keep original crisp file)
    if (
      !resized &&
      file.size <= targetBytes &&
      (mime === "image/jpeg" || mime === "image/png" || mime === "image/webp")
    ) {
      const ext = mime === "image/png" ? "png" : mime === "image/webp" ? "webp" : "jpg";
      return {
        blob: file.type === mime ? file : new Blob([file], { type: mime }),
        mimeType: mime,
        fileName: `${baseName}.${ext}`,
        width,
        height,
        originalBytes: file.size,
        optimizedBytes: file.size,
        wasOptimized: false,
      };
    }

    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      throw new Error("Browser image processing is unavailable. Please try a smaller JPG or PNG image.");
    }

    // Fill white background before JPEG export so transparent PNGs don't turn black
    ctx.fillStyle = "#FFFFFF";
    ctx.fillRect(0, 0, width, height);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    decoded.draw(ctx, width, height);

    const qualities = [0.85, 0.75, 0.65, 0.55, 0.45];
    let bestBlob: Blob | null = null;
    for (const q of qualities) {
      const candidate = await canvasToBlob(canvas, "image/jpeg", q);
      if (!candidate) continue;
      bestBlob = candidate;
      if (candidate.size <= targetBytes) break;
    }

    if (!bestBlob) {
      throw new Error("Could not optimise the selected photo. Please try a smaller JPG or PNG image.");
    }
    if (bestBlob.size > hardLimitBytes) {
      throw new Error("Photo is still larger than 3 MB after compression. Please choose a smaller image.");
    }

    return {
      blob: bestBlob,
      mimeType: "image/jpeg",
      fileName: `${baseName}.jpg`,
      width,
      height,
      originalBytes: file.size,
      optimizedBytes: bestBlob.size,
      wasOptimized: true,
    };
  } finally {
    decoded.cleanup();
  }
}

/**
 * Open a direct browser file picker synchronously inside a user gesture on mobile/desktop web.
 * Avoids `expo-image-picker`'s async permission pre-await and empty-MIME rejection on Android Chrome.
 */
export function pickImageFileWeb(capture?: "user" | "environment"): Promise<File | null> {
  return new Promise((resolve) => {
    if (typeof document === "undefined") {
      resolve(null);
      return;
    }
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "image/jpeg,image/png,image/webp,image/*";
    input.style.position = "fixed";
    input.style.left = "-9999px";
    input.style.opacity = "0";
    if (capture) {
      input.setAttribute("capture", capture);
    }

    let settled = false;
    const finish = (f: File | null) => {
      if (settled) return;
      settled = true;
      input.remove();
      resolve(f);
    };

    input.addEventListener("change", () => {
      finish(input.files?.[0] ?? null);
    });
    input.addEventListener("cancel", () => {
      finish(null);
    });

    document.body.appendChild(input);
    input.click();
  });
}
