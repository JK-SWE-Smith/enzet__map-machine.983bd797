"""Water polygon construction for partial map data.

This module handles two cases of incomplete water boundaries:

1. OSM coastlines (`natural=coastline`). Ways where land is on the left and
   water is on the right. When downloading partial data, coastlines appear as
   incomplete segments.

2. Water multipolygon relations (`natural=water`, `water=lake`, etc.). When
   downloading partial data, only some member ways of the relation may be
   present, resulting in incomplete boundaries.

Both cases are handled by finding intersections with the bounding box and
connecting segments along the bounding box edges to form closed water polygons.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import IntEnum
from typing import TYPE_CHECKING

import numpy as np

from map_machine.osm.osm_util import glue

if TYPE_CHECKING:
    from map_machine.geometry.bounding_box import BoundingBox
    from map_machine.osm.osm_reader import OSMData, OSMNode, OSMRelation

__author__ = "Sergey Vartanov"
__email__ = "me@enzet.ru"

logger: logging.Logger = logging.getLogger(__name__)


class BoundingBoxEdge(IntEnum):
    """Bounding box edge identifiers in clockwise order."""

    TOP = 0
    RIGHT = 1
    BOTTOM = 2
    LEFT = 3


class IntersectionType(IntEnum):
    """Whether coastline enters or exits the bounding box."""

    ENTRY = 0
    """Coastline entering bounding box (coming from outside)."""

    EXIT = 1
    """Coastline exiting bounding box (going outside)."""


@dataclass
class BoundingBoxIntersection:
    """Point where a coastline crosses the bounding box boundary."""

    coordinates: np.ndarray
    """(latitude, longitude)"""

    edge: BoundingBoxEdge

    type_: IntersectionType

    coastline_index: int
    """Index of the coastline this belongs to."""

    segment_index: int
    """Index of segment within coastline (before this point)."""

    perimeter_position: float = 0.0
    """Position along bounding box perimeter for sorting."""


@dataclass
class WaterPolygon:
    """A closed polygon constructed from coastlines and bounding box edges."""

    points: list[np.ndarray] = field(default_factory=list)
    """(latitude, longitude) coordinates."""

    is_hole: bool = False
    """True if this is an island (land inside water)."""

    relation_id: int | None = None
    """Original relation id if this polygon came from a water relation."""


def _glue_coastlines(coastlines: list[list[OSMNode]]) -> list[list[OSMNode]]:
    """Join coastline segments that share endpoints.

    This is similar to the `glue()` function in `constructor.py` but works
    specifically with coastline segments.
    """
    if not coastlines:
        return []

    result: list[list[OSMNode]] = []
    to_process: list[list[OSMNode]] = []

    for coastline in coastlines:
        if len(coastline) < 2:
            continue
        if coastline[0] == coastline[-1]:
            result.append(coastline)
        else:
            to_process.append(coastline)

    while to_process:
        current: list[OSMNode] = to_process.pop(0)
        glued: bool = False

        for i, other in enumerate(to_process):
            merged = _try_merge(current, other)
            if merged is not None:
                to_process.pop(i)
                if merged[0] == merged[-1]:
                    result.append(merged)
                else:
                    to_process.append(merged)
                glued = True
                break

        if not glued:
            result.append(current)

    return result


def _compute_signed_area(points: list[np.ndarray]) -> float:
    """Compute signed area of a polygon using the shoelace formula.

    Points are (latitude, longitude), treated as (y, x).

    :return: positive for counter-clockwise winding, negative for clockwise
    """
    area: float = 0.0
    size: int = len(points)
    for i in range(size):
        j = (i + 1) % size
        # Shoelace: sum of (x_i * y_{i + 1} - x_{i + 1} * y_i),
        # where x = longitude (index 1), y = latitude (index 0).
        area += points[i][1] * points[j][0] - points[j][1] * points[i][0]
    return area / 2.0


def _point_in_polygon(point: np.ndarray, polygon: list[np.ndarray]) -> bool:
    """Check if a point is inside a polygon using ray casting.

    :param point: (latitude, longitude) coordinates
    :param polygon: list of (latitude, longitude) coordinate arrays
    :return: True if point is inside polygon
    """
    x, y = point[0], point[1]
    n: int = len(polygon)
    inside: bool = False
    j: int = n - 1
    for i in range(n):
        xi, yi = polygon[i][0], polygon[i][1]
        xj, yj = polygon[j][0], polygon[j][1]
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / (yj - yi) + xi
        ):
            inside = not inside
        j = i
    return inside


def _try_merge(a: list[OSMNode], b: list[OSMNode]) -> list[OSMNode] | None:
    """Try to merge two coastline segments if they share an endpoint."""
    if a[-1] == b[0]:
        return a + b[1:]
    if a[-1] == b[-1]:
        return a + list(reversed(b[:-1]))
    if a[0] == b[-1]:
        return b + a[1:]
    if a[0] == b[0]:
        return list(reversed(b[1:])) + a
    return None


def segment_bounding_box_edge_intersection(
    bounding_box: BoundingBox,
    point_1: np.ndarray,
    point_2: np.ndarray,
    edge: BoundingBoxEdge,
) -> np.ndarray | None:
    """Check if segment intersects bounding box edge.

    Uses parametric line intersection.

    :param bounding_box: the bounding box
    :param point_1: first point of segment (latitude, longitude)
    :param point_2: second point of segment (latitude, longitude)
    :param edge: which edge of the bounding box to check
    :return: intersection point or None
    """
    # Get edge endpoints (latitude, longitude).
    corners: list[np.ndarray] = bounding_box.get_corners()
    if edge == BoundingBoxEdge.TOP:
        # Top-left to top-right.
        corner_1, corner_2 = (corners[0], corners[1])
    elif edge == BoundingBoxEdge.RIGHT:
        # Top-right to bottom-right.
        corner_1, corner_2 = (corners[1], corners[2])
    elif edge == BoundingBoxEdge.BOTTOM:
        # Bottom-right to bottom-left.
        corner_1, corner_2 = (corners[2], corners[3])
    else:  # LEFT
        # Bottom-left to top-left.
        corner_1, corner_2 = (corners[3], corners[0])

    # Parametric intersection:
    #     point_1 + t * (point_2 - point_1) =
    #     corner_1 + u * (corner_2 - corner_1).
    d1 = point_2 - point_1
    d2 = corner_2 - corner_1

    cross = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(cross) < 1e-10:
        return None  # Parallel.

    difference = corner_1 - point_1
    t = (difference[0] * d2[1] - difference[1] * d2[0]) / cross
    u = (difference[0] * d1[1] - difference[1] * d1[0]) / cross

    # Check if intersection is within both segments. Use small epsilon for
    # numerical stability.
    eps = 1e-9
    if -eps <= t <= 1 + eps and -eps <= u <= 1 + eps:
        return point_1 + t * d1

    return None


def get_bounding_box_perimeter_position(
    bounding_box: BoundingBox, point: np.ndarray, edge: BoundingBoxEdge
) -> float:
    """Get position along bounding box perimeter.

    :param bounding_box: the bounding box
    :param point: point on the edge (latitude, longitude)
    :param edge: which edge the point is on
    :return: position from 0 to 4, clockwise from top-left
    """
    latitude, longitude = point[0], point[1]

    if edge == BoundingBoxEdge.TOP:
        # Position along top edge (left to right).
        t = (longitude - bounding_box.left) / (
            bounding_box.right - bounding_box.left
        )
        return 0.0 + t
    if edge == BoundingBoxEdge.RIGHT:
        # Position along right edge (top to bottom).
        t = (bounding_box.top - latitude) / (
            bounding_box.top - bounding_box.bottom
        )
        return 1.0 + t
    if edge == BoundingBoxEdge.BOTTOM:
        # Position along bottom edge (right to left).
        t = (bounding_box.right - longitude) / (
            bounding_box.right - bounding_box.left
        )
        return 2.0 + t
    # Position along left edge (bottom to top).
    t = (latitude - bounding_box.bottom) / (
        bounding_box.top - bounding_box.bottom
    )
    return 3.0 + t


def find_bounding_box_intersections(
    bounding_box: BoundingBox,
    boundary: list[OSMNode],
    boundary_index: int = 0,
) -> list[BoundingBoxIntersection]:
    """Find all points where a boundary crosses bounding box edges.

    :param bounding_box: the bounding box
    :param boundary: list of OSM nodes forming the boundary
    :param boundary_index: index to store in the intersection (for tracking)
    :return: list of intersection points with entry/exit classification
    """
    intersections: list[BoundingBoxIntersection] = []

    for index in range(len(boundary) - 1):
        point_1: np.ndarray = boundary[index].coordinates
        point_2: np.ndarray = boundary[index + 1].coordinates

        # Check intersection with each bounding box edge.
        for edge in BoundingBoxEdge:
            intersection = segment_bounding_box_edge_intersection(
                bounding_box, point_1, point_2, edge
            )
            if intersection is not None:
                # Determine if entering or exiting.
                inside_point_1: bool = bounding_box.contains_point(point_1)
                inside_point_2: bool = bounding_box.contains_point(point_2)

                if inside_point_1 and not inside_point_2:
                    int_type = IntersectionType.EXIT
                elif not inside_point_1 and inside_point_2:
                    int_type = IntersectionType.ENTRY
                else:
                    # Both inside or both outside. This can happen when
                    # segment touches edge exactly.
                    continue

                intersections.append(
                    BoundingBoxIntersection(
                        coordinates=intersection,
                        edge=edge,
                        type_=int_type,
                        coastline_index=boundary_index,
                        segment_index=index,
                    )
                )

    return intersections


class CoastlineProcessor:
    """Processes coastline ways to create water polygons."""

    def __init__(self, bounding_box: BoundingBox) -> None:
        self.bounding_box: BoundingBox = bounding_box
        self._coastlines: list[list[OSMNode]] = []
        self._intersections: list[BoundingBoxIntersection] = []

    def process(self, osm_data: OSMData) -> list[WaterPolygon]:
        """Extract coastlines and construct water polygons.

        :param osm_data: OSM data containing ways
        :return: list of water polygons to render
        """
        self._coastlines = self._extract_coastlines(osm_data)

        if not self._coastlines:
            return []

        logger.info("Processing %d coastline segments.", len(self._coastlines))

        # Find all intersections with bounding box.
        self._intersections = []
        for coast_index, coastline in enumerate(self._coastlines):
            intersections = find_bounding_box_intersections(
                self.bounding_box, coastline, coast_index
            )
            self._intersections.extend(intersections)

        # Sort intersections by position along bounding box perimeter.
        self._sort_intersections_clockwise()

        # Construct water polygons.
        return self._construct_water_polygons()

    def _extract_coastlines(self, osm_data: OSMData) -> list[list[OSMNode]]:
        """Get all coastline ways and glue contiguous segments."""
        coastlines: list[list[OSMNode]] = [
            way.nodes
            for way in osm_data.ways.values()
            if (len(way.nodes) >= 2 and way.tags.get("natural") == "coastline")
        ]

        return _glue_coastlines(coastlines)

    def _sort_intersections_clockwise(self) -> None:
        """Sort intersection points by position along bounding box perimeter."""

        # Calculate perimeter position for each intersection. Clockwise from
        # top-left.
        for intersection in self._intersections:
            intersection.perimeter_position = (
                get_bounding_box_perimeter_position(
                    self.bounding_box,
                    intersection.coordinates,
                    intersection.edge,
                )
            )

        self._intersections.sort(key=lambda x: x.perimeter_position)

    def _construct_water_polygons(self) -> list[WaterPolygon]:
        """Connect coastlines along bounding box edges to form polygons."""
        if not self._intersections:
            # No intersections: check if bounding box is entirely water or land.
            return self._handle_no_intersections()

        water_polygons: list[WaterPolygon] = []
        used_exits: set[int] = set()

        # Process each exit point to construct a water polygon.
        for start_index, start_int in enumerate(self._intersections):
            if start_int.type_ != IntersectionType.EXIT:
                continue
            if start_index in used_exits:
                continue

            polygon = self._trace_water_polygon(start_index, used_exits)
            if polygon and len(polygon.points) >= 3:
                water_polygons.append(polygon)

        # Handle closed coastlines entirely inside bounding box (islands).
        for coast_index, coastline in enumerate(self._coastlines):
            if coastline[0] == coastline[-1]:
                # Closed coastline.
                has_intersections = any(
                    i.coastline_index == coast_index
                    for i in self._intersections
                )
                if not has_intersections:
                    # Entirely inside bounding box, it's an island.
                    polygon = WaterPolygon(is_hole=True)
                    for node in coastline:
                        polygon.points.append(node.coordinates.copy())
                    water_polygons.append(polygon)

        return water_polygons

    def _trace_water_polygon(
        self, start_index: int, used_exits: set[int]
    ) -> WaterPolygon | None:
        """Trace a water polygon starting from an exit intersection."""
        polygon = WaterPolygon()
        current_index = start_index
        used_exits.add(start_index)

        max_iterations = len(self._intersections) * 2 + 10
        iterations = 0

        while iterations < max_iterations:
            iterations += 1
            current_int = self._intersections[current_index]

            # Add the exit point.
            polygon.points.append(current_int.coordinates.copy())

            # Find next entry point by following bounding box edge clockwise.
            next_entry_index = self._find_next_entry(current_index)
            if next_entry_index is None:
                logger.warning("Could not find next entry point.")
                return None

            # Add bounding box corners between exit and entry if needed.
            bounding_box_points = self._get_bounding_box_path_points(
                current_int.perimeter_position,
                self._intersections[next_entry_index].perimeter_position,
            )
            polygon.points.extend(bounding_box_points)

            # Add the entry point.
            next_entry = self._intersections[next_entry_index]
            polygon.points.append(next_entry.coordinates.copy())

            # Follow coastline to next exit point.
            next_exit_index = self._find_coastline_exit(next_entry)
            if next_exit_index is None:
                logger.warning("Could not find exit point on coastline.")
                return None

            # Add coastline points between entry and exit.
            coastline_points = self._get_coastline_points(
                next_entry, self._intersections[next_exit_index]
            )
            polygon.points.extend(coastline_points)

            # Check if we've completed the loop.
            if next_exit_index == start_index:
                break

            if next_exit_index in used_exits:
                logger.warning("Encountered already used exit point.")
                break

            used_exits.add(next_exit_index)
            current_index = next_exit_index

        # Close the polygon.
        if polygon.points and not np.allclose(
            polygon.points[0], polygon.points[-1]
        ):
            polygon.points.append(polygon.points[0].copy())

        return polygon

    def _find_next_entry(self, from_index: int) -> int | None:
        """Find the next entry intersection clockwise from given index."""
        length = len(self._intersections)
        for offset in range(1, length + 1):
            index = (from_index + offset) % length
            if self._intersections[index].type_ == IntersectionType.ENTRY:
                return index
        return None

    def _find_coastline_exit(
        self, entry: BoundingBoxIntersection
    ) -> int | None:
        """Find the exit intersection on the same coastline after entry."""
        coast_index = entry.coastline_index

        # Find all intersections on this coastline.
        coastline_intersections: list[tuple[int, BoundingBoxIntersection]] = [
            (index, inter)
            for index, inter in enumerate(self._intersections)
            if inter.coastline_index == coast_index
        ]

        # Sort by segment index.
        coastline_intersections.sort(key=lambda x: x[1].segment_index)

        # Find the entry in sorted list and get next exit.
        entry_position = None
        for position, (_, intersection) in enumerate(coastline_intersections):
            if (
                intersection.segment_index == entry.segment_index
                and intersection.type_ == IntersectionType.ENTRY
            ):
                entry_position = position
                break

        if entry_position is None:
            return None

        # Look for next exit after this entry.
        for position in range(entry_position + 1, len(coastline_intersections)):
            index, inter = coastline_intersections[position]
            if inter.type_ == IntersectionType.EXIT:
                return index

        # Wrap around if coastline is cyclic.
        for position in range(entry_position):
            index, inter = coastline_intersections[position]
            if inter.type_ == IntersectionType.EXIT:
                return index

        return None

    def _get_bounding_box_path_points(
        self, from_position: float, to_position: float
    ) -> list[np.ndarray]:
        """Get corner points when traversing bounding box clockwise."""
        corners = self.bounding_box.get_corners()

        # Handle wrap-around.
        if to_position < from_position:
            to_position += 4.0

        # Collect corners between `from_position` and `to_position` with
        # their adjusted positions, then sort to ensure correct order when
        # wrapping around the perimeter.
        corner_entries: list[tuple[float, np.ndarray]] = []
        for corner_index in range(4):
            corner_position = float(corner_index + 1)  # 1, 2, 3, 4.
            if corner_position <= from_position:
                corner_position += 4.0
            if from_position < corner_position < to_position:
                corner_entries.append(
                    (corner_position, corners[(corner_index + 1) % 4].copy())
                )

        corner_entries.sort(key=lambda entry: entry[0])
        return [corner for _, corner in corner_entries]

    def _get_coastline_points(
        self, entry: BoundingBoxIntersection, exit_int: BoundingBoxIntersection
    ) -> list[np.ndarray]:
        """Get coastline node coordinates between entry and exit."""
        points: list[np.ndarray] = []
        coastline = self._coastlines[entry.coastline_index]

        start_seg = entry.segment_index
        end_seg = exit_int.segment_index

        # Add nodes from `start_seg` + 1 to `end_seg` (inclusive).
        if start_seg < end_seg:
            points = [
                coastline[i].coordinates.copy()
                for i in range(start_seg + 1, end_seg + 1)
            ]
        else:
            # Coastline wraps around (cyclic).
            for i in range(start_seg + 1, len(coastline)):
                points.append(coastline[i].coordinates.copy())
            for i in range(end_seg + 1):
                points.append(coastline[i].coordinates.copy())

        return points

    def _handle_no_intersections(self) -> list[WaterPolygon]:
        """Handle case where no coastlines intersect the bounding box."""

        # Check for closed coastlines entirely inside the bounding box.
        islands: list[list[OSMNode]] = [
            coastline
            for coastline in self._coastlines
            if coastline[0] == coastline[-1]
            and self.bounding_box.contains_point(coastline[0].coordinates)
        ]
        if not islands:
            return []

        # Islands exist inside the bounding box with no mainland coast
        # crossing. The bounding box area is assumed to be water with
        # island holes.
        water_polygons: list[WaterPolygon] = []

        # Create a water polygon covering the entire bounding box.
        corners = [c.copy() for c in self.bounding_box.get_corners()]
        bbox_polygon = WaterPolygon(points=[*corners, corners[0].copy()])
        water_polygons.append(bbox_polygon)

        # Add each island as a hole.
        for island in islands:
            hole = WaterPolygon(is_hole=True)
            for node in island:
                hole.points.append(node.coordinates.copy())
            water_polygons.append(hole)

        return water_polygons


class WaterRelationProcessor:
    """Processes incomplete water multipolygon relations."""

    def __init__(self, bounding_box: BoundingBox) -> None:
        self.bounding_box: BoundingBox = bounding_box

    def process(
        self, osm_data: OSMData
    ) -> tuple[list[WaterPolygon], set[int]]:
        """Process incomplete water relations.

        :param osm_data: OSM data containing relations and ways
        :return: tuple of (water polygons, set of processed relation ids)
        """
        water_polygons: list[WaterPolygon] = []
        processed_ids: set[int] = set()

        for relation in osm_data.relations.values():
            if self._is_water_relation(relation):
                # Get outer and inner members.
                outer_members = [
                    member
                    for member in relation.members
                    if member.role == "outer"
                ]
                inner_members = [
                    member
                    for member in relation.members
                    if member.role == "inner"
                ]

                # Collect inner polygon coordinates for evidence.
                inner_polygons: list[list[np.ndarray]] = []
                for inner_member in inner_members:
                    if inner_member.member_id in osm_data.ways:
                        way = osm_data.ways[inner_member.member_id]
                        if way.nodes:
                            inner_polygons.append(
                                [node.coordinates.copy() for node in way.nodes]
                            )

                # Process each outer member as a boundary.
                for outer_member in outer_members:
                    if outer_member.member_id in osm_data.ways:
                        way = osm_data.ways[outer_member.member_id]
                        if way.nodes and len(way.nodes) >= 2:
                            polygons = self._complete_boundary(
                                way.nodes, inner_polygons
                            )
                            for polygon in polygons:
                                polygon.relation_id = relation.id
                            water_polygons.extend(polygons)
                            processed_ids.add(relation.id)

        return water_polygons, processed_ids

    def _is_water_relation(self, relation: OSMRelation) -> bool:
        """Check if relation is a water body multipolygon."""
        if relation.tags.get("type") != "multipolygon":
            return False

        # Check for water-related tags.
        water_tags = [
            "natural",
            "water",
            "waterway",
            "landuse",
        ]
        for tag in water_tags:
            value = relation.tags.get(tag)
            if value in (
                "water",
                "lake",
                "pond",
                "reservoir",
                "river",
                "stream",
                "canal",
                "dock",
                "basin",
                " lagoon",
                "pool",
            ):
                return True

        return False

    def _complete_boundary(
        self,
        boundary: list[OSMNode],
        inner_polygons: list[list[np.ndarray]],
    ) -> list[WaterPolygon]:
        """Complete an incomplete water boundary using bounding box edges.

        The boundary may cross the bounding box multiple times, creating
        multiple entry-exit pairs. Each pair produces a separate water
        polygon closed along the bounding box edge.

        Direction for cross-edge pairs is determined by evidence: inner
        relation members and place=island ways indicate the water side.
        When no evidence is available, the smaller polygon is chosen.
        """
        # Find all intersections with bounding box.
        intersections = find_bounding_box_intersections(
            self.bounding_box, boundary, 0
        )

        if not intersections:
            # No intersections: check if boundary is entirely inside bbox.
            if (
                boundary
                and self.bounding_box.contains_point(boundary[0].coordinates)
            ):
                # Closed polygon entirely inside bbox.
                polygon = WaterPolygon()
                for node in boundary:
                    polygon.points.append(node.coordinates.copy())
                return [polygon]
            return []

        # Calculate perimeter positions and sort.
        for intersection in intersections:
            intersection.perimeter_position = get_bounding_box_perimeter_position(
                self.bounding_box, intersection.coordinates, intersection.edge
            )
        intersections.sort(key=lambda x: x.perimeter_position)

        # Pair exits with entries.
        pairs: list[tuple[BoundingBoxIntersection, BoundingBoxIntersection]] = []
        used_indices: set[int] = set()

        for i, intersection in enumerate(intersections):
            if intersection.type_ != IntersectionType.EXIT or i in used_indices:
                continue

            # Find next entry after this exit.
            for j in range(i + 1, len(intersections)):
                if (
                    intersections[j].type_ == IntersectionType.ENTRY
                    and j not in used_indices
                ):
                    pairs.append((intersection[i], intersections[j]))
                    used_indices.add(i)
                    used_indices.add(j)
                    break

        if not pairs:
            return []

        # Determine direction for closing each pair.
        use_cw = self._determine_direction(boundary, pairs, inner_polygons)

        # Construct polygons for each pair.
        water_polygons: list[WaterPolygon] = []

        for exit_int, entry_int in pairs:
            polygon = WaterPolygon()

            # Add exit point.
            polygon.points.append(exit_int.coordinates.copy())

            # Add boundary points between exit and entry.
            boundary_points = self._get_boundary_points(
                boundary, exit_int.segment_index, entry_int.segment_index
            )
            polygon.points.extend(boundary_points)

            # Add entry point.
            polygon.points.append(entry_int.coordinates.copy())

            # Close along bounding box.
            if use_cw:
                bbox_path = self._get_clockwise_bounding_box_path(
                    exit_int.coordinates,
                    exit_int.edge,
                    entry_int.coordinates,
                    entry_int.edge,
                )
            else:
                bbox_path = self._get_ccw_bounding_box_path(
                    exit_int.coordinates,
                    exit_int.edge,
                    entry_int.coordinates,
                    entry_int.edge,
                )
            polygon.points.extend(bbox_path)

            # Close the polygon.
            if polygon.points:
                polygon.points.append(polygon.points[0].copy())

            if len(polygon.points) >= 3:
                water_polygons.append(polygon)

        return water_polygons

    def _determine_direction(
        self,
        boundary: list[OSMNode],
        pairs: list[tuple[BoundingBoxIntersection, BoundingBoxIntersection]],
        inner_polygons: list[list[np.ndarray]],
    ) -> bool:
        """Determine whether to close cross-edge pairs via CW bbox path.

        Uses evidence from relation inner members. If an evidence point
        falls inside one candidate polygon, that candidate is the water
        side.  Falls back to the smaller polygon when no evidence is
        available.

        :return: True if clockwise closure is correct, False for CCW
        """
        if not pairs:
            return True

        # Use inner polygon evidence if available.
        for inner_polygon in inner_polygons:
            for point in inner_polygon:
                # Test both clockwise and counter-clockwise closures.
                cw_polygon_points: list[np.ndarray] = []
                ccw_polygon_points: list[np.ndarray] = []

                for exit_int, entry_int in pairs:
                    cw_path = self._get_clockwise_bounding_box_path(
                        exit_int.coordinates,
                        exit_int.edge,
                        entry_int.coordinates,
                        entry_int.edge,
                    )
                    ccw_path = self._get_ccw_bounding_box_path(
                        exit_int.coordinates,
                        exit_int.edge,
                        entry_int.coordinates,
                        entry_int.edge,
                    )

                    cw_polygon_points.extend(cw_path)
                    ccw_polygon_points.extend(ccw_path)

                # Check if point is inside either candidate.
                if cw_polygon_points and _point_in_polygon(
                    point, cw_polygon_points
                ):
                    return True
                if ccw_polygon_points and _point_in_polygon(
                    point, ccw_polygon_points
                ):
                    return False

        # No evidence: choose smaller polygon.
        cw_area = 0.0
        ccw_area = 0.0

        for exit_int, entry_int in pairs:
            # Build CW polygon.
            cw_points: list[np.ndarray] = [exit_int.coordinates.copy()]
            cw_points.extend(
                self._get_boundary_points(
                    boundary, exit_int.segment_index, entry_int.segment_index
                )
            )
            cw_points.append(entry_int.coordinates.copy())
            cw_points.extend(
                self._get_clockwise_bounding_box_path(
                    exit_int.coordinates,
                    exit_int.edge,
                    entry_int.coordinates,
                    entry_int.edge,
                )
            )
            if cw_points:
                cw_area += abs(_compute_signed_area(cw_points))

            # Build CCW polygon.
            ccw_points: list[np.ndarray] = [exit_int.coordinates.copy()]
            ccw_points.extend(
                self._get_boundary_points(
                    boundary, exit_int.segment_index, entry_int.segment_index
                )
            )
            ccw_points.append(entry_int.coordinates.copy())
            ccw_points.extend(
                self._get_ccw_bounding_box_path(
                    exit_int.coordinates,
                    exit_int.edge,
                    entry_int.coordinates,
                    entry_int.edge,
                )
            )
            if ccw_points:
                ccw_area += abs(_compute_signed_area(ccw_points))

        return cw_area <= ccw_area

    def _get_boundary_points(
        self,
        boundary: list[OSMNode],
        start_seg: int,
        end_seg: int,
    ) -> list[np.ndarray]:
        """Get boundary node coordinates between start and end segments."""
        points: list[np.ndarray] = []

        if start_seg < end_seg:
            points = [
                boundary[i].coordinates.copy()
                for i in range(start_seg + 1, end_seg + 1)
            ]
        else:
            # Boundary wraps around.
            for i in range(start_seg + 1, len(boundary)):
                points.append(boundary[i].coordinates.copy())
            for i in range(end_seg + 1):
                points.append(boundary[i].coordinates.copy())

        return points

    def _get_clockwise_bounding_box_path(
        self,
        from_point: np.ndarray,
        from_edge: BoundingBoxEdge,
        to_point: np.ndarray,
        to_edge: BoundingBoxEdge,
    ) -> list[np.ndarray]:
        """Get bounding box corners going clockwise from exit to entry."""
        corners = self.bounding_box.get_corners()
        path: list[np.ndarray] = []

        # Start from from_edge, go clockwise to to_edge.
        start_idx = int(from_edge)
        end_idx = int(to_edge)

        if end_idx <= start_idx:
            end_idx += 4

        for edge_idx in range(start_idx, end_idx):
            corner_idx = (edge_idx + 1) % 4
            path.append(corners[corner_idx].copy())

        return path

    def _get_ccw_bounding_box_path(
        self,
        from_point: np.ndarray,
        from_edge: BoundingBoxEdge,
        to_point: np.ndarray,
        to_edge: BoundingBoxEdge,
    ) -> list[np.ndarray]:
        """Get bounding box corners going counter-clockwise from exit."""
        corners = self.bounding_box.get_corners()
        path: list[np.ndarray] = []

        # Start from from_edge, go counter-clockwise to to_edge.
        start_idx = int(from_edge)
        end_idx = int(to_edge)

        if end_idx >= start_idx:
            end_idx -= 4

        for edge_idx in range(start_idx, end_idx, -1):
            corner_idx = edge_idx % 4
            path.append(corners[corner_idx].copy())

        return path
