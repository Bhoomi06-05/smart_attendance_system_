import cv2
import numpy as np
import os
import urllib.request
from config import FACE_MODELS_DIR, HAAR_CASCADE_PATH, FACE_CONFIDENCE_THRESHOLD, FACE_SAMPLE_COUNT

# ─────────────────────────────────────────────
#  HAAR CASCADE SETUP
# ─────────────────────────────────────────────

def _ensure_cascade():
    """Download Haar cascade XML if not present."""
    if not os.path.exists(HAAR_CASCADE_PATH):
        url = (
            "https://raw.githubusercontent.com/opencv/opencv/master/"
            "data/haarcascades/haarcascade_frontalface_default.xml"
        )
        os.makedirs(os.path.dirname(HAAR_CASCADE_PATH), exist_ok=True)
        try:
            urllib.request.urlretrieve(url, HAAR_CASCADE_PATH)
            print(f"[FaceUtils] Downloaded Haar cascade to {HAAR_CASCADE_PATH}")
        except Exception as e:
            print(f"[FaceUtils] Failed to download cascade: {e}")

_ensure_cascade()

_face_cascade = None

def get_face_cascade():
    global _face_cascade
    if _face_cascade is None:
        _face_cascade = cv2.CascadeClassifier(HAAR_CASCADE_PATH)
    return _face_cascade


# ─────────────────────────────────────────────
#  FACE DETECTION
# ─────────────────────────────────────────────

def detect_faces(frame):
    """
    Detect faces in a BGR frame.
    Returns list of (x, y, w, h) tuples.
    """
    cascade = get_face_cascade()
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    faces = cascade.detectMultiScale(
        gray,
        scaleFactor=1.1,
        minNeighbors=5,
        minSize=(80, 80)
    )
    if len(faces) == 0:
        return []
    return faces.tolist()


def extract_face_roi(frame, x, y, w, h):
    """Extract and resize face ROI to 200x200 grayscale."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    roi = gray[y:y+h, x:x+w]
    roi = cv2.resize(roi, (200, 200))
    return roi


# ─────────────────────────────────────────────
#  FACE REGISTRATION (capture + train)
# ─────────────────────────────────────────────

def capture_and_train(student_db_id, progress_callback=None):
    """
    Open webcam, capture FACE_SAMPLE_COUNT face samples,
    train an LBPH model, save to FACE_MODELS_DIR/<student_db_id>.yml.

    progress_callback(count, total, frame_bytes) called each captured sample.
    Returns: (success: bool, message: str, sample_count: int)
    """
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        return False, "Camera not available", 0

    samples = []
    count = 0
    total = FACE_SAMPLE_COUNT

    while count < total:
        ret, frame = cap.read()
        if not ret:
            break

        faces = detect_faces(frame)

        if len(faces) == 0:
            # Draw instruction
            cv2.putText(frame, "No face detected. Center your face.", (10, 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
        elif len(faces) > 1:
            cv2.putText(frame, "Multiple faces! Only 1 allowed.", (10, 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
        else:
            x, y, w, h = faces[0]
            roi = extract_face_roi(frame, x, y, w, h)
            samples.append(roi)
            count += 1
            cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 200, 0), 2)
            cv2.putText(frame, f"Capturing... {count}/{total}", (x, y - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 200, 0), 2)

        if progress_callback:
            _, buf = cv2.imencode('.jpg', frame)
            progress_callback(count, total, buf.tobytes())

    cap.release()

    if count < total // 2:
        return False, f"Not enough samples captured ({count}/{total}). Ensure good lighting.", count

    # Train LBPH recognizer
    recognizer = cv2.face.LBPHFaceRecognizer_create()
    labels = [int(student_db_id)] * len(samples)
    recognizer.train(samples, np.array(labels))

    model_path = os.path.join(FACE_MODELS_DIR, f"{student_db_id}.yml")
    recognizer.save(model_path)

    # Reload global recognizer cache
    _load_recognizer(student_db_id, model_path)

    return True, "Face registered successfully!", count


# ─────────────────────────────────────────────
#  RECOGNIZER CACHE (in-memory per process)
# ─────────────────────────────────────────────

_recognizers = {}   # {student_db_id (int): LBPHFaceRecognizer}
_recognizer_loaded = False


def _load_recognizer(student_db_id, model_path):
    """Load a single student's recognizer into the cache."""
    if os.path.exists(model_path):
        rec = cv2.face.LBPHFaceRecognizer_create()
        rec.read(model_path)
        _recognizers[int(student_db_id)] = rec


def load_all_recognizers(students_with_faces):
    """
    Load all trained models into memory.
    students_with_faces: list of dicts with keys 'id' and 'model_path'
    """
    global _recognizer_loaded
    _recognizers.clear()
    for s in students_with_faces:
        _load_recognizer(s['id'], s['model_path'])
    _recognizer_loaded = True
    print(f"[FaceUtils] Loaded {len(_recognizers)} face models.")


def recognize_face(roi):
    """
    Predict student_db_id from a face ROI (grayscale 200x200).
    Returns: (student_db_id: int, confidence: float) or (None, None) if unknown.
    """
    if not _recognizers:
        return None, None

    best_id = None
    best_conf = float('inf')

    for sid, rec in _recognizers.items():
        try:
            label, confidence = rec.predict(roi)
            if confidence < best_conf:
                best_conf = confidence
                best_id = label
        except Exception:
            continue

    if best_conf <= FACE_CONFIDENCE_THRESHOLD:
        return best_id, round(best_conf, 2)
    return None, None


# ─────────────────────────────────────────────
#  MJPEG FRAME GENERATORS
# ─────────────────────────────────────────────

def generate_registration_stream(student_db_id, on_complete_callback):
    """
    MJPEG generator for face registration.
    Captures samples, calls on_complete_callback(success, message, count) when done.
    """
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        return

    samples = []
    count = 0
    total = FACE_SAMPLE_COUNT
    done = False

    while True:
        ret, frame = cap.read()
        if not ret:
            break

        if not done:
            faces = detect_faces(frame)

            if len(faces) == 0:
                cv2.putText(frame, "No face — center your face", (10, 35),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 255), 2)
            elif len(faces) > 1:
                cv2.putText(frame, "Multiple faces detected!", (10, 35),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 255), 2)
            else:
                x, y, w, h = faces[0]
                roi = extract_face_roi(frame, x, y, w, h)
                samples.append(roi)
                count += 1
                cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 200, 0), 2)
                cv2.putText(frame, f"Captured {count}/{total}", (x, y - 10),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 200, 0), 2)

            # Progress bar
            bar_w = int((count / total) * frame.shape[1])
            cv2.rectangle(frame, (0, frame.shape[0]-10), (bar_w, frame.shape[0]), (0, 200, 0), -1)

            if count >= total:
                done = True
                # Train
                recognizer = cv2.face.LBPHFaceRecognizer_create()
                labels_arr = [int(student_db_id)] * len(samples)
                recognizer.train(samples, np.array(labels_arr))
                model_path = os.path.join(FACE_MODELS_DIR, f"{student_db_id}.yml")
                recognizer.save(model_path)
                _load_recognizer(student_db_id, model_path)
                if on_complete_callback:
                    on_complete_callback(True, model_path, count)
                cv2.putText(frame, "Registration Complete!", (10, 35),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 0), 2)
        else:
            cv2.putText(frame, "Registration Complete! Close camera.", (10, 35),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 200, 0), 2)

        _, buf = cv2.imencode('.jpg', frame)
        yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + buf.tobytes() + b'\r\n')

        if done:
            break

    cap.release()


def generate_attendance_stream(course_id, staff_db_id, mark_attendance_callback, students_map):
    """
    MJPEG generator for attendance marking.
    mark_attendance_callback(student_db_id, course_id, staff_db_id, confidence) -> 'marked'|'duplicate'|'wrong_course'|'error'
    students_map: {student_db_id: {'full_name':..., 'roll_number':..., 'course_id':...}}
    """
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        return

    # Track marked students this session to avoid repeated API calls
    session_marked = set()

    while True:
        ret, frame = cap.read()
        if not ret:
            break

        faces = detect_faces(frame)

        for (x, y, w, h) in faces:
            roi = extract_face_roi(frame, x, y, w, h)
            student_db_id, confidence = recognize_face(roi)

            if student_db_id is None:
                cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 0, 255), 2)
                cv2.putText(frame, "Unknown", (x, y-10),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 255), 2)
                continue

            student = students_map.get(int(student_db_id))
            if student is None:
                continue

            # Verify course
            if int(student['course_id']) != int(course_id):
                cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 165, 255), 2)
                cv2.putText(frame, f"{student['full_name']} - Wrong Course", (x, y-10),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 165, 255), 2)
                continue

            # Mark attendance (throttled per session)
            color = (0, 200, 0)
            label = f"{student['full_name']} | {student['roll_number']}"

            if student_db_id not in session_marked:
                result = mark_attendance_callback(student_db_id, course_id, staff_db_id, confidence)
                if result == 'marked':
                    session_marked.add(student_db_id)
                    cv2.putText(frame, "MARKED PRESENT", (x, y + h + 20),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 0), 2)
                elif result == 'duplicate':
                    session_marked.add(student_db_id)
                    color = (200, 200, 0)
                    cv2.putText(frame, "Already Marked", (x, y + h + 20),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 0), 2)
            else:
                cv2.putText(frame, "Present ✓", (x, y + h + 20),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 0), 2)

            cv2.rectangle(frame, (x, y), (x+w, y+h), color, 2)
            cv2.putText(frame, label, (x, y - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.65, color, 2)
            conf_text = f"Conf: {confidence:.1f}" if confidence else ""
            cv2.putText(frame, conf_text, (x, y - 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)

        _, buf = cv2.imencode('.jpg', frame)
        yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + buf.tobytes() + b'\r\n')

    cap.release()
