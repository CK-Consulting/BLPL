"""Entering the admin side.

Holding an admin role is being allowed in. Being in takes a passkey touch,
made for this purpose, in this session, and it lapses. The ceremonies run
against the same software authenticator the passkey tests use.
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("webauthn")

from webauthn.helpers import bytes_to_base64url  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conftest import sign_in  # noqa: E402
from webauthn_sim import SoftwareAuthenticator  # noqa: E402

RP_ID = "testserver"
ORIGIN = "https://testserver"
H = {"Origin": ORIGIN}
BOSS = "boss@example.com"


def _b64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


@pytest.fixture
def boss(client, monkeypatch):
    monkeypatch.setenv("BLPL_WEBAUTHN_RP_ID", RP_ID)
    monkeypatch.setenv("BLPL_WEBAUTHN_ORIGIN", ORIGIN)
    monkeypatch.setenv("BLPL_SUPER_ADMIN", BOSS)
    monkeypatch.delenv("BLPL_ADMIN_EMAILS", raising=False)
    monkeypatch.delenv("BLPL_ADMIN_IDLE_MINUTES", raising=False)
    return sign_in(client, clerk_id="user_boss", email=BOSS)


def _enrol(client):
    options = client.post("/api/passkeys/register/begin", json={"label": "k"}, headers=H).json()
    auth = SoftwareAuthenticator(RP_ID)
    r = client.post("/api/passkeys/register/finish", headers=H, json={
        "credential": auth.create(_b64(options["challenge"]), ORIGIN),
        "prf_output": bytes_to_base64url(auth.prf_output), "label": "k"})
    assert r.status_code == 200, r.text
    return auth


def _enter(client, auth, prf_output=None, begin="/api/admin/auth/begin",
           finish="/api/admin/auth/finish"):
    options = client.post(begin, headers=H).json()
    return client.post(finish, headers=H, json={
        "credential": auth.get(_b64(options["challenge"]), ORIGIN),
        "prf_output": bytes_to_base64url(auth.prf_output if prf_output is None else prf_output)})


def test_an_admin_is_not_inside_until_they_enter(boss):
    """The role is being allowed in. Every admin route behind the door refuses
    until the door is opened, and says so in a way the page can act on."""
    state = boss.get("/api/admin/auth/state").json()
    assert state["role"] == "super_admin" and state["entered"] is False
    assert state["has_passkey"] is False

    for path in ("/api/admin/roles", "/api/admin/users", "/api/admin/egress",
                 "/api/admin/diagnostics", "/api/admin/config"):
        r = boss.get(path)
        assert r.status_code == 403, path
        assert r.headers["X-BLPL-Admin"] == "enter", path


def test_entering_takes_a_passkey_this_account_holds(boss):
    refused = boss.post("/api/admin/auth/begin", headers=H)
    assert refused.status_code == 409 and "no passkey" in refused.json()["detail"]

    auth = _enrol(boss)
    assert boss.get("/api/admin/auth/state").json()["has_passkey"] is True
    assert _enter(boss, auth).json()["entered"] is True

    assert boss.get("/api/admin/auth/state").json()["entered"] is True
    assert boss.get("/api/admin/roles").status_code == 200


def test_an_unlocked_workspace_is_not_the_admin_side(boss):
    """sign_in leaves the session unlocked, which is as far into the
    workspace as anyone gets. It is not in here."""
    assert boss.get("/api/auth/lock-state").json()["unlocked"] is True
    assert boss.get("/api/admin/roles").status_code == 403


def test_entering_the_admin_side_does_not_unlock_the_workspace(boss):
    auth = _enrol(boss)
    boss.post("/api/auth/lock")
    assert boss.get("/api/auth/lock-state").json()["unlocked"] is False

    assert _enter(boss, auth).status_code == 200
    assert boss.get("/api/auth/lock-state").json()["unlocked"] is False
    assert boss.get("/api/admin/roles").status_code == 200


def test_a_passkey_that_does_not_open_this_account_does_not_open_the_door(boss):
    auth = _enrol(boss)

    wrong = _enter(boss, auth, prf_output=b"\x00" * 32)
    # 403, and never 401: the client reads 401 as the sign-in having ended.
    assert wrong.status_code == 403
    impostor = SoftwareAuthenticator(RP_ID, credential_id=auth.credential_id)
    assert _enter(boss, impostor).status_code == 403
    assert boss.get("/api/admin/roles").status_code == 403


def test_the_two_doors_do_not_answer_each_others_challenges(boss):
    """A challenge issued to unlock the workspace cannot be finished at the
    admin door, nor the other way round."""
    auth = _enrol(boss)

    crossed = _enter(boss, auth, begin="/api/passkeys/auth/begin")
    assert crossed.status_code == 403
    assert boss.get("/api/admin/roles").status_code == 403

    boss.post("/api/auth/lock")
    other = _enter(boss, auth, finish="/api/passkeys/auth/finish")
    assert other.status_code == 401
    assert boss.get("/api/auth/lock-state").json()["unlocked"] is False


def test_leaving_closes_it(boss):
    auth = _enrol(boss)
    _enter(boss, auth)

    assert boss.post("/api/admin/auth/leave").json() == {"entered": False}
    assert boss.get("/api/admin/roles").status_code == 403


def test_locking_the_session_closes_it_too(boss):
    auth = _enrol(boss)
    _enter(boss, auth)

    boss.post("/api/auth/lock")
    assert boss.get("/api/admin/roles").status_code == 403


def test_it_closes_after_sitting_idle_and_a_poll_does_not_keep_it_open(boss, monkeypatch):
    import time

    auth = _enrol(boss)
    _enter(boss, auth)
    start = time.time()

    # Fourteen minutes in, a request is fine and resets the clock.
    monkeypatch.setattr(time, "time", lambda: start + 14 * 60)
    assert boss.get("/api/admin/roles").status_code == 200
    # Fourteen more: inside the limit only because of that request.
    monkeypatch.setattr(time, "time", lambda: start + 28 * 60)
    assert boss.get("/api/admin/auth/state").json()["entered"] is True
    # The state poll just made does not count as activity.
    monkeypatch.setattr(time, "time", lambda: start + 30 * 60)
    assert boss.get("/api/admin/auth/state").json()["entered"] is False
    assert boss.get("/api/admin/roles").status_code == 403


def test_it_closes_after_eight_hours_however_busy(boss, monkeypatch):
    import time

    auth = _enrol(boss)
    _enter(boss, auth)
    start = time.time()

    for minute in range(10, 8 * 60, 10):
        monkeypatch.setattr(time, "time", lambda m=minute: start + m * 60)
        assert boss.get("/api/admin/roles").status_code == 200, minute
    monkeypatch.setattr(time, "time", lambda: start + 8 * 3600 + 1)
    assert boss.get("/api/admin/roles").status_code == 403


def test_someone_who_does_not_administer_is_not_shown_a_door(boss):
    other = sign_in(boss, clerk_id="user_ada", email="ada@example.com")

    for method, path in (("GET", "/api/admin/auth/state"), ("POST", "/api/admin/auth/begin"),
                         ("POST", "/api/admin/auth/leave"), ("GET", "/api/admin/diagnostics")):
        assert other.request(method, path, headers=H).status_code == 404, path


def test_losing_the_role_puts_an_admin_out_at_once(boss):
    from conftest import enter_admin

    sign_in(boss, clerk_id="user_ada", email="ada@example.com")
    boss.headers.update({"Authorization": f"Bearer stub:user_boss:{BOSS}"})
    enter_admin(boss, "user_boss")
    ada = next(u["id"] for u in boss.get("/api/admin/users").json()["users"]
               if u["email"] == "ada@example.com")
    boss.put(f"/api/admin/roles/{ada}", json={"privileges": []})
    enter_admin(boss, "user_ada")

    assert boss.delete(f"/api/admin/roles/{ada}").status_code == 200
    import app.main as main
    import app.unlock as unlock_mod

    assert main.entered.peek(unlock_mod.session_key_for("user_ada", {})) is False


def test_diagnostics_say_what_the_installation_is(boss):
    from conftest import enter_admin, init_body

    enter_admin(boss, "user_boss")
    boss.post("/api/projects/init", json=init_body("mine"))

    d = boss.get("/api/admin/diagnostics").json()
    assert d["accounts"] == 1 and d["projects"] == 1
    assert d["disk"]["total"] > 0
    assert d["services"]["passkeys"] is True and d["services"]["blob_storage"] is False


def test_the_settings_shown_never_include_a_secret(boss, monkeypatch):
    """The list is written by hand so that this holds by construction; the
    test is for whoever adds to it."""
    from conftest import enter_admin

    from app import adminconfig

    enter_admin(boss, "user_boss")
    monkeypatch.setenv("BLPL_UPLOAD_MAX_MB", "250")
    monkeypatch.setenv("BLPL_SERVER_KEY", "not-for-display")

    view = boss.get("/api/admin/config").json()
    by_name = {s["name"]: s for s in view["settings"]}
    assert by_name["BLPL_UPLOAD_MAX_MB"] == {
        "name": "BLPL_UPLOAD_MAX_MB", "category": "storage", "value": "250",
        "source": "environment", "applies": "now", "min": 1, "max": 500,
        "deployment_value": "250",
        "about": by_name["BLPL_UPLOAD_MAX_MB"]["about"]}
    assert by_name["BLPL_FETCH_MAX_MB"]["applies"] == "restart"
    assert by_name["BLPL_FETCH_MAX_MB"]["source"] == "default"
    assert "not-for-display" not in str(view)
    assert not [n for n in by_name if any(w in n for w in ("KEY", "SECRET", "TOKEN", "PASS"))]
    with pytest.raises(ValueError):
        adminconfig.Setting("BLPL_SERVER_KEY", "deployment", "", "no")


def test_a_default_shown_is_the_one_the_code_uses(monkeypatch):
    """The list repeats defaults that live where each setting is read. Where
    the code exposes its own, they are compared, so the page cannot go on
    reporting a limit nobody enforces, or "not set" for one that is (Codex,
    PR #149: the attachment budget is 16 MiB when unset, and was shown blank).
    """
    import os

    from app import adminconfig, admingate, chat, idlepolicy, projects

    shown = {s.name: s.default for s in adminconfig.SETTINGS}
    # chat reads its budget once, at import. Reloading it here to force the
    # default would hand later tests a second copy of its exception classes,
    # so the comparison is made only when the import saw the variable unset.
    if "BLPL_ATTACHMENT_BUDGET_BYTES" not in os.environ:
        assert shown["BLPL_ATTACHMENT_BUDGET_BYTES"] == str(chat._ATTACHMENT_BUDGET)
    monkeypatch.delenv("BLPL_SANDBOX_IDLE_S", raising=False)
    assert shown["BLPL_SANDBOX_IDLE_S"] == str(idlepolicy.default_minutes() * 60)
    assert shown["BLPL_ADMIN_IDLE_MINUTES"] == str(admingate.DEFAULT_IDLE_MINUTES)
    assert shown["BLPL_GIT_ALLOWED_PROTOCOLS"] == projects._DEFAULT_PROTOCOLS
    # Every numeric limit has a default written down; blank is for a setting
    # that is genuinely off or absent when unset.
    for s in adminconfig.SETTINGS:
        if s.name.endswith(("_MB", "_BYTES", "_S", "_MINUTES", "_DAYS", "_PORT")):
            assert s.default, s.name
    for name in ("BLPL_FETCH_MAX_PER_RUN", "BLPL_FETCH_MAX_CONCURRENT"):
        assert shown[name], name


def test_the_compose_file_passes_every_listed_setting_to_the_backend():
    """A setting the page lists is read from the environment, and compose
    passes only what it names. Eight were listed and never passed, so a value
    in .env changed nothing while the page went on showing the default. Where
    compose repeats a default, it has to be the one the page shows."""
    import re

    from app import adminconfig

    compose = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    if not compose.is_file():
        pytest.skip("the compose file is not beside the backend here")
    text = compose.read_text()
    backend = text[text.index("\n  backend:\n"):text.index("\n  worker:\n")]
    passed = dict(re.findall(r"^\s+- (BLPL_[A-Z0-9_]+)=(.*)$", backend, re.M))
    missing = [s.name for s in adminconfig.SETTINGS if s.name not in passed]
    assert missing == []
    # The eight this test was written for, held to the listed default.
    for name in ("BLPL_UPLOAD_MAX_MB", "BLPL_ATTACHMENT_BUDGET_BYTES", "BLPL_FETCH_MAX_MB",
                 "BLPL_FETCH_HELD_MAX_MB", "BLPL_FETCH_MAX_PER_RUN", "BLPL_FETCH_MAX_CONCURRENT",
                 "BLPL_FETCH_DEADLINE_S", "BLPL_GIT_ALLOWED_PROTOCOLS"):
        assert passed[name] == "${%s:-%s}" % (name, adminconfig.BY_NAME[name].default), name
        # The worker runs the fetches and pushes; it is given the same.
        assert text.count(f"- {name}={passed[name]}") == 2, name

