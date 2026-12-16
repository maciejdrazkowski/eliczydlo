#!/usr/bin/env bash
# src/packaging/linux/paczka.sh: paczka wydania dla instalatora Linux, czyli instalacja bez klonowania gita.
#
#   bash src/packaging/linux/paczka.sh <katalog_wyjscia> [katalog_repo]
#
# Wynik w katalogu wyjścia: eliczydlo-<wersja>-linux.tar.gz i jego suma eliczydlo-<wersja>-linux.tar.gz.sha256.
# Archiwum to źródła z commita HEAD (src i logo) i plik WERSJA z SHA tego commita. Rozpakowane, instaluje się
# `src/packaging/linux/instaluj.sh` tą samą kompilacją co checkout tego commita (okno i serwer z tego samego
# wydania). Paczka jest zbudowana z commita, nie z plików roboczych: niezatwierdzone zmiany do niej nie trafiają.
set -euo pipefail

WYJSCIE="${1:?użycie: paczka.sh <katalog_wyjscia> [katalog_repo]}"
REPO="$(cd "${2:-$(dirname "${BASH_SOURCE[0]}")/../../..}" && pwd)"
WYJSCIE="$(mkdir -p "$WYJSCIE" && cd "$WYJSCIE" && pwd)"

WERSJA="$(python3 -c 'import sys, tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["project"]["version"])' "$REPO/src/pyproject.toml")"
[ -n "$WERSJA" ] || { echo "paczka.sh: brak wersji w src/pyproject.toml" >&2; exit 1; }
NAZWA="eliczydlo-$WERSJA"
SHA="$(git -C "$REPO" rev-parse --verify HEAD)"

TMP="$(mktemp -d "${TMPDIR:-/tmp}/eliczydlo-paczka.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
mkdir "$TMP/$NAZWA"
git -C "$REPO" archive --format=tar HEAD src docs/logo.svg | tar -x -C "$TMP/$NAZWA"
printf '%s\n' "$SHA" >"$TMP/$NAZWA/WERSJA"
tar -czf "$WYJSCIE/$NAZWA-linux.tar.gz" -C "$TMP" "$NAZWA"
(cd "$WYJSCIE" && sha256sum "$NAZWA-linux.tar.gz" >"$NAZWA-linux.tar.gz.sha256")
echo "paczka.sh: $NAZWA-linux.tar.gz z commita $SHA"
