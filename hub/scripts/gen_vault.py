"""Write a synthetic vault for the contract test and the latency benchmark.

The same ``--notes`` and ``--seed`` give byte-identical files. ``Assistant/Changelog.md``
is left to the hub, so the hub's ``notes_indexed`` equals ``--notes``.
"""

import argparse
import random
from datetime import date, timedelta
from itertools import product
from pathlib import Path

from va_contracts.hub import NoteType

from v4ult_hub.vault_layout import MEMORY_FOLDERS, PROFILE

PEOPLE = [
    "Aisyah",
    "Hafiz",
    "Farah",
    "Amirul",
    "Nurul",
    "Faizal",
    "Siti",
    "Hakim",
    "Mei-Ling",
    "Wei-Jie",
    "Xin-Yi",
    "Kok-Leong",
    "Priya",
    "Arjun",
    "Kavitha",
    "Suresh",
    "Daniel",
    "Sofea",
    "Iskandar",
    "Balqis",
]
FAMILY = [
    "Abdullah",
    "Rahman",
    "Ismail",
    "Yusof",
    "Tan",
    "Lim",
    "Wong",
    "Lee",
    "Raj",
    "Kumar",
    "Nair",
    "Othman",
    "Zainal",
]
PLACES = (
    "Cheras",
    "Bangsar",
    "Ampang",
    "Gombak",
    "Setapak",
    "Kajang",
    "Petaling Jaya",
    "Shah Alam",
    "Bukit Bintang",
    "Kampung Baru",
    "Seremban",
    "Melaka",
    "Ipoh",
    "Taiping",
    "Alor Setar",
    "Kuala Terengganu",
    "Kota Bharu",
    "Kuantan",
    "Batu Pahat",
    "Sungai Buloh",
    "Teluk Intan",
    "Port Dickson",
)
SPOTS = (
    "Pasar",
    "Taman",
    "Warung",
    "Stesen",
    "Pantai",
    "Kedai Kopi",
    "Klinik",
    "Perpustakaan",
    "Gerai",
    "Dewan",
)
TASTES = ("Spicy", "Sweet", "Iced", "Homemade", "Morning", "Late-night", "Quiet", "Weekend")
THINGS = (
    "nasi lemak",
    "laksa",
    "roti canai",
    "teh tarik",
    "char kway teow",
    "durian",
    "satay",
    "cendol",
    "badminton",
    "cycling",
    "podcasts",
    "gardening",
)
OCCASIONS = (
    "Wedding",
    "Reunion",
    "Hari Raya open house",
    "Marathon",
    "Workshop",
    "Birthday",
    "Road trip",
    "Conference",
    "Clinic visit",
    "Kenduri",
)
TOPICS = (
    "Groceries",
    "Packing",
    "Renovation",
    "Budget",
    "Reading",
    "Recipes",
    "Car service",
    "Study plan",
    "Garden",
    "Travel ideas",
)
ITEMS = (
    "santan",
    "ikan bilis",
    "batteries",
    "passport",
    "paint",
    "receipts",
    "umbrella",
    "tickets",
    "charger",
    "sambal",
    "rice",
    "light bulbs",
)
PHRASES = (
    "likes",
    "usually visits",
    "asked about",
    "booked a table at",
    "is planning a trip to",
    "remembers the traffic near",
    "wants a reminder about",
    "recommends",
)
TIMES = (
    "on weekends",
    "after work",
    "during Ramadan",
    "before breakfast",
    "next month",
    "when it rains",
    "every Friday",
    "with family",
)
AGENTS = ("voice-session/synthetic", "otto/synthetic")

# Memory folder -> (note type, names)
ENTITIES = {
    "People": ("person", [f"{a} {b}" for a, b in product(PEOPLE, FAMILY)]),
    "Places": ("place", [f"{a} {b}" for a, b in product(SPOTS, PLACES)]),
    "Preferences": ("preference", [f"{a} {b}" for a, b in product(TASTES, THINGS)]),
    "Events": ("event", [f"{a} in {b}" for a, b in product(OCCASIONS, PLACES)]),
}
DOCUMENTS = {"Notes": "note", "Lists": "list", "Tasks": "task"}
_FIRST_DAY = date(2025, 1, 1)  # fixed: output must not depend on today


def _names(rng: random.Random, pool: list[str], count: int) -> list[str]:
    """``count`` distinct names; past the pool's size, numbered."""
    pool = rng.sample(pool, len(pool))
    return [
        pool[i % len(pool)] + (f" {i // len(pool) + 1}" if i >= len(pool) else "")
        for i in range(count)
    ]


def _day(rng: random.Random) -> date:
    return _FIRST_DAY + timedelta(days=rng.randrange(600))


def _sentence(rng: random.Random, links: list[str]) -> str:
    """One fact, about a thing, a place or (as a wiki link) another note."""
    if links and rng.random() < 0.5:
        target = f"[[{rng.choice(links)}]]"
    else:
        target = rng.choice((*THINGS, *PLACES))
    return f"{rng.choice(PHRASES).capitalize()} {target} {rng.choice(TIMES)}."


def _bullets(rng: random.Random, links: list[str], low: int, high: int) -> str:
    return "".join(f"- {_sentence(rng, links)}\n" for _ in range(rng.randint(low, high)))


def _note(head: dict[str, object], body: str) -> str:
    lines = "".join(f"{key}: {value}\n" for key, value in head.items())
    return f"---\n{lines}---\n{body}"


def build(notes: int, seed: int) -> dict[str, str]:
    """Vault-relative path -> text, ``notes`` of them (at least 2)."""
    rng = random.Random(seed)
    spare = notes - 2  # the profile and the lexicon
    per_type = min(notes // 10, spare // len(ENTITIES))
    sessions = min(notes * 15 // 100, spare - per_type * len(ENTITIES))
    documents = spare - per_type * len(ENTITIES) - sessions

    entities = {folder: _names(rng, pool, per_type) for folder, (_, pool) in ENTITIES.items()}
    folders = [list(DOCUMENTS)[i % len(DOCUMENTS)] for i in range(documents)]
    titles = _names(rng, [f"{a} for {b}" for a, b in product(TOPICS, PLACES)], documents)
    links = [name for names in entities.values() for name in names] + titles

    vault = {}
    for folder, names in entities.items():
        kind = ENTITIES[folder][0]
        for name in names:
            head = {"type": kind, "updated": _day(rng), "sources": f"[{rng.choice(AGENTS)}]"}
            body = (
                f"# {name}\n{_bullets(rng, links, 2, 5)}\n## History\n{_bullets(rng, links, 1, 3)}"
            )
            vault[f"{MEMORY_FOLDERS[NoteType(kind)]}/{name}.md"] = _note(head, body)

    for number in range(sessions):
        day = _day(rng)
        stem = f"synthetic-{number + 1:05d}"
        head = {"type": "session", "date": day, "source": f"voice-session/{stem}"}
        body = f"# Session {day}\n\n{_sentence(rng, links)} {_sentence(rng, links)}\n"
        vault[f"Assistant/Sessions/{day:%Y/%m}/{stem}.md"] = _note(head, body)

    for folder, title in zip(folders, titles, strict=True):
        kind = DOCUMENTS[folder]
        created = _day(rng)
        head = {
            "type": kind,
            "created": created,
            "updated": created + timedelta(days=rng.randrange(30)),
            "source": "otto",
            "tags": "[synthetic]",
        }
        if kind == "note":
            body = f"# {title}\n\n{_sentence(rng, links)}\n\n## Details\n"
            body += _bullets(rng, links, 2, 6)
        else:
            items = "".join(
                f"- [{rng.choice((' ', 'x'))}] {item}\n"
                for item in rng.sample(ITEMS, rng.randint(3, 8))
            )
            body = f"# {title}\n{items}\n## Notes\n{_bullets(rng, links, 1, 3)}"
        vault[f"{folder}/{title}.md"] = _note(head, body)

    head = {"type": "profile", "updated": _FIRST_DAY, "sources": "[otto/synthetic]"}
    vault[PROFILE] = _note(head, f"# Profile\n{_bullets(rng, links, 4, 6)}")
    rows = "".join(f"| {place} | {place.lower()} | true |\n" for place in PLACES)
    table = "| term | respelling | stt_hint |\n| --- | --- | --- |\n"
    vault["Assistant/Lexicon.md"] = f"# Lexicon\n\n{table}{rows}"
    return vault


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--notes", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument(
        "--force",
        action="store_true",
        help="write into a non-empty directory: same names are overwritten, nothing is deleted",
    )
    args = parser.parse_args(argv)
    if args.notes < 2:
        parser.error("--notes must be at least 2")
    if args.out.exists() and not args.out.is_dir():
        parser.error(f"--out is not a directory: {args.out}")
    if not args.force and args.out.is_dir() and any(args.out.iterdir()):
        parser.error(f"--out is not empty (--force to write anyway): {args.out}")
    vault = build(args.notes, args.seed)
    for rel, text in vault.items():
        path = args.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))  # bytes: the same newlines everywhere
    print(f"wrote {len(vault)} notes to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
