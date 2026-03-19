"""Creating Taginfo project file.

See https://wiki.openstreetmap.org/wiki/Taginfo/Projects
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from map_machine import (
    __author__,
    __description__,
    __doc_url__,
    __email__,
    __project__,
    __url__,
)
from map_machine.scheme import Scheme
from map_machine.workspace import workspace

logger: logging.Logger = logging.getLogger(__name__)


class TaginfoProjectFile:
    """JSON structure with OpenStreetMap tag usage."""

    def __init__(self, path: Path, scheme: Scheme) -> None:
        """Initialize Taginfo project file."""
        self.path: Path = path
        self.scheme: Scheme = scheme

    def write(self) -> None:
        """Write Taginfo JSON file."""
        data: dict[str, Any] = {
            "project": __project__,
            "description": __description__,
            "project_url": __url__,
            "doc_url": __doc_url__,
            "author": __author__,
            "author_email": __email__,
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        }

        with open(self.path, "w") as file:
            json.dump(data, file, indent=2)


def write_taginfo_project_file(scheme: Scheme) -> None:
    """Write Taginfo JSON file."""
    out_file: Path = workspace.get_taginfo_file_path()
    logger.info("Write Map Machine project file for Taginfo to %s...", out_file)
    taginfo_project_file: TaginfoProjectFile = TaginfoProjectFile(
        out_file, scheme
    )
    taginfo_project_file.write()
