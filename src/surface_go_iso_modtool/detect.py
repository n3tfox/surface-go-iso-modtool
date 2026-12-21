"""Detect a live Linux layout inside an ISO and build a GRUB config for it.

Supported layouts, in check order:
- Fedora / RHEL family live (LiveOS/squashfs.img)
- Ubuntu / Debian casper (casper/vmlinuz)
- Debian live (live/vmlinuz)
- Arch / archiso (arch/boot/x86_64/vmlinuz-linux)
- Generic: first linux/initrd pair found in boot/grub/grub.cfg
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class BootEntry:
    title: str
    kernel: str
    initrd: str | None
    append: str


@dataclass
class Layout:
    name: str
    entries: list[BootEntry]


def sanitize_label(text: str, fallback: str = "SURFACE-LIVE") -> str:
    label = re.sub(r"[^A-Za-z0-9_-]+", "-", text).strip("-")[:16].strip("-")
    return label or fallback


def _find(paths: set[str], *candidates: str) -> str | None:
    lower = {p.lower(): p for p in paths}
    for candidate in candidates:
        if candidate.lower() in lower:
            return lower[candidate.lower()]
    return None


def detect(paths: set[str], label: str, grub_cfg_text: str | None = None) -> Layout:
    kernel = _find(paths, "/boot/x86_64/loader/linux", "/isolinux/vmlinuz",
                   "/boot/vmlinuz")
    initrd = _find(paths, "/boot/x86_64/loader/initrd", "/isolinux/initrd.img",
                   "/boot/initrd.img")
    if _find(paths, "/LiveOS/squashfs.img") and kernel:
        base = f"root=live:LABEL={label} rd.live.image"
        return Layout("fedora-live", [
            BootEntry("Start live system", kernel, initrd, f"quiet rhgb {base}"),
            BootEntry("Start live system (basic graphics)", kernel, initrd,
                      f"nomodeset {base}"),
        ])

    kernel = _find(paths, "/casper/vmlinuz", "/casper/vmlinuz.efi")
    initrd = _find(paths, "/casper/initrd", "/casper/initrd.lz",
                   "/casper/initrd.gz")
    if kernel:
        return Layout("casper", [
            BootEntry("Start live system", kernel, initrd,
                      "boot=casper quiet splash ---"),
            BootEntry("Start live system (safe graphics)", kernel, initrd,
                      "boot=casper nomodeset ---"),
        ])

    kernel = _find(paths, "/live/vmlinuz", "/live/vmlinuz.efi")
    initrd = _find(paths, "/live/initrd.img", "/live/initrd.gz")
    if kernel:
        return Layout("debian-live", [
            BootEntry("Start live system", kernel, initrd,
                      "boot=live components quiet splash"),
            BootEntry("Start live system (failsafe)", kernel, initrd,
                      "boot=live components nomodeset"),
        ])

    kernel = _find(paths, "/arch/boot/x86_64/vmlinuz-linux")
    initrd = _find(paths, "/arch/boot/x86_64/initramfs-linux.img")
    if kernel:
        return Layout("archiso", [
            BootEntry("Start live system", kernel, initrd,
                      f"archisobasedir=arch archisolabel={label}"),
        ])

    if grub_cfg_text:
        entries = _parse_grub_cfg(grub_cfg_text)
        if entries:
            return Layout("generic-grub", entries)

    raise ValueError(
        "could not detect a supported live layout in this ISO "
        "(looked for Fedora LiveOS, casper, Debian live, archiso, "
        "and a linux/initrd pair in boot/grub/grub.cfg)"
    )


def _parse_grub_cfg(text: str) -> list[BootEntry]:
    entries: list[BootEntry] = []
    title = "Start live system"
    kernel: str | None = None
    append = ""
    for line in text.splitlines():
        stripped = line.strip()
        match = re.match(r"menuentry\s+['\"]([^'\"]+)['\"]", stripped)
        if match:
            title = match.group(1)
            kernel, append = None, ""
            continue
        match = re.match(r"(?:linux|linuxefi)\s+(\S+)\s*(.*)", stripped)
        if match:
            kernel, append = match.group(1), match.group(2)
            continue
        match = re.match(r"(?:initrd|initrdefi)\s+(\S+)", stripped)
        if match and kernel:
            entries.append(BootEntry(title, kernel, match.group(1), append))
            kernel = None
            if len(entries) >= 4:
                break
    if kernel and not entries:
        entries.append(BootEntry(title, kernel, None, append))
    return entries


def render_grub_cfg(layout: Layout, label: str) -> str:
    lines = [
        "set timeout=10",
        "set default=0",
        "insmod part_gpt",
        "insmod ext2",
        "insmod fat",
        f"search --label --set=root {label}",
        "",
    ]
    for entry in layout.entries:
        lines.append(f'menuentry "{entry.title}" {{')
        lines.append(f"    linux ($root){entry.kernel} {entry.append}".rstrip())
        if entry.initrd:
            lines.append(f"    initrd ($root){entry.initrd}")
        lines.append("}")
        lines.append("")
    return "\n".join(lines)
