# Wspólne ścieżki i komunikaty instalatora Linux. Plik tylko do `source` z instaluj.sh, odinstaluj.sh
# i test_instalatora.sh, żeby ścieżki leżały w jednym miejscu.
#
# Program leży w ~/.local/lib/eliczydlo: katalogi wydań wydanie-<sha12>/ (venv, okno, WERSJA) i dowiązanie
# biezace do bieżącego wydania. Config i dane w ~/.local/share/eliczydlo. Rozdział jak na Windows:
# `podmiot zaloz` wymaga pustego katalogu, a program nie może leżeć w katalogu, w którym powstaje podmiot.

if [ -z "${HOME:-}" ] || [ "$HOME" = / ]; then
	echo "$(basename "$0"): BŁĄD: nieprawidłowy katalog domowy (HOME='${HOME:-}')" >&2
	exit 1
fi

PROGRAM="$HOME/.local/lib/eliczydlo"
BIEZACE="$PROGRAM/biezace"
DANE="$HOME/.local/share/eliczydlo"
BIN="$HOME/.local/bin"
POLECENIE_CLI="$BIN/eliczydlo"
POLECENIE_OKNO="$BIN/eliczydlo-okno"
DESKTOP_PLIK="$HOME/.local/share/applications/eliczydlo.desktop"
IKONA_PLIK="$HOME/.local/share/icons/hicolor/scalable/apps/eliczydlo.svg"
ENVIRONMENTD_PLIK="$HOME/.config/environment.d/eliczydlo.conf"

blad() {
	echo "$(basename "$0"): BŁĄD: $*" >&2
	exit 1
}

info() {
	echo "$(basename "$0"): $*"
}

# Katalog pulpitu według xdg-user-dir. Pusty wynik, gdy narzędzia brak, katalog nie istnieje albo
# wskazuje katalog domowy (tak XDG oznacza wyłączony pulpit).
katalog_pulpitu() {
	local katalog=""
	if command -v xdg-user-dir >/dev/null 2>&1; then
		katalog="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
	fi
	if [ -n "$katalog" ] && [ "$katalog" != "$HOME" ] && [ -d "$katalog" ]; then
		printf '%s\n' "$katalog"
	fi
	return 0
}
