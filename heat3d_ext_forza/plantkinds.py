"""
Trees and bushes as instanced kinds: each model once, in every level of detail it has, and every copy of it as one
instance (glTF `EXT_mesh_gpu_instancing`), so the 3DHeat viewer draws each tree in the shape its distance asks for -
the model's finest level close up ("Level detail: Full" draws it everywhere), its coarser levels farther out.

A kind is a node `plants:<model>`: its mesh the finest level, `extras.lods` the coarser ones, `extras.lodDistances`
how far each level but the last is drawn. The game keeps no switching distances in its files: a model holds only
which levels it has (the `Modl` chunk: count, first and last level, a level mask), a placement file only where the
copies stand, and the renderer's own settings ship in archives this tool does not read. So the distances are
estimated by the rule the other one-level games' kinds use (`estimated_distances`): a level is drawn until its
triangles cover 8 square pixels each on the viewer's reference view (1080 pixels high, 60 degrees), and
`extras.lodDistanceSource` says "estimated".

Each shape is one primitive per texture it is drawn in: POSITION, NORMAL, TEXCOORD_0 and COLOR_0 (each corner in
the colour of its face's texture: the mean of the texture's drawn pixels, sRGB, what the viewer shows where it does
not draw the image), the texture's material (cut-out surfaces - leaves, fronds - MASK and double sided, their image
with its alpha), on a repeating sampler (bark and fronds tile). Faces without a readable texture are one more
primitive in the plain material. A copy stands where `place` puts it: the
model's x, y and z along the copy's first axis, second axis and their cross product, each scaled first, then moved to
its origin - the instance A = [ax sx, ay sy, az sz], t = origin. A copy with a negative size (a mirror) goes to a kind
of its own whose shapes are mirrored along x (G = diag(-1, 1, 1)), placed by A G. Each copy's exact rows are written as
`_ROW0`.. `_ROW2` where a rotation and a size along the model's axes do not say it exactly.

`append_kinds` adds the kinds to a `.glb` already written (by 3DHeat GameFiles' writer): their meshes, images,
materials and the instanced nodes go after what is there.
"""

from __future__ import annotations

import io
import json
import math
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

G = np.array([-1.0, 1.0, 1.0])

#: The viewer's reference view for `lodDistances` (plants.ts LOD_REF_FOCAL_PX): 1080 pixels, 60 degrees high.
REF_FOCAL_PX = 540.0 / math.tan(math.pi / 6)
#: A level is drawn until its triangles would cover this many square pixels each on the reference view.
PIXELS_PER_TRIANGLE = 8.0
#: glTF: a repeating sampler, JPEG quality of the opaque images.
_REPEAT = 10497
_LINEAR, _LINEAR_MIPMAP = 9729, 9987
JPEG_QUALITY = 90


@dataclass
class Kind:
    """One model's placements of one handedness."""

    name: str
    #: [(verts float32 (k, 3), faces uint32 (m, 3), colours float32 (k, 3) sRGB[, uvs float32 (k, 2) or None,
    #: image per face int32 (m,) - an index into append_kinds' keys, -1 none - or None])], finest first
    shapes: list
    labels: list  # "lod0", "lod1", ...
    lod_distances: list | None  # the distance up to which each shape but the last is drawn
    translation: np.ndarray  # (n, 3) float32
    rotation: np.ndarray  # (n, 4) float32 quaternions x y z w
    scale: np.ndarray  # (n, 3) float32
    rows: np.ndarray | None  # (n, 3, 4) float32 exact affine rows, or None when TRS says every placement exactly
    height: float  # the tallest placement's top above its foot
    #: Where `lod_distances` come from: "estimated" (the pixel rule), or None.
    lod_source: str | None = None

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
        for v, f, c, *rest in shapes:
            sv = np.asarray(v, np.float64)
            sf = np.asarray(f, np.int64)
            if flip:
                sv, sf = sv * G, sf[:, [0, 2, 1]]
            ks.append((sv.astype(np.float32), sf.astype(np.uint32), np.asarray(c, np.float32), *rest))
        tt = t[sel]
        rows = None if exact.all() else np.concatenate([aa, tt[:, :, None]], 2).astype(np.float32)
        top = float(np.max(ks[0][0].astype(np.float64) @ aa[:, 1, :].T)) if len(ks[0][0]) else 0.0
        out.append(Kind(name + (" mirrored" if flip else ""), ks, list(labels),
                        list(lod_distances) if lod_distances else None, tt.astype(np.float32),
                        q.astype(np.float32), s.astype(np.float32), rows, max(top, 0.0)))
    return out, int((~ok).sum())


def estimated_distances(kind: Kind) -> list[float] | None:
    """How far each shape of `kind` but the last is drawn: until its triangles cover `PIXELS_PER_TRIANGLE` square
    pixels each on the reference view, d = size * REF_FOCAL_PX / sqrt(PIXELS_PER_TRIANGLE * triangles), with size
    the finest shape's box diagonal at the copies' median size. Never shorter than the distance before it (a level
    with more triangles than the one before it - a mirrored card set - keeps its turn). None for one shape."""
    if len(kind.shapes) < 2 or not len(kind.shapes[0][0]):
        return None
    v = np.asarray(kind.shapes[0][0], np.float64)
    diagonal = float(np.linalg.norm(v.max(axis=0) - v.min(axis=0)))
    grow = float(np.median(np.abs(kind.scale).max(axis=1))) if len(kind.scale) else 1.0
    size = diagonal * (grow if grow > 0 else 1.0)
    if size <= 0:
        return None
    out: list[float] = []
    for tris in kind.triangles[:-1]:
        d = size * REF_FOCAL_PX / math.sqrt(PIXELS_PER_TRIANGLE * max(tris, 1))
        if out:
            d = max(d, out[-1] * 1.25)
        out.append(round(d, 2))
    return out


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


def _encode(image: np.ndarray) -> tuple[bytes, str]:
    """RGBA (a cut-out's alpha must stay sharp) as PNG, RGB as JPEG."""
    from PIL import Image

    out = io.BytesIO()
    image = np.ascontiguousarray(image, dtype=np.uint8)
    if image.ndim == 3 and image.shape[2] == 4:
        Image.fromarray(image, "RGBA").save(out, format="PNG")
        return out.getvalue(), "image/png"
    Image.fromarray(image[:, :, :3]).save(out, format="JPEG", quality=JPEG_QUALITY, subsampling=0)
    return out.getvalue(), "image/jpeg"


def append_kinds(path: str | Path, kinds: list, images: dict | None = None) -> dict:
    """Adds `kinds` to the `.glb` at `path` (rewritten in place); returns counts. `images` is
    {"keys": [key, ...], "images": {key: (h, w, 3 or 4) uint8}}: a shape's image per face indexes `keys`, a
    four-channel image is a cut-out (MASK, double sided)."""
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
    stats = {"kinds": 0, "copies": 0, "shapeTriangles": 0, "images": 0, "texturedTriangles": 0}
    keys = list((images or {}).get("keys") or [])
    pictures = (images or {}).get("images") or {}
    gltf_images = doc.setdefault("images", [])
    gltf_textures = doc.setdefault("textures", [])
    samplers = doc.setdefault("samplers", [])
    material_of: dict[int, int] = {}
    repeat_sampler = None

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

    def textured(index: int) -> int | None:
        """The material drawing image `index` of `keys` (written once), or None if there is none."""
        nonlocal repeat_sampler
        if index in material_of:
            return material_of[index]
        if not 0 <= index < len(keys) or keys[index] not in pictures:
            return None
        image = np.asarray(pictures[keys[index]])
        if repeat_sampler is None:
            samplers.append({"magFilter": _LINEAR, "minFilter": _LINEAR_MIPMAP, "wrapS": _REPEAT, "wrapT": _REPEAT})
            repeat_sampler = len(samplers) - 1
        raw, mime = _encode(image)
        gltf_images.append({"bufferView": view(raw, None), "mimeType": mime})
        gltf_textures.append({"source": len(gltf_images) - 1, "sampler": repeat_sampler})
        material = {"name": f"instanced {keys[index]}", "pbrMetallicRoughness": {
            "baseColorTexture": {"index": len(gltf_textures) - 1}, "metallicFactor": 0.0, "roughnessFactor": 1.0}}
        if image.ndim == 3 and image.shape[2] == 4:
            material.update(alphaMode="MASK", alphaCutoff=0.5, doubleSided=True)
        materials.append(material)
        material_of[index] = len(materials) - 1
        stats["images"] += 1
        return material_of[index]

    plain = None
    for k in kinds:
        if not k.count or not k.shapes or not len(k.shapes[0][1]):
            continue
        label = f"plants:{k.name}"
        ids = []
        for i, (v, f, c, *rest) in enumerate(k.shapes):
            v = np.asarray(v, np.float32)
            f = np.asarray(f, np.int64)
            uv = rest[0] if rest else None
            drawn = rest[1] if len(rest) > 1 and rest[1] is not None else np.full(len(f), -1, np.int32)
            normals = _normals(v, f)
            c8 = np.clip(np.asarray(c, np.float32)[:, :3] * 255 + 0.5, 0, 255).astype(np.uint8)
            c8 = np.concatenate([c8, np.full((len(c8), 1), 255, np.uint8)], axis=1)
            by_image = {d: textured(d) if uv is not None and d >= 0 else None for d in np.unique(drawn).tolist()}
            groups: dict[int | None, list] = {}
            for d, m in by_image.items():
                groups.setdefault(m, []).append(d)
            prims = []
            # Textured runs first, then what is drawn plain.
            for m in sorted(groups, key=lambda m: (m is None, m if m is not None else 0)):
                pick = np.isin(drawn, groups[m])
                faces = f[pick]
                used, inverse = np.unique(faces, return_inverse=True)
                attrs = {"POSITION": accessor(np.ascontiguousarray(v[used]), "VEC3", 5126, 34962, bounds=True),
                         "NORMAL": accessor(np.ascontiguousarray(normals[used]), "VEC3", 5126, 34962),
                         "COLOR_0": accessor(np.ascontiguousarray(c8[used]), "VEC4", 5121, 34962, normalized=True)}
                if m is None:
                    if plain is None:
                        materials.append({"name": "instanced", "pbrMetallicRoughness": {
                            "baseColorFactor": [1.0, 1.0, 1.0, 1.0], "metallicFactor": 0.0, "roughnessFactor": 1.0}})
                        plain = len(materials) - 1
                    material = plain
                else:
                    attrs["TEXCOORD_0"] = accessor(np.ascontiguousarray(np.asarray(uv, np.float32)[used]), "VEC2",
                                                   5126, 34962)
                    material = m
                    stats["texturedTriangles"] += int(pick.sum()) if i == 0 else 0
                idx = accessor(inverse.reshape(-1).astype(np.uint32), "SCALAR", 5125, 34963)
                prims.append({"attributes": attrs, "indices": idx, "material": material})
            meshes.append({"name": label if i == 0 else f"{label} {k.labels[i]}", "primitives": prims})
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
            if k.lod_source:
                extras["lodDistanceSource"] = k.lod_source
        nodes.append({"name": label, "mesh": ids[0], "extensions": {"EXT_mesh_gpu_instancing": {"attributes": attrs}},
                      "extras": extras})
        scene.setdefault("nodes", []).append(len(nodes) - 1)
        stats["kinds"] += 1
        stats["copies"] += int(k.count)
        stats["shapeTriangles"] += k.triangles[0]
    if not stats["kinds"]:
        return stats
    for name in ("images", "textures", "samplers"):
        if not doc[name]:
            del doc[name]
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
