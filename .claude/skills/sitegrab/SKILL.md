---
name: sitegrab
description: Read documentation sites that sitegrab saved to disk (help centers, docs) and cite them; run the sitegrab viewer. Use when a task needs facts from a saved site, or to open the saved pages in a browser. Also states which sites an agent must never crawl.
---

# Reading sites saved by sitegrab

Saved sites live in the data home: `$SITEGRAB_DATA_DIR`, else `${XDG_DATA_HOME:-~/.local/share}/sitegrab/`.
Each site is a folder `<site>/` with:

- `INDEX.md`: every saved page, grouped by topic, with its title, file and original URL. Read it first.
- `pages/<slug>.md`: one page as Markdown. The front matter has `url`, `title`, `fetched_at` and `topic`.
- `pages/<slug>.html`: the page as fetched, only for checking what the Markdown lost.
- `status.csv` and `crawl.db`: what was not saved, and why.

## Find and cite

1. Search the Markdown, not the HTML: `grep -ril "<word>" ~/.local/share/sitegrab/<site>/pages --include='*.md'`
2. Read the matching files.
3. Cite the `url` from the front matter, never the local path. Give `fetched_at` when the date matters: the
   page may have changed since.
4. If the answer is not in the saved pages, say so. Do not fetch the site to fill the gap (see the rule below).

## Viewer

```sh
sitegrab serve --port 8000
```

It binds 127.0.0.1 and shows sites, search, status and topic filters, a page reader and a problems list.
Pick a free port (`ss -ltnp`), and stop it by its PID when done.

## Hard rule: opted-out sites

Sites that opt out of AI crawlers are crawled only by the owner running `sitegrab crawl` himself. An agent never
runs `sitegrab crawl` against them, never a dry run, and never fetches any of their URLs by any route (sitegrab,
curl, a browser, a fetch tool). Never fetch a site, not even its robots.txt, to find out whether it opts out:
every site file in `~/.config/sitegrab/sites/` is owner-only, and for any other site, ask. Reading the files
already on disk and `sitegrab import` from a local folder are fine.

If the saved copy is missing pages, tell the owner which ones and give him the command to run himself:
`sitegrab crawl <site>`.
