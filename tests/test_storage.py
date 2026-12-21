import io
import json
import os
import zipfile

import pytest

from conftest import BUNDLE_V1, ICON, export_zip
from protocol import file_hashes
from storage import UploadError, is_safe_path, read_export, save_files


def read(data, **kwargs):
    return read_export(io.BytesIO(data), **kwargs)


def test_reads_both_platforms_and_types_files():
    export = read(export_zip())
    assert set(export.platforms) == {"ios", "android"}
    bundle = export.platforms["ios"].bundle
    assert bundle.data == BUNDLE_V1
    assert (bundle.content_type, bundle.file_extension) == ("application/javascript", None)
    icon = export.platforms["android"].assets[0]
    assert (icon.content_type, icon.file_extension) == ("image/png", ".png")
    assert icon.hash_b64url == file_hashes(ICON)[1]


def test_accepts_zip_of_the_dist_folder_itself():
    assert set(read(export_zip(prefix="dist/")).platforms) == {"ios", "android"}


def test_identical_files_are_listed_once():
    # Both platforms share the bundle bytes and the icon here.
    assert len(read(export_zip()).files()) == 2


def test_reads_optional_expo_config():
    export = read(export_zip(extra={"expoConfig.json": json.dumps({"name": "Demo"})}))
    assert json.loads(export.expo_config) == {"name": "Demo"}


@pytest.mark.parametrize("name", ["../evil", "assets/../../evil", "/etc/evil", "C:/evil", "..\\evil"])
def test_rejects_zip_slip_paths(name):
    with pytest.raises(UploadError, match="unsafe path"):
        read(export_zip(extra={name: b"x"}))
    assert not is_safe_path(name)


def test_allows_dots_inside_names():
    assert is_safe_path("assets/file..name.png")


def test_rejects_missing_metadata():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("bundle.js", BUNDLE_V1)
    with pytest.raises(UploadError, match="No metadata.json"):
        read(buffer.getvalue())


def test_rejects_metadata_listing_a_missing_file():
    metadata = {"fileMetadata": {"ios": {"bundle": "_expo/static/js/ios/entry-abc.hbc",
                                         "assets": [{"path": "assets/missing", "ext": "png"}]}}}
    with pytest.raises(UploadError, match="assets/missing"):
        read(export_zip(platforms=("ios",), metadata=metadata))


def test_rejects_metadata_without_a_mobile_bundle():
    with pytest.raises(UploadError, match="no iOS or Android"):
        read(export_zip(metadata={"fileMetadata": {"web": {"bundle": "x", "assets": []}}}))


def test_rejects_empty_expo_config_with_a_hint():
    # What a failed `npx expo config ... > dist/expoConfig.json` leaves behind.
    with pytest.raises(UploadError, match="expoConfig.json is empty. Make it with"):
        read(export_zip(extra={"expoConfig.json": ""}))


def test_rejects_invalid_json():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("metadata.json", "{not json")
    with pytest.raises(UploadError, match="isn't valid JSON"):
        read(buffer.getvalue())


def test_rejects_non_zip():
    with pytest.raises(UploadError, match="valid .zip"):
        read(b"definitely not a zip")


def test_rejects_exports_too_large_once_unzipped():
    with pytest.raises(UploadError, match="too large"):
        read(export_zip(bundle=b"\0" * 10_000), max_unzipped=5_000)


def test_save_files_is_content_addressed(tmp_path):
    export = read(export_zip())
    save_files(str(tmp_path), export)
    save_files(str(tmp_path), export)  # a second upload of the same bytes adds nothing
    names = sorted(os.listdir(tmp_path))
    assert names == sorted(file_hashes(data)[0] for data in (BUNDLE_V1, ICON))
    with open(tmp_path / file_hashes(ICON)[0], "rb") as stored:
        assert stored.read() == ICON
