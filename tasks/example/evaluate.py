"""Evaluator for the 2D Strip Rectangle Packing starter benchmark (stdlib-only, <1s)."""

from __future__ import annotations

import importlib.util
import json
import random
import struct
import time
import zlib
from pathlib import Path
from types import ModuleType

from autoclimb import RenderFiles, Result, Split


def _load_module(candidate: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("_rect_pack_cand", candidate)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load candidate module: {candidate}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_instances(split: Split) -> dict[str, tuple[int, list[tuple[int, int]]]]:
    offset = 0 if split == "official" else 10_000

    def rng(i: int) -> random.Random:
        return random.Random(2026 + offset + i * 97)

    def gen(idx: int, n: int, w_range: tuple[int, int], h_range: tuple[int, int]) -> list[tuple[int, int]]:
        r = rng(idx)
        return [(r.randint(*w_range), r.randint(*h_range)) for _ in range(n)]

    r_bi = rng(5)
    bimodal = [
        (r_bi.randint(28, 48), r_bi.randint(28, 48)) if i < 18 else (r_bi.randint(6, 16), r_bi.randint(6, 16))
        for i in range(90)
    ]
    r_bi.shuffle(bimodal)

    r_ext = rng(4)
    extreme = [
        (r_ext.randint(35, 65), r_ext.randint(4, 10)) if i % 2 == 0 else (r_ext.randint(4, 10), r_ext.randint(35, 65))
        for i in range(70)
    ]

    r_stair = rng(6)
    staircase = [(4 + (i % 25) * 2, 4 + ((i * 7) % 25) * 2) for i in range(80)]
    r_stair.shuffle(staircase)

    return {
        "square_mixed": (100, gen(1, 80, (8, 36), (8, 36))),
        "tall_slabs": (100, gen(2, 70, (6, 22), (24, 58))),
        "small_tiles": (100, gen(3, 140, (5, 18), (5, 18))),
        "aspect_extreme": (100, extreme),
        "bimodal": (100, bimodal),
        "staircase": (100, staircase),
        "narrow_strip": (60, gen(7, 75, (6, 32), (6, 30))),
        "dense_random": (120, gen(8, 110, (7, 42), (7, 42))),
    }


def _verify_packing(
    bin_width: int,
    items: list[tuple[int, int]],
    placements: object,
) -> tuple[float | None, str | None]:
    if not isinstance(placements, (list, tuple)) or len(placements) != len(items):
        return None, f"expected {len(items)} placements, got {type(placements).__name__}"

    boxes: list[tuple[int, int, int, int]] = []
    total_area = 0
    max_y = 0

    for idx, ((w, h), pl) in enumerate(zip(items, placements, strict=True)):
        if not isinstance(pl, (list, tuple)) or len(pl) != 3:
            return None, f"placement[{idx}] must be a 3-tuple (x, y, rotated)"
        x, y, rot = pl
        if not isinstance(x, int) or isinstance(x, bool) or not isinstance(y, int) or isinstance(y, bool):
            return None, f"placement[{idx}] coordinates must be ints"
        if not isinstance(rot, bool):
            return None, f"placement[{idx}] rotated flag must be bool"
        ew, eh = (h, w) if rot else (w, h)
        if x < 0 or y < 0 or x + ew > bin_width:
            return None, f"placement[{idx}] out of bounds: x={x}, y={y}, size=({ew},{eh}), bin_width={bin_width}"
        boxes.append((x, y, x + ew, y + eh))
        total_area += ew * eh
        if y + eh > max_y:
            max_y = y + eh

    # Sweep-line overlap check sorted by x0
    order = sorted(range(len(boxes)), key=lambda i: boxes[i][0])
    for pos_a, i in enumerate(order):
        ax0, ay0, ax1, ay1 = boxes[i]
        for pos_b in range(pos_a + 1, len(order)):
            j = order[pos_b]
            bx0, by0, bx1, by1 = boxes[j]
            if bx0 >= ax1:
                break
            if ay0 < by1 and by0 < ay1:
                return None, f"items {i} and {j} overlap: {boxes[i]} vs {boxes[j]}"

    if max_y <= 0:
        return None, "invalid makespan height <= 0"
    eff = 100.0 * total_area / (bin_width * max_y)
    return eff, None


def check(candidate: Path) -> str | None:
    """Fast local pre-flight check on a tiny 12-item instance (0 budget)."""
    mod = _load_module(candidate)
    if not hasattr(mod, "pack") or not callable(mod.pack):
        return "solution.py must define pack(bin_width, items)"
    tiny_items = [(10, 12), (8, 5), (15, 7), (6, 14), (9, 9), (12, 4), (7, 11), (5, 5), (14, 6), (8, 8), (11, 3), (6, 9)]
    placements = mod.pack(30, list(tiny_items))
    _, err = _verify_packing(30, tiny_items, placements)
    return err


def evaluate(candidate: Path, output_dir: Path, split: Split = "official") -> Result:
    """Evaluate `pack()` across 8 deterministic strip-packing instances."""
    if split not in ("official", "held_out"):
        return Result.failure(f"unknown split: {split}")
    mod = _load_module(candidate)
    instances = _make_instances(split)
    per_case: dict[str, float] = {}
    layouts = {}
    t0 = time.monotonic()

    for name, (bin_width, items) in instances.items():
        placements = mod.pack(bin_width, list(items))
        eff, err = _verify_packing(bin_width, items, placements)
        if err is not None or eff is None:
            return Result.failure(f"instance '{name}': {err}")
        per_case[name] = round(eff, 4)
        layouts[name] = (bin_width, items, placements, per_case[name])

    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    (output_dir / "layouts.json").write_text(json.dumps(layouts), encoding="utf-8")
    score = sum(per_case.values()) / len(per_case)
    return Result.success(
        score=round(score, 4),
        metrics={
            "min_eff": round(min(per_case.values()), 4),
            "max_eff": round(max(per_case.values()), 4),
            "elapsed_ms": elapsed_ms,
        },
        per_case=per_case,
    )


def render(candidate: Path, output_dir: Path, render_dir: Path) -> RenderFiles:
    """Draw the exact graded layouts, weakest first, without rerunning pack()."""
    layouts = json.loads((output_dir / "layouts.json").read_text(encoding="utf-8"))
    files = {}
    for name, (width, items, placements, score) in sorted(layouts.items(), key=lambda kv: kv[1][-1]):
        boxes = []
        for (w, h), (x, y, rotated) in zip(items, placements, strict=True):
            boxes.append((x, y, h, w) if rotated else (x, y, w, h))
        filename = f"{name}.png"
        (render_dir / filename).write_bytes(_packing_png(width, boxes))
        files[f"{name} · {score:.2f}%"] = filename
    return files


def _packing_png(width: int, boxes: list[tuple[int, int, int, int]]) -> bytes:
    """Indexed PNG: the same item has the same color across trials."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    height = max(y + h for _, y, _, h in boxes)
    # Bound image size even if a candidate leaves very large gaps.
    scale = min(3.0, 3000 / height)
    rows = [bytearray(width * 3) for _ in range(max(1, round(height * scale)))]
    palette = bytes.fromhex("0d1117 51b7b3 85a8ef ecb966 b9a4ee 64c28d ee9177")
    for i, (x, y, w, h) in enumerate(boxes):
        fill = bytes([1 + i % 6]) * (3 * w - 1)
        for row in range(round(y * scale), round((y + h) * scale) - 1):
            rows[row][x * 3 : (x + w) * 3 - 1] = fill
    header = struct.pack(">IIBBBBB", width * 3, len(rows), 8, 3, 0, 0, 0)
    pixels = b"".join(b"\x00" + row for row in reversed(rows))
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"PLTE", palette)
        + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")
    )
