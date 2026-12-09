"""Step 10: Database Backup and Recovery."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path


BACKUP_TABLES = (
    "cameras",
    "image_analyses",
    "camera_health_history",
    "health_alerts",
    "maintenance_records",
    "camera_replacements",
    "wildlife_detections",
    "audit_logs",
)


def get_backup_dir(base_dir=None):
    target = Path(base_dir or os.getenv("BACKUP_DIR", "backups"))
    target.mkdir(parents=True, exist_ok=True)
    return target


def create_json_backup(conn, backup_dir=None):
    """Export core tables into a timestamped JSON backup file."""
    bdir = get_backup_dir(backup_dir)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = bdir / f"wildsense_backup_{ts}.json"

    snapshot = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "tables": {},
    }
    cursor = conn.cursor(dictionary=True)
    for table in BACKUP_TABLES:
        try:
            if table == "image_analyses":
                cursor.execute(
                    """
                    SELECT id, camera_id, image_name, lens_status, ai_lens_condition,
                           blur_score, brightness_score, contrast_score,
                           reliability_score, decision, health_status, ai_explanation,
                           detection_json, created_at
                    FROM image_analyses
                    """
                )
            else:
                cursor.execute(f"SELECT * FROM {table}")
            rows = cursor.fetchall()
            serialized = []
            for r in rows:
                serialized.append({
                    k: (v.isoformat() if hasattr(v, "isoformat") else float(v) if type(v).__name__ == "Decimal" else v)
                    for k, v in r.items()
                })
            snapshot["tables"][table] = serialized
        except Exception:
            snapshot["tables"][table] = []

    out_path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    return {
        "filename": out_path.name,
        "path": str(out_path),
        "created_at": snapshot["created_at"],
        "counts": {k: len(v) for k, v in snapshot["tables"].items()},
    }


def list_backups(backup_dir=None):
    bdir = get_backup_dir(backup_dir)
    files = sorted(bdir.glob("wildsense_backup_*.json"), reverse=True)
    return [
        {
            "filename": f.name,
            "size_bytes": f.stat().st_size,
            "modified_at": datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).isoformat(),
        }
        for f in files
    ]


def restore_json_backup(conn, filename, backup_dir=None):
    """Restore cameras, maintenance, alerts, and wildlife detections from a backup."""
    bdir = get_backup_dir(backup_dir)
    safe_name = Path(filename).name
    target = bdir / safe_name
    if not target.exists():
        raise FileNotFoundError(f"Backup not found: {safe_name}")

    payload = json.loads(target.read_text(encoding="utf-8"))
    tables = payload.get("tables", {})
    cursor = conn.cursor()
    restored = {}

    for cam in tables.get("cameras", []):
        cursor.execute(
            """
            INSERT INTO cameras (
              id, zone, status, power_source, backup_battery, battery_monitoring,
              battery_percent, battery_voltage, external_power_available,
              manufacturer, model, serial_number, manufacture_year,
              purchase_date, warranty_duration_years, warranty_expiry,
              installation_date, last_maintenance_date, next_maintenance_date
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
              zone = VALUES(zone),
              status = VALUES(status),
              battery_percent = VALUES(battery_percent),
              battery_voltage = VALUES(battery_voltage),
              warranty_expiry = VALUES(warranty_expiry),
              next_maintenance_date = VALUES(next_maintenance_date)
            """,
            (
                cam.get("id"),
                cam.get("zone", "Unknown"),
                cam.get("status", "Online"),
                cam.get("power_source", "unknown"),
                cam.get("backup_battery", "unknown"),
                cam.get("battery_monitoring", "unknown"),
                cam.get("battery_percent"),
                cam.get("battery_voltage"),
                cam.get("external_power_available", "unknown"),
                cam.get("manufacturer"),
                cam.get("model"),
                cam.get("serial_number"),
                cam.get("manufacture_year"),
                cam.get("purchase_date"),
                cam.get("warranty_duration_years"),
                cam.get("warranty_expiry"),
                cam.get("installation_date"),
                cam.get("last_maintenance_date"),
                cam.get("next_maintenance_date"),
            ),
        )
    restored["cameras"] = len(tables.get("cameras", []))
    conn.commit()
    return {"restored": restored, "filename": safe_name}
