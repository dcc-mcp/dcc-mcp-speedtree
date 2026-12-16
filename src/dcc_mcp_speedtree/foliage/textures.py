"""Unreal Pivot Painter 2 position/packed-parent and axis/extent textures."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import OpenEXR
from PIL import Image


def pack_data(palette, folder):
    w, h = palette["width"], palette["height"]
    rows = palette["rows"]
    if not rows or not 1 <= w <= 256 or not 1 <= h <= 256 or len(rows) > min(w * h, 30000):
        raise ValueError("Invalid palette bounds")
    # UE's MaxScript encodes an integer parent in the half-float bit pattern
    # with a 1024 bias. Never cast the parent index to a float numerically.
    pos = np.zeros((w * h, 4), np.float16)
    pos[:, 3] = np.float16(2**-14)
    axis = np.zeros((w * h, 4), np.uint8)
    for index, row in enumerate(rows):
        parent = row["parent"]
        if (
            row["id"] != index
            or not 0 <= parent <= index
            or (parent == index and index)
            or row["depth"] != (rows[parent]["depth"] + 1 if index else 0)
            or row["depth"] > 3
        ):
            raise ValueError("Bad parent row or unsupported layer")
        center = np.asarray(row["pivot"], float)
        direction = np.asarray(row["axis"], float)
        if (
            center.shape != (3,)
            or not np.isfinite(center).all()
            or np.abs(center).max() > 65000
            or direction.shape != (3,)
            or not np.isclose(np.linalg.norm(direction), 1, atol=1.0e-4)
            or not 0 < row["length"] <= 65000
        ):
            raise ValueError("Invalid pivot position or direction")
        # The FBX is authored in right-handed Z-up. UE mirrors Y at import.
        pos[index, :3] = center * [1, -1, 1]
        pos.view(np.uint16)[index, 3] = 1024 + parent
        axis[index, :3] = np.rint(np.clip(direction * [1, -1, 1] * 0.5 + 0.5, 0.0, 1.0) * 255)
        axis[index, 3] = max(1, min(255, int(np.rint(np.ceil(row["length"] / 8) * 255 / 256))))
    folder = Path(folder)
    pivot = folder / "PP_PivotPos_ParentIndexInt.exr"
    extent = folder / "PP_XVector_XExtent.tga"
    if pivot.exists() or extent.exists():
        raise FileExistsError("Existing pivot data")
    shaped = pos.reshape(h, w, 4)
    channels = {c: np.ascontiguousarray(shaped[:, :, i]) for i, c in enumerate("RGBA")}
    OpenEXR.File({"compression": OpenEXR.ZIP_COMPRESSION}, channels).write(str(pivot))
    Image.fromarray(axis.reshape(h, w, 4)).save(extent)
    with OpenEXR.File(str(pivot), separate_channels=True) as opened:
        unpacked = np.stack([opened.channels()[key].pixels for key in "RGBA"], axis=-1)
    with Image.open(extent) as opened:
        decoded = np.array(opened)
    if not np.array_equal(unpacked.view(np.uint16), shaped.view(np.uint16)) or not np.array_equal(
        decoded.reshape(-1, 4), axis
    ):
        raise ValueError("Texture round trip changed the packed channels")
    restored = unpacked.reshape(-1, 4).view(np.uint16)[: len(rows), 3].astype(int) - 1024
    if restored.tolist() != [row["parent"] for row in rows]:
        raise ValueError("Half-float parent round trip failed")
    return {
        "verified_parents": len(rows),
        "size": [w, h],
        "layers": max(r["depth"] for r in rows) + 1,
        "extent_saturated": sum(r["length"] > 2048 for r in rows),
        "max_pivot_error_cm": float(
            np.max(
                np.abs(
                    pos[: len(rows), :3].astype(float)
                    - np.array([r["pivot"] for r in rows]) * [1, -1, 1]
                )
            )
        ),
    }


def pack_folder(folder):
    return pack_data(json.loads((Path(folder) / "palette.json").read_text(encoding="utf8")), folder)
