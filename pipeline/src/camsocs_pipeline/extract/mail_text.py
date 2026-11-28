"""Mailing-list text cut down to what event extraction needs, before any of it
reaches the LLM (DPIA-lite R-4; source-research §16).

List mail carries much more than its events: who forwarded or replied to it,
the quoted earlier messages, personal signatures with names, roles and phone
numbers, and the list's own subscription footer. None of that helps find an
event, and all of it is personal data or noise. `clean_mail_text` removes it
deterministically — no model decides what is personal — in this order. Each
rule gives way to event information (a line with a time, a day or a date,
`_EVENTISH`; for sign-offs, kept quotes and footers also a price, a venue, a
booking word or — except for footers — a link, `_DETAILS`), since the
audit of ENG-284 found every cut losing events when it did not:

1. **Reply quotes**: an "On … wrote:" line or an "-----Original Message-----"
   marker (also German, French, Spanish, Italian), and everything after it;
   any line quoted with ``>``. An Outlook header block (``From:`` / ``Sent:``
   / ``To:`` / ``Subject:``, or ``Von:`` / ``Gesendet:`` / ``An:`` /
   ``Betreff:``, ``De :`` / ``Envoyé :`` / ``À :`` / ``Objet :`` and the
   Spanish and Italian names) under a reply's subject (``Re:``, ``AW:``…)
   counts as a reply quote too. The quote goes when the new text above it has
   an event-like line of its own (a header line is none: "Envoyé : lundi 3
   novembre 2026"); a superseded original next to a correction would give
   the model the old date. A reply that has none ("Re: Quiz – this is
   tonight!") keeps from the quoted original only its paragraphs with event
   information, without their ``>`` markers, their "wrote:" / header lines
   and any line in them that is only a contact ("John Smith, 07700 900123"),
   and the rules below clean it like any other text (a quote inside it is
   judged the same way again).
2. **Forwarded headers**: the "Forwarded message" / "Begin forwarded
   message:" marker (and its translations) and the header lines under it,
   and an Outlook header block that is not a reply's — the forwarded *body*
   stays, since that is usually the society's announcement. A header block
   opens with ``From:`` naming an address or a name, and needs header-shaped
   values (a ``Sent:`` / ``Date:`` with a year, a ``Subject:``, or a ``To:``
   address next to a ``From:`` address; a ``Sent:`` without a year neither
   confirms nor ends it), so an event's "From: 7pm / To: 9pm" is never one.
3. **Signatures**: an RFC 3676 ``--`` delimiter and what follows it (up to a
   forwarded message or a footer line) when that is short (≤ 8 non-blank
   lines) and has no event-like line. A longer block, or one with an
   event-like line, is a separator between events and stays — except a
   paragraph in it that holds a contact (an address, a phone-shaped number,
   a "Tel:" label), which is a signature with office hours or a postal
   address: only its event-like lines and organisation names stay.
   "Sent from my iPhone" and the like; a sign-off block ("Best wishes,",
   "Un abrazo,", "BW," and the short lines under it, at most 6) — except
   the parts of a line naming an organisation and a post ("Social
   Secretary, Downing JCR" of "Alice Example | Social Secretary, Downing
   JCR"), which say who the mail is from and name no one. The block ends
   before an event-like line, a link, a price, a venue or booking word, a
   "P.S." or a longer sentence.
4. **List footers**: unsubscribe / "you are receiving this" / preferences /
   copyright lines. A paragraph made only of footer and other non-event lines
   goes whole; in a paragraph that also has event information only the footer
   lines go (and, after its last event line, everything from a footer line
   on), so a Mailchimp mail flattened by `htmlToText` into one paragraph keeps
   its events. Here a link alone is no event information: every Mailchimp
   footer has links ("Forward to a friend: https://…"). A footer paragraph
   in the last 40 % of the mail ends it, except for the event paragraphs
   that follow.
5. **Addresses and phone numbers** (`events.redact_contacts`) in what is left.

The quote check later runs against this cleaned text, so a value is `found`
only if its words survived the cleaning.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from camsocs_pipeline.extract.events import redact_contacts

_REPLY_INTRO = re.compile(r"^\s*On\b.{4,300}\bwrote:\s*$", re.IGNORECASE)
_ORIGINAL = re.compile(
    r"^\s*-{2,}\s*(?:Original Message|Urspr(?:ü|ue)ngliche Nachricht|Message d'origine|"
    r"Mensaje original|Messaggio originale)\s*-{2,}\s*$",
    re.IGNORECASE,
)
_FORWARD = re.compile(
    r"^\s*(?:-{2,}\s*(?:Forwarded message|Weitergeleitete Nachricht|Message transf[ée]r[ée]|"
    r"Mensaje reenviado|Messaggio inoltrato)\s*-{2,}|Begin forwarded message:)\s*$",
    re.IGNORECASE,
)
#: Header names as Outlook and webmail write them in English, German, French,
#: Spanish and Italian, mapped to the English name.
_HEADER_NAMES = {
    "from": "from", "von": "from", "de": "from", "da": "from",
    "sent": "sent", "gesendet": "sent", "envoyé": "sent", "enviado": "sent", "inviato": "sent",
    "date": "date", "datum": "date", "fecha": "date", "data": "date",
    "to": "to", "an": "to", "à": "to", "a": "to", "para": "to",
    "cc": "cc", "bcc": "bcc", "reply-to": "reply-to", "list-id": "list-id",
    "subject": "subject", "betreff": "subject", "objet": "subject", "asunto": "subject",
    "oggetto": "subject",
}  # fmt: skip
_HEADER = re.compile(
    r"^\s*\*?("
    + "|".join(sorted((re.escape(name) for name in _HEADER_NAMES), key=len, reverse=True))
    + r")\s*:\*?\s*(.*)$",
    re.IGNORECASE,
)
_QUOTED = re.compile(r"^\s*>")
_RULE = re.compile(r"^\s*_{8,}\s*$")
_SIG_DELIMITER = re.compile(r"^-- ?$")
_DEVICE = re.compile(
    r"^\s*(?:Sent from (?:my )?\S.{0,40}|Get Outlook for \S.{0,30}|Sent via \S.{0,40})\s*$",
    re.IGNORECASE,
)
_VALEDICTION = re.compile(
    r"^\s*(?:(?:best|kind|warm|warmest|many)\s+(?:wishes|regards|thanks)|best|regards|"
    r"cheers|thanks(?: so much| again)?|thank you|all the best|yours(?: sincerely| faithfully)?|"
    r"sincerely|love|warmly|see you (?:there|soon)|speak soon|take care|"
    r"(?:viele|liebe|beste|herzliche) grüße|mit freundlichen grüßen|cordialement|bises|"
    r"saludos(?: cordiales)?|un saludo|un abrazo|abrazos|cordiali saluti|un saluto|a presto|"
    r"groetjes|met vriendelijke groet(?:en)?|bw|cheers all)\s*[,!.—–-]*\s*$",
    re.IGNORECASE,
)
#: A sign-off line naming an organisation rather than a person.
_ORGANISATION = re.compile(
    r"\b(?:society|soc|club|committee|association|union|jcr|mcr|team|group|network|"
    r"collective|choir|orchestra|ensemble|company|players|council|board|exec)\b",
    re.IGNORECASE,
)
_FOOTER = re.compile(
    r"unsubscribe|you are receiving this|you received this (?:message|email|mail)|"
    r"to stop receiving|manage (?:your )?(?:subscription|preferences|email)|"
    r"update your preferences|this (?:e-?mail|message) was sent to|"
    r"sympa@lists\.cam\.ac\.uk|why did i get this|view this (?:e-?mail|message) in your browser|"
    r"our mailing address is|copyright \(c\)|copyright ©|all rights reserved",
    re.IGNORECASE,
)
_REPLY_SUBJECT = re.compile(r"^\s*(?:re|aw|sv|antw|rif|r|res)\s*:", re.IGNORECASE)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
#: A line that reads like an event (a time, a day, a date).
_EVENTISH = re.compile(
    r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\b\d{1,2}[:.]\d{2}\b|"
    r"\b(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b|"
    rf"\b{_MONTH}\s+\d|\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}(?:\s|$|[,;!])|"
    r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\bweek\s+\d",
    re.IGNORECASE,
)
#: Other event details: a price, a venue, a booking word, a link, "tonight".
_DETAILS = re.compile(
    r"£\s?\d|\btonight\b|\btomorrow\b|\bfree\b|\btickets?\b|\bvenue\b|\blocation\b|\bwhere\b|\bwhen\b|"
    r"\bbook(?:ing)?\b|\bregist(?:er|ration)\b|\bsign[ -]?up\b|\brsvp\b|"
    r"https?://|\bwww\.",
    re.IGNORECASE,
)
_LINK = re.compile(r"https?://\S+|\bwww\.\S+", re.IGNORECASE)
#: A line that carries a contact: an address, a phone-shaped number or a
#: contact label — what makes a block under ``--`` a signature.
_CONTACT = re.compile(
    r"[^\s@<>()\[\],;:]+@[^\s@<>()\[\],;:]+\.[A-Za-z]{2,}|\[email\]|\[phone\]|"
    r"(?:\+\d|\b0)\d?[\d\s().-]{8,}\d|"
    r"^\s*(?:tel|telephone|phone|mob(?:ile)?|cell|e-?mail|m|t|e)\s*[.:]",
    re.IGNORECASE,
)
#: A committee role: a sign-off segment that names a post, not a person.
_ROLE = re.compile(
    r"\b(?:president|vice|secretary|treasurer|officer|chair|captain|rep(?:resentative)?|"
    r"co-?ordinator|editor|director|convenor|organi[sz]er|lead|head|manager|sec|"
    r"social|welfare|publicity|events?|outreach|membership|webmaster|ents)\b",
    re.IGNORECASE,
)
#: Where a sign-off line splits into a person's part and an organisation's.
_SEGMENT = re.compile(r"\s*(?:[,|/·•]|\s[–—-]\s|\bon behalf of\b)\s*", re.IGNORECASE)
_POSTSCRIPT = re.compile(r"^\s*(?:p\.\s?)+s\b|^\s*p+s\b", re.IGNORECASE)
_ADDRESS = re.compile(r"[^\s@<>()\[\],;:]+@[^\s@<>()\[\],;:]+\.[A-Za-z]{2,}|\[email\]")
#: A header value that is a name: no digits, no colon.
_NAME_ONLY = re.compile(r"^[^\d@:<>]{1,80}$")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_ADDRESS_HEADERS = frozenset({"from", "to", "cc", "bcc", "reply-to"})

#: Sign-off blocks are short: the valediction plus a few lines.
_SIGNOFF_LINES = 6
_SIGNOFF_LINE_LENGTH = 80
_SIGNOFF_WORDS = 8
#: An RFC 3676 signature is short.
_SIGNATURE_LINES = 8
#: A footer this far into the mail ends it.
_FOOTER_TAIL = 0.6
#: Quotes inside quotes are judged at most this deep.
_QUOTE_DEPTH = 5


@dataclass(frozen=True)
class CleanMail:
    text: str
    #: What was cut, by kind (counts only — never the content).
    removed: Counter[str] = field(default_factory=Counter)

    def summary(self) -> str:
        """`"cleaned: 2 quoted lines, 1 signature"`, or "" when nothing was cut."""
        if not self.removed:
            return ""
        return "cleaned: " + ", ".join(f"{n} {kind}" for kind, n in sorted(self.removed.items()))


def clean_mail_text(text: str, *, subject: str | None = None) -> CleanMail:
    """`text` without quotes, forwarded headers, signatures, list footers,
    addresses and phone numbers (module docstring)."""
    removed: Counter[str] = Counter()
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines = _cut_reply(lines, bool(subject and _REPLY_SUBJECT.match(subject)), removed)
    lines = _drop_forward_headers(lines, removed)
    lines = _drop_signatures(lines, removed)
    lines = _drop_footers(lines, removed)
    cleaned = redact_contacts("\n".join(lines))
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return CleanMail(cleaned, Counter({k: v for k, v in removed.items() if v}))


def _eventish(line: str) -> bool:
    return bool(_EVENTISH.search(line))


def _event_info(line: str) -> bool:
    return bool(_EVENTISH.search(line) or _DETAILS.search(line))


def _header_ok(name: str, value: str) -> bool:
    """Whether `value` is shaped like a mail header's `name:` value."""
    name = _header_name(name)
    value = value.strip().strip("*").strip()
    if name in _ADDRESS_HEADERS:
        return bool(_ADDRESS.search(value) or _NAME_ONLY.match(value))
    return bool(value)


def _header_name(name: str) -> str:
    """The English name of a header name in any language `_HEADER` reads."""
    return _HEADER_NAMES.get(name.lower(), name.lower())


def _header_block_at(lines: list[str], start: int) -> int:
    """The end (exclusive) of a mail header block starting at `start`, or
    `start`. A block opens with a header-shaped ``From:`` and runs over the
    header-shaped header lines under it (in any language `_HEADER` reads); it
    needs a ``Sent:`` / ``Date:`` with a year, a ``Subject:``, or a ``To:`` /
    ``Cc:`` address under a ``From:`` address — so an event's "From: 7pm /
    To: 9pm / Date: Friday 5 Dec" or "From: 7pm / To: soc@…" is not one. A
    ``Sent:`` without a year ("Monday, 3 November 10:00") neither confirms
    nor ends the block."""
    first = _HEADER.match(lines[start])
    if (
        not first
        or _header_name(first.group(1)) != "from"
        or not _header_ok("from", first.group(2))
    ):
        return start
    from_address = bool(_ADDRESS.search(first.group(2)))
    corroborated = False
    end = start + 1
    while end < len(lines):
        match = _HEADER.match(lines[end])
        if not match or not _header_ok(match.group(1), match.group(2)):
            break
        name = _header_name(match.group(1))
        value = match.group(2)
        if (
            name == "subject"
            or (name in ("sent", "date") and _YEAR.search(value))
            or (from_address and name in ("to", "cc") and _ADDRESS.search(value))
        ):
            corroborated = True
        end += 1
    return end if corroborated else start


def _reply_cut(lines: list[str], is_reply: bool) -> tuple[int, int] | None:
    """`(index, end)` of the first reply marker: an "On … wrote:" line (one
    or two lines), an "Original Message" marker with its header lines, or an
    Outlook header block under a reply's subject."""
    for index, line in enumerate(lines):
        if _REPLY_INTRO.match(line):
            return index, index + 1
        if (
            index + 1 < len(lines)
            and line.strip().lower().startswith("on ")
            and not line.rstrip().endswith(":")
            and _REPLY_INTRO.match(f"{line} {lines[index + 1]}")
        ):
            return index, index + 2
        if _ORIGINAL.match(line):
            end = index + 1
            while end < len(lines) and _HEADER.match(lines[end]):
                end += 1
            return index, end
        if is_reply:
            end = _header_block_at(lines, index)
            if end > index:
                return index, end
    return None


def _unquote(line: str, *, levels: int | None = None) -> str:
    """`line` without its ``>`` quote markers (`levels` of them, or all)."""
    count = 0
    while _QUOTED.match(line) and (levels is None or count < levels):
        line = re.sub(r"^\s*>\s?", "", line, count=1)
        count += 1
    return line


def _event_paragraphs(lines: list[str], removed: Counter[str]) -> list[str]:
    """Only the paragraphs of quoted text that carry event information, and
    in them no line that is a contact and nothing else ("John Smith, 07700
    900123"): a kept quote brings its event, not the remarks and names
    around it."""
    out: list[str] = []
    for paragraph in _paragraphs(lines):
        if not any(_event_info(line) for line in paragraph):
            removed["quoted lines"] += len(paragraph)
            continue
        for line in paragraph:
            if _CONTACT.search(line) and not _event_info(_CONTACT.sub(" ", line)):
                removed["quoted lines"] += 1
            else:
                out.append(line)
        out.append("")
    return out


def _unquoted_events(head: list[str], removed: Counter[str]) -> list[str]:
    """`head` with each run of ``>``-quoted lines unquoted and cut down to
    its event paragraphs (`_event_paragraphs`); other lines unchanged."""
    out: list[str] = []
    run: list[str] = []
    for line in [*head, None]:
        if line is not None and _QUOTED.match(line):
            run.append(_unquote(line))
            continue
        if run:
            out.extend(_event_paragraphs(run, removed))
            run = []
        if line is not None:
            out.append(line)
    return out


def _cut_reply(
    lines: list[str], is_reply: bool, removed: Counter[str], depth: int = 0
) -> list[str]:
    cut = _reply_cut(lines, is_reply)
    head = lines[: cut[0]] if cut else lines
    # A header line ("Envoyé : lundi 3 novembre 2026") is no event of the new text.
    own_event = any(
        _eventish(line) for line in head if not _QUOTED.match(line) and not _HEADER.match(line)
    )
    if own_event or depth >= _QUOTE_DEPTH:
        out: list[str] = []
        for line in head:
            if _QUOTED.match(line):
                removed["quoted lines"] += 1
            else:
                out.append(line)
        if cut:
            removed["quoted reply"] += 1
            # Drop a separator rule just above, too.
            while out and _RULE.match(out[-1]):
                out.pop()
        return out
    # The new text says nothing of an event: the quoted original may be all
    # there is, so its event paragraphs stay — without their markers, the
    # reply header and the remarks and names around them.
    out = _unquoted_events(head, removed)
    if not cut:
        return out
    removed["reply header"] += 1
    while out and _RULE.match(out[-1]):
        out.pop()
    rest = [_unquote(line, levels=1) for line in lines[cut[1] :]]
    quoted = _cut_reply(rest, is_reply, removed, depth + 1)
    return [*out, "", *_event_paragraphs(quoted, removed)]


def _drop_forward_headers(lines: list[str], removed: Counter[str]) -> list[str]:
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if _FORWARD.match(line):
            index += 1
            while index < len(lines) and _HEADER.match(lines[index]):
                index += 1
            removed["forwarded headers"] += 1
            continue
        end = _header_block_at(lines, index)
        if end > index:
            while out and _RULE.match(out[-1]):
                out.pop()
            removed["forwarded headers"] += 1
            index = end
            continue
        out.append(line)
        index += 1
    return out


def _signoff_stop(line: str) -> bool:
    """Whether a sign-off block ends before `line`: event information, a
    "P.S." or a sentence is no name or role."""
    return bool(
        _event_info(line)
        or _POSTSCRIPT.match(line)
        or len(line) > _SIGNOFF_LINE_LENGTH
        or len(line.split()) > _SIGNOFF_WORDS
    )


def _drop_signatures(lines: list[str], removed: Counter[str]) -> list[str]:
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if _SIG_DELIMITER.match(line):
            # To the next forwarded message (whose body follows) or footer
            # line (left to `_drop_footers`), else the end.
            end = index + 1
            while (
                end < len(lines)
                and not _FORWARD.match(lines[end])
                and not _FOOTER.search(lines[end])
            ):
                end += 1
            block = lines[index + 1 : end]
            span = [text for text in block if text.strip()]
            if len(span) <= _SIGNATURE_LINES and not any(_eventish(text) for text in span):
                removed["signature"] += 1
                index = end
                continue
            # Long, or with an event-like line: a separator between events —
            # except a paragraph with a contact in it, which is a signature
            # (office hours, a postal address): only its event lines and
            # organisation names stay.
            out.extend(_signature_paragraphs(block, removed))
            index = end
            continue
        if _DEVICE.match(line):
            removed["signature"] += 1
            index += 1
            continue
        if _VALEDICTION.match(line):
            removed["signature"] += 1
            index += 1
            taken = 0
            while (
                index < len(lines)
                and lines[index].strip()
                and taken < _SIGNOFF_LINES
                and not _signoff_stop(lines[index])
            ):
                organisation = _organisation_part(lines[index])
                if organisation:
                    out.append(organisation)
                index += 1
                taken += 1
            continue
        out.append(line)
        index += 1
    return out


def _organisation_part(line: str) -> str | None:
    """A sign-off line naming an organisation, without the person: only its
    parts that name the organisation or a post ("Alice Example | Social
    Secretary, Downing JCR" → "Social Secretary, Downing JCR"), or None when
    no part names an organisation."""
    parts = [part for part in _SEGMENT.split(line.strip()) if part]
    if not any(_ORGANISATION.search(part) for part in parts):
        return None
    kept = [part for part in parts if _ORGANISATION.search(part) or _ROLE.search(part)]
    return ", ".join(kept)


def _signature_paragraphs(block: list[str], removed: Counter[str]) -> list[str]:
    """The lines under a ``--`` that is no short signature: a paragraph with
    a contact in it keeps only its event-like lines and organisation names;
    other paragraphs stay whole."""
    out: list[str] = []
    for paragraph in _paragraphs(block):
        if not any(_CONTACT.search(line) for line in paragraph):
            out.extend([*paragraph, ""])
            continue
        removed["signature"] += 1
        for line in paragraph:
            if _eventish(line) and not _CONTACT.search(line):
                out.append(line)
            elif organisation := _organisation_part(line):
                out.append(organisation)
        out.append("")
    return out


def _paragraphs(lines: list[str]) -> list[list[str]]:
    paragraphs: list[list[str]] = [[]]
    for line in lines:
        if line.strip():
            paragraphs[-1].append(line)
        elif paragraphs[-1]:
            paragraphs.append([])
    return [paragraph for paragraph in paragraphs if paragraph]


def _footer_event_info(line: str) -> bool:
    """Event information as footer handling counts it: a link alone is none —
    every Mailchimp footer has links ("Forward to a friend: https://…")."""
    return not _FOOTER.search(line) and _event_info(_LINK.sub(" ", line))


def _strip_footer_lines(paragraph: list[str], removed: Counter[str]) -> list[str]:
    """A paragraph with event information, without its footer lines — and,
    after its last event line, without everything from a footer line on."""
    last_event = max(index for index, line in enumerate(paragraph) if _footer_event_info(line))
    kept: list[str] = []
    for index, line in enumerate(paragraph):
        if _FOOTER.search(line):
            removed["list footer"] += 1
            if index > last_event:
                removed["list footer"] += len(paragraph) - index - 1
                break
            continue
        kept.append(line)
    return kept


def _drop_footers(lines: list[str], removed: Counter[str]) -> list[str]:
    paragraphs = _paragraphs(lines)
    kept: list[list[str]] = []
    in_tail = False
    for index, paragraph in enumerate(paragraphs):
        has_footer = any(_FOOTER.search(line) for line in paragraph)
        has_event = any(_footer_event_info(line) for line in paragraph)
        if not has_event:
            if has_footer or in_tail:
                removed["list footer"] += 1
                if has_footer and index >= len(paragraphs) * _FOOTER_TAIL:
                    in_tail = True
                continue
            kept.append(paragraph)
            continue
        kept.append(_strip_footer_lines(paragraph, removed) if has_footer else paragraph)
    return [line for paragraph in kept for line in [*paragraph, ""]]


__all__ = ["CleanMail", "clean_mail_text"]
