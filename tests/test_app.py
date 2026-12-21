import io
import os
import re
import sqlite3
import zipfile

from conftest import BUNDLE_V1, BUNDLE_V2, Dashboard, export_zip, manifest, parse_multipart
from protocol import file_hashes


def count(app, table):
    with sqlite3.connect(app.config["DATABASE"]) as db:
        return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def stored_files(app):
    storage = app.config["STORAGE_DIR"]
    return os.listdir(storage) if os.path.isdir(storage) else []


def assert_protocol_headers(response):
    assert response.headers["expo-protocol-version"] == "1"
    assert response.headers["expo-sfv-version"] == "0"
    assert response.headers["cache-control"] == "private, max-age=0"


def test_creating_an_app_creates_default_channels(app, dashboard):
    page = dashboard.client.get("/apps/demo").get_data(as_text=True)
    assert "production" in page and "staging" in page
    assert "http://localhost/api/demo/manifest" in page


def test_upload_then_manifest_and_assets(app, dashboard):
    response = dashboard.upload(export_zip())
    assert response.status_code == 302

    response = manifest(dashboard.client)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("multipart/mixed; boundary=")
    assert_protocol_headers(response)
    body = parse_multipart(response)["manifest"]
    assert body["runtimeVersion"] == "1.0.0"

    # The bundle served at launchAsset.url hashes to launchAsset.hash, as the phone checks.
    launch = body["launchAsset"]
    asset = dashboard.client.get(launch["url"].removeprefix("http://localhost"))
    assert asset.status_code == 200
    assert asset.data == BUNDLE_V1
    assert file_hashes(asset.data)[1] == launch["hash"]
    assert asset.headers["content-type"].startswith("application/javascript")
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"

    [icon] = body["assets"]
    assert icon["fileExtension"] == ".png" and icon["contentType"] == "image/png"
    icon_response = dashboard.client.get(icon["url"].removeprefix("http://localhost"))
    assert file_hashes(icon_response.data)[1] == icon["hash"]


def test_each_platform_gets_its_own_update(app, dashboard):
    dashboard.upload(export_zip())
    ios = parse_multipart(manifest(dashboard.client, platform="ios"))["manifest"]
    android = parse_multipart(manifest(dashboard.client, platform="android"))["manifest"]
    assert ios["id"] != android["id"]
    assert ios["createdAt"] == android["createdAt"]


def test_json_response_when_multipart_not_accepted(app, dashboard):
    dashboard.upload(export_zip())
    response = manifest(dashboard.client, accept="application/expo+json")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/expo+json"
    assert response.get_json()["runtimeVersion"] == "1.0.0"
    assert manifest(dashboard.client, accept="text/html").status_code == 406


def test_no_update_is_204_with_protocol_headers(app, dashboard):
    dashboard.upload(export_zip())
    for response in [
        manifest(dashboard.client, runtime_version="2.0.0"),  # wrong runtime version
        manifest(dashboard.client, channel="staging"),        # channel with no releases
        manifest(dashboard.client, channel="nope"),           # no such channel
    ]:
        assert response.status_code == 204
        assert response.data == b""
        assert "content-type" not in response.headers
        assert_protocol_headers(response)


def test_bad_requests(app, dashboard):
    response = manifest(dashboard.client, platform="web")
    assert response.status_code == 400
    assert_protocol_headers(response)
    assert manifest(dashboard.client, platform=None).status_code == 400
    assert manifest(dashboard.client, runtime_version=None).status_code == 400
    assert manifest(dashboard.client, slug="missing").status_code == 404
    assert dashboard.client.get("/api/assets/" + "0" * 64).status_code == 404
    assert dashboard.client.get("/api/assets/..%2Fapp.py").status_code == 404


def test_newest_release_wins(app, dashboard):
    dashboard.upload(export_zip(BUNDLE_V1), message="v1")
    dashboard.upload(export_zip(BUNDLE_V2), message="v2")
    body = parse_multipart(manifest(dashboard.client))["manifest"]
    assert body["launchAsset"]["hash"] == file_hashes(BUNDLE_V2)[1]


def test_rollback_republishes_the_old_release(app, dashboard):
    dashboard.upload(export_zip(BUNDLE_V1), message="v1")
    v1 = parse_multipart(manifest(dashboard.client))["manifest"]
    dashboard.upload(export_zip(BUNDLE_V2), message="v2")
    v2 = parse_multipart(manifest(dashboard.client))["manifest"]
    files_before = sorted(stored_files(app))

    response = dashboard.client.post(f"/apps/demo/rollback/{v1['id']}")
    assert response.status_code == 302

    rolled_back = parse_multipart(manifest(dashboard.client))["manifest"]
    assert rolled_back["id"] not in (v1["id"], v2["id"])
    assert rolled_back["createdAt"] > v2["createdAt"]
    assert rolled_back["launchAsset"]["hash"] == v1["launchAsset"]["hash"]
    assert rolled_back["assets"] == v1["assets"]
    assert sorted(stored_files(app)) == files_before  # nothing re-uploaded

    # Both platforms of the v1 release were republished.
    ios = parse_multipart(manifest(dashboard.client, platform="ios"))["manifest"]
    assert ios["launchAsset"]["hash"] == v1["launchAsset"]["hash"]

    page = dashboard.client.get("/apps/demo").get_data(as_text=True)
    assert "Rollback: republished the release from" in page


def test_pausing_a_channel_stops_updates(app, dashboard):
    dashboard.upload(export_zip())
    dashboard.client.post("/apps/demo/channels/production/pause")
    assert manifest(dashboard.client).status_code == 204
    dashboard.client.post("/apps/demo/channels/production/pause")
    assert manifest(dashboard.client).status_code == 200


def test_checks_are_counted_per_release(app, dashboard):
    dashboard.upload(export_zip())
    for _ in range(3):
        manifest(dashboard.client)
    manifest(dashboard.client, runtime_version="9.9.9")  # 204s aren't counted
    assert count(app, "checks") == 3
    page = dashboard.client.get("/apps/demo").get_data(as_text=True)
    assert "<td>3</td>" in page


def test_bad_uploads_store_nothing(app, dashboard):
    no_metadata = io.BytesIO()
    with zipfile.ZipFile(no_metadata, "w") as archive:
        archive.writestr("index.js", BUNDLE_V1)

    for data, error in [
        (no_metadata.getvalue(), "No metadata.json"),
        (export_zip(extra={"../evil": b"x"}), "unsafe path"),
        (b"not a zip", "valid .zip"),
    ]:
        response = dashboard.upload(data)
        assert response.status_code == 400
        assert error in response.get_data(as_text=True)

    app.config["MAX_CONTENT_LENGTH"] = 1024
    response = dashboard.upload(export_zip(bundle=os.urandom(4096)))
    assert response.status_code == 413

    assert stored_files(app) == []
    assert count(app, "updates") == 0 and count(app, "assets") == 0


def test_upload_needs_runtime_version_and_known_channel(app, dashboard):
    assert dashboard.upload(export_zip(), runtime_version=" ").status_code == 400
    assert dashboard.upload(export_zip(), channel="nope").status_code == 400
    assert count(app, "updates") == 0


def test_logged_out_users_are_sent_to_login(client):
    for path in ["/", "/apps/new", "/apps/demo", "/apps/demo/upload"]:
        response = client.get(path)
        assert response.status_code == 302 and response.headers["location"] == "/login"
    assert client.post("/apps/demo/rollback/x").headers["location"] == "/login"


def test_users_cannot_touch_other_users_apps(app, client, dashboard):
    dashboard.upload(export_zip(BUNDLE_V1))
    dashboard.upload(export_zip(BUNDLE_V2))
    v2 = parse_multipart(manifest(client))["manifest"]
    with sqlite3.connect(app.config["DATABASE"]) as db:
        old_id = db.execute("SELECT id FROM updates ORDER BY created_at LIMIT 1").fetchone()[0]

    app.config["OPEN_SIGNUPS"] = True
    bob = Dashboard(app.test_client())
    bob.register("bob")
    bob.create_app("bobs-app")
    assert bob.client.get("/apps/demo").status_code == 404
    assert bob.client.post(f"/apps/demo/rollback/{old_id}").status_code == 404
    assert bob.client.post(f"/apps/bobs-app/rollback/{old_id}").status_code == 404  # his app, her update
    assert bob.client.post("/apps/demo/channels/production/pause").status_code == 404
    assert bob.upload(export_zip(), slug="demo").status_code == 404
    assert parse_multipart(manifest(client))["manifest"]["id"] == v2["id"]


def test_slugs_are_unique_and_validated(app, dashboard):
    assert dashboard.create_app("demo").status_code == 400
    assert dashboard.create_app("Bad Slug!").status_code == 400
    assert dashboard.client.post("/apps/new", data={"name": "My Cool App", "slug": ""}).headers["location"] == "/apps/my-cool-app"


def test_api_upload_with_key(app, dashboard):
    page = dashboard.client.post("/apps/demo/key").get_data(as_text=True)
    key = re.search(r"<pre>(relay_[\w-]+)</pre>", page).group(1)
    with sqlite3.connect(app.config["DATABASE"]) as db:
        assert key not in str(db.execute("SELECT * FROM apps").fetchall())

    def api_upload(auth, **fields):
        data = {"file": (io.BytesIO(export_zip()), "dist.zip"), "channel": "production",
                "runtime_version": "1.0.0", "message": "from CI", **fields}
        return app.test_client().post("/api/upload", data=data, headers={"Authorization": auth},
                                      content_type="multipart/form-data")

    assert api_upload("Bearer wrong").status_code == 401
    assert api_upload("").status_code == 401
    assert api_upload(f"Bearer {key}", channel="nope").status_code == 400

    response = api_upload(f"Bearer {key}")
    assert response.status_code == 201
    assert sorted(u["platform"] for u in response.get_json()["updates"]) == ["android", "ios"]
    assert manifest(app.test_client()).status_code == 200

    # A new key replaces the old one.
    dashboard.client.post("/apps/demo/key")
    assert api_upload(f"Bearer {key}").status_code == 401


def test_public_url_setting_is_used_in_asset_urls(app, dashboard):
    dashboard.upload(export_zip())
    app.config["PUBLIC_URL"] = "https://relay.example.com/"
    body = parse_multipart(manifest(dashboard.client))["manifest"]
    assert body["launchAsset"]["url"].startswith("https://relay.example.com/api/assets/")


def test_forwarded_proto_makes_https_asset_urls(app, dashboard):
    dashboard.upload(export_zip())
    response = dashboard.client.get("/api/demo/manifest", headers={
        "expo-platform": "ios", "expo-runtime-version": "1.0.0",
        "X-Forwarded-Proto": "https", "X-Forwarded-Host": "abc.ngrok.app"})
    assert parse_multipart(response)["manifest"]["launchAsset"]["url"].startswith("https://abc.ngrok.app/api/assets/")


def test_only_the_first_account_can_register(app, client):
    assert "Register" in client.get("/login").get_data(as_text=True)
    assert Dashboard(client).register("admin").status_code == 302

    stranger = app.test_client()
    assert "Register" not in stranger.get("/login").get_data(as_text=True)
    assert stranger.get("/register").status_code == 403
    assert Dashboard(stranger).register("mallory").status_code == 403
    assert count(app, "users") == 1


def test_open_signups_setting_lets_anyone_register(app, dashboard):
    app.config["OPEN_SIGNUPS"] = True
    assert Dashboard(app.test_client()).register("bob").status_code == 302
    assert count(app, "users") == 2


def test_healthz(app, client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_app_page_shows_expo_and_bare_react_native_setup(app, dashboard):
    page = dashboard.client.get("/apps/demo").get_data(as_text=True)
    assert '&#34;url&#34;: &#34;http://localhost/api/demo/manifest&#34;' in page  # app.json
    assert "&lt;key&gt;EXUpdatesURL&lt;/key&gt;" in page  # Expo.plist
    assert "&lt;string&gt;http://localhost/api/demo/manifest&lt;/string&gt;" in page
    assert 'expo.modules.updates.EXPO_UPDATE_URL&#34; android:value=&#34;http://localhost/api/demo/manifest' in page
    # The XML entity in the Android header JSON is shown literally, ready to paste.
    assert "{&amp;quot;expo-channel-name&amp;quot;:&amp;quot;production&amp;quot;}" in page

    page = dashboard.client.post("/apps/demo/key").get_data(as_text=True)
    assert "RELAY_URL=http://localhost RELAY_KEY=relay_" in page
