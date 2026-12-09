"""Names for seeded photos from the shared faces DB, and the built-in album style."""

import sqlite3

import yaml

from joba_alben.config import ALBUM_STYLE
from joba_alben.redescribe import add_people, archive_paths, people_from_faces_db


def faces_db(path):
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE clusters (id INTEGER PRIMARY KEY, kind TEXT, label TEXT, created_at TEXT);
        CREATE TABLE faces (id INTEGER PRIMARY KEY, image_path TEXT, kind TEXT, bbox_x1 REAL, bbox_y1 REAL,
                            bbox_x2 REAL, bbox_y2 REAL, det_score REAL, embedding BLOB, cluster_id INTEGER, detected_at TEXT);
        CREATE TABLE processed (image_path TEXT PRIMARY KEY, kind TEXT, processed_at TEXT);
        INSERT INTO clusters VALUES (1, 'person', 'Caro', ''), (2, 'person', 'Joachim', ''),
                                    (17, 'person', NULL, ''), (5, 'person', '__ignore__', '');
        INSERT INTO processed VALUES ('2026/05/IMG_1.HEIC', 'image', ''), ('2026/05/IMG_2.HEIC', 'image', ''),
                                     ('2025/01/IMG_3.HEIC', 'image', '');
        INSERT INTO faces VALUES (1, '2026/05/IMG_1.HEIC', 'person', 0.6, 0, 0, 0, 1, x'00', 1, ''),
                                 (2, '2026/05/IMG_1.HEIC', 'person', 0.1, 0, 0, 0, 1, x'00', 2, ''),
                                 (3, '2026/05/IMG_1.HEIC', 'person', 0.3, 0, 0, 0, 1, x'00', 17, ''),
                                 (4, '2026/05/IMG_1.HEIC', 'person', 0.9, 0, 0, 0, 1, x'00', 5, ''),
                                 (5, '2025/01/IMG_3.HEIC', 'person', 0.5, 0, 0, 0, 1, x'00', 1, '');
    """)
    con.commit()
    con.close()


def test_people_from_faces_db(tmp_path):
    db = tmp_path / "faces.sqlite"
    faces_db(db)
    # left to right, unnamed as placeholder, __ignore__ left out
    assert people_from_faces_db(db, archive_paths("2026/IMG_1.heic", "IMG_1.HEIC", "2026-05-26T10:00:00")) \
        == "Known: Joachim, Caro\nUnknown: person_017"
    assert people_from_faces_db(db, ["2026/05/IMG_2.HEIC"]) is None              # processed, no faces
    assert people_from_faces_db(db, ["x/IMG_3.HEIC"]) == "Known: Caro"           # unique name match elsewhere
    assert people_from_faces_db(db, ["2026/05/IMG_9.HEIC"]) is None              # unknown photo
    assert people_from_faces_db(tmp_path / "missing.sqlite", ["a"]) is None
    assert add_people("## File\n\nx\n", "Known: Caro").endswith("## People\n\nKnown: Caro\n")
    assert add_people("## People\n\nKnown: Ute\n", "Known: Caro") == "## People\n\nKnown: Ute\n"


def test_fotoarchiv_config_uses_built_in_album_style(tmp_path, monkeypatch):
    from joba_alben import cli
    base = tmp_path / "base.yaml"
    base.write_text(yaml.safe_dump({"describe": {"extra_instructions": "library style"}, "faces": {"db": "/f"}}))
    out = tmp_path / "out.yaml"
    album = tmp_path / "album.yaml"
    album.write_text(yaml.safe_dump({"instance": {"name": "t", "title": "T"}, "data": {"dir": str(tmp_path / "d")},
                                     "admin": {"email": "a@example.org"}}))
    monkeypatch.setattr("sys.argv", ["joba-alben", "--config", str(album), "fotoarchiv-config", "--base", str(base),
                                     "--out", str(out)])
    cli.main()
    assert yaml.safe_load(out.read_text().split("\n", 1)[1])["describe"]["extra_instructions"] == ALBUM_STYLE
