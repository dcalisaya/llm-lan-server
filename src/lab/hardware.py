"""Read local hardware and discover installed inference runtimes."""

import csv
import json
import platform
import shutil
import subprocess
from pathlib import Path


def command_output(*args):
    """Return output from a bounded, read-only probe."""
    try:
        return subprocess.check_output(
            args, text=True, stderr=subprocess.DEVNULL, timeout=3
        ).strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""


def number(value):
    return int(value) if value.strip().isdigit() else None


def detect_hardware(project_dir):
    system = platform.system()
    architecture = platform.machine()
    cpu = platform.processor() or None
    memory_bytes = None
    gpus = []

    if system == "Darwin":
        cpu = command_output("sysctl", "-n", "machdep.cpu.brand_string") or cpu
        memory_bytes = number(command_output("sysctl", "-n", "hw.memsize"))
        displays = command_output("system_profiler", "SPDisplaysDataType", "-json")
        try:
            gpus = [
                {"name": gpu["sppci_model"]}
                for gpu in json.loads(displays).get("SPDisplaysDataType", [])
                if gpu.get("sppci_model")
            ]
        except (ValueError, AttributeError):
            pass
    elif system == "Linux":
        try:
            meminfo = Path("/proc/meminfo").read_text().splitlines()
            total = next(line for line in meminfo if line.startswith("MemTotal:"))
            memory_bytes = int(total.split()[1]) * 1024
        except (OSError, StopIteration, ValueError, IndexError):
            pass
        output = command_output(
            "nvidia-smi", "--query-gpu=name,memory.total,memory.free",
            "--format=csv,noheader,nounits",
        )
        for row in csv.reader(output.splitlines(), skipinitialspace=True):
            if len(row) == 3:
                name, total, free = row
                gpus.append({
                    "name": name,
                    "memory_total_mib": number(total),
                    "memory_free_mib": number(free),
                })

    return {
        "system": system,
        "architecture": architecture,
        "cpu": cpu,
        "memory_bytes": memory_bytes,
        "memory_shared_with_gpu": system == "Darwin" and architecture == "arm64",
        "disk_free_bytes": shutil.disk_usage(project_dir).free,
        "gpus": gpus,
    }


def runtime_options(hardware, project_dir):
    """Offer platform-specific candidates without promising that a model fits."""
    system = hardware["system"]
    apple_silicon = system == "Darwin" and hardware["architecture"] == "arm64"
    if system not in {"Darwin", "Linux"}:
        return []

    llama_path = shutil.which("llama-server")
    if not llama_path:
        built = project_dir / "llama.cpp/build/bin/llama-server"
        if built.is_file():
            llama_path = str(built)

    runtimes = [{
        "name": "llama.cpp",
        "available": bool(llama_path),
        "profile": "GGUF · Metal o CPU" if system == "Darwin" else "GGUF · CUDA o CPU",
        "note": (
            "Verifica que la compilación incluya CUDA antes de usar la GPU."
            if system == "Linux" else "Selecciona un GGUF y configura su perfil local."
        ),
        "install": "brew install llama.cpp" if system == "Darwin" else "make setup",
    }]
    if apple_silicon:
        runtimes.extend([
            {
                "name": "Splash",
                "available": bool(shutil.which("splash")),
                "profile": "Motor de inferencia para Apple Silicon",
                "note": "Comprueba requisitos de memoria y compatibilidad del modelo antes de usarlo.",
                "install": "brew install incoai/tap/splash",
            },
            {
                "name": "mirai/uzu",
                "available": bool(shutil.which("mirai")),
                "profile": "Motor de inferencia para Apple Silicon",
                "note": "El formato de modelo admitido depende de la versión instalada del motor.",
                "install": "brew install --cask mirai",
            },
        ])

    return runtimes
