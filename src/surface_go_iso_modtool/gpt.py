"""Minimal GPT writer: protective MBR, header, entries, backup copies."""

from __future__ import annotations

import struct
import uuid
import zlib
from dataclasses import dataclass

SECTOR = 512
ESP_TYPE = uuid.UUID("C12A7328-F81F-11D2-BA4B-00A0C93EC93B")
LINUX_FS_TYPE = uuid.UUID("0FC63DAF-8483-4772-8E79-3D69D8477DE4")
ENTRY_COUNT = 128
ENTRY_SIZE = 128


@dataclass
class Partition:
    type_guid: uuid.UUID
    name: str
    first_lba: int
    last_lba: int
    attributes: int = 0
    unique_guid: uuid.UUID | None = None


def _entries(partitions: list[Partition]) -> bytes:
    out = bytearray(ENTRY_COUNT * ENTRY_SIZE)
    for i, part in enumerate(partitions):
        offset = i * ENTRY_SIZE
        out[offset : offset + 16] = part.type_guid.bytes_le
        out[offset + 16 : offset + 32] = (part.unique_guid or uuid.uuid4()).bytes_le
        struct.pack_into("<Q", out, offset + 32, part.first_lba)
        struct.pack_into("<Q", out, offset + 40, part.last_lba)
        struct.pack_into("<Q", out, offset + 48, part.attributes)
        name = part.name.encode("utf-16-le")[:72]
        out[offset + 56 : offset + 56 + len(name)] = name
    return bytes(out)


def _header(current_lba: int, backup_lba: int, entries_lba: int, entries_crc: int,
            disk_guid: uuid.UUID, total_sectors: int) -> bytes:
    header = bytearray(SECTOR)
    header[0:8] = b"EFI PART"
    struct.pack_into("<I", header, 8, 0x00010000)  # revision 1.0
    struct.pack_into("<I", header, 12, 92)  # header size
    struct.pack_into("<Q", header, 24, current_lba)
    struct.pack_into("<Q", header, 32, backup_lba)
    struct.pack_into("<Q", header, 40, 34)  # first usable LBA
    struct.pack_into("<Q", header, 48, total_sectors - 34)  # last usable LBA
    header[56:72] = disk_guid.bytes_le
    struct.pack_into("<Q", header, 72, entries_lba)
    struct.pack_into("<I", header, 80, ENTRY_COUNT)
    struct.pack_into("<I", header, 84, ENTRY_SIZE)
    struct.pack_into("<I", header, 88, entries_crc)
    crc = zlib.crc32(bytes(header[:92])) & 0xFFFFFFFF
    struct.pack_into("<I", header, 16, crc)
    return bytes(header)


def write_gpt(image, partitions: list[Partition], total_sectors: int) -> None:
    """Write protective MBR plus primary and backup GPT into an open file."""
    disk_guid = uuid.uuid4()
    entries = _entries(partitions)
    entries_crc = zlib.crc32(entries) & 0xFFFFFFFF
    entries_sectors = len(entries) // SECTOR

    mbr = bytearray(SECTOR)
    mbr[446 + 4] = 0xEE  # protective partition type
    struct.pack_into("<I", mbr, 446 + 8, 1)
    struct.pack_into("<I", mbr, 446 + 12, min(total_sectors - 1, 0xFFFFFFFF))
    mbr[510:512] = b"\x55\xaa"
    image.seek(0)
    image.write(mbr)

    backup_header_lba = total_sectors - 1
    backup_entries_lba = backup_header_lba - entries_sectors
    image.seek(SECTOR)
    image.write(_header(1, backup_header_lba, 2, entries_crc, disk_guid, total_sectors))
    image.seek(2 * SECTOR)
    image.write(entries)
    image.seek(backup_entries_lba * SECTOR)
    image.write(entries)
    image.seek(backup_header_lba * SECTOR)
    image.write(
        _header(backup_header_lba, 1, backup_entries_lba, entries_crc,
                disk_guid, total_sectors)
    )
