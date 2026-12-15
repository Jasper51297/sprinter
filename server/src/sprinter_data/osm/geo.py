"""Small planar geometry helpers at station scale (a few hundred metres).

Distances use the same equirectangular approximation as the snapshot builder: well under 1 m
error at interchange scale, and fast. Polygon tests work in a local metric projection.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass

LAT_M = 110_540.0
LON_M_AT_EQUATOR = 111_320.0

Point = tuple[float, float]  # local metres (x east, y north)


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dx = (lon2 - lon1) * LON_M_AT_EQUATOR * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat2 - lat1) * LAT_M
    return math.hypot(dx, dy)


class LocalProjection:
    """Equirectangular projection around an origin, in metres."""

    def __init__(self, lat0: float, lon0: float) -> None:
        self.lat0 = lat0
        self.lon0 = lon0
        self._kx = LON_M_AT_EQUATOR * math.cos(math.radians(lat0))

    def xy(self, lat: float, lon: float) -> Point:
        return ((lon - self.lon0) * self._kx, (lat - self.lat0) * LAT_M)

    def latlon(self, p: Point) -> tuple[float, float]:
        """The inverse of ``xy``."""
        return self.lat0 + p[1] / LAT_M, self.lon0 + p[0] / self._kx


def polyline_length(points: Sequence[Point]) -> float:
    return sum(math.dist(a, b) for a, b in itertools.pairwise(points))


def point_in_polygon(p: Point, ring: Sequence[Point]) -> bool:
    """Ray casting; ``ring`` may or may not repeat its first point."""
    x, y = p
    inside = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xin = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xin:
                inside = not inside
    return inside


def point_segment_distance(p: Point, a: Point, b: Point) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    seg2 = dx * dx + dy * dy
    if seg2 == 0:
        return math.dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / seg2))
    return math.dist(p, (ax + t * dx, ay + t * dy))


def nearest_on_segment(p: Point, a: Point, b: Point) -> Point:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    seg2 = dx * dx + dy * dy
    if seg2 == 0:
        return a
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / seg2))
    return (ax + t * dx, ay + t * dy)


def segments_cross(a: Point, b: Point, c: Point, d: Point, tol: float = 0.05) -> bool:
    """True when segment a-b crosses segment c-d at a point more than ``tol`` metres from a
    and b (touching at an end does not count)."""
    length = math.dist(a, b)
    if length <= 2 * tol:
        return False
    n = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
    s = line_hit(a, n, c, d)
    return s is not None and tol < s < length - tol


def distance_to_polyline(p: Point, line: Sequence[Point]) -> float:
    if len(line) == 1:
        return math.dist(p, line[0])
    return min(point_segment_distance(p, a, b) for a, b in itertools.pairwise(line))


def distance_to_rings(p: Point, rings: Sequence[Sequence[Point]]) -> float:
    """0 inside any ring, else the distance to the nearest ring edge."""
    if any(len(r) >= 3 and point_in_polygon(p, r) for r in rings):
        return 0.0
    return min(distance_to_polyline(p, [*r, r[0]]) for r in rings if r)


def inside_or_on(p: Point, rings: Sequence[Sequence[Point]], tol_m: float = 0.5) -> bool:
    return distance_to_rings(p, rings) <= tol_m


def segment_within(a: Point, b: Point, rings: Sequence[Sequence[Point]], samples: int = 8) -> bool:
    """True if sample points along a-b all lie inside (or on) the rings: a straight walk across
    an area that does not leave it."""
    for i in range(1, samples):
        t = i / samples
        if not inside_or_on((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])), rings):
            return False
    return True


def principal_axis(points: Sequence[Point]) -> tuple[Point, Point]:
    """Origin and unit direction of the longest axis of a point cloud (for platform position)."""
    n = len(points)
    cx = sum(p[0] for p in points) / n
    cy = sum(p[1] for p in points) / n
    sxx = sum((p[0] - cx) ** 2 for p in points)
    syy = sum((p[1] - cy) ** 2 for p in points)
    sxy = sum((p[0] - cx) * (p[1] - cy) for p in points)
    angle = 0.5 * math.atan2(2 * sxy, sxx - syy)
    return (cx, cy), (math.cos(angle), math.sin(angle))


def extent_along(points: Sequence[Point], origin: Point, axis: Point) -> tuple[float, float]:
    proj = [(p[0] - origin[0]) * axis[0] + (p[1] - origin[1]) * axis[1] for p in points]
    return min(proj), max(proj)


@dataclass(frozen=True)
class PlatformAxis:
    """A platform's principal axis, measured from its first point along the axis: position 0
    is where the platform's outline starts along it, ``length`` where it ends."""

    origin: Point
    direction: Point  # unit vector
    lo: float
    hi: float

    @classmethod
    def of(cls, points: Sequence[Point]) -> PlatformAxis:
        origin, direction = principal_axis(points)
        lo, hi = extent_along(points, origin, direction)
        return cls(origin, direction, lo, hi)

    @property
    def length(self) -> float:
        return self.hi - self.lo

    @property
    def normal(self) -> Point:
        return (-self.direction[1], self.direction[0])

    def position(self, p: Point) -> float:
        """Distance along the axis from position 0; negative before it."""
        o, d = self.origin, self.direction
        return (p[0] - o[0]) * d[0] + (p[1] - o[1]) * d[1] - self.lo

    def point(self, position: float) -> Point:
        t = position + self.lo
        return (self.origin[0] + t * self.direction[0], self.origin[1] + t * self.direction[1])


def line_hit(c: Point, n: Point, a: Point, b: Point) -> float | None:
    """Where the line ``c + s·n`` crosses the segment a-b: its ``s``, or None when it misses
    the segment or runs parallel to it."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    denom = n[0] * dy - n[1] * dx
    if abs(denom) < 1e-12:
        return None
    ex, ey = a[0] - c[0], a[1] - c[1]
    u = (ex * n[1] - ey * n[0]) / denom
    if not 0.0 <= u <= 1.0:
        return None
    return (ex * dy - ey * dx) / denom
