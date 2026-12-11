"""Read a built product: .app, .xcarchive or .ipa."""

from __future__ import annotations

import plistlib
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

MACHO_MAGICS = {
    b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe",  # 64/32-bit little endian
    b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf",  # fat
}


class Bundle:
    """An .app, .appex or .framework directory."""

    def __init__(self, path: Path, parent: Optional["Bundle"] = None):
        self.path = path
        self.parent = parent
        self.info: Dict[str, Any] = {}
        info = path / "Info.plist"
        if info.is_file():
            with info.open("rb") as fh:
                self.info = plistlib.load(fh)
        self._symbols: Optional[Set[bytes]] = None

    @property
    def kind(self) -> str:
        return {".app": "app", ".appex": "extension", ".framework": "framework"}.get(
            self.path.suffix, "bundle")

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def executable(self) -> Optional[Path]:
        name = self.info.get("CFBundleExecutable") or self.path.stem
        exe = self.path / name
        return exe if exe.is_file() else None

    @property
    def privacy_manifest(self) -> Optional[Path]:
        p = self.path / "PrivacyInfo.xcprivacy"
        return p if p.is_file() else None

    def children(self) -> List["Bundle"]:
        out = []
        for sub in ("Frameworks", "PlugIns", "Extensions"):
            d = self.path / sub
            if d.is_dir():
                for e in sorted(d.iterdir()):
                    if e.suffix in (".framework", ".appex"):
                        out.append(Bundle(e, self))
        return out

    def walk(self) -> Iterable["Bundle"]:
        yield self
        for c in self.children():
            yield from c.walk()

    def strings(self) -> Set[bytes]:
        """NUL-delimited strings in the executable: imported symbol names,
        Objective-C class and selector names, constant strings."""
        if self._symbols is None:
            self._symbols = set()
            exe = self.executable
            if exe:
                data = exe.read_bytes()
                if data[:4] in MACHO_MAGICS:
                    self._symbols = set(re.findall(rb"[\x20-\x7e]{4,}", data))
        return self._symbols

    def references(self, tokens: Iterable[str]) -> List[str]:
        """Which of the tokens the executable references. A token matches a
        whole string, or an Objective-C class/selector symbol for it."""
        strs = self.strings()
        hits = []
        for tok in tokens:
            b = tok.encode()
            if b in strs or (b"_OBJC_CLASS_$_" + b) in strs or (b"_" + b) in strs:
                hits.append(tok)
        return hits


class Product:
    def __init__(self, path: Path):
        self.input = path
        self._tmp: Optional[str] = None
        self.archive_info: Dict[str, Any] = {}
        self.app = Bundle(self._locate_app(path))
        if not (self.app.path / "Info.plist").is_file():
            self.close()
            raise SystemExit("%s has no Info.plist: an incomplete or damaged build"
                             % self.app.path)
        if self.app.executable is None:
            self.close()
            raise SystemExit("%s has no executable: an incomplete or damaged build"
                             % self.app.path)

    def _locate_app(self, path: Path) -> Path:
        if path.suffix == ".app":
            return path
        if path.suffix == ".xcarchive":
            info = path / "Info.plist"
            if info.is_file():
                with info.open("rb") as fh:
                    self.archive_info = plistlib.load(fh)
            apps = sorted((path / "Products" / "Applications").glob("*.app"))
            if not apps:
                raise SystemExit("no .app inside %s/Products/Applications" % path)
            return apps[0]
        if path.suffix == ".ipa":
            self._tmp = tempfile.mkdtemp(prefix="ios-preflight-")
            with zipfile.ZipFile(path) as z:
                for member in z.namelist():
                    target = Path(self._tmp, member).resolve()
                    if not str(target).startswith(str(Path(self._tmp).resolve())):
                        raise SystemExit("refusing unsafe path in ipa: %s" % member)
                z.extractall(self._tmp)
            apps = sorted(Path(self._tmp, "Payload").glob("*.app"))
            if not apps:
                raise SystemExit("no Payload/*.app inside %s" % path)
            return apps[0]
        raise SystemExit("not a built product: %s (want .app, .xcarchive or .ipa)" % path)

    def close(self) -> None:
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)


def is_product(path: Path) -> bool:
    return path.suffix in (".app", ".xcarchive", ".ipa")
