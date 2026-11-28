"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { motion } from "motion/react";
import {
  AlertTriangle,
  BookOpen,
  Check,
  ExternalLink,
  KeyRound,
  LayoutDashboard,
  MessageSquareText,
  RefreshCw,
  RotateCcw,
  UserX,
  X,
} from "lucide-react";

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
import { ApiError, api, documentFileUrl, formatDocumentKind } from "@/lib/api";
import type {
  AdminStats,
  AdminUser,
  Category,
  DocumentRow,
  KnowledgeGap,
  User,
} from "@/lib/types";
import { TaxonomyPanel } from "./taxonomy-panel";

type Tab = "approvals" | "moderation" | "taxonomy" | "gaps" | "accounts";

function countCategories(nodes: Category[]): number {
  return nodes.reduce((total, node) => total + 1 + countCategories(node.children ?? []), 0);
}

export default function AdminPage() {
  const router = useRouter();
  const toast = useToast();

  const [user, setUser] = useState<User | null>(null);
  const [stats, setStats] = useState<AdminStats | null>(null);
  const [accounts, setAccounts] = useState<AdminUser[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [pendingDocs, setPendingDocs] = useState<DocumentRow[]>([]);
  const [activeDocs, setActiveDocs] = useState<DocumentRow[]>([]);
  const [gaps, setGaps] = useState<KnowledgeGap[]>([]);
  const [gapFilter, setGapFilter] = useState<"OPEN" | "ALL">("OPEN");
  const [tab, setTab] = useState<Tab>("approvals");
  const [roles, setRoles] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  // Modal targets (P-041, P-043)
  const [rejectDocTarget, setRejectDocTarget] = useState<DocumentRow | null>(null);
  const [rejectDocReason, setRejectDocReason] = useState("");
  const [rejectUserTarget, setRejectUserTarget] = useState<AdminUser | null>(null);
  const [suspendTarget, setSuspendTarget] = useState<AdminUser | null>(null);
  const [resetPwTarget, setResetPwTarget] = useState<AdminUser | null>(null);
  const [resetPwValue, setResetPwValue] = useState("");
  const [resolveGapTarget, setResolveGapTarget] = useState<KnowledgeGap | null>(null);
  const [resolveGapDocId, setResolveGapDocId] = useState("");
  const [reindexConfirmOpen, setReindexConfirmOpen] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      const me = await api<User>("/auth/me");
      if (me.role !== "ADMIN") {
        router.replace("/dashboard");
        return;
      }
      setUser(me);
      const [s, users, tree, pendingReviews, openGaps, docs] = await Promise.all([
        api<AdminStats>("/admin/stats"),
        api<AdminUser[]>("/admin/users?status=ALL&limit=200"),
        api<Category[]>("/categories?include_inactive=true"),
        api<DocumentRow[]>("/documents?review_status=PENDING_REVIEW&limit=100"),
        api<KnowledgeGap[]>(`/admin/gaps?status=${gapFilter}&limit=200`),
        api<DocumentRow[]>("/documents?status=ACTIVE&limit=100").catch(() => []),
      ]);
      setStats(s);
      setAccounts(users);
      setCategories(tree);
      setPendingDocs(pendingReviews);
      setGaps(openGaps);
      setActiveDocs(docs);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setError(err instanceof ApiError ? err.detail : "Could not load admin data");
    } finally {
      setLoading(false);
    }
  }, [gapFilter, router]);

  useEffect(() => {
    void load();
  }, [load]);

  const pending = useMemo(
    () => accounts.filter((account) => account.status === "PENDING"),
    [accounts],
  );
  const active = useMemo(
    () => accounts.filter((account) => account.status !== "PENDING"),
    [accounts],
  );
  const taxonomyCount = useMemo(() => countCategories(categories), [categories]);

  async function act(key: string, action: () => Promise<unknown>, toastMsg?: string) {
    setBusy(key);
    setError(null);
    try {
      await action();
      if (toastMsg) toast.success(toastMsg);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Action failed");
    } finally {
      setBusy(null);
    }
  }

  function approve(account: AdminUser) {
    const role = roles[account.id] || undefined;
    void act(
      `approve-${account.id}`,
      () =>
        api(`/admin/users/${account.id}/approve`, {
          method: "POST",
          body: { role },
        }),
      `Approved ${account.full_name}`,
    );
  }

  async function handleRejectDoc(event: FormEvent) {
    event.preventDefault();
    if (!rejectDocTarget) return;
    const doc = rejectDocTarget;
    const reason = rejectDocReason.trim() || "Declined by administrator";
    setRejectDocTarget(null);
    setRejectDocReason("");
    await act(
      `mod-reject-${doc.id}`,
      () =>
        api(`/documents/${doc.id}/moderate`, {
          method: "POST",
          body: { decision: "REJECTED", review_note: reason },
        }),
      `Rejected "${doc.title_en}"`,
    );
  }

  async function handleResetPassword(event: FormEvent) {
    event.preventDefault();
    if (!resetPwTarget || resetPwValue.length < 8) return;
    const target = resetPwTarget;
    const pw = resetPwValue;
    setResetPwTarget(null);
    setResetPwValue("");
    await act(
      `reset-pw-${target.id}`,
      () =>
        api(`/admin/users/${target.id}/reset-password`, {
          method: "POST",
          body: { new_password: pw },
        }),
      `Reset password for ${target.full_name}`,
    );
  }

  async function handleResolveGap(event: FormEvent) {
    event.preventDefault();
    if (!resolveGapTarget) return;
    const gap = resolveGapTarget;
    const docId = resolveGapDocId || null;
    setResolveGapTarget(null);
    setResolveGapDocId("");
    await act(
      `resolve-${gap.id}`,
      () =>
        api(`/admin/gaps/${gap.id}`, {
          method: "PATCH",
          body: {
            status: "RESOLVED_BY_UPLOAD",
            resolved_by_doc_id: docId,
          },
        }),
      "Gap marked resolved",
    );
  }

  if (loading) {
    return (
      <main className="mx-auto max-w-6xl px-6 py-16 text-sm text-[var(--muted)]">
        Loading administration console…
      </main>
    );
  }

  if (!user) {
    return (
      <main className="mx-auto max-w-md px-6 py-16">
        <div className="card-sheet rounded-2xl p-6">
          <h1 className="font-semibold">Admin access only</h1>
          <p className="mt-2 text-sm text-[var(--muted)]">{error}</p>
          <Link href="/login" className="mt-4 inline-block text-xs text-[var(--accent)] underline">
            Sign in as an administrator
          </Link>
        </div>
      </main>
    );
  }

  const tabs: readonly [Tab, string][] = [
    ["approvals", `Approvals (${pending.length})`],
    ["moderation", `Doc Moderation (${pendingDocs.length})`],
    ["taxonomy", `Taxonomy (${taxonomyCount})`],
    ["gaps", `Knowledge Gaps (${gaps.length})`],
    ["accounts", `Accounts (${active.length})`],
  ];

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
              <span className="rounded-full border border-[var(--ochre)]/30 bg-[var(--ochre-soft)] px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ochre)]">
                Administration
              </span>
            </div>
            <h1 className="font-display text-4xl tracking-tight">Operations Console</h1>
            <p className="text-xs text-[var(--muted)]">
              Approve staff accounts, review student study notes, manage taxonomy,
              and close student knowledge gaps.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Link
              href="/chat"
              className="btn-primary inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold"
            >
              <MessageSquareText className="size-3.5" />
              Ask Agent
            </Link>
            <Link
              href="/dashboard"
              className="inline-flex items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3.5 py-2 text-xs font-medium transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)]"
            >
              <LayoutDashboard className="size-3.5 text-[var(--accent)]" />
              Library
            </Link>
            <CampusHeaderActions showDirectory showMessages />
            <ThemeToggle />
            <button
              type="button"
              onClick={() => setReindexConfirmOpen(true)}
              disabled={busy === "reindex-all"}
              className="inline-flex items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs font-medium text-[var(--muted)] transition hover:bg-[var(--wash)] hover:text-[var(--foreground)] disabled:opacity-40"
            >
              <RotateCcw className="size-3.5" />
              Re-index All
            </button>
            <button
              onClick={() => void load()}
              aria-label="Refresh admin console"
              className="rounded-xl border bg-[var(--surface)] p-2 text-[var(--muted)] transition hover:bg-[var(--wash)]"
            >
              <RefreshCw className="size-3.5" />
            </button>
          </div>
        </header>
      </FadeRise>

      {stats?.embedding_quality === "lexical-fallback" ? (
        <div className="mt-5 flex items-center gap-2.5 rounded-xl border border-[var(--ochre)]/30 bg-[var(--ochre-soft)] px-4 py-2.5 text-xs text-[var(--ochre)]">
          <AlertTriangle className="size-4 shrink-0" />
          <span>
            Corpus embeddings were built with the hashed lexical fallback. Switch to{" "}
            <code>fastembed</code> and click <strong>Re-index All</strong> for full
            multilingual semantic search.
          </span>
        </div>
      ) : null}

      {error ? (
        <p className="mt-5 rounded-xl border border-[var(--ochre)]/30 bg-[var(--ochre-soft)] px-4 py-2.5 text-xs text-[var(--ochre)]">
          {error}
        </p>
      ) : null}

      <FadeRise
        delay={0.05}
        className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-8"
      >
        <Stat label="Active docs" value={stats?.active_documents ?? 0} />
        <Stat label="Processing" value={stats?.processing_documents ?? 0} />
        <Stat label="Failed docs" value={stats?.failed_documents ?? 0} alert />
        <Stat label="Doc reviews" value={stats?.pending_reviews ?? 0} highlight />
        <Stat label="Chunks" value={stats?.chunks ?? 0} />
        <Stat label="Pending users" value={stats?.pending_users ?? 0} highlight />
        <Stat label="Open gaps" value={stats?.open_gaps ?? 0} highlight />
        <Stat label="Messages" value={stats?.messages ?? 0} />
      </FadeRise>

      {/* Animated Tab Bar */}
      <nav className="mt-8 flex flex-wrap gap-1 border-b">
        {tabs.map(([key, label]) => {
          const activeTab = tab === key;
          return (
            <button
              key={key}
              onClick={() => setTab(key)}
              className={`relative px-4 py-2.5 text-xs font-medium transition ${
                activeTab
                  ? "text-[var(--foreground)]"
                  : "text-[var(--muted)] hover:text-[var(--foreground)]"
              }`}
            >
              {label}
              {activeTab ? (
                <motion.span
                  layoutId="admin-tab-underline"
                  transition={{ type: "spring", stiffness: 520, damping: 38 }}
                  className="absolute inset-x-1 -bottom-px h-0.5 rounded-full bg-[var(--accent)]"
                />
              ) : null}
            </button>
          );
        })}
      </nav>

      {/* Tab 1: Account Approvals */}
      {tab === "approvals" ? (
        <section className="mt-6">
          <div className="mb-3">
            <h2 className="text-sm font-semibold">Pending Staff &amp; Teacher Registrations</h2>
            <p className="text-xs text-[var(--muted)]">
              Approved accounts activate immediately on the user&apos;s next request.
            </p>
          </div>

          {pending.length === 0 ? (
            <Empty text="No pending registrations. Everything is reviewed." />
          ) : (
            <div className="card-sheet overflow-x-auto rounded-2xl">
              <table className="w-full text-left text-sm">
                <thead className="bg-[var(--background)] font-mono text-[10px] text-[var(--muted)] uppercase">
                  <tr>
                    <th className="px-4 py-2.5 font-semibold">Person</th>
                    <th className="px-4 py-2.5 font-semibold">ID</th>
                    <th className="px-4 py-2.5 font-semibold">Requested</th>
                    <th className="px-4 py-2.5 font-semibold">Approve as</th>
                    <th className="px-4 py-2.5 font-semibold" />
                  </tr>
                </thead>
                <tbody>
                  {pending.map((account) => (
                    <tr key={account.id} className="border-t align-middle">
                      <td className="px-4 py-3">
                        <span className="block text-xs font-semibold">{account.full_name}</span>
                        <span className="block font-mono text-[11px] text-[var(--muted)]">
                          {account.email}
                        </span>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-[var(--muted)]">
                        {account.university_id}
                      </td>
                      <td className="px-4 py-3 text-xs text-[var(--muted)]">
                        {account.role.toLowerCase()}
                        {account.department_code ? ` · ${account.department_code}` : ""}
                      </td>
                      <td className="px-4 py-3">
                        <select
                          value={roles[account.id] ?? ""}
                          onChange={(e) =>
                            setRoles((prev) => ({ ...prev, [account.id]: e.target.value }))
                          }
                          className="rounded-lg border bg-[var(--surface)] px-2 py-1 text-xs"
                        >
                          <option value="">Keep {account.role.toLowerCase()}</option>
                          <option value="TEACHER">Teacher</option>
                          <option value="STAFF">Staff</option>
                          <option value="STUDENT">Student</option>
                        </select>
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            onClick={() => approve(account)}
                            disabled={busy === `approve-${account.id}`}
                            className="rounded-lg bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-white transition hover:bg-[var(--accent-hover)] disabled:opacity-50"
                          >
                            {busy === `approve-${account.id}` ? "Approving…" : "Approve"}
                          </button>
                          <button
                            type="button"
                            onClick={() => setRejectUserTarget(account)}
                            disabled={busy === `reject-${account.id}`}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--accent)]/45 bg-[var(--accent-soft)] px-2.5 py-1.5 text-xs font-medium text-[var(--rose)] transition hover:bg-[var(--accent)] hover:text-white disabled:opacity-50"
                          >
                            <UserX className="size-3.5" />
                            Reject
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      ) : null}

      {/* Tab 2: Student Study Note Moderation */}
      {tab === "moderation" ? (
        <section className="mt-6">
          <div className="mb-3">
            <h2 className="text-sm font-semibold">Pending Study Note Reviews</h2>
            <p className="text-xs text-[var(--muted)]">
              Student-uploaded study notes wait here until verified by a Teacher, Staff
              member, or Admin. Approving makes their indexed chunks searchable in Study Hub.
            </p>
          </div>

          {pendingDocs.length === 0 ? (
            <Empty text="No student study notes waiting for review." />
          ) : (
            <ul className="space-y-2.5">
              {pendingDocs.map((doc) => (
                <li
                  key={doc.id}
                  className="card-sheet flex flex-wrap items-start justify-between gap-4 rounded-2xl p-4"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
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
                    <p className="text-sm font-semibold">{doc.title_en}</p>
                    <p className="text-xs text-[var(--muted)]">
                      Submitted by {doc.uploader_name ?? "Student"} ({doc.uploader_role.toLowerCase()}) ·{" "}
                      {when(doc.created_at)}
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
                      disabled={busy === `mod-approve-${doc.id}`}
                      onClick={() =>
                        void act(
                          `mod-approve-${doc.id}`,
                          () =>
                            api(`/documents/${doc.id}/moderate`, {
                              method: "POST",
                              body: { decision: "APPROVED" },
                            }),
                          `Published "${doc.title_en}"`,
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-white transition hover:bg-[var(--accent-hover)] disabled:opacity-50"
                    >
                      <Check className="size-3.5" />
                      Approve
                    </button>
                    <button
                      disabled={busy === `mod-reject-${doc.id}`}
                      onClick={() => {
                        setRejectDocTarget(doc);
                        setRejectDocReason("");
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-[var(--accent)]/45 bg-[var(--accent-soft)] px-2.5 py-1.5 text-xs font-medium text-[var(--rose)] transition hover:bg-[var(--accent)] hover:text-white disabled:opacity-50"
                    >
                      <X className="size-3.5" />
                      Reject
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      {/* Tab 3: Wired Taxonomy CRUD */}
      {tab === "taxonomy" ? (
        <TaxonomyPanel categories={categories} onChanged={load} />
      ) : null}

      {/* Tab 4: Knowledge Gaps */}
      {tab === "gaps" ? (
        <section className="mt-6">
          <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold">Unanswered Student Questions</h2>
              <p className="text-xs text-[var(--muted)]">
                Every row is a question the archive refused instead of inventing an answer.
              </p>
            </div>
            <div className="flex gap-1 rounded-xl border bg-[var(--surface)] p-0.5">
              {(["OPEN", "ALL"] as const).map((value) => (
                <button
                  key={value}
                  onClick={() => setGapFilter(value)}
                  className={`rounded-lg px-3 py-1 text-xs font-medium transition ${
                    gapFilter === value
                      ? "bg-[var(--accent)] text-white"
                      : "text-[var(--muted)]"
                  }`}
                >
                  {value === "OPEN" ? "Open" : "All"}
                </button>
              ))}
            </div>
          </div>

          {gaps.length === 0 ? (
            <Empty text="No knowledge gaps in this view." />
          ) : (
            <ul className="space-y-2.5">
              {gaps.map((gap) => (
                <li
                  key={gap.id}
                  className="card-sheet rounded-2xl p-4 sm:flex sm:items-start sm:justify-between sm:gap-4"
                >
                  <div className="min-w-0">
                    <p className="text-sm font-semibold">{gap.raw_query}</p>
                    {gap.translated_query_en ? (
                      <p className="mt-0.5 font-mono text-[11px] text-[var(--muted)]">
                        en: {gap.translated_query_en}
                      </p>
                    ) : null}
                    <p className="mt-1.5 flex flex-wrap items-center gap-x-2 font-mono text-[10px] text-[var(--muted)]">
                      <span className="rounded-full border px-2 py-0.5">
                        {gap.detected_language}
                      </span>
                      {gap.watcher_count ? (
                        <span className="rounded-full border border-[var(--gold)]/35 bg-[var(--gold-soft)] px-2 py-0.5 font-semibold text-[var(--gold)]">
                          {gap.watcher_count}{" "}
                          {gap.watcher_count === 1 ? "student" : "students"} waiting
                        </span>
                      ) : null}
                      {gap.asker_name ? <span>· {gap.asker_name}</span> : null}
                      <span>{gap.category_name ?? "All categories"}</span>
                      {gap.department_code ? <span>· {gap.department_code}</span> : null}
                      <span>· {when(gap.created_at)}</span>
                      {gap.status !== "OPEN" ? (
                        <span className="rounded-full bg-[var(--popover)] px-2 py-0.5 text-[var(--rose)]">
                          {gap.status.toLowerCase().replaceAll("_", " ")}
                        </span>
                      ) : null}
                      {gap.resolved_doc_title ? (
                        <span className="text-[var(--gold)]">
                          · linked: {gap.resolved_doc_title}
                        </span>
                      ) : null}
                    </p>
                  </div>
                  {gap.status === "OPEN" ? (
                    <div className="mt-3 flex flex-wrap shrink-0 gap-2 sm:mt-0">
                      <Link
                        href={`/dashboard?fulfill_gap=${gap.id}`}
                        className="btn-primary rounded-lg px-2.5 py-1.5 text-xs font-medium"
                      >
                        Upload to fulfill
                      </Link>
                      <button
                        onClick={() => {
                          setResolveGapTarget(gap);
                          setResolveGapDocId("");
                        }}
                        disabled={busy === `resolve-${gap.id}`}
                        className="rounded-lg border border-[var(--gold)]/45 bg-[var(--gold-soft)] px-2.5 py-1.5 text-xs font-medium text-[var(--gold)] transition hover:bg-[var(--gold)] hover:text-[#0D080D] disabled:opacity-50"
                      >
                        Resolved by upload
                      </button>
                      <button
                        onClick={() =>
                          void act(
                            `dismiss-${gap.id}`,
                            () =>
                              api(`/admin/gaps/${gap.id}`, {
                                method: "PATCH",
                                body: { status: "DISMISSED" },
                              }),
                            "Gap dismissed",
                          )
                        }
                        disabled={busy === `dismiss-${gap.id}`}
                        className="rounded-lg border px-2.5 py-1.5 text-xs text-[var(--muted)] transition hover:bg-[var(--wash)] disabled:opacity-50"
                      >
                        Dismiss
                      </button>
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      {/* Tab 5: Accounts */}
      {tab === "accounts" ? (
        <section className="mt-6">
          <h2 className="text-sm font-semibold">Accounts</h2>
          <p className="mb-3 text-xs text-[var(--muted)]">
            Suspending or resetting a password revokes existing sessions immediately.
          </p>

          <div className="card-sheet overflow-x-auto rounded-2xl">
            <table className="w-full text-left text-sm">
              <thead className="bg-[var(--background)] font-mono text-[10px] text-[var(--muted)] uppercase">
                <tr>
                  <th className="px-4 py-2.5 font-semibold">Person</th>
                  <th className="px-4 py-2.5 font-semibold">Role</th>
                  <th className="px-4 py-2.5 font-semibold">Status</th>
                  <th className="px-4 py-2.5 font-semibold">Docs</th>
                  <th className="px-4 py-2.5 font-semibold" />
                </tr>
              </thead>
              <tbody>
                {active.map((account) => (
                  <tr key={account.id} className="border-t align-middle">
                    <td className="px-4 py-3">
                      <span className="block text-xs font-semibold">{account.full_name}</span>
                      <span className="block font-mono text-[11px] text-[var(--muted)]">
                        {account.email}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-xs text-[var(--muted)]">
                      {account.role.toLowerCase()}
                      {account.department_code ? ` · ${account.department_code}` : ""}
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                          account.status === "ACTIVE"
                            ? "border-[var(--gold)]/40 bg-[var(--gold-soft)] text-[var(--gold)]"
                            : "border-[var(--border)] bg-[var(--panel)] text-[var(--muted)]"
                        }`}
                      >
                        {account.status.toLowerCase()}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-[var(--muted)] tabular-nums">
                      {account.document_count}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {account.role === "ADMIN" ? (
                        <span className="font-mono text-[10px] text-[var(--muted)]">
                          protected
                        </span>
                      ) : (
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              setResetPwTarget(account);
                              setResetPwValue("");
                            }}
                            title="Reset temporary password"
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1.5 text-xs text-[var(--muted)] transition hover:bg-[var(--popover)] hover:text-[var(--foreground)]"
                          >
                            <KeyRound className="size-3.5" />
                            Reset pw
                          </button>
                          {account.status === "ACTIVE" ? (
                            <button
                              type="button"
                              onClick={() => setSuspendTarget(account)}
                              disabled={busy === `suspend-${account.id}`}
                              className="rounded-lg border border-[var(--accent)]/45 bg-[var(--accent-soft)] px-2.5 py-1.5 text-xs font-medium text-[var(--rose)] transition hover:bg-[var(--accent)] hover:text-white disabled:opacity-50"
                            >
                              Suspend
                            </button>
                          ) : (
                            <button
                              type="button"
                              onClick={() =>
                                void act(
                                  `reactivate-${account.id}`,
                                  () =>
                                    api(`/admin/users/${account.id}/reactivate`, {
                                      method: "POST",
                                    }),
                                  `Reactivated ${account.full_name}`,
                                )
                              }
                              disabled={busy === `reactivate-${account.id}`}
                              className="rounded-lg border border-[var(--gold)]/45 bg-[var(--gold-soft)] px-2.5 py-1.5 text-xs font-medium text-[var(--gold)] transition hover:bg-[var(--gold)] hover:text-[#0D080D] disabled:opacity-50"
                            >
                              Reactivate
                            </button>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {/* Reject Document Moderation Reason Modal (P-041) */}
      <ModalDialog
        open={rejectDocTarget !== null}
        onClose={() => setRejectDocTarget(null)}
        title="Reject Document Submission"
        subtitle={rejectDocTarget?.title_en}
        maxWidthClass="max-w-md"
      >
        <form onSubmit={handleRejectDoc} className="space-y-4 px-6 py-5">
          <label className="block space-y-1">
            <span className="block text-xs font-medium">Rejection reason</span>
            <textarea
              value={rejectDocReason}
              onChange={(e) => setRejectDocReason(e.target.value)}
              rows={3}
              maxLength={500}
              required
              placeholder="Explain why this study note cannot be published…"
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            />
          </label>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setRejectDocTarget(null)}
              className="rounded-xl border bg-[var(--surface)] px-3.5 py-2 text-xs font-medium hover:bg-[var(--wash)]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!rejectDocReason.trim()}
              className="rounded-xl bg-rose-600 px-4 py-2 text-xs font-medium text-white hover:bg-rose-700 disabled:opacity-40"
            >
              Reject
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Resolve Knowledge Gap with optional resolving document picker (P-041) */}
      <ModalDialog
        open={resolveGapTarget !== null}
        onClose={() => setResolveGapTarget(null)}
        title="Resolve Knowledge Gap"
        subtitle={resolveGapTarget?.raw_query}
        maxWidthClass="max-w-md"
      >
        <form onSubmit={handleResolveGap} className="space-y-4 px-6 py-5">
          <label className="block space-y-1">
            <span className="block text-xs font-medium">
              Link resolving document (optional)
            </span>
            <select
              value={resolveGapDocId}
              onChange={(e) => setResolveGapDocId(e.target.value)}
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            >
              <option value="">No specific document linked</option>
              {activeDocs.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.title_en}
                </option>
              ))}
            </select>
          </label>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setResolveGapTarget(null)}
              className="rounded-xl border bg-[var(--surface)] px-3.5 py-2 text-xs font-medium hover:bg-[var(--wash)]"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-white hover:bg-[var(--accent-hover)]"
            >
              Mark Resolved
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Admin Reset User Password Modal (P-043) */}
      <ModalDialog
        open={resetPwTarget !== null}
        onClose={() => setResetPwTarget(null)}
        title="Reset Account Password"
        subtitle={
          resetPwTarget
            ? `${resetPwTarget.full_name} (${resetPwTarget.email}) — all active sessions will be revoked.`
            : undefined
        }
        maxWidthClass="max-w-md"
      >
        <form onSubmit={handleResetPassword} className="space-y-4 px-6 py-5">
          <label className="block space-y-1">
            <span className="block text-xs font-medium">New temporary password</span>
            <input
              type="password"
              autoComplete="new-password"
              minLength={8}
              maxLength={128}
              required
              value={resetPwValue}
              onChange={(e) => setResetPwValue(e.target.value)}
              placeholder="At least 8 characters"
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            />
          </label>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setResetPwTarget(null)}
              className="rounded-xl border bg-[var(--surface)] px-3.5 py-2 text-xs font-medium hover:bg-[var(--wash)]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={resetPwValue.length < 8}
              className="rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
            >
              Reset password
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Confirm Reject Pending Registration */}
      <ConfirmDialog
        open={rejectUserTarget !== null}
        title="Reject pending registration?"
        description={
          rejectUserTarget
            ? `Reject ${rejectUserTarget.full_name} (${rejectUserTarget.email})? Their account will be suspended and cannot sign in unless reactivated.`
            : ""
        }
        confirmLabel="Reject registration"
        destructive
        onCancel={() => setRejectUserTarget(null)}
        onConfirm={() => {
          if (!rejectUserTarget) return;
          const target = rejectUserTarget;
          setRejectUserTarget(null);
          void act(
            `reject-${target.id}`,
            () => api(`/admin/users/${target.id}/reject`, { method: "POST" }),
            `Rejected ${target.full_name}`,
          );
        }}
      />

      {/* Confirm Suspend Active User (P-041) */}
      <ConfirmDialog
        open={suspendTarget !== null}
        title="Suspend account?"
        description={
          suspendTarget
            ? `Suspend ${suspendTarget.full_name} (${suspendTarget.email})? All active sessions will be revoked immediately.`
            : ""
        }
        confirmLabel="Suspend account"
        destructive
        onCancel={() => setSuspendTarget(null)}
        onConfirm={() => {
          if (!suspendTarget) return;
          const target = suspendTarget;
          setSuspendTarget(null);
          void act(
            `suspend-${target.id}`,
            () => api(`/admin/users/${target.id}/suspend`, { method: "POST" }),
            `Suspended ${target.full_name}`,
          );
        }}
      />

      {/* Confirm Re-index All Corpus Documents (P-010, P-016) */}
      <ConfirmDialog
        open={reindexConfirmOpen}
        title="Re-index all active documents?"
        description="This queues every active document in the archive for fresh chunking and embedding in the background. Active search stays available while jobs process."
        confirmLabel="Queue re-index"
        onCancel={() => setReindexConfirmOpen(false)}
        onConfirm={() => {
          setReindexConfirmOpen(false);
          void act(
            "reindex-all",
            () => api("/admin/reindex-all", { method: "POST" }),
            "Queued all active documents for re-indexing",
          );
        }}
      />
    </main>
  );
}

function Stat({
  label,
  value,
  highlight = false,
  alert = false,
}: {
  label: string;
  value: number;
  highlight?: boolean;
  alert?: boolean;
}) {
  return (
    <SpotlightCard className="rounded-2xl p-3.5">
      <p className="text-[11px] text-[var(--muted)]">{label}</p>
      <p
        className={`mt-1 font-mono text-xl font-bold tabular-nums ${
          alert && value > 0
            ? "text-rose-600 dark:text-rose-400"
            : highlight && value > 0
              ? "text-[var(--accent)]"
              : ""
        }`}
      >
        <AnimatedNumber value={value} />
      </p>
    </SpotlightCard>
  );
}

function Empty({ text }: { text: string }) {
  return (
    <div className="card-sheet rounded-2xl border-dashed p-10 text-center text-xs text-[var(--muted)]">
      {text}
    </div>
  );
}

function when(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
