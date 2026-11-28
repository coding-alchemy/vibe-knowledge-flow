import json
import os
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from shutil import copyfile
from threading import Event
from urllib.parse import urlsplit

from factories import FIXTURES
from vkf.build.models import BuildOptions, asset_ref, canonical_json, model_bytes
from vkf.build.run import execute_frozen_runtime, run_build
from vkf.cli import main
from vkf.model.common import FrameRange
from vkf.project.edit import read_draft
from vkf.web.server import start_preview


def request(server, path, method="GET", body=None, headers=None):
    origin = urlsplit(server.url)
    connection = HTTPConnection(origin.hostname, origin.port, timeout=10)
    try:
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        return response.status, dict(response.headers), response.read()
    finally:
        connection.close()


def test_build_does_not_block_reads(project, monkeypatch, tmp_path, capsys):
    root = FIXTURES.parents[2]
    for path in (project / "assets/fonts").iterdir():
        copyfile(root / "assets/fonts" / path.name, path)
    build = run_build(project, BuildOptions(range=FrameRange(start_frame=8, end_frame=11)))
    path = "/api/build/" + build.build_id
    started, release = Event(), Event()

    def slow_build(*args, **kwargs):
        started.set()
        assert release.wait(timeout=10)
        return execute_frozen_runtime(*args, **kwargs)

    monkeypatch.setattr("vkf.build.run.execute_frozen_runtime", slow_build)
    server = start_preview(project)
    try:
        status, _, state = request(server, "/api/state")
        assert status == 200
        state = json.loads(state)
        assert state["input"]["value"]["revisionId"] == build.revision_id
        assert state["capabilities"] == {
            "speechSynthesis": True, "recordedNarration": True,
            "backgroundMusic": True, "soundEffects": False,
        }
        headers = {"Origin": server.url.rstrip("/"), "X-VKF-Token": state["token"], "Content-Type": "application/json"}
        with ThreadPoolExecutor(max_workers=3) as executor:
            options = b'{"draft":true,"range":{"startFrame":8,"endFrame":11}}'
            pending = executor.submit(request, server, "/api/build", "POST", options, headers)
            try:
                assert started.wait(5)
                assert request(server, "/api/build", "POST", options, headers)[0] == 409
                assert request(server, "/api/state")[0] == 200
                status, frame_headers, png = request(server, path + "/frame/8")
                assert status == 200 and frame_headers["X-VKF-Revision"] == build.revision_id
                assert sha256(png).hexdigest() == build.stages["frames"].output_refs[1].sha256
                draft = read_draft(project)
                variants = [
                    json.dumps({"expectedDraftHash": draft.sha256,
                                "film": draft.film.model_dump(by_alias=True) | {"projectId": name}})
                    for name in ("first", "second")
                ]
                saves = [executor.submit(request, server, "/api/draft", "POST", data, headers) for data in variants]
                assert sorted(save.result()[0] for save in saves) == [200, 409]
                assert read_draft(project).film.project_id in {"first", "second"}
            finally:
                release.set()
            status, _, response = pending.result()
            assert status == 200
            built = json.loads(response)
            assert built["buildId"] != build.build_id and built["revisionId"] == build.revision_id
            assert not (project / "builds" / built["buildId"] / "reviews.json").exists()

        for bad in ({"Host": "attacker.invalid"}, {"Origin": "https://attacker.invalid"}, {"X-VKF-Token": "invalid"}):
            assert request(server, "/api/build", "POST", b"{}", headers | bad)[0] == 403
        assert request(server, "/api/build", "POST", b"{}", headers | {"Transfer-Encoding": "chunked"})[0] == 400
        # An oversized declared length is rejected before the server reads the body.
        assert request(server, "/api/build", "POST", b"", headers | {"Content-Length": "4194305"})[0] == 413
        assert request(server, path + "/resource/%2e%2e/manifest.json")[0] == 400
        assert request(server, "/src/vkf/cli.py")[0] == 404
        assert request(server, path + "/frame/7")[0] == 400
        for resource in ("audio", "video"):
            status, media_headers, partial = request(server, path + "/" + resource, headers={"Range": "bytes=0-4"})
            assert status == 206 and len(partial) == 5 and media_headers["Content-Range"].startswith("bytes 0-4/")
            status, _, suffix = request(server, path + "/" + resource, headers={"Range": "bytes=-4"})
            assert status == 206 and len(suffix) == 4
            for invalid in ("bytes=9-2", "bytes=0-1,2-4", "bytes=-0", "bytes=999999999-"):
                assert request(server, path + "/" + resource, headers={"Range": invalid})[0] == 416

        record = {"buildId": build.build_id, "revisionId": build.revision_id, "kind": "visual",
                  "decision": "pass", "range": {"startFrame": 7, "endFrame": 9}, "entityIds": [],
                  "phraseIds": [], "notes": "Synthetic test only", "reviewer": "test",
                  "reviewedAt": "2026-11-08T00:00:00Z"}
        record_path = tmp_path / "review.json"
        record_path.write_text(json.dumps(record))
        status, _, response = request(server, "/api/reviews", "POST", record_path.read_bytes(), headers)
        assert status == 400
        code = json.loads(response)["result"]["errors"][0]["code"]
        assert code == "REVIEW_RANGE_INVALID"
        assert main(["review", str(project), "--from", str(record_path)]) == 1
        assert capsys.readouterr().err.startswith(code + " /range:")
        record["range"]["startFrame"] = 8
        record["temporary"] = True
        assert request(server, "/api/reviews", "POST", json.dumps(record), headers)[0] == 400
        frame = project / "builds" / build.build_id / build.stages["frames"].output_refs[1].path
        frame.write_bytes(png + b"tampered")
        assert request(server, path + "/frame/8")[0] == 400
        del record["temporary"]
        assert request(server, "/api/reviews", "POST", json.dumps(record), headers)[0] == 400
        assert not (frame.parents[3] / "reviews.json").exists()
    finally:
        server.close()


def test_completed_build_rejects_shifted_or_mismatched_frame_index(project, monkeypatch):
    root = FIXTURES.parents[2]
    for path in (project / "assets/fonts").iterdir():
        copyfile(root / "assets/fonts" / path.name, path)
    build = run_build(project, BuildOptions())
    assert build.range == FrameRange(start_frame=0, end_frame=60)
    directory = project / "builds" / build.build_id
    manifest = directory / "manifest.json"
    index = directory / "frames.json"
    index_bytes = index.read_bytes()
    route = "/api/build/" + build.build_id

    server = start_preview(project)
    try:
        # Only the first frame needs the full manifest and index. Subsequent
        # frames still read and verify their own PNG.
        reads = []
        read_bytes = Path.read_bytes

        def count_reads(path):
            if path in (manifest, index) or path.suffix == ".png":
                reads.append(path)
            return read_bytes(path)

        monkeypatch.setattr(Path, "read_bytes", count_reads)
        assert request(server, route + "/frame/59")[0] == 200
        assert request(server, route + "/frame/58")[0] == 200
        assert reads.count(manifest) == reads.count(index) == 1
        assert [p.name for p in reads if p.suffix == ".png"] == ["00000059.png", "00000058.png"]
        state = json.loads(request(server, "/api/state")[2])
        headers = {"Origin": server.url.rstrip("/"), "X-VKF-Token": state["token"], "Content-Type": "application/json"}
        shifted = build.model_copy(deep=True)
        shifted.range = FrameRange(start_frame=1, end_frame=61)
        manifest.write_bytes(model_bytes(shifted))
        record = {"buildId": build.build_id, "revisionId": build.revision_id, "kind": "visual",
                  "decision": "pass", "range": {"startFrame": 60, "endFrame": 61},
                  "entityIds": [], "phraseIds": [], "notes": "Synthetic test only",
                  "reviewer": "test", "reviewedAt": "2026-11-08T00:00:00Z"}
        assert request(server, route + "/frame/59")[0] == 400
        assert request(server, route + "/frame/60")[0] == 400
        assert request(server, route)[0] == 400
        assert request(server, "/api/reviews", "POST", json.dumps(record), headers)[0] == 400
        assert not (directory / "reviews.json").exists()
        assert json.loads(request(server, "/api/state")[2])["builds"] == []

        manifest.write_bytes(model_bytes(build))
        assert request(server, route + "/frame/1")[0] == 200
        altered = json.loads(index_bytes)
        altered["frames"][1]["frame"] = 0
        raw = canonical_json(altered)
        assert len(raw) == len(index_bytes)
        index_stat = index.stat()
        index.write_bytes(raw)
        os.utime(index, ns=(index_stat.st_atime_ns, index_stat.st_mtime_ns))
        assert request(server, route + "/frame/1")[0] == 400  # Hash mismatch.
        shifted = build.model_copy(deep=True)
        shifted.stages["frames"].output_refs[0] = asset_ref("frames.json", raw)
        manifest.write_bytes(model_bytes(shifted))
        assert request(server, route + "/frame/1")[0] == 400  # Duplicate global frame.

        altered["frames"][1]["frame"] = 1
        altered["frames"][1]["asset"] = altered["frames"][0]["asset"]
        raw = json.dumps(altered).encode()
        index.write_bytes(raw)
        shifted.stages["frames"].output_refs[0] = asset_ref("frames.json", raw)
        manifest.write_bytes(model_bytes(shifted))
        assert request(server, route + "/frame/1")[0] == 400  # Ref differs from stage list.
    finally:
        server.close()
