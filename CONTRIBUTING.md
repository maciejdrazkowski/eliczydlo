# Jak pomóc

Program jest napisany w Pythonie (okno w PySide6, strona w FastAPI i HTMX) i ma licencję MIT. Ten plik mówi, jak uruchomić program i testy oraz jak przygotować zmianę. Zasady pracy nad kodem, których pilnują testy, są w [`AGENTS.md`](AGENTS.md). Ten plik ich nie powtarza, więc przeczytaj je w całości przed pierwszą zmianą.

## Zanim zaczniesz

- Błąd w programie albo brakująca funkcja: zgłoszenie na GitHubie z formularza „Błąd w programie” albo „Propozycja zmiany”. Zgłoszenia są publiczne, więc podawaj w nich wyłącznie dane zmyślone.
- Luka w zabezpieczeniach: tylko prywatnie, jak opisuje [`SECURITY.md`](SECURITY.md).
- Pytanie o własne podatki: do Krajowej Informacji Skarbowej albo do księgowego. Program nie udziela porad podatkowych.

Większa zmiana zaczyna się od zgłoszenia z opisem tego, co ma zmienić dla użytkownika. Dzięki temu dwie osoby nie robią tej samej rzeczy, a decyzje o zakresie są zapisane przy zmianie.

## Uruchomienie programu

Wymagany jest Python 3.14. Pełny opis instalacji ze źródeł, konfiguracji i uruchomienia jest w [`docs/URUCHOMIENIE.md`](docs/URUCHOMIENIE.md). Najkrótsza droga z katalogu `src`:

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-web.lock
pip install --no-deps -e .
pip install -e ".[dev]"              # pytest, mypy, hypothesis
pip install -e ".[mcp]"              # serwer MCP i jego testy
```

Okno na Windows wymaga dodatkowo `pip install -r requirements-gui.lock` i ponownie `pip install --no-deps -e .`. Listę grup poleceń pokazuje `python -m eliczydlo --help`, a opis każdej grupy `python -m eliczydlo <grupa> --help`.

Przykładowy `config.toml` w korzeniu repozytorium zawiera dane fikcyjne. Plik wskazuje się opcją `--config` albo zmienną środowiskową `ELICZYDLO_CONFIG`. Certyfikaty, hasła i tokeny nie wpisuje się do `config.toml`: leżą w katalogu z sekcji `[sekrety]` poza repozytorium (`docs/URUCHOMIENIE.md`, „Konfiguracja”). Do własnych eksperymentów używaj bazy w katalogu tymczasowym, nie prawdziwej księgi.

## Testy

Pełny zestaw biegnie w GitHub Actions (`.github/workflows/tests.yml`): przy pushu na `main`, gdy zmieni się plik z listy `paths` tego workflow (kod, testy, `config.toml`, README, AGENTS, CHANGELOG i inne), oraz po ręcznym uruchomieniu (`workflow_dispatch`) na wybranej gałęzi. Zmiana samego `CONTRIBUTING.md` go nie uruchamia. Lokalnie uruchamiaj testy celowane, bo pełny bieg trwa długo i jest jednowątkowy celowo (testy okna przy równoległości przekraczają limity oczekiwania na sygnały):

```bash
cd src
python -m pytest -q -p no:cacheprovider tests/test_architektura.py tests/test_konce_linii.py
python -m pytest -q -p no:cacheprovider tests/test_<plik_zmienionego_modulu>.py
```

- `tests/test_architektura.py` i `tests/test_konce_linii.py` biegną przy każdej zmianie: pilnują reguł twardych z `AGENTS.md` i końców linii.
- Testy okna wymagają PySide6, a na maszynie bez ekranu zmiennej `QT_QPA_PLATFORM=offscreen`. Bez PySide6 pliki testów okna pomijają się same.
- Testy oznaczone `ksef_test`, `rclone_test` i `siec_test` są domyślnie wyłączone, bo wołają prawdziwe usługi. Kiedy je uruchomić, opisuje `src/tests/POMINIETE.md`. Nie kieruj ich na KSeF w środowisku `prod`.
- Co musi spełniać test i wzorzec z `tests/golden/`, określa `AGENTS.md` („Testy i kontrola jakości”).
- Typy: `python -m mypy eliczydlo/<pakiet>` z katalogu `src`; pakiety `core`, `uslugi`, `klienci`, `worker`, `konta`, `web` i `proxy` są sprawdzane z pełnym zestawem ścisłych flag (`src/pyproject.toml`).

Katalogi `src/tests/golden/` i `src/tests/golden_pole/` zawierają wzorce porównywane bajt w bajt (JPK, PIT, deklaracje) na danych fikcyjnych.

## Struktura

```
src/eliczydlo/   pakiet programu (core, uslugi, klienci, gui, web, worker, moduły domenowe)
src/tests/        testy i wzorce
src/scripts/      narzędzia deweloperskie
docs/             instrukcje instalacji, opis funkcji, uruchomienie, logo i zrzuty ekranu
strona/           strona eliczydlo.pl: jedna statyczna karta, publikowana na GitHub Pages
deploy/           pliki wdrożenia na serwer Linux
src/packaging/    instalator Windows (PyInstaller, Inno Setup) oraz instalator i paczka dla Linuksa
config.toml       przykładowa konfiguracja
```

Opisy poszczególnych modułów są w plikach `README.md` w katalogach pakietu.

Strona eliczydlo.pl leży w `strona/` i nie ma własnych zrzutów: workflow `strona.yml` przy publikacji dokłada `docs/zrzuty/` jako `zrzuty/`, a `.github/sprawdz_strone.py` sprawdza ją przed publikacją (podgląd lokalny: skopiuj `strona/` i `docs/zrzuty/` jako `zrzuty/` do jednego katalogu i uruchom w nim `python3 -m http.server`).

Zrzuty w `docs/zrzuty/` odtwarzają skrypty, które same zakładają fikcyjną firmę w katalogu tymczasowym: `src/scripts/zrzuty_strony.py` (strona, bezgłowe Chromium, pliki `strona-*`) oraz `src/scripts/zrzuty_gui.py` i `src/scripts/zrzuty_gui_spolka.py` (okno, wszystkie ekrany do katalogów roboczych, z których wybrane kadry trafiają tu jako `okno-*`), a `src/scripts/zrzuty_gui_zdalne.py` okno z księgą na serwerze (serwerem jest udawane łącze testów, kadry `okno-zdalne-*`). Skrypty okna uruchamia się z `QT_QPA_PLATFORM=offscreen`; poza Windows Qt rysuje wtedy krój zastępczy zamiast Segoe UI.

## Przygotowanie zmiany

- Jeden pull request to jedna zmiana, z testem, który ją udowodni, i z opisem, co zmienia dla użytkownika.
- Przed zgłoszeniem testy celowane i `mypy` na zmienionych modułach przechodzą u Ciebie. Pełny zestaw dla gałęzi w tym repozytorium uruchamia się ręcznie (`workflow_dispatch` w `tests.yml`) i wymaga prawa zapisu do repozytorium.
- Test, który ma wykrywać błąd, sprawdza się mutacją na osobnej gałęzi `mut-*`, zgodnie z `docs/MUTACJE.md`.
- Wiadomości commitów są po polsku, w trybie rozkazującym albo opisowym, z powodem zmiany (`AGENTS.md`, „Konwencje”).
- Repozytorium ma pliki z LF i z CRLF, a git niczego nie konwertuje: trzymaj konwencję pliku i nie normalizuj hurtowo (`src/tests/test_konce_linii.py`).
- Dane w testach i przykładach są wyłącznie fikcyjne: żadnych skanów, baz, certyfikatów, tokenów, NIP, PESEL ani nazwisk prawdziwych osób i firm (reguła 1 w `AGENTS.md`). NIP, REGON, PESEL i IBAN w danych testowych mają poprawną sumę kontrolną tam, gdzie program ją sprawdza.

## Dlaczego nazwy po polsku

Nazwy w kodzie odpowiadają pojęciom z ustaw i formularzy. Funkcja `zbieg_tytulow_w_roku` sprawdza „zbieg tytułów do ubezpieczeń” z ustawy o systemie ubezpieczeń społecznych, `zapisz_remanent_i_eksportuj` dotyczy remanentu z przepisów o podatku dochodowym, a pola `P_1` do `P_4` w `jpk/pkpir.py` to pola `PKPIRInfo` pliku JPK_PKPiR. Dzięki temu kod da się sprawdzić z przepisem leżącym obok, a komunikat odmowy mówi tym samym językiem co urząd.

Nowe nazwy pisz tak samo: weź termin z ustawy, rozporządzenia, objaśnień albo formularza (KPiR, JPK, DRA, pola deklaracji) i używaj go konsekwentnie w kodzie, testach i dokumentacji. Nie tłumacz istniejących nazw na angielski i nie wprowadzaj synonimów. Nazwa angielska jest na miejscu tylko tam, gdzie polska praktyka używa terminu angielskiego, na przykład `backup`.

## Wydania

Wydanie powstaje z tagu `v*`. Każdy z trzech workflow (`instalator-windows.yml`, `instalator-linux.yml`, `serwer.yml`) po zielonym teście dołącza do wydania swój plik albo tylko zakłada wydanie (serwer). Każdy z nich odmawia wydania, gdy commit tagu nie ma udanego biegu `tests.yml`, więc przed tagiem ten bieg musi być zielony. Opis wydania to sekcja wersji w `CHANGELOG.md`, składana przez `src/scripts/notka_wydania.py`. Sekcja „Nieopublikowane” staje się numerem wydania: nagłówek `## X.Y.Z (RRRR-MM-DD)` i wpis w `CHANGELOG.md` muszą być w commicie, który dostaje tag. Sekcja wydania jest krótka, bo trafia do opisu wydania na GitHubie, który ma limit długości. Gdy zmian jest dużo, pełna lista trafia do `docs/ZMIANY-X.Y.Z.md`, a w `CHANGELOG.md` zostaje skrót z bezwzględnym adresem pełnej listy na końcu. Wersja w `src/pyproject.toml` (`version`) musi być równa tagowi; inaczej `src/scripts/notka_wydania.py` odmawia (kod 1) i wydania nie da się złożyć.

Przed tagiem oceń otwarte zgłoszenia czujki, najpierw te z etykietą `nowa-mozliwosc`. Zmianę ważną dla użytkownika dopisz do `src/eliczydlo/moduly/doradca/zmiany.toml`, a nowy sposób do spisu. Dopiero potem przesuń `sprawdzono_do` w tym pliku. Nieocenione zgłoszenie nie pozwala przesunąć tej daty poza dzień jego powstania. Po każdej zmianie pliku uruchom z katalogu `src` polecenie `python scripts/zmiany_doradcy.py --teksty KATALOG_TEKSTOW_AKTOW`. Co pół roku przejrzyj wyroki poleceniem `python scripts/mapa_prawa.py --sporne`, bo ELI wyroków nie ma.
