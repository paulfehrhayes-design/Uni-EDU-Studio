#!/usr/bin/env python3
"""Read-only host and runtime probe for onboard arm-motion processing."""

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys


MINIMUM_GEM_PYTHON = (3, 10)
MINIMUM_GEM_TORCH = (2, 10)
MODEL_ASSET_RESERVE_BYTES = 20 * 1024 ** 3
PACKAGE_DISTRIBUTIONS = {
    "torch": "torch",
    "tensorrt": "tensorrt",
    "warp": "warp-lang",
    "newton": "newton",
    "soma": "py-soma-x",
    "gem": "gem-x",
    "ruckig": "ruckig",
    "onnxruntime": "onnxruntime",
    "onnxruntime-gpu": "onnxruntime-gpu",
}


def read_os_release(path="/etc/os-release"):
    values = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        if "=" not in line or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        values[key] = value.strip().strip('"')
    return values


def read_meminfo(path="/proc/meminfo"):
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("MemTotal:"):
            fields = line.split()
            if len(fields) >= 2 and fields[1].isdigit():
                return int(fields[1]) * 1024
    return None


def command_version(command, arguments):
    executable = shutil.which(command)
    if not executable:
        return {"available": False}
    try:
        result = subprocess.run(
            [executable, *arguments],
            check=False,
            capture_output=True,
            text=True,
            timeout=8,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"available": True, "error": str(error)}
    output = (result.stdout or result.stderr).strip()
    return {
        "available": result.returncode == 0,
        "version": output.splitlines()[0] if output else None,
    }


def package_version(distribution):
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def find_existing_path(path):
    candidate = Path(path).expanduser()
    while not candidate.exists() and candidate != candidate.parent:
        candidate = candidate.parent
    return candidate


def ruckig_worker_status():
    configured = os.environ.get("UNI_EDU_RUCKIG_WORKER")
    worker = Path(configured).expanduser() if configured else (
        Path(__file__).parent / "motion_processing" / "arm_motion_ruckig"
    )
    return {
        "path": str(worker),
        "available": worker.is_file() and os.access(worker, os.X_OK),
        "g1_compatibility_verified": False,
    }


def collect_diagnostics(assets_dir):
    os_release = read_os_release()
    architecture = platform.machine().lower()
    model_path = Path("/proc/device-tree/model")
    try:
        device_model = model_path.read_text(encoding="utf-8").replace("\x00", "").strip()
    except OSError:
        device_model = None

    l4t_path = Path("/etc/nv_tegra_release")
    try:
        l4t_release = l4t_path.read_text(encoding="utf-8").strip().splitlines()[0]
    except (OSError, IndexError):
        l4t_release = None

    storage_path = find_existing_path(assets_dir)
    try:
        free_bytes = shutil.disk_usage(storage_path).free
    except OSError:
        free_bytes = None

    packages = {
        name: package_version(distribution)
        for name, distribution in PACKAGE_DISTRIBUTIONS.items()
    }
    python_version = tuple(sys.version_info[:2])
    try:
        torch_version = tuple(
            int(part)
            for part in (packages["torch"] or "").split("+", 1)[0].split(".")[:2]
        )
    except ValueError:
        torch_version = ()

    return {
        "probe": "read-only",
        "host": {
            "architecture": architecture,
            "operating_system": os_release.get("PRETTY_NAME", platform.platform()),
            "python": platform.python_version(),
            "python_executable": sys.executable,
            "device_model": device_model,
            "l4t_release": l4t_release,
            "jetson_signature_detected": architecture in ("aarch64", "arm64") and bool(l4t_release),
            "memory_total_bytes": read_meminfo(),
            "assets_path_checked": str(storage_path),
            "disk_free_bytes": free_bytes,
            "meets_20_gib_asset_reserve": (
                free_bytes is not None and free_bytes >= MODEL_ASSET_RESERVE_BYTES
            ),
        },
        "toolchain": {
            "nvcc": command_version("nvcc", ["--version"]),
            "nvidia_smi": command_version("nvidia-smi", ["--query-gpu=name,driver_version", "--format=csv,noheader"]),
            "cmake": command_version("cmake", ["--version"]),
            "cxx_compiler": command_version("c++", ["--version"]),
            "ffmpeg": command_version("ffmpeg", ["-version"]),
        },
        "motion_features": {
            "ruckig_worker": ruckig_worker_status(),
            "video_inference_enabled": False,
            "video_inference_reason": (
                "The GEM-X/SOMA inference runtime has not passed compatibility and inference tests on the target G1."
            ),
        },
        "python_packages": packages,
        "gem_x_requirements": {
            "minimum_python": "3.10",
            "minimum_torch": "2.10",
            "python_requirement_met": python_version >= MINIMUM_GEM_PYTHON,
            "torch_requirement_met": bool(torch_version) and torch_version >= MINIMUM_GEM_TORCH,
        },
        "interpretation": (
            "This probe reports host facts only. It does not install dependencies, "
            "download assets, validate CUDA inference, or certify G1 compatibility."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--assets-dir",
        default=os.path.join(
            Path.home(),
            ".local",
            "share",
            "uni-edu-studio",
            "motion",
            "assets",
        ),
        help="Existing path whose filesystem will be checked (no directory is created).",
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    arguments = parser.parse_args()
    result = collect_diagnostics(arguments.assets_dir)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
