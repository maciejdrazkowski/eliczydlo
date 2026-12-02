#!/bin/bash
# deploy/instaluj.sh — instalacja księgowości na serwerze.
# Idempotentna, uruchamiana jako root. Kolejność i kontekst: README.md.
#
# bash deploy/instaluj.sh <katalog_repo> pełna instalacja z CZYSTEGO checkoutu commita (klon bundla)
#   bash deploy/instaluj.sh poswiadczenia    tylko drop-iny LoadCredentialEncrypted + daemon-reload
#
# Pełna instalacja: użytkownicy i grupy, katalogi (tmpfiles), lista domen proxy, klucze własne usług
# (proxy_haslo, totp_klucz, sesja_klucz; losowe, `systemd-creds --with-key=host`), koło programu z checkoutu
# w nowym venv `venv-<sha>` (bez -e, bez PySide6) + przełączenie dowiązania `venv`, unity i drop-iny,
# `systemd-analyze verify`, `daemon-reload`, wrapper /usr/local/bin/eliczydlo.
#
# NIE robi: `enable` ani startu żadnej jednostki, Caddy (konfiguracja Caddy), configu podmiotu
# (/var/lib/eliczydlo/config.toml), migracji bazy (`eliczydlo serwis migruj`), sekretów
# właściciela (.p12, hasła). Nie dotyka innych usług, /opt ani /etc/caddy.
set -euo pipefail
umask 022

LIB=/usr/local/lib/eliczydlo
ETC=/etc/eliczydlo
CREDS=$ETC/creds
UNITY=/etc/systemd/system
DANE=/var/lib/eliczydlo
UV="$(command -v uv || true)"
PY=/usr/local/bin/python3.14
#: Jednostki zatrzymywane na czas podmiany kodu (procesy z kodem z venv nie mogą doczytać modułów nowej wersji).
#: Gniazdo proxy razem z usługą: inaczej połączenie w trakcie podmiany obudziłoby proxy ze starego venv.
JEDNOSTKI_KODU="eliczydlo-web.service eliczydlo-worker.service eliczydlo-proxy.socket eliczydlo-proxy.service"

blad() {
	echo "instaluj.sh: BŁĄD: $*" >&2
	exit 1
}
info() { echo "instaluj.sh: $*"; }

# Kopiuje plik, gdy różni się od celu. Zwraca 0, gdy coś zmieniono, 1, gdy bez zmian (prawa wyrównuje zawsze).
zainstaluj_plik() {
	local zrodlo="$1" cel="$2" tryb="$3" wl="${4:-root:root}"
	if [ -f "$cel" ] && cmp -s "$zrodlo" "$cel"; then
		chown "$wl" "$cel"
		chmod "$tryb" "$cel"
		return 1
	fi
	install -o "${wl%%:*}" -g "${wl##*:}" -m "$tryb" "$zrodlo" "$cel"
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
	if zainstaluj_plik "$repo/deploy/proxy-domeny.txt" "$ETC/proxy-domeny.txt" 0644; then
		ZMIANA_DOMEN=1
	fi
}

# Klucze własne usług (nie sekrety właściciela): generowane raz, szyfrowane kluczem hosta (TPM `partial`).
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

# Zatrzymuje aktywne jednostki księgowości (kod i timery) przed podmianą venv; wypisuje, co zatrzymano.
zatrzymaj_aktywne() {
	local u aktywne=""
	for u in $JEDNOSTKI_KODU $(systemctl list-units --plain --no-legend 'eliczydlo-*.timer' | awk '{print $1}'); do
		if systemctl is-active --quiet "$u"; then aktywne="$aktywne $u"; fi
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
		[ -n "$UV" ] || blad "brak uv w PATH (instalacja: https://docs.astral.sh/uv/)"
		[ -x "$PY" ] || blad "brak $PY"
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
	# Trzy najnowsze venv zostają (powrót = przestawienie dowiązania), starsze idą do kosza.
	local stary
	for stary in $(find "$LIB" -maxdepth 1 -name 'venv-*' -printf '%T@ %p\n' | sort -rn | tail -n +4 | cut -d' ' -f2-); do
		[ "$(basename "$stary")" = "venv-$krotki" ] || rm -rf "$stary"
	done
}

# Drop-in 20-poswiadczenia.conf z LoadCredentialEncrypted= dla plików <NIP>.*.cred istniejących w $CREDS.
# Brakujący plik w samym unicie zatrzymałby start, a poświadczenia KSeF przychodzą.
#   worker: wszystkie <NIP>.*; eliczydlo-cli@<NIP>: <NIP>.*; eliczydlo-ksef-pull-<NIP>: <NIP>.ksef-*.p12 i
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

unity() {
	local repo="$1" u nazwy="" uwagi
	for u in "$repo"/deploy/systemd/*; do
		zainstaluj_plik "$u" "$UNITY/$(basename "$u")" 0644 || true
		nazwy="$nazwy $(basename "$u" | sed 's/@\.service$/@1122003017.service/')"
	done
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

main() {
	ZMIANA_DOMEN=0
	ZATRZYMANE=""
	case "${1:-}" in
		"" | -h | --help)
			sed -n '2,16p' "$0"
			exit 2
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
	uzytkownicy
	katalogi "$repo"
	sekrety_wlasne
	kod "$repo"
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
