"""Expo Updates protocol v1: https://docs.expo.dev/technical-specs/expo-updates-1/"""

import base64
import hashlib
import json
import uuid
from datetime import datetime, timezone

PLATFORMS = ("ios", "android")

PROTOCOL_HEADERS = {
    "expo-protocol-version": "1",
    "expo-sfv-version": "0",
    "cache-control": "private, max-age=0",
}

LAUNCH_ASSET_CONTENT_TYPE = "application/javascript"


def file_hashes(data):
    """Return (hex SHA-256, unpadded base64url SHA-256) of some bytes."""
    digest = hashlib.sha256(data).digest()
    return digest.hex(), base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def utc_now():
    """The current time as ISO 8601 UTC with milliseconds, e.g. 2026-12-09T10:15:00.000Z."""
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def build_manifest(update, assets, asset_url):
    extra = {}
    if update["expo_config"]:
        extra["expoClient"] = json.loads(update["expo_config"])

    return {
        "id": update["id"],
        "createdAt": update["created_at"],
        "runtimeVersion": update["runtime_version"],
        "launchAsset": {
            "hash": update["launch_asset_hash"],
            "key": update["launch_asset"],
            "contentType": LAUNCH_ASSET_CONTENT_TYPE,
            "url": asset_url(update["launch_asset"]),
        },
        "assets": [
            {
                "hash": asset["hash_b64url"],
                "key": asset["sha256"],
                "contentType": asset["content_type"],
                **({"fileExtension": asset["file_extension"]} if asset["file_extension"] else {}),
                "url": asset_url(asset["sha256"]),
            }
            for asset in assets
        ],
        "metadata": {},
        "extra": extra,
    }


def response_format(accept):
    """Choose "multipart" or "json" from the accept header, or None for a 406."""
    if not accept:
        return "multipart"
    accept = accept.lower()
    if "multipart/mixed" in accept or "*/*" in accept:
        return "multipart"
    if "application/expo+json" in accept or "application/json" in accept:
        return "json"
    return None


def multipart_body(parts):
    """Encode {part name: JSON value} as multipart/mixed. Returns (body, content-type)."""
    boundary = uuid.uuid4().hex
    chunks = [
        f"--{boundary}\r\n"
        "content-type: application/json; charset=utf-8\r\n"
        f'content-disposition: form-data; name="{name}"\r\n'
        "\r\n"
        f"{json.dumps(value)}\r\n"
        for name, value in parts.items()
    ]
    chunks.append(f"--{boundary}--\r\n")
    return "".join(chunks).encode("utf-8"), f"multipart/mixed; boundary={boundary}"
