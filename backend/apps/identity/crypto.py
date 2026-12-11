"""Шифрование секретов второго фактора. Ключ — только из окружения (MFA_ENCRYPTION_KEY)."""
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet() -> Fernet:
    return Fernet(settings.MFA_ENCRYPTION_KEY.encode())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:  # ключ изменён или данные повреждены
        raise ValueError("Секрет второго фактора не расшифровывается") from exc


def keyed_hash(value: str) -> str:
    """HMAC-SHA256 с серверным ключом: для резервных кодов и ключей сессий (в БД нет исходных значений)."""
    return hmac.new(settings.SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()
