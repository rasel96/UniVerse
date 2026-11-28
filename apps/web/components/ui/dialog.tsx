"use client";

import { useEffect, useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";

let _canTransitionDisplay: boolean | undefined;

function canTransitionDisplay(): boolean {
  if (_canTransitionDisplay !== undefined) return _canTransitionDisplay;
  if (
    typeof window === "undefined" ||
    !window.CSS?.supports?.("transition-behavior", "allow-discrete") ||
    !document.body
  ) {
    return false;
  }
  const probe = document.createElement("div");
  probe.style.cssText =
    "transition: display 1s allow-discrete !important; display: block;";
  document.body.appendChild(probe);
  void getComputedStyle(probe).display;
  probe.style.display = "none";
  _canTransitionDisplay = getComputedStyle(probe).display === "block";
  probe.remove();
  return _canTransitionDisplay;
}

function supportsTopLayerExit(): boolean {
  return (
    typeof window !== "undefined" &&
    Boolean(window.CSS?.supports?.("overlay", "auto")) &&
    canTransitionDisplay()
  );
}

async function closeTopLayer(element: HTMLDialogElement): Promise<void> {
  if (!element.open) return;
  if (!supportsTopLayerExit()) {
    element.setAttribute("data-closing", "");
    const animations = element.getAnimations({ subtree: true });
    if (animations.length > 0) {
      await Promise.race([
        Promise.allSettled(animations.map((a) => a.finished)),
        new Promise((resolve) => setTimeout(resolve, 400)),
      ]);
    }
    if (!element.hasAttribute("data-closing")) return;
    element.removeAttribute("data-closing");
  }
  if (element.open) element.close();
}

/**
 * Native <dialog> modal with @starting-style top-layer entry/exit transitions,
 * Firefox/Safari graceful exit fallback, pointer-safe backdrop dismiss, and
 * overscroll-behavior containment (never locks html/body overflow).
 */
export function ModalDialog({
  open,
  onClose,
  title,
  subtitle,
  maxWidthClass = "max-w-2xl",
  preventDismiss = false,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  maxWidthClass?: string;
  preventDismiss?: boolean;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();
  const pressedOutsideRef = useRef(false);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;

    if (open) {
      dialog.removeAttribute("data-closing");
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      void closeTopLayer(dialog);
    }
  }, [open]);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;

    const handleCancel = (event: Event) => {
      event.preventDefault();
      if (!preventDismiss) onClose();
    };

    const handleNativeClose = () => {
      if (open && !preventDismiss) onClose();
    };

    const hasNativeClosedBy =
      typeof HTMLDialogElement !== "undefined" &&
      "closedBy" in HTMLDialogElement.prototype;

    const isOutside = (e: PointerEvent) => {
      const r = dialog.getBoundingClientRect();
      return (
        e.clientX < r.left ||
        e.clientX > r.right ||
        e.clientY < r.top ||
        e.clientY > r.bottom
      );
    };

    const onDown = (e: PointerEvent) => {
      if (hasNativeClosedBy) return;
      pressedOutsideRef.current = isOutside(e);
    };
    const onUp = (e: PointerEvent) => {
      if (hasNativeClosedBy) return;
      if (!preventDismiss && pressedOutsideRef.current && isOutside(e)) {
        onClose();
      }
      pressedOutsideRef.current = false;
    };

    dialog.addEventListener("cancel", handleCancel);
    dialog.addEventListener("close", handleNativeClose);
    dialog.addEventListener("pointerdown", onDown);
    dialog.addEventListener("pointerup", onUp);
    return () => {
      dialog.removeEventListener("cancel", handleCancel);
      dialog.removeEventListener("close", handleNativeClose);
      dialog.removeEventListener("pointerdown", onDown);
      dialog.removeEventListener("pointerup", onUp);
    };
  }, [onClose, open, preventDismiss]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      {...({ closedby: preventDismiss ? "none" : "any" } as Record<string, string>)}
      className={`ui-dialog w-full ${maxWidthClass}`}
    >
      <div className="flex max-h-[calc(100dvh-2.5rem)] flex-col overflow-hidden rounded-[20px] border border-[var(--border)] bg-[var(--panel)] shadow-2xl">
        <header className="flex shrink-0 items-start justify-between gap-4 border-b border-[var(--border)] px-6 py-4">
          <div className="min-w-0">
            <h2 id={titleId} className="font-display text-lg font-medium tracking-tight text-[var(--foreground)]">
              {title}
            </h2>
            {subtitle ? (
              <p className="mt-0.5 text-xs text-[var(--muted)]">{subtitle}</p>
            ) : null}
          </div>
          <button
            type="button"
            onClick={() => !preventDismiss && onClose()}
            disabled={preventDismiss}
            aria-label="Close dialog"
            className="rounded-lg p-1.5 text-[var(--muted)] transition hover:bg-[var(--popover)] hover:text-[var(--foreground)] disabled:opacity-40"
          >
            <X className="size-4" />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
      </div>
    </dialog>
  );
}

/**
 * Clean native <dialog> confirmation replacing browser window.confirm().
 */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = "Confirm",
  destructive = false,
  busy = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  destructive?: boolean;
  busy?: boolean;
  onConfirm: () => void | Promise<void>;
  onCancel: () => void;
}) {
  return (
    <ModalDialog
      open={open}
      onClose={onCancel}
      title={title}
      maxWidthClass="max-w-md"
      preventDismiss={busy}
    >
      <div className="space-y-5 px-6 py-5">
        <p className="text-sm leading-relaxed text-[var(--muted)]">{description}</p>
        <div className="flex items-center justify-end gap-2">
          <button
            type="button"
            autoFocus
            disabled={busy}
            onClick={onCancel}
            className="rounded-lg border bg-[var(--surface)] px-3.5 py-2 text-xs font-medium transition hover:bg-[var(--wash)] disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void onConfirm()}
            className={`rounded-lg px-4 py-2 text-xs font-medium text-white transition disabled:opacity-50 ${
              destructive
                ? "bg-[var(--ochre)] hover:opacity-90"
                : "bg-[var(--accent)] hover:bg-[var(--accent-hover)]"
            }`}
          >
            {busy ? "Working…" : confirmLabel}
          </button>
        </div>
      </div>
    </ModalDialog>
  );
}
