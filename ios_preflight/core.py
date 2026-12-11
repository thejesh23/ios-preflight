"""Shared types: what gets checked (a Unit) and what a check reports."""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .bundle import Bundle
from .pbxproj import Target

ERROR, WARNING, INFO, OK = "error", "warning", "info", "ok"

SOURCE_EXTS = {".swift", ".m", ".mm", ".c", ".cc", ".cpp", ".h"}
SKIP_DIRS = {"Pods", "node_modules", "build", "DerivedData", ".build", ".git",
             ".claude", "Carthage", "SourcePackages", "vendor", "fastlane"}


@dataclass
class Finding:
    check: str          # scene | privacy | usage | icon | version
    severity: str       # error | warning | info | ok
    message: str
    unit: str = ""
    code: str = ""
    fix: str = ""
    where: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v not in ("", [])}


class SourceIndex:
    """The target's own source files, comments stripped, for API searches."""

    def __init__(self, dirs: List[Path], root: Path):
        self.root = root
        self.files: Dict[Path, List[str]] = {}
        for d in dirs:
            if d.is_file():
                self._add(d)
                continue
            for p in self._walk(d):
                self._add(p)

    def _walk(self, d: Path):
        try:
            entries = sorted(d.iterdir())
        except OSError:
            return
        for e in entries:
            if e.is_dir():
                if e.name in SKIP_DIRS or e.name.startswith(".") or e.suffix in (
                        ".xcframework", ".framework", ".xcassets", ".xcodeproj",
                        ".xcworkspace", ".app", ".xcarchive") \
                        or e.name.endswith(("Tests", "UITests")):
                    continue
                yield from self._walk(e)
            elif e.suffix in SOURCE_EXTS:
                yield e

    def _add(self, path: Path) -> None:
        if path in self.files:
            return
        try:
            text = path.read_text(errors="replace")
        except OSError:
            return
        text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
        lines = [re.sub(r"(^|[^:])//.*$", r"\1", ln) for ln in text.splitlines()]
        self.files[path] = lines

    def rel(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return str(path)

    def search(self, patterns: List[str], limit: int = 3) -> List[str]:
        """file:line for each hit of any pattern (first `limit`)."""
        if not patterns:
            return []
        rx = re.compile("|".join("(?:%s)" % p for p in patterns))
        hits = []
        for path, lines in self.files.items():
            for i, line in enumerate(lines, 1):
                if rx.search(line):
                    hits.append("%s:%d" % (self.rel(path), i))
                    if len(hits) >= limit:
                        return hits
        return hits

    def __bool__(self) -> bool:
        return bool(self.files)


@dataclass
class Unit:
    """One bundle to check: an app or extension target (from the project),
    or an .app/.appex/.framework (from a build)."""
    name: str
    kind: str                       # app | extension | framework
    origin: str                     # project | build
    info: Dict[str, Any]
    info_source: str
    root: Path
    privacy_manifest: Optional[Path] = None
    privacy_candidates: List[Path] = field(default_factory=list)
    sources: Optional[SourceIndex] = None
    bundle: Optional[Bundle] = None
    target: Optional[Target] = None
    settings: Dict[str, str] = field(default_factory=dict)
    all_settings: Dict[str, Dict[str, str]] = field(default_factory=dict)  # per configuration
    parent: Optional["Unit"] = None

    @property
    def label(self) -> str:
        return "%s (%s)" % (self.name, self.kind)


@dataclass
class Context:
    units: List[Unit]
    last_build: Optional[str] = None
    archive_dirs: List[Path] = field(default_factory=list)
    exclude_archive: Optional[Path] = None
    sdk_major: Optional[int] = None


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def png_info(path: Path) -> Optional[Tuple[int, int, bool]]:
    """(width, height, has_alpha) for a PNG, or None if not a PNG."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, width, height, alpha = 8, 0, 0, False
    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if ctype == b"IHDR":
            width, height = struct.unpack(">II", body[:8])
            alpha = body[9] in (4, 6)
        elif ctype == b"CgBI":  # Apple-optimised PNG: always BGRA
            alpha = True
        elif ctype == b"tRNS":
            alpha = True
        elif ctype == b"IDAT":
            break
        pos += 12 + length
    return width, height, alpha


def version_tuple(v: str) -> Tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])
