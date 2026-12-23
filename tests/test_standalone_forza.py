"""The standalone spec on a synthetic Forza install and lap library (tiny fake files, no game data)."""

from __future__ import annotations

import dataclasses
import json
import struct
from pathlib import Path

import pytest

from heat3d_ext_forza import cli, standalone_spec as S
from heat3d_ext_forza.app import entry


def glb_bytes(payload: bytes = b"") -> bytes:
    """A whole glTF 2.0 binary carrying `payload` (the app refuses an empty or broken .glb)."""
    js = b'{"asset":{"version":"2.0"}}' + b" " * 1
    b = payload + b"\0" * (-len(payload) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(b), 0x004E4942) + b
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "appdata"))
    monkeypatch.setenv("HEAT3D_LEVELS", str(tmp_path / "levels"))
    monkeypatch.setenv("HEAT3D_NO_UPDATE", "1")


def install(tmp_path: Path) -> Path:
    game = tmp_path / "common" / "SomeForza"
    track = game / "media" / "Tracks" / "World"
    track.mkdir(parents=True)
    (track / "GeoChunk0.minizip").write_bytes(b"z")
    (track / "ChunkContentsMiniZip0.txt").write_text("a|0\n")
    return game


def course(lib: Path, name: str, laps: int = 1) -> Path:
    folder = lib / f"{name} (course_1_2_to_3_4)" / "B" / "Car (car1)" / "tune" / "untagged"
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(laps):
        (folder / f"2026-01-0{i + 1}_lap.json").write_text("{}")
    (folder.parents[3] / "course.json").write_text("{}")
    return folder.parents[3]


def test_find_and_maps(tmp_path, monkeypatch):
    game = install(tmp_path)
    assert S._find(str(game)) == game
    assert S._find(str(game / "media" / "Tracks")) == game
    assert S._find(str(tmp_path / "nowhere")) is None
    lib = tmp_path / "laps"
    course(lib, "Alpha Circuit", 2)
    (lib / "loose folder").mkdir()
    monkeypatch.setattr(S, "library", lambda: lib)
    [m] = S._maps(game)
    assert (m.id, m.title) == ("alpha_circuit", "Alpha Circuit")
    assert [p.name for p in m.sources] == ["2026-01-01_lap.json", "2026-01-02_lap.json", "ChunkContentsMiniZip0.txt"]


def test_course_gains_and_changes(tmp_path, monkeypatch, capsys):
    game = install(tmp_path)
    lib = tmp_path / "laps"
    course(lib, "Alpha Circuit")
    course(lib, "Bravo Sprint")
    monkeypatch.setattr(S, "library", lambda: lib)
    exported = []

    def fake_run(args):
        """`course` without a game: writes a placeholder where it was told to."""
        assert args.verb == "course" and Path(args.lap).parent == lib
        exported.append(Path(args.lap).name)
        args.out.write_bytes(glb_bytes(b"glb"))
        return 0

    monkeypatch.setattr(cli, "_run", fake_run)
    g = dataclasses.replace(S.SPEC.games[0], find=lambda given: game, build=lambda root: "42")
    spec = dataclasses.replace(S.SPEC, games=[g])

    def status():
        entry.main(spec, ["status", "--json"])
        doc = json.loads(capsys.readouterr().out)["games"][0]
        return {m["id"]: m["state"] for m in doc["maps"]}

    assert status() == {"alpha_circuit": "new", "bravo_sprint": "new"}
    assert entry.main(spec, ["extract", "--new", "--progress-json"]) == 0
    capsys.readouterr()
    man = json.loads((tmp_path / "levels" / "forza" / ".heat3d-extract.json").read_text())
    assert man["entries"]["alpha_circuit"]["outputs"] == ["forza/courses/alpha_circuit.glb"]
    assert "media/Tracks/World/ChunkContentsMiniZip0.txt" in man["entries"]["alpha_circuit"]["sources"]

    # A new course is new, another lap on one makes it changed, the rest stay current.
    course(lib, "Charlie Trail")
    course(lib, "Bravo Sprint", 2)
    assert status() == {"alpha_circuit": "current", "bravo_sprint": "changed", "charlie_trail": "new"}
    exported.clear()
    assert entry.main(spec, ["extract", "--new", "--changed", "--progress-json"]) == 0
    capsys.readouterr()
    assert sorted(exported) == ["Bravo Sprint (course_1_2_to_3_4)", "Charlie Trail (course_1_2_to_3_4)"]

    # A game update that changes a track's entry list makes every course changed.
    (game / "media" / "Tracks" / "World" / "ChunkContentsMiniZip0.txt").write_text("a|0\nb|1\n")
    assert set(status().values()) == {"changed"}


def test_tasks_and_tools():
    assert S.SPEC.version == (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip()
    assert S.SPEC.tasks[0].argv({"lap": "x.json"}, Path("levels")) == ["heat3d-forza-maps", "course", "x.json"]
    assert entry.run_tool(S.SPEC, "heat3d-forza-maps", ["--help"]) == 0


def unnamed(lib: Path, name: str) -> Path:
    folder = lib / name / "A" / "Car (car1)" / "tune" / "untagged"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "2026-01-01_lap.json").write_text("{}")
    return folder.parents[3]


def test_unnamed_courses_are_maps_and_a_jump_is_not(tmp_path, monkeypatch):
    game = install(tmp_path)
    lib = tmp_path / "laps"
    course(lib, "Alpha Circuit")
    unnamed(lib, "course_-120_-340_to_-120_-340")
    jumped = unnamed(lib, "course_4000_-4000_to_2600_-6000")
    (jumped / "course.json").write_text(json.dumps(
        {"StartX": 4000, "StartZ": -4000, "FinishX": 2600, "FinishZ": -6000, "ShortestMetres": 1000}))
    (lib / "unfinished" / "Alpha Circuit (course_1_2_to_9_9)").mkdir(parents=True)
    monkeypatch.setattr(S, "library", lambda: lib)
    # The fake install has no AI routes: a course no route matches is named by where it starts.
    assert sorted(m.id for m in S._maps(game)) == ["alpha_circuit", "course_m120_m340"]
    # A file exported under the route's name before is that course's file, and the match is remembered.
    out = tmp_path / "levels" / "forza" / "courses"
    out.mkdir(parents=True)
    (out / "route_1234_m120_m340.glb").write_bytes(glb_bytes(b"glb"))
    assert sorted(m.id for m in S._maps(game)) == ["alpha_circuit", "route_1234_m120_m340"]
    assert json.loads(S._route_cache().read_text()) == {"course_-120_-340_to_-120_-340": None}


def test_content_hooks(tmp_path, monkeypatch):
    game = install(tmp_path)
    cars = game / "media" / "Cars"
    cars.mkdir(parents=True)
    for name in ("ABC_One_20.zip", "XYZ_Two_21.zip"):
        (cars / name).write_bytes(b"PK")
    (cars / "AnimResourceConfig.txt").write_text("x")
    entries = {m.id: m for m in S._contents(game)}
    assert set(entries) == {"catalog", "cars"} and entries["cars"].kind == "cars"
    assert [p.name for p in entries["cars"].sources] == ["ABC_One_20.zip", "XYZ_Two_21.zip"]
    assert S._catalog_items(game) == {"vehicle": ["ABC_One_20", "XYZ_Two_21"]}
    out = tmp_path / "levels" / "forza"
    out.mkdir(parents=True)
    (out / "catalog.json").write_text(json.dumps({"items": [{"id": "ABC_One_20", "kind": "vehicle"}]}))
    assert S._extracted_items(out) == {"vehicle": ["ABC_One_20"]}
    have = {f.name for f in dataclasses.fields(type(S.SPEC.games[0]))}
    assert set(S._content_hooks()) == have & {"contents", "extract_content", "catalog_items", "extracted_items", "adopt"}


def test_adopt_records_earlier_exports_without_touching_them(tmp_path, monkeypatch, capsys):
    import os

    game = install(tmp_path)
    cars = game / "media" / "Cars"
    cars.mkdir(parents=True)
    (cars / "ABC_One_20.zip").write_bytes(b"PK")
    lib = tmp_path / "laps"
    course(lib, "Alpha Circuit")
    course(lib, "Bravo Sprint")
    course(lib, "Charlie Trail")
    monkeypatch.setattr(S, "library", lambda: lib)
    monkeypatch.setattr(cli, "course_format", lambda p: 1 if p.stem == "charlie_trail" else cli.COURSE_FORMAT)
    out = tmp_path / "levels" / "forza"
    (out / "courses").mkdir(parents=True)
    for name in ("alpha_circuit", "bravo_sprint", "charlie_trail"):
        (out / "courses" / f"{name}.glb").write_bytes(glb_bytes(b"glb"))
    (out / "forza.h3dcars").write_bytes(b"cars")
    # A lap recorded after Bravo Sprint was exported.
    later = course(lib, "Bravo Sprint", 2) / "B" / "Car (car1)" / "tune" / "untagged" / "2026-01-02_lap.json"
    t = (out / "courses" / "bravo_sprint.glb").stat().st_mtime_ns + 10**9
    os.utime(later, ns=(t, t))
    before = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}

    done = S.adopt(game=game, log=lambda s: None)
    kit_content = "contents" in S._content_hooks()
    assert done == {"current": ["alpha_circuit"] + (["content:cars"] if kit_content else []),
                    "changed": ["bravo_sprint"], "skipped": ["charlie_trail"]}
    assert all(p.read_bytes() == b for p, b in before.items())
    man = json.loads((out / ".heat3d-extract.json").read_text())
    assert man["entries"]["alpha_circuit"]["adopted"] is True
    if kit_content:
        assert man["entries"]["content:cars"]["outputs"] == ["forza/forza.h3dcars"]

    g = dataclasses.replace(S.SPEC.games[0], find=lambda given: game)
    entry.main(dataclasses.replace(S.SPEC, games=[g]), ["status", "--json"])
    doc = json.loads(capsys.readouterr().out)["games"][0]
    states = {m["id"]: m["state"] for m in doc["maps"]}
    if kit_content:
        assert {c["id"]: c["state"] for c in doc["content"]} == {"catalog": "new", "cars": "current"}
        assert doc["items"]["install"] == {"vehicle": 1} and doc["items"]["new_count"] == 1
    assert states == {"alpha_circuit": "current", "bravo_sprint": "changed", "charlie_trail": "outdated"}
    # The status's adopt hook recorded the older course format as made by version 0 (outdated until exported
    # again); adopting again changes nothing.
    man = json.loads((out / ".heat3d-extract.json").read_text())
    assert man["entries"]["charlie_trail"]["extractor_version"] == "0"
    assert S.adopt(game=game, log=lambda s: None) == {"current": [], "changed": [], "skipped": []}
    assert all(p.read_bytes() == b for p, b in before.items() if p.name != ".heat3d-extract.json")


def test_catalogue_build_is_steams(tmp_path):
    from heat3d_ext_forza.forzacatalog import game_build

    game = tmp_path / "steamapps" / "common" / "SomeForza"
    game.mkdir(parents=True)
    (game / "MicrosoftGame.Config").write_text('<Identity Version="1.0.0.0"/>')
    assert game_build(game) == "1.0.0.0"
    (tmp_path / "steamapps" / "appmanifest_9.acf").write_text(
        '"AppState"\n{\n\t"installdir"\t\t"SomeForza"\n\t"buildid"\t\t"26422872"\n}\n')
    assert game_build(game) == "26422872"
