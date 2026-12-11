#!/usr/bin/env bash
# src/packaging/linux/odinstaluj.sh: usuwa program eLiczydło dla bieżącego użytkownika. Zostawia config
# i dane w ~/.local/share/eliczydlo, jak odinstalowanie na Windows: ponowna instalacja zastaje księgę.
#
#   bash src/packaging/linux/odinstaluj.sh
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/wspolne.sh"

[ "$#" -eq 0 ] || blad "użycie: odinstaluj.sh (bez argumentów)"

pulpit="$(katalog_pulpitu)"
rm -rf "$PROGRAM"
rm -f "$POLECENIE_CLI" "$POLECENIE_OKNO" "$DESKTOP_PLIK" "$IKONA_PLIK" "$ENVIRONMENTD_PLIK"
if [ -n "$pulpit" ]; then
	rm -f "$pulpit/eliczydlo.desktop"
fi
if command -v update-desktop-database >/dev/null 2>&1; then
	update-desktop-database "$(dirname "$DESKTOP_PLIK")" 2>/dev/null || true
fi
info "usunięto program, polecenia, skróty i environment.d"
if [ -d "$DANE" ]; then
	info "zostały config i dane: $DANE"
fi
