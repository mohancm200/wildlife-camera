USE wildsense_db;

INSERT INTO cameras (
  id, zone, status, power_source, backup_battery, battery_monitoring,
  battery_percent, battery_voltage, external_power_available,
  manufacturer, model, serial_number, manufacture_year,
  purchase_date, warranty_duration_years, warranty_expiry,
  installation_date, last_maintenance_date, next_maintenance_date
)
VALUES
  ('CAM-001', 'North Forest', 'Online', 'solar', 'yes', 'yes', 92.0, 12.6, 'yes',
   'Bushnell', 'Core DS', 'BS20240045', 2024, '2024-06-15', 3, '2027-06-15',
   '2024-06-20', '2026-10-10', '2027-04-10'),
  ('CAM-002', 'River Edge', 'Online', 'battery', 'yes', 'yes', 78.0, 12.2, 'no',
   'Reconyx', 'HyperFire 2', 'RX20230112', 2023, '2023-08-01', 3, '2026-08-01',
   '2023-08-10', '2026-09-15', '2027-03-15'),
  ('CAM-003', 'East Woodland', 'Warning', 'battery', 'no', 'yes', 22.0, 11.1, 'no',
   'Browning', 'Strike Force Pro', 'BR20220089', 2022, '2022-05-10', 2, '2024-05-10',
   '2022-05-18', '2025-11-20', '2026-11-20'),
  ('CAM-004', 'South Trail', 'Online', 'electricity', 'yes', 'yes', 100.0, 13.1, 'yes',
   'Spypoint', 'Force-Pro', 'SP20250019', 2025, '2025-01-15', 3, '2028-01-15',
   '2025-01-22', '2026-10-01', '2027-04-01')
ON DUPLICATE KEY UPDATE
  zone = VALUES(zone),
  status = VALUES(status);

INSERT INTO image_analyses (
  camera_id, image_name, lens_status, ai_lens_condition,
  blur_score, brightness_score, contrast_score,
  reliability_score, decision, health_status, ai_explanation
)
SELECT
  'CAM-001', 'demo_forest_clear.jpg', 'No obvious issue', 'Clean',
  185.4, 132.0, 48.2, 92.0, 'KEEP', 'Healthy',
  'CAM-001 lens is clean with strong sharpness and balanced exposure.'
WHERE NOT EXISTS (
  SELECT 1 FROM image_analyses WHERE image_name = 'demo_forest_clear.jpg'
);

INSERT INTO image_analyses (
  camera_id, image_name, lens_status, ai_lens_condition,
  blur_score, brightness_score, contrast_score,
  reliability_score, decision, health_status, ai_explanation
)
SELECT
  'CAM-002', 'demo_river_normal.jpg', 'No obvious issue', 'Clean',
  96.2, 118.0, 35.1, 76.0, 'KEEP', 'Healthy',
  'CAM-002 image quality is within normal operating range.'
WHERE NOT EXISTS (
  SELECT 1 FROM image_analyses WHERE image_name = 'demo_river_normal.jpg'
);

INSERT INTO image_analyses (
  camera_id, image_name, lens_status, ai_lens_condition,
  blur_score, brightness_score, contrast_score,
  reliability_score, decision, health_status, ai_explanation
)
SELECT
  'CAM-003', 'demo_woodland_blurry.jpg', 'Inspection recommended', 'Blurry',
  12.8, 62.0, 18.4, 34.0, 'FLAG', 'Warning',
  'CAM-003 has experienced a consistent decrease in image sharpness. Possible lens blur or obstruction. Inspect the lens.'
WHERE NOT EXISTS (
  SELECT 1 FROM image_analyses WHERE image_name = 'demo_woodland_blurry.jpg'
);

INSERT INTO wildlife_detections (camera_id, species, category, confidence, detected_at)
SELECT 'CAM-001', 'Spotted Deer', 'animal', 0.94, DATE_SUB(NOW(), INTERVAL 2 DAY)
WHERE NOT EXISTS (SELECT 1 FROM wildlife_detections WHERE camera_id = 'CAM-001' AND species = 'Spotted Deer');

INSERT INTO wildlife_detections (camera_id, species, category, confidence, detected_at)
SELECT 'CAM-002', 'Indian Leopard', 'animal', 0.89, DATE_SUB(NOW(), INTERVAL 1 DAY)
WHERE NOT EXISTS (SELECT 1 FROM wildlife_detections WHERE camera_id = 'CAM-002' AND species = 'Indian Leopard');

INSERT INTO wildlife_detections (camera_id, species, category, confidence, detected_at)
SELECT 'CAM-004', 'Wild Boar', 'animal', 0.86, NOW()
WHERE NOT EXISTS (SELECT 1 FROM wildlife_detections WHERE camera_id = 'CAM-004' AND species = 'Wild Boar');
