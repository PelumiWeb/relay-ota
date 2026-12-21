import os
import stat

from helpers import env_flag, load_secret_key


def test_secret_key_is_created_once_and_kept(tmp_path):
    data_dir = tmp_path / "data"
    key = load_secret_key(str(data_dir))
    assert len(key) == 64
    assert load_secret_key(str(data_dir)) == key
    assert stat.S_IMODE(os.stat(data_dir / ".secret_key").st_mode) == 0o600
    assert os.listdir(data_dir) == [".secret_key"]  # no temporary files left behind


def test_env_flag(monkeypatch):
    for value, expected in [("1", True), ("true", True), (" Yes ", True), ("0", False), ("", False), ("no", False)]:
        monkeypatch.setenv("RELAY_TEST_FLAG", value)
        assert env_flag("RELAY_TEST_FLAG") is expected
    monkeypatch.delenv("RELAY_TEST_FLAG")
    assert env_flag("RELAY_TEST_FLAG") is False
