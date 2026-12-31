"""
Output checkers.

  token   -- default. Whitespace-insensitive token comparison. Trailing
             newlines, trailing spaces and CRLF do not cost a student points.
  exact   -- byte-for-byte after normalising line endings. Use sparingly.
  float   -- token comparison where numeric tokens compare within a tolerance
             (absolute OR relative, the usual convention).
  custom  -- an external program (testlib-style):
                 checker <input> <contestant_output> <answer>
             exit 0 = accepted, 1 = wrong answer, 2 = presentation error,
             3 = checker failure. A partial score may be written to stderr as
             a bare float in [0,1] (testlib's quitp convention). It runs in
             a sandbox of its own and can write only to stdout and stderr.

Every checker returns a CheckResult with a score in [0,1], so partial-credit
tasks and all-or-nothing tasks share one code path.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

from .sandbox import RunLimits, RunStatus, Sandbox

# Name of the compiled checker inside its box.
CHECKER_NAME = "oj-checker"


@dataclass
class CheckResult:
    score: float          # 0.0 .. 1.0
    message: str = ""

    @property
    def accepted(self) -> bool:
        return self.score >= 1.0 - 1e-9


# A program may legally print 64 MB, and as a list of short tokens that is
# gigabytes of Python objects. So the contestant's file is always read as a
# stream; only the answer file, which the teacher wrote, is held in memory.
_CHUNK = 1 << 20


def _tokens(path: Path) -> Iterator[str]:
    """Whitespace-separated tokens, exactly as str.split() would give them."""
    carry = ""
    with path.open(errors="replace") as handle:
        while chunk := handle.read(_CHUNK):
            parts = (carry + chunk).split()
            carry = parts.pop() if parts and not chunk[-1].isspace() else ""
            yield from parts
    if carry:
        yield carry


def _lines(path: Path) -> Iterator[str]:
    """Lines without trailing whitespace; trailing blank lines are dropped."""
    blanks = 0
    with path.open(errors="replace") as handle:       # also turns CRLF into LF
        for line in handle:
            line = line.rstrip()
            if not line:
                blanks += 1
                continue
            for _ in range(blanks):
                yield ""
            blanks = 0
            yield line


def _short(token: str) -> str:
    return repr(token if len(token) <= 60 else token[:60] + "…")


def _compare_tokens(output: Path, answer: Path, mismatch) -> CheckResult:
    """Compare token by token. `mismatch(got, want)` returns "" when they agree.

    A wrong number of tokens is reported ahead of a wrong token, since it is
    usually the better hint.
    """
    want = list(_tokens(answer))
    problem = ""
    count = 0
    for token in _tokens(output):
        if count == len(want):
            return CheckResult(0.0, f"expected {len(want)} tokens, got more")
        if not problem:
            detail = mismatch(token, want[count])
            if detail:
                problem = f"token {count + 1}: {detail}"
        count += 1
    if count < len(want):
        return CheckResult(0.0, f"expected {len(want)} tokens, got {count}")
    return CheckResult(0.0, problem) if problem else CheckResult(1.0)


def check_token(_input: Path, output: Path, answer: Path, **_) -> CheckResult:
    def mismatch(got, want):
        return "" if got == want else f"expected {_short(want)}, got {_short(got)}"
    return _compare_tokens(output, answer, mismatch)


def check_exact(_input: Path, output: Path, answer: Path, **_) -> CheckResult:
    for got, want in zip_longest(_lines(output), _lines(answer)):
        if got != want:
            return CheckResult(0.0, "output does not match exactly")
    return CheckResult(1.0)


def check_float(_input: Path, output: Path, answer: Path,
                epsilon: float = 1e-6, **_) -> CheckResult:
    def mismatch(got, want):
        if got == want:
            return ""
        try:
            fa, fb = float(got), float(want)
        except ValueError:
            return f"expected {_short(want)}, got {_short(got)}"
        if math.isnan(fa) or math.isinf(fa):
            return "not a finite number"
        delta = abs(fa - fb)
        if delta > epsilon and delta > epsilon * abs(fb):
            return f"expected {fb!r}, got {fa!r} (delta {delta:.3g})"
        return ""
    return _compare_tokens(output, answer, mismatch)


def check_custom(input_path: Path, output: Path, answer: Path,
                 checker_box: Sandbox | None = None,
                 timeout: float = 10.0, **_) -> CheckResult:
    """Run the checker inside its own sandbox.

    It reads whatever a student printed, so a bug in it is reachable by any
    submission. In the box it sees three files and nothing else of the host.
    """
    if checker_box is None:
        raise RuntimeError("custom checker needs a sandbox")
    checker_box.put(input_path, "input.txt")
    checker_box.put(output, "output.txt")
    checker_box.put(answer, "answer.txt")
    run = checker_box.run(
        [f"./{CHECKER_NAME}", "input.txt", "output.txt", "answer.txt"],
        RunLimits(cpu_time=float(timeout), memory_mb=1024, max_output_mb=16))
    stderr = run.stderr_text.strip()
    if run.ok:
        return CheckResult(1.0, stderr[:500])
    if run.status is RunStatus.NONZERO_EXIT and run.exit_code in (1, 2):
        # testlib quitp writes a bare fraction to stderr for partial credit
        first = stderr.split()[0] if stderr else ""
        try:
            partial = float(first)
            if 0.0 <= partial <= 1.0:
                return CheckResult(partial, stderr[:500])
        except ValueError:
            pass
        return CheckResult(0.0, stderr[:500] or "wrong answer")
    raise RuntimeError(f"checker failed ({run.status.value}, exit {run.exit_code}, "
                       f"signal {run.signal}): {stderr[:500]}")


CHECKERS = {
    "token": check_token,
    "exact": check_exact,
    "float": check_float,
    "custom": check_custom,
}


def run_checker(spec: dict, input_path: Path, output: Path, answer: Path,
                checker_box: Sandbox | None = None) -> CheckResult:
    kind = spec.get("type", "token")
    if kind not in CHECKERS:
        raise ValueError(f"unknown checker type {kind!r}")
    options = {k: v for k, v in spec.items() if k != "type"}
    return CHECKERS[kind](input_path, output, answer,
                          checker_box=checker_box, **options)
