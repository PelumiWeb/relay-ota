import io
import json
import os
import zipfile

import pytest

# Set before importing the app, so tests never create a .secret_key file in the project folder.
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app import app as relay_app  # noqa: E402

BUNDLE_V1 = b"console.log('v1')"
BUNDLE_V2 = b"console.log('v2')"
ICON = b"\x89PNG not really an image"


def export_zip(bundle=BUNDLE_V1, *, prefix="", platforms=("ios", "android"), metadata=None, extra=None):
    """Build a zip shaped like the dist/ folder that `npx expo export` writes."""
    if metadata is None:
        metadata = {
            "version": 0,
            "bundler": "metro",
            "fileMetadata": {
                platform: {
                    "bundle": f"_expo/static/js/{platform}/entry-abc.hbc",
                    "assets": [{"path": "assets/icon", "ext": "png"}],
                }
                for platform in platforms
            },
        }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(prefix + "metadata.json", json.dumps(metadata))
        for platform in platforms:
            archive.writestr(f"{prefix}_expo/static/js/{platform}/entry-abc.hbc", bundle)
        archive.writestr(prefix + "assets/icon", ICON)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def parse_multipart(response):
    """{part name: parsed JSON} from a multipart/mixed manifest response."""
    boundary = response.headers["content-type"].split("boundary=")[1]
    body = response.get_data(as_text=True)
    assert body.endswith(f"--{boundary}--\r\n")
    parts = {}
    for chunk in body.split(f"--{boundary}")[1:-1]:
        head, _, content = chunk.strip("\r\n").partition("\r\n\r\n")
        name = head.split('name="')[1].split('"')[0]
        assert "content-type: application/json" in head
        parts[name] = json.loads(content)
    return parts


@pytest.fixture
def app(tmp_path):
    relay_app.config.update(
        TESTING=True,
        DATABASE=str(tmp_path / "relay.db"),
        STORAGE_DIR=str(tmp_path / "storage"),
        PUBLIC_URL=None,
        MAX_CONTENT_LENGTH=50 * 1024 * 1024,
        OPEN_SIGNUPS=False,
    )
    return relay_app


@pytest.fixture
def client(app):
    return app.test_client()


class Dashboard:
    """Drives the dashboard the way a logged-in user would."""

    def __init__(self, client):
        self.client = client

    def register(self, username="alice", password="correct horse"):
        return self.client.post(
            "/register", data={"username": username, "password": password, "confirmation": password}
        )

    def create_app(self, slug="demo"):
        return self.client.post("/apps/new", data={"name": "Demo", "slug": slug})

    def upload(self, data, slug="demo", channel="production", runtime_version="1.0.0", message="v1"):
        return self.client.post(
            f"/apps/{slug}/upload",
            data={
                "file": (io.BytesIO(data), "dist.zip"),
                "channel": channel,
                "runtime_version": runtime_version,
                "message": message,
            },
            content_type="multipart/form-data",
        )


@pytest.fixture
def dashboard(client):
    dashboard = Dashboard(client)
    dashboard.register()
    dashboard.create_app()
    return dashboard


def manifest(client, slug="demo", platform="android", runtime_version="1.0.0", channel="production",
             accept="multipart/mixed,application/expo+json,application/json"):
    headers = {"expo-protocol-version": "1", "expo-platform": platform, "expo-runtime-version": runtime_version,
               "expo-channel-name": channel, "accept": accept}
    return client.get(f"/api/{slug}/manifest", headers={k: v for k, v in headers.items() if v is not None})
