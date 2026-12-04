# sitegrab: working rules

Start with [README.md](README.md) and [DECISIONS.md](DECISIONS.md).

- **An agent never crawls a site that opts out of AI crawlers**, by any route: `sitegrab crawl`, curl, a
  browser, a fetch tool. Never fetch a site (not even its robots.txt) to find out whether it opts out. Every site
  file in `~/.config/sitegrab/sites/` is owner-only; when unsure about any other site, ask. Agents test against
  the local test site in `tests/` and against `sites/httpx-docs.toml` with a tiny `--max-pages`.
- Private site files live in `~/.config/sitegrab/sites/`, never in this repo.
- Gates before every commit: `task check` (ruff, format, mypy, pytest with the 80% coverage floor).
- Unused infrastructure stays: CI services, auth, compose.
- Python package stays `src`; the CLI is `src/cli.py`, the console script is `sitegrab`.
- Comments only say why.
- Backlog → `BACKLOG.md`, decisions → `DECISIONS.md`, things to delete → `CLEANUP.md`.
