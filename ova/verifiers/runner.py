"""VerifierRunner — orchestrates plugin discovery and parallel execution.

The runner discovers applicable plugins for a repo, runs them in parallel,
and never lets a plugin crash the whole run — a plugin that raises produces
an Evidence item with `result='unknown'` instead.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from ova.models import Evidence, EvidenceKind, EvidenceResult, RepoContext, VerifyContext

from ova.verifiers.base import VerifierPlugin, make_evidence


# Plugin ids classified as slow (skipped when quick=True).
SLOW_IDS: frozenset[str] = frozenset({"build", "unit-test"})
FAST_IDS: frozenset[str] = frozenset({"typecheck", "lint", "diff-scope"})


class VerifierRunner:
    """Discovers, schedules, and runs verifier plugins."""

    def __init__(self, plugins: list[VerifierPlugin] | None = None) -> None:
        self._plugins: list[VerifierPlugin] = list(
            plugins if plugins is not None else self._default_plugins()
        )

    @staticmethod
    def _default_plugins() -> list[VerifierPlugin]:
        # Imported lazily so importing the runner module alone doesn't pull
        # in subprocess-dependent plugins (keeps test stubbing clean).
        from ova.verifiers.build import BuildVerifier
        from ova.verifiers.diff_scope import DiffScopeVerifier
        from ova.verifiers.lint import LintVerifier
        from ova.verifiers.typecheck import TypecheckVerifier
        from ova.verifiers.unit_test import UnitTestVerifier

        return [
            TypecheckVerifier(),
            BuildVerifier(),
            LintVerifier(),
            UnitTestVerifier(),
            DiffScopeVerifier(),
        ]

    @property
    def plugins(self) -> list[VerifierPlugin]:
        """Registered plugins (copy)."""
        return list(self._plugins)

    def register(self, plugin: VerifierPlugin) -> None:
        """Add a plugin at runtime."""
        self._plugins.append(plugin)

    def discover(self, repo_ctx: RepoContext) -> list[VerifierPlugin]:
        """Return only plugins where can_run(repo_ctx) is True."""
        return [p for p in self._plugins if p.can_run(repo_ctx)]

    def run_plugin(
        self, plugin: VerifierPlugin, ctx: VerifyContext
    ) -> list[Evidence]:
        """Run a single plugin with error handling. Never raises."""
        try:
            result = plugin.run(ctx)
        except Exception as exc:
            return [
                make_evidence(
                    plugin.id,
                    getattr(plugin, "kind", EvidenceKind.static),
                    EvidenceResult.unknown,
                    f"verifier:{plugin.id}",
                    payload={"error": str(exc), "exception_type": type(exc).__name__},
                )
            ]
        if result is None:
            return [
                make_evidence(
                    plugin.id,
                    getattr(plugin, "kind", EvidenceKind.static),
                    EvidenceResult.unknown,
                    f"verifier:{plugin.id}",
                    payload={"error": "plugin.run returned None"},
                )
            ]
        return list(result)

    def run_all(self, ctx: VerifyContext, quick: bool = False) -> list[Evidence]:
        """Run all applicable verifiers in parallel, collecting Evidence.

        If `quick=True`, skip slow verifiers (build, unit-test) and only run
        the fast ones (typecheck, lint, diff-scope).
        """
        applicable = self.discover(ctx.repo_ctx)
        if quick:
            applicable = [p for p in applicable if p.id in FAST_IDS]

        evidence: list[Evidence] = []
        if not applicable:
            return evidence

        max_workers = min(8, max(1, len(applicable)))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [
                executor.submit(self.run_plugin, plugin, ctx) for plugin in applicable
            ]
            for future in as_completed(futures):
                evidence.extend(future.result())
        return evidence
