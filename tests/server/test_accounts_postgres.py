"""Accounts on Postgres (cloud). Runs when TEST_DATABASE_URL points at a test database."""

import os

import pytest

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="set TEST_DATABASE_URL to run the Postgres tests")


@pytest.fixture
def acc():
    import psycopg

    with psycopg.connect(URL, autocommit=True) as c:
        for t in ("users", "sessions", "resets", "user_data", "file_owners", "blobs"):
            c.execute(f"DROP TABLE IF EXISTS {t}")
    from openjarvis.server.accounts import Accounts

    return Accounts(url=URL)


def test_full_account_flow_on_postgres(acc):
    assert acc.is_postgres and acc.count() == 0
    owner = acc.register("Perarasu M", "Owner@Example.com", "Jarvis2026!")
    assert owner.is_owner and owner.id >= 1 and owner.email == "owner@example.com"
    friend = acc.register("Friend", "friend@example.com", "Jarvis2026!")
    assert not friend.is_owner and acc.count() == 2
    with pytest.raises(ValueError):
        acc.register("Again", "friend@example.com", "Jarvis2026!")
    assert acc.login("friend@example.com", "Jarvis2026!").id == friend.id
    assert acc.login("friend@example.com", "wrong") is None
    token, secs = acc.new_session(friend.id, True)
    assert acc.session_user(token).id == friend.id and secs > 0
    acc.end_session(token)
    assert acc.session_user(token) is None
    # google
    g = acc.google_login("new@example.com", "New Person", "sub-1")
    assert g.google and acc.google_login("new@example.com", "New Person", "sub-1").id == g.id
    # welcome once a day
    assert acc.welcome(friend.id, "2027-01-02") is True and acc.welcome(friend.id, "2027-01-02") is False
    # reset
    t = acc.new_reset(friend.id)
    assert acc.reset_user(t).id == friend.id
    acc.use_reset(t, "NewPass2027!")
    assert acc.login("friend@example.com", "NewPass2027!") and acc.reset_user(t) is None
    # chats sync data
    acc.put_data(friend.id, "chats", '{"a": 1}')
    acc.put_data(friend.id, "chats", '{"a": 2}')
    assert acc.get_data(friend.id, "chats")[0] == '{"a": 2}'
    # files
    acc.own_file("f1", friend.id)
    acc.own_file("f1", owner.id)
    assert acc.file_owner("f1") == owner.id and acc.file_owner("nope") is None
    # blobs
    acc.put_blob("pic:1", b"\xff\xd8\xff data", '{"prompt": "x"}')
    assert acc.get_blob("pic:1") == (b"\xff\xd8\xff data", '{"prompt": "x"}') and acc.get_blob("x") is None


def test_data_survives_a_restart(acc):
    from openjarvis.server.accounts import Accounts

    u = acc.register("A", "a@example.com", "Jarvis2026!")
    token, _ = acc.new_session(u.id, True)
    again = Accounts(url=URL)  # a new server process
    assert again.session_user(token).id == u.id and again.count() == 1


def test_pictures_come_back_after_a_restart(acc, tmp_path, monkeypatch):
    import shutil

    from openjarvis.server import accounts, image_gen

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", URL)
    accounts.set_accounts(acc)
    try:
        pid = image_gen.save(b"\xff\xd8\xff fake jpeg", {"prompt": "a cat"})
        shutil.rmtree(image_gen.store_dir())  # the cloud host erased its files
        assert image_gen.load_meta(pid)["prompt"] == "a cat"
        assert image_gen.picture_path(pid).read_bytes() == b"\xff\xd8\xff fake jpeg"
    finally:
        accounts.set_accounts(None)
