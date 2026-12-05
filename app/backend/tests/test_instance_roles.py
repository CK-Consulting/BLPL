"""Who administers the installation, and what each of them may change.

The super admin is named by the deployment (BLPL_SUPER_ADMIN) and cannot be
made from inside the app. An admin is granted the role by the super admin:
the role is the right to see the admin side, and each category of
configuration is a separate privilege on top.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from conftest import enter_admin, sign_in  # noqa: E402

BOSS = "boss@example.com"


def _as(client, email):
    """Become this account. The first time signs it in, which is what makes
    the account exist; after that only the token changes, because sign_in
    would set its passphrase a second time."""
    clerk_id = "user_" + email.split("@")[0]
    seen = client.__dict__.setdefault("_signed_in", set())
    if email in seen:
        client.headers.update({"Authorization": f"Bearer stub:{clerk_id}:{email}"})
    else:
        sign_in(client, clerk_id=clerk_id, email=email)
        seen.add(email)
    # Through the door as well. It only matters for an account that
    # administers: anyone else is told 404 before the door is looked at.
    enter_admin(client, clerk_id)
    return client


def _id_of(client, email):
    """The id the roles listing knows an account by, looked up as the boss."""
    _as(client, BOSS)
    found = client.get("/api/admin/users").json()["users"]
    return next(u["id"] for u in found if u["email"] == email)


@pytest.fixture
def boss(client, monkeypatch):
    monkeypatch.setenv("BLPL_SUPER_ADMIN", BOSS)
    monkeypatch.delenv("BLPL_ADMIN_EMAILS", raising=False)
    # Each account has to have signed in once to exist.
    _as(client, "ada@example.com")
    _as(client, "bob@example.com")
    return _as(client, BOSS)


def test_nobody_administers_an_installation_that_named_no_one(client, monkeypatch):
    monkeypatch.delenv("BLPL_SUPER_ADMIN", raising=False)
    monkeypatch.delenv("BLPL_ADMIN_EMAILS", raising=False)
    _as(client, BOSS)

    assert client.get("/api/settings").json()["admin"] == {"role": None, "privileges": []}
    assert client.get("/api/admin/roles").status_code == 404


def test_the_super_admin_is_whoever_the_deployment_names(boss):
    mine = boss.get("/api/settings").json()
    assert mine["is_admin"] is True
    assert mine["admin"]["role"] == "super_admin"
    assert mine["admin"]["privileges"] == ["network", "storage", "llm", "sandbox", "quarantine"]

    view = boss.get("/api/admin/roles").json()
    assert view["super_admin"] == BOSS and view["admins"] == []


def test_an_ordinary_account_does_not_learn_the_admin_side_exists(boss):
    ada = _as(boss, "ada@example.com")

    assert ada.get("/api/settings").json()["admin"]["role"] is None
    for method, path in (("GET", "/api/admin/roles"), ("GET", "/api/admin/users"),
                         ("PUT", "/api/admin/roles/1"), ("DELETE", "/api/admin/roles/1")):
        assert ada.request(method, path, json={"privileges": []}).status_code == 404, path


def test_the_role_alone_is_reading(boss):
    """Granted with no privileges, an admin sees the admin side and can
    change nothing on it."""
    ada_id = _id_of(boss, "ada@example.com")
    r = boss.put(f"/api/admin/roles/{ada_id}", json={"privileges": []})
    assert r.status_code == 200 and r.json()["privileges"] == []

    ada = _as(boss, "ada@example.com")
    assert ada.get("/api/settings").json()["admin"] == {"role": "admin", "privileges": []}
    assert ada.get("/api/admin/egress").status_code == 200
    refused = ada.post("/api/admin/egress/hosts", json={"host": "api.vendor.example"})
    assert refused.status_code == 403 and "network" in refused.json()["detail"]


def test_a_privilege_covers_its_category_and_no_other(boss):
    ada_id = _id_of(boss, "ada@example.com")
    boss.put(f"/api/admin/roles/{ada_id}", json={"privileges": ["network"]})

    ada = _as(boss, "ada@example.com")
    assert ada.post("/api/admin/egress/hosts",
                    json={"host": "api.vendor.example"}).status_code == 200
    assert ada.get("/api/settings").json()["admin"]["privileges"] == ["network"]


def test_only_the_super_admin_changes_who_administers(boss):
    """An admin holding every category still cannot make another admin, or
    give themselves more: roles are not a category."""
    ada_id = _id_of(boss, "ada@example.com")
    bob_id = _id_of(boss, "bob@example.com")
    boss.put(f"/api/admin/roles/{ada_id}", json={"privileges": ["network"]})

    ada = _as(boss, "ada@example.com")
    assert ada.put(f"/api/admin/roles/{bob_id}", json={"privileges": []}).status_code == 403
    assert ada.put(f"/api/admin/roles/{ada_id}",
                   json={"privileges": ["network", "storage"]}).status_code == 403
    assert ada.delete(f"/api/admin/roles/{ada_id}").status_code == 403

    view = _as(boss, BOSS).get("/api/admin/roles").json()
    assert [(a["email"], a["privileges"]) for a in view["admins"]] == [
        ("ada@example.com", ["network"])]


def test_granting_changing_and_revoking_are_each_recorded(boss):
    ada_id = _id_of(boss, "ada@example.com")
    boss.put(f"/api/admin/roles/{ada_id}", json={"privileges": ["network"]})
    boss.put(f"/api/admin/roles/{ada_id}", json={"privileges": ["storage", "llm"]})
    # Saying the same thing again is not a change, and leaves no event.
    boss.put(f"/api/admin/roles/{ada_id}", json={"privileges": ["llm", "storage"]})
    assert boss.delete(f"/api/admin/roles/{ada_id}").status_code == 200

    view = boss.get("/api/admin/roles").json()
    assert view["admins"] == []
    assert [(e["action"], e["who"], e["by"], e["detail"]) for e in reversed(view["events"])] == [
        ("granted", "ada@example.com", BOSS, "read, network"),
        ("changed", "ada@example.com", BOSS, "read, network to read, storage, llm"),
        ("revoked", "ada@example.com", BOSS, ""),
    ]
    assert _as(boss, "ada@example.com").get("/api/admin/roles").status_code == 404


def test_a_category_that_does_not_exist_is_refused(boss):
    ada_id = _id_of(boss, "ada@example.com")

    r = boss.put(f"/api/admin/roles/{ada_id}", json={"privileges": ["users"]})
    assert r.status_code == 422
    assert boss.get("/api/admin/roles").json()["admins"] == []


def test_the_super_admin_is_not_a_row_to_edit(boss):
    me = _id_of(boss, BOSS)

    assert boss.put(f"/api/admin/roles/{me}", json={"privileges": []}).status_code == 400
    assert boss.get("/api/settings").json()["admin"]["role"] == "super_admin"


def test_an_address_in_the_older_setting_keeps_what_it_could_do(client, monkeypatch):
    """BLPL_ADMIN_EMAILS predates roles. Whoever it names could manage network
    access and blob storage, and still can, with nothing new on top."""
    monkeypatch.delenv("BLPL_SUPER_ADMIN", raising=False)
    monkeypatch.setenv("BLPL_ADMIN_EMAILS", "old@example.com")
    old = _as(client, "old@example.com")

    assert old.get("/api/settings").json()["admin"] == {
        "role": "admin", "privileges": ["network", "storage"]}
    assert old.post("/api/admin/egress/hosts",
                    json={"host": "api.vendor.example"}).status_code == 200
    listed = old.get("/api/admin/roles").json()["admins"]
    assert listed == [{"id": listed[0]["id"], "email": "old@example.com", "role": "admin",
                       "privileges": ["network", "storage"], "granted": False,
                       "from_environment": True}]


def test_the_users_listing_says_who_holds_what(boss):
    ada_id = _id_of(boss, "ada@example.com")
    boss.put(f"/api/admin/roles/{ada_id}", json={"privileges": ["llm"]})

    users = {u["email"]: u for u in boss.get("/api/admin/users").json()["users"]}
    assert users[BOSS]["role"] == "super_admin"
    assert users["ada@example.com"]["role"] == "admin"
    assert users["ada@example.com"]["privileges"] == ["llm"]
    assert users["bob@example.com"]["role"] is None
