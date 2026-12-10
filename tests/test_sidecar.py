

def test_taken_to_iso_accepts_exif_and_iso_separators():
    from joba_alben.sidecar import taken_to_iso
    assert taken_to_iso("2026:05:25 18:16:39") == ("2026-05-25T18:16:39", "second")
    assert taken_to_iso("2026-05-25 18:16:39") == ("2026-05-25T18:16:39", "second")
    assert taken_to_iso("2026-05") == ("2026-05", "month")
    assert taken_to_iso("1985") == ("1985", "year")
