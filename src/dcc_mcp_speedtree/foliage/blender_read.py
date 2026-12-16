"""Run with Blender in factory-startup background mode. No UI or .blend is loaded."""

import re
import sys
from pathlib import Path

import bpy
import numpy as np


def mesh_buffers(obj, material_ids):
    mesh = obj.data
    mesh.calc_loop_triangles()
    if not mesh.uv_layers or not mesh.loop_triangles:
        raise ValueError("An input mesh has no UVs or triangles")
    world = np.array(obj.matrix_world, dtype=np.float64)
    pos = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", pos)
    pos = pos.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
    indices = np.empty(len(mesh.loop_triangles) * 3, np.int32)
    mesh.loop_triangles.foreach_get("vertices", indices)
    loops = np.empty_like(indices)
    mesh.loop_triangles.foreach_get("loops", loops)
    if np.linalg.det(world[:3, :3]) < 0:
        indices = indices.reshape(-1, 3)[:, ::-1].reshape(-1)
        loops = loops.reshape(-1, 3)[:, ::-1].reshape(-1)
    uv = np.empty(len(mesh.loops) * 2, np.float32)
    mesh.uv_layers[0].data.foreach_get("uv", uv)
    normal = np.empty(len(mesh.loops) * 3, np.float32)
    if hasattr(mesh, "corner_normals"):
        mesh.corner_normals.foreach_get("vector", normal)
    else:
        mesh.calc_normals_split()
        mesh.loops.foreach_get("normal", normal)
    normal = normal.reshape(-1, 3)[loops] @ np.linalg.inv(world[:3, :3])
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    if not mesh.materials:
        raise ValueError("Input needs at least one material slot")
    slots = [material_ids[m.name] for m in mesh.materials]
    face_material = np.empty(len(mesh.loop_triangles), np.int32)
    mesh.loop_triangles.foreach_get("material_index", face_material)
    return (
        pos[indices].reshape(-1, 3, 3) * 100,
        normal.reshape(-1, 3, 3),
        uv.reshape(-1, 2)[loops].reshape(-1, 3, 2),
        np.array(slots, dtype=np.int32)[face_material],
    )


def import_fbx(path):
    if not hasattr(bpy.ops.wm, "fbx_import") or bpy.app.version < (5, 0, 0):
        status = bpy.ops.import_scene.fbx(
            filepath=str(path), use_anim=False, use_image_search=False
        )
    else:
        status = bpy.ops.wm.fbx_import(filepath=str(path))
    if "FINISHED" not in status:
        raise ValueError("FBX import failed")


def run(path, output):
    if not bpy.app.background or path.suffix.lower() != ".fbx":
        raise ValueError("Requires Blender background mode and an FBX")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    import_fbx(path)
    objects = sorted((obj for obj in bpy.data.objects if obj.type == "MESH"), key=lambda o: o.name)
    lod = re.compile(r"(?:^|[_ .-])lod[_ -]?(\d+)(?=[_. -]|$)", re.I)

    def visible(o):
        while o is not None:
            match = lod.search(o.name)
            if match and int(match.group(1)) != 0:
                return False
            o = o.parent
        return True

    selected = [o for o in objects if visible(o)]
    if not selected or sum(len(o.data.polygons) for o in selected) > 1_000_000:
        raise ValueError("Select a single tree LOD with at most one million faces")
    names = sorted({m.name for o in selected for m in o.data.materials if m})
    slots = {name: i for i, name in enumerate(names)}
    result = [mesh_buffers(o, slots) for o in selected]
    xyz, normals, uv, material = [np.concatenate(part) for part in zip(*result)]
    with output.open("xb") as stream:
        np.savez(
            stream,
            points=xyz,
            normals=normals,
            uv=uv,
            material=material,
            material_names=np.asarray(names),
            objects=len(selected),
            omitted_lods=len(objects) - len(selected),
        )
    print(
        "FBX readback", len(selected), len(xyz), names, xyz.min(axis=(0, 1)), xyz.max(axis=(0, 1))
    )


if __name__ == "__main__":
    src, dst = sys.argv[sys.argv.index("--") + 1 :]
    run(Path(src), Path(dst))
