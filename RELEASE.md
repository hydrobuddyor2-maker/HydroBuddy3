# Releases

Agrinest NutriLab uses PyInstaller onedir packages. Windows publishes the onedir build
through a per-user installer and a portable ZIP; Linux publishes a portable
archive.

## Artifacts

| Platform | Artifact | Use |
| --- | --- | --- |
| Windows | `horticalc-vX.Y.Z-windows-setup.exe` | Recommended user download |
| Windows | `horticalc-vX.Y.Z-windows.zip` | Portable application directory |
| Linux x86_64 | `horticalc-vX.Y.Z-linux.tar.gz` | Portable application directory |

`Horticalc.exe` is not a standalone binary: it requires the other files in its
onedir application folder. The setup installs that folder under
`%LocalAppData%\Programs\Horticalc` without elevation. Updates and uninstall
preserve saved data and settings below `user/`. Updates clear only the embedded
WebView HTTP and code caches so new frontend assets load immediately. Uninstall
removes application files and `logs/`.

On a first install, Setup lets the user choose the destination and offers a
Start Menu shortcut (selected by default) plus an optional desktop shortcut.
The registered per-user install location is reused for later runs, including
when a conflicting `/DIR` argument is supplied. Those runs offer installation of
the bundled version or uninstall; installation preserves the user folder and
saved data, while uninstall removes the application and shortcuts but preserves
`user/`.

## Build locally

Install the release environment using the constraints file.

Linux:

```bash
PIP_CONSTRAINT=constraints-release.txt python -m pip install . pyinstaller
chmod +x scripts/packaging/build_linux.sh
./scripts/packaging/build_linux.sh
```

Windows PowerShell:

```powershell
$env:PIP_CONSTRAINT = "constraints-release.txt"
python -m pip install . pyinstaller
.\scripts\packaging\build_windows.ps1
.\scripts\packaging\build_windows_installer.ps1
```

The installer step requires Inno Setup 6. Set `ISCC_PATH` when `ISCC.exe` is not
in its standard installation directory. Build behavior is owned by
`scripts/packaging/horticalc.spec`, the platform build scripts, and
`scripts/packaging/horticalc.iss`.

Windows scripts check native command exit codes and stop on failed version
discovery, version-resource generation, packaging, or installer compilation.

The Linux application is written to `dist/horticalc/`; the Windows application
is written to `dist/Horticalc/`; and the installer is written to the repository
root. Launch `dist/horticalc/horticalc` or
`dist/Horticalc/Horticalc.exe` and perform the applicable checks from
[Before publishing](#before-publishing). A local build has no published checksum or
attestation and is not an official release artifact.

### Web and mobile packages

The [platform workflow](.github/workflows/p0-platform-apps.yml) pins Pyodide and
the WebAssembly wheels. Run its bundle job or use those inputs with
`python scripts/build_offline_web.py --distribution PYODIDE --wheelhouse WHEELS --output WEB_BUNDLE`.
Serve the complete output over HTTPS or loopback HTTP. The service worker
needs the first complete online load before the app can restart offline.

With JDK 21, the Android SDK, Node.js and the full Web bundle:

```bash
bash scripts/p0_mobile/build-android.sh WEB_BUNDLE NEW_PROJECT OUTPUT_DIRECTORY
```

The debug APK can be installed directly. The unsigned AAB is for a separate
release signing step. Updating an installed Android app in place requires
the same signing key as the installed copy.

For a paired iPhone registered with your Apple development team, sign in
to Xcode on the Mac and use the existing device build and install path:

```bash
bash scripts/p0_mobile/install-ios-device.sh WEB_BUNDLE TEAM_ID DEVICE_UDID HortiCalc.ipa
```

The optional IPA is exported after code signature verification and a
successful install and launch on the paired device. Its provisioning profile
limits which devices can install it. Simulator and unsigned iOS workflow
archives are build evidence and require a signed distribution path for use
on an iPhone.

## Release workflow

`.github/workflows/release.yml` builds both platforms, smoke-tests each packaged
application, verifies the Linux bundle boundary, exercises the Windows
installer, creates SHA-256 files and GitHub Artifact Attestations, and publishes
tagged assets only after required jobs pass.

Before tagging a release:

1. Update the package version in `src/horticalc/__init__.py`.
2. Add the matching `.github/release-notes/v<version>.md`.
3. Run `python scripts/check_release_version.py --tag v<version>` and the
   standard test suite.
4. Create the exact `v<version>` tag only after the reviewed commit is ready.

Routine releases do not require workflow or test edits. The tag supplies the
artifact version and release-note path; the version checker rejects mismatches.

Manual workflow builds use the short commit identifier in artifact names.
Tagged builds use the release tag.

## Verify a download

Compare the downloaded file with its published checksum.
Download the matching `horticalc-vX.Y.Z-windows-setup.exe.sha256`,
`horticalc-vX.Y.Z-windows.zip.sha256`, or Linux `.sha256` file beside the
artifact before running these commands.

Windows PowerShell:

```powershell
$file = ".\horticalc-vX.Y.Z-windows-setup.exe"
$expected = (Get-Content "$file.sha256").Split()[0]
$actual = (Get-FileHash -Algorithm SHA256 $file).Hash
if ($actual -ne $expected) { throw "Checksum mismatch: $file" }

$file = ".\horticalc-vX.Y.Z-windows.zip"
$expected = (Get-Content "$file.sha256").Split()[0]
$actual = (Get-FileHash -Algorithm SHA256 $file).Hash
if ($actual -ne $expected) { throw "Checksum mismatch: $file" }
```

Linux:

```bash
sha256sum -c horticalc-vX.Y.Z-linux.tar.gz.sha256
```

Verify GitHub Actions provenance with the GitHub CLI:

```bash
gh attestation verify horticalc-vX.Y.Z-windows-setup.exe --repo hydrobuddyor2-maker/HydroBuddy3
gh attestation verify horticalc-vX.Y.Z-windows.zip --repo hydrobuddyor2-maker/HydroBuddy3
gh attestation verify horticalc-vX.Y.Z-linux.tar.gz --repo hydrobuddyor2-maker/HydroBuddy3
```

Checksums and attestations do not provide Authenticode publisher identity.

## Before publishing

Automated Linux GUI tests cover Ubuntu 22.04/24.04, Debian 13, and Fedora 44.
Check the release candidates once more on clean Windows 10 and 11 systems and
Linux Mint 22.3. Open Calculator and Solver, copy a result, save a preference,
launch Horticalc a second time, and confirm that closing the window stops the
application cleanly.

If you contribute to Horticalc, especially to its launcher, dependencies, or
packaging, make sure your changes do not trigger basic Windows security
heuristics. Treat a new antivirus detection or quarantine as a code or packaging
regression to investigate, never as something users should work around by
disabling protection.

The supported runtime requirements and portable ZIP recovery procedure are in
[README.md](README.md#system-requirements-and-startup-help).

The desktop PyInstaller data list includes the pinned aqueous reactions, temperature data, single-product solubility references and material identity catalogue. These are packaged for offline chemical checks; the external reference engine is not a runtime dependency.
