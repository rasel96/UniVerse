import Link from "next/link";
import {
  ArrowRight,
  BookOpen,
  CheckCircle2,
  ExternalLink,
  FileText,
  Globe,
  Layers,
  ScanText,
  ShieldCheck,
  Sparkles,
  User,
} from "lucide-react";

import { FadeRise, SpotlightCard } from "@/components/ui/motion";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import { getHealth } from "@/lib/api";

const PILLARS = [
  {
    icon: ShieldCheck,
    iconStyle:
      "border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent-bright)]",
    title: "Page-Cited Truth, Zero Guessing",
    bn: "নির্ভুল তথ্যসূত্র ও সৎ উত্তর",
    body: "Every fee, room number, and deadline carries a clickable badge opening the exact PDF page or photo side-by-side. Missing policies log straight to Knowledge Gaps.",
  },
  {
    icon: ScanText,
    iconStyle:
      "border-[var(--rose)]/30 bg-[var(--rose-soft)] text-[var(--rose)]",
    title: "Universal Bilingual Ingestion",
    bn: "বাংলা ও ইংরেজি ডকুমেন্ট প্রসেসিং",
    body: "Extracts digital PDFs, legacy Bijoy Bengali circulars, noticeboard photos, Word tables, slides, and Excel sheets with automated Vision AI escalation.",
  },
  {
    icon: Sparkles,
    iconStyle:
      "border-[var(--gold)]/35 bg-[var(--gold-soft)] text-[var(--gold)]",
    title: "Selectable TokenHarbor Models",
    bn: "পছন্দমতো এআই মডেল নির্বাচন",
    body: "Switch seamlessly between DeepSeek v4.1 Flash (Free), DeepSeek 1017, and GPT-6 Luna per conversation with natural bilingual follow-ups.",
  },
  {
    icon: Layers,
    iconStyle:
      "border-[var(--border-strong)] bg-[var(--popover)] text-[var(--gold)]",
    title: "Structured Roles & Study Hub",
    bn: "সঠিক শ্রেণিবিন্যাস ও যাচাইকরণ",
    body: "Faculty and staff publish verified official notices while students share subject-tagged lecture notes, lab guides, and past papers through moderator review.",
  },
];

export default async function HomePage() {
  const health = await getHealth();
  const ok = health.status === "ok" && health.database === "up";
  const llmReady = Boolean(health.llm?.available);

  return (
    <main className="hero-noir-ambient relative flex min-h-dvh flex-col overflow-x-clip">
      {/* Subtle architectural crimson accent sweep */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-x-0 top-0 -z-10 h-[34rem]"
        style={{
          background:
            "radial-gradient(circle at 80% 10%, rgba(181, 18, 50, 0.14), transparent 38%), radial-gradient(circle at 18% 82%, rgba(181, 18, 50, 0.08), transparent 42%)",
        }}
      />

      {/* Minimal Vampire Black Navigation Bar (Spec §7) */}
      <header className="sticky top-0 z-30 border-b border-[var(--border)]/80 bg-[var(--background)]/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-6 py-3.5">
          <Link href="/" className="group flex items-center gap-2.5">
            <span className="btn-primary grid size-9 place-items-center rounded-xl text-white">
              <BookOpen className="size-4" />
            </span>
            <span className="font-display text-xl font-semibold tracking-tight text-[var(--foreground)]">
              UnVerse<span className="text-[var(--accent-bright)]">.</span>
            </span>
            <span className="hidden rounded-full border border-[var(--border)] bg-[var(--panel)] px-2.5 py-0.5 font-mono text-[10px] text-[var(--gold)] sm:inline-block">
              v{health.version}
            </span>
          </Link>

          {/* Center Bilingual Studio Pill */}
          <div className="hidden items-center gap-2.5 rounded-full border border-[var(--border)] bg-[var(--panel)] px-4 py-1.5 text-xs lg:inline-flex">
            <Globe className="size-3.5 text-[var(--gold)]" />
            <span className="font-medium text-[var(--foreground)]">
              Bilingual Knowledge Studio
            </span>
            <span className="h-3 w-px bg-[var(--border)]" aria-hidden />
            <span className="font-bn text-[11px] font-medium text-[var(--rose)]">
              বাংলা · English · Banglish
            </span>
          </div>

          <div className="flex items-center gap-2.5">
            <ThemeToggle />
            <Link
              href="/login"
              className="rounded-xl px-3.5 py-2 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--surface-elevated)] hover:text-[var(--rose)]"
            >
              Sign in
            </Link>
            <Link
              href="/chat"
              className="btn-primary inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold"
            >
              Open Chat
              <ArrowRight className="size-3.5" />
            </Link>
          </div>
        </div>
      </header>

      <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col justify-between px-6 py-10 sm:py-14">
        {/* Hero Split + Live Citation Preview (Spec §6 & §9) */}
        <section className="space-y-14">
          <div className="grid items-center gap-10 lg:grid-cols-[1.18fr_0.96fr] lg:gap-12">
            <FadeRise delay={0.04} className="space-y-6">
              {/* Mobile/tablet bilingual badge */}
              <div className="inline-flex items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--panel)] px-3.5 py-1.5 text-xs lg:hidden">
                <Globe className="size-3.5 text-[var(--gold)]" />
                <span className="font-medium text-[var(--foreground)]">
                  Bilingual Knowledge Studio
                </span>
                <span className="text-[var(--border-strong)]">|</span>
                <span className="font-bn text-[11px] text-[var(--rose)]">
                  বাংলা · English · Banglish
                </span>
              </div>

              <h1 className="font-display text-5xl leading-[1.06] font-medium tracking-tight text-[var(--foreground)] sm:text-6xl lg:text-[4.2rem]">
                Official university answers,{" "}
                <span className="italic text-[var(--accent-bright)]">
                  verified
                </span>{" "}
                to the exact page.
              </h1>

              {/* Subtle Rose Gold ornamental divider */}
              <div className="flex items-center gap-3" aria-hidden="true">
                <span className="h-px w-20 bg-gradient-to-r from-[var(--gold)]/85 to-[var(--gold)]/20" />
                <Sparkles className="size-3.5 text-[var(--gold)]" />
                <span className="h-px w-10 bg-gradient-to-r from-[var(--gold)]/25 to-transparent" />
              </div>

              <p className="max-w-xl text-base leading-relaxed text-[var(--muted)] sm:text-[17px]">
                Upload circulars, syllabi, spreadsheets, lecture slides, or phone
                photos of noticeboards once. Chat naturally in Bengali, English, or
                Banglish and inspect the exact cited page side-by-side.
              </p>

              <div className="flex flex-wrap items-center gap-3.5 pt-1">
                <Link
                  href="/chat"
                  className="btn-primary inline-flex items-center gap-2 rounded-xl px-6 py-3.5 text-sm font-semibold"
                >
                  <Sparkles className="size-4" />
                  Ask the Knowledge Agent
                  <ArrowRight className="size-4" />
                </Link>
                <Link
                  href="/dashboard"
                  className="btn-secondary inline-flex items-center gap-2 rounded-xl px-6 py-3.5 text-sm font-medium"
                >
                  <BookOpen className="size-4 text-[var(--gold)]" />
                  Document Library &amp; Upload
                </Link>
              </div>
            </FadeRise>

            {/* Live Citation Preview Panel (Spec §8 & §9) */}
            <FadeRise delay={0.12}>
              <SpotlightCard className="rounded-[20px] !bg-[var(--panel)] p-5 sm:p-6">
                <div className="flex items-center justify-between gap-2 border-b border-[var(--border)] pb-3.5">
                  <div className="flex items-center gap-2">
                    <span className="relative flex size-2.5">
                      <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[var(--accent-bright)] opacity-55" />
                      <span className="relative inline-flex size-2.5 rounded-full bg-[var(--accent-bright)]" />
                    </span>
                    <span className="text-xs font-medium text-[var(--foreground)]">
                      Live Citation Preview
                    </span>
                    <span className="hidden font-mono text-[10px] text-[var(--muted)] sm:inline">
                      · GPT-6 Luna
                    </span>
                  </div>
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--gold)]/35 bg-[var(--gold-soft)] px-2.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--gold)]">
                    <CheckCircle2 className="size-3" />
                    99.3% grounded
                  </span>
                </div>

                <div className="mt-4 space-y-3.5">
                  {/* User Message Bubble (#321B27) */}
                  <div className="flex justify-end">
                    <div className="bubble-user font-bn inline-flex items-center gap-2 rounded-2xl rounded-br-sm px-3.5 py-2.5 text-xs">
                      <span className="grid size-5 shrink-0 place-items-center rounded-full bg-[var(--accent-soft)] text-[var(--accent-bright)]">
                        <User className="size-3" />
                      </span>
                      <span>সিএসই ৩০১ ফাইনাল পরীক্ষা কোন কক্ষে হবে?</span>
                    </div>
                  </div>

                  {/* AI Response Card (#24131B) + Embedded Source Card (#1B1118) */}
                  <div className="space-y-3 rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 text-xs leading-relaxed">
                    <div className="flex items-start gap-2.5">
                      <span className="mt-0.5 grid size-6 shrink-0 place-items-center rounded-lg border border-[var(--gold)]/30 bg-[var(--gold-soft)] text-[var(--gold)]">
                        <Sparkles className="size-3.5" />
                      </span>
                      <div className="space-y-1.5">
                        <p className="font-bn text-[var(--foreground)]">
                          <strong>সিএসই ৩০১ (Machine Learning)</strong> ফাইনাল পরীক্ষা{" "}
                          <strong className="text-[var(--rose)]">কক্ষ ৩০৫</strong>-এ
                          অনুষ্ঠিত হবে (মঙ্গলবার, ১২ মে ২০২৬, সকাল ১০:০০–দুপুর ১:০০)।{" "}
                          <span className="inline-flex size-4 items-center justify-center rounded border border-[var(--border)] bg-[var(--popover)] font-mono text-[9px] font-bold text-[var(--rose)]">
                            1
                          </span>
                        </p>
                        <p className="text-[11px] text-[var(--muted)]">
                          Supersedes earlier Room 402 notice (15 Apr 2026) via Conflict
                          Priority.
                        </p>
                      </div>
                    </div>

                    {/* Selected Source Document Card (#1B1118, #B51232 border, #D6AA65 page ref) */}
                    <div className="flex items-center justify-between gap-3 rounded-xl border border-[var(--accent)]/60 bg-[var(--panel)] px-3.5 py-2.5 transition hover:border-[var(--accent-bright)]">
                      <div className="flex min-w-0 items-center gap-2.5">
                        <span className="grid size-7 shrink-0 place-items-center rounded-lg border border-[var(--border)] bg-[var(--popover)] text-[var(--rose)]">
                          <FileText className="size-3.5" />
                        </span>
                        <div className="min-w-0">
                          <p className="truncate text-xs font-semibold text-[var(--foreground)]">
                            Source: Room Change Notice — CSE 301 Final Exam
                          </p>
                          <p className="mt-0.5 flex flex-wrap items-center gap-x-1.5 font-mono text-[10px]">
                            <span className="font-semibold text-[var(--gold)]">
                              Page 01
                            </span>
                            <span className="text-[var(--muted)]">·</span>
                            <span className="text-[var(--rose)]">Verified Official</span>
                            <span className="text-[var(--muted)]">· 2026-05-07</span>
                          </p>
                        </div>
                      </div>
                      <ExternalLink className="size-3.5 shrink-0 text-[var(--muted)]" />
                    </div>
                  </div>
                </div>
              </SpotlightCard>
            </FadeRise>
          </div>

          {/* 4 Academic Pillars Strip */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {PILLARS.map((item, idx) => {
              const Icon = item.icon;
              return (
                <FadeRise key={item.title} delay={0.16 + idx * 0.05}>
                  <SpotlightCard className="h-full rounded-2xl p-5">
                    <div className="flex items-start justify-between gap-2">
                      <span
                        className={`grid size-10 shrink-0 place-items-center rounded-xl border ${item.iconStyle}`}
                      >
                        <Icon className="size-4.5" />
                      </span>
                      <span className="font-bn rounded-full border border-[var(--border)] bg-[var(--panel)] px-2.5 py-0.5 text-[10px] text-[var(--muted)]">
                        {item.bn}
                      </span>
                    </div>
                    <h2 className="mt-4 text-sm font-semibold tracking-tight text-[var(--foreground)]">
                      {item.title}
                    </h2>
                    <p className="mt-1.5 text-xs leading-relaxed text-[var(--muted)]">
                      {item.body}
                    </p>
                  </SpotlightCard>
                </FadeRise>
              );
            })}
          </div>
        </section>

        {/* Minimal Status Footer */}
        <FadeRise delay={0.3} className="mt-12">
          <footer className="card-panel flex flex-wrap items-center justify-between gap-3 rounded-2xl px-4 py-3 text-xs text-[var(--muted)]">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="inline-flex items-center gap-1.5 font-medium text-[var(--foreground)]">
                <CheckCircle2
                  className={`size-3.5 ${
                    ok ? "text-[var(--gold)]" : "text-[var(--accent-bright)]"
                  }`}
                  aria-hidden
                />
                <span>
                  API {health.status} · DB {health.database}
                </span>
              </span>
              <span className="text-[var(--border-strong)]">·</span>
              <span className="font-mono text-[11px]">
                embed: {health.embedding_backend ?? "auto"} ({health.embedding_model})
              </span>
              <span className="text-[var(--border-strong)]">·</span>
              <span className="font-mono text-[11px]">
                llm: {llmReady ? "TokenHarbor active" : "extractive fallback"}
              </span>
            </div>
            <span className="text-[11px] text-[var(--rose)]/90">
              Built for trustworthy institutional retrieval
            </span>
          </footer>
        </FadeRise>
      </div>
    </main>
  );
}
