"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import {
  ArrowLeft,
  BookOpen,
  Check,
  CheckCheck,
  CheckCircle2,
  Download,
  ExternalLink,
  FileText,
  FileUp,
  Image as ImageIcon,
  LayoutDashboard,
  Loader2,
  MessageCircle,
  MessageSquareText,
  Paperclip,
  Plus,
  Search,
  Send,
  Shield,
  Sparkles,
  UploadCloud,
  Users,
  X,
} from "lucide-react";

import { ModalDialog } from "@/components/ui/dialog";
import { MobileNavMenu } from "@/components/ui/mobile-nav-menu";
import { AuroraBackdrop } from "@/components/ui/motion";
import { CampusHeaderActions } from "@/components/ui/notification-bell";
import { useToast } from "@/components/ui/providers";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import {
  ApiError,
  api,
  dmAttachmentFileUrl,
  dmAttachmentPreviewUrl,
  formatBytes,
} from "@/lib/api";
import { subscribeRealtime } from "@/lib/realtime";
import type {
  AvailabilityStatus,
  Category,
  Department,
  DMConversation,
  DMMessage,
  DMParticipant,
  DMPublishResult,
  DocumentAnalyzeResult,
  DocumentKind,
  DocumentKindItem,
  OpenGapItem,
  User,
} from "@/lib/types";

const MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024;
const ACCEPTED_DM_EXTS =
  ".pdf,.docx,.pptx,.xlsx,.csv,.txt,.md,.json,.jpg,.jpeg,.png,.webp,.tif,.tiff,.bmp,.heic,.heif";

function initials(name: string): string {
  return name
    .replace(/^(Dr\.|Mr\.|Ms\.|Mrs\.|Md\.|Prof\.)\s+/i, "")
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? "")
    .join("");
}

function shortTime(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const diffMs = Date.now() - d.getTime();
  if (diffMs < 60_000) return "just now";
  if (diffMs < 86_400_000) {
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  return d.toLocaleDateString([], { month: "short", day: "numeric" });
}

function statusDotClass(status: AvailabilityStatus): string {
  if (status === "BUSY") return "bg-[var(--accent-bright)]";
  if (status === "AWAY") return "bg-[var(--muted)]";
  return "bg-[var(--gold)]";
}

export default function MessagesPage() {
  return (
    <Suspense
      fallback={
        <main className="grid min-h-dvh place-items-center text-sm text-[var(--muted)]">
          Opening direct messages…
        </main>
      }
    >
      <MessagesContent />
    </Suspense>
  );
}

function MessagesContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const toast = useToast();

  const [user, setUser] = useState<User | null>(null);
  const [conversations, setConversations] = useState<DMConversation[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<DMMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingThread, setLoadingThread] = useState(false);

  // Composer state
  const [body, setBody] = useState("");
  const [attachedFile, setAttachedFile] = useState<File | null>(null);
  const [attachedPreviewUrl, setAttachedPreviewUrl] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [dragging, setDragging] = useState(false);

  // Modals: New Message picker, Image Lightbox, 1-click Publish to Archive
  const [newMsgOpen, setNewMsgOpen] = useState(false);
  const [contacts, setContacts] = useState<DMParticipant[]>([]);
  const [contactQuery, setContactQuery] = useState("");
  const [loadingContacts, setLoadingContacts] = useState(false);
  const [lightboxMsg, setLightboxMsg] = useState<DMMessage | null>(null);
  const [publishTarget, setPublishTarget] = useState<DMMessage | null>(null);

  // Shared metadata for Publish to Archive (Staff/Teachers/Admins)
  const [categories, setCategories] = useState<Category[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [docKinds, setDocKinds] = useState<DocumentKindItem[]>([]);
  const [openGaps, setOpenGaps] = useState<OpenGapItem[]>([]);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const activeConvRef = useRef<string | null>(null);

  useEffect(() => {
    activeConvRef.current = activeConvId;
  }, [activeConvId]);

  // Clean up object URL for local image preview
  useEffect(() => {
    if (!attachedFile || !attachedFile.type.startsWith("image/")) {
      setAttachedPreviewUrl(null);
      return;
    }
    const url = URL.createObjectURL(attachedFile);
    setAttachedPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [attachedFile]);

  const loadConversations = useCallback(async () => {
    const rows = await api<DMConversation[]>("/messages/conversations");
    setConversations(rows);
    return rows;
  }, []);

  const openConversation = useCallback(
    async (convId: string) => {
      setActiveConvId(convId);
      activeConvRef.current = convId;
      setLoadingThread(true);
      try {
        const rows = await api<DMMessage[]>(
          `/messages/conversations/${convId}/messages?limit=150`,
        );
        if (activeConvRef.current !== convId) return;
        setMessages(rows);
        setConversations((prev) =>
          prev.map((c) => (c.id === convId ? { ...c, unread_count: 0 } : c)),
        );
        void api(`/messages/conversations/${convId}/read`, { method: "POST" }).catch(
          () => {},
        );
      } catch (err) {
        toast.error(
          "Could not load conversation",
          err instanceof ApiError ? err.detail : "Please try again",
        );
      } finally {
        if (activeConvRef.current === convId) setLoadingThread(false);
      }
    },
    [toast],
  );

  // Initial load
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const me = await api<User>("/auth/me");
        if (cancelled) return;
        setUser(me);
        const convs = await loadConversations();
        if (cancelled) return;

        if (me.role !== "STUDENT") {
          Promise.all([
            api<Category[]>("/categories").catch(() => []),
            api<Department[]>("/departments").catch(() => []),
            api<DocumentKindItem[]>("/document-kinds").catch(() => []),
            api<OpenGapItem[]>("/documents/open-gaps?limit=40").catch(() => []),
          ]).then(([cats, depts, kinds, gaps]) => {
            if (cancelled) return;
            setCategories(cats);
            setDepartments(depts);
            setDocKinds(kinds);
            setOpenGaps(gaps);
          });
        }

        const paramConv = searchParams.get("c");
        if (paramConv) {
          void openConversation(paramConv);
        } else if (convs.length > 0 && window.innerWidth >= 1024) {
          void openConversation(convs[0].id);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
          return;
        }
        toast.error(
          "Could not load messages",
          err instanceof ApiError ? err.detail : "Please try again",
        );
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [loadConversations, openConversation, router, searchParams, toast]);

  // React to ?c=<id> soft navigations (e.g., clicking a DM notification bell item)
  useEffect(() => {
    const paramConv = searchParams.get("c");
    if (paramConv && paramConv !== activeConvRef.current && user) {
      void openConversation(paramConv);
    }
  }, [openConversation, searchParams, user]);

  // Live SSE subscription for incoming DMs and read receipts
  useEffect(() => {
    if (!user) return;
    return subscribeRealtime((evt) => {
      if (evt.type === "dm_message") {
        const msg = evt.payload;
        const isCurrent = activeConvRef.current === msg.conversation_id;
        if (isCurrent) {
          setMessages((prev) =>
            prev.some((m) => m.id === msg.id) ? prev : [...prev, msg],
          );
          if (msg.sender_id !== user.id) {
            void api(`/messages/conversations/${msg.conversation_id}/read`, {
              method: "POST",
            }).catch(() => {});
          }
        }
        void loadConversations().catch(() => {});
      } else if (evt.type === "dm_read") {
        const { conversation_id, read_at } = evt.payload;
        if (activeConvRef.current === conversation_id) {
          setMessages((prev) =>
            prev.map((m) =>
              m.sender_id === user.id && !m.read_at ? { ...m, read_at } : m,
            ),
          );
        }
      }
    });
  }, [loadConversations, user]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, activeConvId]);

  // Load RBAC-filtered contacts when "New Message" dialog opens
  useEffect(() => {
    if (!newMsgOpen) return;
    let cancelled = false;
    setLoadingContacts(true);
    const t = setTimeout(() => {
      const qs = contactQuery.trim() ? `?q=${encodeURIComponent(contactQuery.trim())}` : "";
      api<DMParticipant[]>(`/directory/contacts${qs}`)
        .then((rows) => {
          if (!cancelled) setContacts(rows);
        })
        .catch(() => {})
        .finally(() => {
          if (!cancelled) setLoadingContacts(false);
        });
    }, contactQuery ? 180 : 0);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [contactQuery, newMsgOpen]);

  async function startChatWith(person: DMParticipant) {
    try {
      const conv = await api<DMConversation>("/messages/conversations", {
        method: "POST",
        body: { recipient_id: person.id },
      });
      setNewMsgOpen(false);
      setContactQuery("");
      setConversations((prev) => [conv, ...prev.filter((c) => c.id !== conv.id)]);
      await openConversation(conv.id);
    } catch (err) {
      toast.error(
        "Cannot start conversation",
        err instanceof ApiError ? err.detail : "Please try again",
      );
    }
  }

  function pickAttachment(file: File | null) {
    if (!file) return;
    if (file.size === 0) {
      toast.error("Empty file", "Please choose a non-empty file.");
      return;
    }
    if (file.size > MAX_ATTACHMENT_BYTES) {
      toast.error(
        "File too large",
        `Attachments must be 15 MB or smaller (selected ${formatBytes(file.size)}).`,
      );
      return;
    }
    setAttachedFile(file);
  }

  async function handleSend(e?: FormEvent) {
    e?.preventDefault();
    if (!activeConvId || sending) return;
    const text = body.trim();
    if (!text && !attachedFile) return;

    setSending(true);
    const form = new FormData();
    form.append("body", text);
    if (attachedFile) form.append("file", attachedFile);

    try {
      const sent = await api<DMMessage>(
        `/messages/conversations/${activeConvId}/messages`,
        {
          method: "POST",
          body: form,
        },
      );
      setBody("");
      setAttachedFile(null);
      setMessages((prev) =>
        prev.some((m) => m.id === sent.id) ? prev : [...prev, sent],
      );
      void loadConversations().catch(() => {});
    } catch (err) {
      toast.error(
        "Message failed",
        err instanceof ApiError ? err.detail : "Could not send message",
      );
    } finally {
      setSending(false);
    }
  }

  function onComposerKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (e.nativeEvent.isComposing) return;
      void handleSend();
    }
  }

  function onDropFile(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    const dropped = e.dataTransfer.files?.[0] ?? null;
    pickAttachment(dropped);
  }

  const activeConv = useMemo(
    () => conversations.find((c) => c.id === activeConvId) ?? null,
    [activeConvId, conversations],
  );

  const canPublishToArchive = Boolean(user && user.role !== "STUDENT");

  if (loading) {
    return (
      <main className="grid min-h-dvh place-items-center text-sm text-[var(--muted)]">
        Opening direct messages…
      </main>
    );
  }

  if (!user) return null;

  return (
    <main className="relative flex h-dvh flex-col overflow-hidden bg-[var(--background)]">
      <AuroraBackdrop subtle />

      {/* Compact Top Bar */}
      <header className="relative z-30 flex shrink-0 items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--background)]/92 px-3 py-2.5 backdrop-blur-md sm:gap-3 sm:px-4">
        <div className="flex shrink-0 items-center gap-2.5">
          <Link href="/chat" className="flex shrink-0 items-center gap-2 whitespace-nowrap">
            <span className="btn-primary grid size-7 shrink-0 place-items-center rounded-lg text-white">
              <BookOpen className="size-3.5" aria-hidden="true" />
            </span>
            <span className="font-display text-base font-semibold tracking-tight text-[var(--foreground)]">
              UnVerse<span className="text-[var(--accent-bright)]">.</span>
            </span>
          </Link>
          <span className="hidden items-center gap-1.5 rounded-full border border-[var(--gold)]/35 bg-[var(--gold-soft)] px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--gold)] md:inline-flex">
            <MessageCircle className="size-3" aria-hidden="true" />
            Direct Messages
          </span>
        </div>

        <nav
          aria-label="Primary"
          className="flex shrink-0 items-center gap-1.5 whitespace-nowrap sm:gap-2"
        >
          <Link
            href="/chat"
            className="hidden shrink-0 items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-2.5 py-1.5 text-xs font-medium transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)] sm:inline-flex"
          >
            <MessageSquareText className="size-3.5 text-[var(--accent)]" aria-hidden="true" />
            <span className="hidden lg:inline">Ask Agent</span>
          </Link>
          <Link
            href="/dashboard"
            className="hidden shrink-0 items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-2.5 py-1.5 text-xs font-medium transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)] sm:inline-flex"
          >
            <LayoutDashboard className="size-3.5 text-[var(--accent)]" aria-hidden="true" />
            <span className="hidden lg:inline">Library</span>
          </Link>
          <Link
            href="/directory"
            className="hidden shrink-0 items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-2.5 py-1.5 text-xs font-medium transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)] sm:inline-flex"
          >
            <Users className="size-3.5 text-[var(--accent)]" aria-hidden="true" />
            <span className="hidden lg:inline">Faculty &amp; Staff</span>
          </Link>
          {user.role === "ADMIN" ? (
            <Link
              href="/admin"
              className="hidden shrink-0 items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-2.5 py-1.5 text-xs font-medium transition hover:border-[var(--ochre)]/40 hover:bg-[var(--wash)] sm:inline-flex"
            >
              <Shield className="size-3.5 text-[var(--ochre)]" aria-hidden="true" />
              <span className="hidden lg:inline">Admin</span>
            </Link>
          ) : null}
          <CampusHeaderActions showDirectory={false} showMessages={false} />
          <div className="hidden sm:block">
            <ThemeToggle />
          </div>
          <MobileNavMenu
            showChat
            showDirectory
            showLibrary
            isAdmin={user.role === "ADMIN"}
          />
        </nav>
      </header>

      {/* Main 2-Pane Split */}
      <div className="flex min-h-0 flex-1">
        {/* Left Conversation List */}
        <aside
          className={`w-full shrink-0 flex-col border-r border-[var(--border)] bg-[var(--panel)] lg:flex lg:w-80 ${
            activeConvId ? "hidden" : "flex"
          }`}
        >
          <div className="flex items-center justify-between border-b px-4 py-3">
            <div>
              <h1 className="text-sm font-semibold tracking-tight">Conversations</h1>
              <p className="text-[11px] text-[var(--muted)]">
                {user.role === "STUDENT"
                  ? "Teachers, Staff & Super Admin"
                  : "Students, Faculty & Staff"}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setNewMsgOpen(true)}
              className="btn-primary inline-flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs font-semibold"
            >
              <Plus className="size-3.5" />
              New
            </button>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto p-2">
            {conversations.length === 0 ? (
              <div className="px-4 py-12 text-center">
                <MessageCircle className="mx-auto size-8 text-[var(--muted)]/40" />
                <p className="mt-2 text-xs font-semibold">No messages yet</p>
                <p className="mt-1 text-[11px] leading-relaxed text-[var(--muted)]">
                  {user.role === "STUDENT"
                    ? "Start a conversation with Mr. Abrar, Mr. Karim, Ms. Jannat, or any university office to ask for notices or files."
                    : "Click New to message a student or colleague, or wait for incoming student requests."}
                </p>
                <button
                  type="button"
                  onClick={() => setNewMsgOpen(true)}
                  className="btn-primary mt-4 inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold"
                >
                  <Plus className="size-3.5" />
                  Start a conversation
                </button>
              </div>
            ) : (
              <ul className="space-y-1">
                {conversations.map((conv) => {
                  const selected = conv.id === activeConvId;
                  const other = conv.other_user;
                  return (
                    <li key={conv.id}>
                      <button
                        type="button"
                        onClick={() => void openConversation(conv.id)}
                        className={`flex w-full items-start gap-3 rounded-2xl px-3 py-2.5 text-left transition ${
                          selected
                            ? "border border-[var(--accent)]/35 bg-[var(--accent-soft)]/80"
                            : "hover:bg-[var(--wash)]/70"
                        }`}
                      >
                        <div className="relative shrink-0">
                          <span className="grid size-10 place-items-center rounded-xl border border-[var(--border)] bg-gradient-to-br from-[#B51232] to-[#5E1A30] font-display text-sm font-bold text-[#FFF1F3] shadow-sm">
                            {initials(other.full_name)}
                          </span>
                          <span
                            className={`absolute -right-0.5 -bottom-0.5 size-3 rounded-full ring-2 ring-[var(--panel)] ${statusDotClass(other.availability_status)}`}
                          />
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-1.5">
                            <p className="truncate text-xs font-semibold">
                              {other.full_name}
                            </p>
                            <span className="shrink-0 font-mono text-[10px] text-[var(--muted)]">
                              {shortTime(conv.last_message_at)}
                            </span>
                          </div>
                          <p className="font-mono text-[10px] text-[var(--gold)] uppercase">
                            {other.role}
                            {other.department_code ? ` · ${other.department_code}` : ""}
                          </p>
                          <div className="mt-0.5 flex items-center justify-between gap-2">
                            <p className="truncate text-[11px] text-[var(--muted)]">
                              {conv.last_message_preview || "Start chatting…"}
                            </p>
                            {conv.unread_count > 0 ? (
                              <span className="inline-flex min-w-[1.15rem] shrink-0 items-center justify-center rounded-full bg-[var(--accent-bright)] px-1.5 py-px font-mono text-[10px] font-bold text-white">
                                {conv.unread_count}
                              </span>
                            ) : null}
                          </div>
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </aside>

        {/* Right Active Thread */}
        <section
          onDragOver={(e) => {
            if (!activeConvId) return;
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDropFile}
          className={`relative flex min-w-0 flex-1 flex-col ${
            activeConvId ? "flex" : "hidden lg:flex"
          }`}
        >
          {dragging ? (
            <div className="pointer-events-none absolute inset-4 z-30 grid place-items-center rounded-3xl border-2 border-dashed border-[var(--accent)] bg-[var(--accent-soft)]/85 backdrop-blur-sm">
              <div className="text-center">
                <UploadCloud className="mx-auto size-10 text-[var(--accent)]" />
                <p className="mt-2 text-sm font-semibold text-[var(--accent)]">
                  Drop image or document to attach (max 15 MB)
                </p>
              </div>
            </div>
          ) : null}

          {!activeConv ? (
            <div className="grid flex-1 place-items-center p-8 text-center">
              <div className="max-w-sm">
                <div className="mx-auto grid size-14 place-items-center rounded-2xl bg-[var(--accent-soft)] text-[var(--accent)]">
                  <MessageCircle className="size-7" />
                </div>
                <h2 className="mt-4 font-display text-2xl tracking-tight">
                  Direct Campus Messaging
                </h2>
                <p className="mt-2 text-xs leading-relaxed text-[var(--muted)]">
                  Message Teachers, Staff, and Super Admin directly, share images or
                  PDFs privately, and let Staff promote shared notices into the university
                  archive in 1 click.
                </p>
                <button
                  type="button"
                  onClick={() => setNewMsgOpen(true)}
                  className="btn-primary mt-5 inline-flex items-center gap-1.5 rounded-xl px-5 py-2.5 text-xs font-semibold"
                >
                  <Plus className="size-4" />
                  New Message
                </button>
              </div>
            </div>
          ) : (
            <>
              {/* Thread Header */}
              <div className="flex shrink-0 items-center justify-between gap-3 border-b bg-[var(--surface)]/75 px-4 py-3 backdrop-blur-md">
                <div className="flex min-w-0 items-center gap-3">
                  <button
                    type="button"
                    onClick={() => setActiveConvId(null)}
                    aria-label="Back to conversations"
                    className="rounded-xl border bg-[var(--surface)] p-1.5 text-[var(--muted)] lg:hidden"
                  >
                    <ArrowLeft className="size-4" />
                  </button>
                  <div className="relative shrink-0">
                    <span className="grid size-10 place-items-center rounded-xl border border-[var(--border)] bg-gradient-to-br from-[#B51232] to-[#5E1A30] font-display text-sm font-bold text-[#FFF1F3]">
                      {initials(activeConv.other_user.full_name)}
                    </span>
                    <span
                      className={`absolute -right-0.5 -bottom-0.5 size-3 rounded-full ring-2 ring-[var(--panel)] ${statusDotClass(activeConv.other_user.availability_status)}`}
                    />
                  </div>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      {activeConv.other_user.role !== "STUDENT" ? (
                        <Link
                          href={`/profiles/${activeConv.other_user.id}`}
                          className="truncate text-sm font-semibold hover:text-[var(--accent)] hover:underline"
                        >
                          {activeConv.other_user.full_name}
                        </Link>
                      ) : (
                        <span className="truncate text-sm font-semibold">
                          {activeConv.other_user.full_name}
                        </span>
                      )}
                      <span className="rounded-full border bg-[var(--background)] px-2 py-px font-mono text-[9px] font-semibold uppercase text-[var(--muted)]">
                        {activeConv.other_user.role}
                      </span>
                    </div>
                    <p className="truncate text-[11px] text-[var(--muted)]">
                      {activeConv.other_user.designation ??
                        activeConv.other_user.department_code ??
                        activeConv.other_user.email}
                      {activeConv.other_user.office_room
                        ? ` · ${activeConv.other_user.office_room}`
                        : ""}
                    </p>
                  </div>
                </div>

                {activeConv.other_user.role !== "STUDENT" ? (
                  <Link
                    href={`/profiles/${activeConv.other_user.id}`}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-1.5 text-xs font-medium transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)]"
                  >
                    <ExternalLink className="size-3.5 text-[var(--accent)]" />
                    <span className="hidden sm:inline">View Profile &amp; Uploads</span>
                  </Link>
                ) : null}
              </div>

              {/* Message Stream */}
              <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
                <div className="mx-auto flex max-w-3xl flex-col gap-3">
                  {loadingThread ? (
                    <div className="space-y-3 py-8 animate-pulse">
                      <div className="h-14 w-2/3 rounded-2xl bg-[var(--wash)]" />
                      <div className="ml-auto h-12 w-1/2 rounded-2xl bg-[var(--wash)]" />
                    </div>
                  ) : messages.length === 0 ? (
                    <div className="my-12 rounded-2xl border border-dashed bg-[var(--surface)]/50 p-8 text-center">
                      <p className="text-xs font-semibold">
                        Say hello to {activeConv.other_user.full_name}
                      </p>
                      <p className="mt-1 text-[11px] text-[var(--muted)]">
                        Messages and attachments here are strictly private between the two
                        of you.
                      </p>
                    </div>
                  ) : (
                    messages.map((msg) => {
                      const mine = msg.sender_id === user.id;
                      const isImage = Boolean(
                        msg.has_attachment &&
                          msg.attachment_type?.startsWith("IMAGE_"),
                      );
                      return (
                        <div
                          key={msg.id}
                          className={`flex flex-col ${mine ? "items-end" : "items-start"}`}
                        >
                          <div
                            className={`max-w-[85%] rounded-2xl px-4 py-3 shadow-sm sm:max-w-[72%] ${
                              mine
                                ? "bubble-user rounded-br-md"
                                : "card-sheet rounded-bl-md"
                            }`}
                          >
                            {/* Inline Image Attachment */}
                            {isImage ? (
                              <div className="mb-2">
                                <button
                                  type="button"
                                  onClick={() => setLightboxMsg(msg)}
                                  className="group relative block overflow-hidden rounded-xl border border-black/10"
                                >
                                  <img
                                    src={dmAttachmentPreviewUrl(msg.id)}
                                    alt={msg.attachment_name ?? "Attached image"}
                                    width={360}
                                    height={240}
                                    loading="lazy"
                                    className="max-h-64 w-auto max-w-full rounded-xl object-cover transition group-hover:scale-[1.02]"
                                  />
                                </button>
                                <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                                  <span className="truncate opacity-80">
                                    {msg.attachment_name} ·{" "}
                                    {formatBytes(msg.attachment_size_bytes)}
                                  </span>
                                  <a
                                    href={dmAttachmentFileUrl(msg.id)}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="inline-flex items-center gap-1 underline opacity-90 hover:opacity-100"
                                  >
                                    <Download className="size-3" />
                                    Original
                                  </a>
                                </div>
                              </div>
                            ) : msg.has_attachment ? (
                              <div className="mb-2 flex items-center gap-2.5 rounded-xl border border-[var(--border)] bg-[var(--panel)] p-2.5 text-[var(--foreground)]">
                                <span className="grid size-9 shrink-0 place-items-center rounded-lg border border-[var(--border)] bg-[var(--popover)] text-[var(--rose)]">
                                  <FileText className="size-4" />
                                </span>
                                <div className="min-w-0 flex-1">
                                  <p className="truncate text-xs font-semibold">
                                    {msg.attachment_name ?? "Attachment"}
                                  </p>
                                  <p className="font-mono text-[10px] text-[var(--gold)]">
                                    {msg.attachment_type} ·{" "}
                                    {formatBytes(msg.attachment_size_bytes)}
                                  </p>
                                </div>
                                <a
                                  href={dmAttachmentFileUrl(msg.id)}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--foreground)] transition hover:border-[var(--accent)] hover:bg-[var(--popover)]"
                                >
                                  <Download className="size-3" />
                                  Open
                                </a>
                              </div>
                            ) : null}

                            {msg.body ? (
                              <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">
                                {msg.body}
                              </p>
                            ) : null}

                            {/* Staff/Teacher/Admin 1-Click Publish to Archive */}
                            {canPublishToArchive && msg.has_attachment ? (
                              <div className="mt-2.5 border-t border-[var(--border)] pt-2">
                                {msg.published_doc_id ? (
                                  <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-[var(--gold)]">
                                    <CheckCircle2 className="size-3.5" />
                                    Published to University Archive
                                  </span>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => setPublishTarget(msg)}
                                    className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--accent)]/45 bg-[var(--accent-soft)] px-2.5 py-1 text-[11px] font-semibold text-[var(--rose)] transition hover:bg-[var(--accent)] hover:text-white"
                                  >
                                    <FileUp className="size-3" />
                                    Publish to Archive
                                  </button>
                                )}
                              </div>
                            ) : null}
                          </div>

                          <div className="mt-1 flex items-center gap-1 px-1 font-mono text-[10px] text-[var(--muted)]">
                            <span>{shortTime(msg.created_at)}</span>
                            {mine ? (
                              msg.read_at ? (
                                <CheckCheck
                                  className="size-3.5 text-[var(--gold)]"
                                  aria-label="Read"
                                />
                              ) : (
                                <Check className="size-3" aria-label="Sent" />
                              )
                            ) : null}
                          </div>
                        </div>
                      );
                    })
                  )}
                  <div ref={bottomRef} />
                </div>
              </div>

              {/* Composer */}
              <div className="shrink-0 border-t bg-[var(--background)]/95 px-4 py-3 backdrop-blur">
                <div className="mx-auto max-w-3xl">
                  {attachedFile ? (
                    <div className="mb-2 flex items-center gap-2.5 rounded-2xl border border-[var(--accent)]/30 bg-[var(--accent-soft)]/50 px-3 py-2">
                      {attachedPreviewUrl ? (
                        <img
                          src={attachedPreviewUrl}
                          alt="Selected preview"
                          className="size-10 rounded-lg object-cover"
                        />
                      ) : (
                        <span className="grid size-9 place-items-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)]">
                          <FileText className="size-4" />
                        </span>
                      )}
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-xs font-semibold">
                          {attachedFile.name}
                        </p>
                        <p className="font-mono text-[10px] text-[var(--muted)]">
                          {formatBytes(attachedFile.size)} · Ready to send
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() => setAttachedFile(null)}
                        aria-label="Remove attachment"
                        className="rounded-lg p-1 text-[var(--muted)] hover:bg-[var(--wash)] hover:text-[var(--foreground)]"
                      >
                        <X className="size-4" />
                      </button>
                    </div>
                  ) : null}

                  <form
                    onSubmit={(e) => void handleSend(e)}
                    className="card-sheet flex items-end gap-2 rounded-2xl p-2 focus-within:border-[var(--accent)] focus-within:ring-2 focus-within:ring-[var(--accent)]/12"
                  >
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept={ACCEPTED_DM_EXTS}
                      onChange={(e) => {
                        pickAttachment(e.target.files?.[0] ?? null);
                        e.currentTarget.value = "";
                      }}
                      className="hidden"
                    />
                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      disabled={sending}
                      title="Attach image or file (up to 15 MB)"
                      aria-label="Attach image or file"
                      className="grid size-9 shrink-0 place-items-center rounded-xl border bg-[var(--background)] text-[var(--muted)] transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)] hover:text-[var(--accent)] disabled:opacity-40"
                    >
                      <Paperclip className="size-4" />
                    </button>

                    <textarea
                      value={body}
                      onChange={(e) => setBody(e.target.value)}
                      onKeyDown={onComposerKeyDown}
                      rows={1}
                      maxLength={4000}
                      placeholder={`Message ${activeConv.other_user.full_name}… (or attach an image/PDF)`}
                      className="max-h-32 min-h-[2.25rem] flex-1 resize-none bg-transparent px-1 py-1.5 text-sm outline-none field-sizing-content placeholder:text-[var(--muted)]"
                    />

                    <button
                      type="submit"
                      disabled={sending || (!body.trim() && !attachedFile)}
                      className="btn-primary inline-flex h-9 shrink-0 items-center gap-1.5 rounded-xl px-4 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      {sending ? (
                        <Loader2 className="size-3.5 animate-spin" />
                      ) : (
                        <Send className="size-3.5" />
                      )}
                      Send
                    </button>
                  </form>
                  <p className="mt-1.5 flex items-center justify-between px-1 text-[10px] text-[var(--muted)]">
                    <span>
                      Private 1-to-1 thread · Images, PDFs &amp; Docs up to 15 MB
                    </span>
                    <span className="hidden sm:inline">
                      Enter to send · Shift+Enter newline
                    </span>
                  </p>
                </div>
              </div>
            </>
          )}
        </section>
      </div>

      {/* New Message Contact Picker Modal */}
      <ModalDialog
        open={newMsgOpen}
        onClose={() => setNewMsgOpen(false)}
        title="Start a Direct Message"
        subtitle={
          user.role === "STUDENT"
            ? "Choose any Teacher, Staff member, or Super Admin. Student-to-student messaging is disabled."
            : "Select a student, teacher, staff member, or administrator."
        }
        maxWidthClass="max-w-lg"
      >
        <div className="space-y-3 px-6 py-4">
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-[var(--muted)]" />
            <input
              value={contactQuery}
              onChange={(e) => setContactQuery(e.target.value)}
              placeholder="Search Mr. Abrar, Mr. Karim, Ms. Jannat…"
              autoFocus
              className="w-full rounded-xl border bg-[var(--background)] py-2 pr-3 pl-9 text-xs outline-none focus:border-[var(--accent)]"
            />
          </div>

          <div className="max-h-80 overflow-y-auto">
            {loadingContacts ? (
              <div className="space-y-2 py-4 animate-pulse">
                {[0, 1, 2].map((i) => (
                  <div key={i} className="h-14 rounded-xl bg-[var(--wash)]" />
                ))}
              </div>
            ) : contacts.length === 0 ? (
              <p className="py-8 text-center text-xs text-[var(--muted)]">
                No matching contacts found.
              </p>
            ) : (
              <ul className="space-y-1.5">
                {contacts.map((person) => (
                  <li key={person.id}>
                    <button
                      type="button"
                      onClick={() => void startChatWith(person)}
                      className="flex w-full items-center gap-3 rounded-2xl border bg-[var(--background)]/60 p-3 text-left transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)]"
                    >
                      <div className="relative shrink-0">
                        <span className="grid size-10 place-items-center rounded-xl border border-[var(--border)] bg-gradient-to-br from-[#B51232] to-[#5E1A30] font-display text-sm font-bold text-[#FFF1F3]">
                          {initials(person.full_name)}
                        </span>
                        <span
                          className={`absolute -right-0.5 -bottom-0.5 size-3 rounded-full ring-2 ring-[var(--panel)] ${statusDotClass(person.availability_status)}`}
                        />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <p className="truncate text-xs font-semibold">
                            {person.full_name}
                          </p>
                          <span className="rounded-full bg-[var(--accent-soft)] px-2 py-px font-mono text-[9px] font-semibold uppercase text-[var(--accent)]">
                            {person.role}
                          </span>
                        </div>
                        <p className="truncate text-[11px] text-[var(--muted)]">
                          {person.designation ?? person.email}
                          {person.department_code ? ` · ${person.department_code}` : ""}
                          {person.office_room ? ` · ${person.office_room}` : ""}
                        </p>
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </ModalDialog>

      {/* Image Lightbox Modal (native light-dismiss dialog) */}
      <ModalDialog
        open={lightboxMsg !== null}
        onClose={() => setLightboxMsg(null)}
        title={lightboxMsg?.attachment_name ?? "Image Preview"}
        subtitle={
          lightboxMsg
            ? `Shared by ${lightboxMsg.sender_name} · ${formatBytes(lightboxMsg.attachment_size_bytes)}`
            : undefined
        }
        maxWidthClass="max-w-3xl"
      >
        {lightboxMsg ? (
          <div className="space-y-4 px-6 py-5">
            <div className="flex justify-center overflow-hidden rounded-2xl border bg-black/5 p-2 dark:bg-black/30">
              <img
                src={dmAttachmentPreviewUrl(lightboxMsg.id)}
                alt={lightboxMsg.attachment_name ?? "Attached image"}
                className="max-h-[68dvh] w-auto rounded-xl object-contain"
              />
            </div>
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs text-[var(--muted)]">
                <ImageIcon className="size-3.5" />
                {lightboxMsg.attachment_type}
              </span>
              <a
                href={dmAttachmentFileUrl(lightboxMsg.id)}
                target="_blank"
                rel="noreferrer"
                className="btn-primary inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold"
              >
                <Download className="size-3.5" />
                Download Original
              </a>
            </div>
          </div>
        ) : null}
      </ModalDialog>

      {/* 1-Click Publish DM Attachment to Archive Modal (Staff / Teacher / Admin) */}
      {canPublishToArchive ? (
        <PublishAttachmentDialog
          message={publishTarget}
          user={user}
          categories={categories}
          departments={departments}
          docKinds={docKinds}
          openGaps={openGaps}
          onClose={() => setPublishTarget(null)}
          onPublished={(res) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === res.message_id
                  ? { ...m, published_doc_id: res.document.id }
                  : m,
              ),
            );
            setPublishTarget(null);
            toast.success(
              "Published to university archive!",
              `"${res.document.title_en}" is now indexing and will auto-notify matching students.`,
            );
          }}
        />
      ) : null}
    </main>
  );
}

function PublishAttachmentDialog({
  message,
  user,
  categories,
  departments,
  docKinds,
  openGaps,
  onClose,
  onPublished,
}: {
  message: DMMessage | null;
  user: User;
  categories: Category[];
  departments: Department[];
  docKinds: DocumentKindItem[];
  openGaps: OpenGapItem[];
  onClose: () => void;
  onPublished: (result: DMPublishResult) => void;
}) {
  const [analyzing, setAnalyzing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [titleEn, setTitleEn] = useState("");
  const [titleBn, setTitleBn] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [documentKind, setDocumentKind] = useState<DocumentKind>("OFFICIAL_NOTICE");
  const [departmentId, setDepartmentId] = useState("");
  const [courseCode, setCourseCode] = useState("");
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [fulfillsGapId, setFulfillsGapId] = useState("");
  const [aiSummary, setAiSummary] = useState("");

  const allowedCategoryGroups = useMemo(() => {
    const groups = categories.map((parent) => ({
      parent,
      children: parent.children.length > 0 ? parent.children : [parent],
    }));
    if (user.role === "ADMIN") return groups;
    return groups
      .map((g) => ({
        ...g,
        children: g.children.filter((c) =>
          (c.allowed_upload_roles ?? []).includes(user.role),
        ),
      }))
      .filter((g) => g.children.length > 0);
  }, [categories, user.role]);

  useEffect(() => {
    if (!message) return;
    let cancelled = false;
    setError(null);
    setAnalyzing(true);
    setAiSummary("");
    setFulfillsGapId("");
    setTitleEn(
      (message.attachment_name ?? "Uploaded Document")
        .replace(/\.[^.]+$/, "")
        .replace(/[-_]+/g, " "),
    );
    setTitleBn("");
    setCategoryId(allowedCategoryGroups[0]?.children[0]?.id ?? "");
    setDocumentKind("OFFICIAL_NOTICE");
    setDepartmentId(user.department_id ?? "");
    setCourseCode("");
    setEffectiveFrom("");

    api<DocumentAnalyzeResult>(`/messages/attachments/${message.id}/analyze`, {
      method: "POST",
    })
      .then((res) => {
        if (cancelled) return;
        if (res.title_en) setTitleEn(res.title_en);
        if (res.title_bn) setTitleBn(res.title_bn);
        if (res.category_id) setCategoryId(res.category_id);
        if (res.document_kind) setDocumentKind(res.document_kind);
        if (res.department_id) setDepartmentId(res.department_id);
        if (res.course_code) setCourseCode(res.course_code);
        if (res.effective_from) setEffectiveFrom(res.effective_from);
        if (res.summary) setAiSummary(res.summary);
      })
      .catch(() => {
        // heuristic fallback already prefilled above
      })
      .finally(() => {
        if (!cancelled) setAnalyzing(false);
      });

    return () => {
      cancelled = true;
    };
  }, [allowedCategoryGroups, message, user.department_id]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!message || !titleEn.trim() || !categoryId || submitting) return;
    setSubmitting(true);
    setError(null);

    const form = new FormData();
    form.append("title_en", titleEn.trim());
    form.append("category_id", categoryId);
    form.append("document_kind", documentKind);
    if (titleBn.trim()) form.append("title_bn", titleBn.trim());
    if (departmentId) form.append("department_id", departmentId);
    if (courseCode.trim()) form.append("course_code", courseCode.trim());
    if (effectiveFrom) form.append("effective_from", effectiveFrom);
    if (fulfillsGapId) form.append("fulfills_gap_id", fulfillsGapId);

    try {
      const result = await api<DMPublishResult>(
        `/messages/attachments/${message.id}/publish`,
        {
          method: "POST",
          body: form,
        },
      );
      onPublished(result);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Could not publish attachment");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <ModalDialog
      open={message !== null}
      onClose={onClose}
      title="Publish DM Attachment to Archive"
      subtitle={
        message
          ? `Promote "${message.attachment_name}" into official RAG search and auto-notify waiting students.`
          : undefined
      }
      maxWidthClass="max-w-xl"
      preventDismiss={submitting}
    >
      <form onSubmit={(e) => void submit(e)} className="space-y-4 px-6 py-5">
        {analyzing ? (
          <div className="flex items-center gap-2 rounded-xl border border-[var(--accent)]/30 bg-[var(--accent-soft)]/70 px-3 py-2 text-xs text-[var(--accent)]">
            <Loader2 className="size-3.5 animate-spin" />
            AI is inspecting the attachment to suggest title &amp; category…
          </div>
        ) : aiSummary ? (
          <div className="flex items-start gap-2 rounded-xl border border-[var(--accent)]/25 bg-[var(--accent-soft)]/50 px-3 py-2 text-xs text-[var(--accent)]">
            <Sparkles className="mt-0.5 size-3.5 shrink-0" />
            <span>{aiSummary}</span>
          </div>
        ) : null}

        {error ? (
          <p className="rounded-xl border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-3 py-2 text-xs text-[var(--rose)]">
            {error}
          </p>
        ) : null}

        <label className="block space-y-1">
          <span className="text-xs font-medium text-[var(--muted)]">
            Document Title (English) *
          </span>
          <input
            value={titleEn}
            onChange={(e) => setTitleEn(e.target.value)}
            required
            minLength={2}
            maxLength={300}
            className="w-full rounded-xl border bg-[var(--background)] px-3 py-2 text-xs outline-none focus:border-[var(--accent)]"
          />
        </label>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--muted)]">Category *</span>
            <select
              value={categoryId}
              onChange={(e) => setCategoryId(e.target.value)}
              required
              className="w-full rounded-xl border bg-[var(--background)] px-2.5 py-2 text-xs outline-none focus:border-[var(--accent)]"
            >
              <option value="">Select category…</option>
              {allowedCategoryGroups.map((g) => (
                <optgroup key={g.parent.id} label={g.parent.name_en}>
                  {g.children.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name_en}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--muted)]">
              Document Kind
            </span>
            <select
              value={documentKind}
              onChange={(e) => setDocumentKind(e.target.value as DocumentKind)}
              className="w-full rounded-xl border bg-[var(--background)] px-2.5 py-2 text-xs outline-none focus:border-[var(--accent)]"
            >
              {docKinds.length > 0 ? (
                docKinds.map((k) => (
                  <option key={k.id} value={k.id}>
                    {k.name_en}
                  </option>
                ))
              ) : (
                <option value="OFFICIAL_NOTICE">Official Notice</option>
              )}
            </select>
          </label>
        </div>

        <div className="grid gap-3 sm:grid-cols-3">
          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--muted)]">Department</span>
            <select
              value={departmentId}
              onChange={(e) => setDepartmentId(e.target.value)}
              className="w-full rounded-xl border bg-[var(--background)] px-2.5 py-2 text-xs outline-none focus:border-[var(--accent)]"
            >
              <option value="">University-wide</option>
              {departments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.code}
                </option>
              ))}
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--muted)]">Course Code</span>
            <input
              value={courseCode}
              onChange={(e) => setCourseCode(e.target.value)}
              placeholder="e.g. CSE-301"
              maxLength={30}
              className="w-full rounded-xl border bg-[var(--background)] px-2.5 py-2 text-xs outline-none focus:border-[var(--accent)]"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--muted)]">
              Effective Date
            </span>
            <input
              type="date"
              value={effectiveFrom}
              onChange={(e) => setEffectiveFrom(e.target.value)}
              className="w-full rounded-xl border bg-[var(--background)] px-2.5 py-2 text-xs outline-none focus:border-[var(--accent)]"
            />
          </label>
        </div>

        {openGaps.length > 0 ? (
          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--muted)]">
              Also fulfill a student Knowledge Gap? (Optional — auto-matches too!)
            </span>
            <select
              value={fulfillsGapId}
              onChange={(e) => setFulfillsGapId(e.target.value)}
              className="w-full rounded-xl border bg-[var(--background)] px-2.5 py-2 text-xs outline-none focus:border-[var(--accent)]"
            >
              <option value="">Auto-detect matching gaps automatically</option>
              {openGaps.map((g) => (
                <option key={g.id} value={g.id}>
                  ({g.watcher_count} waiting) {g.raw_query.slice(0, 80)}
                </option>
              ))}
            </select>
          </label>
        ) : null}

        <div className="flex items-center justify-end gap-2 border-t pt-4">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded-xl border bg-[var(--surface)] px-4 py-2 text-xs font-medium hover:bg-[var(--wash)]"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={submitting || !titleEn.trim() || !categoryId}
            className="btn-primary inline-flex items-center gap-1.5 rounded-xl px-5 py-2 text-xs font-semibold disabled:opacity-40"
          >
            {submitting ? (
              <Loader2 className="size-3.5 animate-spin" />
            ) : (
              <FileUp className="size-3.5" />
            )}
            Publish &amp; Index
          </button>
        </div>
      </form>
    </ModalDialog>
  );
}
