#!/usr/bin/env bash
# Normalize line endings in release artifacts and generate checksums
# Ensures reproducible checksums across different OS runners (Linux, macOS, Windows)
set -euo pipefail

DIST_DIR="${1:-dist}"
CHECKSUM_FILE="${DIST_DIR}/checksums.sha256"
# Fixed timestamp for reproducible archives (2024-01-01 00:00:00 UTC)
REPRODUCIBLE_TS="202401010000.00"

if [ ! -d "$DIST_DIR" ]; then
  echo "Error: $DIST_DIR not found. Run 'make build' first."
  exit 1
fi

# Resolve to absolute path
DIST_DIR="$(cd "$DIST_DIR" && pwd)"

echo "Normalizing line endings in $DIST_DIR..."

tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

for archive in "$DIST_DIR"/*.tar.gz "$DIST_DIR"/*.zip; do
  [ -f "$archive" ] || continue

  archbase=$(basename "$archive")
  workdir="$tmpdir/$archbase"
  mkdir -p "$workdir"

  case "$archive" in
    *.tar.gz)
      tar xzf "$archive" -C "$workdir"
      # Normalize LF endings for all text files
      find "$workdir" -type f | LC_ALL=C sort | while IFS= read -r f; do
        if file "$f" | grep -qi "text"; then
          sed -i 's/\r$//' "$f"
        fi
      done
      # Set deterministic timestamps for reproducibility
      find "$workdir" -exec touch -t "$REPRODUCIBLE_TS" {} +
      # Rebuild tar.gz with sorted file list and gzip without timestamp
      rm -f "$archive"
      topdir=$(ls "$workdir")
      (cd "$workdir" && find "$topdir" -type f -o -type d | LC_ALL=C sort | tar --no-recursion -cf - -T - | gzip -n > "$archive")
      ;;
    *.zip)
      unzip -q -o "$archive" -d "$workdir"
      find "$workdir" -type f | LC_ALL=C sort | while IFS= read -r f; do
        if file "$f" | grep -qi "text"; then
          sed -i 's/\r$//' "$f"
        fi
      done
      # Set deterministic timestamps for reproducibility
      find "$workdir" -exec touch -t "$REPRODUCIBLE_TS" {} +
      rm -f "$archive"
      topdir=$(ls "$workdir")
      (cd "$workdir" && find "$topdir" -type f | LC_ALL=C sort | zip -X -@ "$archive")
      ;;
  esac
done

echo "Generating checksums..."
rm -f "$CHECKSUM_FILE"

for artifact in $(ls "$DIST_DIR" | LC_ALL=C sort); do
  [ -f "$DIST_DIR/$artifact" ] || continue
  [ "$artifact" = "checksums.sha256" ] && continue
  sha256sum "$DIST_DIR/$artifact" >> "$CHECKSUM_FILE"
done

echo "Checksums written to $CHECKSUM_FILE"
cat "$CHECKSUM_FILE"
echo ""
echo "Normalization complete. All text files use LF endings."
