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


def parse_vm_stat_available(output):
    """Available bytes from macOS ``vm_stat`` (free + inactive pages).

    Inactive pages are reclaimable, so free + inactive approximates the
    memory available to a new workload; wired/active pages are excluded.
    Returns None when the page size or counters cannot be parsed.
    """
    page_size = None
    pages = {}
    for line in output.splitlines():
        if "page size of" in line:
            try:
                page_size = int(line.split("page size of", 1)[1].split()[0])
            except (IndexError, ValueError):
                return None
        for key in ("free", "inactive"):
            if line.startswith(f"Pages {key}:"):
                try:
                    pages[key] = int(line.rsplit(":", 1)[1].strip().rstrip("."))
                except (IndexError, ValueError):
                    return None
    if not page_size or set(pages) != {"free", "inactive"}:
        return None
    return (pages["free"] + pages["inactive"]) * page_size


def metal_support_from_family(value):
    """Map a ``spdisplays_mtlgpufamilysupport`` token to a Metal label."""
    if not value:
        return None
    for major in (4, 3, 2, 1):
        if value == f"spdisplays_metal{major}":
            return f"Metal {major}"
    return None


def detect_hardware(project_dir):
    system = platform.system()
    architecture = platform.machine()
    cpu = platform.processor() or None
    memory_bytes = None
    memory_available_bytes = None
    os_version = None
    rosetta = False
    metal_support = None
    gpus = []

    if system == "Darwin":
        os_version = platform.mac_ver()[0] or None
        cpu = command_output("sysctl", "-n", "machdep.cpu.brand_string") or cpu
        memory_bytes = number(command_output("sysctl", "-n", "hw.memsize"))
        memory_available_bytes = parse_vm_stat_available(command_output("vm_stat"))
        # proc_translated == 1 only under Rosetta (x86_64 binary on Apple
        # Silicon); absent/0 means native execution.
        rosetta = command_output("sysctl", "-n", "sysctl.proc_translated") == "1"
        displays = command_output("system_profiler", "SPDisplaysDataType", "-json")
        try:
            for gpu in json.loads(displays).get("SPDisplaysDataType", []):
                if not gpu.get("sppci_model"):
                    continue
                metal = metal_support_from_family(
                    gpu.get("spdisplays_mtlgpufamilysupport"))
                entry = {"name": gpu["sppci_model"]}
                if metal:
                    entry["metal_support"] = metal
                gpus.append(entry)
                if metal_support is None and metal:
                    metal_support = metal
        except (ValueError, AttributeError):
            pass
    elif system == "Linux":
        try:
            os_version = platform.freedesktop_os_release().get("PRETTY_NAME")
        except (OSError, AttributeError):
            pass
        cpu = None
        try:
            with Path("/proc/cpuinfo").open() as info:
                for line in info:
                    key, _, value = line.partition(":")
                    if key.strip() == "model name":
                        cpu = value.strip() or None
                        break
        except OSError:
            pass
        try:
            meminfo = Path("/proc/meminfo").read_text().splitlines()
            total = next(line for line in meminfo if line.startswith("MemTotal:"))
            memory_bytes = int(total.split()[1]) * 1024
            available = next(line for line in meminfo if line.startswith("MemAvailable:"))
            memory_available_bytes = int(available.split()[1]) * 1024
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
        "os_version": os_version,
        "memory_bytes": memory_bytes,
        "memory_available_bytes": memory_available_bytes,
        "memory_shared_with_gpu": system == "Darwin" and architecture == "arm64",
        "rosetta": rosetta,
        "metal_support": metal_support,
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
