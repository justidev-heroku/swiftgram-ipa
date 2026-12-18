#!/usr/bin/env bash
set -euo pipefail

source_dir=$(cd -- "${1:?Swiftgram source directory required}" && pwd)
artifact_dir=${2:?Artifact directory required}
script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$artifact_dir"
artifact_dir=$(cd -- "$artifact_dir" && pwd)
cd -- "$source_dir"

version=$(python3 -c 'import json; print(json.load(open("versions.json"))["app"])')
expected_xcode=$(python3 -c 'import json; print(json.load(open("versions.json"))["xcode"])')
actual_xcode=$(xcodebuild -version | awk '$1 == "Xcode" {print $2}')
if [[ "$expected_xcode" != "$actual_xcode" ]]; then
    printf 'Swiftgram requires Xcode %s. The runner has Xcode %s.\n' "$expected_xcode" "$actual_xcode" >&2
    exit 1
fi

uname -m
xcodebuild -version
df -h "$source_dir"
build_number=$((100000 + ${GITHUB_RUN_NUMBER:-1}))
configuration_path=$(mktemp "$artifact_dir/.build-config.XXXXXXXX")
trap 'rm -f -- "$configuration_path"' EXIT

python3 - "$configuration_path" <<'PY'
import json
from pathlib import Path
import sys

config = json.loads(Path("build-system/appstore-configuration.json").read_text())
if "sg_config" not in config:
    template = json.loads(Path("build-system/template_minimal_development_configuration.json").read_text())
    config["sg_config"] = template["sg_config"]
Path(sys.argv[1]).write_text(json.dumps(config))
PY

# With legacy signing disabled, the pinned rules only need to omit the
# profile-embedding step when the device target has no provisioning profile.
rules_dir=build-system/bazel-rules/rules_apple
profile_patch="$script_dir/optional-provisioning-profile.patch"
if ! (cd "$rules_dir" && git apply --reverse --check "$profile_patch") 2>/dev/null; then
    (cd "$rules_dir" && git apply "$profile_patch")
fi
signing_option='build --features=disable_legacy_signing'
if ! grep -Fxq -- "$signing_option" .bazelrc; then
    printf '\n%s\n' "$signing_option" >> .bazelrc
fi

python3 -u build-system/Make/Make.py \
    build \
    --configurationPath="$configuration_path" \
    --codesigningInformationPath=build-system/fake-codesigning \
    --configuration=release_arm64 \
    --disableProvisioningProfiles \
    --buildNumber="$build_number"

if [[ -f bazel-bin/Telegram/Swiftgram.ipa ]]; then
    built_ipa=bazel-bin/Telegram/Swiftgram.ipa
elif [[ -f bazel-bin/Telegram/Telegram.ipa ]]; then
    built_ipa=bazel-bin/Telegram/Telegram.ipa
else
    printf 'Bazel did not produce an IPA under bazel-bin/Telegram.\n' >&2
    exit 1
fi

python3 "$script_dir/verify_ipa.py" "$built_ipa" "$version"
cp "$built_ipa" "$artifact_dir/Swiftgram-$version.ipa"
shasum -a 256 "$artifact_dir/Swiftgram-$version.ipa"
