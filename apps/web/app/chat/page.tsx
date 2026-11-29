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
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  BookOpen,
  Check,
  ChevronDown,
  Cpu,
  ExternalLink,
  Filter,
  History,
  LayoutDashboard,
  LogOut,
  Plus,
  RotateCcw,
  Send,
  Shield,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  UserCheck,
  Users,
  X,
} from "lucide-react";

import { CitationDrawer } from "@/components/chat/citation-drawer";
import { MarkdownRich } from "@/components/chat/markdown-rich";
import { ConfirmDialog } from "@/components/ui/dialog";
import { MobileNavMenu } from "@/components/ui/mobile-nav-menu";
import { AuroraBackdrop, SpotlightCard } from "@/components/ui/motion";
import { CampusHeaderActions } from "@/components/ui/notification-bell";
import { useToast } from "@/components/ui/providers";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import { ApiError, api, formatDocumentKind, streamChat } from "@/lib/api";
import type {
  Category,
  ChatLanguage,
  ChatSession,
  ChatSessionDetail,
  Citation,
  Department,
  DocumentKind,
  DocumentKindItem,
  ModelSpec,
  ModelsCatalog,
  User,
} from "@/lib/types";

const MAX_SCOPE = 8;

const FALLBACK_MODELS: ModelSpec[] = [
  {
    id: "deepseek-v4.1-flash:free",
    label: "DeepSeek v4.1 Flash (Free)",
    short_label: "DeepSeek Free",
    description: "Fast, zero-cost bilingual answers.",
    badge: "Fast · Free",
    tier: "free",
    supports_vision: false,
    is_default: true,
  },
  {
    id: "deepseek-v4.1-flash-1017",
    label: "DeepSeek v4.1 Flash 1017",
    short_label: "DeepSeek 1017",
    description: "Balanced reasoning with structured tables.",
    badge: "Balanced",
    tier: "balanced",
    supports_vision: false,
    is_default: false,
  },
  {
    id: "gpt-6-luna",
    label: "GPT-6 Luna",
    short_label: "GPT-6 Luna",
    description: "Flagship reasoning & complex conflict resolution.",
    badge: "Flagship · Vision",
    tier: "flagship",
    supports_vision: true,
    is_default: false,
  },
];

const SAMPLE_QUESTIONS = [
  {
    en: "What's the latest update?",
    bn: "সর্বশেষ আপডেট ও নতুন নোটিশ কী?",
    tag: "Latest Notices",
  },
  {
    en: "When is the CSE 301 final exam, and which room?",
    bn: "সিএসই ৩০১ ফাইনাল পরীক্ষা কোন কক্ষে হবে?",
    tag: "Conflict Resolution",
  },
  {
    en: "semester fee late korle koto fine?",
    bn: "বিলম্ব ফি ও জরিমানা কত?",
    tag: "Banglish · Fees",
  },
  {
    en: "What are the library opening hours?",
    bn: "লাইব্রেরি কখন খোলা থাকে?",
    tag: "Campus Rules",
  },
];

type UiMessage = {
  id: string;
  sender: "USER" | "ASSISTANT";
  content: string;
  citations: Citation[];
  verdict?: string | null;
  provider?: string | null;
  model?: string | null;
  latency_ms?: number | null;
  cached?: boolean;
  streaming?: boolean;
  stopped?: boolean;
  error?: string | null;
};

export default function ChatPage() {
  return (
    <Suspense
      fallback={
        <main className="grid min-h-dvh place-items-center text-sm text-[var(--muted)]">
          Opening the knowledge studio…
        </main>
      }
    >
      <ChatContent />
    </Suspense>
  );
}

function ChatContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const toast = useToast();

  const [user, setUser] = useState<User | null>(null);
  const [categories, setCategories] = useState<Category[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [docKinds, setDocKinds] = useState<DocumentKindItem[]>([]);
  const [models, setModels] = useState<ModelSpec[]>(FALLBACK_MODELS);
  const [llmAvailable, setLlmAvailable] = useState(false);

  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<UiMessage[]>([]);

  // Composer & Filters
  const [input, setInput] = useState("");
  const [scope, setScope] = useState<string[]>([]);
  const [departmentId, setDepartmentId] = useState<string>("");
  const [uploaderId, setUploaderId] = useState<string>("");
  const [uploaderName, setUploaderName] = useState<string>("");
  const [selectedKinds, setSelectedKinds] = useState<DocumentKind[]>([]);
  const [includeCommunity, setIncludeCommunity] = useState(true);
  const [lang, setLang] = useState<ChatLanguage>("auto");
  const [selectedModel, setSelectedModel] = useState<string>("deepseek-v4.1-flash:free");
  const handledAskRef = useRef<string | null>(null);

  // UI state
  const [booting, setBooting] = useState(true);
  const [loadingSession, setLoadingSession] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [activeCitation, setActiveCitation] = useState<Citation | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ChatSession | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const isNearBottomRef = useRef(true);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const activeIdRef = useRef<string | null>(null);
  const sessionLoadSeqRef = useRef(0);

  const syncTextareaHeight = useCallback((el: HTMLTextAreaElement | null) => {
    if (!el || typeof window === "undefined") return;
    if (window.CSS?.supports?.("field-sizing", "content")) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, []);

  useEffect(() => {
    activeIdRef.current = activeId;
  }, [activeId]);

  const loadSessions = useCallback(async () => {
    try {
      const rows = await api<ChatSession[]>("/chat/sessions?limit=50");
      setSessions(rows);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
      }
    }
  }, [router]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const me = await api<User>("/auth/me");
        if (cancelled) return;
        setUser(me);
        const [tree, depts, kinds, catalog, rows] = await Promise.all([
          api<Category[]>("/categories"),
          api<Department[]>("/departments").catch(() => []),
          api<DocumentKindItem[]>("/document-kinds").catch(() => []),
          api<ModelsCatalog>("/chat/models").catch(() => null),
          api<ChatSession[]>("/chat/sessions?limit=50"),
        ]);
        if (cancelled) return;
        setCategories(tree);
        setDepartments(depts);
        setDocKinds(kinds);
        if (catalog && catalog.models.length > 0) {
          setModels(catalog.models);
          setSelectedModel(catalog.default_model);
          setLlmAvailable(catalog.available);
        }
        setSessions(rows);
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiError ? err.detail : "Could not load workspace");
      } finally {
        if (!cancelled) setBooting(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [router]);

  useEffect(() => {
    return () => abortRef.current?.abort();
  }, []);

  useEffect(() => {
    if (!isNearBottomRef.current) return;
    bottomRef.current?.scrollIntoView({ behavior: streaming ? "auto" : "smooth" });
  }, [messages, streaming]);

  useEffect(() => {
    if (!input) {
      syncTextareaHeight(inputRef.current);
    }
  }, [input, syncTextareaHeight]);

  // Fixed race-free openSession + restores full saved scope, kinds, community, department, lang, and model!
  const openSession = useCallback(
    async (id: string) => {
      if (id === activeIdRef.current && !error) {
        setHistoryOpen(false);
        return;
      }
      abortRef.current?.abort();
      setStreaming(false);
      setError(null);
      setHistoryOpen(false);
      setActiveCitation(null);
      setActiveId(id);
      activeIdRef.current = id;
      setLoadingSession(true);

      const seq = ++sessionLoadSeqRef.current;
      try {
        const detail = await api<ChatSessionDetail>(`/chat/sessions/${id}`);
        if (sessionLoadSeqRef.current !== seq || activeIdRef.current !== id) return;

        setScope(detail.selected_category_ids ?? []);
        setDepartmentId(detail.scoped_department_id ?? "");
        setUploaderId(detail.scoped_uploader_id ?? "");
        setUploaderName(detail.scoped_uploader_id ? "Selected Faculty / Staff" : "");
        setSelectedKinds(detail.selected_document_kinds ?? []);
        setIncludeCommunity(detail.include_community ?? true);
        if (detail.lang === "auto" || detail.lang === "bn" || detail.lang === "en") {
          setLang(detail.lang);
        }
        if (detail.selected_model) {
          setSelectedModel(detail.selected_model);
        }
        isNearBottomRef.current = true;
        setMessages(
          detail.messages.map((m) => ({
            id: m.id,
            sender: m.sender,
            content: m.content,
            citations: m.citations,
            verdict: m.verdict,
            provider: m.provider,
            model: m.model_used,
            latency_ms: m.latency_ms,
            cached: m.cached,
          })),
        );
      } catch (err) {
        if (sessionLoadSeqRef.current !== seq) return;
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(
          err instanceof ApiError ? err.detail : "Could not open that conversation",
        );
      } finally {
        if (sessionLoadSeqRef.current === seq) setLoadingSession(false);
      }
    },
    [error, router],
  );

  const newChat = useCallback(() => {
    sessionLoadSeqRef.current += 1;
    abortRef.current?.abort();
    setStreaming(false);
    setActiveId(null);
    activeIdRef.current = null;
    setMessages([]);
    setScope([]);
    setDepartmentId("");
    setUploaderId("");
    setUploaderName("");
    setSelectedKinds([]);
    setIncludeCommunity(true);
    setActiveCitation(null);
    setError(null);
    setHistoryOpen(false);
    isNearBottomRef.current = true;
    inputRef.current?.focus();
  }, []);

  async function confirmDeleteSession() {
    if (!deleteTarget) return;
    const id = deleteTarget.id;
    try {
      await api(`/chat/sessions/${id}`, { method: "DELETE" });
      toast.info("Conversation deleted");
    } catch {
      // ignore already deleted
    }
    setSessions((rows) => rows.filter((row) => row.id !== id));
    if (activeIdRef.current === id) newChat();
    setDeleteTarget(null);
  }

  async function send(text?: string) {
    const question = (text ?? input).trim();
    if (!question || streaming || !user) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    const userMessage: UiMessage = {
      id: `local-user-${Date.now()}`,
      sender: "USER",
      content: question,
      citations: [],
    };
    const assistantId = `local-assistant-${Date.now()}`;
    const pending: UiMessage = {
      id: assistantId,
      sender: "ASSISTANT",
      content: "",
      citations: [],
      streaming: true,
    };

    isNearBottomRef.current = true;
    setInput("");
    setError(null);
    setStreaming(true);
    setMessages((prev) => [...prev, userMessage, pending]);

    const sessionForTurn = activeIdRef.current;
    const patch = (changes: Partial<UiMessage>) =>
      setMessages((prev) =>
        prev.map((m) => (m.id === assistantId ? { ...m, ...changes } : m)),
      );

    try {
      for await (const frame of streamChat(
        {
          message: question,
          session_id: sessionForTurn,
          category_ids: scope,
          department_id: departmentId || null,
          uploader_id: uploaderId || null,
          document_kinds: selectedKinds,
          include_community: includeCommunity,
          lang,
          model: selectedModel,
        },
        controller.signal,
      )) {
        if (frame.event === "meta") {
          patch({
            citations: frame.data.citations,
            verdict: frame.data.verdict,
            model: frame.data.model ?? selectedModel,
          });
          if (!sessionForTurn) {
            activeIdRef.current = frame.data.session_id;
            setActiveId(frame.data.session_id);
          }
        } else if (frame.event === "token") {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantId
                ? { ...m, content: m.content + frame.data.text }
                : m,
            ),
          );
        } else if (frame.event === "error") {
          patch({ error: frame.data.message });
        } else if (frame.event === "done") {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantId
                ? {
                    ...m,
                    id: frame.data.message_id || assistantId,
                    streaming: false,
                    citations: frame.data.citations,
                    verdict: frame.data.verdict,
                    provider: frame.data.provider,
                    model: frame.data.model,
                    latency_ms: frame.data.latency_ms,
                    cached: frame.data.cached,
                  }
                : m,
            ),
          );
          activeIdRef.current = frame.data.session_id;
          setActiveId(frame.data.session_id);
        }
      }
      patch({ streaming: false });
      await loadSessions();
    } catch (err) {
      if (controller.signal.aborted) {
        patch({ streaming: false, stopped: true });
        return;
      }
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      const detail =
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : String(err);
      patch({ streaming: false, error: detail });
      setError(detail);
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      setStreaming(false);
      inputRef.current?.focus();
    }
  }

  function stop() {
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) {
        return;
      }
      void send();
    }
  }

  async function signOut() {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      router.replace("/login");
    }
  }

  // Honor deep links: /chat?uploader_id=<id>&uploader_name=<name> and /chat?ask=<question>
  useEffect(() => {
    if (booting || !user) return;
    const upId = searchParams.get("uploader_id");
    const upName = searchParams.get("uploader_name");
    const askParam = searchParams.get("ask");

    if (upId) {
      setUploaderId(upId);
      setUploaderName(upName || "Selected Faculty / Staff");
      if (!upName) {
        void api<{ profile: { full_name: string } }>(`/directory/${upId}`)
          .then((res) => setUploaderName(res.profile.full_name))
          .catch(() => {});
      }
    }

    if (askParam && askParam.trim() && handledAskRef.current !== askParam) {
      handledAskRef.current = askParam;
      setInput(askParam.trim());
      setTimeout(() => {
        inputRef.current?.focus();
      }, 60);
    }
  }, [booting, searchParams, user]);

  const activeModelSpec = useMemo(
    () => models.find((m) => m.id === selectedModel) ?? models[0],
    [models, selectedModel],
  );

  const filterCount =
    scope.length +
    (departmentId ? 1 : 0) +
    (uploaderId ? 1 : 0) +
    selectedKinds.length +
    (includeCommunity ? 0 : 1);

  if (booting) {
    return (
      <main className="grid min-h-dvh place-items-center text-sm text-[var(--muted)]">
        Opening the knowledge studio…
      </main>
    );
  }

  if (!user) {
    return (
      <main className="mx-auto max-w-md px-6 py-16">
        <div className="card-sheet rounded-2xl p-6">
          <h1 className="font-semibold">Access unavailable</h1>
          <p className="mt-2 text-sm text-[var(--muted)]">{error}</p>
          <Link href="/login" className="mt-4 inline-block text-xs text-[var(--accent)] underline">
            Sign in
          </Link>
        </div>
      </main>
    );
  }

  return (
    <main className="relative flex h-dvh flex-col overflow-hidden bg-[var(--background)]">
      <AuroraBackdrop subtle />
      {/* Top Bar — Vampire Black with subtle burgundy divider (Spec §7) */}
      <header className="relative z-30 flex shrink-0 items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--background)]/92 px-3 py-2.5 backdrop-blur-md sm:gap-3 sm:px-4">
        <div className="flex shrink-0 items-center gap-2 sm:gap-2.5">
          <button
            type="button"
            onClick={() => setHistoryOpen((o) => !o)}
            aria-label="Toggle history"
            className="grid size-8 shrink-0 place-items-center rounded-xl border border-[var(--border)] bg-[var(--surface)] text-[var(--muted)] lg:hidden"
          >
            <History className="size-4" aria-hidden="true" />
          </button>
          <Link
            href="/chat"
            aria-current="page"
            onClick={(e) => {
              e.preventDefault();
              newChat();
            }}
            title="New inquiry (UnVerse Chat)"
            className="flex shrink-0 items-center gap-2 whitespace-nowrap"
          >
            <span className="btn-primary grid size-7 shrink-0 place-items-center rounded-lg text-white">
              <BookOpen className="size-3.5" aria-hidden="true" />
            </span>
            <span className="font-display text-base font-semibold tracking-tight text-[var(--foreground)]">
              UnVerse<span className="text-[var(--accent-bright)]">.</span>
            </span>
          </Link>
          <span className="hidden shrink-0 items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--panel)] px-2.5 py-0.5 font-mono text-[10px] font-medium whitespace-nowrap text-[var(--gold)] md:inline-flex">
            <Sparkles className="size-3" aria-hidden="true" />
            {activeModelSpec?.short_label ?? selectedModel}
          </span>
        </div>

        <nav
          aria-label="Primary"
          className="flex shrink-0 items-center gap-1.5 whitespace-nowrap sm:gap-2"
        >
          <CampusHeaderActions showDirectory showMessages compactOnMobile />
          <div className="hidden sm:block">
            <ThemeToggle />
          </div>
          <Link
            href="/dashboard"
            title="Library & Upload"
            className="hidden shrink-0 items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--foreground)] transition hover:border-[var(--accent)]/60 hover:bg-[var(--popover)] sm:inline-flex"
          >
            <LayoutDashboard className="size-3.5 text-[var(--gold)]" aria-hidden="true" />
            <span className="hidden lg:inline">Library &amp; Upload</span>
          </Link>
          {user.role === "ADMIN" ? (
            <Link
              href="/admin"
              title="Admin Console"
              className="hidden shrink-0 items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--foreground)] transition hover:border-[var(--accent)]/60 hover:bg-[var(--popover)] sm:inline-flex"
            >
              <Shield className="size-3.5 text-[var(--accent-bright)]" aria-hidden="true" />
              <span className="hidden lg:inline">Admin</span>
            </Link>
          ) : null}
          <button
            type="button"
            onClick={() => void signOut()}
            title="Sign out"
            aria-label="Sign out"
            className="hidden shrink-0 items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs text-[var(--muted)] transition hover:bg-[var(--popover)] hover:text-[var(--foreground)] sm:inline-flex"
          >
            <LogOut className="size-3.5" aria-hidden="true" />
            <span className="hidden xl:inline">Sign out</span>
          </button>
          <MobileNavMenu
            showDirectory
            showLibrary
            isAdmin={user.role === "ADMIN"}
            onSignOut={() => void signOut()}
          />
        </nav>
      </header>

      <div className="flex min-h-0 flex-1">
        {/* Desktop History Sidebar (#1B1118 panel per Spec §8) */}
        <aside className="hidden w-64 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--panel)] lg:flex">
          <SessionList
            sessions={sessions}
            activeId={activeId}
            onNew={newChat}
            onSelect={(id) => void openSession(id)}
            onDelete={(session) => setDeleteTarget(session)}
          />
        </aside>

        {/* Mobile History Drawer */}
        <AnimatePresence>
          {historyOpen ? (
            <div className="fixed inset-0 z-40 flex lg:hidden">
              <motion.button
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                aria-label="Close history"
                className="absolute inset-0 bg-black/55 backdrop-blur-[2px]"
                onClick={() => setHistoryOpen(false)}
              />
              <motion.aside
                initial={{ x: -280 }}
                animate={{ x: 0 }}
                exit={{ x: -280 }}
                transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
                className="relative z-10 flex w-72 max-w-[85%] flex-col border-r border-[var(--border)] bg-[var(--panel)]"
              >
                <SessionList
                  sessions={sessions}
                  activeId={activeId}
                  onNew={newChat}
                  onSelect={(id) => void openSession(id)}
                  onDelete={(session) => setDeleteTarget(session)}
                />
              </motion.aside>
            </div>
          ) : null}
        </AnimatePresence>

        {/* Center Chat Stream */}
        <section className="flex min-w-0 flex-1 flex-col overflow-x-hidden">
          <div
            ref={scrollContainerRef}
            onScroll={() => {
              const el = scrollContainerRef.current;
              if (!el) return;
              isNearBottomRef.current =
                el.scrollHeight - el.scrollTop - el.clientHeight < 120;
            }}
            className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto px-3 pt-6 pb-10 sm:px-6 sm:pt-7"
          >
            <div className="mx-auto flex w-full min-w-0 max-w-3xl flex-col gap-5">
              {loadingSession ? (
                <div className="space-y-3 py-12 animate-pulse">
                  <div className="ml-auto h-10 w-64 rounded-2xl bg-[var(--wash)]" />
                  <div className="h-32 w-full rounded-2xl bg-[var(--surface)]" />
                </div>
              ) : messages.length === 0 ? (
                <EmptyState
                  user={user}
                  modelLabel={activeModelSpec?.label ?? selectedModel}
                  llmAvailable={llmAvailable}
                  onPick={(text) => void send(text)}
                />
              ) : (
                messages.map((message, idx) => {
                  let retryPrompt: string | undefined;
                  if (message.sender === "ASSISTANT") {
                    for (let j = idx - 1; j >= 0; j -= 1) {
                      if (messages[j].sender === "USER") {
                        retryPrompt = messages[j].content;
                        break;
                      }
                    }
                  }
                  return (
                    <MessageBubble
                      key={message.id}
                      message={message}
                      isLatest={idx === messages.length - 1}
                      disabled={streaming}
                      activeCitationChunkId={activeCitation?.chunk_id ?? null}
                      onSelectCitation={(c) => setActiveCitation(c)}
                      onFollowUp={(prompt) => void send(prompt)}
                      onRetry={retryPrompt ? () => void send(retryPrompt) : undefined}
                    />
                  );
                })
              )}
              <div ref={bottomRef} />
            </div>
          </div>

          {/* Floating Editorial Composer */}
          <div className="shrink-0 border-t bg-[var(--background)]/95 px-4 pt-3 pb-4 backdrop-blur">
            <div className="mx-auto w-full max-w-3xl">
              {error ? (
                <p className="mb-2 rounded-xl border border-[var(--ochre)]/30 bg-[var(--ochre-soft)] px-3 py-2 text-xs text-[var(--ochre)]">
                  {error}
                </p>
              ) : null}

              {uploaderId ? (
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--accent)]/35 bg-[var(--accent-soft)]/80 px-3 py-1.5 text-xs text-[var(--accent)]">
                  <span className="inline-flex items-center gap-1.5 font-medium">
                    <UserCheck className="size-3.5" />
                    Searching uploads by <strong>{uploaderName || "Selected Faculty"}</strong>
                  </span>
                  <div className="flex items-center gap-2">
                    <Link
                      href={`/profiles/${uploaderId}`}
                      className="text-[11px] underline hover:opacity-80"
                    >
                      View profile
                    </Link>
                    <button
                      type="button"
                      onClick={() => {
                        setUploaderId("");
                        setUploaderName("");
                      }}
                      aria-label="Clear teacher/staff filter"
                      className="rounded-md p-0.5 hover:bg-[var(--accent)]/15"
                    >
                      <X className="size-3.5" />
                    </button>
                  </div>
                </div>
              ) : null}

              <form
                onSubmit={(event: FormEvent) => {
                  event.preventDefault();
                  void send();
                }}
                className="card-sheet rounded-2xl p-2.5 transition focus-within:border-[var(--accent)] focus-within:ring-2 focus-within:ring-[var(--accent)]/12"
              >
                <label htmlFor="chat-input" className="sr-only">
                  Ask a question about university documents
                </label>
                <textarea
                  id="chat-input"
                  ref={inputRef}
                  value={input}
                  onChange={(event) => {
                    setInput(event.target.value);
                    syncTextareaHeight(event.currentTarget);
                  }}
                  onKeyDown={onKeyDown}
                  rows={1}
                  maxLength={2000}
                  placeholder="Ask in English, বাংলা, or Banglish… (e.g. CSE 301 exam room kothay?)"
                  className="h-auto max-h-40 w-full resize-none bg-transparent px-2 py-2 text-sm leading-relaxed outline-none field-sizing-content placeholder:text-[var(--muted)]"
                />

                <div className="flex flex-wrap items-center gap-1.5 border-t pt-2">
                  {/* User-Selectable TokenHarbor Model Picker */}
                  <ModelPicker
                    models={models}
                    selected={selectedModel}
                    onChange={setSelectedModel}
                    disabled={streaming}
                  />

                  {/* Multi-Axis Scope Popover (Categories + Kind + Department + Authority) */}
                  <ScopePopover
                    categories={categories}
                    departments={departments}
                    docKinds={docKinds}
                    scope={scope}
                    onScopeChange={setScope}
                    departmentId={departmentId}
                    onDepartmentChange={setDepartmentId}
                    selectedKinds={selectedKinds}
                    onKindsChange={setSelectedKinds}
                    includeCommunity={includeCommunity}
                    onIncludeCommunityChange={setIncludeCommunity}
                    filterCount={filterCount}
                    disabled={streaming}
                  />

                  {/* Explicit Language Override */}
                  <label className="ml-auto flex items-center text-xs text-[var(--muted)]">
                    <span className="sr-only">Response language</span>
                    <select
                      value={lang}
                      onChange={(e) => setLang(e.target.value as ChatLanguage)}
                      disabled={streaming}
                      className="rounded-lg border bg-[var(--background)] px-2 py-1 text-xs text-[var(--foreground)] outline-none hover:bg-[var(--wash)]"
                    >
                      <option value="auto">Auto lang</option>
                      <option value="bn">বাংলা</option>
                      <option value="en">English</option>
                    </select>
                  </label>

                  {streaming ? (
                    <button
                      type="button"
                      onClick={stop}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ochre)]/40 bg-[var(--ochre-soft)] px-3 py-1.5 text-xs font-medium text-[var(--ochre)] transition hover:opacity-90"
                    >
                      <Square className="size-3 fill-current" />
                      Stop
                    </button>
                  ) : (
                    <button
                      type="submit"
                      disabled={!input.trim()}
                      className="btn-primary inline-flex items-center gap-1.5 rounded-xl px-4 py-1.5 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      <Send className="size-3.5" />
                      Send
                    </button>
                  )}
                </div>
              </form>

              <p className="mt-2 flex flex-wrap items-center justify-between gap-2 px-1 text-[11px] text-[var(--muted)]">
                <span>
                  Cited from verified documents only · Click any{" "}
                  <span className="rounded border border-[var(--border)] bg-[var(--popover)] px-1 font-mono text-[10px] font-semibold text-[var(--rose)]">
                    1
                  </span>{" "}
                  badge to preview the source page.
                </span>
                <span className="hidden sm:inline">Enter to send · Shift+Enter newline</span>
              </p>
            </div>
          </div>
        </section>

        {/* Split-Screen Citation Viewer */}
        <CitationDrawer
          citation={activeCitation}
          onClose={() => setActiveCitation(null)}
        />
      </div>

      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete conversation?"
        description={
          deleteTarget
            ? `Remove "${deleteTarget.title}" and all saved citations from your history?`
            : ""
        }
        confirmLabel="Delete"
        destructive
        onCancel={() => setDeleteTarget(null)}
        onConfirm={confirmDeleteSession}
      />
    </main>
  );
}

// ---------------------------------------------------------------------------
// TokenHarbor Model Picker Popover
// ---------------------------------------------------------------------------

function ModelPicker({
  models,
  selected,
  onChange,
  disabled,
}: {
  models: ModelSpec[];
  selected: string;
  onChange: (id: string) => void;
  disabled: boolean;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const current = models.find((m) => m.id === selected) ?? models[0];

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1.5 rounded-lg border bg-[var(--background)] px-2.5 py-1 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--wash)] disabled:opacity-50"
      >
        <Cpu className="size-3.5 text-[var(--accent)]" />
        <span className="max-w-[9rem] truncate">{current?.short_label ?? selected}</span>
        <ChevronDown className="size-3 text-[var(--muted)]" />
      </button>

      <AnimatePresence>
        {open ? (
          <motion.div
            initial={{ opacity: 0, y: 6, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 4, scale: 0.98 }}
            transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
            className="absolute bottom-full left-0 z-30 mb-2 w-[min(20rem,86vw)] rounded-2xl border border-[var(--border)] bg-[var(--popover)] p-2 shadow-2xl"
          >
            <div className="px-2.5 py-1.5">
              <p className="font-mono text-[10px] font-semibold tracking-wider text-[var(--muted)] uppercase">
                TokenHarbor Models
              </p>
            </div>
            <ul className="space-y-1">
              {models.map((m) => {
                const active = m.id === selected;
                return (
                  <li key={m.id}>
                    <button
                      type="button"
                      onClick={() => {
                        onChange(m.id);
                        setOpen(false);
                      }}
                      className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left transition ${
                        active ? "bg-[var(--accent-soft)]" : "hover:bg-[var(--background)]"
                      }`}
                    >
                      <span className="mt-0.5 grid size-4 shrink-0 place-items-center">
                        {active ? (
                          <Check className="size-3.5 text-[var(--accent)]" />
                        ) : null}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center justify-between gap-2">
                          <span className="truncate text-xs font-semibold">{m.label}</span>
                          <span className="shrink-0 rounded-full border bg-[var(--surface)] px-1.5 py-px font-mono text-[9px] text-[var(--muted)]">
                            {m.badge}
                          </span>
                        </span>
                        <span className="mt-0.5 block text-[11px] leading-snug text-[var(--muted)]">
                          {m.description}
                        </span>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </motion.div>
        ) : null}
      </AnimatePresence>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Scope Popover (Categories + Document Kinds + Department + Community Toggle)
// ---------------------------------------------------------------------------

function ScopePopover({
  categories,
  departments,
  docKinds,
  scope,
  onScopeChange,
  departmentId,
  onDepartmentChange,
  selectedKinds,
  onKindsChange,
  includeCommunity,
  onIncludeCommunityChange,
  filterCount,
  disabled,
}: {
  categories: Category[];
  departments: Department[];
  docKinds: DocumentKindItem[];
  scope: string[];
  onScopeChange: (ids: string[]) => void;
  departmentId: string;
  onDepartmentChange: (id: string) => void;
  selectedKinds: DocumentKind[];
  onKindsChange: (kinds: DocumentKind[]) => void;
  includeCommunity: boolean;
  onIncludeCommunityChange: (v: boolean) => void;
  filterCount: number;
  disabled: boolean;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const full = scope.length >= MAX_SCOPE;

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  function toggleCat(id: string) {
    if (scope.includes(id)) {
      onScopeChange(scope.filter((v) => v !== id));
    } else if (!full) {
      onScopeChange([...scope, id]);
    }
  }

  function toggleKind(kind: DocumentKind) {
    if (selectedKinds.includes(kind)) {
      onKindsChange(selectedKinds.filter((k) => k !== kind));
    } else if (selectedKinds.length < 6) {
      onKindsChange([...selectedKinds, kind]);
    }
  }

  function resetAll() {
    onScopeChange([]);
    onDepartmentChange("");
    onKindsChange([]);
    onIncludeCommunityChange(true);
  }

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
        className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs transition disabled:opacity-50 ${
          filterCount > 0
            ? "border-[var(--accent)]/40 bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
            : "bg-[var(--background)] text-[var(--muted)] hover:bg-[var(--wash)] hover:text-[var(--foreground)]"
        }`}
      >
        <Filter className="size-3.5" />
        <span>{filterCount > 0 ? `Scope (${filterCount})` : "All sources"}</span>
        <ChevronDown className="size-3" />
      </button>

      <AnimatePresence>
        {open ? (
          <motion.div
            initial={{ opacity: 0, y: 6, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 4, scale: 0.98 }}
            transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
            className="absolute bottom-full left-0 z-30 mb-2 w-[min(26rem,90vw)] rounded-2xl border border-[var(--border)] bg-[var(--popover)] p-4 shadow-2xl"
          >
            <div className="mb-3 flex items-center justify-between gap-2">
              <p className="text-xs font-semibold">Search Scope &amp; Provenance</p>
              <button
                type="button"
                onClick={resetAll}
                className="text-[11px] font-medium text-[var(--accent)] hover:underline"
              >
                Reset all
              </button>
            </div>

            <div className="max-h-80 space-y-4 overflow-y-auto pr-1">
              {/* Department + Official-only */}
              <div className="grid gap-2.5 sm:grid-cols-2">
                <label className="block space-y-1">
                  <span className="text-[11px] font-medium text-[var(--muted)]">
                    Department
                  </span>
                  <select
                    value={departmentId}
                    onChange={(e) => onDepartmentChange(e.target.value)}
                    className="w-full rounded-lg border bg-[var(--background)] px-2 py-1.5 text-xs outline-none"
                  >
                    <option value="">All departments</option>
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.code} — {d.name_en}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="flex cursor-pointer items-end gap-2 pb-1.5 text-xs">
                  <input
                    type="checkbox"
                    checked={!includeCommunity}
                    onChange={(e) => onIncludeCommunityChange(!e.target.checked)}
                    className="accent-[var(--accent)]"
                  />
                  <span>Official documents only</span>
                </label>
              </div>

              {/* Document Kind Chips */}
              {docKinds.length > 0 ? (
                <div className="space-y-1.5">
                  <p className="font-mono text-[10px] font-semibold tracking-wider text-[var(--muted)] uppercase">
                    Document Kind
                  </p>
                  <div className="flex flex-wrap gap-1">
                    {docKinds.slice(0, 12).map((kind) => {
                      const on = selectedKinds.includes(kind.id);
                      return (
                        <button
                          key={kind.id}
                          type="button"
                          onClick={() => toggleKind(kind.id)}
                          className={`rounded-md border px-2 py-1 text-[11px] transition ${
                            on
                              ? "border-[var(--accent)] bg-[var(--accent)] text-white"
                              : "bg-[var(--background)] text-[var(--muted)] hover:text-[var(--foreground)]"
                          }`}
                        >
                          {kind.name_en}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ) : null}

              {/* Category Tree */}
              <div className="space-y-3">
                <p className="font-mono text-[10px] font-semibold tracking-wider text-[var(--muted)] uppercase">
                  Categories ({scope.length}/{MAX_SCOPE})
                </p>
                {categories.map((parent) => {
                  const hasChildren = parent.children.length > 0;
                  const children = hasChildren ? parent.children : [parent];
                  const childIds = children.map((c) => c.id);
                  const parentSelected = hasChildren && scope.includes(parent.id);
                  const allOn =
                    parentSelected || childIds.every((id) => scope.includes(id));
                  return (
                    <div key={parent.id}>
                      <div className="mb-1 flex items-center justify-between">
                        <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold">
                          {parent.name_en}
                          {parentSelected ? (
                            <span className="rounded bg-[var(--accent-soft)] px-1.5 py-px font-mono text-[9px] text-[var(--accent)]">
                              all
                            </span>
                          ) : null}
                        </span>
                        <button
                          type="button"
                          onClick={() => {
                            if (allOn) {
                              onScopeChange(
                                scope.filter(
                                  (id) => id !== parent.id && !childIds.includes(id),
                                ),
                              );
                            } else if (hasChildren) {
                              // Select the single parent UUID — backend expands to all active children (P-020)
                              const withoutChildren = scope.filter(
                                (id) => !childIds.includes(id),
                              );
                              if (withoutChildren.length < MAX_SCOPE) {
                                onScopeChange([...withoutChildren, parent.id]);
                              }
                            } else if (!full) {
                              onScopeChange([...scope, parent.id]);
                            }
                          }}
                          className="text-[10px] font-medium text-[var(--accent)]"
                        >
                          {allOn ? "clear" : "select group"}
                        </button>
                      </div>
                      <div className="grid grid-cols-2 gap-1">
                        {children.map((child) => {
                          const checked = parentSelected || scope.includes(child.id);
                          const disabledBox = !checked && full;
                          return (
                            <label
                              key={child.id}
                              className={`flex cursor-pointer items-center gap-1.5 rounded-lg px-2 py-1 text-xs transition hover:bg-[var(--background)] ${
                                disabledBox ? "cursor-not-allowed opacity-40" : ""
                              }`}
                            >
                              <input
                                type="checkbox"
                                checked={checked}
                                disabled={disabledBox}
                                onChange={() => {
                                  if (parentSelected) {
                                    // Unchecking one child expands the group into its remaining children
                                    const remaining = childIds.filter(
                                      (id) => id !== child.id,
                                    );
                                    const base = scope.filter((id) => id !== parent.id);
                                    onScopeChange(
                                      Array.from(new Set([...base, ...remaining])).slice(
                                        0,
                                        MAX_SCOPE,
                                      ),
                                    );
                                  } else {
                                    toggleCat(child.id);
                                  }
                                }}
                                className="accent-[var(--accent)]"
                              />
                              <span className="truncate">{child.name_en}</span>
                            </label>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </motion.div>
        ) : null}
      </AnimatePresence>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Sidebar, EmptyState & MessageBubble
// ---------------------------------------------------------------------------

function SessionList({
  sessions,
  activeId,
  onNew,
  onSelect,
  onDelete,
}: {
  sessions: ChatSession[];
  activeId: string | null;
  onNew: () => void;
  onSelect: (id: string) => void;
  onDelete: (session: ChatSession) => void;
}) {
  return (
    <>
      <div className="shrink-0 p-3">
        <button
          onClick={onNew}
          className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs font-semibold shadow-2xs transition hover:bg-[var(--wash)]"
        >
          <Plus className="size-3.5 text-[var(--accent)]" />
          New inquiry
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        {sessions.length === 0 ? (
          <p className="px-3 py-6 text-xs text-[var(--muted)]">
            Your conversations and verified citations appear here.
          </p>
        ) : (
          <ul className="space-y-0.5">
            {sessions.map((session) => {
              const active = session.id === activeId;
              return (
                <li key={session.id} className="group relative">
                  {active ? (
                    <motion.span
                      layoutId="active-session-pill"
                      transition={{ type: "spring", stiffness: 520, damping: 38 }}
                      className="absolute inset-0 rounded-xl bg-[var(--surface)] shadow-xs ring-1 ring-[var(--border)]"
                    />
                  ) : null}
                  <button
                    onClick={() => onSelect(session.id)}
                    className="relative z-10 w-full rounded-xl px-3 py-2 pr-8 text-left transition hover:bg-[var(--surface)]/60"
                  >
                    <span className="block truncate text-xs font-medium">
                      {session.title}
                    </span>
                    <span className="mt-0.5 block font-mono text-[10px] text-[var(--muted)]">
                      {when(session.updated_at)} · {session.message_count} msg
                    </span>
                  </button>
                  <button
                    onClick={() => onDelete(session)}
                    title="Delete conversation"
                    aria-label={`Delete ${session.title}`}
                    className="absolute top-2 right-1.5 z-20 rounded-md p-1 text-[var(--muted)] opacity-0 transition group-hover:opacity-100 hover:bg-[var(--accent-soft)] hover:text-[var(--accent-bright)] focus:opacity-100"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </>
  );
}

function formatGreetingName(fullName: string): string {
  const parts = fullName.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "there";
  const honorific = /^(dr|prof|mr|mrs|ms|md|engr)\.?$/i;
  if (honorific.test(parts[0]) && parts.length > 1) {
    return `${parts[0]} ${parts[1].replace(/\.+$/, "")}`;
  }
  return parts[0].replace(/\.+$/, "");
}

function EmptyState({
  user,
  modelLabel,
  llmAvailable,
  onPick,
}: {
  user: User;
  modelLabel: string;
  llmAvailable: boolean;
  onPick: (text: string) => void;
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.36, ease: [0.16, 1, 0.3, 1] }}
      className="pt-6 sm:pt-10"
    >
      <div className="inline-flex items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--panel)] px-3 py-1 font-mono text-[11px] font-medium text-[var(--rose)]">
        <span className="relative flex size-2">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[var(--accent-bright)] opacity-55" />
          <span className="relative inline-flex size-2 rounded-full bg-[var(--accent-bright)]" />
        </span>
        <span>
          {user.department_code ?? "University"} ·{" "}
          <span className="text-[var(--gold)]">
            {llmAvailable ? modelLabel : "Extractive mode"}
          </span>
        </span>
      </div>
      <h1 className="font-display mt-3 text-4xl font-medium tracking-tight sm:text-5xl">
        Good to see you,{" "}
        <span className="italic text-[var(--accent-bright)]">
          {formatGreetingName(user.full_name)}.
        </span>
      </h1>
      <p className="mt-2.5 max-w-xl text-sm leading-relaxed text-[var(--muted)]">
        Chat naturally or ask anything from verified notices and Study Hub notes in
        Bengali, English, or Banglish. Click any citation badge to inspect the
        source page side-by-side.
      </p>

      <div className="mt-8 grid gap-3 sm:grid-cols-2">
        {SAMPLE_QUESTIONS.map((sample, idx) => (
          <motion.div
            key={sample.en}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{
              duration: 0.32,
              delay: 0.06 + idx * 0.05,
              ease: [0.16, 1, 0.3, 1],
            }}
          >
            <SpotlightCard className="flex h-full flex-col justify-between rounded-2xl p-4">
              <div>
                <span className="inline-block rounded-full border border-[var(--gold)]/30 bg-[var(--gold-soft)] px-2.5 py-0.5 font-mono text-[10px] font-medium text-[var(--gold)]">
                  {sample.tag}
                </span>
                <button
                  type="button"
                  onClick={() => onPick(sample.en)}
                  className="mt-2.5 block w-full text-left text-sm font-semibold leading-snug text-[var(--foreground)] transition hover:text-[var(--rose)]"
                >
                  {sample.en}
                </button>
              </div>
              <button
                type="button"
                onClick={() => onPick(sample.bn)}
                className="font-bn mt-2.5 block w-full border-t border-[var(--border)] pt-2 text-left text-xs text-[var(--muted)] transition hover:text-[var(--rose)]"
              >
                {sample.bn}
              </button>
            </SpotlightCard>
          </motion.div>
        ))}
      </div>
    </motion.div>
  );
}

function MessageBubble({
  message,
  isLatest,
  disabled,
  activeCitationChunkId,
  onSelectCitation,
  onFollowUp,
  onRetry,
}: {
  message: UiMessage;
  isLatest: boolean;
  disabled: boolean;
  activeCitationChunkId?: string | null;
  onSelectCitation: (citation: Citation) => void;
  onFollowUp: (prompt: string) => void;
  onRetry?: () => void;
}) {
  if (message.sender === "USER") {
    return (
      <motion.div
        initial={{ opacity: 0, y: 8, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
        className="flex justify-end"
      >
        <div className="bubble-user max-w-[85%] break-words rounded-2xl rounded-br-md px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap">
          {message.content}
        </div>
      </motion.div>
    );
  }

  const showMeta =
    !message.streaming &&
    (message.verdict || message.provider || message.model || message.latency_ms);
  const showSources =
    message.citations.length > 0 && message.verdict !== "no_evidence";
  const hasBengali = /[\u0980-\u09FF]{6,}/.test(message.content);
  const showFollowUps =
    isLatest &&
    !message.streaming &&
    !disabled &&
    message.verdict !== "no_evidence" &&
    message.verdict !== "conversational" &&
    message.content.trim().length > 0;

  const followUps = hasBengali
    ? ["Explain in English", "Summarize briefly", "More details"]
    : ["বাংলায় বলো", "Summarize briefly", "More details"];

  function handleCiteClick(num: number) {
    const found = message.citations.find((c) => c.index === num);
    if (found) onSelectCitation(found);
  }

  return (
    <motion.article
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
      className={`card-sheet w-full min-w-0 max-w-full overflow-hidden rounded-2xl px-4 py-4 transition-colors sm:px-5 ${
        message.streaming ? "border-[var(--accent)]/60" : ""
      }`}
    >
      {message.streaming && !message.content ? (
        <span className="inline-flex items-center gap-2 py-1 text-xs text-[var(--muted)]">
          <span className="thinking-dot size-1.5 rounded-full bg-[var(--accent-bright)]" />
          <span className="thinking-dot size-1.5 rounded-full bg-[var(--accent-bright)] [animation-delay:150ms]" />
          <span className="thinking-dot size-1.5 rounded-full bg-[var(--accent-bright)] [animation-delay:300ms]" />
          <span>Thinking &amp; checking verified sources…</span>
        </span>
      ) : (
        <MarkdownRich
          text={message.content}
          onCite={handleCiteClick}
          maxCitation={message.citations.length}
        />
      )}

      {message.stopped ? (
        <div className="mt-2 flex items-center gap-2">
          <p className="text-[11px] text-[var(--accent-bright)]">Stopped before completion.</p>
          {onRetry && !disabled ? (
            <button
              type="button"
              onClick={onRetry}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--panel)] px-2 py-0.5 text-[11px] font-medium text-[var(--rose)] transition hover:border-[var(--accent)] hover:bg-[var(--popover)]"
            >
              <RotateCcw className="size-3" />
              Regenerate
            </button>
          ) : null}
        </div>
      ) : null}
      {message.error ? (
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-2.5 py-1.5 text-[11px] text-[var(--rose)]">
          <span>{message.error}</span>
          {onRetry && !disabled ? (
            <button
              type="button"
              onClick={onRetry}
              className="inline-flex items-center gap-1 rounded-md border border-[var(--accent)]/45 bg-[var(--panel)] px-2 py-0.5 text-[11px] font-medium text-[var(--foreground)] transition hover:bg-[var(--popover)]"
            >
              <RotateCcw className="size-3" />
              Retry
            </button>
          ) : null}
        </div>
      ) : null}

      {showSources ? (
        <div className="mt-4 min-w-0 border-t border-[var(--border)] pt-3">
          <p className="mb-2 font-mono text-[10px] font-semibold tracking-wider text-[var(--muted)] uppercase">
            Verified Sources ·{" "}
            <span className="text-[var(--gold)]">{message.citations.length}</span>
          </p>
          <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {message.citations.map((citation) => {
              const isSelected =
                Boolean(activeCitationChunkId) &&
                activeCitationChunkId === citation.chunk_id;
              return (
                <li
                  key={`${citation.document_id}-${citation.index}-${citation.chunk_id}`}
                  className="min-w-0"
                >
                  <button
                    type="button"
                    onClick={() => onSelectCitation(citation)}
                    className={`flex w-full min-w-0 items-start gap-2.5 overflow-hidden rounded-xl border bg-[var(--panel)] p-2.5 text-left transition ${
                      isSelected
                        ? "border-[var(--accent)] bg-[var(--surface-elevated)]"
                        : "border-[var(--border)] hover:border-[var(--accent)]/70 hover:bg-[var(--surface-elevated)]"
                    }`}
                  >
                    <span className="mt-0.5 grid size-5 shrink-0 place-items-center rounded-md border border-[var(--border)] bg-[var(--popover)] font-mono text-[10px] font-semibold text-[var(--rose)]">
                      {citation.index}
                    </span>
                    <span className="block min-w-0 flex-1 overflow-hidden">
                      <span className="flex min-w-0 items-center justify-between gap-1.5">
                        <span className="min-w-0 flex-1 truncate text-xs font-semibold text-[var(--foreground)]">
                          {citation.title_en}
                        </span>
                        <ExternalLink className="size-3 shrink-0 text-[var(--muted)]" />
                      </span>
                      <span className="mt-0.5 flex flex-wrap items-center gap-x-1.5 font-mono text-[10px] text-[var(--muted)]">
                        <span className="font-semibold text-[var(--gold)]">
                          p.{citation.page_number}
                        </span>
                        {citation.effective_from ? (
                          <span>· {citation.effective_from}</span>
                        ) : null}
                        {citation.trust_level === "COMMUNITY" ? (
                          <span className="inline-flex items-center gap-0.5 text-[var(--rose)]">
                            · <Users className="size-2.5" /> Peer
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-0.5 text-[var(--gold)]">
                            · <ShieldCheck className="size-2.5" /> Official
                          </span>
                        )}
                        {citation.document_kind && citation.document_kind !== "OTHER" ? (
                          <span>· {formatDocumentKind(citation.document_kind)}</span>
                        ) : null}
                      </span>
                      <span className="mt-1 line-clamp-2 block break-words text-[11px] leading-snug text-[var(--muted)]">
                        {citation.snippet}
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      {showFollowUps ? (
        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          {followUps.map((chip) => (
            <button
              key={chip}
              type="button"
              onClick={() => onFollowUp(chip)}
              className="rounded-full border border-[var(--border)] bg-[var(--panel)] px-2.5 py-1 text-[11px] font-medium text-[var(--muted)] transition hover:border-[var(--accent)] hover:bg-[var(--popover)] hover:text-[var(--rose)]"
            >
              {chip}
            </button>
          ))}
        </div>
      ) : null}

      {showMeta ? (
        <div className="mt-3 flex flex-wrap items-center gap-x-2.5 gap-y-1 border-t border-[var(--border)] pt-2.5 font-mono text-[10px] text-[var(--muted)]">
          {message.verdict ? <VerdictBadge verdict={message.verdict} /> : null}
          {message.cached ? <span className="text-[var(--gold)]">cached</span> : null}
          {message.model ? <span>{message.model}</span> : null}
          {message.latency_ms ? <span>{message.latency_ms} ms</span> : null}
        </div>
      ) : null}
    </motion.article>
  );
}

const VERDICT_STYLE: Record<string, { label: string; tone: string }> = {
  grounded: {
    label: "grounded",
    tone: "border-[var(--gold)]/40 bg-[var(--gold-soft)] text-[var(--gold)]",
  },
  weak: {
    label: "partial match",
    tone: "border-[var(--rose)]/35 bg-[var(--rose-soft)] text-[var(--rose)]",
  },
  no_evidence: {
    label: "no source found",
    tone: "border-[var(--border)] bg-[var(--panel)] text-[var(--muted)]",
  },
  cached: {
    label: "instant cache",
    tone: "border-[var(--gold)]/30 bg-[var(--popover)] text-[var(--gold)]",
  },
  conversational: {
    label: "assistant",
    tone: "border-[var(--border)] bg-[var(--panel)] text-[var(--muted)]",
  },
  extractive: {
    label: "cited excerpt",
    tone: "border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--rose)]",
  },
};

function VerdictBadge({ verdict }: { verdict: string }) {
  const style = VERDICT_STYLE[verdict] ?? {
    label: verdict,
    tone: "border-[var(--border)] bg-[var(--panel)] text-[var(--muted)]",
  };
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium ${style.tone}`}>
      {verdict === "grounded" ? <ShieldCheck className="size-2.5" aria-hidden /> : null}
      {style.label}
    </span>
  );
}

function when(value: string | null): string {
  if (!value) return "new";
  const date = new Date(value);
  const diff = Date.now() - date.getTime();
  const minutes = Math.round(diff / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  if (days < 7) return `${days}d ago`;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
