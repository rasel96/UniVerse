"""
Seed demo accounts & faculty/staff directory profiles. Idempotent.

    python apps/api/scripts/seed.py

Run `scripts/db.py reset` or `scripts/db.py migrate` first so the schema & taxonomy exist.

Accounts created (password pattern: <Role>@12345):

    admin@university.edu           ADMIN    ACTIVE
    teacher@university.edu         TEACHER  ACTIVE   (Dr. Farhana Rahman)
    karim@university.edu           TEACHER  ACTIVE   (Mr. Karim)
    jannat@university.edu          TEACHER  ACTIVE   (Ms. Jannat)
    abrar@university.edu           STAFF    ACTIVE   (Mr. Abrar)
    staff@university.edu           STAFF    ACTIVE   (Md. Kamal Hossain)
    pending.teacher@university.edu TEACHER  PENDING  (to demo approval)
    student1@university.edu        STUDENT  ACTIVE   (Nusrat Jahan)
    student2@university.edu        STUDENT  ACTIVE   (Rakib Hasan)
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
API_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_ROOT))

import asyncpg  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import clean_database_url  # noqa: E402
from app.security import hash_password  # noqa: E402

USERS: list[dict[str, Any]] = [
    {
        "email": "admin@university.edu",
        "password": "Admin@12345",
        "full_name": "System Administrator",
        "university_id": "ADM-0001",
        "role": "ADMIN",
        "status": "ACTIVE",
        "dept": "REGISTRAR",
        "batch": None,
        "sem": None,
        "designation": "Super Administrator & Registrar Operations",
        "office_room": "Administrative Building, Room 101",
        "consultation_hours": "Sun – Thu, 9:30 AM – 4:00 PM",
        "availability_status": "AVAILABLE",
        "courses_taught": [],
        "bio": "Oversees official university notices, taxonomy governance, user approvals, and institutional archive verification.",
    },
    {
        "email": "teacher@university.edu",
        "password": "Teacher@12345",
        "full_name": "Dr. Farhana Rahman",
        "university_id": "EMP-1001",
        "role": "TEACHER",
        "status": "ACTIVE",
        "dept": "CSE",
        "batch": None,
        "sem": None,
        "designation": "Associate Professor",
        "office_room": "Academic Building 2, Room 408",
        "consultation_hours": "Sun & Tue, 2:00 PM – 4:00 PM",
        "availability_status": "AVAILABLE",
        "courses_taught": ["CSE-301", "CSE-495"],
        "bio": "Faculty member in Computer Science & Engineering focusing on Machine Learning, NLP, and Undergraduate Thesis supervision.",
    },
    {
        "email": "karim@university.edu",
        "password": "Teacher@12345",
        "full_name": "Mr. Karim",
        "university_id": "EMP-1003",
        "role": "TEACHER",
        "status": "ACTIVE",
        "dept": "CSE",
        "batch": None,
        "sem": None,
        "designation": "Assistant Professor",
        "office_room": "Academic Building 2, Room 412",
        "consultation_hours": "Mon & Wed, 11:00 AM – 1:00 PM",
        "availability_status": "AVAILABLE",
        "courses_taught": ["CSE-201", "CSE-402"],
        "bio": "Teaches Data Structures, Algorithms, and Computer Networks. Uploads lecture slides, lab guides, and exam prep sheets here.",
    },
    {
        "email": "jannat@university.edu",
        "password": "Teacher@12345",
        "full_name": "Ms. Jannat",
        "university_id": "EMP-1004",
        "role": "TEACHER",
        "status": "ACTIVE",
        "dept": "EEE",
        "batch": None,
        "sem": None,
        "designation": "Lecturer",
        "office_room": "Engineering Block, Room 305",
        "consultation_hours": "Sun & Wed, 3:00 PM – 4:30 PM",
        "availability_status": "AVAILABLE",
        "courses_taught": ["EEE-201", "EEE-301"],
        "bio": "Lecturer in Electrical & Electronic Engineering specializing in Digital Logic Design and Signals & Systems.",
    },
    {
        "email": "abrar@university.edu",
        "password": "Staff@12345",
        "full_name": "Mr. Abrar",
        "university_id": "EMP-2002",
        "role": "STAFF",
        "status": "ACTIVE",
        "dept": "REGISTRAR",
        "batch": None,
        "sem": None,
        "designation": "Administrative Officer",
        "office_room": "Registrar Office, Desk 105",
        "consultation_hours": "Sun – Thu, 9:00 AM – 3:30 PM",
        "availability_status": "AVAILABLE",
        "courses_taught": [],
        "bio": "Handles student records, transcript requests, academic circulars, hall notices, and official forms.",
    },
    {
        "email": "staff@university.edu",
        "password": "Staff@12345",
        "full_name": "Md. Kamal Hossain",
        "university_id": "EMP-2001",
        "role": "STAFF",
        "status": "ACTIVE",
        "dept": "ACCOUNTS",
        "batch": None,
        "sem": None,
        "designation": "Senior Accounts Officer",
        "office_room": "Finance & Accounts Building, Room 110",
        "consultation_hours": "Sun – Thu, 9:30 AM – 3:00 PM",
        "availability_status": "AVAILABLE",
        "courses_taught": [],
        "bio": "Manages semester tuition fee schedules, scholarship disbursements, hall fees, and fine waiver inquiries.",
    },
    {
        "email": "pending.teacher@university.edu",
        "password": "Teacher@12345",
        "full_name": "Md. Tanvir Islam",
        "university_id": "EMP-1002",
        "role": "TEACHER",
        "status": "PENDING",
        "dept": "EEE",
        "batch": None,
        "sem": None,
        "designation": "Lecturer",
        "office_room": None,
        "consultation_hours": None,
        "availability_status": "AVAILABLE",
        "courses_taught": [],
        "bio": None,
    },
    {
        "email": "student1@university.edu",
        "password": "Student@12345",
        "full_name": "Nusrat Jahan",
        "university_id": "CSE-2023-014",
        "role": "STUDENT",
        "status": "ACTIVE",
        "dept": "CSE",
        "batch": "2023-24",
        "sem": 5,
        "designation": None,
        "office_room": None,
        "consultation_hours": None,
        "availability_status": "AVAILABLE",
        "courses_taught": [],
        "bio": None,
    },
    {
        "email": "student2@university.edu",
        "password": "Student@12345",
        "full_name": "Rakib Hasan",
        "university_id": "CSE-2023-027",
        "role": "STUDENT",
        "status": "ACTIVE",
        "dept": "CSE",
        "batch": "2023-24",
        "sem": 5,
        "designation": None,
        "office_room": None,
        "consultation_hours": None,
        "availability_status": "AVAILABLE",
        "courses_taught": [],
        "bio": None,
    },
]


async def main() -> None:
    conn = await asyncpg.connect(
        clean_database_url(settings.effective_direct_database_url), statement_cache_size=0
    )
    try:
        departments = {
            r["code"]: r["id"]
            for r in await conn.fetch("SELECT code, id FROM departments")
        }

        has_dir_cols = await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'profiles' AND column_name = 'designation'
            )
            """
        )

        for u in USERS:
            dept_id = departments.get(u["dept"])
            existing = await conn.fetchval(
                "SELECT id FROM profiles WHERE email = $1 OR university_id = $2",
                u["email"],
                u["university_id"],
            )
            if existing:
                if has_dir_cols and u["role"] in ("ADMIN", "TEACHER", "STAFF"):
                    await conn.execute(
                        """
                        UPDATE profiles
                        SET designation        = COALESCE(designation, $2),
                            office_room        = COALESCE(office_room, $3),
                            consultation_hours = COALESCE(consultation_hours, $4),
                            courses_taught     = CASE
                                WHEN cardinality(courses_taught) = 0 THEN $5::text[]
                                ELSE courses_taught
                            END,
                            bio                = COALESCE(bio, $6)
                        WHERE id = $1
                        """,
                        existing,
                        u["designation"],
                        u["office_room"],
                        u["consultation_hours"],
                        u["courses_taught"],
                        u["bio"],
                    )
                print(f"  = exists  {u['email']}")
                continue

            if has_dir_cols:
                await conn.execute(
                    """
                    INSERT INTO profiles (
                        email, password_hash, full_name, university_id, role, status,
                        department_id, batch_session, current_semester, preferred_lang,
                        designation, office_room, consultation_hours, availability_status,
                        courses_taught, bio
                    ) VALUES (
                        $1, $2, $3, $4, $5::user_role, $6::account_status,
                        $7, $8, $9, 'en',
                        $10, $11, $12, $13, $14::text[], $15
                    )
                    """,
                    u["email"],
                    hash_password(u["password"]),
                    u["full_name"],
                    u["university_id"],
                    u["role"],
                    u["status"],
                    dept_id,
                    u["batch"],
                    u["sem"],
                    u["designation"],
                    u["office_room"],
                    u["consultation_hours"],
                    u["availability_status"],
                    u["courses_taught"],
                    u["bio"],
                )
            else:
                await conn.execute(
                    """
                    INSERT INTO profiles (
                        email, password_hash, full_name, university_id, role, status,
                        department_id, batch_session, current_semester, preferred_lang
                    ) VALUES ($1, $2, $3, $4, $5::user_role, $6::account_status, $7, $8, $9, 'en')
                    """,
                    u["email"],
                    hash_password(u["password"]),
                    u["full_name"],
                    u["university_id"],
                    u["role"],
                    u["status"],
                    dept_id,
                    u["batch"],
                    u["sem"],
                )
            print(f"  + created {u['email']:<32} {u['role']:<8} {u['status']}")

        print("\nDemo accounts (password = <Role>@12345):")
        for u in USERS:
            print(f"  {u['email']:<32} ({u['full_name']} · {u['role']})")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
