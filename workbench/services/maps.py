"""Things with a position: GeoJSON and GTFS files, SIRI vehicle positions, PostGIS queries."""

import asyncio
import csv
import io
import json
import math
import re
import zipfile
from codecs import BOM_UTF8
from collections import defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO, Any

import httpx
from defusedxml import ElementTree
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services import databases
from workbench.services.git import git
from workbench.services.modules import safe_path
from workbench.services.runtime import runtime

MAX_FEATURES = 20_000
MAX_BYTES = 200_000_000
MAX_SECONDS = 300  # For a download, all of it.
WAIT = 30  # Seconds, for each wait of a download.
GEOMETRY = re.compile(r"(?:\w+\.)?(geometry|geography)")
GEOMETRIES = {"Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon"}
GEOMETRIES |= {"GeometryCollection"}
Feature = dict[str, Any]


def feature(geometry: dict[str, Any], **properties: Any) -> Feature:
    return {"type": "Feature", "geometry": geometry, "properties": properties}


def finite(text: str) -> float:
    """float() takes "nan" and "inf", which no map can show and no answer can carry."""
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(text)
    return number


def point(longitude: str, latitude: str) -> dict[str, Any]:
    return {"type": "Point", "coordinates": [finite(longitude), finite(latitude)]}


def layer(name: str, features: list[Feature], **extra: Any) -> dict[str, Any]:
    total = len(features)
    return {"name": name, "features": features[:MAX_FEATURES], "total": total, **extra}


def sources(task: Task) -> dict[str, Any]:
    """Files that may hold positions."""
    raw = git(task.worktree, "ls-files", "-z", "-co", "--exclude-standard")
    names = sorted(filter(None, raw.split("\0")))
    files = [n for n in names if n.lower().endswith((".geojson", ".zip", ".xml", ".siri"))]
    files += [str(Path(n).parent) for n in names if Path(n).name == "stops.txt"]
    return {"files": sorted(files)}


def read_file(task: Task, path: str) -> list[dict[str, Any]]:
    target = safe_path(task.worktree, path)
    if target.is_dir():

        def from_folder(name: str) -> io.TextIOBase | None:
            place = target / name
            return decoded(place.open("rb")) if place.is_file() else None

        return gtfs(from_folder)
    if not target.is_file():
        raise WorkbenchError(_("The file does not exist."))
    if target.stat().st_size > MAX_BYTES:
        raise WorkbenchError(_("The file is too large for the map."))
    if target.suffix.lower() == ".zip":
        return zipped(target)
    if target.suffix.lower() == ".geojson":
        return geojson(target.read_text("utf-8-sig", errors="replace"), target.name)
    return siri(target.read_bytes())


def geojson(text: str, name: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(text, parse_float=finite, parse_constant=finite)
        kind = data["type"]
        if kind == "FeatureCollection" and isinstance(data["features"], list):
            return [layer(name, data["features"])]
        if kind not in {"Feature", *GEOMETRIES}:
            raise ValueError(kind)
    except (ValueError, KeyError, TypeError) as error:
        raise WorkbenchError(_("The file is not a valid GeoJSON.")) from error
    return [layer(name, [data if kind == "Feature" else feature(data)])]


# --- GTFS ------------------------------------------------------------------------------------
def decoded(handle: IO[bytes]) -> io.TextIOBase:
    """A feed should be in UTF-8. One that is not still has its positions."""
    return io.TextIOWrapper(handle, "utf-8-sig", errors="replace", newline="")


def zipped(path: Path) -> list[dict[str, Any]]:
    try:
        with zipfile.ZipFile(path) as archive:
            names = {Path(name).name: name for name in archive.namelist()}
            if "stops.txt" not in names:
                raise WorkbenchError(_("The archive is not a GTFS: stops.txt is missing."))

            def opened(name: str) -> io.TextIOBase | None:
                if name not in names:
                    return None
                if archive.getinfo(names[name]).file_size > 1_000_000_000:
                    raise WorkbenchError(_("{name} is too large.").format(name=name))
                return decoded(archive.open(names[name]))

            return gtfs(opened)
    except zipfile.BadZipFile as error:
        raise WorkbenchError(_("The zip archive is damaged.")) from error


def gtfs(opened: Callable[[str], io.TextIOBase | None]) -> list[dict[str, Any]]:
    def rows(name: str) -> Iterator[dict[str, str]]:
        handle = opened(name)
        if handle is None:
            return
        with handle:
            for row in csv.DictReader(handle):
                # Under None are the values that go over the last column.
                yield {key.strip(): (value or "").strip() for key, value in row.items() if key}

    problems: list[str] = []
    stops, seen = [], set()
    for row in rows("stops.txt"):
        key = row.get("stop_id", "")
        if key in seen:
            problems.append(_("Repeated stop: {key}").format(key=key))
        seen.add(key)
        try:
            place = point(row["stop_lon"], row["stop_lat"])
        except (KeyError, ValueError):
            if row.get("location_type", "") not in {"3", "4"}:
                problems.append(_("Stop without coordinates: {key}").format(key=key))
            continue
        if place["coordinates"] == [0.0, 0.0]:
            problems.append(_("Stop at coordinates zero: {key}").format(key=key))
            continue
        stops.append(feature(place, id=key, name=row.get("stop_name", "")))
    routes = {row.get("route_id", ""): row for row in rows("routes.txt")}
    lines: dict[str, set[str]] = defaultdict(set)
    for row in rows("trips.txt"):
        route = row.get("route_id", "")
        if route not in routes:
            problems.append(
                _("Trip {trip} with a nonexistent route: {route}").format(
                    trip=row.get("trip_id", ""), route=route
                )
            )
        lines[row.get("shape_id", "")].add(route)
    points: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    for row in rows("shapes.txt"):
        try:
            order = finite(row["shape_pt_sequence"])
            place = finite(row["shape_pt_lon"]), finite(row["shape_pt_lat"])
        except (KeyError, ValueError):
            problems.append(
                _("Invalid point in shape {shape}").format(shape=row.get("shape_id", ""))
            )
            continue
        points[row["shape_id"]].append((order, *place))
    shapes = []
    for key, found in points.items():
        used = [routes[item] for item in sorted(lines.get(key, ())) if item in routes]
        names = [r.get("route_short_name") or r.get("route_long_name", "") for r in used]
        color = next((r["route_color"] for r in used if r.get("route_color")), "")
        line = {"type": "LineString", "coordinates": [[x, y] for _, x, y in sorted(found)]}
        valid = f"#{color}" if re.fullmatch(r"[0-9A-Fa-f]{6}", color) else ""
        shapes.append(feature(line, id=key, name=", ".join(names), color=valid))
    if missing := sorted(key for key in lines if key and key not in points):
        problems.append(
            _("Shapes mentioned but missing: {names}").format(names=", ".join(missing[:20]))
        )
    unique = list(dict.fromkeys(problems))
    return [
        layer(_("Shapes"), shapes),
        layer(_("Stops"), stops, problems=unique[:200], problem_count=len(unique)),
    ]


# --- SIRI ------------------------------------------------------------------------------------
def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def siri(data: bytes) -> list[dict[str, Any]]:
    """Positions of a SIRI-VM delivery, whatever namespace prefix it uses."""
    try:
        root = ElementTree.fromstring(data)
    except Exception as error:
        raise WorkbenchError(
            _("The XML file cannot be read: {error}").format(error=error)
        ) from error
    vehicles = []
    problems = []
    for activity in (node for node in root.iter() if local(node.tag) == "VehicleActivity"):
        values = {local(node.tag): (node.text or "").strip() for node in activity.iter()}
        name = values.get("VehicleRef") or values.get("DatedVehicleJourneyRef") or "?"
        try:
            place = point(values["Longitude"], values["Latitude"])
        except (KeyError, ValueError):
            problems.append(_("Vehicle without a position: {name}").format(name=name))
            continue
        fields = {
            key: values[key]
            for key in (
                "LineRef",
                "PublishedLineName",
                "DirectionRef",
                "DestinationName",
                "DatedVehicleJourneyRef",
                "Delay",
                "Bearing",
                "RecordedAtTime",
                "ValidUntilTime",
                "Monitored",
            )
            if values.get(key)
        }
        vehicles.append(feature(place, name=name, **fields))
    if not vehicles and not problems:
        raise WorkbenchError(_("The file contains no SIRI-VM VehicleActivity."))
    return [layer(_("Vehicles"), vehicles, problems=problems[:200], problem_count=len(problems))]


def download(url: str) -> list[dict[str, Any]]:
    try:
        # A little more than the limit inside, which must be the one to end the exchange.
        data, encoding = runtime.run(_fetch(url), timeout=MAX_SECONDS + 30)
    except (TimeoutError, httpx.TimeoutException) as error:
        raise WorkbenchError(_("The server did not answer in time.")) from error
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise WorkbenchError(
            _("The service is not responding: {error}").format(error=error)
        ) from error
    data = data.removeprefix(BOM_UTF8)
    if data.lstrip().startswith((b"{", b"[")):
        return geojson(data.decode(encoding, "replace"), "GeoJSON")
    return siri(data)


async def _fetch(url: str) -> tuple[bytes, str]:
    """The body and its encoding, with the limit of a file.

    On the loop because only there the whole exchange can have an end: the timeout of httpx is
    for each wait, and a server that sends one byte at a time never reaches it.
    """
    data = bytearray()
    async with (
        asyncio.timeout(MAX_SECONDS),
        httpx.AsyncClient(timeout=WAIT, follow_redirects=True) as client,
        client.stream("GET", url) as answer,
    ):
        answer.raise_for_status()
        async for chunk in answer.aiter_bytes():
            data += chunk
            if len(data) > MAX_BYTES:
                raise WorkbenchError(_("The file is too large for the map."))
    return bytes(data), answer.encoding or "utf-8"


# --- PostGIS ----------------------------------------------------------------------------------
def query(task: Task, key: str, text: str) -> list[dict[str, Any]]:
    """Show any query that returns a geometry, through the read-only connection."""
    if databases.target(task, key).engine != "postgres":
        raise WorkbenchError(_("The map reads only PostgreSQL databases with PostGIS."))
    parts = databases.statements(text)
    if len(parts) != 1:
        raise WorkbenchError(_("For the map, write a single query."))
    inner = parts[0].rstrip().rstrip(";")
    probe = databases.execute(
        task, key, f"SELECT * FROM (\n{inner}\n) banco_probe LIMIT 0", types=True
    )
    columns = probe["results"][0]["types"]
    found = next((name for name, kind in columns if GEOMETRY.match(kind)), None)
    if found is None:
        raise WorkbenchError(_("The query does not return a geometry or geography column."))
    name = '"' + found.replace('"', '""') + '"'
    shape = f"banco_rows.{name}::geometry"
    flat = f"ST_Force2D({shape})"
    placed = (
        f"CASE WHEN ST_SRID({shape}) IN (0, 4326) THEN {flat} ELSE ST_Transform({flat}, 4326) END"
    )
    sql = (
        f"SELECT ST_AsGeoJSON({placed}, 6), "
        f"(to_jsonb(banco_rows) - {quoted(found)})::text\n"
        f"FROM (\n{inner}\n) banco_rows WHERE {name} IS NOT NULL LIMIT {MAX_FEATURES + 1}"
    )
    rows = databases.execute(task, key, sql, limit=MAX_FEATURES + 1, whole=True)["results"][0][
        "rows"
    ]
    features = [feature(json.loads(shape), **json.loads(fields)) for shape, fields in rows]
    return [layer("Query", features)]


def quoted(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"
