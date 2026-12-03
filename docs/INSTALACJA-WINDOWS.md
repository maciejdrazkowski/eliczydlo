# Instalacja eLiczydła na Windows

Instalator `.exe` jest przeznaczony dla zwykłego użytkownika: nie wymaga Pythona ani uprawnień administratora. Instaluje okno programu i wiersz poleceń dla bieżącego użytkownika Windows. Księga leży na tym komputerze.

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

## Pierwsze uruchomienie

Config i dane leżą poza katalogiem programu, w `%LOCALAPPDATA%\eLiczydło` (tam wskazuje `ELICZYDLO_CONFIG`): `config.toml`, baza i dalsze dane w `dane\`, log okna w `dane\logi\gui.log`.

Przy pierwszym uruchomieniu configu jeszcze nie ma. Okno pokazuje wtedy ekran z dwiema drogami:

- **Załóż nowy podmiot.** Formularz pyta o formę prawną (JDG albo spółka z o.o.), NIP, nazwę i datę rozpoczęcia działalności. Żadne pole nie ma wartości domyślnej. Podmiot powstaje w katalogu wskazanym zmienną; gdy zmienna nie wskazuje pliku `config.toml`, program pyta o pusty katalog. Ekran pokazuje pola configu do uzupełnienia i czynności, których program nie wykona za użytkownika, a przycisk „Uruchom program z tym configiem” otwiera okno główne.
- **Wskaż istniejący config.toml**, np. przeniesiony z innego komputera razem z katalogiem danych. Wskazanie działa na bieżące uruchomienie; żeby program otwierał ten config przy każdym starcie, ustaw na niego zmienną `ELICZYDLO_CONFIG` (Ustawienia systemu, „Edytuj zmienne środowiskowe dla konta”).

To samo z wiersza poleceń:

```powershell
& "$env:LOCALAPPDATA\Programs\eLiczydło\eliczydlo.exe" podmiot zaloz --katalog "$env:LOCALAPPDATA\eLiczydło" `
    --nip <NIP> --nazwa "<nazwa>" --forma jdg --data-rozpoczecia RRRR-MM-DD
```

Katalog nowego podmiotu musi być pusty. Wyjątkiem jest sam log okna (`dane\logi`) po starcie bez configu.

## Odinstalowanie

Odinstalowanie (Ustawienia, Aplikacje) usuwa katalog programu, skróty i wpis na liście aplikacji. Zostają `config.toml`, baza i inne dane w `%LOCALAPPDATA%\eLiczydło` oraz zmienna `ELICZYDLO_CONFIG`, więc ponowna instalacja zastaje działającą księgę. Kto chce usunąć dane i zmienną, robi to ręcznie, najlepiej po zrobieniu kopii (`eliczydlo backup zrzut`).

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
