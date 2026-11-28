"""Which folders of a lap library are courses, and the file each one is written to (synthetic folders only)."""

from __future__ import annotations

import json
from pathlib import Path

from heat3d_ext_forza import courselib as C


def folder(lib: Path, name: str, info: dict | None = None) -> Path:
    p = lib / name
    p.mkdir(parents=True)
    if info is not None:
        (p / "course.json").write_text(json.dumps(info))
    return p


def test_named_and_unnamed_courses_and_nothing_else(tmp_path):
    lib = tmp_path / "laps"
    folder(lib, "Alpha Circuit (course_10_-20_to_10_-20)")
    folder(lib, "course_-120_-340_to_-120_-340")
    folder(lib, "unfinished")
    folder(lib, "notes (old)")
    names = [p.name for p in C.courses_of(lib)]
    assert names == ["Alpha Circuit (course_10_-20_to_10_-20)", "course_-120_-340_to_-120_-340"]
    assert C.start_of(lib / names[1]) == "m120_m340"
    assert C.start_of(lib / names[0]) == "10_m20"


def test_unnamed_courses_are_named_by_route_and_start(tmp_path):
    lib, out = tmp_path / "laps", tmp_path / "courses"
    out.mkdir()
    a = folder(lib, "course_-120_-340_to_-120_-340")
    b = folder(lib, "course_300_400_to_500_600")
    asked = []

    def route_of(course):
        asked.append(course.name)
        return 1234 if course == a else None

    got = dict(C.targets([a, b], out, route_of))
    assert got[a].name == "route_1234_m120_m340.glb"
    assert got[b].name == "course_300_400.glb"
    assert C.title_of(a, got[a]) == "Route 1234, starting at -120, -340"
    assert C.title_of(b, got[b]) == "Course starting at 300, 400"
    assert sorted(asked) == sorted([a.name, b.name])


def test_an_earlier_export_under_another_name_is_its_file(tmp_path):
    lib, out = tmp_path / "laps", tmp_path / "courses"
    out.mkdir()
    (out / "example_scramble_m475_m750.glb").write_bytes(b"glb")
    (out / "route_1_2_to_m475_m750.glb").write_bytes(b"glb")  # ends there, does not start there
    named = folder(lib, "Bravo Circuit (course_-475_-750_to_0_0)")
    unnamed = folder(lib, "course_-475_-750_to_-475_-750")
    got = dict(C.targets([named, unnamed], out, lambda c: (_ for _ in ()).throw(AssertionError("matched"))))
    assert got[named].name == "bravo_circuit.glb"
    assert got[unnamed].name == "example_scramble_m475_m750.glb"
    assert C.title_of(unnamed, got[unnamed]) == "Example Scramble, starting at -475, -750"


def test_two_unnamed_courses_from_one_start_stay_apart(tmp_path):
    lib, out = tmp_path / "laps", tmp_path / "courses"
    a = folder(lib, "course_1_2_to_3_4")
    b = folder(lib, "course_1_2_to_5_6")
    got = dict(C.targets([a, b], out, lambda c: 7))
    assert (got[a].name, got[b].name) == ("route_7_1_2.glb", "route_7_1_2_to_5_6.glb")


def test_a_named_duplicate_keeps_the_old_rule(tmp_path):
    lib, out = tmp_path / "laps", tmp_path / "courses"
    a = folder(lib, "Delta Circuit (course_280_500_to_275_500)")
    b = folder(lib, "Delta Circuit (course_-240_-505_to_-240_-505)")
    got = dict(C.targets([a, b], out))
    # The one recorded first keeps the plain name (two made in one clock tick: by folder name).
    assert sorted(t.name for t in got.values()) in (
        ["delta_circuit.glb", "delta_circuit_m240_m505.glb"], ["delta_circuit.glb", "delta_circuit_280_500.glb"])


def test_a_recording_that_jumped_is_not_a_course(tmp_path):
    lib = tmp_path / "laps"
    jumped = folder(lib, "course_4000_-4000_to_2600_-6000", {
        "StartX": 4000.0, "StartZ": -4000.0, "FinishX": 2600.0, "FinishZ": -6000.0,
        "ShortestMetres": 1000.0, "LongestMetres": 1000.0})
    circuit = folder(lib, "course_0_0_to_0_0", {
        "StartX": 0, "StartZ": 0, "FinishX": 1, "FinishZ": 1, "ShortestMetres": 3000, "LongestMetres": 3100})
    sprint = folder(lib, "course_0_0_to_1000_0", {
        "StartX": 0, "StartZ": 0, "FinishX": 1000, "FinishZ": 0, "ShortestMetres": 1200, "LongestMetres": 1200})
    bare = folder(lib, "course_5_5_to_6_6")
    assert not C.plausible(jumped)
    assert C.plausible(circuit) and C.plausible(sprint) and C.plausible(bare)
