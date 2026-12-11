"""App icon: the 1024 App Store icon must exist, be 1024x1024 and have no
alpha channel (ITMS-90717); the built app needs CFBundleIconName and the
icon sizes for each device family (ITMS-90713, ITMS-90022/90023)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core import ERROR, INFO, OK, WARNING, Context, Finding, Unit, png_info

CHECK = "icon"


def _find(unit: Unit, name: str, suffix: str) -> Optional[Path]:
    roots = unit.target.source_dirs() if unit.target else []
    roots = roots or [unit.root]
    for r in roots + [unit.root]:
        if not r.is_dir():
            continue
        for p in r.rglob(name + suffix):
            if not any(part in ("Pods", "node_modules", "build", "DerivedData", ".git", ".claude")
                       for part in p.parts):
                return p
    return None


def _families(unit: Unit) -> List[int]:
    fam = unit.settings.get("TARGETED_DEVICE_FAMILY", "1")
    return [int(x) for x in fam.replace(" ", "").split(",") if x.isdigit()]


def check_project(unit: Unit, out: List[Finding]) -> None:
    f = lambda sev, msg, **kw: out.append(Finding(CHECK, sev, msg, unit=unit.label, **kw))
    name = unit.settings.get("ASSETCATALOG_COMPILER_APPICON_NAME")
    if not name:
        if unit.info.get("CFBundleIcons") or unit.info.get("CFBundleIconFiles"):
            f(WARNING, "Icons are listed in Info.plist instead of an asset catalog; App Store "
                       "Connect requires CFBundleIconName from an asset catalog (ITMS-90713).",
              code="PF401", fix="Move the icon into Assets.xcassets/AppIcon.appiconset and set "
                                "ASSETCATALOG_COMPILER_APPICON_NAME = AppIcon.")
        else:
            f(ERROR, "No app icon: ASSETCATALOG_COMPILER_APPICON_NAME is not set.", code="PF401",
              fix="Add Assets.xcassets/AppIcon.appiconset with a 1024x1024 PNG and set "
                  "ASSETCATALOG_COMPILER_APPICON_NAME = AppIcon.")
        return

    composer = _find(unit, name, ".icon")
    if composer is not None:
        if (composer / "icon.json").is_file():
            f(OK, "Icon Composer icon %s (Xcode renders every size)" % composer.name)
        else:
            f(ERROR, "%s has no icon.json." % composer, code="PF402", where=[str(composer)])
        return

    iconset = _find(unit, name, ".appiconset")
    if iconset is None:
        f(ERROR, "ASSETCATALOG_COMPILER_APPICON_NAME is %r but no %s.appiconset (or .icon) "
                 "exists in the target's folders." % (name, name), code="PF402",
          fix="Create the icon set in the asset catalog, or fix the build setting.")
        return
    try:
        contents = json.loads((iconset / "Contents.json").read_text())
    except (OSError, ValueError) as exc:
        f(ERROR, "%s/Contents.json is unreadable: %s" % (iconset.name, exc), code="PF402",
          where=[str(iconset)])
        return

    images: List[Dict[str, Any]] = contents.get("images", [])
    problems = 0
    marketing = None
    for img in images:
        fn = img.get("filename")
        size = img.get("size", "")
        is_default = not img.get("appearances")
        if is_default and size == "1024x1024" and (
                img.get("idiom") == "ios-marketing"
                or (img.get("idiom") == "universal" and img.get("platform", "ios") == "ios")):
            marketing = img
        if not fn:
            continue
        path = iconset / fn
        if not path.is_file():
            problems += 1
            f(ERROR, "Icon %s (%s) is listed in Contents.json but the file is missing." % (fn, size),
              code="PF403", where=[str(iconset / "Contents.json")])
            continue
        info = png_info(path)
        if info is None:
            continue
        try:
            pts = float(size.split("x")[0])
            scale = float((img.get("scale") or "1x").rstrip("x"))
            want = int(round(pts * scale))
        except ValueError:
            continue
        if (info[0], info[1]) != (want, want):
            problems += 1
            f(ERROR, "Icon %s is %dx%d; the %s@%s slot needs %dx%d." % (
                fn, info[0], info[1], size, img.get("scale", "1x"), want, want),
              code="PF404", where=[str(path)])

    if marketing is None or not marketing.get("filename"):
        problems += 1
        f(ERROR, "No 1024x1024 App Store icon in %s." % iconset.name, code="PF405",
          where=[str(iconset)], fix="Add a 1024x1024 PNG without transparency to the icon set.")
    else:
        path = iconset / marketing["filename"]
        info = png_info(path)
        if info and info[2]:
            problems += 1
            f(ERROR, "The App Store icon %s has an alpha channel. App Store Connect rejects it "
                     "(ITMS-90717: icon can't be transparent or contain an alpha channel)." %
              marketing["filename"], code="PF406", where=[str(path)],
              fix="Flatten it onto an opaque background and save without alpha, e.g. "
                  "sips -s format jpeg in.png --out t.jpg && sips -s format png t.jpg --out in.png")

    single_size = marketing is not None and marketing.get("idiom") == "universal"
    if not single_size and marketing is not None:
        slots = {(i.get("idiom"), i.get("size"), i.get("scale")) for i in images if i.get("filename")}
        fam = _families(unit)
        need = []
        if 1 in fam:
            need.append((("iphone", "60x60", "2x"), "iPhone 120x120 (60pt@2x)", "ITMS-90022"))
        if 2 in fam:
            need.append((("ipad", "76x76", "2x"), "iPad 152x152 (76pt@2x)", "ITMS-90023"))
            need.append((("ipad", "83.5x83.5", "2x"), "iPad Pro 167x167 (83.5pt@2x)", "ITMS-90023"))
        for slot, label, itms in need:
            if slot not in slots:
                problems += 1
                f(ERROR, "Icon set has no %s icon (%s)." % (label, itms), code="PF407",
                  where=[str(iconset)],
                  fix="Fill the slot, or switch the set to Xcode's single 1024 'All Sizes' icon.")
    if not problems:
        f(OK, "%s: 1024x1024 App Store icon, opaque%s" % (
            iconset.name, ", single size" if single_size else ""))


def _assetutil(car: Path) -> Optional[List[Dict[str, Any]]]:
    try:
        res = subprocess.run(["xcrun", "--sdk", "iphoneos", "assetutil", "--info", str(car)],
                             capture_output=True, text=True, timeout=60)
        data = json.loads(res.stdout)
        return data if isinstance(data, list) else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def check_built(unit: Unit, out: List[Finding]) -> None:
    f = lambda sev, msg, **kw: out.append(Finding(CHECK, sev, msg, unit=unit.label, **kw))
    info = unit.info
    def icon_name(key: str) -> str:
        return ((info.get(key) or {}).get("CFBundlePrimaryIcon") or {}).get("CFBundleIconName", "")

    # iPad-only apps may carry the name only under CFBundleIcons~ipad.
    name = icon_name("CFBundleIcons") or icon_name("CFBundleIcons~ipad") \
        or info.get("CFBundleIconName")
    problems = 0
    if not name:
        problems += 1
        f(ERROR, "Info.plist has no CFBundleIconName (ITMS-90713); the icon didn't come "
                 "from an asset catalog.", code="PF408", where=[unit.info_source])
    families = info.get("UIDeviceFamily") or [1]
    if 2 in families and not info.get("CFBundleIcons~ipad"):
        problems += 1
        f(ERROR, "The app supports iPad but has no CFBundleIcons~ipad (ITMS-90023).",
          code="PF407", where=[unit.info_source])
    car = unit.bundle.path / "Assets.car" if unit.bundle else None
    if car is None or not car.is_file():
        problems += 1
        f(ERROR, "No Assets.car in the app: the asset catalog was not compiled in.",
          code="PF402")
    elif name:
        entries = _assetutil(car)
        if entries is None:
            f(INFO, "Couldn't run assetutil to inspect Assets.car; icon pixels not checked.",
              code="PF409")
        else:
            icons = [e for e in entries if e.get("Name") == name or (e.get("RenditionName") or "").startswith(name)]
            big = [e for e in icons if e.get("PixelWidth") == 1024]
            if not icons:
                problems += 1
                f(ERROR, "Assets.car has no %r icon." % name, code="PF405")
            elif any(e.get("Opaque") is False for e in big):
                problems += 1
                f(ERROR, "The 1024 icon in Assets.car is not opaque (ITMS-90717).", code="PF406")
    if not problems:
        f(OK, "CFBundleIconName %r, Assets.car present" % name)


def run(ctx: Context) -> List[Finding]:
    out: List[Finding] = []
    for unit in ctx.units:
        if unit.kind != "app":
            continue
        if unit.origin == "build":
            check_built(unit, out)
        else:
            check_project(unit, out)
    return out
