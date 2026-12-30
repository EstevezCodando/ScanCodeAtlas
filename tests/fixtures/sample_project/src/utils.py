"""Utilitarios gerais."""

from auth import validate_token


def format_username(username: str) -> str:
    """Normaliza o username."""
    return username.strip().lower()


def check_access(token: str, username: str) -> bool:
    """Verifica acesso combinando token e username."""
    if not validate_token(token):
        return False
    return bool(format_username(username))
