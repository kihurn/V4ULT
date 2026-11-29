import pytest
from va_contracts.hub import SearchRequest, SearchResponse

from v4ult_hub.embed import HashEmbedder
from v4ult_hub.notes import parse_note
from v4ult_hub.search import rrf, search, search_core
from v4ult_hub.store import Store

EMB = HashEmbedder()
MOM = "Assistant/Memory/People/Mom.md"
TRIP = "Assistant/Memory/Events/Japan Trip.md"
RECIPE = "Notes/Ramen.md"


def add(store, path, md):
    note = parse_note(path, md)
    store.upsert_note(note, 1.0, EMB.embed([c.text for c in note.chunks]))


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / "index.sqlite", EMB.dim, EMB.name)
    add(store, MOM, "---\ntype: person\n---\n# Mom\nMom is planning the [[Japan Trip]]")
    add(store, TRIP, "---\ntype: event\n---\n# Japan Trip\nNine days in December\n## Food\nsushi")
    add(store, RECIPE, "ramen broth recipe with pork bones")
    return store


def core(store, query, k=5, types=None, folder=None, expand_links=False):
    return search_core(store, EMB, query, k, types, folder, expand_links)


def test_rrf_prefers_items_in_both_lists():
    fused = rrf([[1, 2, 3], [3, 4, 1]])
    assert fused[0][0] in (1, 3) and {i for i, _ in fused[:2]} == {1, 3}
    assert rrf([[7]]) == [(7, 1 / 61)]
    assert rrf([[], []]) == []


def test_keyword_exact_name_hit(store):
    hit = core(store, "ramen")[0]
    assert (hit.note_path, hit.heading, hit.via_link) == (RECIPE, "", False)
    assert hit.text == "ramen broth recipe with pork bones" and hit.frontmatter == {}
    assert hit.score == pytest.approx(2 / 61)


def test_type_filter_person_only(store):
    assert [h.note_path for h in core(store, "japan ramen", types=["person"])] == [MOM]


def test_folder_filter_limits_hits(store):
    assert [h.note_path for h in core(store, "japan mom", folder="Notes")] == [RECIPE]


def test_expand_links_adds_via_link_hit_with_half_score(store):
    plain = core(store, "Mom planning", k=1)
    assert [h.note_path for h in plain] == [MOM]
    parent, linked = core(store, "Mom planning", k=1, expand_links=True)
    assert parent == plain[0]
    assert (linked.note_path, linked.heading, linked.via_link) == (TRIP, "Japan Trip", True)
    assert linked.score == parent.score * 0.5
    assert linked.frontmatter == {"type": "event"}


def test_expand_links_skips_chunks_already_hit(store):
    hits = core(store, "Mom Japan Trip", k=10, expand_links=True)
    assert len(hits) == 4 and not any(h.via_link for h in hits)


def test_expand_links_capped_at_twice_k(store):
    add(store, "Hub.md", "hubword [[Mom]] [[Ramen]] [[Japan Trip]] [[Missing]]")
    hits = core(store, "hubword", k=1, expand_links=True)
    assert [h.note_path for h in hits] == ["Hub.md", MOM]


def test_k_respected(store):
    assert len(core(store, "japan", k=2)) == 2


def test_search_wraps_core_in_contract(store):
    ticks = iter([1.0, 1.25])
    req = SearchRequest(query="Mom planning", k=1, types=["person"], expand_links=True)
    res = search(store, EMB, req, clock=lambda: next(ticks))
    assert isinstance(res, SearchResponse) and res.took_ms == 250.0
    assert [(h.note_path, h.via_link) for h in res.hits] == [(MOM, False), (TRIP, True)]
    assert res.hits[0].heading == "Mom"


@pytest.mark.parametrize("path", ["Weird: x.md", r"Notes/back\slash.md", "Notes/../x.md"])
def test_invalid_path_hit_dropped(store, caplog, path):
    add(store, path, "zebra crossing")
    res = search(store, EMB, SearchRequest(query="zebra crossing", k=10))
    assert path not in [h.note_path for h in res.hits] and len(res.hits) == 4
    assert repr(path) in caplog.text


def test_unsafe_hit_does_not_reduce_k_or_expand(store, caplog):
    add(store, "Odd: y.md", "zebra zebra zebra [[Child]]")
    add(store, "One.md", "zebra zebra grazing near [[Odd: y]]")
    add(store, "Two.md", "zebra crossing the road slowly today")
    add(store, "Child.md", "unrelated words")
    for _ in range(2):
        hits = core(store, "zebra", k=2, expand_links=True)
        assert [(h.note_path, h.via_link) for h in hits] == [("One.md", False), ("Two.md", False)]
    [record] = caplog.records
    assert record.getMessage().endswith(repr("Odd: y.md"))
