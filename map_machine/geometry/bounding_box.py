"""Rectangle that limits the space on the map."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import numpy as np

__author__ = "Sergey Vartanov"
__email__ = "me@enzet.ru"

logger: logging.Logger = logging.getLogger(__name__)

LATITUDE_MAX_DIFFERENCE: float = 0.5
LONGITUDE_MAX_DIFFERENCE: float = 0.5

FLOAT_PATTERN: str = r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?"
BOUNDING_BOX_PATTERN: re.Pattern = re.compile(
    rf"(?P<left>{FLOAT_PATTERN}),"
    rf"(?P<bottom>{FLOAT_PATTERN}),"
    rf"(?P<right>{FLOAT_PATTERN}),"
    rf"(?P<top>{FLOAT_PATTERN})"
)


def floor(value: float) -> float:
    """Round down to 3 digits after the point."""
    return np.floor(value * 1000.0) / 1000.0


def ceil(value: float) -> float:
    """Round up to 3 digits after the point."""
    return np.ceil(value * 1000.0) / 1000.0


@dataclass
class BoundingBox:
    """Rectangle that limits the space on the map."""
    left: float
    bottom: float
    right: float
    top: float

    @classmethod
    def from_text(cls, bounding_box: str) ->BoundingBox:
        """Parse bounding box string representation.

        Note, that:
            left < right
            bottom < top

        :param bounding_box: bounding box string representation in the form of
            <minimum longitude>,<minimum latitude>,
            <maximum longitude>,<maximum latitude> or simply
            <left>,<bottom>,<right>,<top>.
        """
        match = BOUNDING_BOX_PATTERN.match(bounding_box)
        if not match:
            raise ValueError(f"Invalid bounding box format: {bounding_box}")
        return cls(
            left=float(match.group("left")),
            bottom=float(match.group("bottom")),
            right=float(match.group("right")),
            top=float(match.group("top")),
        )

    @classmethod
    def from_coordinates(cls, coordinates: np.ndarray, zoom_level: float,
        width: float, height: float) ->BoundingBox:
        """Compute bounding box.

        From center coordinates, zoom level and image size.

        :param coordinates: bounding box central coordinates
        :param zoom_level: resulting image zoom level
        :param width: resulting image width
        :param height: resulting image height
        """
        center_lat, center_lon = coordinates[0], coordinates[1]

        # Web Mercator: 256 pixels at zoom 0
        # At zoom level z, there are 2^z tiles, each 256 pixels
        # So the world is 256 * 2^z pixels wide at the equator
        pixels_per_degree = (256.0 * (2.0 ** zoom_level)) / 360.0

        # Longitude span (constant at equator)
        lon_span = width / pixels_per_degree

        # Latitude span (constant, but we need to adjust for latitude)
        # At latitude lat, the mercator y coordinate is different
        # Use the standard web mercator projection
        lat_rad = np.radians(center_lat)
        meters_per_pixel = 156543.03392 * np.cos(lat_rad) / (2.0 ** zoom_level)
        # Convert meters to degrees (approximate at this latitude)
        lat_span = (height * meters_per_pixel) / 111320.0

        return cls(
            left=center_lon - lon_span / 2.0,
            bottom=center_lat - lat_span / 2.0,
            right=center_lon + lon_span / 2.0,
            top=center_lat + lat_span / 2.0,
        )

    def min_(self) ->np.ndarray:
        """Get minimum coordinates."""
        return np.array([self.bottom, self.left])

    def max_(self) ->np.ndarray:
        """Get maximum coordinates."""
        return np.array([self.top, self.right])

    def get_left_top(self) ->np.ndarray:
        """Get left top corner of the bounding box."""
        return np.array([self.top, self.left])

    def get_right_bottom(self) ->np.ndarray:
        """Get right bottom corner of the bounding box."""
        return np.array([self.bottom, self.right])

    def round(self) ->BoundingBox:
        """Round bounding box."""
        return BoundingBox(
            left=round(self.left, 3),
            bottom=round(self.bottom, 3),
            right=round(self.right, 3),
            top=round(self.top, 3),
        )

    def center(self) ->np.ndarray:
        """Return center point of bounding box."""
        return np.array([
            (self.bottom + self.top) / 2.0,
            (self.left + self.right) / 2.0,
        ])

    def get_format(self) ->str:
        """Get text representation of the bounding box.

        Bounding box format is
        <longitude 1>,<latitude 1>,<longitude 2>,<latitude 2>. Coordinates are
        rounded to three decimal places.
        """
        return f"{self.left:.3f},{self.bottom:.3f},{self.right:.3f},{self.top:.3f}"

    def get_overpass_format(self) ->str:
        """Get bounding box in Overpass API format.

        Overpass bounding box format is <south>,<west>,<north>,<east>, which
        maps to <bottom>,<left>,<top>,<right>. Minimum coordinates are floored
        and maximum coordinates are ceiled to three decimal places.
        """
        return f"{floor(self.bottom)},{floor(self.left)},{ceil(self.top)},{ceil(self.right)}"

    def update(self, coordinates: np.ndarray) ->None:
        """Make the bounding box cover coordinates."""
        lat, lon = coordinates[0], coordinates[1]
        if lat < self.bottom:
            self.bottom = lat
        if lat > self.top:
            self.top = lat
        if lon < self.left:
            self.left = lon
        if lon > self.right:
            self.right = lon

    def combine(self, other: BoundingBox) ->None:
        """Combine with another bounding box."""
        if other.left < self.left:
            self.left = other.left
        if other.bottom < self.bottom:
            self.bottom = other.bottom
        if other.right > self.right:
            self.right = other.right
        if other.top > self.top:
            self.top = other.top

    def contains_point(self, coordinates: np.ndarray) ->bool:
        """Check if a point (lat, lon) is inside the bounding box."""
        lat, lon = coordinates[0], coordinates[1]
        return (self.left <= lon <= self.right and
                self.bottom <= lat <= self.top)

    def expand_by_pixels(self, margin_px: float, size: np.ndarray
        ) ->BoundingBox:
        """Create a new bounding box expanded by a pixel margin.

        :param margin_px: margin in pixels to add on each side
        :param size: rendered image size as (width, height) array
        :return: expanded bounding box
        """
        width, height = size[0], size[1]

        # Calculate the ratio of the margin to the image size
        margin_ratio_x = margin_px / width
        margin_ratio_y = margin_px / height

        # Calculate the geographic span
        lon_span = self.right - self.left
        lat_span = self.top - self.bottom

        # Expand the bounding box
        # Adjust longitude by latitude (cosine correction)
        center = self.center()
        lat_rad = np.radians(center[0])
        cos_lat = np.cos(lat_rad)
        if cos_lat < 0.01:
            cos_lat = 0.01  # Prevent division by very small number near poles

        new_left = self.left - lon_span * margin_ratio_x / cos_lat
        new_right = self.right + lon_span * margin_ratio_x / cos_lat
        new_bottom = self.bottom - lat_span * margin_ratio_y
        new_top = self.top + lat_span * margin_ratio_y

        return BoundingBox(
            left=new_left,
            bottom=new_bottom,
            right=new_right,
            top=new_top,
        )

    def get_corners(self) ->list[np.ndarray]:
        """Return 4 corners in clockwise order starting from top-left.

        Returns coordinates as (lat, lon) arrays.
        """
        return [
            np.array([self.top, self.left]),    # top-left
            np.array([self.top, self.right]),   # top-right
            np.array([self.bottom, self.right]), # bottom-right
            np.array([self.bottom, self.left]),  # bottom-left
        ]
