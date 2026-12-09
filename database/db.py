import os
from datetime import date, datetime
from decimal import Decimal
import mysql.connector
from dotenv import load_dotenv

load_dotenv()


def get_connection():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "3306")),
        database=os.getenv("DB_NAME", "wildsense_db"),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        connection_timeout=5,
    )


def _serialize_value(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _serialize_row(row):
    if not row:
        return row
    return {k: _serialize_value(v) for k, v in row.items()}


def ensure_schema():
    """Idempotently ensure all tables and columns required for Steps 1-10 exist."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        # Add missing columns to cameras safely (compatible with MySQL 5.7+ / MariaDB in XAMPP)
        camera_columns = {
            "power_source": "VARCHAR(32) NOT NULL DEFAULT 'unknown'",
            "backup_battery": "VARCHAR(16) NOT NULL DEFAULT 'unknown'",
            "battery_monitoring": "VARCHAR(16) NOT NULL DEFAULT 'unknown'",
            "battery_percent": "DOUBLE NULL",
            "battery_voltage": "DOUBLE NULL",
            "external_power_available": "VARCHAR(16) NOT NULL DEFAULT 'unknown'",
            "last_telemetry_at": "TIMESTAMP NULL DEFAULT NULL",
            "manufacturer": "VARCHAR(100) NULL",
            "model": "VARCHAR(100) NULL",
            "serial_number": "VARCHAR(100) NULL",
            "manufacture_year": "INT NULL",
            "purchase_date": "DATE NULL",
            "warranty_duration_years": "DOUBLE NULL",
            "warranty_expiry": "DATE NULL",
            "installation_date": "DATE NULL",
            "last_maintenance_date": "DATE NULL",
            "next_maintenance_date": "DATE NULL",
            "camera_megapixels": "VARCHAR(32) NULL",
            "device_uid": "VARCHAR(255) NULL",
            "device_label": "VARCHAR(255) NULL",
        }
        cursor.execute("SHOW COLUMNS FROM cameras")
        existing_cam_cols = {row[0] for row in cursor.fetchall()}
        for col, definition in camera_columns.items():
            if col not in existing_cam_cols:
                cursor.execute(f"ALTER TABLE cameras ADD COLUMN {col} {definition}")

        # Add missing columns to image_analyses safely
        analysis_columns = {
            "lens_status": "VARCHAR(64) NULL",
            "ai_lens_condition": "VARCHAR(64) NULL",
            "ai_explanation": "TEXT NULL",
            "image_data": "LONGBLOB NULL",
            "detection_json": "LONGTEXT NULL",
        }
        cursor.execute("SHOW COLUMNS FROM image_analyses")
        existing_ana_cols = {row[0] for row in cursor.fetchall()}
        for col, definition in analysis_columns.items():
            if col not in existing_ana_cols:
                cursor.execute(f"ALTER TABLE image_analyses ADD COLUMN {col} {definition}")

        # Ensure decision allows 'NEEDS REVIEW' as well as KEEP/LOW PRIORITY/FLAG
        cursor.execute("ALTER TABLE image_analyses MODIFY COLUMN decision VARCHAR(32)")

        # Create Step 5-10 tables if missing
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS camera_health_history (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              camera_id VARCHAR(20) NOT NULL,
              status ENUM('Online', 'Warning', 'Offline') NOT NULL DEFAULT 'Online',
              battery_percent DOUBLE NULL,
              battery_voltage DOUBLE NULL,
              external_power_available VARCHAR(16) NULL,
              lens_condition VARCHAR(64) NULL,
              blur_score DOUBLE NULL,
              brightness_score DOUBLE NULL,
              contrast_score DOUBLE NULL,
              reliability_score DECIMAL(5,2) NULL,
              failure_risk_score DECIMAL(5,2) NULL,
              notes TEXT NULL,
              recorded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
              CONSTRAINT fk_health_history_camera
                FOREIGN KEY (camera_id) REFERENCES cameras(id) ON DELETE CASCADE
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS health_alerts (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              camera_id VARCHAR(20) NULL,
              analysis_id BIGINT NULL,
              alert_type VARCHAR(64) NOT NULL,
              severity ENUM('info', 'warning', 'critical') NOT NULL DEFAULT 'warning',
              message TEXT NOT NULL,
              acknowledged BOOLEAN NOT NULL DEFAULT FALSE,
              acknowledged_at TIMESTAMP NULL DEFAULT NULL,
              created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
              CONSTRAINT fk_alert_camera
                FOREIGN KEY (camera_id) REFERENCES cameras(id) ON DELETE CASCADE
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS maintenance_records (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              camera_id VARCHAR(20) NOT NULL,
              service_date DATE NOT NULL,
              service_type VARCHAR(64) NOT NULL,
              technician VARCHAR(100) NULL,
              cost DECIMAL(10,2) NULL,
              notes TEXT NULL,
              next_due_date DATE NULL,
              created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
              CONSTRAINT fk_maintenance_camera
                FOREIGN KEY (camera_id) REFERENCES cameras(id) ON DELETE CASCADE
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS camera_replacements (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              camera_id VARCHAR(20) NOT NULL,
              replaced_on DATE NOT NULL,
              old_serial_number VARCHAR(100) NULL,
              new_serial_number VARCHAR(100) NULL,
              reason TEXT NULL,
              created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
              CONSTRAINT fk_replacement_camera
                FOREIGN KEY (camera_id) REFERENCES cameras(id) ON DELETE CASCADE
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS wildlife_detections (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              analysis_id BIGINT NULL,
              camera_id VARCHAR(20) NULL,
              species VARCHAR(100) NOT NULL,
              category VARCHAR(50) NOT NULL DEFAULT 'animal',
              confidence DOUBLE NOT NULL DEFAULT 0.0,
              bbox_json TEXT NULL,
              detected_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
              CONSTRAINT fk_wildlife_analysis
                FOREIGN KEY (analysis_id) REFERENCES image_analyses(id) ON DELETE SET NULL,
              CONSTRAINT fk_wildlife_camera
                FOREIGN KEY (camera_id) REFERENCES cameras(id) ON DELETE SET NULL
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              username VARCHAR(64) NOT NULL UNIQUE,
              email VARCHAR(120) NULL,
              password_hash VARCHAR(255) NOT NULL,
              role ENUM('admin', 'worker', 'operator', 'viewer') NOT NULL DEFAULT 'worker',
              active BOOLEAN NOT NULL DEFAULT TRUE,
              created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              username VARCHAR(64) NULL,
              action VARCHAR(100) NOT NULL,
              target VARCHAR(100) NULL,
              details TEXT NULL,
              created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute("ALTER TABLE health_alerts MODIFY COLUMN camera_id VARCHAR(20) NULL")
        cursor.execute("SHOW COLUMNS FROM health_alerts")
        existing_alert_cols = {row[0] for row in cursor.fetchall()}
        if "analysis_id" not in existing_alert_cols:
            cursor.execute("ALTER TABLE health_alerts ADD COLUMN analysis_id BIGINT NULL AFTER camera_id")
        cursor.execute("ALTER TABLE users MODIFY COLUMN role ENUM('admin', 'worker', 'operator', 'viewer') NOT NULL DEFAULT 'worker'")
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS workers (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              name VARCHAR(120) NOT NULL,
              badge_id VARCHAR(64) NULL,
              role_title VARCHAR(100) NOT NULL DEFAULT 'Forest Worker',
              photo_data LONGBLOB NULL,
              face_signature LONGTEXT NULL,
              created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def fetch_cameras():
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT id, zone, status, power_source, backup_battery, battery_monitoring,
                   battery_percent, battery_voltage, external_power_available,
                   last_seen, last_telemetry_at,
                   manufacturer, model, serial_number, manufacture_year,
                   purchase_date, warranty_duration_years, warranty_expiry,
                   installation_date, last_maintenance_date, next_maintenance_date, camera_megapixels,
                   created_at
            FROM cameras
            ORDER BY id
            """
        )
        return [_serialize_row(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def fetch_recent_analyses(limit=10):
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT id, camera_id, image_name, lens_status, ai_lens_condition,
                   blur_score, brightness_score, contrast_score,
                   reliability_score, decision, health_status, ai_explanation, created_at
            FROM image_analyses
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            (int(limit),),
        )
        return [_serialize_row(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def check_database():
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT DATABASE()")
        row = cursor.fetchone()
        return row[0] if row else None
    finally:
        conn.close()
