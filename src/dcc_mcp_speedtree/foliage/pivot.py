"""Compact a recovered tree for a four-layer Pivot Painter 2 material."""

from __future__ import annotations

import json
import math
from pathlib import Path

from ..export import fingerprint
from ..raw_xml import inspect_raw, parse_raw


def _array(node, name):
    return list(map(float, node.findtext(name, "").split()))


def _attrs(node, keys):
    return list(zip(*[_array(node, name) for name in keys]))


def read_mesh(folder):
    folder = Path(folder)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if (
        manifest.get("schema") != "dcc-buddy.foliage.v1"
        or manifest["units"] != "cm"
        or manifest["up_axis"] != "Z"
    ):
        raise ValueError("Unexpected reconstruction schema")
    for name in ("Tree.xml", "attachments.json"):
        if fingerprint(folder / name) != manifest["resources"][name]:
            raise ValueError("Reconstruction changed after verification")
    raw = folder / "Tree.xml"
    if inspect_raw(raw) != manifest["geometry"]:
        raise ValueError("Tree buffers differ from the solver readback")
    items = json.loads((folder / "attachments.json").read_text(encoding="utf8"))
    xml = parse_raw(raw)
    objects = xml.find("Objects").findall("Object")
    if len(items) != len(objects) - 1 or not items or len(items) > 30000:
        raise ValueError("Inconsistent attachment count")
    if int(objects[0].get("ID", "-1")) != 0 or objects[0].find("Triangles") is not None:
        raise ValueError("A reconstruction must have one empty group root")
    for index, (item, obj) in enumerate(zip(items, objects[1:]), 1):
        if len(obj.findall("Triangles")) != 1 or item["triangles"] != int(
            obj.find("Triangles").get("Count", "-1")
        ):
            raise ValueError("One indexed triangle list is required per reconstructed part")
        if (
            item["id"] != index
            or int(obj.attrib["ID"]) != index
            or item["parent"] != int(obj.attrib["ParentID"])
            or not 0 <= item["parent"] < index
            or (index > 1 and item["parent"] == 0)
        ):
            raise ValueError("Attachment mismatch or cycle")
        pivot = [float(obj.attrib["Abs" + key]) for key in "XYZ"]
        relative = [float(obj.attrib["Rel" + key]) for key in "XYZ"]
        parent = items[item["parent"] - 1]["pivot_cm"] if index > 1 else [0.0, 0.0, 0.0]
        if not all(math.isfinite(value) for value in pivot + relative + item["pivot_cm"]):
            raise ValueError("Non-finite pivot")
        if (
            math.dist(pivot, item["pivot_cm"]) > 0.002
            or math.dist([a + b for a, b in zip(relative, parent)], pivot) > 0.002
        ):
            raise ValueError("Inconsistent pivot or parent offset")
        item["pivot_cm"] = pivot
    return items, objects[1:]


def compact(items):
    """Merge caps and repeated subcards into their carrier for coherent motion."""
    rows = []
    assignments = {}
    for item in items:
        ident = item["id"]
        parent = assignments.get(item["parent"], 0)
        if item["parent"] and (item["role"] in ("cap", "subcard") or rows[parent]["depth"] >= 3):
            assignments[ident] = parent
            continue
        pivot = item["pivot_cm"]
        delta = [b - a for a, b in zip(pivot, item["tip_cm"])]
        length = math.sqrt(sum(x * x for x in delta))
        if not 0.001 <= length <= 65000 or not all(math.isfinite(x) for x in pivot + delta):
            raise ValueError("Invalid animation axis")
        index = len(rows)
        rows.append(
            {
                "id": index,
                "source": ident,
                "parent": parent,
                "pivot": pivot,
                "axis": [x / length for x in delta],
                "length": length,
                "depth": rows[parent]["depth"] + 1 if rows else 0,
            }
        )
        assignments[ident] = index
    width = 1 << (math.ceil(math.log2(math.sqrt(len(rows)))))
    height = 1 << int(max(0, math.ceil(math.log2(len(rows) / width))))
    if len(rows) > 30000 or max(width, height) > 256:
        raise ValueError("Tree exceeds the Pivot Painter data texture budget")
    return rows, assignments, width, height


def corners(item, obj):
    points = _attrs(obj.find("Points"), "XYZ")
    v = obj.find("Vertices")
    normals = _attrs(v, ["NormalX", "NormalY", "NormalZ"])
    uv = _attrs(v, ["TexcoordU", "TexcoordV"])
    tri = obj.find("Triangles")
    pi = list(map(int, tri.findtext("PointIndices").split()))
    vi = list(map(int, tri.findtext("VertexIndices").split()))
    if len(vi) != 3 * item["triangles"] or len(uv) != len(normals) or len(pi) != len(vi):
        raise ValueError("Per-corner attributes do not cover all triangles")
    return (
        points,
        pi,
        [normals[i] for i in vi],
        [uv[i] for i in vi],
        int(tri.attrib["Material"]) - 1,
    )
