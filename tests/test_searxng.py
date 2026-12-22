import hashlib
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_new_settings_restart_searxng():
    checksum = hashlib.sha256((ROOT / "searxng/settings.yml").read_bytes()).hexdigest()[:12]
    assert f'settings: "{checksum}"' in (ROOT / "docker-compose.yml").read_text(), f'set the label to "{checksum}"'
