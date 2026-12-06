import dayjs from "dayjs";

export function inr(n: number | undefined | null, decimals = false) {
  const v = Number(n ?? 0);
  const neg = v < 0;
  const [int, dec] = Math.abs(v).toFixed(decimals ? 2 : 0).split(".");
  const last3 = int.slice(-3);
  const rest = int.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  const grouped = rest ? `${rest},${last3}` : last3;
  return `${neg ? "-" : ""}₹${grouped}${dec ? "." + dec : ""}`;
}

export const fmtDate = (s?: string | null) => (s ? dayjs(s).format("D MMM YYYY") : "—");
export const fmtShort = (s?: string | null) => (s ? dayjs(s).format("D MMM") : "—");
export const fmtTime = (s?: string | null) => (s ? dayjs(s).format("h:mm A") : "--:--");
export const fmtDay = (s: string) => dayjs(s).format("ddd, D MMM");

export function fmtHours(h?: number | null) {
  if (!h) return "0h 0m";
  const hrs = Math.floor(h);
  const mins = Math.round((h - hrs) * 60);
  return `${hrs}h ${mins}m`;
}

export function fmtDuration(ms: number) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = String(Math.floor(s / 3600)).padStart(2, "0");
  const m = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const sec = String(s % 60).padStart(2, "0");
  return `${h}:${m}:${sec}`;
}

export const leaveTypeLabel: Record<string, string> = { casual: "Casual", sick: "Sick", earned: "Earned" };
export const roleLabel: Record<string, string> = {
  employee: "Employee / Faculty",
  hod: "HOD / Dept Manager",
  manager: "Department Manager",
  hr_admin: "HR / Org Admin",
  org_admin: "Org Admin",
  principal: "Principal / Director",
  super_admin: "Super Admin",
};

export function greeting() {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

export function initials(name?: string) {
  return (name ?? "?")
    .split(" ")
    .map((p) => p[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();
}
