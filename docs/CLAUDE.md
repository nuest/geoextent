# Documentation guidance

<!-- Moved from the root CLAUDE.md, 2026-12-07 (Claude Code doctor cleanup) -->

## Changelog Entry Style

``docs/source/changelog.rst`` is a release-notes artifact for end users, not
a design log. Keep entries short and intelligible to someone who has never
read the code.

**Aim for one sentence** announcing the change. Add a second only when the
user needs a workaround, a migration step, or a non-obvious "why".

**Do not include:**

- Internal symbols: private helpers (``signed_iso_format``,
  ``setuptools_scm.get_version``), private flags (``_internal=True``),
  module-internal function names (``handle_text.get_convex_hull``),
  call-graph mechanics ("propagated down to per-resource extractions").
- Implementation mechanics that will rot with the next refactor: byte
  sizes ("~325 KB → ~2.5 KB"), thresholds copied from upstream libraries
  ("150 KB MAX_URL_LEN"), third-party-library internals (``curl_cffi`` TLS
  impersonation, ``appimagetool`` zstd compression).
- Research notes, commentary, or rationale that belongs in commit messages
  or design docs ("research shows ``en_core_web_sm`` labels ``Holocene``
  as ``ORG``…").
- Multi-paragraph contracts. Link to the relevant how-to or reference
  page under ``docs/source/`` instead (assume docs are kept in step with
  the code on each release). **Never link the changelog to CLAUDE.md** —
  CLAUDE.md is internal contributor guidance and is not part of the
  user-facing documentation surface.

**Do include:**

- The user-visible behaviour change in plain language.
- New CLI flags, public API parameters, and their defaults.
- Migration steps for breaking changes.
- A short "why" only when the user would otherwise be surprised (e.g.
  default service swap because the old default required an env var).
- ``:issue:`N``` / ``:pr:`N``` cross-references.

If a bug fix only makes sense by exposing internals, either rewrite it
from the user's perspective ("Fix crash when ``--convex-hull`` is combined
with text-only inputs") or drop the entry — purely-internal bugs that no
user could have observed belong in the git log, not the changelog.

## Documentation Code Snippets (Smoke-Check)

Hand-written output blocks in the docs drift silently. The
`scripts/check_docs_examples.py` smoke-check script extracts tagged code
chunks, runs them, and diffs the result against the immediately following
expected-output block. Tag every new doc snippet you add so future code
changes break the doc build (or CI) instead of producing stale outputs.

**Tagging RST** — add the `:class:` option to a `code-block` directive:

```
.. code-block:: python
   :class: smoke-check

   from geoextent.lib import extent
   r = extent.from_file("tests/testdata/csv/wf.csv", bbox=True)
   print(r["envelope"])

.. code-block:: text
   :class: smoke-check-output

   [51.94881477206191, 7.6016807556152335, 51.974624029877454, 7.647256851196289]
```

**Tagging Markdown** — append the class to the fence info string:

````
```python smoke-check
print(2 + 2)
```

```text smoke-check-output
4
```
````

**Network-dependent examples** — use `smoke-check-network` instead of
`smoke-check` for snippets that need internet (remote DOIs, providers).
These are skipped by default in CI; run them locally with
`--include-network`.

**Masking environment-dependent values** — the literal token `<...>`
inside an expected-output block matches any non-empty run of non-quote,
non-newline characters. Use it to keep the rest of the diff sharp when a
field is non-deterministic across environments: `geoextent_extraction.version`
(setuptools-scm derives a dev-tag in CI), `statistics.total_size` (locale-
dependent formatting), absolute file paths, etc. Example:

```
.. code-block:: text
   :class: smoke-check-output

   {"version": "<...>", "envelope": [51.94, 7.60, 51.97, 7.65]}
```

Use sparingly — every wildcard is a piece of the output the check no
longer guards.

**When to tag (default: tag everything)**:

- Any new `.. code-block:: python`, `.. code-block:: bash`, `.. code-block:: shell`,
  or `.. code-block:: console` in `docs/` or `README.md`.
- Any new fenced Python / bash block in `README.md` or other Markdown.
- Exception: blocks that intentionally show wrong-way usage, fragments
  with placeholder identifiers (`<dataset_id>`), or pseudocode — leave
  those untagged. Add a comment if it's not obvious why.

**Relationship to `jupyter-execute`**: the `cli.rst`, `api.rst`, and
`supportedformats/index_supportedformats.rst` howtos use
`.. jupyter-execute::` directives, which run the code at doc-build time
and embed the actual output. That gives stronger drift protection than
the smoke-check (Sphinx fails the build on any error or output change).
Prefer `jupyter-execute` for Python-API examples; use `smoke-check` for
shell/CLI invocations and for examples in files that are not part of the
Sphinx doc build (README.md).

**Workflow**:

```bash
# Run all non-network examples (CI does this):
.venv/bin/python scripts/check_docs_examples.py

# Run including remote-provider examples:
.venv/bin/python scripts/check_docs_examples.py --include-network

# Rewrite expected-output blocks in place after an intentional change:
.venv/bin/python scripts/check_docs_examples.py --regenerate
```

The script returns 0 on full agreement and 1 on any diff or execution
failure. CI runs it as part of the `pythonpackage` workflow (without
`--include-network`).
