"""Recover attachment topology from material-separated FBX surfaces, in centimetres.

No node names, source XML, FBX bones, hierarchy or vertex colours are used for
parent selection. Each connected wood island is a potential rigid part. The
original triangle, normal and UV arrays stay immutable throughout the solve.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree


@dataclass
class Part:
    faces: np.ndarray
    kind: str
    pivot: np.ndarray
    tip: np.ndarray
    parent: int = -1
    depth: int = 0
    gap: float = 0.0
    margin: Optional[float] = 0.0
    warning: str = ""
    atlas_region: Optional[int] = None


@dataclass(frozen=True)
class Buffers:
    xyz: np.ndarray
    uv: np.ndarray
    normals: np.ndarray
    materials: np.ndarray
    names: tuple

    @classmethod
    def read(cls, path):
        with np.load(path, allow_pickle=False) as data:
            out = cls(
                data["points"],
                data["uv"],
                data["normals"],
                data["material"],
                tuple(map(str, data["material_names"])),
            )
        out.validate()
        return out

    def validate(self):
        n = len(self.xyz)
        if (
            not 1 <= n <= 1_000_000
            or self.xyz.shape != (n, 3, 3)
            or self.normals.shape != (n, 3, 3)
            or self.uv.shape != (n, 3, 2)
        ):
            raise ValueError("Invalid per-corner buffers")
        if not all(np.isfinite(buf).all() for buf in (self.xyz, self.normals, self.uv)):
            raise ValueError("Non-finite mesh attribute")
        if (
            self.materials.shape != (n,)
            or self.materials.dtype.kind not in "iu"
            or self.materials.min() < 0
            or self.materials.max() >= len(self.names)
        ):
            raise ValueError("Missing material assignment")
        if np.abs(self.xyz).max() > 65000 or np.abs(self.uv).max() > 1e5:
            raise ValueError("Geometry outside the half-float pivot range")


def islands(points, tolerance_cm=0.001):
    """Weld UV seams only for connectivity. Do not change source vertices."""
    if not 0 < tolerance_cm <= 0.05:
        raise ValueError("Invalid weld tolerance")
    _, remap = np.unique(
        np.rint(points.reshape(-1, 3) / tolerance_cm).astype(np.int64), axis=0, return_inverse=True
    )
    remap = remap.reshape(-1, 3)
    vertices = int(remap.max() + 1)
    graph = coo_matrix(
        (np.ones(remap.size, dtype=np.int32), (remap.ravel(), np.roll(remap, 1, axis=1).ravel())),
        shape=(vertices, vertices),
    )
    count, labels = connected_components(graph, directed=False)
    per_face = labels[remap[:, 0]]
    indices = np.argsort(per_face, kind="stable")
    return np.split(indices, np.cumsum(np.bincount(per_face, minlength=count))[:-1])


def mask_from_image(path, *, separate=False):
    with Image.open(Path(path)) as image:
        if image.width * image.height > 8192**2:
            raise ValueError("Atlas exceeds 8192² pixels")
        if not separate and "A" not in image.getbands():
            raise ValueError("Supply a dedicated opacity mask for a colour map with no alpha")
        alpha = image.convert("L") if separate else image.getchannel("A")
        return np.array(alpha, dtype=np.uint8)


def _axis(points):
    # A robust pair of ring centres, independent of UV seams and face order.
    pts = np.unique(points.reshape(-1, 3), axis=0)
    centred = pts - pts.mean(axis=0)
    _, vec = np.linalg.eigh(centred.T @ centred)
    coord = centred @ vec[:, -1]
    span = max(float(np.ptp(coord)), 0.001)
    ends = [pts[coord <= coord.min() + 0.045 * span], pts[coord >= coord.max() - 0.045 * span]]
    a, b = (p.mean(axis=0) for p in ends)
    # Average across a few sections so strongly curved limbs do not become
    # straight support lines. Use endpoints only for very short twigs.
    n = max(2, min(len(pts) // 3, 36))
    bucket = np.clip(((coord - coord.min()) / span * n).astype(int), 0, n - 1)
    middle = [pts[bucket == i].mean(axis=0) for i in range(1, n - 1) if (bucket == i).any()]
    return np.array([a, *middle, b])


def _tie_wood(mesh, ids):
    if not ids or len(ids) > 4096:
        raise ValueError("Select 1 to 4096 separable woody components")
    axes = [_axis(mesh.xyz[k]) for k in ids]
    height = np.array([np.ptp(mesh.xyz[k, :, 2]) for k in ids])
    root = int(np.argmax(height))
    trunk = axes[root]
    if trunk[0, 2] > trunk[-1, 2]:
        trunk = trunk[::-1]
    output = [Part(ids[root], "trunk", trunk[0], trunk[-1], 0)]
    lines = [trunk]
    if len(ids) == 1:
        output[0].warning = "single_wood_island_check_fused_forks"
        return output, lines
    # Prim growth from an anchored trunk, updating two attachment offers per
    # island. An accepted parent must already be part of the rooted tree.
    tips = np.asarray([line[[0, -1]] for line in axes])
    lengths = np.linalg.norm(tips[:, 0] - tips[:, 1], axis=1)
    remaining = np.ones(len(ids), bool)
    best = np.full(len(ids), np.inf)
    runner_up = best.copy()
    targets = np.zeros((len(ids), 2), int)
    selected = root
    for _ in range(len(ids) - 1):
        remaining[selected] = False
        indices = np.flatnonzero(remaining)
        parent = output[-1]
        support = cKDTree(mesh.xyz[parent.faces].reshape(-1, 3))
        dist = support.query(tips[indices])[0]
        near = dist.argmin(axis=1)
        cost = dist.min(axis=1)
        # Prefer longer supports, but permit an asymmetric fork.
        cost += np.maximum(0.0, lengths[indices] - lengths[selected] * 1.35) * 0.08
        cost += parent.depth * 0.35
        improve = cost < best[indices]
        runner_up[indices] = np.minimum(runner_up[indices], np.maximum(cost, best[indices]))
        targets[indices[improve], 0] = len(output) - 1
        targets[indices[improve], 1] = near[improve]
        best[indices] = np.minimum(cost, best[indices])
        selected = int(indices[np.argmin(best[indices])])
        mother, rev = targets[selected]
        line = axes[selected][::-1] if rev else axes[selected]
        margin = min(1e4, float(runner_up[selected] - best[selected]))
        gap = float(best[selected])
        warning = (
            "wood_gap"
            if gap > max(18, lengths[selected] * 0.22)
            else "ambiguous_fork"
            if margin < max(1.5, gap * 0.15)
            else ""
        )
        part = Part(
            ids[selected],
            "branch",
            line[0],
            line[-1],
            int(mother),
            output[mother].depth + 1,
            gap,
            margin,
            warning,
        )
        output.append(part)
        lines.append(line)
    return output, lines


def _sample_branches(lines):
    support, owners = [], []
    for i, line in enumerate(lines):
        for start, finish in zip(line, line[1:]):
            n = max(1, min(256, int(np.ceil(np.linalg.norm(finish - start) / 3))))
            support.append(np.linspace(start, finish, n, endpoint=False))
            owners.extend([i] * n)
        support.append(line[-1:])
        owners.append(i)
    return cKDTree(np.vstack(support)), np.asarray(owners)


def _weights(divisions):
    return (
        np.array(
            [
                (i, j, divisions - i - j)
                for i in range(divisions + 1)
                for j in range(divisions + 1 - i)
            ],
            dtype=float,
        )
        / divisions
    )


def _visible_samples(mesh, faces, mask, weights, budget):
    """Sample a deterministic cross-section before allocating UV and XYZ buffers."""
    n = len(faces) * len(weights)
    if n <= budget:
        uv = weights @ mesh.uv[faces]
        xyz = weights @ mesh.xyz[faces]
    else:
        indices = np.linspace(0, n - 1, budget, dtype=np.int64)
        subset = faces[indices // len(weights)]
        bary = weights[indices % len(weights)]
        uv = np.einsum("ij,ijk->ik", bary, mesh.uv[subset])
        xyz = np.einsum("ij,ijk->ik", bary, mesh.xyz[subset])
    h, w = mask.shape
    y = np.minimum(((1 - uv[..., 1]) % 1 * h).astype(int), h - 1)
    x = np.minimum((uv[..., 0] % 1 * w).astype(int), w - 1)
    return xyz[mask[y, x] >= 80]


def _support_margin(tree, owners, points, owner, gap, tolerance):
    """Return the nearest *other* owner's margin within the ambiguity radius.

    Samples from one long branch can occupy every initial neighbour slot.
    Expand only unresolved queries, keeping the distance matrix bounded.
    None means no different support was found within the review radius.
    """
    cutoff = gap + tolerance
    best = cutoff
    k = min(4, tree.n)
    while len(points) and k >= 2:
        pending = []
        chunk = max(1, 65536 // k)
        for start in range(0, len(points), chunk):
            group = points[start : start + chunk]
            distance, index = tree.query(group, k=k, distance_upper_bound=best)
            valid = index < tree.n
            rivals = valid & (owners[np.minimum(index, tree.n - 1)] != owner)
            if rivals.any():
                best = min(best, float(distance[rivals].min()))
                if best <= gap:
                    return 0.0
            if k < tree.n:
                more = distance[:, -1] < best
                if more.any():
                    pending.append(group[more])
        if not pending:
            break
        points = np.concatenate(pending)
        k = min(k * 2, tree.n)
    return best - gap if best < cutoff else None


def _leaves(mesh, ids, parts, lines, mask):
    if not ids:
        return
    if sum(map(len, ids)) > 400000 or len(ids) + len(parts) > 30000:
        raise ValueError("Split the canopy into smaller trees before baking")
    tree, owners = _sample_branches(lines)
    weights = _weights(6)
    region_ids = {}
    for faces in ids:
        visible = _visible_samples(mesh, faces, mask, weights, 65536)
        vertices = mesh.xyz[faces].reshape(-1, 3)
        # Fall back only for a completely invisible card. A transparent face
        # on a partially visible card must not select its branch or pivot.
        candidates = visible if len(visible) else vertices
        distance, hit = tree.query(candidates)
        nearest = int(distance.argmin())
        parent = int(owners[hit[nearest]])
        pivot = candidates[nearest]
        gap = float(distance[nearest])
        tip = vertices[np.argmax(np.linalg.norm(vertices - pivot, axis=1))]
        size = float(np.linalg.norm(tip - pivot))
        tolerance = max(0.6, 0.15 * gap)
        margin = None
        if not len(visible):
            warning = "no_visible_texels"
        elif gap > max(15.0, size * 0.45):
            warning = "detached_card"
        else:
            if len(lines) > 1:
                margin = _support_margin(tree, owners, visible, parent, gap, tolerance)
            warning = "ambiguous_card" if margin is not None and margin < tolerance else ""
        tile = mesh.uv[faces].reshape(-1, 2)
        signature = tuple(np.rint(np.r_[tile.min(0), tile.max(0)] * 1024).astype(int))
        region = region_ids.setdefault(signature, len(region_ids))
        parts.append(
            Part(
                faces,
                "card",
                pivot,
                tip,
                parent,
                parts[parent].depth + 1,
                gap,
                margin,
                warning,
                region,
            )
        )


def _project_uv(points, uv, target):
    """Nearest barycentric location for one landmark in each nondegenerate UV island."""
    t = np.asarray(target)
    edges = uv[:, 1:] - uv[:, 0, None, :]
    det = edges[:, 0, 0] * edges[:, 1, 1] - edges[:, 0, 1] * edges[:, 1, 0]
    d = t - uv[:, 0]
    inv = np.divide(1.0, det, out=np.zeros_like(det), where=np.abs(det) > 1e-12)
    b = (d[:, 0] * edges[:, 1, 1] - d[:, 1] * edges[:, 1, 0]) * inv
    c = (edges[:, 0, 0] * d[:, 1] - edges[:, 0, 1] * d[:, 0]) * inv
    w = np.maximum(0, np.stack([1 - b - c, b, c], axis=1))
    w /= w.sum(axis=1, keepdims=True)
    residual = np.linalg.norm((w[..., None] * uv).sum(axis=1) - t, axis=1)
    residual[np.abs(det) < 1e-12] = np.inf
    k = residual.argmin()
    if not np.isfinite(residual[k]):
        return points.mean((0, 1)), float("inf")
    return (w[k, :, None] * points[k]).sum(axis=0), float(residual[k])


def _tile(part, mesh):
    uv = mesh.uv[part.faces].reshape(-1, 2)
    return np.r_[uv.min(0), uv.max(0)]


def _repeat_groups(mesh, parts, first, boxes):
    """Find repeated FBX groups using face order as a hypothesis, never as proof.

    Require the atlas motif to repeat exactly across all carriers, then test
    each attachment in 3D. Shuffled or incomplete input falls back to geometry.
    """
    order = sorted(range(first, len(parts)), key=lambda i: int(parts[i].faces.min()))
    if len(order) < 24:
        return set()
    for n in range(2, 9):
        pattern = [parts[i].atlas_region for i in order[-n:]]
        if len(set(pattern)) < 2:
            continue
        count = 0
        for end in range(len(order), n - 1, -n):
            group = order[end - n : end]
            if sorted(parts[i].atlas_region for i in group) != sorted(pattern):
                break
            count += 1
        if count < 8:
            continue
        samples = order[-count * n :]

        def area(i):
            box = boxes[parts[i].atlas_region]
            return float(np.prod(box[2:] - box[:2]))

        threshold = max(area(i) for i in samples[:n]) * 2.0
        candidates = [
            i
            for i in order[: -count * n]
            if parts[i].kind == "card" and len(parts[i].faces) > 2 and area(i) > threshold
        ]
        # A regular suffix may be interleaved with bare twig cards. The
        # colour atlas review explicitly identifies the live carrier regions.
        if len(candidates) != count:
            continue

        def center(i):
            return mesh.xyz[parts[i].faces].mean((0, 1))

        parent_centres = np.array([center(i) for i in candidates])
        child_centres = np.array([center(i) for i in samples]).reshape(count, n, 3)
        sizes = np.array([np.linalg.norm(parts[i].tip - parts[i].pivot) for i in candidates])
        threshold = np.maximum(1.0, sizes)
        separation = np.linalg.norm(parent_centres - child_centres.mean(1), axis=1)
        # Nearby rows must explain the geometry substantially better than
        # a cyclic shift. A random face permutation cannot pass this test.
        if np.percentile(separation / threshold, 95) > 0.6 or np.median(
            np.linalg.norm(np.roll(parent_centres, 1, axis=0) - child_centres.mean(1), axis=1)
        ) < 1.6 * np.median(separation):
            continue
        resolved = set()
        for j, mother in enumerate(candidates):
            carrier = parts[mother]
            attachments = samples[j * n : (j + 1) * n]
            delta = np.linalg.norm(child_centres[j] - parent_centres[j], axis=1)
            if separation[j] > threshold[j] * 0.7 or delta.max() > threshold[j] * 1.05:
                continue
            surface = mesh.xyz[carrier.faces]
            support = np.concatenate([surface.reshape(-1, 3), surface.mean(1)])
            support_tree = cKDTree(support)
            for index in attachments:
                p = parts[index]
                if p.kind != "card":
                    continue
                pts = mesh.xyz[p.faces].reshape(-1, 3)
                dist = support_tree.query(pts)[0]
                p.pivot = pts[dist.argmin()]
                p.tip = pts[np.linalg.norm(pts - p.pivot, axis=1).argmax()]
                p.gap = float(dist.min())
                p.margin = None  # the spatial check validates a repeated template
                p.parent = mother
                p.depth = carrier.depth + 1
                p.kind = "subcard"
                p.warning = "subcard_gap" if p.gap > threshold[j] * 0.42 else ""
                resolved.add(index)
        return resolved
    return set()


def _anchor_cards(mesh, parts, first, landmarks, slot):
    """Attach atlas subcards to their spatially matching carrier, not the trunk.

    An atlas cell can recur many times. Matching uses the same UV landmark on
    both surfaces, then measures 3D distance and the runner-up before attaching.
    """
    groups = {}
    for index in range(first, len(parts)):
        part = parts[index]
        groups.setdefault(part.atlas_region, []).append(index)
    boxes = {key: _tile(parts[index[0]], mesh) for key, index in groups.items()}
    sizes = {key: float(np.prod(box[2:] - box[:2])) for key, box in boxes.items()}
    for key, group in groups.items():
        rect = boxes[key]
        for hint in landmarks:
            u, v = hint["match_uv"]
            if hint["slot"] != slot or not (rect[0] <= u <= rect[2] and rect[1] <= v <= rect[3]):
                continue
            for i in group:
                part = parts[i]
                if hint["kind"] == "cap":
                    part.kind = "cap"
                    continue
                if hint["kind"] in ("bare", "carrier"):
                    part.kind = hint["kind"]
                xyz = mesh.xyz[part.faces]
                pivot, err = _project_uv(xyz, mesh.uv[part.faces], hint["base_uv"])
                if err > 0.024:
                    continue
                part.pivot = pivot
                coords = xyz.reshape(-1, 3)
                part.tip = coords[np.linalg.norm(coords - pivot, axis=1).argmax()]
            break
    recovered = _repeat_groups(mesh, parts, first, boxes)
    for key in sorted(groups, key=sizes.get, reverse=True):
        if set(groups[key]).issubset(recovered):
            continue
        rect = boxes[key]
        # Only match a repeated complete atlas island for a repeated subregion.
        choices = [
            k
            for k in groups
            if len(groups[k]) >= 2
            and len(groups[key]) >= 2
            and sizes[key] < 0.45 * sizes[k]
            and (rect[:2] >= boxes[k][:2] - 0.003).all()
            and (rect[2:] <= boxes[k][2:] + 0.003).all()
        ]
        if not choices:
            continue
        carrier = max(choices, key=sizes.get)
        if parts[groups[carrier][0]].kind == "cap":
            continue
        uv = (rect[:2] + rect[2:]) * 0.5

        def landmark(i):
            ids = parts[i].faces
            return _project_uv(mesh.xyz[ids], mesh.uv[ids], uv)[0]

        anchors = np.asarray([landmark(i) for i in groups[carrier]])
        query = np.asarray([landmark(i) for i in groups[key]])
        distances, lookup = cKDTree(anchors).query(query, k=2)
        for j, index in enumerate(groups[key]):
            part = parts[index]
            if index in recovered or part.kind in ("cap", "carrier", "bare"):
                continue
            closest, second = distances[j]
            mother = groups[carrier][lookup[j, 0]]
            branch = parts[mother]
            extent = float(np.linalg.norm(branch.tip - branch.pivot))
            if closest > max(10.0, extent * 0.5):
                continue
            part.parent = mother
            part.depth = branch.depth + 1
            part.gap = float(closest)
            part.margin = float(second - closest)
            part.kind = "subcard"
            part.warning = "ambiguous_subcard" if part.margin < max(1.0, 0.25 * closest) else ""
            part.pivot = query[j]
            vertices = mesh.xyz[part.faces].reshape(-1, 3)
            part.tip = vertices[np.linalg.norm(vertices - part.pivot, axis=1).argmax()]


def _support_cards(mesh, parts, masks):
    """Locate visible attachment surfaces on a separate woody twig atlas.

    Only use explicit carrier hints. A leaf on a different material can be
    mounted on a textured twig even if that twig is not cylindrical geometry.
    """

    carrier_ids = [i for i, part in enumerate(parts) if part.kind == "carrier"]
    if not carrier_ids:
        return
    per_carrier = min(16384, 1048576 // len(carrier_ids))
    carrier_weights = _weights(32)
    card_weights = _weights(10)
    carriers = []
    for i in carrier_ids:
        faces = parts[i].faces
        mask = masks[int(mesh.materials[faces[0]])]
        pts = _visible_samples(mesh, faces, mask, carrier_weights, per_carrier)
        if len(pts):
            carriers.append((i, pts))
    if not carriers:
        return
    points = np.concatenate([v for _, v in carriers])
    owners = np.concatenate([np.full(len(v), k) for k, v in carriers])
    kd = cKDTree(points)
    for part in parts:
        if part.kind != "card" or part.warning != "detached_card":
            continue
        mask = masks[int(mesh.materials[part.faces[0]])]
        points = _visible_samples(mesh, part.faces, mask, card_weights, 16384)
        if not len(points):
            continue
        d, idx = kd.query(points)
        row = int(np.argmin(d))
        gap = float(d[row])
        mother = int(owners[idx[row]])
        if gap > 0.6 * part.gap or gap > max(5.0, np.linalg.norm(part.tip - part.pivot) * 0.3):
            continue
        margin = None
        if len(carriers) > 1:
            margin = _support_margin(kd, owners, points, mother, gap, max(1.0, gap * 0.3))
        part.parent = mother
        part.pivot = points[row]
        part.tip = points[np.linalg.norm(points - points[row], axis=1).argmax()]
        part.gap = gap
        part.margin = margin
        if np.linalg.norm(part.tip - part.pivot) < 0.01:
            v = mesh.xyz[part.faces].reshape(-1, 3)
            part.tip = v[np.linalg.norm(v - part.pivot, axis=1).argmax()]
        part.warning = (
            "ambiguous_card" if margin is not None and margin < max(1.0, gap * 0.3) else ""
        )


def _order(parts):
    # A parent may have appeared later in the FBX. Renumber in topological
    # order and keep face ownership stable.
    for i, part in enumerate(parts[1:], 1):
        seen = {i}
        p = part.parent
        while p:
            if p in seen or not 0 <= p < len(parts):
                raise ValueError("Attachment cycle or missing parent")
            seen.add(p)
            p = parts[p].parent
        part.depth = len(seen)
    order = sorted(range(len(parts)), key=lambda i: parts[i].depth)
    table = {old: new for new, old in enumerate(order)}
    for part in parts:
        part.parent = table[part.parent]
    return [parts[old] for old in order]


def reconstruct(mesh, wood_slots, alpha_by_slot, landmarks=()):
    mesh.validate()
    if not wood_slots or set(wood_slots) & set(alpha_by_slot):
        raise ValueError("Specify disjoint wood and foliage slots")
    wood, leaves = [], {}
    for slot in np.unique(mesh.materials):
        faces = np.flatnonzero(mesh.materials == slot)
        groups = [faces[g] for g in islands(mesh.xyz[faces])]
        if slot in wood_slots:
            wood.extend(groups)
        elif slot in alpha_by_slot:
            leaves[int(slot)] = groups
        else:
            raise ValueError(f"No reviewed material assignment for slot {slot}")
    parts, lines = _tie_wood(mesh, wood)
    for slot, groups in leaves.items():
        first = len(parts)
        _leaves(mesh, groups, parts, lines, alpha_by_slot[slot])
        _anchor_cards(mesh, parts, first, landmarks, slot)
    _support_cards(mesh, parts, alpha_by_slot)
    if len(parts) > 30000:
        raise ValueError("Split the mesh into smaller trees before reconstruction")
    parts = _order(parts)
    check_tree(parts, len(mesh.xyz))
    return parts


def check_tree(parts, face_count):
    if not parts or len(parts) > 30000 or parts[0].parent != 0 or parts[0].depth != 0:
        raise ValueError("A single root is required")
    assigned = np.concatenate([p.faces for p in parts])
    if not np.array_equal(np.sort(assigned), np.arange(face_count)):
        raise ValueError("Every triangle needs exactly one owner")
    for i, part in enumerate(parts):
        if (
            i
            and not (0 <= part.parent < i and parts[part.parent].depth + 1 == part.depth)
            or not len(part.faces)
            or not np.isfinite([part.pivot, part.tip]).all()
        ):
            raise ValueError("Invalid parent, pivot or orientation")
