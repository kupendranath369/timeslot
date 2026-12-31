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

test("All policy panels hydrate and invalidate the canonical org-att-policy React Query key", () => {
  const files = [
    "src/components/CompOffManagementPanel.tsx",
    "src/components/OvertimeApprovalsPanel.tsx",
    "src/components/AttendancePoliciesCard.tsx",
    "src/components/Stage4B2HrPanels.tsx",
  ];
  for (const rel of files) {
    const src = read(rel);
    assert.doesNotMatch(src, /\["org-attendance-policy"\]/, `${rel} must not use stale mismatched query key`);
    assert.match(src, /qc\.setQueryData\(\["org-att-policy"\], res\.attendance_policy\)/, `${rel} must hydrate org-att-policy immediately`);
    assert.match(src, /qc\.invalidateQueries\(\{ queryKey: \["org-att-policy"\] \}\)/, `${rel} must invalidate org-att-policy`);
    assert.match(src, /qc\.invalidateQueries\(\{ queryKey: \["org-policy-history"\] \}\)/, `${rel} must invalidate org-policy-history`);
  }
});
