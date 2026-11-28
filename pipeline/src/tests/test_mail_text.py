"""List mail is cut down before the LLM sees it (DPIA-lite R-4):
`extract.mail_text.clean_mail_text` on synthetic mails (fictional people,
reserved example domains and Ofcom drama numbers)."""

from __future__ import annotations

from pathlib import Path

from camsocs_pipeline.extract.events import redact_contacts
from camsocs_pipeline.extract.mail_text import clean_mail_text

FIXTURES = Path(__file__).parent / "fixtures" / "mail"


def clean(name: str, subject: str | None = None):
    return clean_mail_text((FIXTURES / name).read_text(encoding="utf-8"), subject=subject)


def test_a_digest_keeps_its_events_and_loses_signature_contacts_and_footer():
    result = clean("weekly_digest.txt", subject="This week at the Quokka Society")
    text = result.text
    assert "Wednesday 14 October, 7:30pm — Quokka Pub Quiz" in text
    assert "Week 3 Friday — Formal swap" in text
    # The person, their contacts and the list's footer are gone …
    for gone in ("Anna", "anna.example", "7700", "unsubscribe", "Copyright", "Example Lane"):
        assert gone not in text, gone
    assert "browser" not in text
    # … the organisation's own sign-off line stays: it names no one.
    assert "President, CU Quokka Society" in text
    assert "[email]" in text and "[phone]" in text
    assert result.removed["signature"] == 1
    assert result.removed["list footer"] >= 3
    assert result.summary().startswith("cleaned: ")


def test_a_reply_loses_the_quoted_message_and_the_device_line():
    result = clean("reply_with_quote.txt", subject="Re: Talk tonight")
    text = result.text
    assert 'the talk "Quokkas and Quantum" is tonight, Tuesday 13 October at 6pm' in text
    for gone in ("Carol", "carol.example", "Talks Officer", "iPhone", "Ben", "wrote"):
        assert gone not in text, gone
    assert result.removed["quoted reply"] == 1


def test_an_outlook_forward_keeps_the_forwarded_body_without_its_headers():
    result = clean("outlook_forward.txt", subject="FW: Quokka events this week")
    text = result.text
    assert "Our welcome drinks are on Thursday 8 October from 8pm, Old Library." in text
    # An event's own "From: … / To: …" times are not a mail header.
    assert "From: 8pm" in text and "To: 11pm" in text
    for gone in ("Dan", "Sent:", "soc-cuqas", "Erin", "she/her", "sympa", "____"):
        assert gone not in text, gone
    assert "Fitzwilliam College JCR" in text
    assert result.removed["forwarded headers"] == 1


def test_a_gmail_forward_and_a_german_sign_off():
    result = clean("gmail_forward.txt", subject="Fwd: Stammtisch")
    text = result.text
    assert "Every Wednesday at 7pm in the Maypole, starting Week 1." in text
    assert "The CUGS Committee" in text
    for gone in ("Forwarded message", "cugs@example.org", "Frank", "Date:", "Grüße"):
        assert gone not in text, gone


def test_a_reply_header_block_under_a_reply_subject_is_cut():
    mail = (
        "Yes, see you there on Saturday.\n\n"
        "From: Grace Example <grace@example.org>\n"
        "Sent: 05 October 2026 18:00\n"
        "To: Henry Example <henry@example.org>\n"
        "Subject: Rowing on Saturday\n\n"
        "Outing at 7am on Saturday 10 October.\n"
    )
    replied = clean_mail_text(mail, subject="RE: Rowing on Saturday").text
    assert replied == "Yes, see you there on Saturday."
    forwarded = clean_mail_text(mail, subject="FW: Rowing on Saturday").text
    assert "Outing at 7am on Saturday 10 October." in forwarded
    assert "Grace" not in forwarded


def test_a_thanks_line_never_swallows_an_event():
    text = clean_mail_text(
        "Thanks!\nTalk: Quantum Quokkas, Wed 14 Oct, 7pm, Lecture Theatre 1\n"
    ).text
    assert "Talk: Quantum Quokkas, Wed 14 Oct, 7pm, Lecture Theatre 1" in text


def test_plain_text_is_left_alone():
    result = clean_mail_text("Chess club meets every Monday at 7pm in the bar.")
    assert result.text == "Chess club meets every Monday at 7pm in the bar."
    assert result.summary() == ""


# --- ENG-284: the cleaner gives way to event information -------------------------


def test_h1_a_double_dash_between_events_is_no_signature():
    mail = (
        "Quiz night: Wednesday 14 October, 7pm, The Quokka Arms\n"
        "--\n"
        "Formal swap: Friday 16 October, 7:30pm, Wombat College\n"
        "Tickets £25\n\n"
        "Best,\nAnna Example\n07700 900123\n"
    )
    result = clean_mail_text(mail)
    assert "Quiz night: Wednesday 14 October, 7pm, The Quokka Arms" in result.text
    assert "Formal swap: Friday 16 October, 7:30pm, Wombat College" in result.text
    assert "Tickets £25" in result.text
    for gone in ("Anna", "07700", "[phone]"):
        assert gone not in result.text, gone
    assert result.removed["signature"] == 1


def test_h1_a_real_signature_after_the_delimiter_still_goes():
    mail = (
        "Quiz night: Wednesday 14 October, 7pm, The Quokka Arms\n\n"
        "-- \nAnna Example (she/her)\nSocial Secretary\n+44 7700 900123\n"
        "anna@example.org\n"
    )
    result = clean_mail_text(mail)
    assert result.text == "Quiz night: Wednesday 14 October, 7pm, The Quokka Arms"
    assert result.removed["signature"] == 1


def test_h1_a_long_section_after_the_delimiter_is_kept():
    events = "\n".join(f"Talk {n}: an evening of quokka facts" for n in range(10))
    text = clean_mail_text(f"Programme\n--\n{events}\n").text
    assert "Talk 0: an evening of quokka facts" in text
    assert "Talk 9: an evening of quokka facts" in text


def test_h2_event_from_to_times_are_no_header_block():
    mail = "Board games evening\nFrom: 7pm\nTo: 9pm\nDate: Friday 5 Dec\nVenue: Old Library\n"
    for subject in (None, "Re: Board games", "Fwd: Board games"):
        result = clean_mail_text(mail, subject=subject)
        assert result.text == mail.strip(), subject
        assert not result.removed, subject


def test_h2_an_address_in_a_value_does_not_make_times_a_header():
    mail = "Board games evening\nFrom: 7pm\nTo: soc@cam.ac.uk\nVenue: Old Library\n"
    text = clean_mail_text(mail, subject="Re: Board games").text
    assert "From: 7pm" in text and "Venue: Old Library" in text
    # The address itself still goes.
    assert "To: [email]" in text and "soc@" not in text


def test_h2_a_real_header_block_is_still_cut():
    mail = (
        "FYI\n\n"
        "From: Grace Example <grace@example.org>\n"
        "Date: Mon, 5 Oct 2026 at 12:00\n"
        "To: Henry Example\n"
        "Subject: Board games\n\n"
        "Board games evening, Friday 9 October from 7pm, Old Library.\n"
    )
    result = clean_mail_text(mail, subject="Fwd: Board games")
    assert "Board games evening, Friday 9 October from 7pm, Old Library." in result.text
    for gone in ("Grace", "Henry", "Date:", "Subject:"):
        assert gone not in result.text, gone
    assert result.removed["forwarded headers"] == 1


def test_h3_a_reminder_without_details_keeps_the_quoted_original():
    mail = (
        "Just a reminder, this is tonight! See you there.\n\n"
        "Cheers,\nBen Example\n\n"
        "On Mon, 12 Oct 2026 at 09:00, Carol Example <carol.example@example.org> wrote:\n"
        "> Dear all,\n"
        "> Our pub quiz is on Tuesday 13 October at 7pm in the Quokka Arms.\n"
        "> Tickets £3 at https://tix.example.org/quiz\n"
        ">\n"
        "> Best wishes,\n> Carol Example\n> Social Secretary\n> 07700 900123\n"
        ">\n"
        "> > On Sun, 11 Oct 2026, Dan Example <dan@example.org> wrote:\n"
        "> > Could we do it on Tuesday 13 October?\n"
    )
    result = clean_mail_text(mail, subject="Re: Pub quiz – this is tonight!")
    text = result.text
    assert "Just a reminder, this is tonight!" in text
    assert "Our pub quiz is on Tuesday 13 October at 7pm in the Quokka Arms." in text
    assert "Tickets £3 at https://tix.example.org/quiz" in text
    assert ">" not in text
    # The reply header, both sign-offs and the quote inside the quote still go.
    for gone in ("Ben", "Carol", "Dan", "wrote", "Social Secretary", "07700", "Could we"):
        assert gone not in text, gone
    assert result.removed["reply header"] == 1
    assert result.removed["quoted reply"] == 0


def test_h3_an_outlook_reply_without_details_keeps_the_original_body():
    mail = (
        "This is tonight!\n\n"
        "________________________________\n"
        "From: Grace Example <grace@example.org>\n"
        "Sent: 05 October 2026 18:00\n"
        "To: Henry Example <henry@example.org>\n"
        "Subject: Rowing on Saturday\n\n"
        "Outing at 7am on Saturday 10 October.\n\n"
        "Kind regards,\nGrace Example\n"
    )
    result = clean_mail_text(mail, subject="RE: Rowing on Saturday")
    assert result.text == "This is tonight!\n\nOuting at 7am on Saturday 10 October."


def test_h3_quoted_lines_stay_only_when_the_new_text_has_no_event():
    quoted = "> Pub quiz, Tuesday 13 October at 7pm, the Quokka Arms\n"
    kept = clean_mail_text("Bump! Who is coming?\n" + quoted).text
    assert kept == "Bump! Who is coming?\nPub quiz, Tuesday 13 October at 7pm, the Quokka Arms"
    dropped = clean_mail_text("Moved to Wednesday 14 October, same time.\n" + quoted)
    assert dropped.text == "Moved to Wednesday 14 October, same time."
    assert dropped.removed["quoted lines"] == 1


def test_h4_a_sign_off_stops_at_tickets_venues_links_and_a_postscript():
    mail = (
        "The Quokka Ball is on Saturday 5 December.\n\n"
        "Thanks!\n"
        "Tickets £5: https://tix.example.org/ball\n"
        "Venue: Old Divinity School\n"
        "https://quokka.example.org/ball\n"
        "P.S. Dress code is black tie.\n"
    )
    text = clean_mail_text(mail).text
    for kept in (
        "Tickets £5: https://tix.example.org/ball",
        "Venue: Old Divinity School",
        "https://quokka.example.org/ball",
        "P.S. Dress code is black tie.",
    ):
        assert kept in text, kept
    assert "Thanks" not in text


def test_h4_a_sign_off_stops_at_a_sentence_but_still_takes_names():
    mail = (
        "Cheers,\nAnna Example\nPresident, CU Quokka Society\n07700 900123\n"
        "We will also run a beginners' session the week after, everyone is welcome to come along\n"
    )
    text = clean_mail_text(mail).text
    assert "We will also run a beginners' session the week after" in text
    assert "President, CU Quokka Society" in text
    for gone in ("Anna", "07700", "[phone]", "Cheers"):
        assert gone not in text, gone


def test_h5_a_footer_line_in_an_event_paragraph_goes_alone():
    mail = (
        "View this email in your browser\n"
        "Quokka Pub Quiz — Wednesday 14 October, 7:30pm, The Quokka Arms\n\n"
        "Copyright © 2026 CU Quokka Society, All rights reserved.\n"
        "Tickets £3 at https://tix.example.org/quiz\n"
    )
    result = clean_mail_text(mail)
    assert "Quokka Pub Quiz — Wednesday 14 October, 7:30pm, The Quokka Arms" in result.text
    assert "Tickets £3 at https://tix.example.org/quiz" in result.text
    for gone in ("browser", "Copyright", "rights reserved"):
        assert gone not in result.text, gone
    assert result.removed["list footer"] == 2


def test_h5_a_late_footer_never_cuts_the_event_paragraphs_after_it():
    mail = (
        "Dear Quokkas,\n\nNews from the committee.\n\nMore news.\n\n"
        "To unsubscribe from this list, send a mail to sympa@lists.cam.ac.uk\n\n"
        "Formal swap — Friday 16 October, 7pm, Wombat College\n\n"
        "Our mailing address is:\n1 Example Lane, Cambridge\n\n"
        "Sent to subscribers of this list\n"
    )
    text = clean_mail_text(mail).text
    assert "Formal swap — Friday 16 October, 7pm, Wombat College" in text
    for gone in ("unsubscribe", "sympa", "mailing address", "Example Lane", "Sent to subscribers"):
        assert gone not in text, gone


def test_h5_a_footer_only_paragraph_still_goes_whole():
    result = clean_mail_text(
        "Quiz on Monday 12 October at 8pm.\n\n"
        "Our mailing address is:\nCU Quokka Society, 1 Example Lane, Cambridge CB1 1AA\n"
    )
    assert result.text == "Quiz on Monday 12 October at 8pm."


def test_a_minified_single_paragraph_mailchimp_mail_keeps_its_events():
    # `htmlToText` of a minified Mailchimp mail: no blank line anywhere.
    mail = (
        "View this email in your browser\n"
        "Quokka news\n"
        "Pub Quiz — Wednesday 14 October, 7:30pm, The Quokka Arms\n"
        "Tickets £3 at https://tix.example.org/quiz\n"
        "Best wishes,\nAnna Example\n"
        "Copyright © 2026 CU Quokka Society, All rights reserved.\n"
        "Our mailing address is:\n"
        "CU Quokka Society, 1 Example Lane, Cambridge CB1 1AA\n"
        "Want to change how you receive these emails?\n"
        "You can update your preferences or unsubscribe from this list.\n"
    )
    result = clean_mail_text(mail)
    assert result.text == (
        "Quokka news\n"
        "Pub Quiz — Wednesday 14 October, 7:30pm, The Quokka Arms\n"
        "Tickets £3 at https://tix.example.org/quiz"
    )
    assert result.removed["signature"] == 1


def test_h6_phone_redaction_leaves_urls_ids_and_times_alone():
    kept = [
        "Tickets: https://www.eventbrite.co.uk/e/quokka-quiz-tickets-0123456789012",
        "https://www.instagram.com/p/AbC123/?igsh=01234567890abc",
        "https://docs.google.com/forms/d/e/1FAIpQLSf01234567890123/viewform?usp=sf_link",
        "https://example.org/event?id=01223760000",
        "forms.gle/0123456789Abc and www.example.org/e/07700900123",
        "Order code 01234567890",
        "Event ID: 01223760000",
        "Ref #01234567890",
        "Times 0930 1030 1130",
        "Sessions at 0930, 1030 and 1130",
        "7:30pm on 28/10/2026",
        "Saturday 07.11.2026 19.30",
    ]
    for text in kept:
        assert redact_contacts(text) == text, text
        assert clean_mail_text(text).text == text, text


def test_h6_phone_numbers_and_addresses_are_still_redacted():
    text = (
        "Call 07700 900123, 07700-900-456, (01223) 760000, +44 (0)1223 760 000, "
        "+44 7700 900123 or +1 202 555 0143; mail anna.example@gmail.com or see "
        "https://example.org/join?who=anna.example@gmail.com"
    )
    redacted = redact_contacts(text)
    assert redacted.count("[phone]") == 6
    for gone in ("7700", "1223", "555", "anna", "gmail"):
        assert gone not in redacted, gone
    # The placeholder names no domain.
    assert redacted.count("[email]") == 2
    assert "https://example.org/join?who=[email]" in redacted


# --- review fixes (ENG-284) ------------------------------------------------------------------


def test_a_long_signature_or_one_with_office_hours_keeps_no_name():
    office = (
        "Quiz night Friday 7pm at the Bar.\n\n-- \nJane Doe\nPresident, CU Quokka Society\n"
        "Tel: 01223 123456\nOffice hours: Mon 10:00-12:00\n"
    )
    text = clean_mail_text(office).text
    assert "Quiz night Friday 7pm at the Bar." in text
    assert "President, CU Quokka Society" in text
    for gone in ("Jane", "Tel", "01223", "[phone]"):
        assert gone not in text, gone
    academic = (
        "Quiz night Friday 7pm.\n\n-- \nJane Doe\nPhD Candidate\nDept of X\n"
        "University of Cambridge\nRoom 12\nJJ Thomson Ave\nCambridge CB3 0FD\n"
        "Mobile: 07700 900123\nhttps://janedoe.example\n"
    )
    assert clean_mail_text(academic).text == "Quiz night Friday 7pm."


def test_a_kept_quote_brings_only_its_event_paragraphs():
    mail = (
        "Count me in\n\n"
        "On Mon, 3 Nov 2026 at 10:00, John Smith <john@example.com> wrote:\n"
        "> Quiz tonight 7pm, the Quokka Arms.\n>\n"
        "> Jane, hope the surgery went well.\n>\n"
        "> John Smith, 07700 900123\n"
    )
    text = clean_mail_text(mail, subject="Re: Quiz").text
    assert text == "Count me in\n\nQuiz tonight 7pm, the Quokka Arms."
    # A contact line inside an event paragraph goes too.
    same = clean_mail_text(
        "Count me in\n\nOn Mon, 3 Nov 2026, John Smith <john@example.com> wrote:\n"
        "> Quiz tonight 7pm.\n> John Smith, 07700 900123\n",
        subject="Re: Quiz",
    ).text
    assert same == "Count me in\n\nQuiz tonight 7pm."
    # Quoted lines without a reply marker are judged the same way.
    bare = clean_mail_text("Bump!\n> Dear Jane, sorry to hear the news.\n").text
    assert bare == "Bump!"


def test_a_forwarded_header_block_with_a_yearless_sent_line_is_cut():
    mail = (
        "FYI\n\n"
        "From: John Smith <john@example.com>\n"
        "Sent: Monday, 3 November 10:00\n"
        "To: Jane Doe <jane@example.com>\n"
        "Subject: Quiz\n\n"
        "Quiz Friday 7pm\n"
    )
    result = clean_mail_text(mail, subject="Fwd: Quiz")
    assert result.text == "FYI\n\nQuiz Friday 7pm"
    assert result.removed["forwarded headers"] == 1


def test_german_and_french_outlook_header_blocks_are_cut():
    german = (
        "FYI\n\n"
        "Von: Anna Beispiel <anna@example.de>\n"
        "Gesendet: Montag, 3. November 2026 10:00\n"
        "An: soc-quokka@lists.cam.ac.uk\n"
        "Betreff: Stammtisch\n\n"
        "Stammtisch Donnerstag 20 November, 8pm, The Eagle\n"
    )
    text = clean_mail_text(german, subject="WG: Stammtisch").text
    assert text == "FYI\n\nStammtisch Donnerstag 20 November, 8pm, The Eagle"
    french = (
        "Merci !\n\n"
        "De : Camille Dupont <camille@example.fr>\n"
        "Envoyé : lundi 3 novembre 2026 10:00\n"
        "À : soc-quokka@lists.cam.ac.uk\n"
        "Objet : Soirée\n\n"
        "> Soirée jeudi 20 novembre, 19h30, Keynes Hall.\n"
    )
    # The header's date is no event of the reply: the quoted event stays.
    text = clean_mail_text(french, subject="RE: Soirée").text
    assert text == "Merci !\n\nSoirée jeudi 20 novembre, 19h30, Keynes Hall."


def test_a_sign_off_keeps_the_post_and_organisation_but_not_the_name():
    for line, kept in (
        ("Alice Example, President of CU Quokka Society", "President of CU Quokka Society"),
        ("Alice Example | Social Secretary, Downing JCR", "Social Secretary, Downing JCR"),
    ):
        text = clean_mail_text(f"Quiz Friday 7pm.\n\nCheers,\n{line}\n").text
        assert text == f"Quiz Friday 7pm.\n\n{kept}", line


def test_more_valedictions_take_the_name_under_them():
    for valediction in ("Un abrazo,", "Saludos cordiales,", "A presto,", "Groetjes,", "BW,"):
        text = clean_mail_text(f"Quiz Friday 7pm.\n\n{valediction}\nPablo Example\n").text
        assert text == "Quiz Friday 7pm.", valediction
    assert clean_mail_text("Quiz Friday 7pm.\n\nBest wishes —\nAlice\n").text == "Quiz Friday 7pm."


def test_a_footer_link_never_keeps_the_footer_after_the_last_event():
    mail = (
        "CUGS Weekly\n"
        "Stammtisch this Friday 7pm at The Eagle. Tickets free.\n"
        "Copyright © 2026 CUGS, All rights reserved.\n"
        "You are receiving this email because you signed up at the freshers fair.\n"
        "Our mailing address is:\n"
        "CUGS, Cambridge\n"
        "You can update your preferences or unsubscribe from this list.\n"
        "Forward to a friend: https://forward.example.com/forward?u=abc\n"
        "Jane Doe, President, 07700 900123"
    )
    assert clean_mail_text(mail).text == (
        "CUGS Weekly\nStammtisch this Friday 7pm at The Eagle. Tickets free."
    )


def test_phone_numbers_after_booking_words_and_in_chat_links_are_redacted():
    for text, redacted in (
        ("For booking: 07700 900123", "For booking: [phone]"),
        ("Ref 07700 900123 - call Jane", "Ref [phone] - call Jane"),
        ("Pin 07700 900123", "Pin [phone]"),
        ("https://example.com/call?tel=07700900123", "https://example.com/call?tel=[phone]"),
        ("wa.me/447700900123", "wa.me/[phone]"),
        ("https://wa.me/447700900123", "https://wa.me/[phone]"),
        (
            "https://api.whatsapp.com/send?phone=447700900123&text=hi",
            "https://api.whatsapp.com/send?phone=[phone]&text=hi",
        ),
        ("tel:+447700900123", "tel:[phone]"),
    ):
        assert redact_contacts(text) == redacted, text
