"""TOTP (RFC 6238) sans dépendance externe — équivalent de TwoFactorC.php."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote


def generate_secret():
    return base64.b32encode(secrets.token_bytes(10)).decode()  # 16 caractères base32


def _code(secret, counter):
    key = base64.b32decode(secret)
    h = hmac.new(key, struct.pack('>Q', counter), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 10**6:06d}"


def verify_code(secret, code, window=1):
    code = (code or '').strip().replace(' ', '')
    now = int(time.time() // 30)
    return any(hmac.compare_digest(_code(secret, now + i), code) for i in range(-window, window + 1))


def otpauth_url(email, secret, issuer='Aptus'):
    return f"otpauth://totp/{quote(issuer)}:{quote(email)}?secret={secret}&issuer={quote(issuer)}"
