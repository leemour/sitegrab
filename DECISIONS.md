# Decisions

## 2026-12-02 · Base

sitegrab started from a FastAPI starter project: logging, middleware, the app database, CI and compose stay;
its example endpoints and models were dropped.

## 2026-12-02 · Own crawl loop (httpx + Playwright + trafilatura), not Crawl4AI

Crawl4AI 0.9.6 (Python 3.14 wheels install fine; 98 packages, 731 MB venv incl. litellm) can resume:
`BFSDeepCrawlStrategy(resume_state=..., on_state_change=...)`
([docs, section 10 "Crash Recovery"](https://docs.crawl4ai.com/core/deep-crawling/)). It does not let us own
retries or blocks, which is the point of sitegrab. Probe on a local test server, HTTP strategy:

```
run1: [('/', True, 200), ('/a', True, 200), ('/flaky', False, None), ('/blocked', True, 200), ('/a/child', True, 200)]
visited: ['/a', '/a/child', '/blocked', '/flaky']   pending: []
run2 (resume from last state): []    hits: /flaky fetched once in total
```

- Verified by the run: a URL that fails once (`/flaky`: 500, then 200) lands in `visited` and is never retried,
  not even on resume.
  The docs' recovery section says nothing about failed URLs.
- Verified by the run: a 200 page reading "Access denied: your IP is blocked" counts as success.
- Read in the source, not run: there is no content-based block check we can configure, no `ip_blocked` status
  and no site-wide pause; `RateLimiter` backs off only on HTTP status codes, default 429/503
  (`crawl4ai/async_dispatcher.py:39`), in memory.
- Read in the source, not run: the state is one JSON dict (visited, pending, depths, counter), emitted only
  after a successful URL (`crawl4ai/deep_crawling/bfs_strategy.py:285-294`). In batch mode the whole level is
  fetched first (`bfs_strategy.py:272`), so a kill mid-level likely refetches that level. It cannot be the
  per-URL status table sitegrab needs.
- Verified by the run: its own anti-bot heuristic marked a 92-byte local page as "Blocked by anti-bot
  protection" (`crawl4ai/antibot_detector.py:274`).

Source paths are inside the crawl4ai 0.9.6 wheel.
- Verified by the run: on the open site (python-httpx.org, no robots.txt, 5 pages, 1 request at a time,
  1-2 s delay) it worked; `/` came back twice in the result list.

So Crawl4AI would only be a heavy fetcher under our own queue. We own the loop: httpx first, Playwright (the
installed Chrome, `channel="chrome"`) when the text is empty, trafilatura for text and Markdown, the queue in
SQLite (`<data home>/<site>/crawl.db`).

## 2026-12-02 · Crawl behaviour (judgment calls, not owner rulings)

- One request at a time, `limits.delay` seconds apart. Retry pause = `backoff * 2^(attempt-1)`, up to
  `max_attempts`, then `failed`.
- State is per host, not per site (a help center can span two hosts, of which only one refuses our IP).
- An empty page is retried for itself. A host pauses for `limits.cooldown` only after `block.pause_after`
  (default 3) empty, blocked or refused pages in a row, or at once when the same block page (same hash of
  title and page text) comes back. The pause is stored per host and survives a restart. A page with no text
  but with links to follow is a hub: saved, links queued, reason "no text, links only".
- The browser fallback is skipped while a host has a run of bad pages: it would add load to an overloaded host.
- Block markers (IP phrases, phrases, titles) are searched in the whole page, not only the content selector.
- An IP block (`block.ip_phrases`) marks the URL `ip_blocked` and skips that host for the rest of the run and
  later runs; other hosts go on. `--requeue ip_blocked` brings the host back after the route changes.
- A bare 401/403 page is `refused`: no retry, counted toward the host's run of bad pages, `--requeue refused`.
- robots.txt is fetched through the same client (so through the proxy).
  - Unreachable (network error or 5xx): disallow for now, the page is retried like an error
    (RFC 9309 section 2.3.1.4).
  - 401/403 (corrected): **not** an opt-out. RFC 9309 section 2.3.1.3 treats 4xx as "unavailable"; a 401/403
    from a site that serves pages is the server refusing us. Its pages become `refused`, not fetched, and
    `--requeue refused` retries them. Earlier this meant "disallow all".
  - 404 and other 4xx allow all. `--ignore-robots` turns robots.txt off.
- `sitegrab crawl` exits 1 when any page ends `failed`, `refused` or `ip_blocked`. `skipped` (robots
  disallow, not HTML, redirect outside the follow rules) is not a problem.
- A page's links are queued before the page is marked done, so a kill in between refetches the page rather
  than losing its links.
- The crawl database runs in SQLite WAL mode: the progress reporter reads while the crawl writes.
- A redirect saves the page under the requested URL; the target URL is recorded as the same page and not
  fetched again. A target outside the follow rules makes the page `skipped`.

## 2026-12-02 · SSH tunnel

- `[tunnel]` in the site file opens `ssh -N -D 127.0.0.1:<socks_port> -p <ssh_port>` with
  `ExitOnForwardFailure=yes`, `ServerAliveInterval=30` and `BatchMode=yes` (no password prompt hidden behind
  the crawl). The run waits up to `connect_wait` s for the port, fails
  if ssh exits, and stops ssh on exit. `--direct` ignores the tunnel.
- A port that is already listening is refused before ssh starts: the readiness check would pass on it.
- httpx uses `socks5h://` so names resolve on the server; Chromium gets `socks5://`, which already does.
- `proxy` and `[tunnel]` together are a config error.
- Tested with a fake `ssh` that is a tiny SOCKS5 server (`tests/support/fake_ssh.py`); no sshd runs on this
  machine, and agents do not ssh to a real server. Never verified against real ssh.

## 2026-12-02 · Rules for a help center whose pages discuss blocks

The rules below came from porting an earlier script for a scripted help center spread over two hosts.

- Block markers can be matched against the **title only** (`block.ip_titles`, `block.titles`): many of its
  articles mention IP problems and captchas in their text. All block markers ignore case.
- `block.min_text` treats a page with less text than that as a block page.
- `block.hub = "content"`: a page with no text is a hub only if links that match the follow rules remain
  inside the content after strip. Turning hubs off instead (first try) rejected link-list pages, and would
  have lost the links behind them. Links that stay inside `<main>` can be breadcrumbs, so an overloaded page
  with breadcrumbs would still pass as a hub; such a site file also strips `[class*='breadcrumbs']`. Not
  checked on a real overloaded page.
- Topics can match title and text (`text` regex) as well as the URL path.
- One request at a time. Concurrency is not built.

## 2026-12-02 · Runs from any folder

- Output defaults to `$SITEGRAB_HOME/data` (home `~/.sitegrab`), not `./data`: the installed CLI runs from
  unrelated folders. A relative
  `data_dir` in a site file is read from the site file's folder.
- Settings read only `SITEGRAB_`-prefixed environment variables and no `.env`, so a stray `.env` or
  `DATABASE_URL` in the caller's folder cannot redirect the app database.
- A site name resolves to `$SITEGRAB_HOME/sites/<name>.toml`, then to the repo's `sites/`. Private site
  files stay in the home and out of the repo.

## 2026-12-04 · One home folder instead of XDG config and data folders

- Site files, output and private notes live in one folder outside git, `$SITEGRAB_HOME` (default
  `~/.sitegrab`): `sites/`, `data/`, anything else the user keeps next to them. Copying that folder reproduces
  a setup on another machine; two XDG folders had to be found and copied separately.
