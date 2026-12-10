export function isValidNumber(val: unknown): val is number {
  return typeof val === "number" && Number.isFinite(val);
}

export function getTwColorClass(val: number | null | undefined): string {
  if (!isValidNumber(val)) return "text-slate-400";
  if (val > 0) return "text-red-500";
  if (val < 0) return "text-emerald-400";
  return "text-slate-300";
}

export function formatFixed(
  val: number | null | undefined,
  digits = 2,
  suffix = ""
): string {
  if (!isValidNumber(val)) return "-";
  return `${val.toFixed(digits)}${suffix}`;
}

export function formatSignedPct(
  val: number | null | undefined,
  digits = 2
): string {
  if (!isValidNumber(val)) return "-";
  const sign = val > 0 ? "+" : "";
  return `${sign}${val.toFixed(digits)}%`;
}

export function formatPrice(val: number | null | undefined): string {
  if (!isValidNumber(val)) return "-";
  if (val >= 1000) {
    return val.toLocaleString("en-US", {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    });
  }
  return val.toFixed(2);
}

export function formatMarketLabel(market: string | null | undefined): string {
  if (market === "TWSE") return "上市";
  if (market === "TPEX") return "上櫃";
  return market || "-";
}
