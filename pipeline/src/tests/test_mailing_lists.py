"""Mailing-list sign-ups on society sites: list hosts, old University Mailman
pages checked against the public Sympa search, other Mailman servers,
newsletter services, hosted forms an anchor calls a mailing-list sign-up,
on-page sign-up forms and list names in a page's text. Offline: small HTML
strings and respx."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from camsocs_pipeline.sources.base import PoliteClient
from camsocs_pipeline.sources.sympa import info_url, is_public_name
from camsocs_pipeline.sources.websites.enrich import Enricher, Target, _list_named
from camsocs_pipeline.sources.websites.links import (
    ghost_portal_signup,
    is_generic_anchor,
    is_join_link,
    list_name_of,
    mailing_list_form,
    mailing_list_of,
    members_only,
    says_mailing_list,
    shared_list_host,
)
from camsocs_pipeline.sources.websites.page import parse_page

UA = "camsocs-test/0.1 (+https://example.org/camsocs)"
SEARCH = "https://lists.cam.ac.uk/sympa/search_list/soc-"
SEARCH_PAGE = """
<ul class="listenum">
  <li class="listenum"><a href="/sympa/info/soc-cuqas"><script>document.write("x")</script></a>
    <p class="listenum">Cambridge University Quokka Appreciation Society</p></li>
  <li class="listenum"><a href="/sympa/info/soc-cuqas-interested"></a>
    <p class="listenum">Interested in quokkas</p></li>
  <li class="listenum"><a href="/sympa/info/soc-cuqas-committee"></a>
    <p class="listenum">CUQAS committee</p></li>
</ul>
"""
QUOKKA = Target(
    key="org-quokka",
    name="Quokka Appreciation Society",
    aliases=["CUQAS"],
    website="https://quokka.example/",
)


# --- links -------------------------------------------------------------------------------------


def test_old_university_mailman_pages_name_a_sympa_list_without_a_url() -> None:
    assert mailing_list_of("https://lists.cam.ac.uk/mailman/listinfo/soc-cuqas") == (
        {"platform": "sympa"},
        "soc-cuqas",
    )
    assert mailing_list_of("http://lists.cam.ac.uk/mailman/listinfo/Soc-CUQAS-news/") == (
        {"platform": "sympa"},
        "soc-cuqas-news",
    )
    # A committee or year list is not a sign-up; nor is a non-society list.
    assert mailing_list_of("https://lists.cam.ac.uk/mailman/listinfo/soc-cuqas-committee") is None
    assert mailing_list_of("https://lists.cam.ac.uk/mailman/listinfo/soc-cuqas-2019") is None
    assert mailing_list_of("https://lists.cam.ac.uk/mailman/listinfo/damtp-seminars") is None
    assert mailing_list_of("https://lists.cam.ac.uk/mailman/admin/soc-cuqas") is None
    assert mailing_list_of("https://lists.cam.ac.uk/pipermail/soc-cuqas/") is None


def test_other_mailman_servers_are_sign_up_pages_as_linked() -> None:
    value, sympa = mailing_list_of("https://lists.srcf.net/mailman/listinfo/cuams-list")
    assert value == {
        "platform": "other",
        "signupUrl": "https://lists.srcf.net/mailman/listinfo/cuams-list",
    }
    assert sympa is None
    # As linked (a society's own server may answer on http only), without
    # its fragment.
    assert mailing_list_of("http://www.srcf.ucam.org/mailman/listinfo/kendo-interested#x")[0] == {
        "platform": "other",
        "signupUrl": "http://www.srcf.ucam.org/mailman/listinfo/kendo-interested",
    }
    assert mailing_list_of("https://lists.example.org/postorius/lists/news.example.org/")
    assert mailing_list_of("https://lists.srcf.net/mailman/listinfo/cuams-committee") is None
    assert mailing_list_of("https://lists.srcf.net/mailman/admin/cuams-list") is None
    assert mailing_list_of("https://lists.srcf.net/pipermail/cuams-list/") is None
    assert shared_list_host("https://lists.srcf.net/mailman/listinfo/cuams-list")
    assert not shared_list_host("https://lists.cam.ac.uk/sympa/info/soc-cuqas")
    assert list_name_of("https://lists.srcf.net/mailman/listinfo/cuams-list") == "cuams-list"


@pytest.mark.parametrize(
    "url",
    [
        "https://thequokkaproject.eo.page/8pw9z",
        "https://stats.sender.net/forms/dBJkYd/view",
        "https://sibforms.com/serve/MUIFAB",
        "https://landing.mailerlite.com/webforms/landing/x1y2",
        "https://quokkas.substack.com/",
        "https://quokkas.substack.com/subscribe",
        "https://substack.com/@quokkas",
        "https://buttondown.email/quokkas",
        "https://quokkas.beehiiv.com/subscribe",
    ],
)
def test_newsletter_services_are_sign_up_pages(url: str) -> None:
    value, sympa = mailing_list_of(url)
    assert value["platform"] == "other"
    assert value["signupUrl"].startswith("https://")
    assert sympa is None


@pytest.mark.parametrize(
    "url",
    [
        "https://quokkas.substack.com/p/a-post-about-quokkas",
        "https://substack.com/",
        "https://substack.com/home",
        "https://eo.page/",
        "https://www.sender.net/pricing",
        "https://www.cuquokkas.org/newsletter",
    ],
)
def test_other_pages_of_those_services_are_not(url: str) -> None:
    assert mailing_list_of(url) is None


def test_substack_is_a_shared_host() -> None:
    assert shared_list_host("https://quokkas.substack.com/")
    assert list_name_of("https://quokkas.substack.com/") == "quokkas"
    assert list_name_of("https://substack.com/@cuquokkas") == "cuquokkas"
    assert not shared_list_host("https://thequokkaproject.eo.page/8pw9z")


def test_a_hosted_form_the_anchor_calls_a_mailing_list_is_its_sign_up() -> None:
    form = "https://forms.gle/abc123"
    assert mailing_list_form(form, "Join our mailing list!") == {
        "platform": "other",
        "signupUrl": form,
    }
    assert mailing_list_form(form, "MAILING LIST")
    assert mailing_list_form("https://docs.google.com/forms/d/e/x/viewform#top", "Newsletter") == {
        "platform": "other",
        "signupUrl": "https://docs.google.com/forms/d/e/x/viewform",
    }
    # Not a list, or not the public's list.
    assert mailing_list_form(form, "Membership form") is None
    assert mailing_list_form(form, "Alumni mailing list") is None
    assert mailing_list_form(form, "Committee applications") is None
    # A list's words on a link that is no hosted form.
    assert mailing_list_form("https://www.quokka.example/news", "Mailing list") is None
    assert mailing_list_form("https://www.youtube.com/@quokkas", "Subscribe") is None


def test_a_here_anchor_is_read_with_its_sentence() -> None:
    form = "https://forms.gle/abc123"
    sentence = "Click here to sign up for our mailing list."
    assert is_generic_anchor(form, "here")
    assert is_generic_anchor(form, "https://forms.gle/abc123")
    assert not is_generic_anchor(form, "Join CUQAS")
    # The contact-form reader's anchors too (one predicate, `GENERIC_ANCHOR`).
    assert is_generic_anchor(form, "the link")
    assert is_generic_anchor(form, "Click here.")
    assert is_generic_anchor(form, "www.example.org/form")
    assert is_generic_anchor(form, "")
    assert mailing_list_form(form, "here", sentence)
    # The sentence only counts for an anchor that says nothing itself.
    assert mailing_list_form(form, "Interest form", sentence) is None
    # A sentence about membership is a join form's.
    assert mailing_list_form(form, "here", "Become a member here and join our mailing list") is None
    assert says_mailing_list("here", sentence, form)
    assert says_mailing_list("Subscribe to our mailing list")
    assert not says_mailing_list("Email", "", "https://lists.srcf.net/mailman/listinfo/x")
    assert not says_mailing_list("Alumni mailing list")


def test_a_mailing_list_form_is_no_join_link() -> None:
    form = "https://docs.google.com/forms/d/e/x/viewform"
    assert not is_join_link(form, "Sign up to our mailing list!")
    assert not is_join_link(form, "Join our mailing list")
    assert is_join_link(form, "Membership and mailing list sign-up")
    assert is_join_link(form, "Join us")


def test_a_ghost_portal_sign_up_on_the_sites_own_host() -> None:
    assert ghost_portal_signup("https://quokka.example/#/portal/", "Subscribe", "quokka.example")
    assert ghost_portal_signup("https://www.quokka.example/#/portal", "Sign up", "quokka.example")
    assert (
        ghost_portal_signup("https://quokka.example/#/portal/", "Sign in", "quokka.example") is None
    )
    assert (
        ghost_portal_signup("https://other.example/#/portal/", "Subscribe", "quokka.example")
        is None
    )
    assert (
        ghost_portal_signup("https://quokka.example/about", "Subscribe", "quokka.example") is None
    )
    # A redirect's click-tracking parameters on the page address are dropped.
    assert ghost_portal_signup(
        "https://quokka.example/?utm_source=oldsite&utm_medium=redirect#/portal/",
        "Subscribe",
        "quokka.example",
    ) == {"platform": "other", "signupUrl": "https://quokka.example/#/portal/"}


def test_a_list_on_a_page_for_parents_or_alumni_is_not_the_publics() -> None:
    form = "https://docs.google.com/forms/d/e/x/viewform"
    anchor = "Sign up for the CUBC Email List"
    assert mailing_list_form(form, anchor)
    page = "Parent Information – CUBC /row-with-us-2/parent-information/"
    assert mailing_list_form(form, anchor, page=page) is None
    assert mailing_list_form(form, anchor, page="Alumni /alumni/") is None


def test_sympa_names_and_links() -> None:
    assert is_public_name("soc-cuqas-interested")
    assert not is_public_name("soc-cuqas-committee")
    assert not is_public_name("damtp-seminars")
    assert info_url("soc-CUQAS") == "https://lists.cam.ac.uk/sympa/info/soc-cuqas"


# --- page --------------------------------------------------------------------------------------


def test_only_anchors_that_say_nothing_keep_their_sentence() -> None:
    page = parse_page(
        "https://quokka.example/",
        """<body><main>
        <p>Click <a href="https://forms.gle/abc">here</a> to sign up for our mailing list.</p>
        <p>Read <a href="/about">about the society</a> and its quokkas.</p>
        </main></body>""",
    )
    here, about = page.links
    assert here.context == "Click here to sign up for our mailing list."
    assert about.context == ""


def _forms(body: str) -> list[tuple[str | None, str, bool]]:
    page = parse_page("https://quokka.example/", f"<html><body>{body}</body></html>")
    return [(form.action, form.region, form.mailchimp) for form in page.signup_forms]


def test_sign_up_forms_on_a_page() -> None:
    # Mailchimp for WordPress: the plugin posts to the site itself.
    assert _forms(
        '<footer><p>Sign up for our newsletter.</p><form id="mc4wp-form-1" class="mc4wp-form" '
        'method="post"><input type="email" name="EMAIL"></form></footer>'
    ) == [(None, "footer", True)]
    # A native form under a heading that says mailing list.
    assert _forms(
        '<section aria-label="Mailing list"><div><h2>Sign up to our mailing list!</h2></div>'
        '<form action="" method="POST"><input type="email" name="email">'
        "<button>Sign me up</button></form></section>"
    ) == [(None, "main", False)]
    # A Sympa subscribe action is read as the list it posts to.
    assert _forms(
        '<form action="https://lists.cam.ac.uk/sympa/subscribe/soc-cuqas">'
        '<input type="text" name="email"><input type="submit" value="Subscribe"></form>'
    ) == [("https://lists.cam.ac.uk/sympa/subscribe/soc-cuqas", "main", False)]


@pytest.mark.parametrize(
    "body",
    [
        # Search, comment and log-in forms.
        '<form role="search" class="search-form"><input type="email" name="email">'
        "<button>Subscribe</button></form>",
        '<h3>Subscribe</h3><form id="commentform"><input type="email" name="email">'
        "<textarea name=comment></textarea></form>",
        '<h3>Newsletter</h3><form><input type="email" name="email">'
        '<input type="password" name="pw"></form>',
        # No address field.
        "<h3>Join our mailing list</h3><form><input type=text name=name></form>",
        # Nothing says mailing list.
        '<h3>Get a quote</h3><form><input type="email" name="email"><button>Send</button></form>',
        # An event's tickets.
        '<h3>Subscribe for tickets</h3><form><input type="email" name="email"></form>',
        # A Jetpack "follow this blog" form that says nothing of a list.
        '<aside class="jetpack_subscription_widget"><h2>Follow Blog via Email</h2>'
        '<form action="https://subscribe.wordpress.com" id="subscribe-blog">'
        '<input type="email" name="email"><button>Follow</button></form></aside>',
        # WordPress.com's hidden action bar.
        '<div id="actionbar"><div class="actnbr-follow-bubble"><p>Want updates?</p>'
        '<form action="https://subscribe.wordpress.com"><input type="email" name="email">'
        "</form></div></div>",
        # A Squarespace newsletter block with no storage set up.
        '<div class="sqs-block sqs-block-newsletter"><div class="newsletter-form-banner">'
        "needs a storage option</div><div><form class=newsletter-form>"
        '<input type="email" name="email"></form></div></div>',
    ],
)
def test_forms_that_are_not_sign_ups(body: str) -> None:
    assert _forms(body) == []


def test_a_jetpack_form_counts_where_it_says_email_list() -> None:
    assert _forms(
        "<div><h2>Subscribe to the journal</h2><p>Be added to our email list.</p></div>"
        '<form id="subscribe-blog" action="https://wordpress.com/email-subscriptions">'
        '<input type="email" name="email"></form>'
    ) == [("https://wordpress.com/email-subscriptions", "main", False)]


# --- enrichment --------------------------------------------------------------------------------


def polite(tmp_path: Path) -> PoliteClient:
    return PoliteClient(
        user_agent=UA,
        cache_dir=tmp_path / "cache",
        min_interval=0.0,
        max_retries=0,
        sleep=lambda _s: None,
    )


def html(body: str) -> httpx.Response:
    return httpx.Response(200, text=body, headers={"content-type": "text/html; charset=utf-8"})


def site(net: respx.MockRouter, body: str, *, sympa: bool = True) -> None:
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").mock(
        return_value=html(
            "<html><head><title>Cambridge Quokka Appreciation Society</title></head><body>"
            f"<main><p>The Cambridge University Quokka Appreciation Society.</p>{body}</main>"
            "</body></html>"
        )
    )
    if sympa:
        net.get("https://lists.cam.ac.uk/robots.txt").respond(404)
        net.get(SEARCH).mock(return_value=html(SEARCH_PAGE))


def mailing(tmp_path: Path, target: Target = QUOKKA) -> tuple[dict[str, str], str, str | None]:
    result = Enricher(polite(tmp_path), None).enrich(target)
    found = [
        (obs.value, obs.extractor, record.internal.get("sympa_list"))
        for record in result.website
        for obs in record.fields
        if obs.field == "mailingList"
    ]
    assert len(found) <= 1
    return found[0] if found else None  # type: ignore[return-value]


def test_an_old_mailman_link_becomes_the_listed_sympa_list(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(
        net,
        '<p><a href="https://lists.cam.ac.uk/mailman/listinfo/soc-cuqas">Mailing list</a></p>',
    )
    assert mailing(tmp_path) == (
        {"platform": "sympa", "signupUrl": "https://lists.cam.ac.uk/sympa/info/soc-cuqas"},
        "website.mailing_list",
        "soc-cuqas",
    )


def test_an_old_mailman_link_to_an_unlisted_list_is_dropped(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(
        net,
        '<p><a href="https://lists.cam.ac.uk/mailman/listinfo/soc-cuqas-old">Mailing list</a></p>',
    )
    assert mailing(tmp_path) is None


def test_an_old_mailman_link_is_dropped_when_the_search_cannot_be_read(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(
        net,
        '<p><a href="https://lists.cam.ac.uk/mailman/listinfo/soc-cuqas">Mailing list</a></p>',
        sympa=False,
    )
    net.get("https://lists.cam.ac.uk/robots.txt").respond(404)
    net.get(SEARCH).respond(503)
    assert mailing(tmp_path) is None


def test_a_shared_mailman_host_counts_when_named_or_said(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(
        net,
        '<p><a href="https://lists.srcf.net/mailman/listinfo/cuqas-main">Email</a></p>',
        sympa=False,
    )
    value, extractor, _ = mailing(tmp_path)
    assert value == {
        "platform": "other",
        "signupUrl": "https://lists.srcf.net/mailman/listinfo/cuqas-main",
    }
    assert extractor == "website.mailing_list"


def test_another_groups_list_on_a_shared_host_is_not_the_societys(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(
        net,
        '<p>Our friends: <a href="https://lists.srcf.net/mailman/listinfo/wombats">Wombats</a></p>',
        sympa=False,
    )
    assert mailing(tmp_path) is None


def test_a_here_link_to_a_form_in_a_mailing_list_sentence(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(
        net,
        '<p>Click <a href="https://forms.gle/quokka1">here</a> to sign up to our mailing list.</p>'
        '<p><a href="https://forms.gle/member2">Membership form</a></p>',
        sympa=False,
    )
    value, extractor, _ = mailing(tmp_path)
    assert value == {"platform": "other", "signupUrl": "https://forms.gle/quokka1"}
    assert extractor == "website.mailing_list_form"


def test_a_list_host_beats_a_form_and_a_form_beats_a_sign_up_box(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(
        net,
        '<form class="mc4wp-form"><input type="email" name="EMAIL"></form>'
        '<p><a href="https://forms.gle/quokka1">Join our mailing list</a></p>'
        '<p><a href="https://quokka.us1.list-manage.com/subscribe?u=1&amp;id=2">News</a></p>',
        sympa=False,
    )
    value, _extractor, _ = mailing(tmp_path)
    assert value["platform"] == "mailchimp"
    assert value["signupUrl"].startswith("https://quokka.us1.list-manage.com/subscribe")


def test_a_sign_up_box_gives_the_page_that_holds_it(tmp_path: Path, net: respx.MockRouter) -> None:
    site(
        net,
        "<div><h2>Sign up to our mailing list</h2></div>"
        '<form method="post"><input type="email" name="email"><button>Go</button></form>',
        sympa=False,
    )
    assert mailing(tmp_path) == (
        {"platform": "other", "signupUrl": "https://quokka.example/"},
        "website.signup_form",
        None,
    )


def test_a_list_named_in_the_text_when_listed_and_the_societys(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(
        net,
        "<p>We add you to soc-cuqas-interested at the Freshers' Fair. Other societies use "
        "soc-wombats too.</p>",
    )
    assert mailing(tmp_path) == (
        {
            "platform": "sympa",
            "signupUrl": "https://lists.cam.ac.uk/sympa/info/soc-cuqas-interested",
        },
        "website.sympa_name",
        "soc-cuqas-interested",
    )


def test_a_list_named_in_the_text_that_is_not_listed_is_dropped(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(net, "<p>Our old list was soc-cuqas-news.</p>")
    assert mailing(tmp_path) is None


def test_a_sub_page_of_another_bodys_site_ignores_its_forms(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    net.get("https://gym.example/robots.txt").respond(404)
    net.get("https://gym.example/clubs/quokka").mock(
        return_value=html(
            "<html><body><main><p>The Cambridge University Quokka Appreciation Society trains "
            'here.</p><p><a href="https://forms.gle/gymnews">Mailing list</a></p></main>'
            '<footer><h3>Newsletter</h3><form class="mc4wp-form">'
            '<input type="email" name="EMAIL"></form></footer></body></html>'
        )
    )
    target = Target(
        key="org-quokka",
        name="Quokka Appreciation Society",
        website="https://gym.example/clubs/quokka",
    )
    assert mailing(tmp_path, target) is None


def test_an_alumnae_list_is_not_the_public_list() -> None:
    assert mailing_list_of("https://www.srcf.ucam.org/mailman/listinfo/quokka-alumnae") is None
    assert not is_public_name("soc-cuqas-alumnae")


def test_an_embedded_form_under_mailing_list_words() -> None:
    assert _forms(
        "<p>Join our society mailing list, a weekly bulletin, below:</p>"
        '<iframe src="https://docs.google.com/forms/d/e/x/viewform?embedded=true"></iframe>'
    ) == [("https://docs.google.com/forms/d/e/x/viewform?embedded=true", "main", False)]
    # An embedded form under other words (a contact form) is none.
    assert (
        _forms(
            "<p>Send us a message:</p>"
            '<iframe src="https://docs.google.com/forms/d/e/x/viewform?embedded=true"></iframe>'
        )
        == []
    )


def test_a_text_field_labelled_email_is_an_address_field() -> None:
    assert _forms(
        '<form action="//www.weebly.com/weebly/apps/formSubmit.php">'
        "<h2>Join our mailing list today!</h2><label for=u1>Email</label>"
        '<input type="text" id="u1" name="_u1"></form>'
    ) == [("https://www.weebly.com/weebly/apps/formSubmit.php", "main", False)]


def test_a_subscribe_box_under_contact_words_is_no_mailing_list() -> None:
    assert (
        _forms(
            "<h2>Contact</h2><p>Questions? Get in touch.</p>"
            '<form name="Subscribe form"><input type="email" name="email"><button>Send</button>'
            "</form>"
        )
        == []
    )
    # A form that marks itself a newsletter sign-up counts beside "get in touch".
    assert _forms(
        "<p>Join us today or get in touch.</p>"
        '<form class="newsletter-form"><input type="email" name="email"></form>'
    ) == [(None, "main", False)]


def test_a_shared_list_named_by_the_societys_initials(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    net.get("https://drones.example/robots.txt").respond(404)
    net.get("https://drones.example/").mock(
        return_value=html(
            "<html><body><main><p>The Cambridge University Drone Society flies drones.</p>"
            '<a href="https://lists.srcf.net/mailman/listinfo/cuds-society-main">Mail</a>'
            "</main></body></html>"
        )
    )
    target = Target(key="org-drone", name="Drone Society", website="https://drones.example/")
    value, _extractor, _ = mailing(tmp_path, target)
    assert value["signupUrl"] == "https://lists.srcf.net/mailman/listinfo/cuds-society-main"


def test_a_linktree_form_called_mailing_list(tmp_path: Path, net: respx.MockRouter) -> None:
    tree = {
        "props": {
            "pageProps": {
                "account": {
                    "links": [
                        {"title": "Join our mailing list!", "url": "https://forms.gle/list1"},
                        {"title": "Membership form", "url": "https://forms.gle/member2"},
                    ]
                }
            }
        }
    }
    net.get("https://linktr.ee/robots.txt").respond(404)
    net.get("https://linktr.ee/cuqas").mock(
        return_value=html(
            '<html><body><script id="__NEXT_DATA__" type="application/json">'
            f"{json.dumps(tree)}</script></body></html>"
        )
    )
    target = Target(
        key="org-quokka", name="Quokka Appreciation Society", linktree="https://linktr.ee/cuqas"
    )
    result = Enricher(polite(tmp_path), None).enrich(target)
    fields = {(obs.field, json.dumps(obs.value)) for r in result.linktree for obs in r.fields}
    assert (
        "mailingList",
        json.dumps({"platform": "other", "signupUrl": "https://forms.gle/list1"}),
    ) in fields
    assert ("joinUrl", json.dumps("https://forms.gle/member2")) in fields
    assert ("joinUrl", json.dumps("https://forms.gle/list1")) not in fields


# --- review fixes ------------------------------------------------------------------------------


def test_a_parent_sites_footer_newsletter_is_not_the_societys(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    # A college page for its students' union: the college's footer carries
    # its own Brevo and Mailchimp newsletters.
    net.get("https://college.example/robots.txt").respond(404)
    net.get("https://college.example/students/quokka").mock(
        return_value=html(
            "<html><body><main><p>The Cambridge University Quokka Appreciation Society meets "
            "here.</p></main><footer><h3>Newsletter</h3>"
            '<a href="https://421bba3d.sibforms.com/serve/MUIEAL1">Subscribe</a>'
            '<a href="https://college.us1.list-manage.com/subscribe?u=1&amp;id=2">News</a>'
            "</footer></body></html>"
        )
    )
    target = Target(
        key="org-quokka",
        name="Quokka Appreciation Society",
        website="https://college.example/students/quokka",
    )
    assert mailing(tmp_path, target) is None


def test_on_a_parent_site_only_a_list_named_after_the_society_counts(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    net.get("https://college.example/robots.txt").respond(404)
    net.get("https://college.example/students/quokka").mock(
        return_value=html(
            "<html><body><main><p>The Cambridge University Quokka Appreciation Society meets "
            "here.</p>"
            '<p><a href="https://college.us1.list-manage.com/subscribe?u=1&amp;id=2">College '
            "news</a></p>"
            '<p><a href="https://lists.cam.ac.uk/sympa/subscribe/soc-cuqas">Our list</a></p>'
            "</main></body></html>"
        )
    )
    target = Target(
        key="org-quokka",
        name="Quokka Appreciation Society",
        aliases=["CUQAS"],
        website="https://college.example/students/quokka",
    )
    value, _extractor, sympa = mailing(tmp_path, target)
    assert value == {
        "platform": "sympa",
        "signupUrl": "https://lists.cam.ac.uk/sympa/subscribe/soc-cuqas",
    }
    assert sympa == "soc-cuqas"


def test_the_pages_own_sympa_link_beats_an_old_mailman_link_before_it(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(
        net,
        "<p>To join the old list "
        '<a href="https://lists.cam.ac.uk/mailman/listinfo/soc-cuqas">click here.</a></p>'
        '<p>To join our mailing list <a href="https://lists.cam.ac.uk/sympa/subscribe/soc-cuqas">'
        "click here</a></p>",
    )
    value, _extractor, sympa = mailing(tmp_path)
    assert value == {
        "platform": "sympa",
        "signupUrl": "https://lists.cam.ac.uk/sympa/subscribe/soc-cuqas",
    }
    assert sympa == "soc-cuqas"


def test_a_membership_form_is_no_sign_up_box() -> None:
    # A benefits list naming a newsletter above the society's membership form.
    assert (
        _forms(
            "<h2>Membership Benefits</h2><ul><li>Concise newsletter with event updates</li></ul>"
            "<p>Simply sign up using the form below</p><h3>Membership form</h3>"
            '<form><input name="name" placeholder="Full name">'
            '<input type="email" name="email" placeholder="CRSid / email">'
            "<button>Submit</button></form>"
        )
        == []
    )
    # A membership heading over a form that says it is the newsletter's.
    assert _forms(
        "<h3>Become a member</h3>"
        '<form><input type="email" name="email" placeholder="Email">'
        "<button>Join our mailing list</button></form>"
    ) == [(None, "main", False)]


def test_members_lists_are_known() -> None:
    assert members_only("ncbc-members")
    assert members_only("cusagc-members")
    assert members_only("x", "join the NCBC seniors' mailing list")
    assert members_only("x", "", "a mailing list by CGC to which members can post")
    assert not members_only("cuqas-news", "Join our mailing list")
    assert not members_only("cuqas", "", "Our mailing list keeps you in the loop.")


def test_a_members_list_ranks_below_a_public_sign_up(tmp_path: Path, net: respx.MockRouter) -> None:
    site(
        net,
        '<p><a href="https://lists.srcf.net/mailman/listinfo/cuqas-members">Join the CUQAS '
        "seniors' mailing list</a></p>"
        '<p>Novices: <a href="https://forms.gle/novice1">join our mailing list</a></p>',
        sympa=False,
    )
    value, extractor, _ = mailing(tmp_path)
    assert value == {"platform": "other", "signupUrl": "https://forms.gle/novice1"}
    assert extractor == "website.mailing_list_form"


def test_a_members_list_is_kept_when_nothing_else_is_found(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site(
        net,
        '<p><a href="https://lists.srcf.net/mailman/listinfo/cuqas-members">Mailing list</a></p>',
        sympa=False,
    )
    value, _extractor, _ = mailing(tmp_path)
    assert value["signupUrl"] == "https://lists.srcf.net/mailman/listinfo/cuqas-members"


def test_a_short_acronym_is_a_whole_part_of_a_name() -> None:
    target = Target(key="org-mac", name="The Mary Anning Club", aliases=["MAC"])
    assert not _list_named("lists.cam.ac.uk", target)
    assert _list_named("soc-mac", target)
    assert _list_named("mac.example.org", target)
    assert _list_named("maryanning-news", target)
    drones = Target(key="org-drone", name="Drone Society")
    assert _list_named("cambridgecuds", drones)
