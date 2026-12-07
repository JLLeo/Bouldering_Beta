from outdoor import keep_known_sources
from search import SourceRegistry, insert_markers


def test_registry_numbers_and_dedupes():
    reg = SourceRegistry()
    assert reg.add("A", "https://www.a.com/x") == 1
    assert reg.add("B", "https://b.org/") == 2
    assert reg.add("A again", "https://www.a.com/x") == 1
    assert reg.list()[0]["domain"] == "a.com"


def test_registry_seed_keeps_ids():
    reg = SourceRegistry(seed=[{"id": 4, "title": "T", "url": "https://t.com"}])
    assert reg.add("new", "https://n.com") == 5
    assert reg.ids() == {4, 5}


def test_insert_markers_uses_byte_offsets():
    text = "Café park. Then hike."
    end_first = len("Café park.".encode())
    assert insert_markers(text, [(end_first, [2]), (len(text.encode()), [1, 3])]) == "Café park.[S2] Then hike.[S1][S3]"


def test_keep_known_sources_drops_invented_ids():
    card = {
        "grade": {"text": "5.9", "sources": [1, 7]},
        "pitches": [{"number": 1, "sources": [9]}],
        "note": "Park here [S2] and there [S8]. Walk [S1, S9].",
    }
    clean = keep_known_sources(card, {1, 2})
    assert clean["grade"]["sources"] == [1]
    assert clean["pitches"][0]["sources"] == []
    assert clean["note"] == "Park here [S2] and there. Walk [S1]."
