import copy
import hashlib
import re
import warnings
from functools import cached_property
from urllib.parse import urldefrag, urljoin

import lxml.html
import markdownify
from lxml.etree import ParserError

from src.crawler.config import Content

# trafilatura pulls in urllib3's SOCKS module for a downloader sitegrab never uses; its warning is noise.
warnings.filterwarnings("ignore", message="SOCKS support in urllib3")
import trafilatura  # noqa: E402

BLOCK_TAGS = ("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr", "section", "article", "table")


class Document:
    def __init__(self, url: str, raw: bytes, content: Content, charset: str | None = None) -> None:
        self.url = url
        self.raw = raw
        self.content = content
        self.charset = charset

    @cached_property
    def tree(self) -> lxml.html.HtmlElement | None:
        # Bytes, not text: lets libxml2 read the meta charset and accept an XML declaration.
        parser = lxml.html.HTMLParser(encoding=self.charset) if self.charset else None
        try:
            return lxml.html.document_fromstring(self.raw, parser=parser)
        except ParserError, ValueError, LookupError:
            return None

    @cached_property
    def title(self) -> str:
        if self.tree is None:
            return ""
        return (self.tree.findtext(".//title") or "").strip()

    @cached_property
    def page_text(self) -> str:
        if self.tree is None:
            return ""
        body = copy.deepcopy(self.tree)
        for node in body.xpath("//head|//script|//style|//noscript"):
            node.drop_tree()
        return " ".join(body.text_content().split())

    @cached_property
    def page_hash(self) -> str:
        return hashlib.sha256(f"{self.title}\n{self.page_text}".encode()).hexdigest()

    @cached_property
    def content_html(self) -> str:
        if self.tree is None:
            return ""
        node = self.tree
        if self.content.selector:
            selectors = (
                [self.content.selector] if isinstance(self.content.selector, str) else self.content.selector
            )
            nodes: list[lxml.html.HtmlElement] = next(
                (found for selector in selectors if (found := self.tree.cssselect(selector))), []
            )
            if not nodes:
                return ""
            node = nodes[0]
        if node is self.tree and not self.content.strip:
            return lxml.html.tostring(node, encoding="unicode")
        # Stripping mutates the tree; links must still come from the whole page.
        node = copy.deepcopy(node)
        for selector in self.content.strip:
            for junk in node.cssselect(selector):
                junk.drop_tree()
        return lxml.html.tostring(node, encoding="unicode")

    @cached_property
    def text(self) -> str:
        if not self.content_html.strip():
            return ""
        extracted = trafilatura.extract(self._extractable, favor_recall=bool(self.content.selector))
        if extracted:
            return extracted.strip()
        # trafilatura gives up on very short pages that still carry real text.
        return self._plain_text()

    @cached_property
    def _extractable(self) -> str:
        # trafilatura finds nothing in a bare <main> fragment; it needs a document around it.
        if self.content_html.lstrip().startswith("<html"):
            return self.content_html
        return f"<html><body>{self.content_html}</body></html>"

    def _plain_text(self) -> str:
        fragment = lxml.html.fromstring(self.content_html)
        for node in fragment.xpath("//head|//script|//style|//noscript"):
            node.drop_tree()
        for node in fragment.xpath("//" + "|//".join(BLOCK_TAGS)):
            node.tail = "\n" + (node.tail or "")
        lines = (" ".join(line.split()) for line in fragment.text_content().splitlines())
        return "\n".join(line for line in lines if line)

    @cached_property
    def markdown(self) -> str:
        if not self.content_html.strip():
            return ""
        extracted = trafilatura.extract(
            self._extractable,
            url=self.url,
            output_format="markdown",
            include_links=True,
            include_formatting=True,
            include_tables=True,
            favor_recall=bool(self.content.selector),
        )
        if self.content_links and (not extracted or "](" not in extracted):
            # trafilatura drops link-only lists as navigation, which is all a help center's section page has.
            return self._converted()
        return (extracted or self.text).strip()

    def _converted(self) -> str:
        fragment = lxml.html.fromstring(self.content_html)
        fragment.make_links_absolute(self.url)
        converted = markdownify.markdownify(
            lxml.html.tostring(fragment, encoding="unicode"), heading_style="ATX", bullets="-"
        )
        return re.sub(r"\n{3,}", "\n\n", converted).strip()

    @cached_property
    def text_hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()

    @cached_property
    def links(self) -> list[str]:
        return self._links(self.tree)

    @cached_property
    def content_links(self) -> list[str]:
        return self._links(lxml.html.fromstring(self.content_html) if self.content_html.strip() else None)

    def _links(self, tree: lxml.html.HtmlElement | None) -> list[str]:
        if tree is None:
            return []
        found: dict[str, None] = {}
        for href in tree.xpath(".//a/@href"):
            absolute, _fragment = urldefrag(urljoin(self.url, str(href).strip()))
            if absolute.startswith(("http://", "https://")):
                found[absolute] = None
        return list(found)
