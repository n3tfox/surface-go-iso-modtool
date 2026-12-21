import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from surface_go_iso_modtool import detect, fat32, gpt


def test_sanitize_label():
    assert detect.sanitize_label("Fedora-KDEM-Live-45") == "Fedora-KDEM-Live"
    assert detect.sanitize_label("Ubuntu 24.04 LTS") == "Ubuntu-24-04-LTS"
    assert detect.sanitize_label("!!!") == "SURFACE-LIVE"


def test_detect_fedora():
    layout = detect.detect(
        {"/LiveOS/squashfs.img", "/boot/x86_64/loader/linux",
         "/boot/x86_64/loader/initrd"}, "TEST-LIVE")
    assert layout.name == "fedora-live"
    assert "root=live:LABEL=TEST-LIVE" in layout.entries[0].append


def test_detect_casper():
    layout = detect.detect({"/casper/vmlinuz", "/casper/initrd"}, "X")
    assert layout.name == "casper"


def test_detect_generic_grub():
    cfg = """
    menuentry 'Try it' {
        linux /boot/vmlinuz boot=live quiet
        initrd /boot/initrd.img
    }
    """
    layout = detect.detect({"/boot/vmlinuz"}, "X", cfg)
    assert layout.name == "generic-grub"
    assert layout.entries[0].kernel == "/boot/vmlinuz"


def test_fat32_boot_sector_and_files():
    image = fat32.build_fat32(64 * 1024 * 1024, "EFI-SYSTEM", {
        "EFI/BOOT/BOOTX64.EFI": b"MZ" + b"\x00" * 1000,
        "EFI/BOOT/GRUB.CFG": b"set timeout=1\n",
    })
    assert image[510:512] == b"\x55\xaa"
    assert image[82:90] == b"FAT32   "
    assert b"BOOTX64 EFI" in image
    assert b"GRUB    CFG" in image
    assert b"set timeout=1" in image


def test_gpt_crcs(tmp_path):
    path = tmp_path / "disk.img"
    total = 64 * 1024 * 1024 // gpt.SECTOR
    with open(path, "wb") as image:
        image.truncate(total * gpt.SECTOR)
        gpt.write_gpt(image, [
            gpt.Partition(gpt.ESP_TYPE, "EFI-SYSTEM", 2048, 4095,
                          attributes=0b100),
        ], total)
    data = path.read_bytes()
    assert data[446 + 4] == 0xEE
    header = data[gpt.SECTOR:2 * gpt.SECTOR]
    assert header[:8] == b"EFI PART"
    stored_crc = struct.unpack_from("<I", header, 16)[0]
    zeroed = bytearray(header[:92])
    struct.pack_into("<I", zeroed, 16, 0)
    assert zlib.crc32(bytes(zeroed)) & 0xFFFFFFFF == stored_crc
    entries_crc = struct.unpack_from("<I", header, 88)[0]
    entries = data[2 * gpt.SECTOR:34 * gpt.SECTOR]
    assert zlib.crc32(entries) & 0xFFFFFFFF == entries_crc
    assert data[-gpt.SECTOR:-gpt.SECTOR + 8] == b"EFI PART"
