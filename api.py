"""Endpoints for installed apps (manifest, assets) and for CI (upload)."""

import json
import re

from flask import Blueprint, Response, abort, current_app, request, send_from_directory

import protocol
import releases
from helpers import get_db, hash_api_key, public_url
from storage import UploadError

api = Blueprint("api", __name__, url_prefix="/api")

SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def protocol_response(status, body=None, content_type="text/plain; charset=utf-8"):
    response = Response(body, status=status, headers=protocol.PROTOCOL_HEADERS, content_type=content_type)
    if body is None:
        del response.headers["content-type"]
    return response


@api.get("/<slug>/manifest")
def manifest(slug):
    platform = request.headers.get("expo-platform")
    if platform not in protocol.PLATFORMS:
        return protocol_response(400, "expo-platform must be ios or android")

    runtime_version = request.headers.get("expo-runtime-version")
    if not runtime_version:
        return protocol_response(400, "expo-runtime-version is required")

    response_format = protocol.response_format(request.headers.get("accept"))
    if response_format is None:
        return protocol_response(406, "Relay responds with multipart/mixed or application/expo+json")

    db = get_db()
    app_row = db.execute("SELECT id FROM apps WHERE slug = ?", (slug,)).fetchone()
    if app_row is None:
        return protocol_response(404, "no app with that slug")

    channel_name = request.headers.get("expo-channel-name") or "production"
    channel = db.execute(
        "SELECT id, paused FROM channels WHERE app_id = ? AND name = ?", (app_row["id"], channel_name)
    ).fetchone()
    if channel is None or channel["paused"]:
        return protocol_response(204)

    update = releases.latest_update(db, channel["id"], platform, runtime_version)
    if update is None:
        return protocol_response(204)

    body = protocol.build_manifest(
        update,
        releases.update_assets(db, update["id"]),
        lambda sha256: public_url("api.asset", sha256=sha256),
    )
    releases.log_check(db, update["id"])

    if response_format == "json":
        return protocol_response(200, json.dumps(body), "application/expo+json")
    content, content_type = protocol.multipart_body({"manifest": body})
    return protocol_response(200, content, content_type)


@api.get("/assets/<sha256>")
def asset(sha256):
    if not SHA256_HEX.fullmatch(sha256):
        abort(404)
    row = get_db().execute("SELECT content_type FROM assets WHERE sha256 = ?", (sha256,)).fetchone()
    if row is None:
        abort(404)

    response = send_from_directory(current_app.config["STORAGE_DIR"], sha256, mimetype=row["content_type"])
    response.headers["cache-control"] = "public, max-age=31536000, immutable"
    return response


@api.post("/upload")
def upload():
    """Publish a release from CI, authenticated by the app's upload key."""
    scheme, _, key = request.headers.get("Authorization", "").partition(" ")
    db = get_db()
    app_row = None
    if scheme.lower() == "bearer" and key.strip():
        app_row = db.execute(
            "SELECT id, slug FROM apps WHERE api_key_hash = ?", (hash_api_key(key.strip()),)
        ).fetchone()
    if app_row is None:
        return {"error": "Missing or invalid API key."}, 401

    upload_file = request.files.get("file")
    try:
        group_id = releases.publish_upload(
            db,
            current_app.config["STORAGE_DIR"],
            app_row["id"],
            request.form.get("channel", ""),
            request.form.get("runtime_version"),
            request.form.get("message"),
            upload_file.stream if upload_file else None,
        )
    except UploadError as error:
        return {"error": str(error)}, 400

    updates = db.execute(
        "SELECT id, platform, runtime_version, created_at FROM updates WHERE group_id = ? ORDER BY platform",
        (group_id,),
    ).fetchall()
    return {"app": app_row["slug"], "release": group_id, "updates": [dict(u) for u in updates]}, 201
