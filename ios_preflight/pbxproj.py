"""Read an .xcodeproj without Xcode: parse project.pbxproj, resolve build
settings for a configuration, and build each target's effective Info.plist."""

from __future__ import annotations

import plistlib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------
# OpenStep-style plist parser (the format of project.pbxproj)
# --------------------------------------------------------------------------

_TOKEN = re.compile(
    r"""
      (?P<skip>\s+|//[^\n]*|/\*.*?\*/)
    | (?P<str>"(?:[^"\\]|\\.)*")
    | (?P<word>[^\s{}();=,"]+)
    | (?P<punct>[{}();=,])
    """,
    re.S | re.X,
)

_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "r": "\r"}


def _unquote(s: str) -> str:
    body = s[1:-1]
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), m.group(1)), body)


def _tokens(text: str) -> List[Tuple[str, str]]:
    out = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise ValueError("pbxproj: unexpected character at offset %d" % pos)
        pos = m.end()
        kind = m.lastgroup
        if kind == "skip":
            continue
        val = m.group(kind)
        if kind == "str":
            val = _unquote(val)
            kind = "word"
        out.append((kind, val))
    return out


def parse_openstep(text: str) -> Any:
    toks = _tokens(text)
    pos = 0

    def value() -> Any:
        nonlocal pos
        kind, tok = toks[pos]
        pos += 1
        if kind == "word":
            return tok
        if tok == "{":
            d: Dict[str, Any] = {}
            while toks[pos][1] != "}":
                key = value()
                if toks[pos][1] != "=":
                    raise ValueError("pbxproj: expected '=' after %r" % key)
                pos += 1
                d[key] = value()
                if toks[pos][1] == ";":
                    pos += 1
            pos += 1
            return d
        if tok == "(":
            arr = []
            while toks[pos][1] != ")":
                arr.append(value())
                if toks[pos][1] == ",":
                    pos += 1
            pos += 1
            return arr
        raise ValueError("pbxproj: unexpected token %r" % tok)

    return value()


# --------------------------------------------------------------------------
# Build settings
# --------------------------------------------------------------------------

_VAR = re.compile(r"\$[({]([A-Za-z0-9_]+)(?::([A-Za-z0-9_,]+))?[)}]")


def _ident(value: str, rfc1034: bool = False) -> str:
    if rfc1034:
        return re.sub(r"[^A-Za-z0-9.-]", "-", value)
    out = re.sub(r"[^A-Za-z0-9_]", "_", value)
    if out[:1].isdigit():
        out = "_" + out
    return out


def expand(value: Any, settings: Dict[str, str], depth: int = 0) -> Any:
    """Expand $(VAR) references in a string (or, recursively, in a plist)."""
    if isinstance(value, dict):
        return {k: expand(v, settings, depth) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v, settings, depth) for v in value]
    if not isinstance(value, str) or "$" not in value or depth > 8:
        return value

    def sub(m: "re.Match[str]") -> str:
        name, mods = m.group(1), m.group(2) or ""
        if name not in settings:
            return m.group(0)
        v = expand(settings[name], settings, depth + 1)
        for mod in mods.split(","):
            if mod in ("c99extidentifier", "identifier"):
                v = _ident(v)
            elif mod == "rfc1034identifier":
                v = _ident(v, rfc1034=True)
            elif mod == "lower":
                v = v.lower()
            elif mod == "upper":
                v = v.upper()
        return v

    return _VAR.sub(sub, value)


def _layer(base: Dict[str, str], top: Dict[str, Any]) -> Dict[str, str]:
    """Put `top` over `base`, honouring $(inherited)."""
    out = dict(base)
    for key, val in top.items():
        if "[" in key:  # conditional setting (sdk=..., arch=...): ignore
            continue
        if isinstance(val, list):
            val = " ".join(str(v) for v in val)
        val = str(val)
        inherited = base.get(key, "")
        val = val.replace("$(inherited)", inherited).replace("${inherited}", inherited)
        out[key] = val.strip()
    return out


def read_xcconfig(path: Path, seen: Optional[set] = None) -> Dict[str, str]:
    seen = seen if seen is not None else set()
    if path in seen or not path.is_file():
        return {}
    seen.add(path)
    settings: Dict[str, str] = {}
    for raw in path.read_text(errors="replace").splitlines():
        line = raw.split("//", 1)[0].strip()
        m = re.match(r'#include\??\s+"([^"]+)"', line)
        if m:
            settings = _layer(settings, read_xcconfig(path.parent / m.group(1), seen))
            continue
        m = re.match(r"([A-Za-z0-9_]+(?:\[[^\]]*\])*)\s*=\s*(.*)$", line)
        if m:
            settings = _layer(settings, {m.group(1): m.group(2).rstrip(";").strip()})
    return settings


# --------------------------------------------------------------------------
# Project model
# --------------------------------------------------------------------------

APP_TYPES = {
    "com.apple.product-type.application",
    "com.apple.product-type.application.messages",
    "com.apple.product-type.application.watchapp2-container",
}
EXTENSION_TYPES = {
    "com.apple.product-type.app-extension",
    "com.apple.product-type.extensionkit-extension",
    "com.apple.product-type.app-extension.messages",
    "com.apple.product-type.app-extension.messages-sticker-pack",
    "com.apple.product-type.watchkit2-extension",
    "com.apple.product-type.application.watchapp2",
}


class Target:
    def __init__(self, project: "XcodeProject", oid: str, obj: Dict[str, Any]):
        self.project = project
        self.id = oid
        self.obj = obj
        self.name: str = obj.get("name", "")
        self.product_type: str = obj.get("productType", "")

    @property
    def is_app(self) -> bool:
        return self.product_type in APP_TYPES

    @property
    def is_extension(self) -> bool:
        return self.product_type in EXTENSION_TYPES

    def settings(self, config: str) -> Dict[str, str]:
        p = self.project
        proj_cfg = p.config_for(p.root_obj, config)
        tgt_cfg = p.config_for(self.obj, config)
        s = p.builtins()
        s.update({"TARGET_NAME": self.name, "CONFIGURATION": config})
        for cfg in (proj_cfg, tgt_cfg):
            if cfg is None:
                continue
            ref = cfg.get("baseConfigurationReference")
            if ref:
                path = p.file_path(ref)
                if path:
                    s = _layer(s, read_xcconfig(path))
            s = _layer(s, cfg.get("buildSettings", {}))
        s.setdefault("PRODUCT_NAME", self.name)
        s["PRODUCT_NAME"] = expand(s["PRODUCT_NAME"], s)
        s.setdefault("EXECUTABLE_NAME", s["PRODUCT_NAME"])
        s.setdefault("PRODUCT_MODULE_NAME", _ident(s["PRODUCT_NAME"]))
        s.setdefault("PRODUCT_BUNDLE_PACKAGE_TYPE", "APPL" if self.is_app else "XPC!")
        return s

    def _phase_files(self, isa: str) -> List[Path]:
        out = []
        for pid in self.obj.get("buildPhases", []):
            phase = self.project.objects.get(pid, {})
            if phase.get("isa") != isa:
                continue
            for bid in phase.get("files", []):
                ref = self.project.objects.get(bid, {}).get("fileRef")
                path = self.project.file_path(ref) if ref else None
                if path:
                    out.append(path)
        return out

    def synchronized_dirs(self) -> List[Tuple[Path, set]]:
        """Folders this target includes wholesale (Xcode 16+), with the
        relative paths excepted from membership."""
        out = []
        for gid in self.obj.get("fileSystemSynchronizedGroups", []):
            path = self.project.file_path(gid)
            if not path:
                continue
            group = self.project.objects.get(gid, {})
            excluded = set()
            for eid in group.get("exceptions", []):
                exc = self.project.objects.get(eid, {})
                if exc.get("target") == self.id:
                    excluded.update(exc.get("membershipExceptions", []))
            out.append((path, excluded))
        return out

    def resource_files(self) -> List[Path]:
        files = self._phase_files("PBXResourcesBuildPhase")
        for folder, excluded in self.synchronized_dirs():
            if folder.is_dir():
                for f in folder.rglob("*"):
                    rel = f.relative_to(folder).as_posix()
                    if rel not in excluded and not any(
                        rel.startswith(e.rstrip("/") + "/") for e in excluded
                    ):
                        files.append(f)
        return files

    def source_dirs(self) -> List[Path]:
        dirs = {p.parent for p in self._phase_files("PBXSourcesBuildPhase")}
        dirs.update(folder for folder, _ in self.synchronized_dirs())
        # Keep only top-most dirs.
        result: List[Path] = []
        for d in sorted(dirs, key=lambda x: len(x.parts)):
            if not any(d == r or r in d.parents for r in result):
                result.append(d)
        return result

    def info_plist(self, config: str) -> Tuple[Dict[str, Any], str]:
        """The Info.plist Xcode would produce for this target (best effort),
        and where it came from."""
        s = self.settings(config)
        plist: Dict[str, Any] = {}
        sources = []
        plist_file = s.get("INFOPLIST_FILE")
        if plist_file:
            path = self.project.root / expand(plist_file, s)
            if path.is_file():
                with path.open("rb") as fh:
                    plist = plistlib.load(fh)
                sources.append(str(path))
            else:
                sources.append("%s (missing)" % path)
        if s.get("GENERATE_INFOPLIST_FILE", "").upper() == "YES":
            sources.append("INFOPLIST_KEY_* build settings")
            generated = generated_info_keys(s)
            for key, val in generated.items():
                plist.setdefault(key, val)
        return expand(plist, s), " + ".join(sources) or "none"


def generated_info_keys(s: Dict[str, str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "CFBundleIdentifier": "$(PRODUCT_BUNDLE_IDENTIFIER)",
        "CFBundleExecutable": "$(EXECUTABLE_NAME)",
        "CFBundleName": "$(PRODUCT_NAME)",
    }
    if s.get("CURRENT_PROJECT_VERSION"):
        out["CFBundleVersion"] = "$(CURRENT_PROJECT_VERSION)"
    if s.get("MARKETING_VERSION"):
        out["CFBundleShortVersionString"] = "$(MARKETING_VERSION)"
    for key, val in s.items():
        if not key.startswith("INFOPLIST_KEY_"):
            continue
        name = key[len("INFOPLIST_KEY_"):]
        if name == "UIApplicationSceneManifest_Generation":
            if val.upper() == "YES":
                out["UIApplicationSceneManifest"] = {
                    "UIApplicationSupportsMultipleScenes":
                        s.get("INFOPLIST_KEY_UIApplicationSupportsMultipleScenes", "NO").upper() == "YES",
                    "_generated": True,
                }
        elif name == "UILaunchScreen_Generation":
            if val.upper() == "YES":
                out["UILaunchScreen"] = {}
        elif name.startswith("UISupportedInterfaceOrientations"):
            suffix = {"_iPhone": "", "_iPad": "~ipad"}.get(name[len("UISupportedInterfaceOrientations"):], "")
            out["UISupportedInterfaceOrientations" + suffix] = val.split()
        elif name.endswith("_Generation"):
            continue
        else:
            out[name] = val
    return out


class XcodeProject:
    def __init__(self, path: Path):
        self.path = path
        self.root = path.parent
        data = parse_openstep((path / "project.pbxproj").read_text(errors="replace"))
        self.objects: Dict[str, Dict[str, Any]] = data["objects"]
        self.root_obj = self.objects[data["rootObject"]]
        self._parents: Dict[str, str] = {}
        for oid, obj in self.objects.items():
            for child in obj.get("children", []) if isinstance(obj, dict) else []:
                self._parents[child] = oid
        self.targets = [
            Target(self, tid, self.objects[tid])
            for tid in self.root_obj.get("targets", [])
            if self.objects.get(tid, {}).get("isa") == "PBXNativeTarget"
        ]

    def builtins(self) -> Dict[str, str]:
        r = str(self.root)
        return {
            "SRCROOT": r, "SOURCE_ROOT": r, "PROJECT_DIR": r,
            "PROJECT_NAME": self.path.stem, "DEVELOPMENT_LANGUAGE": "en",
        }

    def configurations(self) -> List[str]:
        lst = self.objects.get(self.root_obj.get("buildConfigurationList", ""), {})
        return [self.objects[c].get("name", "") for c in lst.get("buildConfigurations", [])]

    def config_for(self, obj: Dict[str, Any], name: str) -> Optional[Dict[str, Any]]:
        lst = self.objects.get(obj.get("buildConfigurationList", ""), {})
        for cid in lst.get("buildConfigurations", []):
            cfg = self.objects.get(cid, {})
            if cfg.get("name") == name:
                return cfg
        return None

    def file_path(self, oid: Optional[str]) -> Optional[Path]:
        obj = self.objects.get(oid or "")
        if not obj:
            return None
        tree = obj.get("sourceTree", "<group>")
        path = obj.get("path", "")
        if tree == "<absolute>":
            return Path(path)
        if tree in ("SOURCE_ROOT", "SRCROOT"):
            return self.root / path
        if tree != "<group>":
            return None  # BUILT_PRODUCTS_DIR, SDKROOT, DEVELOPER_DIR ...
        parent = self._parents.get(oid or "")
        if parent is None or parent == self.root_obj.get("mainGroup"):
            base = self.root / self.objects.get(self.root_obj.get("mainGroup", ""), {}).get("path", "")
        else:
            base = self.file_path(parent)
            if base is None:
                return None
        return (base / path) if path else base


def find_projects(root: Path) -> List[Path]:
    """xcodeproj bundles under root, skipping vendored ones."""
    skip = {"Pods", "node_modules", "build", "DerivedData", ".build", ".git",
            ".claude", "Carthage", "SourcePackages"}
    found = []

    def walk(d: Path, depth: int) -> None:
        if depth > 3:
            return
        try:
            entries = sorted(d.iterdir())
        except OSError:
            return
        for e in entries:
            if e.suffix == ".xcodeproj" and (e / "project.pbxproj").is_file():
                found.append(e)
            elif e.is_dir() and e.name not in skip and not e.name.startswith(".") \
                    and e.suffix not in (".xcworkspace", ".xcassets", ".framework",
                                         ".xcframework", ".app", ".xcarchive"):
                walk(e, depth + 1)

    walk(root, 0)
    return found
