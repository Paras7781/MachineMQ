const COMPANY_TZ = "Asia/Kolkata";

function parseServerTimestamp(iso?: string | null): Date | null {
  if (!iso) return null;
  // Treat naive ISO strings from APIs as UTC before converting to company IST timezone
  const hasZone = /[Zz]|[+-]\d{2}:?\d{2}$/.test(iso);
  const normalized = hasZone ? iso : `${iso}Z`;
  const d = new Date(normalized);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatIstDateTime(iso?: string | null): string {
  const d = parseServerTimestamp(iso);
  if (!d) return "-";
  return (
    d.toLocaleString("en-IN", {
      timeZone: COMPANY_TZ,
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: true,
    }) + " IST"
  );
}

export function formatIstTime(iso?: string | null): string {
  const d = parseServerTimestamp(iso);
  if (!d) return "-";
  return (
    d.toLocaleTimeString("en-IN", {
      timeZone: COMPANY_TZ,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: true,
    }) + " IST"
  );
}

export function toIstDatetimeLocalValue(iso?: string | null): string {
  const d = parseServerTimestamp(iso);
  if (!d) return iso ? String(iso).slice(0, 16) : "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: COMPANY_TZ,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(d);
  const byType: Record<string, string> = {};
  for (const p of parts) {
    byType[p.type] = p.value;
  }
  const hour = byType.hour === "24" ? "00" : byType.hour || "00";
  return `${byType.year}-${byType.month}-${byType.day}T${hour}:${byType.minute || "00"}`;
}
