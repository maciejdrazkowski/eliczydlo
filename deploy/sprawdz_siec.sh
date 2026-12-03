#!/bin/bash
# deploy/sprawdz_siec.sh — test kontraktowy sieci na serwerze. Jako root,
# po deploy/instaluj.sh. Wynik do protokołu (`... | tee /var/lib/eliczydlo/protokoly/siec.txt`).
#
# Z piaskownicy sieci workera (te same NetworkNamespacePath/IPAddress*/RestrictAddressFamilies/zależności co
# eliczydlo-worker.service; zgodność pilnuje src/tests/test_deploy.py) uruchamia deploy/sprawdz_siec.py:
# 127.0.0.1:3128 (inne proxy), :3000 (grafana), :6379 (redis), :22 i internet bez proxy NIEOSIĄGALNE;
# 127.0.0.1:3129 = proxy księgowości (407 bez hasła, 200 dla domeny z listy, 403 spoza listy, HTTPS przez httpx).
# Do tego kontrole z hosta: te porty na hoście DZIAŁAJĄ (inaczej „nieosiągalny” niczego nie dowodzi; port, na
# którym na tym serwerze nic nie słucha, dostaje na czas testu tymczasowy nasłuch skryptu), na
# loopbacku hosta nic nie słucha na 3129, gniazdo unix proxy ma root:eliczydlo-proxy-sock 0660 i użytkownik
# eliczydlo nie łączy się z nim bezpośrednio.
#
# Gniazda eliczydlo-proxy.socket i eliczydlo-proxy-most.socket, które były nieaktywne, skrypt uruchamia na
# czas testu i zatrzymuje na końcu (bez `enable`). eliczydlo-siec.service zostaje aktywny (przestrzeń
# /run/netns/eliczydlo żyje do restartu, bez procesów jest pusta). Kod wyjścia 0 = kontrakt spełniony.
set -euo pipefail

LIB=/usr/local/lib/eliczydlo
PY=$LIB/venv/bin/python
GNIAZDO=/run/eliczydlo-proxy/proxy.sock
GNIAZDA="eliczydlo-proxy.socket eliczydlo-proxy-most.socket"

blad=0
ok() { echo "OK    $*"; }
zle() {
	echo "BŁĄD  $*"
	blad=1
}

[ "$(id -u)" -eq 0 ] || {
	echo "sprawdz_siec.sh: uruchom jako root" >&2
	exit 1
}
[ -x "$PY" ] && [ -f "$LIB/deploy/sprawdz_siec.py" ] || {
	echo "sprawdz_siec.sh: brak $PY albo $LIB/deploy/sprawdz_siec.py (najpierw deploy/instaluj.sh)" >&2
	exit 1
}

uruchomione=""
nasluchy=()
# shellcheck disable=SC2329  # wołana przez trap EXIT
sprzatanie() {
	if [ "${#nasluchy[@]}" -gt 0 ]; then
		kill "${nasluchy[@]}" 2>/dev/null || true
	fi
	if [ -n "$uruchomione" ]; then
		# shellcheck disable=SC2086
		systemctl stop $uruchomione
		echo "zatrzymane po teście:$uruchomione"
	fi
}
trap sprzatanie EXIT

for u in $GNIAZDA; do
	if ! systemctl is-active --quiet "$u"; then
		systemctl start "$u"
		uruchomione="$uruchomione $u"
	fi
done
echo "wersja: $(cat "$LIB/WERSJA"), gniazda uruchomione na czas testu:${uruchomione:- brak}"

# 1. Kontrola pozytywna z hosta: porty, które piaskownica ma widzieć jako zamknięte, na hoście są otwarte.
# Port bez usługi na tym serwerze dostaje tymczasowy nasłuch (do końca skryptu), żeby kontrola nie zależała od
# tego, jakie inne usługi stoją na serwerze.
for port in 3128 3000 6379 22; do
	if ! timeout 5 bash -c "exec 3<>/dev/tcp/127.0.0.1/$port" 2>/dev/null; then
		"$PY" -c 'import socket, sys, time
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1])))
s.listen()
time.sleep(900)' "$port" &
		nasluchy+=("$!")
		for _ in 1 2 3 4 5 6 7 8 9 10; do
			timeout 1 bash -c "exec 3<>/dev/tcp/127.0.0.1/$port" 2>/dev/null && break
			sleep 0.5
		done
		echo "tymczasowy nasłuch na 127.0.0.1:$port (na serwerze nic tam nie słucha)"
	fi
	if timeout 5 bash -c "exec 3<>/dev/tcp/127.0.0.1/$port" 2>/dev/null; then
		ok "host: 127.0.0.1:$port otwarty (kontrola pozytywna)"
	else
		zle "host: 127.0.0.1:$port zamknięty — test nieosiągalności z piaskownicy nic by nie dowiódł"
	fi
done
if timeout 5 bash -c 'exec 3<>/dev/tcp/127.0.0.1/3129' 2>/dev/null; then
	zle "host: na loopbacku hosta słucha coś na 3129 (mostek ma słuchać tylko w /run/netns/eliczydlo)"
else
	ok "host: 127.0.0.1:3129 zamknięty na loopbacku hosta"
fi

# 2. Gniazdo unix proxy: prawa i brak bezpośredniego dostępu użytkownika eliczydlo.
prawa="$(stat -c '%U:%G %a' "$GNIAZDO")"
if [ "$prawa" = "root:eliczydlo-proxy-sock 660" ]; then ok "$GNIAZDO $prawa"; else zle "$GNIAZDO $prawa (oczekiwane root:eliczydlo-proxy-sock 660)"; fi
if runuser -u eliczydlo -- "$PY" -c "import socket, sys; s = socket.socket(socket.AF_UNIX); s.connect(sys.argv[1])" "$GNIAZDO" 2>/dev/null; then
	zle "użytkownik eliczydlo łączy się bezpośrednio z $GNIAZDO (grupa ma być tylko dla mostka)"
else
	ok "użytkownik eliczydlo nie łączy się bezpośrednio z $GNIAZDO"
fi

# 3. Z piaskownicy sieci workera.
echo "--- z piaskownicy sieci workera (systemd-run) ---"
if systemd-run --quiet --wait --pipe --collect --service-type=exec \
	-p Requires=eliczydlo-proxy-most.socket -p After=eliczydlo-proxy-most.socket \
	-p User=eliczydlo -p Group=eliczydlo \
	-p NetworkNamespacePath=/run/netns/eliczydlo \
	-p IPAddressDeny=any -p IPAddressAllow=localhost \
	-p "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6" \
	-p LoadCredentialEncrypted=proxy_haslo:/etc/eliczydlo/creds/proxy_haslo.cred \
	-p ProtectSystem=strict -p ProtectHome=yes -p PrivateTmp=yes -p NoNewPrivileges=yes \
	-p WorkingDirectory=/ -E PYTHONDONTWRITEBYTECODE=1 \
	"$PY" "$LIB/deploy/sprawdz_siec.py" --httpx; then
	ok "kontrakt z piaskownicy workera"
else
	zle "kontrakt z piaskownicy workera (linie BŁĄD wyżej)"
fi

if [ "$blad" -eq 0 ]; then echo "sprawdz_siec.sh: OK"; else echo "sprawdz_siec.sh: BŁĄD"; fi
exit "$blad"
