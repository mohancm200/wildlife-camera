# WildSense Project Report & Presentation Outline

## 1. Problem Statement
Remote wildlife camera traps frequently suffer from undetected lens fouling (dust, fog, obstruction, blur), battery depletion, and missed maintenance windows, leading to lost ecological data.

## 2. System Architecture
- **Backend:** Python 3.11, Flask, MySQL (`mysql-connector-python`), modular `services/` layer.
- **AI & Computer Vision:** OpenCV feature extraction, Scikit-learn `IsolationForest` anomaly detection, `PytorchWildlife` (`MegaDetectorV5`) wildlife detection.
- **Frontend:** Responsive HTML5/CSS3/JS dashboard preserving 3D forest themes with real-time health, lifecycle, wildlife, analytics, and admin modules.

## 3. Key Innovations
- Real-time AI lens condition classification (`Clean`, `Dusty or dirty`, `Fogged`, `Obstructed`, `Blurry`).
- Predictive maintenance risk scoring combining battery, heartbeat staleness, and image quality trends.
- Accurate warranty expiry calculation anchored to purchase date and warranty duration.
- One-click CSV/JSON analytics export and JSON database backup/recovery.
