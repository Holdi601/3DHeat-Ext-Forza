"""
The car scene and the version 2 car file, on cars made here: a body at two
levels of detail, a door modelled about its bone, a wheel placed at each corner.
No game is needed; the shapes are boxes.
"""

from __future__ import annotations

import gzip
import json
import struct
import zipfile
from pathlib import Path

import numpy as np
import pytest

from heat3d_ext_forza.forzacars import (
    MAGIC_V2,
    PIECE_VERTICES,
    car_data,
    read_car_v2,
    read_pack,
    split_pieces,
    write_pack,
)
from heat3d_ext_forza.forzacarscene import (
    Piece,
    car_submeshes,
    carbin_placements,
    material_kind,
    read_scene,
    skeleton,
    stock_models,
)
from heat3d_ext_forza.forzatech import material_order, read_model

from .forza_fixtures import _layout, build_container

# ------------------------------------------------------------------ fixtures


def _record(material: int, bone: int, lods: int, first: int, triangles: int, table: int = 0) -> bytes:
    """A car part's `Mesh` record: the fields the reader takes, then (for `table` > 0) the vertex table cars carry."""
    raw = bytearray(238 + 4 * table)
    struct.pack_into("<HH", raw, 0, 0xFFFF, material)
    struct.pack_into("<HHH", raw, 8, bone, lods, 0xFF00)
    struct.pack_into("<IiII", raw, 34, first * 3, 0, triangles * 3, triangles)
    struct.pack_into("<II", raw, 54, table // 2, table)
    return bytes(raw)


def _material(name: str) -> bytes:
    path = f"Game:\\Media\\cars\\_library\\materials\\{name}.materialbin".encode()
    return b"\x00" * 8 + path + b"\x00" * 8


def car_part(positions, faces, submeshes, materials, *, skel: bytes | None = None) -> bytes:
    """
    A car part as the game stores one: positions as four shorts (the fourth the
    normal's x), normals, one 32-bit index buffer, and per submesh
    (material, bone, lod mask, first triangle, triangles); a depth-only copy of
    the whole buffer follows each level, as the game's shadow casters do.
    """
    scale = (4.0, 4.0, 4.0)
    p = np.asarray(positions, dtype=np.float64)
    shorts = np.zeros((len(p), 4), dtype="<i2")
    shorts[:, :3] = np.round(p / np.asarray(scale) * 32767.0)
    shorts[:, 3] = 0
    attributes = np.zeros((len(p), 4), dtype="<u2")
    attributes[:, 0:2] = np.array([32767, 0], dtype="<i2").view("<u2")
    indices = np.asarray(faces, dtype="<u4").reshape(-1)
    parts = [("MatI", _material(m)) for m in materials]
    for k, (material, bone, lods, first, triangles) in enumerate(submeshes):
        parts.append(("Mesh", _record(material, bone, lods, first, triangles, table=4 if k % 2 else 0)))
    parts.append(("Mesh", _record(0xFFFF, 1, 0x3, 0, len(indices) // 3)))
    parts.append(("IndB", struct.pack("<IIHHI", len(indices), len(indices) * 4, 4, 1, 42) + indices.tobytes()))
    parts.append(("VLay", _layout(["POSITION"], [(0, 0, 0, 13, 0)])))
    parts.append(("VLay", _layout(["POSITION", "NORMAL"], [(0, 0, 0, 13, 0), (1, 0, 1, 37, 0)])))
    parts.append(("VerB", struct.pack("<IIHHI", len(shorts), shorts.nbytes, 8, 1, 13) + shorts.tobytes()))
    parts.append(("VerB", struct.pack("<IIHHI", len(attributes), attributes.nbytes, 8, 2, 37) + attributes.tobytes()))
    if skel is not None:
        parts.append(("Skel", skel))
    # The scale box the positions are encoded in: the last 32 bytes of each material record.
    out = bytearray(build_container(parts))
    return bytes(out)


def _with_box(model: bytes, scale=(4.0, 4.0, 4.0)) -> bytes:
    """Writes the position box into every `Mesh` record's tail, where the reader takes it from."""
    m = read_model("x.modelbin", model)
    raw = bytearray(model)
    for c in m.chunks:
        if c.tag == "Mesh":
            struct.pack_into("<8f", raw, c.offset + c.size - 32, *scale, 0.0, 0.0, 0.0, 0.0, 0.0)
    return bytes(raw)


def _with_ids(model: bytes, slots: list[tuple[str, int]]) -> bytes:
    """
    Gives each `MatI` chunk, in order, the tagged fields the game's carry: its
    slot `Name` and the `Id` a `Mesh` record names it by. The fields go after
    the chunks; each chunk-table record's second word points at its own.
    """
    m = read_model("x.modelbin", model)
    raw = bytearray(model)
    mats = [i for i, c in enumerate(m.chunks) if c.tag == "MatI"]
    for i, (name, number) in zip(mats, slots):
        at = len(raw)
        text = name.encode()
        raw += b"Name"[::-1] + struct.pack("<HH", len(text) << 4, 16)
        raw += b"Id  "[::-1] + struct.pack("<HH", 4 << 4, 8 + len(text))
        raw += text + struct.pack("<I", number)
        struct.pack_into("<I", raw, 20 + 24 * i + 8, at)
    struct.pack_into("<I", raw, 12, len(raw))
    return bytes(raw)


def skel(bones: list[tuple[str, int, list[float]]]) -> bytes:
    """A `Skel` chunk: per bone a name, its parent and a translation from it."""
    out = struct.pack("<H", len(bones))
    for name, parent, (x, y, z) in bones:
        m = np.eye(4)
        m[3, :3] = (x, y, z)
        out += struct.pack("<I", len(name)) + name.encode() + struct.pack("<hhh", parent, 0, -1)
        out += struct.pack("<16f", *m.reshape(-1))
    return out


BONES = [
    ("<root>", -1, [0, 0, 0]),
    ("root", 0, [0, 0, 0]),
    ("boneDoorLF", 1, [-0.9, 0.5, 0.8]),
    ("spindleLF", 1, [-0.8, 0.1, 1.4]),
    ("spindleRF", 1, [0.8, 0.1, 1.4]),
    ("spindleLR", 1, [-0.8, 0.1, -1.3]),
    ("spindleRR", 1, [0.8, 0.1, -1.3]),
]


def box(lo, hi):
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    p = np.array([[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)], dtype=float)
    f = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
                  [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
    return p, f


def carbin(entries: list[tuple[str, np.ndarray, str]]) -> bytes:
    """A car scene: each model path with its matrix and bone, between bytes the reader skips."""
    out = bytearray(b"\x07\x00" + b"\x11" * 30)
    for path, matrix, bone in entries:
        raw = f"game:\\media\\cars\\test_car_01\\{path}".replace("/", "\\").encode()
        out += b"\x15\x00" + struct.pack("<I", len(raw)) + raw + struct.pack("<16f", *matrix.reshape(-1))
        out += b"\x7f\x00" + struct.pack("<I", len(bone)) + bone.encode() + b"\x00" * 24
    return bytes(out)


def make_archive(folder: Path) -> Path:
    path = folder / "TST_Car_01.zip"
    body_p, body_f = box((-0.9, 0.0, -2.2), (0.9, 1.3, 2.2))
    coarse_p, coarse_f = box((-0.85, 0.05, -2.1), (0.85, 1.2, 2.1))
    positions = np.concatenate([body_p, coarse_p])
    faces = np.concatenate([body_f, coarse_f + 8])
    body = car_part(positions, faces, [(0, 1, 0x3, 0, 6), (1, 1, 0x3, 6, 6), (0, 1, 0x4, 12, 12)], ["carpaint", "glass"])
    door_p, door_f = box((-0.05, -0.4, -1.0), (0.05, 0.2, 0.0))
    door = car_part(door_p, door_f, [(0, 2, 0x7, 0, 12)], ["carpaint"])
    wheel_p, wheel_f = box((0.0, -0.14, -0.14), (0.06, 0.14, 0.14))
    # The rim at the finest level; the next has only the spinning-wheel disc, as the game's far levels do.
    wheel = car_part(wheel_p, wheel_f, [(0, 0, 0x3, 0, 6), (1, 0, 0x4, 6, 6)], ["aluminum", "WheelBlur"])
    disc_p, disc_f = box((-0.01, -0.16, -0.16), (0.02, 0.16, 0.16))
    disc = car_part(disc_p, disc_f, [(0, 0, 0x7, 0, 12)], ["brakerotor"])
    proxy_p, proxy_f = box((-0.95, -0.1, -2.25), (0.95, 1.35, 2.25))
    turn = np.diag([-1.0, 1.0, -1.0, 1.0])

    def at(x, y, z, m=None):
        out = np.eye(4) if m is None else m.copy()
        out[3, :3] = (x, y, z)
        return out

    scene = carbin([
        ("scene/exterior/platform/body_a.modelbin", np.eye(4), "<root>"),
        ("scene/exterior/platform/body_b.modelbin", np.eye(4), "<root>"),
        ("scene/exterior/doors/doorlf_a.modelbin", np.eye(4), "<root>"),
        ("scene/_library/scene/wheels/tst_car_01_wheellf.modelbin", at(-0.9, 0.1, 1.4), "spindleLF"),
        ("scene/_library/scene/wheels/tst_car_01_wheellf.modelbin", at(0.9, 0.1, 1.4, turn), "spindleRF"),
        ("scene/_library/scene/wheels/tst_car_01_wheellf.modelbin", at(-0.9, 0.1, -1.3), "spindleLR"),
        ("scene/_library/scene/wheels/tst_car_01_wheellf.modelbin", at(0.9, 0.1, -1.3, turn), "spindleRR"),
        ("scene/_library/scene/brakes/rotors/tst_rotorlf.modelbin", at(-0.8, 0.1, 1.4), "spindleLF"),
    ])
    manifest = """<Manifest>
  <NonUpgradeablePart PartEnum="WheelStyle">
    <Model path="game:\\media\\cars\\tst_car_01\\scene\\_library\\scene\\wheels\\tst_car_01_wheellf.modelbin" LODs="7"/>
  </NonUpgradeablePart>
  <NonUpgradeablePart PartEnum="Brakes">
    <Model path="game:\\media\\cars\\tst_car_01\\scene\\_library\\scene\\brakes\\rotors\\tst_rotorlf.modelbin" LODs="7"/>
  </NonUpgradeablePart>
  <UpgradeablePart PartEnum="CarBody" PartId="5001">
    <Model path="game:\\media\\cars\\tst_car_01\\scene\\exterior\\platform\\body_b.modelbin" LODs="7"/>
  </UpgradeablePart>
  <UpgradeablePart PartEnum="CarBody" PartId="5000">
    <Model path="game:\\media\\cars\\tst_car_01\\scene\\exterior\\platform\\body_a.modelbin" LODs="7"/>
    <Model path="game:\\media\\cars\\tst_car_01\\scene\\exterior\\doors\\doorlf_a.modelbin" LODs="7"/>
  </UpgradeablePart>
  <UpgradeablePart PartEnum="ChassisStiffness" PartId="5000"/>
</Manifest>"""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Manifest.xml", manifest)
        z.writestr("TST_Car_01.carbin", scene)
        z.writestr("Scene/TST_Car_01_skeleton.modelbin", build_container([("Skel", skel(BONES)), ("Modl", b"\x00" * 18)]))
        z.writestr("Scene/Exterior/Platform/body_a.modelbin", _with_box(body))
        z.writestr("Scene/Exterior/Platform/body_b.modelbin", _with_box(body))
        z.writestr("Scene/Exterior/Doors/doorLF_a.modelbin", _with_box(door))
        z.writestr("Scene/_library/Scene/Wheels/TST_Car_01_wheelLF.modelbin", _with_box(wheel))
        z.writestr("Scene/_library/Scene/Brakes/Rotors/TST_rotorLF.modelbin", _with_box(disc))
        from .forza_fixtures import build_textured_model

        z.writestr(
            "Scene/ProxyLOD.modelbin",
            build_textured_model(positions=proxy_p, faces=proxy_f, normals=np.tile([1.0, 0, 0], (8, 1)),
                                 uvs=np.zeros((8, 2)), submeshes=[(0, 0x2, 0, 12)]),
        )
        z.writestr("Scene/animations/Mojo/clip/carclips_4242.clipd", b"")
    return path


# ------------------------------------------------------------------ the scene


def test_the_stock_car_is_the_lowest_part_id_of_each_slot_and_the_fixed_parts():
    text = make_manifest_text()
    assert stock_models(text) == [
        "scene/_library/scene/wheels/w.modelbin",
        "scene/exterior/a_a.modelbin",
        "scene/exterior/b_a.modelbin",
    ]


def make_manifest_text() -> str:
    m = lambda p: f'<Model path="game:\\media\\cars\\x\\scene\\{p}" LODs="127"/>'  # noqa: E731
    return (
        f'<Manifest><NonUpgradeablePart PartEnum="WheelStyle">{m("_library\\scene\\wheels\\w.modelbin")}</NonUpgradeablePart>'
        f'<UpgradeablePart PartEnum="FrontBumper" PartId="12">{m("exterior\\a_b.modelbin")}</UpgradeablePart>'
        f'<UpgradeablePart PartEnum="FrontBumper" PartId="10">{m("exterior\\a_a.modelbin")}</UpgradeablePart>'
        f'<UpgradeablePart PartEnum="RearWing" PartId="10">{m("exterior\\b_a.modelbin")}{m("exterior\\a_a.modelbin")}</UpgradeablePart>'
        '<UpgradeablePart PartEnum="ChassisStiffness" PartId="10"/></Manifest>'
    )


def test_the_scene_places_shared_parts_with_their_matrix_and_bone():
    m = np.eye(4)
    m[3, :3] = (0.5, 0.1, 1.2)
    out = carbin_placements(carbin([("scene/_library/scene/wheels/w.modelbin", m, "spindleRF"), ("scene/exterior/a.modelbin", np.eye(4), "<root>")]))
    assert [p.path for p in out] == ["scene/_library/scene/wheels/w.modelbin", "scene/exterior/a.modelbin"]
    assert out[0].bone == "spindleRF" and out[1].bone == "<root>"
    assert out[0].matrix[3, :3].tolist() == pytest.approx([0.5, 0.1, 1.2])


def test_a_bone_is_placed_by_its_parents():
    model = read_model("s.modelbin", build_container([("Skel", skel([("<root>", -1, [0, 0, 0]), ("a", 0, [1, 0, 0]), ("b", 1, [0, 2, 0])]))]))
    names, world = skeleton(model)
    assert names == ["<root>", "a", "b"]
    assert world[2][3, :3].tolist() == pytest.approx([1, 2, 0])


def test_submeshes_are_read_at_the_car_layout_and_must_tile_the_buffer():
    p, f = box((0, 0, 0), (1, 1, 1))
    model = read_model("m.modelbin", car_part(p, np.concatenate([f, f]), [(0, 1, 0x3, 0, 12), (1, 5, 0x4, 12, 12)], ["a", "b"]))
    subs = car_submeshes(model)
    assert [(s.material, s.bone, s.at_lod(0), s.at_lod(1), s.first, s.triangles) for s in subs] == [
        (0, 1, True, False, 0, 12), (1, 5, False, True, 36, 12),
    ]
    gap = read_model("m.modelbin", car_part(p, np.concatenate([f, f]), [(0, 1, 0x3, 0, 12), (1, 1, 0x4, 13, 11)], ["a", "b"]))
    assert car_submeshes(gap) == []


def test_a_submesh_names_its_material_by_the_material_s_id_not_its_place():
    # As a bumper stores it: the chunks run backfacinggeo, chrome (by slot name)
    # and are numbered 1, 0; the face is chrome and the back is the black hole.
    p, f = box((0, 0, 0), (1, 1, 1))
    plain = car_part(p, np.concatenate([f, f]), [(0, 1, 0x3, 0, 12), (1, 1, 0x3, 12, 12)], ["BlackHole", "chrome"])
    numbered = read_model("m.modelbin", _with_ids(plain, [("backfacinggeo", 1), ("chrome", 0)]))
    assert material_order(numbered) == {1: 0, 0: 1}
    assert [s.material for s in car_submeshes(numbered)] == [1, 0]
    # Without the fields (or with two chunks claiming one id) the number is the place.
    assert [s.material for s in car_submeshes(read_model("m.modelbin", plain))] == [0, 1]
    twice = read_model("m.modelbin", _with_ids(plain, [("a", 0), ("b", 0)]))
    assert material_order(twice) == {} and [s.material for s in car_submeshes(twice)] == [0, 1]


@pytest.mark.parametrize(
    "name, path, kind",
    [
        ("carPaint", "", "paint"),
        ("Glass_Windshield", "", "glass"),
        ("Rubber", "", "tyre"),
        ("wheelpaint", "", "rim"),
        ("emitter_ch1", "", "light"),
        ("detail_ch1", "x\\secondarylights\\taillight.materialbin", "taillight"),
        ("WheelBlur", "", "blur"),
        ("unknown", "", "other"),
        ("paintedmetal", "", "other"),
        ("metal_painted_black", "", "other"),
    ],
)
def test_a_material_is_a_kind_of_surface(name, path, kind):
    assert material_kind(name, path) == kind


def test_the_scene_assembles_the_stock_car(tmp_path: Path):
    scene = read_scene(make_archive(tmp_path))
    assert scene is not None and not scene.skipped
    # body_a, not the upgrade body_b; the door on its bone; the finest level and the coarse one apart.
    lod0 = scene.body[0]
    assert {p.source for p in lod0} == {"body_a.modelbin@root", "doorlf_a.modelbin@boneDoorLF"}
    assert sum(len(p.faces) for p in lod0 if p.source.startswith("body")) == 12
    assert sum(len(p.faces) for p in scene.body[1] if p.source.startswith("body")) == 12
    door = next(p for p in lod0 if p.source.startswith("door"))
    assert door.positions[:, 0].min() == pytest.approx(-0.95, abs=0.01)
    assert door.positions[:, 2].max() == pytest.approx(0.8, abs=0.01)
    kinds = {m["kind"] for m in scene.materials}
    assert {"paint", "glass", "rim", "tyre"} <= kinds
    # Four wheels, the right ones turned out; the front left's disc turns with it.
    fl, fr, rl, rr = scene.wheels
    assert fl.hub[0] < -0.7 and fr.hub[0] > 0.7 and fl.hub[2] > rl.hub[2]
    assert fl.radius > 0.2 and fl.width > 0.1
    assert any(p.source == "tst_rotorlf.modelbin@<root>" or "rotor" in p.source for p in fl.pieces[0])
    assert any(p.source == "tyre" for p in fr.pieces[0])
    # Where the wheel is only its blur disc, the disc is the wheel, drawn as a rim, with its tyre.
    far = [p for p in fl.pieces[1] if p.source != "tyre" and "rotor" not in p.source]
    assert far and all(scene.materials[int(m)]["kind"] == "rim" for p in far for m in p.materials)
    assert any(p.source == "tyre" for p in fl.pieces[1])


# ------------------------------------------------------------------ the file


def test_a_part_too_big_for_16_bit_indices_is_split_with_its_triangles_whole():
    n = 300
    xs, zs = np.meshgrid(np.arange(n), np.arange(n))
    pos = np.c_[xs.reshape(-1) * 0.01, np.zeros(n * n), zs.reshape(-1) * 0.01]
    quads = np.array([[i * n + j, i * n + j + 1, (i + 1) * n + j] for i in range(n - 1) for j in range(n - 1)])
    mats = (np.arange(len(quads)) % 3).astype(np.int32)
    out = split_pieces([Piece(pos, None, quads, mats)])
    assert len(out) >= 2
    assert all(len(p) <= PIECE_VERTICES for p, _, _, _ in out)
    assert sum(len(f) for _, _, f, _ in out) == len(quads)
    # Every triangle keeps its corners: the same points as before, in some piece.
    before = {tuple(sorted(map(tuple, np.round(pos[t], 4)))) for t in quads}
    after = {tuple(sorted(map(tuple, np.round(p[t], 4)))) for p, _, f, _ in out for t in f}
    assert before == after
    for _, _, f, m in out:
        assert (np.diff(m) >= 0).all()


def test_small_pieces_share_one_file_piece():
    a = box((0, 0, 0), (1, 1, 1))
    b = box((2, 0, 0), (3, 1, 1))
    out = split_pieces([Piece(a[0], None, a[1], np.ones(12, np.int32)), Piece(b[0], None, b[1], np.zeros(12, np.int32))])
    assert len(out) == 1
    pos, nor, faces, mats = out[0]
    assert len(pos) == 16 and faces.max() == 15 and mats.tolist() == [0] * 12 + [1] * 12
    assert np.allclose(np.linalg.norm(nor, axis=1), 1)


def test_the_version_2_file_round_trips(tmp_path: Path):
    car = read_car_v2(make_archive(tmp_path))
    assert car is not None and car.ordinals == [4242]
    car.materials.insert(0, {"_key": "x", "name": "unused", "kind": "trim", "colour": [0.0, 0.0, 0.0]})
    for parts in car.lods:
        for *_, pieces in parts:
            for piece in pieces:
                piece.materials += 1
    out = tmp_path / "cars.h3dcars"
    size = write_pack(iter([car, car]), out, source="test")
    raw = out.read_bytes()
    assert size == len(raw) and raw[:8] == MAGIC_V2
    (length,) = struct.unpack_from("<I", raw, 8)
    assert (12 + length + (-(12 + length) % 4)) % 4 == 0
    header, data = read_pack(out)
    assert (header["format"], header["version"], header["source"]) == ("heat3d-cars", 2, "test")
    first, second = header["cars"]
    assert first["dataAt"] == 12 + length + (-(12 + length) % 4)
    assert second["dataAt"] == first["dataAt"] + first["dataBytes"]
    assert first["key"] == "TST_Car_01" and len(first["wheels"]) == 4
    assert [len(l["parts"]) for l in first["lods"]][:2] == [5, 5]
    roles = [(p["role"], p.get("wheel")) for p in first["lods"][0]["parts"]]
    assert roles == [("body", None), ("wheel", 0), ("wheel", 1), ("wheel", 2), ("wheel", 3)]
    buf = car_data(data, first)
    for lod in first["lods"]:
        for part in lod["parts"]:
            for piece in part["pieces"]:
                assert piece["vertexAt"] % 2 == 0 and piece["faceAt"] % 2 == 0
                assert sum(c for _, c in piece["groups"]) == piece["faces"]
                faces = np.frombuffer(buf, "<u2", piece["faces"] * 3, piece["faceAt"])
                assert faces.max() < piece["vertices"]
                normals = np.frombuffer(buf, "i1", piece["vertices"] * 3, piece["normalAt"]).reshape(-1, 3)
                assert (np.abs(normals).max(axis=1) > 0).all()
    body = first["lods"][0]["parts"][0]["pieces"][0]
    pos = np.frombuffer(buf, "<i2", body["vertices"] * 3, body["vertexAt"]).reshape(-1, 3) / 1000
    assert pos[:, 2].max() == pytest.approx(2.2, abs=0.002)
    assert first["materials"][body["groups"][0][0]]["kind"] in ("paint", "glass")
    used = {g[0] for lod in first["lods"] for part in lod["parts"] for piece in part["pieces"] for g in piece["groups"]}
    assert used == set(range(len(first["materials"])))  # every material listed is one some face uses
    assert "unused" not in [m["name"] for m in first["materials"]]
    assert json.loads(json.dumps(header)) == header
    assert gzip.decompress(raw[first["dataAt"] : first["dataAt"] + first["dataBytes"]]) == buf
    assert first["wheelSize"] == "estimate"


def test_tyres_measured_from_laps_size_the_wheels_and_say_so(tmp_path: Path):
    from heat3d_ext_forza.forzatyres import lap_files

    from .test_forzatyres import make_lap

    archive = make_archive(tmp_path)
    estimated = read_car_v2(archive)
    library = tmp_path / "laps"
    make_lap(library / "Course" / "A" / "Test Car '01 (car4242)" / "t" / "untagged" / "lap.json.tele.gz", 4242, 0.345, 0.36)
    car = read_car_v2(archive, lap_files(library))
    assert car.wheel_size == "telemetry" and estimated.wheel_size == "estimate"
    assert [w[3] for w in car.wheels] == pytest.approx([0.345, 0.345, 0.36, 0.36])
    # The hubs stay where the car has them, so the car stands as high as its tyres make it.
    assert np.array([w[:3] for w in car.wheels]) == pytest.approx(np.array([w[:3] for w in estimated.wheels]), abs=0.03)
    assert car.ground == pytest.approx(sum(w[1] - w[3] for w in car.wheels) / 4)
    tyre = next(p for p in next(pc for name, *_, pc in car.lods[0] if name == "wheelFL") if p.source == "tyre")
    hub = np.array(car.wheels[0][:3])
    assert np.linalg.norm((tyre.positions - hub)[:, 1:], axis=1).max() == pytest.approx(0.345, abs=0.01)
    # Laps of another car measure nothing.
    other = tmp_path / "other"
    make_lap(other / "Other (car7)" / "lap.json.tele.gz", 7, 0.3, 0.3)
    assert read_car_v2(archive, lap_files(other)).wheel_size == "estimate"
