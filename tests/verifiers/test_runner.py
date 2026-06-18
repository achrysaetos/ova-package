"""Tests for ova.verifiers.runner — VerifierRunner orchestration."""

from __future__ import annotations

from pathlib import Path

import pytest

from ova.models import (
    Contract,
    Evidence,
    EvidenceKind,
    EvidenceResult,
    RepoContext,
    VerifyContext,
)
from ova.verifiers.base import VerifierPlugin, make_evidence
from ova.verifiers.runner import VerifierRunner


# ── helpers ────────────────────────────────────────────────────────────────


class StubPlugin(VerifierPlugin):
    """A controllable plugin for runner tests — no subprocess, no filesystem."""

    id = "stub"
    kind = EvidenceKind.static

    def __init__(
        self,
        pid: str,
        can_run_val: bool = True,
        evidence: list[Evidence] | None = None,
        raises: BaseException | None = None,
    ) -> None:
        self.id = pid
        self._can_run_val = can_run_val
        self._evidence = evidence or []
        self._raises = raises
        self.run_called = False

    def can_run(self, repo_ctx: RepoContext) -> bool:
        return self._can_run_val

    def run(self, ctx: VerifyContext) -> list[Evidence]:
        self.run_called = True
        if self._raises is not None:
            raise self._raises
        return list(self._evidence)


def _repo_ctx(tmp_path: Path) -> RepoContext:
    return RepoContext(root=str(tmp_path), language="unknown")


def _ctx(tmp_path: Path, repo_ctx: RepoContext | None = None) -> VerifyContext:
    return VerifyContext(
        repo_ctx=repo_ctx or _repo_ctx(tmp_path),
        contract=Contract(id="c", intent_raw="i", goal="g"),
    )


# ── discover ───────────────────────────────────────────────────────────────


def test_discover_returns_only_applicable_plugins(tmp_path: Path) -> None:
    on = StubPlugin("on", can_run_val=True)
    off = StubPlugin("off", can_run_val=False)
    runner = VerifierRunner(plugins=[on, off])
    discovered = runner.discover(_repo_ctx(tmp_path))
    assert on in discovered
    assert off not in discovered
    assert len(discovered) == 1


def test_discover_empty_when_none_applicable(tmp_path: Path) -> None:
    runner = VerifierRunner(plugins=[StubPlugin("a", can_run_val=False)])
    assert runner.discover(_repo_ctx(tmp_path)) == []


# ── run_all ────────────────────────────────────────────────────────────────


def test_run_all_collects_evidence_from_all_applicable(tmp_path: Path) -> None:
    ev1 = make_evidence("a", EvidenceKind.static, EvidenceResult.pass_, "s:a")
    ev2 = make_evidence("b", EvidenceKind.static, EvidenceResult.fail, "s:b")
    pa = StubPlugin("a", evidence=[ev1])
    pb = StubPlugin("b", evidence=[ev2])
    pc = StubPlugin("c", can_run_val=False)
    runner = VerifierRunner(plugins=[pa, pb, pc])
    out = runner.run_all(_ctx(tmp_path))
    assert ev1 in out
    assert ev2 in out
    assert pa.run_called and pb.run_called
    assert not pc.run_called


def test_run_all_quick_skips_slow_plugins(tmp_path: Path) -> None:
    fast = StubPlugin(
        "typecheck",
        evidence=[make_evidence("typecheck", EvidenceKind.typecheck, EvidenceResult.pass_, "s")],
    )
    slow_build = StubPlugin(
        "build",
        evidence=[make_evidence("build", EvidenceKind.build, EvidenceResult.pass_, "s")],
    )
    slow_unit = StubPlugin(
        "unit-test",
        evidence=[make_evidence("unit-test", EvidenceKind.test, EvidenceResult.pass_, "s")],
    )
    runner = VerifierRunner(plugins=[fast, slow_build, slow_unit])
    out = runner.run_all(_ctx(tmp_path), quick=True)
    assert fast.run_called
    assert not slow_build.run_called
    assert not slow_unit.run_called
    assert all(e.verifier_id == "typecheck" for e in out)


def test_run_all_quick_still_runs_fast_plugins(tmp_path: Path) -> None:
    tc = StubPlugin("typecheck")
    lint = StubPlugin("lint")
    diff = StubPlugin("diff-scope")
    runner = VerifierRunner(plugins=[tc, lint, diff])
    runner.run_all(_ctx(tmp_path), quick=True)
    assert tc.run_called and lint.run_called and diff.run_called


def test_run_all_handles_plugin_exception_gracefully(tmp_path: Path) -> None:
    boom = StubPlugin("boom", raises=RuntimeError("kaboom"))
    ok = StubPlugin(
        "ok",
        evidence=[make_evidence("ok", EvidenceKind.static, EvidenceResult.pass_, "s")],
    )
    runner = VerifierRunner(plugins=[boom, ok])
    out = runner.run_all(_ctx(tmp_path))
    unknowns = [
        e for e in out if e.result == EvidenceResult.unknown and e.verifier_id == "boom"
    ]
    assert len(unknowns) == 1
    assert "kaboom" in unknowns[0].payload.get("error", "")
    assert any(e.verifier_id == "ok" and e.result == EvidenceResult.pass_ for e in out)


def test_run_all_empty_when_nothing_applicable(tmp_path: Path) -> None:
    runner = VerifierRunner(plugins=[StubPlugin("x", can_run_val=False)])
    assert runner.run_all(_ctx(tmp_path)) == []


# ── run_plugin ─────────────────────────────────────────────────────────────


def test_run_plugin_returns_evidence(tmp_path: Path) -> None:
    ev = make_evidence("p", EvidenceKind.static, EvidenceResult.pass_, "s")
    p = StubPlugin("p", evidence=[ev])
    runner = VerifierRunner(plugins=[p])
    out = runner.run_plugin(p, _ctx(tmp_path))
    assert out == [ev]


def test_run_plugin_catches_exception(tmp_path: Path) -> None:
    p = StubPlugin("p", raises=ValueError("nope"))
    runner = VerifierRunner(plugins=[p])
    out = runner.run_plugin(p, _ctx(tmp_path))
    assert len(out) == 1
    assert out[0].result == EvidenceResult.unknown
    assert "nope" in out[0].payload.get("error", "")


# ── register ───────────────────────────────────────────────────────────────


def test_register_adds_plugin_at_runtime(tmp_path: Path) -> None:
    base = StubPlugin("base")
    runner = VerifierRunner(plugins=[base])
    extra = StubPlugin("extra")
    runner.register(extra)
    assert extra in runner.plugins
    assert extra in runner.discover(_repo_ctx(tmp_path))


# ── default plugins ────────────────────────────────────────────────────────


def test_default_plugins_auto_discovered() -> None:
    runner = VerifierRunner()
    ids = {p.id for p in runner.plugins}
    assert ids == {"typecheck", "build", "lint", "unit-test", "diff-scope"}
