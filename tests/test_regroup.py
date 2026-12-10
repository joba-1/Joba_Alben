"""regroup: time order, loosely grouped by place, rollback-able."""

import json

from joba_alben import album

A = (55.6761, 12.5683)       # two places > 400 m apart
B = (55.6800, 12.5910)


def setup(state, spec):
    """spec: list of (photo id, taken, place or None, orig name)."""
    with state.db.tx() as c:
        for pid, taken, ll, name in spec:
            exif = {"lat": ll[0], "lon": ll[1]} if ll else {}
            c.execute("UPDATE photo SET taken_at=?, exif_json=?, orig_name=? WHERE id=?",
                      (taken, json.dumps(exif), name, pid))


def layout(state):
    return [[r["id"] for r in state.db.q("SELECT id FROM photo WHERE page_id=? AND deleted_at IS NULL ORDER BY position",
                                         (p["id"],))] for p in state.db.q("SELECT id FROM page ORDER BY position")]


def test_plan_groups_by_day_and_place(state):
    ids = [r["id"] for r in state.db.q("SELECT id FROM photo ORDER BY id")]   # 6 photos
    setup(state, [
        (ids[0], "2026-05-01T09:00:00", A, "IMG_0001.HEIC"), (ids[1], "2026-05-01T09:05:00", A, "IMG_0002.HEIC"),
        (ids[2], "2026-05-01T09:10:00", None, "IMG_0003.HEIC"),   # no place: stays with its neighbours
        (ids[3], "2026-05-01T09:20:00", A, "IMG_0004.HEIC"),
        (ids[4], "2026-05-01T12:00:00", B, "IMG_0005.HEIC"),
        (ids[5], None, None, "IMG_0006.HEIC"),                     # undated: time of IMG_0005
    ])
    # A (4) spread evenly 2 + 2; B (2) does not fit onto A's last page (2 + 2 > 3)
    assert album.regroup_plan(state.db, 3) == [ids[0:2], ids[2:4], ids[4:6]]
    # with room on the last page, a small neighbouring group of the same day joins it
    setup(state, [(ids[5], "2026-05-02T10:00:00", A, "IMG_0006.HEIC")])
    assert album.regroup_plan(state.db, 3) == [ids[0:2], ids[2:5], [ids[5]]]


def test_plan_leaves_removed_photos_out(state):
    ids = [r["id"] for r in state.db.q("SELECT id FROM photo ORDER BY id")]
    album.apply_op(state.db, {"op": "photo.delete", "photo": ids[0]}, "admin@example.org")
    planned = [i for page in album.regroup_plan(state.db, 4) for i in page]
    assert ids[0] not in planned and sorted(planned) == ids[1:]


def test_apply_layout_is_logged_and_rollback_restores(state):
    before_rev, before = state.db.album_rev(), layout(state)
    ids = [i for page in before for i in page]
    plan = [list(reversed(ids[:3])), ids[3:]]
    album.apply_layout(state.db, plan, "admin@example.org")
    assert [p for p in layout(state) if p] == plan and len(layout(state)) == 2
    album.rollback_to(state.db, before_rev, "admin@example.org")
    assert layout(state) == before
