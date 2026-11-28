#!/usr/bin/env bash
set -euo pipefail

# Build a self-contained single-file Flatpak bundle (.flatpak) for Akko Verge S9 Studio.
# Works with native `flatpak` CLI (no flatpak-builder or SDK download required when
# org.gnome.Platform is installed) OR with flatpak-builder via flatpak/io.github.raphaellins1994.AkkoVergeS9.yml.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
APP_ID="io.github.raphaellins1994.AkkoVergeS9"
RUNTIME_VER="${RUNTIME_VER:-50}"
ARCH="$(uname -m)"
BUILD_DIR="${ROOT_DIR}/build/flatpak-build"
REPO_DIR="${ROOT_DIR}/build/flatpak-repo"
BUNDLE_OUT="${ROOT_DIR}/build/akko-verge-s9-studio-1.0.1-${ARCH}.flatpak"

echo "==> Building Akko Verge S9 Studio Flatpak (${APP_ID}, GNOME ${RUNTIME_VER}, ${ARCH})"

rm -rf "${BUILD_DIR}" "${REPO_DIR}"
mkdir -p "${ROOT_DIR}/build"

# 1. Compile native C LADSPA DSP plugin
echo "==> Compiling real-time C LADSPA DSP plugin..."
gcc -O3 -shared -fPIC -Wall -Wextra -o "${ROOT_DIR}/dsp/akko_s9_dsp.so" "${ROOT_DIR}/dsp/akko_dsp.c" -lm

# 2. Initialize Flatpak build directory (uses org.gnome.Platform directly so no heavy SDK download is needed)
flatpak build-init "${BUILD_DIR}" "${APP_ID}" "org.gnome.Platform" "org.gnome.Platform" "${RUNTIME_VER}"

# 3. Stage files into /app
FILES_DIR="${BUILD_DIR}/files"
mkdir -p \
  "${FILES_DIR}/bin" \
  "${FILES_DIR}/lib/ladspa" \
  "${FILES_DIR}/lib/python" \
  "${FILES_DIR}/share/applications" \
  "${FILES_DIR}/share/metainfo" \
  "${FILES_DIR}/share/icons/hicolor/scalable/apps" \
  "${FILES_DIR}/share/akko-verge-s9"

cp -r "${ROOT_DIR}/src/akko_s9" "${FILES_DIR}/lib/python/"
find "${FILES_DIR}/lib/python" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

install -Dm755 "${ROOT_DIR}/dsp/akko_s9_dsp.so" "${FILES_DIR}/lib/ladspa/akko_s9_dsp.so"
install -Dm755 "${ROOT_DIR}/scripts/akko-verge-s9" "${FILES_DIR}/bin/akko-verge-s9"
install -Dm755 "${ROOT_DIR}/scripts/akko-s9-cli" "${FILES_DIR}/bin/akko-s9-cli"
install -Dm644 "${ROOT_DIR}/data/${APP_ID}.desktop" "${FILES_DIR}/share/applications/${APP_ID}.desktop"
install -Dm644 "${ROOT_DIR}/data/${APP_ID}.metainfo.xml" "${FILES_DIR}/share/metainfo/${APP_ID}.metainfo.xml"
install -Dm644 "${ROOT_DIR}/data/icons/${APP_ID}.svg" "${FILES_DIR}/share/icons/hicolor/scalable/apps/${APP_ID}.svg"
install -Dm644 "${ROOT_DIR}/data/60-akko-verge-s9.rules" "${FILES_DIR}/share/akko-verge-s9/60-akko-verge-s9.rules"

# 4. Finish build with sandbox permissions
flatpak build-finish "${BUILD_DIR}" \
  --command=akko-verge-s9 \
  --share=ipc \
  --socket=wayland \
  --socket=fallback-x11 \
  --socket=pulseaudio \
  --filesystem=xdg-run/pipewire-0 \
  --filesystem=xdg-config/autostart:create \
  --device=all \
  --env=LADSPA_PATH=/app/lib/ladspa \
  --env=PYTHONPATH=/app/lib/python

# 5. Export OSTree repo and create single-file .flatpak bundle
flatpak build-export "${REPO_DIR}" "${BUILD_DIR}" stable
flatpak build-bundle "${REPO_DIR}" "${BUNDLE_OUT}" "${APP_ID}" stable

echo "==> Flatpak bundle built successfully:"
ls -lh "${BUNDLE_OUT}"
