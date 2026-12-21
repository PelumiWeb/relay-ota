# Relay

**Self-hosted over-the-air updates for Expo and bare React Native apps.**

A React Native app is a native shell running a JavaScript bundle. The `expo-updates` library can download a new bundle when the app launches, so JavaScript fixes can ship without waiting for App Store or Play Store review. Most teams pay for Expo's EAS Update service to host those bundles. Relay is a small server you run yourself instead, for a developer or team that wants to control its own update infrastructure and costs.

Relay speaks version 1 of the [Expo Updates protocol](https://docs.expo.dev/technical-specs/expo-updates-1/), so a stock `expo-updates` build talks to it with no client-side changes. It works with Expo projects and with bare React Native projects that use `expo-updates`. It is built with Flask and SQLite, and it runs as one process with one data folder.

Video demo: https://youtu.be/QPyUL5Zrc1w

## Features

- **Releases and rollback.** Upload the output of `npx expo export` to a channel such as `production`. Every installed app on that channel downloads it on its next launch. The dashboard lists every release, shows which one is live on each platform, and rolls back to an older release with one click.
- **Apps and channels.** One server hosts many apps. Each app gets `production` and `staging` channels, and you can add more.
- **Publishing from CI.** Each app can have an upload key. [`scripts/relay-publish.sh`](scripts/relay-publish.sh) exports, zips and uploads in one command, from your laptop or a CI job.
- **Pausing a channel.** A paused channel tells every device there is no update until you resume it.
- **Check stats.** The dashboard counts how often each release was served.
- **Safe storage.** Files are stored once under their SHA-256, so re-uploading the same assets and rolling back cost almost nothing. Every upload is fully validated before anything is written.
- **Accounts.** Logins are per user, and users only see their own apps. By default only the first account can register.

## Quick start

### With Docker

```sh
git clone <this repository> relay && cd relay
docker compose up -d
```

Relay is now on http://localhost:8000. Open it and register: the first account becomes yours, and registration then closes. The database and uploaded files live in the `relay-data` volume.

### From source

Relay needs Python 3.10 or newer.

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
flask run                    # development server on http://localhost:5000
gunicorn -b 0.0.0.0:8000 app:app   # or a production server
```

The database (`relay.db`), the `storage/` folder and a generated secret key (`.secret_key`) are created in the project folder on first use, or in `RELAY_DATA_DIR` if you set it. On macOS, port 5000 may be taken by AirPlay Receiver. If it is, use `flask run --port 5001`.

Phones must reach Relay over **HTTPS**. For a real deployment, see [Running Relay in production](#running-relay-in-production). To try it locally, expose your local server with a tunnel such as `cloudflared tunnel --url http://localhost:5000` or ngrok. If the update URL on the app page doesn't show the tunnel's `https://` address, set `RELAY_PUBLIC_URL` to it.

## Connecting an app

Create the app in the dashboard. Its page shows the update URL, `https://<your-server>/api/<slug>/manifest`, and the configuration to copy into your project.

### Expo projects

```sh
npx expo install expo-updates
```

Then add this to `app.json`:

```json
{
  "expo": {
    "runtimeVersion": "1.0.0",
    "updates": {
      "url": "https://<your-server>/api/<slug>/manifest",
      "requestHeaders": { "expo-channel-name": "production" }
    }
  }
}
```

`expo-updates` doesn't fetch updates in development, so make a release build: `npx expo run:android --variant release` or `npx expo run:ios --configuration Release`, or an EAS or other CI build.

### Bare React Native projects

A bare app uses the same `expo-updates` client after you install Expo modules into it. The settings go in `Expo.plist` and `AndroidManifest.xml` instead of `app.json`:

```sh
npx install-expo-modules@latest
npx expo install expo-updates
npx pod-install
```

Then follow **[docs/bare-react-native.md](docs/bare-react-native.md)** for the native configuration, release builds and troubleshooting. The app's page in the dashboard shows the `Expo.plist` and `AndroidManifest.xml` entries with your URL filled in.

### The runtime version and the channel

- **Runtime version.** It identifies the native build. A JavaScript bundle only works with the native code it was built against, so Relay serves only updates whose runtime version matches the build's exactly. Change it whenever the native code changes, and upload each release with the same runtime version as the builds it is for. If `app.json` uses a runtime version *policy*, use the value it resolves to.
- **Channel.** The `expo-channel-name` request header picks the channel, so one build listens to one channel. A build without the header gets `production`.

## Publishing a release

### With the publish script

On the app's page, choose **Make upload key**. Copy [`scripts/relay-publish.sh`](scripts/relay-publish.sh) into your app's repository, then run it from the app's root folder:

```sh
export RELAY_URL=https://relay.example.com
export RELAY_KEY=relay_...           # the upload key
./relay-publish.sh --channel production --runtime-version 1.0.0 --message "Fix typo"
```

The script runs `npx expo export`, adds the app's public config (so that `Constants.expoConfig` works inside the update), zips everything and uploads it. Options: `--platform ios|android|all`, `--no-expo-config`, `--help`. It needs bash, Node, `zip` and `curl`.

In GitHub Actions, for example:

```yaml
- run: npm ci
- run: ./scripts/relay-publish.sh --channel production --runtime-version 1.0.0 --message "$(git log -1 --format=%s)"
  env:
    RELAY_URL: ${{ secrets.RELAY_URL }}
    RELAY_KEY: ${{ secrets.RELAY_KEY }}
```

### By hand

From the app's folder:

```sh
rm -rf dist dist.zip   # zip adds to an existing archive, so old bundles would stay in it
npx expo export --platform ios --platform android
npx expo config --type public --json > dist/expoConfig.json   # optional
cd dist && zip -r ../dist.zip . && cd ..
```

Upload `dist.zip` on the app's **Upload a release** page, or with `curl`:

```sh
curl -H "Authorization: Bearer $RELAY_KEY" -F file=@dist.zip \
     -F channel=production -F runtime_version=1.0.0 -F message="Fix typo" \
     https://relay.example.com/api/upload
```

If `npx expo config` fails, it still leaves an empty `dist/expoConfig.json` behind, and Relay rejects the upload. Rerun it, or delete the file.

### Trying it out

Cold-start the app twice. `expo-updates` downloads the update on the first launch and runs it on the next one.

The JavaScript built into the binary was never uploaded, so Relay has nothing to roll back to until you upload it. Publish the unchanged app first, as "v1", then your change as "v2". **Roll back to this** on v1 then brings the old code back after two cold starts.

To check the server without a phone:

```sh
curl -i https://relay.example.com/api/<slug>/manifest \
  -H "expo-protocol-version: 1" -H "expo-platform: android" \
  -H "expo-runtime-version: 1.0.0" -H "expo-channel-name: production" \
  -H "accept: multipart/mixed"
```

A `200` response holds the manifest. A `204` means there is no update for that platform, runtime version and channel.

## Running Relay in production

- **HTTPS.** Put Relay behind a reverse proxy or a host that terminates TLS. Relay trusts one proxy's `X-Forwarded-Proto` and `X-Forwarded-Host`, so manifests contain the right `https://` asset URLs. With [Caddy](https://caddyserver.com/), for example, this is the whole config: `relay.example.com { reverse_proxy localhost:8000 }`. If the URLs still come out wrong, set `RELAY_PUBLIC_URL`.
- **Persistent storage.** Everything Relay keeps is in its data folder: `relay.db`, `storage/` and `.secret_key`. In Docker that folder is `/data`. Keep it on a persistent local disk. Free hosting tiers with an ephemeral disk lose every release on restart. SQLite needs a local filesystem, not a network share.
- **Backups.** Back up the whole data folder. To copy the database while Relay runs, use `sqlite3 relay.db ".backup relay-backup.db"`.
- **Accounts.** Only the first account can register. Set `RELAY_OPEN_SIGNUPS=1` while teammates create their accounts, or for as long as you want registration open.
- **Health check.** `GET /healthz` answers `{"status": "ok"}` when Relay can reach its database.
- **Scale.** One Relay server handles a lot of devices: a manifest check is one indexed query and one small insert, and SQLite runs in WAL mode. Asset URLs never change, so a CDN can cache everything under `/api/assets/` for a busy app.

## Configuration

All settings are environment variables. None is required.

| Variable | Default | Purpose |
| --- | --- | --- |
| `RELAY_PUBLIC_URL` | from the request | The `https://` address phones use, e.g. `https://relay.example.com`. It is used in asset URLs and on the dashboard. Set it if Relay can't work this out from the proxy's headers. |
| `RELAY_DATA_DIR` | the project folder (`/data` in Docker) | Where Relay keeps its database, files and secret key. |
| `RELAY_DATABASE` | `$RELAY_DATA_DIR/relay.db` | Path of the SQLite database. |
| `RELAY_STORAGE` | `$RELAY_DATA_DIR/storage` | Folder for uploaded files. |
| `SECRET_KEY` | generated, saved in `$RELAY_DATA_DIR/.secret_key` | Signs login cookies. |
| `RELAY_OPEN_SIGNUPS` | off | `1` lets anyone register. Otherwise only the first account can. |
| `RELAY_MAX_UPLOAD_MB` | `50` | Largest upload accepted, in MB. |

## How a phone gets an update

When an app built with `expo-updates` launches, it sends `GET /api/<slug>/manifest` with these headers: `expo-platform` (`ios` or `android`), `expo-runtime-version`, and `expo-channel-name`, which comes from the app's configuration.

Relay looks up the newest update row for that channel, platform and runtime version (one indexed query) and returns a `multipart/mixed` response. Its `manifest` part holds JSON with the update's UUID, its `createdAt` time, the launch bundle and the other assets. Every file carries a URL and a `hash`, the Base64URL-encoded SHA-256 of its bytes. The app downloads any files it doesn't have, checks each one against its hash, and runs the new bundle on the next launch. When nothing matches, Relay replies `204` with the protocol headers and no body, which the protocol defines as "do nothing".

## Design choices

**Rollback means republishing.** `expo-updates` always runs the update with the newest `createdAt`. So re-activating an *older* row in the database would not roll anyone back. A phone that already has the newer update compares the two, sees an older timestamp and ignores it. Relay instead rolls back by *republishing*. It copies the old release's rows with new UUIDs and `createdAt` set to now, pointing at the same stored files. Every phone now sees a brand-new update, downloads it and runs the old code. Nothing is uploaded again, because the files are already stored, and the new rows record which update they were copied from (`rolled_back_from`), so the dashboard can label them as rollbacks. The history is never rewritten: a rollback is just one more release at the top of the list, so it is always clear what each phone was told to run and when.

**Content-addressed storage.** Each file is saved as `storage/<sha256>`. The same image in ten releases is stored once, and a rollback costs a few database rows. File names come from the hash, never from the zip, which shuts out path tricks. The URL of a file is its hash, so the bytes behind a URL can never change, and assets can be served with `cache-control: public, max-age=31536000, immutable`. Files are written to a temporary name and then renamed, so a crash can't leave a half-written file under its final name.

**The slug is in the URL.** The manifest URL is `/api/<slug>/manifest`, so one server can host many apps, and each app's configuration simply points at its own URL. The alternative was a second request header naming the app. That spreads the app's identity over two settings that must agree, and a forgotten header would fail in a confusing way. The channel, on the other hand, *is* a header (`expo-channel-name`), because one app has several channels and the same URL should serve all of them.

**A release is a group of rows.** The spec stores one `updates` row per platform. Relay adds a `group_id` so the dashboard can show an upload as one release, and a rollback republishes every platform of that release together. A platform counts as "live" in a release when that release holds the newest row for the platform and runtime version, which is exactly the row the manifest endpoint serves.

**Validate everything, then write.** An upload is fully read and checked before anything is stored. The zip must open, no entry may have an absolute path or a `..` part (zip slip), `metadata.json` must exist and parse, and every file it lists must be in the zip. The upload size is capped (50 MB by default), and the declared unzipped size is capped too, against zip bombs. Only then are files written and rows inserted, and the rows go in one transaction, so a bad upload leaves nothing behind.

**One client for Expo and bare React Native.** Relay doesn't ship its own client library. Bare React Native apps use the same `expo-updates` library as Expo apps, configured in `Expo.plist` and `AndroidManifest.xml` instead of `app.json`, and bundled by the same Expo CLI. So both kinds of app send identical requests, `npx expo export` produces the same upload for both, and the server needs no special cases.

**Smaller decisions.**
- API keys are stored as plain SHA-256 hashes rather than password hashes: they are 256 random bits, so there is no dictionary to guess them from.
- The session cookie uses `SameSite=Lax`, so another site can't make a logged-in browser post a rollback.
- `ProxyFix` trusts `X-Forwarded-Proto`/`Host`, so manifests behind a tunnel or host contain `https://` asset URLs. `RELAY_PUBLIC_URL` overrides this.
- If the zip contains an `expoConfig.json`, it is sent as the manifest's `extra.expoClient`, so `Constants.expoConfig` keeps working inside a downloaded update.
- Registration closes after the first account, because a server on the public internet with open registration is free file hosting for strangers.
- Without `SECRET_KEY`, Relay generates one and keeps it in the data folder, so logins survive restarts with no setup.

## Project layout

- `app.py`: the dashboard. It covers accounts, creating apps, the app page, uploads, rollback, pausing channels, adding channels and making API keys. It also reads the configuration.
- `api.py`: a Flask Blueprint for everything that isn't a browser page. `/api/<slug>/manifest` and `/api/assets/<sha256>` are public because installed apps call them. `/api/upload` is the CI upload endpoint and requires an API key.
- `protocol.py`: the protocol pieces that don't need Flask: the SHA-256/Base64URL hash helper, timestamps, `build_manifest()`, `Accept` negotiation and the multipart encoder.
- `storage.py`: reads and validates an export zip (zip slip, size limits, `metadata.json`), works out content types with `mimetypes`, and saves files under their hashes. No Flask.
- `releases.py`: the release logic in SQL. It publishes an upload, finds the newest update, republishes for rollback, logs checks, and builds the release history with live status. No Flask, so the dashboard and the API share it.
- `snippets.py`: the setup snippets on the app page (`app.json`, `Expo.plist`, `AndroidManifest.xml`).
- `database.py`: opens SQLite (creating tables from `schema.sql` on first run) and provides a `transaction()` helper.
- `helpers.py`: `login_required`, `apology`, the per-request database connection, API-key hashing, public URL building and configuration helpers.
- `schema.sql`: the tables. They follow the spec, with these additions: `apps.api_key_hash`, `updates.group_id`, `updates.expo_config` and a `checks` table.
- `templates/`, `static/styles.css`: the dashboard pages and styles.
- `scripts/relay-publish.sh`: the publish script.
- `docs/bare-react-native.md`: the setup guide for bare React Native apps.
- `tests/`: pytest tests. `test_protocol.py`, `test_storage.py` and `test_snippets.py` test the Flask-free modules directly. `test_app.py` drives the whole app with Flask's test client: upload, manifest, asset hashes, 204/400/406 responses, rollback, pausing, stats, ownership, registration, rejected uploads and API keys. `test_publish_script.py` runs the publish script against a live server, with a stand-in for Expo CLI.

## Development

```sh
pip install -r requirements-dev.txt
pytest
```

## Limitations and roadmap

Relay doesn't make native builds, submit to the App Store, or run a multi-server CDN. EAS Build or your own CI, the stores and a CDN in front of `/api/assets` cover those. It needs `expo-updates` as the client, so React Native apps that can't install Expo modules aren't supported. Possible next steps:

- **Code signing:** the protocol supports signed manifests.
- **Staged rollouts:** hash the `eas-client-id` header that `expo-updates` sends into a 0–99 bucket and serve a new update to only some devices.
- **Roll back to the embedded bundle:** a `rollBackToEmbedded` directive.
- **Compressed assets:** gzip/Brotli, which the protocol recommends.
- **Aggregated stats:** today there is one `checks` row per launch, and a busy app would need daily counts instead.
- **Shared apps:** today each app belongs to one account.

Issues and pull requests are welcome.

## Background and AI use

Relay started as a final project for Harvard's CS50x. The login code is adapted from CS50 Finance. The spec and plan were drafted with Claude (Anthropic), and the first version of the code, tests and this README was written with Claude Code. The note at the top of `app.py` gives the details.

## License

[MIT](LICENSE)
