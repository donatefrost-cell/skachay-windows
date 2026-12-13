import html
from html.parser import HTMLParser
from http.cookiejar import CookieJar
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener

from model import Media, Preview, matches_host, source_for


MOBILE = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36"
FACEBOOK = "facebookexternalhit/1.1 (+https://www.facebook.com/externalhit_uatext.php)"
IOS = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
       "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
DESKTOP = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36")
# Without these headers Instagram serves only the page shell, with no post data in it.
BROWSER = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
           "Accept-Language": "en-US,en;q=0.9", "Sec-Fetch-Mode": "navigate"}
POLARIS = "xig_polaris_media"
VIDEO_TYPES = {"GraphVideo", "XDTGraphVideo"}
VIDEO_PATH = re.compile(r"/(?:reels?|tv)/")
INSTAGRAM = ("instagram.com", "instagr.am", "ig.me", "cdninstagram.com", "fbcdn.net", "fbsbx.com")
TIKTOK = ("tiktok.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com", "tiktokcdn-in.com",
          "tiktokv.com", "tiktokv.eu", "tiktokv.us", "byteoversea.com", "ibytedtos.com", "muscdn.com",
          "byteimg.com", "byteicdn.com", "ttwstatic.com")
IMAGES = INSTAGRAM + TIKTOK + ("ytimg.com", "youtube.com", "ggpht.com", "googleusercontent.com")
INSTAGRAM_POST = re.compile(r"^/(?:[A-Za-z0-9._]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)/?$")
TIKTOK_POST = re.compile(r"/(?:video|photo)/(\d+)(?:/|$)")


def allowed(url, domains):
    try:
        parsed = urlsplit(url)
        return (len(url) <= 8192 and parsed.scheme == "https"
                and not (parsed.username or parsed.password) and parsed.port in (None, 443)
                and matches_host(parsed.hostname or "", domains))
    except (ValueError, TypeError):
        return False


class RestrictedRedirect(HTTPRedirectHandler):
    def __init__(self, domains):
        super().__init__()
        self.domains = domains

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl, self.domains):
            raise HTTPError(req.full_url, 403, "Redirect outside source domains", headers, fp)
        updated = super().redirect_request(req, fp, code, msg, headers, newurl)
        if updated and updated.host != req.host:
            updated.remove_header("Cookie")
        return updated


def open_url(url, domains, headers=None, opener=None, timeout=12):
    if not allowed(url, domains):
        raise ValueError("Сервис вернул неподдерживаемый адрес файла.")
    client = opener or build_opener(RestrictedRedirect(domains))
    return client.open(Request(url, headers={"User-Agent": MOBILE, **(headers or {})}), timeout=timeout)


class Page(HTMLParser):
    def __init__(self, document):
        super().__init__(convert_charrefs=True)
        self.meta, self.scripts = {}, []
        self.script = None
        self.feed(document)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "meta" and (key := values.get("property") or values.get("name")):
            self.meta[key.lower()] = values.get("content") or ""
        elif tag == "script":
            self.script = [values.get("id"), []]

    def handle_data(self, data):
        if self.script is not None:
            self.script[1].append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            self.scripts.append((self.script[0], "".join(self.script[1])))
            self.script = None


def walk(value):
    pending = [value]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            yield value
            pending.extend(reversed(tuple(value.values())))
        elif isinstance(value, list):
            pending.extend(reversed(value))


def decode_layer(layer):
    return re.sub(r'\\(?:u([0-9a-fA-F]{4})|(["/\\]))',
                  lambda match: chr(int(match[1], 16)) if match[1] else match[2], layer)


def as_media(value, kind, domains):
    if isinstance(value, str):
        url = html.unescape(value)
        if allowed(url, domains):
            return Media(url, kind)
    return None


def json_at(layer, key):
    decoder = json.JSONDecoder()
    for match in re.finditer(r'"' + re.escape(key) + r'"\s*:\s*', layer):
        try:
            yield decoder.raw_decode(layer, match.end())[0]
        except (ValueError, RecursionError):
            pass


def safe_int(value):
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return value if value >= 0 else 0
    try:
        parsed = float(value)
        return int(parsed) if 0 <= parsed < float("inf") else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def _extract_instagram_from_node(node, require_video=False):
    if not isinstance(node, dict):
        return []
    graph = node.get("edge_sidecar_to_children")
    if isinstance(graph, dict):
        items = []
        for edge in graph.get("edges") or []:
            child = edge.get("node", {}) if isinstance(edge, dict) else {}
            media = as_media(child.get("video_url"), "video", INSTAGRAM) or as_media(child.get("display_url"), "image", INSTAGRAM)
            if media:
                items.append(media)
        if items and (not require_video or any(item.kind == "video" for item in items)):
            return items
    carousel = node.get("carousel_media")
    if isinstance(carousel, list):
        items = []
        for child in carousel:
            if not isinstance(child, dict):
                continue
            video = child.get("video_versions") or []
            pictures = child.get("image_versions2") or {}
            images = pictures.get("candidates") or [] if isinstance(pictures, dict) else []
            if video and isinstance(video[0], dict):
                media = as_media(video[0].get("url"), "video", INSTAGRAM)
            else:
                media = as_media(images[0].get("url"), "image", INSTAGRAM) if images and isinstance(images[0], dict) else None
            if media:
                items.append(media)
        if items and (not require_video or any(item.kind == "video" for item in items)):
            return items
    video_versions = node.get("video_versions") or []
    if video_versions and isinstance(video_versions[0], dict):
        if media := as_media(video_versions[0].get("url"), "video", INSTAGRAM):
            return [media]
    if media := as_media(node.get("video_url"), "video", INSTAGRAM):
        return [media]
    if not require_video:
        pictures = node.get("image_versions2") or {}
        images = pictures.get("candidates") or [] if isinstance(pictures, dict) else []
        if images and isinstance(images[0], dict):
            if media := as_media(images[0].get("url"), "image", INSTAGRAM):
                return [media]
        if media := as_media(node.get("display_url"), "image", INSTAGRAM):
            return [media]
    return []


def _largest(candidates):
    sized = [item for item in candidates if isinstance(item, dict)] if isinstance(candidates, list) else []
    return max(sized, key=lambda item: safe_int(item.get("width")) * safe_int(item.get("height")), default=None)


def _polaris_item(node):
    if not isinstance(node, dict):
        return None
    if best := _largest(node.get("video_versions")):
        return as_media(best.get("url"), "video", INSTAGRAM)
    if node.get("media_type") == 2:
        # A video whose versions are missing must not be saved as its cover picture.
        return None
    pictures = node.get("image_versions2")
    if best := _largest(pictures.get("candidates") if isinstance(pictures, dict) else None):
        return as_media(best.get("url"), "image", INSTAGRAM)
    return None


def instagram_polaris(document, require_video=False):
    """Reads the post from a logged-out desktop page: xig_polaris_media.if_not_gated_logged_out."""
    for _, body in Page(document).scripts:
        if POLARIS not in body:
            continue
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            continue
        for node in walk(data):
            holder = node.get(POLARIS)
            product = holder.get("if_not_gated_logged_out") if isinstance(holder, dict) else None
            if not isinstance(product, dict):
                continue
            children = product.get("carousel_media")
            nodes = children[:20] if isinstance(children, list) and children else [product]
            items = [_polaris_item(child) for child in nodes]
            # All or nothing: a carousel with an unreadable item goes to the other strategies whole.
            if not items or None in items or (require_video and not any(item.kind == "video" for item in items)):
                return []
            return items
    return []


def _is_video_node(node):
    return node.get("is_video") is True or node.get("media_type") == 2 or node.get("__typename") in VIDEO_TYPES


def instagram_is_video(document, shortcode):
    """True when the page says the post is a video even if it carries only the cover picture."""
    page = Page(document)
    if VIDEO_PATH.search(urlsplit(page.meta.get("og:url") or "").path):
        return True
    if not shortcode:
        return False
    layer = html.unescape(document)
    for _ in range(4):
        if shortcode in layer and any(_is_video_node(node) for node in _instagram_nodes_for_shortcode(layer, shortcode)):
            return True
        updated = decode_layer(layer)
        if layer == updated:
            break
        layer = updated
    return False


def _instagram_nodes_for_shortcode(layer, shortcode):
    decoder = json.JSONDecoder()
    pattern = re.compile(r'"(?:shortcode|code)"\s*:\s*"' + re.escape(shortcode) + r'"')
    for match in pattern.finditer(layer):
        pos = match.start()
        attempts = 0
        while attempts < 64:
            pos = layer.rfind("{", 0, pos)
            if pos < 0:
                break
            attempts += 1
            try:
                obj, end = decoder.raw_decode(layer, pos)
            except (ValueError, RecursionError):
                continue
            if end >= match.end() and isinstance(obj, dict) and (
                obj.get("shortcode") == shortcode or obj.get("code") == shortcode
            ):
                yield obj
                break


def instagram_media(document, shortcode, require_video=False):
    page = Page(document)
    require_video = require_video or instagram_is_video(document, shortcode)
    if shortcode:
        for _, script_body in page.scripts:
            if shortcode not in script_body:
                continue
            try:
                data = json.loads(script_body)
            except (ValueError, RecursionError):
                continue
            for candidate in walk(data):
                if candidate.get("shortcode") == shortcode or candidate.get("code") == shortcode:
                    if items := _extract_instagram_from_node(candidate, require_video=require_video):
                        return items
    layer = html.unescape(document)
    for _ in range(4):
        if shortcode and shortcode in layer:
            for candidate in _instagram_nodes_for_shortcode(layer, shortcode):
                if items := _extract_instagram_from_node(candidate, require_video=require_video):
                    return items
        for graph in json_at(layer, "edge_sidecar_to_children"):
            if items := _extract_instagram_from_node({"edge_sidecar_to_children": graph}, require_video=require_video):
                return items
        for field in ("carousel_media",):
            for carousel in json_at(layer, field):
                if items := _extract_instagram_from_node({"carousel_media": carousel}, require_video=require_video):
                    return items
        for field, kind in (("video_url", "video"), ("display_url", "image")):
            if require_video and kind == "image":
                continue
            for value in json_at(layer, field):
                if media := as_media(value, kind, INSTAGRAM):
                    return [media]
        updated = decode_layer(layer)
        if layer == updated:
            break
        layer = updated
    for field, kind in (("og:video:secure_url", "video"), ("og:video", "video"),
                        ("twitter:player:stream", "video"), ("og:image", "image")):
        if not require_video or kind == "video":
            if media := as_media(page.meta.get(field), kind, INSTAGRAM):
                return [media]
    return []


def tiktok_item(document, post_id):
    for script_id, value in Page(document).scripts:
        if script_id not in {"__UNIVERSAL_DATA_FOR_REHYDRATION__", "SIGI_STATE"}:
            continue
        try:
            data = json.loads(value)
        except (ValueError, RecursionError):
            continue
        for candidate in walk(data):
            if str(candidate.get("id")) == post_id and any(
                    key in candidate for key in ("imagePost", "image_post", "video")):
                return candidate
    return {}


def tiktok_urls(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from tiktok_urls(item)
    elif isinstance(value, dict):
        for field in ("urlList", "url_list", "UrlList", "urls", "url", "src"):
            if field in value:
                yield from tiktok_urls(value[field])


def tiktok_media(document, post_id, item=None):
    item = tiktok_item(document, post_id) if item is None else item
    images = item.get("imagePost") or item.get("image_post")
    if isinstance(images, dict):
        result = []
        for node in images.get("images", []):
            if not isinstance(node, dict):
                continue
            media = next((media for field in ("imageURL", "displayImage", "image_url")
                          for url in tiktok_urls(node.get(field))
                          if (media := as_media(url, "image", TIKTOK))), None)
            if media:
                result.append(media)
        return result
    video = item.get("video") or {}
    for field in ("playAddr", "play_addr", "downloadAddr"):
        for url in tiktok_urls(video.get(field)):
            if media := as_media(url, "video", TIKTOK):
                return [media]
    return []


def page_at(address, domains, agent, referer, opener, headers=None):
    with open_url(address, domains, {**(headers or {}), "User-Agent": agent, "Referer": referer}, opener) as response:
        data = response.read(5 * 1024 * 1024 + 1)
        if len(data) > 5 * 1024 * 1024:
            raise ValueError("Ответ сервиса слишком большой.")
        return data.decode("utf-8", "replace"), response.url


def social_preview(url):
    source = source_for(url)
    if source not in {"Instagram", "TikTok"}:
        return None
    secure = "https://" + url.split("://", 1)[-1]
    domains = TIKTOK if source == "TikTok" else INSTAGRAM
    referer = "https://www.tiktok.com/" if source == "TikTok" else "https://www.instagram.com/"
    cookies = CookieJar()
    opener = build_opener(RestrictedRedirect(domains), HTTPCookieProcessor(cookies))
    if source == "TikTok":
        document, canonical = page_at(secure, domains, MOBILE, referer, opener)
        match = TIKTOK_POST.search(urlsplit(canonical).path)
        if not match:
            return None
        item = tiktok_item(document, match[1])
        media = tiktok_media(document, match[1], item)
        if not media:
            return None
        video = item.get("video") or {}
        cover = next((video.get(key) for key in ("cover", "originCover") if isinstance(video.get(key), str)), "")
        title = item.get("desc") or Page(document).meta.get("og:title") or "Видео TikTok"
        if not isinstance(title, str):
            title = "Видео TikTok"
        stats = item.get("stats") or {}
        return Preview(url, title, source, cover or (media[0].url if media[0].kind == "image" else ""),
                       safe_int(video.get("duration")), safe_int(stats.get("playCount")),
                       media=media_with_headers(media, MOBILE, referer, cookies))
    match = INSTAGRAM_POST.match(urlsplit(secure).path)
    if not match:
        _, secure = page_at(secure, domains, MOBILE, referer, opener)
        match = INSTAGRAM_POST.match(urlsplit(secure).path)
    if not match:
        return None
    post = match[1]
    require_video = bool(VIDEO_PATH.search(urlsplit(secure).path))
    try:
        document, _ = page_at(f"https://www.instagram.com/p/{post}/", domains, DESKTOP, referer, opener, BROWSER)
    except (URLError, TimeoutError, ValueError):
        document = ""
    if media := instagram_polaris(document, require_video=require_video):
        page = Page(document)
        return Preview(url, (page.meta.get("og:title") or "Публикация Instagram").strip(), source,
                       page.meta.get("og:image") or (media[0].url if media[0].kind == "image" else ""),
                       media=media_with_headers(media, DESKTOP, referer, cookies))
    require_video = require_video or (bool(document) and instagram_is_video(document, post))
    for part, agent in (("embed/captioned/", MOBILE), ("embed/captioned/", FACEBOOK), ("", MOBILE), ("", IOS)):
        address = f"https://www.instagram.com/p/{post}/{part}"
        try:
            document, _ = page_at(address, domains, agent, referer, opener)
        except (URLError, TimeoutError, ValueError):
            continue
        # Once any page says the post is a video, later pages may not answer with its cover.
        require_video = require_video or instagram_is_video(document, post)
        media = instagram_media(document, post, require_video=require_video)
        if media:
            page = Page(document)
            return Preview(url, (page.meta.get("og:title") or "Публикация Instagram").strip(), source,
                           page.meta.get("og:image") or (media[0].url if media[0].kind == "image" else ""),
                           media=media_with_headers(media, agent, referer, cookies))
    return None


def media_with_headers(media, agent, referer, cookies):
    result = []
    for item in media:
        request = Request(item.url)
        cookies.add_cookie_header(request)
        headers = {"User-Agent": agent, "Referer": referer}
        if cookie := request.get_header("Cookie"):
            headers["Cookie"] = cookie
        result.append(Media(item.url, item.kind, headers))
    return result

