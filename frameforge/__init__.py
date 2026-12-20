"""FrameForge Studio helpers for OpenMontage.

Everything FrameForge adds to this fork lives in this package, in
``pipeline_defs/product-ad.yaml``, ``skills/pipelines/product-ad/`` and
``styles/apothecary-noir.yaml`` so upstream OpenMontage updates merge cleanly.

Modules:
    product_photos  prepare owner photos on a clean 1080x1920 canvas
    contact_sheet   clip-beside-photo review sheets for the asset gate
    checks          render / publish / caption checks (62 s, 1080x1920)
    approvals       signed approval queue that lives outside the project folder
    director        builds and runs the headless AI director command
    runner          unattended runner: start, resume, approve, stop, status
    worker_api      small private HTTP API so a web app can drive the runner
"""

TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
TARGET_SECONDS = 62.0
PIPELINE = "product-ad"

import re as _re

_PROJECT_ID = _re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def validate_project_id(project_id: object) -> str:
    """Return ``project_id`` if it is one safe folder name, else raise ValueError.

    Letters, digits, ``-`` and ``_`` only, up to 64 characters, so it can never
    be a path (``../x``, ``/abs``) or a hidden file.
    """
    if not isinstance(project_id, str) or not _PROJECT_ID.match(project_id):
        raise ValueError("project id must be 1-64 letters, digits, '-' or '_', starting with a letter or digit")
    return project_id
