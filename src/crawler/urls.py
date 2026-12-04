from urllib.parse import parse_qsl, quote, unquote_to_bytes, urlencode, urlsplit, urlunsplit

DEFAULT_PORTS = {"http": 80, "https": 443}
PATH_SAFE = "/:@!$&'()*+,;=-._~"


def normalize(url: str, query_params: list[str] | None = None) -> str:
    """One spelling per page; `query_params` None keeps every parameter, a list keeps only those."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    netloc = host if parts.port in (None, DEFAULT_PORTS.get(scheme)) else f"{host}:{parts.port}"
    path = quote(unquote_to_bytes(parts.path or "/"), safe=PATH_SAFE)
    params = parse_qsl(parts.query, keep_blank_values=True)
    if query_params is not None:
        params = [(name, value) for name, value in params if name in query_params]
    return urlunsplit((scheme, netloc, path, urlencode(sorted(params), quote_via=quote), ""))


def slash_twin(url: str) -> str:
    parts = urlsplit(url)
    if parts.path == "/":
        return url
    path = parts.path[:-1] if parts.path.endswith("/") else f"{parts.path}/"
    return urlunsplit(parts._replace(path=path))
