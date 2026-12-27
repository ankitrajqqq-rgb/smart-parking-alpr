export const EDGE_API_URL = (
  import.meta.env.VITE_EDGE_API_URL || ""
).replace(/\/+$/, "");

export const ADMIN_PIN = String(import.meta.env.VITE_ADMIN_PIN || "1234");

export function edgeUrl(path: string): string {
  if (!EDGE_API_URL) return path;
  return `${EDGE_API_URL}${path.startsWith("/") ? path : `/${path}`}`;
}
