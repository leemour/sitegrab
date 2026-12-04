from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt

from src.viewer.sites import SavedSite

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
# Raw HTML in crawled Markdown is shown as text, never run.
markdown = MarkdownIt("commonmark", {"html": False}).enable("table")


def _site(request: Request, name: str) -> SavedSite:
    site = SavedSite.find(request.app.state.data_dir, name)
    if site is None:
        raise HTTPException(status_code=404, detail="No such site")
    return site


@router.get("/", response_class=HTMLResponse)
def sites(request: Request) -> HTMLResponse:
    summaries = [site.summary() for site in SavedSite.all(request.app.state.data_dir)]
    return templates.TemplateResponse(request, "sites.html", {"sites": summaries})


@router.get("/sites/{name}", response_class=HTMLResponse)
def site_pages(request: Request, name: str, q: str = "", status: str = "", topic: str = "") -> HTMLResponse:
    site = _site(request, name)
    context = {
        "site": site.summary(),
        "rows": site.rows(status=status, topic=topic, query=q),
        "topics": site.topics(),
        "q": q,
        "status": status,
        "topic": topic,
    }
    return templates.TemplateResponse(request, "site.html", context)


@router.get("/sites/{name}/problems", response_class=HTMLResponse)
def problems(request: Request, name: str) -> HTMLResponse:
    site = _site(request, name)
    context = {"site": site.summary(), "rows": site.rows(problems=True)}
    return templates.TemplateResponse(request, "problems.html", context)


@router.get("/sites/{name}/pages/{slug}", response_class=HTMLResponse)
def read_page(request: Request, name: str, slug: str) -> HTMLResponse:
    found = _site(request, name).markdown(slug)
    if found is None:
        raise HTTPException(status_code=404, detail="No such page")
    row, text = found
    context = {"site_name": name, "row": row, "body": markdown.render(text)}
    return templates.TemplateResponse(request, "page.html", context)
