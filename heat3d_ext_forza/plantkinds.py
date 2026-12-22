"""
Trees and bushes as instanced kinds: each model once, in every level of detail it has, and every copy of it as one
instance (glTF `EXT_mesh_gpu_instancing`), so the 3DHeat viewer draws each tree in the shape its distance asks for -
the model's finest level close up ("Level detail: Full" draws it everywhere), its coarser levels farther out.

A kind is a node `plants:<model>`: its mesh the finest level, `extras.lods` the coarser ones. The game's switching
distances are not read, so there is no `extras.lodDistances`: the viewer picks a level by the pixels a tree covers.

Shapes are plain, as the viewer draws its plants: POSITION, NORMAL and COLOR_0 (each corner in the colour of its
face's texture: the mean of the texture's drawn pixels, sRGB), no images. A copy stands where `place` puts it: the
model's x, y and z along the copy's first axis, second axis and their cross product, each scaled first, then moved to
its origin - the instance A = [ax sx, ay sy, az sz], t = origin. A copy with a negative size (a mirror) goes to a kind
of its own whose shapes are mirrored along x (G = diag(-1, 1, 1)), placed by A G. Each copy's exact rows are written as
`_ROW0`.. `_ROW2` where a rotation and a size along the model's axes do not say it exactly.

`append_kinds` adds the kinds to a `.glb` already written (by 3DHeat GameFiles' writer): their meshes, a plain
material and the instanced nodes go after what is there.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

G = np.array([-1.0, 1.0, 1.0])


@dataclass
class Kind:
    """One model's placements of one handedness."""

    name: str
    shapes: list  # [(verts float32 (k, 3), faces uint32 (m, 3), colours float32 (k, 3) sRGB)], finest first
    labels: list  # "lod0", "lod1", ...
    lod_distances: list | None  # the distance up to which each shape but the last is drawn
    translation: np.ndarray  # (n, 3) float32
    rotation: np.ndarray  # (n, 4) float32 quaternions x y z w
    scale: np.ndarray  # (n, 3) float32
    rows: np.ndarray | None  # (n, 3, 4) float32 exact affine rows, or None when TRS says every placement exactly
    height: float  # the tallest placement's top above its foot

    @property
    def count(self) -> int:
        return len(self.translation)

    @property
    def triangles(self) -> list[int]:
        return [int(len(s[1])) for s in self.shapes]


def quaternions(r: np.ndarray) -> np.ndarray:
    """Rotation matrices (n, 3, 3), column vectors, as unit quaternions x y z w (Shepperd's method)."""
    r = np.asarray(r, np.float64)
    q = np.zeros((len(r), 4))
    tr = r[:, 0, 0] + r[:, 1, 1] + r[:, 2, 2]
    case = np.stack([tr, r[:, 0, 0], r[:, 1, 1], r[:, 2, 2]], 1).argmax(1)
    for c in range(4):
        s = case == c
        if not s.any():
            continue
        x = r[s]
        if c == 0:
            k = np.sqrt(np.maximum(tr[s] + 1.0, 1e-12)) * 2
            q[s] = np.stack([(x[:, 2, 1] - x[:, 1, 2]) / k, (x[:, 0, 2] - x[:, 2, 0]) / k,
                             (x[:, 1, 0] - x[:, 0, 1]) / k, 0.25 * k], 1)
        elif c == 1:
            k = np.sqrt(np.maximum(1.0 + x[:, 0, 0] - x[:, 1, 1] - x[:, 2, 2], 1e-12)) * 2
            q[s] = np.stack([0.25 * k, (x[:, 0, 1] + x[:, 1, 0]) / k, (x[:, 0, 2] + x[:, 2, 0]) / k,
                             (x[:, 2, 1] - x[:, 1, 2]) / k], 1)
        elif c == 2:
            k = np.sqrt(np.maximum(1.0 + x[:, 1, 1] - x[:, 0, 0] - x[:, 2, 2], 1e-12)) * 2
            q[s] = np.stack([(x[:, 0, 1] + x[:, 1, 0]) / k, 0.25 * k, (x[:, 1, 2] + x[:, 2, 1]) / k,
                             (x[:, 0, 2] - x[:, 2, 0]) / k], 1)
        else:
            k = np.sqrt(np.maximum(1.0 + x[:, 2, 2] - x[:, 0, 0] - x[:, 1, 1], 1e-12)) * 2
            q[s] = np.stack([(x[:, 0, 2] + x[:, 2, 0]) / k, (x[:, 1, 2] + x[:, 2, 1]) / k, 0.25 * k,
                             (x[:, 1, 0] - x[:, 0, 1]) / k], 1)
    return q / np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-12)


def nearest_trs(a: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each A (n, 3, 3, det > 0): the nearest rotation (quaternion, its polar factor), the size along the model's
    axes, and whether rotation times size gives A exactly (to 1e-4 of its size)."""
    u, _s, vt = np.linalg.svd(a)
    r = u @ vt
    bad = np.linalg.det(r) < 0
    if bad.any():
        u[bad, :, -1] *= -1
        r = u @ vt
    s = np.einsum("nji,nji->ni", r, a)  # diag(R^T A)
    s = np.where(np.abs(s) > 1e-9, s, 1e-9)
    err = np.abs(r * s[:, None, :] - a).max((1, 2))
    exact = err <= 1e-4 * np.maximum(np.abs(a).max((1, 2)), 1e-9)
    return quaternions(r), s, exact


def make_kinds(name: str, a: np.ndarray, t: np.ndarray, shapes: list, labels: list,
               lod_distances: list | None) -> tuple[list[Kind], int]:
    """The kinds of one model: `a` (n, 3, 3) each placement's matrix (column vectors, size included), `t` (n, 3)
    where it stands, `shapes` [(verts, faces, sRGB colours)] in the model's frame, finest first. Returns the kinds
    (one per handedness) and how many placements were left out (not finite, flat)."""
    a = np.asarray(a, np.float64).reshape(-1, 3, 3)
    t = np.asarray(t, np.float64).reshape(-1, 3)
    with np.errstate(invalid="ignore", over="ignore"):
        det = np.linalg.det(a) if len(a) else np.zeros(0)
        ok = np.isfinite(a).all((1, 2)) & np.isfinite(t).all(1) & np.isfinite(det)
        if len(a):
            ok &= np.abs(det) > 1e-12 * np.maximum(np.abs(a).max((1, 2)) ** 3, 1e-30)
    mirrored = det < 0
    out: list[Kind] = []
    for flip in (False, True):
        sel = ok & (mirrored == flip)
        if not sel.any():
            continue
        aa = a[sel] * G[None, None, :] if flip else a[sel]
        q, s, exact = nearest_trs(aa)
        ks = []
        for v, f, c in shapes:
            sv = np.asarray(v, np.float64)
            sf = np.asarray(f, np.int64)
            if flip:
                sv, sf = sv * G, sf[:, [0, 2, 1]]
            ks.append((sv.astype(np.float32), sf.astype(np.uint32), np.asarray(c, np.float32)))
        tt = t[sel]
        rows = None if exact.all() else np.concatenate([aa, tt[:, :, None]], 2).astype(np.float32)
        top = float(np.max(ks[0][0].astype(np.float64) @ aa[:, 1, :].T)) if len(ks[0][0]) else 0.0
        out.append(Kind(name + (" mirrored" if flip else ""), ks, list(labels),
                        list(lod_distances) if lod_distances else None, tt.astype(np.float32),
                        q.astype(np.float32), s.astype(np.float32), rows, max(top, 0.0)))
    return out, int((~ok).sum())


def copy_matrices(instances: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Placement records (n, 13: origin, first axis, second axis, sizes, variant) as instance matrices A (n, 3, 3,
    column vectors) and origins (n, 3), as `place` puts a model."""
    inst = np.asarray(instances, np.float64)
    ax, ay = inst[:, 3:6], inst[:, 6:9]
    az = np.cross(ax, ay)
    s = inst[:, 9:12]
    s = np.where(np.abs(s) < 1e-6, 1.0, s)
    a = np.stack([ax * s[:, 0:1], ay * s[:, 1:2], az * s[:, 2:3]], axis=2)
    return a, inst[:, 0:3]


def _normals(v: np.ndarray, f: np.ndarray) -> np.ndarray:
    v = np.asarray(v, np.float64)
    f = np.asarray(f, np.int64)
    n = np.zeros_like(v)
    if len(f):
        fn = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
        for k in range(3):
            np.add.at(n, f[:, k], fn)
    length = np.linalg.norm(n, axis=1, keepdims=True)
    return np.where(length > 1e-12, n / np.maximum(length, 1e-12), np.array([0.0, 1.0, 0.0])).astype(np.float32)


def append_kinds(path: str | Path, kinds: list) -> dict:
    """Adds `kinds` to the `.glb` at `path` (rewritten in place); returns counts."""
    path = Path(path)
    data = path.read_bytes()
    (json_len,) = struct.unpack_from("<I", data, 12)
    doc = json.loads(data[20 : 20 + json_len])
    rest = 20 + json_len
    blob = bytearray()
    if rest + 8 <= len(data):
        (bin_len,) = struct.unpack_from("<I", data, rest)
        blob = bytearray(data[rest + 8 : rest + 8 + bin_len])
    views = doc.setdefault("bufferViews", [])
    accessors = doc.setdefault("accessors", [])
    meshes = doc.setdefault("meshes", [])
    nodes = doc.setdefault("nodes", [])
    materials = doc.setdefault("materials", [])
    scene = doc.setdefault("scenes", [{"nodes": []}])[doc.get("scene", 0)]
    stats = {"kinds": 0, "copies": 0, "shapeTriangles": 0}

    def view(raw: bytes, target: int | None) -> int:
        blob.extend(b"\0" * (-len(blob) % 4))
        v = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(raw)}
        if target:
            v["target"] = target
        blob.extend(raw)
        views.append(v)
        return len(views) - 1

    def accessor(arr: np.ndarray, kind: str, comp: int, target: int | None, bounds=False, normalized=False) -> int:
        arr = np.ascontiguousarray(arr)
        a = {"bufferView": view(arr.tobytes(), target), "componentType": comp, "count": len(arr), "type": kind}
        if bounds:
            a["min"], a["max"] = arr.min(axis=0).tolist(), arr.max(axis=0).tolist()
        if normalized:
            a["normalized"] = True
        accessors.append(a)
        return len(accessors) - 1

    plain = None
    for k in kinds:
        if not k.count or not k.shapes or not len(k.shapes[0][1]):
            continue
        if plain is None:
            materials.append({"name": "instanced", "pbrMetallicRoughness": {
                "baseColorFactor": [1.0, 1.0, 1.0, 1.0], "metallicFactor": 0.0, "roughnessFactor": 1.0}})
            plain = len(materials) - 1
        label = f"plants:{k.name}"
        ids = []
        for i, (v, f, c) in enumerate(k.shapes):
            v = np.ascontiguousarray(v, np.float32)
            c8 = np.clip(np.asarray(c, np.float32)[:, :3] * 255 + 0.5, 0, 255).astype(np.uint8)
            c8 = np.concatenate([c8, np.full((len(c8), 1), 255, np.uint8)], axis=1)
            attrs = {"POSITION": accessor(v, "VEC3", 5126, 34962, bounds=True),
                     "NORMAL": accessor(_normals(v, f), "VEC3", 5126, 34962),
                     "COLOR_0": accessor(c8, "VEC4", 5121, 34962, normalized=True)}
            idx = accessor(np.ascontiguousarray(f, np.uint32).ravel(), "SCALAR", 5125, 34963)
            meshes.append({"name": label if i == 0 else f"{label} {k.labels[i]}",
                           "primitives": [{"attributes": attrs, "indices": idx, "material": plain}]})
            ids.append(len(meshes) - 1)

        def inst(d, kind, bounds=False):
            return accessor(np.ascontiguousarray(d, np.float32), kind, 5126, None, bounds=bounds)

        attrs = {"TRANSLATION": inst(k.translation, "VEC3", True), "ROTATION": inst(k.rotation, "VEC4"),
                 "SCALE": inst(k.scale, "VEC3")}
        if k.rows is not None:
            for r in range(3):
                attrs[f"_ROW{r}"] = inst(np.asarray(k.rows)[:, r, :], "VEC4")
        extras = {"kind": k.name, "family": "trees", "lods": ids[1:], "levels": list(k.labels),
                  "triangles": k.triangles, "count": int(k.count), "height": round(float(k.height), 3)}
        if k.lod_distances:
            extras["lodDistances"] = [float(d) for d in k.lod_distances]
        nodes.append({"name": label, "mesh": ids[0], "extensions": {"EXT_mesh_gpu_instancing": {"attributes": attrs}},
                      "extras": extras})
        scene.setdefault("nodes", []).append(len(nodes) - 1)
        stats["kinds"] += 1
        stats["copies"] += int(k.count)
        stats["shapeTriangles"] += k.triangles[0]
    if not stats["kinds"]:
        return stats
    used = doc.setdefault("extensionsUsed", [])
    if "EXT_mesh_gpu_instancing" not in used:
        used.append("EXT_mesh_gpu_instancing")
    doc["buffers"] = [{"byteLength": len(blob)}]
    blob.extend(b"\0" * (-len(blob) % 4))
    text = json.dumps(doc, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    out = bytearray(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(text) + 8 + len(blob)))
    out += struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", len(blob), 0x004E4942) + blob
    tmp = path.with_suffix(".glb.part")
    tmp.write_bytes(bytes(out))
    tmp.replace(path)
    return stats
