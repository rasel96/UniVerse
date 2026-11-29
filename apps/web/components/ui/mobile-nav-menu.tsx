"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import {
  LayoutDashboard,
  LogOut,
  Menu,
  MessageCircle,
  MessageSquareText,
  Shield,
  Users,
  X,
} from "lucide-react";

import { ThemeToggle } from "@/components/ui/theme-toggle";

export interface MobileNavMenuProps {
  showChat?: boolean;
  showDirectory?: boolean;
  showMessages?: boolean;
  showLibrary?: boolean;
  isAdmin?: boolean;
  onSignOut?: () => void;
}

/**
 * Compact mobile navigation popover (< 640px) so the brand logo and primary
 * notification/message indicators never collide on narrow phones.
 */
export function MobileNavMenu({
  showChat = false,
  showDirectory = true,
  showMessages = false,
  showLibrary = true,
  isAdmin = false,
  onSignOut,
}: MobileNavMenuProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const itemCls =
    "flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--popover)] hover:text-[var(--rose)]";

  return (
    <div ref={rootRef} className="relative sm:hidden">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label={open ? "Close navigation menu" : "Open navigation menu"}
        aria-expanded={open}
        aria-controls={menuId}
        className="grid size-8 place-items-center rounded-xl border border-[var(--border)] bg-[var(--surface)] text-[var(--foreground)] transition hover:border-[var(--accent)]/60 hover:bg-[var(--popover)]"
      >
        {open ? (
          <X className="size-4" aria-hidden="true" />
        ) : (
          <Menu className="size-4" aria-hidden="true" />
        )}
      </button>

      {open ? (
        <div
          id={menuId}
          role="region"
          aria-label="Mobile navigation"
          className="card-sheet absolute right-0 top-10 z-50 w-56 rounded-2xl border border-[var(--border-strong)] p-2 shadow-2xl"
        >
          <div className="space-y-0.5">
            {showChat ? (
              <Link href="/chat" onClick={() => setOpen(false)} className={itemCls}>
                <MessageSquareText
                  className="size-4 text-[var(--accent-bright)]"
                  aria-hidden="true"
                />
                <span>Ask Agent</span>
              </Link>
            ) : null}

            {showDirectory ? (
              <Link
                href="/directory"
                onClick={() => setOpen(false)}
                className={itemCls}
              >
                <Users className="size-4 text-[var(--rose)]" aria-hidden="true" />
                <span>Faculty &amp; Staff</span>
              </Link>
            ) : null}

            {showMessages ? (
              <Link
                href="/messages"
                onClick={() => setOpen(false)}
                className={itemCls}
              >
                <MessageCircle className="size-4 text-[var(--gold)]" aria-hidden="true" />
                <span>Direct Messages</span>
              </Link>
            ) : null}

            {showLibrary ? (
              <Link
                href="/dashboard"
                onClick={() => setOpen(false)}
                className={itemCls}
              >
                <LayoutDashboard
                  className="size-4 text-[var(--gold)]"
                  aria-hidden="true"
                />
                <span>Library &amp; Upload</span>
              </Link>
            ) : null}

            {isAdmin ? (
              <Link href="/admin" onClick={() => setOpen(false)} className={itemCls}>
                <Shield
                  className="size-4 text-[var(--accent-bright)]"
                  aria-hidden="true"
                />
                <span>Admin Console</span>
              </Link>
            ) : null}
          </div>

          <div className="my-1.5 border-t border-[var(--border)]" />

          <div className="flex items-center justify-between px-3 py-1.5">
            <span className="text-[11px] font-medium text-[var(--muted)]">
              Appearance
            </span>
            <ThemeToggle />
          </div>

          {onSignOut ? (
            <>
              <div className="my-1.5 border-t border-[var(--border)]" />
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  onSignOut();
                }}
                className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium text-[var(--rose)] transition hover:bg-[var(--accent-soft)]"
              >
                <LogOut className="size-4" aria-hidden="true" />
                <span>Sign out</span>
              </button>
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
