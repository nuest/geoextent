# Journal providers

<!-- Moved from the root CLAUDE.md, 2026-12-07 (Claude Code doctor cleanup) -->

## Local Demo Servers (Journals)

When working on the ``journals/`` content providers (OJS / Janeway), use the
local dev servers:

- **OJS demo** (`gmdj` journal, ojsGeo plugin enabled):
  `http://localhost:8330/index.php/gmdj/`. Article view path:
  `/article/view/{N}` (e.g. `http://localhost:8330/index.php/gmdj/article/view/44`).
- **Janeway demo** (`dqj` journal, janeway_geometadata plugin enabled):
  `http://localhost:8000/dqj/`. Article view path: `/article/id/{N}/`
  (e.g. `http://localhost:8000/dqj/article/id/251/`). Article IDs drift as
  the dev DB is reset — list current ones via `curl /dqj/articles/`.
- Public OJS demo: `https://service.tib.eu/komet/ojs330/index.php/gmdj/` was shut down
  (2026); tests and docs use Wayback Machine snapshots instead, e.g.
  `https://web.archive.org/web/20261030104647id_/https://service.tib.eu/komet/ojs330/index.php/gmdj/article/view/39`
  (the `id_` suffix serves the original HTML without the Wayback toolbar).

The `WebFetch` tool auto-upgrades HTTP → HTTPS and will fail on localhost;
use `curl` via Bash for the demo servers.
