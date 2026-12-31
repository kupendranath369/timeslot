import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

test("ShiftManagementPanel supports Institution Default, Designation counts/preview, override warning, and Remove Override", () => {
  const src = fs.readFileSync(path.join(root, "src/components/ShiftManagementPanel.tsx"), "utf8");
  assert.match(src, /"institution" \| "department" \| "designation" \| "employees" \| "override"/);
  assert.match(src, /key:\s*"institution",\s*label:\s*"Institution Default"/);
  assert.match(src, /assign-mode-\$\{m\.key\}/);
  assert.match(src, /assign-by-designation-box/);
  assert.match(src, /designation-affected-preview/);
  assert.match(src, /designation-override-warning/);
  assert.match(src, /\/shifts\/employees\/\$\{userId\}\/remove-override/);
  assert.match(src, /remove-override-\$\{emp\.user_id\}/);
  assert.match(src, /preview-remove-override-\$\{emp\.user_id\}/);
});
