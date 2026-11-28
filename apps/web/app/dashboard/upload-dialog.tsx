"use client";

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type FormEvent,
  type ReactNode,
} from "react";
import { motion } from "motion/react";
import {
  CheckCircle2,
  FileText,
  FileUp,
  Info,
  Loader2,
  Sparkles,
  Tag,
  X,
} from "lucide-react";

import { ModalDialog } from "@/components/ui/dialog";
import { useToast } from "@/components/ui/providers";
import { ApiError, api, formatBytes } from "@/lib/api";
import type {
  Category,
  Department,
  DocumentAnalyzeResult,
  DocumentKind,
  DocumentKindItem,
  DocumentRow,
  DocumentStatusOut,
  DocumentUploadOut,
  ExtractionMode,
  OpenGapItem,
  SubjectItem,
  User,
} from "@/lib/types";

type Phase = "idle" | "analyzing" | "uploading" | "processing" | "done";

const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;
const ACCEPTED_EXTS =
  ".pdf,.docx,.pptx,.xlsx,.csv,.txt,.md,.markdown,.html,.htm,.json,.jpg,.jpeg,.png,.webp,.tif,.tiff,.bmp,.heic,.heif";

const STUDENT_NOTE_KINDS = new Set<DocumentKind>([
  "LECTURE_NOTE",
  "LAB_MANUAL",
  "PAST_PAPER",
]);

const CUSTOM_SUBJECT = "__custom__";

const STAGES = [
  { key: "extract", label: "Extract" },
  { key: "ocr", label: "OCR / Vision" },
  { key: "normalize", label: "Normalize" },
  { key: "chunk", label: "Chunk" },
  { key: "embed", label: "Embed" },
  { key: "done", label: "Ready" },
];

function resolveStageIndex(stage: string | null, phase: Phase): number {
  if (phase === "done" || stage === "done") return STAGES.length - 1;
  switch (stage) {
    case "store":
    case "embed":
      return 4;
    case "chunk":
      return 3;
    case "normalize":
      return 2;
    case "ocr":
    case "vision":
      return 1;
    case "extract":
    case "start":
    case "claim":
    default:
      return 0;
  }
}

export function UploadDialog({
  open,
  user,
  categories,
  existingDocs = [],
  fulfillGap = null,
  onClose,
  onUploaded,
}: {
  open: boolean;
  user: User;
  categories: Category[];
  existingDocs?: DocumentRow[];
  fulfillGap?: OpenGapItem | null;
  onClose: () => void;
  onUploaded: () => void | Promise<void>;
}) {
  const toast = useToast();
  const isStudent = user.role === "STUDENT";

  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);

  const [titleEn, setTitleEn] = useState("");
  const [titleBn, setTitleBn] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [documentKind, setDocumentKind] = useState<DocumentKind>(
    isStudent ? "LECTURE_NOTE" : "OFFICIAL_NOTICE",
  );
  const [departmentId, setDepartmentId] = useState("");
  const [semester, setSemester] = useState("");
  const [subjectChoice, setSubjectChoice] = useState("");
  const [courseCode, setCourseCode] = useState("");
  const [batch, setBatch] = useState("ALL");
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [expiresAt, setExpiresAt] = useState("");
  const [supersedesId, setSupersedesId] = useState("");
  const [extractionMode, setExtractionMode] = useState<ExtractionMode>("standard");
  const [tagInput, setTagInput] = useState("");
  const [tags, setTags] = useState<string[]>([]);

  const [departments, setDepartments] = useState<Department[]>([]);
  const [docKinds, setDocKinds] = useState<DocumentKindItem[]>([]);
  const [subjects, setSubjects] = useState<SubjectItem[]>([]);
  const [supersedeCandidates, setSupersedeCandidates] = useState<DocumentRow[]>(existingDocs);
  const [aiNote, setAiNote] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState(0);
  const [stage, setStage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const runRef = useRef(0);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const categoryGroups = useMemo(() => {
    const groups = categories.map((parent) => ({
      parent,
      children: parent.children.length > 0 ? parent.children : [parent],
    }));
    if (user.role === "ADMIN") {
      return groups.filter((g) => g.children.length > 0);
    }
    // Students see ONLY Study Hub note categories (allowed_upload_roles includes STUDENT);
    // Teachers & Staff see only categories allowed for their role.
    return groups
      .map((group) => ({
        ...group,
        children: group.children.filter((child) =>
          (child.allowed_upload_roles ?? []).includes(user.role),
        ),
      }))
      .filter((group) => group.children.length > 0);
  }, [categories, user.role]);

  const firstSelectableCategoryId = useMemo(
    () => categoryGroups[0]?.children[0]?.id ?? "",
    [categoryGroups],
  );

  // Reset state when opened AND always increment runRef on close/unmount so
  // background polling terminates immediately.
  useEffect(() => {
    runRef.current += 1;
    if (!open) return;

    setFile(null);
    setDragging(false);
    setTitleEn("");
    setTitleBn("");
    setCategoryId(
      isStudent ? firstSelectableCategoryId : (fulfillGap?.category_id ?? ""),
    );
    setDocumentKind(isStudent ? "LECTURE_NOTE" : "OFFICIAL_NOTICE");
    setDepartmentId(
      isStudent && user.department_id
        ? user.department_id
        : (fulfillGap?.department_id ?? ""),
    );
    setSemester(isStudent && user.current_semester ? String(user.current_semester) : "");
    setSubjectChoice("");
    setCourseCode("");
    setBatch(isStudent && user.batch_session ? user.batch_session : "ALL");
    setEffectiveFrom("");
    setExpiresAt("");
    setSupersedesId("");
    setExtractionMode("standard");
    setTagInput("");
    setTags([]);
    setAiNote(null);
    setPhase("idle");
    setProgress(0);
    setStage(null);
    setError(null);
    setNote(null);

    Promise.all([
      api<Department[]>("/departments").catch(() => []),
      api<DocumentKindItem[]>("/document-kinds").catch(() => []),
      api<SubjectItem[]>("/documents/subjects").catch(() => []),
    ]).then(([depts, kinds, subs]) => {
      setDepartments(depts);
      setDocKinds(kinds);
      setSubjects(subs);
    });

    return () => {
      runRef.current += 1;
    };
  }, [
    open,
    isStudent,
    firstSelectableCategoryId,
    user.department_id,
    user.current_semester,
    user.batch_session,
    fulfillGap,
  ]);

  // Fetch active supersede candidates scoped to the selected category (non-students only)
  useEffect(() => {
    if (!open || isStudent) return;
    let cancelled = false;
    const params = new URLSearchParams({ status: "ACTIVE", limit: "100" });
    if (categoryId) params.set("category_id", categoryId);
    api<DocumentRow[]>(`/documents?${params.toString()}`)
      .then((rows) => {
        if (cancelled) return;
        setSupersedeCandidates(rows);
        setSupersedesId((prev) =>
          prev && rows.some((r) => r.id === prev) ? prev : "",
        );
      })
      .catch(() => {
        if (!cancelled) {
          setSupersedeCandidates(existingDocs.filter((d) => d.status === "ACTIVE"));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, categoryId, isStudent, existingDocs]);

  const selectableCategoryIds = useMemo(() => {
    const set = new Set<string>();
    for (const g of categoryGroups) {
      for (const c of g.children) set.add(c.id);
    }
    return set;
  }, [categoryGroups]);

  const selectedDeptCode = useMemo(() => {
    if (!departmentId) return null;
    return departments.find((d) => d.id === departmentId)?.code ?? null;
  }, [departments, departmentId]);

  const filteredSubjects = useMemo(() => {
    if (!selectedDeptCode) return subjects;
    return subjects.filter(
      (s) => !s.department_code || s.department_code === selectedDeptCode,
    );
  }, [subjects, selectedDeptCode]);

  const visibleDocKinds = useMemo(() => {
    const fallback: DocumentKindItem[] = isStudent
      ? [
          { id: "LECTURE_NOTE", name_en: "Lecture Notes & Slides", name_bn: "লেকচার নোট", description: "" },
          { id: "LAB_MANUAL", name_en: "Lab Manual & Guide", name_bn: "ল্যাব ম্যানুয়াল", description: "" },
          { id: "PAST_PAPER", name_en: "Past Question Paper", name_bn: "পুরনো প্রশ্ন", description: "" },
        ]
      : [
          { id: "OFFICIAL_NOTICE", name_en: "Official Notice", name_bn: "নোটিশ", description: "" },
          { id: "EXAM_SCHEDULE", name_en: "Exam Schedule", name_bn: "পরীক্ষার সময়সূচি", description: "" },
          { id: "CLASS_ROUTINE", name_en: "Class Routine", name_bn: "ক্লাস রুটিন", description: "" },
          { id: "FEE_POLICY", name_en: "Fee Policy", name_bn: "ফি নীতি", description: "" },
          { id: "SYLLABUS_CURRICULUM", name_en: "Syllabus", name_bn: "সিলেবাস", description: "" },
          { id: "LECTURE_NOTE", name_en: "Lecture Notes", name_bn: "লেকচার নোট", description: "" },
          { id: "PAST_PAPER", name_en: "Past Paper", name_bn: "পুরনো প্রশ্ন", description: "" },
          { id: "OTHER", name_en: "Other", name_bn: "অন্যান্য", description: "" },
        ];
    const base = docKinds.length > 0 ? docKinds : fallback;
    return isStudent ? base.filter((k) => STUDENT_NOTE_KINDS.has(k.id)) : base;
  }, [docKinds, isStudent]);

  async function runAnalyze(selected: File) {
    const run = ++runRef.current;
    setPhase("analyzing");
    setError(null);
    setAiNote(
      isStudent
        ? "Inspecting page 1 to suggest note title, subject & category…"
        : "Inspecting page 1 and suggesting category, type & metadata…",
    );

    const form = new FormData();
    form.append("file", selected);

    try {
      const suggestion = await api<DocumentAnalyzeResult>("/documents/analyze", {
        method: "POST",
        body: form,
      });
      if (runRef.current !== run) return;

      setTitleEn(suggestion.title_en);
      setTitleBn(suggestion.title_bn ?? "");
      if (suggestion.category_id && selectableCategoryIds.has(suggestion.category_id)) {
        setCategoryId(suggestion.category_id);
      } else if (isStudent && !categoryId && firstSelectableCategoryId) {
        setCategoryId(firstSelectableCategoryId);
      }

      if (isStudent) {
        setDocumentKind(
          STUDENT_NOTE_KINDS.has(suggestion.document_kind)
            ? suggestion.document_kind
            : "LECTURE_NOTE",
        );
      } else {
        setDocumentKind(suggestion.document_kind);
      }

      setDepartmentId(
        suggestion.department_id ?? (isStudent && user.department_id ? user.department_id : ""),
      );

      const suggestedCode = suggestion.course_code ?? "";
      setCourseCode(suggestedCode);
      if (isStudent) {
        if (suggestedCode) {
          const match = subjects.find(
            (s) => s.code.toLowerCase() === suggestedCode.toLowerCase(),
          );
          setSubjectChoice(match ? match.code : CUSTOM_SUBJECT);
        } else {
          setSubjectChoice("");
        }
      }

      setBatch(
        suggestion.target_batch || (isStudent && user.batch_session ? user.batch_session : "ALL"),
      );
      setSemester(
        suggestion.target_semester
          ? String(suggestion.target_semester)
          : isStudent && user.current_semester
            ? String(user.current_semester)
            : "",
      );
      setEffectiveFrom(isStudent ? "" : suggestion.effective_from ?? "");
      setExpiresAt(isStudent ? "" : suggestion.expires_at ?? "");
      setTags(suggestion.tags ?? []);
      setExtractionMode(suggestion.recommended_extraction_mode);

      setAiNote(
        suggestion.source === "ai"
          ? `AI categorized (${suggestion.detected_file_type}): ${suggestion.summary}`
          : `Auto-detected ${suggestion.detected_file_type}. Confirm the subject & note category below.`,
      );
    } catch (err) {
      if (runRef.current !== run) return;
      setAiNote(null);
      setTitleEn(
        selected.name
          .replace(/\.[^.]+$/, "")
          .replace(/[-_]+/g, " ")
          .replace(/\b\w/g, (ch) => ch.toUpperCase()),
      );
      if (err instanceof ApiError && err.status === 422) {
        setError(err.detail);
      }
    } finally {
      if (runRef.current === run) setPhase("idle");
    }
  }

  function handleSelectFile(selected: File | null) {
    if (!selected) return;
    if (selected.size === 0) {
      setError("Selected file is empty.");
      return;
    }
    if (selected.size > MAX_UPLOAD_BYTES) {
      setError(`File is ${formatBytes(selected.size)} — maximum allowed is 25 MB.`);
      return;
    }
    setFile(selected);
    setTitleEn("");
    setTitleBn("");
    setDepartmentId(isStudent && user.department_id ? user.department_id : "");
    setSubjectChoice("");
    setCourseCode("");
    setBatch(isStudent && user.batch_session ? user.batch_session : "ALL");
    setSemester(isStudent && user.current_semester ? String(user.current_semester) : "");
    setEffectiveFrom("");
    setExpiresAt("");
    setSupersedesId("");
    setTags([]);
    setTagInput("");
    setAiNote(null);
    setError(null);
    void runAnalyze(selected);
  }

  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    if (phase === "uploading" || phase === "processing") return;
    const dropped = e.dataTransfer.files?.[0] ?? null;
    handleSelectFile(dropped);
  }

  function addTag() {
    const clean = tagInput.trim().toLowerCase().replace(/^#/, "").slice(0, 32);
    if (!clean || tags.includes(clean) || tags.length >= 10) {
      setTagInput("");
      return;
    }
    setTags((prev) => [...prev, clean]);
    setTagInput("");
  }

  const effectiveSubject = isStudent
    ? (subjectChoice === CUSTOM_SUBJECT ? courseCode : subjectChoice || courseCode).trim()
    : courseCode.trim();

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file || !titleEn.trim() || !categoryId || phase !== "idle") return;
    if (isStudent && !effectiveSubject) {
      setError("Please select or enter a subject for your study note.");
      return;
    }

    const run = ++runRef.current;
    setPhase("uploading");
    setError(null);
    setNote(null);

    const form = new FormData();
    form.append("file", file);
    form.append("title_en", titleEn.trim());
    form.append("category_id", categoryId);
    form.append(
      "document_kind",
      isStudent && !STUDENT_NOTE_KINDS.has(documentKind) ? "LECTURE_NOTE" : documentKind,
    );
    form.append("target_batch", batch.trim() || "ALL");
    form.append("extraction_mode", extractionMode);
    if (titleBn.trim()) form.append("title_bn", titleBn.trim());
    if (departmentId) form.append("department_id", departmentId);
    if (semester) form.append("target_semester", semester);
    if (effectiveSubject) form.append("course_code", effectiveSubject);
    if (!isStudent && effectiveFrom) form.append("effective_from", effectiveFrom);
    if (!isStudent && expiresAt) form.append("expires_at", expiresAt);
    if (!isStudent && supersedesId) {
      form.append("supersedes_doc_id", supersedesId);
    }
    if (!isStudent && fulfillGap?.id) {
      form.append("fulfills_gap_id", fulfillGap.id);
    }
    if (tags.length > 0) form.append("tags", JSON.stringify(tags));

    try {
      const result = await api<DocumentUploadOut>("/documents", {
        method: "POST",
        body: form,
      });
      if (runRef.current !== run) return;
      setPhase("processing");
      setNote(result.message);
      await poll(result.document.id, run);
      if (runRef.current !== run) return;
      await onUploaded();
    } catch (err) {
      if (runRef.current !== run) return;
      setPhase("idle");
      setError(err instanceof ApiError ? err.detail : "Upload failed");
    }
  }

  async function poll(documentId: string, run: number) {
    for (let attempt = 0; attempt < 160; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 1400));
      if (runRef.current !== run) return;

      let status: DocumentStatusOut;
      try {
        status = await api<DocumentStatusOut>(`/documents/${documentId}/status`);
      } catch {
        continue;
      }
      if (runRef.current !== run) return;

      setProgress(status.job?.progress ?? 0);
      setStage(status.job?.stage ?? null);

      if (status.document.status === "ACTIVE") {
        setPhase("done");
        const reviewMsg =
          status.document.review_status === "PENDING_REVIEW"
            ? " Awaiting Teacher/Admin approval in Pending Reviews before entering Study Hub search."
            : " Searchable now.";
        setNote(
          `${status.document.chunk_count} contextual chunks from ${status.document.page_count} page(s).${reviewMsg}`,
        );
        toast.success(
          status.document.review_status === "PENDING_REVIEW"
            ? "Study note submitted for review"
            : isStudent
              ? "Study note published"
              : "Document processed",
          status.document.title_en,
        );
        setTimeout(() => {
          if (runRef.current === run) onClose();
        }, 1200);
        return;
      }
      if (status.document.status === "FAILED") {
        setPhase("idle");
        setError(status.document.ingest_error ?? "Ingestion failed");
        return;
      }
    }
    setPhase("idle");
    setError("Still processing in the background. You can safely close and watch the library.");
  }

  const busy = phase === "uploading" || phase === "processing";
  const stageIdx = resolveStageIndex(stage, phase);
  const canSubmit =
    phase === "idle" &&
    file !== null &&
    titleEn.trim().length >= 2 &&
    Boolean(categoryId) &&
    (!isStudent || Boolean(effectiveSubject));

  return (
    <ModalDialog
      open={open}
      onClose={onClose}
      title={isStudent ? "Upload Study Note" : "Upload & Categorize Document"}
      subtitle={
        isStudent
          ? "Select your subject and note category to share lecture notes, lab guides, or past question papers (up to 25 MB)."
          : "PDF, Bijoy circulars, noticeboard photos, Word, PowerPoint, Excel, CSV, HTML, or Markdown (up to 25 MB)."
      }
      maxWidthClass="max-w-3xl"
      preventDismiss={phase === "uploading"}
    >
      <form onSubmit={submit} className="space-y-5 px-6 py-5">
        {!isStudent && fulfillGap ? (
          <div className="flex items-start gap-2.5 rounded-2xl border border-[var(--gold)]/35 bg-[var(--gold-soft)] px-4 py-3 text-xs text-[var(--foreground)]">
            <Sparkles className="mt-0.5 size-4 shrink-0 text-[var(--gold)]" />
            <div className="min-w-0">
              <p className="font-semibold text-[var(--gold)]">
                Fulfilling student request ({fulfillGap.watcher_count}{" "}
                {fulfillGap.watcher_count === 1 ? "student" : "students"} waiting)
              </p>
              <p className="mt-0.5 text-[var(--foreground)]">&ldquo;{fulfillGap.raw_query}&rdquo;</p>
              <p className="mt-1 text-[11px] text-[var(--muted)]">
                Only the student(s) who asked this question will automatically receive a
                notification once this document finishes indexing.
              </p>
            </div>
          </div>
        ) : null}

        {/* Dropzone — Spec §10 thin dashed burgundy border transitioning to Blood Red on hover */}
        <div
          data-active={dragging ? "true" : "false"}
          onDragOver={(e) => {
            e.preventDefault();
            if (!busy) setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          onClick={() => !busy && fileInputRef.current?.click()}
          className={`upload-dropzone group cursor-pointer rounded-2xl p-5 ${
            file ? "!border-[var(--accent)]/60" : ""
          }`}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept={ACCEPTED_EXTS}
            disabled={busy}
            onChange={(e) => {
              const picked = e.target.files?.[0] ?? null;
              e.currentTarget.value = "";
              handleSelectFile(picked);
            }}
            className="hidden"
          />
          <div className="flex flex-wrap items-center gap-4">
            <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-[var(--surface)] text-[var(--accent)] shadow-xs">
              {phase === "analyzing" ? (
                <Loader2 className="size-5 animate-spin" />
              ) : file ? (
                <FileText className="size-5" />
              ) : (
                <FileUp className="size-5" />
              )}
            </span>
            <div className="min-w-0 flex-1">
              {file ? (
                <>
                  <p className="truncate text-sm font-semibold">{file.name}</p>
                  <p className="mt-0.5 font-mono text-[11px] text-[var(--muted)]">
                    {formatBytes(file.size)} · Click or drop to replace
                  </p>
                </>
              ) : (
                <>
                  <p className="text-sm font-medium">
                    {isStudent
                      ? "Drop your lecture notes, slides, lab guide, or notebook photos here"
                      : "Drop any university document or notice photo here"}
                  </p>
                  <p className="mt-0.5 text-xs text-[var(--muted)]">
                    PDF · DOCX · PPTX · XLSX · CSV · JPG/PNG/WEBP/TIFF/HEIC · TXT/MD/HTML
                  </p>
                </>
              )}
            </div>
            {file && phase === "idle" ? (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  void runAnalyze(file);
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--accent)] transition hover:bg-[var(--accent-soft)]"
              >
                <Sparkles className="size-3.5" />
                Re-analyze
              </button>
            ) : null}
          </div>
        </div>

        {/* AI Categorization Banner */}
        {aiNote ? (
          <div className="flex items-start gap-2.5 rounded-xl border border-[var(--accent)]/25 bg-[var(--accent-soft)]/70 px-3.5 py-2.5 text-xs text-[var(--accent)]">
            <Sparkles className="mt-0.5 size-3.5 shrink-0" />
            <span>{aiNote}</span>
          </div>
        ) : null}

        {/* Note Type / Document Kind Selector */}
        <div className="space-y-2">
          <span className="flex items-center justify-between text-xs font-semibold">
            <span>
              {isStudent ? "Study note type" : "What kind of document is this?"}
            </span>
            <span className="font-normal text-[11px] text-[var(--muted)]">
              {isStudent
                ? "Students can upload lecture notes, lab guides, and past papers"
                : "Improves search scoping & citation clarity"}
            </span>
          </span>
          <div className="flex flex-wrap gap-1.5">
            {visibleDocKinds.map((kind) => {
              const selected = documentKind === kind.id;
              return (
                <button
                  key={kind.id}
                  type="button"
                  disabled={busy}
                  onClick={() => setDocumentKind(kind.id as DocumentKind)}
                  className={`relative rounded-lg border px-2.5 py-1.5 text-xs transition ${
                    selected
                      ? "border-[var(--accent)] bg-[var(--accent)] font-medium text-white shadow-xs"
                      : "bg-[var(--surface)] text-[var(--foreground)]/80 hover:bg-[var(--wash)]"
                  }`}
                >
                  <span>{kind.name_en}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Core Metadata Grid */}
        <div className="grid gap-3.5 sm:grid-cols-2">
          <Field label={isStudent ? "Note title (English)" : "Title (English)"} required>
            <input
              value={titleEn}
              onChange={(e) => setTitleEn(e.target.value)}
              maxLength={300}
              required
              disabled={busy}
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
              placeholder={
                isStudent
                  ? "CSE-301 Week 4 — Gradient Descent & Backpropagation Notes"
                  : "Final Examination Schedule — Spring 2026"
              }
            />
          </Field>

          <Field label={isStudent ? "Note title (বাংলা)" : "Title (বাংলা)"}>
            <input
              value={titleBn}
              onChange={(e) => setTitleBn(e.target.value)}
              maxLength={300}
              disabled={busy}
              className="font-bn w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
              placeholder="ঐচ্ছিক — বাংলা শিরোনাম"
            />
          </Field>

          <Field label={isStudent ? "Note category" : "Category"} required>
            <select
              value={categoryId}
              onChange={(e) => setCategoryId(e.target.value)}
              required
              disabled={busy}
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            >
              <option value="">
                {isStudent ? "Choose note category…" : "Choose category…"}
              </option>
              {categoryGroups.map((group) => (
                <optgroup key={group.parent.id} label={group.parent.name_en}>
                  {group.children.map((child) => (
                    <option key={child.id} value={child.id}>
                      {child.name_en}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          </Field>

          <Field label="Department">
            <select
              value={departmentId}
              onChange={(e) => setDepartmentId(e.target.value)}
              disabled={busy}
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            >
              <option value="">{isStudent ? "All departments" : "University-wide"}</option>
              {departments.map((department) => (
                <option key={department.id} value={department.id}>
                  {department.code} — {department.name_en}
                </option>
              ))}
            </select>
          </Field>

          {isStudent ? (
            <div className="space-y-2">
              <Field label="Subject / Course" required>
                <select
                  value={subjectChoice}
                  onChange={(e) => {
                    const val = e.target.value;
                    setSubjectChoice(val);
                    if (val && val !== CUSTOM_SUBJECT) {
                      setCourseCode(val);
                    } else if (val === "") {
                      setCourseCode("");
                    }
                  }}
                  required
                  disabled={busy}
                  className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
                >
                  <option value="">Select subject…</option>
                  {filteredSubjects.map((s) => (
                    <option key={s.code} value={s.code}>
                      {s.name && s.name !== s.code ? `${s.code} — ${s.name}` : s.code}
                    </option>
                  ))}
                  <option value={CUSTOM_SUBJECT}>Other / Custom subject…</option>
                </select>
              </Field>
              {subjectChoice === CUSTOM_SUBJECT ? (
                <input
                  value={courseCode}
                  onChange={(e) => setCourseCode(e.target.value)}
                  maxLength={30}
                  required
                  disabled={busy}
                  aria-label="Custom subject or course code"
                  placeholder="Enter subject or course code (e.g. CSE-210)"
                  className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 font-mono text-sm outline-none focus:border-[var(--accent)]"
                />
              ) : null}
            </div>
          ) : (
            <Field label="Course code">
              <input
                value={courseCode}
                onChange={(e) => setCourseCode(e.target.value)}
                maxLength={30}
                disabled={busy}
                className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 font-mono text-sm outline-none focus:border-[var(--accent)]"
                placeholder="CSE-301"
              />
            </Field>
          )}

          <div className="grid grid-cols-2 gap-3">
            <Field label="Batch">
              <input
                value={batch}
                onChange={(e) => setBatch(e.target.value)}
                maxLength={50}
                disabled={busy}
                className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
                placeholder="ALL"
              />
            </Field>
            <Field label="Semester">
              <input
                value={semester}
                onChange={(e) => setSemester(e.target.value.replace(/\D/g, ""))}
                inputMode="numeric"
                maxLength={2}
                disabled={busy}
                className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
                placeholder="All"
              />
            </Field>
          </div>

          {!isStudent ? (
            <>
              <Field label="Effective from">
                <input
                  type="date"
                  value={effectiveFrom}
                  onChange={(e) => setEffectiveFrom(e.target.value)}
                  disabled={busy}
                  className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
                />
              </Field>

              <Field label="Expires on (optional)">
                <input
                  type="date"
                  value={expiresAt}
                  onChange={(e) => setExpiresAt(e.target.value)}
                  disabled={busy}
                  className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
                />
              </Field>
            </>
          ) : null}
        </div>

        {/* Supersedes (non-students) + Extraction Accuracy */}
        <div className="grid gap-3.5 sm:grid-cols-2">
          {!isStudent && supersedeCandidates.length > 0 ? (
            <Field label="Supersedes older document (optional)">
              <select
                value={supersedesId}
                onChange={(e) => setSupersedesId(e.target.value)}
                disabled={busy}
                className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
              >
                <option value="">None (new document)</option>
                {supersedeCandidates
                  .filter((d) => d.status === "ACTIVE")
                  .slice(0, 50)
                  .map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.title_en}
                    </option>
                  ))}
              </select>
            </Field>
          ) : null}

          <Field label="Extraction accuracy mode">
            <div className="grid grid-cols-2 gap-1.5 rounded-xl border bg-[var(--wash)]/60 p-1">
              {(
                [
                  ["standard", "Standard (Fast)"],
                  ["accurate", "Max Accuracy (Vision)"],
                ] as const
              ).map(([mode, label]) => (
                <button
                  key={mode}
                  type="button"
                  disabled={busy}
                  onClick={() => setExtractionMode(mode)}
                  className={`rounded-lg px-2.5 py-1.5 text-xs font-medium transition ${
                    extractionMode === mode
                      ? "bg-[var(--surface)] text-[var(--foreground)] shadow-xs"
                      : "text-[var(--muted)] hover:text-[var(--foreground)]"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </Field>
        </div>

        {/* Tags */}
        <div className="space-y-1.5">
          <span className="flex items-center gap-1.5 text-xs font-medium">
            <Tag className="size-3.5 text-[var(--muted)]" />
            Tags (optional)
          </span>
          <div className="flex flex-wrap items-center gap-1.5 rounded-xl border bg-[var(--surface)] px-3 py-2">
            {tags.map((t) => (
              <span
                key={t}
                className="inline-flex items-center gap-1 rounded-md bg-[var(--wash)] px-2 py-0.5 font-mono text-[11px]"
              >
                #{t}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setTags((prev) => prev.filter((item) => item !== t))}
                  aria-label={`Remove tag ${t}`}
                  className="text-[var(--muted)] hover:text-[var(--foreground)]"
                >
                  <X className="size-3" />
                </button>
              </span>
            ))}
            <input
              value={tagInput}
              disabled={busy}
              onChange={(e) => setTagInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === ",") {
                  e.preventDefault();
                  addTag();
                }
              }}
              onBlur={addTag}
              placeholder={
                isStudent
                  ? "midterm-notes, chapter-3, slides… (Enter)"
                  : "spring-2026, room-change… (Enter)"
              }
              className="min-w-[10rem] flex-1 bg-transparent text-xs outline-none placeholder:text-[var(--muted)]"
            />
          </div>
        </div>

        {/* Student Study Hub Review Info */}
        {isStudent ? (
          <div className="flex items-start gap-2.5 rounded-xl border bg-[var(--background)] px-3.5 py-2.5 text-xs text-[var(--muted)]">
            <Info className="mt-0.5 size-4 shrink-0 text-[var(--accent)]" />
            <span>
              Student uploads are dedicated to <strong>Study Hub notes</strong> only. Your
              note will be processed right away and placed in{" "}
              <strong>Pending Reviews</strong> for a Teacher, Staff member, or Admin to
              approve before appearing in classmates&apos; chat search (badged as{" "}
              <em>Student Contributed</em>).
            </span>
          </div>
        ) : null}

        {/* Live Animated Pipeline Stepper */}
        {phase === "processing" || phase === "done" ? (
          <div className="space-y-2.5 rounded-2xl border bg-[var(--background)] p-4">
            <div className="flex items-center justify-between text-xs">
              <span className="inline-flex items-center gap-1.5 font-semibold">
                {phase === "done" ? (
                  <CheckCircle2 className="size-4 text-[var(--accent)]" />
                ) : (
                  <Loader2 className="size-4 animate-spin text-[var(--accent)]" />
                )}
                {phase === "done"
                  ? "Ingestion complete"
                  : `Processing · ${stage ?? "queued"}`}
              </span>
              <span className="font-mono text-[11px] text-[var(--muted)] tabular-nums">
                {progress}%
              </span>
            </div>

            <div className="h-1.5 overflow-hidden rounded-full bg-[var(--surface)]">
              <motion.div
                className="h-full rounded-full bg-[var(--accent)]"
                initial={{ width: "4%" }}
                animate={{ width: `${Math.max(4, progress)}%` }}
                transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }}
              />
            </div>

            <div className="grid grid-cols-6 gap-1 pt-1">
              {STAGES.map((s, idx) => {
                const reached = phase === "done" || idx <= stageIdx;
                return (
                  <span
                    key={s.key}
                    className={`truncate text-center font-mono text-[10px] ${
                      reached ? "font-medium text-[var(--accent)]" : "text-[var(--muted)]/60"
                    }`}
                  >
                    {s.label}
                  </span>
                );
              })}
            </div>

            {note ? <p className="text-[11px] text-[var(--muted)]">{note}</p> : null}
          </div>
        ) : null}

        {error ? (
          <p className="rounded-xl border border-[var(--ochre)]/30 bg-[var(--ochre-soft)] px-3.5 py-2.5 text-xs text-[var(--ochre)]">
            {error}
          </p>
        ) : null}

        <div className="flex items-center justify-end gap-2 border-t pt-4">
          <button
            type="button"
            onClick={onClose}
            disabled={phase === "uploading"}
            className="rounded-xl border bg-[var(--surface)] px-4 py-2 text-xs font-medium transition hover:bg-[var(--wash)] disabled:opacity-40"
          >
            {phase === "done" ? "Close" : "Cancel"}
          </button>
          <button
            type="submit"
            disabled={!canSubmit}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent)] px-5 py-2 text-xs font-medium text-white shadow-sm transition hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-40"
          >
            {phase === "uploading" ? (
              <>
                <Loader2 className="size-3.5 animate-spin" />
                Uploading…
              </>
            ) : phase === "processing" ? (
              <>
                <Loader2 className="size-3.5 animate-spin" />
                Processing…
              </>
            ) : (
              <>
                <FileUp className="size-3.5" />
                {isStudent ? "Upload Study Note" : "Upload & Process"}
              </>
            )}
          </button>
        </div>
      </form>
    </ModalDialog>
  );
}

function Field({
  label,
  required = false,
  children,
}: {
  label: string;
  required?: boolean;
  children: ReactNode;
}) {
  return (
    <label className="block space-y-1">
      <span className="block text-xs font-medium text-[var(--foreground)]/85">
        {label}
        {required ? <span className="text-[var(--ochre)]"> *</span> : null}
      </span>
      {children}
    </label>
  );
}
