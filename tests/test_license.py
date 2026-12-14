"""The MIT licence ships inside the installable integration folder.

The root `LICENSE` is the only maintained source; the copy must equal it byte for byte. The
directory name is spelled in pieces: this file must stay free of Home Assistant markers, so CI
runs it with the standalone tests (scripts/ci_changes.py).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LICENSE = ROOT / "LICENSE"
PACKAGED = ROOT / ("custom" + "_components") / "adaptive_areas" / "LICENSE"
# A fingerprint of the licence text, not a second copy of it: it fails when the text of both
# files is shortened or edited together. A deliberate licence change has to update it.
SHA256 = "389bc1010df36b5fdd56c89ea89d83b925fa07e50fff1e4af91766d2fd14658c"


def test_packaged_license_is_identical_to_the_root_license() -> None:
    """Both files exist and have the same bytes."""
    assert LICENSE.is_file()
    assert PACKAGED.is_file(), "copy LICENSE into the integration folder"
    assert PACKAGED.read_bytes() == LICENSE.read_bytes()


def test_license_text_is_complete_and_unchanged() -> None:
    """The original copyright notice and the whole MIT text are kept."""
    content = LICENSE.read_bytes()
    assert b"\nCopyright (c) 2022 Jan Seidl\n" in content
    assert hashlib.sha256(content).hexdigest() == SHA256
