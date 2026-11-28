"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertCircle,
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  Clock,
  Eye,
  EyeOff,
  Lock,
  Mail,
  Sparkles,
  User as UserIcon,
} from "lucide-react";

import { AuroraBackdrop, SpotlightCard } from "@/components/ui/motion";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import { ApiError, api, setAuthToken } from "@/lib/api";
import type { TokenResponse } from "@/lib/types";

const FIELD =
  "w-full rounded-xl border border-[var(--border)] bg-[var(--panel)] px-3.5 py-2.5 text-sm text-[var(--foreground)] outline-none transition placeholder:text-[var(--muted)]/60 focus:border-[var(--accent-bright)] focus:ring-2 focus:ring-[var(--accent)]/20";

const SHOW_DEMO_ACCOUNTS =
  process.env.NODE_ENV === "development" &&
  process.env.NEXT_PUBLIC_DEMO_MODE !== "false";

const DEMO_ACCOUNTS = SHOW_DEMO_ACCOUNTS
  ? [
      {
        label: "Admin",
        role: "ADMIN",
        dot: "bg-[var(--gold)]",
        email: "admin@university.edu",
        password: "Admin@12345",
      },
      {
        label: "Teacher",
        role: "TEACHER",
        dot: "bg-[var(--accent-bright)]",
        email: "teacher@university.edu",
        password: "Teacher@12345",
      },
      {
        label: "Staff",
        role: "STAFF",
        dot: "bg-[var(--rose)]",
        email: "staff@university.edu",
        password: "Staff@12345",
      },
      {
        label: "Student",
        role: "STUDENT",
        dot: "bg-[var(--accent)]",
        email: "student1@university.edu",
        password: "Student@12345",
      },
    ]
  : [];

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [universityId, setUniversityId] = useState("");
  const [role, setRole] = useState("STUDENT");
  const [batchSession, setBatchSession] = useState("");
  const [semester, setSemester] = useState("");
  const [designation, setDesignation] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pendingNotice, setPendingNotice] = useState<string | null>(null);
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [busy, setBusy] = useState(false);

  async function loginWith(rawEmail: string, rawPassword: string) {
    setError(null);
    setPendingNotice(null);
    setBusy(true);
    try {
      const result = await api<TokenResponse>("/auth/login", {
        method: "POST",
        body: { email: rawEmail.trim(), password: rawPassword },
      });
      if (result.user.status === "PENDING") {
        setAuthToken(null);
        setPendingNotice(
          `Welcome, ${result.user.full_name}. Your ${result.user.role.toLowerCase()} account is awaiting administrator approval. Once approved, sign in again—access activates immediately.`,
        );
        return;
      }
      setAuthToken(result.access_token);
      router.push("/dashboard");
      router.refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fd = new FormData(event.currentTarget);
    const submittedEmail = String(fd.get("email") ?? email).trim();
    const submittedPassword = String(fd.get("password") ?? password);
    if (submittedEmail !== email) setEmail(submittedEmail);
    if (submittedPassword !== password) setPassword(submittedPassword);

    if (mode === "login") {
      await loginWith(submittedEmail, submittedPassword);
      return;
    }

    const submittedConfirm = String(fd.get("confirm-password") ?? confirmPassword);
    if (submittedPassword !== submittedConfirm) {
      setError("Passwords do not match. Please re-enter the same password.");
      return;
    }

    setError(null);
    setPendingNotice(null);
    setBusy(true);
    try {
      const isStudent = role === "STUDENT";
      const result = await api<TokenResponse>("/auth/register", {
        method: "POST",
        body: {
          email: submittedEmail,
          password: submittedPassword,
          full_name: fullName,
          university_id: universityId,
          role,
          batch_session: isStudent ? batchSession.trim() || null : null,
          current_semester: isStudent && semester ? Number(semester) : null,
          designation: !isStudent ? designation.trim() || null : null,
        },
      });
      if (result.user.status === "PENDING") {
        setAuthToken(null);
        setPendingNotice(
          `Account created for ${result.user.full_name}. Teacher and staff accounts require administrator verification before uploading official documents.`,
        );
        return;
      }
      setAuthToken(result.access_token);
      router.push("/dashboard");
      router.refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  function signInDemo(account: (typeof DEMO_ACCOUNTS)[number]) {
    setMode("login");
    setEmail(account.email);
    setPassword(account.password);
    void loginWith(account.email, account.password);
  }

  return (
    <main className="relative grid min-h-dvh lg:grid-cols-[1.05fr_1fr]">
      <AuroraBackdrop subtle />

      {/* Left Vampire Noir + Rose Gold Editorial Panel */}
      <aside className="hero-noir-panel relative hidden flex-col justify-between overflow-hidden border-r border-[var(--border)] p-12 text-[#FFF1F3] lg:flex">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 opacity-15"
          style={{
            backgroundImage:
              "radial-gradient(rgba(214,170,101,0.45) 1px, transparent 1px)",
            backgroundSize: "28px 28px",
          }}
        />

        <Link
          href="/"
          className="relative z-10 inline-flex items-center gap-2.5 text-sm font-semibold text-[#FFF1F3] transition hover:text-[#D6A0A9]"
        >
          <span className="btn-primary grid size-9 place-items-center rounded-xl text-white">
            <BookOpen className="size-4" />
          </span>
          <span className="font-display text-lg tracking-tight">
            UnVerse<span className="text-[#E3264D]">.</span>
          </span>
        </Link>

        <motion.div
          initial={{ opacity: 0, y: 14 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.45, ease: [0.16, 1, 0.3, 1] }}
          className="relative z-10 max-w-md space-y-6"
        >
          <span className="inline-flex items-center gap-2 rounded-full border border-[#47202D] bg-[#24131B] px-3 py-1 font-mono text-[10px] tracking-widest text-[#D6AA65] uppercase">
            <Sparkles className="size-3" />
            Institutional Knowledge Studio
          </span>

          <h2 className="font-display text-5xl leading-[1.06] font-medium">
            One verified archive for every{" "}
            <span className="italic text-[#E3264D]">notice, syllabus,</span>{" "}
            and study note.
          </h2>

          <p className="text-sm leading-relaxed text-[#B9A7AD]">
            Chat naturally in Bengali, English, or Banglish and open the cited PDF
            page in a split drawer. Faculty publish official records while students
            share reviewed study notes by subject.
          </p>

          <div className="space-y-2.5 pt-1 text-xs text-[#FFF1F3]/90">
            {[
              "TokenHarbor selectable models: DeepSeek Flash Free, 1017 & GPT-6 Luna",
              "PDF, DOCX, PPTX, XLSX, scanned Bijoy & mobile noticeboard photos",
              "Subject-tagged Study Hub notes with Teacher/Admin approval workflow",
            ].map((item) => (
              <div
                key={item}
                className="flex items-center gap-2.5 rounded-xl border border-[#47202D] bg-[#24131B]/85 px-3.5 py-2.5"
              >
                <CheckCircle2 className="size-4 shrink-0 text-[#D6AA65]" />
                <span>{item}</span>
              </div>
            ))}
          </div>
        </motion.div>

        <p className="font-bn relative z-10 text-xs text-[#D6A0A9]/80">
          বাংলা · English · Banglish — বিশ্ববিদ্যালয়ের অফিসিয়াল জ্ঞানভান্ডার
        </p>
      </aside>

      {/* Right Auth Column */}
      <section className="relative flex flex-col justify-center px-6 py-10 sm:px-12">
        <div className="absolute top-5 right-5">
          <ThemeToggle />
        </div>

        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.45, ease: [0.16, 1, 0.3, 1] }}
          className="mx-auto w-full max-w-md space-y-6"
        >
          <div className="space-y-2">
            <Link
              href="/"
              className="inline-flex items-center gap-1.5 text-xs text-[var(--muted)] transition hover:text-[var(--foreground)]"
            >
              <ArrowLeft className="size-3.5" />
              Back to UniVerse
            </Link>
            <h1 className="font-display text-4xl tracking-tight">
              {mode === "login" ? "Welcome back" : "Create your account"}
            </h1>
            <p className="text-xs text-[var(--muted)]">
              {mode === "login"
                ? "Sign in with your university email to access chat and the library."
                : "Students activate immediately; teacher and staff accounts verify via admin."}
            </p>
          </div>

          <div className="card-sheet space-y-5 rounded-3xl p-6">
            {/* Animated Mode Toggle */}
            <div className="grid grid-cols-2 rounded-xl border bg-[var(--wash)]/75 p-1">
              {(["login", "register"] as const).map((tab) => {
                const active = mode === tab;
                return (
                  <button
                    key={tab}
                    type="button"
                    onClick={() => {
                      setMode(tab);
                      setConfirmPassword("");
                      setShowConfirmPassword(false);
                      setError(null);
                      setPendingNotice(null);
                    }}
                    className={`relative rounded-lg py-2 text-xs font-semibold transition ${
                      active
                        ? "text-[var(--foreground)]"
                        : "text-[var(--muted)] hover:text-[var(--foreground)]"
                    }`}
                  >
                    {active ? (
                      <motion.span
                        layoutId="auth-mode-pill"
                        transition={{ type: "spring", stiffness: 500, damping: 36 }}
                        className="absolute inset-0 rounded-lg bg-[var(--surface)] shadow-sm"
                      />
                    ) : null}
                    <span className="relative z-10">
                      {tab === "login" ? "Sign in" : "Register"}
                    </span>
                  </button>
                );
              })}
            </div>

            <AnimatePresence mode="wait">
              {pendingNotice ? (
                <motion.div
                  key="pending"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -6 }}
                  className="rounded-2xl border border-[var(--accent)]/25 bg-[var(--accent-soft)] p-5"
                >
                  <div className="flex items-start gap-3">
                    <Clock className="mt-0.5 size-5 shrink-0 text-[var(--accent)]" />
                    <div className="space-y-1.5">
                      <h2 className="text-sm font-semibold text-[var(--accent)]">
                        Awaiting Administrator Approval
                      </h2>
                      <p className="text-xs leading-relaxed text-[var(--foreground)]/80">
                        {pendingNotice}
                      </p>
                      <button
                        type="button"
                        onClick={() => {
                          setPendingNotice(null);
                          setMode("login");
                        }}
                        className="mt-2 inline-block text-xs font-medium text-[var(--accent)] underline underline-offset-2"
                      >
                        Return to sign in
                      </button>
                    </div>
                  </div>
                </motion.div>
              ) : (
                <motion.form
                  key={mode}
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -6 }}
                  transition={{ duration: 0.18 }}
                  onSubmit={submit}
                  className="space-y-4"
                >
                  {mode === "register" && (
                    <>
                      <div className="grid gap-3 sm:grid-cols-2">
                        <Field label="Full name" icon={<UserIcon className="size-3.5" />}>
                          <input
                            required
                            minLength={2}
                            value={fullName}
                            onChange={(e) => setFullName(e.target.value)}
                            className={FIELD}
                            placeholder={
                              role === "TEACHER"
                                ? "Mr. Karim"
                                : role === "STAFF"
                                  ? "Mr. Abrar"
                                  : "Nusrat Jahan"
                            }
                          />
                        </Field>
                        <Field
                          label={role === "STUDENT" ? "University ID" : "Employee / University ID"}
                        >
                          <input
                            required
                            minLength={2}
                            value={universityId}
                            onChange={(e) => setUniversityId(e.target.value)}
                            className={FIELD}
                            placeholder={
                              role === "TEACHER"
                                ? "EMP-1003"
                                : role === "STAFF"
                                  ? "EMP-2002"
                                  : "CSE-2023-014"
                            }
                          />
                        </Field>
                      </div>

                      {role === "STUDENT" ? (
                        <div className="grid gap-3 sm:grid-cols-3">
                          <Field label="Role">
                            <select
                              value={role}
                              onChange={(e) => {
                                const next = e.target.value;
                                setRole(next);
                                if (next !== "STUDENT") {
                                  setBatchSession("");
                                  setSemester("");
                                }
                              }}
                              className={FIELD}
                            >
                              <option value="STUDENT">Student</option>
                              <option value="TEACHER">Teacher</option>
                              <option value="STAFF">Staff</option>
                            </select>
                          </Field>
                          <Field label="Batch">
                            <input
                              value={batchSession}
                              onChange={(e) => setBatchSession(e.target.value)}
                              className={FIELD}
                              placeholder="2023-24"
                            />
                          </Field>
                          <Field label="Semester">
                            <input
                              value={semester}
                              onChange={(e) =>
                                setSemester(e.target.value.replace(/\D/g, ""))
                              }
                              inputMode="numeric"
                              maxLength={2}
                              className={FIELD}
                              placeholder="5"
                            />
                          </Field>
                        </div>
                      ) : (
                        <div className="grid gap-3 sm:grid-cols-2">
                          <Field label="Role">
                            <select
                              value={role}
                              onChange={(e) => {
                                const next = e.target.value;
                                setRole(next);
                                if (next === "STUDENT") {
                                  setDesignation("");
                                }
                              }}
                              className={FIELD}
                            >
                              <option value="STUDENT">Student</option>
                              <option value="TEACHER">Teacher</option>
                              <option value="STAFF">Staff</option>
                            </select>
                          </Field>
                          <Field label="Designation (optional)">
                            <input
                              value={designation}
                              onChange={(e) => setDesignation(e.target.value)}
                              maxLength={120}
                              className={FIELD}
                              placeholder={
                                role === "TEACHER"
                                  ? "Assistant Professor"
                                  : "Administrative Officer"
                              }
                            />
                          </Field>
                        </div>
                      )}
                    </>
                  )}

                  <Field label="University email" icon={<Mail className="size-3.5" />}>
                    <input
                      name="email"
                      required
                      type="email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      className={FIELD}
                      placeholder={
                        mode === "register" && role === "TEACHER"
                          ? "teacher@university.edu"
                          : mode === "register" && role === "STAFF"
                            ? "staff@university.edu"
                            : "student1@university.edu"
                      }
                      autoComplete="email"
                    />
                  </Field>

                  <Field label="Password" icon={<Lock className="size-3.5" />}>
                    <div className="relative">
                      <input
                        name="password"
                        required
                        type={showPassword ? "text" : "password"}
                        minLength={8}
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        className={`${FIELD} pr-10`}
                        placeholder="••••••••"
                        autoComplete={
                          mode === "login" ? "current-password" : "new-password"
                        }
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((prev) => !prev)}
                        aria-label={showPassword ? "Hide password" : "Show password"}
                        className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded-md p-1 text-[var(--muted)] transition hover:bg-[var(--wash)] hover:text-[var(--foreground)]"
                      >
                        {showPassword ? (
                          <EyeOff className="size-4" />
                        ) : (
                          <Eye className="size-4" />
                        )}
                      </button>
                    </div>
                    {password !== password.trim() ? (
                      <span className="block text-[11px] text-[var(--ochre)]">
                        Heads up: the password box contains a leading or trailing space.
                      </span>
                    ) : null}
                  </Field>

                  {mode === "register" && (
                    <Field label="Re-enter password" icon={<Lock className="size-3.5" />}>
                      <div className="relative">
                        <input
                          name="confirm-password"
                          required
                          type={showConfirmPassword ? "text" : "password"}
                          minLength={8}
                          value={confirmPassword}
                          onChange={(e) => setConfirmPassword(e.target.value)}
                          className={`${FIELD} pr-10 ${
                            confirmPassword.length > 0 && confirmPassword !== password
                              ? "border-[var(--accent-bright)]"
                              : ""
                          }`}
                          placeholder="Re-enter your password"
                          autoComplete="new-password"
                        />
                        <button
                          type="button"
                          onClick={() => setShowConfirmPassword((prev) => !prev)}
                          aria-label={
                            showConfirmPassword
                              ? "Hide confirm password"
                              : "Show confirm password"
                          }
                          className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded-md p-1 text-[var(--muted)] transition hover:bg-[var(--wash)] hover:text-[var(--foreground)]"
                        >
                          {showConfirmPassword ? (
                            <EyeOff className="size-4" />
                          ) : (
                            <Eye className="size-4" />
                          )}
                        </button>
                      </div>
                      {confirmPassword.length > 0 && confirmPassword !== password ? (
                        <span className="inline-flex items-center gap-1 text-[11px] text-[var(--accent-bright)]">
                          <AlertCircle className="size-3 shrink-0" />
                          Passwords do not match
                        </span>
                      ) : confirmPassword.length >= 8 && confirmPassword === password ? (
                        <span className="inline-flex items-center gap-1 text-[11px] text-[var(--gold)]">
                          <CheckCircle2 className="size-3 shrink-0" />
                          Passwords match
                        </span>
                      ) : null}
                    </Field>
                  )}

                  {error && (
                    <p className="rounded-xl border border-[var(--ochre)]/30 bg-[var(--ochre-soft)] px-3.5 py-2.5 text-xs text-[var(--ochre)]">
                      {error}
                    </p>
                  )}

                  <button
                    type="submit"
                    disabled={
                      busy ||
                      (mode === "register" &&
                        confirmPassword.length > 0 &&
                        confirmPassword !== password)
                    }
                    className="btn-primary w-full rounded-xl px-4 py-3 text-sm font-semibold disabled:opacity-50"
                  >
                    {busy
                      ? mode === "login"
                        ? "Signing in…"
                        : "Creating account…"
                      : mode === "login"
                        ? "Sign in"
                        : "Create account"}
                  </button>
                </motion.form>
              )}
            </AnimatePresence>
          </div>

          {SHOW_DEMO_ACCOUNTS && mode === "login" ? (
            <SpotlightCard className="rounded-2xl p-4">
              <div className="flex items-center justify-between gap-2">
                <h2 className="font-mono text-[10px] font-semibold tracking-wider text-[var(--muted)] uppercase">
                  Local Demo Accounts
                </h2>
                <span className="text-[10px] text-[var(--muted)]">
                  One-click sign in
                </span>
              </div>
              <div className="mt-2.5 grid grid-cols-2 gap-2">
                {DEMO_ACCOUNTS.map((account) => (
                  <button
                    key={account.email}
                    type="button"
                    disabled={busy}
                    onClick={() => signInDemo(account)}
                    className="group rounded-xl border bg-[var(--background)]/75 px-3 py-2 text-left text-xs transition hover:-translate-y-0.5 hover:border-[var(--accent)]/50 hover:bg-[var(--surface)] disabled:opacity-50"
                  >
                    <span className="flex items-center gap-1.5 font-semibold">
                      <span className={`size-2 rounded-full ${account.dot}`} />
                      {account.label}
                    </span>
                    <span className="mt-0.5 block truncate font-mono text-[10px] text-[var(--muted)]">
                      {account.email}
                    </span>
                    <span className="block truncate font-mono text-[10px] text-[var(--accent)]">
                      {account.password}
                    </span>
                  </button>
                ))}
              </div>
            </SpotlightCard>
          ) : null}
        </motion.div>
      </section>
    </main>
  );
}

function Field({
  label,
  icon,
  children,
}: {
  label: string;
  icon?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <label className="block space-y-1.5">
      <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--foreground)]/85">
        {icon ? <span className="text-[var(--muted)]">{icon}</span> : null}
        {label}
      </span>
      {children}
    </label>
  );
}
