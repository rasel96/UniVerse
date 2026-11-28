"use client";

import { useEffect } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  Calendar,
  ExternalLink,
  FileText,
  ShieldCheck,
  Users,
  X,
} from "lucide-react";

import { documentFileUrl, documentPreviewUrl, formatDocumentKind } from "@/lib/api";
import type { Citation } from "@/lib/types";

const DIRECT_IMAGE_TYPES = new Set([
  "IMAGE_JPG",
  "IMAGE_PNG",
  "IMAGE_WEBP",
  "IMAGE_BMP",
]);

const TRANSCODED_IMAGE_TYPES = new Set(["IMAGE_HEIC", "IMAGE_TIFF"]);

/**
 * Smooth split-screen Citation Preview Drawer (v2.1).
 * Fixes P-038:
 *   * Stable drawer mount key (switching citations doesn't re-slide the whole panel)
 *   * Per-page iframe key so Chromium's PDF viewer always jumps to #page=N
 *   * Escape key & mobile/tablet backdrop dismissal
 *   * Inline JPEG preview for HEIC / TIFF photos via /documents/{id}/preview
 */
export function CitationDrawer({
  citation,
  onClose,
}: {
  citation: Citation | null;
  onClose: () => void;
}) {
  useEffect(() => {
    if (!citation) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [citation, onClose]);

  const isDirectImage = citation ? DIRECT_IMAGE_TYPES.has(citation.file_type) : false;
  const isTranscodedImage = citation ? TRANSCODED_IMAGE_TYPES.has(citation.file_type) : false;

  return (
    <AnimatePresence>
      {citation ? (
        <>
          {/* Mobile & tablet dim backdrop (below xl split-screen) */}
          <motion.button
            key="citation-backdrop"
            type="button"
            aria-label="Close source preview"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            onClick={onClose}
            className="fixed inset-0 z-30 bg-black/25 backdrop-blur-[2px] xl:hidden"
          />

          <motion.aside
            key="citation-drawer"
            initial={{ opacity: 0, x: 28 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: 24 }}
            transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
            className="fixed inset-y-0 right-0 z-40 flex w-full max-w-xl flex-col border-l border-[var(--border)] bg-[var(--panel)] shadow-2xl xl:static xl:w-[440px] xl:shrink-0 xl:shadow-none"
          >
            <header className="flex shrink-0 items-start justify-between gap-3 border-b border-[var(--border)] px-4 py-3.5">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="grid size-5 place-items-center rounded-md bg-[var(--accent)] font-mono text-[10px] font-semibold text-white">
                    {citation.index}
                  </span>
                  {citation.trust_level === "COMMUNITY" ? (
                    <span className="inline-flex items-center gap-1 rounded-full border border-[var(--rose)]/35 bg-[var(--rose-soft)] px-2 py-0.5 text-[10px] font-medium text-[var(--rose)]">
                      <Users className="size-3" />
                      Student Contributed
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-full border border-[var(--gold)]/35 bg-[var(--gold-soft)] px-2 py-0.5 text-[10px] font-medium text-[var(--gold)]">
                      <ShieldCheck className="size-3" />
                      Official Source
                    </span>
                  )}
                  {citation.document_kind ? (
                    <span className="rounded-full border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[10px] text-[var(--muted)]">
                      {formatDocumentKind(citation.document_kind)}
                    </span>
                  ) : null}
                </div>

                <h2 className="truncate text-sm font-semibold leading-snug text-[var(--foreground)]">
                  {citation.title_en}
                </h2>
                {citation.title_bn ? (
                  <p className="font-bn truncate text-xs text-[var(--muted)]">
                    {citation.title_bn}
                  </p>
                ) : null}
                <p className="flex flex-wrap items-center gap-x-2 font-mono text-[10px] text-[var(--muted)]">
                  <span className="font-semibold text-[var(--gold)]">
                    Page {citation.page_number}
                  </span>
                  {citation.effective_from ? (
                    <span className="inline-flex items-center gap-1">
                      <Calendar className="size-3 text-[var(--gold)]" />
                      {citation.effective_from}
                    </span>
                  ) : null}
                  <span>· {citation.file_type}</span>
                  {citation.score > 0 ? (
                    <span>· score {citation.score.toFixed(3)}</span>
                  ) : null}
                </p>
              </div>

              <button
                type="button"
                onClick={onClose}
                aria-label="Close source preview"
                className="rounded-lg p-1.5 text-[var(--muted)] transition hover:bg-[var(--popover)] hover:text-[var(--foreground)]"
              >
                <X className="size-4" />
              </button>
            </header>

            {/* Inline File Viewport */}
            <div className="min-h-0 flex-1 overflow-auto bg-[var(--background)] p-3">
              {citation.file_type === "PDF" ? (
                <iframe
                  key={`${citation.document_id}-p${citation.page_number}`}
                  title={`${citation.title_en} page ${citation.page_number}`}
                  src={documentFileUrl(citation.document_id, citation.page_number)}
                  className="h-full min-h-[420px] w-full rounded-xl border bg-white"
                />
              ) : isDirectImage || isTranscodedImage ? (
                <div className="flex h-full items-start justify-center rounded-xl border bg-white p-2">
                  <img
                    key={`${citation.document_id}-p${citation.page_number}`}
                    src={
                      isTranscodedImage
                        ? documentPreviewUrl(citation.document_id, citation.page_number)
                        : documentFileUrl(citation.document_id)
                    }
                    alt={citation.title_en}
                    className="max-h-full w-auto rounded-lg object-contain"
                  />
                </div>
              ) : (
                <div className="card-sheet space-y-3 rounded-xl p-4">
                  <div className="flex items-center gap-2 text-xs font-medium text-[var(--muted)]">
                    <FileText className="size-4 text-[var(--accent)]" />
                    <span>
                      {citation.section_title ?? `Extracted excerpt · Page ${citation.page_number}`}
                    </span>
                  </div>
                  <p className="text-sm leading-relaxed whitespace-pre-wrap text-[var(--foreground)]">
                    {citation.snippet}
                  </p>
                  <a
                    href={documentFileUrl(citation.document_id, citation.page_number)}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent)] px-3.5 py-2 text-xs font-medium text-white transition hover:bg-[var(--accent-hover)]"
                  >
                    <ExternalLink className="size-3.5" />
                    Open / Download {citation.file_type}
                  </a>
                </div>
              )}
            </div>

            <footer className="shrink-0 space-y-2 border-t border-[var(--border)] bg-[var(--panel)] px-4 py-3">
              <p className="line-clamp-3 text-[11px] leading-relaxed text-[var(--muted)]">
                “{citation.snippet}”
              </p>
              <div className="flex items-center justify-between">
                <span className="font-mono text-[10px] text-[var(--gold)]">
                  {citation.section_title ?? "Verified passage"}
                </span>
                <a
                  href={documentFileUrl(citation.document_id, citation.page_number)}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-xs font-medium text-[var(--rose)] transition hover:text-[var(--accent-bright)] hover:underline"
                >
                  Open full file
                  <ExternalLink className="size-3" />
                </a>
              </div>
            </footer>
          </motion.aside>
        </>
      ) : null}
    </AnimatePresence>
  );
}
