"use client";

import type { ReactNode } from "react";

/**
 * Safe, zero-HTML-injection Markdown renderer for bilingual RAG answers (v2.1).
 *
 * Fixes P-035:
 *   * Renders horizontal rules (`---` / `***` / `___`) cleanly as `<hr>`
 *   * Parses `[n]` citation pills recursively INSIDE `**bold**` and `_italic_`
 *   * Preserves `snake_case` identifiers (word-boundary underscore check)
 *   * Splits GFM tables on unescaped pipes `/(?<!\\)\|/` and unescapes `\|`
 *   * Renders safe `https?://` links without injecting raw HTML
 *   * Removes the `line.lstrip?.()` global String prototype pollution
 */
export function MarkdownRich({
  text,
  onCite,
  maxCitation = 0,
}: {
  text: string;
  onCite?: (index: number) => void;
  maxCitation?: number;
}) {
  const nodes: ReactNode[] = [];
  const lines = text.replace(/\r\n/g, "\n").split("\n");

  let ul: string[] = [];
  let ol: string[] = [];
  let quote: string[] = [];
  let tableLines: string[] = [];
  let codeLines: string[] = [];
  let inCode = false;

  const flushUl = () => {
    if (ul.length === 0) return;
    nodes.push(
      <ul key={`ul-${nodes.length}`} className="my-1.5 list-disc space-y-1 pl-5">
        {ul.map((item, idx) => (
          <li key={idx}>
            <Inline text={item} onCite={onCite} maxCitation={maxCitation} />
          </li>
        ))}
      </ul>,
    );
    ul = [];
  };

  const flushOl = () => {
    if (ol.length === 0) return;
    nodes.push(
      <ol key={`ol-${nodes.length}`} className="my-1.5 list-decimal space-y-1 pl-5">
        {ol.map((item, idx) => (
          <li key={idx}>
            <Inline text={item} onCite={onCite} maxCitation={maxCitation} />
          </li>
        ))}
      </ol>,
    );
    ol = [];
  };

  const flushQuote = () => {
    if (quote.length === 0) return;
    nodes.push(
      <blockquote
        key={`bq-${nodes.length}`}
        className="my-2 rounded-r-xl border-l-2 border-[var(--accent)]/50 bg-[var(--background)]/75 py-2 pr-3 pl-3.5 text-[13px] leading-relaxed text-[var(--muted)]"
      >
        <Inline text={quote.join(" ")} onCite={onCite} maxCitation={maxCitation} />
      </blockquote>,
    );
    quote = [];
  };

  const splitTableCells = (line: string): string[] => {
    let trimmed = line.trim();
    if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
    if (trimmed.endsWith("|") && !trimmed.endsWith("\\|")) {
      trimmed = trimmed.slice(0, -1);
    }
    return trimmed
      .split(/(?<!\\)\|/)
      .map((cell) => cell.replace(/\\\|/g, "|").trim());
  };

  const flushTable = () => {
    if (tableLines.length === 0) return;
    const rows = tableLines
      .map(splitTableCells)
      .filter((r) => r.some((c) => c.length > 0));

    if (rows.length >= 2) {
      const header = rows[0];
      const hasDivider = rows[1].every((c) => /^:?-{2,}:?$/.test(c));
      const body = hasDivider ? rows.slice(2) : rows.slice(1);
      nodes.push(
        <div
          key={`tbl-${nodes.length}`}
          className="my-2.5 overflow-x-auto rounded-xl border bg-[var(--surface)]"
        >
          <table className="w-full border-collapse text-left text-xs">
            <thead className="bg-[var(--background)] text-[11px] font-semibold text-[var(--muted)]">
              <tr>
                {header.map((cell, ci) => (
                  <th key={ci} className="border-b px-3 py-2">
                    <Inline text={cell} onCite={onCite} maxCitation={maxCitation} />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {body.map((row, ri) => (
                <tr key={ri} className="border-t">
                  {header.map((_, ci) => (
                    <td key={ci} className="px-3 py-2 align-top">
                      <Inline
                        text={row[ci] ?? ""}
                        onCite={onCite}
                        maxCitation={maxCitation}
                      />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
    } else {
      for (const line of tableLines) {
        nodes.push(
          <p key={`tp-${nodes.length}`}>
            <Inline text={line} onCite={onCite} maxCitation={maxCitation} />
          </p>,
        );
      }
    }
    tableLines = [];
  };

  const flushAll = () => {
    flushUl();
    flushOl();
    flushQuote();
    flushTable();
  };

  for (const raw of lines) {
    const line = raw.replace(/\s+$/, "");

    if (line.trim().startsWith("```")) {
      if (inCode) {
        nodes.push(
          <pre
            key={`pre-${nodes.length}`}
            className="my-2 overflow-x-auto rounded-xl border bg-[var(--background)] p-3 font-mono text-xs leading-relaxed"
          >
            <code>{codeLines.join("\n")}</code>
          </pre>,
        );
        codeLines = [];
        inCode = false;
      } else {
        flushAll();
        inCode = true;
      }
      continue;
    }

    if (inCode) {
      codeLines.push(raw);
      continue;
    }

    if (line.trimStart().startsWith("|")) {
      flushUl();
      flushOl();
      flushQuote();
      tableLines.push(line);
      continue;
    }
    flushTable();

    if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      flushAll();
      nodes.push(<hr key={`hr-${nodes.length}`} className="my-2.5 border-[var(--border)]" />);
      continue;
    }

    const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
    if (bullet) {
      flushOl();
      flushQuote();
      ul.push(bullet[1]);
      continue;
    }

    const ordered = line.match(/^\s*\d+\.\s+(.*)$/);
    if (ordered) {
      flushUl();
      flushQuote();
      ol.push(ordered[1]);
      continue;
    }

    if (/^>\s?/.test(line)) {
      flushUl();
      flushOl();
      quote.push(line.replace(/^>\s?/, ""));
      continue;
    }

    flushAll();
    if (!line.trim()) continue;

    const heading = line.match(/^#{1,4}\s+(.*)$/);
    if (heading) {
      nodes.push(
        <p key={`h-${nodes.length}`} className="pt-1.5 text-sm font-semibold tracking-tight">
          <Inline text={heading[1]} onCite={onCite} maxCitation={maxCitation} />
        </p>,
      );
      continue;
    }

    nodes.push(
      <p key={`p-${nodes.length}`}>
        <Inline text={line} onCite={onCite} maxCitation={maxCitation} />
      </p>,
    );
  }

  flushAll();
  if (inCode && codeLines.length > 0) {
    nodes.push(
      <pre
        key={`pre-end-${nodes.length}`}
        className="my-2 overflow-x-auto rounded-xl border bg-[var(--background)] p-3 font-mono text-xs"
      >
        <code>{codeLines.join("\n")}</code>
      </pre>,
    );
  }

  return <div className="min-w-0 max-w-full space-y-1.5 break-words text-sm leading-[1.68]">{nodes}</div>;
}

const INLINE_TOKEN_RE =
  /(\[[^\]\n]+\]\(https?:\/\/[^\s)]+\)|\[\d{1,2}\]|\*\*[^*\n]+\*\*|__[^_\n]+__|`[^`\n]+`|(?<![\w])_[^_\n]+_(?![\w])|\*[^*\n]+\*)/g;

function CitePill({
  num,
  onCite,
  maxCitation,
}: {
  num: number;
  onCite?: (index: number) => void;
  maxCitation: number;
}) {
  const clickable = Boolean(onCite) && (maxCitation === 0 || num <= maxCitation);
  if (clickable && onCite) {
    return (
      <button
        type="button"
        onClick={() => onCite(num)}
        title={`Inspect source [${num}]`}
        className="mx-0.5 inline-flex -translate-y-0.5 items-center justify-center rounded-md border border-[var(--border)] bg-[var(--popover)] px-1.5 py-px font-mono text-[10px] font-semibold text-[var(--rose)] transition hover:border-[var(--accent)] hover:bg-[var(--border)] hover:text-[var(--foreground)]"
      >
        {num}
      </button>
    );
  }
  return (
    <sup className="mx-0.5 rounded border border-[var(--border)] bg-[var(--popover)] px-1 py-px font-mono text-[10px] font-semibold text-[var(--rose)]">
      {num}
    </sup>
  );
}

function Inline({
  text,
  onCite,
  maxCitation,
  depth = 0,
}: {
  text: string;
  onCite?: (index: number) => void;
  maxCitation: number;
  depth?: number;
}) {
  if (depth > 3) {
    return <>{text}</>;
  }

  const parts = text.split(INLINE_TOKEN_RE);

  return (
    <>
      {parts.map((part, idx) => {
        if (!part) return null;

        const linkMatch = part.match(/^\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)$/);
        if (linkMatch) {
          return (
            <a
              key={idx}
              href={linkMatch[2]}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-[var(--rose)] underline underline-offset-2 transition hover:text-[var(--accent-bright)]"
            >
              {linkMatch[1]}
            </a>
          );
        }

        if (/^\[\d{1,2}\]$/.test(part)) {
          return (
            <CitePill
              key={idx}
              num={Number(part.slice(1, -1))}
              onCite={onCite}
              maxCitation={maxCitation}
            />
          );
        }

        if (/^\*\*[^*\n]+\*\*$/.test(part) || /^__[^_\n]+__$/.test(part)) {
          return (
            <strong key={idx} className="font-semibold text-[var(--foreground)]">
              <Inline
                text={part.slice(2, -2)}
                onCite={onCite}
                maxCitation={maxCitation}
                depth={depth + 1}
              />
            </strong>
          );
        }

        if (/^`[^`\n]+`$/.test(part)) {
          return (
            <code
              key={idx}
              className="rounded bg-[var(--wash)] px-1.5 py-0.5 font-mono text-[12px]"
            >
              {part.slice(1, -1)}
            </code>
          );
        }

        if (/^_[^_\n]+_$/.test(part) || /^\*[^*\n]+\*$/.test(part)) {
          return (
            <em key={idx} className="italic text-[var(--muted)]">
              <Inline
                text={part.slice(1, -1)}
                onCite={onCite}
                maxCitation={maxCitation}
                depth={depth + 1}
              />
            </em>
          );
        }

        return <span key={idx}>{part}</span>;
      })}
    </>
  );
}
