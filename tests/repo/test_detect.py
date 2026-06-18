"""Tests for ova.repo.detect — language/framework/file-tree/git-log detection."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ova.repo.detect import (
    build_repo_context,
    detect_language,
    detect_test_framework,
    get_file_tree,
    get_git_log,
    is_git_repo,
)


# ── detect_language ─────────────────────────────────────────────────────────


def test_detect_language_typescript(tmp_path: Path) -> None:
    (tmp_path / "tsconfig.json").write_text("{}")
    (tmp_path / "package.json").write_text("{}")
    assert detect_language(tmp_path) == "typescript"


def test_detect_language_javascript(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text("{}")
    assert detect_language(tmp_path) == "javascript"


def test_detect_language_python_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    assert detect_language(tmp_path) == "python"


def test_detect_language_python_setup_py(tmp_path: Path) -> None:
    (tmp_path / "setup.py").write_text("from setuptools import setup\nsetup()\n")
    assert detect_language(tmp_path) == "python"


def test_detect_language_python_setup_cfg(tmp_path: Path) -> None:
    (tmp_path / "setup.cfg").write_text("[metadata]\nname=x\n")
    assert detect_language(tmp_path) == "python"


def test_detect_language_go(tmp_path: Path) -> None:
    (tmp_path / "go.mod").write_text("module x\n\ngo 1.21\n")
    assert detect_language(tmp_path) == "go"


def test_detect_language_rust(tmp_path: Path) -> None:
    (tmp_path / "Cargo.toml").write_text("[package]\nname='x'\n")
    assert detect_language(tmp_path) == "rust"


def test_detect_language_unknown(tmp_path: Path) -> None:
    assert detect_language(tmp_path) == "unknown"


def test_detect_language_typescript_takes_priority_over_javascript(tmp_path: Path) -> None:
    """tsconfig.json + package.json → typescript (not javascript)."""
    (tmp_path / "package.json").write_text("{}")
    (tmp_path / "tsconfig.json").write_text("{}")
    assert detect_language(tmp_path) == "typescript"


# ── detect_test_framework ───────────────────────────────────────────────────


def test_detect_test_framework_python_pytest_ini(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    assert detect_test_framework(tmp_path, "python") == "pytest"


def test_detect_test_framework_python_pyproject_tool_pytest(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='x'\n\n[tool.pytest.ini_options]\nminversion='8'\n"
    )
    assert detect_test_framework(tmp_path, "python") == "pytest"


def test_detect_test_framework_python_setup_cfg_pytest(tmp_path: Path) -> None:
    (tmp_path / "setup.cfg").write_text("[tool:pytest]\nminversion=8\n")
    assert detect_test_framework(tmp_path, "python") == "pytest"


def test_detect_test_framework_typescript_jest(tmp_path: Path) -> None:
    (tmp_path / "tsconfig.json").write_text("{}")
    (tmp_path / "package.json").write_text(
        '{"devDependencies": {"jest": "^29.0.0"}}'
    )
    assert detect_test_framework(tmp_path, "typescript") == "jest"


def test_detect_test_framework_javascript_vitest(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(
        '{"scripts": {"test": "vitest"}, "devDependencies": {"vitest": "^1.0.0"}}'
    )
    assert detect_test_framework(tmp_path, "javascript") == "vitest"


def test_detect_test_framework_typescript_mocha(tmp_path: Path) -> None:
    (tmp_path / "tsconfig.json").write_text("{}")
    (tmp_path / "package.json").write_text(
        '{"scripts": {"test": "mocha"}, "devDependencies": {"mocha": "^10.0.0"}}'
    )
    assert detect_test_framework(tmp_path, "typescript") == "mocha"


def test_detect_test_framework_none(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    assert detect_test_framework(tmp_path, "python") is None


def test_detect_test_framework_none_for_unknown_language(tmp_path: Path) -> None:
    assert detect_test_framework(tmp_path, "unknown") is None


# ── is_git_repo ─────────────────────────────────────────────────────────────


def test_is_git_repo_true(tmp_git_repo: Path) -> None:
    assert is_git_repo(tmp_git_repo) is True


def test_is_git_repo_false(tmp_path: Path) -> None:
    assert is_git_repo(tmp_path) is False


# ── get_file_tree ───────────────────────────────────────────────────────────


def test_get_file_tree_uses_git_ls_files(tmp_git_repo: Path) -> None:
    """Tracked files appear; an untracked, gitignored file does not."""
    (tmp_git_repo / ".gitignore").write_text("ignored.log\n")
    (tmp_git_repo / "ignored.log").write_text("ignored\n")
    tree = get_file_tree(tmp_git_repo)
    assert "README.md" in tree
    assert "src/app.ts" in tree
    assert "ignored.log" not in tree


def test_get_file_tree_excludes_dirs(tmp_git_repo: Path) -> None:
    """Even when tracked, excluded dirs are filtered out."""
    for rel in [
        "node_modules/foo.js",
        ".ova/config.toml",
        "__pycache__/x.pyc",
        "dist/bundle.js",
        "build/out.js",
    ]:
        p = tmp_git_repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x\n")
    subprocess.run(["git", "add", "."], cwd=tmp_git_repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "add excluded dirs"],
        cwd=tmp_git_repo,
        check=True,
        capture_output=True,
    )
    tree = get_file_tree(tmp_git_repo)
    assert "README.md" in tree
    assert "src/app.ts" in tree
    assert not any(p.startswith("node_modules/") for p in tree)
    assert not any(p.startswith(".ova/") for p in tree)
    assert not any(p.startswith("__pycache__/") for p in tree)
    assert not any(p.startswith("dist/") for p in tree)
    assert not any(p.startswith("build/") for p in tree)


def test_get_file_tree_sorted(tmp_git_repo: Path) -> None:
    tree = get_file_tree(tmp_git_repo)
    assert tree == sorted(tree)


def test_get_file_tree_returns_relative_paths(tmp_git_repo: Path) -> None:
    tree = get_file_tree(tmp_git_repo)
    for p in tree:
        assert not Path(p).is_absolute()


def test_get_file_tree_non_git_walks(tmp_path: Path) -> None:
    """For a non-git directory, walk the tree (still excluding excluded dirs)."""
    (tmp_path / "a.txt").write_text("a\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.txt").write_text("b\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "foo.js").write_text("x\n")
    (tmp_path / ".ova").mkdir()
    (tmp_path / ".ova" / "config.toml").write_text("x\n")
    tree = get_file_tree(tmp_path)
    assert "a.txt" in tree
    assert "sub/b.txt" in tree
    assert not any(p.startswith("node_modules/") for p in tree)
    assert not any(p.startswith(".ova/") for p in tree)
    assert tree == sorted(tree)


def test_get_file_tree_no_gitignore_flag_walks(tmp_git_repo: Path) -> None:
    """respect_gitignore=False walks the tree instead of using git ls-files."""
    (tmp_git_repo / "untracked.txt").write_text("hi\n")
    tree = get_file_tree(tmp_git_repo, respect_gitignore=False)
    assert "README.md" in tree
    assert "src/app.ts" in tree
    assert "untracked.txt" in tree


# ── get_git_log ─────────────────────────────────────────────────────────────


def test_get_git_log_returns_dicts(tmp_git_repo: Path) -> None:
    log = get_git_log(tmp_git_repo)
    assert len(log) == 2
    entry = log[0]
    assert set(entry.keys()) == {"sha", "message", "author", "date"}
    assert entry["message"] == "add app.ts"
    assert entry["author"] == "Test"
    assert len(entry["sha"]) > 0
    assert len(entry["date"]) > 0


def test_get_git_log_most_recent_first(tmp_git_repo: Path) -> None:
    log = get_git_log(tmp_git_repo)
    assert log[0]["message"] == "add app.ts"
    assert log[1]["message"] == "initial commit"


def test_get_git_log_limit(tmp_git_repo: Path) -> None:
    log = get_git_log(tmp_git_repo, limit=1)
    assert len(log) == 1
    assert log[0]["message"] == "add app.ts"


def test_get_git_log_non_git_returns_empty(tmp_path: Path) -> None:
    assert get_git_log(tmp_path) == []


# ── build_repo_context ──────────────────────────────────────────────────────


def test_build_repo_context(tmp_git_repo: Path) -> None:
    (tmp_git_repo / "tsconfig.json").write_text("{}")
    (tmp_git_repo / "package.json").write_text('{"devDependencies": {"jest": "^29"}}')
    ctx = build_repo_context(tmp_git_repo)
    assert ctx.language == "typescript"
    assert ctx.test_framework == "jest"
    assert "README.md" in ctx.file_tree
    assert "src/app.ts" in ctx.file_tree
    assert len(ctx.git_log) == 2
    assert str(tmp_git_repo) in ctx.root or ctx.root.endswith("repo")


def test_build_repo_context_no_framework(tmp_git_repo: Path) -> None:
    ctx = build_repo_context(tmp_git_repo)
    # tmp_git_repo has no language markers → unknown, no test framework
    assert ctx.language == "unknown"
    assert ctx.test_framework is None
    assert len(ctx.file_tree) >= 2
    assert len(ctx.git_log) == 2
