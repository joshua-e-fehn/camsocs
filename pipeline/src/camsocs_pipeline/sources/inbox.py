"""Forwarded society list mail (source-research §16): who sent it.

Mail reaches `inboundEmails` through the inbound webhook (Joshua's Outlook rule
redirects list mail to it). Before any LLM call, `identify_sender` works out
which known organisation sent a mail from deterministic signals, strongest
first:

1. the organisation the server already recorded (`orgKey` on the row);
2. **only for a mail whose sender a trusted receiver verified**
   (`sender_verified`: DKIM / DMARC pass for its From domain, checked by the
   server at receipt): the `List-Id` (`soc-cugs.lists.cam.ac.uk`) or a
   lists.cam.ac.uk sender, robot suffix cut, then its society component
   (`soc-cugs-news` → `soc-cugs`), against the lists on record, else the
   confident public-list matches `camsocs worklist` persisted, else the
   committed Mailchimp map (`OrgLookup.list_owner`; the note says which:
   `list soc-x`, `list soc-x (matched)`, `list <id> (Mailchimp map)`); then
   the sender's exact address, then its own domain (never a shared one:
   webmail, cam.ac.uk, the SU, SRCF).

Headers and body text are written by whoever sends the mail, so an
unverified mail is never attributed to an organisation (its events stay
unattributed `cam_only` events and it says nothing about anyone's activity),
and nothing is ever attributed from a display name, a list's name phrase or
an inline-forwarded header block ("From: … / Subject: …" under "Forwarded
message") — those are body text and labels anyone can write. The stage may
still use a verified list mail's sign-off ("— The CUGS Committee") once the
model's quote checks out.

`is_list_mail` keeps the inbox to list mail: anything without a list
signal (including a forwarded header block) and not from a known organisation
is skipped before the LLM sees it.

`robot_reason` runs before all of that. Subscribing to a list makes its
robot write back (Sympa's welcome from `soc-x-request@lists.cam.ac.uk`, a
Mailchimp "Please Confirm Subscription", a bounce): that mail is the list
software talking, not the society, so it says nothing about the society's
activity and has no events. It is recognised from the envelope only, never
from body text:

- a robot sender: `sympa@`, `listmaster@` or `mailer-daemon@` on any host;
  on a list host only (`ROBOT_LIST_HOSTS`: lists.cam.ac.uk, lists.srcf.net)
  a local part ending in `-request`, `-owner`, `-editor`, `-bounces`,
  `-subscribe` or `-unsubscribe`, or Sympa's VERP `bounce+…@` — a society's
  own `news-editor@society.org` is a person, not a robot;
- an `Auto-Submitted` header other than `no` (RFC 3834) or a `Precedence`
  of `junk` / `auto_reply` (the server stores both headers' keywords at
  receipt; mail stored before ENG-284 has neither);
- as a secondary signal, a subscription-admin subject ("Welcome to list
  soc-x", "Confirm subscription", "You have been unsubscribed") — never on
  mail with a list host's `List-Id` (Sympa's robot mail has none, a post it
  distributes always has one), nor from a list's own posting address,
  and whose subject carries no event information ("You're subscribed!
  Freshers' drinks Tues 8pm" is an announcement).

The robot suffixes are Sympa's reserved list-name suffixes, so they are
also cut from any list name read from an address (`soc-x-request` →
`soc-x`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from email.utils import getaddresses

from camsocs_pipeline.models.wire import PendingMail
from camsocs_pipeline.resolve.lookup import (
    ROBOT_SUFFIXES,
    SYMPA_HOST,
    OrgLookup,
    strip_robot_suffix,
    sympa_list_name,
)

_FORWARD_MARKERS = re.compile(
    r"(?im)^\s*(?:-{2,}\s*(?:forwarded message|original message)\s*-{2,}|begin forwarded message:)"
)
_HEADER_LINE = re.compile(r"(?im)^\s*(from|sent|date|subject|to|list-id)\s*:\s*(.+)$")

#: `Precedence` values only auto-responders and bounces set.
ROBOT_PRECEDENCE = frozenset({"junk", "auto_reply"})
#: Local parts of list servers' own robots, on any host.
ROBOT_LOCAL_PARTS = frozenset({"sympa", "listmaster", "mailer-daemon"})
#: Hosts whose addresses are list software's: there a robot suffix
#: (`ROBOT_SUFFIXES`) or Sympa's VERP `bounce+…@` marks a robot. Kept equal
#: to `ROBOT_LIST_HOSTS` in webapp/convex/ingest/inbound.ts.
ROBOT_LIST_HOSTS = frozenset({SYMPA_HOST, "lists.srcf.net"})
#: Subjects of list-software administrative mail (Sympa, Mailchimp, Mailman).
#: A secondary signal after the sender and headers; never matched on the body.
_ADMIN_SUBJECT = re.compile(
    r"(?i)\bwelcome to (?:the )?list\s+(?!of\b)[a-z0-9]"
    r"|\bconfirm(?:ation of)? (?:your )?(?:un)?subscription\b"
    r"|\b(?:un)?subscription (?:confirmation|confirmed|request|successful)\b"
    r"|\byou(?:['’]re| are| have been|['’]ve been| are now) (?:now )?(?:un)?subscribed\b"
    r"|\bunsubscribe from list\b"
    r"|^\s*results of (?:your )?commands?\b"
)
#: Event information in a subject (a time, a day, a date, a term week, an
#: event word): such a subject is an announcement, whatever else it says.
_SUBJECT_EVENT = re.compile(
    r"(?i)\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\b\d{1,2}[:.]\d{2}\b"
    r"|\b(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b"
    r"|\b(?:tonight|tomorrow|week\s+\d|events?|termcard|freshers?|social|drinks|quiz|talk)\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d|\b\d{1,2}(?:st|nd|rd|th)?\s+"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
)


@dataclass(frozen=True)
class Sender:
    display_name: str | None
    address: str | None


def parse_sender(header: str | None) -> Sender:
    """`"CU German Society" <x@y.org>` → display name and lower-cased address."""
    if not header:
        return Sender(None, None)
    pairs = getaddresses([header])
    if not pairs:
        return Sender(None, None)
    name, address = pairs[0]
    return Sender(name.strip() or None, address.strip().lower() if "@" in address else None)


@dataclass(frozen=True)
class ForwardedHeaders:
    sender: Sender
    subject: str | None
    list_name: str | None


def forwarded_headers(text: str) -> ForwardedHeaders | None:
    """The header block of an inline-forwarded mail, if the text has one."""
    marker = _FORWARD_MARKERS.search(text)
    if not marker:
        return None
    block = text[marker.end() : marker.end() + 2_000]
    headers: dict[str, str] = {}
    for match in _HEADER_LINE.finditer(block):
        headers.setdefault(match.group(1).lower(), match.group(2).strip())
    if "from" not in headers:
        return None
    sender = parse_sender(headers["from"])
    list_name = None
    for value in (headers.get("list-id"), headers.get("to"), sender.address):
        if value:
            list_name = _list_name(value.strip("<> ")) or list_name
    return ForwardedHeaders(sender, headers.get("subject"), list_name)


def _list_name(value: str) -> str | None:
    name = sympa_list_name(value)
    return strip_robot_suffix(name) if name else None


def robot_reason(mail: PendingMail) -> str | None:
    """Why a mail is list-software administrative mail (module docstring),
    or None for a mail that may be the society writing. Reads the sender,
    headers and subject only — never the body."""
    sender = parse_sender(mail.from_)
    robot = robot_sender(sender.address) if sender.address else None
    if robot:
        return f"sender {robot}"
    # The server stores the headers' keywords (`autoSubmitted` / `precedence`,
    # lib/inbound-email.ts `robotHeader`); None on mail stored before ENG-284.
    auto_submitted = mail.auto_submitted
    if auto_submitted and auto_submitted.strip():
        value = auto_submitted.split(";", 1)[0].strip().lower()
        if value != "no":
            return f"Auto-Submitted: {value[:40]}"
    # `bulk` / `list` is every list mail; only an auto-responder's values count.
    precedence = mail.precedence
    if precedence and precedence.strip().lower() in ROBOT_PRECEDENCE:
        return f"Precedence: {precedence.strip().lower()}"
    if _admin_subject(mail, sender.address):
        return "subscription notice subject"
    return None


def robot_sender(address: str) -> str | None:
    """`"sympa@"` / `"-request"` / `"bounce+"`…: which robot an address is
    (module docstring), or None. The robot suffixes count on a list host
    only: `features-editor@varsity.co.uk` is a person."""
    local, _, host = address.lower().rpartition("@")
    name = local.split("+", 1)[0]
    if name in ROBOT_LOCAL_PARTS:
        return f"{name}@"
    if host not in ROBOT_LIST_HOSTS:
        return None
    if name == "bounce" and "+" in local:
        return "bounce+"  # Sympa's VERP bounce address
    for suffix in ROBOT_SUFFIXES:
        if name.endswith(suffix):
            return suffix
    return None


def _list_host_id(list_id: str | None) -> bool:
    """Whether a `List-Id` is a list host's (`soc-x.lists.cam.ac.uk`)."""
    value = (list_id or "").strip("<> ").lower()
    return any(value.endswith(f".{host}") for host in ROBOT_LIST_HOSTS)


def _admin_subject(mail: PendingMail, address: str | None) -> bool:
    """A subscription-admin subject, as the secondary signal it is (module
    docstring): never on mail a list host distributed (a lists.cam.ac.uk
    `List-Id`), from a list's own posting address, or with event information
    in the subject."""
    subject = mail.subject or ""
    if not _ADMIN_SUBJECT.search(subject) or _list_host_id(mail.list_id):
        return False
    if address and address.rpartition("@")[2] in ROBOT_LIST_HOSTS:
        return False  # a list's posting address; its robots are caught above
    return not _SUBJECT_EVENT.search(subject)


def header_list_name(mail: PendingMail) -> str | None:
    """The Sympa list name (`soc-cugs`) from the mail's own headers — its
    `List-Id` or a lists.cam.ac.uk sender, robot suffix cut — never from
    the body."""
    if mail.list_id:
        found = _list_name(mail.list_id)
        if found:
            return found
    sender = parse_sender(mail.from_)
    return _list_name(sender.address) if sender.address else None


def list_name_of(mail: PendingMail) -> str | None:
    """The Sympa list name of a mail (`soc-cugs`), when it came through
    lists.cam.ac.uk — from its headers, else an inline-forwarded block (a
    list signal and a scope for its events, never an attribution)."""
    found = header_list_name(mail)
    if found:
        return found
    forwarded = forwarded_headers(mail.text)
    return forwarded.list_name if forwarded else None


def is_list_mail(mail: PendingMail) -> bool:
    """Any list signal: a `List-Id`, or a lists.cam.ac.uk sender (direct or in
    an inline-forwarded block)."""
    return bool(mail.list_id) or list_name_of(mail) is not None


@dataclass(frozen=True)
class Identified:
    org_key: str | None
    #: Which signal decided it (for the extraction note), or why none did.
    how: str


def identify_sender(mail: PendingMail, known: OrgLookup) -> Identified:
    """The organisation a mail is from, by deterministic signals from a
    verified sender only (module docstring)."""
    if mail.org_key:
        return Identified(mail.org_key, "recorded on the mail")
    if not mail.sender_verified:
        return Identified(None, "sender not verified (no trusted DKIM / DMARC pass)")
    list_name = header_list_name(mail)
    for candidate in (mail.list_id, list_name):
        owner = known.list_owner(candidate)
        if owner:
            # `list soc-x`, `list soc-x (matched)`, `list <id> (Mailchimp map)`.
            return Identified(owner.org_key, owner.how)
    sender = parse_sender(mail.from_)
    found = known.by_address(sender.address)
    if found:
        return Identified(found, "sender address")
    found = known.by_domain(sender.address)
    if found:
        return Identified(found, "sender domain")
    return Identified(None, f"no known organisation for list {list_name or mail.list_id or '-'}")


__all__ = [
    "ForwardedHeaders",
    "Identified",
    "Sender",
    "forwarded_headers",
    "header_list_name",
    "identify_sender",
    "is_list_mail",
    "list_name_of",
    "parse_sender",
    "robot_reason",
    "robot_sender",
    "strip_robot_suffix",
]
