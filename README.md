# WildSense — AI-Powered Wildlife Camera & Health Monitoring System

WildSense is a full-stack Flask + MySQL + Computer Vision application for managing forest trail cameras, monitoring hardware and lens health with AI, tracking warranty/maintenance lifecycles, detecting wildlife species, and generating analytics reports.

## Architecture & Implemented Roadmap (Steps 1–10)

1. **Step 1–4 (Foundation):** Flask backend, MySQL (`wildsense_db` via XAMPP), 3D forest dashboard, camera CRUD, image quality scoring, and `MegaDetectorV5` wildlife detection.
2. **Step 5 (Camera Health Management):** Fixed `DELETE /api/cameras/<id>` (no 405), added `GET /api/analyses/<id>/detection`, live heartbeat telemetry, `camera_health_history`, `health_alerts` with acknowledgment, and 30-second UI auto-refresh.
3. **Step 6 (AI Camera Health Monitoring — `services/ai_health.py`):**
   - **AI Lens Condition Detection:** Classifies images as `Clean`, `Dusty or dirty`, `Fogged`, `Obstructed`, or `Blurry`.
   - **AI Image Anomaly Detection:** Detects unusual shifts in sharpness, brightness, contrast, and reliability using `IsolationForest` (with statistical z-score fallback).
   - **Predictive Maintenance:** Computes 0–100 failure risk score and level (`Low`, `Medium`, `High`, `Critical`).
   - **AI Health Explanation:** Generates actionable inspection guidance per camera.
4. **Step 7 (Camera Lifecycle & Maintenance — `services/lifecycle.py`):** Manufacturer, model, serial number, manufacture year, purchase date, warranty duration, auto-calculated `warranty_expiry` (from purchase date + warranty duration), installation date, maintenance dates, reminders, service/repair records, and replacement history.
5. **Step 8 (Wildlife Detection & Monitoring — `services/wildlife.py`):** Species classification, confidence scores, timestamps, camera/species filtering, and occurrence statistics.
6. **Step 9 (Analytics & Reporting — `services/analytics.py`):** 10 dashboard KPIs, health/species/daily/quality visualizations, and CSV/JSON export (`/api/reports/export`).
7. **Step 10 (Deployment & Finalization):** Responsive mobile/desktop CSS, role-based authentication (`admin`, `operator`, `viewer`), rotating logs (`logs/wildsense.log`), JSON database backup/restore (`services/backup.py`), automated tests (`tests/test_wildsense.py`), `wsgi.py`, `Procfile`, and `Dockerfile`.

## Quick Start (Local / XAMPP)

1. Copy `.env.example` to `.env` and set `DB_PASSWORD`.
2. Start MySQL in XAMPP and import `database/schema.sql` and `database/seed.sql` (or run `python database/check_db.py` to auto-migrate an existing database).
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Run the application:
   ```bash
   python app.py
   ```
   Or for production:
   ```bash
   gunicorn wsgi:app --bind 0.0.0.0:5000
   ```
5. Run automated tests:
   ```bash
   pytest -v
   ```
