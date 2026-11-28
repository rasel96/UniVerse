"""
End-to-end smoke test against a running UniVerse RAG v2.1 API (P-044).

    python apps/api/scripts/smoke.py [--base http://127.0.0.1:8000]

Exercises: health, admin login, /auth/me, v2.0 7-group taxonomy, departments,
document-kinds, documents list, admin stats, v2.0 student Study Hub & official-
category moderation uploads (cleaning up test docs afterward), duplicate
registration guard, and pending-teacher 403 block.
Exits non-zero on the first failure.
"""

from __future__ import annotations

import argparse
import sys
import uuid

import httpx

PASS = "  ok   "
FAIL = "  FAIL "


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(
        f"{PASS if condition else FAIL}{label}"
        f"{(' — ' + detail) if detail and not condition else ''}"
    )
    return condition


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    failures = 0
    created_doc_ids: list[str] = []

    with httpx.Client(base_url=args.base, timeout=25.0) as client:
        r = client.get("/health")
        healthy = r.status_code == 200 and r.json().get("database") == "up"
        failures += 0 if check("health + database", healthy, r.text[:200]) else 1

        r = client.post(
            "/auth/login",
            json={"email": "admin@university.edu", "password": "Admin@12345"},
        )
        ok = r.status_code == 200
        failures += 0 if check("admin login", ok, r.text[:200]) else 1
        if not ok:
            print("\nCannot continue without an admin session. Run scripts/seed.py first.")
            return failures
        client.cookies.set("access_token", r.json()["access_token"])

        r = client.get("/auth/me")
        ok = r.status_code == 200 and r.json()["role"] == "ADMIN"
        failures += 0 if check("/auth/me returns ADMIN", ok, r.text[:200]) else 1

        r = client.get("/categories")
        tree = r.json() if r.status_code == 200 else []
        ok = r.status_code == 200 and len(tree) >= 7 and all(c["children"] for c in tree)
        failures += (
            0
            if check(
                "category tree (>= 7 parents, all with children)",
                ok,
                f"len={len(tree)}",
            )
            else 1
        )

        # Locate one student-enabled category (Study Hub) and one official-only category
        student_cat_id: str | None = None
        official_cat_id: str | None = None
        for parent in tree:
            for child in parent.get("children", []):
                roles = child.get("allowed_upload_roles") or []
                if "STUDENT" in roles and student_cat_id is None:
                    student_cat_id = child["id"]
                if "STUDENT" not in roles and official_cat_id is None:
                    official_cat_id = child["id"]

        r = client.get("/departments")
        ok = r.status_code == 200 and len(r.json()) >= 5
        failures += 0 if check("departments", ok, r.text[:200]) else 1

        r = client.get("/document-kinds")
        ok = r.status_code == 200 and len(r.json()) >= 10
        failures += 0 if check("document-kinds", ok, r.text[:200]) else 1

        r = client.get("/documents")
        ok = r.status_code == 200 and isinstance(r.json(), list)
        failures += 0 if check("documents list", ok, r.text[:200]) else 1

        r = client.get("/admin/stats")
        ok = r.status_code == 200 and "active_documents" in r.json()
        failures += 0 if check("admin stats", ok, r.text[:200]) else 1

        # Registration endpoint validation without leaving orphaned DB rows
        r = client.post(
            "/auth/register",
            json={
                "email": "student1@university.edu",
                "password": "Smoke@12345",
                "full_name": "Duplicate Check",
                "university_id": "SMK-DUP-1",
                "role": "STUDENT",
            },
        )
        failures += (
            0
            if check("duplicate registration rejected (409)", r.status_code == 409, r.text[:200])
            else 1
        )

        # Student upload policy: Study Hub notes only (with subject), official categories & non-note kinds -> 403
        with httpx.Client(base_url=args.base, timeout=25.0) as student_client:
            r = student_client.post(
                "/auth/login",
                json={"email": "student1@university.edu", "password": "Student@12345"},
            )
            ok = r.status_code == 200
            failures += 0 if check("student1 login", ok, r.text[:200]) else 1
            if ok and student_cat_id and official_cat_id:
                student_client.cookies.set("access_token", r.json()["access_token"])

                nonce = uuid.uuid4().hex[:8]
                r_comm = student_client.post(
                    "/documents",
                    data={
                        "title_en": "Smoke Study Note",
                        "category_id": student_cat_id,
                        "document_kind": "LECTURE_NOTE",
                        "course_code": "CSE-301",
                    },
                    files={"file": ("smoke_note.txt", f"Smoke test community lecture note ({nonce}).\n".encode(), "text/plain")},
                )
                comm_ok = (
                    r_comm.status_code in (201, 202)
                    and r_comm.json()["document"]["trust_level"] == "COMMUNITY"
                    and r_comm.json()["document"]["review_status"] == "PENDING_REVIEW"
                )
                note_doc_id: str | None = None
                if r_comm.status_code in (201, 202):
                    note_doc_id = r_comm.json()["document"]["id"]
                    created_doc_ids.append(note_doc_id)
                failures += (
                    0
                    if check("student Study Hub note upload -> COMMUNITY/PENDING_REVIEW", comm_ok, r_comm.text[:200])
                    else 1
                )

                if note_doc_id:
                    r_app = client.post(
                        f"/documents/{note_doc_id}/moderate",
                        json={"decision": "APPROVED"},
                    )
                    app_ok = (
                        r_app.status_code == 200
                        and r_app.json()["review_status"] == "APPROVED"
                    )
                    failures += (
                        0
                        if check("moderator approves pending student study note", app_ok, r_app.text[:200])
                        else 1
                    )

                r_off = student_client.post(
                    "/documents",
                    data={
                        "title_en": "Smoke Official Notice Attempt",
                        "category_id": official_cat_id,
                        "document_kind": "LECTURE_NOTE",
                        "course_code": "CSE-301",
                    },
                    files={"file": ("smoke_notice.txt", f"Should be rejected ({nonce}).\n".encode(), "text/plain")},
                )
                failures += (
                    0
                    if check("student blocked from official category (403)", r_off.status_code == 403, str(r_off.status_code))
                    else 1
                )

                r_kind = student_client.post(
                    "/documents",
                    data={
                        "title_en": "Smoke Non-Note Attempt",
                        "category_id": student_cat_id,
                        "document_kind": "OFFICIAL_NOTICE",
                        "course_code": "CSE-301",
                    },
                    files={"file": ("smoke_non_note.txt", f"Should be rejected ({nonce}).\n".encode(), "text/plain")},
                )
                failures += (
                    0
                    if check("student blocked from non-note kind (403)", r_kind.status_code == 403, str(r_kind.status_code))
                    else 1
                )

                # Student must be forbidden from admin routes
                r_adm = student_client.get("/admin/stats")
                failures += (
                    0
                    if check("student blocked from /admin/stats (403)", r_adm.status_code == 403, str(r_adm.status_code))
                    else 1
                )

        # Clean up any temporary smoke documents using admin session
        for doc_id in created_doc_ids:
            client.delete(f"/documents/{doc_id}")

        # Pending teacher must be blocked from authenticated routes.
        with httpx.Client(base_url=args.base, timeout=25.0) as pending:
            r = pending.post(
                "/auth/login",
                json={"email": "pending.teacher@university.edu", "password": "Teacher@12345"},
            )
            if r.status_code == 200:
                pending.cookies.set("access_token", r.json()["access_token"])
                r = pending.get("/documents")
                failures += (
                    0
                    if check("pending teacher blocked (403)", r.status_code == 403, str(r.status_code))
                    else 1
                )
            else:
                failures += 1
                print(f"{FAIL}pending teacher login — {r.text[:200]}")

    print(f"\n{'ALL CHECKS PASSED' if failures == 0 else f'{failures} CHECK(S) FAILED'}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
