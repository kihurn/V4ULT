"""Organise for a note whose headings are whole bold lines."""

import pytest

from v4ult_hub.organise import organise_text
from v4ult_hub.own_headings import lay_out

NOTE = """# Storage

1. Kinds of storage
2. Where each fits

**++Kinds of storage++**
based on two kinds
- **Block** (raw)
    - **Object** (keyed)
- **File** (shared)


**++Where each fits++**
**Archive (cheap)**
- tapes
  
- disks

**Live (fast)**
To read quickly, use
- memory
- flash

To write quickly, use
- a log

"cheap" = **tape**
"fast" = **flash**

A long closing paragraph that nobody would want as a point because it runs on and on, well past \
the length of any point in this note, and says things in full sentences like this one does here.
"""

WANTED = """# Storage

1. Kinds of storage
2. Where each fits

## Kinds of storage
- based on two kinds
  - **Block** (raw)
    - **Object** (keyed)
  - **File** (shared)

## Where each fits

### Archive (cheap)
- tapes
- disks

### Live (fast)
- To read quickly, use
  - memory
  - flash
- To write quickly, use
  - a log

- "cheap" = **tape**
- "fast" = **flash**

A long closing"""


def test_bold_lines_become_headings_and_nothing_moves():
    found = organise_text(NOTE)
    assert found.engine == "headings"
    assert found.text.startswith(WANTED)
    assert [s.title for s in found.sections][:2] == ["Kinds of storage", "Where each fits"]
    assert organise_text(found.text).text == found.text  # a second press changes nothing


def test_the_model_is_not_asked():
    class Never:
        def __getattr__(self, name):
            raise AssertionError(name)

    assert organise_text(NOTE, Never(), mode="plan", cloud=Never()).engine == "headings"


def test_one_kind_of_bold_line_makes_one_level():
    out = lay_out(["**1. One?**", "an answer", "", "**2. Two?**", "another answer"])
    assert out == ["## 1. One?", "an answer", "", "## 2. Two?", "another answer"]


@pytest.mark.parametrize(
    "lines",
    [
        ["plain", "**One heading** is not enough", "**Alone**"],
        ["```", "**a**", "**b**", "```"],
        ["**bold** and **bold**", "**also** this **one**"],
    ],
)
def test_other_notes_are_left_to_the_other_ways(lines):
    assert lay_out(lines) is None


def test_code_tables_and_quotes_stay_as_they_are():
    kept = ["```py", "  x = 1", "```", "", "| a | b |", "|---|---|", "| 1 | 2 |", "", "> said"]
    out = lay_out(["**One**", *kept, "", "**Two**", "- a", "- b"])
    assert out == ["## One", *kept, "", "## Two", "- a", "- b"]


def test_crlf_and_frontmatter_stay():
    text = "---\r\ntype: note\r\n---\r\n**A**\r\n- x\r\n\r\n**B**\r\n- y\r\n"
    found = organise_text(text)
    assert found.text == "## A\r\n- x\r\n\r\n## B\r\n- y\r\n"
