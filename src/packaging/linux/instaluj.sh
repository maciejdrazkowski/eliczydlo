#!/usr/bin/env bash
# src/packaging/linux/instaluj.sh: instalacja eLiczydła dla bieżącego użytkownika Linuksa, bez roota.
# Odpowiednik instalatora Windows (docs/INSTALACJA-LINUX.md). Instaluje dokładnie tę kompilację, która jest
# zatwierdzona w checkoucie (HEAD) albo w paczce wydania (`paczka.sh`, plik WERSJA): okno i serwer muszą mieć
# tę samą wersję programu.
#
#   bash src/packaging/linux/instaluj.sh [katalog_checkoutu_albo_paczki]
#
# Domyślny katalog to korzeń repozytorium, w którym leży ten skrypt. Ponowne uruchomienie na nowszym
# commicie podmienia program; config i dane (~/.local/share/eliczydlo) zostają.
set -euo pipefail
umask 022

source "$(dirname "${BASH_SOURCE[0]}")/wspolne.sh"

REPO="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
PY=""
ZMIENNA_CONFIG=""
TMP=""
NOWY_VENV=""

sprzataj() {
	if [ -n "$NOWY_VENV" ]; then rm -rf "$NOWY_VENV"; fi
	if [ -n "$TMP" ]; then rm -rf "$TMP"; fi
}
trap sprzataj EXIT

# Paczka wydania (`paczka.sh`) rozpakowana to katalog bez .git z plikiem WERSJA. Checkout ma .git i nie ma WERSJA.
czy_paczka() {
	[ -f "$REPO/WERSJA" ] && [ ! -e "$REPO/.git" ]
}

sprawdz_wejscie() {
	[ "$(id -u)" -ne 0 ] || blad "nie uruchamiaj jako root: program instaluje się w katalogu domowym użytkownika"
	[ -d "$REPO" ] || blad "brak katalogu $REPO"
	REPO="$(cd "$REPO" && pwd)"
	[ -f "$REPO/src/pyproject.toml" ] && [ -f "$REPO/src/packaging/linux/wspolne.sh" ] ||
		blad "$REPO to nie checkout ani paczka eLiczydła (brak src/pyproject.toml)"
	if czy_paczka; then
		return 0
	fi
	command -v git >/dev/null 2>&1 || blad "brak git w PATH (sudo apt install git)"
	git -C "$REPO" rev-parse --verify --quiet HEAD >/dev/null ||
		blad "$REPO nie jest checkoutem git z zatwierdzonym HEAD"
	# Instalowany jest commit, nie pliki na dysku: zmiana w plikach śledzonych rozjechałaby okno i serwer.
	if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no)" ]; then
		blad "$REPO ma niezatwierdzone zmiany w plikach śledzonych; zatwierdź je albo cofnij, potem uruchom instalację"
	fi
}

# SHA instalowanego commita: HEAD checkoutu albo wpisany w paczce przez paczka.sh (paczka nie ma historii git).
sha_zrodla() {
	local sha
	if czy_paczka; then
		sha="$(cat "$REPO/WERSJA")"
		[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || blad "$REPO/WERSJA nie zawiera SHA commita (40 znaków szesnastkowych)"
		echo "$sha"
	else
		git -C "$REPO" rev-parse HEAD
	fi
}

# Python 3.14: systemowy `python3.14` z PATH, a gdy go brak, Python pobrany przez uv do ~/.local/lib/eliczydlo/python.
# Brak obu to odmowa: program nie zgaduje, którego interpretera użyć.
znajdz_pythona() {
	if command -v python3.14 >/dev/null 2>&1; then
		PY="$(command -v python3.14)"
	elif command -v uv >/dev/null 2>&1; then
		info "brak python3.14 w PATH: uv pobiera Python 3.14 do $PROGRAM/python"
		UV_PYTHON_INSTALL_DIR="$PROGRAM/python" uv python install 3.14 || blad "uv nie zainstalował Pythona 3.14"
		PY="$(UV_PYTHON_INSTALL_DIR="$PROGRAM/python" uv python find 3.14)" || blad "uv nie znalazł Pythona 3.14"
	else
		blad "brak python3.14 w PATH i brak uv. Zainstaluj jedno z: pakiet python3.14 z python3.14-venv (systemowy), albo uv (https://docs.astral.sh/uv/, np. curl -LsSf https://astral.sh/uv/install.sh | sh); przy uv instalator sam pobierze Python 3.14"
	fi
	"$PY" -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 14) else 1)' ||
		blad "$PY nie jest Pythonem 3.14"
}

# Kopie w katalogu tymczasowym z commita (`git archive`): koło budowane z tego, co zatwierdzono, bez śladów
# budowy w checkoucie i bez plików roboczych. Z paczki kopiowane są te same ścieżki, bo paczka jest już commitem.
eksportuj_commit() {
	local sha="$1"
	TMP="$(mktemp -d "${TMPDIR:-/tmp}/eliczydlo-instalacja.XXXXXX")"
	if czy_paczka; then
		tar -cf - -C "$REPO" src docs/logo.svg | tar -xf - -C "$TMP"
	else
		git -C "$REPO" archive --format=tar "$sha" src docs/logo.svg | tar -x -C "$TMP"
	fi
}

# Import programu z venv. PYTHONSAFEPATH: bieżący katalog nie wchodzi na sys.path, więc import nie trafi
# w pliki źródłowe, tylko w zainstalowane koło.
sprawdz_import() {
	(cd "$TMP" && PYTHONSAFEPATH=1 "$1/bin/python" -c 'import eliczydlo.__main__, eliczydlo.gui.aplikacja')
}

# Venv z tym samym commitem, który już działa: ponowna instalacja tej kompilacji go nie buduje.
venv_gotowy() {
	local venv="$1" sha="$2"
	[ -f "$venv/WERSJA" ] && [ "$(cat "$venv/WERSJA")" = "$sha" ] || return 1
	sprawdz_import "$venv" >/dev/null 2>&1
}

# Nazwa nowego venv: `venv-<sha>`, a gdy ten katalog już istnieje (nieudana albo zepsuta wcześniejsza próba
# tego commita), `venv-<sha>-2` i kolejne. Istniejącego katalogu nie kasujemy: może być celem dowiązania `venv`,
# z którego działa okno albo serwer.
wolna_nazwa_venv() {
	local baza="$1" nazwa="$1" n=2
	while [ -e "$PROGRAM/$nazwa" ] || [ -L "$PROGRAM/$nazwa" ]; do
		nazwa="$baza-$n"
		n=$((n + 1))
	done
	echo "$nazwa"
}

# Venv powstaje pod wolną nazwą i przy błędzie trap usuwa tylko ten nowy katalog.
zbuduj_venv() {
	local nazwa="$1" sha="$2" venv="$PROGRAM/$1"
	NOWY_VENV="$venv"
	"$PY" -m venv "$venv" || blad "nie udało się założyć venv (na Ubuntu i Kubuntu brakuje często pakietu python3.14-venv)"
	"$venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$TMP/src/requirements-gui.lock" ||
		blad "pip nie zainstalował zależności z src/requirements-gui.lock"
	# Serwer MCP (`eliczydlo mcp`) w tej samej wersji co testy; wersje reszty z zamka sieci, jak w instalatorze Windows.
	grep -v '^[[:space:]]*-' "$TMP/src/requirements-web.lock" >"$TMP/ograniczenia-mcp.txt"
	"$venv/bin/python" -m pip install --quiet --disable-pip-version-check -c "$TMP/ograniczenia-mcp.txt" "mcp==1.30.0" ||
		blad "pip nie zainstalował mcp==1.30.0 (polecenie eliczydlo mcp)"
	"$venv/bin/python" -m pip install --quiet --disable-pip-version-check --no-deps "$TMP/src" ||
		blad "pip nie zbudował koła programu z commita $sha"
	printf '%s\n' "$sha" >"$venv/WERSJA"
}

# Czy jakiś proces działa z tego venv. Launcher wpisuje rozwinięty katalog venv do argv procesu, więc szukamy go
# w /proc. grep na pliku, nie potok: `grep -q` zamykający potok zgłosiłby SIGPIPE przy `pipefail`.
czy_w_uzyciu() {
	local plik
	for plik in /proc/[0-9]*/cmdline; do
		if grep -qaF -- "$1/bin/python" "$plik" 2>/dev/null; then
			return 0
		fi
	done
	return 1
}

# Dowiązanie `venv` dopiero po udanym imporcie. Poprzedni venv zostaje, żeby dało się cofnąć wymianę;
# pozostałe venv-* znikają, chyba że z którego działa proces (ten dalej importuje z własnego katalogu).
# Ponowna instalacja tego samego commita nie rusza dowiązania ani venvów.
przelacz_venv() {
	local nazwa="$1" poprzedni d nazwa_d
	poprzedni="$(readlink "$PROGRAM/venv" 2>/dev/null || true)"
	if [ "$poprzedni" = "$nazwa" ]; then
		NOWY_VENV=""
		return 0
	fi
	ln -sfn "$nazwa" "$PROGRAM/venv.nowy"
	mv -Tf "$PROGRAM/venv.nowy" "$PROGRAM/venv"
	NOWY_VENV=""
	for d in "$PROGRAM"/venv-*; do
		[ -d "$d" ] && [ ! -L "$d" ] || continue
		nazwa_d="$(basename "$d")"
		if [ "$nazwa_d" != "$nazwa" ] && [ "$nazwa_d" != "$poprzedni" ]; then
			if czy_w_uzyciu "$d"; then
				info "zostawiam $nazwa_d: działa z niego program (zniknie przy kolejnej instalacji, gdy program zostanie zamknięty)"
			else
				rm -rf "$d"
			fi
		fi
	done
	info "venv -> $nazwa"
}

napisz_polecenie() {
	local plik="$1" modul="$2" tmp="$1.tmp"
	{
		echo '#!/usr/bin/env bash'
		echo '# Wygenerowane przez src/packaging/linux/instaluj.sh; następna instalacja je nadpisze.'
		echo '# Katalog venv rozwijany przy starcie: proces trzyma ścieżkę swojego venv, a nie dowiązanie, które następna instalacja przełączy.'
		echo 'export PYTHONSAFEPATH=1'
		printf 'export %s="${%s:-%s}"\n' "$ZMIENNA_CONFIG" "$ZMIENNA_CONFIG" "$DANE/config.toml"
		printf 'exec "$(readlink -f %q)/bin/python" -m %s "$@"\n' "$PROGRAM/venv" "$modul"
	} >"$tmp"
	chmod 0755 "$tmp"
	mv -f "$tmp" "$plik"
}

zainstaluj_polecenia() {
	mkdir -p "$BIN" "$DANE"
	napisz_polecenie "$POLECENIE_CLI" eliczydlo.wejscie_cli
	napisz_polecenie "$POLECENIE_OKNO" eliczydlo.gui
}

zainstaluj_skroty() {
	local pulpit plik
	mkdir -p "$(dirname "$IKONA_PLIK")" "$(dirname "$DESKTOP_PLIK")"
	install -m 0644 "$TMP/docs/logo.svg" "$IKONA_PLIK"
	plik="$DESKTOP_PLIK.tmp"
	cat >"$plik" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=eLiczydło
Comment=Program księgowy dla JDG i spółki z o.o.
Exec="$POLECENIE_OKNO"
Icon=eliczydlo
Terminal=false
Categories=Office;Finance;
StartupNotify=true
EOF
	chmod 0644 "$plik"
	mv -f "$plik" "$DESKTOP_PLIK"
	if command -v update-desktop-database >/dev/null 2>&1; then
		update-desktop-database "$(dirname "$DESKTOP_PLIK")" || info "ostrzeżenie: update-desktop-database nie odświeżyło menu aplikacji"
	fi
	pulpit="$(katalog_pulpitu)"
	if [ -n "$pulpit" ]; then
		install -m 0755 "$DESKTOP_PLIK" "$pulpit/eliczydlo.desktop"
		if command -v gio >/dev/null 2>&1; then
			gio set "$pulpit/eliczydlo.desktop" metadata::trusted true ||
				info "ostrzeżenie: gio nie oznaczyło skrótu na pulpicie jako zaufanego"
		fi
		info "skrót na pulpicie: $pulpit/eliczydlo.desktop"
	else
		info "brak katalogu pulpitu (xdg-user-dir): skrót jest tylko w menu aplikacji"
	fi
}

# Zmienna configu dla sesji graficznej. Tylko gdy użytkownik nie ma własnej wartości: jego wybór wygrywa.
zainstaluj_zmienna() {
	if [ -n "${!ZMIENNA_CONFIG:-}" ]; then
		info "$ZMIENNA_CONFIG ustawiona przez użytkownika (${!ZMIENNA_CONFIG}): environment.d bez zmian"
		return 0
	fi
	mkdir -p "$(dirname "$ENVIRONMENTD_PLIK")"
	printf '%s=%s\n' "$ZMIENNA_CONFIG" "$DANE/config.toml" >"$ENVIRONMENTD_PLIK.tmp"
	mv -f "$ENVIRONMENTD_PLIK.tmp" "$ENVIRONMENTD_PLIK"
	info "$ZMIENNA_CONFIG=$DANE/config.toml w $ENVIRONMENTD_PLIK (sesja graficzna od następnego logowania)"
}

ostrzez_path() {
	case ":$PATH:" in
		*":$BIN:"*) ;;
		*) info "uwaga: $BIN nie jest w PATH w tej sesji; Ubuntu i Kubuntu dodają ~/.local/bin przy logowaniu, gdy katalog istnieje" ;;
	esac
}

main() {
	[ "$#" -le 1 ] || blad "użycie: instaluj.sh [katalog_checkoutu]"
	sprawdz_wejscie
	local sha nazwa
	sha="$(sha_zrodla)"
	nazwa="venv-${sha:0:12}"
	znajdz_pythona
	info "Python: $PY"
	eksportuj_commit "$sha"
	mkdir -p "$PROGRAM" "$DANE"
	if venv_gotowy "$PROGRAM/$nazwa" "$sha"; then
		info "$nazwa już działa z tym commitem, nie buduję go ponownie"
	else
		nazwa="$(wolna_nazwa_venv "$nazwa")"
		zbuduj_venv "$nazwa" "$sha"
		sprawdz_import "$PROGRAM/$nazwa" ||
			blad "import programu w $PROGRAM/$nazwa nie działa (przy PySide6 często brak bibliotek systemowych Qt, lista w docs/INSTALACJA-LINUX.md)"
	fi
	ZMIENNA_CONFIG="$(cd "$TMP" && PYTHONSAFEPATH=1 "$PROGRAM/$nazwa/bin/python" -c 'from eliczydlo.core.config import ZMIENNA_SRODOWISKOWA_CONFIG as z; print(z)')"
	[[ "$ZMIENNA_CONFIG" =~ ^[A-Z_][A-Z0-9_]*$ ]] || blad "nieprawidłowa nazwa zmiennej configu z kodu: '$ZMIENNA_CONFIG'"
	przelacz_venv "$nazwa"
	zainstaluj_polecenia
	zainstaluj_skroty
	zainstaluj_zmienna
	ostrzez_path
	info "OK: $sha, venv -> $nazwa"
}

main "$@"
