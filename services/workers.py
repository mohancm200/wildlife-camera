"""Authorized Worker Face & Appearance Registry for Unregistered Person (Hunter) Detection.

Uses OpenCV's built-in deep learning face pipeline (YuNet FaceDetectorYN + SFace FaceRecognizerSF)
with automatic model caching in `models/`, and falls back to LBP/histogram matching only when
ONNX face models are unavailable (e.g. offline test environments).
"""

import json
import logging
import threading
import urllib.request
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
YUNET_MODEL_PATH = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
SFACE_MODEL_PATH = MODELS_DIR / "face_recognition_sface_2021dec.onnx"

YUNET_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_detection_yunet/face_detection_yunet_2023mar.onnx"
)
SFACE_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_recognition_sface/face_recognition_sface_2021dec.onnx"
)

# Official OpenCV SFace cosine similarity threshold (FR_COSINE)
SFACE_MATCH_THRESHOLD = 0.363

_MODEL_LOCK = threading.Lock()
_YUNET_DETECTOR = None
_SFACE_RECOGNIZER = None
_MODELS_UNAVAILABLE = False
_WORKER_SFACE_CACHE = {}


def _download_model(url, dest_path):
    import ssl
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists() and dest_path.stat().st_size > 10_000:
        return True
    tmp_path = dest_path.with_suffix(".onnx.tmp")
    try:
        try:
            import requests
            r = requests.get(url, timeout=45, headers={"User-Agent": "WildSense/1.0"}, stream=True)
            r.raise_for_status()
            with open(tmp_path, "wb") as out:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        out.write(chunk)
        except Exception:
            req = urllib.request.Request(url, headers={"User-Agent": "WildSense/1.0"})
            try:
                ctx = ssl.create_default_context()
                resp = urllib.request.urlopen(req, timeout=45, context=ctx)
            except Exception:
                ctx = ssl._create_unverified_context()
                resp = urllib.request.urlopen(req, timeout=45, context=ctx)
            with resp, open(tmp_path, "wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
        if tmp_path.exists() and tmp_path.stat().st_size > 10_000:
            tmp_path.replace(dest_path)
            logger.info("Downloaded face model %s", dest_path.name)
            return True
    except Exception as exc:
        logger.warning("Could not download face model %s: %s", dest_path.name, exc)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return False


def _get_face_models():
    """Return (yunet_detector, sface_recognizer) or (None, None) if unavailable."""
    global _YUNET_DETECTOR, _SFACE_RECOGNIZER, _MODELS_UNAVAILABLE
    if _YUNET_DETECTOR is not None and _SFACE_RECOGNIZER is not None:
        return _YUNET_DETECTOR, _SFACE_RECOGNIZER
    if _MODELS_UNAVAILABLE:
        return None, None
    if not (hasattr(cv2, "FaceDetectorYN") and hasattr(cv2, "FaceRecognizerSF")):
        _MODELS_UNAVAILABLE = True
        return None, None

    with _MODEL_LOCK:
        if _YUNET_DETECTOR is not None and _SFACE_RECOGNIZER is not None:
            return _YUNET_DETECTOR, _SFACE_RECOGNIZER
        if _MODELS_UNAVAILABLE:
            return None, None

        ok_y = _download_model(YUNET_URL, YUNET_MODEL_PATH)
        ok_s = _download_model(SFACE_URL, SFACE_MODEL_PATH)
        if not (ok_y and ok_s):
            _MODELS_UNAVAILABLE = True
            return None, None

        try:
            detector = cv2.FaceDetectorYN.create(
                str(YUNET_MODEL_PATH),
                "",
                (320, 320),
                score_threshold=0.50,
                nms_threshold=0.30,
                top_k=5000,
            )
            recognizer = cv2.FaceRecognizerSF.create(str(SFACE_MODEL_PATH), "")
            _YUNET_DETECTOR = detector
            _SFACE_RECOGNIZER = recognizer
            return _YUNET_DETECTOR, _SFACE_RECOGNIZER
        except Exception as exc:
            logger.warning("Failed to initialize OpenCV SFace/YuNet models: %s", exc)
            _MODELS_UNAVAILABLE = True
            return None, None


def _enhance_clahe_bgr(img_bgr):
    lab = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    l_eq = clahe.apply(l_ch)
    return cv2.cvtColor(cv2.merge([l_eq, a_ch, b_ch]), cv2.COLOR_LAB2BGR)


def _pick_primary_face(faces, width, height, is_person_box=False):
    """Select the primary face in a crop, preferring the upper-center main subject."""
    if faces is None or len(faces) == 0:
        return None
    target_cx = width * 0.50
    target_cy = height * (0.28 if is_person_box else 0.44)
    diag = float(np.hypot(width, height)) + 1e-6

    best_face = None
    best_rank = -1.0
    for f in faces:
        fx, fy, fw, fh = float(f[0]), float(f[1]), float(f[2]), float(f[3])
        score = float(f[14]) if len(f) > 14 else 1.0
        cx = fx + fw * 0.5
        cy = fy + fh * 0.5
        dist = float(np.hypot(cx - target_cx, cy - target_cy)) / diag
        area_frac = (fw * fh) / float(max(1, width * height))
        rank = (area_frac * 3.0 + 0.25 * score) * max(0.25, 1.15 - dist)
        if rank > best_rank:
            best_rank = rank
            best_face = f
    return best_face


def _extract_sface_embeddings(img_bgr, is_person_box=False, include_flipped=False):
    """Detect the primary face with YuNet and extract L2-normalized 128-D SFace embedding(s)."""
    detector, recognizer = _get_face_models()
    if detector is None or recognizer is None or img_bgr is None or img_bgr.size == 0:
        return []

    h, w = img_bgr.shape[:2]
    work = img_bgr
    min_dim = min(h, w)
    if min_dim < 240:
        scale = min(3.0, 240.0 / max(1, min_dim))
        work = cv2.resize(img_bgr, (int(round(w * scale)), int(round(h * scale))), interpolation=cv2.INTER_CUBIC)

    wh, ww = work.shape[:2]
    candidates = [work, _enhance_clahe_bgr(work)]

    if ww < 16 or wh < 16:
        return []

    embeddings = []
    with _MODEL_LOCK:
        try:
            for cand in candidates:
                cand_c = np.ascontiguousarray(cand, dtype=np.uint8)
                detector.setInputSize((ww, wh))
                _, faces = detector.detect(cand_c)
                if faces is None or len(faces) == 0:
                    continue
                primary = _pick_primary_face(faces, ww, wh, is_person_box=is_person_box)
                if primary is None:
                    continue
                aligned = recognizer.alignCrop(cand_c, primary)
                feat = recognizer.feature(aligned).flatten().astype(np.float32)
                norm = float(np.linalg.norm(feat))
                if norm > 1e-8:
                    embeddings.append(feat / norm)
                if include_flipped:
                    aligned_flip = cv2.flip(aligned, 1)
                    feat_flip = recognizer.feature(aligned_flip).flatten().astype(np.float32)
                    norm_flip = float(np.linalg.norm(feat_flip))
                    if norm_flip > 1e-8:
                        embeddings.append(feat_flip / norm_flip)
                break

            # If still not found, try horizontally flipped crop (helps some 3/4 profile angles)
            if not embeddings and include_flipped:
                flipped_work = np.ascontiguousarray(cv2.flip(work, 1), dtype=np.uint8)
                detector.setInputSize((ww, wh))
                _, faces = detector.detect(flipped_work)
                if faces is not None and len(faces) > 0:
                    primary = _pick_primary_face(faces, ww, wh, is_person_box=is_person_box)
                    if primary is not None:
                        aligned = recognizer.alignCrop(flipped_work, primary)
                        feat = recognizer.feature(aligned).flatten().astype(np.float32)
                        norm = float(np.linalg.norm(feat))
                        if norm > 1e-8:
                            embeddings.append(feat / norm)
        except Exception as exc:
            logger.warning("SFace/YuNet inference error: %s", exc)
            return []

    return embeddings


def _lbp_head_vec(img_bgr):
    """4x4 spatial Local Binary Pattern (LBP) histogram fallback when ONNX models are offline."""
    g = cv2.resize(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY), (48, 48)).astype(np.int16)
    center = g[1:-1, 1:-1]
    code = np.zeros_like(center, dtype=np.uint8)
    for bit, (dy, dx) in enumerate([(-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1)]):
        code |= ((g[1 + dy : 47 + dy, 1 + dx : 47 + dx] >= center).astype(np.uint8) << bit)
    parts = []
    for y in range(4):
        for x in range(4):
            cell = code[y * 11 : (y + 1) * 11, x * 11 : (x + 1) * 11]
            h = np.bincount(cell.ravel(), minlength=256).astype(np.float32)
            h /= (np.linalg.norm(h) + 1e-8)
            parts.append(h)
    v = np.concatenate(parts)
    v /= (np.linalg.norm(v) + 1e-8)
    return [round(float(x), 5) for x in v]


def _head_crop(img_bgr, is_worker_portrait=False):
    h, w = img_bgr.shape[:2]
    y1 = int(h * (0.72 if is_worker_portrait else 0.50))
    x0 = int(w * 0.15)
    x1 = max(x0 + 16, int(w * 0.85))
    return img_bgr[: max(16, y1), x0:x1]


def _extract_fallback_features(image_bgr, is_person_box=False):
    head = _head_crop(image_bgr, is_worker_portrait=not is_person_box)
    a = cv2.resize(head, (64, 64))
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    ga = clahe.apply(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY))
    gray_hist = cv2.calcHist([ga], [0], None, [32], [0, 256]).flatten()
    gray_hist = gray_hist / (np.linalg.norm(gray_hist) + 1e-8)
    return {
        "lbp": _lbp_head_vec(head),
        "hist": [round(float(x), 5) for x in gray_hist],
    }


def compute_worker_signature(image_bytes):
    arr = np.frombuffer(image_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        raise ValueError("Could not decode worker photo")

    payload = _extract_fallback_features(img, is_person_box=False)
    sface_embs = _extract_sface_embeddings(img, is_person_box=False, include_flipped=False)
    if sface_embs:
        payload["sface"] = [round(float(x), 6) for x in sface_embs[0]]
    return json.dumps(payload)


def _cosine_sim(a, b):
    na = np.linalg.norm(a)
    nb = np.linalg.norm(b)
    if na < 1e-8 or nb < 1e-8:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def _get_worker_sface_vec(w_row, parsed_sig):
    if parsed_sig and isinstance(parsed_sig.get("sface"), list) and len(parsed_sig["sface"]) == 128:
        v = np.array(parsed_sig["sface"], dtype=np.float32)
        n = float(np.linalg.norm(v))
        return (v / n) if n > 1e-8 else None

    wid = w_row.get("id")
    photo_data = w_row.get("photo_data")
    if not photo_data:
        return None
    cache_key = (wid, len(photo_data))
    if cache_key in _WORKER_SFACE_CACHE:
        return _WORKER_SFACE_CACHE[cache_key]

    arr = np.frombuffer(bytes(photo_data), np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        return None
    embs = _extract_sface_embeddings(img, is_person_box=False, include_flipped=False)
    vec = embs[0] if embs else None
    if vec is not None and wid is not None:
        _WORKER_SFACE_CACHE[cache_key] = vec
    return vec


def match_person_against_workers(image_bgr, box, workers):
    """Compare a detected person crop against registered worker signatures.

    Returns:
      {"matched": True, "worker": {...}, "similarity": float}
      or {"matched": False, "similarity": float}
    """
    if not workers or image_bgr is None or image_bgr.size == 0:
        return {"matched": False, "similarity": 0.0}

    h, w = image_bgr.shape[:2]
    crop = image_bgr
    is_box = False
    if box and len(box) >= 4:
        x1, y1, x2, y2 = [int(round(float(v))) for v in box[:4]]
        # Slight top/side padding so tight YOLO boxes don't clip forehead/chin
        bw = max(1, x2 - x1)
        bh = max(1, y2 - y1)
        pad_x = int(bw * 0.08)
        pad_top = int(bh * 0.08)
        x1 = max(0, x1 - pad_x)
        y1 = max(0, y1 - pad_top)
        x2 = min(w, x2 + pad_x)
        y2 = min(h, y2)
        if x2 > x1 + 10 and y2 > y1 + 10:
            crop = image_bgr[y1:y2, x1:x2]
            is_box = True

    detector, recognizer = _get_face_models()
    sface_active = detector is not None and recognizer is not None

    if not sface_active:
        logger.warning("SFace/YuNet models unavailable (cv2=%s); flagging person as unregistered.", cv2.__version__)
        return {"matched": False, "similarity": 0.0}

    query_embs = _extract_sface_embeddings(crop, is_person_box=is_box, include_flipped=True)
    if not query_embs:
        logger.info("No detectable face in person crop; flagging as unregistered.")
        return {"matched": False, "similarity": 0.0}

    best_score = -1.0
    best_worker = None
    for w_row in workers:
        parsed = None
        raw_sig = w_row.get("face_signature")
        if raw_sig:
            try:
                parsed = json.loads(raw_sig)
            except Exception:
                parsed = None
        ref_vec = _get_worker_sface_vec(w_row, parsed)
        if ref_vec is None:
            continue

        score = max(_cosine_sim(qv, ref_vec) for qv in query_embs)
        if score > best_score:
            best_score = score
            best_worker = w_row

    clamped = max(0.0, best_score)
    matched = bool(best_worker is not None and best_score >= SFACE_MATCH_THRESHOLD)
    logger.info(
        "SFace match result: best_worker=%s score=%.3f threshold=%.3f matched=%s",
        best_worker.get("name") if best_worker else None,
        clamped,
        SFACE_MATCH_THRESHOLD,
        matched,
    )
    if matched:
        return {"matched": True, "worker": best_worker, "similarity": round(clamped, 3)}
    return {"matched": False, "similarity": round(clamped, 3)}
