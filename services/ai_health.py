"""Step 6: AI-Based Camera Health Monitoring.

Provides:
1. AI Lens Condition Detection (Clean, Dusty or dirty, Fogged, Obstructed, Blurry)
2. AI Image Anomaly Detection (IsolationForest with statistical fallback)
3. Predictive Maintenance Risk Scoring (battery, connectivity, image quality)
4. AI Health Explanation & Inspection Guidance
"""

from datetime import datetime, timezone
import cv2
import numpy as np

try:
    from sklearn.ensemble import IsolationForest
    HAS_SKLEARN = True
except ImportError:
    IsolationForest = None
    HAS_SKLEARN = False


LENS_CONDITIONS = (
    "Clean",
    "Dusty or dirty",
    "Fogged",
    "Obstructed",
    "Blurry",
)


def extract_lens_features(image_bgr):
    """Extract computer-vision features from a BGR OpenCV image."""
    if image_bgr is None or image_bgr.size == 0:
        raise ValueError("Invalid image array")

    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape

    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    gx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
    tenengrad = float(np.mean(gx ** 2 + gy ** 2))

    brightness = float(np.mean(gray))
    contrast = float(np.std(gray))

    # Dark/occluded region ratio (obstruction indicator)
    dark_ratio = float(np.mean(gray < 20))
    bright_ratio = float(np.mean(gray > 235))

    # Fog/haze indicator: high brightness + low local contrast + low saturation
    hsv = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2HSV)
    mean_saturation = float(np.mean(hsv[:, :, 1]))

    # Grid-based local variance for dust/smudge spots
    grid_h, grid_w = max(1, h // 4), max(1, w // 4)
    cell_vars = []
    for r in range(0, h - grid_h + 1, grid_h):
        for c in range(0, w - grid_w + 1, grid_w):
            cell = gray[r : r + grid_h, c : c + grid_w]
            cell_vars.append(float(cv2.Laplacian(cell, cv2.CV_64F).var()))
    cell_var_std = float(np.std(cell_vars)) if cell_vars else 0.0
    cell_var_mean = float(np.mean(cell_vars)) if cell_vars else 0.0
    cell_var_min = float(np.min(cell_vars)) if cell_vars else 0.0
    patch_unevenness = float(cell_var_std / (cell_var_mean + 1.0))

    return {
        "blur_score": round(blur_score, 2),
        "tenengrad": round(tenengrad, 2),
        "brightness": round(brightness, 2),
        "contrast": round(contrast, 2),
        "dark_ratio": round(dark_ratio, 4),
        "bright_ratio": round(bright_ratio, 4),
        "mean_saturation": round(mean_saturation, 2),
        "patch_unevenness": round(patch_unevenness, 3),
        "cell_var_min": round(cell_var_min, 2),
    }


def classify_lens_condition(image_bgr=None, metrics=None):
    """Classify lens condition into Clean, Dusty or dirty, Fogged, Obstructed, or Blurry."""
    if image_bgr is not None:
        features = extract_lens_features(image_bgr)
    elif metrics is not None:
        features = {
            "blur_score": float(metrics.get("blur_score") or 0.0),
            "brightness": float(metrics.get("brightness_score") or metrics.get("brightness") or 120.0),
            "contrast": float(metrics.get("contrast_score") or metrics.get("contrast") or 40.0),
            "dark_ratio": float(metrics.get("dark_ratio") or 0.0),
            "bright_ratio": float(metrics.get("bright_ratio") or 0.0),
            "mean_saturation": float(metrics.get("mean_saturation") or 60.0),
            "patch_unevenness": float(metrics.get("patch_unevenness") or 0.3),
            "cell_var_min": float(metrics.get("cell_var_min") or 50.0),
        }
    else:
        return {"condition": "Clean", "confidence": 0.5, "features": {}}

    blur = features["blur_score"]
    brightness = features["brightness"]
    contrast = features["contrast"]
    dark_ratio = features.get("dark_ratio", 0.0)
    mean_sat = features.get("mean_saturation", 60.0)
    unevenness = features.get("patch_unevenness", 0.3)
    cell_var_min = features.get("cell_var_min", 50.0)

    # Priority order:
    # 1. Obstructed: nearly full occlusion (dark_ratio >= 0.85 or pitch-black low-contrast frame)
    # 2. Fogged: bright, low-contrast, low-saturation veil
    # 3. Blurry: low global Laplacian sharpness
    # 4. Dusty or dirty: uneven patch sharpness or smudged patches on an otherwise sharp frame
    # 5. Clean
    if dark_ratio >= 0.85 or (brightness < 25 and contrast < 15):
        condition = "Obstructed"
        confidence = min(0.98, 0.75 + dark_ratio * 0.22)
    elif contrast < 24 and brightness >= 115 and mean_sat < 55:
        condition = "Fogged"
        confidence = min(0.95, 0.70 + (24 - contrast) / 50.0)
    elif blur < 40:
        condition = "Blurry"
        confidence = min(0.96, 0.70 + max(0.0, (40 - blur) / 60.0))
    elif (unevenness > 0.55 and cell_var_min < 25) or unevenness > 1.25 or (blur < 75 and contrast < 30):
        condition = "Dusty or dirty"
        confidence = min(0.90, 0.68 + min(0.22, unevenness * 0.12))
    else:
        condition = "Clean"
        confidence = min(0.97, 0.75 + min(0.2, blur / 600.0))

    return {
        "condition": condition,
        "confidence": round(float(confidence), 3),
        "features": features,
    }


def detect_image_anomalies(history_rows, current_metrics=None):
    """Detect unusual changes in sharpness, brightness, contrast, and reliability."""
    rows = [r for r in (history_rows or []) if r.get("blur_score") is not None]
    if current_metrics:
        rows = list(rows) + [current_metrics]

    if len(rows) < 3:
        return {
            "is_anomaly": False,
            "anomaly_score": 0.0,
            "anomalous_metrics": [],
            "trend": "stable",
            "method": "insufficient_history",
        }

    matrix = np.array(
        [
            [
                float(r.get("blur_score") or 0.0),
                float(r.get("brightness_score") or r.get("brightness") or 0.0),
                float(r.get("contrast_score") or r.get("contrast") or 0.0),
                float(r.get("reliability_score") or 0.0),
            ]
            for r in rows
        ],
        dtype=float,
    )

    latest = matrix[-1]
    baseline = matrix[:-1]
    means = np.mean(baseline, axis=0)
    stds = np.std(baseline, axis=0) + 1e-6
    z_scores = np.abs((latest - means) / stds)

    metric_names = ["sharpness", "brightness", "contrast", "reliability"]
    anomalous_metrics = [
        metric_names[idx] for idx, z in enumerate(z_scores) if z > 2.0
    ]

    if HAS_SKLEARN and len(matrix) >= 5:
        clf = IsolationForest(contamination=0.15, random_state=42)
        preds = clf.fit_predict(matrix)
        scores = clf.decision_function(matrix)
        is_anomaly = bool(preds[-1] == -1 or len(anomalous_metrics) > 0)
        anomaly_score = round(float(max(0.0, min(1.0, 0.5 - scores[-1]))), 3)
        method = "isolation_forest"
    else:
        max_z = float(np.max(z_scores))
        is_anomaly = bool(max_z > 2.0)
        anomaly_score = round(float(min(1.0, max_z / 4.0)), 3)
        method = "statistical_zscore"

    reliabilities = matrix[:, 3]
    trend = "stable"
    if len(reliabilities) >= 3:
        slope = float(reliabilities[-1] - np.mean(reliabilities[:-1]))
        if slope <= -10.0:
            trend = "declining"
        elif slope >= 10.0:
            trend = "improving"

    return {
        "is_anomaly": is_anomaly,
        "anomaly_score": anomaly_score,
        "anomalous_metrics": anomalous_metrics,
        "trend": trend,
        "method": method,
    }


def predict_maintenance_risk(camera, history_rows=None):
    """Estimate failure risk (0-100) from battery, connectivity, and image quality."""
    risk = 0.0
    factors = []

    status = str(camera.get("status") or "Online")
    if status == "Offline":
        risk += 45.0
        factors.append("Camera is currently Offline")
    elif status == "Warning":
        risk += 20.0
        factors.append("Camera is in Warning state")

    battery_pct = camera.get("battery_percent")
    if battery_pct is not None:
        bp = float(battery_pct)
        if bp < 15:
            risk += 35.0
            factors.append(f"Critical battery level ({bp:.0f}%)")
        elif bp < 30:
            risk += 20.0
            factors.append(f"Low battery level ({bp:.0f}%)")

    battery_v = camera.get("battery_voltage")
    if battery_v is not None and float(battery_v) < 11.4:
        risk += 15.0
        factors.append(f"Low battery voltage ({float(battery_v):.2f}V)")

    last_seen = camera.get("last_telemetry_at") or camera.get("last_seen")
    if last_seen:
        try:
            dt = datetime.fromisoformat(str(last_seen).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            hours_ago = (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0
            if hours_ago > 48:
                risk += 25.0
                factors.append(f"No heartbeat for {int(hours_ago)}h")
            elif hours_ago > 12:
                risk += 10.0
                factors.append(f"Delayed heartbeat ({int(hours_ago)}h ago)")
        except ValueError:
            pass

    rows = history_rows or []
    if rows:
        recent_scores = [
            float(r["reliability_score"])
            for r in rows[-5:]
            if r.get("reliability_score") is not None
        ]
        if recent_scores:
            avg_q = sum(recent_scores) / len(recent_scores)
            if avg_q < 45:
                risk += 25.0
                factors.append(f"Poor recent image reliability ({avg_q:.1f}%)")
            elif avg_q < 65:
                risk += 12.0
                factors.append(f"Moderate image reliability ({avg_q:.1f}%)")

    risk = min(100.0, round(risk, 1))
    if risk >= 75:
        level = "Critical"
    elif risk >= 50:
        level = "High"
    elif risk >= 25:
        level = "Medium"
    else:
        level = "Low"

    return {
        "failure_risk_score": risk,
        "risk_level": level,
        "factors": factors,
    }


def generate_health_explanation(camera_id, lens_result, anomaly_result, risk_result):
    """Generate human-readable AI health explanation and inspection recommendation."""
    condition = (lens_result or {}).get("condition", "Clean")
    trend = (anomaly_result or {}).get("trend", "stable")
    anomalous = (anomaly_result or {}).get("anomalous_metrics", [])
    risk_level = (risk_result or {}).get("risk_level", "Low")
    factors = (risk_result or {}).get("factors", [])

    parts = []
    if str(condition).lower().startswith("unknown"):
        parts.append(f"{camera_id} has no analyzed images yet. Upload or capture an image to run AI lens diagnostics.")
    elif condition != "Clean":
        if trend == "declining" or "sharpness" in anomalous:
            parts.append(
                f"{camera_id} has experienced a consistent decrease in image sharpness. "
                f"Possible lens {condition.lower()}. Inspect the lens."
            )
        else:
            parts.append(
                f"{camera_id} lens condition classified as {condition}. Inspect and clean the lens."
            )
    elif anomalous:
        parts.append(
            f"{camera_id} shows unusual changes in {', '.join(anomalous)}. Review recent captures."
        )

    if risk_level in {"High", "Critical"} and factors:
        parts.append(f"Predictive maintenance risk is {risk_level}: {'; '.join(factors[:2])}.")

    if not parts:
        return f"{camera_id} is operating normally with a clean lens and stable image quality."

    return " ".join(parts)
