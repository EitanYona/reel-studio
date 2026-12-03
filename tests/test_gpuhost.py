"""The GPU render helper (studio/gpuhost): film upload safety, parameters, the server/client round
trip with a fake renderer, and the prompt telling the agent to use it."""
import io
import tarfile
import threading
from http.server import ThreadingHTTPServer

import pytest

from studio import stages
from studio.gpuhost import client, renderers, server


def _tar(entries):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, kind, data in entries:
            ti = tarfile.TarInfo(name)
            if kind == "file":
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
            elif kind == "dir":
                ti.type = tarfile.DIRTYPE
                tf.addfile(ti)
            elif kind == "symlink":
                ti.type, ti.linkname = tarfile.SYMTYPE, data
                tf.addfile(ti)
    return buf.getvalue()


def test_hardware_tells_a_real_gpu_from_software():
    assert renderers.hardware("ANGLE (Apple, ANGLE Metal Renderer: Apple M6, Unspecified Version)")
    assert renderers.hardware("ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Direct3D11 vs_5_0 ps_5_0)")
    assert not renderers.hardware("ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (LLVM 16.0.0)))")
    assert not renderers.hardware("llvmpipe (LLVM 15.0.7, 256 bits)")
    assert not renderers.hardware("")


def test_safe_extract_takes_files_and_folders_only(tmp_path):
    server.safe_extract(_tar([("./index.html", "file", b"<p>"), ("fonts", "dir", None),
                              ("fonts/a.woff2", "file", b"x"), (".hidden.js", "file", b"y")]), tmp_path / "f")
    assert (tmp_path / "f" / "index.html").read_bytes() == b"<p>"
    assert (tmp_path / "f" / "fonts" / "a.woff2").is_file() and (tmp_path / "f" / ".hidden.js").is_file()
    for bad in ([("../evil", "file", b"x")], [("/etc/evil", "file", b"x")],
                [("a/../../evil", "file", b"x")], [("link", "symlink", "/etc/passwd")]):
        with pytest.raises(server.BadRequest):
            server.safe_extract(_tar(bad), tmp_path / "g")
    assert not (tmp_path / "evil").exists()
    with pytest.raises(server.BadRequest):
        server.safe_extract(b"not a tar", tmp_path / "h")


def test_render_params_are_checked():
    p = server.render_params({"renderer": ["lemo-opuscar"], "fps": ["24"], "size": ["720x1280"],
                              "workers": ["2"], "commit": ["439b98af"]})
    assert p == {"renderer": "lemo-opuscar", "fps": 24.0, "workers": 2, "size": "720x1280", "commit": "439b98af"}
    for bad in ({"renderer": ["rm -rf"]}, {"renderer": ["lemo-opuscar"], "size": ["1080x1920;ls"]},
                {"renderer": ["lemo-opuscar"], "workers": ["99"]}, {"renderer": ["lemo-opuscar"], "commit": ["HEAD~1"]},
                {"renderer": ["lemo-opuscar"], "fps": ["x"]}):
        with pytest.raises(server.BadRequest):
            server.render_params(bad)


def test_render_command_is_the_renderers_own(tmp_path):
    cmd = renderers.render_command("lemo-opuscar", tmp_path / "film", tmp_path / "v.mp4", 30, "1080x1920", 2)
    assert cmd == ["node", "core/render/video.mjs", str(tmp_path / "film"), "--fps", "30", "--workers", "2",
                   "--size", "1080x1920", "--out", str(tmp_path / "v.mp4")]


def test_skills_in_finds_the_channels_renderers(tmp_path):
    (tmp_path / "a" / "skill").mkdir(parents=True)
    (tmp_path / "a" / "skill" / "SKILL.md").write_text("---\nname: lemo-opuscar\ndescription: x\n---\n")
    (tmp_path / "b" / "skill").mkdir(parents=True)
    (tmp_path / "b" / "skill" / "SKILL.md").write_text("---\nname: stickman\n---\n")
    assert renderers.skills_in(tmp_path) == ["lemo-opuscar"]


@pytest.fixture()
def helper(tmp_path, monkeypatch):
    seen = {}

    def fake_render(params, film, out):
        seen.update(params=params, files=sorted(p.name for p in film.rglob("*") if p.is_file()))
        if (film / "fail").exists():
            raise RuntimeError("the renderer exited with 1\nframe 3: WebGL context lost")
        out.write_bytes(b"MP4" + (film / "index.html").read_bytes())
        return "ok"

    h = server.Helper(tmp_path / "root", "t" * 32, render_fn=fake_render)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(h))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("GPU_RENDER_URL", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setenv("GPU_RENDER_TOKEN", "t" * 32)
    yield seen
    srv.shutdown()


def test_client_renders_through_the_helper(tmp_path, helper):
    film = tmp_path / "film"
    (film / "out").mkdir(parents=True)
    (film / "index.html").write_text("<canvas>")
    (film / "out" / "old.mp4").write_bytes(b"skip me")
    (film / "node_modules").mkdir()
    (film / "node_modules" / "x.js").write_text("skip")
    assert client.available("lemo-opuscar")
    out = tmp_path / "video.mp4"
    assert client.main(["lemo-opuscar", str(film), "--fps", "24", "--size", "720x1280", "--out", str(out)]) == 0
    assert out.read_bytes() == b"MP4<canvas>"
    assert helper["files"] == ["index.html"]                  # no out/, no node_modules
    assert helper["params"]["fps"] == 24.0 and helper["params"]["size"] == "720x1280"
    (film / "fail").write_text("")
    assert client.main(["lemo-opuscar", str(film), "--out", str(tmp_path / "v2.mp4")]) == 1
    assert client.main(["check"]) == 0


def test_client_without_a_helper_says_render_on_the_cpu(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GPU_RENDER_URL", raising=False)
    (tmp_path / "film").mkdir()
    assert not client.available("lemo-opuscar")
    assert client.main(["lemo-opuscar", str(tmp_path / "film")]) == 3
    assert "render on the CPU" in capsys.readouterr().err
    assert client.main(["check"]) == 1


def test_a_wrong_token_is_refused(helper, monkeypatch):
    monkeypatch.setenv("GPU_RENDER_TOKEN", "wrong-token-wrong-token")
    assert client.health() is None and not client.available("lemo-opuscar")


def test_prompt_sends_the_render_to_the_helper_when_it_has_a_gpu():
    video = {"width": 1080, "height": 1920, "fps": 30}
    p = stages.skill_prompt("Dino", "lemo-opuscar", 30, video, True, gpu_helper=True)
    assert "gpu-render lemo-opuscar <film folder> --fps 30 --size 1080x1920" in p
    assert "If gpu-render fails, render here instead" in p and "no graphics card" in p
    assert "gpu-render" not in stages.skill_prompt("Dino", "lemo-opuscar", 30, video, True)


def test_render_with_skill_asks_the_helper(tmp_path, monkeypatch):
    from tests.test_skills import _ctx, _fake_probe, _writes_video
    from studio.providers.agent_fake import FakeAgent
    from studio.render import captions
    monkeypatch.setattr(captions, "burn", lambda *a, **k: None)     # a stand-in final.mp4
    asked = []
    monkeypatch.setattr(stages, "gpu_helper_for", lambda name: asked.append(name) or True)
    agent = FakeAgent(_writes_video)
    ctx, *_ = _ctx(tmp_path, agent)
    data = stages._media_script(ctx)[1]
    stages.render_with_skill(ctx, data, ctx.load_artifact("voice")[1], probe_fn=_fake_probe([2.1]))
    assert asked and "gpu-render " in agent.calls[0]["prompt"]


def test_probe_tries_each_backend_of_the_os_until_one_is_hardware(tmp_path):
    answers = {None: "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device))", "vulkan": "",
               "gl": "ANGLE (Mesa, D3D12 (NVIDIA GeForce RTX 3060), OpenGL 4.6)"}
    asked = []

    def once(root, name, backend, timeout):
        asked.append(backend)
        gpu = answers.get(backend, "")
        return {"gpu": gpu, "hardware": renderers.hardware(gpu)}

    r = renderers.probe(tmp_path, "lemo-opuscar", platform="linux", run_once=once)
    assert asked == [None, "vulkan", "gl"] and r["backend"] == "gl" and r["hardware"]
    asked.clear()
    r = renderers.probe(tmp_path, "lemo-opuscar", platform="darwin", run_once=once)
    assert asked == [None] and not r["hardware"] and r["backend"] is None and len(r["tried"]) == 1
    asked.clear()
    r = renderers.probe(tmp_path, "lemo-opuscar", platform="win32", run_once=once)
    assert asked == [None, "d3d11"] and not r["hardware"]


def test_env_sets_only_the_chosen_backend(monkeypatch):
    monkeypatch.setenv("LEMO_ANGLE", "swiftshader")
    monkeypatch.setenv("PLAYWRIGHT_CHROME", "/usr/bin/chromium")
    e = renderers.env("lemo-opuscar", "vulkan")
    assert e["LEMO_ANGLE"] == "vulkan" and "PLAYWRIGHT_CHROME" not in e
    assert "LEMO_ANGLE" not in renderers.env("lemo-opuscar", None)
