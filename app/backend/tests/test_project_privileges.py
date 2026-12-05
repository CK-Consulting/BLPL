"""What a member may do with a project beyond reading it.

Being shared into a project is the right to read. Writing, changing its
settings, archiving and deleting are separate grants the owner makes, on the
invitation or later. The check lives in one table (app/projectrights.py) and
is attached to routes from there, so the tests that matter most here are the
two that walk *every* route rather than the ones that try a few.
"""

from __future__ import annotations

import re

import pytest

from conftest import init_body


def _make(client, name="mine"):
    assert client.post("/api/projects/init", json=init_body(name)).status_code == 200


def _share(owner, invitee, privileges=None, email="other@example.com"):
    body = {"email": email}
    if privileges is not None:
        body["privileges"] = privileges
    assert owner.post("/api/projects/mine/members", json=body).status_code == 200
    inv = invitee.get("/api/invitations").json()[0]["id"]
    assert invitee.post(f"/api/invitations/{inv}/accept").status_code == 200


def _other(owner):
    return next(m for m in owner.get("/api/projects/mine/members").json()["members"]
                if not m["is_you"])


def _project_routes():
    """Every (method, template) under a project that is not a read."""
    import app.main as main
    from app import projectrights

    for route in main.app.routes:
        path = getattr(route, "path", "")
        for method in sorted(getattr(route, "methods", None) or ()):
            need = projectrights.required(method, path)
            if need is not None:
                yield method, path, need


def _concrete(path: str) -> str:
    """A template with something in each hole. What goes in does not matter:
    the privilege check runs before a handler looks at any of it."""
    path = path.replace("{project_id}", "mine")
    return re.sub(r"\{[^}]+\}", "1", path)


# -- the default --------------------------------------------------------------


def test_sharing_grants_reading_and_nothing_else(unlocked, second_user):
    """The baseline is read-only: a client that says nothing about privileges
    has shared the project, not handed it over."""
    _make(unlocked)
    _share(unlocked, second_user)

    assert _other(unlocked)["privileges"] == []
    assert second_user.get("/api/projects/mine/files").status_code == 200
    mine = next(p for p in second_user.get("/api/projects").json() if p["id"] == "mine")
    assert mine["privileges"] == [] and mine["owned"] is False


def test_the_owner_has_every_privilege(unlocked):
    _make(unlocked)

    me = unlocked.get("/api/projects/mine/members").json()["members"][0]
    assert me["privileges"] == ["write", "archive", "delete", "settings"]
    assert unlocked.get("/api/projects").json()[0]["privileges"] == me["privileges"]


# -- every route --------------------------------------------------------------


def test_every_route_that_changes_a_project_says_what_it_needs():
    """A route missing from the table stops the app importing; this is the
    same rule seen from the other side, that nothing is left at a default."""
    import app.main  # noqa: F401  (declaring the routes is what consults the table)
    from app import projectacl, projectrights

    seen = {(m, p[len(projectrights.PREFIX):]) for m, p, _ in _project_routes()}
    assert seen == set(projectrights.ROUTES), (
        "the table and the app's routes disagree",
        seen ^ set(projectrights.ROUTES))
    assert set(projectrights.ROUTES.values()) <= {
        projectrights.READ, projectrights.OWNER, *projectacl.PRIVILEGES}


def test_an_unclassified_route_is_refused_at_declaration():
    from app import projectrights

    with pytest.raises(projectrights.Unclassified):
        projectrights.required("POST", "/api/projects/{project_id}/something-new")
    assert projectrights.required("GET", "/api/projects/{project_id}/something-new") is None
    assert projectrights.required("POST", "/api/projects/init") is None


def test_a_read_only_member_is_refused_by_every_route_that_needs_more(unlocked, second_user):
    """Walked, not sampled. Each route is sent an empty request: the check
    runs before the body is read, so 403 is the answer whatever the route
    would have wanted. A route that answered anything else here is one a
    read-only member can reach."""
    from app import projectacl, projectrights

    _make(unlocked)
    _share(unlocked, second_user)

    checked = 0
    for method, path, need in _project_routes():
        if need not in (*projectacl.PRIVILEGES, projectrights.OWNER):
            continue
        r = second_user.request(method, _concrete(path))
        assert r.status_code == 403, (method, path, r.status_code, r.text[:200])
        checked += 1
    assert checked >= 35


def test_a_stranger_still_gets_404_from_every_one_of_them(unlocked, second_user):
    """The privilege check must not be how a non-member learns a project
    exists: 403 would confirm it."""
    from app import projectrights

    _make(unlocked)

    for method, path, need in _project_routes():
        if need == projectrights.READ:
            continue
        r = second_user.request(method, _concrete(path))
        assert r.status_code == 404, (method, path, r.status_code)


# -- each grant ---------------------------------------------------------------


def test_write_lets_a_member_change_files_and_not_settings(unlocked, second_user):
    _make(unlocked)
    _share(unlocked, second_user, ["write"])

    saved = second_user.put("/api/projects/mine/files/notes.md", json={"content": "# n\n"})
    assert saved.status_code == 200, saved.text
    refused = second_user.put("/api/projects/mine/git/push-policy", json={"policy": "manual"})
    assert refused.status_code == 403 and "settings" in refused.json()["detail"]


def test_settings_lets_a_member_change_settings_and_not_files(unlocked, second_user):
    """The grants do not nest: trusted with the settings is not trusted with
    the content."""
    _make(unlocked)
    _share(unlocked, second_user, ["settings"])

    changed = second_user.put("/api/projects/mine/git/push-policy", json={"policy": "manual"})
    assert changed.status_code == 200, changed.text
    refused = second_user.put("/api/projects/mine/files/notes.md", json={"content": "# n\n"})
    assert refused.status_code == 403 and "read-only" in refused.json()["detail"]


def test_a_settings_change_is_in_the_activity_feed(unlocked):
    """These settings are rows, not files, so no commit shows them change."""
    _make(unlocked)

    other = "auto"  # init_body creates the project on manual
    assert unlocked.put("/api/projects/mine/git/push-policy",
                        json={"policy": other}).status_code == 200
    events = unlocked.get("/api/dashboard").json()["activity"]
    assert any("push policy" in (e.get("detail") or "") for e in events), events


def test_a_read_only_member_keeps_what_is_only_their_own(unlocked, second_user):
    """Their identity for this project is theirs, and setting it changes
    nothing anyone else sees."""
    _make(unlocked)
    _share(unlocked, second_user)

    r = second_user.put("/api/projects/mine/git/identity",
                        json={"name": "Other", "email": "other@example.com"})
    assert r.status_code == 200, r.text


# -- changing them ------------------------------------------------------------


def test_the_owner_can_grant_and_take_back(unlocked, second_user):
    _make(unlocked)
    _share(unlocked, second_user)
    other = _other(unlocked)["id"]

    assert second_user.put("/api/projects/mine/files/a.md",
                           json={"content": "a\n"}).status_code == 403
    granted = unlocked.put(f"/api/projects/mine/members/{other}",
                           json={"privileges": ["write", "settings"]})
    assert granted.json()["privileges"] == ["write", "settings"]
    assert second_user.put("/api/projects/mine/files/a.md",
                           json={"content": "a\n"}).status_code == 200

    unlocked.put(f"/api/projects/mine/members/{other}", json={"privileges": []})
    assert second_user.put("/api/projects/mine/files/a.md",
                           json={"content": "b\n"}).status_code == 403

    events = unlocked.get("/api/dashboard").json()["activity"]
    assert any("read, write, settings" in (e.get("detail") or "") for e in events), events


def test_a_member_cannot_grant_themselves_anything(unlocked, second_user):
    _make(unlocked)
    _share(unlocked, second_user, ["write", "settings"])
    other = _other(unlocked)["id"]

    r = second_user.put(f"/api/projects/mine/members/{other}",
                        json={"privileges": ["write", "archive", "delete", "settings"]})
    assert r.status_code == 403
    assert _other(unlocked)["privileges"] == ["write", "settings"]


def test_the_owners_privileges_are_not_changeable(unlocked):
    _make(unlocked)
    me = unlocked.get("/api/projects/mine/members").json()["members"][0]

    r = unlocked.put(f"/api/projects/mine/members/{me['id']}", json={"privileges": []})
    assert r.status_code == 400
    assert unlocked.get("/api/projects/mine/members").json()["members"][0]["privileges"] == [
        "write", "archive", "delete", "settings"]


def test_a_name_that_is_not_a_privilege_is_refused(unlocked, second_user):
    """A typo must not read as a grant that was quietly not made."""
    _make(unlocked)

    r = unlocked.post("/api/projects/mine/members",
                      json={"email": "other@example.com", "privileges": ["wirte"]})
    assert r.status_code == 422
    assert second_user.get("/api/invitations").json() == []


def test_accepting_grants_what_was_offered_and_no_more(unlocked, second_user):
    """The privileges come from the invitation; nothing the invitee sends when
    accepting can add to them."""
    _make(unlocked)
    assert unlocked.post("/api/projects/mine/members",
                         json={"email": "other@example.com", "privileges": ["write"]}
                         ).status_code == 200
    pending = unlocked.get("/api/projects/mine/members").json()["invited"]
    assert pending[0]["privileges"] == ["write"]

    inv = second_user.get("/api/invitations").json()[0]["id"]
    second_user.post(f"/api/invitations/{inv}/accept",
                     json={"privileges": ["write", "delete", "settings"]})
    assert _other(unlocked)["privileges"] == ["write"]


# -- the ways in that are not project routes ----------------------------------


def test_the_kicad_desktop_is_for_members_who_can_write(unlocked, second_user, monkeypatch):
    """The desktop is an editor over a writable mount. There is no read-only
    view of it to hand someone, so opening it is writing."""
    monkeypatch.delenv("KICAD_DESKTOP_PROJECT", raising=False)
    _make(unlocked)
    _share(unlocked, second_user)

    assert unlocked.get("/api/authz/gate").status_code == 204
    assert second_user.get("/api/authz/gate").status_code == 403

    unlocked.put(f"/api/projects/mine/members/{_other(unlocked)['id']}",
                 json={"privileges": ["write"]})
    assert second_user.get("/api/authz/gate").status_code == 204

    monkeypatch.setenv("KICAD_DESKTOP_PROJECT", "mine")
    assert second_user.get("/api/authz/gate").status_code == 204
    unlocked.put(f"/api/projects/mine/members/{_other(unlocked)['id']}", json={"privileges": []})
    assert second_user.get("/api/authz/gate").status_code == 403


def test_a_read_only_member_cannot_stop_a_run(unlocked, second_user):
    """A run is reached by its id, not through a project path, so the table
    never sees this route and it has to check for itself."""
    import app.db
    from app.models import Project, Run, User
    from sqlalchemy import select

    _make(unlocked)
    _share(unlocked, second_user)
    with app.db.SessionFactory() as s:
        project = s.scalar(select(Project).where(Project.name == "mine"))
        owner = s.scalar(select(User).where(User.id == project.owner_id))
        run = Run(id="r1", project_id=project.id, user_id=owner.id, kind="stage0",
                  cmd=["true"], status="queued")
        s.add(run)
        s.commit()

    assert second_user.get("/api/runs/r1/log").status_code != 404
    assert second_user.delete("/api/runs/r1").status_code == 403
    assert unlocked.delete("/api/runs/r1").status_code == 200
