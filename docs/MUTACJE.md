# Mutacje testów

Mutacja sprawdza, czy test wykrywa błąd w kodzie. Robi się ją na osobnej gałęzi z jedną zmianą w kodzie. Sprawdza ją workflow `.github/workflows/mutacje.yml`. Gałęzi mutacji nie scala się do `main`.

Gałęzie `mut-*` nie uruchamiają `tests.yml`: push na nie go nie rusza, a ręczny bieg kończy się pominiętymi jobami.

## Jak zrobić mutację

1. Utwórz gałąź mutacji z gałęzi roboczej: `git switch -c mut-<gałąź>-<n>`. `<gałąź>` to nazwa gałęzi roboczej, `<n>` to numer mutacji na niej, od 1.
2. Zmień jedną rzecz w kodzie, na przykład odwróć warunek w małej funkcji. Nic więcej. Zrób commit.
3. W korzeniu repozytorium utwórz plik `MUTACJA.txt` z testami, które mają wykryć zmianę. Jeden wpis w linii: ścieżka pliku testu albo identyfikator pytest. Ścieżki są względem `src/`, jak przy `pytest` uruchamianym z `src/`. Linia od `#` jest komentarzem. Zrób commit.

   ```text
   # odwrócony warunek w czy_lokalna_ostatnia
   tests/test_aktualizacje.py::test_rownie_wysokie_wydanie_nie_jest_nowa
   ```

4. Wypchnij gałąź: `git push -u origin mut-<gałąź>-<n>`. Bieg „Mutacje” rusza sam.
5. Sprawdzaj stan co 3 minuty, nie częściej:

   ```bash
   gh run list --repo maciejdrazkowski/eliczydlo --workflow mutacje.yml --branch mut-<gałąź>-<n> --limit 1
   gh run view <id> --repo maciejdrazkowski/eliczydlo --json status,conclusion
   gh run view <id> --repo maciejdrazkowski/eliczydlo --log-failed
   ```

6. Odczytaj wynik:
   - czerwony krok „Testy mutacji” z komunikatem „MUTACJA WYKRYTA”: test wykrywa zmianę. Mutacja zaliczona.
   - zielony bieg z komunikatem „MUTACJA PRZEŻYŁA”: żaden test z listy nie wykrył zmiany. Popraw test na gałęzi roboczej, nie na mutacji, i zrób kolejną mutację z nowym numerem.
   - czerwony krok „Lista testów”: błąd konfiguracji. Brakuje `MUTACJA.txt`, plik jest pusty albo wskazuje nieistniejący plik testu.
   - czerwony krok „Testy mutacji” z komunikatem „BŁĄD KONFIGURACJI”: pytest nie uruchomił testu. Test był pominięty (`skip`, `importorskip`), wyłączony przez `addopts` (`ksef_test`, `rclone_test`, `siec_test`) albo go nie ma w zbiorze. Pominięty test nie dowodzi niczego.
7. Usuń gałąź mutacji po sprawdzeniu: `git push origin --delete mut-<gałąź>-<n>`, a lokalnie `git branch -D mut-<gałąź>-<n>`.

## Czego ten bieg nie sprawdza

- Biegną wyłącznie testy z `MUTACJA.txt`. Bez `mypy` i bez pełnego zestawu, który biegnie w `tests.yml`.
- Testy okna biegną na PySide6 w trybie `offscreen`, tak jak w jobie okna. Nie trzeba nic wpisywać w `MUTACJA.txt`.
- Testy oznaczone `windows` pomijają się na Linuksie i dają błąd konfiguracji. Mutacji kodu działającego tylko na Windows tym biegiem nie sprawdzisz.
- Limit biegu to 15 minut.
