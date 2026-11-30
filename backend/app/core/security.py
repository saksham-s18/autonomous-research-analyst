import hashlib
import hmac
import os
import secrets

# Standard OWASP recommended configuration for PBKDF2-HMAC-SHA256
PBKDF2_ALGORITHM = "sha256"
PBKDF2_ITERATIONS = 600_000
SALT_BYTES = 16


def hash_password(password: str) -> str:
    """Hash a password securely using PBKDF2-HMAC-SHA256 with a random salt."""
    salt = os.urandom(SALT_BYTES)
    key = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    # Format: pbkdf2_sha256$iterations$salt_hex$hash_hex
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${key.hex()}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a hashed password in constant time."""
    try:
        parts = hashed_password.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
            return False
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected_key = bytes.fromhex(parts[3])

        key = hashlib.pbkdf2_hmac(
            PBKDF2_ALGORITHM,
            plain_password.encode("utf-8"),
            salt,
            iterations,
        )
        return hmac.compare_digest(key, expected_key)
    except Exception:  # noqa: BLE001
        return False


def generate_secure_token(nbytes: int = 32) -> str:
    """Generate a high-entropy cryptographically secure URL-safe token."""
    return secrets.token_urlsafe(nbytes)


def generate_session_token() -> str:
    """Generate a 256-bit cryptographically secure session token."""
    return secrets.token_urlsafe(32)


def generate_verification_token() -> str:
    """Generate a 256-bit cryptographically secure email verification token."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Return the SHA-256 digest of a raw token for secure database indexing."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
