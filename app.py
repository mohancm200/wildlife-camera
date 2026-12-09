import json
import logging
import os
import threading
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import cv2
import numpy as np
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request, session
from mysql.connector import Error as MySQLError

from database.db import check_database, ensure_schema, fetch_cameras, fetch_recent_analyses, get_connection
from services.ai_health import (
    classify_lens_condition,
    detect_image_anomalies,
    generate_health_explanation,
    predict_maintenance_risk,
)
from services.analytics import build_analytics_dashboard, export_report_csv
from services.auth import (
    ALLOWED_ROLES,
    get_current_user,
    hash_password,
    is_auth_enabled,
    require_role,
    verify_password,
)
from services.backup import create_json_backup, list_backups, restore_json_backup
from services.lifecycle import (
    calculate_camera_age_years,
    calculate_warranty_expiry,
    evaluate_lifecycle_reminders,
)
from services.wildlife import compute_wildlife_stats, enrich_detections_with_species, get_species_profile
from services.workers import compute_worker_signature, match_person_against_workers

load_dotenv()

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "wildsense-dev-secret-change-in-production")

# Logging setup (Step 10)
LOG_DIR = Path("logs")
LOG_DIR.mkdir(exist_ok=True)
log_level = getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO)
logging.basicConfig(level=log_level, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
file_handler = RotatingFileHandler(LOG_DIR / "wildsense.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
app.logger.addHandler(file_handler)
app.logger.setLevel(log_level)

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png"}
ALLOWED_STATUSES = {"Online", "Warning", "Offline"}
ALLOWED_POWER_SOURCES = {"unknown", "electricity", "battery", "solar", "other"}
ALLOWED_YES_NO_UNKNOWN = {"yes", "no", "unknown"}

_wildlife_model = None
_model_lock = threading.Lock()
HEALTH_CONFIG_PATH = Path(app.instance_path) / "camera_health_config.json"


# ---------------------------------------------------------------------------
# Security Headers & Global Error Handlers (Step 10)
# ---------------------------------------------------------------------------

@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.errorhandler(400)
def handle_bad_request(err):
    return jsonify({"error": str(err.description if hasattr(err, "description") else err)}), 400


@app.errorhandler(404)
def handle_not_found(err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Endpoint or resource not found"}), 404
    return jsonify({"error": "Not found"}), 404


@app.errorhandler(405)
def handle_method_not_allowed(err):
    return jsonify({"error": f"Method {request.method} not allowed for {request.path}"}), 405


@app.errorhandler(413)
def handle_payload_too_large(err):
    return jsonify({"error": "Uploaded file exceeds 10 MB limit"}), 413


@app.errorhandler(500)
def handle_internal_error(err):
    app.logger.exception("Unhandled server error: %s", err)
    return jsonify({"error": "Internal server error"}), 500


# ---------------------------------------------------------------------------
# Health Configuration Persistence
# ---------------------------------------------------------------------------

def read_health_configurations():
    try:
        if not HEALTH_CONFIG_PATH.exists():
            return {}
        data = json.loads(HEALTH_CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        app.logger.warning("Failed reading health config JSON: %s", exc)
        return {}


def save_health_configuration(camera_id, configuration):
    HEALTH_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    all_configs = read_health_configurations()
    all_configs[camera_id] = configuration
    tmp_path = HEALTH_CONFIG_PATH.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(all_configs, indent=2), encoding="utf-8")
    tmp_path.replace(HEALTH_CONFIG_PATH)


def delete_health_configuration(camera_id):
    if not HEALTH_CONFIG_PATH.exists():
        return
    all_configs = read_health_configurations()
    if camera_id in all_configs:
        all_configs.pop(camera_id, None)
        tmp_path = HEALTH_CONFIG_PATH.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(all_configs, indent=2), encoding="utf-8")
        tmp_path.replace(HEALTH_CONFIG_PATH)


# ---------------------------------------------------------------------------
# ML & Image Quality Helpers
# ---------------------------------------------------------------------------

def get_wildlife_model():
    global _wildlife_model
    if _wildlife_model is not None:
        return _wildlife_model
    with _model_lock:
        if _wildlife_model is not None:
            return _wildlife_model
        try:
            import torch
            from PytorchWildlife.models import detection

            device = "cuda" if torch.cuda.is_available() else "cpu"
            _wildlife_model = detection.MegaDetectorV5(device=device)
            app.logger.info("Loaded MegaDetectorV5 on %s", device)
        except Exception as exc:
            app.logger.exception("MegaDetectorV5 failed to load: %s", exc)
            return None
    return _wildlife_model


def _opencv_fallback_person_detections(image_bgr):
    """Fallback detector when MegaDetectorV5 is unavailable or misses backlit subjects."""
    h, w = image_bgr.shape[:2]
    detections = []
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    gray_eq = cv2.equalizeHist(gray)

    # 1. OpenCV HOG full/upper body people detector
    try:
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        scale_w = min(1.0, 640.0 / max(1, w))
        resized = cv2.resize(image_bgr, (int(w * scale_w), int(h * scale_w))) if scale_w < 1.0 else image_bgr
        rects, weights = hog.detectMultiScale(resized, winStride=(8, 8), padding=(8, 8), scale=1.05)
        for (x, y, bw, bh), weight in zip(rects, weights):
            conf = float(min(0.95, max(0.35, float(weight) / 2.0)))
            x1 = round(x / scale_w, 2)
            y1 = round(y / scale_w, 2)
            x2 = round((x + bw) / scale_w, 2)
            y2 = round((y + bh) / scale_w, 2)
            detections.append({
                "class_id": 1,
                "label": "person",
                "category": "person",
                "confidence": round(conf, 4),
                "box": [x1, y1, x2, y2],
                "bbox": [x1, y1, x2, y2],
            })
    except Exception:
        pass

    # 2. Haar face detector -> expand to upper-body person box if HOG found nothing
    if not detections:
        try:
            cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
            if cascade_path.exists():
                face_cascade = cv2.CascadeClassifier(str(cascade_path))
                faces = face_cascade.detectMultiScale(gray_eq, scaleFactor=1.1, minNeighbors=4, minSize=(30, 30))
                for (fx, fy, fw, fh) in faces:
                    x1 = max(0.0, float(fx - fw * 0.6))
                    y1 = max(0.0, float(fy - fh * 0.25))
                    x2 = min(float(w), float(fx + fw * 1.6))
                    y2 = min(float(h), float(fy + fh * 3.0))
                    detections.append({
                        "class_id": 1,
                        "label": "person",
                        "category": "person",
                        "confidence": 0.72,
                        "box": [round(x1, 2), round(y1, 2), round(x2, 2), round(y2, 2)],
                        "bbox": [round(x1, 2), round(y1, 2), round(x2, 2), round(y2, 2)],
                    })
        except Exception:
            pass

    return detections


def decode_image(image_bytes):
    if not image_bytes:
        raise ValueError("Empty image payload")
    arr = np.frombuffer(image_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        raise ValueError("Unable to decode uploaded image")
    return img


def calculate_image_quality(image_bytes):
    img = decode_image(image_bytes)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness_score = float(np.mean(gray))
    contrast_score = float(np.std(gray))

    blur_component = min(100.0, (blur_score / 180.0) * 100.0)
    brightness_diff = abs(brightness_score - 128.0)
    brightness_component = max(0.0, 100.0 - (brightness_diff / 128.0) * 100.0)
    contrast_component = min(100.0, (contrast_score / 55.0) * 100.0)

    reliability_score = round(
        0.45 * blur_component + 0.30 * brightness_component + 0.25 * contrast_component,
        2,
    )

    quality_flags = []
    if blur_score < 40:
        quality_flags.append("Blurry image")
    if brightness_score < 45:
        quality_flags.append("Too dark")
    elif brightness_score > 215:
        quality_flags.append("Overexposed")
    if contrast_score < 22:
        quality_flags.append("Low contrast")

    if reliability_score < 45 or len(quality_flags) >= 2:
        decision = "NEEDS REVIEW"
        health_status = "Warning"
    elif reliability_score < 68 or quality_flags:
        decision = "LOW PRIORITY"
        health_status = "Warning"
    else:
        decision = "KEEP"
        health_status = "Healthy"

    return {
        "blur_score": round(blur_score, 2),
        "brightness_score": round(brightness_score, 2),
        "contrast_score": round(contrast_score, 2),
        "reliability_score": reliability_score,
        "quality_flags": quality_flags,
        "decision": decision,
        "health_status": health_status,
        "_image_bgr": img,
    }


def estimate_lens_status(metrics):
    blur = float(metrics.get("blur_score") or 0.0)
    contrast = float(metrics.get("contrast_score") or 0.0)
    brightness = float(metrics.get("brightness_score") or 120.0)
    if blur < 35 or (contrast < 20 and brightness < 45):
        return "Inspection recommended"
    if blur < 70 or contrast < 26:
        return "Possible issue"
    return "No obvious issue"



def _deduplicate_detections(detections, iou_thresh=0.55):
    if len(detections) <= 1:
        return detections
    sorted_dets = sorted(detections, key=lambda d: float(d.get("confidence", 0.0)), reverse=True)
    kept = []
    for det in sorted_dets:
        b1 = det.get("box") or []
        if len(b1) < 4:
            kept.append(det)
            continue
        overlap = False
        for k in kept:
            b2 = k.get("box") or []
            if len(b2) < 4 or k.get("category") != det.get("category"):
                continue
            ix1 = max(b1[0], b2[0])
            iy1 = max(b1[1], b2[1])
            ix2 = min(b1[2], b2[2])
            iy2 = min(b1[3], b2[3])
            iw = max(0.0, ix2 - ix1)
            ih = max(0.0, iy2 - iy1)
            inter = iw * ih
            if inter > 0:
                a1 = max(1e-6, (b1[2] - b1[0]) * (b1[3] - b1[1]))
                a2 = max(1e-6, (b2[2] - b2[0]) * (b2[3] - b2[1]))
                iou = inter / (a1 + a2 - inter)
                if iou >= iou_thresh:
                    overlap = True
                    break
        if not overlap:
            kept.append(det)
    return kept


def detect_wildlife(image_bytes):
    image_bgr = decode_image(image_bytes)
    image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    h, w = image_bgr.shape[:2]
    model = get_wildlife_model()
    detections = []

    backend = "MegaDetectorV5"
    if model is not None:
        try:
            results = model.single_image_detection(
                image_rgb,
                img_path="wildsense_image",
                det_conf_thres=0.20,
            )
            raw_detections = results.get("detections")
            class_names = {0: "animal", 1: "person", 2: "vehicle"}
            if raw_detections is not None:
                boxes = raw_detections.xyxy.tolist()
                confidences = raw_detections.confidence.tolist()
                class_ids = raw_detections.class_id.tolist()
                for box, confidence, class_id in zip(boxes, confidences, class_ids):
                    cid = int(class_id)
                    label = class_names.get(cid, "unknown")
                    rounded_box = [round(float(v), 2) for v in box]
                    detections.append({
                        "class_id": cid,
                        "label": label,
                        "category": label,
                        "confidence": round(float(confidence), 4),
                        "box": rounded_box,
                        "bbox": rounded_box,
                    })
        except Exception as exc:
            app.logger.warning("Wildlife detection inference failed: %s", exc)

    if not detections:
        fallback = _opencv_fallback_person_detections(image_bgr)
        if fallback:
            detections = fallback
            backend = "OpenCV-Fallback"
    if model is None and not detections:
        backend = "Unavailable"

    detections = _deduplicate_detections(detections)
    animal_count = sum(1 for d in detections if d.get("label") == "animal")
    return {
        "count": len(detections),
        "animal_count": animal_count,
        "detections": detections,
        "image_width": int(w),
        "image_height": int(h),
        "detector_backend": backend,
    }


# ---------------------------------------------------------------------------
# Validation & Normalization Helpers
# ---------------------------------------------------------------------------

def validate_uploaded_image():
    if "image" not in request.files:
        return None, (jsonify({"error": "No image file provided (field 'image' required)"}), 400)
    file = request.files["image"]
    if not file or not file.filename:
        return None, (jsonify({"error": "Empty filename"}), 400)
    if file.mimetype and file.mimetype not in ALLOWED_IMAGE_TYPES:
        return None, (jsonify({"error": "Unsupported image type. Use JPEG or PNG."}), 400)
    data = file.read()
    if not data:
        return None, (jsonify({"error": "Uploaded image is empty"}), 400)
    return (file.filename, data), None


def parse_optional_percent(value):
    if value in (None, ""):
        return None
    val = float(value)
    if val < 0 or val > 100:
        raise ValueError("battery_percent must be between 0 and 100")
    return round(val, 2)


def parse_optional_voltage(value):
    if value in (None, ""):
        return None
    val = float(value)
    if val < 0 or val > 100:
        raise ValueError("battery_voltage must be between 0 and 100")
    return round(val, 2)


def parse_optional_int(value):
    if value in (None, ""):
        return None
    return int(value)


def parse_optional_float(value):
    if value in (None, ""):
        return None
    return float(value)


def parse_optional_date(value):
    if value in (None, ""):
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Invalid date format '{text}'. Expected YYYY-MM-DD or DD-MM-YYYY.")


def normalize_bool_flag(value, field_name="flag", default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on", "enabled"}:
        return True
    if text in {"0", "false", "no", "off", "disabled"}:
        return False
    raise ValueError(f"Invalid boolean value for {field_name}")


def normalize_power_source(value):
    val = str(value or "unknown").strip().lower()
    return val if val in ALLOWED_POWER_SOURCES else "other"


def normalize_yes_no_unknown(value):
    val = str(value or "unknown").strip().lower()
    if val in {"available", "true", "yes"}:
        return "yes"
    if val in {"unavailable", "false", "no"}:
        return "no"
    return val if val in ALLOWED_YES_NO_UNKNOWN else "unknown"


def normalize_battery_monitoring(value):
    val = str(value or "unknown").strip().lower()
    if val in {"automatic", "manual", "none", "yes", "no", "unknown"}:
        return val
    return "unknown"


def normalize_external_power(value):
    val = str(value or "unknown").strip().lower()
    if val in {"available", "unavailable", "yes", "no", "unknown"}:
        return val
    return "unknown"


def normalize_telemetry_mode(value):
    if isinstance(value, bool):
        return value, ("required" if value else "optional")
    val = str(value or "optional").strip().lower()
    if val in {"required", "true", "1", "yes", "enabled"}:
        return True, "required"
    if val in {"unsupported", "false", "0", "no", "disabled"}:
        return False, val if val == "unsupported" else "optional"
    return False, "optional"


def log_audit(action, target=None, details=None):
    user = get_current_user() or {}
    username = user.get("username", "system")
    try:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO audit_logs (username, action, target, details) VALUES (%s, %s, %s, %s)",
                (username, action, target, details),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def create_health_alert_if_needed(conn, camera_id, alert_type, severity, message):
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT id FROM health_alerts
        WHERE camera_id = %s AND alert_type = %s AND acknowledged = FALSE
        LIMIT 1
        """,
        (camera_id, alert_type),
    )
    if not cursor.fetchone():
        cursor.execute(
            """
            INSERT INTO health_alerts (camera_id, alert_type, severity, message)
            VALUES (%s, %s, %s, %s)
            """,
            (camera_id, alert_type, severity, message),
        )



_schema_ensured = False


def _ensure_schema_once():
    global _schema_ensured
    if _schema_ensured:
        return
    ensure_schema()
    _schema_ensured = True


def _ensure_default_users():
    try:
        _ensure_schema_once()
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM users WHERE username = %s", ("mohan",))
            if not cursor.fetchone():
                cursor.execute(
                    "INSERT INTO users (username, email, password_hash, role) VALUES (%s, %s, %s, %s)",
                    ("mohan", "mohan@wildsense.local", hash_password("mohan123"), "admin"),
                )
            cursor.execute("SELECT id FROM users WHERE username = %s", ("worker",))
            if not cursor.fetchone():
                cursor.execute(
                    "INSERT INTO users (username, email, password_hash, role) VALUES (%s, %s, %s, %s)",
                    ("worker", "worker@wildsense.local", hash_password("worker123"), "worker"),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def _fetch_workers_with_signatures():
    try:
        conn = get_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT id, name, badge_id, role_title, photo_data, face_signature, created_at FROM workers ORDER BY id DESC")
            return cursor.fetchall()
        finally:
            conn.close()
    except Exception:
        return []


def _classify_detected_people(image_bgr, detections):
    person_indices = [
        idx for idx, d in enumerate(detections or [])
        if (d.get("category") == "person" or d.get("label") == "person")
    ]
    if not person_indices:
        return detections
    workers = _fetch_workers_with_signatures()

    # Score every person detection and enforce 1-to-1 worker assignment per image
    candidates = []
    for idx in person_indices:
        res = match_person_against_workers(image_bgr, detections[idx].get("box"), workers)
        candidates.append((idx, res))

    # Assign each worker_id at most once (highest similarity wins)
    best_idx_for_worker = {}
    for idx, res in candidates:
        if res.get("matched"):
            wid = res["worker"]["id"]
            sim = float(res.get("similarity") or 0.0)
            if wid not in best_idx_for_worker or sim > best_idx_for_worker[wid][1]:
                best_idx_for_worker[wid] = (idx, sim)

    winning_indices = {pair[0] for pair in best_idx_for_worker.values()}

    for idx, res in candidates:
        d = detections[idx]
        if res.get("matched") and idx in winning_indices:
            w_info = res["worker"]
            d["label"] = f"Authorized Worker: {w_info['name']}"
            d["species"] = w_info["name"]
            d["person_status"] = "authorized_worker"
            d["worker_similarity"] = res["similarity"]
        else:
            d["label"] = "Potential Hunter (Unregistered Person)"
            d["species"] = "Potential Hunter"
            d["person_status"] = "potential_hunter"
    return detections


def get_cameras_with_configuration():
    cameras = fetch_cameras()
    configs = read_health_configurations()
    for cam in cameras:
        cfg = configs.get(cam["id"], {})
        cam["health_config"] = cfg
        cam["telemetry_required"] = cfg.get("telemetry_required", False)
        cam["telemetry_mode"] = cfg.get("telemetry_mode", "manual")
        cam["lens_checks"] = cfg.get("lens_checks", True)
        cam["image_quality_checks"] = cfg.get("image_quality_checks", True)
        if not cam.get("warranty_expiry") and cam.get("purchase_date") and cam.get("warranty_duration_years"):
            cam["warranty_expiry"] = calculate_warranty_expiry(
                cam.get("purchase_date"), cam.get("warranty_duration_years")
            )
        cam["camera_age_years"] = calculate_camera_age_years(
            cam.get("manufacture_year"), cam.get("installation_date")
        )
    return cameras


# ---------------------------------------------------------------------------
# Existing Core Routes (Preserved 100% + Fixed)
# ---------------------------------------------------------------------------

@app.route("/")
def home():
    return render_template("index.html")


@app.route("/health", methods=["GET"])
def application_health():
    return jsonify({
        "status": "ok",
        "service": "WildSense",
        "auth_enabled": is_auth_enabled(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


@app.route("/api/database/status", methods=["GET"])
def database_status():
    try:
        db_name = check_database()
        return jsonify({"connected": True, "database": db_name})
    except Exception as exc:
        return jsonify({"connected": False, "error": str(exc)}), 503


@app.route("/api/cameras", methods=["GET"])
def get_cameras():
    try:
        return jsonify(get_cameras_with_configuration())
    except (MySQLError, RuntimeError) as exc:
        return jsonify({"error": f"Database unavailable: {exc}"}), 503


@app.route("/api/cameras", methods=["POST"])
@require_role("admin", "operator")
def add_camera():
    data = request.get_json(silent=True) or {}
    camera_id = str(data.get("id") or data.get("camera_id") or "").strip()
    zone = str(data.get("zone") or data.get("camera_zone") or "").strip()
    status = str(data.get("status") or data.get("camera_status") or "Online").strip()

    if not camera_id or not zone:
        return jsonify({"error": "Camera id and zone are required"}), 400
    if status not in ALLOWED_STATUSES:
        return jsonify({"error": f"Invalid status. Must be one of {sorted(ALLOWED_STATUSES)}"}), 400

    try:
        power_source = normalize_power_source(data.get("power_source"))
        backup_battery = normalize_yes_no_unknown(data.get("backup_battery"))
        battery_monitoring = normalize_battery_monitoring(data.get("battery_monitoring"))
        external_power = normalize_external_power(data.get("external_power_available"))
        battery_percent = parse_optional_percent(data.get("battery_percent"))
        battery_voltage = parse_optional_voltage(data.get("battery_voltage"))

        # Step 7 Lifecycle fields
        manufacturer = (data.get("manufacturer") or "").strip() or None
        model = (data.get("model") or "").strip() or None
        serial_number = (data.get("serial_number") or "").strip() or None
        manufacture_year = parse_optional_int(data.get("manufacture_year"))
        purchase_date = parse_optional_date(data.get("purchase_date"))
        warranty_duration_years = parse_optional_float(data.get("warranty_duration_years"))
        warranty_expiry = calculate_warranty_expiry(purchase_date, warranty_duration_years) or parse_optional_date(
            data.get("warranty_expiry")
        )
        installation_date = parse_optional_date(data.get("installation_date"))
        last_maintenance_date = parse_optional_date(data.get("last_maintenance_date"))
        next_maintenance_date = parse_optional_date(data.get("next_maintenance_date"))
        camera_megapixels = (data.get("camera_megapixels") or "").strip() or None
        device_uid = (data.get("device_uid") or "").strip() or None
        device_label = (data.get("device_label") or "").strip() or None

        health_cfg = {
            "telemetry_required": normalize_telemetry_mode(data.get("telemetry_required"))[0],
            "telemetry_mode": str(data.get("telemetry_mode") or normalize_telemetry_mode(data.get("telemetry_required"))[1]),
            "lens_checks": normalize_bool_flag(data.get("lens_checks"), "lens_checks", True),
            "image_quality_checks": normalize_bool_flag(data.get("image_quality_checks"), "image_quality_checks", True),
            "external_power_available": external_power,
            "confirmed_at": datetime.now(timezone.utc).isoformat(),
        }
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM cameras WHERE UPPER(id) = UPPER(%s)", (camera_id,))
        if cursor.fetchone():
            return jsonify({"error": f"Camera {camera_id} already exists"}), 409

        if device_uid or device_label:
            cursor.execute(
                """
                SELECT id FROM cameras
                WHERE (device_uid IS NOT NULL AND device_uid = %s)
                   OR (device_label IS NOT NULL AND device_label = %s)
                LIMIT 1
                """,
                (device_uid or "", device_label or ""),
            )
            dup_dev = cursor.fetchone()
            if dup_dev:
                existing_id = dup_dev[0] if isinstance(dup_dev, tuple) else dup_dev.get("id")
                return jsonify({
                    "error": f"This physical camera device is already registered as {existing_id}. Use {existing_id} instead of registering it again with a different ID."
                }), 409

        cursor.execute(
            """
            INSERT INTO cameras (
              id, zone, status, power_source, backup_battery, battery_monitoring,
              battery_percent, battery_voltage, external_power_available,
              manufacturer, model, serial_number, manufacture_year,
              purchase_date, warranty_duration_years, warranty_expiry,
              installation_date, last_maintenance_date, next_maintenance_date,
              camera_megapixels, device_uid, device_label
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                camera_id, zone, status, power_source, backup_battery, battery_monitoring,
                battery_percent, battery_voltage, external_power,
                manufacturer, model, serial_number, manufacture_year,
                purchase_date, warranty_duration_years, warranty_expiry,
                installation_date, last_maintenance_date, next_maintenance_date,
                camera_megapixels, device_uid, device_label,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    save_health_configuration(camera_id, health_cfg)
    log_audit("CREATE_CAMERA", camera_id, f"zone={zone}")
    return jsonify({"message": "Camera added", "id": camera_id, "warranty_expiry": warranty_expiry}), 201


@app.route("/api/cameras/<camera_id>", methods=["PUT"])
@require_role("admin", "operator")
def update_camera(camera_id):
    data = request.get_json(silent=True) or {}
    zone = str(data.get("zone") or data.get("camera_zone") or "").strip()
    status = str(data.get("status") or data.get("camera_status") or "Online").strip()

    if not zone:
        return jsonify({"error": "Camera zone is required"}), 400
    if status not in ALLOWED_STATUSES:
        return jsonify({"error": f"Invalid status. Must be one of {sorted(ALLOWED_STATUSES)}"}), 400

    try:
        power_source = normalize_power_source(data.get("power_source"))
        backup_battery = normalize_yes_no_unknown(data.get("backup_battery"))
        battery_monitoring = normalize_battery_monitoring(data.get("battery_monitoring"))
        external_power = normalize_external_power(data.get("external_power_available"))
        battery_percent = parse_optional_percent(data.get("battery_percent"))
        battery_voltage = parse_optional_voltage(data.get("battery_voltage"))

        manufacturer = (data.get("manufacturer") or "").strip() or None
        model = (data.get("model") or "").strip() or None
        serial_number = (data.get("serial_number") or "").strip() or None
        manufacture_year = parse_optional_int(data.get("manufacture_year"))
        purchase_date = parse_optional_date(data.get("purchase_date"))
        warranty_duration_years = parse_optional_float(data.get("warranty_duration_years"))
        warranty_expiry = calculate_warranty_expiry(purchase_date, warranty_duration_years) or parse_optional_date(
            data.get("warranty_expiry")
        )
        installation_date = parse_optional_date(data.get("installation_date"))
        last_maintenance_date = parse_optional_date(data.get("last_maintenance_date"))
        next_maintenance_date = parse_optional_date(data.get("next_maintenance_date"))
        camera_megapixels = (data.get("camera_megapixels") or "").strip() or None

        health_cfg = {
            "telemetry_required": normalize_telemetry_mode(data.get("telemetry_required"))[0],
            "telemetry_mode": str(data.get("telemetry_mode") or normalize_telemetry_mode(data.get("telemetry_required"))[1]),
            "lens_checks": normalize_bool_flag(data.get("lens_checks"), "lens_checks", True),
            "image_quality_checks": normalize_bool_flag(data.get("image_quality_checks"), "image_quality_checks", True),
            "external_power_available": external_power,
            "confirmed_at": datetime.now(timezone.utc).isoformat(),
        }
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM cameras WHERE id = %s", (camera_id,))
        if not cursor.fetchone():
            return jsonify({"error": f"Camera {camera_id} not found"}), 404

        cursor.execute(
            """
            UPDATE cameras
            SET zone = %s, status = %s, power_source = %s, backup_battery = %s,
                battery_monitoring = %s, external_power_available = %s,
                battery_percent = %s, battery_voltage = %s,
                manufacturer = COALESCE(%s, manufacturer),
                model = COALESCE(%s, model),
                serial_number = COALESCE(%s, serial_number),
                manufacture_year = COALESCE(%s, manufacture_year),
                purchase_date = COALESCE(%s, purchase_date),
                warranty_duration_years = COALESCE(%s, warranty_duration_years),
                warranty_expiry = COALESCE(%s, warranty_expiry),
                installation_date = COALESCE(%s, installation_date),
                last_maintenance_date = COALESCE(%s, last_maintenance_date),
                next_maintenance_date = COALESCE(%s, next_maintenance_date),
                camera_megapixels = COALESCE(%s, camera_megapixels)
            WHERE id = %s
            """,
            (
                zone, status, power_source, backup_battery,
                battery_monitoring, external_power, battery_percent, battery_voltage,
                manufacturer, model, serial_number, manufacture_year,
                purchase_date, warranty_duration_years, warranty_expiry,
                installation_date, last_maintenance_date, next_maintenance_date, camera_megapixels,
                camera_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    save_health_configuration(camera_id, health_cfg)
    log_audit("UPDATE_CAMERA", camera_id, f"zone={zone}, status={status}")
    return jsonify({"message": "Camera updated", "id": camera_id, "warranty_expiry": warranty_expiry})



@app.route("/api/cameras/<camera_id>/lifecycle", methods=["PATCH"])
@require_role("admin", "operator")
def update_camera_lifecycle(camera_id):
    data = request.get_json(silent=True) or {}
    try:
        manufacturer = (data.get("manufacturer") or "").strip() or None
        model = (data.get("model") or "").strip() or None
        serial_number = (data.get("serial_number") or "").strip() or None
        manufacture_year = parse_optional_int(data.get("manufacture_year"))
        purchase_date = parse_optional_date(data.get("purchase_date"))
        warranty_duration_years = parse_optional_float(data.get("warranty_duration_years"))
        warranty_expiry = calculate_warranty_expiry(purchase_date, warranty_duration_years) or parse_optional_date(
            data.get("warranty_expiry")
        )
        installation_date = parse_optional_date(data.get("installation_date"))
        last_maintenance_date = parse_optional_date(data.get("last_maintenance_date"))
        next_maintenance_date = parse_optional_date(data.get("next_maintenance_date"))
        camera_megapixels = (data.get("camera_megapixels") or "").strip() or None
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM cameras WHERE id = %s", (camera_id,))
        if not cursor.fetchone():
            return jsonify({"error": f"Camera {camera_id} not found"}), 404
        cursor.execute(
            """
            UPDATE cameras
            SET manufacturer = COALESCE(%s, manufacturer),
                model = COALESCE(%s, model),
                serial_number = COALESCE(%s, serial_number),
                manufacture_year = COALESCE(%s, manufacture_year),
                purchase_date = COALESCE(%s, purchase_date),
                warranty_duration_years = COALESCE(%s, warranty_duration_years),
                warranty_expiry = COALESCE(%s, warranty_expiry),
                installation_date = COALESCE(%s, installation_date),
                last_maintenance_date = COALESCE(%s, last_maintenance_date),
                next_maintenance_date = COALESCE(%s, next_maintenance_date),
                camera_megapixels = COALESCE(%s, camera_megapixels)
            WHERE id = %s
            """,
            (
                manufacturer, model, serial_number, manufacture_year,
                purchase_date, warranty_duration_years, warranty_expiry,
                installation_date, last_maintenance_date, next_maintenance_date, camera_megapixels,
                camera_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    log_audit("UPDATE_LIFECYCLE", camera_id)
    return jsonify({"message": "Lifecycle updated", "id": camera_id, "warranty_expiry": warranty_expiry})


@app.route("/api/cameras/<camera_id>", methods=["DELETE"])
@require_role("admin", "operator")
def delete_camera(camera_id):
    """Step 5 fix: Resolve previously reported 405 Method Not Allowed on camera deletion."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM cameras WHERE id = %s", (camera_id,))
        if not cursor.fetchone():
            return jsonify({"error": f"Camera {camera_id} not found"}), 404
        cursor.execute("DELETE FROM cameras WHERE id = %s", (camera_id,))
        conn.commit()
    finally:
        conn.close()

    delete_health_configuration(camera_id)
    log_audit("DELETE_CAMERA", camera_id)
    return jsonify({"message": f"Camera {camera_id} deleted", "id": camera_id})


@app.route("/api/cameras/health", methods=["GET"])
def camera_health():
    try:
        cameras = get_cameras_with_configuration()
        analyses = fetch_recent_analyses(limit=200)
    except (MySQLError, RuntimeError) as exc:
        return jsonify({"error": f"Database unavailable: {exc}"}), 503

    analyses_by_cam = {}
    for row in analyses:
        cid = row.get("camera_id")
        if cid:
            analyses_by_cam.setdefault(cid, []).append(row)

    results = []
    for cam in cameras:
        cid = cam["id"]
        cam_analyses = list(reversed(analyses_by_cam.get(cid, [])))
        latest = cam_analyses[-1] if cam_analyses else None

        lens_result = (
            classify_lens_condition(metrics=latest)
            if latest
            else {"condition": "Unknown (no image analyzed)", "confidence": 0.0}
        )
        anomaly_result = detect_image_anomalies(cam_analyses)
        risk_result = predict_maintenance_risk(cam, cam_analyses)
        explanation = generate_health_explanation(cid, lens_result, anomaly_result, risk_result)

        # Compute minutes_since_seen, health_status, and battery_health for app.js Camera Health cards
        minutes_since_seen = None
        last_ts = cam.get("last_telemetry_at") or cam.get("last_seen")
        if last_ts:
            try:
                dt = datetime.fromisoformat(str(last_ts).replace("Z", "+00:00"))
                now_ref = datetime.now(dt.tzinfo) if dt.tzinfo else datetime.now()
                minutes_since_seen = max(0, int(round((now_ref - dt).total_seconds() / 60.0)))
            except ValueError:
                minutes_since_seen = None

        bp = cam.get("battery_percent")
        bv = cam.get("battery_voltage")
        if bp is not None:
            bp_f = float(bp)
            battery_health = "Good" if bp_f >= 60 else ("Fair" if bp_f >= 25 else "Low")
        elif bv is not None:
            bv_f = float(bv)
            battery_health = "Good" if bv_f >= 12.0 else ("Fair" if bv_f >= 11.4 else "Low")
        elif cam.get("power_source") in {"electricity", "solar"} or cam.get("external_power_available") == "available":
            battery_health = "External / Solar"
        else:
            battery_health = "Awaiting telemetry"

        cam_status = cam.get("status") or "Online"
        if cam_status == "Offline":
            computed_health_status = "Offline"
        elif cam_status == "Warning" or battery_health == "Low" or (
            lens_result["condition"] not in {"Clean", "Unknown (no image analyzed)"}
        ):
            computed_health_status = "Warning"
        elif minutes_since_seen is not None and minutes_since_seen > 1440:
            computed_health_status = "Offline"
        elif minutes_since_seen is not None and minutes_since_seen > 60:
            computed_health_status = "Warning"
        else:
            computed_health_status = cam_status

        results.append({
            **cam,
            "health_status": computed_health_status,
            "minutes_since_seen": minutes_since_seen,
            "battery_health": battery_health,
            "latest_analysis": latest,
            "ai_lens_condition": lens_result["condition"],
            "ai_lens_confidence": lens_result["confidence"],
            "anomaly": anomaly_result,
            "predictive_maintenance": risk_result,
            "ai_explanation": explanation,
        })
    return jsonify(results)


@app.route("/api/cameras/<camera_id>/heartbeat", methods=["POST"])
def camera_heartbeat(camera_id):
    data = request.get_json(silent=True) or {}
    try:
        battery_percent = parse_optional_percent(data.get("battery_percent"))
        battery_voltage = parse_optional_voltage(data.get("battery_voltage"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    status = str(data.get("status") or "Online").strip()
    if status not in ALLOWED_STATUSES:
        status = "Online"
    if battery_percent is not None and battery_percent < 20:
        status = "Warning"

    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM cameras WHERE id = %s", (camera_id,))
        cam = cursor.fetchone()
        if not cam:
            return jsonify({"error": f"Camera {camera_id} not found"}), 404

        cursor.execute(
            """
            UPDATE cameras
            SET status = %s,
                last_seen = NOW(),
                last_telemetry_at = NOW(),
                battery_percent = COALESCE(%s, battery_percent),
                battery_voltage = COALESCE(%s, battery_voltage)
            WHERE id = %s
            """,
            (status, battery_percent, battery_voltage, camera_id),
        )
        bp = battery_percent if battery_percent is not None else cam.get("battery_percent")
        bv = battery_voltage if battery_voltage is not None else cam.get("battery_voltage")
        cursor.execute(
            """
            INSERT INTO camera_health_history (
              camera_id, status, battery_percent, battery_voltage, external_power_available, notes
            ) VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (camera_id, status, bp, bv, cam.get("external_power_available"), "Heartbeat telemetry"),
        )
        if bp is not None and float(bp) < 20:
            create_health_alert_if_needed(
                conn, camera_id, "low_battery", "critical" if float(bp) < 10 else "warning",
                f"{camera_id} battery is low ({float(bp):.0f}%)."
            )
        conn.commit()
    finally:
        conn.close()

    return jsonify({"message": "Heartbeat recorded", "id": camera_id, "status": status})


@app.route("/api/detect", methods=["POST"])
def detect_image():
    uploaded, err = validate_uploaded_image()
    if err:
        return err
    filename, image_bytes = uploaded
    species_hint = (request.form.get("species_hint") or "").strip() or None
    try:
        image_bgr = decode_image(image_bytes)
        detection_result = detect_wildlife(image_bytes)
        detection_result["detections"] = enrich_detections_with_species(
            detection_result["detections"], species_hint=species_hint, image_bgr=image_bgr
        )
        detection_result["detections"] = _classify_detected_people(image_bgr, detection_result["detections"])
        return jsonify({
            "filename": filename,
            "wildlife_detection": detection_result,
            "detections": detection_result["detections"],
        })
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/analyze", methods=["POST"])
def analyze_image():
    uploaded, err = validate_uploaded_image()
    if err:
        return err
    filename, image_bytes = uploaded
    camera_id = (request.form.get("camera_id") or "").strip() or None
    species_hint = (request.form.get("species_hint") or "").strip() or None

    try:
        quality = calculate_image_quality(image_bytes)
        image_bgr = quality.pop("_image_bgr")
        lens_status = estimate_lens_status(quality)
        ai_lens = classify_lens_condition(image_bgr=image_bgr)
        detection_res = detect_wildlife(image_bytes)
        detection_res["detections"] = enrich_detections_with_species(
            detection_res["detections"], species_hint=species_hint, image_bgr=image_bgr
        )
        detection_res["detections"] = _classify_detected_people(image_bgr, detection_res["detections"])
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        history_rows = []
        cam_row = {"id": camera_id or "Unknown", "status": "Online"}
        if camera_id:
            cursor.execute("SELECT * FROM cameras WHERE id = %s", (camera_id,))
            found_cam = cursor.fetchone()
            if found_cam:
                cam_row = found_cam
            else:
                camera_id = None

            if camera_id:
                cursor.execute(
                    """
                    SELECT blur_score, brightness_score, contrast_score, reliability_score
                    FROM image_analyses WHERE camera_id = %s ORDER BY created_at ASC LIMIT 30
                    """,
                    (camera_id,),
                )
                history_rows = cursor.fetchall()

        anomaly = detect_image_anomalies(history_rows, quality)
        risk = predict_maintenance_risk(cam_row, history_rows + [quality])
        ai_explanation = generate_health_explanation(
            camera_id or "Camera", ai_lens, anomaly, risk
        )
        hunters = [d for d in detection_res["detections"] if d.get("person_status") == "potential_hunter"]
        if hunters:
            quality["health_status"] = "Warning"
            quality["decision"] = "FLAG"
            hunter_note = f"ALERT: {len(hunters)} unregistered person(s) (Potential Hunter) detected — added to Warning list for admin review."
            ai_explanation = f"{ai_explanation} {hunter_note}".strip()

        cursor.execute(
            """
            INSERT INTO image_analyses (
              camera_id, image_name, lens_status, ai_lens_condition,
              blur_score, brightness_score, contrast_score,
              reliability_score, decision, health_status, ai_explanation,
              image_data, detection_json
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                camera_id,
                filename,
                lens_status,
                ai_lens["condition"],
                quality["blur_score"],
                quality["brightness_score"],
                quality["contrast_score"],
                quality["reliability_score"],
                quality["decision"],
                quality["health_status"],
                ai_explanation,
                image_bytes,
                json.dumps(detection_res),
            ),
        )
        analysis_id = cursor.lastrowid

        # Record wildlife detections (Step 8)
        for det in detection_res["detections"]:
            if det.get("category") == "animal":
                cursor.execute(
                    """
                    INSERT INTO wildlife_detections (
                      analysis_id, camera_id, species, category, confidence, bbox_json
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        analysis_id,
                        camera_id,
                        det.get("species", "Wildlife (Unclassified)"),
                        det.get("category", "animal"),
                        det.get("confidence", 0.0),
                        json.dumps(det.get("bbox", [])),
                    ),
                )

        # Record health history & alert if lens/quality issue detected (Step 5 & 6)
        if camera_id:
            cursor.execute(
                """
                INSERT INTO camera_health_history (
                  camera_id, status, battery_percent, battery_voltage,
                  external_power_available, lens_condition, blur_score,
                  brightness_score, contrast_score, reliability_score,
                  failure_risk_score, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    camera_id,
                    cam_row.get("status", "Online"),
                    cam_row.get("battery_percent"),
                    cam_row.get("battery_voltage"),
                    cam_row.get("external_power_available"),
                    ai_lens["condition"],
                    quality["blur_score"],
                    quality["brightness_score"],
                    quality["contrast_score"],
                    quality["reliability_score"],
                    risk["failure_risk_score"],
                    ai_explanation,
                ),
            )

            if ai_lens["condition"] != "Clean":
                create_health_alert_if_needed(
                    conn,
                    camera_id,
                    f"lens_{ai_lens['condition'].lower().replace(' ', '_')}",
                    "warning" if ai_lens["condition"] in {"Dusty or dirty", "Blurry"} else "critical",
                    ai_explanation,
                )

        if hunters:
            cam_label = camera_id or "Image Analysis"
            cursor.execute(
                """
                INSERT INTO health_alerts (camera_id, analysis_id, alert_type, severity, message)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    camera_id,
                    analysis_id,
                    "potential_hunter_detected",
                    "critical",
                    f"ALERT: {len(hunters)} unregistered person(s) (Potential Hunter) detected ({cam_label})!",
                ),
            )

        conn.commit()
    finally:
        conn.close()

    return jsonify({
        "id": analysis_id,
        "camera_id": camera_id,
        "image_name": filename,
        "lens_status": lens_status,
        "ai_lens_condition": ai_lens["condition"],
        "ai_lens_confidence": ai_lens["confidence"],
        "anomaly": anomaly,
        "predictive_maintenance": risk,
        "ai_explanation": ai_explanation,
        "hunter_alert": bool(hunters),
        "hunter_count": len(hunters),
        "photo_url": f"/api/images/{analysis_id}",
        **quality,
        "wildlife_detection": detection_res,
    })


@app.route("/api/analyses", methods=["GET"])
def get_analyses():
    limit = request.args.get("limit", default=25, type=int)
    try:
        return jsonify(fetch_recent_analyses(limit=max(1, min(limit, 200))))
    except (MySQLError, RuntimeError) as exc:
        return jsonify({"error": f"Database unavailable: {exc}"}), 503


@app.route("/api/analyses/<int:analysis_id>/detection", methods=["GET"])
def get_analysis_detection(analysis_id):
    """Support history.js detection lookup."""
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT detection_json FROM image_analyses WHERE id = %s", (analysis_id,))
        row = cursor.fetchone()
        if not row:
            return jsonify({"error": "Analysis not found"}), 404
        if not row.get("detection_json"):
            return jsonify({"count": 0, "animal_count": 0, "detections": []})
        return jsonify(json.loads(row["detection_json"]))
    finally:
        conn.close()


@app.route("/api/images/<int:analysis_id>", methods=["GET"])
def get_saved_image(analysis_id):
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT image_data, image_name FROM image_analyses WHERE id = %s", (analysis_id,))
        row = cursor.fetchone()
        if not row or not row.get("image_data"):
            return jsonify({"error": "Image not found"}), 404
        name = (row.get("image_name") or "").lower()
        mime = "image/png" if name.endswith(".png") else "image/jpeg"
        return Response(row["image_data"], mimetype=mime)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Step 5 & 6 Routes: Health History, Alerts & AI Health
# ---------------------------------------------------------------------------

@app.route("/api/cameras/<camera_id>/health-history", methods=["GET"])
def get_camera_health_history(camera_id):
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT id, camera_id, status, battery_percent, battery_voltage,
                   external_power_available, lens_condition, blur_score,
                   brightness_score, contrast_score, reliability_score,
                   failure_risk_score, notes, recorded_at
            FROM camera_health_history
            WHERE camera_id = %s
            ORDER BY recorded_at DESC
            LIMIT 50
            """,
            (camera_id,),
        )
        rows = cursor.fetchall()
        for r in rows:
            if r.get("recorded_at"):
                r["recorded_at"] = r["recorded_at"].isoformat()
            if r.get("reliability_score") is not None:
                r["reliability_score"] = float(r["reliability_score"])
            if r.get("failure_risk_score") is not None:
                r["failure_risk_score"] = float(r["failure_risk_score"])
        return jsonify(rows)
    finally:
        conn.close()


def _sync_camera_alerts(conn):
    """Ensure active health_alerts exist for cameras with warnings, low battery, or lens issues."""
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT id, status, battery_percent FROM cameras")
    cams = cursor.fetchall()
    for c in cams:
        cid = c["id"]
        if c["status"] == "Offline":
            create_health_alert_if_needed(conn, cid, "camera_offline", "critical", f"{cid} is Offline. Check power and connectivity.")
        elif c["status"] == "Warning":
            create_health_alert_if_needed(conn, cid, "camera_warning", "warning", f"{cid} is in Warning state and needs attention.")
        if c.get("battery_percent") is not None and float(c["battery_percent"]) < 25:
            bp = float(c["battery_percent"])
            create_health_alert_if_needed(conn, cid, "low_battery", "critical" if bp < 15 else "warning", f"{cid} battery is low ({bp:.0f}%).")

        cursor.execute(
            "SELECT ai_lens_condition, lens_status, ai_explanation FROM image_analyses WHERE camera_id = %s ORDER BY created_at DESC, id DESC LIMIT 1",
            (cid,),
        )
        latest = cursor.fetchone()
        if latest:
            cond = latest.get("ai_lens_condition") or ""
            if cond and cond != "Clean" and not cond.lower().startswith("unknown"):
                msg = latest.get("ai_explanation") or f"{cid} lens condition is {cond}. Inspect the lens."
                create_health_alert_if_needed(
                    conn,
                    cid,
                    f"lens_{cond.lower().replace(' ', '_')}",
                    "critical" if cond in {"Obstructed", "Fogged"} else "warning",
                    msg,
                )

    # Ensure every recent image analysis with an unregistered person (potential_hunter) has a photo alert
    cursor.execute(
        """
        SELECT id, camera_id, detection_json
        FROM image_analyses
        WHERE detection_json LIKE '%potential_hunter%'
        ORDER BY id DESC
        LIMIT 25
        """
    )
    for row in cursor.fetchall():
        aid = row["id"]
        cursor.execute(
            "SELECT id FROM health_alerts WHERE analysis_id = %s AND alert_type = 'potential_hunter_detected' LIMIT 1",
            (aid,),
        )
        if not cursor.fetchone():
            try:
                dets = json.loads(row.get("detection_json") or "{}").get("detections") or []
                h_count = sum(1 for d in dets if d.get("person_status") == "potential_hunter")
            except Exception:
                h_count = 1
            if h_count > 0:
                cam_id = row.get("camera_id")
                cam_label = cam_id or "Image Analysis"
                cursor.execute(
                    """
                    INSERT INTO health_alerts (camera_id, analysis_id, alert_type, severity, message)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        cam_id,
                        aid,
                        "potential_hunter_detected",
                        "critical",
                        f"ALERT: {h_count} unregistered person(s) (Potential Hunter) detected ({cam_label})!",
                    ),
                )
    conn.commit()


@app.route("/api/alerts", methods=["GET"])
def get_health_alerts():
    include_ack = request.args.get("include_acknowledged", "false").lower() == "true"
    conn = get_connection()
    try:
        _sync_camera_alerts(conn)
        cursor = conn.cursor(dictionary=True)
        if include_ack:
            cursor.execute("SELECT * FROM health_alerts ORDER BY created_at DESC LIMIT 100")
        else:
            cursor.execute("SELECT * FROM health_alerts WHERE acknowledged = FALSE ORDER BY created_at DESC LIMIT 100")
        rows = cursor.fetchall()
        for r in rows:
            for k in ("created_at", "acknowledged_at"):
                if r.get(k):
                    r[k] = r[k].isoformat()
            if r.get("analysis_id"):
                r["photo_url"] = f"/api/images/{r['analysis_id']}" 
        return jsonify(rows)
    finally:
        conn.close()


@app.route("/api/alerts/<int:alert_id>/acknowledge", methods=["POST"])
@require_role("admin", "operator")
def acknowledge_alert(alert_id):
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE health_alerts SET acknowledged = TRUE, acknowledged_at = NOW() WHERE id = %s",
            (alert_id,),
        )
        if cursor.rowcount == 0:
            return jsonify({"error": "Alert not found"}), 404
        conn.commit()
    finally:
        conn.close()
    log_audit("ACK_ALERT", str(alert_id))
    return jsonify({"message": "Alert acknowledged", "id": alert_id})


# ---------------------------------------------------------------------------
# Step 7 Routes: Lifecycle, Warranty & Maintenance
# ---------------------------------------------------------------------------

@app.route("/api/lifecycle/reminders", methods=["GET"])
def lifecycle_reminders():
    try:
        cameras = get_cameras_with_configuration()
        return jsonify({"reminders": evaluate_lifecycle_reminders(cameras)})
    except (MySQLError, RuntimeError) as exc:
        return jsonify({"error": f"Database unavailable: {exc}"}), 503


@app.route("/api/cameras/<camera_id>/maintenance", methods=["GET"])
def list_maintenance_records(camera_id):
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT * FROM maintenance_records WHERE camera_id = %s ORDER BY service_date DESC",
            (camera_id,),
        )
        rows = cursor.fetchall()
        for r in rows:
            for k in ("service_date", "next_due_date", "created_at"):
                if r.get(k):
                    r[k] = r[k].isoformat()
            if r.get("cost") is not None:
                r["cost"] = float(r["cost"])
        return jsonify(rows)
    finally:
        conn.close()


@app.route("/api/cameras/<camera_id>/maintenance", methods=["POST"])
@require_role("admin", "operator")
def add_maintenance_record(camera_id):
    data = request.get_json(silent=True) or {}
    try:
        service_date = parse_optional_date(data.get("service_date")) or datetime.now(timezone.utc).date().isoformat()
        next_due_date = parse_optional_date(data.get("next_due_date"))
        cost = parse_optional_float(data.get("cost"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    service_type = str(data.get("service_type") or "Routine Inspection").strip()
    technician = (data.get("technician") or "").strip() or None
    notes = (data.get("notes") or "").strip() or None

    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM cameras WHERE id = %s", (camera_id,))
        if not cursor.fetchone():
            return jsonify({"error": f"Camera {camera_id} not found"}), 404

        cursor.execute(
            """
            INSERT INTO maintenance_records (
              camera_id, service_date, service_type, technician, cost, notes, next_due_date
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (camera_id, service_date, service_type, technician, cost, notes, next_due_date),
        )
        record_id = cursor.lastrowid
        cursor.execute(
            """
            UPDATE cameras
            SET last_maintenance_date = %s,
                next_maintenance_date = COALESCE(%s, next_maintenance_date),
                camera_megapixels = COALESCE(%s, camera_megapixels)
            WHERE id = %s
            """,
            (service_date, next_due_date, camera_id),
        )
        conn.commit()
    finally:
        conn.close()

    log_audit("ADD_MAINTENANCE", camera_id, service_type)
    return jsonify({"message": "Maintenance record added", "id": record_id}), 201


@app.route("/api/cameras/<camera_id>/replacements", methods=["GET"])
def list_replacements(camera_id):
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT * FROM camera_replacements WHERE camera_id = %s ORDER BY replaced_on DESC",
            (camera_id,),
        )
        rows = cursor.fetchall()
        for r in rows:
            for k in ("replaced_on", "created_at"):
                if r.get(k):
                    r[k] = r[k].isoformat()
        return jsonify(rows)
    finally:
        conn.close()


@app.route("/api/cameras/<camera_id>/replacements", methods=["POST"])
@require_role("admin", "operator")
def add_replacement(camera_id):
    data = request.get_json(silent=True) or {}
    try:
        replaced_on = parse_optional_date(data.get("replaced_on")) or datetime.now(timezone.utc).date().isoformat()
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    old_serial = (data.get("old_serial_number") or "").strip() or None
    new_serial = (data.get("new_serial_number") or "").strip() or None
    reason = (data.get("reason") or "").strip() or None

    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM cameras WHERE id = %s", (camera_id,))
        if not cursor.fetchone():
            return jsonify({"error": f"Camera {camera_id} not found"}), 404
        cursor.execute(
            """
            INSERT INTO camera_replacements (camera_id, replaced_on, old_serial_number, new_serial_number, reason)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (camera_id, replaced_on, old_serial, new_serial, reason),
        )
        rec_id = cursor.lastrowid
        if new_serial:
            cursor.execute("UPDATE cameras SET serial_number = %s WHERE id = %s", (new_serial, camera_id))
        conn.commit()
    finally:
        conn.close()

    log_audit("ADD_REPLACEMENT", camera_id, f"new_serial={new_serial}")
    return jsonify({"message": "Replacement recorded", "id": rec_id}), 201


# ---------------------------------------------------------------------------
# Step 8 Routes: Wildlife Detection & Monitoring
# ---------------------------------------------------------------------------

@app.route("/api/wildlife/detections", methods=["GET"])
def list_wildlife_detections():
    camera_id = (request.args.get("camera_id") or "").strip()
    species = (request.args.get("species") or "").strip()
    limit = request.args.get("limit", default=100, type=int)

    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        query = "SELECT * FROM wildlife_detections WHERE 1=1"
        params = []
        if camera_id:
            query += " AND camera_id = %s"
            params.append(camera_id)
        if species:
            query += " AND LOWER(species) LIKE %s"
            params.append(f"%{species.lower()}%")
        query += " ORDER BY detected_at DESC LIMIT %s"
        params.append(max(1, min(limit, 500)))
        cursor.execute(query, tuple(params))
        rows = cursor.fetchall()
        for r in rows:
            if r.get("detected_at"):
                r["detected_at"] = r["detected_at"].isoformat()
            r["profile"] = get_species_profile(r.get("species"))
        return jsonify(rows)
    finally:
        conn.close()



@app.route("/api/wildlife/identify", methods=["POST"])
def identify_wildlife_species():
    uploaded, err = validate_uploaded_image()
    if err:
        return err
    filename, image_bytes = uploaded
    camera_id = (request.form.get("camera_id") or "").strip() or None
    species_hint = (request.form.get("species_hint") or "").strip() or None

    try:
        image_bgr = decode_image(image_bytes)
        detection_result = detect_wildlife(image_bytes)
        detection_result["detections"] = enrich_detections_with_species(
            detection_result["detections"], species_hint=species_hint, image_bgr=image_bgr
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    # Save animal detections (or fallback species_hint) & compute network population counts
    conn = get_connection()
    species_counts_in_image = {}
    network_population = {}
    try:
        cursor = conn.cursor(dictionary=True)
        if camera_id:
            cursor.execute("SELECT id FROM cameras WHERE id = %s", (camera_id,))
            if not cursor.fetchone():
                camera_id = None

        for det in detection_result["detections"]:
            sp = det.get("species") or "Wildlife (Unclassified)"
            species_counts_in_image[sp] = species_counts_in_image.get(sp, 0) + 1
            if det.get("category") == "animal":
                cursor.execute(
                    """
                    INSERT INTO wildlife_detections (camera_id, species, category, confidence, bbox_json)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (camera_id, sp, "animal", det.get("confidence", 0.0), json.dumps(det.get("box", []))),
                )
        conn.commit()

        cursor.execute("SELECT species, COUNT(*) AS cnt FROM wildlife_detections GROUP BY species")
        for row in cursor.fetchall():
            network_population[row["species"]] = int(row["cnt"])
    finally:
        conn.close()

    species_summary = []
    for sp, count_in_img in species_counts_in_image.items():
        prof = get_species_profile(sp)
        species_summary.append({
            "species": sp,
            "count_in_image": count_in_img,
            "recorded_population": network_population.get(sp, count_in_img),
            **prof,
        })

    return jsonify({
        "filename": filename,
        "wildlife_detection": detection_result,
        "detections": detection_result["detections"],
        "species_summary": species_summary,
    })


@app.route("/api/wildlife/stats", methods=["GET"])
def wildlife_statistics():
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT camera_id, species, category, confidence, detected_at FROM wildlife_detections")
        rows = cursor.fetchall()
        for r in rows:
            if r.get("detected_at"):
                r["detected_at"] = r["detected_at"].isoformat()
        return jsonify(compute_wildlife_stats(rows))
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Step 9 Routes: Analytics & Reporting
# ---------------------------------------------------------------------------

@app.route("/api/analytics/dashboard", methods=["GET"])
def analytics_dashboard():
    cameras = get_cameras_with_configuration()
    analyses = fetch_recent_analyses(limit=300)
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT camera_id, species, category, confidence, detected_at FROM wildlife_detections")
        wildlife_rows = cursor.fetchall()
        for r in wildlife_rows:
            if r.get("detected_at"):
                r["detected_at"] = r["detected_at"].isoformat()

        cursor.execute("SELECT camera_id, battery_percent, recorded_at FROM camera_health_history ORDER BY recorded_at ASC LIMIT 100")
        history_rows = cursor.fetchall()
        for r in history_rows:
            if r.get("recorded_at"):
                r["recorded_at"] = r["recorded_at"].isoformat()

        cursor.execute("SELECT camera_id, service_type, service_date FROM maintenance_records")
        maint_rows = cursor.fetchall()
    finally:
        conn.close()

    return jsonify(
        build_analytics_dashboard(cameras, analyses, wildlife_rows, history_rows, maint_rows)
    )


@app.route("/api/reports/export", methods=["GET"])
def export_report():
    fmt = request.args.get("format", "csv").strip().lower()
    cameras = get_cameras_with_configuration()
    analyses = fetch_recent_analyses(limit=300)
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT camera_id, species, category, confidence, detected_at FROM wildlife_detections")
        wildlife_rows = cursor.fetchall()
        for r in wildlife_rows:
            if r.get("detected_at"):
                r["detected_at"] = r["detected_at"].isoformat()
    finally:
        conn.close()

    if fmt == "json":
        return jsonify({
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "cameras": cameras,
            "analyses": analyses,
            "wildlife_detections": wildlife_rows,
        })

    csv_text = export_report_csv(cameras, analyses, wildlife_rows)
    return Response(
        csv_text,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=wildsense_report.csv"},
    )


# ---------------------------------------------------------------------------
# Step 10 Routes: Auth, RBAC, Admin & Backup
# ---------------------------------------------------------------------------

@app.route("/api/auth/me", methods=["GET"])
def auth_me():
    _ensure_default_users()
    sess_user = session.get("user")
    return jsonify({
        "auth_enabled": is_auth_enabled(),
        "authenticated": bool(sess_user),
        "user": sess_user,
    })


@app.route("/api/workers", methods=["GET"])
def list_workers():
    rows = _fetch_workers_with_signatures()
    out = []
    for r in rows:
        out.append({
            "id": r["id"],
            "name": r["name"],
            "badge_id": r.get("badge_id"),
            "role_title": r.get("role_title"),
            "photo_url": f"/api/workers/{r['id']}/photo",
            "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
        })
    return jsonify(out)


@app.route("/api/workers", methods=["POST"])
@require_role("admin")
def register_worker():
    name = (request.form.get("name") or "").strip()
    badge_id = (request.form.get("badge_id") or "").strip() or None
    role_title = (request.form.get("role_title") or "Forest Worker").strip()
    login_username = (request.form.get("username") or "").strip()
    login_password = request.form.get("password") or ""
    if not name:
        return jsonify({"error": "Worker name is required"}), 400
    if "photo" not in request.files or not request.files["photo"].filename:
        return jsonify({"error": "Worker reference photo is required"}), 400
    photo_bytes = request.files["photo"].read()
    try:
        sig = compute_worker_signature(photo_bytes)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    conn = get_connection()
    try:
        cursor = conn.cursor()
        if login_username:
            if not login_password or len(login_password) < 6:
                return jsonify({"error": "Worker password must be at least 6 characters"}), 400
            cursor.execute("SELECT id FROM users WHERE username = %s", (login_username,))
            if cursor.fetchone():
                return jsonify({"error": f"Username '{login_username}' already exists"}), 409
            cursor.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s)",
                (login_username, hash_password(login_password), "worker"),
            )

        cursor.execute(
            "INSERT INTO workers (name, badge_id, role_title, photo_data, face_signature) VALUES (%s, %s, %s, %s, %s)",
            (name, badge_id, role_title, photo_bytes, sig),
        )
        worker_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()

    log_audit("REGISTER_WORKER", name, f"badge={badge_id}")
    return jsonify({"message": "Worker registered", "id": worker_id, "name": name, "photo_url": f"/api/workers/{worker_id}/photo"}), 201


@app.route("/api/workers/<int:worker_id>", methods=["DELETE"])
@require_role("admin")
def delete_worker(worker_id):
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM workers WHERE id = %s", (worker_id,))
        if cursor.rowcount == 0:
            return jsonify({"error": "Worker not found"}), 404
        conn.commit()
    finally:
        conn.close()
    log_audit("DELETE_WORKER", str(worker_id))
    return jsonify({"message": "Worker removed", "id": worker_id})


@app.route("/api/workers/<int:worker_id>/photo", methods=["GET"])
def get_worker_photo(worker_id):
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT photo_data FROM workers WHERE id = %s", (worker_id,))
        row = cursor.fetchone()
        if not row or not row.get("photo_data"):
            return jsonify({"error": "Photo not found"}), 404
        return Response(row["photo_data"], mimetype="image/jpeg")
    finally:
        conn.close()


@app.route("/api/auth/register", methods=["POST"])
def auth_register():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()
    email = (data.get("email") or "").strip() or None
    password = str(data.get("password") or "")
    role = str(data.get("role") or "operator").strip().lower()
    if role not in ALLOWED_ROLES:
        role = "operator"
    if not username:
        return jsonify({"error": "Username is required"}), 400

    try:
        pw_hash = hash_password(password)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM users WHERE username = %s", (username,))
        if cursor.fetchone():
            return jsonify({"error": "Username already exists"}), 409
        cursor.execute("SELECT COUNT(*) FROM users")
        is_first = cursor.fetchone()[0] == 0
        assigned_role = "admin" if is_first else role
        cursor.execute(
            "INSERT INTO users (username, email, password_hash, role) VALUES (%s, %s, %s, %s)",
            (username, email, pw_hash, assigned_role),
        )
        conn.commit()
    finally:
        conn.close()

    return jsonify({"message": "User registered", "username": username, "role": assigned_role}), 201


@app.route("/api/auth/login", methods=["POST"])
def auth_login():
    _ensure_default_users()
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    if not username or not password:
        return jsonify({"error": "Username and password are required"}), 400

    try:
        conn = get_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT id, username, email, password_hash, role, active FROM users WHERE username = %s", (username,))
            user = cursor.fetchone()
        finally:
            conn.close()
    except Exception as exc:
        return jsonify({"error": f"Database connection failed. Ensure MySQL is running ({exc})"}), 503

    if not user or not user.get("active") or user.get("role") not in ("admin", "worker", "operator") or not verify_password(password, user.get("password_hash")):
        return jsonify({"error": "Invalid username or password"}), 401

    session["user"] = {
        "id": user["id"],
        "username": user["username"],
        "email": user["email"],
        "role": user["role"],
        "authenticated": True,
    }
    log_audit("LOGIN", username)
    return jsonify({"message": "Logged in", "user": session["user"]})


@app.route("/api/auth/logout", methods=["POST"])
def auth_logout():
    session.pop("user", None)
    return jsonify({"message": "Logged out"})


@app.route("/api/admin/users", methods=["GET"])
@require_role("admin")
def admin_list_users():
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id, username, email, role, active, created_at FROM users ORDER BY id ASC")
        rows = cursor.fetchall()
        for r in rows:
            if r.get("created_at"):
                r["created_at"] = r["created_at"].isoformat()
        return jsonify(rows)
    finally:
        conn.close()


@app.route("/api/admin/users/<int:user_id>/role", methods=["PUT"])
@require_role("admin")
def admin_update_role(user_id):
    data = request.get_json(silent=True) or {}
    role = str(data.get("role") or "").strip().lower()
    if role not in ALLOWED_ROLES:
        return jsonify({"error": f"Invalid role. Must be one of {ALLOWED_ROLES}"}), 400
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET role = %s WHERE id = %s", (role, user_id))
        if cursor.rowcount == 0:
            return jsonify({"error": "User not found"}), 404
        conn.commit()
    finally:
        conn.close()
    log_audit("UPDATE_USER_ROLE", str(user_id), f"role={role}")
    return jsonify({"message": "Role updated", "id": user_id, "role": role})


@app.route("/api/admin/logs", methods=["GET"])
@require_role("admin")
def admin_logs():
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT 50")
        rows = cursor.fetchall()
        for r in rows:
            if r.get("created_at"):
                r["created_at"] = r["created_at"].isoformat()
        return jsonify(rows)
    finally:
        conn.close()


@app.route("/api/admin/backup", methods=["POST"])
@require_role("admin")
def admin_create_backup():
    conn = get_connection()
    try:
        info = create_json_backup(conn)
    finally:
        conn.close()
    log_audit("CREATE_BACKUP", info["filename"])
    return jsonify(info), 201


@app.route("/api/admin/backups", methods=["GET"])
@require_role("admin")
def admin_list_backups():
    return jsonify(list_backups())


@app.route("/api/admin/restore", methods=["POST"])
@require_role("admin")
def admin_restore_backup():
    data = request.get_json(silent=True) or {}
    filename = str(data.get("filename") or "").strip()
    if not filename:
        return jsonify({"error": "Backup filename is required"}), 400
    conn = get_connection()
    try:
        result = restore_json_backup(conn, filename)
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    finally:
        conn.close()
    log_audit("RESTORE_BACKUP", filename)
    return jsonify(result)


if __name__ == "__main__":
    try:
        ensure_schema()
    except Exception as exc:
        app.logger.warning("Startup schema check skipped: %s", exc)
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
