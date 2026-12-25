"""Naive Next-Fit shelf packer starter baseline."""

from __future__ import annotations


def pack(bin_width: int, items: list[tuple[int, int]]) -> list[tuple[int, int, bool]]:
    """Place rectangles left-to-right on horizontal shelves in input order."""
    placements: list[tuple[int, int, bool]] = []
    cur_x = 0
    cur_y = 0
    shelf_h = 0

    for w, h in items:
        rotated = False
        if w > bin_width and h <= bin_width:
            w, h = h, w
            rotated = True
        if cur_x + w > bin_width:
            cur_x = 0
            cur_y += shelf_h
            shelf_h = 0
        placements.append((cur_x, cur_y, rotated))
        cur_x += w
        if h > shelf_h:
            shelf_h = h

    return placements
