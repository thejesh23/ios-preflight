"""Turn a project or a built product into the Units the checks look at."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from .bundle import Product
from .core import SKIP_DIRS, SourceIndex, Unit
from .pbxproj import XcodeProject


def pick_configuration(proj: XcodeProject, wanted: str) -> str:
    configs = proj.configurations()
    if wanted in configs or not configs:
        return wanted
    return "Release" if "Release" in configs else configs[-1]


def _privacy_files(root: Path) -> List[Path]:
    out = []
    for p in root.rglob("PrivacyInfo.xcprivacy"):
        rel = p.relative_to(root).parts
        if any(part in SKIP_DIRS or part.endswith((".framework", ".xcframework", ".bundle"))
               for part in rel):
            continue
        out.append(p)
    return out


def units_from_project(xcodeproj: Path, configuration: str = "Release",
                       only_target: Optional[str] = None) -> Tuple[List[Unit], str]:
    proj = XcodeProject(xcodeproj)
    config = pick_configuration(proj, configuration)
    configs = proj.configurations()
    privacy_files = _privacy_files(proj.root)
    units: List[Unit] = []
    claimed = set()
    targets = [t for t in proj.targets if t.is_app or t.is_extension]
    if only_target:
        targets = [t for t in targets if t.name == only_target]
        if not targets:
            raise SystemExit("no app or extension target named %r in %s" % (only_target, xcodeproj))
    for t in targets:
        info, src = t.info_plist(config)
        resources = t.resource_files()
        manifest = next((p for p in resources
                         if p.name == "PrivacyInfo.xcprivacy" and p.is_file()), None)
        if manifest:
            claimed.add(manifest.resolve())
        dirs = t.source_dirs()
        units.append(Unit(
            name=t.name, kind="app" if t.is_app else "extension", origin="project",
            info=info, info_source=src, root=proj.root, privacy_manifest=manifest,
            sources=SourceIndex(dirs or [proj.root], proj.root), target=t,
            settings=t.settings(config),
            all_settings={c: t.settings(c) for c in configs},
        ))
    # A PrivacyInfo.xcprivacy that no target ships: point it out to the
    # target whose folder holds it (or the app).
    apps = [u for u in units if u.kind == "app"]
    for p in privacy_files:
        if p.resolve() in claimed:
            continue
        owner = next((u for u in units if u.privacy_manifest is None and u.target and any(
            d == p.parent or d in p.parents for d in u.target.source_dirs())), None)
        owner = owner or next((u for u in apps if u.privacy_manifest is None), None)
        if owner:
            owner.privacy_candidates.append(p)
    for u in units:
        if u.kind == "extension" and apps:
            u.parent = apps[0]
    return units, config


def units_from_product(path: Path) -> Tuple[List[Unit], Product]:
    prod = Product(path)
    app = prod.app
    root_unit = Unit(name=app.name, kind="app", origin="build", info=app.info,
                     info_source=str(app.path / "Info.plist"), root=app.path,
                     privacy_manifest=app.privacy_manifest, bundle=app)
    units = [root_unit]
    by_path = {app.path: root_unit}
    for b in app.walk():
        if b is app:
            continue
        parent = by_path.get(b.parent.path) if b.parent else root_unit
        u = Unit(name=b.name, kind=b.kind, origin="build", info=b.info,
                 info_source=str(b.path / "Info.plist"), root=b.path,
                 privacy_manifest=b.privacy_manifest, bundle=b, parent=parent)
        by_path[b.path] = u
        units.append(u)
    return units, prod


def sdk_major() -> Optional[int]:
    try:
        out = subprocess.run(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        return int(out.split(".")[0])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
