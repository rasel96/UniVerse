-- Seed: departments + category taxonomy
-- Idempotent. Safe to re-run.
-- User accounts are seeded by scripts/seed.py (needs password hashing).

INSERT INTO departments (code, name_en, name_bn, is_academic) VALUES
    ('CSE',      'Computer Science & Engineering', 'কম্পিউটার সায়েন্স অ্যান্ড ইঞ্জিনিয়ারিং', TRUE),
    ('EEE',      'Electrical & Electronic Engineering', 'ইলেকট্রিক্যাল অ্যান্ড ইলেকট্রনিক ইঞ্জিনিয়ারিং', TRUE),
    ('BBA',      'Business Administration', 'ব্যবসায় প্রশাসন', TRUE),
    ('ENG',      'English', 'ইংরেজি', TRUE),
    ('REGISTRAR','Registrar Office', 'রেজিস্ট্রার অফিস', FALSE),
    ('ACCOUNTS', 'Accounts Office', 'হিসাব অফিস', FALSE),
    ('EXAM',     'Examination Controller', 'পরীক্ষা নিয়ন্ত্রক', FALSE),
    ('LIBRARY',  'Library', 'গ্রন্থাগার', FALSE),
    ('HOSTEL',   'Hall & Hostel Administration', 'হল ও হোস্টেল প্রশাসন', FALSE)
ON CONFLICT (code) DO NOTHING;


-- Parent categories ----------------------------------------------------------

INSERT INTO categories (slug, name_en, name_bn, allowed_upload_roles, display_order) VALUES
    ('curriculum',  'Curriculum & Syllabus',        'কারিকুলাম ও সিলেবাস',        '{ADMIN,TEACHER}',      10),
    ('notices',     'Academic Notices & Routine',   'একাডেমিক নোটিশ ও রুটিন',     '{ADMIN,TEACHER,STAFF}',20),
    ('fees',        'Accounts, Fees & Waivers',     'হিসাব, ফি ও মওকুফ',          '{ADMIN,STAFF}',        30),
    ('admin-sop',   'Administrative SOPs & Forms',  'প্রশাসনিক এসওপি ও ফরম',      '{ADMIN,STAFF}',        40),
    ('past-papers', 'Exam Prep & Past Papers',      'পরীক্ষা প্রস্তুতি ও পুরনো প্রশ্ন', '{ADMIN,TEACHER}', 50),
    ('campus',      'Campus Life & Facilities',     'ক্যাম্পাস জীবন ও সুবিধা',      '{ADMIN,STAFF}',        60),
    ('study-hub',   'Study Hub & Peer Resources',   'স্টাডি হাব ও শিক্ষার্থী রিসোর্স', '{ADMIN,TEACHER,STAFF,STUDENT}', 70)
ON CONFLICT (slug) DO NOTHING;


-- Sub-categories -------------------------------------------------------------

INSERT INTO categories (slug, parent_id, name_en, name_bn, allowed_upload_roles, display_order)
SELECT v.slug, p.id, v.name_en, v.name_bn, v.roles::user_role[], v.ord
FROM (VALUES
    -- Curriculum
    ('new-curriculum',   'curriculum',  'New Curriculum',        'নতুন কারিকুলাম',          '{ADMIN,TEACHER}', 10),
    ('course-outline',   'curriculum',  'Course Outline',        'কোর্স আউটলাইন',           '{ADMIN,TEACHER}', 20),
    ('prerequisites',    'curriculum',  'Prerequisites',         'পূর্বশর্ত',                '{ADMIN,TEACHER}', 30),
    ('lab-manual',       'curriculum',  'Lab Manual',            'ল্যাব ম্যানুয়াল',          '{ADMIN,TEACHER}', 40),
    -- Notices
    ('class-routine',    'notices',     'Class Routine',         'ক্লাস রুটিন',              '{ADMIN,TEACHER,STAFF}', 10),
    ('exam-schedule',    'notices',     'Exam Schedule',         'পরীক্ষার সময়সূচি',        '{ADMIN,TEACHER,STAFF}', 20),
    ('room-change',      'notices',     'Room Change',           'রুম পরিবর্তন',            '{ADMIN,TEACHER,STAFF}', 30),
    ('makeup-class',     'notices',     'Makeup Class',          'মেকআপ ক্লাস',             '{ADMIN,TEACHER}', 40),
    -- Fees
    ('semester-fee',     'fees',        'Semester Fee',          'সেমিস্টার ফি',            '{ADMIN,STAFF}', 10),
    ('fine-policy',      'fees',        'Fine Policy',           'জরিমানা নীতি',             '{ADMIN,STAFF}', 20),
    ('payment-slip',     'fees',        'Payment Slip',          'পেমেন্ট স্লিপ',            '{ADMIN,STAFF}', 30),
    ('scholarship',      'fees',        'Scholarship & Stipend', 'বৃত্তি ও স্টাইপেন্ড',      '{ADMIN,STAFF}', 40),
    -- Admin SOP
    ('transcript',       'admin-sop',   'Transcript & Certificate','ট্রান্সক্রিপ্ট ও সার্টিফিকেট','{ADMIN,STAFF}', 10),
    ('id-card',          'admin-sop',   'ID Card',               'আইডি কার্ড',               '{ADMIN,STAFF}', 20),
    ('semester-drop',    'admin-sop',   'Semester Drop',         'সেমিস্টার ড্রপ',          '{ADMIN,STAFF}', 30),
    ('medical-leave',    'admin-sop',   'Medical Leave',         'মেডিকেল ছুটি',             '{ADMIN,STAFF}', 40),
    -- Past papers
    ('midterm',          'past-papers', 'Midterm Papers',        'মিডটার্ম প্রশ্ন',          '{ADMIN,TEACHER}', 10),
    ('final',            'past-papers', 'Final Papers',          'ফাইনাল প্রশ্ন',            '{ADMIN,TEACHER}', 20),
    ('rubric',           'past-papers', 'Grading Rubric',        'মূল্যায়ন রুব্রিক',        '{ADMIN,TEACHER}', 30),
    ('thesis-guideline', 'past-papers', 'Thesis Guideline',      'থিসিস নির্দেশিকা',        '{ADMIN,TEACHER}', 40),
    -- Campus
    ('transport',        'campus',      'Transport',             'পরিবহন',                   '{ADMIN,STAFF}', 10),
    ('hostel',           'campus',      'Hall & Hostel',         'হল ও হোস্টেল',             '{ADMIN,STAFF}', 20),
    ('library',          'campus',      'Library Rules',         'গ্রন্থাগার নিয়ম',          '{ADMIN,STAFF}', 30),
    ('holiday',          'campus',      'Holiday Circular',      'ছুটির সার্কুলার',          '{ADMIN,STAFF}', 40),
    -- Study Hub (Student-uploadable peer resources)
    ('lecture-notes',      'study-hub', 'Lecture Notes & Slides','লেকচার নোট ও স্লাইড',      '{ADMIN,TEACHER,STAFF,STUDENT}', 10),
    ('lab-guides',         'study-hub', 'Lab Guides & Reports',  'ল্যাব গাইড ও রিপোর্ট',     '{ADMIN,TEACHER,STAFF,STUDENT}', 20),
    ('shared-past-papers', 'study-hub', 'Shared Past Questions', 'শেয়ার্ড পুরনো প্রশ্ন',     '{ADMIN,TEACHER,STAFF,STUDENT}', 30),
    ('student-guides',     'study-hub', 'Student Guides & Tips', 'শিক্ষার্থী গাইড ও টিপস',  '{ADMIN,TEACHER,STAFF,STUDENT}', 40)
) AS v(slug, parent_slug, name_en, name_bn, roles, ord)
JOIN categories p ON p.slug = v.parent_slug
ON CONFLICT (slug) DO NOTHING;
