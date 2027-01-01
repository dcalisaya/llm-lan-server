"""Run the optional local Rust recommender for console and Lab."""

import json
import subprocess


def recommendations(root):
    binary = root / "bin/llm-lan"
    command = [str(binary), "recommend"]
    if not binary.is_file():
        binary = root / "recommender/target/release/llm-lan-server-recommend"
        command = [str(binary)]
    recommendation = None
    if binary.is_file():
        try:
            result = subprocess.run(
                [*command, "--profiles", str(root / "profiles/hardware.json"), "--json", "--all-profiles"],
                cwd=root, capture_output=True, text=True, timeout=5, check=True,
            )
            recommendation = json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            recommendation = {"error": "No se pudo calcular la recomendación."}
    return recommendation
