"""PrivacyInfo.xcprivacy: every required-reason API the code uses must be
declared with an approved reason. App Store Connect rejects uploads that
use one undeclared (ITMS-91053)."""

from __future__ import annotations

import plistlib
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core import ERROR, INFO, OK, WARNING, Context, Finding, Unit

CHECK = "privacy"

# Category -> label, approved reasons, source regexes, binary strings.
# Reasons: https://developer.apple.com/documentation/bundleresources/describing-use-of-required-reason-api
CATEGORIES: Dict[str, Dict[str, Any]] = {
    "NSPrivacyAccessedAPICategoryFileTimestamp": {
        "label": "file timestamp APIs",
        "reasons": {"DDA9.1", "C617.1", "3B52.1", "0A2A.1"},
        "suggest": "C617.1 (timestamps of files in the app container)",
        "source": [
            r"\b(?:NSFileCreationDate|NSFileModificationDate|NSURLCreationDateKey|"
            r"NSURLContentModificationDateKey|NSURLContentAccessDateKey|"
            r"NSURLAttributeModificationDateKey|NSURLAddedToDirectoryDateKey)\b",
            r"\.(?:creationDateKey|contentModificationDateKey|contentAccessDateKey|"
            r"attributeModificationDateKey|addedToDirectoryDateKey)\b",
            r"FileAttributeKey\.(?:creationDate|modificationDate)\b",
            r"\[\s*(?:FileAttributeKey)?\.(?:creationDate|modificationDate)\s*\]",
            r"(?<![\w.])(?:getattrlist|getattrlistbulk|fgetattrlist|getattrlistat|"
            r"fstatat|lstat|fstat|stat)\s*\(",
        ],
        "binary": ["_stat", "_fstat", "_lstat", "_fstatat", "_getattrlist", "_getattrlistbulk",
                   "_fgetattrlist", "_getattrlistat", "_stat$INODE64", "_fstat$INODE64",
                   "_lstat$INODE64", "_NSFileCreationDate", "_NSFileModificationDate",
                   "_NSURLCreationDateKey", "_NSURLContentModificationDateKey",
                   "_NSURLContentAccessDateKey", "_NSURLAttributeModificationDateKey",
                   "_NSURLAddedToDirectoryDateKey"],
    },
    "NSPrivacyAccessedAPICategorySystemBootTime": {
        "label": "system boot time APIs",
        "reasons": {"35F9.1", "8FFB.1", "3D61.1"},
        "suggest": "35F9.1 (measure elapsed time inside the app)",
        "source": [r"\bsystemUptime\b", r"\bmach_absolute_time\s*\("],
        "binary": ["systemUptime", "_mach_absolute_time"],
    },
    "NSPrivacyAccessedAPICategoryDiskSpace": {
        "label": "disk space APIs",
        "reasons": {"85F4.1", "E174.1", "7D9E.1", "B728.1"},
        "suggest": "E174.1 (check there is room before writing)",
        "source": [
            r"\b(?:volumeAvailableCapacityKey|volumeAvailableCapacityForImportantUsageKey|"
            r"volumeAvailableCapacityForOpportunisticUsageKey|volumeTotalCapacityKey|"
            r"NSFileSystemFreeSize|NSFileSystemSize|NSURLVolume\w*CapacityKey)\b",
            r"FileAttributeKey\.system(?:Free)?Size\b|\[\s*\.system(?:Free)?Size\s*\]",
            r"(?<![\w.])(?:statfs|statvfs|fstatfs|fstatvfs)\s*\(",
        ],
        "binary": ["_statfs", "_statvfs", "_fstatfs", "_fstatvfs", "_statfs$INODE64",
                   "_fstatfs$INODE64", "_NSFileSystemFreeSize", "_NSFileSystemSize",
                   "_NSURLVolumeAvailableCapacityKey",
                   "_NSURLVolumeAvailableCapacityForImportantUsageKey",
                   "_NSURLVolumeAvailableCapacityForOpportunisticUsageKey",
                   "_NSURLVolumeTotalCapacityKey"],
    },
    "NSPrivacyAccessedAPICategoryActiveKeyboards": {
        "label": "active keyboard APIs",
        "reasons": {"3EC4.1", "54BD.1"},
        "suggest": "3EC4.1 (custom keyboard app)",
        "source": [r"\bactiveInputModes\b"],
        "binary": ["activeInputModes"],
    },
    "NSPrivacyAccessedAPICategoryUserDefaults": {
        "label": "UserDefaults",
        "reasons": {"CA92.1", "1C8F.1", "C56D.1", "AC6B.1"},
        "suggest": "CA92.1 (data only this app reads and writes)",
        "source": [r"\b(?:NS)?UserDefaults\b", r"@AppStorage\b"],
        "binary": ["_OBJC_CLASS_$_NSUserDefaults"],
    },
}


def load_manifest(path: Path) -> Dict[str, Any]:
    with path.open("rb") as fh:
        data = plistlib.load(fh)
    if not isinstance(data, dict):
        raise ValueError("top level is not a dictionary")
    return data


def declared(manifest: Dict[str, Any]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for entry in manifest.get("NSPrivacyAccessedAPITypes") or []:
        if isinstance(entry, dict) and entry.get("NSPrivacyAccessedAPIType"):
            out.setdefault(entry["NSPrivacyAccessedAPIType"], []).extend(
                entry.get("NSPrivacyAccessedAPITypeReasons") or [])
    return out


def usage(unit: Unit) -> Dict[str, List[str]]:
    """category -> evidence (file:line or binary symbol) for APIs the unit uses."""
    found: Dict[str, List[str]] = {}
    for cat, spec in CATEGORIES.items():
        ev: List[str] = []
        if unit.sources:
            ev += unit.sources.search(spec["source"])
        if unit.bundle is not None:
            ev += ["%s: %s" % (unit.bundle.executable.name if unit.bundle.executable else unit.name, s)
                   for s in unit.bundle.references(spec["binary"])[:3]]
        if ev:
            found[cat] = ev
    return found


def _entry_snippet(cat: str) -> str:
    reason = CATEGORIES[cat]["suggest"].split()[0]
    return ("<dict><key>NSPrivacyAccessedAPIType</key><string>%s</string>"
            "<key>NSPrivacyAccessedAPITypeReasons</key><array><string>%s</string></array></dict>"
            % (cat, reason))


def check_unit(unit: Unit, out: List[Finding], third_party: bool = False) -> None:
    def f(sev: str, msg: str, **kw: Any) -> None:
        if third_party and sev == ERROR:
            sev = WARNING
        out.append(Finding(CHECK, sev, msg, unit=unit.label, **kw))

    used = usage(unit)
    manifest_path: Optional[Path] = unit.privacy_manifest
    if manifest_path is None:
        where = []
        hint = ""
        if unit.privacy_candidates:
            where = [str(p) for p in unit.privacy_candidates]
            hint = " A PrivacyInfo.xcprivacy exists but is not in this target's Copy Bundle " \
                   "Resources, so it won't ship."
        if used and third_party:
            cats = ", ".join(CATEGORIES[c]["label"] for c in used)
            f(WARNING, "Embedded framework uses %s but has no privacy manifest of its own. "
                       "Apple may report it (ITMS-91053/91061)." % cats,
              code="PF201", where=[e for ev in used.values() for e in ev[:1]],
              fix="Update the SDK to a version that ships PrivacyInfo.xcprivacy, or add one "
                  "to the framework declaring: " + ", ".join(used))
        elif used:
            cats = ", ".join(CATEGORIES[c]["label"] for c in used)
            f(ERROR, "No privacy manifest, but the code uses %s.%s" % (cats, hint),
              code="PF201", where=where + [e for ev in used.values() for e in ev[:1]],
              fix="Add PrivacyInfo.xcprivacy to the target (File > New > App Privacy) and "
                  "declare: " + "; ".join("%s with %s" % (c, CATEGORIES[c]["suggest"]) for c in used))
        elif unit.kind == "app" and not third_party:
            f(WARNING, "No privacy manifest.%s No required-reason API use was found, but "
                       "every app should ship one (tracking, collected data)." % hint,
              code="PF201", where=where,
              fix="Add PrivacyInfo.xcprivacy (File > New > App Privacy).")
        return

    try:
        manifest = load_manifest(manifest_path)
    except Exception as exc:  # noqa: BLE001 - report any parse failure
        f(ERROR, "PrivacyInfo.xcprivacy is not a valid property list: %s" % exc,
          code="PF202", where=[str(manifest_path)])
        return

    decl = declared(manifest)
    problems = False
    for cat, evidence in used.items():
        if cat not in decl:
            problems = True
            f(ERROR, "Uses %s but the privacy manifest doesn't declare %s. App Store Connect "
                     "rejects the upload (ITMS-91053)." % (CATEGORIES[cat]["label"], cat),
              code="PF203", where=[str(manifest_path)] + evidence,
              fix="Add to NSPrivacyAccessedAPITypes: %s (pick the reason that matches; "
                  "likely %s)." % (_entry_snippet(cat), CATEGORIES[cat]["suggest"]))
    for cat, reasons in decl.items():
        spec = CATEGORIES.get(cat)
        if spec is None:
            problems = True
            f(WARNING, "Unknown API category %r in the privacy manifest." % cat,
              code="PF204", where=[str(manifest_path)])
            continue
        if not reasons:
            problems = True
            f(ERROR, "%s is declared with no reasons." % cat, code="PF204",
              where=[str(manifest_path)], fix="Add a reason, likely %s." % spec["suggest"])
        bad = [r for r in reasons if r not in spec["reasons"]]
        if bad:
            problems = True
            f(ERROR, "%s has reason codes Apple doesn't list for it: %s (valid: %s)." % (
                cat, ", ".join(map(str, bad)), ", ".join(sorted(spec["reasons"]))),
              code="PF204", where=[str(manifest_path)])
        if cat not in used and unit.sources is not None and unit.bundle is None and not third_party:
            f(INFO, "Declares %s but no use was found in this target's own sources (may come "
                    "from a statically linked library: check the built app)." % cat,
              code="PF205", where=[str(manifest_path)])
    if manifest.get("NSPrivacyTracking") is True and not manifest.get("NSPrivacyTrackingDomains"):
        problems = True
        f(WARNING, "NSPrivacyTracking is true but NSPrivacyTrackingDomains is empty.",
          code="PF206", where=[str(manifest_path)])
    for key in ("NSPrivacyTracking", "NSPrivacyCollectedDataTypes", "NSPrivacyAccessedAPITypes"):
        if key not in manifest and not third_party:
            f(INFO, "Privacy manifest has no %s key." % key, code="PF207",
              where=[str(manifest_path)])
    if not problems:
        f(OK, "Privacy manifest covers the required-reason APIs found (%s)" % (
            ", ".join(CATEGORIES[c]["label"] for c in used) or "none used"))


def run(ctx: Context) -> List[Finding]:
    out: List[Finding] = []
    for unit in ctx.units:
        check_unit(unit, out, third_party=(unit.kind == "framework"))
    return out
