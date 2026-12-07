#!/usr/bin/env python3
"""Doc smoke-check: run tagged code examples and diff against expected output.

Why this exists
---------------

Hand-written ``.. code-block::`` outputs in the docs drift silently when the
codebase changes. This script extracts code chunks marked with our
``smoke-check`` class option, runs them (Python via the project's venv, bash
in a subshell), and diffs the result against the immediately following
``smoke-check-output`` chunk.

Directives the script recognises
--------------------------------

The RST author opts a block in by adding ``:class: smoke-check`` to a
``.. code-block::`` directive::

    .. code-block:: python
       :class: smoke-check

       from geoextent.lib import extent
       print(extent.from_file("tests/testdata/csv/wf.csv", bbox=True)["envelope"])

    .. code-block:: text
       :class: smoke-check-output

       [51.94881477206191, 7.6016807556152335, 51.974624029877454, 7.647256851196289]

Use the wildcard ``<...>`` inside an expected-output block to mask a
value that's environment-dependent (geoextent's setuptools-scm-derived
version, ``total_size`` strings, absolute paths). The wildcard matches
any non-empty run of non-quote, non-newline characters::

    .. code-block:: text
       :class: smoke-check-output

       {"version": "<...>", "envelope": [51.94, 7.60, 51.97, 7.65]}

``smoke-check-network`` opts an example out of the default run (used for
remote-provider examples that need internet)::

    .. code-block:: python
       :class: smoke-check-network
       ...

Markdown (``README.md``) uses the same class option via the language info
string::

    ```python smoke-check
    ...
    ```

    ```text smoke-check-output
    ...
    ```

Modes
-----

  ``python scripts/check_docs_examples.py``
      Run every non-network tagged chunk and fail if any output differs.

  ``python scripts/check_docs_examples.py --include-network``
      Also run chunks tagged ``smoke-check-network``.

  ``python scripts/check_docs_examples.py --regenerate``
      Rewrite ``smoke-check-output`` blocks in place with the actual current
      output. Use locally after intentional output changes.

The script returns 0 on success, non-zero on any mismatch or execution failure.
"""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Prefer the project's local venv when present (matches the GDAL bindings on
# developer machines, per CLAUDE.md); fall back to the current interpreter so
# the script works in CI environments that don't create a venv directory.
_VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
PYTHON = str(_VENV_PYTHON) if _VENV_PYTHON.exists() else sys.executable

# Comma-separated class options we recognise.
_SMOKE_CLASSES = {
    "smoke-check",
    "smoke-check-network",
    "smoke-check-output",
}


@dataclasses.dataclass
class CodeBlock:
    """A discovered code chunk in a doc file."""

    path: Path
    line_start: int  # 1-indexed line of the directive opener
    body_start: int  # 1-indexed line of the first body line
    body_end: int  # 1-indexed line of the last body line (inclusive)
    language: str
    classes: set[str]
    body: str  # actual code, joined with \n, no trailing newline

    @property
    def is_input(self) -> bool:
        return "smoke-check" in self.classes or "smoke-check-network" in self.classes

    @property
    def is_output(self) -> bool:
        return "smoke-check-output" in self.classes

    @property
    def is_network(self) -> bool:
        return "smoke-check-network" in self.classes


def _parse_rst(path: Path) -> list[CodeBlock]:
    """Walk an RST file and return tagged code blocks.

    Parsing is line-oriented and tolerant rather than fully docutils-grade —
    we only need to find ``.. code-block::`` directives with our class
    options. The body is the indented block immediately following the
    directive options.
    """
    lines = path.read_text().splitlines()
    out: list[CodeBlock] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        m = re.match(r"^(\s*)\.\.\s+code-block::\s*(\S+)\s*$", line)
        if not m:
            i += 1
            continue
        directive_indent = m.group(1)
        language = m.group(2)
        directive_line = i + 1
        i += 1
        # Parse options (lines starting with `:`).
        classes: set[str] = set()
        while i < n:
            opt_line = lines[i]
            stripped = opt_line.strip()
            if not stripped:
                # blank line after options — body starts after this
                i += 1
                break
            if not stripped.startswith(":"):
                # Not an option; body started without a blank line. Step back
                # so the body loop sees it.
                break
            opt_match = re.match(r":\s*([\w-]+)\s*:\s*(.*)$", stripped)
            if opt_match and opt_match.group(1) == "class":
                for c in opt_match.group(2).split():
                    classes.add(c)
            i += 1
        # If the directive has none of our classes, skip it (but still advance
        # past its body so we don't accidentally match nested directives).
        if not (classes & _SMOKE_CLASSES):
            # Skip the body of this code-block.
            i = _skip_indented_body(lines, i, directive_indent)
            continue
        # Body: indented further than the directive line.
        body_lines: list[str] = []
        body_start = i + 1
        body_end = i
        body_indent: str | None = None
        while i < n:
            body_line = lines[i]
            if body_line.strip() == "":
                # Blank lines belong to the body so long as further indented
                # content follows; we capture them but trim trailing blanks
                # at the end.
                body_lines.append("")
                i += 1
                continue
            current_indent = re.match(r"^(\s*)", body_line).group(1)
            if body_indent is None:
                if len(current_indent) > len(directive_indent):
                    body_indent = current_indent
                else:
                    break
            if not body_line.startswith(body_indent):
                break
            body_lines.append(body_line[len(body_indent) :])
            body_end = i + 1
            i += 1
        # Trim trailing blank lines.
        while body_lines and body_lines[-1] == "":
            body_lines.pop()
        out.append(
            CodeBlock(
                path=path,
                line_start=directive_line,
                body_start=body_start,
                body_end=body_end,
                language=language,
                classes=classes,
                body="\n".join(body_lines),
            )
        )
    return out


def _skip_indented_body(lines: list[str], i: int, directive_indent: str) -> int:
    """Advance past the body of a code-block whose options we already consumed.

    Used to ignore unrelated ``.. code-block::`` directives — we still need to
    skip their bodies so a nested directive in their content can't be picked
    up as a top-level one.
    """
    body_indent: str | None = None
    while i < len(lines):
        line = lines[i]
        if line.strip() == "":
            i += 1
            continue
        current_indent = re.match(r"^(\s*)", line).group(1)
        if body_indent is None:
            if len(current_indent) > len(directive_indent):
                body_indent = current_indent
            else:
                break
        if not line.startswith(body_indent):
            break
        i += 1
    return i


def _parse_md(path: Path) -> list[CodeBlock]:
    """Walk a Markdown file and return tagged fenced blocks.

    Recognises ``` ```python smoke-check ``` and similar. The trailing
    classes are space-separated after the language identifier.
    """
    text = path.read_text()
    lines = text.splitlines()
    out: list[CodeBlock] = []
    fence_re = re.compile(r"^```(\S+)(.*)$")
    i = 0
    n = len(lines)
    while i < n:
        m = fence_re.match(lines[i])
        if not m:
            i += 1
            continue
        language = m.group(1)
        rest = m.group(2).strip()
        tokens = rest.split()
        classes = {t for t in tokens if t in _SMOKE_CLASSES}
        body_start = i + 2  # body lines are 1-indexed
        opener_line = i + 1
        body: list[str] = []
        i += 1
        while i < n and not lines[i].startswith("```"):
            body.append(lines[i])
            i += 1
        body_end = i  # 1-indexed, points at last body line
        if i < n:  # closing fence
            i += 1
        if classes & _SMOKE_CLASSES:
            out.append(
                CodeBlock(
                    path=path,
                    line_start=opener_line,
                    body_start=body_start,
                    body_end=body_end,
                    language=language,
                    classes=classes,
                    body="\n".join(body),
                )
            )
    return out


def collect_blocks(roots: list[Path]) -> list[CodeBlock]:
    """Walk roots and return every tagged block across RST + MD files."""
    blocks: list[CodeBlock] = []
    for root in roots:
        if root.is_file():
            files = [root]
        else:
            files = list(root.rglob("*.rst")) + list(root.rglob("*.md"))
        for f in files:
            if f.suffix == ".rst":
                blocks.extend(_parse_rst(f))
            elif f.suffix == ".md":
                blocks.extend(_parse_md(f))
    return blocks


def _pair_inputs_with_outputs(
    blocks: list[CodeBlock],
) -> list[tuple[CodeBlock, CodeBlock | None]]:
    """Pair each input block with the next output block in the same file.

    An input block (``smoke-check`` or ``smoke-check-network``) is paired
    with the nearest following ``smoke-check-output`` block in the same
    file. If none exists, the second tuple element is ``None`` — meaning
    "run it, but no output to diff."
    """
    per_file: dict[Path, list[CodeBlock]] = {}
    for b in blocks:
        per_file.setdefault(b.path, []).append(b)
    pairs: list[tuple[CodeBlock, CodeBlock | None]] = []
    for path, file_blocks in per_file.items():
        file_blocks.sort(key=lambda b: b.line_start)
        for idx, b in enumerate(file_blocks):
            if not b.is_input:
                continue
            output: CodeBlock | None = None
            for sib in file_blocks[idx + 1 :]:
                if sib.is_input:
                    break
                if sib.is_output:
                    output = sib
                    break
            pairs.append((b, output))
    return pairs


def _run_block(block: CodeBlock) -> tuple[int, str]:
    """Execute a code block and return (exit_code, captured_stdout).

    Python blocks are run via the project venv interpreter; bash blocks in a
    shell. The repo root is the working directory so relative paths like
    ``tests/testdata/...`` resolve.
    """
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # Shell snippets call ``python`` / ``geoextent``: resolve them from the same
    # environment as PYTHON, not from whatever comes first on PATH.
    bin_dir = str(Path(PYTHON).parent)
    env["PATH"] = os.pathsep.join([bin_dir, env.get("PATH", "")])
    if Path(PYTHON) == _VENV_PYTHON:
        env["VIRTUAL_ENV"] = str(_VENV_PYTHON.parent.parent)
    if block.language in ("python", "python3", "py"):
        proc = subprocess.run(
            [PYTHON, "-c", block.body],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            env=env,
        )
    elif block.language in ("bash", "shell", "sh", "console"):
        # Drop leading ``$ `` prompt characters so the shell sees the command.
        cleaned = "\n".join(
            ln[2:] if ln.startswith("$ ") else ln for ln in block.body.splitlines()
        )
        proc = subprocess.run(
            ["bash", "-c", cleaned],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            env=env,
        )
    else:
        return (0, "")  # Languages we don't run.
    return proc.returncode, proc.stdout.rstrip("\n")


# Wildcard token used in expected-output blocks. ``<...>`` matches any
# non-empty substring that does not contain ``"`` so a value inside a JSON
# string can be masked without losing the surrounding structure. Useful for
# fields that are environment-dependent (geoextent version, total_size,
# absolute paths, etc.). Escape with a literal backslash-less placeholder if
# you ever need the four-character sequence ``<...>`` verbatim — the script
# doesn't support that case yet, raise an issue if you hit it.
_WILDCARD = "<...>"


def _expected_to_regex(expected: str) -> re.Pattern[str]:
    """Convert an expected-output block to a regex with ``<...>`` wildcards."""
    parts = expected.split(_WILDCARD)
    pattern = '[^"\\n]+?'.join(re.escape(p) for p in parts)
    return re.compile("^" + pattern + "$", re.DOTALL)


def _matches_expected(expected: str, actual: str) -> bool:
    """Return True when ``actual`` matches ``expected``.

    If the expected text contains the wildcard ``<...>``, it is treated as
    a non-greedy match for any non-quote, non-newline characters. Otherwise
    the comparison is exact (trailing newlines stripped on both sides).
    """
    expected = expected.rstrip()
    actual = actual.rstrip()
    if _WILDCARD not in expected:
        return expected == actual
    return _expected_to_regex(expected).match(actual) is not None


def _format_diff(expected: str, actual: str) -> str:
    return "\n".join(
        difflib.unified_diff(
            expected.splitlines(),
            actual.splitlines(),
            fromfile="expected",
            tofile="actual",
            lineterm="",
        )
    )


def _rewrite_output_block(output_block: CodeBlock, new_body: str) -> None:
    """Replace the body of an existing output block in place."""
    lines = output_block.path.read_text().splitlines()
    # body_start / body_end are 1-indexed inclusive
    head = lines[: output_block.body_start - 1]
    tail = lines[output_block.body_end :]
    # Re-indent each new body line to match the existing body's indent.
    # For RST, body lines were dedented relative to the directive's body
    # indent; we need to re-apply that indent. Detect from the first existing
    # non-blank body line, if any.
    original_body = lines[output_block.body_start - 1 : output_block.body_end]
    indent = ""
    for ln in original_body:
        if ln.strip():
            indent = ln[: len(ln) - len(ln.lstrip())]
            break
    if not indent and output_block.path.suffix == ".rst":
        # No existing content to learn the indent from — fall back to 3
        # spaces, which is the convention in our RST examples.
        indent = "   "
    new_lines = [indent + ln if ln else "" for ln in new_body.splitlines()] or [indent]
    output_block.path.write_text("\n".join(head + new_lines + tail) + "\n")


def check(
    blocks: list[CodeBlock],
    include_network: bool,
    regenerate: bool,
) -> int:
    pairs = _pair_inputs_with_outputs(blocks)
    failures = 0
    for input_block, output_block in pairs:
        if input_block.is_network and not include_network:
            continue
        try:
            rel_path = input_block.path.relative_to(REPO_ROOT)
        except ValueError:
            rel_path = input_block.path
        location = f"{rel_path}:{input_block.line_start}"
        rc, actual = _run_block(input_block)
        if rc != 0:
            print(f"FAIL {location}: exit code {rc}", file=sys.stderr)
            print(actual, file=sys.stderr)
            failures += 1
            continue
        if output_block is None:
            print(f"OK   {location} (no output block to diff)")
            continue
        expected = output_block.body
        if _matches_expected(expected, actual):
            print(f"OK   {location}")
            continue
        if regenerate:
            _rewrite_output_block(output_block, actual)
            try:
                out_rel = output_block.path.relative_to(REPO_ROOT)
            except ValueError:
                out_rel = output_block.path
            print(f"WROTE {out_rel}:{output_block.body_start}")
            continue
        print(f"DIFF {location}", file=sys.stderr)
        print(_format_diff(expected, actual), file=sys.stderr)
        failures += 1
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "paths",
        nargs="*",
        default=[str(REPO_ROOT / "docs"), str(REPO_ROOT / "README.md")],
        help="Files or directories to scan (default: docs/ and README.md).",
    )
    parser.add_argument(
        "--include-network",
        action="store_true",
        help="Also run blocks tagged smoke-check-network.",
    )
    parser.add_argument(
        "--regenerate",
        action="store_true",
        help="Rewrite the smoke-check-output blocks with the actual current "
        "output. Use locally after an intentional output change.",
    )
    args = parser.parse_args()
    roots = [Path(p) for p in args.paths]
    blocks = collect_blocks(roots)
    failures = check(
        blocks, include_network=args.include_network, regenerate=args.regenerate
    )
    if failures:
        print(f"\n{failures} smoke-check failure(s)", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
