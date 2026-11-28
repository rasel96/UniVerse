"use client";

import { getAuthHeaders, notificationsStreamUrl } from "./api";
import type { DMMessage, NotificationItem } from "./types";

export type RealtimeEvent =
  | { type: "notification"; payload: NotificationItem }
  | { type: "dm_message"; payload: DMMessage }
  | {
      type: "dm_read";
      payload: {
        conversation_id: string;
        reader_id: string;
        read_at: string;
        count: number;
      };
    };

type Listener = (event: RealtimeEvent) => void;

const listeners = new Set<Listener>();
let activeController: AbortController | null = null;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let retryDelayMs = 2000;

function dispatch(evt: RealtimeEvent) {
  for (const fn of Array.from(listeners)) {
    try {
      fn(evt);
    } catch {
      // keep fan-out isolated
    }
  }
}

function handleFrame(frame: string) {
  let eventName = "";
  const dataLines: string[] = [];
  for (const line of frame.split("\n")) {
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }
  if (!eventName || dataLines.length === 0) return;
  try {
    const parsed = JSON.parse(dataLines.join("\n"));
    if (eventName === "notification") {
      dispatch({ type: "notification", payload: parsed as NotificationItem });
    } else if (eventName === "dm_message") {
      dispatch({ type: "dm_message", payload: parsed as DMMessage });
    } else if (eventName === "dm_read") {
      dispatch({ type: "dm_read", payload: parsed });
    }
  } catch {
    // ignore malformed frame
  }
}

function scheduleReconnect() {
  if (listeners.size === 0 || reconnectTimer) return;
  const wait = retryDelayMs;
  retryDelayMs = Math.min(retryDelayMs * 1.5, 15000);
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    void connect();
  }, wait);
}

async function connect() {
  if (typeof window === "undefined" || activeController || listeners.size === 0) return;

  const controller = new AbortController();
  activeController = controller;

  try {
    const resp = await fetch(notificationsStreamUrl(), {
      method: "GET",
      credentials: "include",
      headers: {
        ...getAuthHeaders(),
        Accept: "text/event-stream",
      },
      cache: "no-store",
      signal: controller.signal,
    });

    if (!resp.ok || !resp.body) {
      if (resp.status === 401 || resp.status === 403) {
        return; // stop retrying when signed out
      }
      throw new Error(`SSE status ${resp.status}`);
    }

    retryDelayMs = 2000;
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    try {
      while (!controller.signal.aborted) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
        let boundary = buffer.indexOf("\n\n");
        while (boundary !== -1) {
          const frame = buffer.slice(0, boundary).trim();
          buffer = buffer.slice(boundary + 2);
          if (frame && !frame.startsWith(":")) {
            handleFrame(frame);
          }
          boundary = buffer.indexOf("\n\n");
        }
      }
    } finally {
      reader.releaseLock();
    }
  } catch {
    // connection dropped or aborted
  } finally {
    if (activeController === controller) {
      activeController = null;
    }
    if (!controller.signal.aborted && listeners.size > 0) {
      scheduleReconnect();
    }
  }
}

function disconnectIfIdle() {
  if (listeners.size > 0) return;
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (activeController) {
    activeController.abort();
    activeController = null;
  }
}

/**
 * Subscribe to the shared per-tab SSE stream (notifications + live DMs + read receipts).
 * Uses fetch() ReadableStream so Authorization Bearer headers work seamlessly across
 * Vercel -> Render origins even in Safari / Chrome Incognito.
 */
export function subscribeRealtime(listener: Listener): () => void {
  listeners.add(listener);
  void connect();
  return () => {
    listeners.delete(listener);
    disconnectIfIdle();
  };
}
