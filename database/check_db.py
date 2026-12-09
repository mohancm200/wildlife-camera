from database.db import check_database, ensure_schema, fetch_cameras, fetch_recent_analyses


def main():
    db_name = check_database()
    print(f"Connected to database: {db_name}")
    ensure_schema()
    print("Schema verification/migration: OK")
    cameras = fetch_cameras()
    analyses = fetch_recent_analyses(limit=10)
    print(f"Cameras found: {len(cameras)}")
    for cam in cameras:
        print(f"  - {cam['id']} ({cam['zone']}) [{cam['status']}]")
    print(f"Recent analyses found: {len(analyses)}")
    for row in analyses:
        print(f"  - #{row['id']} {row['image_name']} | {row['decision']} | score={row['reliability_score']}")


if __name__ == "__main__":
    main()
