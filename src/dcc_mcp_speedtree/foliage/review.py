"""Sparse human corrections against an exact immutable reconstruction."""

from __future__ import annotations

import json
import math
import shutil
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from ..export import fingerprint
from ..raw_xml import inspect_raw, parse_raw
from .flow import _identity
from .pivot import read_mesh


def _point(coords):
    if not (
        isinstance(coords, list)
        and len(coords) == 3
        and all(type(v) in (int, float) and math.isfinite(v) and abs(v) < 65000 for v in coords)
    ):
        raise ValueError("Expected a finite centimetre coordinate")
    return coords


def _correct(rows, edits):
    records = {row["id"]: row for row in rows}
    changed = set()
    for update in edits:
        key = update["id"]
        if (
            type(key) is not int
            or key in changed
            or key not in records
            or not records[key]["review"]
        ):
            raise ValueError("A review must target a unique unresolved ID")
        changed.add(key)
        row = records[key]
        parent = update["parent"]
        if (
            type(parent) is not int
            or (key == 1 and parent != 0)
            or (key != 1 and (parent not in records or key == parent))
        ):
            raise ValueError("Invalid parent selection")
        if parent and records[parent]["role"] in ("subcard", "cap"):
            raise ValueError("A cap or secondary card cannot support another branch")
        row["parent"] = parent
        if "pivot_cm" in update:
            pt = _point(update["pivot_cm"])
            if not 0.01 <= math.dist(pt, row["tip_cm"]) <= 65000:
                raise ValueError("Correction would produce an invalid animation axis")
            row["pivot_cm"] = pt
        row["review"] = None
        row["reviewed"] = True
        row["gap_cm"] = None
        row["margin_cm"] = None
    levels = {0: -1}
    for index in records:
        stack = []
        seen = set()
        while index not in levels:
            if index in seen or index not in records:
                raise ValueError("Invalid or cyclic review")
            seen.add(index)
            stack.append(index)
            index = records[index]["parent"]
        for node in reversed(stack):
            levels[node] = levels[records[node]["parent"]] + 1
    ordered = sorted(rows, key=lambda row: (levels[row["id"]], row["id"]))
    mapping = {row["id"]: i for i, row in enumerate(ordered, 1)}
    for row in ordered:
        row["previous_id"] = row["id"]
        row["depth"] = levels[row["id"]]
        row["parent"] = mapping.get(row["parent"], 0)
        row["id"] = mapping[row["id"]]
    return ordered


def review_attachments(reconstruction_dir, manifest_sha256, decisions, output_dir):
    src = Path(reconstruction_dir).resolve(strict=True)
    target = Path(output_dir).resolve()
    if (
        src == target
        or target in src.parents
        or src in target.parents
        or not isinstance(decisions, list)
        or not 1 <= len(decisions) <= 512
    ):
        raise ValueError("Use a separate new output and 1 to 512 review decisions")
    if _identity(src)["sha256"] != manifest_sha256:
        raise ValueError("Review belongs to a different reconstruction")
    manifest = json.loads((src / "manifest.json").read_text(encoding="utf8"))
    original, _ = read_mesh(src)
    ordered = _correct(original, decisions)
    xml = parse_raw(src / "Tree.xml")
    objects = xml.find("Objects")
    indexed = {int(node.attrib["ID"]): node for node in objects}
    result = [indexed[0]]
    for row in ordered:
        node = indexed[row["previous_id"]]
        node.set("ID", str(row["id"]))
        node.set("ParentID", str(row["parent"]))
        parent = ordered[row["parent"] - 1]["pivot_cm"] if row["parent"] else [0, 0, 0]
        for axis, v, origin in zip("XYZ", row["pivot_cm"], parent):
            node.set("Abs" + axis, format(v, ".9g"))
            node.set("Rel" + axis, format(v - origin, ".9g"))
        result.append(node)
    objects[:] = result
    review = [row for row in ordered if row["review"]]
    target.mkdir(parents=True, exist_ok=False)
    for name in manifest["resources"]:
        if name not in ("Tree.xml", "attachments.json", "review.json"):
            shutil.copyfile(src / name, target / name)
    ET.ElementTree(xml).write(target / "Tree.xml", encoding="utf8", xml_declaration=True)
    for name, rows in [("attachments.json", ordered), ("review.json", review)]:
        (target / name).write_text(json.dumps(rows, allow_nan=False, indent=2), encoding="utf8")
    if (
        inspect_raw(target / "Tree.xml") != manifest["geometry"]
        or _identity(src)["sha256"] != manifest_sha256
    ):
        raise ValueError("Source or exported geometry changed")
    manifest.update(
        previous_manifest=manifest_sha256,
        review_count=len(review),
        max_depth=max(row["depth"] for row in ordered),
        issues=dict(Counter(row["review"] for row in review)),
        resources={name: fingerprint(target / name) for name in manifest["resources"]},
    )
    manifest["options"]["human_review_required"] = bool(review)
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    read_mesh(target)
    return {
        "reviewed": len(decisions),
        "remaining": len(review),
        "manifest_path": str(target / "manifest.json"),
        "manifest_sha256": fingerprint(target / "manifest.json")["sha256"],
    }
