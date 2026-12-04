"""Deterministic reading of a society site's links (§11, §13–15) — what is
special to a website. What a link or address *is* (socials, emails, the CRSid
rule) is decided once, in `sources.links` (`social_link`, `classify_email`).

- **Feeds** (`feed_of`): ICS / webcal (and a site's own ``…/ical`` feed of
  its calendar or events listing), Google Calendar ids (also Google's older
  ``www.google.com/calendar/…`` address), Luma calendars,
  talks.cam list ids (stored as ids only: talks.cam content is never fetched
  here, §6), Camdram society slugs, ticketing organiser pages (Fixr, Ticket
  Tailor, Eventbrite, Dice, TicketSource, Youni, Skiddle — links only, §15).
- **Mailing lists** (`mailing_list_of`): Sympa (``lists.cam.ac.uk``), Mailchimp,
  Google Groups sign-up pages.
- **Join and termcard links** by what the anchor (or a term card's URL:
  ``MT26_term-card.png``) says; a blog's tag or archive page is no card.
- **Chat channels** (`chat_invite`): invite links only (WhatsApp group or
  channel, Discord invite, Telegram, Slack, GroupMe). Only the platform is
  kept (data-model `chatChannels`); a ``wa.me/<number>`` is a person's phone.
- **Contact forms** (`is_contact_form_link`, `contact_form_rank`): a form
  service link whose anchor says contact / get in touch / message /
  enquiries, or (a short anchor) questions / suggestions / feedback /
  complaints; for a "click here" anchor, its sentence says so.
- `NOT_SOCIETY_HANDLES`: accounts a society site links that are not the
  society's (the University, the SU, the site builder).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit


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


#: The page a site's ``…/ical`` feed segment sits under: the site's calendar or
#: events listing, not one event (Events Manager's ``/events/<event>/ical/``).
_ICAL_PARENTS = frozenset({"calendar", "calendars", "events", "feed", "feeds"})


def _ical_path(segments: list[str]) -> bool:
    for index, segment in enumerate(segments):
        if segment.lower() == "ical":
            return index == 0 or segments[index - 1].lower() in _ICAL_PARENTS
    return False


def feed_of(url: str) -> Feed | None:
    parts = urlsplit(url)
    host = _host(url)
    path = parts.path
    lowered = url.lower()
    if lowered.startswith("webcal://") or path.lower().endswith(".ics"):
        return Feed("ics_urls", "https://" + url.split("://", 1)[1])
    # Google's older calendar address, www.google.com/calendar/embed?src=….
    if host == "calendar.google.com" or (host == "google.com" and path.startswith("/calendar/")):
        query = parse_qs(parts.query)
        source = query.get("src") or query.get("cid")
        if source and "://" in source[0]:
            # "Add to Google Calendar" around another feed's URL, cut at
            # its first "&": no calendar id.
            return None
        if source:
            return Feed("google_calendar_ids", source[0])
        match = re.search(r"/calendar/ical/([^/]+)/", path)
        if match:
            return Feed("google_calendar_ids", unquote(match.group(1)))
        return None
    if host != "talks.cam.ac.uk" and _ical_path(_segments(url)):
        # A site's own subscription feed: ``/ical/all/``, ``/calendar/ical``
        # (talks.cam lists are kept as ids only, §6).
        return Feed("ics_urls", "https://" + url.split("://", 1)[1])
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


def mailing_list_of(url: str) -> tuple[dict[str, str], str | None] | None:
    """``({platform, signupUrl}, sympa list name or None)`` for a sign-up link."""
    host = _host(url)
    segments = _segments(url)
    if host == "lists.cam.ac.uk" and "sympa" in segments:
        index = segments.index("sympa")
        if len(segments) > index + 2 and segments[index + 1] in ("subscribe", "info", "subrequest"):
            name = segments[index + 2]
            return {"platform": "sympa", "signupUrl": _clean(url)}, name
        return None
    if host.endswith("list-manage.com") and "subscribe" in urlsplit(url).path:
        return {"platform": "mailchimp", "signupUrl": url.split("#", 1)[0]}, None
    if host in ("eepurl.com", "mailchi.mp"):
        return {"platform": "mailchimp", "signupUrl": _clean(url)}, None
    if host == "groups.google.com" and segments[:1] == ["g"] and len(segments) > 1:
        return {"platform": "google_group", "signupUrl": _clean(url)}, None
    return None


_JOIN_TEXT = re.compile(
    r"\b(join( us| now| the club| the society)?|become a member|membership|sign ?up|register)\b",
    re.I,
)
_FORM_HOSTS = (
    "docs.google.com",
    "forms.gle",
    "forms.office.com",
    # Microsoft Forms' newer domain.
    "forms.cloud.microsoft",
    "jotform.com",
    "typeform.com",
)
#: Form services a contact link may lead to (`_FORM_HOSTS` and a few more;
#: Airtable only for its shared forms, `is_form_service`).
_CONTACT_FORM_HOSTS = (*_FORM_HOSTS, "tally.so", "airtable.com")
CONTACT_TEXT = re.compile(
    r"\b(contact( us| form| the (committee|society|club))?|get in touch|send (us )?a message|"
    r"message us|enquir(y|ies)|inquir(y|ies)|"
    # "Send us your queries", "Ask us questions", "Submit questions to the
    # committee": only when said to us (a bare "submit your questions" is
    # often for a speaker or a panel).
    r"(submit|send) us (your |any )?(questions?|quer(y|ies))|"
    r"ask us (your |any )?(questions?|quer(y|ies)|anything)|"
    r"(submit|send) (your |any )?(questions?|quer(y|ies)) to (us|the committee|our committee)|"
    # "Questions/feedback to your MCR Committee", "Feedback for the committee".
    r"(questions?|feedback)( ?/ ?\w+)? (to|for) (the|your|our) (\w+ ){0,2}(committee|team|exec))\b",
    re.I,
)
#: A hosted form's anchor (short, `MAX_FEEDBACK_ANCHOR`) that offers a way
#: to write to the committee without saying "contact": questions,
#: suggestions, feedback, complaints, concerns, an anonymous form. Only for
#: form links, never a page's own text. (A welfare concern or an incident
#: report is no such form, `_NOT_CONTACT_FORM`.)
FEEDBACK_TEXT = re.compile(
    r"\b(questions?|suggestions?|feedback|complaints?|concerns?|"
    r"anonymous(ly)? (report|form|feedback|questions?)|"
    r"ask (us|the (committee|jcr|mcr|society|club)))\b",
    re.I,
)
MAX_FEEDBACK_ANCHOR = 40
_CONTACT_DETAILS = re.compile(r"\bcontact (info(rmation)?|details)\b", re.I)
#: A form that is no line to the committee whatever else its words say, at
#: every rank: one about an event, a speaker, a panel or a Q&A, a survey, a
#: registration or sign-up, an emergency contact, a welfare concern or an
#: incident (harassment, misconduct) report, or a college service
#: (catering, formal hall, the ball).
_NOT_CONTACT_FORM = re.compile(
    r"(?<![\w&])(events?|speakers?|panel(lists?)?|q ?(&|and) ?a|surveys?|"
    r"register(ing)?|registration|sign(ing)?[ -]?up|emergency|"
    r"welfare|incidents?|harassment|misconduct|bullying|safeguarding|"
    r"(catering|formal( hall)?|formals|ball|food|kitchens?|hall|accommodation|housing) "
    r"(feedback|suggestions?|complaints?))(?![\w&])",
    re.I,
)
#: "Suggestions for readings / speakers / topics": ideas for one activity,
#: not a line to the committee.
_SUGGESTIONS_FOR = re.compile(
    r"\bsuggest(ions?)? (for|of) (\w+ ){0,3}?"
    r"(readings?|books?|texts?|films?|speakers?|talks?|topics?|themes?|events?|songs?|music|"
    r"pieces?|plays?|trips?|socials?|venues?)\b",
    re.I,
)
#: In a link's sentence ("click here"), feedback wording counts only when
#: the sentence addresses the society or its committee ("feedback to the
#: committee", "send us your suggestions").
_ADDRESSED = re.compile(
    r"\b((to|for|with) (the|our|your) (\w+ ){0,2}(committee|exec|society|club|jcr|mcr|team)|"
    r"(send|give|tell) us|to us)\b",
    re.I,
)
#: An anchor that says nothing of its own ("click here", "this form", a bare
#: URL): what the link is for is read from its sentence (`Link.context`).
GENERIC_ANCHOR = re.compile(
    r"^\s*(click )?(here|this|link|this link|the link|form|this form|the form|"
    r"(https?://|www\.)\S*)?\s*[.!:]?\s*$",
    re.I,
)


def is_join_link(url: str, text: str) -> bool:
    """A link whose anchor says "join" / "membership" and that leads to a form
    or the SU's membership shop."""
    if not _JOIN_TEXT.search(text):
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
    if host == "airtable.com":
        # A shared form (``/shr…``) or a form view; never a base or a table.
        return path.startswith("/shr") or "/form" in path
    return len(path.strip("/")) > 0


def contact_form_rank(
    url: str, text: str, context: str = "", *, on_contact_page: bool = False
) -> int | None:
    """How plainly a hosted form link is for writing to the society: 0 when
    its anchor says contact (`CONTACT_TEXT`), 1 when a short anchor offers
    questions, suggestions, feedback or complaints (`FEEDBACK_TEXT`), None
    when it is no such form. An anchor that says nothing ("click here", a
    bare URL) is judged by its sentence, `context`; there feedback wording
    counts only when the sentence addresses the society or its committee
    (`_ADDRESSED`) or sits on the society's contact or feedback page
    (`on_contact_page`, a page addressed to it as a whole). At every rank
    a form about an event, a speaker, a panel or a Q&A, a survey, a
    registration, an emergency contact, a welfare concern or incident or a
    college service is no line to the committee (`_NOT_CONTACT_FORM`), nor
    is one for suggesting readings, speakers or topics (`_SUGGESTIONS_FOR`)."""
    if not is_form_service(url):
        return None
    words = text.strip()
    in_sentence = not words or bool(GENERIC_ANCHOR.match(words))
    if in_sentence:
        words = context.strip()
        if not words:
            return None
    if _CONTACT_DETAILS.search(words):
        return None  # a form collecting the reader's contact details
    if _NOT_CONTACT_FORM.search(words) or _SUGGESTIONS_FOR.search(words):
        return None
    said = CONTACT_TEXT.search(words)
    # In a sentence a bare "contact" ("get in contact with the captain") may
    # be about somebody else; it must say contact us / get in touch there.
    if said and not (in_sentence and said.group(0).lower() == "contact"):
        return 0
    if not FEEDBACK_TEXT.search(words):
        return None
    if in_sentence:
        return 1 if on_contact_page or _ADDRESSED.search(words) else None
    return 1 if len(words) <= MAX_FEEDBACK_ANCHOR else None


def is_contact_form_link(url: str, text: str, context: str = "") -> bool:
    """A hosted form whose anchor (or, for "click here", its sentence) says
    it is for contacting the society or for questions, suggestions, feedback
    or complaints (`contact_form_rank`)."""
    return contact_form_rank(url, text, context) is not None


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


#: A listing of old posts, not one card: a tag, a category, an archive.
_ARCHIVE_PATH = re.compile(
    r"/(?:tags?|categor(?:y|ies)|archives?|past[-_]?(?:events|termcards?)?|previous)(?:/|$)", re.I
)


#: A home page's file name (``/index.html``, ``/home``): the site's root.
#: The same pattern as `discover._HOME_FILE`.
_HOME_FILE = re.compile(r"/(home|index|default)(\.(html?|php|aspx?|shtml))?/?$", re.I)


def is_site_root(url: str, named: Callable[[str], bool] | None = None) -> bool:
    """Whether `url` is the root of a whole site (not a page of somebody
    else's): an empty path or a home file, or the root a free site builder
    gives one owner's site under a shared host — ``<user>.wixsite.com/<site>``,
    ``sites.google.com/view/<site>`` (or ``/site/<site>``, ``/<domain>/<site>``),
    ``srcf.ucam.org/<society>``, any path of a ``<society>.soc.srcf.net``
    host. A ``*.github.io`` or ``*.notion.site`` host may be a person's or a
    college's with the society's page somewhere inside, so a path there is a
    root only when `named` (whether a name is the society's) says so of the
    host's own name, or, on github.io, of the one segment (the repository)."""
    host = _host(url)
    path = _HOME_FILE.sub("", urlsplit(url).path.rstrip("/") + "/")
    segments = [part for part in path.split("/") if part]
    if not segments:
        return True
    if host.endswith(".soc.srcf.net"):
        return True
    if host.endswith((".notion.site", ".github.io")):
        if named is None:
            return False
        if named(host.split(".")[0]):
            return True
        return host.endswith(".github.io") and len(segments) == 1 and named(segments[0])
    if host.endswith(".wixsite.com") or host == "srcf.ucam.org":
        return len(segments) == 1
    if host == "sites.google.com":
        return len(segments) == 2
    return False


def is_termcard_link(url: str, text: str) -> bool:
    """A link whose anchor or URL says term card ("Term Card", "termcard",
    ``MT26_term-card.png``), never a blog's tag or category page of them."""
    if _ARCHIVE_PATH.search(urlsplit(url).path):
        return False
    return bool(re.search(r"term[\s_-]?card", f"{text} {unquote(url)}", re.I))


__all__ = [
    "CONTACT_TEXT",
    "FEEDBACK_TEXT",
    "GENERIC_ANCHOR",
    "NOT_SOCIETY_HANDLES",
    "TICKETING_HOSTS",
    "Feed",
    "chat_invite",
    "contact_form_rank",
    "feed_of",
    "is_contact_form_link",
    "is_form_service",
    "is_join_link",
    "is_site_root",
    "is_termcard_link",
    "mailing_list_of",
]
