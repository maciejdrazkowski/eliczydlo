# Instalacja eLiczydła na Linuksie

Instalacja działa dla zwykłego użytkownika, bez roota i bez `sudo` przy samej instalacji. Program trafia do katalogu domowego: okno (`eliczydlo-okno`), wiersz poleceń (`eliczydlo`), skrót w menu aplikacji i na pulpicie. Księga leży na tym komputerze albo na własnym serwerze, z którym okno łączy się przez ssh (sekcja „Praca z księgą na serwerze”).

Instalator jest skryptem `src/packaging/linux/instaluj.sh`, odpowiednikiem instalatora Windows z [`INSTALACJA-WINDOWS.md`](INSTALACJA-WINDOWS.md). Nie ma pliku `.deb` ani paczki Flatpak: program instaluje się z kodu, który zatwierdzono w repozytorium.

## Wymagania

- `git`, tylko przy instalacji z checkoutu (sekcja „Ze źródeł”). Paczka wydania go nie potrzebuje.
- Python 3.14: systemowy `python3.14` z pakietem `python3.14-venv` (jeśli `python3.14 -m venv` zgłasza brak `ensurepip`, dołóż ten pakiet), albo [uv](https://docs.astral.sh/uv/). Przy uv skrypt sam pobierze Python 3.14. Bez obu skrypt kończy się odmową z opisem, co zainstalować.
- Biblioteki Qt, bez których okno nie startuje (na Kubuntu i Ubuntu z KDE większość już jest):

```bash
sudo apt install git libegl1 libgl1 libxkbcommon0 libx11-6 libfontconfig1 libfreetype6 libglib2.0-0t64 libdbus-1-3 fonts-dejavu-core xdg-user-dirs
```

- `xdg-user-dirs` (polecenie `xdg-user-dir`) wskazuje katalog pulpitu, żeby skrót trafił na pulpit. Bez niego skrót jest tylko w menu aplikacji.
- `libglib2.0-bin` (polecenie `gio`) oznacza skrót na pulpicie jako zaufany. Bez niego instalacja przebiega normalnie, tylko skrót na pulpicie nie dostaje tego oznaczenia.
- `ssh` (pakiet `openssh-client`), tylko do pracy z księgą na serwerze.

## Skąd wziąć program

### Z wydania (paczka, bez git)

Każde wydanie na zakładce [Releases](https://github.com/maciejdrazkowski/eliczydlo/releases) ma paczkę `eliczydlo-<wersja>-linux.tar.gz` i jej sumę `eliczydlo-<wersja>-linux.tar.gz.sha256`. Sprawdź sumę, rozpakuj paczkę i uruchom instalator z rozpakowanego katalogu:

```bash
sha256sum -c eliczydlo-0.2.1-linux.tar.gz.sha256
tar -xzf eliczydlo-0.2.1-linux.tar.gz
bash eliczydlo-0.2.1/src/packaging/linux/instaluj.sh
```

Paczka zawiera źródła tego wydania i plik `WERSJA` z SHA commita, z którego została zbudowana. Okno i serwer z tego samego wydania (tag `v0.2.1`) dają tę samą kompilację. Program instaluje się z tego commita, tak samo jak z checkoutu.

### Ze źródeł (checkout)

Instalator instaluje dokładnie ten commit, który jest w checkoucie. Okno i serwer muszą mieć tę samą kompilację, więc zestaw wersję zgodną z serwerem:

```bash
git clone https://github.com/maciejdrazkowski/eliczydlo.git ~/eliczydlo-zrodla
cd ~/eliczydlo-zrodla
git checkout <tag albo SHA zgodny z serwerem>
bash src/packaging/linux/instaluj.sh
```

Skrypt odmawia, gdy checkout ma niezatwierdzone zmiany w plikach śledzonych: instalacja bierze zatwierdzony commit, a zmiany na dysku nie trafiłyby do programu.

## Co robi skrypt

Skrypt uruchamia się z katalogu checkoutu albo paczki. Domyślnie bierze katalog, w którym leży, a inny można podać jako jedyny, nieobowiązkowy argument. Wypisuje na końcu jedną linię `instaluj.sh: OK: <sha>, biezace -> wydanie-<sha12>`.

1. Buduje koło programu z commita w katalogu tymczasowym i instaluje je w osobnym środowisku Pythona, z zależnościami z `src/requirements-gui.lock`. Katalog wydania nazywa się `wydanie-<sha12>` i leży w `~/.local/lib/eliczydlo/`: mieści `venv` (program), `okno` i plik `WERSJA`. Okno to środowisko z `--system-site-packages` (gi i WebKitGTK 4.1 z systemu) i zależnościami z `src/requirements-okno-linux.lock`.
2. Sprawdza, że program się importuje, a okno ma GTK, WebKitGTK 4.1 i webview. Dopiero wtedy przełącza dowiązanie `~/.local/lib/eliczydlo/biezace` na nowe wydanie. Poprzednie wydanie zostaje, żeby dało się cofnąć wymianę; starsze usuwa, chyba że z danego wydania działa jeszcze uruchomiony program. Wtedy zostaje do kolejnej instalacji po jego zamknięciu. Brak pakietów okna (`python3-venv`, `python3-gi`, `gir1.2-webkit2-4.1`) nie przerywa instalacji: okna nie ma, a program otwiera się w przeglądarce, a skrypt podaje gotowe `sudo apt install`.
3. Tworzy polecenia `~/.local/bin/eliczydlo` (wiersz poleceń) i `~/.local/bin/eliczydlo-okno` (okno).
4. Zakłada skrót `~/.local/share/applications/eliczydlo.desktop` (nazwa „eLiczydło”, kategorie Office i Finance), ikonę `~/.local/share/icons/hicolor/scalable/apps/eliczydlo.svg` i kopię skrótu na pulpicie.
5. Ustawia zmienną `ELICZYDLO_CONFIG` na `~/.local/share/eliczydlo/config.toml` w pliku `~/.config/environment.d/eliczydlo.conf`, tylko gdy w chwili instalacji nie ma jej w środowisku. Własna wartość użytkownika wygrywa. Sesja graficzna bierze zmienną od następnego logowania; polecenia `eliczydlo` i `eliczydlo-okno` ustawiają ją same, więc działają od razu.

Config i dane leżą poza programem, w `~/.local/share/eliczydlo`: `config.toml`, baza w `dane/`, logi w `dane/logi/`. Program leży w `~/.local/lib/eliczydlo`. Ten podział jest celowy: `podmiot zaloz` wymaga pustego katalogu, a w katalogu podmiotu nie może leżeć program.

Ponowne uruchomienie skryptu na nowszym commicie podmienia program. Config i dane zostają bez zmian. Gdy commit się nie zmienił, skrypt nie buduje środowiska od nowa.

Przed instalacją nowej wersji nad 0.1.0 zrób kopię w starym programie, zanim uruchomisz skrypt: `eliczydlo backup zrzut`. Polecenie `aktualizacja kopia` jest dopiero od 0.2.0, 0.1.0 go nie ma. Od 0.2.0 program sam robi zrzut bazy przed pierwszą migracją, ale ręczna kopia przed aktualizacją nadal jest zalecana.

## Pierwsze uruchomienie

Przy pierwszym uruchomieniu configu jeszcze nie ma. Okno pokazuje wtedy ekran z dwiema drogami:

- **Załóż nowy podmiot.** Formularz pyta o formę prawną (JDG, spółka z o.o. albo spółka cywilna), NIP, nazwę i datę rozpoczęcia działalności. Żadne pole nie ma wartości domyślnej.
- **Wskaż istniejący config.toml**, np. przeniesiony z innego komputera razem z katalogiem danych. Wskazanie działa na bieżące uruchomienie.

To samo z wiersza poleceń. Katalog podmiotu musi być pusty (wyjątkiem jest `dane/logi` po pierwszym starcie okna bez configu):

```bash
eliczydlo podmiot zaloz --katalog ~/.local/share/eliczydlo \
    --nip <NIP> --nazwa "<nazwa>" --forma jdg --data-rozpoczecia RRRR-MM-DD
```

Po założeniu podmiotu `config.toml` ma pola oznaczone jako do uzupełnienia, a polecenie wypisuje ich listę.

## Ograniczenia na Linuksie

Szyfrowanie sekretów z Windows (DPAPI) nie istnieje na Linuksie. Hasło do certyfikatu KSeF nie da się więc odczytać lokalnie: program odmawia z komunikatem zamiast zgadywać. Wysyłki do KSeF prowadzi serwer, który trzyma sekrety w poświadczeniach systemd (punkt 9 `INSTALACJA-SERWERA.md`), a okno pracuje z nim przez ssh.

Lokalne sekrety na Linuksie działają tylko w jednostkach systemd z `LoadCredentialEncrypted=`, bo okno uruchomione z menu nie ma katalogu poświadczeń systemd (`$CREDENTIALS_DIRECTORY`). Podmiot założony na Linuksie dostaje `[sekrety] zrodlo = "systemd-credentials"` i `[harmonogram] system = "systemd"`, więc lokalny certyfikat KSeF nie wczyta się w oknie. Praca z księgą na serwerze przez `[zdalny]` sekretów lokalnych nie potrzebuje: wysyłki prowadzi serwer.

## Praca z księgą na serwerze

Okno może pracować z księgą na własnym serwerze postawionym według [`INSTALACJA-SERWERA.md`](INSTALACJA-SERWERA.md). Księga zostaje jedna, na serwerze: okno pobiera jej kopię i czyta ją tylko do odczytu, a każdy zapis wykonuje serwer. Punkt 10 tamtej instrukcji opisuje, co serwer sprawdza. Okno i serwer muszą mieć tę samą kompilację programu.

### 1. Para kluczy ssh

Okno łączy się osobnym kluczem, który na serwerze uruchamia wyłącznie `eliczydlo zdalnie`. Okno nie pyta o hasło klucza (`BatchMode=yes`), więc klucz musi być załadowany do agenta ssh sesji przed uruchomieniem okna. Z hasłem, nie pustym:

```bash
ssh-keygen -t ed25519 -a 100 -f ~/.ssh/id_eliczydlo_okno -C "eliczydlo-okno"
ssh-add ~/.ssh/id_eliczydlo_okno
cat ~/.ssh/id_eliczydlo_okno.pub
```

Wypisana linia (`ssh-ed25519 AAAA... eliczydlo-okno`) to jedyne, co trafia na serwer: wpisuje ją administrator serwera według punktu 10 `INSTALACJA-SERWERA.md`. Klucz prywatny nie opuszcza komputera.

`ssh-add -l` pokazuje klucze załadowane w agencie sesji. Gdy sesja KDE ma własnego agenta, `echo $SSH_AUTH_SOCK` pokazuje jego gniazdo, a `ssh-add` dodaje klucz właśnie do niego. Klucz zostaje w agencie tylko do wylogowania albo restartu agenta, więc po ponownym logowaniu dodaj go jeszcze raz.

Kto przejmie odblokowany komputer, może zlecać serwerowi zapisy tak jak okno (tylko przez `eliczydlo zdalnie`, nie przez powłokę). Dlatego po pracy zdejmij klucz z agenta:

```bash
ssh-add -d ~/.ssh/id_eliczydlo_okno
```

### 2. Alias serwera

Dopisz do `~/.ssh/config` blok z adresem serwera. `IdentitiesOnly yes` nie pozwala wysłać innych kluczy, `RequestTTY no` i `ClearAllForwardings yes` nie proszą o terminal ani przekierowania:

```text
Host eliczydlo-okno
    HostName <adres serwera>
    User root
    IdentityFile ~/.ssh/id_eliczydlo_okno
    IdentitiesOnly yes
    RequestTTY no
    ClearAllForwardings yes
    ServerAliveInterval 30
```

### 3. Pierwsze połączenie i próby

Pierwsze połączenie pyta o odcisk klucza serwera: porównaj go z wynikiem `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` na serwerze i dopiero wtedy odpowiedz `yes`. Okno samo o nic nie pyta, więc bez tego kroku nie połączy się z serwerem. Polecenia w bashu; każda próba ma dać wynik z tabeli:

| Próba | Oczekiwany wynik |
|---|---|
| `echo '{"$t":"dict","v":[["op","wersja"]]}' \| ssh eliczydlo-okno` | jedna linia JSON zaczynająca się od `{"$t":"dict","v":[["ok",true],["op","wersja"],["wersja_programu",` |
| `echo '' \| ssh -tt eliczydlo-okno` | brak terminala i powłoki: `PTY allocation request failed` i koniec połączenia (starszy klient ssh pokazuje potem jeszcze odpowiedź programu na puste żądanie, odmowę `zle_zadanie`) |
| `echo '' \| ssh eliczydlo-okno cmd` | inne polecenie jest pomijane: ta sama odpowiedź programu na puste żądanie, bez powłoki |
| `ssh -o ClearAllForwardings=no -o ExitOnForwardFailure=yes -R 18080:127.0.0.1:22 -N eliczydlo-okno` | `remote port forwarding failed for listen port 18080` i koniec połączenia |

W tabeli `\|` to znak potoku. `-o ClearAllForwardings=no` jest potrzebne, bo alias kasuje przekierowania z wiersza poleceń i próba nic by serwerowi nie zgłosiła. Dokładne komunikaty ssh zależą od wersji klienta; liczy się odmowa i brak powłoki.

### 4. Config okna

Config okna w trybie zdalnym to zwykły config podmiotu z dodatkową sekcją `[zdalny]`. Załóż podmiot z tym samym NIP-em co na serwerze, a potem dopisz na końcu `~/.local/share/eliczydlo/config.toml`:

```toml
[zdalny]
ssh = "/usr/bin/ssh"
host = "eliczydlo-okno"
polecenie = "eliczydlo zdalnie"
katalog_kopii = "kopie-serwera"
```

Wszystkie cztery klucze są obowiązkowe, pusty klucz to odmowa startu. `ssh` to ścieżka do klienta ssh (`command -v ssh`), `host` to alias z kroku 2, `polecenie` to polecenie na serwerze (wpis klucza i tak uruchamia wyłącznie `eliczydlo zdalnie`), `katalog_kopii` to katalog kopii księgi i pobranych plików; ścieżka względna liczy się od katalogu configu. Okno z sekcją `[zdalny]` nie otwiera lokalnej bazy z `dane/`. Dane firmy, środowisko KSeF i pozostałe ustawienia okno bierze z configu serwera, który przychodzi razem z kopią.

### 5. Praca w oknie

Zasady pracy w oknie są takie same jak na Windows, opisane w [`INSTALACJA-WINDOWS.md`](INSTALACJA-WINDOWS.md), sekcja „Praca w oknie”: pasek kopii, potwierdzenia wysyłek, tryb tylko do odczytu bez sieci, „Sprawdź stan polecenia” po nieudanej odpowiedzi na zapis.

## Wycofanie

Najpierw na serwerze (punkt 10 `INSTALACJA-SERWERA.md`, „Wycofanie dostępu”), potem na komputerze: `ssh-add -d` jak wyżej, usunięcie plików `~/.ssh/id_eliczydlo_okno` i `~/.ssh/id_eliczydlo_okno.pub` oraz bloku `Host eliczydlo-okno` w `~/.ssh/config`, a w configu okna sekcji `[zdalny]`.

## Odinstalowanie

```bash
bash ~/eliczydlo-zrodla/src/packaging/linux/odinstaluj.sh
```

Z rozpakowanej paczki wydania skrypt jest w `eliczydlo-<wersja>/src/packaging/linux/odinstaluj.sh`.

Skrypt usuwa `~/.local/lib/eliczydlo` (program), polecenia `~/.local/bin/eliczydlo` i `~/.local/bin/eliczydlo-okno`, skrót w menu i na pulpicie, ikonę oraz `~/.config/environment.d/eliczydlo.conf`. Zostaje `~/.local/share/eliczydlo` (config, baza, logi), więc ponowna instalacja zastaje działającą księgę. Kto chce usunąć także dane, robi to ręcznie: najpierw kopię (`eliczydlo backup zrzut`), dopóki polecenie jeszcze istnieje, potem przenosi ją poza `~/.local/share/eliczydlo`, a po odinstalowaniu usuwa ten katalog. Zrzut trafia do katalogu z `[backup] zrzuty_katalog_lokalny` w configu, w przykładzie do `dane/backup`, czyli wewnątrz `~/.local/share/eliczydlo`.

## Samodzielna kontrola

Ten sam cykl (instalacja, test dymny, instalacja na wierzch innego commita, przejęcie układu 0.2.1, odinstalowanie) oraz instalacja z paczki wydania biegnie w `.github/workflows/instalator-linux.yml` na czystym `ubuntu-24.04`, Debianie 13 i Ubuntu 26.04. Workflow wołają zadania `instalator-linux` i `instalator-linux-publikacja` z `grupa.yml`. Kroki są w `src/packaging/linux/test_instalatora.sh`, paczka w `src/packaging/linux/paczka.sh`.
