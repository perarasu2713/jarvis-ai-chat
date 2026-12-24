# ruff: noqa: E501
"""A whole folder uploaded as one item, and questions about it."""

import io
import zipfile

from openjarvis.server.chat_files import (
    FOLDER_SUFFIX,
    Extractor,
    FileStore,
    build_context,
    pick_files,
)


def folder_zip(files: dict, tree: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for path, body in files.items():
            z.writestr(path, body)
        if tree:
            z.writestr("__folder_tree__.txt", tree)
    return buf.getvalue()


def store(tmp_path):
    return FileStore(tmp_path, Extractor(describe_image=lambda *a, **k: "", vision_available=lambda: False))


FILES = {
    "shop/lib/main.dart": "import 'package:flutter/material.dart';\nvoid main() => runApp(const ShopApp());\n",
    "shop/lib/screens/cart_screen.dart": "// Cart screen with total price and Checkout button\nclass CartScreen {}\n",
    "shop/pubspec.yaml": "name: shop_app\ndependencies:\n  provider: ^6.0.0\n",
    "shop/README.md": "# Shop App\nA Flutter e-commerce demo.\n",
    "shop/assets/logo.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 50,
}
TREE = "shop/lib/main.dart  (1 KB)\nshop/build/app.apk  (25 MB) [skipped: binary]\nshop/pubspec.yaml  (1 KB)"


def test_folder_becomes_one_searchable_item(tmp_path):
    f = store(tmp_path).add("shop" + FOLDER_SUFFIX, folder_zip(FILES, TREE))
    assert (f.kind, f.name) == ("folder", "shop")
    first = f.chunks[0]
    assert first.where == "folder tree" and "FOLDER OVERVIEW: shop" in first.text and "[skipped: binary]" in first.text
    wheres = [c.where for c in f.chunks]
    # key project files come first, pictures are not read
    assert wheres[1].startswith("shop/README.md") or wheres[1].startswith("shop/pubspec.yaml")
    assert any(w.startswith("shop/lib/main.dart") for w in wheres)
    assert not any("logo.png" in w for w in wheres[1:])


def test_question_naming_a_file_gets_that_file(tmp_path):
    files = dict(FILES)
    for i in range(300):  # a big project, so not everything fits
        files[f"shop/lib/widgets/w{i}.dart"] = f"// widget {i}\nclass W{i} {{ void build() {{ print('widget body {i}'); }} }}\n" * 12
    f = store(tmp_path).add("shop" + FOLDER_SUFFIX, folder_zip(files, TREE))
    ctx = build_context([f], "explain cart_screen.dart", 6000)
    assert not ctx["full"] and "Cart screen with total price" in ctx["context"]
    assert "FOLDER OVERVIEW" in ctx["context"]  # the tree is always included


def test_followups_about_the_project_use_the_folder(tmp_path):
    f = store(tmp_path).add("shop" + FOLDER_SUFFIX, folder_zip(FILES, TREE))
    for q in ["what does this project do?", "explain main.dart", "what is in cart_screen", "list the folders in the repo"]:
        assert pick_files([f], q)[0] == [f], q
    assert pick_files([f], "what is a linked list")[0] == []


def test_context_budget_is_larger_for_folders_with_cloud_models(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server import chat_files_router as R

    files = {f"p/f{i}.py": ("x = %d  # some code line here\n" % i) * 80 for i in range(200)}
    s = store(tmp_path)
    R.set_store(s)
    f = s.add("p" + FOLDER_SUFFIX, folder_zip(files))
    app = FastAPI()
    app.include_router(R.router)
    c = TestClient(app)
    cloud = c.post("/v1/chat-files/context", json={"ids": [f.id], "question": "summarize this project", "model": "gemini-flash-lite-latest", "new_ids": [f.id]}).json()
    local = c.post("/v1/chat-files/context", json={"ids": [f.id], "question": "summarize this project", "model": "qwen2.5:3b", "new_ids": [f.id]}).json()
    assert len(cloud["system"]) > 40000 > len(local["system"])
    R.set_store(None)


def test_upload_endpoint_accepts_a_folder(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server import chat_files_router as R

    R.set_store(store(tmp_path))
    app = FastAPI()
    app.include_router(R.router)
    r = TestClient(app).post("/v1/chat-files", files={"files": ("shop" + FOLDER_SUFFIX, folder_zip(FILES, TREE), "application/zip")})
    info = r.json()["files"][0]
    assert info["kind"] == "folder" and info["name"] == "shop" and info["chunks"] >= 4
    R.set_store(None)


def test_security_policy_allows_maths_fonts_and_page_workers():
    from openjarvis.server.middleware import CSP

    assert "font-src 'self' data:" in CSP and "worker-src 'self' blob:" in CSP


def _f(fid, name, kind, created, text="x"):
    from openjarvis.server.chat_files import ChatFile, Chunk

    where = text.split(":")[0][5:] if text.startswith("FILE ") else "text"
    return ChatFile(id=fid, name=name, kind=kind, size=1, chars=len(text), created=created, chunks=[Chunk(text, where)])


def test_new_upload_is_what_the_question_is_about():
    """The user's case: DSA Journey + a CSV earlier, then only Resumeora uploaded."""
    dsa = _f("d", "DSA Journey", "folder", 100, "FILE DSA Journey/arr1.java: max element array")
    csv = _f("c", "monitoring_session_history.csv", "text", 50, "session,blinks,yawns")
    resumeora = _f("r", "Resumeora", "folder", 500, "FILE Resumeora/app.py: streamlit resume studio")
    files = [csv, dsa, resumeora]
    assert pick_files(files, "can you tell me clearly what the folder is about?", new_ids=["r"])[0] == [resumeora]
    # later follow-ups (nothing new attached) mean the latest folder
    assert pick_files(files, "explain the folder structure", followup=True)[0] == [resumeora]
    assert pick_files(files, "what is this project?")[0] == [resumeora]
    # naming an older one still works
    assert pick_files(files, "what is in the DSA Journey folder", new_ids=["r"])[0] == [dsa, resumeora]
    assert pick_files(files, "explain arr1.java")[0] == [dsa]
    # asking about everything uses everything
    assert set(f.id for f in pick_files(files, "compare all the folders")[0]) == {"d", "c", "r"}
    # "the csv" means the CSV even though a folder is newer
    assert pick_files(files, "summarize the csv file")[0] == [csv]


def test_folder_in_parts_becomes_one_item(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server import chat_files_router as R

    s = store(tmp_path)
    R.set_store(s)
    app = FastAPI()
    app.include_router(R.router)
    c = TestClient(app)
    fid = c.post("/v1/chat-files/folder/start", json={"name": "Resumeora"}).json()["folder_id"]
    part1 = folder_zip({"Resumeora/app.py": "import streamlit as st\nst.title('Resumeora')\n", "Resumeora/README.md": "# Resumeora\nAI resume studio"})
    part2 = folder_zip({"Resumeora/services/pdf_export.py": "from reportlab.pdfgen import canvas\n", "Resumeora/bad.bin": b"\x00\x01" * 100})
    assert c.post(f"/v1/chat-files/folder/{fid}/part", files={"file": ("part.zip", part1, "application/zip")}).json() == {"files": 2, "unread": 0}
    assert c.post(f"/v1/chat-files/folder/{fid}/part", files={"file": ("part.zip", part2, "application/zip")}).json()["files"] == 1
    tree = "Resumeora/app.py  (1 KB)\nResumeora/.venv/x.py  (1 KB) [skipped: build/cache folder]"
    info = c.post(f"/v1/chat-files/folder/{fid}/finish", json={"tree": tree}).json()
    assert info["kind"] == "folder" and info["name"] == "Resumeora"
    f = s.get(info["id"])
    assert f.chunks[0].where == "folder tree" and "[skipped: build/cache folder]" in f.chunks[0].text
    assert [c.where for c in f.chunks[1:3]] == ["Resumeora/README.md", "Resumeora/app.py"]  # key files first
    assert any(c.where == "Resumeora/services/pdf_export.py" for c in f.chunks)
    # the staging area is gone; finishing twice is a clear error
    r = c.post(f"/v1/chat-files/folder/{fid}/finish", json={"tree": ""})
    assert r.status_code == 400 and "expired" in r.json()["detail"]
    assert c.post("/v1/chat-files/folder/nothex/part", files={"file": ("p.zip", part1, "application/zip")}).status_code == 400
    R.set_store(None)


def test_bad_part_reports_a_clear_error(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server import chat_files_router as R

    R.set_store(store(tmp_path))
    app = FastAPI()
    app.include_router(R.router)
    c = TestClient(app)
    fid = c.post("/v1/chat-files/folder/start", json={"name": "x"}).json()["folder_id"]
    r = c.post(f"/v1/chat-files/folder/{fid}/part", files={"file": ("p.zip", b"not a zip", "application/zip")})
    assert r.status_code == 400 and "Couldn't read this part" in r.json()["detail"]
    R.set_store(None)


def test_only_the_uploader_can_add_to_a_folder(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server import accounts as A
    from openjarvis.server import accounts_router as AR
    from openjarvis.server import chat_files_router as R

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    A.set_accounts(A.Accounts(tmp_path / "accounts.db"))
    AR.reset_rate_limits()
    R.set_store(store(tmp_path / "files"))
    app = FastAPI()
    app.state.user_auth = True
    app.include_router(AR.router)
    app.include_router(R.router)
    app.add_middleware(AR.UserAuthMiddleware)

    def user(name, email):
        c = TestClient(app, base_url="http://localhost:8000")
        c.post("/v1/auth/register", json={"name": name, "email": email, "password": "Jarvis2026", "confirm": "Jarvis2026"})
        c.post("/v1/auth/login", json={"email": email, "password": "Jarvis2026"})
        return c

    a, b = user("A", "a@example.com"), user("B", "b@example.com")
    fid = a.post("/v1/chat-files/folder/start", json={"name": "mine"}).json()["folder_id"]
    zipped = folder_zip({"mine/a.py": "print(1)"})
    assert b.post(f"/v1/chat-files/folder/{fid}/part", files={"file": ("p.zip", zipped, "application/zip")}).status_code == 404
    assert a.post(f"/v1/chat-files/folder/{fid}/part", files={"file": ("p.zip", zipped, "application/zip")}).status_code == 200
    info = a.post(f"/v1/chat-files/folder/{fid}/finish", json={"tree": ""}).json()
    assert b.get(f"/v1/chat-files/{info['id']}").status_code == 404
    A.set_accounts(None)
    R.set_store(None)


def test_fair_trim_keeps_every_file():
    from openjarvis.server.chat_files import Chunk, fair_trim

    files = [(f"p/f{i}.py", [Chunk("a" * 10_000, "text")]) for i in range(50)] + [("p/z_payments.py", [Chunk("stripe " * 200, "text")])]
    out, warn = fair_trim(files, 100_000)
    assert len(out) == 51 and "z_payments" in out[-1][0] and "stripe" in out[-1][1][0].text
    assert sum(len(c.text) for _p, cs in out for c in cs) <= 100_000 and "start of every file" in warn
    same, warn2 = fair_trim(files[:2], 100_000)
    assert same == files[:2] and warn2 == ""


def test_users_chat_follow_up_means_the_folder_just_discussed():
    """Resumeora (older folder), Glass portfolio (folder), then MY_PORTFOLIO_3 as
    four separate files (an older upload style). 'just give a summary of what
    the folder is about' must mean MY_PORTFOLIO_3, never Resumeora."""
    resumeora = _f("r", "Resumeora", "folder", 100, "FILE Resumeora/app.py: streamlit")
    glass = _f("g", "Glass_shardportfolio_template-main", "folder", 200, "FILE Glass_shardportfolio_template-main/index.html: vite")
    port = [_f(f"p{i}", f"MY_PORTFOLIO_3/{n}", "text", 300, f"{n} three.js portfolio") for i, n in enumerate(["index.html", "script.js", "style.css", "threeScene.js"])]
    files = [resumeora, glass, *port]
    q = "hlo, dont explain me complex. just give an summary of what the folder is about?"
    # the page says which files the previous answer used
    got = pick_files(files, q, followup=True, last_ids=[p.id for p in port])[0]
    assert got == port
    # even without that, the newest folder-like upload wins (files from a folder count)
    assert pick_files(files, q)[0] == port
    # naming a folder loosely still finds it
    assert pick_files(files, "what is in the glass shard portfolio?", last_ids=[p.id for p in port])[0] == [glass]
    assert pick_files(files, "explain the resumeora folder")[0] == [resumeora]


def test_follow_up_sticks_with_the_previous_files_even_if_newer_exist():
    a = _f("a", "Resumeora", "folder", 100, "FILE Resumeora/app.py: streamlit")
    b = _f("b", "DSA Journey", "folder", 500, "FILE DSA Journey/arr1.java: arrays")
    assert pick_files([a, b], "explain the folder more simply", followup=True, last_ids=["a"])[0] == [a]
    # but asking for a different kind ("the pdf") doesn't stick to a folder
    pdf = _f("c", "notes.pdf", "pdf", 50, "lecture notes")
    assert pick_files([a, b, pdf], "summarise the pdf", followup=True, last_ids=["a"])[0] == [pdf]


def test_context_reports_which_files_it_used(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server import chat_files_router as R

    s = store(tmp_path)
    R.set_store(s)
    old = s.add("Resumeora" + FOLDER_SUFFIX, folder_zip({"Resumeora/app.py": "import streamlit"}))
    new = s.add("shop" + FOLDER_SUFFIX, folder_zip(FILES, TREE))
    app = FastAPI()
    app.include_router(R.router)
    c = TestClient(app)
    r = c.post("/v1/chat-files/context", json={"ids": [old.id, new.id], "question": "what is the folder about", "new_ids": [new.id]}).json()
    assert r["used_ids"] == [new.id]
    r = c.post("/v1/chat-files/context", json={"ids": [old.id, new.id], "question": "summarise the folder briefly", "followup": True, "last_ids": [old.id]}).json()
    assert r["used_ids"] == [old.id] and "never reuse what they said about a different file" in r["system"]
    R.set_store(None)


def test_several_files_sent_together_count_as_the_folder():
    resumeora = _f("r", "Resumeora", "folder", 100, "FILE Resumeora/app.py: streamlit")
    port = [_f(f"p{i}", n, "text", 300, f"{n} three.js") for i, n in enumerate(["index.html", "script.js", "style.css", "threeScene.js"])]
    q = "just give an summary of what the folder is about?"
    assert pick_files([resumeora, *port], q)[0] == port
    assert pick_files([resumeora, *port], q, followup=True, last_ids=[p.id for p in port])[0] == port
    # a single loose file isn't a folder: Resumeora is still 'the folder'
    one = _f("x", "notes.txt", "text", 300, "notes")
    assert pick_files([resumeora, one], q)[0] == [resumeora]


def test_general_questions_never_pull_in_a_big_folder():
    """User's log: 'protocols used in network layer of OSI model' was answered
    with 'the attached files do not contain...' because a big folder's code
    happened to contain 'network', 'layer' and 'protocols'."""
    words = "network layer model protocols used data class java array main payment service http request login".split()
    big = _f("b", "Resumeora", "folder", 100, " ".join(words * 50))
    pop = _f("p", "POP 2", "folder", 200, "FILE POP 2/Main.java: class Main even odd array count")
    for q in ["What are the protocols used in network layer of OSI model?",
              "Can you explain to me about the protocols used in networking?",
              "can you explain what is Run time polymorphism"]:
        for last in ([], ["b"]):
            assert pick_files([big, pop], q, followup=bool(last), last_ids=last)[0] == [], q
    # but a follow-up about the folder being discussed still uses it
    assert pick_files([big, pop], "how does the payment service handle the http request?", followup=True, last_ids=["b"])[0] == [big]
    assert pick_files([big, pop], "what is the use of the network layer class here?", followup=True, last_ids=["b"])[0] == [big]
    assert pick_files([big, pop], "what are in the folder?")[0] == [pop]


def test_folder_overview_counts_skipped_files():
    from openjarvis.server.chat_files import Chunk, folder_chunks
    tree = "POP 2/\n  Main.java\n  Main.class [skipped: binary]\n  arr1.class [skipped: binary]"
    head = folder_chunks("POP 2", [("POP 2/Main.java", [Chunk("class Main{}", "text")])], [], tree)[0].text
    assert "Files read: 1." in head and "Files left out (marked [skipped] in the tree): 2." in head
