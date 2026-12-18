import json
import os
from pathlib import Path
import plistlib
import struct
import subprocess
from zipfile import ZipFile

import pytest
import yaml

from scripts.verify_ipa import verify_ipa


ROOT = Path(__file__).resolve().parents[1]
HEADER = struct.pack("<II", 0xFEEDFACF, 0x0100000C)
METADATA = {
    "CFBundleIdentifier": "ph.telegra.Telegraph",
    "CFBundleExecutable": "Swiftgram",
    "CFBundleShortVersionString": "13.2.1",
}


def make_ipa(path, plist=METADATA, header=HEADER):
    with ZipFile(path, "w") as archive:
        archive.writestr("Payload/Swiftgram.app/Info.plist", plistlib.dumps(plist))
        if header is not None:
            archive.writestr("Payload/Swiftgram.app/Swiftgram", header)


def test_verifies_arm64_payload(tmp_path):
    ipa = tmp_path / "Swiftgram.ipa"
    make_ipa(ipa)
    assert verify_ipa(ipa, "13.2.1") == ("ph.telegra.Telegraph", "13.2.1")


def test_rejects_embedded_profile(tmp_path):
    ipa = tmp_path / "Swiftgram.ipa"
    make_ipa(ipa)
    with ZipFile(ipa, "a") as archive:
        archive.writestr("Payload/Swiftgram.app/PlugIns/Share.appex/embedded.mobileprovision", b"sample")
    with pytest.raises(ValueError, match="embedded provisioning profile"):
        verify_ipa(ipa, "13.2.1")


@pytest.mark.parametrize(
    ("plist", "header", "message"),
    [
        ({**METADATA, "CFBundleShortVersionString": "13.2.2"}, HEADER, "Expected version"),
        ({**METADATA, "CFBundleExecutable": ".."}, HEADER, "Invalid bundle executable name"),
        ({**METADATA, "CFBundleExecutable": "🐈/😸"}, HEADER, "Invalid bundle executable name"),
        ({**METADATA, "CFBundleExecutable": ""}, HEADER, "Invalid bundle executable name"),
        ([], HEADER, "Invalid Info.plist"),
        (METADATA, None, "Bundle executable is missing"),
        (METADATA, b"", "64-bit ARM"),
        (METADATA, struct.pack("<II", 0xFEEDFACF, 0x01000007), "64-bit ARM"),
    ],
)
def test_rejects_bad_bundle(tmp_path, plist, header, message):
    ipa = tmp_path / "Swiftgram.ipa"
    make_ipa(ipa, plist, header)
    with pytest.raises(ValueError, match=message):
        verify_ipa(ipa, "13.2.1")


def test_workflow_configured_for_pinned_macos_build():
    workflow = yaml.load(
        (ROOT / ".github/workflows/swiftgram-ipa.yml").read_text(), Loader=yaml.BaseLoader
    )
    job = workflow["jobs"]["build"]
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    assert job["runs-on"] == "xcode-27"
    assert job["env"]["DEVELOPER_DIR"].endswith("Xcode_27.1.app/Contents/Developer")
    checkout = job["steps"][1]["with"]
    assert checkout["repository"] == "Swiftgram/Telegram-iOS"
    assert checkout["ref"] == "b460f1d8948e725331b34981cc2a563aeeae97fd"
    assert checkout["submodules"] == "recursive"
    assert checkout["persist-credentials"] == "false"
    assert job["steps"][-1]["with"]["if-no-files-found"] == "error"
    subprocess.run(["bash", "-n", ROOT / "scripts/build-swiftgram.sh"], check=True)


@pytest.mark.parametrize("configured", [None, "публичное значение"])
def test_build_script_collects_output_from_bazel(tmp_path, configured):
    source = tmp_path / "upstream"
    make_dir = source / "build-system/Make"
    make_dir.mkdir(parents=True)
    (source / "versions.json").write_text('{"app":"13.2.1","xcode":"27.1"}')
    config = {"bundle_id": "ph.telegra.Telegraph"}
    if configured is not None:
        config["sg_config"] = configured
    (make_dir.parent / "appstore-configuration.json").write_text(json.dumps(config))
    (make_dir.parent / "template_minimal_development_configuration.json").write_text('{"sg_config":""}')
    (source / ".bazelrc").write_text("build --verbose_failures\n")
    partial = make_dir.parent / "bazel-rules/rules_apple/apple/internal/partials/provisioning_profile.bzl"
    partial.parent.mkdir(parents=True)
    partial.write_text(
        '        rule_label):\n'
        '    """Implementation for the provisioning profile partial."""\n\n'
        '    if not profile_artifact:\n'
        '        fail(\n'
        '            "\\n".join([\n'
        '                "ERROR: In {}:".format(str(rule_label)),\n'
        '                "Building for device, but no provisioning_profile attribute was set.",\n'
        '            ]),\n'
        '        )\n\n'
        '    # Create intermediate file with proper name for the binary.\n'
        '    intermediate_file = intermediates.file(\n'
    )
    (make_dir / "Make.py").write_text(
        "from pathlib import Path\n"
        "import json, shutil, sys\n"
        "assert '--configuration=release_arm64' in sys.argv\n"
        "assert '--disableProvisioningProfiles' in sys.argv\n"
        "assert 'build --features=disable_legacy_signing' in Path('.bazelrc').read_text()\n"
        f"assert 'return struct(bundle_files = [])' in Path({str(partial.relative_to(source))!r}).read_text()\n"
        "path = next(arg.split('=', 1)[1] for arg in sys.argv if arg.startswith('--configurationPath='))\n"
        f"assert json.loads(Path(path).read_text())['sg_config'] == {configured or ''!r}\n"
        "assert json.loads(Path(path).read_text())['bundle_id'] == 'ph.telegra.Telegraph'\n"
        "output = Path('bazel-bin/Telegram/Swiftgram.ipa')\n"
        "output.parent.mkdir(parents=True)\n"
        "shutil.copyfile('test.ipa', output)\n"
    )
    make_ipa(source / "test.ipa")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    xcodebuild = bin_dir / "xcodebuild"
    xcodebuild.write_text("#!/bin/sh\nprintf 'Xcode 27.1\\n'\n")
    xcodebuild.chmod(0o755)
    output = tmp_path / "artifacts"
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    result = subprocess.run(
        ["bash", ROOT / "scripts/build-swiftgram.sh", source, output],
        env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert (output / "Swiftgram-13.2.1.ipa").is_file()
    assert not list(output.glob(".build-config.*"))
