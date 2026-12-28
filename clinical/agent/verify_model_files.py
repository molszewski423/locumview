#!/usr/bin/env python3
"""Owner run, on the model host: check the model files model.json pins (server "llama-server") by sha256.

    python3 clinical/agent/verify_model_files.py <directory holding the model files> [model.json]

llama-server reports only the loaded file's name and its build, so the explainer cannot check the files' contents
itself (explain.py). Run this after downloading or replacing a model file and after every llama.cpp upgrade (the build
must then match model.json's "build"; a new build is a new evaluation build). Symbolic links are followed: a split
model may share a file with another quantization. Exits non-zero on any mismatch. Standard library only.
"""
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 24), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def main(directory: str, model_file: str = str(HERE / "model.json")) -> int:
    config = json.loads(Path(model_file).read_text())
    if config.get("server") != "llama-server":
        print(f"{model_file} pins an Ollama model by digest; nothing to check here", file=sys.stderr)
        return 2
    bad = 0
    for name, pinned in config["files"].items():
        path = Path(directory) / name
        found = sha256(path) if path.exists() else "missing"
        ok = found == pinned
        bad += not ok
        print(f"{'ok  ' if ok else 'BAD '} {name} {found}")
    print(f"build pinned: {config['build']} (compare with build_info in llama-server's /props)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]) if 2 <= len(sys.argv) <= 3 else print(__doc__) or 2)
