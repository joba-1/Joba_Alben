"""1.3.0 renamed the config key photosync: to fotoarchiv: - an old key must fail loudly."""
import pytest

from joba_alben.config import Config


def test_old_photosync_key_is_rejected(tmp_path):
    p = tmp_path / "a.yaml"
    p.write_text("instance: {name: a, visibility: private}\nphotosync: {enabled: true}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="renamed to 'fotoarchiv:'"):
        Config.load(p)


def test_fotoarchiv_key_defaults_off(tmp_path):
    p = tmp_path / "a.yaml"
    p.write_text("instance: {name: a, visibility: private}\n", encoding="utf-8")
    assert Config.load(p)["fotoarchiv"]["enabled"] is False
