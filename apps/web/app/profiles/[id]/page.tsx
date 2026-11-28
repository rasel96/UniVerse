"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
  BellPlus,
  BellRing,
  BookOpen,
  Building2,
  Clock,
  ExternalLink,
  FileText,
  GraduationCap,
  Mail,
  MessageCircle,
  Pencil,
  Search,
  Shield,
  Sparkles,
  UserCheck,
} from "lucide-react";

import { EditProfileDialog } from "@/app/dashboard/edit-profile-dialog";
import { AuroraBackdrop, FadeRise, SpotlightCard } from "@/components/ui/motion";
import { CampusHeaderActions } from "@/components/ui/notification-bell";
import { useToast } from "@/components/ui/providers";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import {
  ApiError,
  api,
  documentFileUrl,
  formatBytes,
  formatDocumentKind,
} from "@/lib/api";
import type {
  AvailabilityStatus,
  DirectoryProfileDetail,
  DMConversation,
  DocumentKind,
  FollowStatus,
  User,
} from "@/lib/types";

function initials(name: string): string {
  return name
    .replace(/^(Dr\.|Mr\.|Ms\.|Mrs\.|Md\.|Prof\.)\s+/i, "")
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? "")
    .join("");
}

function AvailabilityPill({ status }: { status: AvailabilityStatus }) {
  const map: Record<AvailabilityStatus, { dot: string; label: string; cls: string }> = {
    AVAILABLE: {
      dot: "bg-[var(--gold)]",
      label: "Available Now",
      cls: "border-[var(--gold)]/35 bg-[var(--gold-soft)] text-[var(--gold)]",
    },
    BUSY: {
      dot: "bg-[var(--accent-bright)]",
      label: "Currently Busy",
      cls: "border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--rose)]",
    },
    AWAY: {
      dot: "bg-[var(--muted)]",
      label: "Away",
      cls: "border-[var(--border)] bg-[var(--panel)] text-[var(--muted)]",
    },
  };
  const cfg = map[status] ?? map.AVAILABLE;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${cfg.cls}`}
    >
      <span className={`size-2 rounded-full ${cfg.dot}`} />
      {cfg.label}
    </span>
  );
}

export default function ProfileDetailPage() {
  const params = useParams<{ id: string }>();
  const profileId = params?.id ?? "";
  const router = useRouter();
  const toast = useToast();

  const [me, setMe] = useState<User | null>(null);
  const [detail, setDetail] = useState<DirectoryProfileDetail | null>(null);
  const [kindFilter, setKindFilter] = useState<"" | DocumentKind>("");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyFollow, setBusyFollow] = useState(false);
  const [busyMsg, setBusyMsg] = useState(false);
  const [editOpen, setEditOpen] = useState(false);

  const load = useCallback(async () => {
    if (!profileId) return;
    setError(null);
    try {
      const user = await api<User>("/auth/me");
      setMe(user);
      const qs = new URLSearchParams();
      if (kindFilter) qs.set("document_kind", kindFilter);
      if (query.trim()) qs.set("q", query.trim());
      const data = await api<DirectoryProfileDetail>(
        `/directory/${profileId}${qs.toString() ? `?${qs.toString()}` : ""}`,
      );
      setDetail(data);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setError(err instanceof ApiError ? err.detail : "Could not load profile");
    } finally {
      setLoading(false);
    }
  }, [kindFilter, profileId, query, router]);

  useEffect(() => {
    const t = setTimeout(() => void load(), query ? 200 : 0);
    return () => clearTimeout(t);
  }, [load, query]);

  async function toggleFollow() {
    if (!detail) return;
    setBusyFollow(true);
    try {
      const method = detail.profile.is_following ? "DELETE" : "POST";
      const res = await api<FollowStatus>(`/directory/${detail.profile.id}/follow`, {
        method,
      });
      setDetail((prev) =>
        prev
          ? {
              ...prev,
              profile: {
                ...prev.profile,
                is_following: res.is_following,
                follower_count: res.follower_count,
              },
            }
          : prev,
      );
      toast.success(
        res.is_following
          ? `Following ${detail.profile.full_name}`
          : `Unfollowed ${detail.profile.full_name}`,
        res.is_following
          ? "We'll alert you whenever they upload a new notice or study material."
          : undefined,
      );
    } catch (err) {
      toast.error(
        "Action failed",
        err instanceof ApiError ? err.detail : "Could not update follow",
      );
    } finally {
      setBusyFollow(false);
    }
  }

  async function openDirectMessage() {
    if (!detail) return;
    setBusyMsg(true);
    try {
      const conv = await api<DMConversation>("/messages/conversations", {
        method: "POST",
        body: { recipient_id: detail.profile.id },
      });
      router.push(`/messages?c=${conv.id}`);
    } catch (err) {
      toast.error(
        "Could not start chat",
        err instanceof ApiError ? err.detail : "Please try again",
      );
    } finally {
      setBusyMsg(false);
    }
  }

  const kindTabs = useMemo(() => {
    if (!detail) return [];
    return Object.entries(detail.kind_counts).sort((a, b) => b[1] - a[1]);
  }, [detail]);

  if (loading) {
    return (
      <main className="mx-auto max-w-6xl px-5 py-12">
        <div className="space-y-4 animate-pulse">
          <div className="h-44 rounded-3xl bg-[var(--wash)]" />
          <div className="h-64 rounded-3xl bg-[var(--wash)]/70" />
        </div>
      </main>
    );
  }

  if (error || !detail) {
    return (
      <main className="mx-auto max-w-md px-5 py-16">
        <div className="card-sheet rounded-3xl p-6 text-center">
          <h1 className="text-base font-semibold">Profile unavailable</h1>
          <p className="mt-2 text-xs text-[var(--muted)]">{error ?? "Not found"}</p>
          <Link
            href="/directory"
            className="mt-4 inline-flex items-center gap-1.5 text-xs font-medium text-[var(--accent)] underline"
          >
            <ArrowLeft className="size-3.5" />
            Back to Faculty &amp; Staff Directory
          </Link>
        </div>
      </main>
    );
  }

  const { profile, documents } = detail;
  const isSelf = me?.id === profile.id;
  const roleGradient =
    profile.role === "TEACHER"
      ? "from-[#B51232] to-[#6E0D22]"
      : profile.role === "STAFF"
        ? "from-[#5E1A30] to-[#321B27]"
        : "from-[#8F5F1E] to-[#B51232]";

  return (
    <main className="relative mx-auto min-h-dvh max-w-6xl px-5 py-8 sm:px-8">
      <AuroraBackdrop subtle />

      {/* Top Breadcrumb Bar */}
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-xs">
          <Link
            href="/directory"
            className="inline-flex items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-1.5 font-medium transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)]"
          >
            <ArrowLeft className="size-3.5 text-[var(--accent)]" />
            Directory
          </Link>
          <Link
            href="/chat"
            className="hidden items-center gap-1 font-bold text-[var(--accent)] sm:inline-flex"
          >
            <BookOpen className="size-3.5" />
            UniVerse
          </Link>
        </div>

        <div className="flex items-center gap-2">
          <CampusHeaderActions showDirectory={false} showMessages />
          <ThemeToggle />
        </div>
      </div>

      {/* Hero Profile Card */}
      <FadeRise>
        <section className="card-sheet rounded-3xl p-6 sm:p-8">
          <div className="flex flex-wrap items-start justify-between gap-6">
            <div className="flex min-w-0 flex-1 items-start gap-4 sm:gap-5">
              <div
                className={`grid size-16 shrink-0 place-items-center rounded-2xl bg-gradient-to-br ${roleGradient} font-display text-2xl font-bold text-white shadow-lg sm:size-20 sm:text-3xl`}
              >
                {initials(profile.full_name)}
              </div>

              <div className="min-w-0 flex-1 space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="inline-flex items-center gap-1 rounded-full border border-[var(--accent)]/25 bg-[var(--accent-soft)] px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase text-[var(--accent)]">
                    {profile.role === "TEACHER" ? (
                      <GraduationCap className="size-3" />
                    ) : profile.role === "STAFF" ? (
                      <Building2 className="size-3" />
                    ) : (
                      <Shield className="size-3" />
                    )}
                    {profile.role}
                  </span>
                  {profile.department_code ? (
                    <span className="rounded-full border bg-[var(--background)] px-2.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--muted)]">
                      {profile.department_code}
                      {profile.department_name ? ` · ${profile.department_name}` : ""}
                    </span>
                  ) : null}
                  <AvailabilityPill status={profile.availability_status} />
                </div>

                <h1 className="font-display text-3xl tracking-tight sm:text-4xl">
                  {profile.full_name}
                </h1>

                {profile.designation ? (
                  <p className="text-sm font-medium text-[var(--muted)]">
                    {profile.designation}
                  </p>
                ) : null}

                {profile.bio ? (
                  <p className="max-w-2xl text-xs leading-relaxed text-[var(--muted)]">
                    {profile.bio}
                  </p>
                ) : null}

                <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 pt-1 text-xs text-[var(--muted)]">
                  {profile.office_room ? (
                    <span className="inline-flex items-center gap-1.5">
                      <Building2 className="size-3.5 text-[var(--accent)]" />
                      {profile.office_room}
                    </span>
                  ) : null}
                  {profile.consultation_hours ? (
                    <span className="inline-flex items-center gap-1.5">
                      <Clock className="size-3.5 text-[var(--accent)]" />
                      {profile.consultation_hours}
                    </span>
                  ) : null}
                  <span className="inline-flex items-center gap-1.5 font-mono text-[11px]">
                    <Mail className="size-3.5 text-[var(--accent)]" />
                    {profile.email}
                  </span>
                </div>

                {profile.courses_taught.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5 pt-2">
                    <span className="font-mono text-[10px] uppercase text-[var(--muted)]">
                      Courses:
                    </span>
                    {profile.courses_taught.map((course) => (
                      <span
                        key={course}
                        className="rounded-lg border border-[var(--accent)]/25 bg-[var(--accent-soft)]/70 px-2 py-0.5 font-mono text-[11px] font-semibold text-[var(--accent)]"
                      >
                        {course}
                      </span>
                    ))}
                  </div>
                ) : null}
              </div>
            </div>

            {/* Action Cluster */}
            <div className="flex w-full flex-col gap-2 sm:w-auto sm:min-w-[13rem]">
              {!isSelf ? (
                <button
                  type="button"
                  disabled={busyMsg}
                  onClick={() => void openDirectMessage()}
                  className="btn-primary inline-flex items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-xs font-semibold disabled:opacity-50"
                >
                  <MessageCircle className="size-4" />
                  Message {profile.full_name.split(" ").slice(-1)[0]}
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => setEditOpen(true)}
                  className="btn-primary inline-flex items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-xs font-semibold"
                >
                  <Pencil className="size-3.5" />
                  Edit My Profile
                </button>
              )}

              <Link
                href={`/chat?uploader_id=${profile.id}&uploader_name=${encodeURIComponent(profile.full_name)}`}
                className="inline-flex items-center justify-center gap-2 rounded-xl border bg-[var(--surface)] px-4 py-2.5 text-xs font-semibold transition hover:border-[var(--accent)]/50 hover:bg-[var(--wash)]"
              >
                <Sparkles className="size-3.5 text-[var(--accent)]" />
                Ask AI about their uploads
              </Link>

              {!isSelf ? (
                <button
                  type="button"
                  disabled={busyFollow}
                  onClick={() => void toggleFollow()}
                  className={`inline-flex items-center justify-center gap-2 rounded-xl border px-4 py-2 text-xs font-semibold transition disabled:opacity-50 ${
                    profile.is_following
                      ? "border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "bg-[var(--surface)] text-[var(--muted)] hover:bg-[var(--wash)] hover:text-[var(--foreground)]"
                  }`}
                >
                  {profile.is_following ? (
                    <>
                      <BellRing className="size-3.5" />
                      Following ({profile.follower_count})
                    </>
                  ) : (
                    <>
                      <BellPlus className="size-3.5" />
                      Follow for Alerts ({profile.follower_count})
                    </>
                  )}
                </button>
              ) : null}

              <div className="mt-1 flex items-center justify-center gap-4 font-mono text-[11px] text-[var(--muted)]">
                <span className="inline-flex items-center gap-1">
                  <FileText className="size-3.5" />
                  {profile.document_count} files
                </span>
                <span className="inline-flex items-center gap-1">
                  <UserCheck className="size-3.5" />
                  {profile.follower_count} followers
                </span>
              </div>
            </div>
          </div>
        </section>
      </FadeRise>

      {/* Uploaded Notices, Exam Info & Study Materials */}
      <FadeRise delay={0.07} className="mt-7 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold tracking-tight">
              Uploaded Notices &amp; Study Materials
            </h2>
            <p className="text-xs text-[var(--muted)]">
              Every verified document published by {profile.full_name} — filter by kind or
              search by course code.
            </p>
          </div>

          <div className="relative min-w-[220px] sm:w-72">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-[var(--muted)]" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter their uploads…"
              className="w-full rounded-xl border bg-[var(--surface)] py-2 pr-3 pl-9 text-xs outline-none focus:border-[var(--accent)]"
            />
          </div>
        </div>

        {/* Dynamic Document Kind Pills */}
        {kindTabs.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() => setKindFilter("")}
              className={`rounded-full border px-3 py-1 text-xs font-medium transition ${
                kindFilter === ""
                  ? "border-[var(--accent)] bg-[var(--accent)] text-white"
                  : "bg-[var(--surface)] text-[var(--muted)] hover:bg-[var(--wash)]"
              }`}
            >
              All ({profile.document_count})
            </button>
            {kindTabs.map(([kind, count]) => {
              const active = kindFilter === kind;
              return (
                <button
                  key={kind}
                  type="button"
                  onClick={() => setKindFilter(active ? "" : (kind as DocumentKind))}
                  className={`rounded-full border px-3 py-1 text-xs font-medium transition ${
                    active
                      ? "border-[var(--accent)] bg-[var(--accent)] text-white"
                      : "bg-[var(--surface)] text-[var(--muted)] hover:bg-[var(--wash)]"
                  }`}
                >
                  {formatDocumentKind(kind)} ({count})
                </button>
              );
            })}
          </div>
        ) : null}

        {documents.length === 0 ? (
          <div className="card-sheet rounded-3xl border-dashed p-12 text-center">
            <FileText className="mx-auto size-8 text-[var(--muted)]/40" />
            <p className="mt-2 text-sm font-semibold">No documents uploaded yet</p>
            <p className="mx-auto mt-1 max-w-md text-xs text-[var(--muted)]">
              {isSelf
                ? "Documents you upload from Library & Upload will automatically appear here for students."
                : `Follow ${profile.full_name} or message them directly if you need a specific study material or notice.`}
            </p>
            {!isSelf ? (
              <button
                type="button"
                onClick={() => void openDirectMessage()}
                className="btn-primary mt-4 inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold"
              >
                <MessageCircle className="size-3.5" />
                Request via Direct Message
              </button>
            ) : null}
          </div>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            {documents.map((doc) => (
              <SpotlightCard
                key={doc.id}
                className="flex flex-col justify-between rounded-2xl p-4"
              >
                <div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded-full border border-[var(--accent)]/30 bg-[var(--accent-soft)] px-2 py-0.5 text-[10px] font-semibold text-[var(--accent)]">
                      {formatDocumentKind(doc.document_kind)}
                    </span>
                    {doc.course_code ? (
                      <span className="rounded-md bg-[var(--wash)] px-1.5 py-0.5 font-mono text-[10px] font-semibold">
                        {doc.course_code}
                      </span>
                    ) : null}
                    <span className="font-mono text-[10px] text-[var(--muted)]">
                      {doc.category_name_en ?? doc.category_slug}
                    </span>
                  </div>
                  <h3 className="mt-2 text-sm font-semibold leading-snug">
                    {doc.title_en}
                  </h3>
                  {doc.title_bn ? (
                    <p className="font-bn mt-0.5 text-xs text-[var(--muted)]">
                      {doc.title_bn}
                    </p>
                  ) : null}
                  {doc.tags?.length > 0 ? (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {doc.tags.slice(0, 5).map((tag) => (
                        <span
                          key={tag}
                          className="rounded bg-[var(--wash)]/80 px-1.5 py-0.5 font-mono text-[10px] text-[var(--muted)]"
                        >
                          #{tag}
                        </span>
                      ))}
                    </div>
                  ) : null}
                </div>

                <div className="mt-3.5 flex flex-wrap items-center justify-between gap-2 border-t pt-3 font-mono text-[11px] text-[var(--muted)]">
                  <span>
                    {doc.file_type} · {formatBytes(doc.file_size_bytes)}
                    {doc.effective_from ? ` · eff ${doc.effective_from}` : ""}
                  </span>
                  <a
                    href={documentFileUrl(doc.id, 1)}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 rounded-lg border bg-[var(--surface)] px-2.5 py-1 font-sans text-xs font-medium text-[var(--foreground)] transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)]"
                  >
                    <ExternalLink className="size-3.5 text-[var(--accent)]" />
                    Open
                  </a>
                </div>
              </SpotlightCard>
            ))}
          </div>
        )}
      </FadeRise>

      {me && isSelf ? (
        <EditProfileDialog
          open={editOpen}
          user={me}
          onClose={() => setEditOpen(false)}
          onUpdated={(updated) => {
            setMe(updated);
            void load();
          }}
        />
      ) : null}
    </main>
  );
}
