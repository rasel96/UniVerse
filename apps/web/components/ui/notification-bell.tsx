"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertCircle,
  Bell,
  BookMarked,
  CheckCheck,
  MessageCircle,
  ShieldCheck,
  Sparkles,
  Users,
} from "lucide-react";

import { useToast } from "@/components/ui/providers";
import { api } from "@/lib/api";
import { subscribeRealtime } from "@/lib/realtime";
import type { NotificationItem, NotificationKind, UnreadCounts } from "@/lib/types";

function timeAgo(iso: string | null): string {
  if (!iso) return "";
  const ms = Date.now() - new Date(iso).getTime();
  const mins = Math.max(0, Math.round(ms / 60000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.round(hrs / 24)}d ago`;
}

function KindIcon({ kind }: { kind: NotificationKind }) {
  switch (kind) {
    case "GAP_RESOLVED":
      return (
        <span className="grid size-8 shrink-0 place-items-center rounded-xl border border-[var(--gold)]/30 bg-[var(--gold-soft)] text-[var(--gold)]">
          <Sparkles className="size-4" />
        </span>
      );
    case "GAP_REPORTED":
      return (
        <span className="grid size-8 shrink-0 place-items-center rounded-xl border border-[var(--accent)]/35 bg-[var(--accent-soft)] text-[var(--accent-bright)]">
          <AlertCircle className="size-4" />
        </span>
      );
    case "DM_RECEIVED":
      return (
        <span className="grid size-8 shrink-0 place-items-center rounded-xl border border-[var(--rose)]/30 bg-[var(--rose-soft)] text-[var(--rose)]">
          <MessageCircle className="size-4" />
        </span>
      );
    case "FOLLOWED_UPLOAD":
      return (
        <span className="grid size-8 shrink-0 place-items-center rounded-xl border border-[var(--gold)]/30 bg-[var(--popover)] text-[var(--gold)]">
          <BookMarked className="size-4" />
        </span>
      );
    case "NOTE_REVIEW_PENDING":
    case "NOTE_REVIEWED":
    default:
      return (
        <span className="grid size-8 shrink-0 place-items-center rounded-xl border border-[var(--border)] bg-[var(--popover)] text-[var(--rose)]">
          <ShieldCheck className="size-4" />
        </span>
      );
  }
}

/**
 * Compact Faculty & Staff Directory link + Direct Messages link (with live unread
 * counter) + Live Notification Bell popover connected to the shared SSE hub.
 */
export function CampusHeaderActions({
  showDirectory = true,
  showMessages = true,
  compactOnMobile = false,
}: {
  showDirectory?: boolean;
  showMessages?: boolean;
  compactOnMobile?: boolean;
}) {
  const router = useRouter();
  const toast = useToast();

  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [counts, setCounts] = useState<UnreadCounts>({
    unread_notifications: 0,
    unread_messages: 0,
    total: 0,
  });
  const [loadingList, setLoadingList] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  const fetchCounts = useCallback(async () => {
    try {
      const c = await api<UnreadCounts>("/notifications/unread-count");
      setCounts(c);
    } catch {
      // ignore unauthenticated / transient error
    }
  }, []);

  const fetchList = useCallback(async () => {
    setLoadingList(true);
    try {
      const rows = await api<NotificationItem[]>("/notifications?limit=35");
      setItems(rows);
    } catch {
      // ignore
    } finally {
      setLoadingList(false);
    }
  }, []);

  useEffect(() => {
    void fetchCounts();
    const unsub = subscribeRealtime((evt) => {
      if (evt.type === "notification") {
        const n = evt.payload;
        setItems((prev) => [n, ...prev.filter((p) => p.id !== n.id)].slice(0, 40));
        setCounts((prev) => ({
          ...prev,
          unread_notifications: prev.unread_notifications + 1,
          total: prev.total + 1,
        }));
        if (n.kind === "GAP_RESOLVED") {
          toast.success(n.title, n.body);
        } else {
          toast.info(n.title, n.body);
        }
      } else if (evt.type === "dm_message" || evt.type === "dm_read") {
        void fetchCounts();
      }
    });
    return unsub;
  }, [fetchCounts, toast]);

  useEffect(() => {
    if (!open) return;
    void fetchList();
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open, fetchList]);

  async function handleSelect(item: NotificationItem) {
    setOpen(false);
    if (!item.is_read) {
      setItems((prev) =>
        prev.map((row) => (row.id === item.id ? { ...row, is_read: true } : row)),
      );
      setCounts((prev) => ({
        ...prev,
        unread_notifications: Math.max(0, prev.unread_notifications - 1),
        total: Math.max(0, prev.total - 1),
      }));
      void api(`/notifications/${item.id}/read`, { method: "POST" }).catch(() => {});
    }
    if (item.link_url) {
      router.push(item.link_url);
    }
  }

  async function markAllRead() {
    setItems((prev) => prev.map((row) => ({ ...row, is_read: true })));
    setCounts((prev) => ({
      ...prev,
      unread_notifications: 0,
      total: prev.unread_messages,
    }));
    await api("/notifications/read-all", { method: "POST" }).catch(() => {});
  }

  return (
    <div className="inline-flex items-center gap-1.5">
      {showDirectory ? (
        <Link
          href="/directory"
          title="Faculty & Staff Directory"
          className={`${
            compactOnMobile ? "hidden sm:inline-flex" : "inline-flex"
          } shrink-0 items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs font-medium whitespace-nowrap text-[var(--foreground)] transition hover:border-[var(--accent)]/60 hover:bg-[var(--popover)]`}
        >
          <Users className="size-3.5 text-[var(--rose)]" aria-hidden="true" />
          <span className="hidden lg:inline">Faculty &amp; Staff</span>
        </Link>
      ) : null}

      {showMessages ? (
        <Link
          href="/messages"
          title="Direct Messages"
          aria-label="Direct Messages"
          className="relative inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-2 py-1.5 text-xs font-medium whitespace-nowrap text-[var(--foreground)] transition hover:border-[var(--accent)]/60 hover:bg-[var(--popover)] sm:px-2.5"
        >
          <MessageCircle className="size-3.5 text-[var(--gold)]" aria-hidden="true" />
          <span className="hidden lg:inline">Messages</span>
          {counts.unread_messages > 0 ? (
            <span className="inline-flex min-w-[1.1rem] items-center justify-center rounded-full bg-[var(--accent)] px-1 py-px font-mono text-[10px] font-bold text-white">
              {counts.unread_messages > 99 ? "99+" : counts.unread_messages}
            </span>
          ) : null}
        </Link>
      ) : null}

      {/* Notification Bell Popover */}
      <div ref={rootRef} className="relative">
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          aria-label={
            counts.unread_notifications > 0
              ? `Notifications (${counts.unread_notifications} unread)`
              : "Notifications"
          }
          aria-expanded={open}
          aria-haspopup="dialog"
          className="relative grid size-8 place-items-center rounded-xl border border-[var(--border)] bg-[var(--surface)] text-[var(--muted)] transition hover:border-[var(--accent)]/60 hover:bg-[var(--popover)] hover:text-[var(--foreground)]"
        >
          <Bell className="size-4" />
          {counts.unread_notifications > 0 ? (
            <span className="absolute -top-1 -right-1 inline-flex min-w-[1.1rem] items-center justify-center rounded-full bg-[var(--accent-bright)] px-1 py-px font-mono text-[9px] font-bold text-white shadow-sm ring-2 ring-[var(--background)]">
              {counts.unread_notifications > 99 ? "99+" : counts.unread_notifications}
            </span>
          ) : null}
        </button>

        <AnimatePresence>
          {open ? (
            <motion.section
              role="dialog"
              aria-label="Notifications inbox"
              initial={{ opacity: 0, y: 8, scale: 0.97 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 6, scale: 0.97 }}
              transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
              className="absolute top-full right-0 z-50 mt-2 w-[min(24rem,92vw)] overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--popover)] shadow-2xl"
            >
              <header className="flex items-center justify-between border-b px-4 py-3">
                <div className="flex items-center gap-2">
                  <p className="text-xs font-semibold">Notifications</p>
                  {counts.unread_notifications > 0 ? (
                    <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--accent)]">
                      {counts.unread_notifications} new
                    </span>
                  ) : null}
                </div>
                {counts.unread_notifications > 0 ? (
                  <button
                    type="button"
                    onClick={() => void markAllRead()}
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--accent)] hover:underline"
                  >
                    <CheckCheck className="size-3.5" />
                    Mark all read
                  </button>
                ) : null}
              </header>

              <div className="max-h-[26rem] overflow-y-auto">
                {loadingList && items.length === 0 ? (
                  <div className="space-y-2 p-4 animate-pulse">
                    {[0, 1, 2].map((i) => (
                      <div key={i} className="h-14 rounded-xl bg-[var(--wash)]" />
                    ))}
                  </div>
                ) : items.length === 0 ? (
                  <div className="px-6 py-10 text-center">
                    <Bell className="mx-auto size-7 text-[var(--muted)]/40" />
                    <p className="mt-2 text-xs font-medium">You&apos;re all caught up</p>
                    <p className="mt-0.5 text-[11px] text-[var(--muted)]">
                      Answers to missing questions, followed teacher uploads, and direct
                      messages will appear here instantly.
                    </p>
                  </div>
                ) : (
                  <ul className="divide-y">
                    {items.map((item) => (
                      <li key={item.id}>
                        <button
                          type="button"
                          onClick={() => void handleSelect(item)}
                          className={`flex w-full items-start gap-3 px-4 py-3 text-left transition hover:bg-[var(--wash)]/70 ${
                            item.is_read ? "opacity-75" : "bg-[var(--accent-soft)]/35"
                          }`}
                        >
                          <KindIcon kind={item.kind} />
                          <div className="min-w-0 flex-1">
                            <div className="flex items-start justify-between gap-2">
                              <p className="text-xs font-semibold leading-snug">
                                {item.title}
                              </p>
                              {!item.is_read ? (
                                <span className="mt-1 size-2 shrink-0 rounded-full bg-[var(--accent)]" />
                              ) : null}
                            </div>
                            <p className="mt-0.5 line-clamp-2 text-[11px] leading-relaxed text-[var(--muted)]">
                              {item.body}
                            </p>
                            <p className="mt-1 font-mono text-[10px] text-[var(--muted)]">
                              {timeAgo(item.created_at)}
                            </p>
                          </div>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </motion.section>
          ) : null}
        </AnimatePresence>
      </div>
    </div>
  );
}
