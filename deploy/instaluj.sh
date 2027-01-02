#!/bin/bash
# deploy/instaluj.sh — instalacja programu na serwerze Linux z systemd. Idempotentna, uruchamiana jako root.
# Cała droga od czystego serwera do działającej strony: docs/INSTALACJA-SERWERA.md.
#
#   bash deploy/instaluj.sh <katalog_repo>   instalacja albo aktualizacja z czystego checkoutu (git clone)
#   bash deploy/instaluj.sh poswiadczenia    tylko drop-iny LoadCredentialEncrypted + daemon-reload
#   bash deploy/instaluj.sh podmien-jednostki <NIP>  nowa treść jednostek podmiotu przy przełączeniu firmy (bez enable)
#   bash deploy/instaluj.sh odinstaluj       zatrzymanie i usunięcie programu, jednostek i wrappera; dane
#                                            (/var/lib/eliczydlo), klucze (/etc/eliczydlo) i użytkownicy zostają
#
# Instalacja: użytkownicy i grupy, katalogi (tmpfiles), klucze własne usług (proxy_haslo,
# totp_klucz, sesja_klucz; losowe, `systemd-creds --with-key=host`, TPM niepotrzebny), Python 3.14 (systemowy
# albo z uv w /usr/local/lib/eliczydlo/python), koło programu z checkoutu w nowym venv `venv-<sha>` (bez -e,
# bez PySide6) + przełączenie dowiązania `venv`, lista domen proxy, jednostki i drop-iny, jednostki podmiotu (timery KSeF i kopii)
# dla NIP-u z /var/lib/eliczydlo/config.toml, `systemd-analyze verify`, `daemon-reload`, wrapper
# /usr/local/bin/eliczydlo.
#
# NIE robi: `enable` ani startu żadnej jednostki, konfiguracji Caddy, configu podmiotu
# (/var/lib/eliczydlo/config.toml), migracji bazy (`eliczydlo serwis migruj`), sekretów KSeF (.p12, hasła).
# Nie dotyka innych usług ani /etc/caddy.
set -euo pipefail
umask 022

LIB=/usr/local/lib/eliczydlo
ETC=/etc/eliczydlo
CREDS=$ETC/creds
UNITY=/etc/systemd/system
DANE=/var/lib/eliczydlo
CONFIG=$DANE/config.toml
UV="$(command -v uv || true)"
WERSJA_PYTHONA=3.14
#: Python z uv, gdy system nie ma python3.14 (patrz `znajdz_pythona`).
PYTHON_UV=$LIB/python
PY=""
#: Resolver z /etc/resolv.conf decyduje o drop-inie DNS proxy (`dns_proxy`).
RESOLV=/etc/resolv.conf

blad() {
	echo "instaluj.sh: BŁĄD: $*" >&2
	exit 1
}
info() { echo "instaluj.sh: $*"; }

# Kopiuje plik, gdy różni się od celu. Zwraca 0, gdy coś zmieniono, 1, gdy bez zmian (prawa wyrównuje zawsze).
zainstaluj_plik() {
	local zrodlo="$1" cel="$2" tryb="$3" wl="${4:-root:root}"
	if [ -f "$cel" ] && cmp -s "$zrodlo" "$cel"; then
		chown "$wl" "$cel" || blad "nie ustawiłem właściciela $cel"
		chmod "$tryb" "$cel" || blad "nie ustawiłem praw $cel"
		return 1
	fi
	# `blad` przerywa skrypt także wtedy, gdy wywołanie stoi za `|| true`: błąd zapisu nie może
	# zostać po cichu, bo stara jednostka albo lista domen i tak zostałaby na dysku.
	install -o "${wl%%:*}" -g "${wl##*:}" -m "$tryb" "$zrodlo" "$cel" || blad "nie zapisałem $cel"
	return 0
}

wymagaj_roota() {
	[ "$(id -u)" -eq 0 ] || blad "uruchom jako root"
}

uzytkownicy() {
	getent group eliczydlo >/dev/null || groupadd --system eliczydlo
	getent group eliczydlo-sock >/dev/null || groupadd --system eliczydlo-sock
	getent group eliczydlo-proxy >/dev/null || groupadd --system eliczydlo-proxy
	# Gniazdo unix proxy (eliczydlo-proxy.socket): grupa BEZ stałych członków, dostaje ją tylko mostek
	# eliczydlo-proxy-most (SupplementaryGroups=, użytkownik dynamiczny). Worker i timery jej nie mają.
	getent group eliczydlo-proxy-sock >/dev/null || groupadd --system eliczydlo-proxy-sock
	# Worker, CLI, timery i bramka CI. Dom = katalog danych (rclone trzyma tam cache).
	getent passwd eliczydlo >/dev/null ||
		useradd --system --gid eliczydlo --home-dir "$DANE" --no-create-home \
			--shell /usr/sbin/nologin --comment "Eliczydlo - worker, CLI, timery" eliczydlo
	# Web: grupa główna eliczydlo (dane); grupę gniazda eliczydlo-sock daje mu unit (Group=).
	getent passwd eliczydlo-web >/dev/null ||
		useradd --system --gid eliczydlo --home-dir "$DANE" --no-create-home \
			--shell /usr/sbin/nologin --comment "Eliczydlo - web" eliczydlo-web
	# Proxy: własna grupa, NIE należy do grupy danych eliczydlo.
	getent passwd eliczydlo-proxy >/dev/null ||
		useradd --system --gid eliczydlo-proxy --home-dir /nonexistent --no-create-home \
			--shell /usr/sbin/nologin --comment "Eliczydlo - proxy wyjscia" eliczydlo-proxy
	# Caddy dostaje grupę eliczydlo-sock w konfiguracja Caddy — nie tutaj.
	return 0
}

katalogi() {
	local repo="$1"
	install -d -o root -g root -m 0755 "$LIB" "$ETC"
	install -d -o root -g root -m 0700 "$CREDS"
	zainstaluj_plik "$repo/deploy/tmpfiles.d/eliczydlo.conf" /etc/tmpfiles.d/eliczydlo.conf 0644 || true
	systemd-tmpfiles --create /etc/tmpfiles.d/eliczydlo.conf
}

# Lista domen proxy wchodzi PO przełączeniu venv (`kod`). Dawny `wczytaj_liste_domen` rozbija wpis `wzorzec:`
# na host i port i pada na `int()`, więc stary kod z nową listą nie wstaje. Dzięki kolejności lista na dysku
# nigdy nie wyprzedza kodu, który ją czyta. Gdy `kod` padnie przed przełączeniem, zostaje stara lista ze starym kodem.
lista_domen_proxy() {
	local repo="$1"
	if zainstaluj_plik "$repo/deploy/proxy-domeny.txt" "$ETC/proxy-domeny.txt" 0644; then
		ZMIANA_DOMEN=1
	fi
}

# Klucze własne usług (nie sekrety KSeF): generowane raz, szyfrowane kluczem hosta
# (/var/lib/systemd/credential.secret; TPM nie jest potrzebny).
sekrety_wlasne() {
	local k
	for k in proxy_haslo totp_klucz sesja_klucz; do
		[ -s "$CREDS/$k.cred" ] && continue
		head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' |
			systemd-creds encrypt --with-key=host --name="$k" - "$CREDS/$k.cred.nowy"
		chmod 0600 "$CREDS/$k.cred.nowy"
		mv -f "$CREDS/$k.cred.nowy" "$CREDS/$k.cred"
		info "wygenerowano $CREDS/$k.cred"
	done
}

# Interpreter dla venv: systemowy python3.14 albo, gdy go nie ma, Python z uv w $PYTHON_UV. Nigdy z katalogu
# domowego (tam `uv python install` kładzie interpreter domyślnie): venv wskazuje interpreter dowiązaniem,
# a jednostki mają ProtectHome=yes i nie widzą katalogu roota.
znajdz_pythona() {
	local p
	for p in "/usr/local/bin/python$WERSJA_PYTHONA" "/usr/bin/python$WERSJA_PYTHONA"; do
		if [ -x "$p" ]; then
			PY="$p"
			return 0
		fi
	done
	info "brak python$WERSJA_PYTHONA w /usr/local/bin i /usr/bin: instaluję Python $WERSJA_PYTHONA przez uv w $PYTHON_UV"
	UV_PYTHON_INSTALL_DIR="$PYTHON_UV" UV_PYTHON_BIN_DIR="$PYTHON_UV/bin" UV_NO_PROGRESS=1 \
		"$UV" python install --quiet "$WERSJA_PYTHONA"
	# Z katalogu / (bez .venv w przodkach) i tylko spośród interpreterów zarządzanych przez uv.
	PY="$(cd / && UV_PYTHON_INSTALL_DIR="$PYTHON_UV" UV_PYTHON_PREFERENCE=only-managed "$UV" python find "$WERSJA_PYTHONA")"
	case "$(readlink -f "$PY")" in
		"$PYTHON_UV"/*) ;;
		*) blad "uv wskazał interpreter $PY spoza $PYTHON_UV" ;;
	esac
}

# Zatrzymuje wszystkie aktywne jednostki eliczydlo-* przed podmianą venv i wypisuje, co zatrzymano: usługi kodu
# i podmiotów (worker, web, ksef-pull, backup, cli@), timery, gniazda i slice. Proces, który zostaje przy starym
# kodzie, doczytuje moduły z dowiązania już po przełączeniu i może mieszać wersje. Jednostki przejściowe
# wrappera (run-*.service) stoją w eliczydlo-zdalne.slice, więc zatrzymanie slice je obejmuje.
zatrzymaj_aktywne() {
	local u aktywne=""
	for u in $(systemctl list-units --plain --no-legend --state=active 'eliczydlo-*' | awk '{print $1}'); do
		aktywne="$aktywne $u"
	done
	if [ -n "$aktywne" ]; then
		info "zatrzymuję na czas podmiany kodu:$aktywne"
		# shellcheck disable=SC2086
		systemctl stop $aktywne
	fi
	ZATRZYMANE="$aktywne"
}

kod() {
	local repo="$1" sha krotki venv budowa kolo wynik
	sha="$(git -C "$repo" rev-parse HEAD)"
	[ -z "$(git -C "$repo" status --porcelain)" ] || blad "$repo ma niezacommitowane zmiany; na serwer trafia tylko commit"
	krotki="${sha:0:12}"
	venv="$LIB/venv-$krotki"
	if [ ! -f "$venv/.gotowe" ]; then
		[ -n "$UV" ] || blad "brak uv w PATH (instalacja: docs/INSTALACJA-SERWERA.md, https://docs.astral.sh/uv/)"
		znajdz_pythona
		info "Python: $PY"
		rm -rf "$venv"
		budowa="$(mktemp -d "${TMPDIR:-/tmp}/eliczydlo-kolo.XXXXXX")"
		UV_PYTHON_DOWNLOADS=never UV_NO_PROGRESS=1 "$UV" build --quiet --wheel --python "$PY" --out-dir "$budowa" "$repo/src"
		kolo="$(ls "$budowa"/eliczydlo-*.whl)"
		UV_PYTHON_DOWNLOADS=never "$UV" venv --quiet --python "$PY" "$venv"
		# Zależności z locka (baza + extras web, bez gui), potem samo koło bez zależności.
		UV_NO_PROGRESS=1 "$UV" pip install --quiet --compile-bytecode --python "$venv/bin/python" \
			-r "$repo/src/requirements-web.lock"
		UV_NO_PROGRESS=1 "$UV" pip install --quiet --compile-bytecode --python "$venv/bin/python" --no-deps "$kolo"
		"$UV" pip check --python "$venv/bin/python"
		rm -rf "$budowa"
		# Test dymny przed przełączeniem: błąd zostawia działający venv nietknięty.
		"$venv/bin/python" -m eliczydlo --help >/dev/null
		"$venv/bin/python" -c 'import eliczydlo.proxy.serwer, eliczydlo.worker.petla, eliczydlo.klienci.sesja'
		# Koło ma KAŻDY plik strony z checkoutu (`static/ikony.svg` poza package-data dałby 500 na
		# każdej stronie dopiero po przełączeniu; testy biegną z checkoutu i tego nie widzą).
		web_kolo="$("$venv/bin/python" -c 'import pathlib, eliczydlo.web as w; print(pathlib.Path(w.__file__).parent)')"
		brak_w_kole="$(cd "$repo/src/eliczydlo/web" && find szablony static -type f ! -path static/README.md |
			while read -r plik; do [ -f "$web_kolo/$plik" ] || echo "$plik"; done)"
		[ -z "$brak_w_kole" ] || blad "koło bez plików strony (package-data w pyproject.toml): $brak_w_kole"
		# Nowa strona czyta szablony i pliki statyczne z koła tak samo jak stara, więc brak pliku zatrzymuje instalację tutaj.
		strona_kolo="$("$venv/bin/python" -c 'import importlib.util, pathlib; print(pathlib.Path(importlib.util.find_spec("eliczydlo.strona").origin).parent)')"
		brak_w_strona="$(cd "$repo/src/eliczydlo/strona" && find szablony statyczne -type f |
			while read -r plik; do [ -f "$strona_kolo/$plik" ] || echo "$plik"; done)"
		[ -z "$brak_w_strona" ] || blad "koło bez plików nowej strony (package-data w pyproject.toml): $brak_w_strona"
		if "$venv/bin/python" -c 'import PySide6' 2>/dev/null; then blad "PySide6 w venv produkcyjnym"; fi
		# runtime bez checkoutu w przodkach — polecenie czytające config bez ELICZYDLO_CONFIG odmawia.
		if wynik="$(cd / && env -u ELICZYDLO_CONFIG -u ELICZYDLO_REJESTR "$venv/bin/python" -m eliczydlo kpir status 2>&1)"; then
			blad "kpir status bez ELICZYDLO_CONFIG NIE odmówił"
		fi
		printf '%s\n' "$wynik" | grep -q 'Nie znaleziono config.toml' ||
			blad "kpir status bez configu odmówił z innym powodem: $(printf '%s' "$wynik" | tail -n 1)"
		info "kpir status bez ELICZYDLO_CONFIG -> odmowa 'Nie znaleziono config.toml' (OK)"
		echo "$sha" >"$venv/WERSJA"
		chown -R root:root "$venv"
		chmod -R u=rwX,go=rX "$venv"
		touch "$venv/.gotowe"
	fi
	ZATRZYMANE=""
	if [ "$(readlink "$LIB/venv" 2>/dev/null || true)" != "venv-$krotki" ]; then
		zatrzymaj_aktywne
		ln -sfn "venv-$krotki" "$LIB/venv.nowy"
		mv -Tf "$LIB/venv.nowy" "$LIB/venv"
		info "venv -> venv-$krotki"
	fi
	echo "$sha" >"$LIB/WERSJA"
	# Kopia deploy/ z tego commita (skrypty serwisowe, wzór configu) obok kodu.
	rm -rf "$LIB/deploy.nowy"
	cp -a "$repo/deploy" "$LIB/deploy.nowy"
	chown -R root:root "$LIB/deploy.nowy"
	chmod -R u=rwX,go=rX "$LIB/deploy.nowy"
	rm -rf "$LIB/deploy"
	mv "$LIB/deploy.nowy" "$LIB/deploy"
	# Trzy najnowsze venv zostają, starsze idą do kosza. Powrót tylko przez `instaluj.sh` ze starego commita:
	# samo przestawienie dowiązania `venv` zostawia nową listę domen, a stary kod z nią nie wstaje.
	local stary
	for stary in $(find "$LIB" -maxdepth 1 -name 'venv-*' -printf '%T@ %p\n' | sort -rn | tail -n +4 | cut -d' ' -f2-); do
		[ "$(basename "$stary")" = "venv-$krotki" ] || rm -rf "$stary"
	done
}

# Drop-in 20-poswiadczenia.conf z LoadCredentialEncrypted= dla plików <NIP>.*.cred istniejących w $CREDS.
# Brakujący plik w samym unicie zatrzymałby start, a poświadczenia KSeF przychodzą.
#   worker i zadania: wszystkie <NIP>.*; eliczydlo-cli@<NIP>: <NIP>.*; eliczydlo-ksef-pull-<NIP>: <NIP>.ksef-*.p12 i
# <NIP>.haslo_p12_*. Web i proxy nie dostają nic z tej listy. Backup potrzebuje tylko proxy_haslo (w unicie).
zapisz_dropin() {
	local tresc="$2" katalog="$UNITY/$1.d" tmp
	tmp="$(mktemp)"
	{
		echo "# generowane przez deploy/instaluj.sh z plików w $CREDS - nie edytować ręcznie"
		echo "[Service]"
		printf '%s' "$tresc"
	} >"$tmp"
	install -d -m 0755 "$katalog"
	zainstaluj_plik "$tmp" "$katalog/20-poswiadczenia.conf" 0644 || true
	rm -f "$tmp"
}

linia_poswiadczenia() {
	local plik="$1" nazwa
	nazwa="$(basename "$plik" .cred)"
	echo "LoadCredentialEncrypted=$nazwa:$plik"
}

poswiadczenia() {
	local plik nip nipy="" worker="" cli pull
	for plik in "$CREDS"/[0-9]*.cred; do
		[ -f "$plik" ] || continue
		worker="$worker$(linia_poswiadczenia "$plik")"$'\n'
		nip="$(basename "$plik" | cut -d. -f1)"
		case " $nipy " in *" $nip "*) ;; *) nipy="$nipy $nip" ;; esac
	done
	zapisz_dropin eliczydlo-worker.service "$worker"
	# Usługa zadań firm NOWA wykonuje kolejki przez proxy tak jak worker, więc dostaje te same poświadczenia.
	zapisz_dropin eliczydlo-zadania.service "$worker"
	for nip in $nipy; do
		cli=""
		pull=""
		for plik in "$CREDS/$nip".*.cred; do
			[ -f "$plik" ] || continue
			cli="$cli$(linia_poswiadczenia "$plik")"$'\n'
			case "$(basename "$plik")" in
				"$nip".ksef-*.p12.cred | "$nip".haslo_p12_*.cred) pull="$pull$(linia_poswiadczenia "$plik")"$'\n' ;;
			esac
		done
		zapisz_dropin "eliczydlo-cli@$nip.service" "$cli"
		if [ -f "$UNITY/eliczydlo-ksef-pull-$nip.service" ]; then
			zapisz_dropin "eliczydlo-ksef-pull-$nip.service" "$pull"
		fi
	done
	info "drop-iny poświadczeń: podmioty:${nipy:- brak}"
}

# `[firma] nip` z pliku TOML (interpreter z venv programu, tomllib); 10 cyfr albo odmowa.
nip_z_configu() {
	"$LIB/venv/bin/python" - "$1" <<'PY'
import re
import sys
import tomllib

with open(sys.argv[1], "rb") as plik:
    nip = str(tomllib.load(plik).get("firma", {}).get("nip", ""))
if not re.fullmatch(r"[0-9]{10}", nip):
    sys.exit(f"{sys.argv[1]}: [firma] nip = {nip!r}, oczekiwane 10 cyfr bez kresek")
print(nip)
PY
}

# Treść jednostki podmiotu: wzorzec z deploy/systemd (nazwa i treść z NIP-em wzoru configu) z NIP-em podmiotu.
#   tresc_jednostki_podmiotu <plik_wzorca> <nip_wzoru> <nip>
tresc_jednostki_podmiotu() {
	sed "s/$2/$3/g" "$1"
}

# Proxy ma IPAddressDeny=127.0.0.0/8. Gdy $RESOLV wskazuje lokalny resolver systemd-resolved (127.0.0.53,
# domyślnie w Ubuntu), proxy nie rozwiązałoby żadnej nazwy; drop-in wpuszcza wyłącznie ten adres.
# Przy zwykłych serwerach DNS w $RESOLV drop-inu nie ma (i jest usuwany, gdy został z wcześniejszej instalacji).
dns_proxy() {
	local katalog="$UNITY/eliczydlo-proxy.service.d" tmp
	if grep -Eq '^[[:space:]]*nameserver[[:space:]]+127\.0\.0\.53([[:space:]]|$)' "$RESOLV"; then
		tmp="$(mktemp)"
		printf '%s\n' "# generowane przez deploy/instaluj.sh: $RESOLV wskazuje systemd-resolved na 127.0.0.53" \
			"[Service]" "IPAddressAllow=127.0.0.53/32" >"$tmp"
		install -d -m 0755 "$katalog"
		zainstaluj_plik "$tmp" "$katalog/10-dns-lokalny.conf" 0644 || true
		rm -f "$tmp"
		info "DNS proxy: lokalny resolver 127.0.0.53 (drop-in 10-dns-lokalny.conf)"
	else
		rm -f "$katalog/10-dns-lokalny.conf"
	fi
}

unity() {
	local repo="$1" u nazwa nip_wzoru nip="" nazwy="" uwagi tmp
	nip_wzoru="$(nip_z_configu "$repo/deploy/config-serwer.toml")"
	if [ -f "$CONFIG" ]; then
		nip="$(nip_z_configu "$CONFIG")" || blad "nie odczytałem NIP-u podmiotu z $CONFIG (wyżej)"
	fi
	for u in "$repo"/deploy/systemd/*; do
		nazwa="$(basename "$u")"
		case "$nazwa" in
			*"-$nip_wzoru".*)
				# Wzorzec jednostki podmiotu (timer KSeF, kopia): instalowany pod NIP-em z configu podmiotu.
				[ -n "$nip" ] || continue
				nazwa="${nazwa//$nip_wzoru/$nip}"
				tmp="$(mktemp)"
				tresc_jednostki_podmiotu "$u" "$nip_wzoru" "$nip" >"$tmp"
				# Zainstalowana jednostka, która różni się od wzorca, zostaje: nowa treść wchodzi dopiero przy przełączeniu
				# firmy, tym etapem, bo timer już działa na starej. Zwykły bieg nie zmienia jej po cichu.
				if [ -f "$UNITY/$nazwa" ] && ! cmp -s "$tmp" "$UNITY/$nazwa"; then
					info "jednostka $nazwa różni się od wzorca i zostaje; nową treść wprowadza: bash $LIB/deploy/instaluj.sh podmien-jednostki $nip"
				else
					zainstaluj_plik "$tmp" "$UNITY/$nazwa" 0644 || true
				fi
				rm -f "$tmp"
				;;
			*) zainstaluj_plik "$u" "$UNITY/$nazwa" 0644 || true ;;
		esac
		nazwy="$nazwy ${nazwa/%@.service/@${nip:-$nip_wzoru}.service}"
	done
	if [ -n "$nip" ]; then
		info "jednostki podmiotu $nip: eliczydlo-ksef-pull-$nip, eliczydlo-backup-$nip (timery bez enable)"
	else
		info "brak $CONFIG: timery podmiotu powstaną po założeniu configu i ponownym uruchomieniu instaluj.sh"
	fi
	dns_proxy
	poswiadczenia
	systemctl daemon-reload
	# shellcheck disable=SC2086
	uwagi="$(systemd-analyze verify $nazwy 2>&1 || true)"
	if [ -n "$uwagi" ]; then
		printf '%s\n' "$uwagi" >&2
		blad "systemd-analyze verify zgłosił uwagi (wyżej)"
	fi
	info "systemd-analyze verify:$nazwy -> czysto"
	zainstaluj_plik "$repo/deploy/bin/eliczydlo" /usr/local/bin/eliczydlo 0755 || true
}

# Etap przy przełączeniu firmy: nowa treść jednostek podmiotu wchodzi tylko tędy, z NIP-em tej firmy. Etap sam niczego
# nie włącza ani nie uruchamia: enable i start robi właściciel po przełączeniu, za swoją zgodą.
#   podmien_jednostki <NIP> <katalog_deploy>
podmien_jednostki() {
	local nip="$1" deploy="$2" u nazwa nip_wzoru tmp uwagi nazwy=""
	[[ "$nip" =~ ^[0-9]{10}$ ]] || blad "NIP $nip: oczekiwane 10 cyfr bez kresek"
	[ -f "$CONFIG" ] || blad "brak $CONFIG: nie ma podmiotu, któremu podmienić jednostki"
	[ "$(nip_z_configu "$CONFIG")" = "$nip" ] || blad "NIP $nip nie jest NIP-em podmiotu z $CONFIG"
	nip_wzoru="$(nip_z_configu "$deploy/config-serwer.toml")"
	for u in "$deploy"/systemd/*; do
		nazwa="$(basename "$u")"
		[[ "$nazwa" == *"-$nip_wzoru".* ]] || continue
		nazwa="${nazwa//$nip_wzoru/$nip}"
		tmp="$(mktemp)"
		tresc_jednostki_podmiotu "$u" "$nip_wzoru" "$nip" >"$tmp"
		zainstaluj_plik "$tmp" "$UNITY/$nazwa" 0644 || true
		rm -f "$tmp"
		nazwy="$nazwy $nazwa"
	done
	[ -n "$nazwy" ] || blad "w $deploy/systemd nie ma wzorców jednostek podmiotu"
	systemctl daemon-reload
	# shellcheck disable=SC2086
	uwagi="$(systemd-analyze verify $nazwy 2>&1 || true)"
	if [ -n "$uwagi" ]; then
		printf '%s\n' "$uwagi" >&2
		blad "systemd-analyze verify zgłosił uwagi (wyżej)"
	fi
	info "podmieniono jednostki podmiotu $nip:$nazwy (bez enable i bez startu)"
}

# Odmowa przy starym pliku: firma, która nadal prowadzi się w starym programie, zatrzymuje instalację przed zatrzymaniem
# usług i przed podmianą kodu. Sprawdzenie tylko czyta pliki. Świeży serwer bez configu przechodzi, bo brak pliku przy
# pierwszej instalacji nie jest błędem, więc config przekazuje się sprawdzaniu tylko wtedy, gdy istnieje.
kontroluj_stare_firmy() {
	local repo="$1" rejestr="$DANE/rejestr.toml" okno="$DANE/okno.toml" wynik kod=0
	[ -n "$UV" ] || [ -x "/usr/local/bin/python$WERSJA_PYTHONA" ] || [ -x "/usr/bin/python$WERSJA_PYTHONA" ] ||
		blad "brak uv w PATH (instalacja: docs/INSTALACJA-SERWERA.md, https://docs.astral.sh/uv/)"
	znajdz_pythona
	if [ -f "$CONFIG" ]; then
		wynik="$(cd / && ELICZYDLO_CONFIG="$CONFIG" PYTHONSAFEPATH=1 PYTHONPATH="$repo/src" "$PY" "$repo/src/packaging/wspolne/sprawdz_firmy.py" --rejestr "$rejestr" --okno "$okno")" || kod=$?
	else
		wynik="$(cd / && env -u ELICZYDLO_CONFIG PYTHONSAFEPATH=1 PYTHONPATH="$repo/src" "$PY" "$repo/src/packaging/wspolne/sprawdz_firmy.py" --rejestr "$rejestr" --okno "$okno")" || kod=$?
	fi
	if [ "$kod" -ne 0 ]; then
		printf '%s\n' "$wynik" >&2
		blad "instalacja przerwana, sprawdz_firmy zwrócił kod $kod; nic nie zostało zmienione"
	fi
}

# Zatrzymuje i usuwa program: jednostki eliczydlo-* (z drop-inami), wrapper, venv, tmpfiles, przestrzeń
# sieciową. Dane, klucze i użytkowników zostawia: ich usunięcie jest nieodwracalne i osobne (instrukcja).
odinstaluj() {
	local plik pliki=""
	systemctl stop 'eliczydlo-*.timer' 'eliczydlo-*.socket' 'eliczydlo-*.service'
	# Slice wywołań okna i jego rodzic `eliczydlo.slice` zostają aktywne po usunięciu pliku, dopóki ich nie zatrzymamy.
	# Wzorzec `eliczydlo-*` nie łapie rodzica, bo nazwa nie ma myślnika.
	systemctl stop 'eliczydlo-*.slice' eliczydlo.slice
	for plik in "$UNITY"/eliczydlo-* "$UNITY"/eliczydlo.slice; do
		[ -e "$plik" ] || continue
		case "$plik" in *.d) ;; *) pliki="$pliki $(basename "$plik")" ;; esac
	done
	if [ -n "$pliki" ]; then
		# shellcheck disable=SC2086
		systemctl disable --quiet $pliki
	fi
	rm -rf "$UNITY"/eliczydlo-* "$UNITY"/eliczydlo.slice /usr/local/bin/eliczydlo /etc/tmpfiles.d/eliczydlo.conf "$LIB"
	systemctl daemon-reload
	systemctl reset-failed 'eliczydlo-*'
	if [ -e /run/netns/eliczydlo ]; then ip netns delete eliczydlo; fi
	info "usunięto program, jednostki:${pliki:- brak} i wrapper /usr/local/bin/eliczydlo"
	info "zostały: $DANE (baza, config), /var/lib/eliczydlo-ci, $ETC (klucze, rclone.conf), użytkownicy i grupy eliczydlo*"
}

main() {
	ZMIANA_DOMEN=0
	ZATRZYMANE=""
	case "${1:-}" in
		"" | -h | --help)
			awk 'NR > 1 && /^set -euo pipefail$/ { exit } NR > 1' "$0"
			exit 2
			;;
		odinstaluj)
			wymagaj_roota
			odinstaluj
			return 0
			;;
		podmien-jednostki)
			wymagaj_roota
			[ -n "${2:-}" ] || blad "podaj NIP: instaluj.sh podmien-jednostki <NIP>"
			podmien_jednostki "$2" "$LIB/deploy"
			return 0
			;;
		poswiadczenia)
			wymagaj_roota
			poswiadczenia
			systemctl daemon-reload
			info "zmiana drop-inów działa od następnego startu jednostki (worker: systemctl restart eliczydlo-worker)"
			return 0
			;;
	esac
	wymagaj_roota
	local repo
	repo="$(cd "$1" && pwd)"
	[ -f "$repo/deploy/instaluj.sh" ] && [ -f "$repo/src/pyproject.toml" ] || blad "$repo to nie checkout repo księgowości"
	kontroluj_stare_firmy "$repo"
	uzytkownicy
	katalogi "$repo"
	sekrety_wlasne
	kod "$repo"
	lista_domen_proxy "$repo"
	unity "$repo"
	if [ "$ZMIANA_DOMEN" = 1 ] && systemctl is-active --quiet eliczydlo-proxy.service; then
		systemctl restart eliczydlo-proxy.service
		info "lista domen zmieniona -> eliczydlo-proxy zrestartowany"
	fi
	info "OK: $(cat "$LIB/WERSJA"), venv -> $(readlink "$LIB/venv")"
	if [ -n "$ZATRZYMANE" ]; then
		info "ZATRZYMANE na czas podmiany:$ZATRZYMANE"
		info "dalej: eliczydlo serwis migruj, potem systemctl start$ZATRZYMANE"
	fi
	info "żadna jednostka nie została włączona (enable) ani uruchomiona przez ten skrypt"
}

# Wywołanie tylko przy uruchomieniu skryptu, nie przy `source` (próba kroków w WSL, README.md).
if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
