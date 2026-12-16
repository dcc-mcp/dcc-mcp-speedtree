# Tree FBX, SpeedTreeRaw and Pivot Painter 2

Use this route when an artist has a mesh and textures but no native generator history. A native SPM remains useful when generator editing and authored LODs matter. Keep the raw native asset alongside any calibrated copy.

## Requirements

Install the adapter with the optional foliage dependencies, for example `python -m pip install ".[foliage]"`. Use a licensed installation of each required host. The service must be configured by the operator.

```powershell
$env:DCC_MCP_SPEEDTREE_EXECUTABLE = $modeler
$env:DCC_MCP_SPEEDTREE_BLENDER = $blender
$env:DCC_MCP_SPEEDTREE_HYTHON = $hython
dcc-mcp-speedtree --executable $modeler
```

An existing adapter can be used if it has the same configuration. Scope operations to the discovered instance from `dccmcp list`. The host process needs NumPy, SciPy, Pillow and OpenEXR. Hython needs the adapter and a compatible DCC-MCP core. The headless FBX reader and writer use Blender's Python. You can also run the Python file functions without the adapter server. They do not require Modeler for ordinary FBX processing. The server's existing startup contract still checks for a Modeler binding.

## Inputs

Use a single upright tree with UV0 and material assignments. The worker excludes named nonzero LOD groups, imports the evaluated mesh transforms and converts metres to centimetres. Material slots are the unique FBX material names sorted lexicographically. Preserve the alpha channel or supply a separate co-registered greyscale opacity map. Check units against one known physical length before production use.

Use the public tool names below through the exact SpeedTree instance. Paths should be absolute and output directories must be new. Use `--wait` for asynchronous calls and check the final structured result. The following example is for a two-material tree. Reviewed UV landmarks are optional. Their values are specific to each atlas and are expressed in lower-left UV coordinates. Supply `base_uv` for each `twig`, `bare` or `carrier` landmark. A `cap` only needs its matching UV.

```json
{
  "fbx_path": "/project/trees/tree.fbx",
  "output_dir": "/project/trees/reconstructed-01",
  "materials": [
    {"slot": 0, "kind": "wood", "color": "/project/trees/bark.png"},
    {"slot": 1, "kind": "foliage", "color": "/project/trees/crown.png", "opacity": "/project/trees/opacity.png"}
  ],
  "landmarks": [
    {"slot": 1, "kind": "twig", "match_uv": [0.82, 0.105], "base_uv": [0.751, 0.008]}
  ]
}
```

1. `speedtree_pivot__reconstruct_tree` reads only the FBX, colour and opacity files, and reviewed hints. It outputs `Tree.xml`, `attachments.json`, `review.json`, texture copies and a fingerprinted manifest. Supply `cap`, `twig`, `bare` or `carrier` landmarks from a reviewed atlas. A carrier can support leaves from another material. A visual reviewer or model may supply these hints. The adapter has no remote model dependency.
2. `speedtree_pivot__inspect_raw` validates the mesh subset of the local SpeedTreeRaw 8.2, 9.4 and 10.2 files. The generated 10.2 objects have a single group root, parent IDs, absolute and relative pivots, indexed points, per-corner normals and UVs, and material-indexed triangles. `speedtree_export__export_batch` also accepts `format=xml` with a VFX preset. A native XML with only one merged object cannot establish the ground truth for individual branches.
3. `speedtree_pivot__review_attachments` takes `reconstruction_dir`, `manifest_sha256`, `output_dir` and `decisions`. Each decision specifies an unresolved `id`, the reviewed `parent` and optionally `pivot_cm` as three numbers. The proposed hierarchy is checked for cycles and reordered. Each revised record gives its previous ID. Only approve a parent after actually inspecting the local geometry. The resulting `review.json` retains unresolved entries.
4. `speedtree_pivot__bake_pivot` takes a single `reconstruction_dir` and `output_dir`. `speedtree_pivot__bake_batch` takes up to 16 `reconstruction_dirs` in order and one output directory. One hython and one Blender process handle the batch. Only use `reuse=true` for a known previous output. The worker rechecks source, executable, recipe and output hashes. A mismatch is a refusal. Use another directory for a new generation. A cache hit measures validation time and does not regenerate a tree.
5. Open `Tree.hip` alongside `Tree.bgeo.sc`. Inspect `pp_index`, `pp_parent`, `pp_level`, `pp_axis`, `pp_pivot`, `uv` and `uv2`. The HIP is a cooked geometry inspection scene. The Python worker performs the graph solve and bake. It does not require a proprietary studio HDA.
6. Import `PP_Tree.fbx` into UE with lightmap UV generation disabled. Keep UV0 for the colour map and UV1 for texel centres. The verified EXR uses half-float position plus parent-index bits with a 1024 bias. The TGA stores biased direction and 8-bit extent. Set both to linear, nearest filtering and no mips. Use uncompressed HDR for position and vector displacement for axis. The bake jointly rescales the geometry and pivots when an extent exceeds 2040 cm. Read `sop.mesh_scale` and compensate in actor scale when measured size must be preserved. Do not feed ordinary sRGB data into the position texture.

## Limits and checks

The solver recovers visible parts, not the author's hidden generator graph. It assumes separate woody components. Fused branch junctions, duplicate coplanar geometry, incomplete atlases and ambiguous leaf clusters require review. The full tree is kept in XML. The animation palette merges caps, subordinate cards and deeper levels into their parent for the four-layer UE shader. The FBX bake exports LOD0. Native ST9 keeps authored levels. Explicitly validate lower LODs before using the baked path for a distant forest.

The solver samples the opacity mask within each card and caps the number of support points per carrier. Check very fine foliage against the original atlas. A missing `margin_cm` does not establish a confidence score.

A clean index and triangle audit is necessary but does not prove correct attachment. Verify the tree silhouette, UV orientation, opacity coverage, branch pivots, trunk stability and a static reference region before accepting wind. The labelled review count is a workload estimate, not an accuracy rate. The material uses [Epic's Pivot Painter 2 function](https://dev.epicgames.com/documentation/unreal-engine/pivot-painter-tool-2-0-in-unreal-engine?lang=en-US). See also the [Modeler VFX export options](https://docs.unity.com/en-us/speedtree-modeler/10/vfx-export-options) and [CLI options](https://docs.unity.com/en-us/speedtree-modeler/10/export-from-the-command-line).

## Compact SOP handoff

The headless cooker writes `cooked.npz` with fixed-width numeric positions, triangle indices, normals, two UV layers and material indices. The Blender worker accepts earlier `cooked.json` folders. Geometry validation and post-import UV checks still run. The new handoff module participates in the bake key, so a worker change cannot reuse stale output.

The Blender worker fills mesh buffers in bulk and reimports the FBX to check
UV sets and pivot addresses. It rejects mixed addresses within a triangle
even when the set of UV pairs across the whole mesh is unchanged. Keep the
intermediate files and the bake receipt together for verified reuse.
