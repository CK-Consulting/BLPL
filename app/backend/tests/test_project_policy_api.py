"""Declaring what a project shares with the component library.

Two properties matter more than the rest, and both are about what happens when
somebody does *not* say something: a creation that omits the declaration must
land closed, and a partial update must not inherit the permissive half of a
previous answer.
"""

from __future__ import annotations

from app import library_policy as lp
from conftest import init_body


def _make(client, name, **policy):
    r = client.post("/api/projects/init", json={**init_body(name), **policy})
    assert r.status_code == 200, r.text
    return r


def test_a_project_created_without_saying_anything_shares_nothing(unlocked) -> None:
    """An older client, a truncated body or a forgotten parameter must never be
    the reason a project starts sharing."""
    _make(unlocked, "quiet")
    p = unlocked.get("/api/projects/quiet/policy").json()

    assert p["contribute"] == "never"
    assert p["consume"] == "ask"
    assert p["unique_components"] == "never_contribute"
    assert p["documents"] == "keep_in_project"
    assert p["consented"] is False


def test_a_declaration_made_at_creation_is_kept(unlocked) -> None:
    _make(unlocked, "sharing", contribute="enrich_existing", consume="freely",
          unique_components="never_contribute", consented=True)
    p = unlocked.get("/api/projects/sharing/policy").json()

    assert p["contribute"] == "enrich_existing"
    assert p["consume"] == "freely"
    assert p["consented"] is True


def test_a_value_that_is_not_a_choice_is_rejected(unlocked) -> None:
    r = unlocked.post("/api/projects/init", json={**init_body("bad"), "contribute": "yes"})
    assert r.status_code == 400 and "contribute" in r.text


# -- documents ----------------------------------------------------------------


def test_sharing_documents_is_its_own_answer_and_is_kept(unlocked) -> None:
    _make(unlocked, "papers", contribute="enrich_existing", documents="share", consented=True)

    assert unlocked.get("/api/projects/papers/policy").json()["documents"] == "share"


def test_a_documents_value_that_is_not_a_choice_is_rejected(unlocked) -> None:
    r = unlocked.post("/api/projects/init", json={**init_body("bad-docs"), "documents": "yes"})

    assert r.status_code == 400 and "documents" in r.text


def test_an_update_that_does_not_mention_documents_stops_sharing_them(unlocked) -> None:
    """The same rule as every other field here: a body that leaves it out is an
    older client or a forgotten parameter, and neither is a reason for a
    project's data sheets to keep going to other people."""
    _make(unlocked, "was-sharing", contribute="enrich_existing", documents="share", consented=True)

    unlocked.put("/api/projects/was-sharing/policy",
                 json={"contribute": "enrich_existing", "consume": "ask",
                       "unique_components": "never_contribute", "consented": True})

    assert unlocked.get("/api/projects/was-sharing/policy").json()["documents"] == "keep_in_project"


def test_a_project_made_from_uploaded_files_declares_documents_too(unlocked) -> None:
    """The third way a project is created sends the declaration as form fields,
    and a field that route did not read would be a setting the dialog showed
    and the server dropped."""
    r = unlocked.post(
        "/api/projects/import",
        data={"name": "from-files", "contribute": "enrich_existing", "documents": "share",
              "consented": "true"},
        files=[("files", ("design.md", b"# board\n", "text/markdown"))],
    )
    assert r.status_code == 200, r.text

    assert unlocked.get("/api/projects/from-files/policy").json()["documents"] == "share"


# -- who agreed ---------------------------------------------------------------


def test_the_agreement_on_file_says_who_made_it_and_when(unlocked) -> None:
    """The statement is somebody saying they have the right to share and will
    answer for it. An agreement with no name on it is nobody's."""
    _make(unlocked, "signed", contribute="enrich_existing", consented=True)
    p = unlocked.get("/api/projects/signed/policy").json()
    me = unlocked.get("/api/me").json()

    assert p["consent_by"] == me["email"]
    assert p["consent_at"]


def test_an_agreement_to_an_earlier_wording_is_reported_as_one(unlocked, monkeypatch) -> None:
    """It does not count, and the dialog has to be able to say why the box is
    unticked: an owner who agreed last month would otherwise find contribution
    off and nothing on screen explaining it."""
    _make(unlocked, "earlier", contribute="enrich_existing", consented=True)
    assert unlocked.get("/api/projects/earlier/policy").json()["consent_lapsed"] is False

    monkeypatch.setattr(lp, "CONSENT_TEXT", lp.CONSENT_TEXT + " And one thing more.")
    p = unlocked.get("/api/projects/earlier/policy").json()

    assert p["consented"] is False and p["consent_lapsed"] is True
    assert p["consent_by"] is None and p["consent_at"] is None


def test_an_agreement_whose_maker_is_gone_stops_counting(unlocked) -> None:
    """Asked of the stored row, as the route does: the name is cleared when the
    account is deleted, and the project is then asked again like any other
    whose agreement no longer stands."""
    from sqlalchemy import update

    from app.db import SessionFactory
    from app.models import ProjectPolicy

    _make(unlocked, "orphaned", contribute="enrich_existing", consented=True)
    with SessionFactory() as s:
        s.execute(update(ProjectPolicy).values(consent_by=None))
        s.commit()
    p = unlocked.get("/api/projects/orphaned/policy").json()

    assert p["consented"] is False and p["consent_by"] is None
    assert p["consent_lapsed"] is True


def test_no_agreement_names_nobody(unlocked) -> None:
    _make(unlocked, "unsigned")
    p = unlocked.get("/api/projects/unsigned/policy").json()

    assert p["consent_by"] is None and p["consent_at"] is None
    assert p["consent_lapsed"] is False


def test_withdrawing_from_sharing_takes_the_name_off(unlocked) -> None:
    _make(unlocked, "withdrawn", contribute="enrich_existing", consented=True)

    unlocked.put("/api/projects/withdrawn/policy",
                 json={"contribute": "never", "consume": "ask",
                       "unique_components": "never_contribute"})
    p = unlocked.get("/api/projects/withdrawn/policy").json()

    assert p["consent_by"] is None and p["consent_at"] is None


def test_saving_without_the_tick_withdraws_the_agreement(unlocked) -> None:
    """Every other field here closes when it is left out, and the tick did
    not: a save that still shared, without it, kept the agreement already on
    file. So an agreement given before documents were switched on went on
    standing behind them afterwards."""
    _make(unlocked, "unticked", contribute="enrich_existing", consented=True)

    unlocked.put("/api/projects/unticked/policy",
                 json={"contribute": "enrich_existing", "consume": "ask",
                       "unique_components": "never_contribute", "documents": "share"})
    p = unlocked.get("/api/projects/unticked/policy").json()

    assert p["documents"] == "share"
    assert p["consented"] is False and p["consent_by"] is None


def test_an_agreement_made_when_the_project_is_created_is_in_the_feed_too(unlocked) -> None:
    """The row holds only the latest answer, so the feed is the history of
    whose word a project shared on. An agreement given in the New Project
    dialog and later replaced would otherwise have been written nowhere."""
    _make(unlocked, "from-the-start", contribute="enrich_existing", consented=True)
    feed = unlocked.get("/api/dashboard").json()["activity"]

    assert any("statement agreed (wording " + lp.consent_sha()[:12] in a["detail"] for a in feed)


def test_a_change_to_what_is_shared_is_in_the_activity_feed_with_the_documents_answer(
    unlocked,
) -> None:
    _make(unlocked, "logged")

    unlocked.put("/api/projects/logged/policy",
                 json={"contribute": "enrich_existing", "consume": "ask",
                       "unique_components": "never_contribute", "documents": "share",
                       "consented": True})
    feed = unlocked.get("/api/dashboard").json()["activity"]
    line = next(a["detail"] for a in feed if "library sharing" in a["detail"])

    assert "documents share" in line and "statement agreed" in line


def test_consent_is_not_recorded_for_a_project_that_shares_nothing(unlocked) -> None:
    """Ticking the box while contributing nothing would leave agreement on file
    that nobody acted on — and it would become live the day somebody changed one
    dropdown."""
    _make(unlocked, "notyet", contribute="never", consented=True)
    assert unlocked.get("/api/projects/notyet/policy").json()["consented"] is False


def test_turning_contribution_off_clears_the_consent_on_file(unlocked) -> None:
    _make(unlocked, "onoff", contribute="enrich_existing", consented=True)
    assert unlocked.get("/api/projects/onoff/policy").json()["consented"] is True

    unlocked.put("/api/projects/onoff/policy",
                 json={"contribute": "never", "consume": "ask",
                       "unique_components": "never_contribute", "consented": True})
    assert unlocked.get("/api/projects/onoff/policy").json()["consented"] is False


def test_an_update_that_omits_a_field_closes_it_rather_than_keeping_it(unlocked) -> None:
    """A partial update inheriting the permissive half of a previous answer
    would be a way to widen sharing without saying so."""
    _make(unlocked, "partial", contribute="enrich_existing", consume="freely", consented=True)

    unlocked.put("/api/projects/partial/policy", json={"consume": "freely"})
    p = unlocked.get("/api/projects/partial/policy").json()

    assert p["contribute"] == "never"
    assert p["consume"] == "freely"


def test_the_wording_and_the_choices_come_back_for_the_dialog_to_render(unlocked) -> None:
    _make(unlocked, "shown")
    p = unlocked.get("/api/projects/shown/policy").json()

    assert p["consent_text"] == lp.CONSENT_TEXT
    assert p["choices"]["contribute"] == list(lp.CONTRIBUTE)
    assert p["choices"]["documents"] == list(lp.DOCUMENTS)


def test_the_new_project_form_is_given_the_documents_choices_and_the_closed_default(unlocked) -> None:
    meta = unlocked.get("/api/library-policy").json()

    assert meta["choices"]["documents"] == list(lp.DOCUMENTS)
    assert meta["defaults"]["documents"] == "keep_in_project"


def test_a_non_member_can_neither_read_nor_change_it(unlocked, second_user) -> None:
    _make(unlocked, "mine")
    assert second_user.get("/api/projects/mine/policy").status_code == 404
    assert second_user.put(
        "/api/projects/mine/policy",
        json={"contribute": "ask", "consume": "freely", "unique_components": "allow"},
    ).status_code == 404


def test_a_member_may_see_what_the_board_shares_but_not_change_it(unlocked, second_user) -> None:
    """Anyone working on a board should be able to see what it shares — that is
    information they need. Widening it is a decision about their work as much as
    the owner's, and it stays with whoever owns the project."""
    _make(unlocked, "shared-board", contribute="enrich_existing", consented=True)
    unlocked.post("/api/projects/shared-board/members", json={"email": "other@example.com"})
    inv = second_user.get("/api/invitations").json()[0]["id"]
    second_user.post(f"/api/invitations/{inv}/accept")

    seen = second_user.get("/api/projects/shared-board/policy")
    assert seen.status_code == 200
    assert seen.json()["contribute"] == "enrich_existing"

    changed = second_user.put(
        "/api/projects/shared-board/policy",
        json={"contribute": "ask", "consume": "freely", "unique_components": "allow"},
    )
    assert changed.status_code in (403, 404)
    assert unlocked.get("/api/projects/shared-board/policy").json()["contribute"] == "enrich_existing"
