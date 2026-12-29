import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

test("AttendancePoliciesCard provides all 5 HR controls, campus status, Save/Restore, and 20-1000m validation", () => {
  const src = fs.readFileSync("src/components/AttendancePoliciesCard.tsx", "utf8");
  assert.match(src, /Attendance Policies/);
  assert.match(src, /campus-config-status-banner/);
  assert.match(src, /policy-geofence-switch/);
  assert.match(src, /policy-mock-gps-switch/);
  assert.match(src, /policy-low-accuracy-switch/);
  assert.match(src, /policy-max-accuracy-input/);
  assert.match(src, /policy-block-missing-campus-switch/);
  assert.match(src, /Save Changes/);
  assert.match(src, /Restore Defaults/);
  assert.match(src, /parsed < 20 \|\| parsed > 1000/);
  assert.match(src, /\/org-admin\/attendance-policy\/restore-gps-defaults/);
});

test("HR Admin Settings mounts AttendancePoliciesCard", () => {
  const orgAdmin = fs.readFileSync("app/org-admin.tsx", "utf8");
  assert.match(orgAdmin, /AttendancePoliciesCard/);
  assert.match(orgAdmin, /<AttendancePoliciesCard policy=\{attPolicyQ\.data\}/);
});
