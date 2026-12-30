"""
Modulo de autenticacao do projeto de exemplo.
Usado nos testes do Code Atlas.
"""

from __future__ import annotations

import hashlib
import os
from typing import Optional

SECRET_KEY: str = "dev-secret"
MAX_ATTEMPTS: int = 5


class AuthService:
    """Servico de autenticacao de usuarios."""

    def __init__(self, db_url: str) -> None:
        self.db_url = db_url
        self._attempts: dict[str, int] = {}

    def authenticate(self, username: str, password: str) -> bool:
        """Autentica usuario com senha. Retorna True se valido."""
        if self._is_locked(username):
            return False
        hashed = self._hash_password(password)
        result = self._check_credentials(username, hashed)
        if not result:
            self._record_failure(username)
        return result

    def _is_locked(self, username: str) -> bool:
        return self._attempts.get(username, 0) >= MAX_ATTEMPTS

    def _hash_password(self, password: str) -> str:
        return hashlib.sha256(password.encode()).hexdigest()

    def _check_credentials(self, username: str, hashed: str) -> bool:
        # Simulacao — projeto real consultaria DB
        return username == "admin" and hashed == self._hash_password("secret")

    def _record_failure(self, username: str) -> None:
        self._attempts[username] = self._attempts.get(username, 0) + 1


def get_auth_service(db_url: Optional[str] = None) -> AuthService:
    """Factory para AuthService."""
    url = db_url or os.getenv("DATABASE_URL", "sqlite:///dev.db")
    return AuthService(url)


def validate_token(token: str) -> bool:
    """Valida um JWT token (stub)."""
    return len(token) > 10
