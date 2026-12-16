"""SpeedTreeRaw mesh writer. Local geometry and hierarchy are serialized separately."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections import Counter

import numpy as np

from ..export import fingerprint
from ..raw_xml import inspect_raw
from .reconstruct import check_tree


def _coordinates(owner, name, values):
    for axis, value in zip("XYZ", values):
        owner.set(name + axis, format(float(value), ".9g"))


def _bounds(owner, xyz):
    _coordinates(owner, "BoundsMin", xyz.min(axis=0))
    _coordinates(owner, "BoundsMax", xyz.max(axis=0))


def _column(parent, name, values):
    ET.SubElement(parent, name).text = " ".join(map(str, values))


def _geometry(obj, mesh, part):
    corners = mesh.xyz[part.faces].reshape(-1, 3)
    raw, indices = np.unique(corners, axis=0, return_inverse=True)
    _bounds(obj, raw)
    points = ET.SubElement(obj, "Points", Count=str(len(raw)))
    for name, values in zip("XYZ", raw.T):
        _column(points, name, (format(x, ".9g") for x in values))
    uv = mesh.uv[part.faces].reshape(-1, 2)
    normals = mesh.normals[part.faces].reshape(-1, 3)
    vertices = ET.SubElement(obj, "Vertices", Count=str(len(uv)))
    for name, values in zip(
        ("NormalX", "NormalY", "NormalZ", "TexcoordU", "TexcoordV"), (*normals.T, *uv.T)
    ):
        _column(vertices, name, (format(x, ".8g") for x in values))
    gt = 0 if part.kind in ("trunk", "branch") else 2 if part.kind == "cap" else 4
    for name in (
        "AO",
        "Blend",
        "VertexColorR",
        "VertexColorG",
        "VertexColorB",
        "VertexColorA",
        "GeometryType",
    ):
        value = gt if name == "GeometryType" else 0 if name == "Blend" else 1
        ET.SubElement(vertices, name).text = " ".join([str(value)] * len(uv))
    triangles = ET.SubElement(
        obj,
        "Triangles",
        Count=str(len(part.faces)),
        Material=str(int(mesh.materials[part.faces[0]]) + 1),
    )
    _column(triangles, "PointIndices", indices.ravel())
    _column(triangles, "VertexIndices", range(len(corners)))


def save_tree(directory, mesh, parts, maps, source, options):
    """Write a new manifest last. Never accept stale output from earlier runs."""
    check_tree(parts, len(mesh.xyz))
    xml = directory / "Tree.xml"
    root = ET.Element(
        "SpeedTreeRaw",
        VersionMajor="10",
        VersionMinor="2",
        UserData="DCC Buddy reconstructed geometry cm Z-up",
        Source=source.name,
    )
    materials = ET.SubElement(root, "Materials", Count=str(len(mesh.names)), FlipOpacity="0")
    for i, name in enumerate(mesh.names):
        material = ET.SubElement(
            materials,
            "Material",
            ID=str(i + 1),
            Name=name,
            UserData="",
            TwoSided="1" if "Opacity" in maps[i] else "0",
            VertexOpacity="1",
            FlipNormalsOnBackside="1",
        )
        for semantic, path in maps[i].items():
            ET.SubElement(material, "Map", Name=semantic, File=path, Source=path)
    objects = ET.SubElement(root, "Objects", Count=str(len(parts) + 1))
    _bounds(objects, mesh.xyz.reshape(-1, 3))
    group = ET.SubElement(objects, "Object", ID="0", Name="Tree")
    _coordinates(group, "Abs", (0, 0, 0))
    _coordinates(group, "Rel", (0, 0, 0))
    rows = []
    for index, part in enumerate(parts):
        parent = part.parent + 1 if index else 0
        obj = ET.SubElement(
            objects,
            "Object",
            ID=str(index + 1),
            ParentID=str(parent),
            Name=f"{part.kind}_{index + 1:05d}",
        )
        _coordinates(obj, "Abs", part.pivot)
        _coordinates(obj, "Rel", part.pivot - parts[part.parent].pivot if index else part.pivot)
        _geometry(obj, mesh, part)
        rows.append(
            {
                "id": index + 1,
                "parent": parent,
                "depth": part.depth,
                "role": part.kind,
                "triangles": len(part.faces),
                "first_face": int(part.faces.min()),
                "atlas_region": part.atlas_region,
                "gap_cm": round(float(part.gap), 4),
                "margin_cm": None if part.margin is None else round(float(part.margin), 4),
                "pivot_cm": part.pivot.tolist(),
                "tip_cm": part.tip.tolist(),
                "review": part.warning or None,
            }
        )
    with xml.open("xb") as stream:
        ET.ElementTree(root).write(stream, encoding="utf-8", xml_declaration=True)
    evidence = inspect_raw(xml)
    if evidence["triangles"] != len(mesh.xyz) or evidence["objects"] != len(parts) + 1:
        raise ValueError("XML readback mismatch")
    review = [row for row in rows if row["review"]]
    # Only the compact exception list normally needs a person. Preserve full
    # evidence for the importer and for future corrected attachment choices.
    for name, payload in [("attachments.json", rows), ("review.json", review)]:
        with (directory / name).open("x", encoding="utf-8") as f:
            json.dump(payload, f, allow_nan=False, ensure_ascii=False, indent=2)
    return {
        "schema": "dcc-buddy.foliage.v1",
        "input": fingerprint(source),
        "units": "cm",
        "up_axis": "Z",
        "geometry": evidence,
        "part_count": len(rows),
        "source_mesh_validated": True,
        "reference_parentage_verified": False,
        "review_count": len(review),
        "issues": dict(Counter(r["review"] for r in review)),
        "roles": dict(Counter(p.kind for p in parts)),
        "max_depth": max(p.depth for p in parts),
        "options": options,
        "resources": {
            name: fingerprint(directory / name)
            for name in [
                "Tree.xml",
                "attachments.json",
                "review.json",
                *[str(path) for m in maps for path in m.values()],
            ]
        },
    }
