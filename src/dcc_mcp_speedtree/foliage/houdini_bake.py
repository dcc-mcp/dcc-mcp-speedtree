"""Hython worker for the verified SpeedTreeRaw reconstruction contract.

The saved SOP network references its adjacent .bgeo.sc file. No scripts or
absolute file paths are embedded in the scene. Geometry units are metres.
"""

import json
import sys
import time
from array import array
from pathlib import Path

import hou
import numpy as np


def numeric(geo, owner, name, values, n=3):
    target = {
        "point": hou.attribType.Point,
        "vertex": hou.attribType.Vertex,
        "prim": hou.attribType.Prim,
    }[owner]
    default = (0.0,) * n if n > 1 else 0
    geo.addAttrib(target, name, default)
    setter = getattr(geo, "set" + owner.title() + ("Float" if n > 1 else "Int") + "AttribValues")
    if isinstance(values, array):
        bulk = getattr(
            geo, "set" + owner.title() + ("Float" if n > 1 else "Int") + "AttribValuesFromString"
        )
        bulk(name, values.tobytes())
    else:
        setter(name, values)


def houdini_axis(v, scale=1.0):
    x, y, z = v
    return x * scale, z * scale, -y * scale


def cook(source, output):
    from dcc_mcp_speedtree.foliage.pivot import compact, corners, read_mesh

    if hou.isUIAvailable() or not output.is_dir():
        raise ValueError("The baker requires a dedicated hython background process")
    start = time.monotonic()
    items, objects = read_mesh(source)
    rows, assignments, width, height = compact(items)
    # The 8-bit extent input has a 2048 cm range. Scale the mesh and
    # pivot data together to avoid clipping tall trunks. The renderer can
    # use the recorded inverse scale to match a scene's native specimen.
    local_scale = min(1.0, 2040.0 / max(row["length"] for row in rows))
    for row in rows:
        row["length"] *= local_scale
        row["pivot"] = [v * local_scale for v in row["pivot"]]
    shapes, indices, mat_slot, source_object, owner = [], [], [], [], []
    normals, uv0, uv1, pivots, axes = (array("f") for _ in range(5))
    parents, layers = [], []
    for item, obj in zip(items, objects):
        points, pi, ns, uv, slot = corners(item, obj)
        idx = assignments[item["id"]]
        record = rows[idx]
        center = ((idx % width + 0.5) / width, 1 - (idx // width + 0.5) / height, 0.0)
        start_index = len(shapes)
        shapes.extend(houdini_axis(p, 0.01 * local_scale) for p in points)
        owner.extend([idx] * len(points))
        pivots.extend(houdini_axis(record["pivot"], 0.01) * len(points))
        axes.extend(houdini_axis(record["axis"]) * len(points))
        parents.extend([record["parent"]] * len(points))
        layers.extend([record["depth"]] * len(points))
        for i in range(0, len(pi), 3):
            indices.append(tuple(index + start_index for index in pi[i : i + 3]))
            mat_slot.append(slot)
            source_object.append(item["id"])
        # Houdini polygon winding and Blender winding are opposite. Keep
        # original corner order in the baked archive; reverse for Houdini only.
        for i in range(0, len(ns), 3):
            for k in (i, i + 2, i + 1):
                normals.extend(houdini_axis(ns[k]))
                uv0.extend((*uv[k], 0.0))
                uv1.extend(center)
    del objects
    loaded = time.monotonic()
    geo = hou.Geometry()
    geo.createPoints(shapes)
    del shapes
    geo.createPolygons([(a, c, b) for a, b, c in indices])
    numeric(geo, "point", "pp_index", owner, 1)
    numeric(geo, "point", "pp_parent", parents, 1)
    numeric(geo, "point", "pp_level", layers, 1)
    numeric(geo, "point", "pp_pivot", pivots)
    numeric(geo, "point", "pp_axis", axes)
    numeric(geo, "vertex", "uv", uv0)
    numeric(geo, "vertex", "uv2", uv1)
    numeric(geo, "vertex", "N", normals)
    numeric(geo, "prim", "material_slot", mat_slot, 1)
    numeric(geo, "prim", "source_object", source_object, 1)
    del pivots, axes, uv0, uv1, normals, layers, source_object, mat_slot
    filename = output / "Tree.bgeo.sc"
    geo.saveToFile(str(filename))
    del geo
    tree = hou.node("/obj").createNode("geo", "Foliage_PivotPainter")
    file_sop = tree.createNode("file", "Verified_XML_Geometry")
    file_sop.parm("file").set(str(filename))
    final = tree.createNode("null", "OUT_PP2")
    final.setInput(0, file_sop)
    final.setDisplayFlag(True)
    final.setRenderFlag(True)
    tree.layoutChildren()
    final.cook(force=True)
    if final.errors() or file_sop.errors():
        raise RuntimeError("Houdini failed to cook the saved tree")
    readback = final.geometry()
    pp = readback.pointIntAttribValues("pp_index")
    par = readback.pointIntAttribValues("pp_parent")
    depth = readback.pointIntAttribValues("pp_level")
    pivot = np.frombuffer(readback.pointFloatAttribValuesAsString("pp_pivot"), dtype=np.float32)
    axis = np.frombuffer(readback.pointFloatAttribValuesAsString("pp_axis"), dtype=np.float32)
    if list(pp) != owner or list(par) != parents or len(readback.prims()) != len(indices):
        raise RuntimeError("Houdini changed the element index or primitive count")

    del owner, parents

    def vector(buf, i, scale=1.0):
        x, y, z = map(float, buf[3 * i : 3 * i + 3])
        return [scale * x, -scale * z, scale * y]

    # Recover actual SOP data instead of writing the planner's untested values.
    palette = {}
    for i, entry in enumerate(pp):
        if entry not in palette:
            palette[entry] = {
                "id": entry,
                "parent": par[i],
                "pivot": vector(pivot, i, 100.0),
                "axis": vector(axis, i),
                "length": rows[entry]["length"],
                "depth": depth[i],
            }
    if len(palette) != len(rows):
        raise RuntimeError("Missing pivot in cooked geometry")

    # Pull contiguous SOP buffers. The XML hierarchy and Python geometry lists
    # are no longer needed once the cooked file has been read back.
    from dcc_mcp_speedtree.foliage.cooked_io import write_sop

    def vectors(owner, name):
        return np.frombuffer(owner(name), dtype=np.float32).reshape(-1, 3)

    faces = np.fromiter(
        (vertex.point().number() for poly in readback.iterPrims() for vertex in poly.vertices()),
        dtype=np.int32,
    ).reshape(-1, 3)
    if not np.array_equal(faces[:, (0, 2, 1)], np.asarray(indices, dtype=np.int32)):
        raise RuntimeError("Corner order differs after the SOP cook")
    triangle_count = len(indices)
    del indices
    write_sop(
        output,
        points=vectors(readback.pointFloatAttribValuesAsString, "P"),
        faces=faces,
        normal=vectors(readback.vertexFloatAttribValuesAsString, "N"),
        uv=vectors(readback.vertexFloatAttribValuesAsString, "uv"),
        uv2=vectors(readback.vertexFloatAttribValuesAsString, "uv2"),
        materials=np.frombuffer(
            readback.primIntAttribValuesAsString("material_slot"), dtype=np.int32
        ),
    )

    with (output / "palette.json").open("x", encoding="utf8") as f:
        json.dump(
            {"width": width, "height": height, "rows": [palette[i] for i in range(len(rows))]},
            f,
            allow_nan=False,
        )
    file_sop.parm("file").set("$HIP/Tree.bgeo.sc")
    hou.hipFile.save(file_name=str(output / "Tree.hip"), save_to_recent_files=False)
    final.cook(force=True)
    if len(final.geometry().prims()) != triangle_count:
        raise RuntimeError("Relative HIP path did not resolve after save")
    report = {
        "houdini": hou.applicationVersionString(),
        "input_objects": len(items),
        "mesh_scale": local_scale,
        "texture_elements": len(rows),
        "max_depth": max(depth),
        "uv_channel": 1,
        "points": len(pp),
        "triangles": triangle_count,
        "texture_size": [width, height],
        "xml_ms": round((loaded - start) * 1000, 2),
        "cook_save_check_ms": round((time.monotonic() - loaded) * 1000, 2),
    }
    with (output / "houdini.json").open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2)
    print(report)


if __name__ == "__main__":
    # These paths are supplied by the adapter process, never by the tool payload.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    sys.path.append(sys.argv[1])
    paths = sys.argv[2:]
    if not 2 <= len(paths) <= 32 or len(paths) % 2 or hou.isUIAvailable():
        raise ValueError("Hython expects pairs of source and output directories")
    for idx in range(0, len(paths), 2):
        if idx:
            hou.hipFile.clear(suppress_save_prompt=True)
        cook(Path(paths[idx]).resolve(strict=True), Path(paths[idx + 1]).resolve(strict=True))
