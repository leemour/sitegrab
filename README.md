# sitegrab

sitegrab downloads the part of a site you need (a help center, a documentation site) so that a person can read
it as HTML and an agent can read it as Markdown. A crawl survives interruptions, blocks and retries: rerun the
same command and it continues where it stopped. A small FastAPI viewer serves what was saved.

- One request at a time, with a delay you set, and back-off on errors and block pages.
- robots.txt is respected by default.
- httpx first; a real browser (Playwright, the installed Chrome) when a page is built by scripts.
- Optional SSH SOCKS tunnel per site, so the requests leave from a server of yours.

## Install

Requires Python 3.14 and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/leemour/sitegrab.git
uv tool install --editable ./sitegrab --python 3.14
sitegrab --help
```

For pages that need a browser, sitegrab drives the installed Google Chrome (`channel="chrome"`).

## Crawl

```sh
sitegrab crawl httpx-docs                 # rerun the same command to resume
sitegrab crawl ./my-site.toml --max-pages 20
```

The argument is a path to a site file, or a name. A name is looked up as `<name>.toml` in
`~/.sitegrab/sites/`, then in this repo's [sites/](sites/) folder. Keep your own site files there.

Options:

- `--requeue ip_blocked` (or `refused`, `failed`) puts pages with that status back in the queue.
- `--max-pages N` overrides the page cap of the site file.
- `--data-dir DIR` overrides where output goes.
- `--direct` ignores the site's tunnel.
- `--ignore-robots` skips robots.txt. Use it only on sites you own or have permission to crawl.

The command exits 1 when pages end `failed`, `refused` or `ip_blocked`.

## Site file

A TOML file per site. [sites/httpx-docs.toml](sites/httpx-docs.toml) is a working example; every key is in
[src/crawler/config.py](src/crawler/config.py).

```toml
name = "httpx-docs"                        # output folder name
start_urls = ["https://www.python-httpx.org/"]
max_depth = 2
max_pages = 15
browser = "never"                          # auto | never | always

[follow]                                   # host -> path regexes to follow
"www.python-httpx.org" = ["^/"]

[content]
selector = "article"                       # or a list, first match wins
strip = [".headerlink"]                    # removed before extraction

[block]                                    # what a block page looks like
titles = ["Just a moment"]
phrases = []
ip_phrases = []                            # marks the URL ip_blocked and skips the host

[limits]
delay = 1.5
max_attempts = 4
backoff = 30
cooldown = 300

[[topics]]                                 # tag pages by URL path or by title and text
name = "api"
pattern = "^/api/"
```

## Tunnel

To send requests from a server, add a tunnel to the site file. sitegrab runs
`ssh -N -D 127.0.0.1:<socks_port> -p <ssh_port> <ssh_host>` (key login only, `BatchMode=yes`), waits for the
port, crawls through it and closes it on exit:

```toml
[tunnel]
ssh_host = "user@example.com"
ssh_port = 22
socks_port = 18080
```

`proxy = "socks5h://..."` sets a proxy directly instead; `proxy` and `[tunnel]` together are an error.

## Output

Everything private lives in one folder outside git, the home: `~/.sitegrab/`, or `$SITEGRAB_HOME` when set.
`sites/` holds your site files, `data/` the output. Copy the folder to reproduce a setup elsewhere. A `data_dir` in the site file overrides it; a relative one is read from the site file's folder.

Each site gets `~/.sitegrab/data/<name>/`:

- `crawl.db`: the queue, one row per URL with status, attempts, next attempt time and reason.
- `pages/<slug>.html` (as fetched) and `pages/<slug>.md` (front matter `url`, `title`, `fetched_at`, `topic`).
- `INDEX.md`: saved pages grouped by topic.
- `status.csv`: `url,status,detail,time`, one row per URL; its path is printed at start.

### Statuses

| Status | Meaning |
|---|---|
| `pending` | waiting, or waiting for its next attempt |
| `in_progress` | being fetched; a killed run leaves it here and the next run takes it again |
| `done` | saved |
| `skipped` | robots.txt disallows it, not HTML, or redirected outside the follow rules |
| `failed` | errors or block pages until `max_attempts` ran out |
| `refused` | 401/403: the server refuses this client |
| `ip_blocked` | an IP block page; the host is skipped until `--requeue ip_blocked` |

## Read

```sh
sitegrab serve            # http://127.0.0.1:8000/  (--port, --host, --data-dir)
```

The viewer lists the saved sites with status counts, searches a site's pages by title and text, filters by
status and topic, renders a page from its Markdown with a link to the original, and lists every URL that was
not saved, with the reason.

An agent reads the files directly: `INDEX.md` first, then `pages/*.md`; `grep -ril <word> <site>/pages` to
search, and the `url` in the front matter to cite.
[.claude/skills/sitegrab/SKILL.md](.claude/skills/sitegrab/SKILL.md) says the same for Claude.

## Import

```sh
sitegrab import <site> <folder>
```

Adopts pages saved by another tool: each `<name>.html` with its `url` from the front matter of `<name>.md`.
The site's rules judge each page; accepted pages are stored as done, with Markdown extracted again, so the next
crawl fetches only what is missing. The folder is only read, and the command is safe to rerun. It prints
`done`, `duplicate`, `rejected`, `no_url` and `outside_rules`.

## Develop

```sh
uv sync --extra test
task check   # ruff, ruff format --check, mypy, pytest (coverage floor 80%)
```

Decisions: [DECISIONS.md](DECISIONS.md) · Backlog: [BACKLOG.md](BACKLOG.md)

## License

[MIT](LICENSE)
