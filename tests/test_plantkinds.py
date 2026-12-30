"""
Instanced kinds on their own: textured shapes (one primitive per picture, cut-outs MASK), the estimated
switching distances, and a mirrored copy keeping its pictures. Made-up shapes and pictures only.
"""

from __future__ import annotations

import math

import numpy as np

from heat3d_ext_forza.plantkinds import (
    PIXELS_PER_TRIANGLE,
    REF_FOCAL_PX,
    append_kinds,
    estimated_distances,
    make_kinds,
)
from heat3d_gamefiles.glb import write_glb

from .glb_helpers import read_back


def card(width: float, height: float, n: int):
    """`n` upright quads side by side: 2n triangles, UVs 0..2 across (they tile)."""
    v, f, uv = [], [], []
    for i in range(n):
        x0, x1 = width * i / n, width * (i + 1) / n
        base = len(v)
        v += [[x0, 0, 0], [x1, 0, 0], [x1, height, 0], [x0, height, 0]]
        uv += [[2 * i / n, 0], [2 * (i + 1) / n, 0], [2 * (i + 1) / n, 1], [2 * i / n, 1]]
        f += [[base, base + 1, base + 2], [base, base + 2, base + 3]]
    return np.array(v, np.float32), np.array(f, np.uint32), np.array(uv, np.float32)


def two_level_kind(mirror=False):
    v0, f0, uv0 = card(4.0, 3.0, 50)
    v1, f1, uv1 = card(4.0, 3.0, 5)
    grey = np.full((len(v0), 3), 0.5, np.float32)
    # Level 0: bark (opaque, picture 0) on the first half, leaves (cut-out, picture 1) on the rest;
    # level 1: one face with no picture at all.
    drawn0 = np.where(np.arange(len(f0)) < len(f0) // 2, 0, 1).astype(np.int32)
    drawn1 = np.zeros(len(f1), np.int32)
    drawn1[0] = -1
    shapes = [(v0, f0, grey, uv0, drawn0), (v1, f1, grey[: len(v1)], uv1, drawn1)]
    a = np.eye(3)[None].repeat(2, 0) * 2.0
    if mirror:
        a[1, :, 0] *= -1
    t = np.array([[10.0, 0.0, 5.0], [20.0, 0.0, 5.0]])
    kinds, left = make_kinds("tre_test", a, t, shapes, ["lod0", "lod1"], None)
    assert left == 0
    return kinds


def test_distances_follow_the_pixel_rule():
    (kind,) = two_level_kind()
    d = estimated_distances(kind)
    size = 5.0 * 2.0  # the 4 x 3 card's diagonal, copies at twice their size
    assert d == [round(size * REF_FOCAL_PX / math.sqrt(PIXELS_PER_TRIANGLE * 100), 2)]
    # One shape: nothing to switch.
    kind.shapes = kind.shapes[:1]
    assert estimated_distances(kind) is None


def test_textured_kinds_are_written_one_primitive_per_picture(tmp_path):
    kinds = two_level_kind(mirror=True)
    assert sorted(k.name for k in kinds) == ["tre_test", "tre_test mirrored"]
    for k in kinds:
        k.lod_distances = estimated_distances(k)
        k.lod_source = "estimated"
    bark = np.zeros((8, 8, 3), np.uint8)
    bark[..., 0] = 120
    leaves = np.zeros((8, 8, 4), np.uint8)
    leaves[..., 1] = 200
    leaves[:4, :, 3] = 255
    images = {"keys": ["bark", "leaves#mask"], "images": {"bark": bark, "leaves#mask": leaves}}

    path = tmp_path / "level.glb"
    write_glb(path, np.eye(3, dtype=np.float32), faces=np.array([[0, 1, 2]]))
    stats = append_kinds(path, kinds, images)
    assert stats["kinds"] == 2 and stats["images"] == 2
    doc, _bin = read_back(path)
    # Each picture written once for both kinds, on a repeating sampler.
    assert len(doc["images"]) == 2
    assert {s["wrapS"] for s in doc["samplers"][-1:]} == {10497}
    for node in (n for n in doc["nodes"] if n.get("name", "").startswith("plants:")):
        extras = node["extras"]
        assert extras["lodDistanceSource"] == "estimated" and len(extras["lodDistances"]) == 1
        finest = doc["meshes"][node["mesh"]]["primitives"]
        assert len(finest) == 2  # bark, leaves
        mats = [doc["materials"][p["material"]] for p in finest]
        assert [m.get("alphaMode") for m in mats] == [None, "MASK"]
        assert mats[1]["doubleSided"] is True
        assert all("TEXCOORD_0" in p["attributes"] for p in finest)
        assert sum(doc["accessors"][p["indices"]]["count"] for p in finest) == 100 * 3
        coarse = doc["meshes"][extras["lods"][0]]["primitives"]
        # The coarser shape: bark, and one face in the plain material without UVs.
        assert len(coarse) == 2 and "TEXCOORD_0" not in coarse[1]["attributes"]
        assert "baseColorTexture" not in doc["materials"][coarse[1]["material"]]["pbrMetallicRoughness"]


def test_untextured_shapes_stay_as_before(tmp_path):
    v, f, _uv = card(1.0, 1.0, 2)
    kinds, _ = make_kinds("bsh", np.eye(3)[None], np.zeros((1, 3)), [(v, f, np.ones((len(v), 3)))], ["lod0"], None)
    path = tmp_path / "plain.glb"
    write_glb(path, np.eye(3, dtype=np.float32), faces=np.array([[0, 1, 2]]))
    append_kinds(path, kinds)
    doc, _bin = read_back(path)
    node = next(n for n in doc["nodes"] if n.get("name") == "plants:bsh")
    (prim,) = doc["meshes"][node["mesh"]]["primitives"]
    assert set(prim["attributes"]) == {"POSITION", "NORMAL", "COLOR_0"}
    assert "lodDistances" not in node["extras"]
    assert "images" not in doc
