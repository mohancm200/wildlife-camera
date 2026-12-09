"""Step 9: Analytics and Reporting.

Computes all dashboard KPIs, visualization series, and CSV/JSON exports.
"""

import csv
import io
from collections import Counter, defaultdict
from datetime import datetime
from services.lifecycle import evaluate_lifecycle_reminders
from services.wildlife import compute_wildlife_stats


def build_analytics_dashboard(
    cameras,
    analyses,
    wildlife_detections,
    health_history=None,
    maintenance_records=None,
):
    cameras = cameras or []
    analyses = analyses or []
    wildlife_detections = wildlife_detections or []
    health_history = health_history or []
    maintenance_records = maintenance_records or []

    total_cameras = len(cameras)
    online_cameras = sum(1 for c in cameras if c.get("status") == "Online")
    warning_cameras = sum(1 for c in cameras if c.get("status") == "Warning")
    offline_cameras = sum(1 for c in cameras if c.get("status") == "Offline")

    reminders = evaluate_lifecycle_reminders(cameras)
    maint_cam_ids = {
        r["camera_id"]
        for r in reminders
        if r.get("type") in {"maintenance_overdue", "maintenance_due"}
    }
    for c in cameras:
        if c.get("status") in {"Warning", "Offline"}:
            maint_cam_ids.add(c.get("id"))

    # Lens issues based on latest analysis per camera
    latest_by_cam = {}
    for a in analyses:
        cid = a.get("camera_id")
        if cid and cid not in latest_by_cam:
            latest_by_cam[cid] = a

    lens_issue_cameras = 0
    for cid, ana in latest_by_cam.items():
        cond = (ana.get("ai_lens_condition") or "").lower()
        lstat = (ana.get("lens_status") or "").lower()
        if (cond and cond != "clean") or ("issue" in lstat or "inspection" in lstat):
            lens_issue_cameras += 1

    healthy_cameras = sum(
        1
        for c in cameras
        if c.get("status") == "Online"
        and c.get("id") not in maint_cam_ids
    )

    scores = [
        float(a["reliability_score"])
        for a in analyses
        if a.get("reliability_score") is not None
    ]
    avg_quality = round(sum(scores) / len(scores), 2) if scores else 0.0

    wildlife_stats = compute_wildlife_stats(wildlife_detections)

    # Image quality trends by date
    quality_by_day = defaultdict(list)
    for a in analyses:
        ts = a.get("created_at")
        score = a.get("reliability_score")
        if ts and score is not None:
            try:
                day = datetime.fromisoformat(str(ts).replace("Z", "+00:00")).strftime("%Y-%m-%d")
                quality_by_day[day].append(float(score))
            except ValueError:
                pass
    image_quality_trends = [
        {"date": day, "avg_score": round(sum(vals) / len(vals), 2)}
        for day, vals in sorted(quality_by_day.items())
    ]

    # Battery trends from health_history (or current cameras if history is empty)
    battery_trends = []
    if health_history:
        for h in health_history[-30:]:
            if h.get("battery_percent") is not None:
                battery_trends.append({
                    "camera_id": h.get("camera_id"),
                    "timestamp": h.get("recorded_at"),
                    "battery_percent": float(h["battery_percent"]),
                })
    else:
        for c in cameras:
            if c.get("battery_percent") is not None:
                battery_trends.append({
                    "camera_id": c.get("id"),
                    "timestamp": c.get("last_telemetry_at") or c.get("last_seen"),
                    "battery_percent": float(c["battery_percent"]),
                })

    health_distribution = [
        {"label": "Online", "count": online_cameras},
        {"label": "Warning", "count": warning_cameras},
        {"label": "Offline", "count": offline_cameras},
    ]

    maint_by_type = Counter(m.get("service_type") or "Inspection" for m in maintenance_records)
    maintenance_history_summary = [
        {"service_type": k, "count": v} for k, v in maint_by_type.most_common()
    ]

    return {
        "metrics": {
            "total_cameras": total_cameras,
            "online_cameras": online_cameras,
            "warning_cameras": warning_cameras,
            "offline_cameras": offline_cameras,
            "cameras_requiring_maintenance": len(maint_cam_ids),
            "healthy_cameras": healthy_cameras,
            "cameras_with_lens_issues": lens_issue_cameras,
            "average_image_quality_score": avg_quality,
            "wildlife_detections": wildlife_stats["total_detections"],
            "most_active_camera": wildlife_stats["most_active_camera"],
            "top_species": wildlife_stats["top_species"],
        },
        "visualizations": {
            "health_distribution": health_distribution,
            "image_quality_trends": image_quality_trends,
            "battery_trends": battery_trends,
            "wildlife_detections_by_day": wildlife_stats["daily_activity"],
            "species_distribution": wildlife_stats["species_distribution"],
            "maintenance_history": maintenance_history_summary,
        },
        "reminders": reminders,
    }


def export_report_csv(cameras, analyses, wildlife_detections):
    """Generate a CSV report summarizing cameras, quality, and wildlife detections."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Section", "Camera ID", "Zone / Detail", "Status / Metric", "Value / Score", "Timestamp"])

    for c in cameras or []:
        writer.writerow([
            "Camera",
            c.get("id", ""),
            c.get("zone", ""),
            c.get("status", ""),
            f"Battery: {c.get('battery_percent', 'N/A')}% | Warranty: {c.get('warranty_expiry', 'N/A')}",
            c.get("last_seen", ""),
        ])

    for a in analyses or []:
        writer.writerow([
            "Image Analysis",
            a.get("camera_id", ""),
            a.get("image_name", ""),
            a.get("ai_lens_condition") or a.get("lens_status") or "",
            f"Reliability: {a.get('reliability_score', '')} | Decision: {a.get('decision', '')}",
            a.get("created_at", ""),
        ])

    for w in wildlife_detections or []:
        writer.writerow([
            "Wildlife Detection",
            w.get("camera_id", ""),
            w.get("species", ""),
            w.get("category", ""),
            f"Confidence: {w.get('confidence', '')}",
            w.get("detected_at", ""),
        ])

    return buf.getvalue()
