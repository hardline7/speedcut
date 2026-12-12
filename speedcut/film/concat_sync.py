"""Portable Concat edits. A save never modifies the source version or the render PC's working copy."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re

from speedcut.project import ProjectError, atomic_text, data_hash, json_text

KEY = re.compile("[a-f0-9]{64}")
VERSION = re.compile("[a-f0-9]{32}")


def folder(project, version, editor):
    if not VERSION.fullmatch(version) or not KEY.fullmatch(editor):
        raise ProjectError("편집본 주소가 잘못됐습니다.")
    return project.work / "concat" / version / "local" / editor


def latest(root):
    path = root / "latest.json"
    if not path.is_file():
        return None
    row = json.loads(path.read_text())
    receipt = root / "received"
    row["received"] = receipt.is_file() and receipt.read_text() == row["revision"]
    return row


def check(doc, original):
    # A desktop bearer may edit tracks, but may never name an arbitrary file on the worker.
    if (not isinstance(doc, dict) or doc.get("concat-project") != 1 or not doc.get("items")
            or not all(isinstance(doc.get(k), dict) for k in ("items", "lanes", "media", "sequences"))
            or not isinstance(doc.get("fonts", []), list)):
        raise ProjectError("Concat 편집 문서를 확인해 주세요.")
    for files, originals in ((doc["media"].values(), original["media"].values()),
                             (doc.get("fonts", []), original.get("fonts", []))):
        allowed = {f["path"] for f in originals}
        for row in files:
            name = row.get("path") if isinstance(row, dict) else None
            if not isinstance(name, str) or not re.fullmatch(r"assets/[A-Za-z0-9_-]+\.[a-zA-Z0-9]+", name) or name not in allowed:
                raise ProjectError("원본에 없는 미디어나 글꼴은 동기화할 수 없습니다.")


def save(root, doc, previous):
    original = json.loads((root.parents[1] / "project/project.concat").read_text())
    check(doc, original)
    last = latest(root)
    revision = data_hash(doc)
    if last and last["revision"] == revision:
        return last
    if (last or {}).get("revision") != previous:
        raise ProjectError("다른 편집본이 먼저 저장되었습니다. 다시 열어 주세요.")
    if not last and data_hash(original) == revision:
        return None
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    row = {"revision": revision, "saved": datetime.now(timezone.utc).isoformat()}
    atomic_text(root / (revision + ".json"), json_text(doc))
    atomic_text(root / "latest.json", json_text(row))
    return row


def read(root, revision):
    if not KEY.fullmatch(revision):
        raise ProjectError("잘못된 편집본입니다.")
    path = root / (revision + ".json")
    if not path.is_file():
        raise ProjectError("저장한 편집본을 찾지 못했습니다.")
    doc = json.loads(path.read_text())
    if data_hash(doc) != revision:
        raise ProjectError("편집본이 변경되었습니다.")
    return doc


def stage(project, version, editor, revision, staging, *, cached=False):
    import shutil
    from uuid import uuid4

    root = folder(project, version, editor)
    source = root.parents[1]
    doc = read(root, revision)
    check(doc, json.loads((source / "project/project.concat").read_text()))
    # The existing worker reuses an editable directory by base. Always issue a fresh
    # one so that even a repeat render cannot accidentally use edits made on that PC.
    base = data_hash([version, revision, uuid4().hex])
    info = {"base": base, "local_revision": revision}
    target = staging / "project"
    if cached:
        target.mkdir()
        info["cached_version"] = version
    else:
        shutil.copytree(source / "project", target)
    atomic_text(target / "project.concat", json_text(doc))
    shutil.copyfile(source / "roles.json", staging / "roles.json")
    atomic_text(staging / "native.json", json_text(info))
    return base


def receive(client, job, cache: Path):
    """Called by the idle render worker. Cache the large archive only once per version."""
    from tempfile import TemporaryDirectory
    from zipfile import ZipFile

    ticket, version, revision = job["ticket"], job["version"], job["revision"]
    if not KEY.fullmatch(ticket) or not VERSION.fullmatch(version) or not KEY.fullmatch(revision):
        raise ProjectError("동기화 요청이 잘못됐습니다.")
    endpoint = f"/api/worker/concat-sync/{ticket}/{revision}"
    root = cache / version
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    archive = root / "edit.zip"
    with TemporaryDirectory(dir=root) as tmp:
        temp = Path(tmp)
        if not archive.is_file():
            client.download(endpoint + "/edit.zip", temp / "edit.zip")
            with ZipFile(temp / "edit.zip") as bundle:
                if bundle.testzip():
                    raise ProjectError("미디어를 내려받지 못했습니다.")
            (temp / "edit.zip").replace(archive)
        client.download(endpoint + "/project.concat", temp / "project.concat")
        doc = json.loads((temp / "project.concat").read_text(encoding="utf-8"))
        if data_hash(doc) != revision:
            raise ProjectError("받은 편집본의 버전이 다릅니다.")
        with ZipFile(archive) as bundle:
            check(doc, json.loads(bundle.read("project.concat")))
        (temp / "project.concat").replace(root / (ticket + ".concat"))
    client.json("POST", endpoint, {})


def hydrate(inbox: Path, cache: Path):
    """Populate a new render directory using cached media and the exact edit requested."""
    from zipfile import ZipFile
    import shutil

    info = json.loads((inbox / "native.json").read_text(encoding="utf-8"))
    version = info.get("cached_version")
    if not version:
        return
    if not VERSION.fullmatch(version):
        raise ProjectError("원본 버전이 잘못됐습니다.")
    target = inbox / "project"
    doc = json.loads((target / "project.concat").read_text(encoding="utf-8"))
    if data_hash(doc) != info["local_revision"]:
        raise ProjectError("렌더 요청과 편집본이 다릅니다.")
    with ZipFile(cache / version / "edit.zip") as archive:
        check(doc, json.loads(archive.read("project.concat")))
        (target / "assets").mkdir()
        names = {row["path"] for row in (*doc["media"].values(), *doc.get("fonts", []))}
        for name in {"concat.json", *names}:
            with archive.open(name) as source, (target / name).open("xb") as dest:
                shutil.copyfileobj(source, dest)
