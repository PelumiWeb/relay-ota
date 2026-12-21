"""Publishing releases, finding the newest update, and rolling back."""

import uuid

from database import transaction
from protocol import utc_now
from storage import UploadError, read_export, save_files

MAX_RUNTIME_VERSION = 100
MAX_MESSAGE = 500


def publish_upload(db, storage_dir, app_id, channel_name, runtime_version, message, fileobj):
    """Validate an upload and publish it. Returns the group id or raises UploadError."""
    runtime_version = (runtime_version or "").strip()
    if not runtime_version:
        raise UploadError("Enter the runtime version, exactly as it is in app.json.")
    if len(runtime_version) > MAX_RUNTIME_VERSION:
        raise UploadError("That runtime version is too long.")

    message = (message or "").strip()
    if len(message) > MAX_MESSAGE:
        raise UploadError(f"Keep the release message under {MAX_MESSAGE} characters.")

    channel = db.execute(
        "SELECT id FROM channels WHERE app_id = ? AND name = ?", (app_id, channel_name)
    ).fetchone()
    if channel is None:
        raise UploadError(f"This app has no channel named {channel_name!r}.")

    if fileobj is None:
        raise UploadError("Choose a .zip of the dist/ folder from `npx expo export`.")

    export = read_export(fileobj)
    return publish(db, storage_dir, channel["id"], runtime_version, message, export)


def publish(db, storage_dir, channel_id, runtime_version, message, export):
    """Store an export's files and create one update row per platform, as one release."""
    save_files(storage_dir, export)

    group_id = str(uuid.uuid4())
    created_at = utc_now()
    with transaction(db):
        db.executemany(
            "INSERT OR IGNORE INTO assets (sha256, hash_b64url, content_type, file_extension, size) "
            "VALUES (?, ?, ?, ?, ?)",
            [(f.sha256, f.hash_b64url, f.content_type, f.file_extension, len(f.data)) for f in export.files()],
        )
        for platform, files in export.platforms.items():
            update_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO updates (id, group_id, channel_id, platform, runtime_version, launch_asset, "
                "message, expo_config, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (update_id, group_id, channel_id, platform, runtime_version, files.bundle.sha256,
                 message, export.expo_config, created_at),
            )
            db.executemany(
                "INSERT OR IGNORE INTO update_assets (update_id, asset_sha256) VALUES (?, ?)",
                [(update_id, asset.sha256) for asset in files.assets],
            )
    return group_id


def republish(db, app_id, update_id):
    """Roll back by republishing an old release as the newest, since phones only run the newest."""
    source = db.execute(
        "SELECT updates.group_id FROM updates JOIN channels ON channels.id = updates.channel_id "
        "WHERE updates.id = ? AND channels.app_id = ?",
        (update_id, app_id),
    ).fetchone()
    if source is None:
        return None

    rows = db.execute("SELECT * FROM updates WHERE group_id = ?", (source["group_id"],)).fetchall()
    group_id = str(uuid.uuid4())
    created_at = utc_now()
    with transaction(db):
        for row in rows:
            new_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO updates (id, group_id, channel_id, platform, runtime_version, launch_asset, "
                "message, expo_config, rolled_back_from, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id, group_id, row["channel_id"], row["platform"], row["runtime_version"],
                 row["launch_asset"], row["message"], row["expo_config"], row["id"], created_at),
            )
            db.execute(
                "INSERT INTO update_assets (update_id, asset_sha256) "
                "SELECT ?, asset_sha256 FROM update_assets WHERE update_id = ?",
                (new_id, row["id"]),
            )
    return group_id


def latest_update(db, channel_id, platform, runtime_version):
    """The update a phone should run: the newest row for its channel, platform and runtime version."""
    return db.execute(
        """
        SELECT updates.*, assets.hash_b64url AS launch_asset_hash
        FROM updates
        JOIN assets ON assets.sha256 = updates.launch_asset
        WHERE updates.channel_id = ? AND updates.platform = ? AND updates.runtime_version = ?
        ORDER BY updates.created_at DESC, updates.rowid DESC
        LIMIT 1
        """,
        (channel_id, platform, runtime_version),
    ).fetchone()


def update_assets(db, update_id):
    """The non-bundle files of one update."""
    return db.execute(
        "SELECT assets.* FROM update_assets JOIN assets ON assets.sha256 = update_assets.asset_sha256 "
        "WHERE update_assets.update_id = ? ORDER BY assets.sha256",
        (update_id,),
    ).fetchall()


def log_check(db, update_id):
    db.execute("INSERT INTO checks (update_id, checked_at) VALUES (?, ?)", (update_id, utc_now()))


def release_history(db, channel_id):
    """A channel's releases, newest first, each with its platforms, live status and checks."""
    rows = db.execute(
        """
        SELECT updates.id, updates.group_id, updates.platform, updates.runtime_version,
               updates.message, updates.created_at,
               source.created_at AS rolled_back_from_at,
               (SELECT COUNT(*) FROM checks WHERE checks.update_id = updates.id) AS checks
        FROM updates
        LEFT JOIN updates AS source ON source.id = updates.rolled_back_from
        WHERE updates.channel_id = ?
        ORDER BY updates.created_at DESC, updates.rowid DESC
        """,
        (channel_id,),
    ).fetchall()

    releases = {}
    newer = set()
    for row in rows:
        release = releases.setdefault(row["group_id"], {
            "update_id": row["id"],
            "message": row["message"],
            "runtime_version": row["runtime_version"],
            "created_at": row["created_at"],
            "rolled_back_from_at": row["rolled_back_from_at"],
            "platforms": [],
            "live_platforms": [],
            "checks": 0,
        })
        release["platforms"].append(row["platform"])
        release["checks"] += row["checks"]
        key = (row["platform"], row["runtime_version"])
        if key not in newer:
            release["live_platforms"].append(row["platform"])
            newer.add(key)
    return list(releases.values())
