import json
from pathlib import Path

import pytest

from factories import make_drawing_project
from vkf.model.common import FrameRange, VkfError
from vkf.model.worker import (
    AnalyzeDrawingPayload, AnalyzeDrawingResult, DrawingModule, ExpandDrawingsPayload,
    ExpandDrawingsResult, RenderFramesPayload, WorkerRequest,
)
from vkf.project.edit import read_draft
from vkf.themes import load_theme
from vkf.worker import call_worker

RUNTIME = Path(__file__).resolve().parents[2]


def test_worker_roundtrip(tmp_path):
    project = make_drawing_project(tmp_path / "project")
    draft = read_draft(project)
    entry = "draw/main.ts"
    data = "draw/data.json"
    source = (project / entry).read_text()
    out = tmp_path / "output"
    analyze = WorkerRequest(
        protocol_version=1, request_id="analyze", operation="analyze-drawing",
        payload=AnalyzeDrawingPayload(path=entry, source=source),
    )
    result = call_worker(analyze, runtime=RUNTIME, output_dir=out, timeout_s=10)
    assert result.ok and result.payload == AnalyzeDrawingResult(specifiers=["./data.json"])

    for width in (55, 85):
        if width == 85:
            (project / data).write_text('{"width":85}')
        request = WorkerRequest(
            protocol_version=1, request_id=f"draw-{width}", operation="expand-drawings",
            payload=ExpandDrawingsPayload(entities=draft.film.entities, modules={
                entry: DrawingModule(source=source, dependencies={"./data.json": data}),
                data: DrawingModule(source=(project / data).read_text(), dependencies={}),
            }),
        )
        result = call_worker(request, runtime=RUNTIME, output_dir=out, timeout_s=10)
        assert result.ok and isinstance(result.payload, ExpandDrawingsResult)
        [child] = [entity for entity in result.payload.entities if entity["id"] == "owner-child"]
        assert child["geometry"]["width"] == width
    assert (project / "film.json").read_bytes() == draft.bytes
    assert not list(out.iterdir())


@pytest.mark.parametrize(("change", "expected"), [
    ("version", "WORKER_PROTOCOL"), ("boolean-version", "WORKER_PROTOCOL"),
    ("id", "WORKER_PROTOCOL"),
    ("path", "WORKER_PROTOCOL"), ("malformed", "WORKER_PROTOCOL"),
    ("hash", "WORKER_PROTOCOL"), ("symlink", "WORKER_PROTOCOL"),
    ("exit", "WORKER_EXIT"), ("transport", "WORKER_PROTOCOL"),
    ("transport-case", "WORKER_PROTOCOL"),
    ("success", None),
])
def test_worker_rejects_bad_protocol(tmp_path, change, expected):
    # This entry is a transport fixture. Production always launches a fixed runtime path.
    entry = tmp_path / "renderer/worker/main.ts"
    entry.parent.mkdir(parents=True)
    (tmp_path / "node_modules").symlink_to(RUNTIME / "node_modules", target_is_directory=True)
    out = tmp_path / "output"
    out.mkdir()
    (out / "a").write_bytes(b"a")
    (tmp_path / "outside").write_bytes(b"a")
    (out / "symlink").symlink_to(tmp_path / "outside")
    (tmp_path / "package.json").write_text('{"type":"module"}')
    entry.write_text("""
        import { createHash } from 'node:crypto';
        import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
        import { dirname, join, relative } from 'node:path';
        const requestBytes = readFileSync(process.argv[2]);
        const request = JSON.parse(requestBytes.toString('utf8'));
        const change = CHANGE;
        const result = {
            protocolVersion: change === 'version' ? 2 : change === 'boolean-version' ? true : 1,
            requestId: change === 'id' ? 'mismatch' : request.requestId,
            ok: true, diagnostics: [], payload: {specifiers: []},
            outputRefs: [{
                path: change === 'path' ? '../outside' : change === 'symlink' ? 'symlink' : 'a',
                sha256: change === 'hash' ? '0'.repeat(64) :
                    'ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb',
            }],
        };
        if (change === 'transport' || change === 'transport-case') {
            let path = relative(request.outputDir, process.argv[2]);
            if (change === 'transport-case') {
                path = path.replace('.worker-', '.WORKER-');
                const artifact = join(request.outputDir, path);
                // On case-sensitive filesystems, put real bytes in the reserved spelling.
                if (!existsSync(artifact)) {
                    mkdirSync(dirname(artifact));
                    writeFileSync(artifact, requestBytes);
                }
            }
            result.outputRefs = [{
                path, sha256: createHash('sha256').update(requestBytes).digest('hex'),
            }];
        }
        writeFileSync(request.resultPath, change === 'malformed' ? '{' : JSON.stringify(result));
        if (change === 'exit') process.exitCode = 1;
    """.replace("CHANGE", json.dumps(change)))
    request = WorkerRequest(
        protocol_version=1, request_id="check", operation="analyze-drawing",
        payload=AnalyzeDrawingPayload(path="main.ts", source=""),
    )
    if expected is None:
        result = call_worker(request, runtime=tmp_path, output_dir=out, timeout_s=10)
        assert result.ok and [ref.path for ref in result.output_refs] == ["a"]
        assert (out / "a").read_bytes() == b"a"
    else:
        with pytest.raises(VkfError) as caught:
            call_worker(request, runtime=tmp_path, output_dir=out, timeout_s=10)
        assert caught.value.diagnostics[0].code == expected


@pytest.mark.parametrize(("second_path", "accepted"), [
    ("frames/00000001.png", True),
    ("other/00000001.png", False),
    ("frames/00000009.png", False),
])
def test_render_frame_manifest_matches_encoder_sequence(tmp_path, second_path, accepted):
    entry = tmp_path / "renderer/worker/main.ts"
    entry.parent.mkdir(parents=True)
    (tmp_path / "node_modules").symlink_to(RUNTIME / "node_modules", target_is_directory=True)
    (tmp_path / "package.json").write_text('{"type":"module"}')
    entry.write_text("""
        import { createHash } from 'node:crypto';
        import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
        import { dirname, join } from 'node:path';
        const request = JSON.parse(readFileSync(process.argv[2], 'utf8'));
        const outputRefs = ['frames/00000000.png', SECOND_PATH].map(path => {
            const artifact = join(request.outputDir, path);
            mkdirSync(dirname(artifact), {recursive:true});
            const bytes = Buffer.from(path);
            writeFileSync(artifact, bytes);
            return {path, sha256:createHash('sha256').update(bytes).digest('hex')};
        });
        const frames = outputRefs.map((asset, index) => ({frame:8 + index, asset}));
        writeFileSync(request.resultPath, JSON.stringify({
            protocolVersion:1, requestId:request.requestId, ok:true, diagnostics:[], outputRefs,
            payload:{range:request.payload.range, frames},
        }));
    """.replace("SECOND_PATH", json.dumps(second_path)))
    request = WorkerRequest(
        protocol_version=1, request_id="frames", operation="render-frames",
        payload=RenderFramesPayload(packet_path=str(tmp_path / "unused.json"), resources_root=str(tmp_path),
                                    range=FrameRange(start_frame=8, end_frame=10)),
    )
    if accepted:
        assert call_worker(request, runtime=tmp_path, output_dir=tmp_path / "output", timeout_s=10).ok
    else:
        with pytest.raises(VkfError) as caught:
            call_worker(request, runtime=tmp_path, output_dir=tmp_path / "output", timeout_s=10)
        assert caught.value.diagnostics[0].code == "WORKER_PROTOCOL"


@pytest.mark.parametrize(("theme_id", "background", "license_name"), [
    ("warm-paper", "#f5eddf", "OFL-notoserifsc.txt"),
    ("clear-diagram", "#ffffff", "OFL-notosanssc.txt"),
])
def test_load_shared_theme(theme_id, background, license_name):
    theme = load_theme(theme_id)
    assert theme.background == background
    assert theme.texture_seed == 47
    assert set(theme.motion_defaults.model_dump().values()) == {12}
    assert f"assets/fonts/{license_name}" in theme.resource_paths
    assert load_theme(theme_id, "#aabbcc") == theme.model_copy(update={"background": "#aabbcc"})


def test_worker_timeout_cleans_transport(tmp_path):
    entry = tmp_path / "renderer/worker/main.ts"
    entry.parent.mkdir(parents=True)
    (tmp_path / "node_modules").symlink_to(RUNTIME / "node_modules", target_is_directory=True)
    entry.write_text("setInterval(() => {}, 1000);")
    request = WorkerRequest(
        protocol_version=1, request_id="timeout", operation="analyze-drawing",
        payload=AnalyzeDrawingPayload(path="main.ts", source=""),
    )
    out = tmp_path / "output"
    with pytest.raises(VkfError) as caught:
        call_worker(request, runtime=tmp_path, output_dir=out, timeout_s=0.5)
    assert caught.value.diagnostics[0].code == "WORKER_TIMEOUT"
    assert not list(out.iterdir())
