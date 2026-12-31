"""The map: files as they come from the world, also when they are not as they should be."""

import json
import zipfile
from pathlib import Path

import pytest

from tests.test_requirements import write
from tests.test_services import GTFS, SIRI
from workbench.errors import WorkbenchError
from workbench.services import databases, maps

pytestmark = pytest.mark.django_db(transaction=True)
PLACE = {"type": "Point", "coordinates": [9.1, 39.2]}
STOP = {"type": "Feature", "geometry": PLACE, "properties": {"name": "Sinnai"}}


def test_the_files_that_may_have_positions(task) -> None:
    names = ("a.GeoJSON", "feed/stops.txt", "feed/trips.txt", "vm.siri", "b.txt")
    write(Path(task.worktree), dict.fromkeys(names, "x"))
    assert maps.sources(task) == {"files": ["a.GeoJSON", "feed", "vm.siri"]}


@pytest.mark.parametrize(
    ("data", "shown"),
    [
        ({"type": "FeatureCollection", "features": [STOP]}, [STOP]),
        ({"type": "FeatureCollection", "features": []}, []),
        (STOP, [STOP]),
        (PLACE, [{"type": "Feature", "geometry": PLACE, "properties": {}}]),
    ],
)
def test_the_kinds_of_geojson(task, data, shown) -> None:
    target = Path(task.worktree, "a.geojson")
    for encoding in ("utf-8", "utf-8-sig"):  # some programs put a mark before the text
        target.write_text(json.dumps(data), encoding=encoding)
        (layer,) = maps.read_file(task, "a.geojson")
        assert (layer["name"], layer["features"], layer["total"]) == (
            "a.geojson",
            shown,
            len(shown),
        )


@pytest.mark.parametrize("mark", ["", "\ufeff"])
def test_the_text_of_an_address_says_what_it_is(monkeypatch, mark) -> None:
    async def fetched(url: str) -> tuple[bytes, str]:
        return (mark + url).encode(), "utf-8"

    monkeypatch.setattr(maps, "_fetch", fetched)
    assert maps.download(" " * 2 + json.dumps(STOP))[0]["features"] == [STOP]
    assert maps.download(SIRI)[0]["features"][0]["properties"]["name"] == "B12"


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "[]",
        "{}",
        '{"type": "Topology", "objects": {}}',
        '{"type": "FeatureCollection", "features": null}',
        '{"type": "FeatureCollection", "features": "abc"}',
        '{"type": "Point", "coordinates": [NaN, 39.2]}',
        '{"type": "Point", "coordinates": [9.1, 1e999]}',
    ],
)
def test_what_is_not_geojson(task, text) -> None:
    Path(task.worktree, "a.geojson").write_text(text)
    with pytest.raises(WorkbenchError, match="not a valid GeoJSON"):
        maps.read_file(task, "a.geojson")


def test_a_layer_says_how_many_it_leaves_out(monkeypatch) -> None:
    monkeypatch.setattr(maps, "MAX_FEATURES", 2)
    found = maps.layer("x", [STOP] * 3)
    assert (len(found["features"]), found["total"]) == (2, 3)


def test_a_file_that_is_not_there_or_is_too_large(task, monkeypatch) -> None:
    with pytest.raises(WorkbenchError, match="does not exist"):
        maps.read_file(task, "gone.geojson")
    Path(task.worktree, "a.geojson").write_text(json.dumps(STOP))
    monkeypatch.setattr(maps, "MAX_BYTES", 10)
    with pytest.raises(WorkbenchError, match="too large for the map"):
        maps.read_file(task, "a.geojson")


def test_a_gtfs_in_a_folder_with_its_mistakes(task) -> None:
    folder = Path(task.worktree, "feed")
    stops = (
        "stop_id,stop_name,stop_lat,stop_lon,location_type\n"
        "A,Città,39.3,9.2,0\nA,Again,39.4,9.3,0\nB,Node,,,3\nC,Far,nan,9.2,0\nD,More,39.5,9.4,0,x,y\n"
    ).encode("latin-1")
    write(folder, GTFS | {"stops.txt": ""})
    (folder / "stops.txt").write_bytes(stops)  # an old feed, which is not in UTF-8
    write(
        folder,
        {
            "routes.txt": "route_id,route_long_name,route_color\nR,Sinnai - Cagliari,red\n",
            "shapes.txt": "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n"
            "S1,39.2,9.1,1\nS1,39.3,,2\nS1,39.4,9.3,3\nS1,39.5,nan,4\nS1,inf,9.4,5\nS1,39.6,9.5,nan\n",
        },
    )
    shapes, found = maps.read_file(task, "feed")
    (line,) = shapes["features"]
    assert line["properties"] == {"id": "S1", "name": "Sinnai - Cagliari", "color": ""}
    assert line["geometry"]["coordinates"] == [[9.1, 39.2], [9.3, 39.4]]
    assert [row["properties"]["name"] for row in found["features"]] == [
        "Citt\ufffd",
        "Again",
        "More",
    ]
    assert found["problems"] == [
        "Repeated stop: A",
        "Stop without coordinates: C",
        "Trip T2 with a nonexistent route: X",
        "Invalid point in shape S1",
        "Shapes mentioned but missing: S9",
    ]


def test_an_archive_that_is_not_a_gtfs(task) -> None:
    target = Path(task.worktree, "a.zip")
    target.write_bytes(b"PK")
    with pytest.raises(WorkbenchError, match="damaged"):
        maps.read_file(task, "a.zip")
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("readme.txt", "x")
    with pytest.raises(WorkbenchError, match=r"stops\.txt is missing"):
        maps.read_file(task, "a.zip")


def test_a_vehicle_without_a_position(task) -> None:
    lost = SIRI.replace("9.1<", "<")
    Path(task.worktree, "vm.xml").write_text(lost)
    (layer,) = maps.read_file(task, "vm.xml")
    assert (layer["features"], layer["problems"]) == ([], ["Vehicle without a position: B12"])
    Path(task.worktree, "vm.xml").write_text("<a/>")
    with pytest.raises(WorkbenchError, match="no SIRI-VM"):
        maps.read_file(task, "vm.xml")


@pytest.fixture
def postgis(monkeypatch):
    """Answers in place of the database: the real one is in test_services."""
    asked, columns = [], [["id", "integer"], ['the "geom"', "public.geometry(Point,3003)"]]

    def execute(task, key, sql, **options):
        asked.append((sql, options))
        if options.get("types"):
            return {"results": [{"types": columns}]}
        return {"results": [{"rows": [[json.dumps(PLACE), '{"id": 7}']]}]}

    engine = type("Target", (), {"engine": "postgres"})
    monkeypatch.setattr(databases, "target", lambda task, key: engine)
    monkeypatch.setattr(databases, "execute", execute)
    return asked, columns, engine


def test_a_query_on_the_map(task, postgis) -> None:
    asked, columns, engine = postgis
    (layer,) = maps.query(task, "x", "select * from stops ; ")
    assert layer["features"] == [{"type": "Feature", "geometry": PLACE, "properties": {"id": 7}}]
    probe, whole = (sql for sql, _options in asked)
    assert probe == "SELECT * FROM (\nselect * from stops\n) banco_probe LIMIT 0"
    assert 'banco_rows."the ""geom"""::geometry' in whole and "- 'the \"geom\"')" in whole
    assert asked[1][1] == {"limit": maps.MAX_FEATURES + 1, "whole": True}
    with pytest.raises(WorkbenchError, match="a single query"):
        maps.query(task, "x", "select 1; select 2")
    columns.pop()
    with pytest.raises(WorkbenchError, match="does not return a geometry"):
        maps.query(task, "x", "select 1")
    engine.engine = "sqlite"
    with pytest.raises(WorkbenchError, match="only PostgreSQL"):
        maps.query(task, "x", "select 1")
