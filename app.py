import io
import csv
from functools import wraps
from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, Response, jsonify, make_response)

from config import SECRET_KEY
from database.db_manager import (
    create_all_tables, verify_user, register_user,
    get_all_courses, get_course_by_id, add_course, update_course, delete_course,
    get_all_staff, get_staff_by_id, update_staff, get_staff_courses, assign_courses_to_staff,
    get_all_students, get_student_by_id, add_student, update_student, delete_student,
    mark_face_registered, get_face_registered_students,
    mark_attendance, get_recent_attendance, get_attendance_report,
    get_student_attendance_summary, get_dashboard_stats, get_user_by_id
)
from utils.face_utils import (
    generate_registration_stream, generate_attendance_stream,
    load_all_recognizers
)

app = Flask(__name__)
app.secret_key = SECRET_KEY

# Initialise database tables and seed admin on startup
try:
    create_all_tables()
except Exception as e:
    print(f"[STARTUP] DB init warning: {e}")

# ─────────────────────────────────────────────
#  AUTH DECORATORS
# ─────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login first.', 'error')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login first.', 'error')
            return redirect(url_for('login'))
        if session.get('role') != 'admin':
            flash('Access denied. Admin only.', 'error')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated


# ─────────────────────────────────────────────
#  HOME
# ─────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html')


# ─────────────────────────────────────────────
#  AUTH
# ─────────────────────────────────────────────

@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        if not username or not password:
            flash('Username and password are required.', 'error')
            return redirect(url_for('login'))
        user = verify_user(username, password)
        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['role'] = user['role']
            session['staff_db_id'] = user.get('staff_db_id')
            session['full_name'] = user.get('full_name', username)
            flash(f"Welcome back, {user.get('full_name', username)}!", 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid username or password.', 'error')
    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
@admin_required
def register():
    courses = get_all_courses()
    if request.method == 'POST':
        username  = request.form.get('username', '').strip()
        password  = request.form.get('password', '')
        full_name = request.form.get('full_name', '').strip()
        email     = request.form.get('email', '').strip()
        phone     = request.form.get('phone', '').strip()
        role      = request.form.get('role', 'staff')
        course_ids = request.form.getlist('course_ids')

        if not username or not password or not full_name:
            flash('Username, password and full name are required.', 'error')
            return render_template('register.html', courses=courses)

        success = register_user(username, password, role, full_name, email, phone)
        if success:
            # Assign courses if any
            if course_ids:
                staff_list = get_all_staff()
                new_staff = next((s for s in staff_list if s['username'] == username), None)
                if new_staff:
                    assign_courses_to_staff(new_staff['id'], [int(c) for c in course_ids])
            flash(f'Staff account "{username}" created successfully!', 'success')
            return redirect(url_for('staff'))
        else:
            flash('Username already exists or registration failed.', 'error')
    return render_template('register.html', courses=courses)


@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully.', 'success')
    return redirect(url_for('index'))


# ─────────────────────────────────────────────
#  DASHBOARD
# ─────────────────────────────────────────────

@app.route('/dashboard')
@login_required
def dashboard():
    try:
        stats = get_dashboard_stats()
    except Exception as e:
        print("Dashboard stats error:", e)
        stats = {
            'total_students': 0, 'total_courses': 0,
            'present_today': 0, 'overall_pct': 0,
            'trend': [], 'course_stats': []
        }
    recent = get_recent_attendance(limit=10)
    return render_template('dashboard.html',
                           username=session.get('full_name', session.get('username')),
                           role=session.get('role'),
                           stats=stats,
                           recent=recent)


# ─────────────────────────────────────────────
#  COURSES
# ─────────────────────────────────────────────

@app.route('/courses')
@login_required
def courses():
    role = session.get('role')
    if role == 'admin':
        course_list = get_all_courses()
    else:
        staff_db_id = session.get('staff_db_id')
        course_list = get_staff_courses(staff_db_id) if staff_db_id else []
    return render_template('courses.html', courses=course_list, role=role)


@app.route('/courses/add', methods=['GET', 'POST'])
@admin_required
def add_course_route():
    if request.method == 'POST':
        code = request.form.get('course_code', '').strip().upper()
        name = request.form.get('course_name', '').strip()
        desc = request.form.get('description', '').strip()
        if not code or not name:
            flash('Course code and name are required.', 'error')
            return render_template('courses_form.html', course=None, action='Add')
        if add_course(code, name, desc):
            flash(f'Course "{name}" added successfully!', 'success')
            return redirect(url_for('courses'))
        else:
            flash('Course code already exists or failed to add.', 'error')
    return render_template('courses_form.html', course=None, action='Add')


@app.route('/courses/edit/<int:course_id>', methods=['GET', 'POST'])
@admin_required
def edit_course(course_id):
    course = get_course_by_id(course_id)
    if not course:
        flash('Course not found.', 'error')
        return redirect(url_for('courses'))
    if request.method == 'POST':
        code = request.form.get('course_code', '').strip().upper()
        name = request.form.get('course_name', '').strip()
        desc = request.form.get('description', '').strip()
        if not code or not name:
            flash('Course code and name are required.', 'error')
            return render_template('courses_form.html', course=course, action='Edit')
        if update_course(course_id, code, name, desc):
            flash('Course updated successfully!', 'success')
            return redirect(url_for('courses'))
        else:
            flash('Failed to update course.', 'error')
    return render_template('courses_form.html', course=course, action='Edit')


@app.route('/courses/delete/<int:course_id>', methods=['POST'])
@admin_required
def delete_course_route(course_id):
    if delete_course(course_id):
        flash('Course deleted.', 'success')
    else:
        flash('Cannot delete — students may be enrolled in this course.', 'error')
    return redirect(url_for('courses'))


# ─────────────────────────────────────────────
#  STAFF  (admin only)
# ─────────────────────────────────────────────

@app.route('/staff')
@admin_required
def staff():
    staff_list = get_all_staff()
    return render_template('staff.html', staff_list=staff_list)


@app.route('/staff/add', methods=['GET', 'POST'])
@admin_required
def add_staff():
    return redirect(url_for('register'))


@app.route('/staff/edit/<int:staff_db_id>', methods=['GET', 'POST'])
@admin_required
def edit_staff(staff_db_id):
    staff_member = get_staff_by_id(staff_db_id)
    if not staff_member:
        flash('Staff member not found.', 'error')
        return redirect(url_for('staff'))
    all_courses = get_all_courses()
    assigned = get_staff_courses(staff_db_id)
    assigned_ids = {c['id'] for c in assigned}

    if request.method == 'POST':
        full_name  = request.form.get('full_name', '').strip()
        email      = request.form.get('email', '').strip()
        phone      = request.form.get('phone', '').strip()
        course_ids = [int(c) for c in request.form.getlist('course_ids')]
        if not full_name:
            flash('Full name is required.', 'error')
        elif update_staff(staff_db_id, full_name, email, phone, course_ids):
            flash('Staff updated successfully!', 'success')
            return redirect(url_for('staff'))
        else:
            flash('Failed to update staff.', 'error')
    return render_template('staff_form.html',
                           staff_member=staff_member,
                           all_courses=all_courses,
                           assigned_ids=assigned_ids)


# ─────────────────────────────────────────────
#  STUDENTS
# ─────────────────────────────────────────────

@app.route('/students')
@login_required
def students():
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    course_id = request.args.get('course_id', type=int)
    search = request.args.get('search', '').strip()

    if role == 'admin':
        all_courses = get_all_courses()
    else:
        all_courses = get_staff_courses(staff_db_id) if staff_db_id else []

    # Staff can only see students from their courses
    if role != 'admin' and course_id:
        # verify staff has this course
        staff_course_ids = {c['id'] for c in all_courses}
        if course_id not in staff_course_ids:
            flash('You do not have access to this course.', 'error')
            course_id = None

    student_list = get_all_students(
        course_id=course_id,
        search=search if search else None
    )

    # Filter for staff — only show students from assigned courses
    if role != 'admin':
        allowed_ids = {c['id'] for c in all_courses}
        student_list = [s for s in student_list if s['course_id'] in allowed_ids]

    return render_template('students.html',
                           students=student_list,
                           courses=all_courses,
                           selected_course=course_id,
                           search=search,
                           role=role)


@app.route('/students/add', methods=['GET', 'POST'])
@login_required
def add_student_route():
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    if role == 'admin':
        course_list = get_all_courses()
    else:
        course_list = get_staff_courses(staff_db_id) if staff_db_id else []

    if request.method == 'POST':
        student_id  = request.form.get('student_id', '').strip().upper()
        roll_number = request.form.get('roll_number', '').strip()
        full_name   = request.form.get('full_name', '').strip()
        email       = request.form.get('email', '').strip()
        phone       = request.form.get('phone', '').strip()
        course_id   = request.form.get('course_id', type=int)

        if not all([student_id, roll_number, full_name, course_id]):
            flash('Student ID, roll number, full name and course are required.', 'error')
        else:
            if add_student(student_id, roll_number, full_name, email, phone, course_id):
                flash(f'Student "{full_name}" added successfully!', 'success')
                return redirect(url_for('students'))
            else:
                flash('Student ID already exists or failed to add.', 'error')
    return render_template('students_form.html',
                           student=None, courses=course_list, action='Add')


@app.route('/students/edit/<int:student_db_id>', methods=['GET', 'POST'])
@login_required
def edit_student(student_db_id):
    student = get_student_by_id(student_db_id)
    if not student:
        flash('Student not found.', 'error')
        return redirect(url_for('students'))
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    course_list = get_all_courses() if role == 'admin' else get_staff_courses(staff_db_id)

    if request.method == 'POST':
        roll_number = request.form.get('roll_number', '').strip()
        full_name   = request.form.get('full_name', '').strip()
        email       = request.form.get('email', '').strip()
        phone       = request.form.get('phone', '').strip()
        course_id   = request.form.get('course_id', type=int)
        if not all([roll_number, full_name, course_id]):
            flash('Roll number, full name and course are required.', 'error')
        elif update_student(student_db_id, roll_number, full_name, email, phone, course_id):
            flash('Student updated successfully!', 'success')
            return redirect(url_for('students'))
        else:
            flash('Failed to update student.', 'error')
    return render_template('students_form.html',
                           student=student, courses=course_list, action='Edit')


@app.route('/students/delete/<int:student_db_id>', methods=['POST'])
@login_required
def delete_student_route(student_db_id):
    if delete_student(student_db_id):
        flash('Student deleted.', 'success')
    else:
        flash('Failed to delete student.', 'error')
    return redirect(url_for('students'))


@app.route('/students/<int:student_db_id>')
@login_required
def student_detail(student_db_id):
    student = get_student_by_id(student_db_id)
    if not student:
        flash('Student not found.', 'error')
        return redirect(url_for('students'))
    summary = get_student_attendance_summary(student_db_id)
    records = get_attendance_report(student_id=student_db_id)
    return render_template('student_detail.html',
                           student=student, summary=summary, records=records)


# ─────────────────────────────────────────────
#  FACE REGISTRATION
# ─────────────────────────────────────────────

@app.route('/register-face')
@login_required
def register_face():
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    if role == 'admin':
        student_list = get_all_students()
    else:
        assigned = get_staff_courses(staff_db_id) if staff_db_id else []
        allowed_ids = {c['id'] for c in assigned}
        student_list = [s for s in get_all_students() if s['course_id'] in allowed_ids]
    return render_template('register_face.html', students=student_list)


_registration_status = {}   # {student_db_id: {'done': bool, 'message': str}}


@app.route('/video-feed/register/<int:student_db_id>')
@login_required
def video_feed_register(student_db_id):
    student = get_student_by_id(student_db_id)
    if not student:
        return "Student not found", 404

    def on_done(success, model_path, count):
        mark_face_registered(student_db_id, model_path, count)
        _registration_status[student_db_id] = {
            'done': True,
            'success': success,
            'message': f'Face registered with {count} samples!'
        }

    _registration_status[student_db_id] = {'done': False, 'message': 'Capturing...'}

    return Response(
        generate_registration_stream(student_db_id, on_done),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )


@app.route('/api/registration-status/<int:student_db_id>')
@login_required
def registration_status(student_db_id):
    status = _registration_status.get(student_db_id, {'done': False, 'message': 'Not started'})
    return jsonify(status)


# ─────────────────────────────────────────────
#  FACE RECOGNITION ATTENDANCE
# ─────────────────────────────────────────────

@app.route('/mark-attendance', methods=['GET'])
@login_required
def mark_attendance_page():
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    if role == 'admin':
        course_list = get_all_courses()
    else:
        course_list = get_staff_courses(staff_db_id) if staff_db_id else []
    selected_course_id = request.args.get('course_id', type=int)
    selected_course = None
    if selected_course_id:
        selected_course = get_course_by_id(selected_course_id)
    return render_template('mark_attendance.html',
                           courses=course_list,
                           selected_course=selected_course,
                           selected_course_id=selected_course_id)


@app.route('/video-feed/attendance/<int:course_id>')
@login_required
def video_feed_attendance(course_id):
    # Verify course access
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    if role != 'admin':
        assigned = get_staff_courses(staff_db_id) if staff_db_id else []
        allowed_ids = {c['id'] for c in assigned}
        if course_id not in allowed_ids:
            return "Access denied", 403

    # Load face models
    face_students = get_face_registered_students()
    load_all_recognizers(face_students)

    # Build students_map for fast lookup
    students_map = {s['id']: s for s in get_all_students()}

    def _mark(student_db_id, cid, sid, confidence):
        return mark_attendance(student_db_id, cid, sid, confidence)

    return Response(
        generate_attendance_stream(course_id, staff_db_id, _mark, students_map),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )


# ─────────────────────────────────────────────
#  ATTENDANCE REPORT
# ─────────────────────────────────────────────

@app.route('/attendance-report')
@login_required
def attendance_report():
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    if role == 'admin':
        all_courses = get_all_courses()
    else:
        all_courses = get_staff_courses(staff_db_id) if staff_db_id else []

    course_id  = request.args.get('course_id', type=int)
    student_id = request.args.get('student_id', type=int)
    start_date = request.args.get('start_date') or None
    end_date   = request.args.get('end_date') or None
    status     = request.args.get('status') or None
    export     = request.args.get('export') == 'csv'

    records = get_attendance_report(course_id, student_id, start_date, end_date, status)

    if export:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(['Student Name', 'Roll Number', 'Course', 'Date', 'Time', 'Status', 'Confidence'])
        for r in records:
            writer.writerow([
                r['full_name'], r['roll_number'], r['course_name'],
                r['attendance_date'], r['attendance_time'], r['status'],
                r.get('confidence', '')
            ])
        resp = make_response(output.getvalue())
        resp.headers['Content-Type'] = 'text/csv'
        resp.headers['Content-Disposition'] = 'attachment; filename=attendance_report.csv'
        return resp

    student_list = get_all_students(course_id=course_id)
    if role != 'admin':
        allowed_ids = {c['id'] for c in all_courses}
        student_list = [s for s in student_list if s['course_id'] in allowed_ids]

    return render_template('attendance_report.html',
                           records=records,
                           courses=all_courses,
                           students=student_list,
                           course_id=course_id,
                           student_id=student_id,
                           start_date=start_date,
                           end_date=end_date,
                           status=status,
                           role=role)


@app.route('/student-report/<int:student_db_id>')
@login_required
def student_report(student_db_id):
    student = get_student_by_id(student_db_id)
    if not student:
        flash('Student not found.', 'error')
        return redirect(url_for('attendance_report'))
    summary = get_student_attendance_summary(student_db_id)
    records = get_attendance_report(student_id=student_db_id)
    return render_template('student_report.html',
                           student=student, summary=summary, records=records)


# ─────────────────────────────────────────────
#  ERROR HANDLERS
# ─────────────────────────────────────────────

@app.errorhandler(404)
def page_not_found(e):
    return render_template('error.html', code=404, message='Page not found.'), 404


@app.errorhandler(403)
def forbidden(e):
    return render_template('error.html', code=403, message='Access denied.'), 403


@app.errorhandler(500)
def internal_error(e):
    return render_template('error.html', code=500, message='Internal server error. Please try again.'), 500


# ─────────────────────────────────────────────
#  RUN
# ─────────────────────────────────────────────

if __name__ == '__main__':
    app.run(debug=True, threaded=True)