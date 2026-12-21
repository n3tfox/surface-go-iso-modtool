"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .builder import BuildError, build


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="surface-go-iso-modtool",
        description="Rebuild a live Linux ISO as a raw USB image that "
                    "boots on a Surface Go (Secure Boot off).",
    )
    parser.add_argument("iso", type=Path, help="input live ISO")
    parser.add_argument("-o", "--output", type=Path,
                        help="output .img (default: <iso stem>-surface.img)")
    parser.add_argument("--label",
                        help="ext4 volume label, max 16 chars "
                             "(default: derived from the ISO)")
    parser.add_argument("-f", "--force", action="store_true",
                        help="overwrite the output file if it exists")
    args = parser.parse_args(argv)

    if not args.iso.is_file():
        parser.error(f"no such file: {args.iso}")
    output = args.output or args.iso.with_name(args.iso.stem + "-surface.img")
    if output.exists() and not args.force:
        parser.error(f"{output} exists, pass --force to overwrite")

    try:
        result = build(args.iso, output, label=args.label)
    except (BuildError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"done: {output} ({result['size'] / 1e9:.2f} GB, "
          f"{result['layout']}, label {result['label']})")
    print("flash it raw (balenaEtcher, Fedora Media Writer, Rufus DD mode, "
          "or dd), turn Secure Boot off on the Surface Go, and boot from USB.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
