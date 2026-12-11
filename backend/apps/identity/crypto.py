"""Шифрование секретов второго фактора. Ключ — только из окружения (MFA_ENCRYPTION_KEY)."""
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings


def _fernet() -> MultiFernet:
    """Шифрует действующим ключом; расшифровывает действующим и прежними (на время ротации)."""
    keys = [settings.MFA_ENCRYPTION_KEY, *getattr(settings, "MFA_ENCRYPTION_KEYS_OLD", [])]
    return MultiFernet([Fernet(k.encode()) for k in keys if k])


def is_current(token: str) -> bool:
    """Зашифрован ли секрет действующим ключом (а не одним из прежних)."""
    try:
        Fernet(settings.MFA_ENCRYPTION_KEY.encode()).decrypt(token.encode())
        return True
    except InvalidToken:
        return False


def reencrypt(token: str) -> str:
    """Перешифровывает секрет действующим ключом (ротация). Ошибка, если ни один ключ не подходит."""
    try:
        return _fernet().rotate(token.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("Секрет второго фактора не расшифровывается") from exc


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
