"""Fixed-width, non-pickled SOP corner data with a legacy JSON reader."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

FIELDS = ("points", "faces", "normal", "uv", "uv2", "materials")


def pivot_addresses(corners):
    """One rigid triangle must address one pivot across all three corners."""
    values = np.asarray(corners)
    if values.ndim != 2 or values.shape[1] != 2 or not len(values) or len(values) % 3:
        raise ValueError("Expected three UV pairs per triangle")
    tri = values.reshape(-1, 3, 2)
    if not np.array_equal(tri[:, 0], tri[:, 1]) or not np.array_equal(tri[:, 0], tri[:, 2]):
        raise ValueError("Triangle corners address different pivots")
    return tri[:, 0]


def verify_pivot_roundtrip(expected, actual):
    """Accept FBX face reordering, but reject interpolation between two pivot texels."""

    def ordered(uv):
        per_face = pivot_addresses(uv)
        return per_face[np.lexsort((per_face[:, 1], per_face[:, 0]))]

    if expected.shape != actual.shape or not np.allclose(
        ordered(expected), ordered(actual), atol=1e-5, rtol=0
    ):
        raise ValueError("Pivot UV readback differs")


def _validate(obj):
    points = obj["points"]
    faces = obj["faces"]
    count = len(faces)
    if not 1 <= count <= 1_000_000 or faces.shape != (count, 3):
        raise ValueError("Invalid face buffer")
    if points.ndim != 2 or points.shape[1] != 3 or not len(points):
        raise ValueError("Invalid point buffer")
    if faces.dtype.kind not in "iu" or faces.min() < 0 or faces.max() >= len(points):
        raise ValueError("Invalid point reference")
    materials = obj["materials"]
    if (
        materials.dtype.kind not in "iu"
        or materials.shape != (count,)
        or materials.min() < 0
        or materials.max() > 31
    ):
        raise ValueError("Invalid material indices")
    for attr, components in (("normal", 3), ("uv", 2), ("uv2", 2)):
        if obj[attr].shape != (count * 3, components):
            raise ValueError(f"Incorrect {attr} corner count")
    for name in ("points", "normal", "uv", "uv2"):
        if obj[name].dtype.kind not in "if" or not np.isfinite(obj[name]).all():
            raise ValueError(f"Invalid {name} buffer")
    if np.any(obj["uv2"] < 0) or np.any(obj["uv2"] > 1):
        raise ValueError("PP2 addresses outside UV bounds")
    pivot_addresses(obj["uv2"])


def _axis(values):
    result = np.ascontiguousarray(values[:, (0, 2, 1)], dtype=np.float32)
    result[:, 1] *= -1
    return result


def _corners(values, dim):
    if values.ndim != 2 or values.shape[1] != 3 or len(values) % 3:
        raise ValueError("Malformed corner attribute")
    return np.ascontiguousarray(
        values.reshape(-1, 3, 3)[:, (0, 2, 1), :dim], dtype=np.float32
    ).reshape(-1, dim)


def write_sop(directory, *, points, faces, normal, uv, uv2, materials):
    """Convert the actual SOP point and vertex streams to Blender's coordinate frame."""
    obj = {
        "points": _axis(points),
        "faces": np.ascontiguousarray(faces[:, (0, 2, 1)]),
        "normal": _axis(_corners(normal, 3)),
        "uv": _corners(uv, 2),
        "uv2": _corners(uv2, 2),
        "materials": np.asarray(materials),
    }
    _validate(obj)
    with (Path(directory) / "cooked.npz").open("xb") as stream:
        np.savez(stream, **obj)


def read_cooked(directory):
    """Accept historical JSON intermediates without changing their slot or corner order."""
    path = Path(directory) / "cooked.npz"
    if path.is_file():
        with np.load(path, allow_pickle=False) as archive:
            if len(archive.files) != len(FIELDS) or set(archive.files) != set(FIELDS):
                raise ValueError("Unexpected SOP fields")
            data = {k: archive[k] for k in FIELDS}
    else:
        info = json.loads((Path(directory) / "cooked.json").read_text(encoding="utf8"))
        data = {name: np.asarray(info[name]) for name in FIELDS}
    _validate(data)
    return data
