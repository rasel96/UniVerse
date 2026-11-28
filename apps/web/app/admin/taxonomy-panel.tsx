"use client";

import { useState } from "react";
import { Plus } from "lucide-react";

import { ConfirmDialog } from "@/components/ui/dialog";
import { useToast } from "@/components/ui/providers";
import { ApiError, api } from "@/lib/api";
import type { Category } from "@/lib/types";

const FIELD =
  "w-full rounded-xl border bg-[var(--surface)] px-3 py-2 text-sm outline-none transition focus:border-[var(--accent)]";

const ROLES = ["ADMIN", "TEACHER", "STAFF", "STUDENT"] as const;

interface Draft {
  id: string | null;
  parent_id: string;
  slug: string;
  name_en: string;
  name_bn: string;
  description_en: string;
  allowed_upload_roles: string[];
  display_order: number;
  is_active: boolean;
}

const EMPTY: Draft = {
  id: null,
  parent_id: "",
  slug: "",
  name_en: "",
  name_bn: "",
  description_en: "",
  allowed_upload_roles: ["ADMIN", "TEACHER", "STAFF"],
  display_order: 0,
  is_active: true,
};

function flatten(
  nodes: Category[],
  depth = 0,
): { node: Category; depth: number }[] {
  return nodes.flatMap((node) => [
    { node, depth },
    ...flatten(node.children ?? [], depth + 1),
  ]);
}

export function TaxonomyPanel({
  categories,
  onChanged,
}: {
  categories: Category[];
  onChanged: () => Promise<void>;
}) {
  const toast = useToast();
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Category | null>(null);

  const rows = flatten(categories);
  const roots = categories.filter(
    (category) => category.parent_id === null && category.id !== draft.id,
  );

  function edit(category: Category) {
    setError(null);
    setDraft({
      id: category.id,
      parent_id: category.parent_id ?? "",
      slug: category.slug,
      name_en: category.name_en,
      name_bn: category.name_bn,
      description_en: category.description_en ?? "",
      allowed_upload_roles: category.allowed_upload_roles,
      display_order: category.display_order,
      is_active: category.is_active,
    });
  }

  function toggleRole(role: string) {
    setDraft((current) => ({
      ...current,
      allowed_upload_roles: current.allowed_upload_roles.includes(role)
        ? current.allowed_upload_roles.filter((value) => value !== role)
        : [...current.allowed_upload_roles, role],
    }));
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy("save");
    setError(null);
    const body = {
      parent_id: draft.parent_id || null,
      slug: draft.slug,
      name_en: draft.name_en,
      name_bn: draft.name_bn,
      description_en: draft.description_en || null,
      allowed_upload_roles: draft.allowed_upload_roles,
      display_order: Number(draft.display_order) || 0,
      is_active: draft.is_active,
    };
    try {
      if (draft.id) {
        await api(`/categories/${draft.id}`, { method: "PATCH", body });
        toast.success("Category updated", draft.name_en);
      } else {
        await api("/categories", { method: "POST", body });
        toast.success("Category created", draft.name_en);
      }
      setDraft(EMPTY);
      await onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Could not save the category");
    } finally {
      setBusy(null);
    }
  }

  async function setActive(category: Category, active: boolean) {
    setBusy(`toggle-${category.id}`);
    setError(null);
    try {
      await api(`/categories/${category.id}`, {
        method: "PATCH",
        body: { is_active: active },
      });
      toast.info(active ? "Category restored" : "Category deactivated", category.name_en);
      await onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Could not update the category");
    } finally {
      setBusy(null);
    }
  }

  async function confirmRemove() {
    if (!deleteTarget) return;
    const category = deleteTarget;
    setBusy(`delete-${category.id}`);
    setError(null);
    try {
      await api(`/categories/${category.id}`, { method: "DELETE" });
      if (draft.id === category.id) setDraft(EMPTY);
      toast.info("Category deleted", category.name_en);
      await onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Could not delete the category");
    } finally {
      setBusy(null);
      setDeleteTarget(null);
    }
  }

  return (
    <section className="mt-6 grid gap-5 lg:grid-cols-[minmax(0,1fr)_360px]">
      <div>
        <div className="mb-3 flex items-end justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold">Category Taxonomy</h2>
            <p className="text-xs text-[var(--muted)]">
              Two-level hierarchy. Granting the <code>student</code> role enables instant
              Study Hub uploads; omitting it routes student uploads to moderation.
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              setDraft(EMPTY);
              setError(null);
            }}
            className="inline-flex shrink-0 items-center gap-1 rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs font-medium transition hover:bg-[var(--wash)]"
          >
            <Plus className="size-3.5 text-[var(--accent)]" />
            New category
          </button>
        </div>

        <div className="card-sheet overflow-x-auto rounded-2xl">
          <table className="w-full text-left text-sm">
            <thead className="bg-[var(--background)] font-mono text-[10px] text-[var(--muted)] uppercase">
              <tr>
                <th className="px-4 py-2.5 font-semibold">Category</th>
                <th className="px-4 py-2.5 font-semibold">Slug</th>
                <th className="px-4 py-2.5 font-semibold">Upload Roles</th>
                <th className="px-4 py-2.5 font-semibold">Order</th>
                <th className="px-4 py-2.5 font-semibold">Status</th>
                <th className="px-4 py-2.5 font-semibold" />
              </tr>
            </thead>
            <tbody>
              {rows.map(({ node, depth }) => (
                <tr key={node.id} className="border-t align-middle">
                  <td className="px-4 py-2.5">
                    <div style={{ marginLeft: depth * 18 }}>
                      <span className="block text-xs font-semibold">{node.name_en}</span>
                      <span className="font-bn block text-[11px] text-[var(--muted)]">
                        {node.name_bn}
                      </span>
                    </div>
                  </td>
                  <td className="px-4 py-2.5 font-mono text-[11px] text-[var(--muted)]">
                    {node.slug}
                  </td>
                  <td className="px-4 py-2.5 font-mono text-[10px] text-[var(--muted)]">
                    {node.allowed_upload_roles.join(" · ")}
                  </td>
                  <td className="px-4 py-2.5 font-mono text-xs text-[var(--muted)] tabular-nums">
                    {node.display_order}
                  </td>
                  <td className="px-4 py-2.5">
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                        node.is_active
                          ? "border-[var(--gold)]/40 bg-[var(--gold-soft)] text-[var(--gold)]"
                          : "border-[var(--border)] bg-[var(--panel)] text-[var(--muted)]"
                      }`}
                    >
                      {node.is_active ? "active" : "inactive"}
                    </span>
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => edit(node)}
                        className="rounded-lg border border-[var(--border)] px-2 py-1 text-[11px] transition hover:bg-[var(--popover)]"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => void setActive(node, !node.is_active)}
                        disabled={busy === `toggle-${node.id}`}
                        className="rounded-lg border border-[var(--border)] px-2 py-1 text-[11px] text-[var(--muted)] transition hover:bg-[var(--popover)] disabled:opacity-50"
                      >
                        {busy === `toggle-${node.id}`
                          ? "Saving…"
                          : node.is_active
                            ? "Deactivate"
                            : "Restore"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setDeleteTarget(node)}
                        disabled={busy === `delete-${node.id}`}
                        className="rounded-lg border border-[var(--accent)]/45 bg-[var(--accent-soft)] px-2 py-1 text-[11px] text-[var(--rose)] transition hover:bg-[var(--accent)] hover:text-white disabled:opacity-50"
                      >
                        Delete
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <form onSubmit={submit} className="card-sheet h-fit rounded-2xl p-5">
        <h3 className="text-sm font-semibold">
          {draft.id ? "Edit category" : "New category"}
        </h3>
        <p className="mt-1 text-xs text-[var(--muted)]">
          Slugs power filters and URLs; provide both English and Bengali labels.
        </p>

        <div className="mt-4 space-y-3">
          <label className="block space-y-1">
            <span className="text-xs font-medium">Parent</span>
            <select
              value={draft.parent_id}
              onChange={(event) =>
                setDraft((current) => ({ ...current, parent_id: event.target.value }))
              }
              className={FIELD}
            >
              <option value="">Top level</option>
              {roots.map((root) => (
                <option key={root.id} value={root.id}>
                  {root.name_en} {!root.is_active ? "(inactive)" : ""}
                </option>
              ))}
            </select>
          </label>

          <div className="grid grid-cols-2 gap-3">
            <label className="block space-y-1">
              <span className="text-xs font-medium">Name (English)</span>
              <input
                required
                minLength={2}
                value={draft.name_en}
                onChange={(event) =>
                  setDraft((current) => ({ ...current, name_en: event.target.value }))
                }
                className={FIELD}
                placeholder="Library Rules"
              />
            </label>
            <label className="block space-y-1">
              <span className="text-xs font-medium">Name (বাংলা)</span>
              <input
                required
                value={draft.name_bn}
                onChange={(event) =>
                  setDraft((current) => ({ ...current, name_bn: event.target.value }))
                }
                className={`font-bn ${FIELD}`}
                placeholder="গ্রন্থাগার নিয়ম"
              />
            </label>
          </div>

          <label className="block space-y-1">
            <span className="text-xs font-medium">Slug</span>
            <input
              required
              pattern="[a-z0-9]+(?:-[a-z0-9]+)*"
              value={draft.slug}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  slug: event.target.value.toLowerCase(),
                }))
              }
              className={`font-mono ${FIELD}`}
              placeholder="library-rules"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-xs font-medium">Description</span>
            <textarea
              rows={2}
              value={draft.description_en}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  description_en: event.target.value,
                }))
              }
              className={FIELD}
              placeholder="Opening hours, borrowing rules, fines…"
            />
          </label>

          <fieldset className="space-y-1">
            <legend className="text-xs font-medium">Direct upload roles</legend>
            <div className="flex flex-wrap gap-3 pt-1">
              {ROLES.map((role) => (
                <label key={role} className="flex items-center gap-1.5 text-xs">
                  <input
                    type="checkbox"
                    checked={draft.allowed_upload_roles.includes(role)}
                    onChange={() => toggleRole(role)}
                    className="accent-[var(--accent)]"
                  />
                  {role.toLowerCase()}
                </label>
              ))}
            </div>
          </fieldset>

          <div className="grid grid-cols-2 gap-3">
            <label className="block space-y-1">
              <span className="text-xs font-medium">Display order</span>
              <input
                type="number"
                value={draft.display_order}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    display_order: Number(event.target.value),
                  }))
                }
                className={FIELD}
              />
            </label>
            <label className="flex items-end gap-2 pb-2 text-xs">
              <input
                type="checkbox"
                checked={draft.is_active}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    is_active: event.target.checked,
                  }))
                }
                className="accent-[var(--accent)]"
              />
              Active
            </label>
          </div>
        </div>

        {error ? (
          <p className="mt-3 rounded-xl border border-[var(--ochre)]/30 bg-[var(--ochre-soft)] px-3 py-2 text-xs text-[var(--ochre)]">
            {error}
          </p>
        ) : null}

        <div className="mt-4 flex gap-2">
          <button
            type="submit"
            disabled={busy === "save"}
            className="rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-white shadow-xs transition hover:bg-[var(--accent-hover)] disabled:opacity-50"
          >
            {busy === "save"
              ? "Saving…"
              : draft.id
                ? "Save changes"
                : "Create category"}
          </button>
          {draft.id ? (
            <button
              type="button"
              onClick={() => {
                setDraft(EMPTY);
                setError(null);
              }}
              className="rounded-xl border px-3 py-2 text-xs text-[var(--muted)] transition hover:bg-[var(--wash)]"
            >
              Cancel
            </button>
          ) : null}
        </div>
      </form>

      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete category?"
        description={
          deleteTarget
            ? `Hard-delete "${deleteTarget.name_en}"? Categories with documents or subcategories cannot be deleted—deactivate them instead.`
            : ""
        }
        confirmLabel="Delete"
        destructive
        busy={deleteTarget !== null && busy === `delete-${deleteTarget.id}`}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={confirmRemove}
      />
    </section>
  );
}
