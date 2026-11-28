import type { ChatDone, ChatMeta, DocumentKind, Health } from "./types";

const SERVER_API = (
  process.env.API_INTERNAL_URL ??
  process.env.NEXT_PUBLIC_API_URL ??
  "http://127.0.0.1:8000"
).replace(/\/$/, "");
const PUBLIC_API = process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "");

const TOKEN_STORAGE_KEY = "universe_access_token";
let _cachedFileToken: string | null = null;
let _fileTokenExpiresAt = 0;
let _fileTokenPromise: Promise<string | null> | null = null;

function apiBase(): string {
  if (typeof window === "undefined") return SERVER_API;
  return PUBLIC_API || "/api";
}

export function isCrossOriginApi(): boolean {
  return Boolean(PUBLIC_API);
}

/**
 * Store or clear the Bearer token used for direct cross-origin API calls
 * (Vercel -> Render) where Safari/Incognito block third-party cookies.
 * Local same-origin dev continues relying primarily on HttpOnly cookies.
 */
export function setAuthToken(token: string | null): void {
  if (typeof window === "undefined") return;
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
      if (PUBLIC_API) {
        void ensureFileToken();
      }
    } else {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
      _cachedFileToken = null;
      _fileTokenExpiresAt = 0;
    }
  } catch {
    // storage unavailable
  }
}

export function getAuthToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return (
      window.localStorage.getItem(TOKEN_STORAGE_KEY) ??
      window.sessionStorage.getItem(TOKEN_STORAGE_KEY)
    );
  } catch {
    return null;
  }
}

export function getAuthHeaders(): Record<string, string> {
  const token = getAuthToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export async function ensureFileToken(): Promise<string | null> {
  if (!PUBLIC_API || typeof window === "undefined") return null;
  if (_cachedFileToken && Date.now() < _fileTokenExpiresAt - 60_000) {
    return _cachedFileToken;
  }
  if (_fileTokenPromise) return _fileTokenPromise;

  _fileTokenPromise = (async () => {
    try {
      const resp = await fetch(`${apiBase()}/auth/file-token`, {
        method: "POST",
        credentials: "include",
        headers: getAuthHeaders(),
        cache: "no-store",
      });
      if (!resp.ok) return null;
      const data = (await resp.json()) as { file_token?: string; expires_in?: number };
      if (data.file_token) {
        _cachedFileToken = data.file_token;
        _fileTokenExpiresAt = Date.now() + (data.expires_in ?? 900) * 1000;
        return _cachedFileToken;
      }
      return null;
    } catch {
      return null;
    } finally {
      _fileTokenPromise = null;
    }
  })();

  return _fileTokenPromise;
}

function appendFileToken(url: string): string {
  if (!PUBLIC_API || !_cachedFileToken) return url;
  const [withoutHash, hash] = url.split("#");
  const sep = withoutHash.includes("?") ? "&" : "?";
  const signed = `${withoutHash}${sep}ft=${encodeURIComponent(_cachedFileToken)}`;
  return hash ? `${signed}#${hash}` : signed;
}

/** Link to the stored original file (supports both same-origin proxy & direct R2/Render). */
export function documentFileUrl(documentId: string, pageNumber?: number): string {
  const base = PUBLIC_API || "/api";
  const suffix = pageNumber && pageNumber > 0 ? `#page=${pageNumber}` : "";
  return appendFileToken(`${base}/documents/${documentId}/file${suffix}`);
}

/** Browser-renderable JPEG preview for HEIC / TIFF / image citations (P-038). */
export function documentPreviewUrl(documentId: string, pageNumber = 1): string {
  const base = PUBLIC_API || "/api";
  return appendFileToken(
    `${base}/documents/${documentId}/preview?page=${Math.max(1, pageNumber)}`,
  );
}

/** Private participant-locked download URL for a DM attachment. */
export function dmAttachmentFileUrl(messageId: string): string {
  const base = PUBLIC_API || "/api";
  return appendFileToken(`${base}/messages/attachments/${messageId}/file`);
}

/** Private participant-locked JPEG preview URL for a DM image attachment. */
export function dmAttachmentPreviewUrl(messageId: string): string {
  const base = PUBLIC_API || "/api";
  return appendFileToken(`${base}/messages/attachments/${messageId}/preview`);
}

/** Per-user SSE stream URL for notifications and direct messaging. */
export function notificationsStreamUrl(): string {
  const base = PUBLIC_API || "/api";
  return `${base}/notifications/stream`;
}

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function extractErrorDetail(response: Response, fallback: string): Promise<string> {
  try {
    const payload = await response.json();
    if (typeof payload?.detail === "string") {
      return payload.detail;
    }
    if (Array.isArray(payload?.detail)) {
      return payload.detail
        .map((d: { msg?: string }) => d.msg ?? "Invalid input")
        .join("; ");
    }
  } catch {
    // Non-JSON error body; fall back to status text
  }
  return fallback;
}

type Options = Omit<RequestInit, "body"> & { body?: unknown };

export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const { body, headers, ...rest } = options;
  const isForm = body instanceof FormData;

  const response = await fetch(`${apiBase()}${path}`, {
    ...rest,
    credentials: "include",
    headers: {
      ...getAuthHeaders(),
      ...(isForm ? {} : { "Content-Type": "application/json" }),
      ...(headers ?? {}),
    },
    body: isForm ? body : body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });

  if (path === "/auth/logout" || path === "/auth/logout-all") {
    setAuthToken(null);
  }

  if (!response.ok) {
    if (response.status === 401 && path !== "/auth/login") {
      setAuthToken(null);
    }
    const detail = await extractErrorDetail(
      response,
      `Request failed (${response.status})`,
    );
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const data = (await response.json()) as T;
  if (
    path === "/auth/change-password" &&
    data &&
    typeof data === "object" &&
    "access_token" in data &&
    typeof (data as { access_token?: unknown }).access_token === "string"
  ) {
    setAuthToken((data as { access_token: string }).access_token);
  }
  // Refresh short-lived file token seamlessly on authenticated /auth/me check in cross-origin prod
  if (PUBLIC_API && path === "/auth/me") {
    void ensureFileToken();
  }
  return data;
}

export async function getHealth(): Promise<Health> {
  try {
    return await api<Health>("/health");
  } catch {
    return {
      status: "degraded",
      env: "unknown",
      database: "down",
      database_error: "API unreachable",
      embedding_model: "unknown",
      rerank_enabled: false,
      version: "2.2.0",
    };
  }
}

// ---------------------------------------------------------------------------
// Chat streaming (resilient SSE reader)
// ---------------------------------------------------------------------------

export interface ChatRequestBody {
  message: string;
  session_id?: string | null;
  category_ids?: string[];
  department_id?: string | null;
  uploader_id?: string | null;
  document_kinds?: DocumentKind[];
  include_community?: boolean;
  lang?: "auto" | "bn" | "en";
  model?: string | null;
}

export type ChatStreamEvent =
  | { event: "meta"; data: ChatMeta }
  | { event: "token"; data: { text: string } }
  | { event: "error"; data: { message: string } }
  | { event: "done"; data: ChatDone };

const SSE_EVENTS = new Set(["meta", "token", "error", "done"]);

function parseFrame(frame: string): ChatStreamEvent | null {
  let name = "message";
  const dataLines: string[] = [];
  for (const line of frame.split("\n")) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
  }
  if (!SSE_EVENTS.has(name) || dataLines.length === 0) return null;
  try {
    return {
      event: name,
      data: JSON.parse(dataLines.join("\n")),
    } as ChatStreamEvent;
  } catch {
    return null;
  }
}

export async function* streamChat(
  payload: ChatRequestBody,
  signal?: AbortSignal,
): AsyncGenerator<ChatStreamEvent> {
  const response = await fetch(`${apiBase()}/chat/stream`, {
    method: "POST",
    credentials: "include",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(payload),
    cache: "no-store",
    signal,
  });

  if (!response.ok || !response.body) {
    const detail = await extractErrorDetail(
      response,
      `Chat request failed (${response.status})`,
    );
    throw new ApiError(response.status, detail);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const parsed = parseFrame(frame);
        if (parsed) yield parsed;
        boundary = buffer.indexOf("\n\n");
      }
    }

    buffer += decoder.decode();
    if (buffer.trim()) {
      const trailing = parseFrame(buffer.trim());
      if (trailing) yield trailing;
    }
  } finally {
    reader.releaseLock();
  }
}

export function formatBytes(bytes: number | null): string {
  if (!bytes) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 && unit > 0 ? 1 : 0)} ${units[unit]}`;
}

export function formatDocumentKind(kind: string | null | undefined): string {
  if (!kind || kind === "OTHER") return "Document";
  return kind
    .toLowerCase()
    .split("_")
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ");
}
