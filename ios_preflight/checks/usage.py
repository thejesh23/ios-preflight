"""Info.plist purpose strings. Touching protected data without one crashes the
app, and App Store Connect flags binaries that reference the APIs without
the key (ITMS-90683), even when the code path never runs (SDKs included)."""

from __future__ import annotations

import re
from typing import Any, Dict, List

from ..core import ERROR, OK, WARNING, Context, Finding, Unit

CHECK = "usage"

# (feature, keys: any one satisfies, source regexes, binary strings, severity)
RULES: List[Dict[str, Any]] = [
    {"what": "camera", "keys": ["NSCameraUsageDescription"],
     "source": [r"\bAVCaptureDevice\b(?!.*\.audio\b)", r"sourceType\s*[:=]\s*\.camera\b",
                r"\bVNDocumentCameraViewController\b", r"\bDataScannerViewController\b",
                r"\bAVCaptureSession\b"],
     "binary": ["_OBJC_CLASS_$_AVCaptureDevice", "_OBJC_CLASS_$_VNDocumentCameraViewController"]},
    {"what": "microphone", "keys": ["NSMicrophoneUsageDescription"],
     "source": [r"\bAVAudioRecorder\b", r"requestRecordPermission", r"requestAccess\(for:\s*\.audio\b",
                r"\.inputNode\b", r"\brecordPermission\b"],
     "binary": ["_OBJC_CLASS_$_AVAudioRecorder", "requestRecordPermission:",
                "requestRecordPermissionWithCompletionHandler:"]},
    {"what": "photo library (read)", "keys": ["NSPhotoLibraryUsageDescription"],
     "source": [r"\bPHAsset\.fetch", r"\bPHAssetCollection\.fetch",
                r"PHPhotoLibrary\.(?:requestAuthorization|authorizationStatus)\((?!for:\s*\.addOnly)"],
     "binary": ["_OBJC_CLASS_$_PHAsset", "_OBJC_CLASS_$_PHAssetCollection"]},
    {"what": "photo library (add)", "keys": ["NSPhotoLibraryAddUsageDescription", "NSPhotoLibraryUsageDescription"],
     "source": [r"\bUIImageWriteToSavedPhotosAlbum\b", r"\bUISaveVideoAtPathToSavedPhotosAlbum\b",
                r"\bPHAssetChangeRequest\b", r"\bPHAssetCreationRequest\b", r"for:\s*\.addOnly\b"],
     "binary": ["_UIImageWriteToSavedPhotosAlbum", "_UISaveVideoAtPathToSavedPhotosAlbum",
                "_OBJC_CLASS_$_PHAssetChangeRequest", "_OBJC_CLASS_$_PHAssetCreationRequest"]},
    {"what": "location", "keys": ["NSLocationWhenInUseUsageDescription"],
     "source": [r"\bCLLocationManager\b", r"\bCLLocationUpdate\b", r"\bCLMonitor\b"],
     "binary": ["_OBJC_CLASS_$_CLLocationManager"]},
    {"what": "location (always)", "keys": ["NSLocationAlwaysAndWhenInUseUsageDescription"],
     "source": [r"requestAlwaysAuthorization\s*\("],
     "binary": ["requestAlwaysAuthorization"]},
    {"what": "contacts", "keys": ["NSContactsUsageDescription"],
     "source": [r"\bCNContactStore\b"], "binary": ["_OBJC_CLASS_$_CNContactStore"]},
    {"what": "calendars/reminders",
     "keys": ["NSCalendarsFullAccessUsageDescription", "NSCalendarsWriteOnlyAccessUsageDescription",
              "NSCalendarsUsageDescription", "NSRemindersFullAccessUsageDescription",
              "NSRemindersUsageDescription"],
     "source": [r"\bEKEventStore\b"], "binary": ["_OBJC_CLASS_$_EKEventStore"]},
    {"what": "calendars (full access)", "keys": ["NSCalendarsFullAccessUsageDescription"],
     "source": [r"requestFullAccessToEvents"], "binary": []},
    {"what": "calendars (write only)", "keys": ["NSCalendarsWriteOnlyAccessUsageDescription",
                                                 "NSCalendarsFullAccessUsageDescription"],
     "source": [r"requestWriteOnlyAccessToEvents"], "binary": []},
    {"what": "reminders (full access)", "keys": ["NSRemindersFullAccessUsageDescription"],
     "source": [r"requestFullAccessToReminders"], "binary": []},
    {"what": "HealthKit", "keys": ["NSHealthShareUsageDescription", "NSHealthUpdateUsageDescription"],
     "source": [r"\bHKHealthStore\b"], "binary": ["_OBJC_CLASS_$_HKHealthStore"]},
    {"what": "HealthKit (read)", "keys": ["NSHealthShareUsageDescription"],
     "source": [r"\bread:\s*(?!nil\b|\[\s*\]|Set\(\s*\))\S"], "needs": r"\bHKHealthStore\b", "binary": []},
    {"what": "HealthKit (write)", "keys": ["NSHealthUpdateUsageDescription"],
     "source": [r"\btoShare:\s*(?!nil\b|\[\s*\]|Set\(\s*\))\S"], "needs": r"\bHKHealthStore\b", "binary": []},
    {"what": "motion & fitness", "keys": ["NSMotionUsageDescription"],
     "source": [r"\b(?:CMMotionActivityManager|CMPedometer|CMAltimeter|CMSensorRecorder|"
                r"CMFallDetectionManager|CMHeadphoneMotionManager)\b"],
     "binary": ["_OBJC_CLASS_$_CMMotionActivityManager", "_OBJC_CLASS_$_CMPedometer",
                "_OBJC_CLASS_$_CMAltimeter", "_OBJC_CLASS_$_CMHeadphoneMotionManager"]},
    {"what": "Bluetooth", "keys": ["NSBluetoothAlwaysUsageDescription"],
     "source": [r"\bCBCentralManager\b", r"\bCBPeripheralManager\b"],
     "binary": ["_OBJC_CLASS_$_CBCentralManager", "_OBJC_CLASS_$_CBPeripheralManager"]},
    {"what": "speech recognition", "keys": ["NSSpeechRecognitionUsageDescription"],
     "source": [r"\bSFSpeechRecognizer\b"], "binary": ["_OBJC_CLASS_$_SFSpeechRecognizer"]},
    {"what": "Face ID", "keys": ["NSFaceIDUsageDescription"],
     "source": [r"\bLAContext\b"], "binary": ["_OBJC_CLASS_$_LAContext"]},
    {"what": "tracking (ATT)", "keys": ["NSUserTrackingUsageDescription"],
     "source": [r"\bATTrackingManager\b"], "binary": ["_OBJC_CLASS_$_ATTrackingManager"]},
    {"what": "media library", "keys": ["NSAppleMusicUsageDescription"],
     "source": [r"\b(?:MPMediaLibrary|MPMediaQuery|MusicAuthorization)\b"],
     "binary": ["_OBJC_CLASS_$_MPMediaLibrary", "_OBJC_CLASS_$_MPMediaQuery"]},
    {"what": "HomeKit", "keys": ["NSHomeKitUsageDescription"],
     "source": [r"\bHMHomeManager\b"], "binary": ["_OBJC_CLASS_$_HMHomeManager"]},
    {"what": "NFC", "keys": ["NFCReaderUsageDescription"],
     "source": [r"\bNFC(?:NDEF|Tag|VAS)ReaderSession\b"],
     "binary": ["_OBJC_CLASS_$_NFCNDEFReaderSession", "_OBJC_CLASS_$_NFCTagReaderSession"]},
    {"what": "Siri", "keys": ["NSSiriUsageDescription"],
     "source": [r"requestSiriAuthorization"], "binary": ["requestSiriAuthorization:"]},
    {"what": "Nearby Interaction", "keys": ["NSNearbyInteractionUsageDescription"],
     "source": [r"\bNISession\b"], "binary": ["_OBJC_CLASS_$_NISession"]},
    {"what": "Focus status", "keys": ["NSFocusStatusUsageDescription"],
     "source": [r"\bINFocusStatusCenter\b"], "binary": ["_OBJC_CLASS_$_INFocusStatusCenter"]},
    {"what": "local network", "keys": ["NSLocalNetworkUsageDescription"],
     "source": [r"\b(?:NWBrowser|NetServiceBrowser|NWListener)\b", r"\bDNSServiceBrowse\b"],
     "binary": ["_OBJC_CLASS_$_NSNetServiceBrowser", "_DNSServiceBrowse"], "severity": WARNING},
]

PLACEHOLDER = re.compile(r"\b(?:todo|tbd|fixme|lorem|placeholder|description|xxx)\b|\$\(", re.I)


def check_unit(unit: Unit, info: Dict[str, Any], out: List[Finding], owner: str) -> List[str]:
    """Missing purpose strings for `unit`'s code, checked against `info`."""
    ok_features = []
    for rule in RULES:
        evidence: List[str] = []
        sev = rule.get("severity", ERROR)
        binary_only = False
        if unit.sources and rule["source"]:
            if "needs" not in rule or unit.sources.search([rule["needs"]], limit=1):
                evidence = unit.sources.search(rule["source"])
        if not evidence and unit.bundle is not None and rule["binary"]:
            hits = unit.bundle.references(rule["binary"])
            if hits:
                exe = unit.bundle.executable.name if unit.bundle.executable else unit.name
                evidence = ["%s: %s" % (exe, h) for h in hits[:3]]
                # Linked is not called: Expo's SDKs link PHAsset and LAContext
                # and App Store Connect still accepts the build. Warn only.
                sev = WARNING
                binary_only = True
        if not evidence:
            continue
        if any(str(info.get(k, "")).strip() for k in rule["keys"]):
            ok_features.append(rule["what"])
            continue
        keys = " / ".join(rule["keys"][:2]) + (" ..." if len(rule["keys"]) > 2 else "")
        if binary_only:
            msg = ("%s links %s APIs but Info.plist has no %s. If that code can run, the app "
                   "crashes on access, and App Store Connect may email ITMS-90683."
                   % (unit.name, rule["what"], keys))
        else:
            msg = ("Uses %s but Info.plist has no %s. The app crashes on first access, and "
                   "App Store Connect flags the binary (ITMS-90683)." % (rule["what"], keys))
        out.append(Finding(
            CHECK, sev, msg,
            unit=owner, code="PF301", where=evidence,
            fix="Add %s with a sentence saying why the app needs it, e.g. "
                "INFOPLIST_KEY_%s = \"...\" or the Info.plist key." % (rule["keys"][0], rule["keys"][0])))
    return ok_features


def quality(info: Dict[str, Any], owner: str, source: str, out: List[Finding]) -> None:
    for key, val in sorted(info.items()):
        if not (key.endswith("UsageDescription") or key == "NFCReaderUsageDescription"):
            continue
        text = str(val).strip()
        if not text:
            out.append(Finding(CHECK, ERROR, "%s is empty." % key, unit=owner, code="PF302",
                               where=[source], fix="Write what the app does with the access."))
        elif PLACEHOLDER.search(text):
            out.append(Finding(CHECK, ERROR if "$(" in text else WARNING,
                               "%s looks like a placeholder: %r" % (key, text), unit=owner,
                               code="PF302", where=[source],
                               fix="App Review rejects vague purpose strings (5.1.1): say what "
                                   "the app uses the data for."))
        elif len(text) < 20:
            out.append(Finding(CHECK, WARNING,
                               "%s is very short (%r). App Review rejects purpose strings that "
                               "don't explain the use (5.1.1)." % (key, text),
                               unit=owner, code="PF303", where=[source]))


def run(ctx: Context) -> List[Finding]:
    out: List[Finding] = []
    for unit in ctx.units:
        if unit.kind == "framework":
            continue  # checked against the app that embeds it
        found = check_unit(unit, unit.info, out, unit.label)
        for child in ctx.units:
            if child.kind == "framework" and child.parent is unit:
                found += check_unit(child, unit.info, out, unit.label)
        quality(unit.info, unit.label, unit.info_source, out)
        if not any(f.unit == unit.label and f.severity in (ERROR, WARNING) for f in out):
            msg = ("Purpose strings present for " + ", ".join(sorted(set(found)))) if found \
                else "No protected-data APIs found that need a purpose string"
            out.append(Finding(CHECK, OK, msg, unit=unit.label))
    return out
