"""Reading an `npx expo export` zip and storing its files as storage/<sha256>."""

import json
import mimetypes
import os
import re
import tempfile
import zipfile
import zlib
from dataclasses import dataclass

from protocol import LAUNCH_ASSET_CONTENT_TYPE, PLATFORMS, file_hashes

MAX_UNZIPPED_BYTES = 250 * 1024 * 1024  # against zip bombs

EXTENSION_PATTERN = re.compile(r"[A-Za-z0-9]{1,16}")


class UploadError(ValueError):
    """The upload can't be published. The message is written to be shown to the user."""


@dataclass
class ExportFile:
    data: bytes
    sha256: str
    hash_b64url: str
    content_type: str
    file_extension: str | None


@dataclass
class PlatformExport:
    bundle: ExportFile
    assets: list[ExportFile]


@dataclass
class Export:
    platforms: dict[str, PlatformExport]
    expo_config: str | None

    def files(self):
        unique = {}
        for platform in self.platforms.values():
            for file in [platform.bundle, *platform.assets]:
                unique[file.sha256] = file
        return list(unique.values())


def is_safe_path(name):
    """False for an absolute path (/x, C:/x) or one with a ".." part: the zip slip attack."""
    name = name.replace("\\", "/")
    if name.startswith("/") or (len(name) >= 2 and name[1] == ":"):
        return False
    return ".." not in name.split("/")


def read_export(fileobj, max_unzipped=MAX_UNZIPPED_BYTES):
    """Validate an uploaded export zip and return its files, or raise UploadError."""
    try:
        archive = zipfile.ZipFile(fileobj)
    except (zipfile.BadZipFile, OSError, EOFError):
        raise UploadError("That file isn't a valid .zip.")

    with archive:
        entries = {}
        for info in archive.infolist():
            if not is_safe_path(info.filename):
                raise UploadError(f"Rejected the upload: unsafe path in zip: {info.filename}")
            if not info.is_dir():
                entries[info.filename.replace("\\", "/")] = info

        root = _find_root(entries)
        remaining = max_unzipped
        cache = {}

        def read(path):
            nonlocal remaining
            if path not in cache:
                info = entries.get(root + path)
                if info is None:
                    raise UploadError(f"metadata.json lists {path}, but the zip doesn't contain it.")
                remaining -= info.file_size
                if remaining < 0:
                    raise UploadError("The export is too large once unzipped.")
                try:
                    cache[path] = archive.read(info)
                except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError):
                    raise UploadError(f"Couldn't read {path} from the zip; it may be corrupt.")
            return cache[path]

        metadata = _parse_json(read("metadata.json"), "metadata.json")
        file_metadata = metadata.get("fileMetadata")
        if not isinstance(file_metadata, dict):
            raise UploadError("metadata.json has no fileMetadata section.")

        platforms = {}
        for platform in PLATFORMS:
            listing = file_metadata.get(platform)
            if listing is None:
                continue
            if not (
                isinstance(listing, dict)
                and isinstance(listing.get("bundle"), str)
                and isinstance(listing.get("assets", []), list)
            ):
                raise UploadError(f"metadata.json's {platform} section is malformed.")

            bundle = _export_file(read(listing["bundle"]), None)
            assets = []
            for item in listing.get("assets", []):
                if not (isinstance(item, dict) and isinstance(item.get("path"), str)):
                    raise UploadError(f"metadata.json lists a malformed {platform} asset.")
                assets.append(_export_file(read(item["path"]), item.get("ext") or ""))
            platforms[platform] = PlatformExport(bundle, assets)

        if not platforms:
            raise UploadError("metadata.json has no iOS or Android bundle. Was it made by `npx expo export`?")

        expo_config = None
        if root + "expoConfig.json" in entries:
            hint = " Make it with `npx expo config --type public --json`, or leave it out of the zip."
            expo_config = json.dumps(_parse_json(read("expoConfig.json"), "expoConfig.json", hint))

    return Export(platforms, expo_config)


def save_files(storage_dir, export):
    """Write each file of the export to storage_dir/<sha256>, skipping files already stored."""
    os.makedirs(storage_dir, exist_ok=True)
    for file in export.files():
        path = os.path.join(storage_dir, file.sha256)
        if os.path.exists(path):
            continue

        # Write to a temporary name, then rename, so a crash never leaves a partial file.
        fd, temp_path = tempfile.mkstemp(dir=storage_dir, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(file.data)
            os.replace(temp_path, path)
        except BaseException:
            if os.path.exists(temp_path):
                os.remove(temp_path)
            raise


def _find_root(entries):
    """Return the folder inside the zip that holds metadata.json: "" or e.g. "dist/"."""
    if "metadata.json" in entries:
        return ""
    roots = [
        name.removesuffix("metadata.json")
        for name in entries
        if name.count("/") == 1 and name.endswith("/metadata.json")
    ]
    if len(roots) == 1:
        return roots[0]
    raise UploadError("No metadata.json found. Upload a zip of the dist/ folder from `npx expo export`.")


def _parse_json(data, name, hint=""):
    if not data.strip():
        raise UploadError(f"{name} is empty.{hint}")
    try:
        value = json.loads(data)
    except ValueError:
        raise UploadError(f"{name} isn't valid JSON.{hint}")
    if not isinstance(value, dict):
        raise UploadError(f"{name} should contain a JSON object.")
    return value


def _export_file(data, ext):
    sha256, hash_b64url = file_hashes(data)
    if ext is None:
        return ExportFile(data, sha256, hash_b64url, LAUNCH_ASSET_CONTENT_TYPE, None)

    ext = str(ext).lstrip(".")
    if ext and not EXTENSION_PATTERN.fullmatch(ext):
        raise UploadError(f"metadata.json lists an asset with a strange extension: {ext!r}")
    content_type = mimetypes.guess_type("file." + ext)[0] if ext else None
    return ExportFile(
        data,
        sha256,
        hash_b64url,
        content_type or "application/octet-stream",
        "." + ext if ext else None,
    )
