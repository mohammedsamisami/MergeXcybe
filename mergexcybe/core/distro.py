"""Distribution and package-manager detection for MergeXcybe."""
from __future__ import annotations

import shutil
from dataclasses import dataclass


@dataclass(frozen=True)
class DistroInfo:
    distro_id: str
    package_manager: str


_PKG_MANAGER_BINARIES = {
    "apt": "apt-get",
    "dnf": "dnf",
    "pacman": "pacman",
}


def read_os_release(path: str = "/etc/os-release") -> dict:
    values: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                values[key] = value.strip('"')
    except FileNotFoundError:
        pass
    return values


def detect_package_manager() -> str:
    for manager, binary in _PKG_MANAGER_BINARIES.items():
        if shutil.which(binary):
            return manager
    raise RuntimeError("No supported package manager found (apt, dnf, pacman).")


def detect_distro() -> DistroInfo:
    os_release = read_os_release()
    distro_id = os_release.get("ID", "unknown")
    package_manager = detect_package_manager()
    return DistroInfo(distro_id=distro_id, package_manager=package_manager)
