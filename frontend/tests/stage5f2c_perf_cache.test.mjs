import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:test";
import test from "node:test";

const read = (rel) => fs.readFileSync(rel, "utf8");

test("QueryClient defines non-zero staleTime, gcTime, and focusManager wiring", () => {
  const src = read("src/query-client.ts");
  assert.match(src, /staleTime:\s*60_000/);
  assert.match(src, /gcTime:\s*10 \* 60_000/);
  assert.match(src, /focusManager\.setEventListener/);
  assert.match(src, /NOTIFICATIONS:\s*60_000/);
});

test("Notification polling is consolidated to 60s foreground-only with user/org-scoped keys", () => {
  const topBar = read("src/components/TopNotificationBar.tsx");
  const bell = read("src/components/NotificationsSheet.tsx");
  assert.doesNotMatch(topBar, /refetchInterval:\s*10000/);
  assert.doesNotMatch(bell, /refetchInterval:\s*30000/);
  assert.match(topBar, /refetchInterval:\s*POLL_INTERVAL\.NOTIFICATIONS/);
  assert.match(bell, /refetchInterval:\s*POLL_INTERVAL\.NOTIFICATIONS/);
  assert.match(topBar, /refetchIntervalInBackground:\s*false/);
  assert.match(bell, /refetchIntervalInBackground:\s*false/);
  assert.match(topBar, /queryKey:\s*\["notifications",\s*user\?\.id/);
  assert.match(bell, /queryKey:\s*\["notifications",\s*user\?\.id/);
});

test("Home screen removes 30s re-render interval and gates weekly shift fetch", () => {
  const home = read("app/(tabs)/index.tsx");
  assert.doesNotMatch(home, /setInterval\(\(\) => setClock\(dayjs\(\)\),\s*30000\)/);
  assert.match(home, /msUntilMidnight/);
  assert.match(home, /enabled:\s*!!user && shiftModalOpen/);
});

test("Avatar enables memory-disk caching with expired-token retry and getResourceToken deduplicates in-flight calls", () => {
  const ui = read("src/components/ui.tsx");
  const apiSrc = read("src/api.ts");
  assert.doesNotMatch(ui, /cachePolicy="none"/);
  assert.match(ui, /cachePolicy="memory-disk"/);
  assert.match(ui, /onError=\{handleImageError\}/);
  assert.match(apiSrc, /_rtInflight/);
  assert.match(apiSrc, /_rtInflight\.clear\(\)/);
});

test("OfflineBanner does not falsely claim offline punches are saved locally", () => {
  const banner = read("src/components/OfflineBanner.tsx");
  assert.doesNotMatch(banner, /punches will be saved locally/i);
  assert.match(banner, /requires an active internet connection/i);
});

test("uploadForm enforces bounded default timeout and unused dependencies are pruned from package.json", () => {
  const upload = read("src/utils/upload.ts");
  assert.match(upload, /DEFAULT_UPLOAD_TIMEOUT_MS/);
  assert.match(upload, /AbortController/);

  const pkg = JSON.parse(read("package.json"));
  for (const removed of ["date-fns", "expo-blur", "expo-symbols", "react-native-dotenv", "react-native-webview"]) {
    assert.equal(pkg.dependencies[removed], undefined, `${removed} should be removed from dependencies`);
  }
});
