#!/usr/bin/env bash
# Package the built data, or fetch a package, so a fresh copy of Ignis does not rebuild for hours.
#
#   ./scripts/data.sh pack                      write dist/ignis-data-<date>.tar.gz and its .sha256
#   ./scripts/data.sh fetch [URL|FILE] [SHA256] download (or copy) a package and unpack it into data/
#   ./scripts/data.sh fetch ... --into DIR      unpack somewhere else (for testing a package)
#   ./scripts/data.sh fetch ... --force         replace data/ that already exists
#
# With no URL, fetch reads scripts/data-source.txt (first line: URL, second: SHA-256; lines starting
# with # are ignored). scripts/dev.sh calls fetch on a fresh copy when that file names a package.
#
# A package holds what the app and the skip checks in scripts/dev.sh need:
#   data/processed/             every built output the app reads
#   data/raw/chelsa/            climate normals (dev.sh checks for them; ~1 MB each)
#   data/raw/weather/hourly/    cached hourly weather for simulations and replays
#   data/MANIFEST.json          when and from which commit it was built, and every file's size and hash
# Other raw downloads (DEM, land cover, OSM, ...) are left out: nothing reads them after the build.
set -euo pipefail
cd "$(dirname "$0")/.."

INCLUDE=(data/processed data/raw/chelsa data/raw/weather/hourly)
SOURCE_FILE=scripts/data-source.txt

sha256() { shasum -a 256 "$1" | cut -d' ' -f1; }

pack() {
  [ -e data/processed/fires.geojson ] || { echo "No built data in data/processed. Run ./scripts/dev.sh first." >&2; exit 1; }
  local missing=()
  for f in data/processed/validation/calibration.json data/processed/occurrence/results.json data/processed/ml/results.json; do
    [ -e "$f" ] || missing+=("$f")
  done
  if [ ${#missing[@]} -gt 0 ]; then
    echo "Warning: the build looks incomplete (missing: ${missing[*]})." >&2
    echo "A fresh copy using this package would rebuild those steps. Continue? [y/N]" >&2
    read -r ok; [ "$ok" = "y" ] || exit 1
  fi
  local present=()
  for p in "${INCLUDE[@]}"; do [ -e "$p" ] && present+=("$p"); done

  echo "Writing data/MANIFEST.json…"
  .venv/bin/python - "${present[@]}" <<'PY'
import hashlib, json, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

files = sorted(p for root in sys.argv[1:] for p in Path(root).rglob("*") if p.is_file() and p.name != ".DS_Store")
commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
dirty = bool(subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip())
manifest = {
    "built_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "git_commit": commit + ("-dirty" if dirty else ""),
    "files": [{"path": str(p), "bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in files],
}
manifest["total_bytes"] = sum(f["bytes"] for f in manifest["files"])
Path("data/MANIFEST.json").write_text(json.dumps(manifest, indent=1))
print(f"  {len(files)} files, {manifest['total_bytes'] / 1e6:.0f} MB, commit {manifest['git_commit'][:12]}")
PY

  mkdir -p dist
  local out="dist/ignis-data-$(date +%Y%m%d).tar.gz"
  echo "Packing ${out}…"
  COPYFILE_DISABLE=1 tar --exclude .DS_Store -czf "$out" data/MANIFEST.json "${present[@]}"
  local sum; sum=$(sha256 "$out")
  echo "$sum  $(basename "$out")" > "$out.sha256"
  echo
  echo "Done: $out ($(du -h "$out" | cut -f1)), SHA-256 $sum"
  echo
  echo "To let a fresh copy use it:"
  echo "  1. Upload $out somewhere that gives a direct download link, for example a GitHub release:"
  echo "       gh release create data-$(date +%Y%m%d) $out --title 'Ignis data $(date +%Y-%m-%d)'"
  echo "  2. Put the link and the hash in $SOURCE_FILE, below its comments:"
  echo "       <download URL>"
  echo "       $sum"
  echo "  3. Commit $SOURCE_FILE. From then on ./scripts/dev.sh fetches the package on a fresh copy."
}

fetch() {
  local src="" want="" into="." force=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --into) into=$2; shift 2 ;;
      --force) force=1; shift ;;
      *) if [ -z "$src" ]; then src=$1; else want=$1; fi; shift ;;
    esac
  done
  if [ -z "$src" ] && [ -f "$SOURCE_FILE" ]; then
    src=$(grep -v '^[[:space:]]*#' "$SOURCE_FILE" | grep . | sed -n 1p | tr -d '[:space:]' || true)
    want=$(grep -v '^[[:space:]]*#' "$SOURCE_FILE" | grep . | sed -n 2p | tr -d '[:space:]' || true)
  fi
  [ -n "$src" ] || { echo "No package given and $SOURCE_FILE names none." >&2; exit 1; }
  if [ -e "$into/data/processed" ] && [ $force -eq 0 ]; then
    echo "$into/data/processed already exists. Use --force to replace it." >&2; exit 1
  fi

  local tmp; tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN
  local pkg="$tmp/package.tar.gz"
  if [ -f "$src" ]; then
    cp "$src" "$pkg"
  else
    echo "Downloading ${src}…"
    curl -fL --retry 3 --progress-bar -o "$pkg" "$src"
  fi
  local got; got=$(sha256 "$pkg")
  if [ -n "$want" ]; then
    [ "$got" = "$want" ] || { echo "Checksum mismatch: expected $want, got $got. Not unpacking." >&2; exit 1; }
    echo "Checksum OK."
  else
    echo "No checksum given (SHA-256 of what was downloaded: $got)."
  fi
  # Refuse anything that would unpack outside data/.
  if tar -tzf "$pkg" | grep -qvE '^data/'; then
    echo "Package contains files outside data/. Not unpacking." >&2; exit 1
  fi
  mkdir -p "$into"
  [ $force -eq 1 ] && rm -rf "$into/data/processed"
  tar -xzf "$pkg" -C "$into"
  echo "Unpacked into $into/data ($(du -sh "$into/data" | cut -f1)). Built $(sed -n 's/.*"built_utc": "\([^"]*\)".*/\1/p' "$into/data/MANIFEST.json" | head -1)."
}

case "${1:-}" in
  pack) shift; pack "$@" ;;
  fetch) shift; fetch "$@" ;;
  *) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
