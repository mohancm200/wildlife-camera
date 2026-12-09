CREATE DATABASE IF NOT EXISTS wildsense_db
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE wildsense_db;

CREATE TABLE IF NOT EXISTS cameras (
  id VARCHAR(20) PRIMARY KEY,
  zone VARCHAR(100) NOT NULL,
  status ENUM('Online', 'Warning', 'Offline') NOT NULL DEFAULT 'Online',
  power_source VARCHAR(32) NOT NULL DEFAULT 'unknown',
  backup_battery VARCHAR(16) NOT NULL DEFAULT 'unknown',
  battery_monitoring VARCHAR(16) NOT NULL DEFAULT 'unknown',
  battery_percent DOUBLE NULL,
  battery_voltage DOUBLE NULL,
  external_power_available VARCHAR(16) NOT NULL DEFAULT 'unknown',
  last_seen TIMESTAMP NULL DEFAULT CURRENT_TIMESTAMP,
  last_telemetry_at TIMESTAMP NULL DEFAULT NULL,
  manufacturer VARCHAR(100) NULL,
  model VARCHAR(100) NULL,
  serial_number VARCHAR(100) NULL,
  manufacture_year INT NULL,
  purchase_date DATE NULL,
  warranty_duration_years DOUBLE NULL,
  warranty_expiry DATE NULL,
  installation_date DATE NULL,
  last_maintenance_date DATE NULL,
  next_maintenance_date DATE NULL,
  camera_megapixels VARCHAR(32) NULL,
  device_uid VARCHAR(255) NULL,
  device_label VARCHAR(255) NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS image_analyses (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  camera_id VARCHAR(20) NULL,
  image_name VARCHAR(255) NOT NULL,
  lens_status VARCHAR(64) NULL,
  ai_lens_condition VARCHAR(64) NULL,
  blur_score DOUBLE,
  brightness_score DOUBLE,
  contrast_score DOUBLE,
  reliability_score DECIMAL(5,2),
  decision VARCHAR(32),
  health_status VARCHAR(50),
  ai_explanation TEXT NULL,
  image_data LONGBLOB NULL,
  detection_json LONGTEXT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_analysis_camera
    FOREIGN KEY (camera_id)
    REFERENCES cameras(id)
    ON DELETE SET NULL
);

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
    FOREIGN KEY (camera_id)
    REFERENCES cameras(id)
    ON DELETE CASCADE
);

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
    FOREIGN KEY (camera_id)
    REFERENCES cameras(id)
    ON DELETE CASCADE
);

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
    FOREIGN KEY (camera_id)
    REFERENCES cameras(id)
    ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS camera_replacements (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  camera_id VARCHAR(20) NOT NULL,
  replaced_on DATE NOT NULL,
  old_serial_number VARCHAR(100) NULL,
  new_serial_number VARCHAR(100) NULL,
  reason TEXT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_replacement_camera
    FOREIGN KEY (camera_id)
    REFERENCES cameras(id)
    ON DELETE CASCADE
);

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
    FOREIGN KEY (analysis_id)
    REFERENCES image_analyses(id)
    ON DELETE SET NULL,
  CONSTRAINT fk_wildlife_camera
    FOREIGN KEY (camera_id)
    REFERENCES cameras(id)
    ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS users (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  username VARCHAR(64) NOT NULL UNIQUE,
  email VARCHAR(120) NULL,
  password_hash VARCHAR(255) NOT NULL,
  role ENUM('admin', 'worker', 'operator', 'viewer') NOT NULL DEFAULT 'worker',
  active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  username VARCHAR(64) NULL,
  action VARCHAR(100) NOT NULL,
  target VARCHAR(100) NULL,
  details TEXT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS workers (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(120) NOT NULL,
  badge_id VARCHAR(64) NULL,
  role_title VARCHAR(100) NOT NULL DEFAULT 'Forest Worker',
  photo_data LONGBLOB NULL,
  face_signature LONGTEXT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
