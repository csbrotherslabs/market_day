"""Ghana numbering syntax only; carrier assignment and possession are not inferred."""
import base64
import hashlib
import hmac
import re
from cryptography.fernet import Fernet, InvalidToken


def normalize_phone(value):
    if not isinstance(value, str) or len(value) > 40 or not value.isascii():
        raise ValueError("Enter a Ghanaian phone number.")
    # Accept spaces/hyphens, local trunk prefix, +233 or 00233; no extensions.
    if not re.fullmatch(r"[+0-9 -]+", value):
        raise ValueError("Enter a Ghanaian phone number.")
    value = value.strip().replace(" ", "").replace("-", "")
    if value.startswith("00233"):
        value = "+" + value[2:]
    elif re.fullmatch(r"0[0-9]{9}", value):
        value = "+233" + value[1:]
    if not re.fullmatch(r"\+233[25][0-9]{8}", value):
        raise ValueError("Enter a Ghanaian phone number.")
    return value


def validate_keys(index, encryption):
    if not index and not encryption:
        return False
    try:
        raw = base64.urlsafe_b64decode(index)
        enc = base64.urlsafe_b64decode(encryption)
        if len(raw) != 32 or len(enc) != 32 or raw == enc:
            raise ValueError
        if base64.urlsafe_b64encode(raw).decode() != index or base64.urlsafe_b64encode(enc).decode() != encryption:
            raise ValueError
        Fernet(encryption.encode())
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Configure two distinct canonical 32-byte MD8 phone keys") from None
    return True


def fingerprint(value, key, purpose="phone"):
    return hmac.new(base64.urlsafe_b64decode(key), (purpose + ":" + value).encode(), hashlib.sha256).hexdigest()


def seal(value, key):
    return Fernet(key.encode()).encrypt(value.encode()).decode()


def open_seal(value, key):
    try:
        return Fernet(key.encode()).decrypt(value.encode()).decode()
    except (InvalidToken, ValueError, UnicodeError):
        raise ValueError("Phone evidence unavailable") from None


def validate_otp_key(key, index, encryption):
    if not key:
        return False
    if not validate_keys(index, encryption):
        raise ValueError("MD8 OTP requires both phone keys")
    if key in (index, encryption):
        raise ValueError("MD8 OTP key must be distinct")
    validate_keys(key, encryption)
    return True


def validate_webhook_key(key, index, encryption, otp):
    if not key:
        return False
    if not validate_otp_key(otp, index, encryption) or key in (index, encryption, otp):
        raise ValueError("MD8 mock webhook requires a distinct key and configured phone/OTP keys")
    validate_keys(key, encryption)
    return True


def validate_support_key(key, index, encryption, otp, webhook):
    if not key:
        return False
    if not validate_webhook_key(webhook,index,encryption,otp) or key in (index,encryption,otp,webhook):
        raise ValueError("MD8 support requires an independent key and configured mock gateway")
    validate_keys(key,encryption)
    return True
