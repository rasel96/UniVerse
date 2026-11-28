"""
Tests for Campus Communication, Faculty Directory, Direct Messaging RBAC,
Closed-Loop Knowledge Gap Watcher Notifications, and Teacher-Scoped RAG.

All tests run hermetically without requiring an external LLM or live DB.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app import deps  # noqa: E402
from app.rag import cache as rag_cache  # noqa: E402
from app.rag import graph as rag_graph  # noqa: E402
from app.realtime import RealtimeHub, hub  # noqa: E402
from app.routers import directory as dir_router  # noqa: E402
from app.routers import messages as msg_router  # noqa: E402
from app.services import notify as notify_service  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _FakeTx:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_: Any) -> None:
        return None


class _MockPool:
    def __init__(
        self,
        *,
        fetchrow_results: list[dict[str, Any] | None] | None = None,
        fetch_results: list[list[dict[str, Any]]] | None = None,
        fetchval_results: list[Any] | None = None,
    ) -> None:
        self._fetchrow = list(fetchrow_results or [])
        self._fetch = list(fetch_results or [])
        self._fetchval = list(fetchval_results or [])
        self.executed: list[tuple[str, tuple[Any, ...]]] = []

    def acquire(self):
        pool = self

        class _Acq:
            async def __aenter__(self):
                return pool

            async def __aexit__(self, *_: Any):
                return None

        return _Acq()

    def transaction(self) -> _FakeTx:
        return _FakeTx()

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        self.executed.append((sql, args))
        return self._fetchrow.pop(0) if self._fetchrow else None

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.executed.append((sql, args))
        return self._fetch.pop(0) if self._fetch else []

    async def fetchval(self, sql: str, *args: Any) -> Any:
        self.executed.append((sql, args))
        return self._fetchval.pop(0) if self._fetchval else None

    async def execute(self, sql: str, *args: Any) -> str:
        self.executed.append((sql, args))
        return "UPDATE 1"


def _make_app(router, user: dict[str, Any], pool: _MockPool) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[deps.get_active_user] = lambda: user
    app.dependency_overrides[deps.get_file_user] = lambda: user
    app.dependency_overrides[deps.get_pool] = lambda: pool
    return TestClient(app)


# ---------------------------------------------------------------------------
# 1. Direct Messaging RBAC: Student <-> Student strictly forbidden (403)
# ---------------------------------------------------------------------------

def test_dm_blocks_student_to_student_conversation() -> None:
    student1 = {"id": uuid4(), "role": "STUDENT", "status": "ACTIVE", "full_name": "Nusrat"}
    student2_id = uuid4()
    pool = _MockPool(
        fetchrow_results=[
            {
                "id": student2_id,
                "full_name": "Rakib Hasan",
                "email": "student2@university.edu",
                "role": "STUDENT",
                "status": "ACTIVE",
            }
        ]
    )
    client = _make_app(msg_router.router, student1, pool)
    resp = client.post("/messages/conversations", json={"recipient_id": str(student2_id)})
    assert resp.status_code == 403
    assert "teachers, staff" in resp.json()["detail"].lower()


@pytest.mark.parametrize("target_role", ["TEACHER", "STAFF", "ADMIN"])
def test_dm_allows_student_to_teacher_staff_and_admin(target_role: str) -> None:
    student = {"id": uuid4(), "role": "STUDENT", "status": "ACTIVE"}
    target = {"id": uuid4(), "role": target_role, "status": "ACTIVE"}
    msg_router._assert_can_message(student, target)


@pytest.mark.parametrize("sender_role", ["TEACHER", "STAFF", "ADMIN"])
def test_dm_allows_staff_teacher_admin_to_message_student(sender_role: str) -> None:
    sender = {"id": uuid4(), "role": sender_role, "status": "ACTIVE"}
    student = {"id": uuid4(), "role": "STUDENT", "status": "ACTIVE"}
    msg_router._assert_can_message(sender, student)


def test_dm_blocks_self_and_inactive_recipients() -> None:
    uid = uuid4()
    student = {"id": uid, "role": "STUDENT", "status": "ACTIVE"}
    with pytest.raises(HTTPException) as exc1:
        msg_router._assert_can_message(student, {"id": uid, "role": "STAFF", "status": "ACTIVE"})
    assert exc1.value.status_code == 422

    with pytest.raises(HTTPException) as exc2:
        msg_router._assert_can_message(
            student, {"id": uuid4(), "role": "TEACHER", "status": "PENDING"}
        )
    assert exc2.value.status_code == 403


def test_dm_canonical_pair_ordering() -> None:
    a, b = uuid4(), uuid4()
    p1 = msg_router._canonical_pair(a, b)
    p2 = msg_router._canonical_pair(b, a)
    assert p1 == p2
    assert p1[0] < p1[1]


# ---------------------------------------------------------------------------
# 2. DM Attachment Privacy & Publish RBAC
# ---------------------------------------------------------------------------

def test_dm_attachment_blocks_non_participant_third_party() -> None:
    intruder = {"id": uuid4(), "role": "STUDENT", "status": "ACTIVE"}
    msg_id = uuid4()
    pool = _MockPool(
        fetchrow_results=[
            {
                "id": msg_id,
                "conversation_id": uuid4(),
                "sender_id": uuid4(),
                "attachment_url": f"{msg_id}/attachment.pdf",
                "attachment_name": "secret.pdf",
                "attachment_type": "PDF",
                "attachment_size_bytes": 1200,
                "published_doc_id": None,
                "user_a_id": uuid4(),
                "user_b_id": uuid4(),
            }
        ]
    )
    client = _make_app(msg_router.router, intruder, pool)
    resp = client.get(f"/messages/attachments/{msg_id}/file")
    assert resp.status_code == 403
    assert "participants" in resp.json()["detail"].lower()


def test_student_cannot_publish_dm_attachment_to_archive() -> None:
    student = {"id": uuid4(), "role": "STUDENT", "status": "ACTIVE"}
    pool = _MockPool()
    client = _make_app(msg_router.router, student, pool)
    resp = client.post(
        f"/messages/attachments/{uuid4()}/publish",
        data={
            "title_en": "Attempted Notice",
            "category_id": str(uuid4()),
            "document_kind": "OFFICIAL_NOTICE",
        },
    )
    assert resp.status_code == 403


def test_dm_rejects_empty_message_without_file() -> None:
    student_id = uuid4()
    staff_id = uuid4()
    conv_id = uuid4()
    student = {"id": student_id, "role": "STUDENT", "status": "ACTIVE", "full_name": "Nusrat"}
    pool = _MockPool(
        fetchrow_results=[
            {
                "id": conv_id,
                "user_a_id": min(student_id, staff_id),
                "user_b_id": max(student_id, staff_id),
                "last_message_at": datetime.now(timezone.utc),
                "last_message_preview": None,
                "created_at": datetime.now(timezone.utc),
                "other_id": staff_id,
                "other_full_name": "Mr. Abrar",
                "other_email": "abrar@university.edu",
                "other_role": "STAFF",
                "other_status": "ACTIVE",
                "other_department_code": "REGISTRAR",
                "other_designation": "Administrative Officer",
                "other_office_room": "Desk 105",
                "other_availability_status": "AVAILABLE",
                "unread_count": 0,
            }
        ]
    )
    client = _make_app(msg_router.router, student, pool)
    resp = client.post(f"/messages/conversations/{conv_id}/messages", data={"body": "   "})
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 3. Closed-Loop Knowledge Gap Watcher Precision
# ---------------------------------------------------------------------------

def test_gap_resolution_notifies_only_exact_watchers() -> None:
    gap_id = uuid4()
    doc_id = uuid4()
    staff_id = uuid4()
    asking_student = uuid4()
    unrelated_student = uuid4()
    now = datetime.now(timezone.utc)

    pool = _MockPool(
        fetchrow_results=[
            {
                "id": gap_id,
                "raw_query": "When does the sports complex open?",
                "user_id": asking_student,
            }
        ],
        fetch_results=[
            [{"user_id": asking_student}],
            [
                {
                    "id": uuid4(),
                    "user_id": asking_student,
                    "kind": "GAP_RESOLVED",
                    "title": "Your requested info is now available!",
                    "body": '"Sports Complex Hours" was just uploaded...',
                    "link_url": "/chat?ask=When+does+the+sports+complex+open%3F",
                    "entity_type": "document",
                    "entity_id": doc_id,
                    "is_read": False,
                    "created_at": now,
                }
            ],
        ],
    )

    async def _run() -> None:
        async with hub.subscribe(asking_student) as q_asker, hub.subscribe(
            unrelated_student
        ) as q_other:
            notified = await notify_service.resolve_gap_and_notify_watchers(
                pool,
                gap_id=gap_id,
                document_id=doc_id,
                doc_title="Sports Complex Hours",
                uploader_id=staff_id,
            )
            assert notified == 1
            event, payload = q_asker.get_nowait()
            assert event == "notification"
            assert payload["kind"] == "GAP_RESOLVED"
            assert payload["user_id"] == str(asking_student)
            assert q_other.empty()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 4. RealtimeHub Isolation & Queue Bounds
# ---------------------------------------------------------------------------

def test_realtime_hub_user_isolation_and_overflow() -> None:
    local_hub = RealtimeHub(max_queue_size=2)
    u1, u2 = uuid4(), uuid4()

    async def _run() -> None:
        async with local_hub.subscribe(u1) as q1, local_hub.subscribe(u2) as q2:
            local_hub.publish(u1, "notification", {"n": 1})
            local_hub.publish(u1, "notification", {"n": 2})
            local_hub.publish(u1, "notification", {"n": 3})  # drops oldest (1)
            assert q2.empty()
            items = [q1.get_nowait()[1]["n"], q1.get_nowait()[1]["n"]]
            assert items == [2, 3]

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 5. Directory RBAC & Contacts Isolation
# ---------------------------------------------------------------------------

def test_student_cannot_edit_directory_profile_and_cannot_list_student_contacts() -> None:
    student = {"id": uuid4(), "role": "STUDENT", "status": "ACTIVE"}
    pool = _MockPool()
    client = _make_app(dir_router.router, student, pool)

    r1 = client.patch("/directory/me", json={"designation": "Dean"})
    assert r1.status_code == 403

    r2 = client.get("/directory/contacts?role=STUDENT")
    assert r2.status_code == 200
    assert r2.json() == []


# ---------------------------------------------------------------------------
# 6. Teacher-Scoped RAG Cache & Intent Routing
# ---------------------------------------------------------------------------

def test_teacher_scoped_cache_key_isolated_and_routes_to_rag() -> None:
    t1, t2 = uuid4(), uuid4()
    k_all = rag_cache.cache_key("CSE 301 syllabus", None, None, "en", uploader_id=None)
    k_t1 = rag_cache.cache_key("CSE 301 syllabus", None, None, "en", uploader_id=t1)
    k_t2 = rag_cache.cache_key("CSE 301 syllabus", None, None, "en", uploader_id=t2)
    assert len({k_all, k_t1, k_t2}) == 3

    async def _detect() -> str:
        state = await rag_graph.detect_node(
            {
                "query": "tell me about what they posted",
                "preferred_lang": "auto",
                "uploader_id": t1,
            }
        )
        return str(state.get("route_mode"))

    route = asyncio.run(_detect())
    assert route != "general_chat"
