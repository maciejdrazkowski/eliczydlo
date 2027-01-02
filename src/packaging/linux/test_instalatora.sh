#!/usr/bin/env bash
# src/packaging/linux/test_instalatora.sh: test instalatora Linux na czystym runnerze w kilku krokach
# (wzór: src/packaging/windows/test_instalatora.ps1). Każdy krok to osobny krok workflow, więc awaria
# wskazuje, co zawiodło:
#   instaluj    instaluj.sh z tego checkoutu: wydanie z venv i oknem, dowiązanie biezace, polecenia, skróty
#               z akcjami, environment.d, skrót na pulpicie sesji (katalog pulpitu zakłada xdg-user-dirs-update)
#   bez-pulpitu instaluj.sh w osobnym domu bez katalogu pulpitu: instalacja przechodzi, skrót tylko w menu
#   dymny       CLI --help, okno importuje GTK i webview, strona lokalna bez configu i na configu odpowiada na /zdrowie
#   nawierzch   instalacja innego commita na wierzch: config i baza zostają, zmienna ustawiona przez użytkownika
#               nie jest nadpisana, sprzątanie zostawia bieżące i poprzednie wydanie oraz wydanie z działającym
#               procesem, pip bez sieci nie zostawia niedokończonego okna ani zmienia biezace
#   zastany     układ z wydania 0.2.1 (venv-<sha12> z dowiązaniem venv): instalacja przejmuje go, a venv z działającym
#               procesem zostaje do jego zamknięcia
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
KROK="${1:?użycie: test_instalatora.sh instaluj|bez-pulpitu|dymny|nawierzch|zastany|odinstaluj|paczka}"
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

gio_zaufany() {
	# Wynik do zmiennej, nie potok: `grep -q` zamykający potok zgłosiłby SIGPIPE jako błąd przy `pipefail`.
	local info
	info="$(gio info -a metadata::trusted "$1")"
	grep -qF 'metadata::trusted: true' <<<"$info"
}

liczba_wydan() {
	local tablica=()
	shopt -s nullglob
	tablica=("$PROGRAM"/wydanie-*)
	shopt -u nullglob
	echo "${#tablica[@]}"
}

liczba_wydan_wymagana() {
	wymagaj "zostają dokładnie dwa wydania (bieżące i poprzednie)" test "$(liczba_wydan)" -eq 2
}

sha_pliku() {
	sha256sum "$1" | cut -d' ' -f1
}

# Okno na tym samym Pythonie i pakietach systemowych, co u użytkownika: GTK 3, WebKitGTK 4.1 i pywebview.
okno_importuje() {
	(cd "$TMP" && PYTHONSAFEPATH=1 "$BIEZACE/okno/bin/python" -c 'import gi; gi.require_version("Gtk", "3.0"); gi.require_version("WebKit2", "4.1"); from gi.repository import Gtk, WebKit2; import webview')
}

# Strona lokalna w tle. Jej stdin to potok, którego zamknięcie kończy proces (kontrakt: zamknięcie wejścia kończy
# stronę). Pierwsza linia wyjścia to JSON z adresem, czytany przez `adres_strony`.
uruchom_strone() {
	local wyjscie="$1" fifo
	shift
	fifo="$TMP/wejscie-strony-$RANDOM"
	mkfifo "$fifo"
	"$POLECENIE_CLI" strona-lokalna "$@" <"$fifo" >"$wyjscie" 2>"$wyjscie.blad" &
	STRONA_PID=$!
	exec 7>"$fifo"
	rm -f "$fifo"
}

zatrzymaj_strone() {
	local kod=0
	exec 7>&-
	wait "$STRONA_PID" || kod=$?
	wymagaj "strona kończy się kodem 0 po zamknięciu wejścia (kod: $kod)" test "$kod" -eq 0
}

# Adres z pierwszej linii wyjścia strony; czeka do 60 s na start.
adres_strony() {
	local wyjscie="$1" i adres=""
	for ((i = 0; i < 60; i++)); do
		adres="$(sed -n 's/.*"adres":"\([^"]*\)".*/\1/p' "$wyjscie")"
		if [ -n "$adres" ]; then
			break
		fi
		sleep 1
	done
	echo "$adres"
}

zdrowie() {
	test "$(curl -fsS --max-time 10 "$1/zdrowie")" = ok
}

sprawdz_instalacje() {
	local sha="$1" pulpit wydanie="wydanie-${1:0:12}"
	wymagaj "instalator kończy się OK z SHA i nazwą wydania" zawiera "$DZIENNIKI/instalacja-$sha.log" "instaluj.sh: OK: $sha, biezace -> $wydanie"
	wymagaj "dowiązanie biezace wskazuje wydanie" test "$(readlink "$BIEZACE")" = "$wydanie"
	wymagaj "WERSJA w wydaniu to SHA z checkoutu" test "$(cat "$BIEZACE/WERSJA")" = "$sha"
	wymagaj "wydanie ma venv z programem" test -x "$BIEZACE/venv/bin/python"
	wymagaj "wydanie ma okno (pakiety systemowe są w runnerze)" test -x "$BIEZACE/okno/bin/python"
	wymagaj "okno importuje GTK, WebKitGTK 4.1 i webview" okno_importuje
	wymagaj "program jest w katalogu programu, nie w katalogu danych" test ! -e "$DANE/venv"
	wymagaj "jest polecenie eliczydlo (wiersz poleceń)" test -x "$POLECENIE_CLI"
	wymagaj "jest polecenie eliczydlo-okno" test -x "$POLECENIE_OKNO"
	wymagaj "polecenie eliczydlo-okno otwiera wybór programu" zawiera "$POLECENIE_OKNO" "eliczydlo.okno.wybor"
	wymagaj "polecenie eliczydlo ustawia zmienną configu, gdy użytkownik nie ma własnej" zawiera "$POLECENIE_CLI" "export $ZMIENNA_CONFIG="
	wymagaj "plik .desktop ma nazwę eLiczydło" zawiera "$DESKTOP_PLIK" "Name=eLiczydło"
	wymagaj "plik .desktop ma Categories=Office;Finance;" zawiera "$DESKTOP_PLIK" "Categories=Office;Finance;"
	wymagaj "skrót ma akcję Nowe księgi" zawiera "$DESKTOP_PLIK" "Name=Nowe księgi"
	wymagaj "skrót ma akcję Otwórz w przeglądarce" zawiera "$DESKTOP_PLIK" "Name=Otwórz w przeglądarce"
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
	wymagaj "instalator kończy się OK bez katalogu pulpitu z SHA i nazwą wydania" zawiera "$DZIENNIKI/bez-pulpitu-$sha.log" "instaluj.sh: OK: $sha, biezace -> wydanie-${sha:0:12}"
	wymagaj "instalator mówi, że skrót jest tylko w menu aplikacji" zawiera "$DZIENNIKI/bez-pulpitu-$sha.log" "brak katalogu pulpitu (xdg-user-dir): skrót jest tylko w menu aplikacji"
	wymagaj "skrót jest w menu aplikacji" test -f "$DESKTOP_PLIK"
	wymagaj "nie powstał skrót na pulpicie" test ! -e "$HOME/Desktop/eliczydlo.desktop"
	wymagaj "polecenie eliczydlo działa bez pulpitu" "$POLECENIE_CLI" --help >/dev/null
	wymagaj "biezace jest dowiązaniem do wydania" test -L "$BIEZACE"
	echo "bez-pulpitu dla $sha: OK"
}

krok_dymny() {
	local sha pomoc adres
	sha="$(git -C "$REPO" rev-parse HEAD)"
	pomoc="$("$POLECENIE_CLI" --help)"
	wymagaj "eliczydlo --help kończy się kodem 0 i zaczyna się od 'usage: eliczydlo'" zawiera_tekst "$pomoc" "usage: eliczydlo"

	# Strona bez configu: zmienna wskazuje config.toml, którego jeszcze nie ma. Pierwsze uruchomienie
	# nie blokuje strony, więc /zdrowie odpowiada, a program nie zakłada firmy sam.
	wymagaj "zmienna $ZMIENNA_CONFIG wskazuje config, którego jeszcze nie ma" test ! -e "$DANE/config.toml"
	uruchom_strone "$TMP/strona-bez-configu.out"
	adres="$(adres_strony "$TMP/strona-bez-configu.out")"
	wymagaj "strona bez configu podaje adres" test -n "$adres"
	wymagaj "strona bez configu odpowiada na /zdrowie" zdrowie "$adres"
	zatrzymaj_strone

	# Podmiot testowy tą samą drogą co u użytkownika (`podmiot zaloz`) w katalogu danych. Rejestr podmiotów
	# poza katalogiem danych.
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

	# Strona na tym configu: odpowiada na /zdrowie, a zamknięcie wejścia kończy ją kodem 0.
	uruchom_strone "$TMP/strona-z-configiem.out"
	adres="$(adres_strony "$TMP/strona-z-configiem.out")"
	wymagaj "strona na configu podaje adres" test -n "$adres"
	wymagaj "strona na configu odpowiada na /zdrowie" zdrowie "$adres"
	zatrzymaj_strone
	echo "dymny dla $sha: OK"
}

# Pusty commit w klonie testu: nowe SHA bez zmiany plików. Wypisuje SHA.
commit_w_klonie() {
	git -C "$1" -c user.name=eliczydlo-test -c user.email=test@invalid.example commit --quiet --allow-empty -m "$2"
	git -C "$1" rev-parse HEAD
}

krok_nawierzch() {
	local stan_config stan_baza stary sha2 sha3 sha4 uzywajacy kod_bez_sieci kod_okno klon
	wymagaj "instalacja z kroku instaluj jest na miejscu" test -L "$BIEZACE"
	stan_config="$(sha_pliku "$DANE/config.toml")"
	stan_baza="$(sha_pliku "$DANE/dane/eliczydlo.db")"
	printf 'dane uzytkownika\n' >"$DANE/znacznik.txt"
	stary="$(readlink "$BIEZACE")"

	klon="$TMP/klon"
	rm -rf "$klon"
	git clone --quiet "$REPO" "$klon"
	git -C "$klon" -c user.name=eliczydlo-test -c user.email=test@invalid.example commit --quiet --allow-empty \
		-m "Test: inna kompilacja na wierzch"
	sha2="$(git -C "$klon" rev-parse HEAD)"

	uruchom_z_dziennikiem "$DZIENNIKI/instalacja-$sha2.log" bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "instalator kończy się OK z nowym SHA" zawiera "$DZIENNIKI/instalacja-$sha2.log" "instaluj.sh: OK: $sha2, biezace -> wydanie-${sha2:0:12}"
	wymagaj "dowiązanie biezace wskazuje nowy commit" test "$(readlink "$BIEZACE")" = "wydanie-${sha2:0:12}"
	wymagaj "poprzednie wydanie zostaje (cofnięcie wymiany)" test -d "$PROGRAM/$stary"
	liczba_wydan_wymagana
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
	liczba_wydan_wymagana

	# Proces działający z wydania pierwszej instalacji: po trzeciej instalacji ten katalog zostaje, bo go używa.
	"$PROGRAM/$stary/venv/bin/python" -c 'import time; time.sleep(600)' &
	uzywajacy=$!
	sha3="$(commit_w_klonie "$klon" "Test: trzecia kompilacja")"
	uruchom_z_dziennikiem "$DZIENNIKI/instalacja-$sha3.log" bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "trzecia instalacja kończy się OK z nowym SHA" zawiera "$DZIENNIKI/instalacja-$sha3.log" "instaluj.sh: OK: $sha3, biezace -> wydanie-${sha3:0:12}"
	wymagaj "wydanie z działającym procesem zostaje po przełączeniu" test -d "$PROGRAM/$stary"
	wymagaj "wydanie poprzednie (druga instalacja) zostaje" test -d "$PROGRAM/wydanie-${sha2:0:12}"
	wymagaj "trzy wydania: działające, poprzednie i bieżące" test "$(liczba_wydan)" -eq 3
	kill "$uzywajacy" 2>/dev/null || true
	wait "$uzywajacy" 2>/dev/null || true

	# Czwarta instalacja, gdy pierwsze wydanie nic nie używa: jego katalog znika, a zostają dwa nowsze.
	sha4="$(commit_w_klonie "$klon" "Test: czwarta kompilacja")"
	uruchom_z_dziennikiem "$DZIENNIKI/instalacja-$sha4.log" bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "czwarta instalacja kończy się OK z nowym SHA" zawiera "$DZIENNIKI/instalacja-$sha4.log" "instaluj.sh: OK: $sha4, biezace -> wydanie-${sha4:0:12}"
	wymagaj "wydanie pierwszej instalacji znika, gdy nie działa z niego proces" test ! -e "$PROGRAM/$stary"
	wymagaj "wydanie drugiej instalacji znika jako nie-poprzednie" test ! -e "$PROGRAM/wydanie-${sha2:0:12}"
	wymagaj "zostaje wydanie trzeciej instalacji jako poprzednie" test -d "$PROGRAM/wydanie-${sha3:0:12}"
	wymagaj "bieżące wydanie to czwarta kompilacja" test "$(readlink "$BIEZACE")" = "wydanie-${sha4:0:12}"
	liczba_wydan_wymagana
	wymagaj "polecenie eliczydlo rozwija dowiązanie biezace do katalogu bieżącego wydania" zawiera_tekst "$(bash -x "$POLECENIE_CLI" --help 2>&1)" "exec $(readlink -f "$BIEZACE")/venv/bin/python -m eliczydlo.wejscie_cli"

	# Brak okna: pip bez sieci nie zbuduje zależności okna. Okno nie zostaje w połowie (okno.nowe znika),
	# biezace nie zmienia się, a przy ponownej instalacji z siecią okno dokłada się do wydania.
	rm -rf "$PROGRAM/wydanie-${sha4:0:12}/okno"
	set +e
	PIP_NO_INDEX=1 bash "$klon/src/packaging/linux/instaluj.sh" "$klon" >"$DZIENNIKI/okno-bez-sieci.log" 2>&1
	kod_okno=$?
	set -e
	wymagaj "instalator odmawia, gdy pip nie zbuduje okna (kod wyjścia: $kod_okno)" test "$kod_okno" -ne 0
	wymagaj "instalator mówi, że pip nie zainstalował zależności okna" zawiera "$DZIENNIKI/okno-bez-sieci.log" "pip nie zainstalował zależności okna"
	wymagaj "biezace zostaje bez zmian, gdy okno nie powstało" test "$(readlink "$BIEZACE")" = "wydanie-${sha4:0:12}"
	wymagaj "niedokończone okno.nowe nie zostaje" test ! -e "$PROGRAM/wydanie-${sha4:0:12}/okno.nowe"
	wymagaj "okno nie powstaje w połowie" test ! -e "$PROGRAM/wydanie-${sha4:0:12}/okno"
	uruchom_z_dziennikiem "$DZIENNIKI/okno-dokladane.log" bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "okno dokłada się do wydania przy ponownej instalacji z siecią" test -x "$PROGRAM/wydanie-${sha4:0:12}/okno/bin/python"

	# Ponowna instalacja commita, który już działa, gdy jego venv nie importuje okna, a pip nie ma sieci: budowa
	# pada. Instalator nie może skasować działającego wydania przed budową: dowiązanie i wydanie zostają.
	find "$PROGRAM/biezace/venv/lib" -path '*/site-packages/eliczydlo/gui/aplikacja.py' -delete
	wymagaj "w działającym wydaniu brakuje modułu okna" test -z "$(find "$PROGRAM/biezace/venv/lib" -path '*/site-packages/eliczydlo/gui/aplikacja.py' -print -quit)"
	set +e
	PIP_NO_INDEX=1 bash "$klon/src/packaging/linux/instaluj.sh" "$klon" >"$DZIENNIKI/bez-sieci.log" 2>&1
	kod_bez_sieci=$?
	set -e
	wymagaj "instalator odmawia, gdy budowa pada (kod wyjścia: $kod_bez_sieci)" test "$kod_bez_sieci" -ne 0
	wymagaj "instalator mówi, że pip nie zainstalował zależności" zawiera "$DZIENNIKI/bez-sieci.log" "pip nie zainstalował zależności"
	wymagaj "działające wydanie nie zostało skasowane przed budową" test -d "$PROGRAM/wydanie-${sha4:0:12}"
	wymagaj "biezace nadal wskazuje działające wydanie" test "$(readlink "$BIEZACE")" = "wydanie-${sha4:0:12}"
	wymagaj "nieudana budowa nie zostawia katalogu" test ! -e "$PROGRAM/wydanie-${sha4:0:12}-2"
	liczba_wydan_wymagana
	echo "nawierzch dla $sha4: OK"
}

# Układ z wydania 0.2.1: katalog venv-<sha12> z programem, dowiązanie venv, bez wydanie-* i biezace. Krok
# startuje po `nawierzch` i bierze commit z jego klonu. Program z tego układu działa, dopóki nie zostanie zamknięty.
krok_zastany() {
	local klon sha bierzace stary uzywajacy
	klon="$TMP/klon"
	wymagaj "klon z kroku nawierzch jest na miejscu" test -d "$klon"
	sha="$(git -C "$klon" rev-parse HEAD)"
	bierzace="$(readlink "$BIEZACE")"
	wymagaj "bieżące wydanie jest z tym commitem" test "$bierzace" = "wydanie-${sha:0:12}"
	stary="venv-${sha:0:12}"
	mv "$PROGRAM/$bierzace/venv" "$PROGRAM/$stary"
	rm -rf "$PROGRAM/$bierzace"
	rm -f "$BIEZACE" "$PROGRAM/poprzednie"
	ln -s "$stary" "$PROGRAM/venv"
	wymagaj "układ 0.2.1: dowiązanie venv wskazuje katalog venv-<sha12>" test "$(readlink "$PROGRAM/venv")" = "$stary"

	"$PROGRAM/$stary/bin/python" -c 'import time; time.sleep(600)' &
	uzywajacy=$!
	uruchom_z_dziennikiem "$DZIENNIKI/zastany-$sha.log" bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "instalator przejmuje układ 0.2.1 i przełącza biezace" zawiera "$DZIENNIKI/zastany-$sha.log" "biezace -> wydanie-${sha:0:12}"
	wymagaj "biezace wskazuje nowe wydanie" test "$(readlink "$BIEZACE")" = "wydanie-${sha:0:12}"
	wymagaj "venv z działającym procesem zostaje po przejęciu" test -d "$PROGRAM/$stary"
	wymagaj "dowiązanie venv z działającym procesem zostaje po przejęciu" test -L "$PROGRAM/venv"
	wymagaj "polecenie eliczydlo działa po przejęciu" "$POLECENIE_CLI" --help >/dev/null
	kill "$uzywajacy" 2>/dev/null || true
	wait "$uzywajacy" 2>/dev/null || true

	uruchom_z_dziennikiem "$DZIENNIKI/zastany-drugi-$sha.log" bash "$klon/src/packaging/linux/instaluj.sh" "$klon"
	wymagaj "venv po zamknięciu programu znika" test ! -e "$PROGRAM/$stary"
	wymagaj "dowiązanie venv znika, gdy nic z niego nie działa" test ! -L "$PROGRAM/venv"
	echo "zastany dla $sha: OK"
}

# Paczka wydania: archiwum z paczka.sh rozpakowane do katalogu bez git i zainstalowane we własnym domu, żeby
# program z paczki nie zależał od stanu runnera (pulpit, wydanie z kroku instaluj, pliki w prawdziwym domu).
krok_paczka() {
	local sha paczka rozpakowana dom katalog nazwa_paczki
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
	wymagaj "instalator z paczki kończy się OK z SHA i nazwą wydania" zawiera "$DZIENNIKI/paczka-$sha.log" "instaluj.sh: OK: $sha, biezace -> wydanie-${sha:0:12}"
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
	zastany) krok_zastany ;;
	odinstaluj) krok_odinstaluj ;;
	paczka) krok_paczka ;;
	*) echo "nieznany krok: $KROK" >&2; exit 2 ;;
esac
