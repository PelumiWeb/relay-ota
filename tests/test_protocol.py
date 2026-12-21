import hashlib
import json
import re

import protocol


def test_hash_of_empty_input_matches_known_value():
    assert protocol.file_hashes(b"")[1] == "47DEQpj8HBSa-_TImW-5JCeuQeRkm5NMpJWZG3hSuFU"


def test_hashes_are_hex_and_unpadded_base64url():
    data = bytes(range(256)) * 3
    hex_digest, b64url = protocol.file_hashes(data)
    assert hex_digest == hashlib.sha256(data).hexdigest()
    assert "=" not in b64url and "+" not in b64url and "/" not in b64url


def test_utc_now_is_fixed_width_iso_8601():
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", protocol.utc_now())


def manifest_inputs(expo_config=None):
    update = {"id": "0b0e5e4e-2c41-4c6c-9b1b-4b1a8c1f0a11", "created_at": "2026-12-09T10:15:00.000Z",
              "runtime_version": "1.0.0", "launch_asset": "a" * 64, "launch_asset_hash": "bundle-hash",
              "expo_config": expo_config}
    assets = [{"sha256": "b" * 64, "hash_b64url": "icon-hash", "content_type": "image/png", "file_extension": ".png"}]
    return update, assets, lambda sha: f"https://relay.test/api/assets/{sha}"


def test_build_manifest():
    manifest = protocol.build_manifest(*manifest_inputs())
    assert manifest["id"] == "0b0e5e4e-2c41-4c6c-9b1b-4b1a8c1f0a11"
    assert manifest["createdAt"] == "2026-12-09T10:15:00.000Z"
    assert manifest["runtimeVersion"] == "1.0.0"
    assert manifest["launchAsset"] == {
        "hash": "bundle-hash",
        "key": "a" * 64,
        "contentType": "application/javascript",
        "url": "https://relay.test/api/assets/" + "a" * 64,
    }
    assert manifest["assets"] == [{
        "hash": "icon-hash", "key": "b" * 64, "contentType": "image/png", "fileExtension": ".png",
        "url": "https://relay.test/api/assets/" + "b" * 64,
    }]
    assert manifest["metadata"] == {} and manifest["extra"] == {}


def test_build_manifest_passes_expo_config_as_expo_client():
    manifest = protocol.build_manifest(*manifest_inputs(json.dumps({"name": "Demo", "scheme": "demo"})))
    assert manifest["extra"] == {"expoClient": {"name": "Demo", "scheme": "demo"}}


def test_multipart_body_has_named_json_parts():
    body, content_type = protocol.multipart_body({"manifest": {"id": "x"}})
    boundary = content_type.removeprefix("multipart/mixed; boundary=")
    text = body.decode()
    assert text.startswith(f"--{boundary}\r\n")
    assert 'content-disposition: form-data; name="manifest"\r\n' in text
    assert text.endswith(f'\r\n\r\n{{"id": "x"}}\r\n--{boundary}--\r\n')


def test_response_format():
    assert protocol.response_format("multipart/mixed,application/expo+json,application/json") == "multipart"
    assert protocol.response_format(None) == "multipart"
    assert protocol.response_format("*/*") == "multipart"
    assert protocol.response_format("application/expo+json") == "json"
    assert protocol.response_format("text/html") is None
