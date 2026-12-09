from app import app
from database.db import ensure_schema

try:
    ensure_schema()
except Exception:
    pass

if __name__ == "__main__":
    app.run()
