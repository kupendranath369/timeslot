import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

function read(rel) {
  return fs.readFileSync(path.join(root, rel), "utf8");
}

test("CompOffManagementPanel renders policy controls and HR Comp-Off dashboard", () => {
  const src = read("src/components/CompOffManagementPanel.tsx");
  assert.match(src, /comp-off-management-panel/);
  assert.match(src, /comp-off-policy-controls/);
  assert.match(src, /comp_off_enabled/);
  assert.match(src, /comp_off_min_hours_half_day/);
  assert.match(src, /comp_off_min_hours_full_day/);
  assert.match(src, /comp_off_expiry_days/);
  assert.match(src, /weekly_off_compensation_mode/);
  assert.match(src, /holiday_compensation_mode/);
  assert.match(src, /hr_decision/);
  assert.match(src, /\/comp-off\/dashboard/);
  assert.match(src, /\/comp-off\/approvals\/\$\{vars\.attendanceId\}\/decide/);
  assert.match(src, /Approve Half Day/);
  assert.match(src, /Approve Full Day/);
  assert.match(src, /Overtime already approved/);
});

test("OrgAdminPortal mounts CompOffManagementPanel alongside OvertimeApprovalsPanel", () => {
  const src = read("app/org-admin.tsx");
  assert.match(src, /import \{ CompOffManagementPanel \} from "@\/src\/components\/CompOffManagementPanel"/);
  assert.match(src, /<CompOffManagementPanel policy=\{attPolicyQ\.data\} \/>/);
});

test("Leaves screen renders employee Comp-Off balance, expiry warning and merges available balance", () => {
  const src = read("app/(tabs)/leaves.tsx");
  assert.match(src, /\/comp-off\/my-summary/);
  assert.match(src, /employee-comp-off-section/);
  assert.match(src, /comp-off-expiry-warning/);
  assert.match(src, /Expiring Soon:/);
  assert.match(src, /comp_off: compOffSummary\.available_days/);
});

test("ApplyLeaveSheet and CancelRequestButton invalidate comp-off-my-summary cache", () => {
  const sheet = read("src/components/ApplyLeaveSheet.tsx");
  const cancel = read("src/components/CancelRequestButton.tsx");
  assert.match(sheet, /comp-off-my-summary/);
  assert.match(cancel, /comp-off-my-summary/);
});
