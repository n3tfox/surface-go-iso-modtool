# surface-go-iso-modtool

## What it does

Rebuilds a live Linux ISO as a raw USB image with a plain GPT layout: a
256 MiB FAT32 ESP holding the ISO's own `grubx64.efi` as
`EFI/BOOT/bootx64.efi` with a generated `grub.cfg`, and an ext4 partition
containing every file from the ISO. It does not modify the kernel,
initramfs, or root filesystem.

Fedora, Ubuntu/Debian casper, Debian live, and Arch ISOs are detected
automatically, along with anything else that has a `linux`/`initrd` pair
in `boot/grub/grub.cfg`. The ISO must contain a `grubx64.efi`.

## Why it's needed

Surface Go firmware ignores the ISO9660 ESP and shim layout most distro
ISOs ship, so a stock Fedora or Ubuntu USB stick often never shows up in
the boot menu. It does boot a plain GPT disk with a real FAT32 ESP
holding GRUB directly, the layout FydeOS uses for the Surface Go. This
tool converts an ISO into that layout. Secure Boot must be off on the
Surface Go, since GRUB runs without shim.

## How to use it

Requires Python 3.10+ and `mkfs.ext4` from e2fsprogs. No root needed.
Temporary files are created next to the output image, so that filesystem
needs room for roughly twice the ISO size during the build.

```sh
git clone https://github.com/n3tfox/surface-go-iso-modtool
cd surface-go-iso-modtool
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/surface-go-iso-modtool Fedora-KDE-Live.iso
# writes Fedora-KDE-Live-surface.img
```

Options: `-o` output path, `--label` ext4 volume label (max 16 chars),
`-f` overwrite.

Flash the image raw with balenaEtcher, Fedora Media Writer, Rufus in DD
mode, or `dd`. Do not extract it onto a FAT32 stick. Turn Secure Boot
off in the Surface UEFI, then boot from USB (volume-down + power, or
Settings > Recovery > Advanced startup > Use a device).
