"""First-run provisioning of the models ZKD Compute needs on a user's PC.

Two sources only, both pinned here:

* Hugging Face files at an exact commit, each checked against its SHA-256.
* The generation model, pulled by the user's own Ollama over loopback.

Nothing in this module talks to the ZKD platform, and Ollama itself is never
downloaded or executed from the network: the user installs it from its site.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_DOWNLOAD_PAGE = "https://ollama.com/download/windows"
USER_AGENT = "ZKD-Compute-Setup/1.1"
GENERATION_MODEL = "qwen3.5:9b"
GENERATION_MODEL_BYTES = 6_594_474_711
_CHUNK = 1024 * 1024

# (bytes done, bytes total) for the current step.
Progress = Callable[[int, int], None]


class SetupError(RuntimeError):
    """A failure whose message is safe and useful to show to the user."""


class SetupCancelled(RuntimeError):
    pass


@dataclass(frozen=True)
class PinnedFile:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class PinnedRepository:
    repo_id: str
    revision: str
    files: tuple[PinnedFile, ...]

    @property
    def total_bytes(self) -> int:
        return sum(item.size for item in self.files)

    def root(self, cache_dir: Path) -> Path:
        return cache_dir / ("models--" + self.repo_id.replace("/", "--"))


EMBEDDING_REPOSITORY = PinnedRepository(
    "intfloat/multilingual-e5-base",
    "d128750597153bb5987e10b1c3493a34e5a4502a",
    (
        PinnedFile("1_Pooling/config.json", 200, "f586ab6c734af7b8d14d898bfa7faa886f23b46f86dd1730514309893af13d75"),
        PinnedFile("config.json", 694, "9dab198f24c8c0879e481cf7822005d5ecbceedbacb390ffafa594e28d31bac4"),
        PinnedFile("modules.json", 387, "c6e29747481e8b5dd2b58401966aeac910de39092f90cda9a704b1545f902b04"),
        PinnedFile("sentence_bert_config.json", 57, "948201d8329907aae938fa62f9ceeed53f5694dacc2b87b9f3b78b37ee986529"),
        PinnedFile("sentencepiece.bpe.model", 5_069_051, "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865"),
        PinnedFile("special_tokens_map.json", 280, "06e405a36dfe4b9604f484f6a1e619af1a7f7d09e34a8555eb0b77b66318067f"),
        PinnedFile("tokenizer.json", 17_082_660, "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626"),
        PinnedFile("tokenizer_config.json", 418, "efb5c0d09722e5fe59a462cd2a9976ee216d55b037597d997cd3fe833216da15"),
        PinnedFile("model.safetensors", 1_112_201_288, "a18a44fad1d0b46ded15928144138cff1135d5cc8233bdd90be5f18822de09a7"),
    ),
)

# Tokenizer only: the weights are served by Ollama.
GENERATION_TOKENIZER = PinnedRepository(
    "Qwen/Qwen3.5-9B",
    "c202236235762e1c871ad0ccb60c8ee5ba337b9a",
    (
        PinnedFile("chat_template.jinja", 7_756, "a4aee8afcf2e0711942cf848899be66016f8d14a889ff9ede07bca099c28f715"),
        PinnedFile("config.json", 3_126, "d0883072e01861ed0b2d47be3c16c36a8e81c224c7ffaa310c6558fb3f932b05"),
        PinnedFile("merges.txt", 3_353_259, "a9d356d7bdf1ef4949e3e748e95b8e10ad9d4e2e838eddc38a0a7b6b94d1db8d"),
        PinnedFile("tokenizer.json", 12_807_982, "5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42"),
        PinnedFile("tokenizer_config.json", 16_710, "316230d6a809701f4db5ea8f8fc862bc3a6f3229c937c174e674ff3ca0a64ac8"),
        PinnedFile("vocab.json", 6_722_759, "ce99b4cb2983d118806ce0a8b777a35b093e2000a503ebde25853284c9dfa003"),
    ),
)


# --------------------------------------------------------------- Hugging Face


def repository_ready(repository: PinnedRepository, cache_dir: Path) -> bool:
    """True when whichever revision ``refs/main`` names holds every file."""
    root = repository.root(cache_dir)
    try:
        revision = (root / "refs" / "main").read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if not revision or "/" in revision or "\\" in revision:
        return False
    snapshot = root / "snapshots" / revision
    return all((snapshot / item.path).is_file() for item in repository.files)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _open(request: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(request, timeout=timeout)


def _download_file(
    url: str,
    target: Path,
    item: PinnedFile,
    on_bytes: Callable[[int], None],
    cancelled: Callable[[], bool],
) -> None:
    """Download to ``*.part`` with resume; rename only after verification."""
    partial = target.with_name(target.name + ".part")
    target.parent.mkdir(parents=True, exist_ok=True)
    have = partial.stat().st_size if partial.is_file() else 0
    if have > item.size:
        partial.unlink()
        have = 0
    if have < item.size:
        headers = {"User-Agent": USER_AGENT}
        if have:
            headers["Range"] = f"bytes={have}-"
        with _open(urllib.request.Request(url, headers=headers), 60) as response:
            if have and response.status != 206:
                have = 0  # The server ignored the range; start this file over.
            on_bytes(have)
            with partial.open("ab" if have else "wb") as output:
                while block := response.read(_CHUNK):
                    if cancelled():
                        raise SetupCancelled()
                    output.write(block)
                    have += len(block)
                    on_bytes(have)
    if partial.stat().st_size != item.size:
        raise SetupError("The download was interrupted. Check your connection and try again.")
    if _sha256(partial) != item.sha256:
        partial.unlink(missing_ok=True)
        raise SetupError("A downloaded file did not pass verification. Please try again.")
    os.replace(partial, target)


def install_repository(
    repository: PinnedRepository,
    cache_dir: Path,
    progress: Progress,
    cancelled: Callable[[], bool] = lambda: False,
) -> None:
    total = repository.total_bytes
    if repository_ready(repository, cache_dir):
        progress(total, total)
        return
    root = repository.root(cache_dir)
    snapshot = root / "snapshots" / repository.revision
    done = 0
    for item in repository.files:
        target = snapshot / item.path
        if not (target.is_file() and target.stat().st_size == item.size):
            url = f"https://huggingface.co/{repository.repo_id}/resolve/{repository.revision}/{item.path}"
            base = done
            try:
                _download_file(url, target, item, lambda count: progress(base + count, total), cancelled)
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                raise SetupError("Could not reach huggingface.co. Check your connection and try again.") from exc
        done += item.size
        progress(done, total)
    # Written last, so an interrupted setup is never mistaken for a finished one.
    reference = root / "refs" / "main"
    reference.parent.mkdir(parents=True, exist_ok=True)
    reference.write_text(repository.revision, encoding="utf-8")


# --------------------------------------------------------------------- Ollama


def _ollama_models(timeout: float = 3.0) -> set[str] | None:
    """Installed model names, or None when Ollama is not answering."""
    try:
        with _open(urllib.request.Request(OLLAMA_URL + "/api/tags"), timeout) as response:
            payload = json.loads(response.read())
        return {str(item.get("name")) for item in payload.get("models") or []}
    except (OSError, ValueError, AttributeError):
        return None


def ollama_running() -> bool:
    return _ollama_models() is not None


def generation_model_ready() -> bool:
    return GENERATION_MODEL in (_ollama_models() or set())


def find_ollama() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    candidates = [Path(local) / "Programs" / "Ollama" / "ollama app.exe"] if local else []
    if command := shutil.which("ollama"):
        candidates.append(Path(command).with_name("ollama app.exe"))
    return next((path for path in candidates if path.is_file()), None)


def start_ollama() -> bool:
    """Start an already installed Ollama. Returns False when none is found."""
    executable = find_ollama()
    if executable is None:
        return False
    try:
        subprocess.Popen(
            [str(executable), "hidden"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            shell=False,
        )
    except OSError:
        return False
    return True


def pull_generation_model(progress: Progress, cancelled: Callable[[], bool] = lambda: False) -> None:
    if generation_model_ready():
        progress(GENERATION_MODEL_BYTES, GENERATION_MODEL_BYTES)
        return
    request = urllib.request.Request(
        OLLAMA_URL + "/api/pull",
        data=json.dumps({"model": GENERATION_MODEL, "stream": True}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    layers: dict[str, tuple[int, int]] = {}
    try:
        with _open(request, 300) as response:
            for line in response:
                if cancelled():
                    raise SetupCancelled()
                if not line.strip():
                    continue
                event = json.loads(line)
                if event.get("error"):
                    raise SetupError(_pull_error(str(event["error"])))
                if event.get("digest") and event.get("total"):
                    layers[event["digest"]] = (int(event.get("completed") or 0), int(event["total"]))
                    # Layers are announced one by one, so the known size is the floor.
                    progress(
                        sum(value[0] for value in layers.values()),
                        max(GENERATION_MODEL_BYTES, sum(value[1] for value in layers.values())),
                    )
    except urllib.error.HTTPError as exc:
        try:
            detail = str(json.loads(exc.read()).get("error", ""))
        except (ValueError, AttributeError, OSError):
            detail = ""
        raise SetupError(_pull_error(detail)) from exc
    except (OSError, ValueError) as exc:
        raise SetupError("The Qwen download was interrupted. Try again; it continues where it stopped.") from exc
    if not generation_model_ready():
        raise SetupError("Ollama did not finish installing Qwen. Please try again.")


def _pull_error(detail: str) -> str:
    folded = detail.casefold()
    if "newer version" in folded:
        return "This Qwen model needs a newer Ollama. Update Ollama, then try again."
    if "space" in folded:
        return "There is not enough free disk space for Qwen (about 7 GB)."
    return "Ollama could not download Qwen. Check your connection and try again."


# -------------------------------------------------------------------- Summary


def local_files_ready(cache_dir: Path) -> bool:
    return repository_ready(EMBEDDING_REPOSITORY, cache_dir) and repository_ready(GENERATION_TOKENIZER, cache_dir)


def require_disk_space(cache_dir: Path) -> None:
    """Covers the Hugging Face files only; Ollama reports on its own drive."""
    missing = sum(
        item.total_bytes
        for item in (EMBEDDING_REPOSITORY, GENERATION_TOKENIZER)
        if not repository_ready(item, cache_dir)
    )
    if not missing:
        return
    cache_dir.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(cache_dir).free < missing + 512 * 1024 * 1024:
        raise SetupError("There is not enough free disk space. ZKD Compute needs about 10 GB in total.")
