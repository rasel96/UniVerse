"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { motion } from "motion/react";
import {
  BellPlus,
  BellRing,
  BookOpen,
  Building2,
  Clock,
  FileText,
  GraduationCap,
  LayoutDashboard,
  MessageCircle,
  MessageSquareText,
  Search,
  Shield,
  Sparkles,
  UserCheck,
  Users,
} from "lucide-react";

import { AuroraBackdrop, FadeRise, SpotlightCard } from "@/components/ui/motion";
import { CampusHeaderActions } from "@/components/ui/notification-bell";
import { useToast } from "@/components/ui/providers";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import { ApiError, api } from "@/lib/api";
import type {
  AvailabilityStatus,
  Department,
  DirectoryPerson,
  DMConversation,
  FollowStatus,
  User,
} from "@/lib/types";

type RoleFilter = "ALL" | "TEACHER" | "STAFF" | "ADMIN";

function initials(name: string): string {
  return name
    .replace(/^(Dr\.|Mr\.|Ms\.|Mrs\.|Md\.|Prof\.)\s+/i, "")
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? "")
    .join("");
}

function AvailabilityBadge({ status }: { status: AvailabilityStatus }) {
  const styles: Record<AvailabilityStatus, { dot: string; label: string; cls: string }> = {
    AVAILABLE: {
      dot: "bg-[var(--gold)]",
      label: "Available",
      cls: "border-[var(--gold)]/35 bg-[var(--gold-soft)] text-[var(--gold)]",
    },
    BUSY: {
      dot: "bg-[var(--accent-bright)]",
      label: "Busy",
      cls: "border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--rose)]",
    },
    AWAY: {
      dot: "bg-[var(--muted)]",
      label: "Away",
      cls: "border-[var(--border)] bg-[var(--panel)] text-[var(--muted)]",
    },
  };
  const cfg = styles[status] ?? styles.AVAILABLE;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${cfg.cls}`}
    >
      <span className={`size-1.5 rounded-full ${cfg.dot}`} />
      {cfg.label}
    </span>
  );
}

export default function DirectoryPage() {
  const router = useRouter();
  const toast = useToast();

  const [user, setUser] = useState<User | null>(null);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [people, setPeople] = useState<DirectoryPerson[]>([]);
  const [loading, setLoading] = useState(true);
  const [roleFilter, setRoleFilter] = useState<RoleFilter>("ALL");
  const [departmentId, setDepartmentId] = useState("");
  const [query, setQuery] = useState("");
  const [busyFollowId, setBusyFollowId] = useState<string | null>(null);
  const [busyMessageId, setBusyMessageId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const me = await api<User>("/auth/me");
      setUser(me);
      const params = new URLSearchParams();
      if (roleFilter !== "ALL") params.set("role", roleFilter);
      if (departmentId) params.set("department_id", departmentId);
      if (query.trim()) params.set("q", query.trim());

      const [depts, rows] = await Promise.all([
        api<Department[]>("/departments").catch(() => []),
        api<DirectoryPerson[]>(`/directory?${params.toString()}`),
      ]);
      setDepartments(depts);
      setPeople(rows);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      toast.error(
        "Could not load directory",
        err instanceof ApiError ? err.detail : "Please try again",
      );
    } finally {
      setLoading(false);
    }
  }, [departmentId, query, roleFilter, router, toast]);

  useEffect(() => {
    const t = setTimeout(() => void load(), query ? 200 : 0);
    return () => clearTimeout(t);
  }, [load, query]);

  async function toggleFollow(person: DirectoryPerson) {
    setBusyFollowId(person.id);
    try {
      const method = person.is_following ? "DELETE" : "POST";
      const res = await api<FollowStatus>(`/directory/${person.id}/follow`, { method });
      setPeople((prev) =>
        prev.map((p) =>
          p.id === person.id
            ? { ...p, is_following: res.is_following, follower_count: res.follower_count }
            : p,
        ),
      );
      toast.success(
        res.is_following ? `Following ${person.full_name}` : `Unfollowed ${person.full_name}`,
        res.is_following
          ? "You'll get notified whenever they upload new notices or study materials."
          : undefined,
      );
    } catch (err) {
      toast.error(
        "Action failed",
        err instanceof ApiError ? err.detail : "Could not update follow status",
      );
    } finally {
      setBusyFollowId(null);
    }
  }

  async function startMessage(person: DirectoryPerson) {
    setBusyMessageId(person.id);
    try {
      const conv = await api<DMConversation>("/messages/conversations", {
        method: "POST",
        body: { recipient_id: person.id },
      });
      router.push(`/messages?c=${conv.id}`);
    } catch (err) {
      toast.error(
        "Cannot start conversation",
        err instanceof ApiError ? err.detail : "Please try again",
      );
    } finally {
      setBusyMessageId(null);
    }
  }

  const counts = useMemo(() => {
    return {
      teachers: people.filter((p) => p.role === "TEACHER").length,
      staff: people.filter((p) => p.role === "STAFF").length,
      admins: people.filter((p) => p.role === "ADMIN").length,
    };
  }, [people]);

  return (
    <main className="relative mx-auto min-h-dvh max-w-7xl px-5 py-8 sm:px-8">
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
                Faculty &amp; Staff Directory
              </span>
            </div>
            <h1 className="font-display text-4xl tracking-tight">
              Teachers, Staff &amp; Offices
            </h1>
            <p className="max-w-2xl text-xs leading-relaxed text-[var(--muted)]">
              Open any teacher or staff profile to browse every notice, exam schedule, and
              study material they&apos;ve uploaded, ask the AI strictly about their files,
              follow for instant upload alerts, or send them a direct message.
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
            {user?.role === "ADMIN" ? (
              <Link
                href="/admin"
                className="inline-flex items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs font-medium transition hover:border-[var(--ochre)]/40 hover:bg-[var(--wash)]"
              >
                <Shield className="size-3.5 text-[var(--ochre)]" />
                Admin
              </Link>
            ) : null}
            <CampusHeaderActions showDirectory={false} showMessages />
            <ThemeToggle />
          </div>
        </header>
      </FadeRise>

      {/* Filter Bar */}
      <FadeRise
        delay={0.05}
        className="mt-6 flex flex-wrap items-center justify-between gap-3"
      >
        <div className="inline-flex items-center gap-1 rounded-2xl border bg-[var(--wash)]/70 p-1">
          {(
            [
              ["ALL", "All People"],
              ["TEACHER", "Teachers"],
              ["STAFF", "Staff & Offices"],
              ["ADMIN", "Super Admin"],
            ] as const
          ).map(([key, label]) => {
            const active = roleFilter === key;
            return (
              <button
                key={key}
                type="button"
                onClick={() => setRoleFilter(key)}
                className={`relative rounded-xl px-3.5 py-1.5 text-xs font-semibold transition ${
                  active
                    ? "text-white"
                    : "text-[var(--muted)] hover:text-[var(--foreground)]"
                }`}
              >
                {active ? (
                  <motion.span
                    layoutId="directory-role-pill"
                    transition={{ type: "spring", stiffness: 520, damping: 36 }}
                    className="btn-primary absolute inset-0 rounded-xl"
                  />
                ) : null}
                <span className="relative z-10">{label}</span>
              </button>
            );
          })}
        </div>

        <div className="flex flex-1 flex-wrap items-center justify-end gap-2">
          <div className="relative min-w-[220px] flex-1 sm:max-w-xs">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-[var(--muted)]" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search Mr. Karim, Mr. Abrar, CSE-301…"
              className="w-full rounded-xl border bg-[var(--surface)] py-2 pr-3 pl-9 text-xs outline-none focus:border-[var(--accent)]"
            />
          </div>
          <select
            value={departmentId}
            onChange={(e) => setDepartmentId(e.target.value)}
            aria-label="Filter by department"
            className="rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs outline-none focus:border-[var(--accent)]"
          >
            <option value="">All departments &amp; offices</option>
            {departments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.code} — {d.name_en}
              </option>
            ))}
          </select>
        </div>
      </FadeRise>

      {/* Cards Grid */}
      {loading ? (
        <div className="mt-7 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {[0, 1, 2, 3, 4, 5].map((i) => (
            <div
              key={i}
              className="h-64 animate-pulse rounded-3xl border bg-[var(--wash)]/70"
            />
          ))}
        </div>
      ) : people.length === 0 ? (
        <div className="card-sheet mt-7 rounded-3xl border-dashed p-14 text-center">
          <Users className="mx-auto size-9 text-[var(--muted)]/40" />
          <p className="mt-3 text-sm font-semibold">No matching faculty or staff found</p>
          <p className="mt-1 text-xs text-[var(--muted)]">
            Try clearing your search or selecting another department.
          </p>
        </div>
      ) : (
        <FadeRise delay={0.08} className="mt-7 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {people.map((person) => {
            const isSelf = user?.id === person.id;
            const roleGradient =
              person.role === "TEACHER"
                ? "from-[#B51232] to-[#6E0D22]"
                : person.role === "STAFF"
                  ? "from-[#5E1A30] to-[#321B27]"
                  : "from-[#8F5F1E] to-[#B51232]";
            return (
              <SpotlightCard
                key={person.id}
                className="flex flex-col justify-between rounded-3xl p-5"
              >
                <div>
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-3">
                      <Link
                        href={`/profiles/${person.id}`}
                        className={`grid size-12 shrink-0 place-items-center rounded-2xl bg-gradient-to-br ${roleGradient} font-display text-lg font-bold text-white shadow-md transition hover:scale-105`}
                      >
                        {initials(person.full_name)}
                      </Link>
                      <div className="min-w-0">
                        <Link
                          href={`/profiles/${person.id}`}
                          className="block truncate text-base font-semibold tracking-tight transition hover:text-[var(--accent)]"
                        >
                          {person.full_name}
                        </Link>
                        <p className="truncate text-xs text-[var(--muted)]">
                          {person.designation ??
                            (person.role === "TEACHER"
                              ? "Faculty Member"
                              : person.role === "STAFF"
                                ? "Administrative Staff"
                                : "Super Administrator")}
                        </p>
                      </div>
                    </div>
                    <AvailabilityBadge status={person.availability_status} />
                  </div>

                  <div className="mt-3.5 flex flex-wrap items-center gap-1.5">
                    <span className="inline-flex items-center gap-1 rounded-full border bg-[var(--background)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--muted)] uppercase">
                      {person.role === "TEACHER" ? (
                        <GraduationCap className="size-3 text-[var(--accent-bright)]" />
                      ) : person.role === "STAFF" ? (
                        <Building2 className="size-3 text-[var(--rose)]" />
                      ) : (
                        <Shield className="size-3 text-[var(--gold)]" />
                      )}
                      {person.role}
                    </span>
                    {person.department_code ? (
                      <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--accent)]">
                        {person.department_code}
                      </span>
                    ) : null}
                    <span className="inline-flex items-center gap-1 rounded-full border bg-[var(--background)] px-2 py-0.5 font-mono text-[10px] text-[var(--muted)]">
                      <FileText className="size-3" />
                      {person.document_count} uploads
                    </span>
                    <span className="inline-flex items-center gap-1 rounded-full border bg-[var(--background)] px-2 py-0.5 font-mono text-[10px] text-[var(--muted)]">
                      <UserCheck className="size-3" />
                      {person.follower_count}
                    </span>
                  </div>

                  {person.bio ? (
                    <p className="mt-3 line-clamp-2 text-xs leading-relaxed text-[var(--muted)]">
                      {person.bio}
                    </p>
                  ) : null}

                  <dl className="mt-3 space-y-1 text-[11px] text-[var(--muted)]">
                    {person.office_room ? (
                      <div className="flex items-center gap-1.5">
                        <Building2 className="size-3.5 shrink-0 text-[var(--accent)]/80" />
                        <span className="truncate">{person.office_room}</span>
                      </div>
                    ) : null}
                    {person.consultation_hours ? (
                      <div className="flex items-center gap-1.5">
                        <Clock className="size-3.5 shrink-0 text-[var(--accent)]/80" />
                        <span className="truncate">{person.consultation_hours}</span>
                      </div>
                    ) : null}
                  </dl>

                  {person.courses_taught.length > 0 ? (
                    <div className="mt-3 flex flex-wrap gap-1">
                      {person.courses_taught.slice(0, 5).map((course) => (
                        <span
                          key={course}
                          className="rounded-md bg-[var(--wash)] px-1.5 py-0.5 font-mono text-[10px] font-semibold"
                        >
                          {course}
                        </span>
                      ))}
                    </div>
                  ) : null}
                </div>

                <div className="mt-5 flex flex-wrap items-center gap-2 border-t pt-3.5">
                  <Link
                    href={`/profiles/${person.id}`}
                    className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs font-semibold transition hover:border-[var(--accent)]/40 hover:bg-[var(--wash)]"
                  >
                    <Sparkles className="size-3.5 text-[var(--accent)]" />
                    View Uploads
                  </Link>

                  {!isSelf ? (
                    <>
                      <button
                        type="button"
                        disabled={busyMessageId === person.id}
                        onClick={() => void startMessage(person)}
                        className="btn-primary inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold disabled:opacity-50"
                      >
                        <MessageCircle className="size-3.5" />
                        Message
                      </button>

                      <button
                        type="button"
                        disabled={busyFollowId === person.id}
                        onClick={() => void toggleFollow(person)}
                        title={
                          person.is_following
                            ? "Unfollow upload notifications"
                            : "Follow for instant alerts when they upload"
                        }
                        className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-2 text-xs font-medium transition disabled:opacity-50 ${
                          person.is_following
                            ? "border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent)]"
                            : "bg-[var(--surface)] text-[var(--muted)] hover:bg-[var(--wash)] hover:text-[var(--foreground)]"
                        }`}
                      >
                        {person.is_following ? (
                          <BellRing className="size-3.5" />
                        ) : (
                          <BellPlus className="size-3.5" />
                        )}
                      </button>
                    </>
                  ) : (
                    <span className="rounded-xl border bg-[var(--wash)]/70 px-3 py-2 font-mono text-[10px] text-[var(--muted)]">
                      Your profile
                    </span>
                  )}
                </div>
              </SpotlightCard>
            );
          })}
        </FadeRise>
      )}

      <footer className="mt-8 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--muted)]">
        <span>
          Showing {people.length} directory profile(s) · {counts.teachers} teachers ·{" "}
          {counts.staff} staff · {counts.admins} admin
        </span>
        <span>Students can directly message any Teacher, Staff member, or Super Admin.</span>
      </footer>
    </main>
  );
}
