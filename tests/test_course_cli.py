"""
The whole `course` verb, as someone runs it: a lap in, a textured course out.

Nothing is stubbed. A track folder is written the way a game ships one - an
archive with a terrain tile, a guardrail model, a kerb model, their placement
files and a swatch, a contents list, and an `AssetManifest.xml` beside it -
and the command line is given a lap and that folder and nothing else. What
comes back has to carry the ground, the placed barrier in its own texture, and
the kerb as ground.
"""

from __future__ import annotations

import struct

import numpy as np
import pytest

from heat3d_ext_forza.cli import main
from heat3d_ext_forza.forzaterrain import NAME_STEP, TILE_METRES
from heat3d_ext_forza.forzatech import SLOT_BASE_COLOUR

from .forza_fixtures import (
    build_contents,
    build_minizip,
    build_modelbin,
    build_textured_model,
    build_texture,
)
from .test_forza_geometry import grid
from .test_forzamaterial import material
from .test_forzaplacement import ONE, UP, pgeo
from .glb_helpers import read_back

GUID = "0123abcd-0000-4000-8000-000000000000"
ARMCO_HASH = 777
KERB_HASH = 778


def rail_model(texture_hash: int) -> bytes:
    """A 4 m by 1 m upright panel, textured by the hash its material binds."""
    positions = np.array([[0, 0, 0], [4, 0, 0], [4, 1, 0], [0, 1, 0]], dtype=np.float64)
    return build_textured_model(
        positions=positions,
        faces=np.array([[0, 1, 2], [0, 2, 3]]),
        normals=np.tile([0.0, 0.0, 1.0], (4, 1)),
        uvs=np.array([[0, 1], [1, 1], [1, 0], [0, 0]], dtype=np.float64),
        submeshes=[(0, 0x2, 0, 2)],
        materials=[material((SLOT_BASE_COLOUR, texture_hash))],
    )


def red_swatch() -> bytes:
    block = struct.pack("<HHI", 0xF800, 0xF800, 0)
    return build_texture(block * 4, width=8, height=8, format_code=0)


def write_track(folder, trees=False):
    folder.mkdir(parents=True)
    origin = (NAME_STEP / NAME_STEP * TILE_METRES, 100.0, 0.0)
    points, faces = grid(5, size=TILE_METRES, origin=origin)
    ground = build_modelbin(
        positions=points,
        faces=faces,
        scale=(512.0, 512.0, 512.0),
        bias=(origin[0] + 256.0, origin[1], origin[2] + 256.0),
    )
    files = {
        f"scene\\tbheightfield\\autoterrain_x{NAME_STEP}_z0_cluster000.i.modelbin": ground,
        "tracks\\t\\scene\\models\\barriers\\bar_armco\\bar_armco_cluster000.i.modelbin": rail_model(ARMCO_HASH),
        "tracks\\t\\scene\\models\\roads\\road_gen_rum_round_asan_cluster000.i.modelbin": rail_model(KERB_HASH),
        "tracks\\t\\scene\\proc\\cellsize\\100\\6_1\\c100_barriers_a.pgeo": pgeo(
            {"bar_armco_3D": [((640.0, 101.0, 150.0), (1.0, 0.0, 0.0), UP, ONE),
                              ((644.0, 101.0, 150.0), (1.0, 0.0, 0.0), UP, ONE)]},
            low=(600, 0, 100), high=(700, 200, 200),
        ),
        "tracks\\t\\scene\\proc\\cellsize\\100\\6_1\\c100_props_a.pgeo": pgeo(
            {"road_gen_rum_round_asan_3D": [((650.0, 100.1, 160.0), (1.0, 0.0, 0.0), (0.0, 0.0, -1.0), ONE)]},
            low=(600, 0, 100), high=(700, 200, 200), category=b"PROPS",
        ),
        f"tracks\\t\\textures\\bar_armco_bclr_{GUID}_quality1.pb": red_swatch(),
        **({
            "tracks\\t\\scene\\models\\trees\\veg_oak\\veg_oak_cluster000.i.modelbin": rail_model(ARMCO_HASH),
            "tracks\\t\\scene\\proc\\cellsize\\100\\6_1\\c100_trees_a.pgeo": pgeo(
                {"veg_oak_3D": [((660.0, 100.0, 170.0), (0.0, 0.0, 1.0), UP, (2.0, 2.0, 2.0)),
                                ((640.0, 100.0, 130.0), (1.0, 0.0, 0.0), UP, ONE),
                                ((655.0, 100.0, 140.0), (1.0, 0.0, 0.0), UP, (-1.0, 1.0, 1.0))]},
                low=(600, 0, 100), high=(700, 200, 200), category=b"TREES",
            ),
        } if trees else {}),
        f"tracks\\t\\textures\\kerb_bclr_{GUID}_quality1.pb": red_swatch(),
    }
    names = list(files)
    build_minizip(folder / "GeoChunk0.minizip", [files[n] for n in names])
    build_contents(folder / "ChunkContentsMiniZip0.txt", names)
    (folder / "AssetManifest.xml").write_text(
        "<AssetManifest>\n  <Textures>\n"
        f'    <Texture Source="tracks\\t\\textures\\bar_armco_bclr_{GUID}.swatch" SourceHash="{ARMCO_HASH}" />\n'
        f'    <Texture Source="tracks\\t\\textures\\kerb_bclr_{GUID}.swatch" SourceHash="{KERB_HASH}" />\n'
        "  </Textures>\n</AssetManifest>\n",
        encoding="utf-8",
    )
    return folder


def write_lap(path):
    t = np.linspace(0, 2 * np.pi, 200)
    x = 650 + 30 * np.cos(t)
    z = 150 + 30 * np.sin(t)
    rows = "\n".join(f"{a:.3f},100.5,{b:.3f}" for a, b in zip(x, z))
    path.write_text("x,y,z\n" + rows + "\n", encoding="utf-8")
    return path


def test_a_lap_and_a_track_folder_are_all_it_needs(tmp_path, capsys):
    track = write_track(tmp_path / "Tracks" / "Test")
    lap = write_lap(tmp_path / "lap.csv")
    out = tmp_path / "course.glb"

    assert main(["course", str(lap), "--track", str(track), "-o", str(out), "--margin", "40"]) == 0
    report = capsys.readouterr().out
    assert "placed on it" in report

    document, _binary = read_back(out)
    names = [mesh.get("name", "") for mesh in document["meshes"]]
    assert any(n.startswith("ground:terrain") for n in names), names
    barrier = [i for i, n in enumerate(names) if n.startswith("structure:barriers bar_armco_bclr")]
    assert barrier, names
    kerb = [n for n in names if n.startswith("ground:kerbs")]
    assert kerb, names

    # The barrier is drawn with its own texture, through UVs.
    primitive = document["meshes"][barrier[0]]["primitives"][0]
    assert "TEXCOORD_0" in primitive["attributes"]
    material = document["materials"][primitive["material"]]
    assert "baseColorTexture" in material["pbrMetallicRoughness"]


def test_placed_models_can_be_left_out(tmp_path):
    track = write_track(tmp_path / "Tracks" / "Test")
    lap = write_lap(tmp_path / "lap.csv")
    out = tmp_path / "course.glb"

    assert main(["course", str(lap), "--track", str(track), "-o", str(out), "--no-placed"]) == 0
    document, _binary = read_back(out)
    names = [mesh.get("name", "") for mesh in document["meshes"]]
    assert not any(n.startswith("structure:") or n.startswith("ground:kerbs") for n in names)



def test_trees_are_instanced_plants_unless_asked_otherwise(tmp_path):
    from heat3d_ext_forza.forzaplacement import place
    from heat3d_ext_forza.plantkinds import copy_matrices

    track = write_track(tmp_path / "Tracks" / "Test", trees=True)
    lap = write_lap(tmp_path / "lap.csv")
    out = tmp_path / "course.glb"
    assert main(["course", str(lap), "--track", str(track), "-o", str(out)]) == 0
    document, _binary = read_back(out)
    kinds = [n for n in document["nodes"] if n.get("name", "").startswith("plants:")]
    assert sorted(n["name"] for n in kinds) == ["plants:veg_oak", "plants:veg_oak mirrored"]
    plain = next(n for n in kinds if n["name"] == "plants:veg_oak")
    inst = plain["extensions"]["EXT_mesh_gpu_instancing"]["attributes"]
    assert document["accessors"][inst["TRANSLATION"]]["count"] == 2
    prim = document["meshes"][plain["mesh"]]["primitives"][0]
    # Drawn in its own texture (the red armco swatch the fixture binds), the mean colour kept as the fallback.
    assert {"POSITION", "NORMAL", "COLOR_0", "TEXCOORD_0"} == set(prim["attributes"])
    material = document["materials"][prim["material"]]
    texture = document["textures"][material["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
    assert document["samplers"][texture["sampler"]]["wrapS"] == 10497
    image = document["images"][texture["source"]]
    from io import BytesIO
    from PIL import Image

    view = document["bufferViews"][image["bufferView"]]
    picture = np.asarray(Image.open(BytesIO(_binary[view.get("byteOffset", 0): view.get("byteOffset", 0) + view["byteLength"]])).convert("RGB"))
    assert picture[..., 0].mean() > 150 and picture[..., 1].mean() < 80
    assert "EXT_mesh_gpu_instancing" in document["extensionsUsed"]
    # Every node the scene names exists, and no tree is in the melted parts.
    assert all(i < len(document["nodes"]) for i in document["scenes"][0]["nodes"])
    assert not any(m.get("name", "").startswith("structure:trees") for m in document["meshes"])

    soup = tmp_path / "soup.glb"
    assert main(["course", str(lap), "--track", str(track), "-o", str(soup), "--trees-as", "soup"]) == 0
    document, _binary = read_back(soup)
    assert not any(n.get("name", "").startswith("plants:") for n in document["nodes"])
    assert any(m.get("name", "").startswith("structure:trees") for m in document["meshes"])

    none = tmp_path / "none.glb"
    assert main(["course", str(lap), "--track", str(track), "-o", str(none), "--no-trees"]) == 0
    document, _binary = read_back(none)
    assert not any("trees" in n.get("name", "") for n in document["nodes"])

    # An instance puts the model where `place` puts a copy.
    copies = np.array([[660.0, 100.0, 170.0, 0, 0, 1, 0, 1, 0, 2, 2, 2, 0]])
    a, t = copy_matrices(copies)
    shape = np.array([[0, 0, 0], [4, 0, 0], [4, 1, 0], [0, 1, 0]], float)

    class _L:
        positions, normals, faces = shape, np.tile([0.0, 0.0, 1.0], (4, 1)), np.array([[0, 1, 2], [0, 2, 3]])

    world, _n, _f = place(_L, copies)
    assert np.allclose(shape @ a[0].T + t[0], world, atol=1e-5)

def test_a_whole_library_one_file_a_course(tmp_path, capsys):
    """
    `courses` writes one file per course folder, skips what it has already
    written, and ignores a folder that is not a course.
    """
    track = write_track(tmp_path / "Tracks" / "Test")
    library = tmp_path / "laps"
    for name in ("Test Circuit (course_650_150_to_650_150)", "Other Sprint (course_640_140_to_660_160)", "unfinished"):
        folder = library / name / "A" / "car" / "tune" / "untagged"
        folder.mkdir(parents=True)
        write_lap(folder / "lap1.csv")
    out = tmp_path / "all"

    assert main(["courses", "--library", str(library), "--track", str(track), "-o", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["other_sprint.glb", "test_circuit.glb"]

    first = (out / "test_circuit.glb").stat().st_mtime_ns
    capsys.readouterr()
    assert main(["courses", "--library", str(library), "--track", str(track), "-o", str(out)]) == 0
    assert "kept" in capsys.readouterr().out
    assert (out / "test_circuit.glb").stat().st_mtime_ns == first


def test_only_some_courses(tmp_path):
    track = write_track(tmp_path / "Tracks" / "Test")
    library = tmp_path / "laps"
    for name in ("Test Circuit (course_1_1_to_1_1)", "Other Sprint (course_2_2_to_2_2)"):
        folder = library / name
        folder.mkdir(parents=True)
        write_lap(folder / "lap1.csv")
    out = tmp_path / "some"
    assert main(["courses", "--library", str(library), "--track", str(track), "-o", str(out), "--only", "sprint"]) == 0
    assert [p.name for p in out.iterdir()] == ["other_sprint.glb"]


def test_terrain_takes_a_route_with_a_byte_order_mark(tmp_path):
    """Read as `course` reads JSON: a mark in front is not a different file."""
    import json

    track = write_track(tmp_path / "Tracks" / "Test")
    t = np.linspace(0, 2 * np.pi, 50)
    positions = np.c_[650 + 30 * np.cos(t), np.full_like(t, 100.5), 150 + 30 * np.sin(t)]
    route = tmp_path / "route.json"
    document = {
        "bounds": {"min": positions.min(axis=0).tolist(), "max": positions.max(axis=0).tolist()},
        "positions": positions.tolist(),
    }
    route.write_text("﻿" + json.dumps(document), encoding="utf-8")
    out = tmp_path / "piece.glb"

    assert main(["terrain", str(track), "--route", str(route), "-o", str(out), "--margin", "40", "--no-placed"]) == 0
    assert out.exists()


def test_terrain_says_what_a_route_needs(tmp_path):
    track = write_track(tmp_path / "Tracks" / "Test")
    lap = tmp_path / "lap.json"
    lap.write_text('{"positions": [[1, 2, 3], [4, 5, 6]]}', encoding="utf-8")

    with pytest.raises(SystemExit, match='"bounds"'):
        main(["terrain", str(track), "--route", str(lap), "-o", str(tmp_path / "x.glb")])


# ---------------------------------------------------------------------------
# Standalone: a lap and nothing else. The game is found where it is installed,
# the track by which of its tracks covers the driving, the file named after
# the course - no --track, no -o.


def test_a_lap_alone_finds_the_installed_game_and_names_the_file(tmp_path, monkeypatch, capsys):
    import heat3d_ext_forza.forzainstall as forzainstall

    # A Microsoft Store install, the game one folder down in `Content`, and no
    # Steam library: this machine's own installs stay out of the test.
    store = tmp_path / "XboxGames"
    write_track(store / "Some Forza" / "Content" / "media" / "Tracks" / "Test")
    monkeypatch.setattr(forzainstall, "XBOX_DEFAULTS", (str(store),))
    monkeypatch.setattr(forzainstall, "steam_libraries", lambda: [])
    levels = tmp_path / "levels"
    monkeypatch.setenv("HEAT3D_LEVELS", str(levels))
    course = tmp_path / "laps" / "Test Circuit (course_650_150_to_650_150)"
    course.mkdir(parents=True)
    write_lap(course / "lap1.csv")

    assert main(["course", str(course), "--margin", "40"]) == 0
    report = capsys.readouterr().out
    assert "on Test, in Some Forza" in report and "placed on it" in report

    written = levels / "forza" / "courses" / "test_circuit.glb"
    document, _binary = read_back(written)
    names = [mesh.get("name", "") for mesh in document["meshes"]]
    assert any(n.startswith("ground:terrain") for n in names), names
    assert any(n.startswith("structure:barriers") for n in names), names


def test_no_installed_forza_says_so(tmp_path, monkeypatch, capsys):
    import heat3d_ext_forza.forzainstall as forzainstall

    monkeypatch.setattr(forzainstall, "XBOX_DEFAULTS", (str(tmp_path / "none"),))
    monkeypatch.setattr(forzainstall, "steam_libraries", lambda: [])
    lap = write_lap(tmp_path / "lap.csv")

    assert main(["course", str(lap), "-o", str(tmp_path / "x.glb")]) == 2
    assert "no installed Forza track found" in capsys.readouterr().err
    assert not (tmp_path / "x.glb").exists()


@pytest.mark.parametrize("game, tool", [("beamng", "heat3d-beamng-maps"), ("assetto-corsa-rally", "heat3d-acrally-maps")])
def test_another_games_lap_is_sent_to_its_own_tool(tmp_path, capsys, game, tool):
    import json

    lap = tmp_path / "lap.json"
    xs = list(range(0, 100, 5))
    lap.write_text(
        json.dumps({"format": "heat3d-lap", "game": game, "channels": {"x": xs, "y": [0] * len(xs), "z": xs}}),
        encoding="utf-8",
    )
    out = tmp_path / "out" / "x.glb"

    assert main(["course", str(lap), "-o", str(out)]) == 2
    err = capsys.readouterr().err
    assert tool in err and len(err.strip().splitlines()) == 1
    assert not out.parent.exists()


def test_game_level_and_install_are_taken_and_a_named_game_wins(tmp_path, capsys):
    """GameFiles' own command line, passed on unchanged."""
    track = write_track(tmp_path / "Tracks" / "Test")
    lap = write_lap(tmp_path / "lap.csv")

    assert main(["course", str(lap), "--game", "beamng", "-o", str(tmp_path / "x.glb")]) == 2
    assert "heat3d-beamng-maps" in capsys.readouterr().err
    out = tmp_path / "course.glb"
    assert main([
        "course", str(lap), "--game", "forza", "--level", "anything", "--install", str(tmp_path),
        "--track", str(track), "-o", str(out), "--no-placed", "--no-textures",
    ]) == 0
    assert out.exists()
