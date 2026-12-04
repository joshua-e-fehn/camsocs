"""One fetched society web page, parsed: readable text, links, emails,
embedded structured data, robots meta, platform (source-research §14).

Everything here is deterministic. The text is what the LLM later reads *and*
what its evidence quotes are checked against (`extract/evidence.py`), so it is
built once, here.

- **Text**: scripts, styles, navigation, header, footer, forms and asides are
  dropped; the ``<main>`` (or ``[role=main]`` / ``<article>``) element is used
  when it holds enough text, the body otherwise; blank runs collapse.
- **Links**: every ``<a href>`` resolved against the page (a click-through
  wrapper such as Google's ``/url?q=`` read as its target), with its anchor
  text and the region it sits in (``nav`` / ``header`` / ``footer`` / ``main``).
- **Emails**: ``mailto:`` targets and addresses written in the visible text.
  Obfuscated addresses are **never decoded** (AGENTS.md): Cloudflare email
  protection (``/cdn-cgi/l/email-protection``, ``data-cfemail``) and anything
  written as "name [at] domain" are skipped.
- **Structured data** through extruct (JSON-LD, microdata, OpenGraph).
- **Robots meta**: ``noindex`` / ``nofollow`` / ``noai`` / ``noimageai``
  directives for any user agent (``robots``) are honoured by the caller.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
from dataclasses import dataclass, field
from html import unescape as html_unescape
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import extruct
from selectolax.lexbor import LexborHTMLParser, LexborNode

from camsocs_pipeline.sources.links import absolute_url, is_obfuscated_address, unwrap_redirect
from camsocs_pipeline.sources.policy import is_cam_main_site
from camsocs_pipeline.sources.websites.links import (
    CONTACT_TEXT,
    MAILING_TEXT,
    is_form_service,
    is_generic_anchor,
    mailing_list_of,
)

logger = logging.getLogger(__name__)

#: Text below this many characters in <main> means the theme put the content elsewhere.
MIN_MAIN_TEXT = 200
#: Upper bound on a page's kept text; the LLM sees a budgeted part of it.
MAX_PAGE_TEXT = 60_000

_DROP_ALWAYS = "script, style, noscript, svg, template, iframe, canvas, object"
_DROP_FOR_TEXT = "nav, header, footer, aside, form, [role=navigation], [role=contentinfo]"
_EMAIL = re.compile(r"(?<![\w.+-])([a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.I)
_BLANKS = re.compile(r"\n\s*\n+")
#: Before these tags a line ends: block boundaries become newlines in the
#: text, inline elements (links, emphasis) stay inside their sentence.
_BLOCK_BREAK = re.compile(
    r"<(br|hr|/p|/div|/li|/h[1-6]|/tr|/td|/th|/section|/article|/blockquote|/dt|/dd|"
    r"/figcaption|/ul|/ol|/table|/button|/label)\b",
    re.I,
)
_SPACES = re.compile("[ \t" + chr(0xA0) + "]+")


@dataclass(frozen=True)
class Link:
    url: str
    text: str
    region: str
    #: For an anchor that says nothing itself ("here", "this form", the bare
    #: URL): the sentence or short block holding it (`link_context`), at
    #: most `MAX_CONTEXT` characters. Empty for every other anchor.
    context: str = ""


@dataclass
class Page:
    """A parsed HTML page."""

    url: str
    title: str = ""
    text: str = ""
    links: list[Link] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    #: Addresses the page attributes to the organisation in words ("email
    #: the society at …", a mailto link reading "Email the club").
    attributed_emails: list[str] = field(default_factory=list)
    #: The addresses in the page's own content (not its navigation, header or
    #: footer) — for a site that is a sub-page of somebody else's.
    main_emails: list[str] = field(default_factory=list)
    #: Robots meta directives, lower case (``noindex``, ``nofollow``, ``noai``, …).
    robots: frozenset[str] = frozenset()
    platform: str | None = None
    structured: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    #: How many obfuscated addresses were seen and deliberately left alone.
    obfuscated_emails: int = 0
    #: The page holds a form to write a message (a ``<textarea>``), not a
    #: comment, search, newsletter or login form (`_is_message_form`).
    message_form: bool = False
    #: Hosted forms embedded in the page (``<iframe src>``), for a contact page.
    embedded_forms: list[str] = field(default_factory=list)
    #: Images the page marks as its own logo, best first (`_logo_candidates`).
    logo_candidates: list[str] = field(default_factory=list)
    # --- contact forms (forms package) -----------------------------------------------------
    #: A message form on the page is marked as the contact form: its own or
    #: a wrapper's id, its action, or the heading above it says contact /
    #: enquiries / get in touch (`_contact_marked`).
    contact_form_marked: bool = False
    #: The page is for would-be sponsors or partners (its path or title says
    #: so, "Partner with us"): a contact form marked there counts only when
    #: the site has no other (`enrich._contact_form`).
    partner_page: bool = False
    # --- end contact forms -----------------------------------------------------------------
    # --- mailing-list sign-up (mail package) ---------------------------------------------
    #: Forms on the page to sign up to a mailing list or newsletter
    #: (`_signup_forms`).
    signup_forms: list[SignupForm] = field(default_factory=list)
    # --- end mailing-list sign-up --------------------------------------------------------


def region_of(node: LexborNode) -> str:
    """Where on the page `node` sits: ``nav``, ``header``, ``footer`` or ``main``."""
    current: LexborNode | None = node.parent
    while current is not None and current.tag not in ("body", "html"):
        tag = current.tag
        role = (current.attributes.get("role") or "").lower()
        if tag == "nav" or role == "navigation":
            return "nav"
        if tag == "header" or role == "banner":
            return "header"
        if tag == "footer" or role == "contentinfo":
            return "footer"
        current = current.parent
    return "main"


def _clean_text(text: str) -> str:
    lines = [_SPACES.sub(" ", line).strip() for line in text.splitlines()]
    joined = "\n".join(line for line in lines)
    return _BLANKS.sub("\n\n", joined).strip()


def robots_directives(html: str) -> frozenset[str]:
    """The ``<meta name="robots">`` directives of a page (``noindex``,
    ``noai``, …), lowercased."""
    return _robots_meta(LexborHTMLParser(html))


def _robots_meta(tree: LexborHTMLParser) -> frozenset[str]:
    directives: set[str] = set()
    for meta in tree.css("meta[name]"):
        name = (meta.attributes.get("name") or "").lower()
        if name in ("robots", "googlebot", "camsocs-bot"):
            content = (meta.attributes.get("content") or "").lower()
            directives |= {part.strip() for part in content.split(",") if part.strip()}
    return frozenset(directives)


def _mailto(href: str) -> list[str]:
    """The addresses of a ``mailto:`` link, as sites write them: plain,
    several comma-separated, "Name <address>", or with a stray trailing slash."""
    target = html_unescape(unquote(href[len("mailto:") :])).split("?", 1)[0]
    found = (_EMAIL.search(part) for part in target.split(","))
    return [match.group(1) for match in found if match]


#: The organisation named as such ("us" on a college's page is the college).
_WHO = r"(?:the\s+(?:society|club|committee|association)|our\s+committee)"
#: A mailto link whose words say it is the organisation's: "Email the club".
_ATTRIBUTING_ANCHOR = re.compile(rf"\s*(?:e-?mail|contact|message)\s+{_WHO}\s*[.!]?\s*", re.I)
#: Text that gives the organisation's address: "by emailing the society at
#: x@y.org", "our email address is x@y.org".
_ATTRIBUTING_TEXT = re.compile(
    rf"\b(?:(?:e-?mail(?:ing)?|contact(?:ing)?|writ(?:e|ing)\s+to)\s+{_WHO}\s*(?:at|on|via|:)"
    r"|our\s+e-?mail(?:\s+address)?\s*(?:is|:))\s*:?\s*"
    r"(?P<address>[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9-]+(?:\.[a-z0-9-]+)+)",
    re.I,
)
#: A quote escaped inside an attribute: the href is a fragment of JSON.
_ESCAPED_QUOTE = re.compile(r'\\"|\\u0022|%5C%22', re.I)
#: Elements a builder makes clickable without an <a>: a card or button
#: carrying its target in ``data-url`` / ``data-href``, or role=link.
_CLICKABLE = "[data-url], [data-href], [role=link][href], button[href], area[href]"
#: Classes of a builder's clickable card or panel (a share button's
#: ``data-url`` is the page itself, and is no link).
_CLICKABLE_CLASS = re.compile(r"clickable|panel|button|card|tile|\bfb-page\b", re.I)
#: A Wix page's routes in its bootstrap JSON (the menu is drawn by script).
_WIX_ROUTE = re.compile(r'"pageUriSEO"\s*:\s*"([a-z0-9][a-z0-9-]{0,80})"')


def _href(node: LexborNode) -> str:
    for name in ("href", "data-href", "data-url"):
        value = (node.attributes.get(name) or "").strip()
        if value:
            return value
    return ""


def _link_nodes(tree: LexborHTMLParser) -> list[LexborNode]:
    """Every <a href>, then the clickable non-anchor elements that name a
    target (`_CLICKABLE`), in document order within each group."""
    nodes = list(tree.css("a[href]"))
    nodes += [
        node
        for node in tree.css(_CLICKABLE)
        if node.tag != "a"
        and (
            node.attributes.get("href") is not None
            or node.attributes.get("role") == "link"
            or _CLICKABLE_CLASS.search(node.attributes.get("class") or "")
        )
    ]
    return nodes


def _wix_routes(url: str, html: str, page: Page) -> None:
    """A Wix site's pages from its routes (`_WIX_ROUTE`), as links of the
    main region without text: chosen only when the path names a kind."""
    if page.platform != "wix":
        return
    parts = urlsplit(url)
    segments = [s for s in parts.path.split("/") if s]
    # <user>.wixsite.com/<site>/… : the site is its first path segment.
    base = f"/{segments[0]}/" if parts.netloc.endswith(".wixsite.com") and segments else "/"
    known = {link.url.rstrip("/") for link in page.links}
    for slug in dict.fromkeys(_WIX_ROUTE.findall(html)):
        target = f"{parts.scheme}://{parts.netloc}{base}{slug}"
        if target.rstrip("/") not in known:
            page.links.append(Link(target, "", "main"))


def _anchor_text(anchor: LexborNode) -> str:
    text = _SPACES.sub(" ", anchor.text(separator=" ", strip=True)).strip()
    if not text:
        text = anchor.attributes.get("aria-label") or anchor.attributes.get("title") or ""
    return text


#: The least share of the body's text a lone <article> must hold to be
#: read as the page's content.
MIN_MAIN_SHARE = 0.3


def parse_page(url: str, html: str) -> Page:
    """Parse `html` fetched from `url` (the final URL after redirects)."""
    page = Page(url=url)
    tree = LexborHTMLParser(_BLOCK_BREAK.sub(lambda m: "\n<" + m.group(1), html))
    title = tree.css_first("title")
    page.title = _clean_text(title.text()) if title else ""
    page.robots = _robots_meta(tree)
    page.platform = detect_platform(url, html)
    try:
        page.structured = extruct.extract(
            html,
            base_url=url,
            syntaxes=["json-ld", "microdata", "opengraph"],
            uniform=True,
            errors="ignore",
        )
    except Exception as error:  # extruct raises a variety of parser errors
        logger.debug("structured data unreadable on %s: %s", url, error)
        page.structured = {}

    emails: list[str] = []
    main_emails: list[str] = []
    seen_links: set[tuple[str, str]] = set()
    for anchor in _link_nodes(tree):
        href = _href(anchor)
        if not href or _ESCAPED_QUOTE.search(href):
            # A builder's escaped JSON ('\"https://…\"') is no address.
            continue
        if "email-protection" in href or anchor.attributes.get("data-cfemail") is not None:
            page.obfuscated_emails += 1
            continue
        if href.lower().startswith("mailto:"):
            found = _mailto(href)
            emails += found
            if _ATTRIBUTING_ANCHOR.fullmatch(_anchor_text(anchor)):
                page.attributed_emails += found
            if region_of(anchor) == "main":
                main_emails += found
            continue
        absolute = urljoin(url, href)
        scheme = urlsplit(absolute).scheme
        if scheme == "webcal":
            # A calendar subscription: kept as written for `links.feed_of`.
            page.links.append(Link(absolute, _anchor_text(anchor)[:200], region_of(anchor)))
            continue
        if scheme not in ("http", "https"):
            continue
        # A page builder's click-through wrapper (Google Sites puts
        # google.com/url?q=… around every outbound link) is read as the link
        # it wraps, so a society's Facebook icon counts as its Facebook.
        wrapped = unwrap_redirect(absolute)
        if wrapped != absolute:
            absolute = absolute_url(wrapped) or absolute
        text = _anchor_text(anchor)
        region = region_of(anchor)
        if (absolute, region) in seen_links:
            continue
        seen_links.add((absolute, region))
        context = link_context(anchor, text) if is_generic_anchor(absolute, text) else ""
        page.links.append(Link(absolute, text[:200], region, context))
    _wix_routes(url, html, page)
    page.obfuscated_emails += len(tree.css("span[data-cfemail]"))
    page.obfuscated_emails += _hidden_email_toggles(tree)
    _read_message_forms(tree, page)
    page.signup_forms = _signup_forms(tree, url)
    page.logo_candidates = _logo_candidates(tree, url, page.structured)
    for frame in tree.css("iframe[src]"):
        src = urljoin(url, (frame.attributes.get("src") or "").strip())
        if _NOT_MESSAGE.search(frame.attributes.get("title") or ""):
            continue  # a newsletter sign-up or a search box, not a message form
        if urlsplit(src).scheme in ("http", "https") and src not in page.embedded_forms:
            page.embedded_forms.append(src)

    for node in tree.css(_DROP_ALWAYS):
        node.decompose()
    full_text = tree.body.text(separator="", strip=False) if tree.body else ""
    emails += [match.group(1) for match in _EMAIL.finditer(full_text)]

    for node in tree.css(_DROP_FOR_TEXT):
        node.decompose()
    text = ""
    body = _clean_text(tree.body.text(separator="", strip=False)) if tree.body else ""
    for selector in ("main", "[role=main]", "article"):
        nodes = tree.css(selector)
        # Several <article>s are a card grid or listing: the first card is
        # not the page. The body (chrome already dropped) is read instead.
        main = nodes[0] if len(nodes) == 1 else None
        if main is not None:
            candidate = _clean_text(main.text(separator="", strip=False))
            # A lone <article> holding a small part of the page (one post
            # on a home page of welcome, sessions and contact) is not it.
            small = selector == "article" and len(candidate) < MIN_MAIN_SHARE * len(body)
            if len(candidate) >= MIN_MAIN_TEXT and not small:
                text = candidate
                break
    if not text:
        text = body
    page.text = text[:MAX_PAGE_TEXT]
    flat = " ".join(page.text.split())
    page.attributed_emails += [m.group("address") for m in _ATTRIBUTING_TEXT.finditer(flat)]
    page.attributed_emails = list(
        dict.fromkeys(e.lower().rstrip(".") for e in page.attributed_emails)
    )
    main_emails += [match.group(1) for match in _EMAIL.finditer(page.text)]
    # An address broken against harvesters ("round.xyz@…") is obfuscated:
    # counted, never stored or repaired.
    broken = {e.lower() for e in emails if is_obfuscated_address(e)}
    page.obfuscated_emails += len(broken)
    emails = [e for e in emails if not is_obfuscated_address(e)]
    main_emails = [e for e in main_emails if not is_obfuscated_address(e)]
    page.emails = list(dict.fromkeys(email.lower().rstrip(".") for email in emails))
    page.main_emails = list(dict.fromkeys(email.lower().rstrip(".") for email in main_emails))
    return page


#: A form that is not for writing to the society: WordPress comments, search,
#: newsletter sign-ups, log-ins, shop checkouts.
#: Marks an image (or a wrapper around it) as the site's logo.
_LOGO_MARK = re.compile(r"logo|brand|site[-_]?title|crest", re.I)
#: Hosts serving social networks' images (their icons, not a society's logo).
_OTHERS_HOSTS = re.compile(
    r"facebook|fbcdn|instagram|twitter|twimg|linkedin|licdn|tiktok|youtube|ytimg|"
    r"whatsapp|discord|spotify",
    re.I,
)
#: Sections of a page holding other bodies' logos.
_OTHERS_AREA = re.compile(
    r"sponsor|partner|supporter|funder|affiliat|collaborat|"
    r"\blogos\b|logo[-_]?(grid|wall|list|carousel|slider)|carousel|slider|marquee",
    re.I,
)
#: Images that are somebody else's mark, by their file path or alt text (never
#: the host: Squarespace and WordPress.com serve every site's own images):
#: social networks, sponsors, site builders, and the University's logo or crest.
_NOT_OWN_LOGO = re.compile(
    r"facebook|instagram|twitter|linkedin|tiktok|youtube|whatsapp|discord|spotify|"
    r"sponsor|partner|wix[-_.]|squarespace|wordpress|made[-_ ]with|powered|"
    r"university[-_ ]of[-_ ]cambridge|cambridge[-_ ]university[-_ ](logo|crest)|"
    r"\bcu[-_]?(logo|crest)|\bcam[-_]?(logo|crest)|\bucam\b|cambridge-shield",
    re.I,
)
#: Images sites mark as their logo that are not their own (the University's
#: arms or a badge built on them, a parent body's mark), found by looking at
#: every logo the reader picked
#: (2026-12-02). The University's crest is never shown (data-model `logo`).
NOT_OWN_LOGO_URLS = frozenset(
    {
        "http://www.cucbc.org/sites/default/files/logo.png",
        "https://www.cu-sparrows.net/wp-content/uploads/2013/06/logo_2.jpg",
        "https://www.curtc.net/wp/wp-content/uploads/2016/02/cropped-curtc-logo-144x61.gif",
        # The Homerton Union of Students' mark in Homerton MCR's header.
        "https://images.squarespace-cdn.com/content/v1/6115819055282a20493f68a9/"
        "334ee73f-a5e1-4759-ae33-7c648785fa50/hus_logo_colour-removebg-preview.png",
    }
)
#: How far up from an image a wrapper's class or id may mark it a logo.
_LOGO_WRAPPER_DEPTH = 3


def _json_ld_logos(structured: dict[str, list[dict[str, Any]]]) -> list[str]:
    """``logo`` of the page's JSON-LD organisations (not a WebSite's publisher
    or anything nested deeper)."""
    found: list[str] = []
    for item in structured.get("json-ld", []):
        if not isinstance(item, dict):
            continue
        graph = item.get("@graph")
        nodes = graph if isinstance(graph, list) else [item]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            kind = node.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if not any(isinstance(k, str) and "Organization" in k for k in kinds):
                continue
            logo = node.get("logo")
            if isinstance(logo, dict):
                logo = logo.get("url") or logo.get("contentUrl")
            if isinstance(logo, str):
                found.append(logo)
    return found


def _marked_logo(img: LexborNode) -> bool:
    """`img` says it is a logo: its own class, id, alt or file name, or the
    class or id of a close wrapper (a ``div.site-logo``, an ``a.navbar-brand``)."""
    own = " ".join(img.attributes.get(n) or "" for n in ("class", "id", "alt", "src"))
    if _LOGO_MARK.search(own):
        return True
    current = img.parent
    for _ in range(_LOGO_WRAPPER_DEPTH):
        if current is None or current.tag in ("body", "html"):
            return False
        marks = " ".join(current.attributes.get(n) or "" for n in ("class", "id"))
        if _LOGO_MARK.search(marks):
            return True
        current = current.parent
    return False


def _others_mark(img: LexborNode) -> bool:
    """`img` is somebody else's mark by what the page says about it: its alt
    text names one (`_NOT_OWN_LOGO`), or it sits in a sponsors', partners' or
    logo-grid section (`_OTHERS_AREA`, any wrapper up to the body)."""
    if _NOT_OWN_LOGO.search(img.attributes.get("alt") or ""):
        return True
    current = img.parent
    while current is not None and current.tag not in ("body", "html"):
        marks = " ".join(current.attributes.get(n) or "" for n in ("class", "id", "aria-label"))
        if _OTHERS_AREA.search(marks):
            return True
        current = current.parent
    return False


def _valid_url(base: str, src: str) -> bool:
    try:
        return absolute_url(urljoin(base, src)) is not None
    except ValueError:
        return False


def _image_src(img: LexborNode) -> str:
    """The image's URL as written, past a lazy loader's ``data:`` placeholder."""
    src = (img.attributes.get("src") or "").strip()
    if src and not src.startswith("data:"):
        return src
    for name in ("data-src", "data-lazy-src", "data-orig-src"):
        lazy = (img.attributes.get(name) or "").strip()
        if lazy and not lazy.startswith("data:"):
            return lazy
    return ""


def _logo_candidates(
    tree: LexborHTMLParser, url: str, structured: dict[str, list[dict[str, Any]]]
) -> list[str]:
    """Images the page marks as its own logo, best first: its JSON-LD
    organisation's ``logo``, then images in the header or navigation marked
    as a logo, then the first such image elsewhere outside the footer (a
    second one in the content is a grid of others' logos). Never an inline
    ``data:`` image, an SVG or icon (the files route stores rasters only), or
    another body's mark (`_others_mark`, `_NOT_OWN_LOGO`, `_OTHERS_HOSTS`)."""
    ranked: list[tuple[int, str]] = []
    for logo in _json_ld_logos(structured):
        ranked.append((0, logo))
    in_content = False
    for img in tree.css("img"):
        src = _image_src(img)
        if not src or not _marked_logo(img) or _others_mark(img) or not _valid_url(url, src):
            continue
        region = region_of(img)
        if region == "footer":
            continue
        if region in ("header", "nav"):
            ranked.append((1, src))
        elif not in_content:
            in_content = True
            ranked.append((2, src))
    seen: list[str] = []
    site = urlsplit(url).hostname or ""
    for _rank, src in sorted(ranked, key=lambda pair: pair[0]):
        try:
            absolute = absolute_url(urljoin(url, src))
        except ValueError:  # a malformed URL (a bad port, an unclosed bracket)
            continue
        if absolute is None:
            continue
        for candidate in _wix_renditions(absolute):
            parts = urlsplit(candidate)
            host = parts.hostname or ""
            path = unquote(parts.path).lower()
            if (
                candidate in seen
                or candidate.split("?", 1)[0] in NOT_OWN_LOGO_URLS
                or path.endswith((".svg", ".ico"))
                or _NOT_OWN_LOGO.search(path)
                or _OTHERS_HOSTS.search(host)
            ):
                continue
            if host != site and is_cam_main_site(candidate):
                # A college's or department's own logo on its site, not this group's.
                continue
            seen.append(candidate)
    return seen[:4]


#: A Wix image resized for display (``…~mv2.png/v1/fill/w_50,h_59,…/name.png``).
_WIX_RESIZED = re.compile(r"^(https://static\.wixstatic\.com/media/[^/]+)/v1/.*$")


def _wix_renditions(url: str) -> list[str]:
    """A Wix display size is tried after the uploaded file behind it: a
    50-pixel thumbnail is no logo to store, but an upload over the files
    route's size limit leaves the display size the one to keep."""
    match = _WIX_RESIZED.match(url)
    return [match.group(1), url] if match else [url]


_NOT_MESSAGE = re.compile(
    r"comment|search|subscribe|newsletter|mailchimp|mc-embedded|login|log-in|signin|sign-in|"
    r"password|register|checkout|cart|reply",
    re.I,
)


#: A contact-form plugin's own marks on a <form>. Jetpack names its message
#: field ``…-comment`` and adds the class ``commentsblock``, so a form so
#: marked skips the `_NOT_MESSAGE` test of its marks and text area's id.
_FORM_PLUGIN = re.compile(
    r"jetpack-contact-form|\bcontact-form\b|grunion|wpcf7|wpforms|nf-form|gform_|"
    r"elementor-form|fluentform|formspree",
    re.I,
)
#: A one-line field that is the message (Grav's ``data[message]``).
_MESSAGE_FIELD = re.compile(
    r"(?<![a-z])(message|enquiry|inquiry|query|your[-_ ]?question)(?![a-z])", re.I
)


def _marks(node: LexborNode) -> str:
    return " ".join(
        node.attributes.get(name) or "" for name in ("id", "class", "name", "action", "role")
    )


def _is_message_form(form: LexborNode) -> bool:
    """A form to write the site's owner a message: it has a text area (or a
    text field named for the message) and an address or name field, no
    password field, and nothing about it says comment, search, newsletter or
    log-in (unless a contact-form plugin marks it, `_FORM_PLUGIN`)."""
    if form.css_first("input[type=password]") is not None:
        return False
    plugin = bool(_FORM_PLUGIN.search(_marks(form)))
    if not plugin and _NOT_MESSAGE.search(_marks(form)):
        return False
    if form.css_first("textarea") is None:
        # No text area: a one-line message field beside an address field.
        if form.css_first("input[type=email]") is None:
            return False
        return any(
            _MESSAGE_FIELD.search(
                " ".join(field.attributes.get(n) or "" for n in ("name", "id", "placeholder"))
            )
            for field in form.css("input[type=text], input:not([type])")
        )
    if not plugin and any(
        _NOT_MESSAGE.search(node.attributes.get("id") or "") for node in form.css("textarea")
    ):
        return False
    # A contact-form plugin's form with a text area is a message form even
    # when its other fields are rendered by script.
    return (
        plugin
        or form.css_first("input[type=email], input[type=text], input:not([type])") is not None
    )


# --- contact forms the builders render by script (forms package) ---------------------------
#
# Site builders often serve the bot a placeholder where the browser gets the
# form: Jetpack's "Submit a form." fallback, Squarespace's field list as
# JSON, Ninja Forms' configuration in a script, a form built of <div>s.
# Each is read as a message form only when it has a free-text message field.

_SQS_FIELD = re.compile(r'"type"\s*:\s*"(textarea|email|name|text)"')
_SQS_FORM_NAME = re.compile(r'"formName"\s*:\s*"([^"]*)"')
_NF_TYPES = re.compile(r'"type"\s*:\s*"(textarea|email)"')
#: How far up from a form-less text area a wrapper may hold its other fields.
_FORMLESS_DEPTH = 4
#: How far up a heading above a form may sit (`_heading_before`).
_CONTACT_MARK_DEPTH = 3
#: How far up a wrapper's id may mark a form as the contact form: builders
#: nest a form five deep in ``section#contact`` (Webflow, a theme's
#: "contact-container"); further up an id names a whole page, not a form.
_CONTACT_ID_DEPTH = 6
_CONTACT_MARK = re.compile(r"contact|enquir|get-?in-?touch", re.I)
#: Ids a form plugin gives every form it renders (Jetpack's ``contact-form-3``,
#: Divi's ``et_pb_contact_form_0``): no mark of the page's own.
_PLUGIN_FORM_ID = re.compile(r"^(contact-form-\d+|et_pb_contact_form_\d+|wpcf7-f\d+.*)$", re.I)
#: A form for would-be sponsors or partners is not the society's contact form.
_SPONSOR_FORM = re.compile(r"sponsor|partner", re.I)
#: A page title that names a sponsors' or partners' page ("Partner with
#: us"), not an organisation whose name holds "Partnership".
_SPONSOR_TITLE = re.compile(
    r"\b(sponsors?|sponsorship|partner with us|become a (sponsor|partner)|our partners|partners)\b",
    re.I,
)
#: A heading longer than this is a paragraph set large, not a section title.
_MAX_HEADING = 80
#: A toggle that shows addresses only to a script ("[Show Emails]").
_EMAIL_TOGGLE = re.compile(
    r"^\[?\s*(show|reveal|display|click (here )?(to|for)( show)?)\s+"
    r"(e-?mails?|e-?mail address(es)?|contact details)\s*\]?$",
    re.I,
)


def _squarespace_message_block(block: LexborNode) -> bool:
    """A Squarespace form block whose field list (JSON in the block) has a
    text area and an address, name or text field: a newsletter block is
    ``.sqs-block-newsletter`` and a sign-up form asks no message."""
    data = html_unescape(block.html or "")
    types = {match.group(1) for match in _SQS_FIELD.finditer(data)}
    if "textarea" not in types or not types & {"email", "name", "text"}:
        return False
    name = _SQS_FORM_NAME.search(data)
    return not (name and _NOT_MESSAGE.search(name.group(1)))


def _script_texts(tree: LexborHTMLParser) -> list[str]:
    """Inline scripts and ``data:text/javascript;base64`` scripts, decoded
    (a WordPress optimiser inlines Ninja Forms' configuration so)."""
    texts: list[str] = []
    for script in tree.css("script"):
        src = (script.attributes.get("src") or "").strip()
        if src.startswith("data:text/javascript;base64,"):
            try:
                texts.append(
                    base64.b64decode(src.split(",", 1)[1][:400_000]).decode("utf-8", "ignore")
                )
            except (ValueError, binascii.Error):
                continue
        elif not src:
            texts.append(script.text() or "")
    return texts


def _ninja_message_form(tree: LexborHTMLParser) -> bool:
    """A Ninja Forms container whose configuration asks for a message (a
    text area) and an address."""
    for text in _script_texts(tree):
        if "nfForms" not in text:
            continue
        types = {match.group(1) for match in _NF_TYPES.finditer(text)}
        if types == {"textarea", "email"}:
            return True
    return False


def _formless_message_form(textarea: LexborNode) -> LexborNode | None:
    """The wrapper of a text area outside any <form> that holds an address
    field and a send button (a form built of <div>s posted by script), or
    None. Nothing about it may say comment, search or newsletter."""
    if _NOT_MESSAGE.search(
        " ".join(textarea.attributes.get(n) or "" for n in ("id", "name", "class"))
    ):
        return None
    current = textarea.parent
    for _ in range(_FORMLESS_DEPTH):
        if current is None or current.tag in ("body", "html", "form"):
            return None
        if _NOT_MESSAGE.search(_marks(current)):
            return None
        address = current.css_first("input[type=email], input[name*=email], input[name*=Email]")
        button = current.css_first("button, input[type=submit]")
        if address is not None and button is not None:
            if current.css_first("input[type=password]") is not None:
                return None
            return current
        current = current.parent
    return None


def _in_form(node: LexborNode) -> bool:
    current = node.parent
    while current is not None:
        if current.tag == "form":
            return True
        current = current.parent
    return False


def _heading_before(node: LexborNode) -> tuple[str, str]:
    """The nearest heading (h1–h4) above `node`, in its earlier siblings or
    theirs of a wrapper up to `_CONTACT_MARK_DEPTH` levels up, and the text
    between that heading and `node` (an intro such as "After you submit,
    the payment details appear"), at most 600 characters. Empty strings
    when there is no such heading."""
    current: LexborNode | None = node
    between: list[str] = []
    for _ in range(_CONTACT_MARK_DEPTH + 1):
        if current is None or current.tag in ("body", "html"):
            return "", ""
        sibling = current.prev
        while sibling is not None:
            if sibling.tag in ("h1", "h2", "h3", "h4"):
                return sibling.text(strip=True), " ".join(reversed(between))[:600]
            if not sibling.tag.startswith(("-", "_", "!")):
                headings = sibling.css("h1, h2, h3, h4")
                if headings:
                    return headings[-1].text(strip=True), " ".join(reversed(between))[:600]
                between.append(sibling.text(separator=" ", strip=True))
            sibling = sibling.prev
        current = current.parent
    return "", ""


#: A form for something other than writing to the society: a registration,
#: a sign-up, a booking, an application, a payment.
_NOT_CONTACT_PURPOSE = re.compile(
    r"\b(register(ing)?|registration|sign(ing)?[ -]?up|book(ing)?|apply|applications?|"
    r"payments?|pay|tickets?|subscribe|newsletter)\b",
    re.I,
)
#: Words of an intro under a contact heading that still make the form a
#: registration or a purchase ("the payment details appear after you submit").
_PAYMENT_INTRO = re.compile(r"\b(payments?|registration|register for|tickets?)\b", re.I)


def _contact_marked(node: LexborNode) -> bool:
    """A message form (or its builder block) that the page marks as its
    contact form: its id, name or action, a wrapper's id up to
    `_CONTACT_ID_DEPTH` levels up (``section#contact``, ``div#contact-us``;
    not an id a form plugin gives every form), or the heading above it. A
    form whose heading or intro speaks of registering, signing up, booking,
    applying or paying is not, nor is one for would-be sponsors or partners."""
    marks = [" ".join(node.attributes.get(n) or "" for n in ("id", "name", "action"))]
    current = node.parent
    for _ in range(_CONTACT_ID_DEPTH):
        if current is None or current.tag in ("body", "html"):
            break
        own_id = current.attributes.get("id") or ""
        if not _PLUGIN_FORM_ID.match(own_id):
            marks.append(own_id)
        current = current.parent
    heading, intro = _heading_before(node)
    heading = heading if len(heading) <= _MAX_HEADING else ""
    if any(_SPONSOR_FORM.search(mark) for mark in [*marks, heading]):
        return False
    if _NOT_CONTACT_PURPOSE.search(heading) or _PAYMENT_INTRO.search(intro):
        return False
    return any(_CONTACT_MARK.search(mark) for mark in marks) or bool(CONTACT_TEXT.search(heading))


def _list_signup(form: LexborNode) -> bool:
    """A form with no text area that its own words or the words just above
    it call a newsletter or mailing-list sign-up ("Subscribe to our
    newsletter"): the mail reader's (`_signup_forms`), not a message form,
    whatever one-line fields a builder hides in it."""
    if form.css_first("textarea") is not None:
        return False
    return bool(_SIGNUP_LABEL.search(_form_label(form)[1]))


def _read_message_forms(tree: LexborHTMLParser, page: Page) -> None:
    """Set `page.message_form` and `page.contact_form_marked` from the page's
    <form>s and the builders' script-rendered forms."""
    found: list[LexborNode] = [
        form for form in tree.css("form") if _is_message_form(form) and not _list_signup(form)
    ]
    found += tree.css(
        "div.wp-block-jetpack-contact-form, div.wp-block-jetpack-contact-form-container"
    )
    found += [b for b in tree.css(".sqs-block-form") if _squarespace_message_block(b)]
    if tree.css_first(".nf-form-cont") is not None and _ninja_message_form(tree):
        found += tree.css(".nf-form-cont")
    for textarea in tree.css("textarea"):
        if not _in_form(textarea):
            wrapper = _formless_message_form(textarea)
            if wrapper is not None:
                found.append(wrapper)
    page.message_form = bool(found)
    page.contact_form_marked = any(_contact_marked(node) for node in found)
    # A sponsors' or partners' page ("Partner with us"): its form is for
    # would-be partners first, whatever its marks say.
    page.partner_page = bool(
        _SPONSOR_FORM.search(unquote(urlsplit(page.url).path)) or _SPONSOR_TITLE.search(page.title)
    )


def _hidden_email_toggles(tree: LexborHTMLParser) -> int:
    """Links or buttons that show the addresses only to a script ("[Show
    Emails]"): the site hides them, counted like obfuscated addresses (never
    read or guessed)."""
    return sum(
        1
        for node in tree.css("a, button")
        if _EMAIL_TOGGLE.match(_SPACES.sub(" ", node.text(strip=True)))
    )


# --- end contact forms the builders render by script ---------------------------------------


# --- mailing-list sign-up (mail package) ---------------------------------------------------------

#: The most context kept for a "here" anchor, and of a sign-up form's label.
MAX_CONTEXT = 300
#: Elements whose text is a sentence or a short block around an anchor.
_CONTEXT_BLOCKS = frozenset(
    {
        "p",
        "li",
        "td",
        "th",
        "dd",
        "dt",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "figcaption",
        "label",
    }
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")


def _flat(text: str) -> str:
    return _SPACES.sub(" ", " ".join(text.split())).strip()


def link_context(anchor: LexborNode, text: str) -> str:
    """The sentence holding an anchor that says nothing itself: the text of
    its nearest block (a paragraph, list item, cell, heading), or of a
    wrapper of at most `MAX_CONTEXT` characters; in a longer block only the
    sentence with the anchor's text."""
    current = anchor.parent
    for _ in range(6):
        if current is None or current.tag in ("body", "html"):
            return ""
        block = _flat(current.text(separator=" "))
        if current.tag in _CONTEXT_BLOCKS or (
            current.tag in ("div", "section", "span", "article") and len(block) > len(text) + 10
        ):
            if len(block) <= MAX_CONTEXT:
                return block
            if text:
                for sentence in _SENTENCE_END.split(block):
                    if text in sentence:
                        return sentence[:MAX_CONTEXT]
            return ""
        current = current.parent
    return ""


@dataclass(frozen=True)
class SignupForm:
    """A form on the page to sign up to a mailing list or newsletter."""

    #: The form's ``action`` as an absolute http(s) URL, or None (a form a
    #: script posts, or one that posts to the page itself).
    action: str | None
    #: What the text just before the form and the form say (`_form_label`).
    label: str
    region: str
    #: Mailchimp for WordPress, a Mailchimp embed or a list-manage action.
    mailchimp: bool = False


#: A form's own id, class, name or action that says it is a list sign-up.
_SIGNUP_MARKS = re.compile(
    r"mc4wp|mc-embedded|mailchimp|list-manage|mailpoet|newsletter|subscri|sib-form|ml-form|"
    r"mailing|mailerlite|emailoctopus",
    re.I,
)
#: Wrappers and forms that are no list sign-up: search, comments, log-in,
#: shop, and WordPress.com's hidden action bar ("Want updates?").
_NOT_SIGNUP_MARKS = re.compile(
    r"search|comment|actnbr|no-display|login|log-in|signin|sign-in|checkout|cart|woocommerce|"
    r"password|register|booking",
    re.I,
)
#: A Jetpack "follow this blog" form: a list sign-up only where it says so.
_JETPACK = re.compile(
    r"subscribe\.wordpress\.com|wordpress\.com/email-subscriptions|jetpack|"
    r"subscribe-blog",
    re.I,
)
#: What a sign-up form's label says.
_SIGNUP_LABEL = re.compile(
    MAILING_TEXT.pattern + r"|\bsubscribe\b|\bsign ?up (to|for) (our )?(updates|news|emails?)\b|"
    r"\bbe the first to know\b|\bstay (up to date|in the loop)\b",
    re.I,
)
#: A form about something other than a list (an event's tickets, an RSVP).
_NOT_SIGNUP_LABEL = re.compile(
    r"\b(tickets?|register for|rsvp|book(ing)? (now|a|your|tickets?)|log ?in|password|alumn(i|ae)|"
    r"committee)\b",
    re.I,
)
#: A form to join the society itself ("Membership form", "Become a member").
_MEMBERSHIP_FORM = re.compile(
    r"\b(membership (form|application|sign[ -]?up)|become a member|"
    r"join (the|our) (society|club|team))\b",
    re.I,
)
_EMAIL_INPUT = (
    "input[type=email], input[name*=email i], input[id*=email i], input[placeholder*=email i]"
)


#: An element the page hides (an editor's notice, a honeypot field).
_HIDDEN = re.compile(r"--hidden|\bhidden\b|display:\s*none|\btrue\b", re.I)


def _attrs(node: LexborNode, *names: str) -> str:
    """The values of `node`'s attributes `names`, joined by spaces."""
    return " ".join(node.attributes.get(name) or "" for name in names)


def _ancestor_marks(form: LexborNode, depth: int = 5) -> str:
    marks: list[str] = []
    current = form.parent
    for _ in range(depth):
        if current is None or current.tag in ("body", "html"):
            break
        marks.append(_attrs(current, "id", "class", "aria-label", "data-definition-name"))
        current = current.parent
    return " ".join(marks)


def _form_words(form: LexborNode) -> tuple[list[str], str]:
    """The pieces of text just before the form, nearest last, and the form's
    own words (its text, placeholders, button values and aria-label). The
    text before is that of the form's earlier siblings or, when it has none,
    of the nearest of up to four wrappers that has some (a heading and a
    sentence above a form builder's widget), about `MAX_CONTEXT` characters."""
    own = [_flat(form.text(separator=" "))]
    for node in form.css("input[type=submit], input[placeholder], button"):
        own.append(node.attributes.get("value") or node.attributes.get("placeholder") or "")
    own.append(form.attributes.get("aria-label") or "")
    before: list[str] = []
    current: LexborNode | None = form
    for _ in range(5):
        if current is None or current.tag in ("body", "html") or before:
            break
        sibling = current.prev
        size = 0
        while sibling is not None and size < MAX_CONTEXT:
            if sibling.tag not in ("-text", "script", "style", "-comment", "form") and not (
                _HIDDEN.search(_attrs(sibling, "class", "style", "aria-hidden"))
            ):
                piece = _flat(sibling.text(separator=" "))
                if piece:
                    before.insert(0, piece)
                    size += len(piece)
            sibling = sibling.prev
        current = current.parent
    return before, _flat(" ".join(own))[:MAX_CONTEXT]


def _form_label(form: LexborNode) -> tuple[str, str]:
    """``(label, nearest)``: the text before the form and its own words
    (`_form_words`), and only the nearest piece before it with its own
    words — what a reason to leave a form out must be read in (an alumni
    sentence two paragraphs up is not about the form)."""
    before, own = _form_words(form)
    label = f"{_flat(' '.join(before))[-MAX_CONTEXT:]} {own}".strip()
    nearest = f"{before[-1][-MAX_CONTEXT:] if before else ''} {own}".strip()
    return label, nearest


def _has_email_field(form: LexborNode) -> bool:
    """An address field: an email input, an input named for an address, or a
    text input under a label that says email (Weebly's numbered fields)."""
    if form.css_first(_EMAIL_INPUT) is not None:
        return True
    return form.css_first("input[type=text], input:not([type])") is not None and any(
        re.search(r"\be-?mail\b", label.text(), re.I) for label in form.css("label")
    )


def _unconfigured(form: LexborNode) -> bool:
    """A Squarespace newsletter block whose owner never gave it a place to
    store addresses: its editor's notice ("needs a storage option") shows."""
    current = form.parent
    for _ in range(5):
        if current is None or current.tag in ("body", "html"):
            return False
        if "sqs-block-newsletter" in (current.attributes.get("class") or ""):
            banner = current.css_first(".newsletter-form-banner")
            return banner is not None and "--hidden" not in (banner.attributes.get("class") or "")
        current = current.parent
    return False


def _signup_forms(tree: LexborHTMLParser, url: str) -> list[SignupForm]:
    """Forms to join a mailing list or newsletter: an address field, no text
    area or password, not a search, comment, log-in or shop form; and either
    a list host's action (Sympa, Mailchimp), or a sign-up mark on the form
    (Mailchimp for WordPress, MailPoet, "newsletter", "subscribe"), or
    mailing-list words in the form or the text just before it ("Sign up to
    our mailing list"). A Jetpack blog-follow form counts only when its
    words say mailing list or newsletter, and no form whose words speak of
    tickets, an RSVP or an alumni list counts, nor a membership form whose
    own words do not say mailing list. A hosted form embedded in the
    page (an ``<iframe>``) counts when the text before it says mailing list;
    its ``action`` is then the form's URL."""
    found: list[SignupForm] = []
    for frame in tree.css("iframe[src]"):
        # A hosted form embedded under words that call it the mailing list
        # ("Join our society mailing list … below").
        src = urljoin(url, (frame.attributes.get("src") or "").strip())
        if not is_form_service(src):
            continue
        label, nearest = _form_label(frame)
        if MAILING_TEXT.search(label) and not _NOT_SIGNUP_LABEL.search(nearest):
            found.append(SignupForm(src, label, region_of(frame)))
    for form in tree.css("form"):
        if form.css_first("textarea, input[type=password]") is not None:
            continue
        if not _has_email_field(form):
            continue
        own = _attrs(form, "id", "class", "name", "action", "data-name")
        if _NOT_SIGNUP_MARKS.search(own) or _NOT_SIGNUP_MARKS.search(_ancestor_marks(form, 3)):
            continue
        raw_action = (form.attributes.get("action") or "").strip()
        action = None
        if raw_action and not raw_action.startswith(("#", "javascript:")):
            absolute = urljoin(url, raw_action)
            if urlsplit(absolute).scheme in ("http", "https"):
                action = absolute
        if _unconfigured(form):
            continue
        label, nearest = _form_label(form)
        if _NOT_SIGNUP_LABEL.search(nearest):
            continue
        own_words = _form_words(form)[1]
        if _MEMBERSHIP_FORM.search(nearest) and not MAILING_TEXT.search(own_words):
            continue  # a membership form under a benefits list that names a newsletter
        wrapper = _ancestor_marks(form)
        # The form itself says it is a list sign-up: a list host's action, or
        # its id, class or action (a builder's widget name is weaker).
        marked = (action is not None and mailing_list_of(action) is not None) or bool(
            _SIGNUP_MARKS.search(_attrs(form, "id", "class", "action"))
        )
        if _JETPACK.search(f"{own} {wrapper}"):
            signup = bool(MAILING_TEXT.search(label))
        elif marked:
            signup = True
        elif CONTACT_TEXT.search(label) and not MAILING_TEXT.search(label):
            signup = False  # a "subscribe" box under "Contact us"
        else:
            signup = bool(_SIGNUP_LABEL.search(label))
        if not signup:
            continue
        mailchimp = bool(
            re.search(r"mc4wp|mc-embedded|mailchimp|list-manage", f"{own} {wrapper}", re.I)
        )
        found.append(SignupForm(action, label, region_of(form), mailchimp))
    return found


# --- end mailing-list sign-up ------------------------------------------------------------------


# --- platform ------------------------------------------------------------------------------

_GENERATOR = re.compile(r'<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)', re.I)

#: (needle in the HTML, lower case) → platform, in order.
_MARKERS: tuple[tuple[str, str], ...] = (
    ("static.wixstatic.com", "wix"),
    ("wix.com website builder", "wix"),
    ("static1.squarespace.com", "squarespace"),
    ("this is squarespace", "squarespace"),
    ("wp-content/", "wordpress"),
    ("wp-includes/", "wordpress"),
    ("data-wf-site", "webflow"),
    ("cdn.prod.website-files.com", "webflow"),
    ("framerusercontent.com", "framer"),
    ("weebly.com", "weebly"),
    ("cdn.shopify.com", "shopify"),
    ("drupal.settings", "drupal"),
    ("data-drupal", "drupal"),
    ("__next_data__", "nextjs"),
    ("/_next/static", "nextjs"),
    ("__sveltekit", "sveltekit"),
    ("data-sveltekit", "sveltekit"),
    ("astro-island", "astro"),
    ("/_astro/", "astro"),
    ("ghost-", "ghost"),
    ("joomla", "joomla"),
)
_HOSTS: tuple[tuple[str, str], ...] = (
    ("sites.google.com", "google_sites"),
    ("github.io", "github_pages"),
    ("notion.site", "notion"),
    ("carrd.co", "carrd"),
    ("linktr.ee", "linktree"),
    ("wordpress.com", "wordpress_com"),
)


def detect_platform(url: str, html: str) -> str | None:
    """The site builder or framework a page was made with, from its host,
    ``<meta name="generator">`` and tell-tale asset paths. None if unknown."""
    host = urlsplit(url).netloc.lower()
    for needle, platform in _HOSTS:
        if host.endswith(needle):
            return platform
    generator = _GENERATOR.search(html[:50_000])
    if generator:
        value = generator.group(1).lower()
        for needle, platform in (
            ("wordpress.com", "wordpress_com"),
            ("wordpress", "wordpress"),
            ("wix", "wix"),
            ("squarespace", "squarespace"),
            ("drupal", "drupal"),
            ("jekyll", "jekyll"),
            ("hugo", "hugo"),
            ("astro", "astro"),
            ("ghost", "ghost"),
            ("joomla", "joomla"),
            ("webflow", "webflow"),
            ("hexo", "hexo"),
            ("mkdocs", "mkdocs"),
        ):
            if needle in value:
                return platform
    lowered = html.lower()
    for needle, platform in _MARKERS:
        if needle in lowered:
            return platform
    if '<div id="root"></div>' in lowered or '<div id="app"></div>' in lowered:
        return "spa"
    return None


__all__ = [
    "Link",
    "Page",
    "SignupForm",
    "detect_platform",
    "parse_page",
    "region_of",
    "robots_directives",
]
