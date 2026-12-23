"""Accounts, sign-in, two-step codes, synced Recently viewed and the guard in front of everything."""

from __future__ import annotations

import base64
import hashlib
import io
import re
import time
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app import auth as authmod
from app import users as users_cli
from app.config import Settings
from app.db import Database
from app.main import create_app

PASSWORD = "correct horse battery"
CSRF = {"X-Lexicon-Request": "1"}


def make_pdf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 540, 760), text, fontsize=16)
    doc.save(path)


@pytest.fixture()
def lib(tmp_path: Path) -> Path:
    root = tmp_path / "manuals"
    for name in ("Alpha", "Bravo", "Charlie"):
        make_pdf(root / f"{name}.pdf", f"{name} manual, page one.")
    return root


def settings_for(tmp_path: Path, lib: Path, **overrides) -> Settings:
    values = dict(
        library=lib, config=tmp_path / "config", scan_interval=0, ocr_enabled=False, ocr_langs="eng", ocr_dpi=200,
        ocr_workers=1, ocr_min_chars=25, user=None, password=None,
    )
    values.update(overrides)
    return Settings(**values)


def ready(c: TestClient) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        s = c.get("/api/status")
        if s.status_code == 200 and s.json()["last_scan"] and not s.json()["scanning"] and s.json()["documents"] == 3:
            return
        time.sleep(0.2)
    raise AssertionError("the library never finished scanning")


def doc_ids(c: TestClient) -> list[int]:
    return sorted(d["id"] for d in c.get("/api/browse").json()["documents"])


def signed_in(app, user="alex", password=PASSWORD, base_url="http://testserver") -> TestClient:
    """Another browser on the same running app. (It doesn't start the app: whoever did already has.)"""
    c = TestClient(app, base_url=base_url, headers=CSRF)
    r = c.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return c


def fresh(app, base_url="http://testserver") -> TestClient:
    return TestClient(app, base_url=base_url, headers=CSRF)


@pytest.fixture()
def app(tmp_path, lib):
    return create_app(settings_for(tmp_path, lib, user="alex", password=PASSWORD))


@pytest.fixture()
def alex(app):
    with TestClient(app, headers=CSRF) as c:  # starting the app scans the library and makes the account from the settings
        r = c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD})
        assert r.status_code == 200, r.text
        ready(c)
        yield c


def other(app, name: str, password: str = "another long one") -> TestClient:
    return signed_in(app, name, password)


# ------------------------------------------------------------------------------------------------ open


def test_open_until_an_account_exists(tmp_path, lib):
    with TestClient(create_app(settings_for(tmp_path, lib))) as c:
        ready(c)
        assert c.get("/api/auth/state").json() == {"auth": False, "user": None}
        assert c.get("/api/me/viewed").json() == {"synced": False, "ids": []}
        assert c.post("/api/auth/login", json={"username": "a", "password": "b"}, headers=CSRF).status_code == 404
        assert c.get("/api/auth/state").headers.get("cache-control") is None  # nothing to protect yet


def test_the_settings_make_the_first_admin_once(tmp_path, lib):
    with TestClient(create_app(settings_for(tmp_path, lib, user="alex", password=PASSWORD))) as c:
        assert c.get("/api/auth/state").json() == {"auth": True, "user": None}
    # a different password in the environment later does not change the account: it lives in the database
    with TestClient(create_app(settings_for(tmp_path, lib, user="alex", password="a brand new passphrase")), headers=CSRF) as c:
        assert c.post("/api/auth/login", json={"username": "alex", "password": "a brand new passphrase"}).status_code == 401
        assert c.post("/api/auth/login", json={"username": "ALEX", "password": PASSWORD}).status_code == 200  # names ignore case
        me = c.get("/api/auth/state").json()["user"]
        assert me["username"] == "alex" and me["admin"] is True and me["two_step"] is False


# --------------------------------------------------------------------------------------------- the guard


def test_strangers_get_the_sign_in_screen_and_nothing_else(app):
    with TestClient(app) as c:
        for path in ("/", "/healthz", "/static/app.js", "/static/style.css", "/static/manifest.webmanifest", "/api/auth/state"):
            assert c.get(path).status_code == 200, path
        for path in ("/api/status", "/api/browse", "/api/search?q=alpha", "/api/documents/1", "/api/documents/1/pdf",
                     "/api/documents/1/thumb", "/api/me/viewed", "/api/users", "/api/folders"):
            r = c.get(path)
            assert r.status_code == 401 and r.json()["detail"], path
        assert c.post("/api/scan", headers=CSRF).status_code == 401
        # the old browser pop-up login is gone
        assert c.get("/api/status", auth=("alex", PASSWORD)).status_code == 401


def test_sign_in_sets_a_private_cookie_and_only_its_hash_is_kept(app, tmp_path):
    with TestClient(app, headers=CSRF) as c:
        r = c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD})
        cookie = r.headers["set-cookie"]
        assert "lexicon_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=2592000" in cookie
        assert "Secure" not in cookie  # this was plain http
        token = c.cookies.get("lexicon_session")
        assert c.get("/api/status").status_code == 200
        stored = Database(tmp_path / "config" / "lexicon.db").conn().execute("SELECT token_hash FROM sessions").fetchall()
        assert [row[0] for row in stored] == [hashlib.sha256(token.encode()).hexdigest()]


def test_the_cookie_is_secure_over_https_and_hsts_is_sent(alex, app):
    secure = fresh(app, base_url="https://testserver")
    r = secure.post("/api/auth/login", json={"username": "alex", "password": PASSWORD})
    assert "Secure" in r.headers["set-cookie"]
    assert secure.get("/api/status").headers["strict-transport-security"].startswith("max-age=")
    assert "strict-transport-security" not in alex.get("/api/status").headers  # alex came in over plain http


def test_the_cookie_secure_setting_can_force_it(tmp_path, lib):
    app = create_app(settings_for(tmp_path, lib, user="alex", password=PASSWORD, cookie_secure="true"))
    with TestClient(app, headers=CSRF) as c:
        assert "Secure" in c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD}).headers["set-cookie"]


def test_requests_that_change_things_must_come_from_the_page(alex):
    bare = TestClient(alex.app)
    bare.cookies.set("lexicon_session", alex.cookies.get("lexicon_session"))
    assert bare.get("/api/status").status_code == 200  # reading is fine
    for method, path in (("post", "/api/scan"), ("post", "/api/auth/logout"), ("delete", "/api/me/viewed")):
        r = getattr(bare, method)(path)
        assert r.status_code == 403, path
    assert alex.get("/api/status").status_code == 200  # nothing was done
    assert alex.post("/api/scan").status_code in (200, 202)


def test_signing_out_ends_that_session(alex, app):
    second = signed_in(app)
    assert alex.post("/api/auth/logout").status_code == 200
    assert alex.get("/api/status").status_code == 401
    assert second.get("/api/status").status_code == 200  # other devices stay signed in


def test_wrong_guesses_are_slowed_down(app):
    with TestClient(app, headers=CSRF) as c:
        for _ in range(5):
            r = c.post("/api/auth/login", json={"username": "alex", "password": "nope nope nope"})
            assert r.status_code == 401 and r.json()["detail"] == "Wrong username or password."
        locked = c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD})  # even the right one now
        assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0 and "Try again" in locked.json()["detail"]
        # an unknown name says exactly the same thing as a wrong password
        assert c.post("/api/auth/login", json={"username": "nobody", "password": "whatever 1"}).json()["detail"] == "Wrong username or password."


def test_the_limiter_waits_longer_each_time():
    lim = authmod.Limiter(free=2, window=900, base=60, cap=300)
    lim.fail("k")
    assert lim.blocked("k") == 0
    lim.fail("k")
    assert 55 <= lim.blocked("k") <= 60
    lim.fail("k")
    assert 115 <= lim.blocked("k") <= 120
    for _ in range(6):
        lim.fail("k")
    assert lim.blocked("k") <= 300
    lim.clear("k")
    assert lim.blocked("k") == 0
    assert authmod.Limiter(free=2).blocked("never seen") == 0


# ----------------------------------------------------------------------------------------- passwords


def test_changing_your_password(alex, app):
    phone = signed_in(app)
    assert alex.post("/api/auth/password", json={"current": "not it at all", "new": "a fresh passphrase"}).status_code == 403
    assert alex.post("/api/auth/password", json={"current": PASSWORD, "new": "short"}).status_code == 400
    assert alex.post("/api/auth/password", json={"current": PASSWORD, "new": "a fresh passphrase"}).status_code == 200
    assert alex.get("/api/status").status_code == 200  # this device stays signed in
    assert phone.get("/api/status").status_code == 401  # every other one has to sign in again
    with fresh(app) as c:
        assert c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD}).status_code == 401
        assert c.post("/api/auth/login", json={"username": "alex", "password": "a fresh passphrase"}).status_code == 200


def test_sign_out_other_devices(alex, app):
    phone, laptop = signed_in(app), signed_in(app)
    assert alex.get("/api/auth/state").json()["user"]["devices"] == 3
    assert alex.post("/api/auth/logout-others").json() == {"signed_out": 2}
    assert phone.get("/api/status").status_code == 401 and laptop.get("/api/status").status_code == 401
    assert alex.get("/api/status").status_code == 200


def test_password_rules():
    for bad in ("", "short", "x" * 300):
        with pytest.raises(authmod.AuthError):
            authmod.check_new_password(bad)
    authmod.check_new_password("long enough")
    h = authmod.hash_password("hunter22hunter22")
    assert h.startswith("scrypt$") and "hunter22" not in h
    assert authmod.check_password("hunter22hunter22", h) and not authmod.check_password("hunter22hunter23", h)
    assert authmod.hash_password("hunter22hunter22") != h  # salted
    assert not authmod.check_password("anything", "garbage")  # a damaged entry never lets anyone in


# --------------------------------------------------------------------------------------------- two-step


def test_rfc_6238_test_vectors():
    secret = base64.b32encode(b"12345678901234567890").decode()
    for when, want in ((59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"), (2000000000, "279037")):
        assert authmod.totp_code(secret, when // 30) == want
        assert authmod.verify_totp(secret, want, 0, at=when) == when // 30
    assert authmod.verify_totp(secret, "287082", 0, at=59 + 3000) is None  # long gone
    assert authmod.verify_totp(secret, "287082", 1, at=59) is None  # already used
    assert authmod.verify_totp(secret, "28 70 82", 0, at=59) == 1  # spaces are fine
    assert authmod.verify_totp(secret, "abcdef", 0, at=59) is None


def turn_on_two_step(c: TestClient, password: str = PASSWORD) -> tuple[str, list[str]]:
    start = c.post("/api/auth/two-step/start", json={"password": password})
    assert start.status_code == 200, start.text
    secret = start.json()["secret"]
    step = int(time.time() // 30)
    enabled = c.post("/api/auth/two-step/enable", json={"code": authmod.totp_code(secret, step)})
    assert enabled.status_code == 200, enabled.text
    return secret, enabled.json()["recovery_codes"]


def test_setting_up_two_step(alex):
    assert alex.post("/api/auth/two-step/start", json={"password": "wrong wrong"}).status_code == 403
    start = alex.post("/api/auth/two-step/start", json={"password": PASSWORD}).json()
    assert re.fullmatch(r"[A-Z2-7]{32}", start["secret"])
    assert start["uri"].startswith("otpauth://totp/Lexicon:alex?secret=" + start["secret"])
    assert start["qr"].lstrip().startswith("<svg") and "<script" not in start["qr"]
    assert alex.get("/api/auth/state").json()["user"]["two_step"] is False  # not on until a code proves the app works
    assert alex.post("/api/auth/two-step/enable", json={"code": "000000"}).status_code in (400, 429)
    codes = alex.post("/api/auth/two-step/enable", json={"code": authmod.totp_code(start["secret"], int(time.time() // 30))}).json()["recovery_codes"]
    assert len(codes) == 8 and len(set(codes)) == 8 and all(re.fullmatch(r"[a-z2-9]{5}-[a-z2-9]{5}", c) for c in codes)
    me = alex.get("/api/auth/state").json()["user"]
    assert me["two_step"] is True and me["recovery_left"] == 8
    assert alex.post("/api/auth/two-step/start", json={"password": PASSWORD}).status_code == 400  # already on


def test_signing_in_with_a_code(alex, app):
    secret, codes = turn_on_two_step(alex)
    with fresh(app) as c:
        first = c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD}).json()
        assert first["needs_code"] is True and "set-cookie" not in c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD}).headers
        assert c.get("/api/status").status_code == 401  # the password alone gets nowhere
        challenge = first["challenge"]
        assert c.post("/api/auth/code", json={"challenge": challenge, "code": "123456"}).status_code == 401
        code = authmod.totp_code(secret, int(time.time() // 30) + 1)  # the step after the one used to switch it on
        assert c.post("/api/auth/code", json={"challenge": "made up", "code": code}).status_code == 401
        assert c.post("/api/auth/code", json={"challenge": challenge, "code": code}).status_code == 200
        assert c.get("/api/status").status_code == 200
    # the same code can't be used twice
    with fresh(app) as c:
        challenge = c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD}).json()["challenge"]
        assert c.post("/api/auth/code", json={"challenge": challenge, "code": code}).status_code == 401


def test_recovery_codes_work_once_each(alex, app):
    _, codes = turn_on_two_step(alex)
    with fresh(app) as c:
        def sign_in_with(code: str) -> int:
            challenge = c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD}).json()["challenge"]
            return c.post("/api/auth/code", json={"challenge": challenge, "code": code}).status_code

        assert sign_in_with(codes[0].upper()) == 200  # case doesn't matter
        assert sign_in_with(codes[0]) == 401  # spent
        assert sign_in_with(codes[1].replace("-", " ")) == 200  # neither do the dash
        assert sign_in_with("zzzzz-zzzzz") == 401
    assert alex.get("/api/auth/state").json()["user"]["recovery_left"] == 6


def test_a_challenge_gives_up_after_a_few_wrong_codes(alex, app):
    turn_on_two_step(alex)
    with fresh(app) as c:
        challenge = c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD}).json()["challenge"]
        statuses = [c.post("/api/auth/code", json={"challenge": challenge, "code": f"{n:06d}"}).status_code for n in range(7)]
        assert set(statuses) <= {401, 429} and statuses[-1] in (401, 429)


def test_turning_two_step_off_and_new_recovery_codes(alex, app):
    secret, codes = turn_on_two_step(alex)
    assert alex.post("/api/auth/two-step/disable", json={"password": PASSWORD, "code": "000000"}).status_code == 403
    assert alex.post("/api/auth/two-step/disable", json={"password": "wrong wrong", "code": codes[0]}).status_code == 403
    renewed = alex.post("/api/auth/two-step/codes", json={"password": PASSWORD, "code": codes[0]}).json()["recovery_codes"]
    assert len(renewed) == 8 and not set(renewed) & set(codes)
    assert alex.post("/api/auth/two-step/disable", json={"password": PASSWORD, "code": codes[1]}).status_code == 403  # replaced
    assert alex.post("/api/auth/two-step/disable", json={"password": PASSWORD, "code": renewed[0]}).status_code == 200
    me = alex.get("/api/auth/state").json()["user"]
    assert me["two_step"] is False
    with fresh(app) as c:
        assert c.post("/api/auth/login", json={"username": "alex", "password": PASSWORD}).json().get("needs_code") is None


# --------------------------------------------------------------------------------------------- admins


def test_admins_manage_accounts_and_others_cannot(alex, app):
    assert alex.post("/api/users", json={"username": "sam", "password": "short"}).status_code == 400
    assert alex.post("/api/users", json={"username": "bad name!", "password": "long enough pw"}).status_code == 400
    made = alex.post("/api/users", json={"username": "sam", "password": "sam is here now"})
    assert made.status_code == 201 and made.json()["admin"] is False
    assert alex.post("/api/users", json={"username": "SAM", "password": "sam is here now"}).status_code == 409
    listed = alex.get("/api/users").json()["users"]
    assert [(u["username"], u["admin"]) for u in listed] == [("alex", True), ("sam", False)]
    assert all("pw_hash" not in u and "totp_secret" not in u for u in listed)

    sam = other(app, "sam", "sam is here now")
    assert sam.get("/api/status").status_code == 200  # can read the library like anyone
    for r in (sam.get("/api/users"), sam.post("/api/users", json={"username": "x", "password": "long enough pw"}),
              sam.patch("/api/users/1", json={"admin": False}), sam.delete("/api/users/1"),
              sam.post("/api/users/1/password", json={"password": "take over now"}),
              sam.post("/api/users/1/reset-two-step")):
        assert r.status_code == 403
    assert alex.get("/api/auth/state").json()["user"]["admin"] is True


def test_an_admin_helps_someone_who_is_locked_out(alex, app):
    sam_id = alex.post("/api/users", json={"username": "sam", "password": "sam is here now"}).json()["id"]
    sam = other(app, "sam", "sam is here now")
    turn_on_two_step(sam, "sam is here now")
    assert alex.post(f"/api/users/{sam_id}/reset-two-step").status_code == 200
    assert sam.get("/api/status").status_code == 401  # signed out everywhere
    with fresh(app) as c:
        assert c.post("/api/auth/login", json={"username": "sam", "password": "sam is here now"}).json().get("needs_code") is None
    assert alex.post(f"/api/users/{sam_id}/password", json={"password": "newer and better"}).status_code == 200
    assert alex.post(f"/api/users/{sam_id}/password", json={"password": "bad"}).status_code == 400
    assert alex.post("/api/users/999/password", json={"password": "newer and better"}).status_code == 404
    with fresh(app) as c:
        assert c.post("/api/auth/login", json={"username": "sam", "password": "sam is here now"}).status_code == 401
        assert c.post("/api/auth/login", json={"username": "sam", "password": "newer and better"}).status_code == 200


def test_disabling_and_removing_accounts(alex, app, tmp_path):
    sam_id = alex.post("/api/users", json={"username": "sam", "password": "sam is here now"}).json()["id"]
    sam = other(app, "sam", "sam is here now")
    assert alex.patch(f"/api/users/{sam_id}", json={"disabled": True}).status_code == 200
    assert sam.get("/api/status").status_code == 401  # out at once
    with fresh(app) as c:
        assert c.post("/api/auth/login", json={"username": "sam", "password": "sam is here now"}).status_code == 401
    assert alex.patch(f"/api/users/{sam_id}", json={"disabled": False}).status_code == 200
    sam2 = other(app, "sam", "sam is here now")
    sam2.post("/api/me/viewed", json={"id": doc_ids(alex)[0]})
    assert alex.delete(f"/api/users/{sam_id}").status_code == 200
    assert [u["username"] for u in alex.get("/api/users").json()["users"]] == ["alex"]
    assert alex.delete(f"/api/users/{sam_id}").status_code == 404
    conn = Database(tmp_path / "config" / "lexicon.db").conn()
    assert conn.execute("SELECT COUNT(*) FROM viewed WHERE user_id=?", (sam_id,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM sessions WHERE user_id=?", (sam_id,)).fetchone()[0] == 0
    # nobody can remove or demote themselves
    me = alex.get("/api/auth/state").json()["user"]["id"]
    assert alex.delete(f"/api/users/{me}").status_code == 400
    assert alex.patch(f"/api/users/{me}", json={"admin": False}).status_code == 400


def test_there_is_always_an_admin_who_can_sign_in(tmp_path):
    a = authmod.Auth(Database(tmp_path / "t.db"))
    a.db.init()
    boss = a.create_user("boss", "boss password 1", admin=True)
    helper = a.create_user("helper", "helper password 1", admin=True)
    normal = a.create_user("normal", "normal password 1")
    a.update_user(helper, admin=False)  # fine: boss remains
    with pytest.raises(authmod.AuthError):
        a.update_user(boss, admin=False)
    with pytest.raises(authmod.AuthError):
        a.update_user(boss, disabled=True)
    with pytest.raises(authmod.AuthError):
        a.delete_user(boss)
    a.update_user(helper, admin=True)
    a.update_user(boss, disabled=True)  # now helper is the one who can sign in
    with pytest.raises(authmod.AuthError):
        a.delete_user(helper)
    a.delete_user(normal)
    assert [u["username"] for u in a.users()] == ["boss", "helper"]


# --------------------------------------------------------------------------------- Recently viewed


def test_recently_viewed_follows_the_person(alex, app):
    ids = doc_ids(alex)
    assert alex.get("/api/me/viewed").json() == {"synced": True, "ids": []}
    for i in (ids[0], ids[1], ids[0], ids[2]):
        assert alex.post("/api/me/viewed", json={"id": i}).status_code == 200
    assert alex.get("/api/me/viewed").json()["ids"] == [ids[2], ids[0], ids[1]]  # newest first, no repeats

    alex.post("/api/users", json={"username": "sam", "password": "sam is here now"})
    sam = other(app, "sam", "sam is here now")
    assert sam.get("/api/me/viewed").json()["ids"] == []  # their own list, not alex's
    sam.post("/api/me/viewed", json={"id": ids[1]})
    assert sam.get("/api/me/viewed").json()["ids"] == [ids[1]]
    assert alex.get("/api/me/viewed").json()["ids"] == [ids[2], ids[0], ids[1]]
    assert alex.post("/api/me/viewed", json={"id": 99999}).status_code == 404
    assert alex.delete("/api/me/viewed").status_code == 200
    assert alex.get("/api/me/viewed").json()["ids"] == []
    assert sam.get("/api/me/viewed").json()["ids"] == [ids[1]]  # untouched


def test_a_devices_own_history_is_taken_in_once(alex):
    ids = doc_ids(alex)
    assert alex.post("/api/me/viewed/import", json={"ids": [ids[2], 12345, ids[0], ids[2]]}).json() == {"added": 2}
    assert alex.get("/api/me/viewed").json()["ids"] == [ids[2], ids[0]]  # order kept, strangers dropped
    assert alex.post("/api/me/viewed/import", json={"ids": [ids[1]]}).json() == {"added": 0}  # not into a list that has something
    assert alex.get("/api/me/viewed").json()["ids"] == [ids[2], ids[0]]


def test_recently_viewed_keeps_only_the_latest(alex, monkeypatch):
    monkeypatch.setattr(authmod, "VIEWED_KEPT", 2)
    ids = doc_ids(alex)
    for i in ids:
        alex.post("/api/me/viewed", json={"id": i})
    assert alex.get("/api/me/viewed").json()["ids"] == [ids[2], ids[1]]


def test_a_removed_document_leaves_the_list(alex, app, tmp_path):
    ids = doc_ids(alex)
    alex.post("/api/me/viewed", json={"id": ids[0]})
    alex.post("/api/me/viewed", json={"id": ids[1]})
    conn = Database(tmp_path / "config" / "lexicon.db").conn()
    conn.execute("DELETE FROM documents WHERE id=?", (ids[0],))
    conn.commit()
    assert alex.get("/api/me/viewed").json()["ids"] == [ids[1]]


# ---------------------------------------------------------------------------------------- hardening


def test_every_response_carries_the_security_headers(alex):
    for path in ("/", "/api/status", "/static/app.js", f"/api/documents/{doc_ids(alex)[0]}/pdf"):
        h = alex.get(path).headers
        assert h["x-content-type-options"] == "nosniff" and h["referrer-policy"] == "same-origin", path
        assert h["x-frame-options"] == "SAMEORIGIN" and "camera=()" in h["permissions-policy"], path


def test_signed_in_answers_are_never_for_a_shared_cache(alex):
    i = doc_ids(alex)[0]
    assert "private" in alex.get("/api/status").headers["cache-control"]
    assert "private" in alex.get("/api/browse").headers["cache-control"]
    for path in (f"/api/documents/{i}/thumb", f"/api/documents/{i}/pages/1.jpg"):
        r = alex.get(path)
        assert r.status_code == 200 and "private" in r.headers["cache-control"] and "public" not in r.headers["cache-control"], path
    assert "public" not in alex.get("/static/app.js").headers.get("cache-control", "")


def test_the_page_only_runs_its_own_scripts(alex):
    page = alex.get("/")
    csp = page.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'self'" in csp and "object-src 'self'" in csp and "'unsafe-inline'" not in csp.split("style-src")[0]
    inline = re.findall(r"<script>(.*?)</script>", page.text, re.S)
    assert inline, "the theme script is expected to be inline"
    for body in inline:
        digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        assert f"'sha256-{digest}'" in csp
    # documents are shown by the browser's own viewer, which a policy would break
    assert "content-security-policy" not in alex.get(f"/api/documents/{doc_ids(alex)[0]}/pdf").headers


def test_the_body_of_a_bad_request_is_refused_not_trusted(alex):
    assert alex.post("/api/auth/login", content=b"not json", headers={"content-type": "application/json"}).status_code == 422
    assert alex.post("/api/auth/login", json={"username": "x" * 5000, "password": "y"}).status_code == 422


# -------------------------------------------------------------------------------------------- the CLI


def test_the_command_line_helper(tmp_path, lib, monkeypatch, capsys):
    monkeypatch.setenv("LEXICON_LIBRARY", str(lib))
    monkeypatch.setenv("LEXICON_CONFIG", str(tmp_path / "config"))
    monkeypatch.delenv("LEXICON_USER", raising=False)

    def run(*args: str, stdin: str = "") -> tuple[int, str]:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        code = users_cli.main(list(args))
        out = capsys.readouterr()
        return code, out.out + out.err

    assert "No accounts" in run("list")[1]
    assert run("add", "alex", "--admin", stdin="a long passphrase\n")[0] == 0
    assert run("add", "alex", stdin="a long passphrase\n")[0] == 1  # taken
    assert run("add", "sam", stdin="short\n")[0] == 1
    assert "alex  (admin)" in run("list")[1]
    assert run("password", "alex", stdin="another passphrase\n")[0] == 0
    assert run("password", "nobody", stdin="another passphrase\n")[0] == 1
    assert run("reset-two-step", "alex")[0] == 0
    assert run("remove", "alex")[0] == 1  # the only admin
    assert run("add", "sam", stdin="sam has a passphrase\n")[0] == 0
    assert run("remove", "sam")[0] == 0

    # and the account it made can sign in to the app
    with TestClient(create_app(settings_for(tmp_path, lib)), headers=CSRF) as c:
        assert c.post("/api/auth/login", json={"username": "alex", "password": "another passphrase"}).status_code == 200

    # with --force the last admin goes too, and Lexicon is open again
    assert run("remove", "alex", "--force")[0] == 0
    assert "No accounts" in run("list")[1]
    with TestClient(create_app(settings_for(tmp_path, lib))) as c:
        assert c.get("/api/auth/state").json() == {"auth": False, "user": None}
        assert c.get("/api/status").status_code == 200
