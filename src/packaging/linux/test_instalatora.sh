#!/usr/bin/env bash
# src/packaging/linux/test_instalatora.sh: test instalatora Linux na czystym runnerze w czterech krokach
# (wzór: src/packaging/windows/test_instalatora.ps1). Każdy krok to osobny krok workflow, więc awaria
# wskazuje, co zawiodło:
#   instaluj    instaluj.sh z tego checkoutu: program poza katalogiem danych, polecenia, skróty, environment.d,
#               skrót na pulpicie sesji (katalog pulpitu zakłada xdg-user-dirs-update)
#   bez-pulpitu instaluj.sh w osobnym domu bez katalogu pulpitu: instalacja przechodzi, skrót tylko w menu
#   dymny       CLI --help, okno bez configu (log w dane/logi), podmiot zaloz w katalogu danych, okno na tym configu
#   nawierzch   instalacja innego commita na wierzch: config i baza zostają, zmienna ustawiona przez
#               użytkownika nie jest nadpisana, dowiązanie venv wskazuje nowy commit
#   odinstaluj  odinstalowanie: program znika, config i dane zostają
#   paczka      paczka.sh z tego commita, rozpakowana w osobnym domu bez git: instalacja z SHA z pliku WERSJA
#
#   ZMIENNA_CONFIG=<nazwa> bash src/packaging/linux/test_instalatora.sh <krok>
#
# ZMIENNA_CONFIG to nazwa z kodu (`eliczydlo.core.config.ZMIENNA_SRODOWISKOWA_CONFIG`), wczytana w workflow.
set -euo pipefail

KATALOG="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$KATALOG/../../.." && pwd)"
: "${ZMIENNA_CONFIG:?brak ZMIENNA_CONFIG (nazwa zmiennej configu z kodu)}"
KROK="${1:?użycie: test_instalatora.sh instaluj|bez-pulpitu|dymny|nawierzch|odinstaluj|paczka}"
SEKUNDY_OKNA=12
NIP_TESTOWY=1234563218
TMP="${RUNNER_TEMP:-${TMPDIR:-/tmp}}/test-instalatora-linux"
DZIENNIKI="$TMP/dzienniki"
mkdir -p "$DZIENNIKI"

if [ "$KROK" = bez-pulpitu ]; then
	# Czysty runner nie ma sesji graficznej, więc katalogu pulpitu nie ma. Ten krok idzie we własnym domu,
	# bo instalacja zapisuje w HOME, a kroki po `instaluj` potrzebują pulpitu z sesji.
	# Pamięć podręczna pip zostaje w prawdziwym domu (XDG_CACHE_HOME), żeby drugi venv nie ściągał wszystkiego od nowa.
	XDG_CACHE_HOME="${XDG_CACHE_HOME:-$HOME/.cache}"
	HOME="$TMP/dom-bez-pulpitu"
	XDG_CONFIG_HOME="$HOME/.config"
	rm -rf "$HOME"
	mkdir -p "$HOME"
	export HOME XDG_CACHE_HOME XDG_CONFIG_HOME
fi
source "$KATALOG/wspolne.sh"

wymagaj() {
	local opis="$1"
	shift
	if "$@"; then
		echo "OK: $opis"
	else
		echo "NIE SPEŁNIONE: $opis" >&2
		exit 1
	fi
}

zawiera() {
	grep -qF -- "$2" "$1"
}

zawiera_tekst() {
	grep -qF -- "$2" <<<"$1"
}

brak_w_pliku() {
	! grep -qF -- "$2" "$1"
}

# Uruchomienie z dziennikiem: przy błędzie wypisuje dziennik i kończy test.
uruchom_z_dziennikiem() {
	local dziennik="$1"
	shift
	if ! "$@" >"$dziennik" 2>&1; then
		cat "$dziennik" >&2
		echo "NIE SPEŁNIONE: $(basename "$dziennik") (polecenie: $*)" >&2
		exit 1
	fi
}

# Start okna: czeka do 90 s na gui.log w dane/logi (zimny start), potem SEKUNDY_OKNA na ewentualny upadek.
# Ustawia ZYJE (1 gdy okno żyje po czasie) i KOD (kod wyjścia, gdy nie żyje).
uruchom_okno() {
	local temp="$1" pid i
	ZYJE=0
	KOD=""
	mkdir -p "$temp"
	env TMPDIR="$temp" QT_QPA_PLATFORM=offscreen "$POLECENIE_OKNO" >"$DZIENNIKI/okno-$(date +%s%N).out" 2>&1 &
	pid=$!
	for ((i = 0; i < 90; i++)); do
		if [ -n "$(find "$DANE/dane/logi" -name gui.log -print -quit 2>/dev/null)" ]; then break; fi
		kill -0 "$pid" 2>/dev/null || break
		sleep 1
	done
	sleep "$SEKUNDY_OKNA"
	if kill -0 "$pid" 2>/dev/null; then
		ZYJE=1
		kill "$pid" 2>/dev/null || true
		wait "$pid" 2>/dev/null || true
	else
		set +e
		wait "$pid"
		KOD=$?
		set -e
	fi
}

gui_log() {
	find "$DANE/dane/logi" -name 'gui.log*' -print -quit 2>/dev/null
}

gio_zaufany() {
	# Wynik do zmiennej, nie potok: `grep -q` zamykający potok zgłosiłby SIGPIPE jako błąd przy `pipefail`.
	local info
	info="$(gio info -a metadata::trusted "$1")"
	grep -qF 'metadata::trusted: true' <<<"$info"
}

liczba_venvow() {
	local tablica=()
	shopt -s nullglob
	tablica=("$PROGRAM"/venv-*)
	shopt -u nullglob
	echo "${#tablica[@]}"
}

sha_pliku() {
	sha256sum "$1" | cut -d' ' -f1
}

sprawdz_instalacje() {
	local sha="$1" pulpit
	wymagaj "instalator kończy się OK z SHA i nazwą venv" zawiera "$DZIENNIKI/instalacja-$sha.log" "instaluj.sh: OK: $sha, venv -> venv-${sha:0:12}"
	wymagaj "dowiązanie venv wskazuje venv-${sha:0:12}" test "$(readlink "$PROGRAM/venv")" = "venv-${sha:0:12}"
	wymagaj "WERSJA w venv to SHA z checkoutu" test "$(cat "$PROGRAM/venv/WERSJA")" = "$sha"
	wymagaj "program jest w katalogu programu, nie w katalogu danych" test ! -e "$DANE/venv"
	wymagaj "jest polecenie eliczydlo (wiersz poleceń)" test -x "$POLECENIE_CLI"
	wymagaj "jest polecenie eliczydlo-okno" test -x "$POLECENIE_OKNO"
	wymagaj "polecenie eliczydlo ustawia zmienną configu, gdy użytkownik nie ma własnej" zawiera "$POLECENIE_CLI" "export $ZMIENNA_CONFIG="
	wymagaj "plik .desktop ma nazwę eLiczydło" zawiera "$DESKTOP_PLIK" "Name=eLiczydło"
	wymagaj "plik .desktop ma Categories=Office;Finance;" zawiera "$DESKTOP_PLIK" "Categories=Office;Finance;"
	wymagaj "jest ikona w hicolor/scalable" test -f "$IKONA_PLIK"
	wymagaj "environment.d wskazuje config w katalogu danych" zawiera "$ENVIRONMENTD_PLIK" "$ZMIENNA_CONFIG=$DANE/config.toml"
	pulpit="$(katalog_pulpitu)"
	wymagaj "jest katalog pulpitu według xdg-user-dir" test -n "$pulpit"
	wymagaj "jest skrót na pulpicie" test -f "$pulpit/eliczydlo.desktop"
	# Zaufanie skrótu (metadata::trusted) zapisuje gio tylko przy działającym gvfs. Na czystym runnerze gio
	# tego nie zapisuje („Setting attribute metadata::trusted not supported”), więc instalator ostrzega. Test
	# wymaga jednego z dwóch wyników: skrót zaufany, albo ostrzeżenie w dzienniku; cisza nie wchodzi w grę.
	if command -v gio >/dev/null 2>&1; then
		if gio_zaufany "$pulpit/eliczydlo.desktop"; then
			echo "OK: skrót na pulpicie jest zaufany (gio)"
		else
			wymagaj "bez zaufania skrótu instalator ostrzega w dzienniku" zawiera "$DZIENNIKI/instalacja-$sha.log" "ostrzeżenie: gio nie oznaczyło skrótu na pulpicie jako zaufanego"
		fi
	fi
}

krok_instaluj() {
	local sha
	sha="$(git -C "$REPO" rev-parse HEAD)"
	wymagaj "katalog programu nie istnieje przed instalacją" test ! -e "$PROGRAM"
	wymagaj "config nie istnieje przed instalacją" test ! -e "$DANE/config.toml"
	# Sesja graficzna zakłada katalogi użytkownika (XDG). Czysty runner sesji nie ma, więc robi to
	# xdg-user-dirs-update: po nim katalog pulpitu istnieje, a instalator ma na nim położyć skrót.
	wymagaj "narzędzie xdg-user-dirs-update jest w runnerze" command -v xdg-user-dirs-update
	xdg-user-dirs-update
	wymagaj "katalog pulpitu sesji istnieje przed instalacją" test -d "$(xdg-user-dir DESKTOP)"
	uruchom_z_dziennikiem "$DZIENNIKI/instalacja-$sha.log" bash "$REPO/src/packaging/linux/instaluj.sh" "$REPO"
	sprawdz_instalacje "$sha"
	wymagaj "katalog danych istnieje po instalacji" test -d "$DANE"
}

krok_bez_pulpitu() {
	local sha
	sha="$(git -C "$REPO" rev-parse HEAD)"
	wymagaj "w domu testowym nie ma katalogu pulpitu (xdg-user-dir)" test -z "$(katalog_pulpitu)"
	uruchom_z_dziennikiem "$DZIENNIKI/bez-pulpitu-$sha.log" bash "$REPO/src/packaging/linux/instaluj.sh" "$REPO"
	wymagaj "instalator kończy się OK bez katalogu pulpitu z SHA i nazwą venv" zawiera "$DZIENNIKI/bez-pulpitu-$sha.log" "instaluj.sh: OK: $sha, venv -> venv-${sha:0:12}"
	wymagaj "instalator mówi, że skrót jest tylko w menu aplikacji" zawiera "$DZIENNIKI/bez-pulpitu-$sha.log" "brak katalogu pulpitu (xdg-user-dir): skrót jest tylko w menu aplikacji"
	wymagaj "skrót jest w menu aplikacji" test -f "$DESKTOP_PLIK"
	wymagaj "nie powstał skrót na pulpicie" test ! -e "$HOME/Desktop/eliczydlo.desktop"
	wymagaj "polecenie eliczydlo działa bez pulpitu" "$POLECENIE_CLI" --help >/dev/null
	wymagaj "program jest w katalogu programu" test -L "$PROGRAM/venv"
	echo "bez-pulpitu dla $sha: OK"
}

krok_dymny() {
	local sha pomoc log temp_bez_configu
	sha="$(git -C "$REPO" rev-parse HEAD)"
	pomoc="$("$POLECENIE_CLI" --help)"
	wymagaj "eliczydlo --help kończy się kodem 0 i zaczyna się od 'usage: eliczydlo'" zawiera_tekst "$pomoc" "usage: eliczydlo"

	# Start bez configu: zmienna wskazuje config.toml, którego jeszcze nie ma. Log ma powstać w dane/logi obok
	# tego miejsca, nie w katalogu tymczasowym, i zawierać KonfiguracjaError.
	wymagaj "zmienna $ZMIENNA_CONFIG wskazuje config, którego jeszcze nie ma" test ! -e "$DANE/config.toml"
	temp_bez_configu="$TMP/bez-configu-temp"
	rm -rf "$temp_bez_configu"
	uruchom_okno "$temp_bez_configu"
	wymagaj "okno bez configu (ekran awaryjny) żyje po $SEKUNDY_OKNA s (kod wyjścia: ${KOD:-brak})" test "$ZYJE" = 1
	log="$(gui_log)"
	wymagaj "gui.log powstał w dane/logi obok miejsca configu" test -n "$log"
	wymagaj "gui.log ma rozpoznany KonfiguracjaError" zawiera "$log" KonfiguracjaError
	wymagaj "w katalogu tymczasowym nie ma gui.log" test -z "$(find "$temp_bez_configu" -name 'gui.log*' -print -quit)"

	# Podmiot testowy tą samą drogą co u użytkownika (`podmiot zaloz`) w katalogu danych: dane/logi po starcie
	# bez configu nie blokują założenia. Rejestr podmiotów poza katalogiem danych.
	export ELICZYDLO_REJESTR="$TMP/podmioty.toml"
	"$POLECENIE_CLI" podmiot zaloz --katalog "$DANE" --nip "$NIP_TESTOWY" \
		--nazwa 'Firma Testowa' --data-rozpoczecia 2026-01-01 --forma jdg >"$DZIENNIKI/podmiot-zaloz.log" 2>&1 ||
		{
			cat "$DZIENNIKI/podmiot-zaloz.log" >&2
			echo "NIE SPEŁNIONE: podmiot zaloz kończy się kodem 0" >&2
			exit 1
		}
	unset ELICZYDLO_REJESTR
	wymagaj "powstał config.toml pod ścieżką ze zmiennej" test -f "$DANE/config.toml"
	wymagaj "powstała baza testowego podmiotu" test -f "$DANE/dane/eliczydlo.db"

	# Okno na tym configu: żyje co najmniej SEKUNDY_OKNA, a w nowym gui.log nie ma CRITICAL.
	find "$DANE/dane/logi" -name 'gui.log*' -exec rm -f {} +
	uruchom_okno "$TMP/temp-z-configiem"
	wymagaj "okno na configu żyje po $SEKUNDY_OKNA s (kod wyjścia: ${KOD:-brak})" test "$ZYJE" = 1
	log="$(gui_log)"
	wymagaj "okno założyło gui.log obok configu" test -n "$log"
	wymagaj "gui.log nie ma wpisu CRITICAL" brak_w_pliku "$log" CRITICAL
	wymagaj "gui.log ma wpis, że okno główne się pokazało (sam żywy proces to za mało)" zawiera "$log" "Okno główne pokazane"
	echo "dymny dla $sha: OK"
}

liczba_venvow_wymagana() {
	wymagaj "zostają dokładnie dwa venvy (bieżący i poprzedni)" test "$(liczba_venvow)" -eq 2
}

# Pusty commit w klonie testu: nowe SHA bez zmiany plików. Wypisuje SHA.
commit_w_klonie() {
	git -C "$1" -c user.name=eliczydlo-test -c user.email=test@invalid.example commit --quiet --allow-empty -m "$2"
	git -C "$1" rev-parse HEAD
}

krok_nawierzch() {
	local stan_config stan_baza stary_venv sha2 sha3 sha4 uzywajacy sha_zepsuty kod_zepsuty klon
	wymagaj "instalacja z kroku instaluj jest na miejscu" test -L "$PROGRAM/venv"
	stan_config="$(sha_pliku "$DANE/config.toml")"
	stan_baza="$(sha_pliku "$DANE/dane/eliczydlo.db")"
	printf 'dane uzytkownika\n' >"$DANE/znacznik.txt"
	stary_venv="$(readlink "$PROGRAM/venv")"

	klon="$TMP/klon"
	rm -rf "$klon"
	git clone --quiet "$REPO" "$klon"
	git -C "$klon" -c user.name=eliczydlo-test -c user.email=test@invalid.example commit --quiet --allow-empty \
		-m "Test: inna kompilacja na wierzch"
	sha2="$(git -C "$klon" rev-parse HEAD)"

	uruchom_z_dziennikiem "$DZIENNIKI/instalacja-$sha2.log" bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "instalator kończy się OK z nowym SHA" zawiera "$DZIENNIKI/instalacja-$sha2.log" "instaluj.sh: OK: $sha2, venv -> venv-${sha2:0:12}"
	wymagaj "dowiązanie venv wskazuje nowy commit" test "$(readlink "$PROGRAM/venv")" = "venv-${sha2:0:12}"
	wymagaj "poprzedni venv zostaje (cofnięcie wymiany)" test -d "$PROGRAM/$stary_venv"
	liczba_venvow_wymagana
	wymagaj "config bez zmian po instalacji na wierzch" test "$(sha_pliku "$DANE/config.toml")" = "$stan_config"
	wymagaj "baza bez zmian po instalacji na wierzch" test "$(sha_pliku "$DANE/dane/eliczydlo.db")" = "$stan_baza"
	wymagaj "plik użytkownika zostaje po instalacji na wierzch" test -f "$DANE/znacznik.txt"
	wymagaj "eliczydlo --help po instalacji na wierzch" "$POLECENIE_CLI" --help >/dev/null
	wymagaj "environment.d z instalacji pierwszej zostaje" zawiera "$ENVIRONMENTD_PLIK" "$ZMIENNA_CONFIG=$DANE/config.toml"

	# Własna wartość zmiennej w środowisku instalatora wygrywa: environment.d nie powstaje.
	rm -f "$ENVIRONMENTD_PLIK"
	uruchom_z_dziennikiem "$DZIENNIKI/wlasna-zmienna.log" env "$ZMIENNA_CONFIG=$TMP/wlasna/config.toml" \
		bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "przy własnej wartości zmiennej environment.d nie powstaje" test ! -e "$ENVIRONMENTD_PLIK"

	# Przywrócenie zwykłej instalacji (environment.d wraca); ponowna instalacja tej kompilacji nic nie buduje.
	uruchom_z_dziennikiem "$DZIENNIKI/przywrocenie.log" bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "po przywróceniu environment.d wraca" zawiera "$ENVIRONMENTD_PLIK" "$ZMIENNA_CONFIG=$DANE/config.toml"
	wymagaj "ponowna instalacja tej kompilacji nic nie buduje" zawiera "$DZIENNIKI/przywrocenie.log" "nie buduję go ponownie"
	liczba_venvow_wymagana

	# Proces działający z venv pierwszej instalacji: po trzeciej instalacji ten katalog zostaje, bo go używa.
	"$PROGRAM/$stary_venv/bin/python" -c 'import time; time.sleep(600)' &
	uzywajacy=$!
	sha3="$(commit_w_klonie "$klon" "Test: trzecia kompilacja")"
	uruchom_z_dziennikiem "$DZIENNIKI/instalacja-$sha3.log" bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "trzecia instalacja kończy się OK z nowym SHA" zawiera "$DZIENNIKI/instalacja-$sha3.log" "instaluj.sh: OK: $sha3, venv -> venv-${sha3:0:12}"
	wymagaj "venv z działającym procesem zostaje po przełączeniu" test -d "$PROGRAM/$stary_venv"
	wymagaj "venv poprzedni (druga instalacja) zostaje" test -d "$PROGRAM/venv-${sha2:0:12}"
	wymagaj "trzy venvy: działający, poprzedni i bieżący" test "$(liczba_venvow)" -eq 3
	kill "$uzywajacy" 2>/dev/null || true
	wait "$uzywajacy" 2>/dev/null || true

	# Czwarta instalacja, gdy z pierwszego venv nic nie działa: jego katalog znika, a zostają dwa nowsze.
	sha4="$(commit_w_klonie "$klon" "Test: czwarta kompilacja")"
	uruchom_z_dziennikiem "$DZIENNIKI/instalacja-$sha4.log" bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "czwarta instalacja kończy się OK z nowym SHA" zawiera "$DZIENNIKI/instalacja-$sha4.log" "instaluj.sh: OK: $sha4, venv -> venv-${sha4:0:12}"
	wymagaj "venv pierwszej instalacji znika, gdy nie działa z niego proces" test ! -e "$PROGRAM/$stary_venv"
	wymagaj "venv drugiej instalacji znika jako nie-poprzedni" test ! -e "$PROGRAM/venv-${sha2:0:12}"
	wymagaj "zostaje venv trzeciej instalacji jako poprzedni" test -d "$PROGRAM/venv-${sha3:0:12}"
	wymagaj "bieżący venv to czwarta kompilacja" test "$(readlink "$PROGRAM/venv")" = "venv-${sha4:0:12}"
	liczba_venvow_wymagana
	wymagaj "polecenie eliczydlo rozwija dowiązanie do katalogu bieżącego venv" zawiera_tekst "$(bash -x "$POLECENIE_CLI" --help 2>&1)" "exec $(readlink -f "$PROGRAM/venv-${sha4:0:12}")/bin/python -m eliczydlo"

	# Commit, którego okno nie importuje: instalator odmawia przed przełączeniem. Działający venv, dowiązanie
	# i polecenie zostają, a nieudana budowa nie zostawia katalogu.
	printf '\nraise ImportError("test: uszkodzony import okna")\n' >>"$klon/src/eliczydlo/gui/aplikacja.py"
	git -C "$klon" -c user.name=eliczydlo-test -c user.email=test@invalid.example commit --quiet -am \
		"Test: okno nie importuje się"
	sha_zepsuty="$(git -C "$klon" rev-parse HEAD)"
	set +e
	bash "$klon/src/packaging/linux/instaluj.sh" "$klon" >"$DZIENNIKI/zepsuty-$sha_zepsuty.log" 2>&1
	kod_zepsuty=$?
	set -e
	wymagaj "instalator odmawia commita, którego okno nie importuje (kod wyjścia: $kod_zepsuty)" test "$kod_zepsuty" -ne 0
	wymagaj "instalator nazywa venv, który nie importuje programu" zawiera "$DZIENNIKI/zepsuty-$sha_zepsuty.log" "import programu w $PROGRAM/venv-${sha_zepsuty:0:12} nie działa"
	wymagaj "dowiązanie venv nadal wskazuje działający commit" test "$(readlink "$PROGRAM/venv")" = "venv-${sha4:0:12}"
	wymagaj "nieudana budowa nie zostawia katalogu venv" test ! -e "$PROGRAM/venv-${sha_zepsuty:0:12}"
	liczba_venvow_wymagana
	wymagaj "polecenie eliczydlo działa po nieudanej instalacji" "$POLECENIE_CLI" --help >/dev/null
	echo "nawierzch dla $sha4: OK"
}

# Paczka wydania: archiwum z paczka.sh rozpakowane do katalogu bez git i zainstalowane we własnym domu, żeby
# program z paczki nie zależał od stanu runnera (pulpit, venv z kroku instaluj, pliki w prawdziwym domu).
krok_paczka() {
	local sha paczka rozpakowana dom
	sha="$(git -C "$REPO" rev-parse HEAD)"
	paczka="$TMP/paczka"
	rm -rf "$paczka"
	mkdir -p "$paczka"
	uruchom_z_dziennikiem "$DZIENNIKI/paczka-zbudowanie.log" bash "$REPO/src/packaging/linux/paczka.sh" "$paczka" "$REPO"
	nazwa_paczki="$(cd "$paczka" && ls eliczydlo-*-linux.tar.gz)"
	wymagaj "paczka ma nazwę eliczydlo-<wersja>-linux.tar.gz i sumę SHA-256" test -f "$paczka/$nazwa_paczki.sha256"
	(cd "$paczka" && sha256sum -c --quiet "$nazwa_paczki.sha256")
	rozpakowana="$TMP/rozpakowana"
	rm -rf "$rozpakowana"
	mkdir -p "$rozpakowana"
	tar -xzf "$paczka/$nazwa_paczki" -C "$rozpakowana"
	katalog="$(ls -d "$rozpakowana"/eliczydlo-*)"
	wymagaj "w paczce nie ma .git" test ! -e "$katalog/.git"
	wymagaj "WERSJA w paczce to SHA z checkoutu" test "$(cat "$katalog/WERSJA")" = "$sha"
	dom="$TMP/dom-paczki"
	rm -rf "$dom"
	mkdir -p "$dom"
	# Pamięć podręczna pip zostaje w prawdziwym domu (jak w bez-pulpitu), żeby venv nie ściągał wszystkiego od nowa.
	uruchom_z_dziennikiem "$DZIENNIKI/paczka-$sha.log" env HOME="$dom" XDG_CONFIG_HOME="$dom/.config" \
		XDG_DATA_HOME="$dom/.local/share" XDG_CACHE_HOME="${XDG_CACHE_HOME:-$HOME/.cache}" \
		bash "$katalog/src/packaging/linux/instaluj.sh" "$katalog"
	wymagaj "instalator z paczki kończy się OK z SHA i nazwą venv" zawiera "$DZIENNIKI/paczka-$sha.log" "instaluj.sh: OK: $sha, venv -> venv-${sha:0:12}"
	wymagaj "polecenie eliczydlo z paczki działa" env HOME="$dom" XDG_CONFIG_HOME="$dom/.config" "$dom/.local/bin/eliczydlo" --help >/dev/null
	echo "paczka dla $sha: OK"
}

krok_odinstaluj() {
	local pulpit
	pulpit="$(katalog_pulpitu)"
	uruchom_z_dziennikiem "$DZIENNIKI/odinstalowanie.log" bash "$KATALOG/odinstaluj.sh"
	wymagaj "katalog programu usunięty" test ! -e "$PROGRAM"
	wymagaj "polecenie eliczydlo usunięte" test ! -e "$POLECENIE_CLI"
	wymagaj "polecenie eliczydlo-okno usunięte" test ! -e "$POLECENIE_OKNO"
	wymagaj "skrót .desktop usunięty" test ! -e "$DESKTOP_PLIK"
	wymagaj "skrót na pulpicie usunięty" test ! -e "$pulpit/eliczydlo.desktop"
	wymagaj "ikona usunięta" test ! -e "$IKONA_PLIK"
	wymagaj "environment.d usunięty" test ! -e "$ENVIRONMENTD_PLIK"
	wymagaj "config zostaje po odinstalowaniu" test -f "$DANE/config.toml"
	wymagaj "baza zostaje po odinstalowaniu" test -f "$DANE/dane/eliczydlo.db"
	wymagaj "plik użytkownika zostaje po odinstalowaniu" test -f "$DANE/znacznik.txt"
}

case "$KROK" in
	instaluj) krok_instaluj ;;
	bez-pulpitu) krok_bez_pulpitu ;;
	dymny) krok_dymny ;;
	nawierzch) krok_nawierzch ;;
	odinstaluj) krok_odinstaluj ;;
	paczka) krok_paczka ;;
	*) echo "nieznany krok: $KROK" >&2; exit 2 ;;
esac
