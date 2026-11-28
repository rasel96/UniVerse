"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
} from "react";
import { motion } from "motion/react";
import {
  AlertCircle,
  Archive,
  BookOpen,
  Check,
  Clock,
  ExternalLink,
  FileText,
  FileUp,
  FolderTree,
  KeyRound,
  Layers,
  LogOut,
  MessageSquareText,
  Pencil,
  RefreshCw,
  RotateCcw,
  Search,
  Shield,
  ShieldCheck,
  Trash2,
  UserCog,
  Users,
  X,
} from "lucide-react";

import { ChangePasswordDialog } from "@/components/ui/change-password-dialog";
import { ConfirmDialog, ModalDialog } from "@/components/ui/dialog";
import {
  AnimatedNumber,
  AuroraBackdrop,
  FadeRise,
  SpotlightCard,
} from "@/components/ui/motion";
import { CampusHeaderActions } from "@/components/ui/notification-bell";
import { useToast } from "@/components/ui/providers";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import { ApiError, api, documentFileUrl, formatBytes, formatDocumentKind } from "@/lib/api";
import type {
  Category,
  Department,
  DocStatus,
  DocumentKindItem,
  DocumentRow,
  OpenGapItem,
  User,
} from "@/lib/types";
import { EditDocumentDialog } from "./edit-document-dialog";
import { EditProfileDialog } from "./edit-profile-dialog";
import { UploadDialog } from "./upload-dialog";

const PAGE_SIZE = 50;

export default function DashboardPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto max-w-6xl px-6 py-16 text-sm text-[var(--muted)]">
          Loading workspace…
        </main>
      }
    >
      <DashboardContent />
    </Suspense>
  );
}

function DashboardContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const toast = useToast();

  const [user, setUser] = useState<User | null>(null);
  const [categories, setCategories] = useState<Category[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [docKinds, setDocKinds] = useState<DocumentKindItem[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [pendingReviews, setPendingReviews] = useState<DocumentRow[]>([]);
  const [openGaps, setOpenGaps] = useState<OpenGapItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);

  const [view, setView] = useState<"library" | "reviews" | "gaps">("library");
  const [uploadOpen, setUploadOpen] = useState(false);
  const [fulfillGapTarget, setFulfillGapTarget] = useState<OpenGapItem | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const [securityOpen, setSecurityOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<DocumentRow | null>(null);

  // Filters
  const [query, setQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [departmentFilter, setDepartmentFilter] = useState("");
  const [kindFilter, setKindFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | DocStatus>("");
  const [mineOnly, setMineOnly] = useState(false);

  // Action states
  const [busyId, setBusyId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<DocumentRow | null>(null);
  const [rejectTarget, setRejectTarget] = useState<DocumentRow | null>(null);
  const [rejectNote, setRejectNote] = useState("");

  const buildListParams = useCallback(
    (offset = 0) => {
      const params = new URLSearchParams({
        limit: String(PAGE_SIZE),
        offset: String(offset),
      });
      if (categoryFilter) params.set("category_id", categoryFilter);
      if (departmentFilter) params.set("department_id", departmentFilter);
      if (kindFilter) params.set("document_kind", kindFilter);
      if (statusFilter) params.set("status", statusFilter);
      if (mineOnly) params.set("mine_only", "true");
      if (query.trim()) params.set("q", query.trim());
      return params;
    },
    [categoryFilter, departmentFilter, kindFilter, statusFilter, mineOnly, query],
  );

  const load = useCallback(
    async (background = false) => {
      if (!background) setLoading(true);
      setError(null);
      try {
        const me = await api<User>("/auth/me");
        setUser(me);
        const canMod = me.role !== "STUDENT";
        const [tree, depts, kinds, docs, reviews, gaps] = await Promise.all([
          api<Category[]>("/categories"),
          api<Department[]>("/departments").catch(() => []),
          api<DocumentKindItem[]>("/document-kinds").catch(() => []),
          api<DocumentRow[]>(`/documents?${buildListParams(0).toString()}`),
          canMod
            ? api<DocumentRow[]>("/documents?review_status=PENDING_REVIEW&limit=100").catch(
                () => [],
              )
            : Promise.resolve([]),
          canMod
            ? api<OpenGapItem[]>("/documents/open-gaps?limit=50").catch(() => [])
            : Promise.resolve([]),
        ]);
        setCategories(tree);
        setDepartments(depts);
        setDocKinds(kinds);
        setDocuments(docs);
        setHasMore(docs.length === PAGE_SIZE);
        setPendingReviews(reviews);
        setOpenGaps(gaps);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiError ? err.detail : "Could not load workspace");
      } finally {
        if (!background) setLoading(false);
      }
    },
    [buildListParams, router],
  );

  useEffect(() => {
    const timer = setTimeout(() => void load(), query ? 220 : 0);
    return () => clearTimeout(timer);
  }, [load, query]);

  useEffect(() => {
    if (!documents.some((doc) => doc.status === "PROCESSING")) return;
    const timer = setInterval(() => void load(true), 3500);
    return () => clearInterval(timer);
  }, [documents, load]);

  // Honor deep links from Notification Bell (?tab=reviews, ?tab=gaps, ?fulfill_gap=<id>)
  useEffect(() => {
    if (!user || user.role === "STUDENT") return;
    const tabParam = searchParams.get("tab");
    const fulfillId = searchParams.get("fulfill_gap");
    if (tabParam === "reviews") {
      setView("reviews");
    } else if (tabParam === "gaps") {
      setView("gaps");
    }
    if (fulfillId && openGaps.length > 0) {
      const match = openGaps.find((g) => g.id === fulfillId);
      if (match) {
        setView("gaps");
        setFulfillGapTarget(match);
        setUploadOpen(true);
      }
    }
  }, [openGaps, searchParams, user]);

  async function loadMore() {
    if (loadingMore || !hasMore) return;
    setLoadingMore(true);
    try {
      const next = await api<DocumentRow[]>(
        `/documents?${buildListParams(documents.length).toString()}`,
      );
      setDocuments((prev) => {
        const seen = new Set(prev.map((d) => d.id));
        return [...prev, ...next.filter((d) => !seen.has(d.id))];
      });
      setHasMore(next.length === PAGE_SIZE);
    } catch (err) {
      toast.error(
        "Could not load more",
        err instanceof ApiError ? err.detail : "Please try again",
      );
    } finally {
      setLoadingMore(false);
    }
  }

  async function signOut() {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      router.replace("/login");
    }
  }

  async function runDocAction(
    doc: DocumentRow,
    path: string,
    method: "POST" | "DELETE",
    successMsg: string,
    body?: unknown,
  ) {
    setBusyId(doc.id);
    try {
      await api(path, { method, body });
      toast.success(successMsg, doc.title_en);
      await load(true);
    } catch (err) {
      toast.error(
        "Action failed",
        err instanceof ApiError ? err.detail : "Could not complete request",
      );
    } finally {
      setBusyId(null);
      setDeleteTarget(null);
    }
  }

  async function submitReject(event: FormEvent) {
    event.preventDefault();
    if (!rejectTarget) return;
    const doc = rejectTarget;
    const reason = rejectNote.trim() || "Declined during moderation review";
    setRejectTarget(null);
    setRejectNote("");
    await runDocAction(
      doc,
      `/documents/${doc.id}/moderate`,
      "POST",
      "Submission rejected",
      { decision: "REJECTED", review_note: reason },
    );
  }

  const totalChildren = useMemo(
    () => categories.reduce((n, c) => n + c.children.length, 0),
    [categories],
  );

  if (loading) {
    return (
      <main className="mx-auto max-w-6xl px-6 py-16">
        <div className="space-y-4 animate-pulse">
          <div className="h-8 w-56 rounded-lg bg-[var(--wash)]" />
          <div className="grid gap-4 sm:grid-cols-4">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="h-24 rounded-2xl bg-[var(--wash)]/80" />
            ))}
          </div>
          <div className="h-64 rounded-2xl bg-[var(--wash)]/60" />
        </div>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="mx-auto max-w-md px-6 py-16">
        <div className="card-sheet rounded-2xl p-6">
          <h1 className="font-semibold">Access unavailable</h1>
          <p className="mt-2 text-sm text-[var(--muted)]">{error}</p>
          <Link
            href="/login"
            className="mt-4 inline-block text-xs font-medium text-[var(--accent)] underline"
          >
            Return to sign in
          </Link>
        </div>
      </main>
    );
  }

  const canModerate = user.role !== "STUDENT";

  return (
    <main className="relative mx-auto max-w-7xl px-5 py-8 sm:px-8">
      <AuroraBackdrop subtle />
      <FadeRise>
        <header className="card-sheet flex flex-wrap items-start justify-between gap-4 rounded-3xl p-6">
          <div className="space-y-1.5">
            <div className="flex items-center gap-2">
              <Link
                href="/chat"
                className="inline-flex items-center gap-1.5 text-xs font-bold text-[var(--accent)]"
              >
                <BookOpen className="size-3.5" aria-hidden="true" />
                UnVerse
              </Link>
              <span className="text-[var(--border-strong)]">/</span>
              <span className="rounded-full border border-[var(--accent)]/25 bg-[var(--accent-soft)]/80 px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--accent)]">
                {user.role} workspace
              </span>
            </div>
            <h1 className="font-display text-4xl tracking-tight">{user.full_name}</h1>
            <p className="text-xs text-[var(--muted)]">
              {user.department_code ?? "University-wide"} ·{" "}
              <span className="font-mono">{user.university_id}</span>
              {user.batch_session ? ` · Batch ${user.batch_session}` : ""}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => {
                setFulfillGapTarget(null);
                setUploadOpen(true);
              }}
              className="btn-primary inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold"
            >
              <FileUp className="size-3.5" />
              {user.role === "STUDENT" ? "Upload Study Note" : "Upload Document"}
            </button>
            <Link
              href="/chat"
              className="inline-flex items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3.5 py-2 text-xs font-medium transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)]"
            >
              <MessageSquareText className="size-3.5 text-[var(--accent)]" />
              Ask Agent
            </Link>
            <CampusHeaderActions showDirectory showMessages />
            {canModerate ? (
              <button
                onClick={() => setProfileOpen(true)}
                title="Edit your public faculty/staff profile & availability"
                className="inline-flex items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs font-medium text-[var(--muted)] transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)] hover:text-[var(--foreground)]"
              >
                <UserCog className="size-3.5 text-[var(--accent)]" />
                <span className="hidden sm:inline">My Profile</span>
              </button>
            ) : null}
            {user.role === "ADMIN" ? (
              <Link
                href="/admin"
                className="inline-flex items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3.5 py-2 text-xs font-medium transition hover:border-[var(--ochre)]/40 hover:bg-[var(--wash)]"
              >
                <Shield className="size-3.5 text-[var(--ochre)]" />
                Admin Console
              </Link>
            ) : null}
            <ThemeToggle />
            <button
              onClick={() => setSecurityOpen(true)}
              title="Password & sessions"
              className="inline-flex items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs text-[var(--muted)] transition hover:bg-[var(--wash)] hover:text-[var(--foreground)]"
            >
              <KeyRound className="size-3.5" />
              <span className="hidden sm:inline">Security</span>
            </button>
            <button
              onClick={() => void load()}
              aria-label="Refresh workspace"
              className="rounded-xl border bg-[var(--surface)] p-2 text-[var(--muted)] transition hover:bg-[var(--wash)] hover:text-[var(--foreground)]"
            >
              <RefreshCw className="size-3.5" />
            </button>
            <button
              onClick={() => void signOut()}
              className="inline-flex items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs text-[var(--muted)] transition hover:bg-[var(--wash)] hover:text-[var(--foreground)]"
            >
              <LogOut className="size-3.5" />
              Sign out
            </button>
          </div>
        </header>
      </FadeRise>

      {error ? (
        <p className="mt-5 rounded-xl border border-[var(--ochre)]/30 bg-[var(--ochre-soft)] px-4 py-2.5 text-xs text-[var(--ochre)]">
          {error}
        </p>
      ) : null}

      <FadeRise delay={0.05} className="mt-6 grid gap-3.5 sm:grid-cols-4">
        <Stat
          label="Active documents"
          value={documents.filter((d) => d.status === "ACTIVE").length}
          icon={<FileText className="size-4 text-[var(--gold)]" />}
          iconBg="border border-[var(--gold)]/30 bg-[var(--gold-soft)]"
        />
        <Stat
          label={canModerate ? "Pending reviews" : "Processing / Pending"}
          value={
            canModerate
              ? pendingReviews.length
              : documents.filter(
                  (d) => d.status === "PROCESSING" || d.review_status === "PENDING_REVIEW",
                ).length
          }
          icon={<Clock className="size-4 text-[var(--accent-bright)]" />}
          iconBg="border border-[var(--accent)]/35 bg-[var(--accent-soft)]"
        />
        <Stat
          label="Category groups"
          value={categories.length}
          icon={<FolderTree className="size-4 text-[var(--rose)]" />}
          iconBg="border border-[var(--rose)]/30 bg-[var(--rose-soft)]"
        />
        <Stat
          label="Sub-categories"
          value={totalChildren}
          icon={<Layers className="size-4 text-[var(--gold)]" />}
          iconBg="border border-[var(--border)] bg-[var(--popover)]"
        />
      </FadeRise>

      {/* Teacher/Staff/Admin Library vs Pending Reviews vs Requested Info Switcher */}
      {canModerate ? (
        <div className="mt-7 inline-flex flex-wrap items-center gap-1 rounded-2xl border bg-[var(--wash)]/70 p-1">
          {(
            [
              ["library", "Document Library"],
              ["reviews", "Pending Reviews"],
              ["gaps", "Requested Info"],
            ] as const
          ).map(([key, label]) => {
            const activeTab = view === key;
            const badgeCount =
              key === "reviews"
                ? pendingReviews.length
                : key === "gaps"
                  ? openGaps.length
                  : 0;
            return (
              <button
                key={key}
                type="button"
                onClick={() => setView(key)}
                className={`relative inline-flex items-center gap-1.5 rounded-xl px-4 py-1.5 text-xs font-semibold transition ${
                  activeTab
                    ? "text-white"
                    : "text-[var(--muted)] hover:text-[var(--foreground)]"
                }`}
              >
                {activeTab ? (
                  <motion.span
                    layoutId="dash-view-pill"
                    transition={{ type: "spring", stiffness: 520, damping: 36 }}
                    className="btn-primary absolute inset-0 rounded-xl"
                  />
                ) : null}
                <span className="relative z-10 inline-flex items-center gap-1.5">
                  {key === "reviews" ? <ShieldCheck className="size-3.5" /> : null}
                  {key === "gaps" ? <AlertCircle className="size-3.5" /> : null}
                  {label}
                  {badgeCount > 0 ? (
                    <span
                      className={`rounded-full px-1.5 py-px font-mono text-[10px] ${
                        activeTab
                          ? "bg-white/25 text-white"
                          : "bg-[var(--ochre-soft)] text-[var(--ochre)]"
                      }`}
                    >
                      {badgeCount}
                    </span>
                  ) : null}
                </span>
              </button>
            );
          })}
        </div>
      ) : null}

      {view === "gaps" && canModerate ? (
        <section className="mt-6 space-y-3">
          <div>
            <h2 className="text-sm font-semibold">Student Missing-Info Requests</h2>
            <p className="text-xs text-[var(--muted)]">
              Students asked the AI about these topics and no document matched. Upload the
              missing notice or material and ONLY the student(s) who asked will be
              automatically notified!
            </p>
          </div>
          {openGaps.length === 0 ? (
            <div className="card-sheet rounded-2xl border-dashed p-10 text-center text-xs text-[var(--muted)]">
              No unanswered student requests right now.
            </div>
          ) : (
            <div className="space-y-2.5">
              {openGaps.map((gap) => (
                <article
                  key={gap.id}
                  className="card-sheet flex flex-wrap items-start justify-between gap-4 rounded-2xl p-4"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="inline-flex items-center gap-1 rounded-full border border-[var(--gold)]/40 bg-[var(--gold-soft)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--gold)]">
                        <Users className="size-3" />
                        {gap.watcher_count}{" "}
                        {gap.watcher_count === 1 ? "student" : "students"} waiting
                      </span>
                      {gap.department_code ? (
                        <span className="rounded-md bg-[var(--wash)] px-1.5 py-0.5 font-mono text-[10px] font-semibold">
                          {gap.department_code}
                        </span>
                      ) : null}
                      {gap.category_name ? (
                        <span className="font-mono text-[10px] text-[var(--muted)]">
                          {gap.category_name}
                        </span>
                      ) : null}
                    </div>
                    <h3 className="text-sm font-semibold">{gap.raw_query}</h3>
                    {gap.translated_query_en ? (
                      <p className="font-mono text-[11px] text-[var(--muted)]">
                        en: {gap.translated_query_en}
                      </p>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setFulfillGapTarget(gap);
                      setUploadOpen(true);
                    }}
                    className="btn-primary inline-flex shrink-0 items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold"
                  >
                    <FileUp className="size-3.5" />
                    Upload to Fulfill
                  </button>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : view === "reviews" && canModerate ? (
        <section className="mt-6 space-y-3">
          <div>
            <h2 className="text-sm font-semibold">Student Study Note Reviews</h2>
            <p className="text-xs text-[var(--muted)]">
              Inspect student-uploaded lecture notes, lab guides, and past papers. Approving
              publishes them to Study Hub search as Student Contributed; rejecting sends
              your feedback to the student.
            </p>
          </div>
          {pendingReviews.length === 0 ? (
            <div className="card-sheet rounded-2xl border-dashed p-10 text-center text-xs text-[var(--muted)]">
              No student study notes are awaiting review.
            </div>
          ) : (
            <div className="space-y-2.5">
              {pendingReviews.map((doc) => {
                const busy = busyId === doc.id;
                const isSelf = doc.uploaded_by === user.id;
                return (
                  <article
                    key={doc.id}
                    className="card-sheet flex flex-wrap items-start justify-between gap-4 rounded-2xl p-4"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <StatusBadge status={doc.status} />
                        <span className="rounded-full border border-[var(--ochre)]/40 bg-[var(--ochre-soft)] px-2 py-0.5 text-[10px] font-medium text-[var(--ochre)]">
                          {formatDocumentKind(doc.document_kind)}
                        </span>
                        {doc.course_code ? (
                          <span className="rounded-md bg-[var(--wash)] px-1.5 py-0.5 font-mono text-[10px] font-semibold">
                            {doc.course_code}
                          </span>
                        ) : null}
                        <span className="font-mono text-[10px] text-[var(--muted)]">
                          {doc.category_name_en ?? doc.category_slug} · {doc.file_type} ·{" "}
                          {doc.chunk_count} chunks
                        </span>
                      </div>
                      <h3 className="text-sm font-semibold">{doc.title_en}</h3>
                      {doc.title_bn ? (
                        <p className="font-bn text-xs text-[var(--muted)]">{doc.title_bn}</p>
                      ) : null}
                      <p className="text-xs text-[var(--muted)]">
                        Submitted by {doc.uploader_name ?? "Student"} ({doc.uploader_role.toLowerCase()})
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <a
                        href={documentFileUrl(doc.id, 1)}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 rounded-lg border bg-[var(--surface)] px-2.5 py-1.5 text-xs transition hover:bg-[var(--wash)]"
                      >
                        <ExternalLink className="size-3.5" />
                        Inspect
                      </a>
                      <button
                        disabled={busy || isSelf}
                        title={isSelf ? "You cannot moderate your own upload" : "Approve submission"}
                        onClick={() =>
                          void runDocAction(
                            doc,
                            `/documents/${doc.id}/moderate`,
                            "POST",
                            "Document approved & published",
                            { decision: "APPROVED" },
                          )
                        }
                        className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-white transition hover:bg-[var(--accent-hover)] disabled:opacity-40"
                      >
                        <Check className="size-3.5" />
                        Approve
                      </button>
                      <button
                        disabled={busy || isSelf}
                        onClick={() => {
                          setRejectTarget(doc);
                          setRejectNote("");
                        }}
                        className="inline-flex items-center gap-1 rounded-lg border border-[var(--accent)]/45 bg-[var(--accent-soft)] px-2.5 py-1.5 text-xs font-medium text-[var(--rose)] transition hover:bg-[var(--accent)] hover:text-white disabled:opacity-40"
                      >
                        <X className="size-3.5" />
                        Reject
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>
      ) : (
        <div className="mt-7 grid gap-7 lg:grid-cols-[260px_1fr]">
          {/* Category Tree Filter Sidebar */}
          <FadeRise delay={0.08} className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold tracking-wider text-[var(--muted)] uppercase">
                Taxonomy Scope
              </h2>
              {categoryFilter ? (
                <button
                  onClick={() => setCategoryFilter("")}
                  className="text-[11px] font-medium text-[var(--accent)] hover:underline"
                >
                  Clear
                </button>
              ) : null}
            </div>

            <div className="card-sheet rounded-2xl p-3.5">
              <ul className="space-y-3.5">
                {categories.map((parent) => {
                  const parentActive = categoryFilter === parent.id;
                  return (
                    <li key={parent.id}>
                      <button
                        type="button"
                        onClick={() => setCategoryFilter(parentActive ? "" : parent.id)}
                        className={`w-full rounded-lg px-1.5 py-1 text-left transition ${
                          parentActive
                            ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                            : "hover:bg-[var(--wash)]/60"
                        }`}
                      >
                        <span className="block text-xs font-semibold">{parent.name_en}</span>
                        <span className="font-bn block text-[11px] text-[var(--muted)]">
                          {parent.name_bn}
                        </span>
                      </button>
                      <ul className="mt-1 space-y-0.5 border-l pl-2.5">
                        {parent.children.map((child) => {
                          const active = categoryFilter === child.id;
                          return (
                            <li key={child.id}>
                              <button
                                onClick={() => setCategoryFilter(active ? "" : child.id)}
                                className={`w-full rounded-lg px-2 py-1 text-left text-xs transition ${
                                  active
                                    ? "bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
                                    : "text-[var(--muted)] hover:bg-[var(--wash)]/70 hover:text-[var(--foreground)]"
                                }`}
                              >
                                {child.name_en}
                              </button>
                            </li>
                          );
                        })}
                      </ul>
                    </li>
                  );
                })}
              </ul>
            </div>
          </FadeRise>

          {/* Main Document Library */}
          <FadeRise delay={0.12} className="min-w-0 space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[200px] flex-1">
                <Search className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-[var(--muted)]" />
                <input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search by title, Bengali title, or course code…"
                  className="w-full rounded-xl border bg-[var(--surface)] py-2 pr-3 pl-9 text-xs outline-none focus:border-[var(--accent)]"
                />
              </div>

              <select
                value={kindFilter}
                onChange={(e) => setKindFilter(e.target.value)}
                aria-label="Filter by document kind"
                className="rounded-xl border bg-[var(--surface)] px-2.5 py-2 text-xs outline-none focus:border-[var(--accent)]"
              >
                <option value="">All kinds</option>
                {docKinds.map((k) => (
                  <option key={k.id} value={k.id}>
                    {k.name_en}
                  </option>
                ))}
              </select>

              <select
                value={departmentFilter}
                onChange={(e) => setDepartmentFilter(e.target.value)}
                aria-label="Filter by department"
                className="rounded-xl border bg-[var(--surface)] px-2.5 py-2 text-xs outline-none focus:border-[var(--accent)]"
              >
                <option value="">All departments</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.code}
                  </option>
                ))}
              </select>

              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as "" | DocStatus)}
                aria-label="Filter by status"
                className="rounded-xl border bg-[var(--surface)] px-2.5 py-2 text-xs outline-none focus:border-[var(--accent)]"
              >
                <option value="">All statuses</option>
                <option value="ACTIVE">Active</option>
                <option value="PROCESSING">Processing</option>
                <option value="FAILED">Failed</option>
                <option value="ARCHIVED">Archived</option>
              </select>

              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs text-[var(--muted)]">
                <input
                  type="checkbox"
                  checked={mineOnly}
                  onChange={(e) => setMineOnly(e.target.checked)}
                  className="accent-[var(--accent)]"
                />
                My uploads
              </label>
            </div>

            {documents.length === 0 ? (
              <div className="card-sheet rounded-2xl border-dashed p-12 text-center">
                <p className="text-sm font-semibold">No documents match this view</p>
                <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-[var(--muted)]">
                  Upload a PDF, Word file, slide deck, spreadsheet, or noticeboard photo.
                  UniVerse automatically categorizes, extracts Bengali &amp; English text,
                  and indexes it for cited answers.
                </p>
                <button
                  onClick={() => setUploadOpen(true)}
                  className="mt-4 inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-white transition hover:bg-[var(--accent-hover)]"
                >
                  <FileUp className="size-3.5" />
                  {user.role === "STUDENT" ? "Upload your first study note" : "Upload your first document"}
                </button>
              </div>
            ) : (
              <div className="space-y-2.5">
                {documents.map((doc) => {
                  const isOwner = doc.uploaded_by === user.id;
                  const canManage = user.role === "ADMIN" || isOwner;
                  const canEdit =
                    user.role === "ADMIN" ||
                    (isOwner &&
                      !(
                        user.role === "STUDENT" &&
                        doc.trust_level === "OFFICIAL" &&
                        doc.review_status === "APPROVED"
                      ));
                  const busy = busyId === doc.id;
                  return (
                    <article
                      key={doc.id}
                      className="card-sheet card-sheet-hover rounded-2xl p-4"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <StatusBadge status={doc.status} />
                            <span className="rounded-full border bg-[var(--background)] px-2 py-0.5 text-[10px] font-medium text-[var(--muted)]">
                              {formatDocumentKind(doc.document_kind)}
                            </span>
                            {doc.trust_level === "COMMUNITY" ? (
                              <span className="rounded-full border border-[var(--rose)]/35 bg-[var(--rose-soft)] px-2 py-0.5 text-[10px] font-medium text-[var(--rose)]">
                                Student Contributed
                              </span>
                            ) : null}
                            {doc.review_status === "PENDING_REVIEW" ? (
                              <span className="rounded-full border border-[var(--gold)]/40 bg-[var(--gold-soft)] px-2 py-0.5 text-[10px] font-medium text-[var(--gold)]">
                                Pending Review
                              </span>
                            ) : doc.review_status === "REJECTED" ? (
                              <span className="rounded-full border border-[var(--accent)]/45 bg-[var(--accent-soft)] px-2 py-0.5 text-[10px] font-medium text-[var(--accent-bright)]">
                                Rejected
                              </span>
                            ) : null}
                            {doc.course_code ? (
                              <span className="rounded-md border border-[var(--border)] bg-[var(--popover)] px-1.5 py-0.5 font-mono text-[10px] font-medium text-[var(--gold)]">
                                {doc.course_code}
                              </span>
                            ) : null}
                          </div>

                          <h3 className="text-sm font-semibold leading-snug text-[var(--foreground)]">
                            {doc.title_en}
                          </h3>
                          {doc.title_bn ? (
                            <p className="font-bn text-xs text-[var(--muted)]">
                              {doc.title_bn}
                            </p>
                          ) : null}

                          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 pt-1 font-mono text-[11px] text-[var(--muted)]">
                            {doc.uploader_name && doc.uploaded_by && doc.uploader_role !== "STUDENT" ? (
                              <>
                                <Link
                                  href={`/profiles/${doc.uploaded_by}`}
                                  className="font-sans font-medium text-[var(--rose)] hover:text-[var(--accent-bright)] hover:underline"
                                >
                                  by {doc.uploader_name}
                                </Link>
                                <span>·</span>
                              </>
                            ) : null}
                            <span>{doc.category_name_en ?? doc.category_slug}</span>
                            <span>·</span>
                            <span className="text-[var(--gold)]">{doc.file_type}</span>
                            <span>·</span>
                            <span>{formatBytes(doc.file_size_bytes)}</span>
                            <span>·</span>
                            <span>
                              {doc.page_count}p / {doc.chunk_count} chunks
                            </span>
                            {doc.effective_from ? (
                              <>
                                <span>·</span>
                                <span className="text-[var(--gold)]">eff {doc.effective_from}</span>
                              </>
                            ) : null}
                            {doc.expires_at ? (
                              <>
                                <span>·</span>
                                <span className="text-[var(--accent-bright)]">
                                  exp {doc.expires_at}
                                </span>
                              </>
                            ) : null}
                          </div>

                          {doc.tags?.length > 0 ? (
                            <div className="flex flex-wrap gap-1 pt-1">
                              {doc.tags.map((tag) => (
                                <span
                                  key={tag}
                                  className="rounded border border-[var(--border)] bg-[var(--panel)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--muted)]"
                                >
                                  #{tag}
                                </span>
                              ))}
                            </div>
                          ) : null}

                          {doc.review_status === "REJECTED" && doc.review_note ? (
                            <p className="mt-2 rounded-lg border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-2.5 py-1.5 text-[11px] text-[var(--rose)]">
                              Moderation note: {doc.review_note}
                            </p>
                          ) : null}

                          {doc.status === "FAILED" && doc.ingest_error ? (
                            <p className="mt-2 rounded-lg border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-2.5 py-1.5 text-[11px] text-[var(--rose)]">
                              {doc.ingest_error}
                            </p>
                          ) : null}
                        </div>

                        <div className="flex shrink-0 items-center gap-1.5">
                          <a
                            href={documentFileUrl(doc.id, 1)}
                            target="_blank"
                            rel="noreferrer"
                            title="Open original document"
                            className="inline-flex items-center gap-1 rounded-lg border bg-[var(--surface)] px-2.5 py-1.5 text-xs transition hover:bg-[var(--wash)]"
                          >
                            <ExternalLink className="size-3.5 text-[var(--muted)]" />
                            Open
                          </a>

                          {canEdit ? (
                            <button
                              disabled={busy}
                              title="Edit metadata"
                              onClick={() => setEditTarget(doc)}
                              className="rounded-lg border bg-[var(--surface)] p-1.5 text-[var(--muted)] transition hover:bg-[var(--wash)] hover:text-[var(--foreground)] disabled:opacity-40"
                            >
                              <Pencil className="size-3.5" />
                            </button>
                          ) : null}

                          {canManage &&
                          (doc.status === "FAILED" || doc.status === "ACTIVE") ? (
                            <button
                              disabled={busy}
                              title={
                                doc.status === "FAILED"
                                  ? "Retry failed ingestion"
                                  : "Re-index chunks & embeddings"
                              }
                              onClick={() =>
                                void runDocAction(
                                  doc,
                                  `/documents/${doc.id}/retry`,
                                  "POST",
                                  doc.status === "FAILED"
                                    ? "Re-queued document"
                                    : "Re-indexing queued",
                                )
                              }
                              className={
                                doc.status === "FAILED"
                                  ? "inline-flex items-center gap-1 rounded-lg border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-2.5 py-1.5 text-xs font-medium text-[var(--accent)] disabled:opacity-40"
                                  : "rounded-lg border bg-[var(--surface)] p-1.5 text-[var(--muted)] transition hover:bg-[var(--wash)] hover:text-[var(--accent)] disabled:opacity-40"
                              }
                            >
                              <RotateCcw className="size-3.5" />
                              {doc.status === "FAILED" ? "Retry" : null}
                            </button>
                          ) : null}

                          {canManage && doc.status === "ACTIVE" ? (
                            <button
                              disabled={busy}
                              title="Archive document"
                              onClick={() =>
                                void runDocAction(
                                  doc,
                                  `/documents/${doc.id}/archive`,
                                  "POST",
                                  "Document archived",
                                )
                              }
                              className="rounded-lg border bg-[var(--surface)] p-1.5 text-[var(--muted)] transition hover:bg-[var(--wash)] hover:text-[var(--foreground)] disabled:opacity-40"
                            >
                              <Archive className="size-3.5" />
                            </button>
                          ) : null}

                          {user.role === "ADMIN" && doc.status === "ARCHIVED" ? (
                            <button
                              disabled={busy}
                              onClick={() =>
                                void runDocAction(
                                  doc,
                                  `/documents/${doc.id}/restore`,
                                  "POST",
                                  "Document restored",
                                )
                              }
                              className="rounded-lg border border-[var(--gold)]/45 bg-[var(--gold-soft)] px-2.5 py-1.5 text-xs font-medium text-[var(--gold)] transition hover:bg-[var(--gold)] hover:text-[#0D080D] disabled:opacity-40"
                            >
                              Restore
                            </button>
                          ) : null}

                          {canManage ? (
                            <button
                              disabled={busy}
                              title="Delete document"
                              onClick={() => setDeleteTarget(doc)}
                              className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-1.5 text-[var(--muted)] transition hover:border-[var(--accent)] hover:bg-[var(--accent-soft)] hover:text-[var(--accent-bright)] disabled:opacity-40"
                            >
                              <Trash2 className="size-3.5" />
                            </button>
                          ) : null}
                        </div>
                      </div>
                    </article>
                  );
                })}

                {hasMore ? (
                  <div className="pt-2 text-center">
                    <button
                      type="button"
                      disabled={loadingMore}
                      onClick={() => void loadMore()}
                      className="rounded-xl border bg-[var(--surface)] px-4 py-2 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--wash)] disabled:opacity-50"
                    >
                      {loadingMore ? "Loading…" : "Load more documents"}
                    </button>
                  </div>
                ) : null}
              </div>
            )}
          </FadeRise>
        </div>
      )}

      <UploadDialog
        open={uploadOpen}
        user={user}
        categories={categories}
        existingDocs={documents}
        fulfillGap={fulfillGapTarget}
        onClose={() => {
          setUploadOpen(false);
          setFulfillGapTarget(null);
        }}
        onUploaded={() => load(true)}
      />

      {canModerate ? (
        <EditProfileDialog
          open={profileOpen}
          user={user}
          onClose={() => setProfileOpen(false)}
          onUpdated={(updated) => setUser(updated)}
        />
      ) : null}

      <EditDocumentDialog
        doc={editTarget}
        user={user}
        categories={categories}
        departments={departments}
        docKinds={docKinds}
        onClose={() => setEditTarget(null)}
        onSaved={() => load(true)}
      />

      <ChangePasswordDialog
        open={securityOpen}
        userEmail={user.email}
        onClose={() => setSecurityOpen(false)}
        onLoggedOutAll={() => router.replace("/login")}
      />

      <ModalDialog
        open={rejectTarget !== null}
        onClose={() => setRejectTarget(null)}
        title="Reject Submission"
        subtitle={rejectTarget ? rejectTarget.title_en : undefined}
        maxWidthClass="max-w-md"
      >
        <form onSubmit={submitReject} className="space-y-4 px-6 py-5">
          <label className="block space-y-1">
            <span className="block text-xs font-medium text-[var(--foreground)]/85">
              Reason for rejection
            </span>
            <textarea
              value={rejectNote}
              onChange={(e) => setRejectNote(e.target.value)}
              rows={3}
              maxLength={500}
              required
              placeholder="Explain why this study note was declined (e.g. wrong subject, blurry scan, off-topic content)…"
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            />
          </label>
          <div className="flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={() => setRejectTarget(null)}
              className="rounded-xl border bg-[var(--surface)] px-3.5 py-2 text-xs font-medium transition hover:bg-[var(--wash)]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!rejectNote.trim()}
              className="rounded-xl bg-rose-600 px-4 py-2 text-xs font-medium text-white transition hover:bg-rose-700 disabled:opacity-40"
            >
              Reject submission
            </button>
          </div>
        </form>
      </ModalDialog>

      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete document permanently?"
        description={
          deleteTarget
            ? `"${deleteTarget.title_en}" and all ${deleteTarget.chunk_count} indexed chunks will be permanently deleted, and cached answers referencing it will be cleared.`
            : ""
        }
        confirmLabel="Delete permanently"
        destructive
        busy={deleteTarget !== null && busyId === deleteTarget.id}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (deleteTarget) {
            void runDocAction(
              deleteTarget,
              `/documents/${deleteTarget.id}`,
              "DELETE",
              "Document deleted",
            );
          }
        }}
      />
    </main>
  );
}

function Stat({
  label,
  value,
  icon,
  iconBg,
}: {
  label: string;
  value: number;
  icon: React.ReactNode;
  iconBg: string;
}) {
  return (
    <SpotlightCard className="rounded-2xl p-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-[11px] font-medium text-[var(--muted)]">{label}</p>
          <p className="mt-1.5 font-mono text-2xl font-bold tabular-nums">
            <AnimatedNumber value={value} />
          </p>
        </div>
        <span className={`grid size-9 place-items-center rounded-xl ${iconBg}`}>
          {icon}
        </span>
      </div>
    </SpotlightCard>
  );
}

function StatusBadge({ status }: { status: DocumentRow["status"] }) {
  const tone: Record<DocumentRow["status"], string> = {
    ACTIVE: "border-[var(--gold)]/40 bg-[var(--gold-soft)] text-[var(--gold)]",
    PROCESSING: "border-[var(--rose)]/35 bg-[var(--rose-soft)] text-[var(--rose)]",
    ARCHIVED: "border-[var(--border)] bg-[var(--panel)] text-[var(--muted)]",
    FAILED: "border-[var(--accent)]/45 bg-[var(--accent-soft)] text-[var(--accent-bright)]",
  };
  return (
    <span
      className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${tone[status]}`}
    >
      {status.toLowerCase()}
    </span>
  );
}
