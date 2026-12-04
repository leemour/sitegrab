import re
import tomllib
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, model_validator

from src.core.config import data_home


class Content(BaseModel):
    selector: str | list[str] | None = None
    strip: list[str] = Field(default_factory=list)


class Block(BaseModel):
    empty_text: bool = True
    statuses: list[int] = Field(default_factory=lambda: [429, 503])
    titles: list[str] = Field(default_factory=list)
    phrases: list[str] = Field(default_factory=list)
    ip_phrases: list[str] = Field(default_factory=list)
    # Title-only markers for sites whose articles discuss the same words, e.g. help pages about IP problems.
    ip_titles: list[str] = Field(default_factory=list)
    pause_after: int = 3
    min_text: int = 1
    # A page with no text but followable links is saved as a hub. "content" counts only links left in the
    # content after strip, so navigation that matches the follow rules does not make an overloaded page a hub.
    hub: Literal["page", "content"] = "page"


class Limits(BaseModel):
    delay: float = 1.0
    timeout: float = 30.0
    render_wait: float = 5.0
    max_attempts: int = 4
    backoff: float = 30.0
    cooldown: float = 300.0
    progress_every: float = 10.0


class TunnelConfig(BaseModel):
    ssh_host: str
    ssh_port: int = 22
    socks_port: int = 18080
    connect_wait: float = 10.0


class Topic(BaseModel):
    name: str
    pattern: str | None = None
    text: str | None = None

    @model_validator(mode="after")
    def matches_something(self) -> Topic:
        if not (self.pattern or self.text):
            raise ValueError(f"topic {self.name!r} needs a pattern (URL path) or text (title and text)")
        return self


class SiteConfig(BaseModel):
    name: str
    start_urls: list[str]
    follow: dict[str, list[str]] = Field(default_factory=dict)
    exclude: list[str] = Field(default_factory=list)
    query_params: list[str] | None = None
    max_depth: int = 3
    max_pages: int = 1000
    content: Content = Field(default_factory=Content)
    block: Block = Field(default_factory=Block)
    limits: Limits = Field(default_factory=Limits)
    topics: list[Topic] = Field(default_factory=list)
    browser: Literal["auto", "never", "always"] = "auto"
    proxy: str | None = None
    tunnel: TunnelConfig | None = None
    user_agent: str = "sitegrab/0.1"
    data_dir: Path = Field(default_factory=data_home)

    @model_validator(mode="after")
    def one_route(self) -> SiteConfig:
        if self.proxy and self.tunnel:
            raise ValueError("set either proxy or [tunnel], not both")
        return self

    @classmethod
    def load(cls, path: Path) -> SiteConfig:
        raw = tomllib.loads(path.read_text())
        if "data_dir" in raw:
            raw["data_dir"] = path.parent / Path(raw["data_dir"]).expanduser()
        return cls.model_validate(raw)

    @property
    def output_dir(self) -> Path:
        return self.data_dir / self.name

    def follows(self, url: str) -> bool:
        parts = urlsplit(url)
        follow = self.follow or {urlsplit(start).netloc: ["^/"] for start in self.start_urls}
        patterns = follow.get(parts.netloc)
        if patterns is None:
            return False
        # "/a/" is the same page as "/a" elsewhere in sitegrab, so a rule written for one matches both.
        query = f"?{parts.query}" if parts.query else ""
        paths = {f"{parts.path or '/'}{query}", f"{parts.path.rstrip('/') or '/'}{query}"}
        if any(re.search(pattern, path) for pattern in self.exclude for path in paths):
            return False
        return any(re.search(pattern, path) for pattern in patterns for path in paths)

    def topic_for(self, url: str, title: str = "", text: str = "") -> str | None:
        path = urlsplit(url).path or "/"
        for topic in self.topics:
            if topic.pattern and re.search(topic.pattern, path):
                return topic.name
            if topic.text and re.search(topic.text, f"{title}\n{text}"):
                return topic.name
        return None
