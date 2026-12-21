"""Copy-paste setup for the app page: how an Expo or bare React Native app points expo-updates at Relay.

Expo projects configure expo-updates in app.json. Bare React Native projects (no `expo prebuild`) set
the same options in their native files: Expo.plist on iOS and AndroidManifest.xml on Android. Key names
are from https://docs.expo.dev/versions/latest/sdk/updates/ ("Configuration for native projects").
"""

import json
from xml.sax.saxutils import escape

RUNTIME_VERSION = "1.0.0"
CHANNEL = "production"


def attr(value):
    """Escape a value for a double-quoted XML attribute."""
    return escape(value, {'"': "&quot;"})


def client_setup(manifest_url, runtime_version=RUNTIME_VERSION, channel=CHANNEL):
    """Plain-text snippets, keyed by where they go. Templates escape them for HTML."""
    headers = json.dumps({"expo-channel-name": channel}, separators=(",", ":"))

    app_json = json.dumps(
        {
            "expo": {
                "runtimeVersion": runtime_version,
                "updates": {"url": manifest_url, "requestHeaders": {"expo-channel-name": channel}},
            }
        },
        indent=2,
    )

    expo_plist = f"""\
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>EXUpdatesEnabled</key>
  <true/>
  <key>EXUpdatesURL</key>
  <string>{escape(manifest_url)}</string>
  <key>EXUpdatesRuntimeVersion</key>
  <string>{escape(runtime_version)}</string>
  <key>EXUpdatesRequestHeaders</key>
  <dict>
    <key>expo-channel-name</key>
    <string>{escape(channel)}</string>
  </dict>
  <key>EXUpdatesCheckOnLaunch</key>
  <string>ALWAYS</string>
  <key>EXUpdatesLaunchWaitMs</key>
  <integer>0</integer>
</dict>
</plist>
"""

    android_manifest = f"""\
<meta-data android:name="expo.modules.updates.ENABLED" android:value="true"/>
<meta-data android:name="expo.modules.updates.EXPO_UPDATE_URL" android:value="{attr(manifest_url)}"/>
<meta-data android:name="expo.modules.updates.EXPO_RUNTIME_VERSION" android:value="@string/expo_runtime_version"/>
<meta-data android:name="expo.modules.updates.UPDATES_CONFIGURATION_REQUEST_HEADERS_KEY" android:value="{attr(headers)}"/>
<meta-data android:name="expo.modules.updates.EXPO_UPDATES_CHECK_ON_LAUNCH" android:value="ALWAYS"/>
<meta-data android:name="expo.modules.updates.EXPO_UPDATES_LAUNCH_WAIT_MS" android:value="0"/>
"""

    android_strings = f'<string name="expo_runtime_version">{escape(runtime_version)}</string>\n'

    snippets = {
        "app_json": app_json,
        "expo_plist": expo_plist,
        "android_manifest": android_manifest,
        "android_strings": android_strings,
    }
    return {name: text.rstrip("\n") for name, text in snippets.items()}
