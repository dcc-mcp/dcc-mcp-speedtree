"""Bounded reader for the mesh subset of SpeedTreeRaw 8/9/10."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path


class _TreeBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("Custom entities are not supported in tree geometry")


def parse_raw(path):
    with Path(path).open("rb") as stream:
        data = stream.read(256 * 1024**2 + 1)
    if len(data) > 256 * 1024**2:
        raise ValueError("XML exceeds 256 MiB")
    try:
        root = ET.fromstring(data, parser=ET.XMLParser(target=_TreeBuilder()))
    except ET.ParseError as exc:
        raise ValueError("Malformed tree geometry") from exc
    if root.tag != "SpeedTreeRaw" or root.get("VersionMajor") not in ("8", "9", "10"):
        raise ValueError("Unsupported SpeedTreeRaw document")
    return root


def _count(element):
    count = int(element.get("Count", "-1"))
    if not 0 <= count <= 5_000_000:
        raise ValueError("Invalid buffer count")
    return count


def _fields(element, names):
    count = _count(element)
    for name in names:
        raw = element.findtext(name, "").split()
        if len(raw) != count or not all(math.isfinite(float(v)) for v in raw):
            raise ValueError(f"Invalid {element.tag}/{name} values")
    return count


def inspect_raw(path):
    root = parse_raw(path)
    objects = root.find("Objects")
    if objects is None or not len(objects) or len(objects) != _count(objects):
        raise ValueError("Missing or inconsistent object inventory")
    parents = {}
    triangles = points = leaf_references = spines = 0
    for item in objects.findall("Object"):
        key = int(item.get("ID", "-1"))
        if key < 0 or key in parents:
            raise ValueError("Missing or duplicate object ID")
        parents[key] = int(item.attrib["ParentID"]) if "ParentID" in item.attrib else None
        pos = item.find("Points")
        verts = item.find("Vertices")
        n = _fields(pos, "XYZ") if pos is not None else 0
        points += n
        v = 0
        if verts is not None:
            columns = [column.tag for column in verts]
            if len(set(columns)) != len(columns):
                raise ValueError("Duplicate vertex column")
            v = _fields(verts, columns)
        for part in item.findall("Triangles"):
            size = _count(part)
            for name, limit in (("PointIndices", n), ("VertexIndices", v)):
                indices = part.findtext(name, "").split()
                if len(indices) != size * 3 or any(not 0 <= int(i) < limit for i in indices):
                    raise ValueError(f"Invalid {name}")
            triangles += size
        for leaves in item.findall("LeafReferences"):
            leaf_references += _fields(leaves, "XYZ")
        spines += len(item.findall("Spine"))
    if len(parents) != len(objects) or not (triangles or leaf_references or spines):
        raise ValueError("No supported tree geometry")
    resolved = set()
    for index in parents:
        visited = set()
        while index is not None and index not in resolved:
            if index not in parents or index in visited:
                raise ValueError("Invalid tree parent or attachment cycle")
            visited.add(index)
            index = parents[index]
        resolved.update(visited)
    return {
        "version": root.get("VersionMajor") + "." + root.get("VersionMinor", "0"),
        "objects": len(parents),
        "points": points,
        "triangles": triangles,
        "leaf_references": leaf_references,
        "spines": spines,
        "roots": sum(value is None for value in parents.values()),
    }
