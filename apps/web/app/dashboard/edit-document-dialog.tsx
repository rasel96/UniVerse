"use client";

import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Save, Tag, X } from "lucide-react";

import { ModalDialog } from "@/components/ui/dialog";
import { useToast } from "@/components/ui/providers";
import { ApiError, api } from "@/lib/api";
import type {
  Category,
  Department,
  DocumentKind,
  DocumentKindItem,
  DocumentRow,
  User,
} from "@/lib/types";

export function EditDocumentDialog({
  doc,
  user,
  categories,
  departments,
  docKinds,
  onClose,
  onSaved,
}: {
  doc: DocumentRow | null;
  user: User;
  categories: Category[];
  departments: Department[];
  docKinds: DocumentKindItem[];
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const toast = useToast();
  const [titleEn, setTitleEn] = useState("");
  const [titleBn, setTitleBn] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [documentKind, setDocumentKind] = useState<DocumentKind>("OTHER");
  const [departmentId, setDepartmentId] = useState("");
  const [courseCode, setCourseCode] = useState("");
  const [batch, setBatch] = useState("ALL");
  const [semester, setSemester] = useState("");
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [expiresAt, setExpiresAt] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [tagInput, setTagInput] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!doc) return;
    setTitleEn(doc.title_en);
    setTitleBn(doc.title_bn ?? "");
    setCategoryId(doc.category_id);
    setDocumentKind(doc.document_kind);
    setDepartmentId(doc.department_id ?? "");
    setCourseCode(doc.course_code ?? "");
    setBatch(doc.target_batch || "ALL");
    setSemester(doc.target_semester ? String(doc.target_semester) : "");
    setEffectiveFrom(doc.effective_from ?? "");
    setExpiresAt(doc.expires_at ?? "");
    setTags(doc.tags ?? []);
    setTagInput("");
    setError(null);
  }, [doc]);

  const isStudent = user.role === "STUDENT";
  const STUDENT_NOTE_KINDS = useMemo(
    () => new Set<DocumentKind>(["LECTURE_NOTE", "LAB_MANUAL", "PAST_PAPER"]),
    [],
  );

  const visibleDocKinds = useMemo(
    () => (isStudent ? docKinds.filter((k) => STUDENT_NOTE_KINDS.has(k.id)) : docKinds),
    [docKinds, isStudent, STUDENT_NOTE_KINDS],
  );

  const categoryGroups = useMemo(() => {
    const groups = categories.map((parent) => ({
      parent,
      children: parent.children.length > 0 ? parent.children : [parent],
    }));
    if (user.role === "ADMIN") return groups.filter((g) => g.children.length > 0);
    return groups
      .map((group) => ({
        ...group,
        children: group.children.filter(
          (child) =>
            (child.allowed_upload_roles ?? []).includes(user.role) ||
            (!isStudent && doc !== null && child.id === doc.category_id),
        ),
      }))
      .filter((group) => group.children.length > 0);
  }, [categories, user.role, isStudent, doc]);

  function addTag() {
    const clean = tagInput.trim().toLowerCase().replace(/^#/, "").slice(0, 32);
    if (!clean || tags.includes(clean) || tags.length >= 10) {
      setTagInput("");
      return;
    }
    setTags((prev) => [...prev, clean]);
    setTagInput("");
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!doc || saving || !titleEn.trim()) return;
    setSaving(true);
    setError(null);
    try {
      await api(`/documents/${doc.id}`, {
        method: "PATCH",
        body: {
          title_en: titleEn.trim(),
          title_bn: titleBn.trim() || null,
          category_id: categoryId || doc.category_id,
          department_id: departmentId || null,
          document_kind: documentKind,
          target_batch: batch.trim() || "ALL",
          target_semester: semester ? Number(semester) : null,
          course_code: courseCode.trim() || null,
          effective_from: effectiveFrom || null,
          expires_at: expiresAt || null,
          tags,
        },
      });
      toast.success("Metadata updated", titleEn.trim());
      await onSaved();
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Could not save changes");
    } finally {
      setSaving(false);
    }
  }

  return (
    <ModalDialog
      open={doc !== null}
      onClose={onClose}
      title="Edit Document Metadata"
      subtitle="Changes update citation headers and invalidate stale cached answers immediately."
      maxWidthClass="max-w-2xl"
      preventDismiss={saving}
    >
      <form onSubmit={handleSubmit} className="space-y-4 px-6 py-5">
        <div className="grid gap-3.5 sm:grid-cols-2">
          <Field label="Title (English)" required>
            <input
              value={titleEn}
              onChange={(e) => setTitleEn(e.target.value)}
              maxLength={300}
              required
              disabled={saving}
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            />
          </Field>

          <Field label="Title (বাংলা)">
            <input
              value={titleBn}
              onChange={(e) => setTitleBn(e.target.value)}
              maxLength={300}
              disabled={saving}
              className="font-bn w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            />
          </Field>

          <Field label={isStudent ? "Note category" : "Category"} required>
            <select
              value={categoryId}
              onChange={(e) => setCategoryId(e.target.value)}
              required
              disabled={saving}
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            >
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

          <Field label={isStudent ? "Note type" : "Document kind"}>
            <select
              value={documentKind}
              onChange={(e) => setDocumentKind(e.target.value as DocumentKind)}
              disabled={saving}
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            >
              {visibleDocKinds.map((k) => (
                <option key={k.id} value={k.id}>
                  {k.name_en}
                </option>
              ))}
            </select>
          </Field>

          <Field label="Department">
            <select
              value={departmentId}
              onChange={(e) => setDepartmentId(e.target.value)}
              disabled={saving}
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
            >
              <option value="">University-wide</option>
              {departments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.code} — {d.name_en}
                </option>
              ))}
            </select>
          </Field>

          <Field label={isStudent ? "Subject / Course" : "Course code"} required={isStudent}>
            <input
              value={courseCode}
              onChange={(e) => setCourseCode(e.target.value)}
              maxLength={30}
              required={isStudent}
              disabled={saving}
              placeholder={isStudent ? "e.g. CSE-301 or Machine Learning" : "e.g. CSE-301 (leave blank if none)"}
              className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 font-mono text-sm outline-none focus:border-[var(--accent)]"
            />
          </Field>

          <div className="grid grid-cols-2 gap-3">
            <Field label="Batch">
              <input
                value={batch}
                onChange={(e) => setBatch(e.target.value)}
                maxLength={50}
                disabled={saving}
                className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
              />
            </Field>
            <Field label="Semester">
              <input
                value={semester}
                onChange={(e) => setSemester(e.target.value.replace(/\D/g, ""))}
                inputMode="numeric"
                maxLength={2}
                disabled={saving}
                placeholder="All"
                className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
              />
            </Field>
          </div>

          {!isStudent ? (
            <div className="grid grid-cols-2 gap-3">
              <Field label="Effective from">
                <input
                  type="date"
                  value={effectiveFrom}
                  onChange={(e) => setEffectiveFrom(e.target.value)}
                  disabled={saving}
                  className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
                />
              </Field>
              <Field label="Expires on">
                <input
                  type="date"
                  value={expiresAt}
                  onChange={(e) => setExpiresAt(e.target.value)}
                  disabled={saving}
                  className="w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none focus:border-[var(--accent)]"
                />
              </Field>
            </div>
          ) : null}
        </div>

        <div className="space-y-1.5">
          <span className="flex items-center gap-1.5 text-xs font-medium">
            <Tag className="size-3.5 text-[var(--muted)]" />
            Tags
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
                  disabled={saving}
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
              disabled={saving}
              onChange={(e) => setTagInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === ",") {
                  e.preventDefault();
                  addTag();
                }
              }}
              onBlur={addTag}
              placeholder="Add tag… (Enter)"
              className="min-w-[8rem] flex-1 bg-transparent text-xs outline-none placeholder:text-[var(--muted)]"
            />
          </div>
        </div>

        {error ? (
          <p className="rounded-xl border border-[var(--ochre)]/30 bg-[var(--ochre-soft)] px-3 py-2 text-xs text-[var(--ochre)]">
            {error}
          </p>
        ) : null}

        <div className="flex items-center justify-end gap-2 border-t pt-4">
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            className="rounded-xl border bg-[var(--surface)] px-4 py-2 text-xs font-medium transition hover:bg-[var(--wash)] disabled:opacity-40"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving || !titleEn.trim()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-white shadow-xs transition hover:bg-[var(--accent-hover)] disabled:opacity-40"
          >
            <Save className="size-3.5" />
            {saving ? "Saving…" : "Save changes"}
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
