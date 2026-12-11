# ios-preflight

Catch common App Store rejection causes before you upload an iOS app.

```
$ ios-preflight . build/MyApp.xcarchive
Project MyApp.xcodeproj (Release)

  MyApp (app)
    ✗ scene    PF101 No UIApplicationSceneManifest in Info.plist. Built with the iOS 27 SDK,
               a UIKit app without the UIScene life cycle is terminated at launch, and App
               Review rejects it as a crash on launch (Guideline 2.1).
    ✗ privacy  PF203 Uses system boot time APIs but the privacy manifest doesn't declare
               NSPrivacyAccessedAPICategorySystemBootTime. App Store Connect rejects the
               upload (ITMS-91053).
               at: MyApp/PrivacyInfo.xcprivacy, MyApp/Timer.swift:14
    ✓ usage    Purpose strings present for location
    ✓ icon     AppIcon.appiconset: 1024x1024 App Store icon, opaque, single size
    ! version  PF505 An archive of com.example.myapp already has build 4 (version 1.2) ...

2 errors, 1 warning
```

It reads the Xcode project directly (no `xcodebuild` run, no Xcode project
changes), or a built `.xcarchive`, `.app` or `.ipa`. Python 3.9+, no
dependencies. Exit code 1 when there are errors, so it can gate a release
script or CI.

## What it checks

| Check | Catches | Apple's message |
|---|---|---|
| `scene` | UIKit app with no `UIApplicationSceneManifest`; a manifest naming a scene delegate class that doesn't exist; a manifest with no configuration and no `configurationForConnecting` | Built with the iOS 27 SDK the app is killed at launch: "UIScene life cycle is required". Review: Guideline 2.1, crash on launch |
| `privacy` | No `PrivacyInfo.xcprivacy`, or one that isn't in the target's Copy Bundle Resources; required-reason APIs (file timestamps, boot time, disk space, active keyboards, UserDefaults) used but not declared; reason codes not valid for the category; tracking on with no domains | ITMS-91053 Missing API declaration |
| `usage` | Protected APIs (camera, microphone, photos, location, contacts, calendars, HealthKit, motion, Bluetooth, speech, Face ID, tracking, media library, HomeKit, NFC, Siri, local network...) used with no `NS…UsageDescription`; empty, placeholder or very short purpose strings | ITMS-90683 Missing purpose string; runtime crash; Guideline 5.1.1 |
| `icon` | No icon set; 1024 App Store icon missing, wrong size or with an alpha channel; icon files missing or the wrong pixel size; legacy sets missing iPhone 120 / iPad 152 / 167; built app with no `CFBundleIconName`, no `Assets.car`, non-opaque 1024 rendition | ITMS-90717, ITMS-90713, ITMS-90022, ITMS-90023 |
| `version` | Missing or malformed `CFBundleShortVersionString` / `CFBundleVersion`; extensions out of step with the app; Debug and Release disagreeing; Info.plist hardcoding a value that silently beats the build setting; Expo `app.json` out of sync with the native project; a build number already used by an earlier archive or not above `--last-build` | ITMS-90058, ITMS-90060, ITMS-90473, "bundle version must be higher than the previously uploaded version" |

## Project or build? Both.

- **Project** (`ios-preflight .`): reads `project.pbxproj`, xcconfig files
  and Info.plist, and scans the target's own Swift/Objective-C sources. Fast,
  points at file and line. It can't see code inside CocoaPods, Swift packages
  or prebuilt SDKs.
- **Build** (`ios-preflight build/MyApp.xcarchive`): reads the Info.plist
  that actually ships and scans every executable in the app (main binary,
  embedded frameworks, extensions) for the symbols and selectors Apple's
  upload scan looks for. This catches an SDK that calls `stat()` or links
  `ATTrackingManager` behind your back, and it's what React Native and Expo
  apps need, since their native modules are linked statically. A protected
  API that is only *linked* is a warning, not an error: Expo's `expo-image`
  links `PHAsset` and `expo-secure-store` links `LAContext`, and App Store
  Connect accepts those builds without the purpose strings.

Run the project check while you work and the build check on the archive
right before you upload:

```sh
ios-preflight .                                   # sources
xcodebuild ... -archivePath build/MyApp.xcarchive archive
ios-preflight build/MyApp.xcarchive --last-build 4 # what ships
```

The scene check can't prove the app launches. Launch the Release build on an
iOS 27 device or simulator before you submit; iOS 26 simulators don't
enforce the UIScene requirement.

## Install

```sh
git clone https://github.com/thejesh23/ios-preflight ~/Git/ios-preflight
ln -s ~/Git/ios-preflight/ios-preflight /usr/local/bin/ios-preflight
```

or `pip install .` for an `ios-preflight` command.

## Options

```
ios-preflight [PATH ...]           project folder, .xcodeproj, .xcarchive, .app or .ipa (default .)
  -c, --configuration NAME         build configuration to read (default Release)
  -t, --target NAME                only this app or extension target
  --only scene,privacy,...         run some checks
  --last-build N                   build number App Store Connect last accepted
  --archives DIR                   more folders holding earlier .xcarchives
  --no-archive-scan                don't compare with earlier archives
  --strict                         exit 1 on warnings too
  --json                           machine-readable output
  -v, --verbose                    also show info notes
```

Earlier archives are looked up in `~/Library/Developer/Xcode/Archives` and
the project's `build/` folder.

## Limits

Detection is pattern based: a source match can be a false positive (your own
type named `LAContext`), and APIs reached only through reflection or
JavaScript are invisible to the source scan; the build scan sees what is
linked. The reason codes and API lists follow Apple's documentation as of
iOS 27; Apple adds to them. App Review checks far more than this (metadata,
screenshots, sign-in, payments, Guideline 4.x); this covers the mechanical
causes that bounce an upload or crash the app at launch.

## Development

```sh
make test
```

The tests build small projects and fake `.app` bundles in a temp folder, so
they need neither Xcode nor macOS.
