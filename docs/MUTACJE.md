# Mutacje testów

Mutacja sprawdza, czy test wykrywa błąd w kodzie. Robi się ją na osobnej gałęzi: jedna zmiana w kodzie i lista testów, które mają ją wykryć. Biegnie ją workflow `.github/workflows/mutacje.yml`. Gałęzi mutacji nie scala się do `main`.

## Twarde reguły

- Mutację wycina się tylko z gałęzi, która zawiera `.github/workflows/mutacje.yml`, czyli po rebase na `main` ze scaloną tą zmianą. GitHub bierze workflow z pushowanego commita. Gałąź bez tego pliku nie dostaje żadnego biegu, więc brak wiersza w `gh run list` oznacza brak wyniku, nie sukces. Przed pushem sprawdź: `git ls-files .github/workflows/mutacje.yml` ma wypisać ścieżkę.
- Mutacja to jeden commit, a commit zmienia tylko `src/eliczydlo/` i, jeśli trzeba, `MUTACJA.txt`. Zmiana testów (`src/tests/`), `src/pyproject.toml`, workflow albo czegokolwiek innego w tym commicie daje błąd konfiguracji. Commit bez zmiany w `src/eliczydlo/` też. Bieg odniesienia działa na rodzicu tego commita (bez mutacji), więc mutacja rozbita na dwa commity daje zły wynik odniesienia.
- Prefiks `mut-` jest zarezerwowany wyłącznie dla gałęzi mutacji i pisze się małymi literami. Pełny `tests.yml` na takiej gałęzi nie biegnie: jego joby są pominięte, a job `mutacje` wskazuje `mutacje.yml`. Z wielkimi literami (`Mut-…`) push nie uruchamia żadnego biegu, bo `mutacje.yml` na taką nazwę nie reaguje. Czerwony job `mutacje` pokazuje dopiero ręczne uruchomienie `tests.yml` na tej gałęzi.

## Jak zrobić mutację

1. Utwórz gałąź z gałęzi roboczej: `git switch -c mut-<gałąź>-<n>`. `<gałąź>` to nazwa gałęzi roboczej, `<n>` to numer mutacji na niej, od 1.
2. Zmień jedną rzecz w kodzie, na przykład odwróć warunek w małej funkcji.
3. W korzeniu repozytorium utwórz `MUTACJA.txt`: jeden identyfikator testu w wierszu, w postaci `ścieżka::nazwa`. Ścieżki są względem `src/`. Parametryzowany test podajesz z nawiasami przypadku, tak jak pokazuje `pytest --collect-only -q`. Zrób jeden commit: kod w `src/eliczydlo/` i `MUTACJA.txt`.

   ```text
   # odwrócony warunek w czy_lokalna_ostatnia
   tests/test_aktualizacje.py::test_rownie_wysokie_wydanie_nie_jest_nowa
   ```

   Zasady pliku:
   - Każdy wpis to dokładnie jeden test. Sama ścieżka pliku nie wystarcza: bieg zbiera testy przed uruchomieniem i liczba zebranych musi równać się liczbie wpisów.
   - Komentarz to wiersz zaczynający się od `#` (po spacjach). Komentarz za identyfikatorem nie działa: pytest odrzuci taki wpis.
   - Pusty plik, plik ze samymi komentarzami, powtórzony identyfikator i nieistniejący plik testu to błąd konfiguracji.
4. Wypchnij gałąź: `git push -u origin mut-<gałąź>-<n>`. Bieg „Mutacje” rusza sam.
5. Sprawdzaj stan co 3 minuty, nie częściej. Polecenia `gh` uruchamiaj w katalogu repozytorium, bo `gh` odczytuje je z gita:

   ```bash
   gh run list --workflow mutacje.yml --branch mut-<gałąź>-<n> --limit 1
   gh run view <id> --json status,conclusion
   gh run view <id> --log-failed
   ```

6. Odczytaj wynik. Bieg ma kroki, każdy z własnym wynikiem:
   - „Lista testów z MUTACJA.txt”: czerwony oznacza błąd konfiguracji listy (brak pliku, pusty plik, wpis bez `::`, nieistniejący plik, powtórzony identyfikator). Ten sam krok odrzuca commit, który zmienia pliki poza `src/eliczydlo/` i `MUTACJA.txt`, albo taki, który nie zmienia kodu w `src/eliczydlo/`.
   - „Bieg odniesienia (rodzic commita, bez mutacji)”: testy z listy muszą przejść na kodzie bez mutacji.
     - czerwony z BŁĄD ODNIESIENIA: testy padają przed mutacją. Wynik nie mówi nic o mutacji. Popraw test albo kod gałęzi roboczej.
     - czerwony z BŁĄD KONFIGURACJI: lista nie jest poprawna, szczegóły są w komunikacie kroku. Odznaczony przez `addopts` albo pominięty test wychodzi właśnie tutaj, bo odniesienie biegnie pierwsze.
   - „Testy mutacji (commit z mutacją)”, uruchamia się tylko po zielonym odniesieniu:
     - czerwony z MUTACJA WYKRYTA: co najmniej jeden test z listy padł po mutacji. Mutacja zaliczona.
     - czerwony z MUTACJA ZBYT GRUBA: po mutacji nie zbiera się import albo składnia. Test nie sprawdził zmiany, więc mutacja jest za gruba. Zrób mniejszą.
     - zielony z MUTACJA PRZEŻYŁA: wszystkie testy z listy przeszły po mutacji. Test nie wykrywa tej zmiany. Popraw test na gałęzi roboczej i zrób kolejną mutację z nowym numerem.
     - czerwony z BŁĄD KONFIGURACJI: pytest nie uruchomił testu z listy. Test jest odznaczony znacznikiem z `addopts` (`ksef_test`, `rclone_test`, `siec_test`), pominięty (`skip`, `importorskip`, znacznik `windows` poza Windows) albo liczba uruchomionych testów różni się od liczby wpisów. Odznaczony albo pominięty test nie dowodzi niczego.
7. Usuń gałąź po sprawdzeniu: `git push origin --delete mut-<gałąź>-<n>`, a lokalnie `git branch -D mut-<gałąź>-<n>`.

## Czego ten bieg nie sprawdza

- Biegną wyłącznie testy z `MUTACJA.txt`: bez `mypy` i bez pełnego zestawu z `tests.yml`.
- Testy okna biegną na PySide6 w trybie `offscreen`. Nie wpisuj ich osobno.
- Testy oznaczone `windows` nie biegną na Linuksie i dają błąd konfiguracji. Mutacji kodu działającego tylko na Windows tym biegiem nie sprawdzisz.
- Limit biegu to 15 minut.
