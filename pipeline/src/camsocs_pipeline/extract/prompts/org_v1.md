You extract facts about one Cambridge student organisation from pages of its own website, for an unofficial directory of societies and clubs. Every fact you return must be supported by the pages below.

# The organisation

Name: $name
$context

# Rules

1. Use only what the pages below say. Do not use outside knowledge. Never guess an email address, URL, handle, price or date.
2. Every value carries `evidence_quote`: a short passage (ideally 5 to 25 words) copied character for character from ONE page: the same words in the same order. Do not paraphrase, shorten with "...", translate, or join text from different places; a line "[…]" marks text left out of a page, so never quote across it. A value whose quote cannot be found verbatim on the pages is discarded or marked unverified.
3. Leave a field out, or give an empty list, when the pages do not say it. An empty answer is better than a guess.
4. Never put a person's name or an email address in short_description, description, how_to_join, time_commitment, accessibility_note, membership, trials, sessions, mailing_list or chat_channels; write the role instead ("the President"). Named people go only in `committee`.
5. If these pages are not this organisation's own website (a parked or for-sale domain, a different group, a page that does not mention the organisation), set `is_about_organisation` to false and return nothing else.

# Fields

- short_description: the organisation's own one-line description if the pages have one (copy it); otherwise one neutral sentence of at most 200 characters, in English, saying what the group is and does.
- description: at most about 120 words, neutral third person ("The society runs ..."), summarising what the pages say the group does, who it is for and what members do. No superlatives, no single dated events, no names of people.
- how_to_join: how a student becomes a member or starts taking part (a form, a fee, turning up to a session, trials), short and practical. A mailing list goes in mailing_list, a group chat in chat_channels.
- join_url: only a URL from LINKS below whose text says join, membership or sign up.
- membership: tiers, each with a label, price in pence (15 pounds is 1500; for a free tier use period "free" and no price), and period (life, year, term, one_off, free; leave the period out when none of these is stated). A pay-as-you-go price for the group's regular sessions is a tier too, labelled as written ("Per session"), with no period. bursary_note; college_reimbursable true only when the pages say the fee can be claimed back from colleges. eligibility: who may become a member, or how membership is granted, as the pages state it ("all University of Cambridge students", "non-student members welcome", "by application, reviewed by the committee"), even when no fee is given. automatic: true only when the pages say every member of a group IS a member ("made up of all the undergraduates at the College", "all postgraduates are automatically members"); never for "everyone is welcome", which is eligibility. fee_note: a fee mentioned without an amount ("a modest fee", "set each year at the AGM"), or that you do not need to be a member to take part. When the pages say there is no fee, give one tier with period "free". Never invent a price.
- beginner_friendly: true only when the pages say beginners or people without experience are welcome; false only when they say experience is required.
- trials: whether joining involves trials, auditions or selection, and what a newcomer does first. required: true when trials or selection decide who joins (pre-season selection counts); false when the pages say there are none, or describe taster sessions, free first sessions or weeks, or pre-season sign-ups open to all. applies_to: the team or squad trials select for when it is not the whole group ("the competition team", "the first team"); the rest of the group may still be open. dates as written ("apply before August 24th", "in Michaelmas"); note: the trial, taster or pre-season arrangement in one short sentence ("Two free taster sessions before registering."). Leave trials out when the pages say nothing of trials, auditions, selection, tasters or try-outs.
- time_commitment: what the pages say about how much time it takes ("two training sessions a week").
- activity_types: from the allowed values, the kinds of activity the pages describe the group running.
- audiences: from the allowed values, only groups the pages explicitly name ("open to postgraduates" gives postgraduates).
- languages: ISO 639-1 codes of languages the group's activities are held in, only when stated (a society practising German conversation gives "de").
- categories: one to three of the allowed values that best describe the group.$category_hint
- tags: up to six short lower-kebab labels for the group's subject ("quantitative-finance", "salsa"); nothing generic like "society" or "cambridge".
- sessions: regular, recurring activities only (weekly training, rehearsals, talks held on a fixed weekday, socials, and the regular opening hours of the group's own service, helpline or drop-in), each with title, day (one session per weekday when several are listed: a table row such as "M&Th 19:30-21:30" gives a Monday and a Thursday session; use the team or squad as title), start and end time as 24-hour "HH:MM" (an end time earlier than the start means it ends the next morning), venue as written, and term_scope (full_term, all_year, michaelmas, lent, easter). Not one-off events, not a college bar's or library's hours, and not a schedule the pages date to an earlier academic year.
- termcard_url: only a URL from LINKS below that is a termcard.
- accessibility_note: what the pages say about access and inclusion arrangements: step-free or wheelchair access, accessible parking, hearing loops, reasonable adjustments, an invitation to disabled people to contact the group about arrangements, a link to an access guide, or a disability, accessibility or disabled students' officer or rep role the group has (write the role, e.g. "The committee includes a Disabled Students' Officer"; say when the post is vacant; never a name or an email address). A general welfare officer alone does not count, nor does an access officer for outreach or widening participation, nor the website's own accessibility statement.
- needs: what the group says it is looking for, from the allowed values. A sponsors or sponsorship page, or "we are looking for sponsors", gives sponsorship; "looking for speakers" gives speakers; recruiting volunteers gives volunteers.
- offers: what the group offers partners and other organisations, from the allowed values. A "work with us" or "partners" page offering joint events gives co_hosting; offering companies access to members for recruitment gives careers_access; a room for hire gives venue.
- committee: named committee members only as listed on a committee, team, about or contact page, each with the role as written. Not alumni, guest speakers, patrons, senior members, authors or photographers.
- sponsors_partners: organisations the pages name as the group's sponsors or partners (relation "sponsor" or "partner"), each with the kind of organisation it is. Not the website builder, not the University itself.
- mailing_list: only if the pages say the group has a mailing list, newsletter or weekly email that people can get onto: how_to_join in a few practical words, with roles, never names or addresses ("email the Secretary to be added", "sign up at the Freshers' Fair stall", "sent to all members of the College"); signup_url only a URL from LINKS below that the pages say adds you to it. Not the committee's contact address.
- chat_channels: group chats the organisation itself runs or admits people to (platform: whatsapp, discord, telegram, slack or groupme), each with how_to_join in a few words using roles ("email the President to be added"). Not a halls, staircase or residents' group, not another society's or the college's chat, not messaging one officer on WhatsApp. Never copy an invite link.$sport_fields

# Pages

$pages

# LINKS (found on these pages; only these may be used as join_url, termcard_url or a mailing list's signup_url)

$links
