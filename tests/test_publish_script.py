"""Runs scripts/relay-publish.sh against a live Relay, with a fake `npx` standing in for Expo CLI."""

import json
import os
import re
import shutil
import subprocess
import sys
import threading

import pytest
from werkzeug.serving import make_server

from conftest import BUNDLE_V2, manifest, parse_multipart
from protocol import file_hashes

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "relay-publish.sh")

pytestmark = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("bash", "node", "zip", "curl")),
    reason="the publish script needs bash, node, zip and curl",
)

# Writes what `npx expo export` and `npx expo config` would, and logs its arguments.
FAKE_NPX = """\
#!{python}
import json, os, sys

with open(os.environ["FAKE_NPX_LOG"], "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")

args = sys.argv[1:]
if args[:2] == ["expo", "config"]:
    print(json.dumps({{"name": "Demo", "slug": "demo"}}))
elif args[:2] == ["expo", "export"]:
    out = args[args.index("--output-dir") + 1]
    platforms = [args[i + 1] for i, arg in enumerate(args) if arg == "--platform"]
    os.makedirs(os.path.join(out, "assets"))
    with open(os.path.join(out, "assets", "icon"), "wb") as f:
        f.write(b"icon")
    metadata = {{"version": 0, "bundler": "metro", "fileMetadata": {{}}}}
    for platform in platforms:
        bundle = f"_expo/static/js/{{platform}}/index-abc.hbc"
        os.makedirs(os.path.join(out, os.path.dirname(bundle)), exist_ok=True)
        with open(os.path.join(out, bundle), "wb") as f:
            f.write({bundle!r})
        metadata["fileMetadata"][platform] = {{"bundle": bundle, "assets": [{{"path": "assets/icon", "ext": "png"}}]}}
    with open(os.path.join(out, "metadata.json"), "w") as f:
        json.dump(metadata, f)
else:
    sys.exit("fake npx: unexpected command")
"""


@pytest.fixture
def server(app):
    httpd = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.port}"
    httpd.shutdown()
    thread.join()


@pytest.fixture
def project(tmp_path):
    """An app folder, and a PATH whose npx is the fake one."""
    folder = tmp_path / "my-app"
    folder.mkdir()
    (folder / "package.json").write_text("{}")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    npx = bin_dir / "npx"
    npx.write_text(FAKE_NPX.format(python=sys.executable, bundle=BUNDLE_V2))
    npx.chmod(0o755)
    return folder, bin_dir, tmp_path / "npx.log"


def upload_key(dashboard):
    page = dashboard.client.post("/apps/demo/key").get_data(as_text=True)
    return re.search(r"<pre>(relay_[\w-]+)</pre>", page).group(1)


def publish(project, server, key, *args):
    folder, bin_dir, log = project
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_NPX_LOG": str(log),
           "RELAY_URL": server + "/", "RELAY_KEY": key}
    return subprocess.run(["bash", SCRIPT, *args], cwd=folder, env=env, capture_output=True, text=True, timeout=60)


def test_publishes_a_release(app, dashboard, server, project):
    result = publish(project, server, upload_key(dashboard),
                     "--channel", "staging", "--runtime-version", "1.0.0", "--message", "@not-a-file; fix")
    assert result.returncode == 0, result.stderr
    assert "Published." in result.stdout

    log = project[2].read_text()
    assert "expo export --platform ios --platform android --output-dir " in log

    response = manifest(dashboard.client, channel="staging", platform="ios")
    body = parse_multipart(response)["manifest"]
    assert body["launchAsset"]["hash"] == file_hashes(BUNDLE_V2)[1]
    assert body["extra"]["expoClient"] == {"name": "Demo", "slug": "demo"}

    page = dashboard.client.get("/apps/demo").get_data(as_text=True)
    assert "@not-a-file; fix" in page  # sent as text, not read as a file


def test_single_platform_and_no_expo_config(app, dashboard, server, project):
    result = publish(project, server, upload_key(dashboard),
                     "-r", "1.0.0", "--platform", "android", "--no-expo-config")
    assert result.returncode == 0, result.stderr
    assert "expo config" not in project[2].read_text()
    assert manifest(dashboard.client, platform="android").status_code == 200
    assert manifest(dashboard.client, platform="ios").status_code == 204
    assert parse_multipart(manifest(dashboard.client))["manifest"]["extra"] == {}


def test_reports_server_errors_and_bad_arguments(app, dashboard, server, project):
    result = publish(project, server, "relay_wrong", "--runtime-version", "1.0.0")
    assert result.returncode == 1
    assert "HTTP 401" in result.stderr and "invalid API key" in result.stderr

    result = publish(project, server, upload_key(dashboard), "--runtime-version", "1.0.0", "--channel", "nope")
    assert result.returncode == 1
    assert "no channel named 'nope'" in result.stderr

    result = publish(project, server, "relay_x")
    assert result.returncode == 1 and "--runtime-version" in result.stderr
