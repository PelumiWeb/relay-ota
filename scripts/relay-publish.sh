#!/usr/bin/env bash
# Publish an over-the-air update to a Relay server.
#
# Run it from the root of an Expo project, or of a bare React Native project that uses expo-updates.
# It runs `npx expo export`, zips the result with the app's public config and uploads it to Relay.
#
#   RELAY_URL=https://relay.example.com RELAY_KEY=relay_... \
#     ./relay-publish.sh --channel production --runtime-version 1.0.0 --message "Fix typo"
#
# Needs bash, node/npx, zip and curl.

set -euo pipefail

usage() {
    cat <<'EOF'
Usage: relay-publish.sh --runtime-version <version> [options]

Options:
  -r, --runtime-version <v>  Runtime version of the installed builds this update is for (required).
                             It must match runtimeVersion in app.json, or EXUpdatesRuntimeVersion and
                             expo_runtime_version in a bare project's native files.
  -c, --channel <name>       Channel to publish to (default: production).
  -m, --message <text>       Release message shown on the dashboard.
  -p, --platform <name>      ios, android or all (default: all).
      --no-expo-config       Don't include `npx expo config --type public` (Constants.expoConfig).
  -h, --help                 Show this help.

Environment:
  RELAY_URL   Your Relay server, e.g. https://relay.example.com
  RELAY_KEY   The app's upload key, made on the app's page in the dashboard.
EOF
}

fail() {
    echo "relay-publish: $*" >&2
    exit 1
}

channel="production"
runtime_version=""
message=""
platform="all"
include_expo_config=1

while [ $# -gt 0 ]; do
    case "$1" in
        -r|--runtime-version) [ $# -ge 2 ] || fail "$1 needs a value"; runtime_version="$2"; shift 2 ;;
        -c|--channel)         [ $# -ge 2 ] || fail "$1 needs a value"; channel="$2"; shift 2 ;;
        -m|--message)         [ $# -ge 2 ] || fail "$1 needs a value"; message="$2"; shift 2 ;;
        -p|--platform)        [ $# -ge 2 ] || fail "$1 needs a value"; platform="$2"; shift 2 ;;
        --no-expo-config)     include_expo_config=0; shift ;;
        -h|--help)            usage; exit 0 ;;
        *)                    usage >&2; fail "unknown option: $1" ;;
    esac
done

[ -n "${RELAY_URL:-}" ] || fail "set RELAY_URL to your Relay server, e.g. https://relay.example.com"
[ -n "${RELAY_KEY:-}" ] || fail "set RELAY_KEY to the app's upload key from the dashboard"
[ -n "$runtime_version" ] || fail "pass --runtime-version, the runtime version of the builds this update is for"
[ -f package.json ] || fail "run this from your app's root folder (no package.json here)"

case "$platform" in
    all)         platform_args=(--platform ios --platform android) ;;
    ios|android) platform_args=(--platform "$platform") ;;
    *)           fail "--platform must be ios, android or all" ;;
esac

for tool in npx node zip curl; do
    command -v "$tool" >/dev/null 2>&1 || fail "$tool is required but wasn't found"
done

work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT
dist="$work_dir/dist"

echo "Exporting the JavaScript bundle..."
npx expo export "${platform_args[@]}" --output-dir "$dist"

if [ "$include_expo_config" = 1 ]; then
    # Only include the config if it is valid JSON; a failed `expo config` would otherwise break the upload.
    if npx expo config --type public --json >"$work_dir/expoConfig.json" 2>/dev/null \
        && node -e 'JSON.parse(require("fs").readFileSync(process.argv[1], "utf8"))' "$work_dir/expoConfig.json" 2>/dev/null; then
        mv "$work_dir/expoConfig.json" "$dist/expoConfig.json"
    else
        echo "Note: couldn't read the app config with \`npx expo config\`; publishing without expoConfig.json." >&2
    fi
fi

(cd "$dist" && zip -qr "$work_dir/dist.zip" .)

echo "Uploading to ${RELAY_URL%/} (channel: $channel, runtime version: $runtime_version)..."
response="$work_dir/response.json"
status="$(curl -sS -o "$response" -w '%{http_code}' \
    -H "Authorization: Bearer $RELAY_KEY" \
    -F "file=@$work_dir/dist.zip;type=application/zip" \
    --form-string "channel=$channel" \
    --form-string "runtime_version=$runtime_version" \
    --form-string "message=$message" \
    "${RELAY_URL%/}/api/upload")" || fail "couldn't reach ${RELAY_URL%/}"

if [ "$status" != 201 ]; then
    echo "relay-publish: upload failed (HTTP $status):" >&2
    cat "$response" >&2
    echo >&2
    exit 1
fi

cat "$response"
echo
echo "Published. Installed apps on '$channel' download it on their next launch."
