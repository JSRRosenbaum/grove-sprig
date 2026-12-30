#!/bin/bash
# Build the Linux and Windows Sprig release archives from a clean commit.
#
# Usage:
#   scripts/package-sprig-release.sh \
#     --tag sprig-0.1.21-abcdef0 --commit <full-sha> \
#     --linux-bin <herdr-app-linux-x86_64> --windows-bin <herdr-app.exe> \
#     --linux-template <extracted Sprig-Linux-x86_64-...> \
#     --windows-template <extracted Sprig-Windows-x86_64-...> \
#     --out <release-output-dir> [--notes <RELEASE_NOTES.md>]
#     [--linux-core <herdr-core>] [--windows-core <herdr-core.exe>]
#
# The templates supply the previously qualified companion core, licenses and
# package verifier. Current sprig/ + docs/ come from --commit, so the app binary
# and customization bundle always belong to the same source revision.
set -euo pipefail

repo=$(cd "$(dirname "$0")/.." && pwd)
tag=""; commit=""; linux_bin=""; windows_bin=""
linux_template=""; windows_template=""; out=""; notes=""; linux_core=""; windows_core=""
while [ $# -gt 0 ]; do
  case "$1" in
    --tag) tag=${2:?}; shift 2 ;;
    --commit) commit=${2:?}; shift 2 ;;
    --linux-bin) linux_bin=${2:?}; shift 2 ;;
    --windows-bin) windows_bin=${2:?}; shift 2 ;;
    --linux-template) linux_template=${2:?}; shift 2 ;;
    --windows-template) windows_template=${2:?}; shift 2 ;;
    --out) out=${2:?}; shift 2 ;;
    --notes) notes=${2:?}; shift 2 ;;
    --linux-core) linux_core=${2:?}; shift 2 ;;
    --windows-core) windows_core=${2:?}; shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
for value in tag commit linux_bin windows_bin linux_template windows_template out; do
  [ -n "${!value}" ] || { echo "missing --${value//_/-}" >&2; exit 2; }
done
[ -f "$linux_bin" ] || { echo "missing Linux binary: $linux_bin" >&2; exit 1; }
[ -f "$windows_bin" ] || { echo "missing Windows binary: $windows_bin" >&2; exit 1; }
[ -d "$linux_template" ] || { echo "missing Linux template: $linux_template" >&2; exit 1; }
[ -d "$windows_template" ] || { echo "missing Windows template: $windows_template" >&2; exit 1; }
commit=$(git -C "$repo" rev-parse --verify "${commit}^{commit}")
version=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["app"]["source_version"])' "$repo/sprig/upstreams.json")
short=${tag##*-}
linux_sha=$(sha256sum "$linux_bin" | cut -d' ' -f1)
win_sha=$(sha256sum "$windows_bin" | cut -d' ' -f1)
rustc_version=$(rustc --version 2>/dev/null || echo "unknown")

mkdir -p "$out"
work=$(mktemp -d "$out/.package-XXXXXX")
trap 'rm -rf "$work"' EXIT
L="$work/Sprig-Linux-x86_64-$short"
W="$work/Sprig-Windows-x86_64-$short"

# --- Linux package ---
mkdir -p "$L/bin" "$L/licenses"
if [ -n "$linux_core" ]; then cp "$linux_core" "$L/bin/herdr-core"; else cp "$linux_template/bin/herdr-core" "$L/bin/herdr-core"; fi
cp "$linux_bin" "$L/bin/herdr-app"
chmod 755 "$L/bin/herdr-core" "$L/bin/herdr-app"
core_version=$("$L/bin/herdr-core" --version 2>/dev/null | head -1 || echo "companion")
cp -a "$linux_template/licenses/app" "$L/licenses/app"
cp -a "$linux_template/licenses/core" "$L/licenses/core"
cp "$linux_template/Verify-Package.py" "$L/Verify-Package.py"
git -C "$repo" archive "$commit" sprig docs GETTING-STARTED.md | tar -x -C "$L"
cp "$repo/LICENSE" "$repo/THIRD-PARTY-NOTICES" "$repo/README.md" "$L/"
perl -0777 -pi -e "s/sprig-\Q$version\E-[0-9a-f]{6,40}/$tag/g; s/\Q$version\E-[0-9a-f]{6,40}/${tag#sprig-}/g" "$L/README.md"

cat > "$L/INSTALL.md" <<EOF
# Sprig Linux x86-64 — $version ($short)

Unofficial development build of Sprig's native app and customization bundle.
The app binary embeds the Sprig mods, \`rowan-terminal\` layout and theme, and
the built-in \`tui\` layout with its TUI mode mod and Gruber Darker Renaissance
theme. The bundled \`bin/herdr-core\` is the previously qualified companion core.

## Verify and update

1. Verify the outer archive against the release's \`SHA256SUMS\`, extract into a
   new versioned directory, then run \`python3 Verify-Package.py\` inside it.
2. Keep the previous app binary and launcher for rollback.
3. Point the launcher at this archive's absolute \`bin/herdr-app\` path, or
   copy it into a new versioned \`~/.local/share/herdr-app-builds/sprig-$short/\`
   directory and repoint \`~/.local/bin/herdr-app\`.
4. Quit and reopen only the Sprig frontend from the desktop launcher.
   Existing terminals and agents live in herdr-core and are not restarted.
   Do not launch the frontend from an agent terminal or session-owned service:
   the window inherits that session's lifetime and closes when it ends.
5. For customization updates, run
   \`python3 sprig/install.py --legacy-config <your-authored-profile>\` (add
   \`--legacy-machine-config NAME=PATH\` for remote imported profiles). No
   personal keys or machine connections are bundled.

## Notes

The legacy Herdr annotation/review/scifi plugin runtimes are no longer bundled;
OMP provides annotation directly. Old \`annotate.*\` and \`herdr-scifi-grid\`
entries in legacy key profiles are accepted but ignored.
EOF

cat > "$L/BUILD_INFO.json" <<EOF
{
  "repository": "https://github.com/JSRRosenbaum/grove-sprig",
  "release_tag": "$tag",
  "source_commit": "$commit",
  "source_version": "$version",
  "app": {
    "target": "x86_64-unknown-linux-gnu",
    "built_on": "Rowan",
    "rustc": "$rustc_version",
    "zig": "0.16.0",
    "sha256": "$linux_sha",
    "embedded_frontend": "Sprig mods, rowan-terminal layout and theme, and built-in TUI mode layout/mod/theme compiled into the app binary"
  },
  "bundled_companions": {
    "herdr-core": "$core_version",
    "removed": "legacy herdr-annotate and plannotator-tui runtimes (obsolete; OMP provides annotation)"
  },
  "validation": {
    "note": "GitHub Actions is disabled; unofficial development package, not CI-qualified or stable."
  }
}
EOF
( cd "$L" && find . -type f ! -name SHA256SUMS -printf '%P\n' | LC_ALL=C sort | while IFS= read -r f; do sha256sum "$f"; done > SHA256SUMS )
tar -C "$work" -czf "$out/Sprig-Linux-x86_64-$short.tar.gz" "Sprig-Linux-x86_64-$short"

# --- Windows package ---
cp -a "$windows_template" "$W"
rm -rf "$W/licenses/annotate" "$W/licenses/review" "$W/data/sprig/bin" "$W/customizations/sprig" "$W/customizations/docs"
cp "$windows_bin" "$W/bin/herdr-app.exe"
if [ -n "$windows_core" ]; then cp "$windows_core" "$W/bin/herdr-core.exe"; fi
git -C "$repo" archive "$commit" sprig docs | tar -x -C "$W/customizations"
git -C "$repo" archive "$commit" GETTING-STARTED.md | tar -x -C "$W"
cp "$repo/LICENSE" "$repo/THIRD-PARTY-NOTICES" "$repo/README.md" "$W/"
perl -0777 -pi -e "s/sprig-\Q$version\E-[0-9a-f]{6,40}/$tag/g; s/\Q$version\E-[0-9a-f]{6,40}/${tag#sprig-}/g; s#(?<![\w/-])(sprig|docs)/#customizations/\$1/#g" "$W/README.md"
perl -0777 -pi -e "s#(?<![\w/-])(sprig|docs)/#customizations/\$1/#g" "$W/GETTING-STARTED.md"
cat > "$W/README.txt" <<EOF
Sprig Windows x64 $version ($short) — unofficial unsigned development build.
See INSTALL.md and customizations\\sprig\\README.md.
EOF

cat > "$W/INSTALL.md" <<EOF
# Sprig Windows x64 — $version ($short)

Unofficial, **unsigned** development build of Sprig for Windows x86-64. The app
binary embeds the Sprig mods, \`rowan-terminal\` layout and theme, and the built-in
\`tui\` layout with its TUI mode mod and Gruber Darker Renaissance theme. The bundled
\`bin/herdr-core.exe\` and ConPTY files are the previously qualified companions.

## Verify and update

- Verify the ZIP against the release \`SHA256SUMS\`, extract into a new versioned
  directory, and run \`python Verify-Package.py\`.
- Keep the existing \`herdr-core\` running. Replace only the app executable (or
  point a launcher at \`bin\\herdr-app.exe\`) after making a backup.
- The Windows app is built on Rowan (Ash was unavailable) with Ghostty SIMD
  disabled; it is unsigned and does not carry full Windows physical-input/CI
  qualification.
- Quit and reopen the frontend from the Start menu after replacing it. Do not
  launch it from an agent terminal or session-owned service: the window
  inherits that session's lifetime and closes when it ends.
- For customizations, run \`python customizations\\sprig\\install.py --legacy-config
  <your-authored-profile>\` with explicit homes when needed. No personal
  profiles or machine connections are included.

## Notes

The legacy Herdr annotation/review/scifi plugin runtimes are no longer bundled;
OMP provides annotation directly. Old \`annotate.*\` and \`herdr-scifi-grid\`
entries are accepted but ignored.
EOF

cat > "$W/BUILD_INFO.json" <<EOF
{
  "repository": "https://github.com/JSRRosenbaum/grove-sprig",
  "release_tag": "$tag",
  "source_commit": "$commit",
  "source_version": "$version",
  "app": {
    "target": "x86_64-pc-windows-msvc",
    "built_on": "Rowan (Ash offline)",
    "ghostty_build_options": "-Dsimd=false (cross-build workaround on Rowan; Kitty graphics enabled)",
    "sha256": "$win_sha",
    "signed": false,
    "embedded_frontend": "Sprig mods, rowan-terminal layout and theme, and built-in TUI mode layout/mod/theme compiled into the app binary"
  },
  "bundled_companions": {
    "herdr-core": "$core_version",
    "conpty": "bundled from the release template",
    "removed": "legacy herdr-annotate and plannotator-tui runtimes (obsolete; OMP provides annotation)"
  },
  "validation": {
    "binary": "PE32+ x86-64, static CRT, no vcruntime/ucrt DLL imports; embedded Sprig markers verified; SHA-256 $win_sha",
    "limits": "unsigned; SIMD disabled; no full Windows physical-input/CI qualification; GitHub Actions disabled"
  }
}
EOF
( cd "$W" && find . -type f ! -name SHA256SUMS -printf '%P\n' | LC_ALL=C sort | while IFS= read -r f; do sha256sum "$f"; done > SHA256SUMS )
( cd "$work" && zip -qr "$out/Sprig-Windows-x86_64-$short.zip" "Sprig-Windows-x86_64-$short" )

# --- Outer release metadata ---
linux_tar_sha=$(sha256sum "$out/Sprig-Linux-x86_64-$short.tar.gz" | cut -d' ' -f1)
win_zip_sha=$(sha256sum "$out/Sprig-Windows-x86_64-$short.zip" | cut -d' ' -f1)
cat > "$out/BUILD_INFO.json" <<EOF
{
  "repository": "https://github.com/JSRRosenbaum/grove-sprig",
  "release_tag": "$tag",
  "source_commit": "$commit",
  "source_version": "$version",
  "linux": {
    "target": "x86_64-unknown-linux-gnu",
    "built_on": "Rowan",
    "sha256": "$linux_sha",
    "package": "Sprig-Linux-x86_64-$short.tar.gz",
    "package_sha256": "$linux_tar_sha"
  },
  "windows": {
    "target": "x86_64-pc-windows-msvc",
    "built_on": "Rowan (Ash offline)",
    "ghostty_build_options": "-Dsimd=false (Rowan cross-build workaround; Kitty graphics enabled)",
    "sha256": "$win_sha",
    "package": "Sprig-Windows-x86_64-$short.zip",
    "package_sha256": "$win_zip_sha",
    "signed": false
  }
}
EOF
if [ -n "$notes" ]; then
  [ -f "$notes" ] || { echo "missing notes file: $notes" >&2; exit 1; }
  if [ "$(realpath "$notes")" != "$(realpath -m "$out/RELEASE_NOTES.md")" ]; then
    cp "$notes" "$out/RELEASE_NOTES.md"
  fi
else
  cat > "$out/RELEASE_NOTES.md" <<EOF
# Sprig $version — $short

Unofficial development snapshot of the Sprig frontend.

## Packages

- **Linux x86-64:** \`Sprig-Linux-x86_64-$short.tar.gz\` — app $version with the embedded Sprig frontend, current customization bundle, companion core and licenses.
- **Windows x64:** \`Sprig-Windows-x86_64-$short.zip\` — unsigned app $version with the embedded Sprig frontend, companion core, ConPTY and licenses. Built on Rowan with Ghostty SIMD disabled.

## Verification

- Linux binary SHA-256: \`$linux_sha\`
- Windows binary SHA-256: \`$win_sha\`
- Extracted packages verified with \`Verify-Package.py\`.

GitHub Actions is disabled; these are unofficial, non-CI-qualified development packages. No personal profiles, credentials or machine records are bundled.
EOF
fi
cat > "$out/SHA256SUMS" <<EOF
$linux_tar_sha  Sprig-Linux-x86_64-$short.tar.gz
$win_zip_sha  Sprig-Windows-x86_64-$short.zip
$(sha256sum "$out/BUILD_INFO.json" | cut -d' ' -f1)  BUILD_INFO.json
$(sha256sum "$out/RELEASE_NOTES.md" | cut -d' ' -f1)  RELEASE_NOTES.md
EOF

( cd "$L" && python3 Verify-Package.py )
( cd "$W" && python3 Verify-Package.py )
echo "packaged $tag ($commit)"
ls -lh "$out"/Sprig-* "$out"/BUILD_INFO.json "$out"/RELEASE_NOTES.md "$out"/SHA256SUMS
