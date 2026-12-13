#!/bin/bash
# Only run inside a disposable macOS release job. The P12 contains both identities.
set -euo pipefail
: "${MAC_P12_BASE64:?}" "${MAC_P12_PASSWORD:?}" "${MAC_APP_IDENTITY:?}" "${MAC_INSTALLER_IDENTITY:?}"
: "${APPLE_ID:?}" "${APPLE_TEAM_ID:?}" "${APPLE_APP_PASSWORD:?}"
[[ "$MAC_APP_IDENTITY" == "Developer ID Application:"* && "$MAC_INSTALLER_IDENTITY" == "Developer ID Installer:"* ]]
scratch=$(mktemp -d "$RUNNER_TEMP/sign.XXXXXXXX")
keychain="$scratch/onemem.keychain-db"
cleanup() {
    security delete-keychain "$keychain" || true
    rm -f "$scratch/signing.p12"
}
trap cleanup EXIT
password=$(openssl rand -hex 24)
security create-keychain -p "$password" "$keychain"
security set-keychain-settings -lut 3600 "$keychain"
security unlock-keychain -p "$password" "$keychain"
security list-keychains -d user -s "$keychain" "$HOME/Library/Keychains/login.keychain-db"
printf '%s' "$MAC_P12_BASE64" | base64 -D > "$scratch/signing.p12"
security import "$scratch/signing.p12" -k "$keychain" -P "$MAC_P12_PASSWORD" -T /usr/bin/codesign -T /usr/bin/pkgbuild
security set-key-partition-list -S apple-tool:,apple: -s -k "$password" "$keychain" >/dev/null
export MAC_NOTARY_PROFILE="OneMem-${GITHUB_RUN_ID}"
xcrun notarytool store-credentials "$MAC_NOTARY_PROFILE" --apple-id "$APPLE_ID" --team-id "$APPLE_TEAM_ID" --password "$APPLE_APP_PASSWORD"
unset MAC_P12_BASE64 MAC_P12_PASSWORD APPLE_APP_PASSWORD
python deploy/desktop/build.py --target "$1" --release
