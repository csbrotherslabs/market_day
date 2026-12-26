"""Provider-neutral multi-stop contracts. Mapbox transport injection only in D.
No live Matrix/Optimization activation or retained provider data.
"""
from dataclasses import dataclass
from typing import Protocol
from core_app.geo import Coordinate, decimal_value
from core_app.geocoding import GeocodingUnavailable


@dataclass(frozen=True)
class RouteEstimate:
    distance_m: int
    duration_s: int
    provider: str


@dataclass(frozen=True)
class RouteMatrix:
    durations: tuple
    distances: tuple
    provider: str


@dataclass(frozen=True)
class OptimizedRoute:
    sequence: tuple
    estimate: RouteEstimate


class RouteProvider(Protocol):
    def directions(self, points: tuple[Coordinate,...]) -> RouteEstimate: ...
    def matrix(self, points: tuple[Coordinate,...]) -> RouteMatrix: ...
    def optimize(self, points: tuple[Coordinate,...]) -> OptimizedRoute: ...


def _path(points):
    if not isinstance(points,(list,tuple)) or not 2<=len(points)<=9 or not all(isinstance(p,Coordinate) for p in points):
        raise GeocodingUnavailable("Invalid route points.")
    return ";".join(f"{p.longitude},{p.latitude}" for p in points)


def _number(value):
    return int(decimal_value(value,0,10000000,"1"))


def _estimate(row):
    return RouteEstimate(_number(row["distance"]),_number(row["duration"]),"mapbox")


class MapboxRouteAdapter:
    def __init__(self,transport):
        if not callable(transport):raise GeocodingUnavailable("Routing unavailable.")
        self.transport=transport

    @staticmethod
    def directions_request(points):
        """Build a private navigation request without credentials or transport."""
        return ("/directions/v5/mapbox/driving/"+_path(points),
                {"overview":"false","steps":"false","alternatives":"false"})

    def directions(self,points):
        path,params=self.directions_request(points)
        try:
            data=self.transport(path,params,timeout=3.0)
            if data["code"]!="Ok" or len(data["routes"])!=1:raise ValueError
            return _estimate(data["routes"][0])
        except Exception:raise GeocodingUnavailable("Road route unavailable.") from None

    def matrix(self,points):
        path=_path(points)
        try:
            data=self.transport("/directions-matrix/v1/mapbox/driving/"+path,
                {"annotations":"duration,distance"},timeout=3.0)
            if data["code"]!="Ok":raise ValueError
            n=len(points)
            def table(key):
                rows=data[key]
                if not isinstance(rows,list) or len(rows)!=n or any(not isinstance(row,list) or len(row)!=n for row in rows):
                    raise ValueError
                # Null is unreachable, not zero. Preserve asymmetric road cost.
                return tuple(tuple(None if x is None else _number(x) for x in row) for row in rows)
            return RouteMatrix(table("durations"),table("distances"),"mapbox")
        except Exception:raise GeocodingUnavailable("Travel matrix unavailable.") from None

    def optimize(self,points):
        path=_path(points)
        try:
            # Open trip fixes origin and chosen final destination. Never treat this
            # provider ordering as custody evidence or an automated assignment.
            data=self.transport("/optimized-trips/v1/mapbox/driving/"+path,
                {"source":"first","destination":"last","roundtrip":"false","overview":"false","steps":"false"},timeout=3.0)
            n=len(points)
            if data["code"]!="Ok" or len(data["trips"])!=1 or len(data["waypoints"])!=n:raise ValueError
            indices=[row["waypoint_index"] for row in data["waypoints"]]
            if any(type(i) is not int for i in indices) or sorted(indices)!=list(range(n)) or any(
                type(row.get("trips_index")) is not int or row["trips_index"]!=0 for row in data["waypoints"]):
                raise ValueError
            seq=tuple(sorted(range(n),key=lambda k:indices[k]))
            if seq[0]!=0 or seq[-1]!=n-1:raise ValueError
            return OptimizedRoute(seq,_estimate(data["trips"][0]))
        except Exception:raise GeocodingUnavailable("Route optimization unavailable.") from None


def synthetic_preview(provider: RouteProvider,points):
    """Trusted injected synthetic adapter seam, never called on real buyer points."""
    matrix=provider.matrix(points)
    optimized=provider.optimize(points)
    if any(matrix.durations[a][b] is None or matrix.distances[a][b] is None
           for a,b in zip(optimized.sequence,optimized.sequence[1:])):
        raise GeocodingUnavailable("Route contains an unreachable stop.")
    road=provider.directions(tuple(points[i] for i in optimized.sequence))
    return optimized.sequence,road
