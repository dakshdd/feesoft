from academic_scope import academic_scope, roster_scope
from flask import Blueprint, render_template, redirect, url_for, request, session
from db import master_col
from exam_result_policy import calculate, expected_subjects
# DAKSH GROUP PRINT BRANDING
from school_wing_print import print_branding

report_card_bp = Blueprint("report_card_bp", __name__)


def admin_required():
    return session.get("user") and session.get("role") == "admin"


def teacher_required():
    return session.get("teacher_logged_in") and session.get("role") == "teacher"


def get_result(marks, expected=None):
    # Explicit expected subjects are supplied by every live report.
    if expected is None:
        from exam_result_policy import DEFAULT_SUBJECTS
        expected=DEFAULT_SUBJECTS
    return calculate(marks,expected)


CLASSES = [
    "NURSERY", "LKG", "UKG",
    "1st", "2nd", "3rd", "4th", "5th",
    "6th", "7th", "8th", "9th", "10th",
    "11th", "12th"
]

SECTIONS = ["A", "B", "C"]


# ================= REPORT CARD HOME =================

@report_card_bp.route("/report-card")
def report_card_home():

    mc = master_col.database["marks"]

    if admin_required():
        cls = request.args.get("class", "").strip()
        sec = request.args.get("section", "").strip()
        classes = list(dict.fromkeys(CLASSES + sorted(str(v) for v in master_col.database.student_sessions.distinct("class",roster_scope()) if v)))
        sections = list(dict.fromkeys(SECTIONS + sorted(str(v) for v in master_col.database.student_sessions.distinct("sec",roster_scope()) if v)))
    elif teacher_required():
        cls = str(session.get("teacher_class", "")).strip()
        sec = str(session.get("teacher_section", "")).strip()
        classes, sections = CLASSES, SECTIONS
    else:
        return redirect(url_for("login"))
    students = list(master_col.database.student_sessions.find({**roster_scope(),"class": cls, "sec": sec}).sort("student_name", 1)) if cls and sec else []
    exams = sorted({m["exam"] for student in students for m in mc.find({**academic_scope(),
        "adm_code": student.get("adm_code"),
        **academic_scope()
    }) if isinstance(m.get("exam"), str) and m["exam"].strip() and student.get("adm_code")})
    return render_template("report_card.html", students=students, exams=exams,
        classes=classes, sections=sections, selected_class=cls, selected_section=sec,
        teacher_class=cls if teacher_required() else "", teacher_section=sec if teacher_required() else "")


# ================= SINGLE REPORT CARD =================

@report_card_bp.route("/report-card/view/<adm_code>")
def view_report_card(adm_code):

    # ================= ADMIN =================

    if admin_required():

        student = master_col.database.student_sessions.find_one({**roster_scope(),
            "adm_code": adm_code
        })

        if not student:
            return "Student not found", 404

    # ================= TEACHER =================

    elif teacher_required():

        # Teacher can ONLY access assigned class + section
        cls = str(session.get("teacher_class", "")).strip()
        sec = str(session.get("teacher_section", "")).strip()

        student = master_col.database.student_sessions.find_one({**roster_scope(),
            "adm_code": adm_code,
            "class": cls,
            "sec": sec
        })

        if not student:
            return "Access denied / Student not found", 404

    else:
        return redirect(url_for("login"))

    mc = master_col.database["marks"]

    exam = request.args.get("exam", "").strip()

    exam_docs = list(
        mc.find({**academic_scope(),
            "adm_code": adm_code
        })
    )

    exams = sorted(set(
        str(x.get("exam", "")).strip()
        for x in exam_docs
        if x.get("exam")
    ))

    if not exam and exams:
        exam = exams[0]

    marks = list(
        mc.find({**academic_scope(),
            "adm_code": adm_code,
            "exam": exam,
            **academic_scope()
        }).sort("subject", 1)
    )

    total, maximum, percentage, grade, result = get_result(marks,expected_subjects(master_col.database,academic_scope(),student.get("class")))

    return render_template(
        "report_card_view.html",
        school_brand=print_branding(master_col.database,student),
        student=student,
        marks=marks,
        exam=exam,
        exams=exams,
        total=total,
        maximum=maximum,
        percentage=percentage,
        grade=grade,
        result=result
    )


# ================= PRINT ALL =================

@report_card_bp.route("/report-card/print-all")
def print_all_report_cards():

    # ================= ADMIN =================

    if admin_required():

        cls = request.args.get("class", "").strip()
        sec = request.args.get("section", "").strip()

    # ================= TEACHER =================

    elif teacher_required():

        # NEVER take class/section from URL for teacher
        cls = str(session.get("teacher_class", "")).strip()
        sec = str(session.get("teacher_section", "")).strip()

    else:
        return redirect(url_for("login"))

    exam = request.args.get("exam", "").strip()

    students = list(
        master_col.database.student_sessions.find({**roster_scope(),
            "class": cls,
            "sec": sec
        }).sort("student_name", 1)
    )

    mc = master_col.database["marks"]

    if not exam:

        first = mc.find_one({**academic_scope(),
            "class": cls,
            "section": sec,
            "exam": {"$exists": True}
        })

        if first:
            exam = str(first.get("exam", "")).strip()

    cards = []

    for student in students:

        marks = list(
            mc.find({**academic_scope(),
                "adm_code": student.get("adm_code"),
                "exam": exam,
                **academic_scope()
            }).sort("subject", 1)
        )

        total, maximum, percentage, grade, result = get_result(marks,expected_subjects(master_col.database,academic_scope(),student.get("class")))

        cards.append({
            "student": student,
            "school_brand": print_branding(master_col.database,student),
            "marks": marks,
            "total": total,
            "maximum": maximum,
            "percentage": percentage,
            "grade": grade,
            "result": result
        })

    return render_template(
        "report_card_all.html",
        cards=cards,
        exam=exam
    )

# Read-only examination reports (admin only).
@report_card_bp.route('/analysis/<mode>')
def examination_analysis(mode):
    from flask import abort, Response
    import csv, io, math
    if not admin_required():
        return redirect(url_for('login'))
    if mode not in ('consolidated', 'merit', 'failed'):
        abort(404)
    cls = request.args.get('class', '').strip()
    sec = request.args.get('section', '').strip()
    exam = request.args.get('exam', '')
    classes = list(dict.fromkeys(CLASSES + sorted(str(v) for v in master_col.database.student_sessions.distinct('class',roster_scope()) if v)))
    sections = list(dict.fromkeys(SECTIONS + sorted(str(v) for v in master_col.database.student_sessions.distinct('sec',roster_scope()) if v)))
    school_id = session.get('school_id') or 'SCHOOL001'
    students = []
    if cls in classes and sec in ['', *sections]:
        query = {**roster_scope(), 'class': cls}
        if sec:
            query['sec'] = sec
        students = list(master_col.database.student_sessions.find(query).sort('student_name', 1))
    mc = master_col.database['marks']
    records = {}
    for s in students:
        adm = s.get('adm_code')
        if adm:
            records[adm] = list(mc.find({**academic_scope(),'adm_code': adm, 'school_id': school_id}))
    exams = sorted({str(m['exam']) for docs in records.values() for m in docs if m.get('exam')})
    if exam not in exams:
        exam = ''
    subjects = list(expected_subjects(master_col.database,academic_scope(),cls)) if exam else []
    rows = []
    for s in students if exam else []:
        marks = {}
        invalid = False
        for m in records.get(s.get('adm_code'), []):
            if m.get('exam') != exam or not m.get('subject'):
                continue
            try:
                a, b = float(m['marks']), float(m['max_marks'])
                if not math.isfinite(a) or not math.isfinite(b) or not 0 <= a <= b or b <= 0 or m['subject'] in marks:
                    raise ValueError()
                marks[m['subject']] = {'marks': a, 'max_marks': b}
            except (ValueError, TypeError, KeyError):
                invalid = True
        complete = bool(subjects) and set(marks) == set(subjects) and not invalid
        total, maximum, pct, grade, result = get_result([dict(v,subject=k) for k,v in marks.items()],subjects)
        rows.append(dict(adm=s.get('adm_code',''), name=s.get('student_name',''), sec=s.get('sec',''), marks=marks, total=total, maximum=maximum, pct=pct, grade=grade if complete else '', result=result if complete else 'INCOMPLETE', weak=[k for k,v in marks.items() if v['marks']/v['max_marks'] < .4]))
    counts = {k:sum(r['result']==k for r in rows) for k in ('PASS','FAIL','INCOMPLETE')}
    ranked = sorted([r for r in rows if r['result']=='PASS'], key=lambda r:-r['pct'])
    for i,r in enumerate(ranked):
        r['rank'] = ranked[i-1]['rank'] if i and r['pct']==ranked[i-1]['pct'] else i+1
    highest = []
    for subject in subjects:
        candidates = [(r,r['marks'][subject]) for r in rows if subject in r['marks']]
        if candidates:
            best = max(m['marks']/m['max_marks'] for r,m in candidates)
            highest.extend(dict(subject=subject,name=r['name'],sec=r['sec'],marks=m['marks'],maximum=m['max_marks']) for r,m in candidates if m['marks']/m['max_marks']==best)
    shown = ranked if mode=='merit' else [r for r in rows if r['result']=='FAIL'] if mode=='failed' else rows
    if request.args.get('export')=='csv':
        out=io.StringIO(); writer=csv.writer(out)
        def safe(v):
            return "'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v
        writer.writerow(['Rank','Admission','Student','Section',*subjects,'Total','Maximum','Percentage','Grade','Result','Subjects below 40%'])
        for r in shown:
            writer.writerow([safe(v) for v in [r.get('rank',''),r['adm'],r['name'],r['sec'],*[str(r['marks'][x]['marks'])+'/'+str(r['marks'][x]['max_marks']) if x in r['marks'] else '' for x in subjects],r['total'],r['maximum'],r['pct'] if r['result']!='INCOMPLETE' else '',r['grade'],r['result'],', '.join(r['weak'])]])
        if mode=='merit':
            writer.writerow([]); writer.writerow(['Subject','Student','Section','Marks','Maximum'])
            for h in highest: writer.writerow([safe(h[k]) for k in ('subject','name','sec','marks','maximum')])
        return Response('\ufeff'+out.getvalue(), mimetype='text/csv', headers={'Content-Disposition':'attachment; filename=examination-report.csv'})
    return render_template('examination_analysis.html', mode=mode, classes=classes, sections=sections, cls=cls, sec=sec, exam=exam, exams=exams, subjects=subjects, rows=shown, counts=counts, highest=highest)
