import contextlib
import io
import json
import plistlib
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from ios_preflight.cli import main
from ios_preflight.pbxproj import XcodeProject, parse_openstep

from fixtures import (UIKIT_APP, make_app, make_project, png, privacy_plist)


def run(*args, sdk=27):
    """Run the CLI with --json; return (exit code, findings). The installed
    Xcode's iOS SDK version is pinned so results don't depend on the host."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), mock.patch("ios_preflight.cli.sdk_major", return_value=sdk):
        code = main(["--json", "--no-archive-scan"] + [str(a) for a in args])
    data = json.loads(buf.getvalue())
    return code, [f for r in data["runs"] for f in r["findings"]]


def codes(findings, severity=None):
    return sorted({f["code"] for f in findings
                   if f.get("code") and (severity is None or f["severity"] == severity)})


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


class TestPbxproj(Base):
    def test_parses_openstep(self):
        data = parse_openstep('// c\n{ a = 1; b = ( x, "y z", ); c = { d = "q\\""; }; /* e */ }')
        self.assertEqual(data, {"a": "1", "b": ["x", "y z"], "c": {"d": 'q"'}})

    def test_settings_and_generated_plist(self):
        proj = XcodeProject(make_project(self.root))
        (target,) = proj.targets
        info, _ = target.info_plist("Release")
        self.assertEqual(info["CFBundleVersion"], "3")
        self.assertEqual(info["CFBundleShortVersionString"], "1.2")
        self.assertEqual(info["CFBundleIdentifier"], "com.example.app")
        self.assertTrue(info["UIApplicationSceneManifest"]["_generated"])

    def test_xcconfig_and_inherited(self):
        (self.root / "Base.xcconfig").write_text('MARKETING_VERSION = 2.0\n#include "More.xcconfig"\n')
        (self.root / "More.xcconfig").write_text("CURRENT_PROJECT_VERSION = 9 // comment\n")
        from ios_preflight.pbxproj import read_xcconfig
        s = read_xcconfig(self.root / "Base.xcconfig")
        self.assertEqual(s["MARKETING_VERSION"], "2.0")
        self.assertEqual(s["CURRENT_PROJECT_VERSION"], "9")


class TestHealthyProject(Base):
    def test_clean_swiftui_project_passes(self):
        make_project(self.root, sources={"DemoApp.swift": "import SwiftUI\n@main struct D: App {\n"
                                         "@AppStorage(\"x\") var x = 1\n var body: some Scene { WindowGroup {} } }\n"})
        code, findings = run(self.root)
        self.assertEqual(code, 0, findings)
        self.assertEqual(codes(findings, "error"), [])
        self.assertEqual({f["check"] for f in findings if f["severity"] == "ok"},
                         {"scene", "privacy", "usage", "icon", "version"})


class TestScene(Base):
    def test_uikit_without_manifest_is_error(self):
        # The MySunDose rejection: UIKit app delegate, no scene manifest.
        make_project(self.root, sources={"AppDelegate.swift": UIKIT_APP},
                     settings={"INFOPLIST_KEY_UIApplicationSceneManifest_Generation": None})
        code, findings = run(self.root, "--only", "scene")
        self.assertEqual(code, 1)
        self.assertEqual(codes(findings, "error"), ["PF101"])

    def test_uikit_without_manifest_older_sdk_is_warning(self):
        make_project(self.root, sources={"AppDelegate.swift": UIKIT_APP},
                     settings={"INFOPLIST_KEY_UIApplicationSceneManifest_Generation": None})
        code, findings = run(self.root, "--only", "scene", sdk=26)
        self.assertEqual(code, 0)
        self.assertEqual(codes(findings, "warning"), ["PF101"])
        self.assertIn("iOS 26 SDK", findings[0]["message"])

    def test_swiftui_without_manifest_is_warning(self):
        make_project(self.root, settings={"INFOPLIST_KEY_UIApplicationSceneManifest_Generation": None})
        code, findings = run(self.root, "--only", "scene")
        self.assertEqual(code, 0)
        self.assertEqual(codes(findings, "warning"), ["PF102"])

    def test_manifest_naming_missing_delegate(self):
        manifest = {"UIApplicationSceneManifest": {"UISceneConfigurations": {
            "UIWindowSceneSessionRoleApplication": [{
                "UISceneConfigurationName": "Default",
                "UISceneDelegateClassName": "$(PRODUCT_MODULE_NAME).SceneDelegate"}]}}}
        make_project(self.root, sources={"AppDelegate.swift": UIKIT_APP}, info_plist=manifest,
                     settings={"INFOPLIST_FILE": "App/Info.plist",
                               "INFOPLIST_KEY_UIApplicationSceneManifest_Generation": None})
        _, findings = run(self.root, "--only", "scene")
        self.assertEqual(codes(findings, "error"), ["PF103"])
        self.assertIn("App.SceneDelegate", findings[0]["message"])

    def test_manifest_with_delegate_passes(self):
        manifest = {"UIApplicationSceneManifest": {"UISceneConfigurations": {
            "UIWindowSceneSessionRoleApplication": [{
                "UISceneDelegateClassName": "$(PRODUCT_MODULE_NAME).SceneDelegate"}]}}}
        make_project(self.root, info_plist=manifest, sources={
            "AppDelegate.swift": UIKIT_APP,
            "SceneDelegate.swift": "import UIKit\nclass SceneDelegate: UIResponder, UIWindowSceneDelegate {}\n"},
            settings={"INFOPLIST_FILE": "App/Info.plist",
                      "INFOPLIST_KEY_UIApplicationSceneManifest_Generation": None})
        code, findings = run(self.root, "--only", "scene")
        self.assertEqual(code, 0, findings)

    def test_built_app_without_manifest(self):
        make_app(self.root, info={"UIApplicationSceneManifest": None})
        code, findings = run(self.root / "Demo.app", "--only", "scene")
        self.assertEqual(codes(findings, "error"), ["PF101"])

    def test_built_with_old_sdk_is_warning(self):
        make_app(self.root, info={"UIApplicationSceneManifest": None, "DTSDKName": "iphoneos26.2"})
        code, findings = run(self.root / "Demo.app", "--only", "scene")
        self.assertEqual(code, 0)
        self.assertEqual(codes(findings, "warning"), ["PF101"])


class TestPrivacy(Base):
    def test_undeclared_api_in_source(self):
        make_project(self.root, sources={
            "DemoApp.swift": "import SwiftUI\n@main struct D: App { var body: some Scene { WindowGroup {} } }\n",
            "Files.swift": "let up = ProcessInfo.processInfo.systemUptime\n"
                           "let a = try FileManager.default.attributesOfItem(atPath: p)[.modificationDate]\n"})
        code, findings = run(self.root, "--only", "privacy")
        self.assertEqual(code, 1)
        errs = [f for f in findings if f["code"] == "PF203"]
        self.assertEqual(len(errs), 2)
        self.assertTrue(any("SystemBootTime" in f["message"] for f in errs))
        self.assertTrue(any("FileTimestamp" in f["message"] for f in errs))
        self.assertTrue(any("Files.swift:1" in w for f in errs for w in f["where"]))

    def test_commented_out_code_is_ignored(self):
        make_project(self.root, sources={
            "DemoApp.swift": "import SwiftUI\n@main struct D: App { var body: some Scene { WindowGroup {} } }\n"
                             "// let u = UserDefaults.standard\n/* mach_absolute_time() */\n"},
            privacy=privacy_plist({}))
        code, findings = run(self.root, "--only", "privacy")
        self.assertEqual(code, 0, findings)

    def test_missing_manifest_with_use_is_error(self):
        make_project(self.root, privacy=None, sources={
            "DemoApp.swift": "import SwiftUI\n@main struct D: App { var body: some Scene { WindowGroup {} } }\n"
                             "let d = UserDefaults.standard\n"})
        code, findings = run(self.root, "--only", "privacy")
        self.assertEqual(codes(findings, "error"), ["PF201"])

    def test_manifest_not_in_target(self):
        make_project(self.root, privacy=None, extra_files={"Other/PrivacyInfo.xcprivacy": privacy_plist()},
                     sources={"DemoApp.swift": "import SwiftUI\n@main struct D: App {}\nlet d = UserDefaults.standard\n"})
        _, findings = run(self.root, "--only", "privacy")
        (err,) = [f for f in findings if f["code"] == "PF201"]
        self.assertIn("not in this target's Copy Bundle Resources", err["message"])

    def test_manifest_in_resources_phase(self):
        make_project(self.root, legacy_privacy=True,
                     sources={"DemoApp.swift": "import SwiftUI\n@main struct D: App {}\nlet d = UserDefaults.standard\n"})
        code, findings = run(self.root, "--only", "privacy")
        self.assertEqual(code, 0, findings)

    def test_bad_reason_code(self):
        make_project(self.root, privacy=privacy_plist({"NSPrivacyAccessedAPICategoryUserDefaults": ["35F9.1"]}))
        _, findings = run(self.root, "--only", "privacy")
        self.assertEqual(codes(findings, "error"), ["PF204"])

    def test_binary_scan_finds_static_sdk_use(self):
        make_app(self.root, symbols=["_OBJC_CLASS_$_NSUserDefaults", "_statfs"],
                 privacy=privacy_plist())
        code, findings = run(self.root / "Demo.app", "--only", "privacy")
        self.assertEqual(code, 1)
        (err,) = [f for f in findings if f["code"] == "PF203"]
        self.assertIn("DiskSpace", err["message"])

    def test_framework_without_manifest_is_warning(self):
        make_app(self.root, privacy=privacy_plist({}),
                 frameworks={"Vendor": {"symbols": ["_fstat"]}, "Good": {
                     "symbols": ["_fstat"],
                     "privacy": privacy_plist({"NSPrivacyAccessedAPICategoryFileTimestamp": ["C617.1"]})}})
        code, findings = run(self.root / "Demo.app", "--only", "privacy")
        self.assertEqual(code, 0)
        warn = [f for f in findings if f["severity"] == "warning"]
        self.assertEqual([f["unit"] for f in warn], ["Vendor.framework (framework)"])


class TestUsage(Base):
    def test_location_without_key(self):
        make_project(self.root, sources={
            "DemoApp.swift": "import SwiftUI\n@main struct D: App {}\n",
            "Loc.swift": "import CoreLocation\nlet m = CLLocationManager()\n"})
        code, findings = run(self.root, "--only", "usage")
        self.assertEqual(code, 1)
        (err,) = findings
        self.assertEqual(err["code"], "PF301")
        self.assertIn("NSLocationWhenInUseUsageDescription", err["fix"])

    def test_location_with_key(self):
        make_project(self.root, settings={
            "INFOPLIST_KEY_NSLocationWhenInUseUsageDescription":
                "Your location sets the sun angle for the forecast."},
            sources={"DemoApp.swift": "import SwiftUI\n@main struct D: App {}\nlet m = CLLocationManager()\n"})
        code, findings = run(self.root, "--only", "usage")
        self.assertEqual(code, 0, findings)

    def test_placeholder_and_short_strings(self):
        make_project(self.root, settings={
            "INFOPLIST_KEY_NSCameraUsageDescription": "TODO",
            "INFOPLIST_KEY_NSMicrophoneUsageDescription": "Mic"})
        _, findings = run(self.root, "--only", "usage")
        self.assertEqual(codes(findings, "warning"), ["PF302", "PF303"])

    def test_sdk_reference_in_framework_binary(self):
        # ITMS-90683: an SDK links the API even though the app never calls it.
        make_app(self.root, frameworks={"Ads": {"symbols": ["_OBJC_CLASS_$_ATTrackingManager"]}})
        # Linked but maybe never called: a warning, since App Store Connect
        # accepts such builds (MySunDose links PHAsset and LAContext via Expo).
        code, findings = run(self.root / "Demo.app", "--only", "usage")
        self.assertEqual(code, 0)
        (w,) = [f for f in findings if f["severity"] == "warning"]
        self.assertIn("NSUserTrackingUsageDescription", w["message"])
        self.assertIn("Ads.framework", w["message"])

    def test_photos_add_only(self):
        make_project(self.root, sources={"DemoApp.swift": "import SwiftUI\n@main struct D: App {}\n"
                                         "UIImageWriteToSavedPhotosAlbum(img, nil, nil, nil)\n"})
        _, findings = run(self.root, "--only", "usage")
        self.assertIn("NSPhotoLibraryAddUsageDescription", findings[0]["message"])


class TestIcons(Base):
    def test_alpha_icon(self):
        make_project(self.root, icon=png(1024, 1024, alpha=True))
        code, findings = run(self.root, "--only", "icon")
        self.assertEqual(codes(findings, "error"), ["PF406"])

    def test_wrong_size(self):
        make_project(self.root, icon=png(512, 512))
        _, findings = run(self.root, "--only", "icon")
        self.assertIn("PF404", codes(findings, "error"))

    def test_missing_icon_set(self):
        make_project(self.root, settings={"ASSETCATALOG_COMPILER_APPICON_NAME": "Missing"})
        _, findings = run(self.root, "--only", "icon")
        self.assertEqual(codes(findings, "error"), ["PF402"])

    def test_legacy_set_missing_ipad_sizes(self):
        make_project(self.root, icon_contents={"images": [
            {"filename": "icon.png", "idiom": "ios-marketing", "size": "1024x1024", "scale": "1x"},
            {"filename": "i120.png", "idiom": "iphone", "size": "60x60", "scale": "2x"}]},
            extra_files={"App/Assets.xcassets/AppIcon.appiconset/i120.png": png(120, 120)})
        _, findings = run(self.root, "--only", "icon")
        self.assertEqual(codes(findings, "error"), ["PF407"])
        self.assertEqual(len([f for f in findings if f["code"] == "PF407"]), 2)

    def test_built_app_without_icon_name(self):
        make_app(self.root, info={"CFBundleIcons": None})
        _, findings = run(self.root / "Demo.app", "--only", "icon")
        self.assertIn("PF408", codes(findings, "error"))

    def test_ipad_only_icon_name(self):
        make_app(self.root, info={"UIDeviceFamily": [2], "CFBundleIcons": None,
                                  "CFBundleIcons~ipad": {"CFBundlePrimaryIcon": {"CFBundleIconName": "AppIcon"}}})
        _, findings = run(self.root / "Demo.app", "--only", "icon")
        self.assertEqual(codes(findings, "error"), [])


class TestVersions(Base):
    def test_bad_format(self):
        make_project(self.root, settings={"MARKETING_VERSION": "1.0-beta", "CURRENT_PROJECT_VERSION": "1.2.3.4"})
        _, findings = run(self.root, "--only", "version")
        self.assertEqual(len([f for f in findings if f["code"] == "PF502"]), 2)

    def test_configurations_disagree(self):
        make_project(self.root, debug={"CURRENT_PROJECT_VERSION": "2"})
        code, findings = run(self.root, "--only", "version")
        self.assertEqual(code, 0)
        self.assertEqual(codes(findings, "warning"), ["PF504"])

    def test_hardcoded_plist_beats_setting(self):
        make_project(self.root, info_plist={"CFBundleVersion": "7", "CFBundleShortVersionString": "$(MARKETING_VERSION)"},
                     settings={"INFOPLIST_FILE": "App/Info.plist"})
        _, findings = run(self.root, "--only", "version")
        (w,) = [f for f in findings if f["code"] == "PF504"]
        self.assertIn("CFBundleVersion = 7", w["message"])

    def test_last_build(self):
        make_project(self.root)
        code, findings = run(self.root, "--only", "version", "--last-build", "3")
        self.assertEqual((code, codes(findings, "error")), (1, ["PF506"]))
        code, _ = run(self.root, "--only", "version", "--last-build", "2")
        self.assertEqual(code, 0)

    def test_earlier_archive_with_same_build(self):
        make_project(self.root)
        arch = self.root / "build" / "Demo.xcarchive"
        arch.mkdir(parents=True)
        (arch / "Info.plist").write_bytes(plistlib.dumps({"ApplicationProperties": {
            "CFBundleIdentifier": "com.example.app", "CFBundleShortVersionString": "1.2",
            "CFBundleVersion": "3"}}))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["--json", "--only", "version", str(self.root)])
        findings = json.loads(buf.getvalue())["runs"][0]["findings"]
        self.assertEqual(codes(findings, "warning"), ["PF505"])

    def test_expo_app_json_out_of_sync(self):
        ios = self.root / "ios"
        ios.mkdir()
        make_project(ios, info_plist={"CFBundleVersion": "1", "CFBundleShortVersionString": "1.0.0"},
                     settings={"INFOPLIST_FILE": "App/Info.plist"})
        (self.root / "app.json").write_text(json.dumps(
            {"expo": {"version": "1.0.0", "slug": "demo", "ios": {"buildNumber": "2"}}}))
        _, findings = run(self.root, "--only", "version")
        (w,) = [f for f in findings if f["code"] == "PF504"]
        self.assertIn("expo prebuild", w["message"])


class TestCli(Base):
    def test_incomplete_bundle(self):
        (self.root / "Broken.app").mkdir()
        with self.assertRaises(SystemExit) as cm:
            run(self.root / "Broken.app")
        self.assertIn("no Info.plist", str(cm.exception))

    def test_ipa(self):
        import zipfile
        make_app(self.root / "src", info={"UIApplicationSceneManifest": None})
        ipa = self.root / "Demo.ipa"
        with zipfile.ZipFile(ipa, "w") as z:
            for p in (self.root / "src").rglob("*"):
                z.write(p, "Payload/" + p.relative_to(self.root / "src").as_posix())
        code, findings = run(ipa, "--only", "scene")
        self.assertEqual(codes(findings, "error"), ["PF101"])

    def test_text_output(self):
        make_project(self.root)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["--no-archive-scan", str(self.root)])
        self.assertEqual(code, 0)
        self.assertIn("ready to upload", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
