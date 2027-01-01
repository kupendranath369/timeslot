import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

test("payslipDownload.ts enforces authenticated fetch (no URL tokens), PDF validation, safe filenames, and duplicate lock", () => {
  const src = fs.readFileSync(path.join(root, "src/utils/payslipDownload.ts"), "utf8");
  assert.match(src, /authHeaders\(\)/);
  assert.match(src, /Accept:\s*"application\/pdf"/);
  assert.match(src, /_inflightDownloads/);
  assert.match(src, /URL\.createObjectURL/);
  assert.match(src, /URL\.revokeObjectURL/);
  assert.doesNotMatch(src, /window\.print/);
  assert.doesNotMatch(src, /Print\.printAsync/);
  assert.doesNotMatch(src, /\?rt=/);
  assert.match(src, /isPdfContentType/);
  assert.match(src, /parseFilenameFromContentDisposition/);
});

test("pay.tsx wires Dashboard and Monthly List Download PDF buttons to downloadAuthenticatedPayslipPdf without URL tokens", () => {
  const paySrc = fs.readFileSync(path.join(root, "app/(tabs)/pay.tsx"), "utf8");
  assert.match(paySrc, /downloadAuthenticatedPayslipPdf/);
  assert.match(paySrc, /handleDownloadPayslip\(latest\)/);
  assert.match(paySrc, /handleDownloadPayslip\(p\)/);
  assert.doesNotMatch(paySrc, /buildAuthorizedUrl/);
  assert.doesNotMatch(paySrc, /Linking\.openURL/);
  assert.doesNotMatch(paySrc, /window\.print/);
});

test("DocSheets.tsx PayslipSheet uses authenticated backend PDF download and injects A4 Ctrl+P print CSS", () => {
  const docSrc = fs.readFileSync(path.join(root, "src/components/DocSheets.tsx"), "utf8");
  assert.match(docSrc, /downloadAuthenticatedPayslipPdf/);
  assert.match(docSrc, /@page\s*\{\s*size:\s*A4 portrait/);
  assert.match(docSrc, /@media print/);
  assert.match(docSrc, /payslip-printable-root/);
  assert.match(docSrc, /payslip-print-hide/);
  assert.doesNotMatch(docSrc, /payslipHtml\(/);
});
