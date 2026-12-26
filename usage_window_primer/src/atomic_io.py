"""Single-point bootstrap for ``atomic_write`` inside ``usage_window_primer``.

Places ``atomic_write`` directly under the repository root on ``sys.path`` so every
``src/`` module shares one import seam.
"""

from __future__ import annotations

import sys
from pathlib import Path

# atomic_write, at one fixed place: its folder directly under the repository root, two
# levels above this file's own folder, as process_run places bounded_run.
sys.path.append(str(Path(__file__).resolve().parents[2] / "atomic_write"))

from atomic_write import (  # noqa: E402 - import follows the sys.path bootstrap above
    ReadRefused as ReadRefused,
)
from atomic_write import (  # noqa: E402 - same bootstrap
    is_link_like as is_link_like,
)
from atomic_write import (  # noqa: E402 - same bootstrap
    read_bytes_nofollow as read_bytes_nofollow,
)
