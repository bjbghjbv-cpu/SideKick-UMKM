#!/usr/bin/env bash
# Vercel build: download a pinned Flutter SDK, build the web app into app/build/web.
# Env: API_BASE_URL (default /api; must not be localhost), FLUTTER_VERSION (pinned below).
set -euo pipefail

FLUTTER_VERSION="${FLUTTER_VERSION:-3.50.1}"
API_BASE_URL="${API_BASE_URL-/api}"

if [ -z "$API_BASE_URL" ]; then
  echo "GAGAL: API_BASE_URL kosong. Pakai /api (satu origin) atau URL backend publik." >&2; exit 1
fi
case "$API_BASE_URL" in
  *localhost*|*127.0.0.1*|*0.0.0.0*)
    echo "GAGAL: API_BASE_URL ($API_BASE_URL) menunjuk ke mesin lokal; build rilis tidak boleh memakainya." >&2; exit 1;;
esac

case "$API_BASE_URL" in
  /*|http://*|https://*) ;;
  *) echo "GAGAL: API_BASE_URL ($API_BASE_URL) harus diawali / atau http(s)://." >&2; exit 1;;
esac
export MSYS2_ARG_CONV_EXCL='*'  # Git Bash on Windows would rewrite "/api" into a C:/Program Files path

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CACHE="${FLUTTER_CACHE_DIR:-$ROOT/.vercel/cache/flutter}"
SDK="$CACHE/flutter-$FLUTTER_VERSION"

if [ ! -x "$SDK/bin/flutter" ]; then
  mkdir -p "$CACHE"
  TMP="$CACHE/dl-$$"; mkdir -p "$TMP"
  URL="https://storage.googleapis.com/flutter_infra_release/releases/stable/linux/flutter_linux_${FLUTTER_VERSION}-stable.tar.xz"
  command -v xz >/dev/null 2>&1 || { echo "GAGAL: perintah xz tidak ada di image build; arsip Flutter .tar.xz tidak bisa dibuka. Pasang xz-utils atau sediakan Flutter lewat FLUTTER_CACHE_DIR." >&2; exit 1; }
  echo "Mengunduh Flutter $FLUTTER_VERSION"
  curl -fsSL "$URL" -o "$TMP/flutter.tar.xz"
  tar -xf "$TMP/flutter.tar.xz" -C "$TMP"
  rm -rf "$SDK"; mv "$TMP/flutter" "$SDK"; rm -rf "$TMP"
fi

export PATH="$SDK/bin:$PATH"
export FLUTTER_SUPPRESS_ANALYTICS=true CI=true
# the SDK is a git checkout owned by another user on some builders
git config --global --add safe.directory "$SDK" 2>/dev/null || true

cd "$ROOT/app"
flutter --version
flutter pub get
flutter build web --release --dart-define=API_BASE_URL="$API_BASE_URL"
test -f build/web/index.html || { echo "GAGAL: app/build/web/index.html tidak ada." >&2; exit 1; }
