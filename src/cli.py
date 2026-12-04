import asyncio
import re
from collections.abc import Iterator
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

import typer

from src.core.config import config_home, data_home
from src.crawler.config import SiteConfig
from src.crawler.crawler import Crawler, SavedPage, summarize
from src.crawler.store import PROBLEMS, Status
from src.crawler.tunnel import Tunnel

app = typer.Typer(no_args_is_help=True, add_completion=False)

REPO_SITES = Path(__file__).resolve().parents[1] / "sites"
SITE_HELP = "Site file path, or a name looked up as <name>.toml in ~/.config/sitegrab/sites, then in sites/"


def site_folders() -> list[Path]:
    return [config_home() / "sites", REPO_SITES]


def find_site(site: str) -> Path:
    path = Path(site).expanduser()
    if path.is_file():
        return path
    candidates = [folder / f"{site}.toml" for folder in site_folders()]
    found = next((candidate for candidate in candidates if candidate.is_file()), None)
    if found is None:
        looked = ", ".join(str(place) for place in [path, *candidates])
        raise typer.BadParameter(f"no site file; looked in: {looked}", param_hint="SITE")
    return found


def load_site(site: str, data_dir: Path | None) -> SiteConfig:
    config = SiteConfig.load(find_site(site))
    if data_dir is not None:
        config.data_dir = data_dir
    return config


@app.command()
def crawl(
    site: str = typer.Argument(..., help=SITE_HELP),
    ignore_robots: bool = typer.Option(False, "--ignore-robots", help="Skip robots.txt (owner's call only)"),
    requeue: list[Status] = typer.Option([], help="Put pages with this status back in the queue"),
    data_dir: Path | None = typer.Option(None, help="Override data_dir from the site file"),
    direct: bool = typer.Option(False, "--direct", help="Ignore [tunnel]; requests leave from this machine"),
    max_pages: int | None = typer.Option(None, help="Override max_pages from the site file"),
) -> None:
    """Crawl the site described by a TOML file; rerun to resume."""
    config = load_site(site, data_dir)
    if max_pages is not None:
        config.max_pages = max_pages
    with ExitStack() as stack:
        if config.tunnel and not direct:
            config.proxy = stack.enter_context(Tunnel(config.tunnel, config.output_dir / "tunnel.pid")).proxy
            typer.echo(f"tunnel: {config.tunnel.ssh_host} on {config.proxy}")
        elif config.tunnel:
            typer.echo("direct: no tunnel, requests leave from this machine")
        crawler = Crawler(config, respect_robots=not ignore_robots, requeue=requeue, echo=typer.echo)
        counts = asyncio.run(crawler.run())
    typer.echo(summarize(counts))
    if any(counts.get(status, 0) for status in PROBLEMS):
        raise typer.Exit(1)


@app.command("import")
def import_pages(
    site: str = typer.Argument(..., help=SITE_HELP),
    source: Path = typer.Argument(
        ..., exists=True, file_okay=False, help="Folder of <name>.html + <name>.md"
    ),
    data_dir: Path | None = typer.Option(None, help="Override data_dir from the site file"),
) -> None:
    """Adopt pages saved by another tool (url in the .md front matter); reads the folder, never changes it."""
    config = load_site(site, data_dir)
    crawler = Crawler(config, echo=typer.echo)
    counts = asyncio.run(crawler.import_saved(saved_pages(source)))
    typer.echo(summarize(dict(counts)))


def saved_pages(source: Path) -> Iterator[SavedPage]:
    for html in sorted(source.glob("*.html")):
        markdown = html.with_suffix(".md")
        url = None
        if markdown.exists():
            match = re.search(r"^url: *(\S+)", markdown.read_text(encoding="utf-8"), re.MULTILINE)
            url = match.group(1).strip("\"'") if match else None
        fetched_at = datetime.fromtimestamp(html.stat().st_mtime)
        yield SavedPage(url=url, html=html.read_bytes(), fetched_at=fetched_at)


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Address to bind; the default keeps it on this machine"),
    port: int = 8000,
    data_dir: Path | None = typer.Option(
        None, help="Folder with <site>/ folders; default SITEGRAB_DATA_DIR or ~/.local/share/sitegrab"
    ),
) -> None:
    """Serve saved pages for reading."""
    import uvicorn
    from main import app as web

    data_dir = data_dir or data_home()
    web.state.data_dir = data_dir
    log_config = uvicorn.config.LOGGING_CONFIG
    # Request logging middleware already logs each request.
    log_config["loggers"]["uvicorn.access"]["handlers"] = []
    log_config["loggers"]["uvicorn.access"]["propagate"] = False
    typer.echo(f"viewer: http://{host}:{port}/ reading {data_dir.resolve()}")
    uvicorn.run(web, host=host, port=port, log_config=log_config, access_log=False)


if __name__ == "__main__":
    app()
