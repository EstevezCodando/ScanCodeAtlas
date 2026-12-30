"""Testes da detecção de testes no SymbolExtractor (is_test_file / is_test_symbol)."""

from __future__ import annotations

import pytest

from codeatlas.symbols.extractor import is_test_file, is_test_symbol


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_auth.py",
        "backend/tests/services/test_x.py",
        "src/test/helpers.py",
        "test_login.py",
        "src/foo_test.py",
        "pkg/foo_test.go",
    ],
)
def test_is_test_file_positive(path: str) -> None:
    assert is_test_file(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "src/auth.py",
        "src/services/login.py",
        "backend/src/cp/contest.py",  # 'test' como substring NÃO conta
        "docs/testing.md",
    ],
)
def test_is_test_file_negative(path: str) -> None:
    assert is_test_file(path) is False


def test_is_test_file_none() -> None:
    assert is_test_file(None) is False
    assert is_test_file("") is False


def test_is_test_symbol_by_function_name() -> None:
    # função test_* em arquivo de produção ainda é teste (descoberta pytest)
    assert is_test_symbol("src/app.py", "test_handler") is True


def test_is_test_symbol_by_file() -> None:
    # qualquer símbolo dentro de arquivo de teste conta como teste
    assert is_test_symbol("tests/test_app.py", "MyFixture") is True


def test_is_test_symbol_negative() -> None:
    assert is_test_symbol("src/app.py", "handler") is False
