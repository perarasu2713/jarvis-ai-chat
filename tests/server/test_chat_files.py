# ruff: noqa: E501
"""Chat attachments: extraction of every file type, retrieval, routes, fast path."""

from __future__ import annotations

import io
import json
import zipfile

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server import chat_files_router  # noqa: E402
from openjarvis.server.chat_files import (  # noqa: E402
    Extractor,
    FileStore,
    build_context,
    installed_vision_model,
)

# ── sample files built in memory ─────────────────────────────────────────


def make_pdf(pages):
    """A real (tiny) PDF with one text line per page."""
    objs = ["<</Type/Catalog/Pages 2 0 R>>"]
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    objs.append(f"<</Type/Pages/Kids[{kids}]/Count {len(pages)}>>")
    font_id = 3 + 2 * len(pages)
    for i, text in enumerate(pages):
        content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objs.append(
            f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents {4 + 2 * i} 0 R/Resources<</Font<</F1 {font_id} 0 R>>>>>>"
        )
        objs.append(
            ("<</Length %d>>stream\n" % len(content)) + content.decode() + "\nendstream"
        )
    objs.append("<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj {body} endobj\n".encode())
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer <</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF".encode()
    )
    return out.getvalue()


def make_zip(parts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return buf.getvalue()


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'


def make_docx():
    body = (
        f"<w:document {W}><w:body>"
        "<w:p><w:r><w:t>Internship Offer Letter</w:t></w:r></w:p>"
        '<w:p><w:r><w:t xml:space="preserve">Stipend: </w:t></w:r><w:r><w:t>15000 rupees per month</w:t></w:r></w:p>'
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Start date</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>5 January 2027</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "</w:body></w:document>"
    )
    return make_zip({"word/document.xml": body, "[Content_Types].xml": "<Types/>"})


def make_pptx():
    def slide(t):
        return f"<p:sld {A}><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"

    return make_zip(
        {
            "ppt/slides/slide1.xml": slide("DBMS Unit 1"),
            "ppt/slides/slide2.xml": slide("Normalization removes redundancy"),
            "ppt/slides/slide10.xml": slide("Thank you"),
            "ppt/notesSlides/notesSlide2.xml": f"<p:notes {A}><a:p><a:r><a:t>Explain 3NF with an example</a:t></a:r></a:p></p:notes>",
        }
    )


def make_xlsx():
    return make_zip(
        {
            "xl/sharedStrings.xml": f"<sst {S}><si><t>Name</t></si><si><t>Marks</t></si><si><t>Mahisha</t></si></sst>",
            "xl/workbook.xml": f'<workbook {S} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Results" sheetId="1" r:id="rId1"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
            "xl/worksheets/sheet1.xml": f"<worksheet {S}><sheetData>"
            '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
            '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>92</v></c></row>'
            "</sheetData></worksheet>",
        }
    )


def make_odt():
    return make_zip(
        {
            "content.xml": '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text>'
            "<text:h>Lab Record</text:h><text:p>Experiment 4: SQL joins</text:p></office:text></office:body></office:document-content>"
        }
    )


def fake_eyes(data, name):
    return "Text in image: ROOM 204\nA classroom door with a blue sign."


@pytest.fixture
def ex():
    return Extractor(describe_image=fake_eyes, vision_available=lambda: True)


# ── extraction ──────────────────────────────────────────────────────────


def test_pdf_every_page_with_page_numbers(ex):
    kind, chunks, warning = ex.extract(
        "bill.pdf", make_pdf(["Invoice number 7781", "Invoice total is 4250 rupees"])
    )
    assert kind == "pdf" and warning == ""
    assert [c.where for c in chunks] == ["page 1", "page 2"]
    assert "4250 rupees" in chunks[1].text and "7781" in chunks[0].text


def test_word_powerpoint_excel_opendocument(ex):
    kind, chunks, _ = ex.extract("offer.docx", make_docx())
    text = "\n".join(c.text for c in chunks)
    assert (
        kind == "word"
        and "Internship Offer Letter" in text
        and "Stipend: 15000 rupees per month" in text
    )
    assert "5 January 2027" in text  # tables too

    kind, chunks, _ = ex.extract("unit1.pptx", make_pptx())
    assert kind == "powerpoint" and [c.where for c in chunks] == [
        "slide 1",
        "slide 2",
        "slide 10",
    ]  # natural order
    assert "Speaker notes: Explain 3NF" in chunks[1].text

    kind, chunks, _ = ex.extract("marks.xlsx", make_xlsx())
    assert (
        kind == "excel"
        and chunks[0].where == "sheet Results"
        and "Mahisha | 92" in chunks[0].text
    )

    kind, chunks, _ = ex.extract("lab.odt", make_odt())
    assert kind == "opendocument" and "Experiment 4: SQL joins" in chunks[0].text


def test_text_code_html_csv_json(ex):
    assert (
        "def add(a, b)"
        in ex.extract("calc.py", b"def add(a, b):\n    return a + b\n")[1][0].text
    )
    kind, chunks, _ = ex.extract(
        "page.html",
        b"<html><script>x=1</script><h1>Hello</h1><p>World &amp; more</p></html>",
    )
    assert (
        kind == "web page"
        and "Hello" in chunks[0].text
        and "World & more" in chunks[0].text
        and "x=1" not in chunks[0].text
    )
    assert "Mahisha,92" in ex.extract("m.csv", b"Name,Marks\nMahisha,92\n")[1][0].text
    assert '"marks": 92' in ex.extract("m.json", b'{"marks":92}')[1][0].text
    assert (
        "café" in ex.extract("w.txt", "café".encode("utf-16"))[1][0].text
    )  # utf-16 notepad files


def test_zip_and_folders_read_every_file_inside(ex):
    data = make_zip(
        {
            "notes/a.txt": "alpha line",
            "notes/b.docx": make_docx(),
            "notes/.DS_Store": "x",
            "img/door.png": b"\x89PNG\r\n",
        }
    )
    kind, chunks, warning = ex.extract("notes.zip", data)
    wheres = [c.where for c in chunks]
    assert (
        kind == "zip"
        and any(w.startswith("notes/a.txt") for w in wheres)
        and any(w.startswith("notes/b.docx") for w in wheres)
    )
    assert any("ROOM 204" in c.text for c in chunks)


def test_images_upload_instantly_and_are_looked_at_later(ex):
    seen = []
    eyes = Extractor(
        describe_image=lambda d, n: seen.append(n) or "x", vision_available=lambda: True
    )
    kind, chunks, warning = eyes.extract(
        "door.jpg", b"\xff\xd8\xff\xe0 not really a jpeg"
    )
    assert (
        kind == "image" and seen == [] and warning == ""
    )  # no slow vision call at upload
    assert "looks at it when you ask" in chunks[0].text
    blind = Extractor(describe_image=lambda d, n: "", vision_available=lambda: False)
    kind, chunks, warning = blind.extract("door.jpg", b"\xff\xd8")
    assert "ollama pull" in warning


def test_vision_model_choice():
    assert installed_vision_model(["qwen2.5:3b", "llama3.2:latest"]) == ""
    assert (
        installed_vision_model(["qwen2.5:3b", "moondream:latest", "qwen2.5vl:3b"])
        == "qwen2.5vl:3b"
    )


def test_binary_and_damaged_files_explain_themselves(ex):
    assert (
        "binary file" in ex.extract("app.exe", b"MZ\x90\x00\x03\x00\x00\x00" * 200)[2]
    )
    assert "damaged" in ex.extract("bad.docx", b"not a zip")[2]


# ── retrieval ───────────────────────────────────────────────────────────


def test_small_files_go_whole_big_files_send_the_right_parts(tmp_path, ex):
    store = FileStore(tmp_path, ex)
    small = store.add("offer.docx", make_docx())
    ctx = build_context([small], "what is the stipend")
    assert (
        ctx["full"]
        and "15000 rupees" in ctx["context"]
        and "FILE: offer.docx" in ctx["context"]
    )

    pages = [
        f"Chapter {i} talks about general topic number {i} in great detail."
        for i in range(1, 300)
    ]
    pages[187] = "The secret launch code for project Falcon is 8841-ZETA."
    big = store.add("book.txt", "\n".join(pages).encode())
    ctx = build_context(
        [big], "What is the launch code for project Falcon?", budget_chars=3000
    )
    assert (
        not ctx["full"] and "8841-ZETA" in ctx["context"] and len(ctx["context"]) < 4000
    )
    assert ctx["used"] < ctx["total"]
    summary = build_context([big], "summarize this document", budget_chars=6000)
    # a summary sees the beginning AND the end, not one spot
    assert "Chapter 1 " in summary["context"] and "Chapter 2" in summary["context"]
    assert any(f"Chapter {n} " in summary["context"] for n in range(200, 300))


def test_store_persists_across_restarts(tmp_path, ex):
    f = FileStore(tmp_path, ex).add("bill.pdf", make_pdf(["Total 4250"]))
    again = FileStore(tmp_path, ex).get(f.id)
    assert (
        again is not None
        and "4250" in again.text()
        and again.chunks[0].where == "page 1"
    )
    assert FileStore(tmp_path, ex).get("../../etc/passwd") is None


# ── HTTP routes ─────────────────────────────────────────────────────────


@pytest.fixture
def api(tmp_path, ex):
    from fastapi import FastAPI

    chat_files_router.set_store(FileStore(tmp_path, ex))
    app = FastAPI()
    app.include_router(chat_files_router.router)
    yield TestClient(app)
    chat_files_router.set_store(None)


def test_upload_ask_view_delete(api):
    r = api.post(
        "/v1/chat-files",
        files=[
            (
                "files",
                (
                    "bill.pdf",
                    make_pdf(["Invoice total is 4250 rupees"]),
                    "application/pdf",
                ),
            ),
            ("files", ("a.txt", b"alpha", "text/plain")),
            ("files", ("app.exe", b"MZ\x00\x00" * 500, "application/octet-stream")),
        ],
        data={"paths": ["docs/bill.pdf", "docs/a.txt", "docs/app.exe"]},
    )
    files = r.json()["files"]
    assert [f["name"] for f in files] == ["docs/bill.pdf", "docs/a.txt", "docs/app.exe"]
    assert (
        files[0]["kind"] == "pdf"
        and files[0]["chars"] > 10
        and "binary" in files[2]["warning"]
    )
    ctx = api.post(
        "/v1/chat-files/context",
        json={"ids": [files[0]["id"], "ffffffffffffffff"], "question": "total?"},
    ).json()
    assert (
        "4250 rupees" in ctx["system"]
        and "answer from the file text below" in ctx["system"]
        and ctx["missing"] == ["ffffffffffffffff"]
    )
    assert "4250" in api.get(f"/v1/chat-files/{files[0]['id']}").json()["text"]
    assert api.delete(f"/v1/chat-files/{files[0]['id']}").status_code == 200
    assert api.get(f"/v1/chat-files/{files[0]['id']}").status_code == 404


# ── the fast path ───────────────────────────────────────────────────────


def test_direct_requests_skip_the_slow_agent_and_old_requests_dont(tmp_path):
    from unittest.mock import MagicMock

    from openjarvis.server.app import create_app
    from tests.server.test_routes import _make_engine, _test_config

    agent = MagicMock()
    agent.agent_id = "orchestrator"
    agent._tools = ["web_search", "calculator"]  # a tool agent: the slow path
    app = create_app(_make_engine(), "test-model", agent=agent, config=_test_config())
    client = TestClient(app)
    body = {
        "model": "test-model",
        "messages": [{"role": "user", "content": "hi"}],
        "stream": True,
    }

    fast = client.post("/v1/chat/completions", json={**body, "direct": True})
    text = "".join(
        json.loads(line[6:])["choices"][0]["delta"].get("content") or ""
        for line in fast.text.splitlines()
        if line.startswith("data: {") and '"choices"' in line
    )
    assert "Hello world" in text and not agent.run.called and not agent.stream.called

    client.post("/v1/chat/completions", json=body)  # unchanged: still the agent
    assert agent.run.called or agent.stream.called or agent.method_calls


# ── PDFs whose text layer is unusable (EY_RESUME.pdf, live test 2026-12-15) ──


def test_unreadable_text_is_detected():
    from openjarvis.server.chat_files import unreadable

    assert unreadable("(cid:3)(cid:17)(cid:22)(cid:9)" * 30)
    assert unreadable("   ")
    assert unreadable("•••• ▪▪▪ ◆◆◆ ●●● ■■■ ►►► ✓✓✓ ★★★ ♦♦♦ ○○○ ■■■ ▪▪▪ ◆◆◆")
    assert not unreadable(
        "MAHISHA PERARASU. Python developer. Skills: Python, Java, React, SQL."
    )


def test_pdf_falls_back_to_a_second_reader_then_to_reading_pages_as_images(monkeypatch):
    import openjarvis.server.chat_files as cf

    garbage = [cf.Chunk("(cid:3)(cid:17)(cid:22)" * 40, "page 1")]
    monkeypatch.setattr(cf, "extract_pdf", lambda data: (garbage, ""))
    # 1) the second reader finds real text
    monkeypatch.setattr(
        cf,
        "extract_pdf_pdfium",
        lambda data: [cf.Chunk("Python developer with 3 projects", "page 1")],
    )
    kind, chunks, warning = Extractor(describe_image=fake_eyes).extract(
        "cv.pdf", b"%PDF-1.4"
    )
    assert kind == "pdf" and "Python developer" in chunks[0].text and warning == ""
    # 2) no text anywhere: pages are read as images by the vision model
    monkeypatch.setattr(cf, "extract_pdf_pdfium", lambda data: garbage)
    monkeypatch.setattr(
        cf, "render_pdf_pages", lambda data, max_pages=12: [b"img1", b"img2"]
    )
    seen = []
    kind, chunks, warning = Extractor(
        describe_image=lambda d, n: seen.append(n) or f"Text read from {n}"
    ).extract("cv.pdf", b"%PDF-1.4")
    assert (
        seen == ["cv.pdf page 1", "cv.pdf page 2"]
        and chunks[1].where == "page 2 (read from the page image)"
    )
    assert "read its pages as images" in warning
    # 3) no vision model either: say exactly what to do
    kind, chunks, warning = Extractor(describe_image=lambda d, n: "").extract(
        "cv.pdf", b"%PDF-1.4"
    )
    assert "ollama pull qwen2.5vl:3b" in warning


def test_real_pdf_pages_render_to_images():
    from openjarvis.server.chat_files import extract_pdf_pdfium, render_pdf_pages

    pdf = make_pdf(["Invoice number 7781", "Invoice total is 4250 rupees"])
    images = render_pdf_pages(pdf)
    assert len(images) == 2 and all(
        img[:3] == b"\xff\xd8\xff" for img in images
    )  # JPEGs
    assert "4250" in extract_pdf_pdfium(pdf)[1].text


def test_plain_text_view_shows_what_was_read(api):
    r = api.post(
        "/v1/chat-files",
        files=[("files", ("bill.pdf", make_pdf(["Total 4250"]), "application/pdf"))],
    )
    fid = r.json()["files"][0]["id"]
    text = api.get(f"/v1/chat-files/{fid}/text").text
    assert (
        text.startswith("bill.pdf  (pdf,")
        and "--- page 1 ---" in text
        and "Total 4250" in text
    )


# ── images: every question goes to the vision model with the picture ──────


def _photo():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (2400, 1600), (30, 120, 200)).save(buf, "PNG")
    return buf.getvalue()


def test_questions_about_an_image_are_answered_by_looking_at_it(tmp_path):
    from fastapi import FastAPI

    asked = []

    def vision(img, question):
        asked.append((img[:3], question))
        return "A young man in a blue shirt is smiling at the camera; behind him is a whiteboard."

    store = FileStore(
        tmp_path,
        Extractor(describe_image=lambda d, n: "SUMMARY: a selfie. TEXT: none"),
        ask_image=vision,
    )
    chat_files_router.set_store(store)
    app = FastAPI()
    app.include_router(chat_files_router.router)
    api = TestClient(app)
    fid = api.post(
        "/v1/chat-files",
        files=[("files", ("MY_IMAGE_NEW.jpeg", _photo(), "image/jpeg"))],
    ).json()["files"][0]["id"]
    assert (tmp_path / f"{fid}.jpg").exists()  # a copy is kept for later questions
    ctx = api.post(
        "/v1/chat-files/context",
        json={"ids": [fid], "question": "who is in this image?"},
    ).json()
    assert asked == [
        (b"\xff\xd8\xff", "who is in this image?")
    ]  # the vision model saw the JPEG + question
    assert (
        "young man in a blue shirt" in ctx["system"]
        and "vision model that looked at the picture" in ctx["system"]
    )
    api.delete(f"/v1/chat-files/{fid}")
    assert not (tmp_path / f"{fid}.jpg").exists()
    chat_files_router.set_store(None)


def test_without_a_vision_model_the_answer_says_how_to_get_one(tmp_path):
    store = FileStore(
        tmp_path,
        Extractor(describe_image=lambda d, n: "", vision_available=lambda: False),
        ask_image=lambda img, q: "",
    )
    f = store.add("photo.png", _photo())
    looked = store.look([f], "what is in this image?")
    assert (
        "ollama pull qwen2.5vl:3b" in looked[0].chunks[0].text
        and "image" in f.warning.lower()
    )


def test_image_description_prompt_covers_people_objects_scene_text():
    from openjarvis.server.chat_files import ASK_IMAGE_PROMPT, IMAGE_PROMPT

    for heading in ("## People", "## Objects", "## Scene", "## Text in the image"):
        assert heading in IMAGE_PROMPT
    assert "don't claim to know who a real person is" in ASK_IMAGE_PROMPT
    assert "## headings" in ASK_IMAGE_PROMPT and "**bold**" in ASK_IMAGE_PROMPT


# ── which files a question is about (M: image stuck above the box, 2026-12-15) ──


def _files(tmp_path):
    store = FileStore(
        tmp_path, Extractor(describe_image=fake_eyes, vision_available=lambda: True)
    )
    resume = store.add(
        "EY_RESUME.pdf",
        make_pdf(
            [
                "PERARASU M - Python developer",
                "Projects: Driver Drowsiness Detection, Finance Tracker",
            ]
        ),
    )
    photo = store.add("MY_IMAGE_NEW.jpeg", _photo())
    return store, resume, photo


@pytest.mark.parametrize(
    "question, force, followup, want, look",
    [
        (
            "who is in it?",
            True,
            False,
            {"EY_RESUME.pdf", "MY_IMAGE_NEW.jpeg"},
            True,
        ),  # just attached
        (
            "what is he wearing?",
            False,
            True,
            {"MY_IMAGE_NEW.jpeg"},
            True,
        ),  # short follow-up about the picture: the resume stays out
        ("describe the photo again", False, False, {"MY_IMAGE_NEW.jpeg"}, True),
        ("which projects are in my resume?", False, False, {"EY_RESUME.pdf"}, False),
        (
            "tell me about the drowsiness detection project",
            False,
            False,
            {"EY_RESUME.pdf"},
            False,
        ),  # words from the file
        (
            "explain object oriented programming in java with examples please",
            False,
            False,
            set(),
            False,
        ),  # unrelated
        (
            "explain object oriented programming in java",
            False,
            True,
            set(),
            False,
        ),  # unrelated, even right after
        (
            "is it a real flower?",
            False,
            True,
            {"MY_IMAGE_NEW.jpeg"},
            True,
        ),
        ("what is the capital of france", False, False, set(), False),
    ],
)
def test_pick_files(tmp_path, question, force, followup, want, look):
    from openjarvis.server.chat_files import pick_files

    store, resume, photo = _files(tmp_path)
    picked, looked = pick_files(
        [resume, photo], question, force=force, followup=followup
    )
    assert {f.name for f in picked} == want and looked is look


def test_unrelated_questions_dont_wake_the_vision_model(tmp_path):
    from fastapi import FastAPI

    calls = []
    store = FileStore(
        tmp_path,
        Extractor(describe_image=fake_eyes, vision_available=lambda: True),
        ask_image=lambda img, q: calls.append(q) or "A man in a white shirt.",
    )
    chat_files_router.set_store(store)
    app = FastAPI()
    app.include_router(chat_files_router.router)
    api = TestClient(app)
    fid = api.post(
        "/v1/chat-files", files=[("files", ("me.jpg", _photo(), "image/jpeg"))]
    ).json()["files"][0]["id"]
    first = api.post(
        "/v1/chat-files/context",
        json={"ids": [fid], "question": "who is in it?", "force": True},
    ).json()
    assert first["relevant"] and first["looked"] and "white shirt" in first["system"]
    other = api.post(
        "/v1/chat-files/context",
        json={"ids": [fid], "question": "what is the capital of france"},
    ).json()
    assert (
        not other["relevant"] and other["system"] == "" and calls == ["who is in it?"]
    )
    follow = api.post(
        "/v1/chat-files/context",
        json={"ids": [fid], "question": "what is he holding?", "followup": True},
    ).json()
    assert follow["looked"] and calls == ["who is in it?", "what is he holding?"]
    chat_files_router.set_store(None)


# ── fast image answers + answer style (2026-12-15) ──


def _image_bytes():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 30, 30)).save(buf, "PNG")
    return buf.getvalue()


def _image_store(tmp_path, describe, ask):
    from openjarvis.server.chat_files import Extractor, FileStore

    ex = Extractor(describe_image=describe, vision_available=lambda: True)

    def cloud(model, data, prompt):  # a cloud vision model: describes at upload
        if prompt.startswith("Question about this image"):
            return ask(data, prompt)
        return describe(data, "")

    return FileStore(
        tmp_path, extractor=ex, ask_image=ask, background=False,
        cloud_image=cloud, vision_models=lambda private: ["local"] if private else ["gemini-test", "local"],
    )


def test_image_is_described_right_after_upload_and_reused(tmp_path):
    calls = {"describe": 0, "ask": 0}

    def describe(data, name):
        calls["describe"] += 1
        return "## People\n- **a man** in a blue shirt"

    def ask(data, q):
        calls["ask"] += 1
        return "He is wearing a **blue shirt**."

    store = _image_store(tmp_path, describe, ask)
    f = store.add("me.png", _image_bytes())
    assert calls["describe"] == 1
    again = store.get(f.id)
    assert "blue shirt" in again.description and "blue shirt" in again.chunks[0].text

    # general question: description reused, no new vision call
    out = store.look([again], "describe the image")
    assert calls["ask"] == 0 and "a man" in out[0].chunks[0].text
    out = store.look([again], "explain me about the above image")
    assert calls["ask"] == 0
    # specific question: asks the vision model
    out = store.look([store.get(f.id)], "what colour is his shirt?")
    assert calls["ask"] == 1 and "blue shirt" in out[0].chunks[0].text


@pytest.mark.parametrize(
    "q,general",
    [
        ("describe the image", True),
        ("what is in this photo?", True),
        ("Explain about the above image", True),
        ("can you describe the picture in detail", True),
        ("what do you see", True),
        ("explain clearly what is in the image", True),
        ("give me a clear overview of the image", True),
        ("what is he wearing?", False),
        ("how many people are in the image?", False),
        ("read the text in the screenshot", False),
    ],
)
def test_general_image_question(q, general):
    from openjarvis.server.chat_files import _GENERAL_IMAGE_Q

    assert bool(_GENERAL_IMAGE_Q.search(q)) is general


def test_context_returns_vision_answer_for_image_only(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server.chat_files_router import router, set_store

    store = _image_store(tmp_path, lambda d, n: "## Objects\n- a red square", lambda d, q: "It is **red**.")
    set_store(store)
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    fid = c.post("/v1/chat-files", files={"files": ("sq.png", _image_bytes(), "image/png")}).json()["files"][0]["id"]
    r = c.post("/v1/chat-files/context", json={"ids": [fid], "question": "what colour is the square in the image?", "force": True}).json()
    assert r["looked"] and r["answer"] == "It is **red**."
    r = c.post("/v1/chat-files/context", json={"ids": [fid], "question": "describe the image", "force": True}).json()
    assert "a red square" in r["answer"]
    r = c.post("/v1/chat-files/context", json={"ids": [fid], "question": "explain recursion in python"}).json()
    assert r["answer"] == "" and not r["looked"]


def test_direct_answers_get_style_but_identity_is_kept():
    from openjarvis.core.types import Message, Role
    from openjarvis.server.routes import ANSWER_STYLE, _with_answer_style

    out = _with_answer_style([Message(role=Role.SYSTEM, content="You are OpenJarvis."), Message(role=Role.USER, content="hi")])
    assert out[0].content.startswith("You are OpenJarvis.") and ANSWER_STYLE in out[0].content
    assert len(out) == 2
    out = _with_answer_style([Message(role=Role.USER, content="hi")])
    assert out[0].role == Role.SYSTEM and ANSWER_STYLE in out[0].content and "You are Jarvis" in out[0].content


# ── speed: one look per question, cloud vision, local backup (2026-12-15) ──


def _two_pictures(tmp_path, ask, cloud=None, colours=((200, 30, 30), (200, 30, 30))):
    from PIL import Image

    from openjarvis.server.chat_files import Extractor, FileStore

    ex = Extractor(describe_image=lambda d, n: "", vision_available=lambda: True)
    store = FileStore(tmp_path, extractor=ex, ask_image=ask, background=False, cloud_image=cloud)
    out = []
    for i, c in enumerate(colours):
        buf = io.BytesIO()
        Image.new("RGB", (40, 30), c).save(buf, "PNG")
        f = store.add(f"pic{i}.png", buf.getvalue())
        f.created += i  # second one is newer
        out.append(f)
    return store, out


def test_same_picture_twice_is_looked_at_once(tmp_path):
    from openjarvis.server.chat_files import latest_images_only

    store, (a, b) = _two_pictures(tmp_path, lambda d, q: "x")
    kept = latest_images_only([a, b], "explain what is in the image", store.image)
    assert [f.id for f in kept] == [b.id]
    # "both" doesn't bring back an identical copy
    assert len(latest_images_only([a, b], "compare both images", store.image)) == 1


def test_several_pictures_newest_unless_asked(tmp_path):
    from openjarvis.server.chat_files import latest_images_only

    store, (a, b) = _two_pictures(tmp_path, lambda d, q: "x", colours=((200, 30, 30), (30, 30, 200)))
    assert [f.id for f in latest_images_only([a, b], "what colour is it?", store.image)] == [b.id]
    assert len(latest_images_only([a, b], "compare both images", store.image)) == 2
    assert [f.id for f in latest_images_only([a, b], "what is in pic0.png?", store.image)] == [a.id]


def test_gemini_model_looks_at_picture_and_local_is_backup(tmp_path):
    calls = []

    def local(d, q):
        calls.append("local")
        return "local answer"

    def cloud_ok(model, d, prompt):
        calls.append(model)
        return "gemini answer"

    store, (a, _) = _two_pictures(tmp_path, local, cloud_ok)
    out = store.look([a], "what colour is it?", cloud_model="gemini-3.8-flash")
    assert out[0].chunks[0].text == "gemini answer" and calls == ["gemini-3.8-flash"]

    def cloud_down(model, d, prompt):
        raise RuntimeError("429 quota")

    store.cloud_image = cloud_down
    calls.clear()
    out = store.look([a], "what colour is it?", cloud_model="gemini-3.8-flash")
    assert out[0].chunks[0].text == "local answer" and calls == ["local"]
    # local chat model chosen: pictures stay on this computer
    calls.clear()
    store.cloud_image = cloud_ok
    store.look([a], "what colour is it?", cloud_model="qwen2.5:3b")
    assert calls == ["local"]


def test_local_vision_never_describes_at_upload(tmp_path):
    """Only a cloud vision model describes at upload: the local one would fight
    the local chat model for the small GPU (the 3876 s answer in the log)."""
    from openjarvis.server.chat_files import Extractor, FileStore

    described = []
    ex = Extractor(describe_image=lambda d, n: described.append(n) or "desc", vision_available=lambda: True)
    store = FileStore(tmp_path, extractor=ex, background=False, vision_models=lambda private: ["local"])
    store.add("a.png", _image_bytes(), describe=False)
    store.add("b.png", _image_bytes())
    assert described == []


def test_gemini_image_request_and_answer(monkeypatch):
    import httpx

    from openjarvis.server import chat_files, cloud_router

    sent = {}

    class Resp:
        status_code = 200
        text = "{}"

        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True}, {"text": "## Objects\n- a cup"}]}}]}

    def fake_post(url, json, headers, timeout):
        sent.update(url=url, body=json, headers=headers)
        return Resp()

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(cloud_router, "_load_keys", lambda: {"GEMINI_API_KEY": "k-test"})
    cloud_router._thinking_ok.clear()
    out = chat_files.gemini_image("gemini-3.8-flash", b"jpegbytes", "what is it?")
    assert out == "## Objects\n- a cup"
    assert sent["body"]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}
    assert sent["url"].endswith("/models/gemini-3.8-flash:generateContent")
    assert sent["headers"] == {"x-goog-api-key": "k-test"} and "k-test" not in sent["url"]
    parts = sent["body"]["contents"][0]["parts"]
    assert parts[0]["inline_data"]["mime_type"] == "image/jpeg" and parts[1]["text"] == "what is it?"

    monkeypatch.setattr(cloud_router, "_load_keys", lambda: {})
    with pytest.raises(RuntimeError):
        chat_files.gemini_image("gemini-3.8-flash", b"x", "q")


# ── image backup chain + Private mode ──


def _chain_store(tmp_path, order, calls, fail=()):
    from openjarvis.server.chat_files import Extractor, FileStore

    def local_ask(d, q):
        calls.append("local")
        return "LOCAL: a red square"

    def gem(model, d, prompt):
        calls.append(model)
        if model in fail:
            raise RuntimeError("429 RESOURCE_EXHAUSTED quota")
        return "GEMINI: a red square"

    def nim(model, d, prompt):
        calls.append(model)
        if model in fail:
            raise RuntimeError("503 Service Unavailable")
        return "NVIDIA: a red square"

    ex = Extractor(describe_image=lambda d, n: calls.append("local-describe") or "LOCAL DESC", vision_available=lambda: True)
    return FileStore(
        tmp_path, extractor=ex, ask_image=local_ask, background=False,
        cloud_image=gem, nim_image=nim,
        vision_models=lambda private: ["local"] if private else list(order),
    )


@pytest.fixture
def _cool():
    from openjarvis.server import fallback as fb

    fb.COOLDOWN.until.clear()
    yield
    fb.COOLDOWN.until.clear()


def test_image_chain_falls_through_gemini_nvidia_local(tmp_path, _cool):
    calls = []
    order = ["gemini-flash-latest", "nvidia/nemotron-3.5-super-vl-120b-a12b", "local"]
    store = _chain_store(tmp_path, order, calls, fail={"gemini-flash-latest"})
    f = store.add("sq.png", _image_bytes())
    # upload: Gemini failed, NVIDIA described it
    assert calls == ["gemini-flash-latest", "nvidia/nemotron-3.5-super-vl-120b-a12b"]
    assert store.get(f.id).description.startswith("NVIDIA")
    calls.clear()
    out = store.look([store.get(f.id)], "what colour is the square?")
    assert out[0].chunks[0].text.startswith("NVIDIA")
    assert "(by nvidia/nemotron-3.5-super-vl-120b-a12b)" in out[0].chunks[0].where


def test_private_mode_keeps_pictures_local(tmp_path, _cool):
    calls = []
    store = _chain_store(tmp_path, ["gemini-flash-latest", "local"], calls)
    f = store.add("sq.png", _image_bytes(), private=True)
    assert calls == []  # nothing leaves the computer, and no GPU fight at upload
    calls.clear()
    store.look([store.get(f.id)], "what colour is the square?", private=True)
    assert calls == ["local"]


def test_all_vision_models_down_says_so(tmp_path, _cool):
    calls = []
    store = _chain_store(tmp_path, ["gemini-flash-latest", "local"], calls, fail={"gemini-flash-latest"})
    store.ask_image = lambda d, q: (_ for _ in ()).throw(ConnectionError("connection refused"))
    f = store.add("sq.png", _image_bytes(), describe=False)
    out = store.look([f], "what colour is it?")
    assert out[0].chunks[0].where == "note" and "No vision model could look" in out[0].chunks[0].text


def test_context_reports_who_answered(tmp_path, _cool):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server.chat_files_router import router, set_store

    calls = []
    set_store(_chain_store(tmp_path, ["gemini-flash-latest", "local"], calls))
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    fid = c.post("/v1/chat-files", files={"files": ("sq.png", _image_bytes(), "image/png")}).json()["files"][0]["id"]
    r = c.post("/v1/chat-files/context", json={"ids": [fid], "question": "what colour is it in the image?", "force": True}).json()
    assert r["answer"].startswith("GEMINI") and r["answered_by"] == "gemini-flash-latest"
    r = c.post("/v1/chat-files/context", json={"ids": [fid], "question": "what colour is it in the image?", "force": True, "private": True}).json()
    assert r["answer"].startswith("LOCAL")


def test_nim_image_request(monkeypatch):
    import httpx

    from openjarvis.server import chat_files

    sent = {}

    class Resp:
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"message": {"content": "## Objects\n- a cup"}}]}

    def fake_post(url, json, headers, timeout):
        sent.update(url=url, body=json, headers=headers)
        return Resp()

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("NIM_API_KEY", "nvapi-test")
    monkeypatch.delenv("NIM_HOST", raising=False)
    out = chat_files.nim_image("nvidia/nemotron-3.5-super-vl-120b-a12b", _image_bytes(), "what is it?")
    assert out == "## Objects\n- a cup"
    assert sent["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer nvapi-test"
    parts = sent["body"]["messages"][0]["content"]
    assert parts[0]["text"] == "what is it?" and parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_summary_instruction():
    from openjarvis.server.chat_files import SYSTEM_TEMPLATE

    assert "write it yourself from the file text" in SYSTEM_TEMPLATE


# ── cases from the user's log (2026-12-15) ──


def _resume_and_images(tmp_path):
    from openjarvis.server.chat_files import ChatFile, Chunk

    resume = ChatFile(id="r1", name="FINAL_RESUME.pdf", kind="pdf", size=1, chars=1, created=1.0,
                      chunks=[Chunk("Perarasu M. Skills: Java, Python, object-oriented programming. Project: NextGen Drive Monitor drowsiness detection. Total CGPA 8.19", "page 1")])
    old = ChatFile(id="i1", name="IMAGE.png", kind="image", size=1, chars=1, created=2.0, chunks=[Chunk("a portrait", "image")])
    new = ChatFile(id="i2", name="pasted-image-1.png", kind="image", size=1, chars=1, created=3.0, chunks=[Chunk("a screenshot", "image")])
    return resume, old, new


def test_general_question_does_not_drag_in_the_resume(tmp_path):
    from openjarvis.server.chat_files import pick_files

    resume, _, _ = _resume_and_images(tmp_path)
    for q in ("explain object oriented programming in Java in detail", "explain me each pillars clearly", "what is recursion?"):
        assert pick_files([resume], q, followup=True)[0] == [], q
    for q in ("what projects are in it?", "what is my CGPA in the resume?", "tell me about the drowsiness detection project"):
        assert pick_files([resume], q, followup=True)[0] == [resume], q


def test_new_picture_is_the_one_read_and_resume_stays_out(tmp_path):
    from openjarvis.server.chat_files import latest_images_only, pick_files

    resume, old, new = _resume_and_images(tmp_path)
    picked, look = pick_files([resume, old, new], "read the text in the screenshot", force=True, new_ids=["i2"])
    assert look and resume not in picked
    kept = latest_images_only(picked, "read the text in the screenshot", lambda i: i.encode(), ["i2"])
    assert [f.id for f in kept] == ["i2"]
    # asking about the resume together with a picture still includes it
    picked, _ = pick_files([resume, old, new], "compare the image with my resume", new_ids=["i2"])
    assert resume in picked


def test_he_question_uses_the_picture_with_a_person_and_no_resume(tmp_path):
    from openjarvis.server.chat_files import latest_images_only, pick_files

    resume, old, new = _resume_and_images(tmp_path)
    old.description = "## People\n- a young man in a black suit"
    new.description = "## Text in the image\nLTM offer: Graduate Engineer Trainee"
    picked, look = pick_files([resume, old, new], "what is he wearing?", followup=True)
    assert look and resume not in picked
    kept = latest_images_only(picked, "what is he wearing?", lambda i: i.encode())
    assert [f.id for f in kept] == ["i1"]
    # a plain question about the screenshot still uses the newest picture
    kept = latest_images_only(picked, "read the text in the image", lambda i: i.encode())
    assert [f.id for f in kept] == ["i2"]


def test_new_general_questions_after_a_pdf_do_not_use_it(tmp_path):
    """From the log: "explain linked list" got "the resume has no information
    about linked lists" ("linked" matched "LinkedIn"), and "explain each line
    of the code" got "the PDFs contain no code" ("code" counted as a file word)."""
    from openjarvis.server.chat_files import ChatFile, Chunk, pick_files

    resume = ChatFile(id="r", name="Intern_Resume.pdf", kind="pdf", size=1, chars=1, created=1.0, chunks=[Chunk(
        "Perarasu M | LinkedIn | GitHub. Projects: NeuroDrive-AI driver fatigue monitoring with OpenCV, "
        "PERCLOS scoring and yawn detection. NEXORA Finance MERN app listed on Vercel. Skills: Java, Python, DSA.", "page 1")])
    certs = ChatFile(id="c", name="MY_CERTIFICATES.pdf", kind="pdf", size=1, chars=1, created=1.0, chunks=[Chunk(
        "NPTEL Mobile Virtual Reality. Oracle Data Science Professional. Introduction to Java certificate.", "page 1")])
    files = [resume, certs]
    for q in ("explain linked list", "explain each line of the code with clear explanation and with a dry run",
              "give me java code for a dynamic programming problem", "make a table comparing arrays and lists",
              "no, i am asking normally what is linked list", "what is recursion?"):
        assert pick_files(files, q, followup=True)[0] == [], q
    for q, want in (("what projects are in it?", [resume, certs]), ("what are the certificates in the pdf", [certs]),
                    ("explain the PERCLOS scoring and yawn detection", [resume]), ("what is on page 2", [resume, certs])):
        assert pick_files(files, q, followup=True)[0] == want, q


def test_picture_chosen_by_content_and_by_order():
    """From the log: "the screenshot of nexus AI" described the newer Naruto
    screenshot, and "the first image i gave you" re-described both."""
    from openjarvis.server.chat_files import ChatFile, Chunk, latest_images_only

    nexus = ChatFile(id="n", name="extraction-studio.png.png", kind="image", size=1, chars=1, created=1.0, chunks=[Chunk("x", "image")])
    nexus.description = "Screenshot of NEXUS AI Extraction Studio: Turn every document into a verified spreadsheet."
    naruto = ChatFile(id="h", name="Screenshot 2026-04-03 221748.png", kind="image", size=1, chars=1, created=2.0, chunks=[Chunk("x", "image")])
    naruto.description = "A young man with a hand-tracking overlay and lightning effect. Browser tab: Naruto vs Sasuke."
    files = [nexus, naruto]

    def pick(q):
        return [f.id for f in latest_images_only(files, q, lambda i: i.encode())]

    assert pick("can you tell about the screenshot of nexus AI application detailedly") == ["n"]
    assert pick("no, i am asking about the first image i have gave you") == ["n"]
    assert pick("explain the second image") == ["h"]
    assert pick("what about the previous screenshot") == ["n"]
    assert pick("describe the image") == ["h"]  # newest by default
    assert pick("what is in the naruto one") == ["h"]
    assert sorted(pick("compare both images")) == ["h", "n"]
