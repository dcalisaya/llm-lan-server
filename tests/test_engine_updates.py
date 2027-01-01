import pytest

from src.server.engine_updates import compare, upstream


def test_channels_are_independent():
    responses = iter(['{"tag_name":"v1.2.3"}', 'b99\n',
                      '[{"tag_name":"b100"},{"tag_name":"v1.2.3"},{"tag_name":"b98"}]'])
    assert upstream(lambda url: next(responses)) == ("v1.2.3", 99, 100)
    assert compare(None, 100) == "sin comparación"
    assert compare(99, 100) == "actualización disponible"
    assert compare(99, 99) == "misma compilación"
    assert compare(101, 100) == "local posterior"


def test_unknown_release_does_not_imply_current():
    with pytest.raises(ValueError):
        upstream(lambda url: '{"tag_name":"unknown"}')


def test_cached_candidate_requires_matching_build_and_cuda(tmp_path):
    import shutil
    import subprocess
    import os
    from pathlib import Path

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    script = scripts / "prepare-cuda.sh"
    shutil.copy(Path(__file__).parents[1] / "scripts" / script.name, script)
    binary = tmp_path / ".engines/b13865-cuda12.8/llama-server"
    binary.parent.mkdir(parents=True)
    for name in ("uname", "nvidia-smi", "curl"):
        tool = scripts / name
        tool.write_text("#!/bin/sh\necho Linux x86_64\n")
        tool.chmod(0o755)
    for build, device, ok in [(13368, "CUDA0:", False), (13865, "CPU:", False),
                              (13865, "CUDA0:", True)]:
        binary.write_text(f"#!/bin/sh\necho 'version: (build {build}, test)'\necho '{device}'\n")
        binary.chmod(0o755)
        result = subprocess.run(["bash", script, "b13865"],
                                env=dict(os.environ, PATH=f"{scripts}:{os.environ['PATH']}"))
        assert (result.returncode == 0) == ok
