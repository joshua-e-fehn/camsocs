"""The deterministic `termcardUrl` rules of the website enrichment: a current
"term card" link, a term card file a page shows, a page headed as its term
card, a page listing this term's dated programme (`term_listing`), and the
calendar feeds a page links or embeds (source-research §11, §14, §21)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from camsocs_pipeline.sources.base import FetchResult
from camsocs_pipeline.sources.termcards import (
    current_term_named,
    stale_reason,
    term_card_files,
    term_card_heading,
)
from camsocs_pipeline.sources.websites.enrich import _listing_path, _termcard_on_pages
from camsocs_pipeline.sources.websites.links import feed_of, is_termcard_link
from camsocs_pipeline.sources.websites.page import parse_page
from camsocs_pipeline.sources.websites.site import Fetched
from camsocs_pipeline.sources.websites.term_listing import (
    is_term_listing,
    listing_dates,
    programme_line,
    term_window,
)

TODAY = date(2026, 12, 3)
SITE = "https://quokka.example.org"


# --- "term card" links ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "text", "expected"),
    [
        (f"{SITE}/event%20images/MT26_term-card.png", "", True),
        (f"{SITE}/termcard", "", True),
        (f"{SITE}/whats-on", "Term Card", True),
        (f"{SITE}/tag/term-card/", "Term card", False),
        (f"{SITE}/category/termcards/", "", False),
        (f"{SITE}/events", "Events", False),
        (f"{SITE}/long-term-careers", "Long-term careers", False),
    ],
)
def test_term_card_links(url: str, text: str, expected: bool) -> None:
    assert is_termcard_link(url, text) is expected


# --- calendar feeds -------------------------------------------------------------------------


def test_googles_older_calendar_address_is_a_google_calendar() -> None:
    feed = feed_of("https://www.google.com/calendar/embed?src=abc%40group.calendar.google.com")
    assert feed is not None
    assert (feed.kind, feed.value) == ("google_calendar_ids", "abc@group.calendar.google.com")


def test_add_to_google_calendar_around_another_feed_is_no_calendar_id() -> None:
    url = "https://www.google.com/calendar/render?cid=webcal://quokka.example.org/?post_type=x"
    assert feed_of(url) is None


def test_a_google_ical_path_stays_a_google_calendar() -> None:
    feed = feed_of("https://calendar.google.com/calendar/ical/abc%40gmail.com/public/basic")
    assert feed is not None and feed.kind == "google_calendar_ids"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"{SITE}/ical/all/", "https://quokka.example.org/ical/all/"),
        ("http://quokka.example.org/calendar/ical", "https://quokka.example.org/calendar/ical"),
        (f"{SITE}/events/ical/", "https://quokka.example.org/events/ical/"),
        # One event's feed (Events Manager), not the society's calendar.
        (f"{SITE}/events/quiz-night/ical/", None),
        ("https://talks.cam.ac.uk/calendar/ical", None),
    ],
)
def test_a_sites_own_ical_feed(url: str, expected: str | None) -> None:
    feed = feed_of(url)
    if expected is None:
        assert feed is None or feed.kind != "ics_urls"
    else:
        assert feed is not None and (feed.kind, feed.value) == ("ics_urls", expected)


# --- the current or a coming term -----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Term Card Michaelmas 2026", True),
        ("Lent '27 programme", True),
        ("MT26_term-card.png", True),
        ("Easter 2026 Termcard", False),
        ("Michaelmas 2025", False),
        ("Fixtures 2026-2027 Season", True),
        ("Fixtures 2025-26", False),
        ("Freshers' Fortnight 2026", True),
        ("Freshers' Fortnight 2025", False),
        ("Termcard", None),
        # Lent inside a word is no term: only the plain year speaks.
        ("Talent Show 2025", False),
        # A dated upload path is no name.
        ("/wp-content/uploads/2026/10/card.png", None),
    ],
)
def test_current_term_named(text: str, expected: bool | None) -> None:
    assert current_term_named(text, TODAY) is expected


def test_plain_years_can_be_left_out() -> None:
    assert current_term_named("Events 2026", TODAY, plain_years=False) is None
    assert current_term_named("Events 2026-27", TODAY, plain_years=False) is True


def test_a_michaelmas_card_is_over_in_lent() -> None:
    assert current_term_named("Michaelmas 2026", date(2027, 1, 20)) is False
    assert current_term_named("Lent 2027", date(2027, 1, 20)) is True


def test_a_card_replaced_in_place_is_not_stale_by_its_upload_path() -> None:
    renamed = f"{SITE}/wp-content/uploads/2025/01/TERM-CARD-2026-2027-MICH.jpeg"
    assert stale_reason(renamed, TODAY) is None
    assert stale_reason(f"{SITE}/wp-content/uploads/2025/01/term-card.jpeg", TODAY) == (
        "uploaded before this academic year"
    )


# --- term card files a page shows -----------------------------------------------------------


def _page(body: str) -> str:
    return f"<html><body><main>{body}</main></body></html>"


def test_a_term_card_image_under_its_heading() -> None:
    html = _page(
        '<h2>Term Card Michaelmas 2026</h2><img src="/images/mic-term-card-2026-front.png" '
        'alt="Term Card Michaelmas 2026 - Page 1">'
    )
    files = term_card_files(html, f"{SITE}/events/", TODAY)
    assert [f.url for f in files] == [f"{SITE}/images/mic-term-card-2026-front.png"]


def test_a_term_card_heading_over_an_unnamed_upload_of_this_term() -> None:
    html = _page(
        "<h2>Michaelmas 2026 Term Card</h2>"
        '<img src="/wp-content/uploads/2026/09/Screenshot-2026-09-22.png">'
    )
    assert len(term_card_files(html, SITE, TODAY)) == 1


@pytest.mark.parametrize(
    "body",
    [
        # Last year's card.
        '<h2>Term card</h2><img src="/cards/Lent-2026-termcard.png">',
        # A card that names no term or year and has no dated path: maybe old.
        '<h2>Our Termcard</h2><img src="/cards/termcard.png">',
        # Under a heading of past cards.
        '<h2>Past term cards</h2><img src="/cards/termcard-michaelmas-2026.png">',
        # A link's words alone: the file is the college map.
        "<h2>Freshers' Week 2026</h2>"
        '<a href="/wp-content/uploads/2026/09/College-Map-.pdf">Freshers Timetable</a>',
        # A poster, not a term card.
        '<h2>Upcoming</h2><img src="/posters/quiz-night-2026.png" alt="Quiz night poster">',
    ],
)
def test_files_that_are_no_term_card_of_this_term(body: str) -> None:
    assert term_card_files(_page(body), SITE, TODAY) == []


def test_a_term_and_a_schedule_word_make_a_card_when_the_file_carries_one() -> None:
    html = _page(
        "<h2>Freshers’ Fortnight 2026</h2>"
        '<a href="/mcr-assets/freshers.pdf">Open the timetable full size</a>'
    )
    assert [f.url for f in term_card_files(html, SITE, date(2026, 10, 5))] == [
        f"{SITE}/mcr-assets/freshers.pdf"
    ]


def test_a_freshers_timetable_is_no_programme_once_october_is_over() -> None:
    html = _page(
        "<h1>Freshers' Week Timetable</h1>"
        '<img src="/user/pages/05.freshers/01.freshers-week-timetable/'
        '2026_freshers_timetable_v2.png">'
    )
    assert term_card_files(html, SITE, date(2026, 10, 5))
    assert term_card_files(html, SITE, date(2026, 12, 4)) == []
    # A term named beside it still makes it the term's.
    html = _page("<h2>Michaelmas and Freshers' 2026</h2><img src='/freshers-timetable-2026.png'>")
    assert term_card_files(html, SITE, date(2026, 12, 4))


def test_a_card_in_the_navigation_is_not_read() -> None:
    html = '<html><body><nav><img src="/termcard-michaelmas-2026.png"></nav></body></html>'
    assert term_card_files(html, SITE, TODAY) == []


def test_a_heading_announces_a_term_card_listed_as_text() -> None:
    assert term_card_heading("Welcome\nTermcard (Michaelmas 2026)\nMon 19th Oct", TODAY) == (
        "Termcard (Michaelmas 2026)"
    )
    assert term_card_heading("Termcard (Easter 2026)\nMon 4th May", TODAY) is None
    long = "Our term card for Michaelmas 2026 is coming soon, " + "watch this space " * 5
    assert term_card_heading(long, TODAY) is None


@pytest.mark.parametrize(
    "line",
    [
        "Our Termcard for Michaelmas 2026 will be uploaded when confirmed:",
        "Look out for our Michaelmas 2026 term card and future events!",
        "Nothing on the Michaelmas 2026 term card yet \u2014 check back closer to term.",
        "Michaelmas 2026 term card: TBC",
    ],
)
def test_a_card_still_to_come_is_no_card(line: str) -> None:
    assert term_card_heading(f"Events\n{line}\n", TODAY) is None
    assert programme_line(line, TODAY) is None
    assert not is_term_listing(f"Events\n{line}\n", TODAY)


def test_a_screenshots_time_stamp_names_no_year() -> None:
    assert current_term_named("screenshot-2026-05-27-at-11.43.04.png", TODAY) is None
    assert current_term_named("IMG_20261014.jpg", TODAY) is None
    assert current_term_named("termcard-2026.png", TODAY) is True


def test_a_card_under_a_past_terms_heading_is_that_terms() -> None:
    html = _page(
        "<h2>UPDATED: Easter 2026 Termcard</h2>"
        '<img src="/wp-content/uploads/2026/05/screenshot-2026-05-27-at-11.43.04.png">'
    )
    assert term_card_files(html, "https://cusap.example.org/", TODAY) == []
    # Even when the file's own name gives this term.
    named = _page('<h2>Easter 2026 Termcard</h2><img src="/cards/termcard-michaelmas-2026.png">')
    assert term_card_files(named, SITE, TODAY) == []


# --- a page listing this term's programme -----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Thu 3 Dec quiz", {date(2026, 12, 3)}),
        ("Sunday, October 18, 2026", {date(2026, 10, 18)}),
        ("3 December 2026 and 16 April 2027", {date(2026, 12, 3), date(2027, 4, 16)}),
        ("Oct\n5\n2026", {date(2026, 10, 5)}),
        ("Monday 22 March 2027", {date(2027, 3, 22)}),
        # "Nov 2026" is no 20 November.
        ("Nov 2026 newsletter", set()),
        # A bare date may be last year's.
        ("Dec 2\nDec 3", set()),
        # The weekday is 2025's: 15 November 2026 is a Sunday.
        ("Saturday 15th November", set()),
        # A post's date is no event's.
        ("Match report Posted On December 3, 2026 by the captain", set()),
        # Times after a month are no day.
        ("Oct 19:30 start", set()),
    ],
)
def test_listing_dates(text: str, expected: set[date]) -> None:
    assert listing_dates(text, TODAY) == expected


def test_a_range_counts_by_its_start() -> None:
    shop = (
        "Oct 13, 2026\nPurchase ISO tasting glasses\nOctober 13, 2026 - December 24, 2026\n"
        "Oct 13, 2026\nPurchase Guide to Blind Wine Tasting\n"
        "October 13, 2026 - December 28, 2026\n"
    )
    assert listing_dates(shop, TODAY) == {date(2026, 10, 13)}
    assert not is_term_listing(shop, TODAY)
    assert listing_dates("Regatta on 16-18 October 2026", TODAY) == {date(2026, 10, 16)}
    assert listing_dates("Talk - 3 December 2026\nQuiz - 10 December 2026", TODAY) == {
        date(2026, 12, 3),
        date(2026, 12, 10),
    }


def test_a_calendar_widgets_run_of_days_is_no_events() -> None:
    week = " ".join(
        f"{d} {n:02d} Dec 26 No sessions"
        for d, n in zip(["Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Mon"], range(1, 8), strict=True)
    )
    assert listing_dates(week, TODAY) == set()


def test_term_window() -> None:
    assert term_window(TODAY) == (date(2026, 9, 1), date(2027, 3, 31))
    assert term_window(date(2027, 2, 1)) == (date(2027, 1, 1), date(2027, 6, 30))
    assert term_window(date(2027, 5, 1)) == (date(2027, 4, 1), date(2027, 12, 31))


EVENTS = "Upcoming Events\nThu 3 Dec Christmas formal\nThu 17 Dec Carols\n"


def test_an_events_page_with_this_terms_dates_is_a_listing() -> None:
    assert is_term_listing(EVENTS, TODAY)


@pytest.mark.parametrize(
    "text",
    [
        "Upcoming Events\nThu 3 Dec Christmas formal\n",  # one date
        "Regattas\nSaturday 4 July 2026\nSaturday 15 August 2026\n",  # last summer
        "Concerts\n20 June 2027\n27 June 2027\n",  # beyond next term
        "2025-26 season\nThu 3 Dec\nThu 17 Dec\n",  # about an earlier season
    ],
)
def test_pages_that_list_no_programme_of_this_term(text: str) -> None:
    assert not is_term_listing(text, TODAY)


def test_a_home_page_needs_an_upcoming_heading_and_a_date_to_come() -> None:
    assert is_term_listing(EVENTS, TODAY, home=True)
    news = "News\n30 November 2026 Walkout\n27 November 2026 Paper out\n2 December 2026 Vote\n"
    assert not is_term_listing(news, TODAY, home=True)
    over = "Upcoming Events\n6 November 2026 Social\n20 November 2026 Talk\n"
    assert not is_term_listing(over, TODAY, home=True)


@pytest.mark.parametrize(
    ("text", "home", "expected"),
    [
        ("CURFC Fixtures 2026-2027 Season", False, True),
        ("BATS PRODUCTIONS 2026-2027", False, True),
        ("Our Michaelmas '26 Season", False, True),
        ("Our Michaelmas '25 Season", False, False),
        ("© 2026 Quokka Society events", False, False),
        ("Events 2026", False, False),
        ("Our 2026-27 season", True, False),
        ("Fixtures 2026-27", True, True),
        ("Michaelmas Programme 2026", False, True),
        # Applications, sponsors, training: not the term's programme.
        ("Applications for the Innovation Programme 2026-27 are now closed.", False, False),
        (
            "We are thrilled that Team Consulting has returned as a sponsor for the 2026-27"
            " Innovation Programme.",
            False,
            False,
        ),
        ("CUFC Training Schedule 2026\u201327", False, False),
        # A programme that is a proper noun.
        ("Innovation Programme 2026-27", False, False),
    ],
)
def test_programme_lines(text: str, home: bool, expected: bool) -> None:
    assert (programme_line(text, TODAY, home=home) is not None) is expected


# --- the enrichment's order and value -------------------------------------------------------


def _fetched(kind: str, url: str, html: str) -> Fetched:
    result = FetchResult(
        url=url,
        final_url=url,
        status=200,
        content=html.encode(),
        content_type="text/html",
        fetched_at="2026-12-03T09:00:00+00:00",
        outcome="fetched",
    )
    item = Fetched(kind, result)
    item.page = parse_page(url, html)
    return item


def test_the_card_file_wins_over_a_listing_and_names_the_file() -> None:
    home = _fetched("home", f"{SITE}/", _page("<p>Welcome</p>"))
    events = _fetched(
        "events",
        f"{SITE}/events/",
        _page(f"<p>{EVENTS}</p><h2>Term Card</h2><img src='/termcard-michaelmas-2026.png'>"),
    )
    hit = _termcard_on_pages([home, events], TODAY)
    assert hit is not None
    assert (hit.url, hit.at, hit.rule, hit.inferred) == (
        f"{SITE}/termcard-michaelmas-2026.png",
        f"{SITE}/events/",
        "termcard_file",
        False,
    )


def test_a_listing_page_is_the_value_inferred() -> None:
    events = _fetched(
        "events", f"{SITE}/events/", _page("<p>Thu 3 Dec Formal</p><p>Thu 17 Dec Carols</p>")
    )
    hit = _termcard_on_pages([_fetched("home", f"{SITE}/", _page("<p>Hi</p>")), events], TODAY)
    assert hit is not None
    assert (hit.url, hit.rule, hit.inferred) == (f"{SITE}/events/", "termcard_listing", True)


def test_a_one_page_site_on_a_bigger_host_is_read_as_its_own_page() -> None:
    page = _fetched(
        "home",
        "https://faculty.example.org/seminars/msc",
        _page("<p>Tuesday 24 November 2026</p><p>Tuesday 1 December 2026</p>"),
    )
    hit = _termcard_on_pages([page], TODAY)
    assert hit is not None and hit.rule == "termcard_listing"


NEWS = (
    "<h2>News</h2><p>Wednesday 5 November 2026: Our first social</p>"
    "<p>Thursday 12 November 2026: Speaker night report</p>"
    "<p>Thursday 19 November 2026: Thanks for coming to the quiz</p>"
)


def test_a_builders_root_is_a_home_page_and_past_news_is_no_listing() -> None:
    today = date(2026, 12, 4)
    for url in ("https://example-soc.org/", "https://user.wixsite.com/examplesoc"):
        assert _termcard_on_pages([_fetched("home", url, _page(NEWS))], today) is None


def test_one_post_a_listing_link_redirects_to_is_no_listing() -> None:
    text = (
        "<p>All posts</p><p>Event</p><p>Thu 19 Nov 2026 · camData Committee · 1 min read</p>"
        "<h1>Microsoft x camData Tech Talk</h1><p>When: Wed 2 Dec 2026</p>"
    )
    post = "https://www.camdata.example/blog/microsoft-tech-talk"
    item = _fetched("events", post, _page(text))
    item = Fetched(
        "events", replace(item.result, url="https://www.camdata.example/events"), item.page
    )
    assert _termcard_on_pages([item], TODAY) is None
    # Its byline date is the post's, not an event's.
    assert listing_dates(text, TODAY) == {date(2026, 12, 2)}


def test_nothing_on_pages_of_other_kinds_or_past_paths() -> None:
    dated = _page("<p>Thu 3 Dec Formal</p><p>Thu 17 Dec Carols</p>")
    assert _termcard_on_pages([_fetched("about", f"{SITE}/about/", dated)], TODAY) is None
    assert _termcard_on_pages([_fetched("events", f"{SITE}/past-events/", dated)], TODAY) is None


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"{SITE}/events/", True),
        (f"{SITE}/key-dates-2026-27/", True),
        (f"{SITE}/upcoming-ents", True),
        (f"{SITE}/events/guide-to-blind-wine-tasting-3/", False),
        (f"{SITE}/sponsored/from-week-13-to-bowl-season-a-guide", False),
        (f"{SITE}/archive/events/", False),
        # Joining, sponsors, training: about something else.
        (f"{SITE}/membership/", False),
        (f"{SITE}/supporters-affiliates/", False),
        (f"{SITE}/training/information", False),
        # Events already held.
        ("https://club.myclubhouse.co.uk/Events/Calendar/EventHistory", False),
        (f"{SITE}/history/", False),
    ],
)
def test_listing_paths(url: str, expected: bool) -> None:
    assert _listing_path(url) is expected


def test_a_programme_line_counts_on_a_page_about_something_else() -> None:
    page = _page("<h2>Events for 2026-27</h2><p>Socials, talks and a formal.</p>")
    hit = _termcard_on_pages([_fetched("membership", f"{SITE}/membership/", page)], TODAY)
    assert hit is not None and hit.url == f"{SITE}/membership/" and hit.inferred
    # Never on an archive page.
    assert _termcard_on_pages([_fetched("events", f"{SITE}/archive/", page)], TODAY) is None
