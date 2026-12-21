"""Turn a live Linux ISO into a raw USB image a Surface Go will boot.

Why: Surface Go firmware ignores the ISO9660 ESP and shim layout most
distro ISOs ship. It does boot a plain GPT disk with a real FAT32 ESP
holding GRUB directly as EFI/BOOT/bootx64.efi (Secure Boot off), which
is the layout FydeOS uses for the Surface Go. This module rebuilds an
ISO into that layout:

    partition 1  256 MiB FAT32 ESP, label EFI-SYSTEM
                 EFI/BOOT/bootx64.efi  (the ISO's own grubx64.efi)
                 EFI/BOOT/grub.cfg     (generated, label search)
    partition 2  ext4, labelled, containing every file from the ISO
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pycdlib

from . import detect, fat32, gpt

ESP_SIZE = 256 * 1024 * 1024
ALIGN = 1024 * 1024
GRUB_CANDIDATES = (
    "/EFI/BOOT/grubx64.efi",
    "/EFI/fedora/grubx64.efi",
    "/EFI/ubuntu/grubx64.efi",
    "/EFI/debian/grubx64.efi",
    "/EFI/arch/grubx64.efi",
    "/boot/grub/x86_64-efi/grub.efi",
)


class BuildError(RuntimeError):
    pass


def _iso_paths(iso: pycdlib.PyCdlib) -> tuple[list[str], list[str]]:
    """Return (directories, files) with Rock Ridge names when available."""
    dirs: list[str] = []
    files: list[str] = []
    walk_kwargs = {"rr_path": "/"} if iso.rock_ridge else {"iso_path": "/"}
    for root, dirnames, filenames in iso.walk(**walk_kwargs):
        for name in dirnames:
            dirs.append(f"{root.rstrip('/')}/{name}")
        for name in filenames:
            files.append(f"{root.rstrip('/')}/{name}")
    return dirs, files


def _extract(iso: pycdlib.PyCdlib, files: list[str], dest: Path) -> None:
    kwargs_key = "rr_path" if iso.rock_ridge else "iso_path"
    for path in files:
        target = dest / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            iso.get_file_from_iso(str(target), **{kwargs_key: path})
        except OSError:
            raise
        except Exception:
            # A few ISOs carry pseudo-files (Apple HFS aliases and the
            # like) that cannot be read as regular files. Skip them;
            # the boot path never depends on them.
            target.unlink(missing_ok=True)


def _read_iso_file(iso: pycdlib.PyCdlib, path: str) -> bytes:
    kwargs_key = "rr_path" if iso.rock_ridge else "iso_path"
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        tmp_path = tmp.name
    try:
        iso.get_file_from_iso(tmp_path, **{kwargs_key: path})
        return Path(tmp_path).read_bytes()
    finally:
        os.unlink(tmp_path)


def _find_grub(iso: pycdlib.PyCdlib, files: list[str]) -> bytes:
    lower = {f.lower(): f for f in files}
    for candidate in GRUB_CANDIDATES:
        if candidate.lower() in lower:
            return _read_iso_file(iso, lower[candidate.lower()])
    raise BuildError(
        "no grubx64.efi found in this ISO (looked in "
        + ", ".join(GRUB_CANDIDATES)
        + "). ISOs that only ship shim or systemd-boot are not supported yet."
    )


def _make_ext4(source_dir: Path, label: str, size: int, out: Path) -> None:
    if shutil.which("mkfs.ext4") is None:
        raise BuildError("mkfs.ext4 not found, install e2fsprogs")
    with open(out, "wb") as handle:
        handle.truncate(size)
    subprocess.run(
        ["mkfs.ext4", "-q", "-F", "-L", label, "-m", "0",
         "-d", str(source_dir), str(out)],
        check=True,
    )


def build(iso_path: Path, out_path: Path, label: str | None = None,
          log=print) -> dict:
    iso = pycdlib.PyCdlib()
    iso.open(str(iso_path))
    try:
        dirs, files = _iso_paths(iso)
        volume = ""
        try:
            volume = iso.pvd.volume_identifier.decode("ascii", "ignore").strip()
        except Exception:
            pass
        label = detect.sanitize_label(label or volume or iso_path.stem)
        grub_cfg_text = None
        lower = {f.lower(): f for f in files}
        for candidate in ("/boot/grub/grub.cfg", "/boot/grub2/grub.cfg"):
            if candidate in lower:
                grub_cfg_text = _read_iso_file(
                    iso, lower[candidate]).decode("utf-8", "ignore")
                break
        layout = detect.detect(set(files), label, grub_cfg_text)
        log(f"layout: {layout.name}, label: {label}")
        grub_efi = _find_grub(iso, files)
        grub_cfg = detect.render_grub_cfg(layout, label)

        with tempfile.TemporaryDirectory(prefix="surface-iso-", dir=out_path.parent) as tmp:
            staging = Path(tmp) / "root"
            staging.mkdir()
            log(f"extracting {len(files)} files from ISO")
            _extract(iso, files, staging)
            payload = sum(p.stat().st_size for p in staging.rglob("*")
                          if p.is_file())
            # ext4 overhead plus slack for installer writes.
            ext4_size = payload + max(256 * 1024 * 1024, payload // 8)
            ext4_size = -(-ext4_size // ALIGN) * ALIGN
            ext4_img = Path(tmp) / "live.ext4"
            log("building ext4 live partition")
            _make_ext4(staging, label, ext4_size, ext4_img)

            esp_img = fat32.build_fat32(ESP_SIZE, "EFI-SYSTEM", {
                "EFI/BOOT/BOOTX64.EFI": grub_efi,
                "EFI/BOOT/GRUB.CFG": grub_cfg.encode(),
            })

            esp_first = ALIGN // gpt.SECTOR
            esp_last = esp_first + ESP_SIZE // gpt.SECTOR - 1
            live_first = esp_last + 1
            live_last = live_first + ext4_size // gpt.SECTOR - 1
            total_sectors = live_last + 1 + ALIGN // gpt.SECTOR
            log(f"writing {out_path} ({total_sectors * gpt.SECTOR / 1e9:.2f} GB)")
            with open(out_path, "wb") as image:
                image.truncate(total_sectors * gpt.SECTOR)
                image.seek(esp_first * gpt.SECTOR)
                image.write(esp_img)
                image.seek(live_first * gpt.SECTOR)
                with open(ext4_img, "rb") as source:
                    shutil.copyfileobj(source, image, 8 * 1024 * 1024)
                gpt.write_gpt(image, [
                    gpt.Partition(gpt.ESP_TYPE, "EFI-SYSTEM",
                                  esp_first, esp_last, attributes=0b100),
                    gpt.Partition(gpt.LINUX_FS_TYPE, label,
                                  live_first, live_last),
                ], total_sectors)
    finally:
        iso.close()
    return {"layout": layout.name, "label": label,
            "size": out_path.stat().st_size}
