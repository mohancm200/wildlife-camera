import json
import unittest
from datetime import date
from unittest.mock import patch
import cv2
import numpy as np

from services.ai_health import (
    classify_lens_condition,
    detect_image_anomalies,
    generate_health_explanation,
    predict_maintenance_risk,
)
from services.analytics import build_analytics_dashboard, export_report_csv
from services.lifecycle import (
    calculate_camera_age_years,
    calculate_warranty_expiry,
    evaluate_lifecycle_reminders,
)
from services.wildlife import compute_wildlife_stats, enrich_detections_with_species
from services import workers as workers_svc


class TestWildSenseSteps5To10(unittest.TestCase):
    def test_step6_lens_classification_obstructed_and_clean(self):
        # Dark/obstructed synthetic frame
        dark_img = np.zeros((120, 120, 3), dtype=np.uint8)
        dark_res = classify_lens_condition(image_bgr=dark_img)
        self.assertEqual(dark_res["condition"], "Obstructed")

        # Sharp textured synthetic frame
        rng = np.random.default_rng(42)
        sharp_img = rng.integers(30, 225, size=(120, 120, 3), dtype=np.uint8)
        sharp_res = classify_lens_condition(image_bgr=sharp_img)
        self.assertEqual(sharp_res["condition"], "Clean")

    def test_step6_anomaly_and_predictive_maintenance(self):
        history = [
            {"blur_score": 180, "brightness_score": 125, "contrast_score": 45, "reliability_score": 90},
            {"blur_score": 175, "brightness_score": 128, "contrast_score": 44, "reliability_score": 89},
            {"blur_score": 182, "brightness_score": 126, "contrast_score": 46, "reliability_score": 91},
            {"blur_score": 178, "brightness_score": 124, "contrast_score": 45, "reliability_score": 90},
        ]
        drop = {"blur_score": 12, "brightness_score": 125, "contrast_score": 18, "reliability_score": 30}
        anomaly = detect_image_anomalies(history, drop)
        self.assertTrue(anomaly["is_anomaly"])
        self.assertEqual(anomaly["trend"], "declining")
        self.assertIn("sharpness", anomaly["anomalous_metrics"])

        risk = predict_maintenance_risk({"id": "CAM-98456", "status": "Warning", "battery_percent": 12}, history + [drop])
        self.assertGreaterEqual(risk["failure_risk_score"], 50)
        msg = generate_health_explanation("CAM-98456", {"condition": "Blurry"}, anomaly, risk)
        self.assertIn("CAM-98456", msg)

    def test_step7_warranty_and_reminders(self):
        # Must calculate from purchase_date (2024-06-15) + 3 years -> 2027-06-15, NOT manufacture_year
        expiry = calculate_warranty_expiry("15-06-2024", 3)
        self.assertEqual(expiry, "2027-06-15")

        age = calculate_camera_age_years(manufacture_year=2024, today=date(2026, 12, 8))
        self.assertEqual(age, 2)

        reminders = evaluate_lifecycle_reminders(
            [
                {
                    "id": "CAM-003",
                    "purchase_date": "2022-05-10",
                    "warranty_duration_years": 2,
                    "next_maintenance_date": "2026-11-20",
                }
            ],
            today=date(2026, 12, 8),
        )
        types = {r["type"] for r in reminders}
        self.assertIn("warranty_expired", types)
        self.assertIn("maintenance_overdue", types)

    def test_step8_wildlife_stats(self):
        enriched = enrich_detections_with_species(
            [{"category": "animal", "confidence": 0.91, "bbox": [10, 10, 50, 50]}],
            species_hint="Spotted Deer",
        )
        self.assertEqual(enriched[0]["species"], "Spotted Deer")

        stats = compute_wildlife_stats([
            {"camera_id": "CAM-001", "species": "Spotted Deer", "detected_at": "2026-12-08T06:30:00"},
            {"camera_id": "CAM-001", "species": "Indian Leopard", "detected_at": "2026-12-08T18:15:00"},
        ])
        self.assertEqual(stats["total_detections"], 2)
        self.assertEqual(stats["most_active_camera"], "CAM-001")

    def test_step9_analytics_and_csv(self):
        cameras = [
            {"id": "CAM-001", "zone": "North Forest", "status": "Online", "battery_percent": 90},
            {"id": "CAM-003", "zone": "East Woodland", "status": "Warning", "battery_percent": 20},
        ]
        analyses = [
            {"camera_id": "CAM-001", "image_name": "a.jpg", "reliability_score": 92, "ai_lens_condition": "Clean", "created_at": "2026-12-08T10:00:00"},
            {"camera_id": "CAM-003", "image_name": "b.jpg", "reliability_score": 34, "ai_lens_condition": "Blurry", "created_at": "2026-12-08T11:00:00"},
        ]
        wildlife = [{"camera_id": "CAM-001", "species": "Spotted Deer", "category": "animal", "confidence": 0.9, "detected_at": "2026-12-08T10:00:00"}]
        dash = build_analytics_dashboard(cameras, analyses, wildlife)
        self.assertEqual(dash["metrics"]["total_cameras"], 2)
        self.assertEqual(dash["metrics"]["cameras_with_lens_issues"], 1)
        csv_out = export_report_csv(cameras, analyses, wildlife)
        self.assertIn("Spotted Deer", csv_out)
        self.assertIn("CAM-001", csv_out)

    def test_worker_sface_matching_and_hunter_rejection(self):
        dummy_img = np.full((120, 120, 3), 128, dtype=np.uint8)
        ok, buf = cv2.imencode(".jpg", dummy_img)
        self.assertTrue(ok)
        worker_emb = np.zeros(128, dtype=np.float32)
        worker_emb[0] = 1.0
        stranger_emb = np.zeros(128, dtype=np.float32)
        stranger_emb[1] = 1.0

        worker_row = {
            "id": 1,
            "name": "abhishek",
            "face_signature": json.dumps({"sface": worker_emb.tolist()}),
            "photo_data": buf.tobytes(),
        }

        with patch.object(workers_svc, "_get_face_models", return_value=(object(), object())):
            # Same identity -> matched
            with patch.object(workers_svc, "_extract_sface_embeddings", return_value=[worker_emb]):
                res = workers_svc.match_person_against_workers(dummy_img, [10, 10, 110, 110], [worker_row])
                self.assertTrue(res["matched"])
                self.assertEqual(res["worker"]["name"], "abhishek")

            # Different identity -> rejected as potential hunter (even if LBP/colors are identical)
            with patch.object(workers_svc, "_extract_sface_embeddings", return_value=[stranger_emb]):
                res = workers_svc.match_person_against_workers(dummy_img, [10, 10, 110, 110], [worker_row])
                self.assertFalse(res["matched"])


if __name__ == "__main__":
    unittest.main()
