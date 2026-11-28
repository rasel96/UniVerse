"""
End-to-end smoke test for POST /chat/stream (SSE).

Verifies, for four kinds of turn:
  * grounded Bengali answer with citations
  * weak / extractive Banglish answer
  * out-of-corpus English question refuses
  * category scope that cannot contain the answer refuses

Run with the API up:

    python apps/api/scripts/smoke_stream.py
"""

from __future__ import annotations

import json
import sys
import time

import httpx

BASE = "http://127.0.0.1:8000"
EMAIL = "student1@university.edu"
PASSWORD = "Student@12345"


def parse_sse(lines):
    """Yield (event, data) pairs from an httpx line iterator."""
    event = None
    data = []
    for line in lines:
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data.append(line.split(":", 1)[1].strip())
        elif line == "" and event is not None:
            try:
                payload = json.loads("\n".join(data)) if data else {}
            except json.JSONDecodeError:
                payload = {"_raw": "\n".join(data)}
            yield event, payload
            event, data = None, []


def run(client: httpx.Client, name: str, body: dict, *, expect_verdicts: set[str]):
    started = time.perf_counter()
    events: list[tuple[str, dict]] = []
    with client.stream("POST", "/chat/stream", json=body) as response:
        response.raise_for_status()
        events = list(parse_sse(response.iter_lines()))

    names = [e for e, _ in events]
    kinds = set(names)
    meta = next((d for e, d in events if e == "meta"), {})
    done = next((d for e, d in events if e == "done"), {})
    text = "".join(d.get("text", "") for e, d in events if e == "token")
    citations = done.get("citations") or meta.get("citations") or []
    elapsed = time.perf_counter() - started

    ok = (
        names[:1] == ["meta"]
        and names[-1] == "done"
        and "token" in kinds
        and "error" not in kinds
        and done.get("verdict") in expect_verdicts
        and text.strip()
        and (
            done.get("verdict") in ("no_evidence", "conversational")
            or citations
        )
        and (done.get("verdict") != "conversational" or not citations)
        and meta.get("session_id") == done.get("session_id")
    )

    print(f"\n{'PASS' if ok else 'FAIL'}  {name}  ({elapsed:.2f}s)")
    print(f"  events     : {names[0]} -> {names[1:-1].count('token')} tokens -> {names[-1]}")
    print(f"  verdict    : meta={meta.get('verdict')} done={done.get('verdict')}")
    print(f"  language   : {done.get('language')}  cached={done.get('cached')}")
    print(f"  latency_ms : {done.get('latency_ms')}  measured={elapsed * 1000:.0f}")
    print(f"  citations  : {len(citations)}")
    if citations:
        first = citations[0]
        print(f"    [1] {first['title_en']} p{first['page_number']} score={first['score']:.3f}")
    print(f"  answer     : {text[:150].replace(chr(10), ' ')}")
    return ok, events, done


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=180) as client:
        login = client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        if login.status_code != 200:
            print(f"login failed: {login.status_code} {login.text}")
            return 1

        categories = client.get("/categories").json()

        def flatten(items):
            for item in items:
                yield item
                yield from flatten(item.get("children") or [])

        holiday = next(c for c in flatten(categories) if c["slug"] == "holiday")
        print(f"logged in as {EMAIL}; holiday category={holiday['id']}")

        cases = [
            (
                "Bengali grounded",
                {"message": "সিএসই ৩০১ ফাইনাল পরীক্ষা কোন কক্ষে হবে?"},
                {"grounded", "extractive"},
            ),
            (
                "Banglish weak/extractive",
                {"message": "Mirpur bus koto tay chole?"},
                {"weak", "extractive"},
            ),
            (
                "English out-of-corpus",
                {"message": "What is the Wi-Fi password for the library?"},
                {"no_evidence"},
            ),
            (
                "Scoped out-of-corpus",
                {
                    "message": "What is the CSE 301 final exam room?",
                    "category_ids": [holiday["id"]],
                },
                {"no_evidence"},
            ),
            (
                "English greeting",
                {"message": "hi"},
                {"conversational"},
            ),
            (
                "Bengali greeting",
                {"message": "আসসালামু আলাইকুম"},
                {"conversational"},
            ),
            (
                "Greeting plus real question",
                {"message": "hi, what is the CSE semester fee?"},
                {"grounded", "weak", "extractive"},
            ),
        ]

        outcomes = [
            run(client, name, body, expect_verdicts=expected)
            for name, body, expected in cases
        ]
        results = [ok for ok, _, _ in outcomes]

        # History: the grounded session must be readable and own its citations.
        grounded_session = outcomes[0][2].get("session_id")
        detail = client.get(f"/chat/sessions/{grounded_session}").json()
        assistant = [m for m in detail["messages"] if m["sender"] == "ASSISTANT"]
        history_ok = bool(assistant) and bool(assistant[-1]["citations"])
        print(f"\n{'PASS' if history_ok else 'FAIL'}  history round-trip")
        print(f"  messages={len(detail['messages'])} "
              f"last citations={len(assistant[-1]['citations']) if assistant else 0}")
        results.append(history_ok)

    print(f"\n{sum(results)}/{len(results)} stream checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
