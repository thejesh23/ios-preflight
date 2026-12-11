"""ios-preflight: catch common App Store rejection causes before you upload."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import __version__
from .bundle import is_product
from .checks import icons, privacy, scene, usage, versions
from .core import ERROR, INFO, OK, WARNING, Context, Finding
from .loader import sdk_major, units_from_product, units_from_project
from .pbxproj import find_projects

CHECKS: Dict[str, Callable[[Context], List[Finding]]] = {
    "scene": scene.run, "privacy": privacy.run, "usage": usage.run,
    "icon": icons.run, "version": versions.run,
}
MARK = {ERROR: "✗", WARNING: "!", INFO: "i", OK: "✓"}
COLOR = {ERROR: "31", WARNING: "33", INFO: "36", OK: "32"}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ios-preflight",
        description="Check an iOS project or build for common App Store rejection causes: "
                    "UIScene manifest, privacy manifest, purpose strings, icon, version/build.")
    p.add_argument("paths", nargs="*", default=["."], type=Path,
                   help="project folder, .xcodeproj, or built .xcarchive/.app/.ipa "
                        "(default: current folder). Give both a project and its archive "
                        "to check sources and the shipped binary.")
    p.add_argument("-c", "--configuration", default="Release",
                   help="build configuration to read (default: Release)")
    p.add_argument("-t", "--target", help="only this app or extension target")
    p.add_argument("--only", help="comma-separated checks to run: " + ",".join(CHECKS))
    p.add_argument("--last-build", metavar="N",
                   help="build number App Store Connect last accepted; the build must be higher")
    p.add_argument("--archives", action="append", type=Path, default=[], metavar="DIR",
                   help="more folders to look for earlier .xcarchives in")
    p.add_argument("--no-archive-scan", action="store_true",
                   help="don't compare with earlier archives")
    p.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("-v", "--verbose", action="store_true", help="also show info notes")
    p.add_argument("--version", action="version", version="%(prog)s " + __version__)
    return p


def _rel(s: str) -> str:
    try:
        p = Path(s.split(":")[0]) if s.startswith("/") else None
        if p is not None:
            r = os.path.relpath(s, os.getcwd())
            return r if not r.startswith("../../..") else s.replace(str(Path.home()), "~")
    except ValueError:
        pass
    return s


def _paint(text: str, sev: str, on: bool) -> str:
    return "\033[%sm%s\033[0m" % (COLOR[sev], text) if on else text


def main(argv: Optional[List[str]] = None) -> int:
    args = _parser().parse_args(argv)
    only = [c.strip() for c in args.only.split(",")] if args.only else list(CHECKS)
    unknown = [c for c in only if c not in CHECKS]
    if unknown:
        print("unknown check(s): %s" % ", ".join(unknown), file=sys.stderr)
        return 2

    runs = []  # (title, context, product)
    sdk = sdk_major()
    for path in args.paths:
        path = path.expanduser()
        if not path.exists():
            print("no such path: %s" % path, file=sys.stderr)
            return 2
        if is_product(path):
            units, prod = units_from_product(path)
            archive_dirs = [] if args.no_archive_scan else _archive_dirs(path.parent, args.archives)
            runs.append(("Build %s" % _rel(str(path)), Context(
                units, last_build=args.last_build, archive_dirs=archive_dirs,
                exclude_archive=path if path.suffix == ".xcarchive" else None), prod))
            continue
        projects = [path] if path.suffix == ".xcodeproj" else find_projects(path)
        if not projects:
            print("no .xcodeproj under %s (pass a project folder or a built .xcarchive/.app/.ipa)"
                  % path, file=sys.stderr)
            return 2
        for proj in projects:
            units, config = units_from_project(proj, args.configuration, args.target)
            if not units:
                continue
            archive_dirs = [] if args.no_archive_scan else _archive_dirs(proj.parent, args.archives)
            runs.append(("Project %s (%s)" % (_rel(str(proj)), config), Context(
                units, last_build=args.last_build, archive_dirs=archive_dirs, sdk_major=sdk), None))

    if not runs:
        print("nothing to check: no app targets found", file=sys.stderr)
        return 2

    report = []
    for title, ctx, prod in runs:
        findings: List[Finding] = []
        try:
            for name in only:
                findings += CHECKS[name](ctx)
        finally:
            if prod is not None:
                prod.close()
        report.append((title, ctx, findings))

    errors = sum(1 for _, _, fs in report for f in fs if f.severity == ERROR)
    warnings = sum(1 for _, _, fs in report for f in fs if f.severity == WARNING)
    if args.json:
        print(json.dumps({
            "version": __version__, "errors": errors, "warnings": warnings,
            "runs": [{"title": t, "findings": [f.as_dict() for f in fs]} for t, _, fs in report],
        }, indent=2))
    else:
        _print(report, args.verbose, sys.stdout.isatty() and not os.environ.get("NO_COLOR"))
        summary = "%d error%s, %d warning%s" % (errors, "" if errors == 1 else "s",
                                                warnings, "" if warnings == 1 else "s")
        sev = ERROR if errors else WARNING if warnings else OK
        print(_paint(summary + ("" if errors or warnings else ": ready to upload"), sev,
                     sys.stdout.isatty()))
    return 1 if errors or (args.strict and warnings) else 0


def _archive_dirs(project_root: Path, extra: List[Path]) -> List[Path]:
    dirs = [Path.home() / "Library/Developer/Xcode/Archives",
            project_root / "build", project_root.parent / "build"] + extra
    return [d for d in dirs if d.is_dir()]


def _print(report, verbose: bool, color: bool) -> None:
    order = list(CHECKS)
    for title, _ctx, findings in report:
        print(title)
        units = []
        for f in findings:
            if f.unit not in units:
                units.append(f.unit)
        for unit in units:
            print("\n  " + unit)
            mine = sorted((f for f in findings if f.unit == unit),
                          key=lambda f: (order.index(f.check), [ERROR, WARNING, INFO, OK].index(f.severity)))
            for f in mine:
                if f.severity == INFO and not verbose:
                    continue
                head = "%s %-8s" % (MARK[f.severity], f.check)
                code = (f.code + " ") if f.code and f.severity != OK else ""
                print("    " + _paint(head, f.severity, color) + " " + code + f.message)
                pad = " " * 15
                if f.where and f.severity != OK:
                    print(pad + "at: " + ", ".join(_rel(w) for w in f.where[:4]))
                if f.fix and f.severity in (ERROR, WARNING):
                    print(pad + "fix: " + f.fix)
        print()


if __name__ == "__main__":
    sys.exit(main())
