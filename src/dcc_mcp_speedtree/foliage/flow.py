"""High-level, non-interactive FBX to SpeedTreeRaw reconstruction."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from dcc_mcp_core.cancellation import check_cancelled

from ..export import fingerprint


def host_executable(variable, names):
    raw = os.environ.get(variable)
    if not raw:
        raise ValueError(f"Operator configuration {variable} is required")
    host = Path(raw).resolve(strict=True)
    if not host.is_file() or host.name.lower() not in names:
        raise ValueError(f"Unexpected {variable} executable")
    return host


def headless(argv, timeout):
    # Only adapter-owned worker scripts are launched. No user script arguments.
    env = os.environ.copy()
    # Houdini DLL/plugin lookup must not leak into a Blender or Modeler run.
    if Path(argv[0]).name.lower() in ("hython.exe", "hython"):
        install = Path(argv[0]).parent.parent
        env["HFS"] = str(install)
        env["PATH"] = str(install / "bin") + os.pathsep + env.get("PATH", "")
    else:
        env.pop("HFS", None)
    res = subprocess.run(
        [str(arg) for arg in argv],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        check=False,
        shell=False,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if res.returncode != 0:
        detail = res.stdout[-1000:] + res.stderr[-1000:]
        raise RuntimeError(
            f"Background geometry worker failed ({res.returncode}): "
            + detail.decode("utf8", "replace")[-1000:]
        )


def _images(folder, bindings, mesh):
    from PIL import Image

    from .reconstruct import mask_from_image

    wood, atlas, maps = [], {}, [{} for _ in mesh.names]
    seen = set()
    for binding in bindings:
        slot = binding["slot"]
        if type(slot) is not int or not 0 <= slot < len(maps) or slot in seen:
            raise ValueError("Expected exactly one binding for each material slot")
        seen.add(slot)
        role = binding["kind"]
        if role not in ("wood", "foliage"):
            raise ValueError("Each slot must represent wood or foliage")
        color = Path(binding["color"]).resolve(strict=True)
        if color.suffix.lower() not in (".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff"):
            raise ValueError("Unsupported colour atlas")
        with Image.open(color) as image:
            size = image.size
            if image.width * image.height > 8192**2:
                raise ValueError("Texture exceeds pixel budget")
            image.verify()
        name = f"Tree_{slot}_Color{color.suffix.lower()}"
        shutil.copyfile(color, folder / name)
        # verify() can accept a truncated stream. Decode the actual bundled bytes.
        with Image.open(folder / name) as copied:
            if copied.size != size:
                raise ValueError("Colour atlas changed while copying")
            copied.load()
        maps[slot]["Color"] = name
        if role == "wood":
            wood.append(slot)
        else:
            separate = binding.get("opacity")
            mask = mask_from_image(separate or folder / name, separate=bool(separate))
            if size != (mask.shape[1], mask.shape[0]):
                raise ValueError("Resample opacity into colour UV space first")
            atlas[slot] = mask
            mask_name = f"Tree_{slot}_Opacity.png"
            Image.fromarray(mask).save(folder / mask_name)
            maps[slot]["Opacity"] = mask_name
    if len(seen) != len(maps):
        raise ValueError("Unmapped material slot")
    return wood, atlas, maps


def reconstruct_tree(fbx_path, output_dir, materials, landmarks=None):
    from .reconstruct import Buffers, reconstruct
    from .writer import save_tree

    source = Path(fbx_path).resolve(strict=True)
    if (
        source.suffix.lower() != ".fbx"
        or not source.is_file()
        or not 0 < source.stat().st_size <= 512 * 1024**2
    ):
        raise ValueError("Expected one bounded FBX file")
    if not 1 <= len(materials) <= 32 or len(landmarks or []) > 128:
        raise ValueError("Too many material or atlas hints")
    for hint in landmarks or []:
        if (
            not isinstance(hint, dict)
            or hint.get("kind") not in ("cap", "twig", "bare", "carrier")
            or type(hint.get("slot")) is not int
            or not 0 <= hint["slot"] < len(materials)
        ):
            raise ValueError("Invalid atlas hint")
        for name in ("match_uv", "base_uv"):
            if name == "base_uv" and hint["kind"] == "cap":
                continue
            point = hint.get(name)
            if (
                not isinstance(point, (list, tuple))
                or len(point) != 2
                or not all(type(v) in (int, float) and 0 <= v <= 1 for v in point)
            ):
                raise ValueError(f"Expected normalized {name} for {hint['kind']}")
    host = host_executable("DCC_MCP_SPEEDTREE_BLENDER", {"blender", "blender.exe"})
    directory = Path(output_dir).resolve()
    directory.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    identity = fingerprint(source)
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        buffers = Path(scratch) / "mesh.npz"
        headless(
            [
                host,
                "--background",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "4",
                "--python",
                Path(__file__).with_name("blender_read.py"),
                "--",
                source,
                buffers,
            ],
            180,
        )
        check_cancelled()
        mesh = Buffers.read(buffers)
    wood, atlas, maps = _images(directory, materials, mesh)
    loaded = time.monotonic()
    check_cancelled()
    parts = reconstruct(mesh, wood, atlas, landmarks or ())
    check_cancelled()
    solved = time.monotonic()
    options = {
        "material_slots": list(mesh.names),
        "wood": wood,
        "landmarks": landmarks or [],
        "source": "fbx_and_maps",
        "human_review_required": any(p.warning for p in parts),
    }
    report = save_tree(directory, mesh, parts, maps, source, options)
    if fingerprint(source) != identity:
        raise ValueError("Source changed during reconstruction")
    report["timing_ms"] = {
        "read_and_maps": round((loaded - start) * 1000, 2),
        "solve": round((solved - loaded) * 1000, 2),
        "serialize_check": round((time.monotonic() - solved) * 1000, 2),
        "total": round((time.monotonic() - start) * 1000, 2),
    }
    path = directory / "manifest.json"
    check_cancelled()
    with path.open("x", encoding="utf8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False, ensure_ascii=False)
    return {**report, "manifest_path": str(path), "manifest_sha256": fingerprint(path)["sha256"]}


def _manifest_snapshot(folder):
    path = folder / "manifest.json"
    if path.is_symlink():
        raise ValueError("Unexpected manifest link")
    with path.open("rb") as stream:
        raw = stream.read(2 * 1024**2 + 1)
    if len(raw) > 2 * 1024**2:
        raise ValueError("Oversized reconstruction manifest")
    report = json.loads(raw)
    if report.get("schema") != "dcc-buddy.foliage.v1":
        raise ValueError("Unknown reconstruction")
    inventory = report.get("resources", {})
    if not {"Tree.xml", "attachments.json", "review.json"} <= set(inventory) or len(inventory) > 80:
        raise ValueError("Incomplete reconstruction inventory")
    return report, {"size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _identity(folder):
    report, identity = _manifest_snapshot(folder)
    _verify(folder, report["resources"])
    return identity


def _verify(folder, files):
    for name, expected in files.items():
        path = folder / name
        if (
            Path(name).name != name
            or "/" in name
            or "\\" in name
            or ":" in name
            or path.is_symlink()
            or not path.is_file()
            or path.resolve().parent != folder
            or path.stat().st_size > 512 * 1024**2
            or fingerprint(path) != expected
        ):
            raise ValueError("Changed, missing or out-of-bundle file")


def _cache_key(sources, blender, houdini):
    from importlib.metadata import version

    return {
        "dependencies": {name: version(name) for name in ("Pillow", "numpy", "OpenEXR")},
        "decoder": fingerprint(Path(__file__).parent.parent / "raw_xml.py"),
        "sources": [_identity(folder) for folder in sources],
        "blender": fingerprint(blender),
        "houdini": fingerprint(houdini),
        "pipeline": {
            name: fingerprint(Path(__file__).with_name(name))
            for name in (
                "flow.py",
                "pivot.py",
                "houdini_bake.py",
                "cooked_io.py",
                "blender_read.py",
                "blender_write.py",
                "textures.py",
            )
        },
    }


def _finish(folder, target, expected):
    from .textures import pack_folder

    manifest, actual = _manifest_snapshot(folder)
    if actual != expected:
        raise ValueError("Reconstruction changed before finalization")
    packed = pack_folder(target)
    for name, identity in manifest["resources"].items():
        if not name.startswith("Tree_") or Path(name).suffix.lower() not in (
            ".png",
            ".jpg",
            ".jpeg",
            ".tga",
            ".tif",
            ".tiff",
        ):
            continue
        _verify(folder, {name: identity})
        shutil.copyfile(folder / name, target / name)
        _verify(target, {name: identity})
    fbx = json.loads((target / "fbx.json").read_text(encoding="utf8"))
    sop = json.loads((target / "houdini.json").read_text(encoding="utf8"))
    if not fbx["faces"] == sop["triangles"] == manifest["geometry"]["triangles"]:
        raise ValueError("Triangle count changed during bake")
    return {
        "schema": "dcc-buddy.pivot-bake.v1",
        "textures": packed,
        "geometry": fbx,
        "sop": sop,
        "review_pending": manifest["review_count"],
        "source": manifest["input"],
        "files": {p.name: fingerprint(p) for p in sorted(target.iterdir()) if p.is_file()},
    }


def _recover(target, key):
    path = target / "batch.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024**2:
        raise ValueError("Existing folder is not a complete verified bake")
    batch = json.loads(path.read_text(encoding="utf8"))
    if (
        batch.get("schema") != "dcc-buddy.pivot-batch.v1"
        or batch.get("key") != key
        or len(batch["trees"]) != len(key["sources"])
    ):
        raise ValueError("Recipe or sources changed. Select a fresh output directory")
    for i, receipt in enumerate(batch["trees"], 1):
        folder = target / f"tree_{i:02d}"
        if folder.is_symlink() or folder.resolve().parent != target:
            raise ValueError("Invalid batch member path")
        _verify(folder, {"bake.json": receipt})
        bake = json.loads((folder / "bake.json").read_text(encoding="utf8"))
        required = {
            "PP_Tree.fbx",
            "Tree.bgeo.sc",
            "Tree.hip",
            "PP_PivotPos_ParentIndexInt.exr",
            "PP_XVector_XExtent.tga",
        }
        if not required <= set(bake["files"]) or not bake["textures"]["verified_parents"]:
            raise ValueError("Incomplete pivot resources")
        _verify(folder, bake["files"])
    return batch


def bake_pivot(reconstruction_dir, output_dir):
    """A single tree uses the same workers and verification as a batch."""
    folder = Path(reconstruction_dir).resolve(strict=True)
    target = Path(output_dir).resolve()
    if folder in target.parents or target in folder.parents or target == folder:
        raise ValueError("Keep the bake separate from the reconstruction")
    identity = _identity(folder)
    target.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    blender, houdini = _bake_hosts()
    durations = _workers([folder], [target], blender, houdini)
    result = _finish(folder, target, identity)
    if _identity(folder) != identity:
        raise ValueError("Input changed during bake")
    check_cancelled()
    result["timing_ms"] = {**durations, "total": round((time.monotonic() - started) * 1000, 1)}
    with (target / "bake.json").open("x", encoding="utf8") as stream:
        json.dump(result, stream, indent=2)
    return {**result, "manifest_path": str(target / "bake.json")}


def _bake_hosts():
    blender = host_executable("DCC_MCP_SPEEDTREE_BLENDER", {"blender", "blender.exe"})
    houdini = host_executable("DCC_MCP_SPEEDTREE_HYTHON", {"hython", "hython.exe"})
    return blender, houdini


def _workers(sources, targets, blender, houdini):
    import sysconfig

    start = time.monotonic()
    check_cancelled()
    headless(
        [
            houdini,
            Path(__file__).with_name("houdini_bake.py"),
            sysconfig.get_path("purelib"),
            *[path for pair in zip(sources, targets) for path in pair],
        ],
        360 + len(sources) * 30,
    )
    cooked = time.monotonic()
    check_cancelled()
    headless(
        [
            blender,
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "4",
            "--python",
            Path(__file__).with_name("blender_write.py"),
            "--",
            *targets,
        ],
        120 + len(targets) * 10,
    )
    check_cancelled()
    return {
        "houdini_with_startup": round((cooked - start) * 1000, 1),
        "blender_with_startup": round((time.monotonic() - cooked) * 1000, 1),
    }


def bake_batch(reconstruction_dirs, output_dir, reuse=False):
    start = time.monotonic()
    if not isinstance(reconstruction_dirs, list) or not 1 <= len(reconstruction_dirs) <= 16:
        raise ValueError("Expected one to sixteen tree directories")
    sources = [Path(folder).resolve(strict=True) for folder in reconstruction_dirs]
    target = Path(output_dir).resolve()
    if len(set(sources)) != len(sources) or any(
        target == p or target in p.parents or p in target.parents for p in sources
    ):
        raise ValueError("Use separate input and output directories")
    blender, houdini = _bake_hosts()
    if not isinstance(reuse, bool):
        raise ValueError("Reuse must be explicitly boolean")
    key = _cache_key(sources, blender, houdini)
    hit = target.exists() and reuse is True
    if hit:
        batch = _recover(target, key)
    else:
        target.mkdir(parents=True, exist_ok=False)
        outputs = [target / f"tree_{i + 1:02d}" for i in range(len(sources))]
        for dest in outputs:
            dest.mkdir()
        durations = _workers(sources, outputs, blender, houdini)
        receipts = []
        for folder, out, expected in zip(sources, outputs, key["sources"]):
            check_cancelled()
            result = _finish(folder, out, expected)
            check_cancelled()
            with (out / "bake.json").open("x", encoding="utf8") as stream:
                json.dump(result, stream, indent=2)
            receipts.append(fingerprint(out / "bake.json"))
        if _cache_key(sources, blender, houdini) != key:
            raise ValueError("Source or worker changed during batch")
        check_cancelled()
        batch = {
            "schema": "dcc-buddy.pivot-batch.v1",
            "key": key,
            "trees": receipts,
            "workers_ms": durations,
        }
        with (target / "batch.json").open("x", encoding="utf8") as s:
            json.dump(batch, s, indent=2)
        _recover(target, key)
    return {
        "count": len(sources),
        "verified": True,
        "cache_hit": hit,
        "cook_workers": 0 if hit else 1,
        "manifest_path": str(target / "batch.json"),
        "timing_ms": round((time.monotonic() - start) * 1000, 1),
    }
