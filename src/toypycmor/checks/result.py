"""Results of checks, and findings: the one shape every report in toypycmor uses."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum


class Status(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NA = "na"  # the check doesn't apply to this contract or dataset


@dataclass(frozen=True)
class CheckResult:
    """One check on one dataset. ``subject`` names what was looked at (``tas``, ``lat, lon``)."""

    name: str
    status: Status
    subject: str = ""
    message: str = ""

    @property
    def passed(self) -> bool:
        return self.status is Status.PASS

    @property
    def failed(self) -> bool:
        return self.status is Status.FAIL


@dataclass(frozen=True)
class Finding:
    """Something wrong, by name: from validation, a run, or a check of written output.

    ``step`` is the step it belongs to, when there is one.
    """

    check: str
    subject: str
    message: str
    step: str | None = None

    def __str__(self) -> str:
        where = f"[{self.step}] " if self.step else ""
        subject = f" ({self.subject})" if self.subject else ""
        return f"{where}{self.check}{subject}: {self.message}"


class CheckReport:
    """Results of several checks on one dataset, sorted by check name."""

    def __init__(self, results: Iterable[CheckResult]) -> None:
        self._results = {r.name: r for r in sorted(results, key=lambda r: r.name)}

    def __getitem__(self, name: str) -> CheckResult:
        return self._results[name]

    def __contains__(self, name: object) -> bool:
        return name in self._results

    def __iter__(self) -> Iterator[CheckResult]:
        return iter(self._results.values())

    def __len__(self) -> int:
        return len(self._results)

    @property
    def ok(self) -> bool:
        """No check failed (``na`` is fine)."""
        return not any(r.failed for r in self)

    @property
    def failed(self) -> tuple[CheckResult, ...]:
        return tuple(r for r in self if r.failed)

    @property
    def passed(self) -> frozenset[str]:
        return frozenset(r.name for r in self if r.passed)

    def findings(self, step: str | None = None) -> tuple[Finding, ...]:
        return tuple(Finding(r.name, r.subject, r.message, step) for r in self.failed)

    def __str__(self) -> str:
        width = max((len(r.name) for r in self), default=0)
        lines = []
        for r in self:
            detail = " ".join(x for x in (f"({r.subject})" if r.subject else "", r.message) if x)
            lines.append(f"{r.status.value:4}  {r.name:{width}}  {detail}".rstrip())
        return "\n".join(lines)

    def __repr__(self) -> str:
        counts = {s: sum(r.status is s for r in self) for s in Status}
        return (
            f"CheckReport({counts[Status.PASS]} pass, {counts[Status.FAIL]} fail, "
            f"{counts[Status.NA]} na)"
        )
