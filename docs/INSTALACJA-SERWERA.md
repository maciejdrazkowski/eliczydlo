# Instalacja na serwerze

Ta instrukcja prowadzi od czystego serwera do działającej strony programu: logowanie hasłem i drugim
składnikiem, kolejka zadań obsługiwana przez workera, kopie zapasowe szyfrowane po stronie serwera
i pobieranie faktur z KSeF według harmonogramu.

Każde polecenie z bloków `bash` w tym pliku wykonuje automatyczny test instalacji
(`.github/workflows/serwer.yml`) na świeżej maszynie Ubuntu 24.04, a test jednostkowy
(`src/tests/test_deploy.py`) pilnuje, żeby instrukcja i test się nie rozjechały. Bloki `sh` to kroki,
w których wpisujesz własne dane albo odpowiadasz na pytania programu; test robi je po swojemu
(opis w nagłówku `.github/workflows/serwer.yml`).

## Czego potrzebujesz

- Serwer (VPS) z Debianem 13 albo Ubuntu 24.04, z dostępem do konta root i z systemd (standard w obu
  systemach).
- Domenę albo subdomenę, której rekord DNS (A, a przy IPv6 także AAAA) wskazuje ten serwer, np.
  `eliczydlo.example.com`.
- Otwarte porty 80 i 443: Caddy uzyskuje na nich certyfikat HTTPS (Let's Encrypt) i obsługuje stronę.
- Dostęp do repozytorium programu (adres do `git clone`).
- Do kopii poza serwerem: konto w usłudze obsługiwanej przez rclone (przykład niżej: Google Drive).
- Do KSeF: certyfikat KSeF w pliku `.p12` z hasłem, osobno dla środowiska testowego i produkcyjnego.

Wszystkie polecenia wykonujesz jako root (`sudo -i`). Najpierw ustaw dwie zmienne, z których korzystają
dalsze polecenia, własnymi wartościami:

```sh
DOMENA=eliczydlo.example.com
ADRES_REPO=https://github.com/konto/eliczydlo.git
```

## 1. Pakiety systemu i uv

Caddy (serwer WWW z automatycznym HTTPS), rclone (kopie zapasowe) i git z pakietów systemu, a uv
(instalator Pythona i zależności) oficjalnym instalatorem do `/usr/local/bin`:

```bash
apt-get update
apt-get install -y git curl ca-certificates caddy rclone
curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
```

## 2. Kod programu

```bash
git clone "$ADRES_REPO" /usr/local/src/eliczydlo
bash /usr/local/src/eliczydlo/deploy/instaluj.sh /usr/local/src/eliczydlo
```

`deploy/instaluj.sh` zakłada użytkowników systemowych (`eliczydlo`, `eliczydlo-web`, `eliczydlo-proxy`),
katalogi, losowe klucze usług w `/etc/eliczydlo/creds` (szyfrowane kluczem hosta przez `systemd-creds`),
Pythona 3.14 (gdy system go nie ma, pobiera go uv do `/usr/local/lib/eliczydlo/python`), program
w osobnym środowisku w `/usr/local/lib/eliczydlo`, jednostki systemd i polecenie `eliczydlo`. Niczego nie
włącza ani nie uruchamia. Można go uruchamiać wielokrotnie.

## 3. Config podmiotu

Config powstaje ze wzoru `deploy/config-serwer.toml`, z domeną strony wpisaną w `[web]`:

```bash
install -o eliczydlo -g eliczydlo -m 0660 /usr/local/lib/eliczydlo/deploy/config-serwer.toml /var/lib/eliczydlo/config.toml
sed -i "s/eliczydlo\.kowalski\.example/$DOMENA/g" /var/lib/eliczydlo/config.toml
```

Potem w edytorze wpisz dane swojej firmy w miejsce fikcyjnych: `[firma]` (nazwa, NIP bez kresek, REGON,
PKD, adres), `[faktura] kontakt`, `[podatnik]`, `[dzialalnosc]` i pola oznaczone `DO UZUPEŁNIENIA`.
Pozostałe sekcje zostaw, jak są. `[ksef] srodowisko_domyslne` zostaje `"test"` do czasu świadomego
przejścia na produkcję (punkt 9).

```sh
nano /var/lib/eliczydlo/config.toml
```

## 4. Baza i jednostki podmiotu

Baza powstaje poleceniem `serwis migruj`. Katalogi dokumentów (`20_BIEZACE`) i eksportu kopia zapasowa
plików wymaga od pierwszego uruchomienia. Ponowne `instaluj.sh` zakłada timery podmiotu pod NIP-em
z configu (`eliczydlo-ksef-pull-<NIP>`, `eliczydlo-backup-<NIP>`):

```bash
eliczydlo serwis migruj
install -d -o eliczydlo -g eliczydlo -m 2770 /var/lib/eliczydlo/20_BIEZACE /var/lib/eliczydlo/dane/eksport
bash /usr/local/src/eliczydlo/deploy/instaluj.sh /usr/local/src/eliczydlo
NIP="$(sed -n 's/^nip = "\([0-9]\{10\}\)"$/\1/p' /var/lib/eliczydlo/config.toml)"
```

## 5. Start usług

Gniazda proxy (jedyna droga workera do internetu, tylko do domen z `deploy/proxy-domeny.txt`), worker
kolejki zadań i strona:

```bash
systemctl enable --now eliczydlo-proxy.socket eliczydlo-proxy-most.socket eliczydlo-worker.service eliczydlo-web.service
```

## 6. Caddy

Fragment strony z domeną ze zmiennej `DOMENA`, import fragmentów w `/etc/caddy/Caddyfile` i dostęp Caddy do gniazda
strony. Polecenie `printf` zastępuje `Caddyfile` z pakietu (strona powitalna). Jeśli Caddy na tym serwerze
obsługuje już inne strony, zamiast tego dopisz do istniejącego `Caddyfile` samą linię
`import /etc/caddy/sites/*.caddy`.

```bash
install -d /etc/caddy/sites
sed "s/eliczydlo\.kowalski\.example/$DOMENA/" /usr/local/lib/eliczydlo/deploy/caddy/eliczydlo.caddy > /etc/caddy/sites/eliczydlo.caddy
printf 'import /etc/caddy/sites/*.caddy\n' > /etc/caddy/Caddyfile
usermod -aG eliczydlo-sock caddy
systemctl restart caddy
```

Po chwili (certyfikat) strona odpowiada przekierowaniem na logowanie, czyli `303 https://<domena>/logowanie`:

```bash
curl -sS -o /dev/null -w '%{http_code} %{redirect_url}\n' "https://$DOMENA/"
```

## 7. Konto strony

Na stronie nie ma formularza zakładania kont. Konto zakłada się na serwerze; polecenie pyta dwa razy
o hasło (co najmniej 12 znaków) i wypisuje jednorazowy link, ważny 15 minut:

```bash
eliczydlo web konto-zaloz --login jan
```

Otwórz link w przeglądarce, potwierdź go loginem i hasłem, a potem zarejestruj drugi składnik: zeskanuj
kod QR aplikacją uwierzytelniającą (TOTP) i wpisz z niej kod, albo dodaj klucz dostępu (passkey).
Strona pokaże raz kody zapasowe: zapisz je poza serwerem. Przycisk „Gotowe” prowadzi do logowania:
hasło, potem kod z aplikacji. Kod z aplikacji jest jednorazowy, więc logowanie tuż po rejestracji
wymaga następnego kodu.

Inne polecenia konta: `eliczydlo web konto-odblokuj --login jan` (blokada po błędnych kodach),
`eliczydlo web konto-zmien-haslo --login jan`, `eliczydlo web konto-resetuj-2fa --login jan` (nowy link
rejestracji, np. po utracie telefonu).

## 8. Kopie zapasowe

Program wysyła kopie wyłącznie przez remote rclone typu `crypt` o nazwie `gdrive-crypt` (`[backup]`
w configu): dane są szyfrowane na serwerze, zanim go opuszczą. Remote zakładasz raz, interaktywnie,
w pliku `/etc/eliczydlo/rclone.conf`:

```sh
rclone config --config /etc/eliczydlo/rclone.conf
```

W kreatorze: najpierw remote usługi (np. `gdrive`, typ Google Drive; serwer nie ma przeglądarki, więc
na pytanie o automatyczną konfigurację odpowiedz „n” i wykonaj podane `rclone authorize` na swoim
komputerze), potem remote `gdrive-crypt` typu `crypt` z `remote = gdrive:eliczydlo` i hasłem
wygenerowanym przez rclone. Hasło crypt zapisz poza serwerem: bez niego kopii nie da się odczytać.
Inna usługa niż Google Drive wymaga dopisania jej domen do `deploy/proxy-domeny.txt`.

Potem prawa do pliku, restart workera (czyta `rclone.conf` przy starcie), timer nocnej kopii i pierwsza
kopia od razu:

```bash
chown root:eliczydlo /etc/eliczydlo/rclone.conf
chmod 0640 /etc/eliczydlo/rclone.conf
systemctl restart eliczydlo-worker
systemctl enable --now "eliczydlo-backup-$NIP.timer"
systemctl start "eliczydlo-backup-$NIP.service"
systemctl list-timers 'eliczydlo-*'
```

Kopię można też zrobić i wysłać ze strony (Centrum, Backup): wysyłkę wykonuje worker jako zadanie
kolejki.

Klucze serwera trzeba zabezpieczyć osobno, bo bez nich zaszyfrowane poświadczenia są bezużyteczne,
a nowy serwer wymaga nowych kont strony. Archiwum skopiuj poza serwer (np. `scp`) i usuń z serwera:

```bash
tar -czf eliczydlo-klucze.tar.gz /etc/eliczydlo /var/lib/systemd/credential.secret
```

## 9. KSeF

Certyfikat i jego hasło trafiają do `/etc/eliczydlo/creds` jako poświadczenia systemd, szyfrowane kluczem
hosta; program dostaje je tylko w usługach, które ich potrzebują. Dla środowiska testowego, z pliku
`ksef-test.p12` w bieżącym katalogu (`read -rs` czyta hasło bez wyświetlania):

```bash
systemd-creds encrypt --with-key=host --name="$NIP.ksef-test.p12" ksef-test.p12 "/etc/eliczydlo/creds/$NIP.ksef-test.p12.cred"
read -rs HASLO_P12
printf '%s' "$HASLO_P12" | systemd-creds encrypt --with-key=host --name="$NIP.haslo_p12_test" - "/etc/eliczydlo/creds/$NIP.haslo_p12_test.cred"
unset HASLO_P12
bash /usr/local/src/eliczydlo/deploy/instaluj.sh poswiadczenia
systemctl restart eliczydlo-worker
systemctl enable --now "eliczydlo-ksef-pull-$NIP.timer"
```

Plik `.p12` po zaszyfrowaniu usuń z serwera. Środowisko produkcyjne: te same polecenia z `prod` w miejscu
`test` (`ksef-prod.p12`, `$NIP.ksef-prod.p12`, `$NIP.haslo_p12_prod`). Faktura wysłana do KSeF
produkcyjnego jest nieodwołalna, więc przejście na produkcję jest osobnym, świadomym krokiem: wpis
w dzienniku programu, zmiana configu i restart.

```bash
eliczydlo ustawienia srodowisko-ksef --na prod --potwierdzam-srodowisko
sed -i 's/^srodowisko_domyslne = "test"/srodowisko_domyslne = "prod"/' /var/lib/eliczydlo/config.toml
systemctl restart eliczydlo-worker eliczydlo-web
```

## Kontrola sieci workera

Worker i polecenia programu nie mają bezpośredniego dostępu do sieci; wychodzą tylko przez proxy,
do domen z listy. Skrypt sprawdza to z ich piaskownicy i kończy się kodem 0, gdy wszystko się zgadza:

```bash
bash /usr/local/lib/eliczydlo/deploy/sprawdz_siec.sh
```

## Aktualizacja

`instaluj.sh` buduje nową wersję obok działającej i zatrzymuje usługi tylko na czas przełączenia;
wypisuje, które zatrzymał. Po migracji bazy uruchom je ponownie:

```bash
git -C /usr/local/src/eliczydlo pull --ff-only
bash /usr/local/src/eliczydlo/deploy/instaluj.sh /usr/local/src/eliczydlo
eliczydlo serwis migruj
systemctl start eliczydlo-proxy.socket eliczydlo-worker.service eliczydlo-web.service "eliczydlo-backup-$NIP.timer" "eliczydlo-ksef-pull-$NIP.timer"
```

Trzy ostatnie wersje zostają w `/usr/local/lib/eliczydlo` (`venv-<commit>`); powrót do poprzedniej to
`git checkout` starszego commita w `/usr/local/src/eliczydlo` i ponowne `instaluj.sh`.

## Odinstalowanie

Zatrzymanie i usunięcie programu, jednostek i fragmentu Caddy. Dane (`/var/lib/eliczydlo`), klucze
(`/etc/eliczydlo`) i użytkownicy systemowi zostają:

```bash
bash /usr/local/src/eliczydlo/deploy/instaluj.sh odinstaluj
rm -f /etc/caddy/sites/eliczydlo.caddy
systemctl reload caddy
```

Usunięcie danych, kluczy i użytkowników jest nieodwracalne; najpierw upewnij się, że masz kopię bazy
i archiwum kluczy:

```bash
rm -rf /var/lib/eliczydlo /var/lib/eliczydlo-ci /etc/eliczydlo /usr/local/src/eliczydlo
for u in eliczydlo-web eliczydlo-proxy eliczydlo; do userdel "$u"; done
for g in eliczydlo eliczydlo-sock eliczydlo-proxy eliczydlo-proxy-sock; do if getent group "$g" >/dev/null; then groupdel "$g"; fi; done
```
