"use client";

import { useEffect, useState } from "react";
import { Moon, Sun } from "lucide-react";

const STORAGE_KEY = "universe-theme-noir";

export function ThemeToggle({ className = "" }: { className?: string }) {
  const [theme, setTheme] = useState<"light" | "dark">("dark");
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    const current =
      document.documentElement.dataset.theme === "light" ? "light" : "dark";
    setTheme(current);
    setMounted(true);
  }, []);

  function toggle() {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // ignore storage quota / privacy mode errors
    }
  }

  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={
        mounted
          ? theme === "dark"
            ? "Switch to light mode"
            : "Switch to dark mode"
          : "Toggle color theme"
      }
      title={mounted ? (theme === "dark" ? "Light mode" : "Dark mode") : "Toggle theme"}
      className={`inline-flex items-center justify-center rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2 text-[var(--muted)] transition hover:border-[var(--accent)]/60 hover:bg-[var(--popover)] hover:text-[var(--foreground)] ${className}`}
    >
      {mounted && theme === "light" ? (
        <Moon className="size-3.5 text-[var(--accent)]" />
      ) : (
        <Sun className="size-3.5 text-[var(--gold)]" />
      )}
    </button>
  );
}
