# Instalacja eLiczydła na Windows

Instalator `.exe` jest przeznaczony dla zwykłego użytkownika: nie wymaga Pythona ani uprawnień administratora. Instaluje okno programu i wiersz poleceń dla bieżącego użytkownika Windows. Księga leży na tym komputerze albo na własnym serwerze, z którym okno łączy się przez ssh (sekcja „Praca z księgą na serwerze”).

## Skąd wziąć instalator

- **Wydanie GitHub.** Każdy tag `v<wersja>` buduje instalator i dołącza go do wydania o tej nazwie (zakładka Releases repozytorium) jako `eliczydlo-<wersja>-instalator.exe`.
- **Bieg workflow.** Instalator buduje workflow „Instalator Windows” (`.github/workflows/instalator-windows.yml`) na czystym runnerze `windows-2025`, także przy zmianach w gałęzi `main`. W zakładce Actions wybierz zielony bieg, a w jego sekcji Artifacts pobierz `instalator-windows` (archiwum zip z plikiem `.exe`, przechowywane 30 dni). GitHub wydaje artefakty tylko zalogowanym użytkownikom.

Ten sam bieg sprawdza instalator, zanim go udostępni: instalację cichą, start okna bez configu i z configiem, założenie podmiotu, instalację nowszej wersji na wierzch i odinstalowanie.

## Ostrzeżenie SmartScreen

Instalator nie jest podpisany kodem, więc Windows pokazuje „System Windows ochronił ten komputer”, a antywirus może zgłosić ostrzeżenie. Uruchamiaj tylko plik pobrany z wydania albo z biegu workflow tego repozytorium. Przycisk „Więcej informacji”, potem „Uruchom mimo to”.

## Co robi instalator

1. Pokazuje licencję programu (MIT).
2. Instaluje program w `%LOCALAPPDATA%\Programs\eLiczydło`: okno bez konsoli (`eliczydlo-okno.exe`), wiersz poleceń (`eliczydlo.exe`), plik `config.przyklad.toml` z opisem, skąd program bierze config, oraz katalog `licencje\`.
3. Zakłada skrót „eLiczydło” na Pulpicie i w menu Start.
4. Ustawia zmienną środowiskową użytkownika `ELICZYDLO_CONFIG` na `%LOCALAPPDATA%\eLiczydło\config.toml`, ale tylko wtedy, gdy użytkownik nie ma już własnej wartości tej zmiennej.

Kolejna wersja instalowana na wierzch zamyka działające okno i podmienia pliki programu. Config i dane zostają bez zmian.

Przed instalacją nowej wersji nad 0.1.0 zrób kopię w starym programie, zanim zainstalujesz nowy: w PowerShell `& "$env:LOCALAPPDATA\Programs\eLiczydło\eliczydlo.exe" backup zrzut`. Polecenie `aktualizacja kopia` jest dopiero od 0.2.0, 0.1.0 go nie ma. Od 0.2.0 program sam robi zrzut bazy przed pierwszą migracją, ale ręczna kopia przed aktualizacją nadal jest zalecana.

## Pierwsze uruchomienie

Config i dane leżą poza katalogiem programu, w `%LOCALAPPDATA%\eLiczydło` (tam wskazuje `ELICZYDLO_CONFIG`): `config.toml`, baza i dalsze dane w `dane\`, log okna w `dane\logi\gui.log`.

Przy pierwszym uruchomieniu configu jeszcze nie ma. Okno pokazuje wtedy ekran z dwiema drogami:

- **Załóż nowy podmiot.** Formularz pyta o formę prawną (JDG, spółka z o.o. albo spółka cywilna), NIP, nazwę i datę rozpoczęcia działalności. Żadne pole nie ma wartości domyślnej. Podmiot powstaje w katalogu wskazanym zmienną; gdy zmienna nie wskazuje pliku `config.toml`, program pyta o pusty katalog. Ekran pokazuje pola configu do uzupełnienia i czynności, których program nie wykona za użytkownika, a przycisk „Uruchom program z tym configiem” otwiera okno główne.
- **Wskaż istniejący config.toml**, np. przeniesiony z innego komputera razem z katalogiem danych. Wskazanie działa na bieżące uruchomienie; żeby program otwierał ten config przy każdym starcie, ustaw na niego zmienną `ELICZYDLO_CONFIG` (Ustawienia systemu, „Edytuj zmienne środowiskowe dla konta”).

To samo z wiersza poleceń:

```powershell
& "$env:LOCALAPPDATA\Programs\eLiczydło\eliczydlo.exe" podmiot zaloz --katalog "$env:LOCALAPPDATA\eLiczydło" `
    --nip <NIP> --nazwa "<nazwa>" --forma jdg --data-rozpoczecia RRRR-MM-DD
```

Katalog nowego podmiotu musi być pusty. Wyjątkiem jest sam log okna (`dane\logi`) po starcie bez configu.

## Praca z księgą na serwerze

Okno może pracować z księgą na własnym serwerze postawionym według [`INSTALACJA-SERWERA.md`](INSTALACJA-SERWERA.md). Księga zostaje jedna, na serwerze: okno pobiera jej kopię i czyta ją tylko do odczytu, a każdy zapis wykonuje serwer. Jak to działa i co serwer sprawdza, opisuje punkt 10 tamtej instrukcji; tu jest strona komputera. Okno i serwer muszą mieć tę samą kompilację programu (to samo wydanie).

### 1. Para kluczy ssh

Okno łączy się osobnym kluczem, który na serwerze uruchamia wyłącznie `eliczydlo zdalnie`. Klient OpenSSH jest częścią Windows 10 i 11 (`C:\Windows\System32\OpenSSH\ssh.exe`). Okno nie pyta o hasło klucza, więc klucz trzyma usługa kluczy OpenSSH, do której dodaje go `ssh-add`. Raz, w PowerShell uruchomionym jako administrator, włącz tę usługę:

```powershell
Get-Service -DisplayName 'OpenSSH Auth*' | Set-Service -StartupType Automatic -PassThru | Start-Service
```

Potem jako zwykły użytkownik: para kluczy z hasłem (nie zostawiaj pustego), dodanie klucza do usługi i wypisanie linii klucza publicznego:

```powershell
ssh-keygen -t ED25519 -a 100 -f "$env:USERPROFILE\.ssh\id_eliczydlo_okno" -C "eliczydlo-okno"
ssh-add "$env:USERPROFILE\.ssh\id_eliczydlo_okno"
Get-Content "$env:USERPROFILE\.ssh\id_eliczydlo_okno.pub"
```

Wypisana linia (`ssh-ed25519 AAAA... eliczydlo-okno`) to jedyne, co trafia na serwer: wpisuje ją administrator serwera według punktu 10 `INSTALACJA-SERWERA.md`. Klucz prywatny nie opuszcza komputera.

Usługa trzyma dodany klucz także po wylogowaniu i po restarcie, do `ssh-add -d`, więc hasło wpisujesz raz. Skutek: kto przejmie włączony, odblokowany komputer albo konto Windows, może zlecać serwerowi zapisy tak jak okno (tylko przez `eliczydlo zdalnie`, nie przez powłokę). Ostrożniej: dodawać klucz na czas pracy (`ssh-add` jak wyżej) i zdejmować go po pracy:

```powershell
ssh-add -d "$env:USERPROFILE\.ssh\id_eliczydlo_okno"
```

### 2. Alias serwera

Dopisz do `%USERPROFILE%\.ssh\config` blok z adresem swojego serwera. `IdentitiesOnly yes` nie pozwala wysłać innych kluczy, `RequestTTY no` i `ClearAllForwardings yes` nie proszą o terminal ani przekierowania:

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

Pierwsze połączenie pyta o odcisk klucza serwera: porównaj go z wynikiem `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` na serwerze i dopiero wtedy odpowiedz `yes`. Okno samo o nic nie pyta, więc bez tego kroku nie połączy się z serwerem. Polecenia w PowerShell; każda próba ma dać wynik z tabeli:

| Próba | Oczekiwany wynik |
|---|---|
| `'{"$t":"dict","v":[["op","wersja"]]}' \| ssh eliczydlo-okno` | jedna linia JSON zaczynająca się od `{"$t":"dict","v":[["ok",true],["op","wersja"],["wersja_programu",` |
| `'' \| ssh -tt eliczydlo-okno` | brak terminala i powłoki: `PTY allocation request failed` i koniec połączenia (starszy klient ssh pokazuje potem jeszcze odpowiedź programu na puste żądanie, odmowę `zle_zadanie`) |
| `'' \| ssh eliczydlo-okno cmd` | inne polecenie jest pomijane: ta sama odpowiedź programu na puste żądanie, bez powłoki |
| `ssh -o ClearAllForwardings=no -o ExitOnForwardFailure=yes -R 18080:127.0.0.1:22 -N eliczydlo-okno` | `remote port forwarding failed for listen port 18080` i koniec połączenia |

W tabeli `\|` to znak potoku. `-o ClearAllForwardings=no` jest potrzebne, bo alias kasuje przekierowania z wiersza poleceń i próba nic by serwerowi nie zgłosiła. Dokładne komunikaty ssh zależą od wersji klienta; liczy się odmowa i brak powłoki.

### 4. Config okna

Config okna w trybie zdalnym to zwykły config podmiotu z dodatkową sekcją `[zdalny]`. Załóż podmiot jak przy pierwszym uruchomieniu („Załóż nowy podmiot” albo `podmiot zaloz`), z tym samym NIP-em co na serwerze, a potem dopisz na końcu `config.toml` (w `%LOCALAPPDATA%\eLiczydło`):

```toml
[zdalny]
ssh = 'C:\Windows\System32\OpenSSH\ssh.exe'
host = "eliczydlo-okno"
polecenie = "eliczydlo zdalnie"
katalog_kopii = "kopie-serwera"
```

Wszystkie cztery klucze są obowiązkowe, pusty klucz to odmowa startu. `host` to alias z kroku 2, `polecenie` to polecenie na serwerze (wpis klucza i tak uruchamia wyłącznie `eliczydlo zdalnie`), `katalog_kopii` to katalog kopii księgi i pobranych plików; ścieżka względna liczy się od katalogu configu. Okno z sekcją `[zdalny]` nie otwiera lokalnej bazy z `dane\`. Dane firmy, środowisko KSeF i pozostałe ustawienia okno bierze z configu serwera, który przychodzi razem z kopią.

### 5. Praca w oknie

- **Kopia.** Pod paskiem środowiska stoi pasek kopii: „Kopia z 07:03 (4 min temu)” i przycisk „Odśwież kopię”.
- **Zapis.** Po udanym zapisie okno pobiera nową kopię. Gdy ktoś zmienił dane na serwerze po pobraniu kopii, serwer odmawia („Kopia nieaktualna: odśwież kopię i powtórz operację.”), a okno samo pobiera nową kopię.
- **Potwierdzenie.** Kroki nieodwracalne, między innymi wystawienie faktury z wysyłką do KSeF, wysyłka JPK_V7M i JPK_V7K, wysyłka e-mailem, zamknięcie miesiąca i roku oraz ręczne rozstrzygnięcie próby KSeF, idą na serwer dopiero po potwierdzeniu w dialogu.
- **Bez sieci.** Okno wstaje z ostatniej zapisanej kopii i pracuje tylko do odczytu („Bez połączenia, tylko do odczytu: …”); „Odśwież kopię” próbuje wrócić do pracy z serwerem.
- **Nie wiadomo, czy dotarło.** Gdy odpowiedź na zapis nie wróciła, kreator faktury wyłącza „Wystaw fakturę” (ponowienie groziłoby duplikatem w KSeF) i daje przycisk „Sprawdź stan polecenia”.
- **Pliki.** PDF faktur, JPK, UPO i wydruki leżą na serwerze; przycisk przy pliku pobiera go do katalogu kopii i otwiera.
- **Środowisko KSeF** startuje z configu serwera, a zmiana w oknie obowiązuje do jego zamknięcia.

### 6. Wycofanie

Najpierw na serwerze (punkt 10 `INSTALACJA-SERWERA.md`, „Wycofanie dostępu”), potem na komputerze: `ssh-add -d` jak wyżej, usunięcie plików `id_eliczydlo_okno` i `id_eliczydlo_okno.pub` oraz bloku `Host eliczydlo-okno`, a w configu okna sekcji `[zdalny]`.

## Odinstalowanie

Odinstalowanie (Ustawienia, Aplikacje) usuwa katalog programu, skróty i wpis na liście aplikacji. Zostają `config.toml`, baza i inne dane w `%LOCALAPPDATA%\eLiczydło` oraz zmienna `ELICZYDLO_CONFIG`, więc ponowna instalacja zastaje działającą księgę. Kto chce usunąć dane i zmienną, robi to ręcznie: najpierw kopię, dopóki program jeszcze stoi (`& "$env:LOCALAPPDATA\Programs\eLiczydło\eliczydlo.exe" backup zrzut`), przenosi ją poza `%LOCALAPPDATA%\eLiczydło`, a po odinstalowaniu usuwa ten katalog i zmienną ręcznie. Instalator nie dodaje programu do PATH, więc polecenie trzeba podać z pełną ścieżką, jak wyżej.

## Licencje w katalogu programu

Katalog `licencje\` zawiera:

- `LICENSE.txt`: licencja programu (MIT);
- `LGPL-3.0-only.txt`: tekst licencji wskazanej w metadanych PySide6 (Qt), bo koła PySide6 nie niosą tego tekstu;
- `zaleznosci.txt`: lista bibliotek w programie z wersją, licencją, adresem i plikami licencji, zebrana przy budowie przez `pip-licenses`.

## Samodzielna budowa

Budowa działa tylko na Windows (PyInstaller nie buduje programów dla innego systemu). Kroki i przypięte wersje narzędzi są w workflow `.github/workflows/instalator-windows.yml`; pliki budowy leżą w `src/packaging/windows/`:

- `eliczydlo.spec`: PyInstaller w trybie katalogu, okno i wiersz poleceń w jednym katalogu;
- `dane_pakietu.py`: lista plików danych z `[tool.setuptools.package-data]` w `src/pyproject.toml` i kontrola, czy wszystkie trafiły do `dist`;
- `instalator.iss`: skrypt Inno Setup; nazwy, wersja i `AppId` przychodzą z wiersza poleceń `iscc`;
- `test_instalatora.ps1`: test instalacji, pierwszego uruchomienia, aktualizacji i odinstalowania;
- `licencje\`, `config.przyklad.toml`: pliki kopiowane do katalogu programu.

Skrót do pracy z drzewa źródeł (deweloper, `pip install -e`) zakłada `src\scripts\utworz_skrot_pulpit.ps1` pod nazwą „eLiczydło (źródła)”, różną od skrótu z instalatora.
