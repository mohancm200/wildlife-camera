"""Step 10: Authentication, Role-Based Access Control (RBAC), and Audit Logging."""

import hashlib
import hmac
import os
import secrets
from functools import wraps

try:
    from werkzeug.security import check_password_hash, generate_password_hash
    HAS_WERKZEUG = True
except ImportError:
    HAS_WERKZEUG = False


ALLOWED_ROLES = ("admin", "worker", "operator", "viewer")


def hash_password(password):
    if not password or len(str(password)) < 6:
        raise ValueError("Password must be at least 6 characters long.")
    if HAS_WERKZEUG:
        return generate_password_hash(password)
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_password(password, password_hash):
    if not password or not password_hash:
        return False
    if password_hash.startswith("pbkdf2_sha256$"):
        try:
            _, salt, expected = password_hash.split("$", 2)
            actual = hashlib.pbkdf2_hmac(
                "sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000
            ).hex()
            return hmac.compare_digest(actual, expected)
        except ValueError:
            return False
    if HAS_WERKZEUG:
        return check_password_hash(password_hash, password)
    return False


def is_auth_enabled():
    return os.getenv("AUTH_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def get_current_user():
    try:
        from flask import session
        user = session.get("user")
        if user:
            return user
    except Exception:
        pass
    if not is_auth_enabled():
        return {"username": "local-admin", "role": "admin", "authenticated": False}
    return None


def require_role(*roles):
    """Decorator enforcing role-based access when AUTH_ENABLED=true."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not is_auth_enabled():
                return fn(*args, **kwargs)
            from flask import jsonify, session
            user = session.get("user")
            if not user:
                return jsonify({"error": "Authentication required"}), 401
            if roles and user.get("role") not in roles:
                return jsonify({"error": "Insufficient permissions"}), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator
