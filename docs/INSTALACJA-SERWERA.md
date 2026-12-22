# Instalacja na serwerze

Ta instrukcja prowadzi od czystego serwera do działającej strony programu: logowanie hasłem i drugim
składnikiem, kolejka zadań obsługiwana przez workera, kopie zapasowe szyfrowane po stronie serwera,
pobieranie faktur z KSeF według harmonogramu i dostęp okna na Windows do księgi na tym serwerze.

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

Ta instrukcja zakłada `main`. Konkretne wydanie, na przykład `v0.2.0` (ta sama kompilacja co okno z tego wydania), instalujesz inaczej: najpierw uruchom tylko pierwszą linię poniższego bloku (`git clone`), potem `git -C /usr/local/src/eliczydlo checkout v0.2.0`, a dopiero na końcu drugą linię (`instaluj.sh`). Drugiej linii nie uruchamiaj przed checkoutem, bo zainstalowałaby `main`.

```bash
git clone "$ADRES_REPO" /usr/local/src/eliczydlo
bash /usr/local/src/eliczydlo/deploy/instaluj.sh /usr/local/src/eliczydlo
```

`deploy/instaluj.sh` zakłada użytkowników systemowych (`eliczydlo`, `eliczydlo-web`, `eliczydlo-proxy`),
katalogi, losowe klucze usług w `/etc/eliczydlo/creds` (szyfrowane kluczem hosta przez `systemd-creds`),
Pythona 3.14 (gdy system go nie ma, pobiera go uv do `/usr/local/lib/eliczydlo/python`), program
w osobnym środowisku w `/usr/local/lib/eliczydlo`, jednostki systemd i polecenie `eliczydlo`. Niczego nie
włącza ani nie uruchamia. Można go uruchamiać wielokrotnie.

SHA commita tagu podaje opis wydania na GitHubie. Serwer i okno z jednego wydania mają tę samą kompilację programu.

## 3. Config podmiotu

Config powstaje ze wzoru `deploy/config-serwer.toml`, z domeną strony wpisaną w `[web]`:

```bash
install -o eliczydlo -g eliczydlo -m 0660 /usr/local/lib/eliczydlo/deploy/config-serwer.toml /var/lib/eliczydlo/config.toml
sed -i "s/eliczydlo\.kowalski\.example/$DOMENA/g" /var/lib/eliczydlo/config.toml
```

Potem w edytorze wpisz dane swojej firmy w miejsce fikcyjnych: `[firma]` (nazwa, NIP bez kresek, REGON,
PKD, adres), `[faktura] kontakt`, `[podatnik]` (imię, nazwisko, data urodzenia, e-mail, adres zamieszkania),
`[dzialalnosc]` (data rozpoczęcia, status VAT: `czynny` dopiero po przyjęciu VAT-R) i pola oznaczone
`DO UZUPEŁNIENIA`, w tym `[jpk]` (kwota przychodu za 2024 r. i kod urzędu skarbowego). Pole puste to odmowa
programu, nie wartość domyślna: krok, którego dotyczy (np. JPK_V7M, faktura), odmawia do czasu uzupełnienia. Logo i znak
wodny faktury są nieobowiązkowe (puste to faktura w czerni). Pozostałe sekcje zostaw, jak są. `[ksef] srodowisko_domyslne` zostaje `"test"` do czasu świadomego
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
Archiwum odtwarza wszystko poza kluczem hosta, więc osobno: utrata pliku
`/var/lib/systemd/credential.secret` (reinstalacja serwera, uszkodzenie dysku) oznacza, że żaden
`.cred` nie da się odszyfrować i usługi nie wystartują (`LoadCredentialEncrypted` odmawia). Klucz
hosta nie wchodzi do żadnej kopii programu (kopia obejmuje zrzut bazy, eksport i pliki bieżące),
więc odtwarzanie wygląda tak:

1. Nowy klucz hosta powstaje sam, przy pierwszym `systemd-creds encrypt --with-key=host`.
2. Usuń stare `/etc/eliczydlo/creds/*.cred` i uruchom `instaluj.sh` ponownie: wygeneruje nowe klucze
   własne usług (`proxy_haslo`, `totp_klucz`, `sesja_klucz`). Skutki po stronie strony: sesje i
   sekrety TOTP zaszyfrowane starym kluczem przestają działać, więc każde konto przechodzi
   ponowną rejestrację drugiego składnika (`eliczydlo web konto-resetuj-2fa --login jan`, punkt 7).
3. Sekrety podmiotu zaszyfruj na nowo z oryginałów: plik `.p12` z kopii przechowywanej poza
   serwerem, hasło z menedżera haseł (punkt 9), potem
   `bash /usr/local/src/eliczydlo/deploy/instaluj.sh poswiadczenia`.
4. Gdy oryginału `.p12` nie ma albo mógł wyciec, unieważnij certyfikat KSeF i wygeneruj nowy
   w panelu podatnika KSeF, zanim program znów pośnie się o podpisanie wysyłki.
5. `rclone.conf` ginie razem z `/etc/eliczydlo`: autoryzacja usługi od nowa (`rclone authorize`
   na swoim komputerze, krok wyżej) i remote `gdrive-crypt` z tym samym hasłem crypt, bo bez niego
   stare kopie w chmurze są nieczytelne.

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

Polecenie `sed` zmienia wyłącznie `srodowisko_domyslne` w sekcji `[ksef]`. Bramka JPK ma własne `[jpk] srodowisko_domyslne`
i zostaje na `test`; jej przejście na produkcję to osobna, świadoma zmiana tej linii.

```bash
eliczydlo ustawienia srodowisko-ksef --na prod --potwierdzam-srodowisko
sed -i '/^\[ksef\]$/,/^\[/ s/^srodowisko_domyslne = "test"/srodowisko_domyslne = "prod"/' /var/lib/eliczydlo/config.toml
systemctl restart eliczydlo-worker eliczydlo-web
```

## 10. Okno na Windows z księgą na tym serwerze

Okno programu na komputerze z Windows może pracować z księgą tego serwera zamiast z bazą lokalną.
Księga zostaje jedna, na serwerze:

- **Odczyt z kopii.** Okno pobiera przez ssh spójną kopię bazy podmiotu (`VACUUM INTO` do katalogu
  tymczasowego na serwerze, bez wpisu w dzienniku i bez pliku w kopiach zapasowych), zapisuje ją
  w `[zdalny] katalog_kopii` na komputerze i otwiera tylko do odczytu. Wszystkie ekrany czytają tę kopię;
  pasek pod paskiem środowiska pokazuje jej wiek i przycisk „Odśwież kopię”.
- **Zapis na serwerze.** Każdy zapis okno zleca serwerowi poleceniem `eliczydlo zdalnie` (jedno żądanie
  JSON na wejściu, odpowiedź na wyjściu), a serwer wykonuje go tymi samymi funkcjami co strona i wiersz
  poleceń. Zapis niesie znacznik kopii, na której zapadła decyzja: serwer z nowszymi danymi odmawia,
  a okno pobiera nową kopię. Po udanym zapisie okno najpierw pobiera nową kopię, potem pokazuje wynik.
  Ten sam identyfikator polecenia serwer wykonuje najwyżej raz.
- **Potwierdzenie przed krokiem nieodwracalnym.** Między innymi wystawienie faktury z wysyłką do KSeF, dosyłka do KSeF, wysyłka JPK_V7M i JPK_V7K, wysyłka e-mailem, zamknięcie miesiąca i roku, ręczne rozstrzygnięcie próby KSeF, storna i usunięcia serwer wykonuje tylko z jawnym
  potwierdzeniem z dialogu okna; bez niego odmawia. Potwierdzenie chroni przed pomyłką w oknie, nie
  przed kimś, kto ma klucz okna: posiadacz klucza ustawia je sam.
- **Bez sieci tylko odczyt.** Gdy serwer jest nieosiągalny, okno wstaje z ostatniej zapisanej kopii
  i pracuje tylko do odczytu; każdy zapis kończy się odmową „Nic nie zostało wysłane”. Bez połączenia
  i bez zapisanej kopii okno nie wstaje (ekran z przyczyną). Gdy zapis poszedł, a odpowiedź nie
  wróciła, okno nie ponawia go samo: kreator faktury pokazuje „NIE WIADOMO, czy serwer wystawił tę
  fakturę” i przycisk „Sprawdź stan polecenia”.
- **Ta sama kompilacja.** Serwer odmawia zleceń okna z innej kompilacji programu: innej wersji, innego
  zestawu migracji bazy albo innego rejestru odmów (skrót `skrot_rejestru` w odpowiedzi `wersja`).
  Numer z `eliczydlo --version` tego nie rozstrzyga, bo pokazuje numer wydania, a nie kompilację.
  Przy aktualizacji zainstaluj nowe okno obok, wdróż serwer i od razu przełącz okno: okno z innej
  kompilacji nie wstaje. Pokazuje wtedy ekran awaryjny z przyczyną (odmowa rozjazdu), a nie tryb
  tylko do odczytu, bo tryb tylko do odczytu jest wyłącznie przy braku sieci. Stare okno przy nowym
  serwerze dostaje odmowę z prośbą o aktualizację obu stron. Nowe okno przy starym serwerze dostaje
  odmowę `zle_zadanie` z komunikatem o kluczach żądania, a nie o wersji, bo stary serwer nie zna
  pola `skrot_rejestru`.

Okno łączy się osobnym kluczem ssh Ed25519 z hasłem, który nie otwiera powłoki. Parę kluczy zakłada
się na komputerze z Windows, klucz prywatny go nie opuszcza, a hasło klucza jest obowiązkowe; drogę po
stronie komputera (para kluczy, alias ssh, sekcja `[zdalny]` w configu okna z kluczami `ssh`, `host`,
`polecenie` i `katalog_kopii`) opisuje [`INSTALACJA-WINDOWS.md`](INSTALACJA-WINDOWS.md), sekcja
„Praca z księgą na serwerze”. Na serwer trafia tylko linia klucza publicznego.

Wpis klucza trafia do `authorized_keys` roota, bo polecenie `/usr/local/bin/eliczydlo` startuje
jednostkę systemd i dopiero ona działa jako użytkownik `eliczydlo` w piaskownicy wiersza poleceń.
Opcja `restrict` wyłącza terminal, przekierowania portów i gniazd, przekazywanie kluczy, X11
i `~/.ssh/rc`, a `command=` sprawia, że ten klucz uruchamia wyłącznie `eliczydlo zdalnie`, niezależnie
od polecenia wpisanego po stronie komputera. Dla `zdalnie` polecenie `eliczydlo` odmawia dodatkowych
argumentów (kod 2), zawsze pracuje bez terminala, ogranicza wywołanie do 15 minut (`RuntimeMaxSec=15min`,
po nich `TimeoutStopSec=10s` do zabicia) i wkłada je do `eliczydlo-zdalne.slice`: wspólny limit
wszystkich wywołań okna (`MemoryMax=1G`, `TasksMax=128`, niższy priorytet procesora i dysku), żeby
kilka równoległych wywołań nie zabrało zasobów stronie, workerowi i timerom. Slice instaluje
`instaluj.sh` razem z pozostałymi jednostkami.

Najpierw odcisk klucza serwera (komputer zapyta o niego przy pierwszym połączeniu i trzeba go porównać)
oraz ustawienia sshd. `permitrootlogin` ma dopuszczać klucz (`without-password`, starsza nazwa
`prohibit-password`, albo `yes`); `acceptenv` może zawierać tylko `LANG` i `LC_*`, nigdy `BASH_ENV`,
`BASHOPTS`, `SHELLOPTS`, `PATH`, `ENV` ani `*`, a `permituserenvironment` ma być `no`. Powód: sshd
uruchamia wpis przez powłokę roota, a bash czyta `BASH_ENV` i stosuje `SHELLOPTS` oraz `BASHOPTS`, zanim
ruszy `eliczydlo`, więc szersze `AcceptEnv` otwiera przez ten klucz wykonanie kodu jako root:

```bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
sshd -T | grep -Ei '^(permitrootlogin|acceptenv|permituserenvironment) '
```

Linia klucza publicznego z komputera (jeden wiersz, z komentarzem `eliczydlo-okno` na końcu):

```sh
KLUCZ_OKNA='ssh-ed25519 AAAA...KLUCZ_PUBLICZNY_Z_KOMPUTERA eliczydlo-okno'
```

Wpis dopisuje się na koniec pliku, bez nadpisywania innych kluczy. Do opcji wpisu nie dopisuj niczego,
co cofa `restrict` (np. `pty` albo `port-forwarding`):

```bash
install -d -m 0700 ~root/.ssh
printf 'restrict,command="/usr/local/bin/eliczydlo zdalnie" %s\n' "$KLUCZ_OKNA" >> ~root/.ssh/authorized_keys
chmod 0600 ~root/.ssh/authorized_keys
```

Sprawdzenie na serwerze, bez ssh: żądanie `wersja` daje jedną linię JSON z `["ok",true]`, wersją
programu i listą migracji, a slice ma limity z pliku jednostki (`MemoryMax=1073741824`,
`TasksMax=128`). Próby z komputera z Windows (brak powłoki i terminala, odmowa przekierowań, ta sama
odpowiedź mimo innego polecenia) opisuje `INSTALACJA-WINDOWS.md`.

```bash
printf '%s\n' '{"$t":"dict","v":[["op","wersja"]]}' | eliczydlo zdalnie
systemctl show eliczydlo-zdalne.slice -p MemoryMax -p TasksMax
```

**Wycofanie dostępu**, np. po utracie komputera: najpierw tutaj, potem na komputerze. Pierwsze polecenie
liczy wiersze do usunięcia (ma wypisać `1`), drugie je usuwa; komentarz `eliczydlo-okno` stoi na końcu
wiersza, więc obcy wiersz z tym napisem w środku zostaje. Od tej chwili nowe połączenia tym kluczem są
odrzucane, a trwające wywołania kończą się same po najwyżej 15 minutach; natychmiast zatrzymuje je
`systemctl stop eliczydlo-zdalne.slice`.

```bash
grep -c ' eliczydlo-okno$' ~root/.ssh/authorized_keys
sed -i '/ eliczydlo-okno$/d' ~root/.ssh/authorized_keys
```

## Kontrola sieci workera

Worker i polecenia programu nie mają bezpośredniego dostępu do sieci; wychodzą tylko przez proxy,
do domen z listy. Skrypt sprawdza to z ich piaskownicy i kończy się kodem 0, gdy wszystko się zgadza:

```bash
bash /usr/local/lib/eliczydlo/deploy/sprawdz_siec.sh
```

Ryzyko szczątkowe przyjęte jako akceptowalne: domain fronting. Proxy widzi tylko cel CONNECT (`host:443`).
Nazwa w TLS (SNI) i nagłówek `Host` leżą wewnątrz zaszyfrowanego tunelu, więc po otwarciu tunelu na adres
magazynu MF klient może w tym samym tunelu poprosić o inne konto na tym samym froncie Azure. Wzorzec magazynów
tego nie zamyka, a ta sama klasa ryzyka dotyczy `www.googleapis.com` na liście. Zamknięcie wymagałoby inspekcji TLS
po stronie proxy, czyli zmiany poza tym wdrożeniem.

## Aktualizacja

Polecenia z tej sekcji, także powrót do starszej wersji, używają zmiennej `NIP` z punktu 4. W nowej sesji ustaw ją najpierw poleceniem z końca punktu 4: `NIP="$(sed -n 's/^nip = "\([0-9]\{10\}\)"$/\1/p' /var/lib/eliczydlo/config.toml)"`. Bez niej nazwy timerów wyjdą z pustym NIP-em i `systemctl` nie znajdzie jednostek.

Z wydania 0.1.0 zacznij od kopii w starym programie, zanim przestawisz checkout: `eliczydlo backup zrzut` (polecenie `aktualizacja kopia` jest dopiero od 0.2.0, 0.1.0 go nie ma).

`instaluj.sh` buduje nową wersję obok działającej i zatrzymuje usługi tylko na czas przełączenia;
wypisuje, które zatrzymał. Po migracji bazy uruchom je ponownie:

```bash
git -C /usr/local/src/eliczydlo pull --ff-only
bash /usr/local/src/eliczydlo/deploy/instaluj.sh /usr/local/src/eliczydlo
eliczydlo serwis migruj
systemctl start eliczydlo-proxy.socket eliczydlo-worker.service eliczydlo-web.service "eliczydlo-backup-$NIP.timer" "eliczydlo-ksef-pull-$NIP.timer"
```

Aktualizacja do konkretnego wydania zamiast `main` idzie przez tag: `git fetch --tags`, potem `git checkout v0.2.0` zamiast `git pull --ff-only`, a dalej jak wyżej (`instaluj.sh`, `serwis migruj`, start). Na tagu `git pull` nie działa, bo checkout jest odłączony od gałęzi, więc następne wydanie zawsze ściągasz przez `fetch --tags` i `checkout <tag>`:

```sh
git -C /usr/local/src/eliczydlo fetch --tags
git -C /usr/local/src/eliczydlo checkout v0.2.0
```

Trzy ostatnie wersje zostają w `/usr/local/lib/eliczydlo` (`venv-<commit>`); powrót do poprzedniej to
`git checkout` starszego commita w `/usr/local/src/eliczydlo` i ponowne `instaluj.sh`. Samo przestawienie dowiązania `venv` nie wystarcza: lista domen wchodzi razem z kodem tylko
przez `instaluj.sh`, a stary kod z nową listą nie wstaje. Gdy `instaluj.sh` przy powrocie padnie w połowie, nie startuj
jednostek ręcznie: najpierw ponów `instaluj.sh` ze starego commita, aż wypisze `OK`, dopiero potem `systemctl start`. Okno na Windows
pracujące z tym serwerem (punkt 10) trzeba potem zainstalować z tego samego wydania co serwer, bo okno
z innej kompilacji nie wstaje (punkt 10, „Ta sama kompilacja”).
Gdy nowa wersja zdążyła już zmigrować bazę, starszej wersji nie otworzy jej (odmowa `baza.nowsza_niz_program`)
i sam powrót venva nie wystarczy: bazę trzeba odtworzyć ze zrzutu sprzed migracji. `eliczydlo serwis
migruj` robi zrzut `VACUUM INTO` przed migracją, wypisuje jego ścieżkę i zapisuje ją w dzienniku
zdarzeń (zrzut ląduje w `dane/backup/`, czyli w `/var/lib/eliczydlo/dane/backup/`). Odtworzenie gubi
zapisy wykonane po migracji, więc zanim je zrobisz, upewnij się, że takie dane nie są już potrzebne.
Przy zatrzymanych usługach i timerach. Timery kopii i pobierania z KSeF uruchamiają jednostki, które otwierają bazę,
więc zatrzymujesz je przed podmianą (inaczej proces trzymający starą bazę zapisałby w usuniętym `-wal`), a po
odtworzeniu uruchamiasz z powrotem:

```bash
systemctl stop eliczydlo-zdalne.slice "eliczydlo-backup-$NIP.timer" "eliczydlo-ksef-pull-$NIP.timer" "eliczydlo-backup-$NIP.service" "eliczydlo-ksef-pull-$NIP.service" eliczydlo-proxy.socket eliczydlo-worker.service eliczydlo-web.service
rm -f /var/lib/eliczydlo/dane/eliczydlo.db-wal /var/lib/eliczydlo/dane/eliczydlo.db-shm
install -o eliczydlo -g eliczydlo -m 0660 /var/lib/eliczydlo/dane/backup/eliczydlo-NIP-ZRZUT.db /var/lib/eliczydlo/dane/eliczydlo.db
stat -c %a /var/lib/eliczydlo/dane/eliczydlo.db
systemctl start eliczydlo-proxy.socket eliczydlo-worker.service eliczydlo-web.service "eliczydlo-backup-$NIP.timer" "eliczydlo-ksef-pull-$NIP.timer"
```

`install` a nie `cp`: zrzut `VACUUM INTO` powstaje z trybem 0640, a web po takim odtworzeniu straciłby
prawo zapisu do bazy, więc `stat` ma pokazać `660`. Potem wracasz do starszego commita (`git checkout`
i ponowne `instaluj.sh`) albo naprawiasz nową wersję w miejscu.

## Odinstalowanie

Zatrzymanie i usunięcie programu, jednostek i fragmentu Caddy. Dane (`/var/lib/eliczydlo`), klucze
(`/etc/eliczydlo`), użytkownicy systemowi i wpis klucza okna w `~root/.ssh/authorized_keys` (usuwa go
wycofanie z punktu 10) zostają:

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
