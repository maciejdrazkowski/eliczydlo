#!/usr/bin/env bash
# src/scripts/dolacz_do_wydania.sh: zakłada wydanie GitHub dla tagu, gdy go jeszcze nie ma, i dołącza pliki.
#
# Po tagu `v*` biegną naraz trzy workflow (instalator Windows, instalator Linux, instalacja serwera) i każdy
# może być pierwszy. Przegrany wyścig nie jest błędem: wydanie już istnieje, więc pliki idą do niego, a opis
# zostaje ten, który założył pierwszy workflow. Wszystkie trzy dają ten sam opis (src/scripts/notka_wydania.py).
#
#   dolacz_do_wydania.sh <tag> <notka.md> [plik ...]
#
# Wymaga GH_TOKEN i GH_REPO w środowisku oraz uprawnienia contents: write w zadaniu workflow.
set -euo pipefail

TAG="${1:?użycie: dolacz_do_wydania.sh <tag> <notka.md> [plik ...]}"
NOTKA="${2:?brak pliku notki}"
shift 2
[ -f "$NOTKA" ] || { echo "brak pliku notki: $NOTKA" >&2; exit 1; }

if gh release create "$TAG" --verify-tag --title "eLiczydło $TAG" --notes-file "$NOTKA" "$@"; then
	exit 0
fi
# Odmowa `create` przy istniejącym wydaniu jest oczekiwana. `view` sprawdza, że przyczyną rzeczywiście jest
# istnienie wydania, a nie inny błąd (wtedy ten krok też się wywala).
gh release view "$TAG" >/dev/null
for plik in "$@"; do
	gh release upload "$TAG" "$plik" --clobber
done
