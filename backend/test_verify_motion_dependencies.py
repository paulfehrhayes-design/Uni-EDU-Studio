import json

from verify_motion_dependencies import (
    collect_diagnostics,
    find_existing_path,
    read_meminfo,
    read_os_release,
)


def test_read_os_release_ignores_comments_and_unset_values(tmp_path):
    source = tmp_path / "os-release"
    source.write_text(
        '# ignored\nNAME="Ubuntu"\nVERSION_ID="20.04"\nBROKEN\n',
        encoding="utf-8",
    )

    assert read_os_release(source) == {"NAME": "Ubuntu", "VERSION_ID": "20.04"}


def test_read_meminfo_returns_bytes_and_handles_missing_file(tmp_path):
    source = tmp_path / "meminfo"
    source.write_text("MemTotal:       16384 kB\n", encoding="utf-8")

    assert read_meminfo(source) == 16 * 1024 * 1024
    assert read_meminfo(tmp_path / "missing") is None


def test_find_existing_path_checks_nearest_parent_without_creating(tmp_path):
    target = tmp_path / "not-created" / "assets"

    assert find_existing_path(target) == tmp_path
    assert not target.exists()


def test_diagnostics_are_read_only_and_json_serializable(tmp_path, monkeypatch):
    import verify_motion_dependencies as probe

    monkeypatch.setattr(probe.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(probe.platform, "python_version", lambda: "3.14.2")
    monkeypatch.setattr(probe, "read_os_release", lambda: {"PRETTY_NAME": "Test OS"})
    monkeypatch.setattr(probe, "read_meminfo", lambda: 1024)
    monkeypatch.setattr(probe, "command_version", lambda command, arguments: {"available": False})
    monkeypatch.setattr(probe, "package_version", lambda distribution: None)

    result = collect_diagnostics(tmp_path / "assets")

    assert result["probe"] == "read-only"
    assert result["host"]["jetson_signature_detected"] is False
    assert result["gem_x_requirements"]["python_requirement_met"] is True
    assert result["gem_x_requirements"]["torch_requirement_met"] is False
    assert result["motion_features"]["video_inference_enabled"] is False
    assert result["motion_features"]["ruckig_worker"]["g1_compatibility_verified"] is False
    assert "does not install dependencies" in result["interpretation"]
    json.dumps(result)
    assert not (tmp_path / "assets").exists()
