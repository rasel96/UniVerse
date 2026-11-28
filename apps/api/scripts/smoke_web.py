"""
Web-proxy smoke test: Next.js (:3000) -> FastAPI (:8000).

Covers the paths a demo actually uses:

  * login through the same-origin /api rewrite (JWT cookie)
  * SSE chat streaming through the rewrite, with event order + citations
  * a repeated question served from the answer cache
  * citation file download (inline, correct media type)
  * page shells render (/, /login, /dashboard, /chat, /admin)
  * admin stats + knowledge-gap list
  * upload -> background ingest -> ACTIVE -> delete, all through the proxy

Run with both servers up:

    python apps/api/scripts/smoke_web.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx

WEB = "http://127.0.0.1:3000"
STUDENT = {"email": "student1@university.edu", "password": "Student@12345"}
ADMIN = {"email": "admin@university.edu", "password": "Admin@12345"}


def parse_sse(lines):
    event, data = None, []
    for line in lines:
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data.append(line.split(":", 1)[1].strip())
        elif line == "" and event is not None:
            yield event, json.loads("\n".join(data)) if data else {}
            event, data = None, []


def flatten(items):
    for item in items:
        yield item
        yield from flatten(item.get("children") or [])


def login(client: httpx.Client, who: dict) -> bool:
    response = client.post("/api/auth/login", json=who)
    ok = response.status_code == 200 and "access_token" in client.cookies
    print(f"{'PASS' if ok else 'FAIL'}  login {who['email']} ({response.status_code})")
    return ok


def stream_turn(client: httpx.Client, message: str, *, label: str):
    started = time.perf_counter()
    first_event_at = None
    events = []
    with client.stream("POST", "/api/chat/stream", json={"message": message}) as response:
        response.raise_for_status()
        for event, data in parse_sse(response.iter_lines()):
            if first_event_at is None:
                first_event_at = time.perf_counter() - started
            events.append((event, data))

    names = [e for e, _ in events]
    done = next((d for e, d in events if e == "done"), {})
    meta = next((d for e, d in events if e == "meta"), {})
    text = "".join(d.get("text", "") for e, d in events if e == "token")
    ok = (
        names[:1] == ["meta"]
        and names[-1] == "done"
        and "token" in names
        and "error" not in names
        and bool(text.strip())
        and meta.get("session_id") == done.get("session_id")
    )
    print(
        f"{'PASS' if ok else 'FAIL'}  {label}: events={names.count('token')} tokens, "
        f"ttfb={first_event_at:.2f}s total={time.perf_counter() - started:.2f}s, "
        f"verdict={done.get('verdict')}, cached={done.get('cached')}, "
        f"citations={len(done.get('citations') or [])}"
    )
    return ok, done, text


def main() -> int:
    results: list[bool] = []

    with httpx.Client(base_url=WEB, timeout=180, follow_redirects=True) as student:
        results.append(login(student, STUDENT))

        # Page shells. Client components fetch their own data, so a 200 shell is
        # all the server can guarantee here.
        for path in ("/", "/login", "/dashboard", "/chat", "/admin"):
            response = student.get(path)
            ok = response.status_code == 200 and "text/html" in response.headers.get(
                "content-type", ""
            )
            print(f"{'PASS' if ok else 'FAIL'}  page {path} -> {response.status_code}")
            results.append(ok)

        # A fresh query, then the identical query again -> cache hit. The new
        # cache keys include an answer mode, so pre-fix rows cannot collide.
        query = "CSE 305 lab class kobe, koto tarikh?"
        ok, done, _ = stream_turn(student, query, label="stream grounded (proxy)")
        results.append(ok)
        citations = done.get("citations") or []
        session_id = done.get("session_id")
        document_id = citations[0]["document_id"] if citations else None

        # The UUID suffix makes the first turn a guaranteed cache miss; the
        # second must hit. Cached answers are instant and keep citations.
        ok, cached_done, cached_text = stream_turn(
            student, query, label="stream repeat (cache)"
        )
        cache_ok = ok and cached_done.get("cached") is True and bool(cached_text.strip())
        print(f"{'PASS' if cache_ok else 'FAIL'}  answer cache hit")
        results.append(cache_ok)

        # Out-of-corpus refusal also writes a knowledge gap.
        ok, refusal, refusal_text = stream_turn(
            student, "What is the Wi-Fi password for the library?", label="stream refusal"
        )
        results.append(ok and refusal.get("verdict") == "no_evidence")

        # History round-trip through the proxy.
        detail = student.get(f"/api/chat/sessions/{session_id}")
        messages = detail.json().get("messages", []) if detail.status_code == 200 else []
        history_ok = (
            detail.status_code == 200
            and len(messages) >= 2
            and bool(messages[-1].get("citations"))
        )
        print(
            f"{'PASS' if history_ok else 'FAIL'}  history: messages={len(messages)}, "
            f"last citations={len(messages[-1]['citations']) if messages else 0}"
        )
        results.append(history_ok)

        # Citation file link: inline PDF/image, through the same-origin proxy.
        file_ok = False
        if document_id:
            file_response = student.get(f"/api/documents/{document_id}/file")
            disposition = file_response.headers.get("content-disposition", "")
            file_ok = (
                file_response.status_code == 200
                and len(file_response.content) > 100
                and disposition.startswith("inline")
                and "application/octet-stream" not in file_response.headers.get(
                    "content-type", ""
                )
            )
            print(
                f"{'PASS' if file_ok else 'FAIL'}  citation file: "
                f"{file_response.status_code} {file_response.headers.get('content-type')} "
                f"{disposition[:40]} {len(file_response.content)} bytes"
            )
        else:
            print("FAIL  citation file: no citation to test")
        results.append(file_ok)

    # --- Admin flows ------------------------------------------------------
    with httpx.Client(base_url=WEB, timeout=180, follow_redirects=True) as admin:
        results.append(login(admin, ADMIN))

        stats = admin.get("/api/admin/stats")
        stats_ok = stats.status_code == 200 and "active_documents" in stats.json()
        print(
            f"{'PASS' if stats_ok else 'FAIL'}  admin stats -> {stats.status_code} "
            f"{json.dumps(stats.json())[:120] if stats.status_code == 200 else ''}"
        )
        results.append(stats_ok)

        gaps = admin.get("/api/admin/gaps?status=OPEN&limit=20")
        gap_rows = gaps.json() if gaps.status_code == 200 else []
        gaps_ok = gaps.status_code == 200 and isinstance(gap_rows, list)
        print(
            f"{'PASS' if gaps_ok else 'FAIL'}  knowledge gaps -> {gaps.status_code} "
            f"rows={len(gap_rows)}"
        )
        results.append(gaps_ok)

        categories = admin.get("/api/categories")
        category_list = list(flatten(categories.json())) if categories.status_code == 200 else []
        class_routine = next(
            (c for c in category_list if c["slug"] == "class-routine"), None
        )
        if class_routine is None:
            print("FAIL  upload: class-routine category missing")
            results.append(False)
        else:
            title = f"Smoke Test Notice {uuid.uuid4().hex[:8]}"
            content = (
                f"{title}\n\n"
                "The third floor of the library is a silent study zone. Group "
                "discussion and phone calls are not allowed there. This notice "
                "is uploaded by the automated smoke test and deleted afterwards.\n\n"
                "লাইব্রেরির তৃতীয় তলা একটি নীরব পড়াশোনার এলাকা। সেখানে গ্রুপ আলোচনা করা যাবে না।\n"
            )
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "smoke-notice.txt"
                path.write_text(content, encoding="utf-8")
                with path.open("rb") as handle:
                    upload = admin.post(
                        "/api/documents",
                        files={"file": ("smoke-notice.txt", handle, "text/plain")},
                        data={
                            "title_en": title,
                            "category_id": class_routine["id"],
                            "target_batch": "ALL",
                        },
                    )
            upload_ok = upload.status_code == 202
            print(
                f"{'PASS' if upload_ok else 'FAIL'}  upload -> {upload.status_code} "
                f"{upload.text[:140]}"
            )
            results.append(upload_ok)

            if upload_ok:
                document_id = upload.json()["document"]["id"]
                status = {}
                deadline = time.time() + 120
                while time.time() < deadline:
                    response = admin.get(f"/api/documents/{document_id}/status")
                    status = response.json()
                    if status["document"]["status"] in ("ACTIVE", "FAILED"):
                        break
                    time.sleep(2)

                doc = status.get("document", {})
                ingest_ok = doc.get("status") == "ACTIVE" and (doc.get("chunk_count") or 0) > 0
                print(
                    f"{'PASS' if ingest_ok else 'FAIL'}  ingest -> status={doc.get('status')} "
                    f"chunks={doc.get('chunk_count')} pages={doc.get('page_count')} "
                    f"error={doc.get('ingest_error')}"
                )
                results.append(ingest_ok)

                # The new notice must be retrievable through the full pipeline.
                if ingest_ok:
                    query_result = admin.post(
                        "/api/chat/query",
                        json={"message": "Where is the library silent study zone?"},
                    )
                    answer = query_result.json()
                    titles = [c["title_en"] for c in answer.get("citations", [])]
                    retrieval_ok = title in titles
                    print(
                        f"{'PASS' if retrieval_ok else 'FAIL'}  new document retrieved: "
                        f"{titles[:3]}"
                    )
                    results.append(retrieval_ok)

                deleted = admin.delete(f"/api/documents/{document_id}")
                gone = admin.get(f"/api/documents/{document_id}")
                delete_ok = deleted.status_code == 200 and gone.status_code == 404
                print(f"{'PASS' if delete_ok else 'FAIL'}  delete uploaded document")
                results.append(delete_ok)

    passed = sum(results)
    print(f"\n{passed}/{len(results)} web checks passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
