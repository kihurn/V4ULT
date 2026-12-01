"""Auto-linking, and fact identity that ignores links: the guard against duplicate facts."""

import pytest

from v4ult_hub.autolink import link_fact
from v4ult_hub.notes import strip_links
from v4ult_hub.writer import matching_facts

PEOPLE, PLACES = "Assistant/Memory/People", "Assistant/Memory/Places"
MUM, IPOH = f"{PEOPLE}/Mum.md", f"{PLACES}/Ipoh.md"


def link(fact, *notes, own=MUM, usable=lambda path: True):
    pairs = [n if isinstance(n, tuple) else (n, []) for n in notes or (MUM, IPOH)]
    result = link_fact(fact, pairs, own, usable)
    assert strip_links(result) == strip_links(fact)  # whatever it links
    return result


@pytest.mark.parametrize(
    "linked",
    [
        "Mum lives in [[Ipoh]]",
        "Mum lives in [[Ipoh|ipoh]]",
        "Mum lives in [[Ipoh\\|Ipoh]]",  # as typed inside a table
        "Mum lives in [[Assistant/Memory/Places/Ipoh|Ipoh]]",
        "Mum lives in [[Ipoh#Food|Ipoh]].",
        "[[Mum]] lives in [[Ipoh|IPOH]]",
        "mum lives in ipoh.",
    ],
)
def test_linked_and_unlinked_facts_are_one(linked):
    assert matching_facts({7: linked}, "Mum lives in Ipoh") == [7]
    assert matching_facts({7: "Mum lives in Ipoh"}, linked) == [7]


@pytest.mark.parametrize(
    ("typed", "shown"),
    [
        ("[[Ipoh]]", "Ipoh"),
        ("[[Ipoh#Food]]", "Ipoh#Food"),  # no alias: the target is the text
        ("[[Ipoh|]]", "Ipoh"),
        ("[[A|b]] and [[C]]", "b and C"),
        ("![[Ipoh]]", "![[Ipoh]]"),  # an embed is not a link
        ("[[unclosed", "[[unclosed"),
    ],
)
def test_strip_links(typed, shown):
    assert strip_links(typed) == shown


def test_different_places_stay_different():
    assert matching_facts({0: "lives in [[Ipoh]]"}, "lives in [[Melaka]]") == []


@pytest.mark.parametrize(
    ("fact", "expected"),
    [
        ("Lives in Ipoh", "Lives in [[Ipoh]]"),
        ("Lives in ipoh.", "Lives in [[Ipoh|ipoh]]."),
        ("Ipoh's food, Ipoh coffee", "[[Ipoh]]'s food, Ipoh coffee"),  # once per target
        ("Loves [[Ipoh]]; Ipoh again", "Loves [[Ipoh]]; Ipoh again"),
        ("Loves [[ipoh|home]]; Ipoh again", "Loves [[ipoh|home]]; Ipoh again"),
        ('(Ipoh), "Ipoh"', '([[Ipoh]]), "Ipoh"'),
        # whole words only
        ("Ipohan food", "Ipohan food"),
        ("an Ipoh-based firm", "an Ipoh-based firm"),
        ("new-Ipoh", "new-Ipoh"),
        ("#Ipoh @Ipoh Ipoh_1", "#Ipoh @Ipoh Ipoh_1"),
        # never inside these
        ("see `Ipoh` here", "see `Ipoh` here"),
        ("see ``a ` Ipoh`` here", "see ``a ` Ipoh`` here"),
        ("an open ` Ipoh", "an open ` Ipoh"),
        ("http://x.test/Ipoh", "http://x.test/Ipoh"),
        ("https://x.test/?q=Ipoh", "https://x.test/?q=Ipoh"),
        ("www.Ipoh.test", "www.Ipoh.test"),
        ("x.test/?q=Ipoh", "x.test/?q=Ipoh"),
        ("mail Ipoh@x.test or me@ipoh.test", "mail Ipoh@x.test or me@ipoh.test"),
        ("ipoh.com", "ipoh.com"),
        ("[Ipoh guide](http://x.test)", "[Ipoh guide](http://x.test)"),
        ("[the Ipoh one][1]", "[the Ipoh one][1]"),
        ("<span title='Ipoh'>x</span>", "<span title='Ipoh'>x</span>"),
        ("[[Ipoh food]] and ![[Ipoh]]", "[[Ipoh food]] and ![[Ipoh]]"),
        ("[Ipoh]", "[Ipoh]"),
        # a stray bracket pair: adding links could swallow text
        ("[[ then Ipoh", "[[ then Ipoh"),
        ("Ipoh ]] end", "Ipoh ]] end"),
        ("Ipoh. Then", "[[Ipoh]]. Then"),
    ],
)
def test_link_fact(fact, expected):
    assert link(fact) == expected


def test_longest_name_first_and_never_itself():
    york, new_york = f"{PLACES}/York.md", f"{PLACES}/New York.md"
    assert link("New York trip", york, new_york) == "[[New York]] trip"
    assert link("New York trip", york, new_york, own=new_york) == "New York trip"
    shop, corner = f"{PLACES}/Corner Shop Annexe.md", f"{PLACES}/Kopi Corner.md"
    assert link("Kopi Corner Shop Annexe", shop, corner) == "Kopi [[Corner Shop Annexe]]"
    assert link("Mum is in Ipoh") == "Mum is in [[Ipoh]]"


def test_own_name_is_claimed_before_the_note_exists():
    york = f"{PLACES}/York.md"
    assert link("New York trip", york, own=f"{PLACES}/New York.md") == "New York trip"


def test_aliases_link_to_the_stem():
    notes = ((IPOH, ["Bean Town", "IP"]),)
    assert link("bean town and IP", *notes) == "[[Ipoh|bean town]] and IP"  # short alias
    assert link("Bean Town, then Ipoh", *notes) == "[[Ipoh|Bean Town]], then Ipoh"


def test_names_shorter_than_three_characters_are_skipped():
    assert link("Ed is here", f"{PEOPLE}/Ed.md") == "Ed is here"


def test_ambiguous_names_are_not_linked():
    other = "Assistant/Memory/Events/Ipoh.md"
    assert link("in Ipoh", IPOH, other) == "in Ipoh"
    aliased = ((IPOH, ["Home"]), (f"{PLACES}/Klang.md", ["home"]))
    assert link("at Home", *aliased) == "at Home"


def test_a_stem_beats_another_notes_alias():
    notes = (IPOH, (f"{PLACES}/Klang.md", ["Ipoh"]))
    assert link("in Ipoh", *notes) == "in [[Ipoh]]"


def test_unusable_target_is_not_linked_nor_a_name_inside_it():
    assert link("in Ipoh", usable=lambda path: False) == "in Ipoh"
    old_town = f"{PLACES}/Ipoh Old Town.md"
    assert link("Ipoh Old Town", IPOH, old_town, usable=lambda p: p == IPOH) == "Ipoh Old Town"


@pytest.mark.parametrize("stem", ["C# Corner", "A^B club", "Odd [1] place", r"Odd\y"])
def test_names_that_break_link_syntax_are_skipped(stem):
    fact = f"at {stem} today"
    assert link(fact, f"{PLACES}/{stem}.md") == fact


def test_unicode_forms_match():
    nfd = "Renée"
    path = f"{PEOPLE}/{nfd}.md"
    assert link("met Renée", path) == f"met [[{nfd}|Renée]]"
    # A name followed by a combining mark is a different word.
    assert link("met Ipoh́", IPOH) == "met Ipoh́"


def test_regex_characters_in_names_are_literal():
    path = f"{PLACES}/Cafe (Old).md"
    assert link("at Cafe (Old) now", path) == "at [[Cafe (Old)]] now"


def test_a_fact_that_is_not_nfc_is_left_as_typed():
    fact = "Café in Ipoh"
    assert link(fact) == fact
