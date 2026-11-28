"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Eye, EyeOff, KeyRound, LogOut } from "lucide-react";

import { ModalDialog } from "@/components/ui/dialog";
import { useToast } from "@/components/ui/providers";
import { ApiError, api } from "@/lib/api";

export function ChangePasswordDialog({
  open,
  userEmail,
  onClose,
  onLoggedOutAll,
}: {
  open: boolean;
  userEmail: string;
  onClose: () => void;
  onLoggedOutAll: () => void;
}) {
  const toast = useToast();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [showCurrent, setShowCurrent] = useState(false);
  const [showNew, setShowNew] = useState(false);
  const [busy, setBusy] = useState(false);
  const [revoking, setRevoking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setCurrentPassword("");
    setNewPassword("");
    setShowCurrent(false);
    setShowNew(false);
    setError(null);
  }, [open]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (busy || !currentPassword || newPassword.length < 8) return;
    setBusy(true);
    setError(null);
    try {
      await api("/auth/change-password", {
        method: "POST",
        body: {
          current_password: currentPassword,
          new_password: newPassword,
        },
      });
      toast.success(
        "Password updated",
        "All other sessions have been signed out automatically.",
      );
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Could not update password");
    } finally {
      setBusy(false);
    }
  }

  async function handleLogoutAll() {
    if (revoking) return;
    setRevoking(true);
    setError(null);
    try {
      await api("/auth/logout-all", { method: "POST" });
      toast.info("Signed out everywhere", "Please sign in again.");
      onClose();
      onLoggedOutAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Could not revoke sessions");
    } finally {
      setRevoking(false);
    }
  }

  return (
    <ModalDialog
      open={open}
      onClose={onClose}
      title="Account Security"
      subtitle="Update your password or revoke all active sessions across devices."
      maxWidthClass="max-w-md"
      preventDismiss={busy || revoking}
    >
      <div className="space-y-6 px-6 py-5">
        <form onSubmit={handleSubmit} className="space-y-4">
          {/* Hidden username input helps password managers associate the new password */}
          <input
            type="email"
            name="username"
            autoComplete="username"
            value={userEmail}
            readOnly
            tabIndex={-1}
            aria-hidden="true"
            className="sr-only"
          />

          <div className="space-y-1">
            <label
              htmlFor="account-current-password"
              className="block text-xs font-medium text-[var(--foreground)]/85"
            >
              Current password
            </label>
            <div className="relative">
              <input
                id="account-current-password"
                name="current-password"
                type={showCurrent ? "text" : "password"}
                autoComplete="current-password"
                enterKeyHint="next"
                required
                disabled={busy}
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                className="w-full rounded-xl border bg-[var(--surface)] py-2 pr-10 pl-3 text-sm outline-none focus:border-[var(--accent)]"
              />
              <button
                type="button"
                onClick={() => setShowCurrent((v) => !v)}
                aria-label={showCurrent ? "Hide current password" : "Show current password"}
                className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded-md p-1 text-[var(--muted)] hover:text-[var(--foreground)]"
              >
                {showCurrent ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
              </button>
            </div>
          </div>

          <div className="space-y-1">
            <label
              htmlFor="account-new-password"
              className="block text-xs font-medium text-[var(--foreground)]/85"
            >
              New password
            </label>
            <div className="relative">
              <input
                id="account-new-password"
                name="new-password"
                type={showNew ? "text" : "password"}
                autoComplete="new-password"
                enterKeyHint="done"
                minLength={8}
                maxLength={128}
                required
                disabled={busy}
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                className="w-full rounded-xl border bg-[var(--surface)] py-2 pr-10 pl-3 text-sm outline-none focus:border-[var(--accent)]"
                placeholder="At least 8 characters"
              />
              <button
                type="button"
                onClick={() => setShowNew((v) => !v)}
                aria-label={showNew ? "Hide new password" : "Show new password"}
                className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded-md p-1 text-[var(--muted)] hover:text-[var(--foreground)]"
              >
                {showNew ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
              </button>
            </div>
            <p className="text-[11px] text-[var(--muted)]">
              Use at least 8 characters. Updating your password signs out all other devices.
            </p>
          </div>

          {error ? (
            <p className="rounded-xl border border-[var(--ochre)]/30 bg-[var(--ochre-soft)] px-3 py-2 text-xs text-[var(--ochre)]">
              {error}
            </p>
          ) : null}

          <div className="flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={busy || revoking}
              className="rounded-xl border bg-[var(--surface)] px-3.5 py-2 text-xs font-medium transition hover:bg-[var(--wash)] disabled:opacity-40"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={busy || !currentPassword || newPassword.length < 8}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-white shadow-xs transition hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-40"
            >
              <KeyRound className="size-3.5" />
              {busy ? "Updating…" : "Update password"}
            </button>
          </div>
        </form>

        <div className="border-t pt-4">
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="text-xs font-semibold">Active sessions</p>
              <p className="text-[11px] text-[var(--muted)]">
                Revoke every session cookie across all browsers and devices.
              </p>
            </div>
            <button
              type="button"
              disabled={busy || revoking}
              onClick={() => void handleLogoutAll()}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-[var(--accent)]/45 bg-[var(--accent-soft)] px-3 py-1.5 text-xs font-medium text-[var(--rose)] transition hover:border-[var(--accent-bright)] hover:bg-[var(--accent)] hover:text-white disabled:opacity-40"
            >
              <LogOut className="size-3.5" />
              {revoking ? "Revoking…" : "Sign out all"}
            </button>
          </div>
        </div>
      </div>
    </ModalDialog>
  );
}
