import html
import re
from typing import Optional, Tuple

from .base import HttpClient, LatestEpisode, SourceAdapter, SourceParseError, WorkDescriptor
from .util import html_title


_HOST = "firecross.jp"
_READER_URL = re.compile(
    rf"^https?://(?:www\.)?{_HOST}/reader/([0-9A-Za-z_-]+)(?:/)?(?:\?.*)?$"
)
_EBOOK_SERIES_URL = re.compile(
    rf"^https?://(?:www\.)?{_HOST}/ebook/series/([0-9A-Za-z_-]+)(?:/)?(?:\?.*)?$"
)
_SERIES_URL = re.compile(
    rf"^https?://(?:www\.)?{_HOST}/series/([0-9A-Za-z_-]+)(?:/)?(?:\?.*)?$"
)
_SERIES_URL_IN_HTML = re.compile(
    rf"(?:https?://(?:www\.)?{_HOST})?/series/([0-9A-Za-z_-]+)(?:[/?#\"']|$)"
)
_ANCHOR_TAG_IN_HTML = re.compile(r"<a\b(?P<attrs>[^>]*)>(?P<body>.*?)</a>", re.IGNORECASE | re.DOTALL)
_ANCHOR_HREF = re.compile(r"""href\s*=\s*(["'])(?P<href>.*?)\1""", re.IGNORECASE | re.DOTALL)
_TITLE_SITE_SUFFIX = re.compile(r"\s*\|\s*ファイアCROSS\s*$")
_TITLE_WEB_READ_SUFFIX = re.compile(r"\s*-\s*WEB読み\s*$")
_EPISODE_LIST_CONTAINER = re.compile(
    r"""<div\b[^>]*class\s*=\s*(["'])[^"']*\bebookSeries_episodeList\b[^"']*\1[^>]*>""",
    re.IGNORECASE | re.DOTALL,
)
_SHOP_ITEM_OPEN = re.compile(r"<div\b(?P<attrs>[^>]*\bjs-shop-item\b[^>]*)>", re.IGNORECASE | re.DOTALL)
_SHOP_ITEM_EP_ID = re.compile(r"""\bid\s*=\s*(["'])ep(?P<id>\d+)\1""", re.IGNORECASE)
_SHOP_ITEM_DATA_ID = re.compile(r"""\bdata-id\s*=\s*(["'])(?P<id>\d+)\1""", re.IGNORECASE)
_SHOP_ITEM_NAME = re.compile(
    r"""<span\b[^>]*class\s*=\s*(["'])[^"']*\bshop-item-info-name\b[^"']*\1[^>]*>(?P<name>.*?)</span>""",
    re.IGNORECASE | re.DOTALL,
)
_H1_TAG = re.compile(r"<h1\b[^>]*>(?P<title>.*?)</h1>", re.IGNORECASE | re.DOTALL)
_HTML_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")
_DIV_TAG_IN_HTML = re.compile(r"<div\b[^>]*>|</div\s*>", re.IGNORECASE)


def canonical_firecross_reader_url(reader_id: str) -> str:
    return f"https://{_HOST}/reader/{reader_id}"


def canonical_firecross_series_url(series_id: str) -> str:
    return f"https://{_HOST}/series/{series_id}"


def canonical_firecross_ebook_series_url(series_id: str) -> str:
    return f"https://{_HOST}/ebook/series/{series_id}"


def firecross_latest_ebook_series_url(series_id: str) -> str:
    return f"{canonical_firecross_ebook_series_url(series_id)}?sort=latest"


def parse_firecross_reader_url(seed_url: str) -> Optional[str]:
    match = _READER_URL.match(seed_url)
    if not match:
        return None
    return canonical_firecross_reader_url(match.group(1))


def parse_firecross_ebook_series_url(seed_url: str) -> Optional[str]:
    match = _EBOOK_SERIES_URL.match(seed_url)
    if not match:
        return None
    return canonical_firecross_ebook_series_url(match.group(1))


def parse_firecross_series_url(url: str) -> Optional[str]:
    match = _SERIES_URL.match(url)
    if not match:
        return None
    return canonical_firecross_series_url(match.group(1))


def extract_firecross_series_url(html_text: str) -> Optional[str]:
    if not html_text:
        return None
    normalized = html.unescape(html_text).replace("\\/", "/").replace('\\"', '"')
    match = _SERIES_URL_IN_HTML.search(normalized)
    if not match:
        return None
    return canonical_firecross_series_url(match.group(1))


def extract_firecross_series_id(html_text: str) -> Optional[str]:
    series_url = extract_firecross_series_url(html_text)
    if not series_url:
        return None
    match = _SERIES_URL.match(series_url)
    if not match:
        return None
    return match.group(1)


def extract_firecross_latest_reader_url(html_text: str) -> Optional[str]:
    if not html_text:
        return None
    normalized = html.unescape(html_text).replace("\\/", "/").replace('\\"', '"')
    for match in _ANCHOR_TAG_IN_HTML.finditer(normalized):
        attrs = match.group("attrs") or ""
        body = match.group("body") or ""
        href_match = _ANCHOR_HREF.search(attrs)
        if not href_match:
            continue
        latest_signal = "latest" in attrs.lower() or "最新" in attrs or "最新" in body
        if not latest_signal:
            continue
        parsed = parse_firecross_reader_url(href_match.group("href"))
        if parsed:
            return parsed
    return None


def extract_first_firecross_reader_url(html_text: str) -> Optional[str]:
    if not html_text:
        return None
    normalized = html.unescape(html_text).replace("\\/", "/").replace('\\"', '"')
    for match in _ANCHOR_TAG_IN_HTML.finditer(normalized):
        attrs = match.group("attrs") or ""
        href_match = _ANCHOR_HREF.search(attrs)
        if not href_match:
            continue
        parsed = parse_firecross_reader_url(href_match.group("href"))
        if parsed:
            return parsed
    return None


def _normalize_firecross_text(text: str) -> str:
    stripped = _HTML_TAG.sub("", text)
    return _WHITESPACE.sub(" ", html.unescape(stripped)).strip()


def _firecross_episode_list_inner_html(html_text: str, container_open_end: int) -> str:
    """Return the inner HTML of the episode list container element.

    firecross serves well-formed server-rendered markup, so counting div
    depth is sufficient to find the container end. If the container is
    never closed the page structure cannot be trusted, so an empty string
    is returned and extraction fails noisily instead of reading items
    that belong to later sections.
    """
    depth = 1
    for match in _DIV_TAG_IN_HTML.finditer(html_text, container_open_end):
        if match.group(0).startswith("</"):
            depth -= 1
            if depth == 0:
                return html_text[container_open_end:match.start()]
        else:
            depth += 1
    return ""


def extract_firecross_latest_episode(html_text: str) -> Optional[Tuple[str, str]]:
    """Extract the latest episode id and title from an ebook series page.

    The page must be requested with sort=latest so that the first
    js-shop-item inside the episode list container is the newest episode.
    Episode ids are intentionally read in document order rather than
    numeric order because firecross does not strictly sort by id.
    """
    if not html_text:
        return None
    container_match = _EPISODE_LIST_CONTAINER.search(html_text)
    if not container_match:
        return None
    episode_list_html = _firecross_episode_list_inner_html(html_text, container_match.end())
    item_match = _SHOP_ITEM_OPEN.search(episode_list_html)
    if not item_match:
        return None

    attrs = item_match.group("attrs") or ""
    id_match = _SHOP_ITEM_EP_ID.search(attrs) or _SHOP_ITEM_DATA_ID.search(attrs)
    if not id_match:
        return None
    ebook_id = id_match.group("id")

    next_item = _SHOP_ITEM_OPEN.search(episode_list_html, item_match.end())
    block_end = next_item.start() if next_item else len(episode_list_html)
    block = episode_list_html[item_match.end():block_end]
    name_match = _SHOP_ITEM_NAME.search(block)
    episode_title = _normalize_firecross_text(name_match.group("name")) if name_match else ""
    return ebook_id, episode_title or None


def extract_firecross_series_heading(html_text: str) -> Optional[str]:
    if not html_text:
        return None
    match = _H1_TAG.search(html_text)
    if not match:
        return None
    return _normalize_firecross_text(match.group("title")) or None


def parse_firecross_reader_title(page_title: str) -> Tuple[Optional[str], Optional[str]]:
    normalized = _TITLE_SITE_SUFFIX.sub("", str(page_title or "").strip())
    if not normalized:
        return None, None
    for separator in (" / ", "／"):
        if separator not in normalized:
            continue
        episode_title, series_title = normalized.split(separator, 1)
        episode_title = episode_title.strip() or None
        series_title = series_title.strip() or None
        return episode_title, series_title
    return normalized, None


def parse_firecross_series_title(page_title: str) -> Optional[str]:
    normalized = _TITLE_SITE_SUFFIX.sub("", str(page_title or "").strip())
    normalized = _TITLE_WEB_READ_SUFFIX.sub("", normalized).strip()
    return normalized or None


class FirecrossAdapter(SourceAdapter):
    source = "firecross"

    def can_handle(self, seed_url: str) -> bool:
        return bool(parse_firecross_reader_url(seed_url) or parse_firecross_ebook_series_url(seed_url))

    def normalize(self, seed_url: str) -> WorkDescriptor:
        normalized_reader_url = parse_firecross_reader_url(seed_url)
        if normalized_reader_url:
            return WorkDescriptor(
                source=self.source,
                work_id=normalized_reader_url,
                seed_url=normalized_reader_url,
            )

        normalized_series_url = parse_firecross_ebook_series_url(seed_url)
        if not normalized_series_url:
            raise RuntimeError(f"firecross: could not parse seed URL: {seed_url}")

        series_id = normalized_series_url.rsplit("/", 1)[-1]
        stable_series = f"{self.source}:{series_id}"
        return WorkDescriptor(
            source=self.source,
            work_id=stable_series,
            seed_url=normalized_series_url,
            metadata={
                "series": stable_series,
                "seriesId": series_id,
                "seriesUrl": normalized_series_url,
            },
        )

    def fetch_latest(self, work: WorkDescriptor, http_client: HttpClient) -> LatestEpisode:
        series_id, series_url = self._resolve_series(work, http_client)
        series_html = http_client.get_text(series_url)

        episode = extract_firecross_latest_episode(series_html)
        if episode is not None:
            ebook_id, episode_title = episode
            return LatestEpisode(
                source=self.source,
                work_id=work.work_id,
                latest_key=canonical_firecross_reader_url(ebook_id),
                url=series_url,
                series=f"{self.source}:{series_id}",
                series_title=self._series_title(series_html, None),
                episode_title=episode_title,
            )

        latest_url = extract_firecross_latest_reader_url(series_html)
        if not latest_url and parse_firecross_ebook_series_url(series_url):
            latest_url = extract_first_firecross_reader_url(series_html)
        if not latest_url:
            raise SourceParseError("firecross: latest reader URL not found")

        latest_html = http_client.get_text(latest_url)
        episode_title, series_title_from_reader = parse_firecross_reader_title(html_title(latest_html) or "")
        series_title = self._series_title(series_html, series_title_from_reader)

        return LatestEpisode(
            source=self.source,
            work_id=work.work_id,
            latest_key=latest_url,
            url=latest_url,
            series=f"{self.source}:{series_id}",
            series_title=series_title,
            episode_title=episode_title,
        )

    @staticmethod
    def _series_title(series_html: str, fallback: Optional[str]) -> Optional[str]:
        return (
            extract_firecross_series_heading(series_html)
            or parse_firecross_series_title(html_title(series_html) or "")
            or fallback
        )

    def _resolve_series(self, work: WorkDescriptor, http_client: HttpClient) -> Tuple[str, str]:
        series_id = str(work.metadata.get("seriesId") or "")
        if not series_id and str(work.work_id).startswith(f"{self.source}:"):
            series_id = str(work.work_id).split(":", 1)[1]
        if series_id:
            return series_id, firecross_latest_ebook_series_url(series_id)

        normalized_reader_url = parse_firecross_reader_url(work.seed_url)
        if not normalized_reader_url:
            raise RuntimeError("firecross: unsupported seed URL")

        reader_html = http_client.get_text(normalized_reader_url)
        series_id = extract_firecross_series_id(reader_html) or ""
        if not series_id:
            raise SourceParseError("firecross: series id not found")
        return series_id, firecross_latest_ebook_series_url(series_id)
