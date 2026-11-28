"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Plus, X } from "lucide-react";

import { ModalDialog } from "@/components/ui/dialog";
import { useToast } from "@/components/ui/providers";
import { ApiError, api } from "@/lib/api";
import type { AvailabilityStatus, User } from "@/lib/types";

const AVAILABILITY_OPTIONS: {
  value: AvailabilityStatus;
  label: string;
  dot: string;
}[] = [
  { value: "AVAILABLE", label: "Available", dot: "bg-[var(--gold)]" },
  { value: "BUSY", label: "Busy", dot: "bg-[var(--accent-bright)]" },
  { value: "AWAY", label: "Away", dot: "bg-[var(--muted)]" },
];

export function EditProfileDialog({
  open,
  user,
  onClose,
  onUpdated,
}: {
  open: boolean;
  user: User;
  onClose: () => void;
  onUpdated: (updated: User) => void;
}) {
  const toast = useToast();
  const [designation, setDesignation] = useState("");
  const [officeRoom, setOfficeRoom] = useState("");
  const [consultationHours, setConsultationHours] = useState("");
  const [availability, setAvailability] = useState<AvailabilityStatus>("AVAILABLE");
  const [courses, setCourses] = useState<string[]>([]);
  const [courseInput, setCourseInput] = useState("");
  const [bio, setBio] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setDesignation(user.designation ?? "");
    setOfficeRoom(user.office_room ?? "");
    setConsultationHours(user.consultation_hours ?? "");
    setAvailability(user.availability_status ?? "AVAILABLE");
    setCourses(user.courses_taught ?? []);
    setCourseInput("");
    setBio(user.bio ?? "");
    setError(null);
  }, [open, user]);

  function addCourse() {
    const clean = courseInput.trim().toUpperCase().slice(0, 30);
    if (!clean || courses.includes(clean) || courses.length >= 20) {
      setCourseInput("");
      return;
    }
    setCourses((prev) => [...prev, clean]);
    setCourseInput("");
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const updated = await api<User>("/directory/me", {
        method: "PATCH",
        body: {
          designation: designation.trim() || null,
          office_room: officeRoom.trim() || null,
          consultation_hours: consultationHours.trim() || null,
          availability_status: availability,
          courses_taught: courses,
          bio: bio.trim() || null,
        },
      });
      toast.success("Directory profile updated");
      onUpdated(updated);
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Could not update profile");
    } finally {
      setSaving(false);
    }
  }

  return (
    <ModalDialog
      open={open}
      onClose={onClose}
      title="Edit Directory Profile"
      subtitle="Visible to students in the Faculty & Staff Directory and on your dedicated profile page."
      maxWidthClass="max-w-lg"
      preventDismiss={saving}
    >
      <form onSubmit={(e) => void submit(e)} className="space-y-4 px-6 py-5">
        {error ? (
          <p className="rounded-xl border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-3 py-2 text-xs text-[var(--rose)]">
            {error}
          </p>
        ) : null}

        <div>
          <span className="block text-xs font-medium text-[var(--muted)]">
            Availability Status
          </span>
          <div className="mt-1.5 grid grid-cols-3 gap-2">
            {AVAILABILITY_OPTIONS.map((opt) => {
              const active = availability === opt.value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => setAvailability(opt.value)}
                  className={`flex items-center justify-center gap-2 rounded-xl border px-3 py-2 text-xs font-medium transition ${
                    active
                      ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "bg-[var(--background)] text-[var(--muted)] hover:bg-[var(--wash)]"
                  }`}
                >
                  <span className={`size-2 rounded-full ${opt.dot}`} />
                  {opt.label}
                </button>
              );
            })}
          </div>
        </div>

        <label className="block space-y-1">
          <span className="text-xs font-medium text-[var(--muted)]">Designation / Title</span>
          <input
            value={designation}
            onChange={(e) => setDesignation(e.target.value)}
            maxLength={120}
            placeholder="e.g. Assistant Professor, Administrative Officer"
            className="w-full rounded-xl border bg-[var(--background)] px-3 py-2 text-xs outline-none focus:border-[var(--accent)]"
          />
        </label>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--muted)]">Office / Room</span>
            <input
              value={officeRoom}
              onChange={(e) => setOfficeRoom(e.target.value)}
              maxLength={80}
              placeholder="e.g. Academic Bldg 2, Room 412"
              className="w-full rounded-xl border bg-[var(--background)] px-3 py-2 text-xs outline-none focus:border-[var(--accent)]"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--muted)]">
              Consultation / Office Hours
            </span>
            <input
              value={consultationHours}
              onChange={(e) => setConsultationHours(e.target.value)}
              maxLength={160}
              placeholder="e.g. Sun & Tue, 2:00 PM – 4:00 PM"
              className="w-full rounded-xl border bg-[var(--background)] px-3 py-2 text-xs outline-none focus:border-[var(--accent)]"
            />
          </label>
        </div>

        {user.role === "TEACHER" ? (
          <div className="space-y-1.5">
            <span className="block text-xs font-medium text-[var(--muted)]">
              Courses Taught
            </span>
            <div className="flex gap-2">
              <input
                value={courseInput}
                onChange={(e) => setCourseInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addCourse();
                  }
                }}
                placeholder="e.g. CSE-301"
                className="flex-1 rounded-xl border bg-[var(--background)] px-3 py-2 text-xs uppercase outline-none focus:border-[var(--accent)]"
              />
              <button
                type="button"
                onClick={addCourse}
                className="inline-flex items-center gap-1 rounded-xl border bg-[var(--surface)] px-3 py-2 text-xs font-medium hover:bg-[var(--wash)]"
              >
                <Plus className="size-3.5" />
                Add
              </button>
            </div>
            {courses.length > 0 ? (
              <div className="flex flex-wrap gap-1.5 pt-1">
                {courses.map((code) => (
                  <span
                    key={code}
                    className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent-soft)] px-2 py-0.5 font-mono text-[11px] font-semibold text-[var(--accent)]"
                  >
                    {code}
                    <button
                      type="button"
                      aria-label={`Remove ${code}`}
                      onClick={() => setCourses((prev) => prev.filter((c) => c !== code))}
                      className="rounded hover:text-[var(--foreground)]"
                    >
                      <X className="size-3" />
                    </button>
                  </span>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}

        <label className="block space-y-1">
          <span className="text-xs font-medium text-[var(--muted)]">Short Bio</span>
          <textarea
            value={bio}
            onChange={(e) => setBio(e.target.value)}
            rows={3}
            maxLength={1000}
            placeholder="Describe what notices, courses, or office services students can reach you for…"
            className="w-full rounded-xl border bg-[var(--background)] px-3 py-2 text-xs outline-none focus:border-[var(--accent)]"
          />
        </label>

        <div className="flex items-center justify-end gap-2 border-t pt-4">
          <button
            type="button"
            disabled={saving}
            onClick={onClose}
            className="rounded-xl border bg-[var(--surface)] px-4 py-2 text-xs font-medium hover:bg-[var(--wash)]"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="btn-primary rounded-xl px-5 py-2 text-xs font-semibold disabled:opacity-50"
          >
            {saving ? "Saving…" : "Save Profile"}
          </button>
        </div>
      </form>
    </ModalDialog>
  );
}
