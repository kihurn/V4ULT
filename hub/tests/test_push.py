import base64
import runpy
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid

from v4ult_hub.push import generate_keys

SCRIPT = Path(__file__).parents[1] / "scripts" / "gen_vapid_keys.py"


def public_of(private):
    raw = Vapid.from_string(private).public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


# -- keys


def test_generated_keys_are_a_pair():
    public, private = generate_keys()
    assert public_of(private) == public
    assert len(base64.urlsafe_b64decode(public + "=")) == 65


def test_script_prints_the_two_env_lines(capsys):
    runpy.run_path(str(SCRIPT), run_name="__main__")
    lines = capsys.readouterr().out.splitlines()
    names = [line.split("=", 1)[0] for line in lines]
    assert names == ["V4ULT_HUB_VAPID_PUBLIC_KEY", "V4ULT_HUB_VAPID_PRIVATE_KEY"]
    public, private = (line.split("=", 1)[1] for line in lines)
    assert public_of(private) == public
