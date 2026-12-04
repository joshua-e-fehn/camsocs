"""Term programme rules added after the 2026-12-04 harvest's misses."""

from __future__ import annotations

from datetime import date

from camsocs_pipeline.sources.termcards import term_card_heading
from camsocs_pipeline.sources.websites.term_listing import listing_dates

TODAY = date(2026, 12, 4)


def test_dates_in_figures_count_with_a_year_or_a_weekday_that_falls_on_them() -> None:
    found = listing_dates("Upcoming Fixtures 21/10/2026 v Oxford 28/10/2026 v Durham", TODAY)
    assert found == {date(2026, 10, 21), date(2026, 10, 28)}
    found = listing_dates("Tuesday 17/11 Wednesday 18/11 Saturday 21/11", TODAY)
    assert found == {date(2026, 11, 17), date(2026, 11, 18), date(2026, 11, 21)}
    # No year, a weekday that does not fall on it, or a score: none.
    assert listing_dates("Meet on 17/11 and 18/11", TODAY) == set()
    assert listing_dates("Friday 17/11", TODAY) == set()
    assert listing_dates("Won 3.5 to 2.5; 1/2 blues", TODAY) == set()


def test_a_dash_between_weekday_and_date_is_read() -> None:
    found = listing_dates("Monday - 30 NOV Beginners\nTUESDAY - 01 DEC Intermediate", TODAY)
    assert found == {date(2026, 11, 30), date(2026, 12, 1)}


def test_a_term_card_heading_split_over_short_lines_is_read_as_one() -> None:
    text = "Events & Termcard\nMichaelmas Term\n2026-7\nOur first talk is on Monday."
    assert term_card_heading(text, TODAY) == "Events & Termcard Michaelmas Term 2026-7"
    # A long sentence after the heading is not part of it.
    text = "Termcard\n" + "We meet in college and the details of each talk follow. " * 3
    assert term_card_heading(text, TODAY) is None
