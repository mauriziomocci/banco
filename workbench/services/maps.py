"""Things with a position: GeoJSON and GTFS files, SIRI vehicle positions, PostGIS queries."""

import csv
import io
import json
import re
import zipfile
from collections import defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
from defusedxml import ElementTree

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services import databases
from workbench.services.git import git
from workbench.services.modules import safe_path

MAX_FEATURES = 20_000
MAX_BYTES = 200_000_000
GEOMETRY = re.compile(r"(?:\w+\.)?(geometry|geography)")
Feature = dict[str, Any]


def feature(geometry: dict[str, Any], **properties: Any) -> Feature:
    return {"type": "Feature", "geometry": geometry, "properties": properties}


def point(longitude: str | float, latitude: str | float) -> dict[str, Any]:
    return {"type": "Point", "coordinates": [float(longitude), float(latitude)]}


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
            return place.open(encoding="utf-8-sig", newline="") if place.is_file() else None

        return gtfs(from_folder)
    if not target.is_file():
        raise WorkbenchError("Il file non esiste.")
    if target.stat().st_size > MAX_BYTES:
        raise WorkbenchError("Il file è troppo grande per la mappa.")
    if target.suffix.lower() == ".zip":
        return zipped(target)
    if target.suffix.lower() == ".geojson":
        return geojson(target.read_text(errors="replace"), target.name)
    return siri(target.read_bytes())


def geojson(text: str, name: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(text)
        kind = data["type"]
    except (ValueError, KeyError, TypeError) as error:
        raise WorkbenchError("Il file non è un GeoJSON valido.") from error
    if kind == "FeatureCollection":
        return [layer(name, data.get("features", []))]
    return [layer(name, [data if kind == "Feature" else feature(data)])]


# --- GTFS ------------------------------------------------------------------------------------
def zipped(path: Path) -> list[dict[str, Any]]:
    try:
        with zipfile.ZipFile(path) as archive:
            names = {Path(name).name: name for name in archive.namelist()}
            if "stops.txt" not in names:
                raise WorkbenchError("L'archivio non è un GTFS: manca stops.txt.")

            def opened(name: str) -> io.TextIOBase | None:
                if name not in names:
                    return None
                if archive.getinfo(names[name]).file_size > 1_000_000_000:
                    raise WorkbenchError(f"{name} è troppo grande.")
                return io.TextIOWrapper(archive.open(names[name]), "utf-8-sig", newline="")

            return gtfs(opened)
    except zipfile.BadZipFile as error:
        raise WorkbenchError("L'archivio zip è danneggiato.") from error


def gtfs(opened: Callable[[str], io.TextIOBase | None]) -> list[dict[str, Any]]:
    def rows(name: str) -> Iterator[dict[str, str]]:
        handle = opened(name)
        if handle is None:
            return
        with handle:
            for row in csv.DictReader(handle):
                yield {(key or "").strip(): (value or "").strip() for key, value in row.items()}

    problems: list[str] = []
    stops, seen = [], set()
    for row in rows("stops.txt"):
        key = row.get("stop_id", "")
        if key in seen:
            problems.append(f"Fermata ripetuta: {key}")
        seen.add(key)
        try:
            place = point(row["stop_lon"], row["stop_lat"])
        except (KeyError, ValueError):
            if row.get("location_type", "") not in {"3", "4"}:
                problems.append(f"Fermata senza coordinate: {key}")
            continue
        if place["coordinates"] == [0.0, 0.0]:
            problems.append(f"Fermata a coordinate zero: {key}")
            continue
        stops.append(feature(place, id=key, name=row.get("stop_name", "")))
    routes = {row.get("route_id", ""): row for row in rows("routes.txt")}
    lines: dict[str, set[str]] = defaultdict(set)
    for row in rows("trips.txt"):
        route = row.get("route_id", "")
        if route not in routes:
            problems.append(f"Corsa {row.get('trip_id', '')} con linea inesistente: {route}")
        lines[row.get("shape_id", "")].add(route)
    points: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    for row in rows("shapes.txt"):
        try:
            order = float(row["shape_pt_sequence"])
            place = float(row["shape_pt_lon"]), float(row["shape_pt_lat"])
        except (KeyError, ValueError):
            problems.append(f"Punto non valido nel percorso {row.get('shape_id', '')}")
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
        problems.append(f"Percorsi citati ma assenti: {', '.join(missing[:20])}")
    unique = list(dict.fromkeys(problems))
    return [
        layer("Percorsi", shapes),
        layer("Fermate", stops, problems=unique[:200], problem_count=len(unique)),
    ]


# --- SIRI ------------------------------------------------------------------------------------
def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def siri(data: bytes) -> list[dict[str, Any]]:
    """Positions of a SIRI-VM delivery, whatever namespace prefix it uses."""
    try:
        root = ElementTree.fromstring(data)
    except Exception as error:
        raise WorkbenchError(f"Il file XML non si legge: {error}") from error
    vehicles = []
    problems = []
    for activity in (node for node in root.iter() if local(node.tag) == "VehicleActivity"):
        values = {local(node.tag): (node.text or "").strip() for node in activity.iter()}
        name = values.get("VehicleRef") or values.get("DatedVehicleJourneyRef") or "?"
        try:
            place = point(values["Longitude"], values["Latitude"])
        except (KeyError, ValueError):
            problems.append(f"Mezzo senza posizione: {name}")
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
        raise WorkbenchError("Nel file non ci sono VehicleActivity di SIRI-VM.")
    return [layer("Mezzi", vehicles, problems=problems[:200], problem_count=len(problems))]


def download(url: str) -> list[dict[str, Any]]:
    try:
        with httpx.Client(timeout=30, follow_redirects=True) as client:
            answer = client.get(url).raise_for_status()
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise WorkbenchError(f"Il servizio non risponde: {error}") from error
    if answer.content.lstrip()[:1] in {b"{", b"["}:
        return geojson(answer.text, "GeoJSON")
    return siri(answer.content)


# --- PostGIS ----------------------------------------------------------------------------------
def query(task: Task, key: str, text: str) -> list[dict[str, Any]]:
    """Show any query that returns a geometry, through the read-only connection."""
    if databases.target(task, key).engine != "postgres":
        raise WorkbenchError("La mappa legge solo database PostgreSQL con PostGIS.")
    parts = databases.statements(text)
    if len(parts) != 1:
        raise WorkbenchError("Per la mappa scrivi una sola query.")
    inner = parts[0].rstrip().rstrip(";")
    probe = databases.execute(
        task, key, f"SELECT * FROM (\n{inner}\n) banco_probe LIMIT 0", types=True
    )
    columns = probe["results"][0]["types"]
    found = next((name for name, kind in columns if GEOMETRY.match(kind)), None)
    if found is None:
        raise WorkbenchError("La query non restituisce una colonna geometry o geography.")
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
