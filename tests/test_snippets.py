import json
import plistlib
import xml.etree.ElementTree as ElementTree

from snippets import client_setup

URL = "https://relay.example.com/api/my-app/manifest?a=1&b=2"
ANDROID = "{http://schemas.android.com/apk/res/android}"


def android_meta_data(snippet):
    """{name: value} of the <meta-data> lines, parsed the way the Android build parses them."""
    root = ElementTree.fromstring(
        f'<application xmlns:android="http://schemas.android.com/apk/res/android">{snippet}</application>'
    )
    return {tag.get(ANDROID + "name"): tag.get(ANDROID + "value") for tag in root}


def test_app_json():
    config = json.loads(client_setup(URL)["app_json"])["expo"]
    assert config["runtimeVersion"] == "1.0.0"
    assert config["updates"] == {"url": URL, "requestHeaders": {"expo-channel-name": "production"}}


def test_expo_plist_is_valid_and_matches_app_json():
    plist = plistlib.loads(client_setup(URL, runtime_version="2.1", channel="beta")["expo_plist"].encode())
    assert plist["EXUpdatesEnabled"] is True
    assert plist["EXUpdatesURL"] == URL
    assert plist["EXUpdatesRuntimeVersion"] == "2.1"
    assert plist["EXUpdatesRequestHeaders"] == {"expo-channel-name": "beta"}


def test_android_manifest_and_strings():
    setup = client_setup(URL, runtime_version="2.1", channel="beta")
    meta = android_meta_data(setup["android_manifest"])
    assert meta["expo.modules.updates.ENABLED"] == "true"
    assert meta["expo.modules.updates.EXPO_UPDATE_URL"] == URL
    assert meta["expo.modules.updates.EXPO_RUNTIME_VERSION"] == "@string/expo_runtime_version"
    headers = meta["expo.modules.updates.UPDATES_CONFIGURATION_REQUEST_HEADERS_KEY"]
    assert json.loads(headers) == {"expo-channel-name": "beta"}

    string = ElementTree.fromstring(setup["android_strings"])
    assert string.get("name") == "expo_runtime_version" and string.text == "2.1"
