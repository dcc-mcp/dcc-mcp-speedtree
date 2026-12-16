"""Convert verified Houdini data to an FBX without changing corner order or UVs."""

import json
import sys
from pathlib import Path

import bpy
import numpy as np


def write(directory):
    if not bpy.app.background:
        raise ValueError("Requires background mode")
    out = directory / "PP_Tree.fbx"
    if out.exists():
        raise FileExistsError(out)
    from cooked_io import read_cooked, verify_pivot_roundtrip

    source = read_cooked(directory)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mesh = bpy.data.meshes.new("PP_Tree")
    vertices = np.ascontiguousarray(source.pop("points"), dtype=np.float32)
    triangles = np.ascontiguousarray(source.pop("faces"), dtype=np.int32)
    face_count = len(triangles)
    mesh.vertices.add(len(vertices))
    mesh.vertices.foreach_set("co", vertices.ravel())
    mesh.loops.add(triangles.size)
    mesh.loops.foreach_set("vertex_index", triangles.ravel())
    mesh.polygons.add(face_count)
    mesh.polygons.foreach_set("loop_start", np.arange(0, triangles.size, 3, dtype=np.int32))
    del vertices, triangles
    mesh.update(calc_edges=True)
    if len(mesh.loops) != len(source["uv2"]) or len(mesh.polygons) != len(source["materials"]):
        raise RuntimeError("Houdini and exporter topology differ")
    for name, key in (("UVMap", "uv"), ("PivotPainter", "uv2")):
        layer = mesh.uv_layers.new(name=name, do_init=False)
        layer.data.foreach_set("uv", np.asarray(source[key], np.float32).ravel())
    mesh.uv_layers.active_index = 0
    mesh.uv_layers[0].active_render = True
    for slot in range(1 + int(source["materials"].max())):
        mesh.materials.append(bpy.data.materials.new(f"Canopy_{slot}"))
    mesh.polygons.foreach_set("material_index", np.asarray(source["materials"], np.int32))
    mesh.polygons.foreach_set("use_smooth", np.ones(len(mesh.polygons), dtype=bool))
    mesh.normals_split_custom_set(source["normal"])
    del source["normal"], source["uv"], source["materials"]
    obj = bpy.data.objects.new("PP_Tree", mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    status = bpy.ops.export_scene.fbx(
        filepath=str(out),
        use_selection=True,
        object_types={"MESH"},
        axis_forward="-Y",
        axis_up="Z",
        apply_unit_scale=True,
        apply_scale_options="FBX_SCALE_NONE",
        use_mesh_modifiers=False,
        mesh_smooth_type="FACE",
        use_tspace=False,
        add_leaf_bones=False,
        bake_anim=False,
        path_mode="STRIP",
    )
    if "FINISHED" not in status:
        raise RuntimeError("FBX export failed")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.wm.fbx_import(filepath=str(out)):
        raise RuntimeError("FBX reimport failed")
    objects = [o for o in bpy.data.objects if o.type == "MESH"]
    if len(objects) != 1:
        raise RuntimeError("Expected one tree geometry")
    mesh = objects[0].data
    if len(mesh.uv_layers) != 2 or len(mesh.polygons) != face_count:
        raise RuntimeError("FBX lost UV sets or triangles")
    values = np.empty(len(mesh.loops) * 2, np.float32)
    mesh.uv_layers[1].data.foreach_get("uv", values)
    original = np.asarray(source["uv2"], np.float32)

    verify_pivot_roundtrip(original, values.reshape(-1, 2))
    report = {
        "version": bpy.app.version_string,
        "faces": len(mesh.polygons),
        "vertices": len(mesh.vertices),
        "uv_sets": [layer.name for layer in mesh.uv_layers],
        "dimensions_m": list(objects[0].dimensions),
        "materials": [m.name for m in mesh.materials],
    }
    with (directory / "fbx.json").open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2)
    print(report)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    for directory in sys.argv[sys.argv.index("--") + 1 :]:
        write(Path(directory))
