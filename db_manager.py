from database.database import get_db_connection
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import date, datetime


# ─────────────────────────────────────────────
#  TABLE CREATION
# ─────────────────────────────────────────────

def create_all_tables():
    """Create all required tables and seed the default admin account."""
    conn = get_db_connection()
    cur = conn.cursor()

    # 1. users
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id          INT AUTO_INCREMENT PRIMARY KEY,
            username    VARCHAR(100) NOT NULL UNIQUE,
            password    VARCHAR(255) NOT NULL,
            role        ENUM('admin','staff') NOT NULL DEFAULT 'staff',
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Ensure role column exists if users table was created previously with old schema
    try:
        cur.execute("SHOW COLUMNS FROM users LIKE 'role'")
        if not cur.fetchone():
            cur.execute("ALTER TABLE users ADD COLUMN role ENUM('admin','staff') NOT NULL DEFAULT 'staff'")
            conn.commit()
    except Exception as e:
        print("[DB Migration] users.role check:", e)

    try:
        cur.execute("SHOW COLUMNS FROM users LIKE 'created_at'")
        if not cur.fetchone():
            cur.execute("ALTER TABLE users ADD COLUMN created_at DATETIME DEFAULT CURRENT_TIMESTAMP")
            conn.commit()
    except Exception as e:
        print("[DB Migration] users.created_at check:", e)

    # 2. staff
    cur.execute("""
        CREATE TABLE IF NOT EXISTS staff (
            id          INT AUTO_INCREMENT PRIMARY KEY,
            user_id     INT NOT NULL,
            staff_id    VARCHAR(50) NOT NULL UNIQUE,
            full_name   VARCHAR(150) NOT NULL,
            email       VARCHAR(150),
            phone       VARCHAR(20),
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)

    # 3. courses
    cur.execute("""
        CREATE TABLE IF NOT EXISTS courses (
            id           INT AUTO_INCREMENT PRIMARY KEY,
            course_code  VARCHAR(50) NOT NULL UNIQUE,
            course_name  VARCHAR(150) NOT NULL,
            description  TEXT,
            created_at   DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 4. staff_courses  (many-to-many)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS staff_courses (
            id         INT AUTO_INCREMENT PRIMARY KEY,
            staff_id   INT NOT NULL,
            course_id  INT NOT NULL,
            UNIQUE KEY uq_staff_course (staff_id, course_id),
            FOREIGN KEY (staff_id)  REFERENCES staff(id)   ON DELETE CASCADE,
            FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
        )
    """)

    # 5. students
    cur.execute("""
        CREATE TABLE IF NOT EXISTS students (
            id               INT AUTO_INCREMENT PRIMARY KEY,
            student_id       VARCHAR(50) NOT NULL UNIQUE,
            roll_number      VARCHAR(50) NOT NULL,
            full_name        VARCHAR(150) NOT NULL,
            email            VARCHAR(150),
            phone            VARCHAR(20),
            course_id        INT NOT NULL,
            face_registered  TINYINT(1) DEFAULT 0,
            created_at       DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE RESTRICT
        )
    """)

    # 6. face_data
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_data (
            id            INT AUTO_INCREMENT PRIMARY KEY,
            student_id    INT NOT NULL UNIQUE,
            model_path    VARCHAR(255) NOT NULL,
            sample_count  INT DEFAULT 0,
            created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        )
    """)

    # 7. attendance - check if old placeholder table exists
    try:
        cur.execute("SHOW COLUMNS FROM attendance LIKE 'student_id'")
        if not cur.fetchone():
            cur.execute("DROP TABLE IF EXISTS attendance")
            conn.commit()
    except Exception as e:
        pass

    cur.execute("""
        CREATE TABLE IF NOT EXISTS attendance (
            id               INT AUTO_INCREMENT PRIMARY KEY,
            student_id       INT NOT NULL,
            course_id        INT NOT NULL,
            staff_id         INT,
            attendance_date  DATE NOT NULL,
            attendance_time  TIME NOT NULL,
            status           ENUM('Present','Absent') DEFAULT 'Present',
            confidence       FLOAT,
            created_at       DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_attendance (student_id, course_id, attendance_date),
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
            FOREIGN KEY (course_id)  REFERENCES courses(id)  ON DELETE CASCADE
        )
    """)

    conn.commit()

    # Seed default admin if not exists
    cur.execute("SELECT id FROM users WHERE username = 'admin'")
    if not cur.fetchone():
        hashed = generate_password_hash('admin123')
        cur.execute(
            "INSERT INTO users (username, password, role) VALUES (%s, %s, 'admin')",
            ('admin', hashed)
        )
        conn.commit()
        admin_user_id = cur.lastrowid
        cur.execute(
            "INSERT INTO staff (user_id, staff_id, full_name, email) VALUES (%s, %s, %s, %s)",
            (admin_user_id, 'ADM001', 'System Administrator', 'admin@attendance.com')
        )
        conn.commit()
        print("[DB] Default admin seeded: username=admin, password=admin123")

    cur.close()
    conn.close()


# Keep backward-compatible alias
def create_table():
    create_all_tables()


# ─────────────────────────────────────────────
#  USER / AUTH
# ─────────────────────────────────────────────

def register_user(username, password, role='staff', full_name='', email='', phone='', staff_id_code=''):
    """Register a new user + staff record. Returns True on success."""
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        hashed = generate_password_hash(password)
        cur.execute(
            "INSERT INTO users (username, password, role) VALUES (%s, %s, %s)",
            (username, hashed, role)
        )
        conn.commit()
        user_id = cur.lastrowid

        # Auto-generate staff_id if not provided
        if not staff_id_code:
            staff_id_code = f"STF{user_id:04d}"

        cur.execute(
            "INSERT INTO staff (user_id, staff_id, full_name, email, phone) VALUES (%s, %s, %s, %s, %s)",
            (user_id, staff_id_code, full_name or username, email, phone)
        )
        conn.commit()
        return True
    except Exception as e:
        print("register_user error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def verify_user(username, password):
    """Verify credentials; returns user dict on success, None on failure."""
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT u.id, u.username, u.role, s.id AS staff_db_id, s.full_name "
        "FROM users u LEFT JOIN staff s ON s.user_id = u.id "
        "WHERE u.username = %s",
        (username,)
    )
    user = cur.fetchone()
    cur.close()
    conn.close()
    if user and check_password_hash(
        _get_password_hash(username), password
    ):
        return user
    return None


def _get_password_hash(username):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT password FROM users WHERE username = %s", (username,))
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row['password'] if row else ''


def get_user_by_id(user_id):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT u.id, u.username, u.role, s.id AS staff_db_id, s.full_name, s.staff_id, s.email "
        "FROM users u LEFT JOIN staff s ON s.user_id = u.id WHERE u.id = %s",
        (user_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row


# ─────────────────────────────────────────────
#  STAFF
# ─────────────────────────────────────────────

def get_all_staff():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT s.*, u.username, u.role FROM staff s JOIN users u ON u.id = s.user_id ORDER BY s.created_at DESC"
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_staff_by_id(staff_db_id):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT s.*, u.username, u.role FROM staff s JOIN users u ON u.id = s.user_id WHERE s.id = %s",
        (staff_db_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row


def update_staff(staff_db_id, full_name, email, phone, course_ids):
    """Update staff info and reassign courses."""
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "UPDATE staff SET full_name=%s, email=%s, phone=%s WHERE id=%s",
            (full_name, email, phone, staff_db_id)
        )
        # Reassign courses
        cur.execute("DELETE FROM staff_courses WHERE staff_id = %s", (staff_db_id,))
        for cid in course_ids:
            cur.execute(
                "INSERT IGNORE INTO staff_courses (staff_id, course_id) VALUES (%s, %s)",
                (staff_db_id, cid)
            )
        conn.commit()
        return True
    except Exception as e:
        print("update_staff error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def get_staff_courses(staff_db_id):
    """Return list of course dicts assigned to a staff member."""
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT c.* FROM courses c "
        "JOIN staff_courses sc ON sc.course_id = c.id "
        "WHERE sc.staff_id = %s ORDER BY c.course_name",
        (staff_db_id,)
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def assign_courses_to_staff(staff_db_id, course_ids):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM staff_courses WHERE staff_id = %s", (staff_db_id,))
        for cid in course_ids:
            cur.execute(
                "INSERT IGNORE INTO staff_courses (staff_id, course_id) VALUES (%s, %s)",
                (staff_db_id, cid)
            )
        conn.commit()
        return True
    except Exception as e:
        print("assign_courses error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


# ─────────────────────────────────────────────
#  COURSES
# ─────────────────────────────────────────────

def get_all_courses():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM courses ORDER BY course_name")
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_course_by_id(course_id):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM courses WHERE id = %s", (course_id,))
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row


def add_course(course_code, course_name, description=''):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO courses (course_code, course_name, description) VALUES (%s, %s, %s)",
            (course_code, course_name, description)
        )
        conn.commit()
        return True
    except Exception as e:
        print("add_course error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def update_course(course_id, course_code, course_name, description=''):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "UPDATE courses SET course_code=%s, course_name=%s, description=%s WHERE id=%s",
            (course_code, course_name, description, course_id)
        )
        conn.commit()
        return True
    except Exception as e:
        print("update_course error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def delete_course(course_id):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM courses WHERE id = %s", (course_id,))
        conn.commit()
        return True
    except Exception as e:
        print("delete_course error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


# ─────────────────────────────────────────────
#  STUDENTS
# ─────────────────────────────────────────────

def get_all_students(course_id=None, search=None):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    query = (
        "SELECT s.*, c.course_name, c.course_code FROM students s "
        "JOIN courses c ON c.id = s.course_id WHERE 1=1"
    )
    params = []
    if course_id:
        query += " AND s.course_id = %s"
        params.append(course_id)
    if search:
        query += " AND (s.full_name LIKE %s OR s.roll_number LIKE %s OR s.student_id LIKE %s)"
        like = f"%{search}%"
        params.extend([like, like, like])
    query += " ORDER BY s.created_at DESC"
    cur.execute(query, params)
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_student_by_id(student_db_id):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT s.*, c.course_name, c.course_code FROM students s "
        "JOIN courses c ON c.id = s.course_id WHERE s.id = %s",
        (student_db_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row


def add_student(student_id, roll_number, full_name, email, phone, course_id):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO students (student_id, roll_number, full_name, email, phone, course_id) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (student_id, roll_number, full_name, email, phone, course_id)
        )
        conn.commit()
        return True
    except Exception as e:
        print("add_student error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def update_student(student_db_id, roll_number, full_name, email, phone, course_id):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "UPDATE students SET roll_number=%s, full_name=%s, email=%s, phone=%s, course_id=%s WHERE id=%s",
            (roll_number, full_name, email, phone, course_id, student_db_id)
        )
        conn.commit()
        return True
    except Exception as e:
        print("update_student error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def delete_student(student_db_id):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM students WHERE id = %s", (student_db_id,))
        conn.commit()
        return True
    except Exception as e:
        print("delete_student error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def mark_face_registered(student_db_id, model_path, sample_count):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("UPDATE students SET face_registered=1 WHERE id=%s", (student_db_id,))
        cur.execute(
            "INSERT INTO face_data (student_id, model_path, sample_count) VALUES (%s, %s, %s) "
            "ON DUPLICATE KEY UPDATE model_path=%s, sample_count=%s, created_at=NOW()",
            (student_db_id, model_path, sample_count, model_path, sample_count)
        )
        conn.commit()
        return True
    except Exception as e:
        print("mark_face_registered error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def get_face_registered_students():
    """Return all students that have a trained face model."""
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT s.id, s.full_name, s.roll_number, s.course_id, fd.model_path "
        "FROM students s JOIN face_data fd ON fd.student_id = s.id "
        "WHERE s.face_registered = 1"
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


# ─────────────────────────────────────────────
#  ATTENDANCE
# ─────────────────────────────────────────────

def mark_attendance(student_db_id, course_id, staff_db_id, confidence=None):
    """
    Mark a student present for today.
    Returns: 'marked' | 'duplicate' | 'error'
    """
    today = date.today()
    now_time = datetime.now().strftime('%H:%M:%S')
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO attendance (student_id, course_id, staff_id, attendance_date, attendance_time, status, confidence) "
            "VALUES (%s, %s, %s, %s, %s, 'Present', %s)",
            (student_db_id, course_id, staff_db_id, today, now_time, confidence)
        )
        conn.commit()
        return 'marked'
    except Exception as e:
        err = str(e)
        if 'Duplicate entry' in err or '1062' in err:
            return 'duplicate'
        print("mark_attendance error:", e)
        conn.rollback()
        return 'error'
    finally:
        cur.close()
        conn.close()


def is_attendance_marked(student_db_id, course_id):
    """Check if attendance already marked today."""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT id FROM attendance WHERE student_id=%s AND course_id=%s AND attendance_date=CURDATE()",
        (student_db_id, course_id)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row is not None


def get_recent_attendance(limit=20):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT a.*, s.full_name, s.roll_number, c.course_name "
        "FROM attendance a "
        "JOIN students s ON s.id = a.student_id "
        "JOIN courses c ON c.id = a.course_id "
        "ORDER BY a.created_at DESC LIMIT %s",
        (limit,)
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_attendance_report(course_id=None, student_id=None, start_date=None, end_date=None, status=None):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    query = (
        "SELECT a.*, s.full_name, s.roll_number, c.course_name "
        "FROM attendance a "
        "JOIN students s ON s.id = a.student_id "
        "JOIN courses c ON c.id = a.course_id WHERE 1=1"
    )
    params = []
    if course_id:
        query += " AND a.course_id = %s"
        params.append(course_id)
    if student_id:
        query += " AND a.student_id = %s"
        params.append(student_id)
    if start_date:
        query += " AND a.attendance_date >= %s"
        params.append(start_date)
    if end_date:
        query += " AND a.attendance_date <= %s"
        params.append(end_date)
    if status:
        query += " AND a.status = %s"
        params.append(status)
    query += " ORDER BY a.attendance_date DESC, a.attendance_time DESC"
    cur.execute(query, params)
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_student_attendance_summary(student_db_id):
    """Return attendance stats for one student."""
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status='Present' THEN 1 ELSE 0 END) AS present "
        "FROM attendance WHERE student_id = %s",
        (student_db_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    total = row['total'] or 0
    present = int(row['present'] or 0)
    absent = total - present
    pct = round((present / total * 100), 1) if total > 0 else 0
    return {'total': total, 'present': present, 'absent': absent, 'percentage': pct}


# ─────────────────────────────────────────────
#  DASHBOARD STATS
# ─────────────────────────────────────────────

def get_dashboard_stats():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    cur.execute("SELECT COUNT(*) AS cnt FROM students")
    total_students = cur.fetchone()['cnt']

    cur.execute("SELECT COUNT(*) AS cnt FROM courses")
    total_courses = cur.fetchone()['cnt']

    cur.execute(
        "SELECT COUNT(DISTINCT student_id) AS cnt FROM attendance WHERE attendance_date = CURDATE() AND status='Present'"
    )
    present_today = cur.fetchone()['cnt']

    cur.execute(
        "SELECT COUNT(*) AS total, SUM(CASE WHEN status='Present' THEN 1 ELSE 0 END) AS present "
        "FROM attendance"
    )
    agg = cur.fetchone()
    total_att = agg['total'] or 0
    present_att = int(agg['present'] or 0)
    overall_pct = round((present_att / total_att * 100), 1) if total_att > 0 else 0

    # Last 7 days trend - format date as string
    cur.execute("""
        SELECT attendance_date, COUNT(*) AS present_count
        FROM attendance
        WHERE status='Present' AND attendance_date >= CURDATE() - INTERVAL 6 DAY
        GROUP BY attendance_date
        ORDER BY attendance_date
    """)
    trend_raw = [
        {
            'attendance_date': str(r['attendance_date']),
            'present_count': int(r['present_count'] or 0)
        }
        for r in cur.fetchall()
    ]

    # Course-wise attendance
    cur.execute("""
        SELECT c.course_name,
               COUNT(a.id) AS total,
               SUM(CASE WHEN a.status='Present' THEN 1 ELSE 0 END) AS present
        FROM courses c
        LEFT JOIN attendance a ON a.course_id = c.id
        GROUP BY c.id, c.course_name
        ORDER BY c.course_name
    """)
    course_stats = [
        {
            'course_name': r['course_name'],
            'total': int(r['total'] or 0),
            'present': int(r['present'] or 0)
        }
        for r in cur.fetchall()
    ]

    cur.close()
    conn.close()

    return {
        'total_students': int(total_students or 0),
        'total_courses': int(total_courses or 0),
        'present_today': int(present_today or 0),
        'overall_pct': overall_pct,
        'trend': trend_raw,
        'course_stats': course_stats,
    }