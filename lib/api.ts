export const API_BASE =
  process.env.NEXT_PUBLIC_API !== undefined
    ? process.env.NEXT_PUBLIC_API
    : typeof window !== "undefined" && !["localhost", "127.0.0.1"].includes(window.location.hostname)
    ? ""
    : "http://localhost:8000";

export async function api<T = any>(
  path: string,
  opts: RequestInit & { json?: unknown } = {}
): Promise<T> {
  const { json, headers, ...rest } = opts;
  const init: RequestInit = { ...rest };
  if (json !== undefined) {
    init.method = init.method || "POST";
    init.headers = { "Content-Type": "application/json", ...(headers || {}) };
    init.body = JSON.stringify(json);
  } else if (headers) {
    init.headers = headers;
  }

  let res: Response;
  try {
    res = await fetch(API_BASE + path, init);
  } catch {
    throw new Error(
      API_BASE
        ? `Could not reach the backend API at ${API_BASE}. Ensure the FastAPI server is running.`
        : "Could not reach the API endpoint. Please refresh and try again."
    );
  }

  if (!res.ok) {
    let msg = res.statusText || `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (typeof data?.detail === "string") msg = data.detail;
      else if (data?.detail) msg = JSON.stringify(data.detail);
    } catch {
      if (res.status === 504) {
        msg =
          "The AI request timed out on the serverless gateway (HTTP 504). Please retry — automatic fast failover to healthy Gemini models is active.";
      } else if (res.status === 502 || res.status === 503) {
        msg = `The backend or AI model is temporarily busy (HTTP ${res.status}). Please retry in a few seconds.`;
      }
    }
    throw new Error(msg);
  }
  return res.json();
}
