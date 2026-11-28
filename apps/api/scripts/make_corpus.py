"""
Generate the demo corpus.

    python apps/api/scripts/make_corpus.py [--out demo_corpus]

Produces realistic (but synthetic) university documents in three formats so all
three extractors get exercised:

    PDF  English circulars, schedules, question papers (real page numbers)
    DOCX Bengali policies and fee schedules (real Word tables)
    TXT  mixed Bengali/English notices (markdown tables)

Nothing here is real university data. Names, amounts and dates are invented
for the demonstration; replace the files with registrar PDFs at any time.

Writes ``manifest.json`` next to the documents. ``ingest_dir.py`` reads it.
"""

from __future__ import annotations

import argparse
import json
import textwrap
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT = REPO_ROOT / "demo_corpus"

Block = tuple[str, object]


# ---------------------------------------------------------------------------
# PDF renderer (English only — PyMuPDF's base fonts cannot shape Bengali)
# ---------------------------------------------------------------------------

def _wrap(text: str, width: int = 92) -> list[str]:
    return textwrap.wrap(" ".join(text.split()), width=width) or [""]


def _table_lines(rows: Iterable[Iterable[str]]) -> list[str]:
    rows = [list(r) for r in rows]
    cols = max(len(r) for r in rows)
    widths = [0] * cols
    for row in rows:
        for i in range(cols):
            cell = row[i] if i < len(row) else ""
            widths[i] = max(widths[i], len(cell))
    lines = []
    for row in rows:
        cells = [(row[i] if i < len(row) else "").ljust(widths[i]) for i in range(cols)]
        lines.append("| " + " | ".join(cells) + " |")
        if row is rows[0]:
            lines.append("| " + " | ".join("-" * w for w in widths) + " |")
    return lines


def render_pdf(doc: dict, target: Path) -> None:
    import pymupdf

    pdf = pymupdf.open()
    page = pdf.new_page(width=595, height=842)
    x, y = 58.0, 64.0
    line_h = 15.0
    bottom = 792.0

    def new_page() -> None:
        nonlocal page, y
        page = pdf.new_page(width=595, height=842)
        y = 64.0

    def write(line: str, *, size: float = 10.5, font: str = "helv", gap: float = 0.0) -> None:
        nonlocal y
        if y + line_h > bottom:
            new_page()
        page.insert_text((x, y), line, fontname=font, fontsize=size)
        y += line_h + gap

    for kind, value in doc["blocks"]:
        if kind == "h1":
            write(str(value), size=17, font="hebo", gap=4)
        elif kind == "h2":
            write(str(value), size=12.5, font="hebo", gap=2)
        elif kind == "p":
            for line in _wrap(str(value)):
                write(line)
            y += 5
        elif kind == "bullets":
            for item in value:  # type: ignore[union-attr]
                wrapped = _wrap(f"• {item}", width=88)
                for i, line in enumerate(wrapped):
                    write(("   " if i else "") + line)
            y += 5
        elif kind == "table":
            for line in _table_lines(value):  # type: ignore[arg-type]
                write(line, size=8.6, font="cour")
            y += 7
        elif kind == "pagebreak":
            new_page()
        else:
            raise ValueError(f"unknown block {kind}")

    # Footer with page number, like a real circular.
    for index, page in enumerate(pdf, start=1):
        page.insert_text(
            (58, 820),
            f"{doc['title_en']}  ·  page {index} of {len(pdf)}",
            fontname="helv",
            fontsize=7.5,
        )

    pdf.save(str(target))
    pdf.close()


# ---------------------------------------------------------------------------
# DOCX renderer (full Unicode, real Word tables)
# ---------------------------------------------------------------------------

def render_docx(doc: dict, target: Path) -> None:
    import docx

    document = docx.Document()
    document.add_heading(doc["title_en"], level=0)
    if doc.get("title_bn"):
        document.add_paragraph(doc["title_bn"])
    document.add_paragraph(
        f"Reference: {doc['meta']['course_code'] or doc['meta']['category']} · "
        f"Issued by the {doc['meta'].get('office', 'University Office')}"
    )

    for kind, value in doc["blocks"]:
        if kind == "h1":
            document.add_heading(str(value), level=1)
        elif kind == "h2":
            document.add_heading(str(value), level=2)
        elif kind == "p":
            document.add_paragraph(str(value))
        elif kind == "bullets":
            for item in value:  # type: ignore[union-attr]
                document.add_paragraph(str(item), style="List Bullet")
        elif kind == "table":
            rows = [list(r) for r in value]  # type: ignore[union-attr]
            cols = max(len(r) for r in rows)
            table = document.add_table(rows=len(rows), cols=cols)
            table.style = "Table Grid"
            for r, row in enumerate(rows):
                for c in range(cols):
                    table.cell(r, c).text = row[c] if c < len(row) else ""
            document.add_paragraph("")
        elif kind == "pagebreak":
            document.add_page_break()

    document.save(str(target))


# ---------------------------------------------------------------------------
# TXT renderer (markdown)
# ---------------------------------------------------------------------------

def render_txt(doc: dict, target: Path) -> None:
    lines: list[str] = [f"# {doc['title_en']}"]
    if doc.get("title_bn"):
        lines += ["", f"## {doc['title_bn']}"]
    lines += ["", f"_{doc['meta'].get('office', 'University Office')}_", ""]

    for kind, value in doc["blocks"]:
        if kind == "h1":
            lines += ["", f"# {value}"]
        elif kind == "h2":
            lines += ["", f"## {value}"]
        elif kind == "p":
            lines += ["", str(value)]
        elif kind == "bullets":
            lines.append("")
            lines += [f"- {item}" for item in value]  # type: ignore[union-attr]
        elif kind == "table":
            lines.append("")
            lines += _table_lines(value)  # type: ignore[arg-type]
        elif kind == "pagebreak":
            lines += ["", "---"]

    lines += ["", "---", "End of document."]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Corpus definition
# ---------------------------------------------------------------------------

def meta(
    *,
    category: str,
    department: str | None = None,
    course_code: str | None = None,
    semester: int | None = None,
    batch: str = "ALL",
    office: str = "Registrar Office",
    effective_from: str | None = None,
    expires_at: str | None = None,
) -> dict:
    return {
        "category": category,
        "department": department,
        "course_code": course_code,
        "semester": semester,
        "batch": batch,
        "office": office,
        "effective_from": effective_from,
        "expires_at": expires_at,
    }


DOCS: list[dict] = [
    # ---------------------------------------------------------------- curriculum
    {
        "slug": "cse301-outline",
        "format": "pdf",
        "title_en": "CSE 301: Machine Learning — Course Outline",
        "title_bn": None,
        "meta": meta(
            category="course-outline",
            department="CSE",
            course_code="CSE-301",
            semester=5,
            office="Department of CSE",
        ),
        "blocks": [
            ("h1", "CSE 301: Machine Learning"),
            ("p", "Department of Computer Science & Engineering · Semester 5 · 3 credits · Spring 2026"),
            ("p", "Instructor: Dr. Farhana Rahman. Office: Room 305, CSE Building. Office hours: Sunday and Tuesday, 2:00–4:00 PM. Email: farhana.rahman@university.edu."),
            ("h2", "Course description"),
            ("p", "This course introduces supervised and unsupervised learning. Students implement regression, classification, clustering and model evaluation on real datasets, and learn to reason about when a model should not be trusted."),
            ("h2", "Prerequisites"),
            ("p", "CSE 201 Data Structures with a minimum grade of B, and CSE 204 Discrete Mathematics. Students who have not passed CSE 201 may not sit the final examination."),
            ("h2", "Assessment"),
            ("table", [
                ["Component", "Weight", "Notes"],
                ["Midterm", "30%", "Written, week 7"],
                ["Final", "40%", "Written, 3 hours"],
                ["Lab", "30%", "5 assignments + project"],
                ["Attendance", "required", "minimum 80% to sit the final"],
            ]),
            ("h2", "Weekly plan"),
            ("bullets", [
                "Weeks 1–2: linear and logistic regression; gradient descent",
                "Weeks 3–4: bias–variance, regularisation, cross-validation",
                "Weeks 5–6: decision trees, random forests",
                "Weeks 7–8: support vector machines, kernels",
                "Weeks 9–10: clustering (k-means, hierarchical), PCA",
                "Weeks 11–12: neural networks, convolutional networks",
                "Weeks 13–14: project presentations and revision",
            ]),
            ("h2", "Textbooks"),
            ("bullets", [
                "Aurélien Géron, Hands-On Machine Learning with Scikit-Learn and PyTorch, 3rd edition",
                "Christopher Bishop, Pattern Recognition and Machine Learning (reference)",
            ]),
            ("h2", "Policies"),
            ("p", "Late lab submissions lose 10% per day and are not accepted after three days. Plagiarism in any assignment results in a zero for the component and a report to the departmental academic committee. Makeup exams are granted only for documented medical emergencies approved by the Dean."),
        ],
    },
    {
        "slug": "cse-revised-curriculum-2025",
        "format": "pdf",
        "title_en": "BSc in Computer Science & Engineering — Revised Curriculum 2025",
        "title_bn": None,
        "meta": meta(
            category="new-curriculum",
            department="CSE",
            office="Academic Council",
            effective_from="2025-01-01",
        ),
        "blocks": [
            ("h1", "BSc in CSE — Revised Curriculum 2025"),
            ("p", "Approved by the Academic Council on 14 November 2024 and effective from the Spring 2025 intake. Total requirement: 160 credits over 8 semesters (4 academic years)."),
            ("h2", "Credit distribution"),
            ("table", [
                ["Component", "Credits"],
                ["Core theory courses", "96"],
                ["Laboratory courses", "24"],
                ["Mathematics and basic sciences", "18"],
                ["Departmental electives", "12"],
                ["Final year project / thesis", "10"],
                ["Total", "160"],
            ]),
            ("h2", "Semester load"),
            ("table", [
                ["Semester", "Credits", "Notes"],
                ["1", "19", "Foundation"],
                ["2", "19", "Foundation"],
                ["3", "21", "Core"],
                ["4", "21", "Core"],
                ["5", "20", "Core + electives"],
                ["6", "20", "Core + electives"],
                ["7", "20", "Thesis proposal"],
                ["8", "20", "Thesis defence + internship"],
            ]),
            ("h2", "New in this revision"),
            ("bullets", [
                "CSE 301 Machine Learning is now a core course in semester 5 instead of an elective.",
                "A 3-credit industry internship in semester 8 replaces one elective.",
                "Every student must complete a 10-credit thesis (CSE 495 and CSE 496).",
                "The minimum passing grade for core courses rose from D to C.",
            ]),
            ("h2", "Graduation requirements"),
            ("p", "A student must earn 160 credits with a cumulative grade point average (CGPA) of at least 2.20, pass every core course with at least a C, and clear all library and accounts dues before the transcript is released."),
        ],
    },
    {
        "slug": "cse-prerequisites",
        "format": "txt",
        "title_en": "CSE Course Prerequisites (Spring 2026)",
        "title_bn": "সিএসই কোর্সের পূর্বশর্ত (স্প্রিং ২০২৬)",
        "meta": meta(
            category="prerequisites",
            department="CSE",
            office="Department of CSE",
        ),
        "blocks": [
            ("p", "A student may not register for a course unless every prerequisite has been passed with the minimum grade shown below. Registration is blocked automatically by the student portal."),
            ("table", [
                ["Course", "Title", "Prerequisite", "Minimum grade"],
                ["CSE 301", "Machine Learning", "CSE 201", "B"],
                ["CSE 305", "Database Systems", "CSE 201", "C"],
                ["CSE 402", "Computer Networks", "CSE 305", "C"],
                ["CSE 401", "Software Engineering", "CSE 305", "C"],
                ["CSE 495", "Thesis I", "CSE 401", "C"],
                ["CSE 496", "Thesis II", "CSE 495", "C"],
            ]),
            ("h2", "Students from other departments"),
            ("p", "EEE and BBA students may take CSE 101 and CSE 301 as electives with written permission from the course instructor and their own head of department. The permission slip must reach the CSE office before the end of the first week of classes."),
            ("p", "শর্ত পূরণ না থাকলে রেজিস্ট্রেশন বাতিল হবে এবং কোনো ফি ফেরত দেওয়া হবে না।"),
        ],
    },

    # ------------------------------------------------------------------- notices
    {
        "slug": "final-exam-schedule-spring-2026",
        "format": "pdf",
        "title_en": "Final Examination Schedule — Spring 2026",
        "title_bn": None,
        "meta": meta(
            category="exam-schedule",
            department=None,
            office="Controller of Examinations",
            effective_from="2026-05-01",
        ),
        "blocks": [
            ("h1", "Final Examination Schedule — Spring 2026"),
            ("p", "Issued by the Office of the Controller of Examinations on 15 April 2026. Examinations are held in the Main Academic Building unless another room is listed."),
            ("table", [
                ["Date", "Day", "Time", "Course", "Room"],
                ["10 May 2026", "Sunday", "10:00–13:00", "CSE 201", "402"],
                ["12 May 2026", "Tuesday", "10:00–13:00", "CSE 301", "402"],
                ["12 May 2026", "Tuesday", "14:00–17:00", "CSE 305", "Lab 2"],
                ["14 May 2026", "Thursday", "10:00–13:00", "CSE 402", "201"],
                ["17 May 2026", "Sunday", "10:00–13:00", "CSE 401", "201"],
            ]),
            ("h2", "Instructions for candidates"),
            ("bullets", [
                "Bring your student identity card. Candidates without an ID card must collect a temporary permit from Room 105 at least one day before the examination.",
                "Report to the examination hall twenty minutes before the scheduled start. No candidate is admitted after the first thirty minutes.",
                "Mobile phones, smart watches and any electronic device are prohibited. Possession is treated as an examination offence.",
                "Use of a non-programmable calculator is allowed only where the question paper states it.",
            ]),
            ("h2", "পরীক্ষার নির্দেশনা"),
            ("p", "পরীক্ষার্থীদের অবশ্যই আইডি কার্ড সঙ্গে আনতে হবে। পরীক্ষা শুরুর ২০ মিনিট আগে হলে উপস্থিত হতে হবে। মোবাইল ফোন বা যেকোনো ইলেকট্রনিক ডিভাইস সম্পূর্ণ নিষিদ্ধ।"),
            ("h2", "Conflicts and clashes"),
            ("p", "A student with two examinations at the same time must apply to the Controller's office by 30 April 2026 with a copy of their registration card. Requests after the deadline are not entertained."),
        ],
    },
    {
        "slug": "class-routine-cse-s5",
        "format": "txt",
        "title_en": "Class Routine — CSE Batch 2023-24, Semester 5",
        "title_bn": "ক্লাস রুটিন — সিএসই ব্যাচ ২০২৩-২৪, পঞ্চম সেমিস্টার",
        "meta": meta(
            category="class-routine",
            department="CSE",
            semester=5,
            batch="2023-24",
            office="Department of CSE",
            effective_from="2026-01-11",
        ),
        "blocks": [
            ("p", "Effective from 11 January 2026 until the end of the Spring 2026 semester. Laboratory sections are split into Group A and Group B; check the notice board for your group."),
            ("table", [
                ["Day", "Time", "Course", "Room", "Instructor"],
                ["Sunday", "09:00–10:30", "CSE 301", "402", "Dr. Farhana Rahman"],
                ["Sunday", "11:00–12:30", "CSE 305", "201", "Md. Tanvir Islam"],
                ["Monday", "09:00–12:00", "CSE 305 Lab (A)", "Lab 2", "Md. Tanvir Islam"],
                ["Tuesday", "09:00–10:30", "CSE 402", "201", "Dr. Nazmul Huda"],
                ["Tuesday", "14:00–16:00", "CSE 301 Office Hour", "305", "Dr. Farhana Rahman"],
                ["Wednesday", "09:00–12:00", "CSE 305 Lab (B)", "Lab 2", "Md. Tanvir Islam"],
                ["Thursday", "10:00–11:30", "CSE 401", "201", "Dr. Shirin Akter"],
            ]),
            ("h2", "নোটিশ"),
            ("p", "ক্লাস রুটিনে কোনো পরিবর্তন হলে বিভাগীয় নোটিশ বোর্ডে এবং বিশ্ববিদ্যালয়ের ওয়েবসাইটে জানানো হবে।"),
            ("p", "Friday and Saturday are non-teaching days. Any makeup class will be announced at least 48 hours in advance by the course instructor."),
        ],
    },
    {
        "slug": "room-change-cse301-final",
        "format": "txt",
        "title_en": "Room Change Notice — CSE 301 Final Examination",
        "title_bn": "কক্ষ পরিবর্তনের নোটিশ — সিএসই ৩০১ ফাইনাল পরীক্ষা",
        "meta": meta(
            category="room-change",
            department="CSE",
            course_code="CSE-301",
            batch="2023-24",
            office="Controller of Examinations",
            effective_from="2026-05-07",
        ),
        "blocks": [
            ("p", "Date: 7 May 2026. This notice supersedes the room listed in the Final Examination Schedule issued on 15 April 2026."),
            ("p", "The CSE 301 Machine Learning final examination on 12 May 2026 will now be held in Room 305, not Room 402. The date and time are unchanged: Tuesday, 12 May 2026, 10:00–13:00."),
            ("h2", "কারণ ও নির্দেশনা"),
            ("p", "১২ মে ২০২৬ তারিখে সিএসই ৩০১ (মেশিন লার্নিং) ফাইনাল পরীক্ষা ৪০২ নম্বর কক্ষের পরিবর্তে ৩০৫ নম্বর কক্ষে অনুষ্ঠিত হবে। তারিখ ও সময় অপরিবর্তিত থাকবে।"),
            ("p", "Students should check this notice board again on the morning of the examination. The Controller's office regrets the inconvenience caused by the renovation of Room 402."),
        ],
    },
    {
        "slug": "makeup-class-cse402",
        "format": "txt",
        "title_en": "Makeup Class Notice — CSE 402 Computer Networks",
        "title_bn": "মেকআপ ক্লাসের নোটিশ — সিএসই ৪০২ কম্পিউটার নেটওয়ার্ক",
        "meta": meta(
            category="makeup-class",
            department="CSE",
            course_code="CSE-402",
            semester=5,
            batch="2023-24",
            office="Department of CSE",
            effective_from="2026-05-03",
        ),
        "blocks": [
            ("p", "The CSE 402 class cancelled on 27 April 2026 will be made up on Sunday, 3 May 2026 from 2:00 PM to 3:30 PM in Room 201."),
            ("p", "Attendance is compulsory and will be counted towards the 80% requirement. Students with a laboratory clash must inform the instructor by email before 1 May 2026."),
            ("h2", "বাংলা নোটিশ"),
            ("p", "২৭ এপ্রিল ২০২৬ তারিখে বাতিল হওয়া সিএসই ৪০২ ক্লাসের মেকআপ ক্লাস ৩ মে ২০২৬, রবিবার দুপুর ২টা থেকে ৩টা ৩০ মিনিটে ২০১ নম্বর কক্ষে অনুষ্ঠিত হবে।"),
        ],
    },

    # ---------------------------------------------------------------------- fees
    {
        "slug": "semester-fee-2025-26",
        "format": "docx",
        "title_en": "Semester Fee Structure 2025–2026",
        "title_bn": "সেমিস্টার ফি কাঠামো ২০২৫–২০২৬",
        "meta": meta(
            category="semester-fee",
            department="ACCOUNTS",
            office="Accounts Office",
            effective_from="2025-08-01",
        ),
        "blocks": [
            ("h1", "What you pay each semester"),
            ("p", "The figures below apply to the 2025–2026 academic year. Fees are payable at the beginning of each semester and are not refundable after the second week of classes."),
            ("table", [
                ["Programme", "Tuition (BDT)", "Lab / studio (BDT)", "Total (BDT)"],
                ["BSc in CSE", "42,500", "3,000", "45,500"],
                ["BSc in EEE", "40,000", "3,500", "43,500"],
                ["BBA", "38,000", "0", "38,000"],
                ["BA in English", "32,000", "0", "32,000"],
            ]),
            ("h2", "Payment deadlines"),
            ("table", [
                ["Semester", "Deadline", "Late fine"],
                ["Spring 2026", "20 January 2026", "BDT 500"],
                ["Summer 2026", "20 May 2026", "BDT 500"],
                ["Fall 2025", "20 August 2025", "BDT 500"],
            ]),
            ("p", "After the deadline a flat fine of BDT 500 applies. From the eighth day after the deadline an additional BDT 100 per day is charged. A student with dues outstanding for more than 30 days is dropped from the semester roll and must apply for readmission."),
            ("h2", "How to pay"),
            ("bullets", [
                "Bank deposit to the university account at any branch of Sonali Bank, then upload the slip in the student portal.",
                "bKash merchant payment to 01700-000000 (merchant account). Include your student ID in the reference field.",
                "Nagad or Rocket using the same merchant number.",
                "Cash at the Accounts Office counter, Room 108, Sunday–Thursday 9:00 AM–3:00 PM.",
            ]),
            ("p", "Keep the payment slip until the end of the semester. The Accounts Office clears portal dues within two working days of receiving a valid slip. Questions: accounts@university.edu or Room 108."),
            ("h2", "বাংলা সারসংক্ষেপ"),
            ("p", "সিএসই প্রোগ্রামের সেমিস্টার ফি ৪২,৫০০ টাকা এবং ল্যাব ফি ৩,০০০ টাকা, মোট ৪৫,৫০০ টাকা। স্প্রিং ২০২৬ সেমিস্টারের ফি ২০ জানুয়ারি ২০২৬ তারিখের মধ্যে পরিশোধ করতে হবে। বিলম্বে ৫০০ টাকা জরিমানা এবং অষ্টম দিন থেকে প্রতিদিন অতিরিক্ত ১০০ টাকা জরিমানা প্রযোজ্য হবে।"),
        ],
    },
    {
        "slug": "late-fine-policy",
        "format": "txt",
        "title_en": "Late Payment and Fine Policy",
        "title_bn": "বিলম্ব ফি ও জরিমানা নীতি",
        "meta": meta(
            category="fine-policy",
            department="ACCOUNTS",
            office="Accounts Office",
        ),
        "blocks": [
            ("h2", "জরিমানার নিয়ম"),
            ("p", "নির্ধারিত তারিখের মধ্যে সেমিস্টার ফি পরিশোধ না করলে ৫০০ টাকা ফ্ল্যাট জরিমানা ধার্য হবে। নির্ধারিত তারিখের অষ্টম দিন থেকে প্রতিদিন অতিরিক্ত ১০০ টাকা জরিমানা যোগ হবে।"),
            ("p", "ফি বকেয়া থাকলে পরীক্ষার প্রবেশপত্র ইস্যু করা হবে না, ফলাফল আটকে রাখা হবে এবং ট্রান্সক্রিপ্ট দেওয়া হবে না।"),
            ("h2", "Semester drop"),
            ("p", "If dues remain unpaid for 30 days after the deadline, the student is dropped from the semester roll (semester drop). Readmission requires a written application to the Registrar, payment of all arrears and the fine, plus a readmission fee of BDT 2,000."),
            ("h2", "Waiver and instalments"),
            ("p", "Students facing genuine hardship may apply to the Accounts Office for a two-instalment plan before the deadline. The first instalment must be at least 60% of the total. Applications submitted after the deadline are not considered."),
            ("p", "জরিমানা মওকুফের আবেদন ফি পরিশোধের শেষ তারিখের আগে হিসাব অফিসে জমা দিতে হবে।"),
        ],
    },
    {
        "slug": "merit-scholarship-2026",
        "format": "docx",
        "title_en": "Merit Scholarship Circular 2026",
        "title_bn": "মেধা বৃত্তি বিজ্ঞপ্তি ২০২৬",
        "meta": meta(
            category="scholarship",
            department="ACCOUNTS",
            office="Accounts Office",
            effective_from="2026-01-15",
        ),
        "blocks": [
            ("h1", "মেধা বৃত্তি ২০২৬"),
            ("p", "২০২৬ শিক্ষাবর্ষে মেধাবী শিক্ষার্থীদের জন্য বিশ্ববিদ্যালয়ের মেধা বৃত্তি প্রদান করা হবে। প্রতি বিভাগে সর্বোচ্চ ১০ জন শিক্ষার্থী নির্বাচিত হবে।"),
            ("h2", "যোগ্যতা"),
            ("bullets", [
                "কমপক্ষে ৩.৭৫ সিজিপিএ (চলমান সেমিস্টারসহ)।",
                "কোনো কোর্সে ফেল বা ইনকমপ্লিট থাকা যাবে না।",
                "ক্লাসে উপস্থিতি কমপক্ষে ৮৫ শতাংশ হতে হবে।",
                "কোনো শাস্তিমূলক ব্যবস্থা বা পরীক্ষায় অসদাচরণের রেকর্ড থাকা যাবে না।",
            ]),
            ("h2", "সুবিধা"),
            ("table", [
                ["Position", "Waiver", "Duration"],
                ["1st in department", "100% tuition", "2 semesters"],
                ["2nd–5th", "50% tuition", "2 semesters"],
                ["6th–10th", "25% tuition", "1 semester"],
            ]),
            ("p", "বৃত্তির মধ্যে ল্যাব ফি, আবাসন ফি বা পরিবহন ফি অন্তর্ভুক্ত নয়।"),
            ("h2", "আবেদন প্রক্রিয়া"),
            ("p", "আবেদন ফরম বিভাগীয় অফিস থেকে সংগ্রহ করতে হবে অথবা ওয়েবসাইট থেকে ডাউনলোড করতে হবে। ফরমের সঙ্গে সর্বশেষ ট্রান্সক্রিপ্ট, উপস্থিতির সারসংক্ষেপ এবং একটি পাসপোর্ট সাইজের ছবি জমা দিতে হবে।"),
            ("p", "আবেদনের শেষ তারিখ: ২৮ ফেব্রুয়ারি ২০২৬, বিকেল ৪টা। বিলম্বিত আবেদন গ্রহণ করা হবে না। ফলাফল ২০ মার্চ ২০২৬ তারিখে বিভাগীয় নোটিশ বোর্ডে প্রকাশ করা হবে।"),
        ],
    },

    # ----------------------------------------------------------------- admin SOP
    {
        "slug": "transcript-procedure",
        "format": "pdf",
        "title_en": "Transcript and Certificate Request Procedure",
        "title_bn": None,
        "meta": meta(
            category="transcript",
            office="Registrar Office",
        ),
        "blocks": [
            ("h1", "Transcript and Certificate Request"),
            ("p", "The Registrar's Office issues official transcripts, provisional certificates and medium-of-instruction letters. Requests are accepted at Room 105, Sunday to Thursday, 9:00 AM to 3:00 PM."),
            ("h2", "What to bring"),
            ("bullets", [
                "Completed transcript request form (download from the university portal or collect at Room 105).",
                "Original payment slip from the Accounts Office.",
                "Photocopy of your student identity card or national ID.",
                "For a third-party delivery: an authorisation letter signed by the student.",
            ]),
            ("h2", "Fees and processing time"),
            ("table", [
                ["Service", "Fee (BDT)", "Working days"],
                ["Official transcript (per copy)", "1,000", "5"],
                ["Additional copy in the same request", "500", "5"],
                ["Provisional certificate", "500", "3"],
                ["Medium of instruction letter", "300", "2"],
                ["Courier within Bangladesh", "200", "5 + courier"],
            ]),
            ("p", "Processing time starts on the next working day after a complete application is received. Incomplete applications are returned and the clock restarts when they are resubmitted."),
            ("h2", "Important"),
            ("p", "Transcripts are withheld if library books are outstanding or tuition dues remain unpaid. The Registrar's Office cannot waive dues; clear them at the Accounts Office first. For urgent processing (48 hours) a surcharge of BDT 1,000 applies and must be approved by the Registrar."),
            ("p", "ট্রান্সক্রিপ্টের জন্য আবেদন ফরম, ফি জমার স্লিপ এবং আইডি কার্ডের ফটোকপি নিয়ে ১০৫ নম্বর কক্ষে জমা দিতে হবে।"),
        ],
    },
    {
        "slug": "id-card-replacement",
        "format": "txt",
        "title_en": "Lost Student ID Card — Replacement Procedure",
        "title_bn": "হারানো আইডি কার্ড পুনরায় ইস্যু করার নিয়ম",
        "meta": meta(
            category="id-card",
            office="Registrar Office",
        ),
        "blocks": [
            ("h2", "Steps"),
            ("bullets", [
                "File a general diary (GD) at the nearest police station and keep the copy.",
                "Collect the ID replacement form from Room 105 or the student portal.",
                "Attach two passport-size photographs, the GD copy and a photocopy of the national ID.",
                "Pay BDT 500 at the Accounts Office and attach the slip.",
                "Submit the complete file at Room 105. The new card is ready in 3 working days.",
            ]),
            ("h2", "Temporary card"),
            ("p", "A temporary identity slip valid for 15 days is issued immediately at no cost, so that you can sit examinations. It must be renewed once if the permanent card is delayed, and it does not replace the original card for library borrowing."),
            ("h2", "বাংলা নির্দেশনা"),
            ("p", "আইডি কার্ড হারালে থানায় জিডি করে তার কপি, জাতীয় পরিচয়পত্রের ফটোকপি, দুই কপি ছবি এবং ৫০০ টাকার ফি জমার স্লিপসহ ১০৫ নম্বর কক্ষে আবেদন করতে হবে। তিন কার্যদিবসের মধ্যে নতুন কার্ড পাওয়া যাবে।"),
        ],
    },
    {
        "slug": "medical-leave-policy",
        "format": "docx",
        "title_en": "Medical Leave and Makeup Examination Policy",
        "title_bn": "মেডিকেল ছুটি ও মেকআপ পরীক্ষার নীতি",
        "meta": meta(
            category="medical-leave",
            office="Registrar Office",
        ),
        "blocks": [
            ("h1", "মেডিকেল ছুটি"),
            ("p", "অসুস্থতার কারণে ক্লাসে অনুপস্থিত থাকলে চিকিৎসকের সনদসহ নির্ধারিত ফরমে আবেদন করতে হবে।"),
            ("h2", "ছুটির সীমা"),
            ("table", [
                ["Duration", "Approval authority", "Documents"],
                ["1–15 days", "Department head", "Medical certificate"],
                ["16–30 days", "Dean of the faculty", "Hospital records + certificate"],
                ["More than 30 days", "Academic Council", "Full medical board report"],
            ]),
            ("p", "ছুটি শেষ হওয়ার পর সাত কার্যদিবসের মধ্যে চিকিৎসকের মূল সনদ এবং আবেদনপত্র জমা দিতে হবে।"),
            ("h2", "Makeup examination"),
            ("p", "A student who misses a final examination for a documented medical reason may apply for a makeup examination within seven days of the scheduled paper. The application must include the medical certificate, the hospital discharge record, and a recommendation from the department head. Approval is granted by the Controller of Examinations."),
            ("p", "A makeup examination is not automatic. Missing an examination without an approved application results in an F for that course, and the student must retake it in a later semester."),
        ],
    },

    # ---------------------------------------------------------------- past papers
    {
        "slug": "cse301-final-spring-2025",
        "format": "pdf",
        "title_en": "CSE 301 Machine Learning — Final Examination, Spring 2025",
        "title_bn": None,
        "meta": meta(
            category="final",
            department="CSE",
            course_code="CSE-301",
            office="Department of CSE",
        ),
        "blocks": [
            ("h1", "CSE 301: Machine Learning"),
            ("p", "Final Examination · Spring 2025 · Time: 3 hours · Full marks: 70"),
            ("p", "Answer any five of the seven questions. Each question carries 14 marks. Calculators are permitted; no electronic devices with network capability."),
            ("h2", "Question 1 — Regression (14 marks)"),
            ("p", "(a) Derive the normal equation for ordinary least squares and state the condition under which it is not invertible. (6 marks)"),
            ("p", "(b) Ridge regression adds a penalty term. Explain how this changes the bias–variance trade-off. (4 marks)"),
            ("p", "(c) A model achieves training error 0.01 and validation error 0.42. Diagnose the problem and suggest two remedies. (4 marks)"),
            ("h2", "Question 2 — Classification (14 marks)"),
            ("p", "(a) Explain why accuracy is misleading on a dataset with 99% negative examples. (4 marks)"),
            ("p", "(b) Draw the confusion matrix for a binary classifier and define precision and recall from it. (5 marks)"),
            ("p", "(c) Compute precision, recall and F1 for TP=40, FP=10, FN=20, TN=930. (5 marks)"),
            ("h2", "Question 3 — Support vector machines (14 marks)"),
            ("p", "(a) Define the margin and explain the role of support vectors. (5 marks)"),
            ("p", "(b) What does the kernel trick accomplish? Give one example of a kernel function. (5 marks)"),
            ("p", "(c) Why does the soft-margin formulation introduce slack variables? (4 marks)"),
            ("h2", "Question 4 — Clustering (14 marks)"),
            ("p", "(a) Describe the k-means algorithm and its convergence criterion. (6 marks)"),
            ("p", "(b) Give two limitations of k-means and one algorithm that addresses each. (8 marks)"),
            ("h2", "Question 5 — Neural networks (14 marks)"),
            ("p", "(a) Explain backpropagation in one paragraph without equations. (5 marks)"),
            ("p", "(b) Why is a non-linear activation function necessary in a multi-layer network? (4 marks)"),
            ("p", "(c) Describe two regularisation techniques used for deep networks. (5 marks)"),
            ("h2", "Question 6 — Evaluation (14 marks)"),
            ("p", "Design a cross-validation protocol for a dataset of 900 samples where 200 belong to a minority class. Specify the number of folds, how you stratify, and how you would detect overfitting. Justify each choice. (14 marks)"),
            ("h2", "Question 7 — Ethics (14 marks)"),
            ("p", "A university plans to use a machine learning model to shortlist scholarship applicants. Discuss two sources of bias, one evaluation metric that could hide unfairness, and one governance measure the university should adopt. (14 marks)"),
        ],
    },
    {
        "slug": "thesis-guidelines",
        "format": "docx",
        "title_en": "Undergraduate Thesis Guidelines (CSE 495 / CSE 496)",
        "title_bn": None,
        "meta": meta(
            category="thesis-guideline",
            department="CSE",
            course_code="CSE-495",
            semester=7,
            office="Department of CSE",
        ),
        "blocks": [
            ("h1", "Thesis process"),
            ("p", "Every BSc CSE student completes a two-semester thesis worth 10 credits: CSE 495 (proposal) in semester 7 and CSE 496 (implementation and defence) in semester 8."),
            ("h2", "Timeline"),
            ("table", [
                ["When", "Milestone"],
                ["Week 2, semester 7", "Supervisor allocation confirmed"],
                ["Week 8, semester 7", "Proposal defence (15 minutes + questions)"],
                ["Week 14, semester 7", "Revised proposal submitted to the department"],
                ["Week 10, semester 8", "Progress defence"],
                ["Week 14, semester 8", "Final defence and hard-bound copy"],
            ]),
            ("h2", "Supervisor allocation"),
            ("p", "Students with a CGPA of 3.50 or above may approach a supervisor directly in the first week. Others are allocated by the thesis committee based on expressed preferences and faculty load. A faculty member supervises at most six groups per academic year."),
            ("h2", "Formatting"),
            ("bullets", [
                "60 to 80 pages, excluding appendices.",
                "Times New Roman 12 pt, 1.5 line spacing, 1 inch margins.",
                "A4 paper, printed single-sided for the defence copy.",
                "Similarity index must be below 15% as reported by the departmental Turnitin account.",
                "Include a signed declaration and a supervisor's approval page.",
            ]),
            ("h2", "Grading"),
            ("p", "The defence panel awards marks for problem definition (20%), literature review (20%), methodology (25%), results and validation (25%), and presentation (10%). A group scoring below 40% must resubmit in the next semester."),
        ],
    },

    # -------------------------------------------------------------------- campus
    {
        "slug": "bus-routes",
        "format": "txt",
        "title_en": "University Bus Routes and Timings",
        "title_bn": "বিশ্ববিদ্যালয় বাসের রুট ও সময়সূচি",
        "meta": meta(
            category="transport",
            department="REGISTRAR",
            office="Transport Office",
            effective_from="2026-01-11",
        ),
        "blocks": [
            ("p", "Buses run on three routes on teaching days. Students must show a valid identity card when boarding. Seats are not reserved."),
            ("table", [
                ["Route", "Morning departure", "Campus arrival", "Return departure"],
                ["A — Mirpur 10", "7:00 AM", "8:05 AM", "4:30 PM"],
                ["B — Uttara Sector 7", "7:15 AM", "8:10 AM", "4:30 PM"],
                ["C — Dhanmondi 27", "7:30 AM", "8:15 AM", "4:30 PM"],
            ]),
            ("p", "The return bus leaves from the main gate fifteen minutes after the last class ends on Friday make-up days. There is no bus service on Friday or Saturday, or on public holidays."),
            ("h2", "Passes and fares"),
            ("p", "A monthly pass costs BDT 1,200 and is sold at the Transport Office, Room 112, from the 25th to the 5th of each month. A single trip without a pass costs BDT 40. Lost passes are not replaced free of charge."),
            ("h2", "বাংলা নির্দেশনা"),
            ("p", "বাসে ওঠার সময় বৈধ আইডি কার্ড দেখাতে হবে। মাসিক পাস ১,২০০ টাকা, পরিবহন অফিস (কক্ষ ১১২) থেকে ২৫ তারিখ থেকে ৫ তারিখ পর্যন্ত পাওয়া যাবে। শুক্র ও শনিবার বাস চলাচল বন্ধ থাকে।"),
        ],
    },
    {
        "slug": "library-rules",
        "format": "docx",
        "title_en": "Library Rules and Opening Hours",
        "title_bn": "গ্রন্থাগারের নিয়ম ও খোলার সময়",
        "meta": meta(
            category="library",
            department="LIBRARY",
            office="Library",
        ),
        "blocks": [
            ("h1", "গ্রন্থাগার"),
            ("p", "কেন্দ্রীয় গ্রন্থাগার দ্বিতীয় তলায় অবস্থিত। গ্রন্থাগারে প্রবেশের সময় আইডি কার্ড দেখাতে হবে।"),
            ("h2", "Opening hours"),
            ("table", [
                ["Day", "Hours"],
                ["Sunday – Thursday", "8:00 AM – 8:00 PM"],
                ["Saturday", "9:00 AM – 4:00 PM"],
                ["Friday", "Closed"],
                ["Examination weeks", "8:00 AM – 10:00 PM"],
            ]),
            ("h2", "Borrowing"),
            ("table", [
                ["Member", "Books", "Duration"],
                ["Student", "3", "14 days"],
                ["Teacher", "5", "30 days"],
                ["Staff", "2", "14 days"],
            ]),
            ("p", "A book may be renewed twice online if nobody has reserved it. Reference books, journals and theses are reading-room only and may not be taken out."),
            ("h2", "Fines and conduct"),
            ("p", "Overdue books incur BDT 10 per day per book. A lost book must be replaced with a new copy of the same edition or the current market price plus a BDT 200 processing fee. Silence is required; food, drinks and phone calls are not permitted inside the reading room."),
            ("p", "গ্রন্থাগারে বই ফেরত দিতে দেরি হলে প্রতিদিন প্রতি বইয়ে ১০ টাকা জরিমানা। বই হারালে একই সংস্করণের নতুন কপি দিতে হবে।"),
        ],
    },
    {
        "slug": "holiday-circular-eid-2026",
        "format": "txt",
        "title_en": "Holiday Circular — Eid-ul-Fitr 2026",
        "title_bn": "ঈদুল ফিতর উপলক্ষে ছুটির বিজ্ঞপ্তি ২০২৬",
        "meta": meta(
            category="holiday",
            department="REGISTRAR",
            office="Registrar Office",
            effective_from="2026-03-20",
            # Keep the circular retrievable after the holiday: it is a demo
            # question, and expiry is about "is this still the current notice",
            # not "has the date passed".
            expires_at="2026-12-31",
        ),
        "blocks": [
            ("p", "The university will remain closed for Eid-ul-Fitr from Friday, 20 March 2026 to Saturday, 28 March 2026. Classes and examinations resume on Sunday, 29 March 2026."),
            ("p", "The library will remain closed during this period. The Accounts Office will be open on 23 and 24 March from 10:00 AM to 1:00 PM for fee collection only."),
            ("h2", "বাংলা বিজ্ঞপ্তি"),
            ("p", "ঈদুল ফিতর উপলক্ষে ২০ মার্চ ২০২৬ (শুক্রবার) থেকে ২৮ মার্চ ২০২৬ (শনিবার) পর্যন্ত বিশ্ববিদ্যালয় বন্ধ থাকবে। ২৯ মার্চ ২০২৬ (রবিবার) থেকে ক্লাস ও পরীক্ষা যথারীতি শুরু হবে। গ্রন্থাগার বন্ধ থাকবে।"),
            ("p", "হল ও হোস্টেলের আবাসিক শিক্ষার্থীদের জন্য খাবার ও নিরাপত্তা ব্যবস্থা চালু থাকবে। জরুরি যোগাযোগ: হোস্টেল প্রভোস্ট, কক্ষ ২০৪।"),
        ],
    },
]


def render(doc: dict, out_root: Path) -> Path:
    category = doc["meta"]["category"]
    folder = out_root / category
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{doc['slug']}.{doc['format']}"
    if doc["format"] == "pdf":
        render_pdf(doc, target)
    elif doc["format"] == "docx":
        render_docx(doc, target)
    elif doc["format"] == "txt":
        render_txt(doc, target)
    else:
        raise ValueError(f"unknown format {doc['format']}")
    return target


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args()

    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)

    manifest = []
    for doc in DOCS:
        path = render(doc, out_root)
        entry = {
            "file": str(path.relative_to(out_root)).replace("\\", "/"),
            "title_en": doc["title_en"],
            "title_bn": doc.get("title_bn"),
            **doc["meta"],
        }
        manifest.append(entry)
        print(f"  + {entry['file']:<46} {doc['format']}")

    (out_root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n{len(manifest)} documents written to {out_root}")
    print(f"manifest: {out_root / 'manifest.json'}")


if __name__ == "__main__":
    main()
