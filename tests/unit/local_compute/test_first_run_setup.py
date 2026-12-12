"""First run on a clean PC: models, pairing link, and the bundled verifier key."""

import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import app.local_compute.production_launcher as launcher
from app.local_compute import model_setup as models
from app.local_compute.control_channel import PairedDeviceState, PlatformControlClient
from app.local_compute.errors import LocalComputeError, LocalComputeErrorCode
from app.local_compute.settings import LocalComputeSettings
from app.local_compute.setup_window import SetupWorker


ROOT = Path(__file__).resolve().parents[3]
CONTENT = {"config.json": b"{}", "nested/model.bin": bytes(range(256)) * 5000}


@pytest.fixture
def repository():
    return models.PinnedRepository("owner/name", "a" * 40, tuple(
        models.PinnedFile(path, len(data), hashlib.sha256(data).hexdigest()) for path, data in CONTENT.items()
    ))


@pytest.fixture
def server(monkeypatch):
    """A loopback stand-in for huggingface.co and Ollama."""
    state = {"ranges": [], "content": dict(CONTENT), "tags": [], "pull": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path == "/api/tags":
                body, status = json.dumps({"models": [{"name": name} for name in state["tags"]]}).encode(), 200
            else:
                body, status = state["content"][self.path.split("a" * 40 + "/", 1)[1]], 200
                if requested := self.headers.get("Range"):
                    state["ranges"].append(requested)
                    body, status = body[int(requested[6:-1]):], 206
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            body = b"".join(json.dumps(event).encode() + b"\n" for event in state["pull"])
            if not any("error" in event for event in state["pull"]):
                state["tags"].append(models.GENERATION_MODEL)
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    real_open = models._open

    def local_open(request, timeout):
        request.full_url = request.full_url.replace("https://huggingface.co", base)
        return real_open(request, timeout)

    monkeypatch.setattr(models, "_open", local_open)
    monkeypatch.setattr(models, "OLLAMA_URL", base)
    yield state
    httpd.shutdown()


def test_repository_is_ready_only_after_every_file_is_verified(tmp_path, repository, server):
    assert not models.repository_ready(repository, tmp_path)
    seen = []
    models.install_repository(repository, tmp_path, lambda done, total: seen.append((done, total)))
    assert models.repository_ready(repository, tmp_path)
    assert seen[-1] == (repository.total_bytes, repository.total_bytes)
    assert [done for done, _ in seen] == sorted(done for done, _ in seen)
    assert not list(tmp_path.rglob("*.part"))


def test_interrupted_download_resumes(tmp_path, repository, server):
    partial = repository.root(tmp_path) / "snapshots" / repository.revision / "nested" / "model.bin.part"
    partial.parent.mkdir(parents=True)
    partial.write_bytes(CONTENT["nested/model.bin"][:1000])
    models.install_repository(repository, tmp_path, lambda *_: None)
    assert server["ranges"] == ["bytes=1000-"]
    assert partial.with_name("model.bin").read_bytes() == CONTENT["nested/model.bin"]


def test_tampered_file_is_rejected_and_never_marked_ready(tmp_path, repository, server):
    server["content"]["nested/model.bin"] = b"\0" * len(CONTENT["nested/model.bin"])
    with pytest.raises(models.SetupError, match="verification"):
        models.install_repository(repository, tmp_path, lambda *_: None)
    assert not models.repository_ready(repository, tmp_path)
    assert not list(tmp_path.rglob("model.bin*"))


def test_generation_model_pull_reports_progress_and_friendly_errors(server):
    server["pull"] = [{"status": "pulling", "digest": "sha256:1", "total": 100, "completed": 40}, {"status": "success"}]
    seen = []
    models.pull_generation_model(lambda *value: seen.append(value))
    assert seen == [(40, models.GENERATION_MODEL_BYTES)] and models.generation_model_ready()
    server["tags"].clear()
    server["pull"] = [{"error": "pull model manifest: 412: requires a newer version of Ollama"}]
    with pytest.raises(models.SetupError, match="Update Ollama"):
        models.pull_generation_model(lambda *_: None)


def test_setup_models_match_what_the_runtime_will_load():
    settings = LocalComputeSettings()
    assert models.GENERATION_MODEL == settings.generation_model_id
    assert models.GENERATION_TOKENIZER.repo_id == settings.generation_tokenizer_id
    assert models.OLLAMA_URL == settings.local_generation_base_url


def test_setup_runs_in_order_and_recovers_after_a_failure(tmp_path, monkeypatch):
    events, calls = [], []
    monkeypatch.setattr(models, "ollama_running", lambda: True)
    monkeypatch.setattr(models, "require_disk_space", lambda _path: None)
    monkeypatch.setattr(models, "install_repository", lambda *_args: None)

    def pull(*_args):
        calls.append(1)
        if len(calls) == 1:
            raise models.SetupError("no network")

    monkeypatch.setattr(models, "pull_generation_model", pull)

    def report(*event):
        events.append(event)
        if event[1] == "failed":
            worker.retry.set()

    worker = SetupWorker(tmp_path, lambda: True, report, poll_seconds=0.01)
    worker.start()
    worker.join(10)
    assert [step for step, state, *_ in events if state == "done"] == ["ollama", "search", "qwen", "account", "finished"]
    assert ("qwen", "failed", "no network", None) in events and len(calls) == 2


def test_clean_install_verifies_grants_with_the_bundled_public_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ZKD_COMPUTE_DATA_ROOT", str(tmp_path))
    bundled = launcher.read_platform_public_key()
    assert bundled == launcher.active_profile().bundled_public_key and len(bundled) == 44
    path = launcher.platform_public_key_path()
    path.parent.mkdir(parents=True)
    path.write_text("override\n", encoding="utf-8")
    assert launcher.read_platform_public_key() == "override"


def test_unpaired_start_opens_setup_instead_of_exiting_silently(monkeypatch):
    monkeypatch.setattr(launcher, "paired_state", lambda: None)
    monkeypatch.setattr(launcher, "bootstrap_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(launcher, "run_setup", lambda: 77)
    monkeypatch.setattr(launcher, "WindowsSingleInstance", lambda _name: threading.Lock())
    assert launcher.main(["zkd://start"]) == 77
    assert launcher.main([]) == 77


@pytest.mark.parametrize("paired,accept,expected", [(None, True, ["pair", "run"]), (None, False, []), ({"device_id": "d"}, True, ["run"])])
def test_pairing_link_needs_consent_and_never_replaces_a_pairing(monkeypatch, paired, accept, expected):
    calls = []
    monkeypatch.setattr(launcher, "paired_state", lambda: paired)
    monkeypatch.setattr(launcher, "bootstrap_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(launcher, "message_box", lambda _text, ask=False: accept)
    monkeypatch.setattr(launcher, "pair", lambda *_args: calls.append("pair"))
    monkeypatch.setattr(launcher, "run_compute", lambda: calls.append("run") or 0)
    uri = "zkd-compute://pair?request_id=11111111-1111-4111-8111-111111111111&token=abcdefghijklmnop"
    assert launcher.main(["--pair-uri", uri]) == 0
    assert calls == expected


def test_edge_error_page_is_reported_as_an_unavailable_platform():
    class Transport:
        def send(self, *_args):
            return 530, {"title": "Error 1033", "detail": "Cloudflare Tunnel error"}

    class Key:
        def sign(self, _value):
            return b"x"

    client = PlatformControlClient(Transport(), Key(), PairedDeviceState("d", None, 1, "https://x", "v"))
    with pytest.raises(LocalComputeError) as caught:
        client.publish_presence({})
    assert caught.value.code == LocalComputeErrorCode.CONTROL_CHANNEL_UNAVAILABLE


def test_the_installer_registers_both_links_the_website_opens():
    script = (ROOT / "packaging" / "ZKD-Compute.iss").read_text(encoding="utf-8")
    assert re.search(r'Classes\\zkd\\shell\\open\\command.*""%1""', script)
    assert re.search(r'Classes\\zkd-compute\\shell\\open\\command.*--pair-uri ""%1""', script)
    assert "packaging" in (ROOT / "packaging" / "build_installer.py").read_text(encoding="utf-8")
    assert not (ROOT / "installer" / "ZKD-Compute.iss").exists()
