"""Check the iOS app bundle and executable in a Swiftgram build artifact."""

import argparse
from pathlib import PurePosixPath
import plistlib
import struct
from zipfile import BadZipFile, ZipFile


def verify_ipa(path, expected_version):
    with ZipFile(path) as archive:
        manifest = [
            PurePosixPath(name)
            for name in archive.namelist()
            if name.startswith("Payload/") and name.endswith(".app/Info.plist") and name.count("/") == 2
        ]
        if len(manifest) != 1:
            raise ValueError("Expected one top-level application bundle under Payload")
        if any(name.startswith("Payload/") and name.endswith("/embedded.mobileprovision")
               for name in archive.namelist()):
            raise ValueError("The IPA contains an embedded provisioning profile")

        metadata = plistlib.loads(archive.read(str(manifest[0])))
        if not isinstance(metadata, dict):
            raise ValueError("Invalid Info.plist")
        version = metadata.get("CFBundleShortVersionString")
        bundle_id = metadata.get("CFBundleIdentifier")
        executable = metadata.get("CFBundleExecutable")
        if version != expected_version:
            raise ValueError(f"Expected version {expected_version}, got {version!r}")
        if not isinstance(bundle_id, str) or not bundle_id:
            raise ValueError("Missing bundle identifier")
        if (not isinstance(executable, str) or executable in ("", ".", "..")
                or "/" in executable or "\\" in executable):
            raise ValueError("Invalid bundle executable name")

        try:
            with archive.open(str(manifest[0].with_name(executable))) as app:
                header = app.read(8)
        except KeyError as error:
            raise ValueError("Bundle executable is missing") from error

        if len(header) != 8 or struct.unpack("<II", header) != (0xFEEDFACF, 0x0100000C):
            raise ValueError("Expected a 64-bit ARM Mach-O executable")
        if bad_entry := archive.testzip():
            raise ValueError(f"ZIP CRC check failed for {bad_entry!r}")
    return bundle_id, version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ipa")
    parser.add_argument("version")
    args = parser.parse_args()
    try:
        bundle, version = verify_ipa(args.ipa, args.version)
    except (OSError, ValueError, BadZipFile, KeyError) as error:
        parser.exit(1, f"IPA verification failed: {error}\n")
    print(f"Verified {bundle} {version}, arm64")


if __name__ == "__main__":
    main()
