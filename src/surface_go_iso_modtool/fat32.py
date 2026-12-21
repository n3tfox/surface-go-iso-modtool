"""Minimal FAT32 formatter for a small EFI System Partition.

Only what this tool needs: 8.3 names, nested directories, regular files.
No long filenames, no timestamps beyond a fixed date.
"""

from __future__ import annotations

import struct

SECTOR = 512
CLUSTER_SECTORS = 1  # 512-byte clusters: a 256 MiB volume with larger
# clusters falls below the FAT32 minimum cluster count (65525) and
# some firmware FAT drivers reject it. This matches mkfs.fat output
# for this size, which is known to boot on Surface Go.
RESERVED_SECTORS = 32
NUM_FATS = 2


def _fat_name(name: str) -> bytes:
    """Encode one path component as an 11-byte 8.3 directory name."""
    if "." in name:
        stem, ext = name.rsplit(".", 1)
    else:
        stem, ext = name, ""
    stem = stem.upper()[:8].ljust(8)
    ext = ext.upper()[:3].ljust(3)
    return (stem + ext).encode("ascii")


class _Node:
    def __init__(self, name: str, data: bytes | None = None):
        self.name = name
        self.data = data  # None means directory
        self.children: dict[str, _Node] = {}
        self.first_cluster = 0

    @property
    def is_dir(self) -> bool:
        return self.data is None


def build_fat32(size_bytes: int, label: str, files: dict[str, bytes]) -> bytes:
    """Return a FAT32 filesystem image containing ``files``.

    ``files`` maps slash-separated paths (8.3-safe components) to contents.
    """
    total_sectors = size_bytes // SECTOR
    root = _Node("")
    for path, data in sorted(files.items()):
        parts = [p for p in path.split("/") if p]
        node = root
        for part in parts[:-1]:
            node = node.children.setdefault(part, _Node(part))
        node.children[parts[-1]] = _Node(parts[-1], data)

    # Lay out clusters: root directory first, then depth-first.
    cluster_size = SECTOR * CLUSTER_SECTORS
    fat_entries: list[int] = [0x0FFFFFF8, 0xFFFFFFFF]  # reserved clusters 0, 1
    data_clusters: list[bytes] = []

    def alloc(payload: bytes) -> int:
        first = len(fat_entries)
        count = max(1, -(-len(payload) // cluster_size))
        for i in range(count):
            chunk = payload[i * cluster_size : (i + 1) * cluster_size]
            data_clusters.append(chunk.ljust(cluster_size, b"\x00"))
            fat_entries.append(first + i + 1 if i < count - 1 else 0x0FFFFFFF)
        return first

    def dir_bytes(node: _Node, parent_cluster: int) -> bytes:
        out = bytearray()
        if node is root:
            entry = bytearray(32)
            entry[0:11] = label.upper()[:11].ljust(11).encode("ascii")
            entry[11] = 0x08  # volume label
            out += entry
        if node is not root:
            for name, cluster in ((".", node.first_cluster), ("..", parent_cluster)):
                entry = bytearray(32)
                entry[0:11] = name.ljust(11).encode("ascii")
                entry[11] = 0x10
                struct.pack_into("<H", entry, 20, cluster >> 16)
                struct.pack_into("<H", entry, 26, cluster & 0xFFFF)
                out += entry
        for child in node.children.values():
            entry = bytearray(32)
            entry[0:11] = _fat_name(child.name)
            entry[11] = 0x10 if child.is_dir else 0x20
            struct.pack_into("<H", entry, 20, child.first_cluster >> 16)
            struct.pack_into("<H", entry, 26, child.first_cluster & 0xFFFF)
            struct.pack_into("<I", entry, 28, 0 if child.is_dir else len(child.data or b""))
            out += entry
        return bytes(out)

    # Two passes: reserve clusters for every node, then fill directory data.
    ordered: list[tuple[_Node, _Node | None]] = []

    def walk(node: _Node, parent: _Node | None) -> None:
        ordered.append((node, parent))
        for child in node.children.values():
            walk(child, node)

    walk(root, None)
    payloads: dict[int, bytes] = {}
    for node, _parent in ordered:
        if node.is_dir:
            # Directory size depends on child count only, known up front.
            approx = 32 * (len(node.children) + (1 if node is root else 2))
            node.first_cluster = alloc(b"\x00" * approx)
        else:
            node.first_cluster = alloc(node.data or b"")
    # Rewrite directory clusters now that every first_cluster is known.
    for node, parent in ordered:
        if node.is_dir:
            content = dir_bytes(node, parent.first_cluster if parent else 0)
            start = node.first_cluster - 2
            count = max(1, -(-len(content) // cluster_size))
            for i in range(count):
                chunk = content[i * cluster_size : (i + 1) * cluster_size]
                data_clusters[start + i] = chunk.ljust(cluster_size, b"\x00")

    fat_sectors = -(-len(fat_entries) * 4 // SECTOR)
    # FAT must cover the whole volume, not just used clusters.
    data_sectors = total_sectors - RESERVED_SECTORS - NUM_FATS * fat_sectors
    while fat_sectors * SECTOR // 4 < data_sectors // CLUSTER_SECTORS + 2:
        fat_sectors += 1
        data_sectors = total_sectors - RESERVED_SECTORS - NUM_FATS * fat_sectors
    fat = bytearray(fat_sectors * SECTOR)
    for i, value in enumerate(fat_entries):
        struct.pack_into("<I", fat, i * 4, value)

    boot = bytearray(SECTOR)
    boot[0:3] = b"\xeb\x58\x90"
    boot[3:11] = b"MSWIN4.1"
    struct.pack_into("<H", boot, 11, SECTOR)  # bytes per sector
    boot[13] = CLUSTER_SECTORS
    struct.pack_into("<H", boot, 14, RESERVED_SECTORS)
    boot[16] = NUM_FATS
    boot[21] = 0xF8  # media
    struct.pack_into("<H", boot, 24, 63)  # sectors per track
    struct.pack_into("<H", boot, 26, 255)  # heads
    struct.pack_into("<I", boot, 32, total_sectors)
    struct.pack_into("<I", boot, 36, fat_sectors)
    struct.pack_into("<I", boot, 44, root.first_cluster)
    struct.pack_into("<H", boot, 48, 1)  # FSInfo sector
    struct.pack_into("<H", boot, 50, 6)  # backup boot sector
    boot[64] = 0x80
    boot[66] = 0x29
    struct.pack_into("<I", boot, 67, 0x53555246)  # volume id "SURF"
    boot[71:82] = label.upper()[:11].ljust(11).encode("ascii")
    boot[82:90] = b"FAT32   "
    boot[510:512] = b"\x55\xaa"

    fsinfo = bytearray(SECTOR)
    struct.pack_into("<I", fsinfo, 0, 0x41615252)
    struct.pack_into("<I", fsinfo, 484, 0x61417272)
    struct.pack_into("<I", fsinfo, 488, 0xFFFFFFFF)  # free count unknown
    struct.pack_into("<I", fsinfo, 492, len(fat_entries))  # next free hint
    struct.pack_into("<I", fsinfo, 508, 0xAA550000)

    image = bytearray(size_bytes)
    image[0:SECTOR] = boot
    image[SECTOR : 2 * SECTOR] = fsinfo
    image[6 * SECTOR : 7 * SECTOR] = boot
    image[7 * SECTOR : 8 * SECTOR] = fsinfo
    fat_offset = RESERVED_SECTORS * SECTOR
    for i in range(NUM_FATS):
        start = fat_offset + i * fat_sectors * SECTOR
        image[start : start + len(fat)] = fat
    data_offset = (RESERVED_SECTORS + NUM_FATS * fat_sectors) * SECTOR
    for i, chunk in enumerate(data_clusters):
        start = data_offset + i * cluster_size
        image[start : start + cluster_size] = chunk
    return bytes(image)
