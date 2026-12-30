"""Testes para scanner/file_scanner.py"""

from __future__ import annotations

from pathlib import Path

from codeatlas.scanner.file_scanner import FileScanner, IgnoreRules

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sample_project"


class TestIgnoreRules:
    def test_ignores_pycache(self) -> None:
        rules = IgnoreRules()
        assert rules.should_ignore("__pycache__") is True
        assert rules.should_ignore("src/__pycache__") is True

    def test_ignores_pyc(self) -> None:
        rules = IgnoreRules()
        assert rules.should_ignore("src/module.pyc") is True

    def test_ignores_git(self) -> None:
        rules = IgnoreRules()
        assert rules.should_ignore(".git") is True
        assert rules.should_ignore(".git/config") is True

    def test_does_not_ignore_python_file(self) -> None:
        rules = IgnoreRules()
        assert rules.should_ignore("src/auth.py") is False

    def test_does_not_ignore_markdown(self) -> None:
        rules = IgnoreRules()
        assert rules.should_ignore("docs/README.md") is False

    def test_load_file(self, tmp_path: Path) -> None:
        ignore = tmp_path / ".testignore"
        ignore.write_text("secrets.txt\n*.log\n", encoding="utf-8")
        rules = IgnoreRules()
        rules.load_file(ignore)
        assert rules.should_ignore("secrets.txt") is True
        assert rules.should_ignore("app.log") is True
        assert rules.should_ignore("app.py") is False


class TestFileScanner:
    def test_scans_fixtures(self) -> None:
        scanner = FileScanner(FIXTURES)
        index = scanner.scan()
        assert index.total > 0
        assert index.root == FIXTURES

    def test_finds_python_files(self) -> None:
        scanner = FileScanner(FIXTURES)
        index = scanner.scan()
        py_files = [f for f in index.files if f.language == "python"]
        assert len(py_files) >= 2  # auth.py + utils.py

    def test_finds_markdown_files(self) -> None:
        scanner = FileScanner(FIXTURES)
        index = scanner.scan()
        md_files = [f for f in index.files if f.language == "markdown"]
        assert len(md_files) >= 1

    def test_parseable_subset(self) -> None:
        scanner = FileScanner(FIXTURES)
        index = scanner.scan()
        # Todos parseable devem ser python ou markdown
        for f in index.parseable:
            assert f.language in ("python", "markdown")

    def test_rel_paths_use_forward_slash(self) -> None:
        scanner = FileScanner(FIXTURES)
        index = scanner.scan()
        for f in index.files:
            assert "\\" not in f.rel_path

    def test_ignores_pycache(self, tmp_path: Path) -> None:
        (tmp_path / "__pycache__").mkdir()
        (tmp_path / "__pycache__" / "module.cpython-312.pyc").write_text("x")
        (tmp_path / "main.py").write_text("x = 1")
        scanner = FileScanner(tmp_path)
        index = scanner.scan()
        paths = [f.rel_path for f in index.files]
        assert "main.py" in paths
        assert not any("__pycache__" in p for p in paths)

    def test_by_language(self) -> None:
        scanner = FileScanner(FIXTURES)
        index = scanner.scan()
        by_lang = index.by_language
        assert "python" in by_lang

    def test_summary(self) -> None:
        scanner = FileScanner(FIXTURES)
        index = scanner.scan()
        summary = index.summary()
        assert "python" in summary
        assert summary["python"] >= 2

    def test_scan_empty_dir(self, tmp_path: Path) -> None:
        scanner = FileScanner(tmp_path)
        index = scanner.scan()
        assert index.total == 0

    def test_skips_unknown_extensions(self, tmp_path: Path) -> None:
        (tmp_path / "binary.bin").write_bytes(b"\x00\x01")
        (tmp_path / "script.py").write_text("x = 1")
        scanner = FileScanner(tmp_path)
        index = scanner.scan()
        exts = [f.extension for f in index.files]
        assert ".py" in exts
        assert ".bin" not in exts
