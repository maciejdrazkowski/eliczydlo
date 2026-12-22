#!/bin/bash
# deploy/bramka_serwer.sh — bieg dowodowy bramki na serwerze. Jako root.
#
#   bash deploy/bramka_serwer.sh <bundle> <sha> gui       venv CI z extras gui,web,dev, QT_QPA_PLATFORM=offscreen,
#                                                          pełna bramka łącznie z testami okna i mypy gui/
#   bash deploy/bramka_serwer.sh <bundle> <sha> bez-gui   venv bez PySide6 (web,dev): `scripts/bramka.py` w trybie
# „bez GUI” = zwykłe pytest + mypy; dowód
#
# Checkout: /var/lib/eliczydlo-ci/<sha>/ (klon bundla jako użytkownik eliczydlo, osobno od runtime).
# Instalacja venv (krok 2) też jako eliczydlo, z tą samą izolacją co bieg; sieć tylko na czas instalacji,
# bo backend budowania z commita to kod z commita, nie kod roota.
# Bieg: `systemd-run` jako eliczydlo z limitami (MemoryMax=1500M, CPUQuota=150%, Nice=10, IOSchedulingClass=idle),
# sieć: własne puste loopback (PrivateNetwork=yes: porty loopbacku hosta, np. innych usług bez hasła, są
# niewidoczne; testy są offline, to druga zapora obok `addopts` i blokady httpx w conftest), bez /opt,
# /srv, /root, /var/lib/eliczydlo i /etc/eliczydlo. TMPDIR na tmpfs (/dev/shm): bez tego SQLite z fsync
# ciągnie bieg godzinami. Zwykłe `pytest`, NIGDY `-m` (nadpisałoby addopts i włączyło ksef_test).
# Okno czasowe: najlepiej poza godzinami pracy. Pełna bramka = zasób wyłączny.
# Log: /var/lib/eliczydlo-ci/<sha>/bramka-<tryb>.log; kod wyjścia = kod wyjścia bramki.
set -euo pipefail
umask 022

CI=/var/lib/eliczydlo-ci
UV="$(command -v uv || true)"
#: Ten sam interpreter co produkcja: wybiera go deploy/instaluj.sh (systemowy python3.14 albo z uv).
PY="$(readlink -f /usr/local/lib/eliczydlo/venv/bin/python || true)"

blad() {
	echo "bramka_serwer.sh: BŁĄD: $*" >&2
	exit 1
}
info() { echo "bramka_serwer.sh: $*"; }

[ "$(id -u)" -eq 0 ] || blad "uruchom jako root (systemd-run)"
[ -n "$UV" ] || blad "brak uv w PATH (instalacja: https://docs.astral.sh/uv/)"
[ -x "$PY" ] || blad "brak interpretera venv produkcji (najpierw deploy/instaluj.sh)"
[ $# -eq 3 ] || { sed -n '2,7p' "$0"; exit 2; }
bundle="$1"
sha="$2"
tryb="$3"
case "$tryb" in gui | bez-gui) ;; *) blad "tryb: gui albo bez-gui" ;; esac
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || blad "sha ma mieć 40 znaków szesnastkowych (git rev-parse HEAD)"
[ -f "$bundle" ] || blad "brak bundla $bundle"

katalog="$CI/$sha"
repo="$katalog/repo"
venv="$CI/venv-$tryb-${sha:0:12}"
log="$katalog/bramka-$tryb.log"
tmp="/dev/shm/eliczydlo-ci-${sha:0:12}-$tryb"

if [ "$tryb" = gui ]; then
	dpkg-query -W -f='${db:Status-Status}' libegl1 2>/dev/null | grep -qx installed ||
		blad "brak libegl1: zainstaluj osobnym krokiem ze zrzutem stanu przed i po (README.md)"
fi

# 1. Checkout jako eliczydlo (bundle kopiowany do katalogu CI, bo /root jest dla niego zamknięty).
install -d -o eliczydlo -g eliczydlo -m 0750 "$katalog"
install -o eliczydlo -g eliczydlo -m 0640 "$bundle" "$katalog/repo.bundle"
if [ ! -d "$repo/.git" ]; then
	runuser -u eliczydlo -- git clone --quiet "$katalog/repo.bundle" "$repo"
fi
runuser -u eliczydlo -- git -C "$repo" checkout --quiet --detach "$sha"
[ "$(runuser -u eliczydlo -- git -C "$repo" rev-parse HEAD)" = "$sha" ] || blad "checkout nie jest na $sha"

# 2. venv CI: zależności z locków + pakiet z checkoutu w trybie edytowalnym (więc testy i podprocesy
#    `python -m eliczydlo` widzą dokładnie pliki tego commita). To venv CI, nie runtime: produkcja ma koło
#    bez -e (instaluj.sh). Root tylko przygotowuje katalogi i oddaje repo; każde polecenie uv idzie przez
#    systemd-run jako eliczydlo, bo `pip install -e` uruchamia backend budowania z commita. uv i interpreter
#    venv muszą leżeć poza /root, bo jednostka ukrywa /root tak jak bieg.
# Każdy python z venv (także sprawdzenie PySide6 poniżej) idzie przez tę jednostkę jako eliczydlo, nie jako root:
# backend budowania z commita mógłby zmienić pliki venv, a root wykonałby je z uprawnieniami.
instalacja=(systemd-run --quiet --wait --pipe --collect --service-type=exec --expand-environment=no
	-p User=eliczydlo -p Group=eliczydlo
	-p ProtectSystem=strict -p "ReadWritePaths=$katalog $venv /dev/shm" -p PrivateTmp=yes -p ProtectHome=yes
	-p "InaccessiblePaths=/opt /srv /root -/var/lib/eliczydlo -/etc/eliczydlo"
	-p NoNewPrivileges=yes -p "WorkingDirectory=$katalog"
	-E "HOME=$katalog" -E "UV_CACHE_DIR=$katalog/uv-cache" -E UV_NO_PROGRESS=1 -E UV_PYTHON_DOWNLOADS=never)
if [ ! -f "$venv/.gotowe" ]; then
	rm -rf "$venv"
	install -d -o eliczydlo -g eliczydlo -m 0750 "$venv"
	locki=(-r "$repo/src/requirements-web.lock")
	[ "$tryb" = gui ] && locki+=(-r "$repo/src/requirements-gui.lock")
	"${instalacja[@]}" "$UV" venv --quiet --python "$PY" "$venv"
	"${instalacja[@]}" "$UV" pip install --quiet --python "$venv/bin/python" "${locki[@]}"
	# mypy sprawdza eliczydlo/mcp, a pakietu mcp nie niesie żaden lock. Ta sama wersja co w tests.yml.
	"${instalacja[@]}" "$UV" pip install --quiet --python "$venv/bin/python" -c "$repo/src/requirements-web.lock" "mcp==1.30.0"
	"${instalacja[@]}" "$UV" pip install --quiet --python "$venv/bin/python" --no-deps -e "$repo/src"
	chown -R eliczydlo:eliczydlo "$repo"
	chmod -R u=rwX,go=rX "$venv"
	runuser -u eliczydlo -- touch "$venv/.gotowe"
fi
if [ "$tryb" = bez-gui ] && "${instalacja[@]}" "$venv/bin/python" -c 'import PySide6' 2>/dev/null; then
	blad "venv bez-gui ma PySide6"
fi

# 3. Bieg pod systemd-run (produkcja ma pierwszeństwo).
# Strony tmpfs liczą się do MemoryMax jednostki (shmem w memcg). pytest domyślnie trzyma katalogi tmp_path
# wszystkich testów do końca sesji, więc shmem rośnie do limitu i OOM zabija bieg.
# `tmp_path_retention_policy=failed` kasuje katalog zaliczonego testu od razu, zostają tylko niezaliczone.
# `-rs` wypisuje powód każdego pominięcia w podsumowaniu.
srodowisko=(-E "TMPDIR=$tmp" -E PYTHONDONTWRITEBYTECODE=1 -E PYTHONUNBUFFERED=1 -E "HOME=$katalog"
	-E "PYTEST_ADDOPTS=-rs -o tmp_path_retention_policy=failed")
[ "$tryb" = gui ] && srodowisko+=(-E QT_QPA_PLATFORM=offscreen)
info "start: tryb=$tryb sha=$sha log=$log"
set +e
# shellcheck disable=SC2016  # $0 i $TMPDIR rozwija powłoka W jednostce, nie tutaj
systemd-run --quiet --wait --pipe --collect --service-type=exec --expand-environment=no \
	-p User=eliczydlo -p Group=eliczydlo \
	-p MemoryMax=1500M -p MemorySwapMax=0 -p CPUQuota=150% -p Nice=10 -p IOSchedulingClass=idle \
	-p TasksMax=256 \
	-p ProtectSystem=strict -p "ReadWritePaths=$katalog /dev/shm" -p PrivateTmp=yes -p ProtectHome=yes \
	-p "InaccessiblePaths=/opt /srv /root -/var/lib/eliczydlo -/etc/eliczydlo" \
	-p PrivateNetwork=yes -p IPAddressDeny=any -p IPAddressAllow=localhost \
	-p NoNewPrivileges=yes \
	-p "WorkingDirectory=$repo/src" \
	"${srodowisko[@]}" \
	/bin/sh -c 'mkdir -p "$TMPDIR" && "$0" -m pytest --version && exec "$0" scripts/bramka.py' "$venv/bin/python" \
	2>&1 | runuser -u eliczydlo -- tee "$log"
kod="${PIPESTATUS[0]}"
set -e
rm -rf "$tmp"
pominiete="$(runuser -u eliczydlo -- grep -Eo '[0-9]+ skipped' "$log" | tail -n 1 || true)"
info "koniec: tryb=$tryb kod=$kod ${pominiete:+pominięte: $pominiete}"
exit "$kod"
