"""A society's own page that lists this term's programme as text — the last
deterministic `termcardUrl` rule of the website enrichment (source-research
§14, §21). It is the society's published programme for the current or a
coming term when either holds:

- **Dated events** (`listing_dates`): it gives at least `MIN_DATES` distinct
  dates in the current or the next term (`term_window`): a summer's regattas
  or next June's concert alone are no term programme. An archive that lists
  this term's events among older ones counts: it is where they are
  published. On the home page, whose dates are news and posts as often as
  events, only when a short heading there announces what is coming
  ("Upcoming Events", "What's on") and one of the dates is still to come. A
  date counts only when it is anchored to a year: the year is written ("3
  December 2026", "Sunday, October 18, 2026"), or a printed weekday falls on
  it in this academic year ("Thu 3 Dec"). A written weekday that does not
  fall on the date drops it (a "Saturday 15th November" left over from
  2025). A bare "Dec 2" is never counted, however near: the page may be last
  year's. A post's date ("Posted On December 3, 2026", or one its byline
follows: "19 Nov 2026 · Committee · 1 min read") and a calendar
  widget's run of day headers are no event's. A range ("October 13, 2026 -
  December 24, 2026", a shop item's sale period) counts by its start.
- **A programme line** (`programme_line`): a short line names the current or
  a coming term with its year, or this academic year ("BATS Productions
  2026-2027", "CURFC Fixtures 2026-2027 Season", "Our Michaelmas '26
  Season"), beside a word for a programme. A plain year is not enough
  ("© 2026"). On the home page only the strong words count (term card,
  programme, fixtures, what's on, this term), not "season" or "events",
  which a welcome or a news line uses. Never a line that says the card is
  still to come ("will be uploaded when confirmed"), one about
  applications, membership, sponsors or training, or a "programme" that is
  a proper noun ("the Innovation Programme 2026-27").

A page about an earlier season (`extract.dating.page_dating`) never counts.
"""

from __future__ import annotations

import re
from datetime import date

from camsocs_pipeline.extract.dating import page_dating
from camsocs_pipeline.sources.termcards import (
    academic_start_year,
    card_still_to_come,
    current_term_named,
)

#: Distinct anchored dates in the current or next term a listing must give.
MIN_DATES = 2
#: A heading line ("Upcoming Events"), not a sentence that says "this term".
MAX_HEADING = 40
#: A line of a page that is a heading, not a sentence.
MAX_LINE = 100
#: This many consecutive days are a calendar widget's headers, not events.
MIN_GRID_RUN = 5

_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_WEEKDAY = (
    r"(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|"
    r"sat(?:urday)?|sun(?:day)?)"
)
#: Between a weekday and its date: "Thu 3 Dec", "Thu, 3 Dec", "Monday - 30 NOV".
_WEEKDAY_SEP = r"\.?,?\s*(?:[-–—]\s*)?\s"
#: "Thu 3 Dec", "Saturday 15th November", "3 December 2026".
_DAY_MONTH = re.compile(
    rf"(?:\b{_WEEKDAY}\b{_WEEKDAY_SEP}*)?(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}\b\.?"
    r"(?:,?\s+(20\d\d)(?!\d))?",
    re.I,
)
#: "Sunday, October 18, 2026", "Oct 5 2026", "Dec 2" — never "Nov 2026".
_MONTH_DAY = re.compile(
    rf"(?:\b{_WEEKDAY}\b{_WEEKDAY_SEP}*)?\b{_MONTH}\b\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?![\d:])"
    r"(?:,?\s+(20\d\d)(?!\d))?",
    re.I,
)
#: A date in figures, day first as written in Britain: "21/10/2026",
#: "Tuesday 17/11", "Sat 21.11.26". Counted only with a written year or a
#: weekday that falls on it (`_anchored`).
_NUMERIC = re.compile(
    rf"(?:\b{_WEEKDAY}\b{_WEEKDAY_SEP}*)?(?<![\d/.:])(\d{{1,2}})[/.](\d{{1,2}})"
    r"(?:[/.](20\d\d|\d\d))?(?![\d/.:]|\.\d)",
    re.I,
)
#: A line that announces what is coming (the home page's listing).
_UPCOMING = re.compile(
    r"(?<![a-z])(?:upcoming|next (?:events?|concerts?|matche?s?|games?|shows?)|"
    r"future (?:events|concerts|shows)|this term|what'?s on)(?![a-z])",
    re.I,
)
_PROGRAMME = re.compile(
    r"(?<![a-z])(?:term[\s_-]?cards?|termcards?|programmes?|fixtures|what'?s on|this term|"
    r"upcoming|productions|season|concerts|events|calendar|schedule)(?![a-z])",
    re.I,
)
_STRONG_PROGRAMME = re.compile(
    r"(?<![a-z])(?:term[\s_-]?cards?|termcards?|programmes?|fixtures|what'?s on|this term)"
    r"(?![a-z])",
    re.I,
)
#: A line about something else that a season's year is written beside:
#: applications, membership, sponsors, training ("Applications for the
#: Innovation Programme 2026-27 are now closed", "CUFC Training Schedule
#: 2026–27").
_NOT_PROGRAMME = re.compile(
    r"(?<![a-z])(?:applications?|apply|deadline|closed|membership|sponsors?|sponsorship|"
    r"supporters?|training|recruit\w*)(?![a-z])",
    re.I,
)
#: "Programme" as part of a proper noun ("the Innovation Programme"), not a
#: term's programme ("Michaelmas Programme", "Our Programme").
_NAMED_PROGRAMME = re.compile(
    r"\b(?!(?:Term|Termly|Michaelmas|Lent|Easter|Our|The|Society|Club|Full|Weekly|Events?)\b)"
    r"[A-Z][a-z]+\s+Programmes?\b"
)
#: The end of a date range ("October 13, 2026 - December 24, 2026"): a
#: digit or a month right before a dash or "to".
_RANGE_END = re.compile(rf"(?:\d|\b{_MONTH}\.?,?)\s*(?:[-–—]|to|until|till)\s*$", re.I)
#: A range's first day written bare before the end's month ("16-18 October
#: 2026"): the start is that day of the same month.
_DAY_RANGE_START = re.compile(r"(?<![\d:.])(\d{1,2})(?:st|nd|rd|th)?\s*[-–—]\s*$")
#: A post's date, not an event's: "Posted On December 3, 2026".
_POSTED = re.compile(r"(?:posted|published|updated|written)(?: on)?\W*$", re.I)
#: A post's byline after its date: "Thu 19 Nov 2026 · camData Committee · 1
#: min read" (an author, then a reading time, or the reading time alone).
_BYLINE = re.compile(r"^\s*[·•|]\s*(?:[^·•|]{0,40}[·•|]\s*)?\d+\s*min(?:ute)?s?\s+read\b", re.I)
_COPYRIGHT = re.compile(r"©|\(c\)|copyright|all rights reserved", re.I)


def _anchored(
    weekday: str | None, day: str, month: str, year: str | None, today: date
) -> date | None:
    """The date a match gives, when a written year or a weekday that falls on
    it anchors it to a year; else None. `month` is a name or a number."""
    number = int(month) if month.isdigit() else _MONTHS[month[:3].lower()]
    if not 1 <= number <= 12:
        return None
    if year and len(year) == 2:
        year = f"20{year}"
    if year:
        candidate = int(year)
    elif weekday:
        start = academic_start_year(today)
        candidate = start if number >= 7 else start + 1
    else:
        return None
    try:
        found = date(candidate, number, int(day))
    except ValueError:
        return None
    if weekday and found.weekday() != _WEEKDAYS[weekday[:3].lower()]:
        return None
    return found


def _without_day_grids(found: set[date]) -> set[date]:
    """`found` less every run of `MIN_GRID_RUN` or more consecutive days: a
    calendar widget's day headers ("Tue 01 Dec … Mon 07 Dec", "No sessions"),
    which a page prints whether or not anything happens on them."""
    kept: set[date] = set()
    run: list[date] = []
    for day in [*sorted(found), date.max]:
        if run and day != date.max and (day - run[-1]).days == 1:
            run.append(day)
            continue
        if len(run) < MIN_GRID_RUN:
            kept.update(run)
        run = [day]
    return kept


def listing_dates(text: str, today: date) -> set[date]:
    """The year-anchored dates `text` gives (module docstring), month and day
    on one line or on separate lines ("Oct\\n5\\n2026"), less a calendar
    widget's runs of consecutive days (`_without_day_grids`). A range counts
    by its start only (`_RANGE_END`): a shop item on sale "October 13, 2026 -
    December 24, 2026" is one date, not two."""
    flat = " ".join(text.split())
    found: set[date] = set()
    for match in _DAY_MONTH.finditer(flat):
        before = flat[max(0, match.start() - 24) : match.start()]
        if _POSTED.search(before) or _BYLINE.search(flat[match.end() : match.end() + 60]):
            continue
        weekday, day, month, year = match.groups()
        if _RANGE_END.search(before):
            start = _DAY_RANGE_START.search(before)
            if start is None or weekday or int(start.group(1)) >= int(day):
                continue
            # "16-18 October 2026": the range starts on the 16th.
            day = start.group(1)
        if (anchored := _anchored(weekday, day, month, year, today)) is not None:
            found.add(anchored)
    for match in _MONTH_DAY.finditer(flat):
        before = flat[max(0, match.start() - 24) : match.start()]
        after = flat[match.end() : match.end() + 60]
        if _POSTED.search(before) or _BYLINE.search(after) or _RANGE_END.search(before):
            continue
        weekday, month, day, year = match.groups()
        if (anchored := _anchored(weekday, day, month, year, today)) is not None:
            found.add(anchored)
    for match in _NUMERIC.finditer(flat):
        before = flat[max(0, match.start() - 24) : match.start()]
        after = flat[match.end() : match.end() + 60]
        if _POSTED.search(before) or _BYLINE.search(after) or _RANGE_END.search(before):
            continue
        weekday, day, month, year = match.groups()
        if (anchored := _anchored(weekday, day, month, year, today)) is not None:
            found.add(anchored)
    return _without_day_grids(found)


def term_window(today: date) -> tuple[date, date]:
    """The current term and the next, by month: from 1 September to the end of
    Lent's Easter vacation in Michaelmas, from 1 January to May Week's end in
    Lent, from 1 April to the end of December in Easter and the summer."""
    if today.month >= 9:
        return date(today.year, 9, 1), date(today.year + 1, 3, 31)
    if today.month <= 3:
        return date(today.year, 1, 1), date(today.year, 6, 30)
    return date(today.year, 4, 1), date(today.year, 12, 31)


def programme_line(text: str, today: date, *, home: bool = False) -> str | None:
    """A short line naming the current or a coming term with its year, or
    this academic year, beside a word for a programme (module docstring)."""
    words = _STRONG_PROGRAMME if home else _PROGRAMME
    for line in text.splitlines():
        line = line.strip()
        if not line or len(line) > MAX_LINE or _COPYRIGHT.search(line):
            continue
        # A card still to come, or a line about applications, membership,
        # sponsors or training, or a programme that is a proper noun.
        if card_still_to_come(line) or _NOT_PROGRAMME.search(line) or _NAMED_PROGRAMME.search(line):
            continue
        if words.search(line) and current_term_named(line, today, plain_years=False) is True:
            return line
    return None


def is_term_listing(text: str, today: date, *, home: bool = False) -> bool:
    """Whether a society's page lists the current or a coming term's
    programme as text (module docstring)."""
    if page_dating(text, today).stale is not None:
        return False
    if programme_line(text, today, home=home) is not None:
        return True
    first, last = term_window(today)
    in_terms = {d for d in listing_dates(text, today) if first <= d <= last}
    if home:
        # A home page's dates are news and posts as often as events: only a
        # section headed as what is coming counts, with a date still to come.
        headed = any(
            _UPCOMING.search(line) for line in text.splitlines() if len(line.strip()) <= MAX_HEADING
        )
        if not headed or not any(d >= today for d in in_terms):
            return False
    return len(in_terms) >= MIN_DATES


__all__ = [
    "MIN_DATES",
    "is_term_listing",
    "listing_dates",
    "programme_line",
    "term_window",
]
