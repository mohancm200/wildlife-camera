"""Step 7: Camera Lifecycle and Maintenance Management.

Handles:
- Warranty expiry calculation from purchase_date + warranty_duration_years
- Camera age tracking from manufacture_year / installation_date
- Warranty expiration & maintenance reminders
- Service/repair records and replacement history
"""

from datetime import date, datetime, timedelta


def _parse_date(value):
    if not value:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def calculate_warranty_expiry(purchase_date, warranty_duration_years):
    """Calculate warranty expiry strictly from purchase_date and warranty_duration_years."""
    p_date = _parse_date(purchase_date)
    if not p_date or warranty_duration_years in (None, ""):
        return None
    try:
        years = float(warranty_duration_years)
    except (TypeError, ValueError):
        return None
    if years <= 0:
        return None

    whole_years = int(years)
    extra_days = int(round((years - whole_years) * 365.25))
    try:
        expiry = p_date.replace(year=p_date.year + whole_years)
    except ValueError:
        # Handle Feb 29 leap year purchase date
        expiry = p_date.replace(month=2, day=28, year=p_date.year + whole_years)
    if extra_days:
        expiry = expiry + timedelta(days=extra_days)
    return expiry.isoformat()


def calculate_camera_age_years(manufacture_year=None, installation_date=None, today=None):
    ref_today = today or date.today()
    if installation_date:
        inst = _parse_date(installation_date)
        if inst:
            return round(max(0.0, (ref_today - inst).days / 365.25), 1)
    if manufacture_year:
        try:
            return max(0, ref_today.year - int(manufacture_year))
        except (TypeError, ValueError):
            return None
    return None


def evaluate_lifecycle_reminders(cameras, today=None):
    """Return warranty expiration and maintenance reminders across cameras."""
    ref_today = today or date.today()
    reminders = []

    for cam in cameras or []:
        cam_id = cam.get("id")
        warranty_exp = _parse_date(cam.get("warranty_expiry"))
        if not warranty_exp and cam.get("purchase_date") and cam.get("warranty_duration_years"):
            warranty_exp = _parse_date(
                calculate_warranty_expiry(cam.get("purchase_date"), cam.get("warranty_duration_years"))
            )

        if warranty_exp:
            days_left = (warranty_exp - ref_today).days
            if days_left < 0:
                reminders.append({
                    "camera_id": cam_id,
                    "type": "warranty_expired",
                    "severity": "warning",
                    "due_date": warranty_exp.isoformat(),
                    "days_remaining": days_left,
                    "message": f"{cam_id} warranty expired on {warranty_exp.isoformat()}",
                })
            elif days_left <= 90:
                reminders.append({
                    "camera_id": cam_id,
                    "type": "warranty_expiring",
                    "severity": "info",
                    "due_date": warranty_exp.isoformat(),
                    "days_remaining": days_left,
                    "message": f"{cam_id} warranty expires in {days_left} days ({warranty_exp.isoformat()})",
                })

        next_maint = _parse_date(cam.get("next_maintenance_date"))
        if next_maint:
            days_left = (next_maint - ref_today).days
            if days_left < 0:
                reminders.append({
                    "camera_id": cam_id,
                    "type": "maintenance_overdue",
                    "severity": "critical",
                    "due_date": next_maint.isoformat(),
                    "days_remaining": days_left,
                    "message": f"{cam_id} maintenance is overdue by {abs(days_left)} days (was due {next_maint.isoformat()})",
                })
            elif days_left <= 30:
                reminders.append({
                    "camera_id": cam_id,
                    "type": "maintenance_due",
                    "severity": "warning",
                    "due_date": next_maint.isoformat(),
                    "days_remaining": days_left,
                    "message": f"{cam_id} maintenance due in {days_left} days ({next_maint.isoformat()})",
                })

    return reminders
