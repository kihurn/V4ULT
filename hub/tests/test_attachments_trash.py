import os
import time

import pytest
from test_dashboard_api import AUTH, Env

from v4ult_hub import cleanup
from v4ult_hub.attachments import MAX_BYTES

PNG = b"\x89PNG\r\n\x1a\n" + b"pixels"
JPG = b"\xff\xd8\xff" + b"pixels"
GIF = b"GIF89a" + b"pixels"
WEBP = b"RIFF\x00\x00\x00\x00WEBPpixels"
UP = "/app/v1/attachments"
MB = 1024 * 1024


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture
def web(env):
    return env.client(AUTH)


def upload(web, data=PNG, folder="Notes", name="photo.png"):
    return web.post(UP, params={"folder": folder, "name": name}, content=data)


def put_file(env, rel, data):
    path = env.vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def files(env):
    return sorted(p.relative_to(env.vault).as_posix() for p in env.vault.rglob("*") if p.is_file())


# -- upload


@pytest.mark.parametrize(
    "data, name, saved",
    [
        (PNG, "photo.png", "photo.png"),
        (JPG, "photo.png", "photo.jpg"),
        (GIF, "anim", "anim.gif"),
        (WEBP, "IMG 10.30.00.HEIC", "IMG 10.30.00.webp"),
        (PNG, "../../x/y.png", "-..-x-y.png"),
        (PNG, "con.png", "con_.png"),
        (PNG, "", "image.png"),
    ],
)
def test_upload_names_the_file_by_its_bytes(env, web, data, name, saved):
    r = upload(web, data, name=name)
    assert (r.status_code, r.json()) == (201, {"path": f"Notes/Attachments/{saved}"})
    assert (env.vault / "Notes/Attachments" / saved).read_bytes() == data


def test_upload_never_overwrites_even_in_another_case(env, web):
    upload(web)
    assert upload(web, PNG + b"2", name="Photo.png").json()["path"].endswith("/Photo 2.png")
    assert upload(web, PNG + b"3").json()["path"].endswith("/photo 3.png")
    assert (env.vault / "Notes/Attachments/photo.png").read_bytes() == PNG
    assert not [f for f in files(env) if f.endswith(".tmp")]


def test_upload_to_the_vault_root_and_an_existing_attachments_folder(env, web):
    assert upload(web, folder="").json() == {"path": "Attachments/photo.png"}
    bare = web.post(UP, params={"name": "b.png"}, content=PNG)  # no folder at all
    assert bare.json() == {"path": "Attachments/b.png"}
    body = {"text": "root", "base_version": None}  # the root takes notes, so images too
    assert web.put("/app/v1/documents/root.md", json=body).status_code == 201
    (env.vault / "Work/attachments").mkdir(parents=True)
    assert upload(web, folder="Work").json() == {"path": "Work/attachments/photo.png"}


@pytest.mark.parametrize(
    "folder",
    ["Assistant", "People/x", ".trash", "Notes/.hidden", "../out", "/abs", "CON", "a./b"],
)
def test_upload_refuses_folders_the_user_may_not_write_to(env, web, folder):
    before = files(env)
    assert upload(web, folder=folder).status_code == 403
    assert files(env) == before and not (env.vault.parent / "out").exists()


@pytest.mark.parametrize("data", [b"", b"<svg/>", b"<html>", b"RIFF\x00\x00\x00\x00WAVE"])
def test_upload_refuses_what_is_no_image(env, web, data):
    assert upload(web, data).status_code == 415
    assert not (env.vault / "Notes/Attachments").exists()


def test_upload_limit(env, web):
    whole = PNG + bytes(MAX_BYTES - len(PNG))
    assert upload(web, whole).status_code == 201
    assert upload(web, whole + b"x").status_code == 413

    def chunked():  # no Content-Length
        yield PNG
        for _ in range(16):
            yield bytes(MB)

    r = upload(web, chunked(), name="big.png")
    assert r.status_code == 413
    assert files(env).count("Notes/Attachments/big.png") == 0


def test_only_uploads_may_exceed_the_note_limit(web):
    assert upload(web, PNG + bytes(6 * MB)).status_code == 201
    body = {"text": "x" * (6 * MB), "base_version": None}
    assert web.put("/app/v1/documents/Notes/x.md", json=body).status_code == 413
    assert web.post("/app/v1/trash/restore", content=bytes(6 * MB)).status_code == 413


def test_upload_needs_the_owner(env):
    assert upload(env.client()).status_code == 403


# -- read


def test_read_serves_the_type_of_the_bytes(env, tmp_path):
    put_file(env, "Notes/Attachments/a b.png", JPG)
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("shell")
    web = env.client(AUTH, static=site)  # the routes must win over the app's screens
    r = web.get(f"{UP}/Notes/Attachments/a%20b.png")
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, JPG, "image/jpeg")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "private, max-age=3600"
    assert web.get(f"{UP}/Notes/none.png").status_code == 404
    assert web.get("/app/v1/trash").json() == []
    assert upload(web).status_code == 201


@pytest.mark.parametrize("rel", ["a.svg", "a.html", "a.png", "a.md"])
def test_read_serves_images_only(env, web, rel):
    put_file(env, rel, b"<svg onload=x>")
    assert web.get(f"{UP}/{rel}").status_code == 404


@pytest.mark.parametrize(
    "path", [".trash/x.png", "Notes/.x.png", "%2e%2e/secret.png", "%2Fetc/x.png", "C:/x.png"]
)
def test_read_refuses_hidden_and_outside_paths(env, web, path):
    put_file(env, ".trash/x.png", PNG)
    put_file(env, "Notes/.x.png", PNG)
    (env.vault.parent / "secret.png").write_bytes(PNG)
    assert web.get(f"{UP}/{path}").status_code == 403


def test_read_refuses_a_link_out_of_the_vault(env, web):
    (env.vault.parent / "secret.png").write_bytes(PNG)
    try:
        os.symlink(env.vault.parent / "secret.png", env.vault / "link.png")
    except OSError:
        pytest.skip("cannot make symlinks here")
    assert web.get(f"{UP}/link.png").status_code == 403


def test_a_vault_with_images_still_lists_and_indexes(env, web):
    put_file(env, "Notes/n.md", b"see ![a](Attachments/photo.png)\n")
    upload(web)
    env.core.indexer.sync()
    listed = [d["path"] for d in web.get("/app/v1/documents").json()]
    assert "Notes/n.md" in listed and not [p for p in listed if not p.endswith(".md")]
    notes, _ = cleanup.scan(env.vault)
    assert "Notes/n.md" in notes


# -- trash


def delete(env, web, rel):
    env.now = time.time()
    version = web.get(f"/app/v1/documents/{rel}").json()["version"]
    r = web.post(f"/app/v1/documents/{rel}/delete", json={"base_version": version})
    assert r.status_code == 200


def trashed(web):
    return web.get("/app/v1/trash").json()


def restore(web, entry_id):
    return web.post("/app/v1/trash/restore", json={"id": entry_id})


def test_delete_then_restore_keeps_every_byte(env, web):
    data = "\ufeff# Zebra\r\nstripes  ".encode()
    put_file(env, "Notes/Sub/x.md", data)
    env.core.indexer.sync()
    delete(env, web, "Notes/Sub/x.md")
    [entry] = trashed(web)
    assert (entry["path"], entry["title"]) == ("Notes/Sub/x.md", "x")
    assert entry["deleted_at"][:4].isdigit() and "+" in entry["deleted_at"]
    r = restore(web, entry["id"])
    assert (r.status_code, r.json()) == (200, {"path": "Notes/Sub/x.md"})
    assert (env.vault / "Notes/Sub/x.md").read_bytes() == data
    assert trashed(web) == []
    assert "Notes/Sub/x.md" in env.core.store.note_mtimes()
    log = (env.vault / "Assistant/Changelog.md").read_text("utf-8")
    assert "restore Notes/Sub/x.md: from .trash/Notes/Sub/x.md (source: dashboard)" in log
    assert restore(web, entry["id"]).status_code == 404


def test_clashing_deletes_restore_beside_each_other(env, web):
    for text in (b"one", b"two", b"three"):
        put_file(env, "Notes/x.md", text)
        delete(env, web, "Notes/x.md")
    entries = trashed(web)
    assert [e["path"] for e in entries] == ["Notes/x.md"] * 3
    paths = [restore(web, e["id"]).json()["path"] for e in entries]
    assert paths == ["Notes/x.md", "Notes/x (restored).md", "Notes/x (restored 2).md"]
    kept = {(env.vault / p).read_bytes() for p in paths}
    assert kept == {b"one", b"two", b"three"}


def test_obsidian_files_list_and_a_dated_name_stays(env, web):
    put_file(env, ".trash/Flat.md", b"f")
    put_file(env, ".trash/Call 20200101-120000.md", b"d")  # written after the date it names
    put_file(env, ".trash/image.png", PNG)
    put_file(env, ".trash/.hidden/x.md", b"h")
    assert sorted(e["path"] for e in trashed(web)) == ["Call 20200101-120000.md", "Flat.md"]


def test_a_folder_renamed_in_case_is_reused(env, web):
    put_file(env, ".trash/work/x.md", b"x")
    (env.vault / "Work").mkdir()
    assert restore(web, trashed(web)[0]["id"]).json() == {"path": "Work/x.md"}


@pytest.mark.parametrize("entry_id", ["nope", "../README.md", ".trash/x.md", ""])
def test_a_forged_id_reaches_nothing(env, web, entry_id):
    put_file(env, ".trash/x.md", b"x")
    assert restore(web, entry_id).status_code == 404
    assert (env.vault / ".trash/x.md").exists()


def test_restore_into_a_protected_folder_is_refused(env, web):
    put_file(env, ".trash/Assistant/x.md", b"x")
    assert restore(web, trashed(web)[0]["id"]).status_code == 403
    assert (env.vault / ".trash/Assistant/x.md").read_bytes() == b"x"
