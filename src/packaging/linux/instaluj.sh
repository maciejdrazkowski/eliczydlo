#!/usr/bin/env bash
# src/packaging/linux/instaluj.sh: instalacja eLiczydła dla bieżącego użytkownika Linuksa, bez roota.
# Odpowiednik instalatora Windows (docs/INSTALACJA-LINUX.md). Instaluje dokładnie tę kompilację, która jest
# zatwierdzona w checkoucie (HEAD) albo w paczce wydania (`paczka.sh`, plik WERSJA): okno i serwer muszą mieć
# tę samą wersję programu.
#
#   bash src/packaging/linux/instaluj.sh [katalog_checkoutu_albo_paczki]
#
# Każda instalacja buduje katalog wydania ~/.local/lib/eliczydlo/wydanie-<sha12>/ z venv (program) i okno
# (pywebview na systemowym GTK). Bez pakietów okna instalacja przechodzi, a program otwiera się w przeglądarce.
# Dowiązanie biezace przełącza się dopiero po imporcie. Domyślny katalog to korzeń repozytorium, w którym leży
# ten skrypt. Ponowne uruchomienie na nowszym commicie podmienia program; config i dane zostają.
set -euo pipefail
umask 022

source "$(dirname "${BASH_SOURCE[0]}")/wspolne.sh"

REPO="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
# Ten sam interpreter, który wybór programu (okno/wybor.py) bierze za systemowy: okno jest z nim zgodne.
PYTHON_SYSTEMOWY="/usr/bin/python3"
PY=""
ZMIENNA_CONFIG=""
TMP=""
NOWE_WYDANIE=""
OKNO_NOWE=""

sprzataj() {
	if [ -n "$OKNO_NOWE" ]; then rm -rf "$OKNO_NOWE"; fi
	if [ -n "$NOWE_WYDANIE" ]; then rm -rf "$NOWE_WYDANIE"; fi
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

# Import programu z venv: stary program (Qt), nowy (wybór programu i strona) i wspólny wiersz poleceń.
# PYTHONSAFEPATH: bieżący katalog nie wchodzi na sys.path, więc import nie trafi w pliki źródłowe,
# tylko w zainstalowane koło.
sprawdz_import() {
	(cd "$TMP" && PYTHONSAFEPATH=1 "$1/bin/python" -c 'import eliczydlo.__main__, eliczydlo.gui.aplikacja, eliczydlo.wejscie_cli, eliczydlo.okno.wybor')
}

# Okno: gi z systemu, GTK 3 i WebKitGTK 4.1 oraz pywebview w środowisku okna.
sprawdz_okno() {
	(cd "$TMP" && PYTHONSAFEPATH=1 "$1/bin/python" -c 'import gi; gi.require_version("Gtk", "3.0"); gi.require_version("WebKit2", "4.1"); from gi.repository import Gtk, WebKit2; import webview')
}

# Czy da się zbudować okno: systemowy Python z ensurepip (pakiet python3-venv) i gi z WebKitGTK 4.1.
# Brak któregokolwiek to nie błąd instalacji, tylko brak okna.
okno_mozliwe() {
	[ -x "$PYTHON_SYSTEMOWY" ] || return 1
	"$PYTHON_SYSTEMOWY" -c 'import ensurepip, gi; gi.require_version("WebKit2", "4.1"); from gi.repository import WebKit2' >/dev/null 2>&1
}

# Wydanie jest gotowe, gdy ma WERSJA z tym SHA i venv się importuje. Gotowego wydania nie buduje się ponownie.
wydanie_gotowe() {
	local wydanie="$1" sha="$2"
	[ -f "$wydanie/WERSJA" ] && [ "$(cat "$wydanie/WERSJA")" = "$sha" ] || return 1
	sprawdz_import "$wydanie/venv" >/dev/null 2>&1
}

# Nazwa nowego wydania: `wydanie-<sha12>`, a gdy ten katalog już istnieje (nieudana albo zepsuta wcześniejsza próba
# tego commita), `wydanie-<sha12>-2` i kolejne. Istniejącego katalogu nie kasujemy: może być w użyciu.
wolna_nazwa_wydania() {
	local baza="$1" nazwa="$1" n=2
	while [ -e "$PROGRAM/$nazwa" ] || [ -L "$PROGRAM/$nazwa" ]; do
		nazwa="$baza-$n"
		n=$((n + 1))
	done
	echo "$nazwa"
}

# Venv programu z zależnościami gui i web (Python 3.14). Powstaje w nowym katalogu wydania; przy błędzie trap
# usuwa tylko ten katalog.
zbuduj_venv() {
	local wydanie="$1" sha="$2" venv="$1/venv"
	NOWE_WYDANIE="$wydanie"
	mkdir -p "$wydanie"
	"$PY" -m venv "$venv" || blad "nie udało się założyć venv (na Ubuntu i Kubuntu brakuje często pakietu python3.14-venv)"
	"$venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$TMP/src/requirements-gui.lock" ||
		blad "pip nie zainstalował zależności z src/requirements-gui.lock"
	# Serwer MCP (`eliczydlo mcp`) w tej samej wersji co testy; wersje reszty z zamka sieci, jak w instalatorze Windows.
	grep -v '^[[:space:]]*-' "$TMP/src/requirements-web.lock" >"$TMP/ograniczenia-mcp.txt"
	"$venv/bin/python" -m pip install --quiet --disable-pip-version-check -c "$TMP/ograniczenia-mcp.txt" "mcp==1.30.0" ||
		blad "pip nie zainstalował mcp==1.30.0 (polecenie eliczydlo mcp)"
	"$venv/bin/python" -m pip install --quiet --disable-pip-version-check --no-deps "$TMP/src" ||
		blad "pip nie zbudował koła programu z commita $sha"
}

# Okno buduje się pod nazwą okno.nowe i dopiero po imporcie staje się `okno`, więc przerwana budowa nie zostawia
# katalogu, który wyglądałby na gotowe okno. `--system-site-packages` zostawia w venv gi z systemu.
zbuduj_okno() {
	local wydanie="$1"
	OKNO_NOWE="$wydanie/okno.nowe"
	rm -rf "$OKNO_NOWE"
	"$PYTHON_SYSTEMOWY" -m venv --system-site-packages "$OKNO_NOWE" ||
		blad "nie udało się założyć venv okna z $PYTHON_SYSTEMOWY"
	"$OKNO_NOWE/bin/python" -m pip install --quiet --disable-pip-version-check -r "$TMP/src/requirements-okno-linux.lock" ||
		blad "pip nie zainstalował zależności okna z src/requirements-okno-linux.lock"
	sprawdz_okno "$OKNO_NOWE" || blad "okno nie importuje gi, GTK 3, WebKitGTK 4.1 ani webview (sprawdź pakiety systemowe)"
	mv -T "$OKNO_NOWE" "$wydanie/okno"
	OKNO_NOWE=""
}

# Okno dokładane do wydania, gdy go jeszcze nie ma. Brak pakietów systemowych nie blokuje instalacji.
uzupelnij_okno() {
	local wydanie="$1"
	if [ -d "$wydanie/okno" ]; then
		return 0
	fi
	if okno_mozliwe; then
		info "buduję okno (pywebview na systemowym GTK) w $(basename "$wydanie")"
		zbuduj_okno "$wydanie"
	else
		info "brak pakietów okna (python3-venv, python3-gi, gir1.2-webkit2-4.1): okna nie ma, program otwiera się w przeglądarce"
		info "żeby dostać okno: sudo apt install python3-venv python3-gi gir1.2-webkit2-4.1, potem uruchom instaluj.sh ponownie"
	fi
}

# Czy jakiś proces działa z tego katalogu. Launcher wpisuje rozwinięty katalog do argv procesu, więc szukamy go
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

# Dowiązanie biezace dopiero po udanym imporcie. Poprzednie wydanie zapisuje się w pliku `poprzednie`, żeby
# sprzątanie wiedziało, co zostawić także przy ponownej instalacji tego samego commita.
przelacz_biezace() {
	local nazwa="$1" stary
	stary="$(readlink "$BIEZACE" 2>/dev/null || true)"
	if [ "$stary" = "$nazwa" ]; then
		return 0
	fi
	ln -sfn "$nazwa" "$PROGRAM/biezace.nowe"
	mv -Tf "$PROGRAM/biezace.nowe" "$BIEZACE"
	printf '%s\n' "$stary" >"$PROGRAM/poprzednie.nowe"
	mv -f "$PROGRAM/poprzednie.nowe" "$PROGRAM/poprzednie"
	info "biezace -> $nazwa"
}

# Sprzątanie: zostaje wydanie bieżące i poprzednie. Starsze wydanie-*, dawne venv-* z układu 0.2.1 i dowiązanie venv
# znikają, gdy nic z nich nie działa. Działający zostaje i znika przy kolejnej instalacji po zamknięciu programu.
sprzataj_wydania() {
	local nowe="$1" poprzednie d nazwa
	poprzednie="$(cat "$PROGRAM/poprzednie" 2>/dev/null || true)"
	shopt -s nullglob
	for d in "$PROGRAM"/wydanie-* "$PROGRAM"/venv-*; do
		[ -d "$d" ] && [ ! -L "$d" ] || continue
		nazwa="$(basename "$d")"
		if [ "$nazwa" = "$nowe" ] || [ "$nazwa" = "$poprzednie" ]; then
			continue
		fi
		if czy_w_uzyciu "$d" || czy_w_uzyciu "$d/venv" || czy_w_uzyciu "$d/okno"; then
			info "zostawiam $nazwa: działa z niego program (zniknie przy kolejnej instalacji, gdy program zostanie zamknięty)"
		else
			rm -rf "$d"
		fi
	done
	shopt -u nullglob
	if [ -L "$PROGRAM/venv" ]; then
		if [ ! -e "$PROGRAM/venv" ] || ! czy_w_uzyciu "$(readlink -f "$PROGRAM/venv")"; then
			rm -f "$PROGRAM/venv"
		fi
	fi
}

# Polecenie rozwija dowiązanie biezace przy starcie: proces trzyma ścieżkę swojego wydania, a nie dowiązanie,
# które następna instalacja przełączy.
napisz_polecenie() {
	local plik="$1" modul="$2" tmp="$1.tmp"
	{
		echo '#!/usr/bin/env bash'
		echo '# Wygenerowane przez src/packaging/linux/instaluj.sh; następna instalacja je nadpisze.'
		echo '# Katalog wydania rozwijany przy starcie: proces trzyma ścieżkę swojego wydania, a nie dowiązanie biezace, które następna instalacja przełączy.'
		echo 'export PYTHONSAFEPATH=1'
		printf 'export %s="${%s:-%s}"\n' "$ZMIENNA_CONFIG" "$ZMIENNA_CONFIG" "$DANE/config.toml"
		printf 'exec "$(readlink -f %q)/venv/bin/python" -m %s "$@"\n' "$BIEZACE" "$modul"
	} >"$tmp"
	chmod 0755 "$tmp"
	mv -f "$tmp" "$plik"
}

zainstaluj_polecenia() {
	mkdir -p "$BIN" "$DANE"
	napisz_polecenie "$POLECENIE_CLI" eliczydlo.wejscie_cli
	napisz_polecenie "$POLECENIE_OKNO" eliczydlo.okno.wybor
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
Actions=NoweKsiegi;Przegladarka;

[Desktop Action NoweKsiegi]
Name=Nowe księgi
Exec="$POLECENIE_OKNO" --nowe-ksiegi

[Desktop Action Przegladarka]
Name=Otwórz w przeglądarce
Exec="$POLECENIE_OKNO" --przegladarka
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

# Odmowa przy starym pliku: firma, która nadal prowadzi się w starym programie, zatrzymuje instalację przed budową
# wydania i przełączeniem `biezace`. Sprawdzenie tylko czyta pliki, więc przy odmowie nic nie zostaje zmienione.
# Katalog danych wyboru programu to ~/.eliczydlo (ten sam co w okno/wybor.py, bez APPDATA).
kontroluj_stare_firmy() {
	local katalog="$HOME/.eliczydlo" wynik kod=0
	wynik="$(cd "$TMP" && PYTHONSAFEPATH=1 PYTHONPATH="$TMP/src" "$PY" "$TMP/src/packaging/wspolne/sprawdz_firmy.py" --rejestr "$katalog/podmioty.toml" --okno "$katalog/okno.toml")" || kod=$?
	if [ "$kod" -ne 0 ]; then
		printf '%s\n' "$wynik" >&2
		blad "instalacja przerwana, sprawdz_firmy zwrócił kod $kod"
	fi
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
	nazwa="wydanie-${sha:0:12}"
	znajdz_pythona
	info "Python: $PY"
	eksportuj_commit "$sha"
	kontroluj_stare_firmy
	mkdir -p "$PROGRAM" "$DANE"
	if wydanie_gotowe "$PROGRAM/$nazwa" "$sha"; then
		info "$nazwa już działa z tym commitem, nie buduję go ponownie"
	else
		nazwa="$(wolna_nazwa_wydania "$nazwa")"
		zbuduj_venv "$PROGRAM/$nazwa" "$sha"
		sprawdz_import "$PROGRAM/$nazwa/venv" ||
			blad "import programu w $PROGRAM/$nazwa/venv nie działa (przy PySide6 często brak bibliotek systemowych Qt, lista w docs/INSTALACJA-LINUX.md)"
		printf '%s\n' "$sha" >"$PROGRAM/$nazwa/WERSJA"
	fi
	uzupelnij_okno "$PROGRAM/$nazwa"
	ZMIENNA_CONFIG="$(cd "$TMP" && PYTHONSAFEPATH=1 "$PROGRAM/$nazwa/venv/bin/python" -c 'from eliczydlo.core.config import ZMIENNA_SRODOWISKOWA_CONFIG as z; print(z)')"
	[[ "$ZMIENNA_CONFIG" =~ ^[A-Z_][A-Z0-9_]*$ ]] || blad "nieprawidłowa nazwa zmiennej configu z kodu: '$ZMIENNA_CONFIG'"
	przelacz_biezace "$nazwa"
	NOWE_WYDANIE=""
	sprzataj_wydania "$nazwa"
	zainstaluj_polecenia
	zainstaluj_skroty
	zainstaluj_zmienna
	ostrzez_path
	info "OK: $sha, biezace -> $nazwa"
}

# Wywołanie tylko przy uruchomieniu skryptu, nie przy `source` (testy wołają pojedyncze funkcje).
if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
