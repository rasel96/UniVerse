"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowRight, LayoutDashboard } from "lucide-react";

import { ThemeToggle } from "@/components/ui/theme-toggle";
import { api, getAuthToken } from "@/lib/api";
import type { User } from "@/lib/types";

export function HomeHeaderActions() {
  const [signedIn, setSignedIn] = useState(false);

  useEffect(() => {
    let active = true;
    // Fast optimistic check for cross-origin token, confirmed via /auth/me
    if (getAuthToken()) {
      setSignedIn(true);
    }
    api<User>("/auth/me")
      .then(() => {
        if (active) setSignedIn(true);
      })
      .catch(() => {
        if (active) setSignedIn(false);
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <nav aria-label="Primary" className="flex shrink-0 items-center gap-2.5 whitespace-nowrap">
      <ThemeToggle />
      {signedIn ? (
        <Link
          href="/dashboard"
          className="inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--surface-elevated)] hover:text-[var(--rose)]"
        >
          <LayoutDashboard className="size-3.5 text-[var(--gold)]" aria-hidden="true" />
          Library
        </Link>
      ) : (
        <Link
          href="/login"
          className="rounded-xl px-3.5 py-2 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--surface-elevated)] hover:text-[var(--rose)]"
        >
          Sign in
        </Link>
      )}
      <Link
        href="/chat"
        className="btn-primary inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold"
      >
        Open Chat
        <ArrowRight className="size-3.5" aria-hidden="true" />
      </Link>
    </nav>
  );
}
