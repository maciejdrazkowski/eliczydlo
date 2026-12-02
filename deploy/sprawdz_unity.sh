#!/bin/bash
# Sprawdza jednostki z deploy/systemd przez `systemd-analyze verify` (WSL albo serwer, bez roota, niczego nie
# instaluje).
#
# Kopiuje jednostki do katalogu tymczasowego z prawami 0644 (system plików Windows daje 0777), instancję szablonu
# eliczydlo-cli@.service sprawdza jako eliczydlo-cli@1122003017.service. Pomija wyłącznie uwagi oczekiwane poza
# serwerem po instalacji: brak interpretera /usr/local/lib/eliczydlo/venv (kod jest dopiero po instaluj.sh)
# oraz brak użytkowników eliczydlo* (zakłada ich instaluj.sh). Każda inna uwaga = błąd.
# Użycie: bash deploy/sprawdz_unity.sh   (kod wyjścia 0 = czysto)
set -euo pipefail
KAT="$(cd "$(dirname "${BASH_SOURCE[0]}")/systemd" && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
cp "$KAT"/* "$T"/
chmod 0644 "$T"/*
cp "$T/eliczydlo-cli@.service" "$T/eliczydlo-cli@1122003017.service"
cd "$T"
wynik="$(systemd-analyze verify "$T"/*.service "$T"/*.socket "$T"/*.timer 2>&1 || true)"
uwagi="$(printf '%s\n' "$wynik" | grep -v \
	-e '/usr/local/lib/eliczydlo/venv/bin/python.*No such file or directory' \
	-e "Failed to resolve user 'eliczydlo" \
	-e "Failed to resolve group 'eliczydlo" \
	-e '^$' || true)"
if [ -n "$uwagi" ]; then
	printf '%s\n' "$uwagi" >&2
	echo "sprawdz_unity.sh: BLAD" >&2
	exit 1
fi
echo "sprawdz_unity.sh: OK ($(find "$T" -type f | wc -l) jednostek, systemd $(systemd-analyze --version | head -1 | awk '{print $2}'))"
