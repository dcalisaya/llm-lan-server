"""Shared hardware probe tests (ADR-004 D1), with simulated probes."""

import json

import src.lab.hardware as hardware


def _fake_command_output(responses):
    def fake(*args):
        return responses.get(args, "")
    return fake


def test_parse_vm_stat_available_free_plus_inactive():
    output = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                    81255.
Pages active:                                 630798.
Pages inactive:                               633437.
Pages speculative:                              1923.
Pages wired down:                             329116.
"""
    assert hardware.parse_vm_stat_available(output) == (81255 + 633437) * 16384


def test_parse_vm_stat_available_unparseable_is_none():
    assert hardware.parse_vm_stat_available("") is None
    assert hardware.parse_vm_stat_available("Pages free: 10.\n") is None


def test_metal_support_from_family():
    assert hardware.metal_support_from_family("spdisplays_metal4") == "Metal 4"
    assert hardware.metal_support_from_family("spdisplays_metal2") == "Metal 2"
    assert hardware.metal_support_from_family("spdisplays_metal1") == "Metal 1"
    assert hardware.metal_support_from_family("") is None
    assert hardware.metal_support_from_family("spdisplays_metal9") is None


def test_detect_hardware_darwin_apple_silicon(monkeypatch, tmp_path):
    displays = json.dumps({"SPDisplaysDataType": [
        {"sppci_model": "Apple M4 Max",
         "spdisplays_mtlgpufamilysupport": "spdisplays_metal4"},
    ]})
    monkeypatch.setattr(hardware.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(hardware.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(hardware.platform, "processor", lambda: "")
    monkeypatch.setattr(hardware.platform, "mac_ver", lambda: ("26.7.3", "", ""))
    monkeypatch.setattr(hardware, "command_output", _fake_command_output({
        ("sysctl", "-n", "machdep.cpu.brand_string"): "Apple M4 Max",
        ("sysctl", "-n", "hw.memsize"): "38654705664",
        ("sysctl", "-n", "sysctl.proc_translated"): "0",
        ("vm_stat",): "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
                      "Pages free: 100.\nPages inactive: 200.\n",
        ("system_profiler", "SPDisplaysDataType", "-json"): displays,
    }))

    hw = hardware.detect_hardware(tmp_path)

    assert hw["system"] == "Darwin"
    assert hw["os_version"] == "26.7.3"
    assert hw["memory_bytes"] == 38654705664
    assert hw["memory_available_bytes"] == 300 * 16384
    assert hw["memory_shared_with_gpu"] is True
    assert hw["rosetta"] is False
    assert hw["metal_support"] == "Metal 4"
    assert hw["gpus"] == [{"name": "Apple M4 Max", "metal_support": "Metal 4"}]


def test_detect_hardware_darwin_rosetta_flag(monkeypatch, tmp_path):
    monkeypatch.setattr(hardware.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(hardware.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(hardware.platform, "processor", lambda: "")
    monkeypatch.setattr(hardware.platform, "mac_ver", lambda: ("26.7.3", "", ""))
    monkeypatch.setattr(hardware, "command_output", _fake_command_output({
        ("sysctl", "-n", "sysctl.proc_translated"): "1",
    }))

    hw = hardware.detect_hardware(tmp_path)

    assert hw["rosetta"] is True
    assert hw["memory_shared_with_gpu"] is False
    assert hw["metal_support"] is None
    assert hw["memory_available_bytes"] is None


def test_linux_available_memory_and_cpu(monkeypatch, tmp_path):
    monkeypatch.setattr(hardware.platform, "system", lambda: "Linux")
    monkeypatch.setattr(hardware.platform, "freedesktop_os_release",
                        lambda: {"PRETTY_NAME": "Test Linux"})
    monkeypatch.setattr(hardware, "command_output", lambda *args: "")
    monkeypatch.setattr(hardware, "Path", lambda path: tmp_path / path.split("/")[-1])
    (tmp_path / "cpuinfo").write_text("model name : Test CPU\n")
    memory = tmp_path / "meminfo"
    memory.write_text("MemTotal: 4000 kB\nMemAvailable: 123 kB\n")
    hw = hardware.detect_hardware(tmp_path)
    assert hw["cpu"] == "Test CPU"
    assert hw["os_version"] == "Test Linux"
    assert hw["memory_available_bytes"] == 123 * 1024
    memory.write_text("MemTotal: 4000 kB\n")
    assert hardware.detect_hardware(tmp_path)["memory_available_bytes"] is None
