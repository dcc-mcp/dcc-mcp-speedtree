---
name: speedtree-pivot
description: Reconstruct SpeedTreeRaw triangle hierarchies from a textured tree FBX and bake Pivot Painter 2 data in Houdini for Unreal.
license: MIT
metadata:
  dcc-mcp:
    dcc: speedtree
    version: "0.1.0"
    tools: tools.yaml
    tags: "tree,foliage,FBX,SpeedTreeRaw,Pivot Painter,Houdini,Unreal,wind"
    recall-context:
      app_type: speedtree
      domain: interchange
      workflow_stage: production
      task_category: export
---

# Foliage reconstruction

Use a single FBX tree, its colour maps and an alpha channel or separate opacity map.
Configure the operator's Blender and hython paths before starting the adapter.
First inspect the material slots and the atlas. Send wood and foliage assignments.
Normalized UV landmarks can identify repeated twig bases, dry branches and caps.
No arbitrary scripts, expressions or program paths are accepted by the tools.

Run `reconstruct_tree` to a fresh directory. Check the count of owned triangles,
the hierarchy, measurements and `review.json`. Low confidence entries need human
review for production. A bake can be previewed with reviews still pending.
Use `bake_pivot` to cook through Houdini and to validate texture and FBX readback.
Use a separate destination folder and verify UE import and motion separately.
The output mesh subset preserves attachment IDs, normals and UVs, and does not
claim to recover the native procedural graph or the original random seeds.

Use `review_attachments` for a sparse list of human-reviewed choices bound
to the SHA-256 of the original manifest. Use `bake_batch` for up to sixteen
trees in one licensed Houdini session. Reuse runs only when the complete
prior output and all sources still match. An incomplete folder cannot be a hit.
