"""Explicit, read-only upstream release check for llama.cpp."""

import json
import os
import re
import subprocess
import sys
from urllib.request import urlopen

from .engine import resolve_engine


def fetch(url):
    with urlopen(url, timeout=10) as response:
        return response.read(4_000_000).decode()


def upstream(read=fetch):
    api = "https://api.github.com/repos/ggml-org/llama.cpp/releases"
    stable = json.loads(read(api + "/latest"))["tag_name"]
    if not re.fullmatch(r"v\d+\.\d+\.\d+", stable):
        raise ValueError("Etiqueta estable desconocida")
    tag = read(f"https://github.com/ggml-org/llama.cpp/releases/download/{stable}/nightly-tag.txt").strip()
    if not re.fullmatch(r"b\d+", tag):
        raise ValueError("Compilación estable desconocida")
    recent = json.loads(read(api + "?per_page=10"))
    builds = [int(r["tag_name"][1:]) for r in recent
              if re.fullmatch(r"b\d+", r["tag_name"])]
    return stable, int(tag[1:]), max(builds, default=None)


def compare(local, remote):
    if local is None:
        return "sin comparación"
    if remote > local:
        return "actualización disponible"
    return "misma compilación" if remote == local else "local posterior"


def main():
    engine = resolve_engine(active_model=os.getenv("MODEL_NAME") or None)
    local = None
    if engine["path"]:
        result = subprocess.run([engine["path"], "--version"], capture_output=True,
                                text=True, timeout=10, check=True)
        version = result.stdout + result.stderr
        match = re.search(r"\bbuild (\d+)\b|version:\s*(\d+)\s*\(", version)
        if match:
            local = int(match[1] or match[2])
        print(f"llama.cpp ({engine['source']}): {version.strip()}")
    else:
        print("Sin motor local para esta selección.")
    stable, build, recent = upstream()
    print(f"Estable {stable} · b{build} · {compare(local, build)}")
    if recent is not None:
        print(f"Compilación reciente b{recent} · {compare(local, recent)}")
    print("Solo consulta. Valida el candidato con tu modelo antes de cambiar de motor.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        sys.exit(f"No se pudo comprobar la versión: {exc}")
