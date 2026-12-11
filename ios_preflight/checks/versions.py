"""Version and build number: valid formats (ITMS-90058/90060), extensions in
step with the app (ITMS-90473), the build number not already used, and the
value that ships actually being the one you bumped."""

from __future__ import annotations

import json
import plistlib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..core import ERROR, OK, WARNING, Context, Finding, Unit, version_tuple

CHECK = "version"
NUMERIC = re.compile(r"^\d+(\.\d+){0,2}$")


def _expo_config(root: Path) -> Tuple[Optional[Path], Dict[str, Any]]:
    for d in (root, root.parent):
        p = d / "app.json"
        if p.is_file():
            try:
                data = json.loads(p.read_text())
            except ValueError:
                return None, {}
            expo = data.get("expo", data) if isinstance(data, dict) else {}
            if isinstance(expo, dict) and ("ios" in expo or "sdkVersion" in expo or "slug" in expo):
                return p, expo
    return None, {}


def archives(dirs: List[Path], bundle_id: str, exclude: Optional[Path]) -> List[Tuple[str, str, Path]]:
    """(version, build, path) of existing archives of this bundle id."""
    out = []
    seen = set()
    for d in dirs:
        if not d.is_dir():
            continue
        for arch in list(d.glob("*.xcarchive")) + list(d.glob("*/*.xcarchive")):
            if arch in seen or (exclude and arch.resolve() == exclude.resolve()):
                continue
            seen.add(arch)
            try:
                with (arch / "Info.plist").open("rb") as fh:
                    props = plistlib.load(fh).get("ApplicationProperties", {})
            except (OSError, plistlib.InvalidFileException, ValueError):
                continue
            if props.get("CFBundleIdentifier") == bundle_id:
                out.append((str(props.get("CFBundleShortVersionString", "")),
                            str(props.get("CFBundleVersion", "")), arch))
    return out


def run(ctx: Context) -> List[Finding]:
    out: List[Finding] = []
    apps = [u for u in ctx.units if u.kind == "app"]
    for unit in ctx.units:
        if unit.kind == "framework":
            continue
        f = lambda sev, msg, u=unit, **kw: out.append(Finding(CHECK, sev, msg, unit=u.label, **kw))
        short = str(unit.info.get("CFBundleShortVersionString", "")).strip()
        build = str(unit.info.get("CFBundleVersion", "")).strip()
        problems = 0
        for key, val, setting, itms in (
                ("CFBundleShortVersionString", short, "MARKETING_VERSION", "ITMS-90060"),
                ("CFBundleVersion", build, "CURRENT_PROJECT_VERSION", "ITMS-90058")):
            if not val:
                problems += 1
                f(ERROR, "%s is missing." % key, code="PF501", where=[unit.info_source],
                  fix="Set %s (or the Info.plist key)." % setting)
            elif "$(" in val:
                problems += 1
                f(ERROR, "%s is %r: the build variable is not defined." % (key, val),
                  code="PF501", where=[unit.info_source], fix="Define %s." % setting)
            elif not NUMERIC.match(val):
                problems += 1
                f(ERROR, "%s %r must be one to three period-separated integers (%s)." %
                  (key, val, itms), code="PF502", where=[unit.info_source])

        # Extensions must match the app that contains them.
        if unit.kind == "extension" and apps:
            app = unit.parent or apps[0]
            for key in ("CFBundleShortVersionString", "CFBundleVersion"):
                a, e = str(app.info.get(key, "")), str(unit.info.get(key, ""))
                if a and e and a != e:
                    problems += 1
                    f(WARNING, "%s is %s here but %s in %s; App Store Connect flags the "
                               "mismatch (ITMS-90473)." % (key, e, a, app.name), code="PF503")

        if unit.origin == "project":
            problems += _project_checks(unit, short, build, f)

        if unit.kind == "app" and build and NUMERIC.match(build):
            bid = str(unit.info.get("CFBundleIdentifier", ""))
            if ctx.last_build is not None:
                if version_tuple(build) <= version_tuple(ctx.last_build):
                    problems += 1
                    f(ERROR, "Build %s is not higher than the last uploaded build %s; App Store "
                             "Connect rejects it." % (build, ctx.last_build), code="PF506",
                      fix="Bump CURRENT_PROJECT_VERSION (every configuration).")
            elif bid and "$(" not in bid:
                prior = archives(ctx.archive_dirs, bid, ctx.exclude_archive)
                clash = [p for p in prior if version_tuple(p[1]) >= version_tuple(build)]
                if clash:
                    v, b, path = max(clash, key=lambda p: version_tuple(p[1]))
                    problems += 1
                    f(WARNING, "An archive of %s already has build %s (version %s). If it was "
                               "uploaded, this build %s will be rejected: build numbers must "
                               "go up." % (bid, b, v, build), code="PF505", where=[str(path)],
                      fix="Bump the build number, or pass --last-build N with the number App "
                          "Store Connect last accepted.")
        if not problems:
            f(OK, "Version %s (%s)" % (short, build))
    return out


def _project_checks(unit: Unit, short: str, build: str, f) -> int:
    problems = 0
    s = unit.settings
    # Debug and Release (and any other configuration) should agree.
    for setting in ("MARKETING_VERSION", "CURRENT_PROJECT_VERSION"):
        vals = {cfg: st.get(setting) for cfg, st in unit.all_settings.items() if st.get(setting)}
        if len(set(vals.values())) > 1:
            problems += 1
            f(WARNING, "%s differs between configurations: %s." % (
                setting, ", ".join("%s=%s" % kv for kv in sorted(vals.items()))),
              code="PF504", fix="Set it to the same value in every configuration.")
    # A hardcoded Info.plist value silently beats the build setting. (Expo's
    # prebuild writes Info.plist from app.json on purpose: checked below.)
    expo_path, expo = _expo_config(unit.root)
    for key, setting, val in (("CFBundleVersion", "CURRENT_PROJECT_VERSION", build),
                              ("CFBundleShortVersionString", "MARKETING_VERSION", short)):
        bs = s.get(setting)
        if bs and val and val != bs and not expo_path:
            problems += 1
            f(WARNING, "Info.plist hardcodes %s = %s, but %s = %s. The Info.plist value ships; "
                       "bumping the build setting does nothing." % (key, val, setting, bs),
              code="PF504", where=[unit.info_source],
              fix="Use $(%s) in Info.plist, or keep both in step." % setting)
    if unit.kind == "app":
        path = expo_path
        if path:
            ios = expo.get("ios") or {}
            want_build = str(ios.get("buildNumber", "")) or None
            want_ver = str(expo.get("version", "")) or None
            for key, want, val, src in (("CFBundleVersion", want_build, build, "ios.buildNumber"),
                                        ("CFBundleShortVersionString", want_ver, short, "version")):
                if want and val and want != val:
                    problems += 1
                    f(WARNING, "app.json %s is %s but the native project has %s %s. Run "
                               "`npx expo prebuild` (or edit both) before archiving." % (
                                   src, want, key, val), code="PF504", where=[str(path)])
    return problems
