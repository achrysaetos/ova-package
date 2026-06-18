"""Repo detection — language, test framework, file tree, git log.

Used by `ova init` and by verifiers to build a RepoContext.
"""

from __future__ import annotations

import configparser
import json
import os
import subprocess
import tomllib
from pathlib import Path

from ova.models import RepoContext

# Directories excluded from the file tree in all cases.
EXCLUDED_DIRS: frozenset[str] = frozenset(
    {".ova", ".git", "node_modules", "__pycache__", ".venv", "dist", "build"}
)


# ── helpers ─────────────────────────────────────────────────────────────────


def _run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a git command, returning the completed process (stdout text)."""
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def is_git_repo(root: Path) -> bool:
    """Return True if `root` is inside a git work tree."""
    try:
        proc = _run_git(["rev-parse", "--is-inside-work-tree"], root)
    except FileNotFoundError:
        return False
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def _has_excluded_component(rel_path: str) -> bool:
    """True if any path component of `rel_path` is an excluded directory."""
    parts = rel_path.replace("\\", "/").split("/")
    return any(p in EXCLUDED_DIRS for p in parts)


# ── language ────────────────────────────────────────────────────────────────


def detect_language(root: Path) -> str:
    """Detect the primary language of the repo from marker files."""
    if (root / "tsconfig.json").exists():
        return "typescript"
    if (root / "package.json").exists():
        return "javascript"
    if (root / "pyproject.toml").exists() or (root / "setup.py").exists() or (
        root / "setup.cfg"
    ).exists():
        return "python"
    if (root / "go.mod").exists():
        return "go"
    if (root / "Cargo.toml").exists():
        return "rust"
    return "unknown"


# ── test framework ──────────────────────────────────────────────────────────


def _load_package_json(root: Path) -> dict | None:
    pkg = root / "package.json"
    if not pkg.exists():
        return None
    try:
        with open(pkg, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def _detect_js_test_framework(root: Path) -> str | None:
    data = _load_package_json(root)
    if data is None:
        return None
    scripts: dict = data.get("scripts", {}) or {}
    dev_deps: dict = data.get("devDependencies", {}) or {}
    script_text = " ".join(str(v) for v in scripts.values())
    for fw in ("jest", "vitest", "mocha"):
        if fw in dev_deps or fw in script_text:
            return fw
    return None


def _detect_python_test_framework(root: Path) -> str | None:
    if (root / "pytest.ini").exists():
        return "pytest"
    pyproject = root / "pyproject.toml"
    if pyproject.exists():
        try:
            with open(pyproject, "rb") as f:
                data = tomllib.load(f)
        except (tomllib.TOMLDecodeError, OSError):
            data = {}
        tool = data.get("tool", {})
        if isinstance(tool, dict) and "pytest" in tool:
            return "pytest"
    setup_cfg = root / "setup.cfg"
    if setup_cfg.exists():
        parser = configparser.ConfigParser()
        try:
            parser.read(setup_cfg, encoding="utf-8")
        except configparser.Error:
            pass
        else:
            if "tool:pytest" in parser.sections():
                return "pytest"
    return None


def detect_test_framework(root: Path, language: str) -> str | None:
    """Detect the test framework for the repo, or None if not found."""
    if language in ("typescript", "javascript"):
        return _detect_js_test_framework(root)
    if language == "python":
        return _detect_python_test_framework(root)
    return None


# ── file tree ───────────────────────────────────────────────────────────────


def get_file_tree(root: Path, respect_gitignore: bool = True) -> list[str]:
    """Return sorted repo-relative file paths.

    When `respect_gitignore` is True and the path is a git repo, uses
    `git ls-files` (tracked files only). Otherwise walks the tree.
    Excluded directories (`.ova/`, `.git/`, `node_modules/`, etc.) are
    always filtered out.
    """
    if respect_gitignore and is_git_repo(root):
        proc = _run_git(["ls-files"], root)
        if proc.returncode == 0:
            files = [
                line
                for line in proc.stdout.splitlines()
                if line and not _has_excluded_component(line)
            ]
            return sorted(files)

    # Fallback: walk the tree.
    files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune excluded dirs in-place so os.walk doesn't descend into them.
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
        for name in filenames:
            full = Path(dirpath, name)
            try:
                rel = full.relative_to(root)
            except ValueError:
                continue
            rel_str = rel.as_posix()
            if _has_excluded_component(rel_str):
                continue
            files.append(rel_str)
    return sorted(files)


# ── git log ─────────────────────────────────────────────────────────────────

_RECORD_SEP = "\x1e"
_FIELD_SEP = "\x1f"
_LOG_FORMAT = f"%H{_FIELD_SEP}%s{_FIELD_SEP}%an{_FIELD_SEP}%ai{_RECORD_SEP}"


def get_git_log(root: Path, limit: int = 100) -> list[dict]:
    """Return the last `limit` commits as dicts with sha, message, author, date.

    Empty list if `root` is not a git repo.
    """
    if not is_git_repo(root):
        return []
    proc = _run_git(["log", f"--format={_LOG_FORMAT}", f"-n{limit}"], root)
    if proc.returncode != 0:
        return []
    log: list[dict] = []
    for record in proc.stdout.split(_RECORD_SEP):
        record = record.strip("\n")
        if not record:
            continue
        parts = record.split(_FIELD_SEP)
        if len(parts) < 4:
            continue
        log.append(
            {
                "sha": parts[0],
                "message": parts[1],
                "author": parts[2],
                "date": parts[3],
            }
        )
    return log


# ── convenience ─────────────────────────────────────────────────────────────


def build_repo_context(root: Path) -> RepoContext:
    """Build a full RepoContext by running all detection steps."""
    language = detect_language(root)
    test_framework = detect_test_framework(root, language)
    file_tree = get_file_tree(root)
    git_log = get_git_log(root)
    return RepoContext(
        root=str(root),
        language=language,
        test_framework=test_framework,
        file_tree=file_tree,
        git_log=git_log,
    )
