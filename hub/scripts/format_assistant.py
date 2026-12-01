"""Tidy the changed ``Assistant/`` notes once, by the "Clean up" rules.

    python scripts/format_assistant.py --vault ~/vault --data-dir ~/.local/share/v4ult-hub

Safe beside the running hub: a note is only replaced if nobody changed it meanwhile, and the
hub's watcher indexes the result.
"""

import argparse
import logging
import os
import sys
from pathlib import Path

from v4ult_hub.config import HubSettings
from v4ult_hub.format import tidy_assistant


class _NoIndex:
    """The running hub owns the index; all this process knows of edits is the file time."""

    def last_external_change(self, rel):
        return None

    def is_own_write(self, rel, mtime):
        return False

    def mark_own_write(self, rel, mtime):
        pass

    def index_path(self, rel):
        pass


def _default(name: str) -> str | None:
    field = HubSettings.model_fields[name]
    value = os.environ.get(f"V4ULT_HUB_{name.upper()}")
    return value or (None if field.is_required() else field.default)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for flag, name in (
        ("--vault", "vault_path"),
        ("--data-dir", "data_dir"),
    ):
        value = _default(name)
        parser.add_argument(flag, dest=name, default=value, required=value is None)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    vault, data = Path(args.vault_path).expanduser(), Path(args.data_dir).expanduser()
    if not (vault / "Assistant").is_dir():
        parser.error(f"no Assistant/ folder in {vault}")
    if data.resolve().is_relative_to(vault.resolve()):
        parser.error("the data dir must be outside the vault")
    grace = float(_default("human_edit_grace_s"))
    result = tidy_assistant(vault, data, _NoIndex(), grace_s=grace)
    print(
        f"changed {len(result.changed)}, unchanged {len(result.unchanged)}, "
        f"skipped {len(result.skipped)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
