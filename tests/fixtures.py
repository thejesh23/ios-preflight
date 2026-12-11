"""Build tiny Xcode projects and fake .app bundles on disk for the tests."""

from __future__ import annotations

import json
import plistlib
import struct
import zlib
from pathlib import Path
from typing import Dict, Optional

PBXPROJ = """// !$*UTF8*$!
{
	archiveVersion = 1;
	classes = {
	};
	objectVersion = 77;
	objects = {
		A0000000000000000000000A /* App */ = {
			isa = PBXFileSystemSynchronizedRootGroup;
			path = App;
			sourceTree = "<group>";
		};
		A0000000000000000000000B = {
			isa = PBXGroup;
			children = (
				A0000000000000000000000A /* App */,
				A0000000000000000000000F /* Legacy */,
			);
			sourceTree = "<group>";
		};
		A0000000000000000000000F /* Legacy */ = {
			isa = PBXGroup;
			children = (
				A00000000000000000000010 /* PrivacyInfo.xcprivacy */,
			);
			path = Legacy;
			sourceTree = "<group>";
		};
		A00000000000000000000010 /* PrivacyInfo.xcprivacy */ = {isa = PBXFileReference; lastKnownFileType = text.xml; path = PrivacyInfo.xcprivacy; sourceTree = "<group>"; };
		A00000000000000000000011 /* PrivacyInfo.xcprivacy in Resources */ = {isa = PBXBuildFile; fileRef = A00000000000000000000010 /* PrivacyInfo.xcprivacy */; };
		A00000000000000000000012 /* Resources */ = {
			isa = PBXResourcesBuildPhase;
			buildActionMask = 2147483647;
			files = (
				%(legacy_resource)s
			);
			runOnlyForDeploymentPostprocessing = 0;
		};
		A0000000000000000000000C /* App */ = {
			isa = PBXNativeTarget;
			buildConfigurationList = A0000000000000000000000D;
			buildPhases = (
				A00000000000000000000012 /* Resources */,
			);
			fileSystemSynchronizedGroups = (
				A0000000000000000000000A /* App */,
			);
			name = App;
			productName = App;
			productType = "com.apple.product-type.application";
		};
		A00000000000000000000001 = {
			isa = PBXProject;
			buildConfigurationList = A00000000000000000000002;
			mainGroup = A0000000000000000000000B;
			targets = (
				A0000000000000000000000C /* App */,
			);
		};
		A00000000000000000000002 = {
			isa = XCConfigurationList;
			buildConfigurations = (
				A00000000000000000000003 /* Debug */,
				A00000000000000000000004 /* Release */,
			);
		};
		A00000000000000000000003 /* Debug */ = {
			isa = XCBuildConfiguration;
			buildSettings = {
				SDKROOT = iphoneos;
			};
			name = Debug;
		};
		A00000000000000000000004 /* Release */ = {
			isa = XCBuildConfiguration;
			buildSettings = {
				SDKROOT = iphoneos;
			};
			name = Release;
		};
		A0000000000000000000000D = {
			isa = XCConfigurationList;
			buildConfigurations = (
				A0000000000000000000000E /* Debug */,
				A00000000000000000000005 /* Release */,
			);
		};
		A0000000000000000000000E /* Debug */ = {
			isa = XCBuildConfiguration;
			buildSettings = {
%(debug)s
			};
			name = Debug;
		};
		A00000000000000000000005 /* Release */ = {
			isa = XCBuildConfiguration;
			buildSettings = {
%(release)s
			};
			name = Release;
		};
	};
	rootObject = A00000000000000000000001;
}
"""

DEFAULT_SETTINGS = {
    "ASSETCATALOG_COMPILER_APPICON_NAME": "AppIcon",
    "CURRENT_PROJECT_VERSION": "3",
    "GENERATE_INFOPLIST_FILE": "YES",
    "INFOPLIST_KEY_UIApplicationSceneManifest_Generation": "YES",
    "MARKETING_VERSION": "1.2",
    "PRODUCT_BUNDLE_IDENTIFIER": "com.example.app",
    "PRODUCT_NAME": "$(TARGET_NAME)",
    "TARGETED_DEVICE_FAMILY": "\"1,2\"",
}

SWIFTUI_APP = """import SwiftUI

@main
struct DemoApp: App {
    var body: some Scene { WindowGroup { Text("hi") } }
}
"""

UIKIT_APP = """import UIKit

@main
class AppDelegate: UIResponder, UIApplicationDelegate {
    var window: UIWindow?
}
"""

PRIVACY_DEFAULTS = {"NSPrivacyAccessedAPICategoryUserDefaults": ["CA92.1"]}


def png(width: int, height: int, alpha: bool = False) -> bytes:
    color_type, channels = (6, 4) if alpha else (2, 3)
    raw = b"".join(b"\x00" + b"\xff" * (width * channels) for _ in range(height))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def privacy_plist(categories: Optional[Dict[str, list]] = None, **extra) -> bytes:
    cats = PRIVACY_DEFAULTS if categories is None else categories
    data = {
        "NSPrivacyTracking": False,
        "NSPrivacyTrackingDomains": [],
        "NSPrivacyCollectedDataTypes": [],
        "NSPrivacyAccessedAPITypes": [
            {"NSPrivacyAccessedAPIType": c, "NSPrivacyAccessedAPITypeReasons": r}
            for c, r in cats.items()
        ],
    }
    data.update(extra)
    return plistlib.dumps(data)


def _settings_block(settings: Dict[str, str]) -> str:
    def q(v: str) -> str:
        return v if v.startswith('"') or v.replace(".", "").replace("_", "").isalnum() else '"%s"' % v.replace('"', '\\"')
    return "\n".join("\t\t\t\t%s = %s;" % (k, q(v)) for k, v in sorted(settings.items()))


def make_project(root: Path, *, settings: Optional[Dict[str, Optional[str]]] = None,
                 debug: Optional[Dict[str, Optional[str]]] = None,
                 sources: Optional[Dict[str, str]] = None,
                 info_plist: Optional[dict] = None,
                 privacy: Optional[bytes] = privacy_plist(),
                 legacy_privacy: bool = False,
                 icon: Optional[bytes] = None,
                 icon_contents: Optional[dict] = None,
                 extra_files: Optional[Dict[str, bytes]] = None) -> Path:
    """An Xcode 16-style project: App/ is a synchronized folder."""
    release = dict(DEFAULT_SETTINGS)
    for k, v in (settings or {}).items():
        if v is None:
            release.pop(k, None)
        else:
            release[k] = v
    dbg = dict(release)
    for k, v in (debug or {}).items():
        if v is None:
            dbg.pop(k, None)
        else:
            dbg[k] = v
    app = root / "App"
    app.mkdir(parents=True)
    for name, text in (sources if sources is not None else {"DemoApp.swift": SWIFTUI_APP}).items():
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        (app / name).write_text(text)
    if info_plist is not None:
        (app / "Info.plist").write_bytes(plistlib.dumps(info_plist))
    if privacy is not None:
        if legacy_privacy:
            (root / "Legacy").mkdir()
            (root / "Legacy" / "PrivacyInfo.xcprivacy").write_bytes(privacy)
        else:
            (app / "PrivacyInfo.xcprivacy").write_bytes(privacy)
    iconset = app / "Assets.xcassets" / "AppIcon.appiconset"
    iconset.mkdir(parents=True)
    (iconset / "Contents.json").write_text(json.dumps(icon_contents or {
        "images": [{"filename": "icon.png", "idiom": "universal", "platform": "ios",
                    "size": "1024x1024"}],
        "info": {"author": "xcode", "version": 1}}))
    (iconset / "icon.png").write_bytes(icon if icon is not None else png(1024, 1024))
    for name, data in (extra_files or {}).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    proj = root / "Demo.xcodeproj"
    proj.mkdir()
    (proj / "project.pbxproj").write_text(PBXPROJ % {
        "release": _settings_block(release), "debug": _settings_block(dbg),
        "legacy_resource": "A00000000000000000000011 /* PrivacyInfo.xcprivacy in Resources */,"
        if legacy_privacy else ""})
    return proj


def make_app(root: Path, *, info: Optional[dict] = None, symbols=(), privacy: Optional[bytes] = None,
             frameworks: Optional[Dict[str, dict]] = None, assets: bool = True) -> Path:
    """A fake built .app: Info.plist, a Mach-O-looking executable whose
    string table holds `symbols`, optional PrivacyInfo and frameworks."""
    app = root / "Demo.app"
    app.mkdir(parents=True)
    plist = {
        "CFBundleExecutable": "Demo", "CFBundleIdentifier": "com.example.app",
        "CFBundleShortVersionString": "1.2", "CFBundleVersion": "3",
        "DTSDKName": "iphoneos27.2", "UIDeviceFamily": [1],
        "CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconName": "AppIcon"}},
        "UIApplicationSceneManifest": {"UIApplicationSupportsMultipleScenes": False},
    }
    plist.update(info or {})
    for k in [k for k, v in plist.items() if v is None]:
        del plist[k]
    (app / "Info.plist").write_bytes(plistlib.dumps(plist))
    _exe(app / "Demo", symbols)
    if privacy is not None:
        (app / "PrivacyInfo.xcprivacy").write_bytes(privacy)
    if assets:
        (app / "Assets.car").write_bytes(b"not a real car")
    for name, spec in (frameworks or {}).items():
        fw = app / "Frameworks" / (name + ".framework")
        fw.mkdir(parents=True)
        (fw / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": name}))
        _exe(fw / name, spec.get("symbols", ()))
        if spec.get("privacy") is not None:
            (fw / "PrivacyInfo.xcprivacy").write_bytes(spec["privacy"])
    return app


def _exe(path: Path, symbols) -> None:
    body = b"\x00".join(s.encode() for s in symbols)
    path.write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 60 + body + b"\x00" * 8)
