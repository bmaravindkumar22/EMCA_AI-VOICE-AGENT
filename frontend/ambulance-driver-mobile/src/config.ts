export const DEFAULT_DISPATCH_API_URL =
  process.env.EXPO_PUBLIC_DISPATCH_API_URL || "http://127.0.0.1:8081";

export function toWsUrl(httpBase: string, ambulanceId: string): string {
  const clean = httpBase.trim().replace(/\/$/, "");
  const wsBase = clean.replace(/^http/, "ws");
  return `${wsBase}/ws/driver/${encodeURIComponent(ambulanceId)}`;
}
