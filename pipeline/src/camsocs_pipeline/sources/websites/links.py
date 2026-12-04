"""Deterministic reading of a society site's links (§11, §13–15) — what is
special to a website. What a link or address *is* (socials, emails, the CRSid
rule) is decided once, in `sources.links` (`social_link`, `classify_email`).

- **Feeds** (`feed_of`): ICS / webcal, Google Calendar ids, Luma calendars,
  talks.cam list ids (stored as ids only: talks.cam content is never fetched
  here, §6), Camdram society slugs, ticketing organiser pages (Fixr, Ticket
  Tailor, Eventbrite, Dice, TicketSource, Youni, Skiddle — links only, §15).
- **Mailing lists** (`mailing_list_of`): Sympa (``lists.cam.ac.uk``, and its
  old Mailman pages by list name), other Mailman servers (SRCF), Mailchimp,
  Google Groups and newsletter services' sign-up pages; a hosted form the
  anchor (or, for a "here" anchor, its sentence) calls a mailing-list
  sign-up (`mailing_list_form`); a Ghost site's ``#/portal`` sign-up.
- **Join and termcard links** by what the anchor says.
- **Chat channels** (`chat_invite`): invite links only (WhatsApp group or
  channel, Discord invite, Telegram, Slack, GroupMe). Only the platform is
  kept (data-model `chatChannels`); a ``wa.me/<number>`` is a person's phone.
- **Contact forms** (`is_contact_form_link`): a form service link whose anchor
  says contact / get in touch / message / enquiries.
- `NOT_SOCIETY_HANDLES`: accounts a society site links that are not the
  society's (the University, the SU, the site builder).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit

from camsocs_pipeline.sources.sympa import is_public_name


def _host(url: str) -> str:
    host = urlsplit(url).netloc.lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def _segments(url: str) -> list[str]:
    return [unquote(part) for part in urlsplit(url).path.split("/") if part]


def _clean(url: str) -> str:
    """Scheme + host + path, without query or fragment or trailing slash."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    return f"https://{parts.netloc.lower()}{path}"


#: Handles that belong to the University, the SU or a platform, not a society.
NOT_SOCIETY_HANDLES = frozenset(
    {
        "cambridgesu",
        "cambridge_su",
        "cambridgeuniversity",
        "cambridge_uni",
        "cambridgeuni",
        "uniofcam",
        "universityofcambridge",
        "university-of-cambridge",
        "camunivsport",
        "sportcambridge",
        "cambridgesport",
        "wix",
        "squarespace",
        "wordpress",
        "wordpressdotcom",
        "linktree",
        "linktree_",
    }
)


# --- feeds and ticketing ---------------------------------------------------------------------

TICKETING_HOSTS = (
    "fixr.co",
    "tickettailor.com",
    "buytickets.at",
    "eventbrite.co.uk",
    "eventbrite.com",
    "dice.fm",
    "link.dice.fm",
    "ticketsource.co.uk",
    "youni.co.uk",
    "skiddle.com",
    "ents24.com",
)


@dataclass(frozen=True)
class Feed:
    """An orgInternal identifier: ``kind`` is the `OrgInternalPatch` field."""

    kind: str
    value: str


def feed_of(url: str) -> Feed | None:
    parts = urlsplit(url)
    host = _host(url)
    path = parts.path
    lowered = url.lower()
    if lowered.startswith("webcal://") or path.lower().endswith(".ics"):
        return Feed("ics_urls", "https://" + url.split("://", 1)[1])
    if host == "calendar.google.com":
        query = parse_qs(parts.query)
        source = query.get("src") or query.get("cid")
        if source:
            return Feed("google_calendar_ids", source[0])
        match = re.search(r"/calendar/ical/([^/]+)/", path)
        if match:
            return Feed("google_calendar_ids", unquote(match.group(1)))
        return None
    if host in ("lu.ma", "luma.com"):
        segments = _segments(url)
        if host == "api.lu.ma" or (segments and segments[0] == "ics"):
            calendar = parse_qs(parts.query).get("id")
            return Feed("luma_calendar_ids", calendar[0]) if calendar else None
        if len(segments) == 1 and not re.fullmatch(r"[a-z0-9]{8}", segments[0]):
            # lu.ma/<calendar-slug>; an 8-character id is a single event.
            return Feed("luma_calendar_ids", segments[0])
        return None
    if host == "api.lu.ma":
        calendar = parse_qs(parts.query).get("id")
        return Feed("luma_calendar_ids", calendar[0]) if calendar else None
    if host == "talks.cam.ac.uk":
        match = re.search(r"/(?:show/\w+|list)/(\d+)", path) or re.search(
            r"[?&]id=(\d+)", "?" + parts.query
        )
        return Feed("talks_list_ids", match.group(1)) if match else None
    if host == "camdram.net":
        segments = _segments(url)
        if len(segments) >= 2 and segments[0] == "societies":
            return Feed("camdram_slug", segments[1])
        return None
    if any(host == h or host.endswith("." + h) for h in TICKETING_HOSTS):
        return Feed("ticketing_urls", _clean(url))
    return None


#: Mailman list pages: ``/mailman/listinfo|subscribe/<list>`` (Mailman 2) and
#: ``/mailman3/lists/<list>`` or ``/postorius/lists/<list>`` (Mailman 3).
_MAILMAN = re.compile(
    r"^/(?:mailman/(?:listinfo|subscribe)|mailman3/lists|postorius/lists)/([A-Za-z0-9][\w.@+-]*)/?$"
)
#: Hosts that exist to collect newsletter sign-ups, with the paths that are a
#: sign-up page (``""`` = the publication's root). Platform ``other``.
_NEWSLETTER_HOSTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("eo.page", re.compile(r"^/[\w-]+")),  # EmailOctopus landing pages
    ("emailoctopus.com", re.compile(r"^/lists/[\w-]+")),
    ("sender.net", re.compile(r"^/forms/[\w-]+")),
    ("sibforms.com", re.compile(r"^/serve/[\w-]+")),  # Brevo
    ("landing.mailerlite.com", re.compile(r"^/webforms/[\w-]+")),
    ("preview.mailerlite.io", re.compile(r"^/forms/[\w-]+")),
    ("mailerpage.com", re.compile(r"^/?")),
    ("buttondown.email", re.compile(r"^/[\w-]+")),
    ("buttondown.com", re.compile(r"^/[\w-]+")),
    ("beehiiv.com", re.compile(r"^/?(subscribe/?)?$")),
    ("substack.com", re.compile(r"^/?(subscribe/?)?$")),
)
#: Of those, hosts where anyone's newsletter lives (a member's own blog, a
#: national body's), so a link names the society's only when it says so.
_SHARED_NEWSLETTER_HOSTS = ("substack.com", "beehiiv.com", "buttondown.email", "buttondown.com")
#: List names that are not a public sign-up (a committee's, the alumni's).
_NOT_PUBLIC_LIST = re.compile(
    r"(?:^|[-_.])(committee|comm|exec|execs|officers?|admin|owners?|test|internal|staff|"
    r"council|alumn(?:i|ae|us|a)|treasurer|president|secretary)(?:[-_.]|$)",
    re.I,
)


def _newsletter_page(url: str) -> str | None:
    """The sign-up page `url` is on a newsletter host, or None."""
    host = _host(url)
    path = urlsplit(url).path
    for domain, paths in _NEWSLETTER_HOSTS:
        if host == domain or host.endswith("." + domain):
            if domain in ("substack.com", "beehiiv.com") and host in (domain, "www." + domain):
                # substack.com/@handle is a person's or publication's profile.
                if domain == "substack.com" and re.match(r"^/@[\w.-]+/?$", path):
                    return _clean(url)
                return None
            return _clean(url) if paths.match(path) else None
    return None


def mailing_list_of(url: str) -> tuple[dict[str, str], str | None] | None:
    """``({platform, signupUrl}, sympa list name or None)`` for a sign-up link.

    - Sympa on ``lists.cam.ac.uk``: ``/sympa/subscribe|info|subrequest/<list>``.
    - The University's old Mailman pages, ``lists.cam.ac.uk/mailman/listinfo/
      <list>``: the lists moved to Sympa under the same name, and the old page
      now redirects to Sympa's home page, so it is no sign-up page. The value
      is ``{platform: sympa}`` without a URL, and the name is returned for the
      caller to check against the public list search (`sources.sympa`): only
      a listed public list is kept, with the search's own link.
    - Any other Mailman list page (SRCF's ``lists.srcf.net``, a society's own
      server): ``other``, the page as linked. Such a host carries many groups'
      lists, so the caller checks that the link is the society's
      (`shared_list_host`). Never fetched (SRCF's pages sit behind its login).
    - Mailchimp, Google Groups, and newsletter services (EmailOctopus,
      Substack, Sender, Brevo, MailerLite, Buttondown, beehiiv).
    """
    host = _host(url)
    segments = _segments(url)
    path = urlsplit(url).path
    if host == "lists.cam.ac.uk" and "sympa" in segments:
        index = segments.index("sympa")
        if len(segments) > index + 2 and segments[index + 1] in ("subscribe", "info", "subrequest"):
            name = segments[index + 2]
            return {"platform": "sympa", "signupUrl": _clean(url)}, name
        return None
    mailman = _MAILMAN.match(path)
    if mailman:
        name = mailman.group(1).lower()
        if host == "lists.cam.ac.uk":
            if is_public_name(name):
                return {"platform": "sympa"}, name
            return None
        if _NOT_PUBLIC_LIST.search(name):
            return None
        # As linked, only without its fragment: a society's own Mailman
        # server may answer on http only.
        return {"platform": "other", "signupUrl": url.split("#", 1)[0]}, None
    if host == "lists.cam.ac.uk":
        return None
    if host.endswith("list-manage.com") and "subscribe" in urlsplit(url).path:
        return {"platform": "mailchimp", "signupUrl": url.split("#", 1)[0]}, None
    if host in ("eepurl.com", "mailchi.mp"):
        return {"platform": "mailchimp", "signupUrl": _clean(url)}, None
    if host == "groups.google.com" and segments[:1] == ["g"] and len(segments) > 1:
        return {"platform": "google_group", "signupUrl": _clean(url)}, None
    page = _newsletter_page(url)
    if page is not None:
        return {"platform": "other", "signupUrl": page}, None
    return None


def shared_list_host(url: str) -> bool:
    """A sign-up link on a host that carries anyone's lists or newsletters (a
    Mailman server other than the University's, Substack, beehiiv,
    Buttondown): it is the society's only when its anchor says it is a
    mailing list or its name is the society's (`enrich`)."""
    host = _host(url)
    if host != "lists.cam.ac.uk" and _MAILMAN.match(urlsplit(url).path):
        return True
    return any(host == d or host.endswith("." + d) for d in _SHARED_NEWSLETTER_HOSTS)


def list_name_of(url: str) -> str:
    """The list or publication name a sign-up link carries (the Mailman list,
    the Substack subdomain), lower case, for matching the society's name."""
    match = _MAILMAN.match(urlsplit(url).path)
    if match:
        return match.group(1).lower()
    host = _host(url)
    segments = _segments(url)
    if segments and host.split(".")[0] in ("substack", "buttondown"):
        return segments[0].lstrip("@").lower()
    return host.split(".")[0]


#: Anchor or nearby text that says a link or form is for a mailing list.
MAILING_TEXT = re.compile(
    r"\b(mailing[ -]?lists?|e-?mail(ing)?[ -]lists?|mail ?lists?|newsletters?|"
    r"e-?mail (bulletin|updates)|weekly (e-?mail|bulletin))\b",
    re.I,
)
#: `MAILING_TEXT` or "subscribe": enough on a hosted form or a list's own page,
#: never alone on an ordinary link (a YouTube or calendar "subscribe").
_SIGNUP_TEXT = re.compile(MAILING_TEXT.pattern + r"|\bsubscri(be|ption)\b", re.I)
#: A list that is not the public's: alumni, committee, parents, volunteers,
#: applications.
_NOT_PUBLIC_TEXT = re.compile(
    r"\b(alumn(i|ae|us|a)|committee|parents?|volunteers?|applications?|apply|exec)\b", re.I
)
#: An anchor that says nothing of its own ("here", "click here", "this form",
#: "the link", a bare URL): then the sentence around it is what says what the
#: link is (`page.link_context`). One predicate for every reader of
#: `Link.context` (mailing lists, contact forms); `is_generic_anchor` adds
#: the empty anchor and a URL written without its scheme.
GENERIC_ANCHOR = re.compile(
    r"^\W*((click|tap) )?(here|this( google)?( form| link)?|(the )?link|"
    r"(the |google |sign[ -]?up )?form|sign[ -]?up|subscribe|(https?://|www\.)\S*)?\W*$",
    re.I,
)
#: A sentence about joining the society itself, not only its list.
_MEMBERSHIP_TEXT = re.compile(
    r"\b(member(ship)?|become a member|join (the|our) (society|club|team))\b", re.I
)


#: A list name for members, seniors or the current squad only
#: (``ncbc-members``, ``larp-members``): no public sign-up.
_MEMBERS_LIST = re.compile(r"(?:^|[-_.])(members?|seniors?|current)(?:[-_.]|$)", re.I)
#: Words that say a list is for members only ("the NCBC seniors' mailing
#: list", "a mailing list … to which members can post", "members only").
_MEMBERS_TEXT = re.compile(
    r"\b((members|seniors)['\u2019]? ((e-?)?mail(ing)? )?list|members[ -]only|"
    r"(current|existing|paid[ -]up) members|to which (our )?members|for (our )?members)\b",
    re.I,
)


def members_only(name: str, text: str = "", context: str = "") -> bool:
    """Whether a list is for members only by its name or by what its anchor
    or sentence says (`enrich` ranks such a list below a public sign-up)."""
    if name and _MEMBERS_LIST.search(name):
        return True
    return bool(_MEMBERS_TEXT.search(f"{text} {context}"))


def is_generic_anchor(url: str, text: str) -> bool:
    """An anchor that does not say what the link is: empty, the URL itself,
    or "here" / "click here" / "this form"."""
    stripped = text.strip()
    if not stripped:
        return True
    bare = re.sub(r"^https?://(www\.)?", "", stripped.rstrip("/"), flags=re.I)
    if bare and bare.lower() in url.lower():
        return True
    return bool(GENERIC_ANCHOR.match(stripped))


def mailing_list_form(url: str, text: str, context: str = "") -> dict[str, str] | None:
    """``{platform: other, signupUrl}`` for a hosted form (Google Forms,
    Microsoft Forms, Jotform, Typeform, Tally) that is a mailing-list sign-up:
    its anchor says mailing list, newsletter or subscribe ("Join our mailing
    list!", "MAILING LIST"); or the anchor says nothing ("here", "this form")
    and the sentence holding it says mailing list ("Click here to sign up for
    our mailing list"), and that sentence is not about membership. Never an
    alumni, committee or volunteers' list, nor an application form."""
    if not is_form_service(url):
        return None
    if _SIGNUP_TEXT.search(text):
        said = text
    elif context and is_generic_anchor(url, text):
        if not MAILING_TEXT.search(context) or _MEMBERSHIP_TEXT.search(context):
            return None
        said = context
    else:
        return None
    if _NOT_PUBLIC_TEXT.search(said):
        return None
    return {"platform": "other", "signupUrl": url.split("#", 1)[0]}


def says_mailing_list(text: str, context: str = "", url: str = "") -> bool:
    """The anchor says it is a mailing-list or newsletter sign-up, or the
    anchor says nothing and the sentence around it does (and is not about an
    alumni or committee list)."""
    if _SIGNUP_TEXT.search(text):
        return not _NOT_PUBLIC_TEXT.search(text)
    if context and is_generic_anchor(url, text):
        return bool(MAILING_TEXT.search(context)) and not _NOT_PUBLIC_TEXT.search(context)
    return False


def ghost_portal_signup(url: str, text: str, site_host: str) -> dict[str, str] | None:
    """A Ghost site's member and newsletter sign-up: a link on the site's own
    host to ``#/portal`` (Ghost's sign-up overlay) whose anchor says subscribe
    or sign up. The link is stored as given."""
    parts = urlsplit(url)
    if _host(url) != site_host.removeprefix("www.") or not parts.fragment.startswith("/portal"):
        return None
    if not re.search(r"\b(subscribe|sign ?up)\b", text, re.I):
        return None
    return {"platform": "other", "signupUrl": url}


_JOIN_TEXT = re.compile(
    r"\b(join( us| now| the club| the society)?|become a member|membership|sign ?up|register)\b",
    re.I,
)
_FORM_HOSTS = ("docs.google.com", "forms.gle", "forms.office.com", "jotform.com", "typeform.com")
#: Form services a contact link may lead to (`_FORM_HOSTS` and a few more).
_CONTACT_FORM_HOSTS = (*_FORM_HOSTS, "tally.so")
CONTACT_TEXT = re.compile(
    r"\b(contact( us| form| the (committee|society|club))?|get in touch|send (us )?a message|"
    r"message us|enquir(y|ies)|inquir(y|ies))\b",
    re.I,
)


def is_join_link(url: str, text: str) -> bool:
    """A link whose anchor says "join" / "membership" and that leads to a form
    or the SU's membership shop. A form whose anchor says it is for the
    mailing list ("Sign up to our mailing list!") is the list's sign-up
    (`mailing_list_form`), unless the anchor also speaks of membership."""
    if not _JOIN_TEXT.search(text):
        return False
    if MAILING_TEXT.search(text) and not _MEMBERSHIP_TEXT.search(text):
        return False
    host = _host(url)
    path = urlsplit(url).path.lower()
    if any(host == h or host.endswith("." + h) for h in _FORM_HOSTS):
        return "form" in path or host in ("forms.gle",)
    return host == "cambridgesu.co.uk" and ("/shop/" in path or "join" in path)


def is_form_service(url: str) -> bool:
    """A link to a hosted form (Google Forms, Microsoft Forms, Jotform, …)."""
    host = _host(url)
    path = urlsplit(url).path.lower()
    if not any(host == h or host.endswith("." + h) for h in _CONTACT_FORM_HOSTS):
        return False
    if host == "docs.google.com":
        return path.startswith("/forms/")
    return len(path.strip("/")) > 0


def is_contact_form_link(url: str, text: str) -> bool:
    """A hosted form whose anchor says it is for contacting the society."""
    return is_form_service(url) and bool(CONTACT_TEXT.search(text))


def chat_invite(url: str) -> str | None:
    """The chat platform an *invite* link joins (``whatsapp``, ``discord``,
    ``telegram``, ``slack``, ``groupme``), or None. A server's channel page
    (``discord.com/channels/…``), a platform's home page and a ``wa.me``
    phone link (one person's number) are no invite."""
    host = _host(url)
    path = urlsplit(url).path
    parts = [part for part in path.split("/") if part]
    if host == "chat.whatsapp.com" and parts:
        return "whatsapp"
    if host == "whatsapp.com" and len(parts) >= 2 and parts[0] == "channel":
        return "whatsapp"
    if host == "discord.gg" and parts:
        return "discord"
    if host in ("discord.com", "discordapp.com") and len(parts) >= 2 and parts[0] == "invite":
        return "discord"
    if host in ("t.me", "telegram.me") and parts and parts[0] not in ("share", "iv"):
        return "telegram"
    if host == "join.slack.com" and parts:
        return "slack"
    if host == "groupme.com" and parts and parts[0] == "join_group":
        return "groupme"
    return None


def is_termcard_link(url: str, text: str) -> bool:
    return bool(re.search(r"term ?card", f"{text} {url}", re.I))


__all__ = [
    "CONTACT_TEXT",
    "GENERIC_ANCHOR",
    "MAILING_TEXT",
    "NOT_SOCIETY_HANDLES",
    "TICKETING_HOSTS",
    "Feed",
    "chat_invite",
    "feed_of",
    "ghost_portal_signup",
    "is_contact_form_link",
    "is_form_service",
    "is_generic_anchor",
    "is_join_link",
    "is_termcard_link",
    "list_name_of",
    "mailing_list_form",
    "mailing_list_of",
    "members_only",
    "says_mailing_list",
    "shared_list_host",
]
