"""Password/session primitives; passwords and raw session tokens never reach disk."""
import base64
import hashlib
import hmac
import secrets

ITERATIONS = 600_000
ROLES = {"viewer", "reviewer", "admin"}


def password_hash(password: str) -> str:
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError("Password must contain 12–256 characters")
    salt = secrets.token_bytes(24)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return "pbkdf2_sha256${}${}${}".format(ITERATIONS, base64.b64encode(salt).decode(), base64.b64encode(digest).decode())


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, rounds, salt, expected = encoded.split("$")
        rounds = int(rounds)
        if scheme != "pbkdf2_sha256" or not 100_000 <= rounds <= 2_000_000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt, validate=True), rounds)
        return hmac.compare_digest(actual, base64.b64decode(expected, validate=True))
    except (TypeError, ValueError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_for(token: str) -> str:
    return hmac.new(token.encode(), b"local-research-csrf-v1", hashlib.sha256).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


# No usable account/credential: equal-cost verification for unknown users.
DUMMY_HASH = password_hash(secrets.token_urlsafe(48))
