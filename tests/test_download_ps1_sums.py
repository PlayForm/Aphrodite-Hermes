"""Regression tests for download.ps1's SHA256SUMS.txt parser.

`Build.yml` writes the in-tree sums YAML-style - the hash is indented two
spaces under its target key::

    x86_64-pc-windows-msvc:
      5cdb...cd5d  aphrodite-x86_64-pc-windows-msvc.exe

`download.ps1` anchored its entry pattern at column 0, so every indented entry
was skipped, `$SumsEntries` stayed empty, and the installer reported "no
checksum block for target ... this target is not published" for a block that
was right there (issue: Windows install refused on plugin v2.3.2 / binary
1.8.1).

These tests run the real script against synthetic sums files. Every case is
decided BEFORE the first network call except the happy path, which is only
asserted as far as the parse line - the asset fetch itself is not under test
here (the download is pointed at a nonexistent repo so it fails fast, and a
timeout still leaves the already-printed parse line to assert on).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest  # pyright: ignore[reportMissingImports]

_PLUGIN_DIR = Path(__file__).resolve().parent.parent
_SCRIPT = _PLUGIN_DIR / "download.ps1"
_PWSH = shutil.which("pwsh")

pytestmark = pytest.mark.skipif(
    _PWSH is None, reason="pwsh is not installed - download.ps1 cannot be exercised"
)

_VERSION = "9.9.9"
_TARGET = "x86_64-pc-windows-msvc"
_HASH_A = "5cdb695dd43eede8d1e00d8774a155655237f9f4ea001a17b6db63602e46cd5d"
_HASH_B = "e15c95708d518924ea4d6f079da43fb10e8855878053aa778eedd521d2a6cc63"


def _run(tmp_path: Path, sums: str, target: str = _TARGET) -> subprocess.CompletedProcess[str]:
    """Run a copy of download.ps1 against `sums`, returning its output."""
    script = tmp_path / "download.ps1"
    script.write_text(_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")
    env = dict(os.environ)
    env["BINARY_DIR"] = str(tmp_path / "binaries")
    # A nonexistent repository: the asset fetch 404s in about a second, so a
    # case that reaches the download stage still finishes quickly.
    env["REPO"] = "PlayForm/aphrodite-sums-parser-test-does-not-exist"
    env.pop("HERMES_HOME", None)
    try:
        return subprocess.run(
            [str(_PWSH), "-NoProfile", "-File", str(script), "-Version", _VERSION, "-Target", target],
            capture_output=True,
            text=True,
            timeout=90,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:  # network stall - the parse already printed
        def _text(value: str | bytes | None) -> str:
            return value.decode("utf-8", "replace") if isinstance(value, bytes) else (value or "")

        return subprocess.CompletedProcess(
            args=[],
            returncode=124,
            stdout=_text(exc.stdout),
            stderr=_text(exc.stderr),
        )


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return f"{result.stdout}\n{result.stderr}"


def test_indented_entries_are_parsed(tmp_path: Path) -> None:
    sums = (
        f"BINARY_VERSION: {_VERSION}\n"
        "\n"
        f"{_TARGET}:\n"
        f"  {_HASH_A}  aphrodite-{_TARGET}.exe\n"
        f"  {_HASH_B}  libaphrodite_hermes-{_TARGET}.dll\n"
    )
    out = _output(_run(tmp_path, sums))

    # The parser accepted the block and moved on to the download stage.
    assert f"OK using in-tree" in out, out
    assert "no checksum block" not in out, out
    assert "present but has no parsable" not in out, out


def test_missing_block_is_reported_as_missing(tmp_path: Path) -> None:
    sums = (
        f"BINARY_VERSION: {_VERSION}\n"
        "\n"
        "aarch64-apple-darwin:\n"
        f"  {_HASH_A}  aphrodite-aarch64-apple-darwin\n"
    )
    result = _run(tmp_path, sums)
    out = _output(result)

    assert result.returncode != 0
    assert "no checksum block for target" in out, out
    assert "present but has no parsable" not in out, out


def test_present_but_empty_block_is_reported_separately(tmp_path: Path) -> None:
    sums = (
        f"BINARY_VERSION: {_VERSION}\n"
        "\n"
        f"{_TARGET}:\n"
        "\n"
        "aarch64-apple-darwin:\n"
        f"  {_HASH_A}  aphrodite-aarch64-apple-darwin\n"
    )
    result = _run(tmp_path, sums)
    out = _output(result)

    assert result.returncode != 0
    # The block WAS found - blaming a missing/unpublished target would be wrong.
    assert "present but has no parsable" in out, out
    assert "no checksum block" not in out, out
