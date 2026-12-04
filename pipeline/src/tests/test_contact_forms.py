"""Contact forms a site builder renders by script, contact-marked forms,
hosted form links worded as questions / suggestions / feedback, builder site
roots and hidden-address toggles (`sources/websites/page.py`, `links.py`)."""

from __future__ import annotations

import base64
import json

from camsocs_pipeline.sources.websites.links import (
    contact_form_rank,
    is_form_service,
    is_site_root,
)
from camsocs_pipeline.sources.websites.page import parse_page

URL = "https://quokkasoc.example/contact"


def page(body: str, url: str = URL):
    return parse_page(url, f"<html><head><title>Quokka</title></head><body>{body}</body></html>")


# --- builder forms -------------------------------------------------------------------------


def test_jetpack_fallback_block_is_a_message_form() -> None:
    body = (
        "<main><h2>Send Us a Message</h2>"
        '<div class="wp-block-jetpack-contact-form"><a href="/contact">Submit a form.</a></div>'
        "</main>"
    )
    parsed = page(body)
    assert parsed.message_form
    assert parsed.contact_form_marked


def test_jetpack_subscribe_block_is_no_message_form() -> None:
    body = (
        '<main><div class="wp-block-jetpack-subscriptions"><form>'
        '<input type="email" name="email"><button>Subscribe</button></form></div></main>'
    )
    assert not page(body).message_form


def test_a_jetpack_form_marked_comment_is_still_a_message_form() -> None:
    body = (
        "<main><form class='contact-form commentsblock jetpack-contact-form__form'>"
        "<input type='text' name='g3-name'><input type='email' name='g3-email'>"
        "<textarea id='contact-form-comment-g3-comment'></textarea></form></main>"
    )
    assert page(body).message_form


def test_a_wordpress_comment_form_stays_rejected() -> None:
    body = (
        "<main><form id='commentform' class='comment-form'><input type='text' name='author'>"
        "<textarea id='comment'></textarea></form></main>"
    )
    assert not page(body).message_form


def _sqs(fields: list[str], name: str = "Contact Form", cls: str = "sqs-block-form") -> str:
    context = {"formName": name, "formFields": [{"type": t, "title": t} for t in fields]}
    return (
        f'<div class="sqs-block {cls}"><div class="sqs-block-content">'
        '<script type="application/json" class="sqs-form-block-context">'
        f"{json.dumps(context)}</script></div></div>"
    )


def test_squarespace_form_block_with_a_text_area_is_a_message_form() -> None:
    parsed = page("<main><h2>Contact us</h2>" + _sqs(["name", "email", "textarea"]) + "</main>")
    assert parsed.message_form
    assert parsed.contact_form_marked


def test_squarespace_escaped_attribute_json_is_read() -> None:
    data = (
        "{&quot;formName&quot;:&quot;F&quot;,&quot;formFields&quot;:["
        "{&quot;type&quot;:&quot;email&quot;},{&quot;type&quot;:&quot;textarea&quot;}]}"
    )
    body = f'<main><div class="sqs-block-form" data-form-context="{data}"></div></main>'
    assert page(body).message_form


def test_squarespace_sign_up_and_newsletter_blocks_are_no_message_form() -> None:
    assert not page("<main>" + _sqs(["name", "email"]) + "</main>").message_form
    assert not page(
        "<main>" + _sqs(["email", "textarea"], name="Newsletter") + "</main>"
    ).message_form
    newsletter = _sqs(["email", "textarea"], cls="sqs-block-newsletter")
    assert not page("<main>" + newsletter + "</main>").message_form


def _ninja(types: list[str]) -> str:
    config = "var nfForms=nfForms||[];var form=[];form.fields=" + json.dumps(
        [{"type": t} for t in types]
    )
    src = base64.b64encode(config.encode()).decode()
    return (
        '<h2>Contact the committee</h2><div id="nf-form-3-cont" class="nf-form-cont"></div>'
        f'<script src="data:text/javascript;base64,{src}"></script>'
    )


def test_ninja_forms_configuration_with_a_message_is_a_message_form() -> None:
    parsed = page("<main>" + _ninja(["textbox", "email", "textarea", "submit"]) + "</main>")
    assert parsed.message_form
    assert parsed.contact_form_marked


def test_ninja_forms_without_a_message_field_is_none() -> None:
    assert not page("<main>" + _ninja(["textbox", "email", "submit"]) + "</main>").message_form


def test_a_form_built_of_divs_is_a_message_form() -> None:
    body = (
        '<main><div class="contact-form"><div><input type="text" name="firstName"></div>'
        '<div><input type="text" name="email"></div>'
        '<div class="db-field"><textarea name="message"></textarea></div>'
        '<button type="submit">SEND ENQUIRY</button></div></main>'
    )
    assert page(body).message_form


def test_a_lone_text_area_or_a_formless_comment_box_is_none() -> None:
    assert not page("<main><textarea name='notes'></textarea></main>").message_form
    body = (
        '<main><div><input type="email" name="email"><textarea id="comment"></textarea>'
        "<button>Post comment</button></div></main>"
    )
    assert not page(body).message_form


def test_a_one_line_message_field_beside_an_address_is_a_message_form() -> None:
    body = (
        '<main><form id="contact-form" action="/contact"><input name="data[name]" type="text">'
        '<input name="data[email]" type="email"><input name="data[message]" type="text">'
        "</form></main>"
    )
    assert page(body).message_form


def test_a_search_or_sign_up_form_without_text_area_is_none() -> None:
    body = (
        '<main><form><input type="email" name="email"><input type="text" name="first_name">'
        "<button>Sign up</button></form></main>"
    )
    assert not page(body).message_form


# --- contact marks -------------------------------------------------------------------------

_FORM = (
    '<form{attrs}><input type="text" name="name"><input type="email" name="email">'
    '<textarea name="message"></textarea></form>'
)


def test_contact_marks_by_id_action_wrapper_and_heading() -> None:
    assert page("<main>" + _FORM.format(attrs=' id="contact-form"') + "</main>").contact_form_marked
    assert page(
        "<main>" + _FORM.format(attrs=' action="./#contact"') + "</main>"
    ).contact_form_marked
    wrapped = (
        '<main><section id="contact-us"><div>' + _FORM.format(attrs="") + "</div></section></main>"
    )
    assert page(wrapped).contact_form_marked
    headed = "<main><h2>Get in touch</h2><div>" + _FORM.format(attrs="") + "</div></main>"
    assert page(headed).contact_form_marked


def test_unmarked_plugin_ids_and_sponsor_forms_are_not_contact_marked() -> None:
    plain = page("<main><h2>Book a session</h2>" + _FORM.format(attrs="") + "</main>")
    assert plain.message_form and not plain.contact_form_marked
    plugin = '<main><div id="contact-form-920">' + _FORM.format(attrs="") + "</div></main>"
    assert not page(plugin).contact_form_marked
    sponsor = '<main><div id="sponsorscontactform">' + _FORM.format(attrs="") + "</div></main>"
    assert not page(sponsor).contact_form_marked


def test_a_registration_form_in_an_enquiry_section_is_not_contact_marked() -> None:
    # A paid summit's sign-up form sits in section#enquiry under "Register
    # for the summit" (cambridgeindustrialisation.org/ces-2026).
    summit = (
        '<main><section id="enquiry"><div class="wrap"><div>Register</div>'
        "<h2>Register for the summit</h2><p>Complete the form below.</p>"
        '<div class="card">' + _FORM.format(attrs="") + "</div></div></section></main>"
    )
    assert page(summit).message_form and not page(summit).contact_form_marked
    # Under a contact heading, an intro that says payment still makes it one.
    paid = (
        "<main><h2>Get in touch</h2><p>After you submit, the payment details appear.</p>"
        "<div>" + _FORM.format(attrs="") + "</div></main>"
    )
    assert not page(paid).contact_form_marked


def test_only_near_wrappers_mark_a_form() -> None:
    deep = "<div>" * 7 + _FORM.format(attrs="") + "</div>" * 7
    assert not page('<main id="contact-page">' + deep + "</main>").contact_form_marked
    near = '<section id="contact">' + "<div>" * 4 + _FORM.format(attrs="") + "</div>" * 4
    assert page("<main>" + near + "</section></main>").contact_form_marked


def test_a_partners_page_is_marked_as_such() -> None:
    body = '<main><section id="contact"><h2>Get in Touch</h2>' + _FORM.format(attrs="")
    partner = parse_page("https://mwa.example/partner/", body + "</section></main>")
    assert partner.contact_form_marked and partner.partner_page
    titled = parse_page(
        "https://mwa.example/work-with-us",
        "<title>Partner with us</title>" + body + "</section></main>",
    )
    assert titled.partner_page
    named = parse_page(
        "https://help.example/contact-us",
        "<title>Helambu Livelihood Partnership</title>" + body + "</section></main>",
    )
    assert not named.partner_page


# --- hosted form links ---------------------------------------------------------------------

GFORM = "https://docs.google.com/forms/d/e/1/viewform"


def test_form_links_worded_as_questions_suggestions_feedback_complaints() -> None:
    assert contact_form_rank(GFORM, "Contact form →") == 0
    assert contact_form_rank(GFORM, "Submit Questions/feedback to your MCR Committee") == 0
    assert contact_form_rank("https://forms.office.com/e/x", "Suggestions form") == 1
    assert contact_form_rank(GFORM, "Complaints/Feedback") == 1
    assert contact_form_rank(GFORM, "Submit a question!") == 1
    assert contact_form_rank(GFORM, "Anonymous feedback") == 1


def test_event_feedback_speaker_suggestions_and_long_anchors_are_no_contact_form() -> None:
    assert contact_form_rank(GFORM, "Event feedback form") is None
    assert contact_form_rank(GFORM, "Suggest a speaker") is None
    assert contact_form_rank(GFORM, "Join the society") is None
    long = "Read our long write-up of last term's questions and answers session"
    assert contact_form_rank(GFORM, long) is None
    assert contact_form_rank(GFORM, "Update your contact details") is None


def test_rank_zero_wording_for_a_speaker_panel_registration_or_emergency_is_no_contact_form() -> (
    None
):
    assert contact_form_rank(GFORM, "Submit your questions for the speaker") is None
    assert contact_form_rank(GFORM, "Send us your questions for the panel") is None
    q_and_a = "Submit your questions for our Q&A with the Chancellor here"
    assert contact_form_rank(GFORM, "here", q_and_a) is None
    register = "To register, fill in the form here and contact us with questions"
    assert contact_form_rank(GFORM, "here", register) is None
    assert contact_form_rank(GFORM, "Emergency contact form") is None
    assert contact_form_rank(GFORM, "Selwyn JCR Welfare Contact Hours Sign up") is None
    # Said to us, questions are a line to the committee.
    assert contact_form_rank(GFORM, "Send us your questions") == 0
    assert contact_form_rank(GFORM, "Submit your questions") == 1


def test_welfare_incident_and_college_service_forms_are_no_contact_form() -> None:
    assert contact_form_rank(GFORM, "Welfare Concerns/Incidents") is None
    assert contact_form_rank(GFORM, "Report harassment") is None
    for service in ("Catering feedback", "Formal feedback", "Ball feedback"):
        assert contact_form_rank(GFORM, service) is None
    assert contact_form_rank(GFORM, "JCR Feedback") == 1


def test_sentence_feedback_must_be_addressed_to_the_society() -> None:
    readings = (
        "If you want to come along, get in contact with our convenor; and if you have any"
        " suggestions for readings we could cover, please let us know"
    )
    assert contact_form_rank(GFORM, "here", readings) is None
    assert contact_form_rank(GFORM, "here", readings, on_contact_page=True) is None
    panel = "Let us know of any questions you have by filling in this google form"
    assert contact_form_rank(GFORM, "this google form", panel) is None
    addressed = "Send your suggestions to the committee by filling in this form"
    assert contact_form_rank(GFORM, "this form", addressed) == 1
    assert contact_form_rank(GFORM, "Suggestions for speakers") is None


def test_a_click_here_anchor_is_judged_by_its_sentence() -> None:
    sentence = "Please click here to voice any concerns or suggestions you have about college life"
    # On the contact page the sentence is addressed to the society; elsewhere
    # it must say so.
    assert contact_form_rank(GFORM, "here", sentence, on_contact_page=True) == 1
    assert contact_form_rank(GFORM, "here", sentence) is None
    assert contact_form_rank(GFORM, "here", "") is None
    assert contact_form_rank(GFORM, "here", "Click here to sign up for the trip") is None
    # A bare "contact" in a sentence may be about somebody else.
    assert (
        contact_form_rank(GFORM, "here", "Get in contact with the captain or fill in here") is None
    )
    assert contact_form_rank(GFORM, "this form", "Get in touch by filling in this form") == 0


def test_parse_page_keeps_the_sentence_of_a_click_here_link() -> None:
    body = (
        '<main><div class="paragraph">Please click <a href="https://docs.google.com/forms/d/e/1/'
        'viewform">here</a> to voice any concerns or suggestions you have. Thanks!</div></main>'
    )
    link = next(link for link in page(body).links if "docs.google.com" in link.url)
    assert link.context.startswith("Please click here to voice any concerns")
    assert contact_form_rank(link.url, link.text, link.context, on_contact_page=True) == 1
    named = page('<main><p>See the <a href="https://forms.gle/a">Contact form</a>.</p></main>')
    assert named.links[0].context == ""


def test_new_form_hosts() -> None:
    assert is_form_service("https://forms.cloud.microsoft/e/abc")
    assert is_form_service("https://airtable.com/shrFsZHH7aAjAR20h")
    assert is_form_service("https://airtable.com/appX/pagY/form")
    assert not is_form_service("https://airtable.com/appX/tblY")


# --- builder site roots --------------------------------------------------------------------


def test_builder_site_roots() -> None:
    assert is_site_root("https://quokkasoc.example/")
    assert is_site_root("https://quokkasoc.example/index.html")
    assert is_site_root("https://quokka.wixsite.com/quokkasoc")
    assert not is_site_root("https://quokka.wixsite.com/quokkasoc/contact")
    assert is_site_root("https://sites.google.com/view/quokkasoc")
    assert is_site_root("https://quokkasoc.github.io/")

    # On github.io and notion.site a path is the root only when the host's
    # or the repository's name is the society's.
    def named(name: str) -> bool:
        return "quokka" in name

    assert not is_site_root("https://quokkasoc.github.io/site/")
    assert is_site_root("https://quokkasoc.github.io/site/", named)
    assert is_site_root("https://jsmith.github.io/quokka-web/", named)
    assert not is_site_root("https://jsmith.github.io/cv", named)
    assert not is_site_root("https://jsmith.github.io/quokka/about", named)
    assert not is_site_root("https://kingsjcr.notion.site/Quokka-Society-abc123", named)
    assert is_site_root("https://quokkasoc.notion.site/About-Us-e802", named)
    assert is_site_root("https://kingsjcr.notion.site/")
    assert is_site_root("https://quokka.soc.srcf.net/wordpress/")
    assert is_site_root("https://srcf.ucam.org/quokka/")
    assert not is_site_root("https://www.quokka.cam.ac.uk/societies/chess")
    assert not is_site_root("https://dojo.example/university")


# --- hidden addresses ----------------------------------------------------------------------


def test_a_show_emails_toggle_counts_as_hidden_addresses() -> None:
    body = '<main><a rel="external">[Show Emails]</a><button>Reveal email</button></main>'
    assert page(body).obfuscated_emails == 2
    assert (
        page("<main><a href='/emails'>Emails from the president</a></main>").obfuscated_emails == 0
    )


def test_a_newsletter_form_with_a_hidden_message_field_is_no_message_form() -> None:
    # A Framer newsletter form carries one-line honeypot fields ("message",
    # "subject"): the words above it say what it is.
    body = (
        "<main><h2>Subscribe to our newsletter</h2>"
        '<form class="framer-form"><input type="email" name="Email">'
        '<input type="text" name="message"><input type="text" name="subject">'
        "<button>Submit</button></form></main>"
    )
    parsed = page(body)
    assert not parsed.message_form
    assert parsed.signup_forms
