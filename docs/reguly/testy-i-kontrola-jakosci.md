# Testy i kontrola jakości

- Jak uruchomić program i testy, opisuje `CONTRIBUTING.md`.
- Testów ani `mypy` nie uruchamiasz na współdzielonym serwerze. Paczkę zmian sprawdza w GitHub Actions bieg celowany: `gh workflow run wybrane.yml --ref <gałąź> -f grupa=true`. Pełny `tests.yml` idzie jeden raz, na końcu całej pracy, przed scaleniem do `main`. Powód: porcje 1 do 6 nowego silnika miały 16 pełnych biegów, razem ok. 13 godzin, a większość z nich powtarzała testy starego programu.
- Stan biegu czytasz wyłącznie przez `gh run view <id> --json status,conclusion` co 3 minuty.
- Mutację sprawdza osobna gałąź `mut-*` z jedną zmianą przez `mutacje.yml` (`docs/MUTACJE.md`). Mutację wycinasz tylko z gałęzi, która zawiera `.github/workflows/mutacje.yml` (po rebase na `main` ze scaloną tą zmianą). Pełny zestaw biegnie też przy pushu na `main`.
- Pełny bieg jest jednowątkowy. Padnięty test okna powtórz szeregowo, zanim uznasz go za regres.
- Domyślne `addopts` pomija znaczniki `ksef_test`, `rclone_test`, `siec_test` (patrz `src/tests/POMINIETE.md`). Bez PySide6 pliki testów okna pomijają się same.
- Test reguły sprawdza obserwowalny skutek (wiersz, plik, odmowa), a nie istnienie funkcji. Liczby oczekiwane w testach liczysz ręcznie albo niezależnie od testowanej funkcji.
- Typy: CI biegnie `mypy` po całym pakiecie (`[tool.mypy]` w `src/pyproject.toml`, job `mypy`), a lokalnie wystarczą zmienione moduły. `core.*` i `uslugi.*` są pod `strict`, reszta pilnuje wzrostu długu.
- Zmiana kodu przechodzi, gdy testy i golden z pola są zielone. Nie wyłączaj testów i ostrzeżeń, żeby przeszły.

## 1. Wzór kroku nowego modułu

Krok nowego modułu dodaje moduł, jego przykłady i porównanie z dotychczasowym silnikiem. Niczego nie usuwa: stary kod i stare testy znikają w osobnym kroku usunięcia (rozdział 2).

### Kolejność pracy nad regułą

1. Planista modułu pisze `dane.py`, `opis.toml` i kody odmów.
2. Autor A pisze przykłady bez bloku `[sprawdzenie]`.
3. Czytelnik starych testów wypisuje sytuacje z tych testów, których żaden przykład nie pokrywa. Wypisuje je bez kwot, a autor A uzupełnia przykłady.
4. Sprawdzający B pisze blok `[sprawdzenie]` z własnymi jednostkami i rachunkiem.
5. Autor kodu C pisze `reguly.py` i `reguly_<temat>.py` na gotowych przykładach.
6. Porównanie silników sprawdza, czy stary i nowy silnik dają ten sam wynik. Różnicę rozstrzyga przepis.

Zasady:

- Autorzy A i B nie widzą kodu reguł. Autor C nie zmienia `src/przyklady/`.
- O wyniku rozstrzyga przepis, nie żaden silnik. Wyniku nie przepisuje się z żadnego silnika.
- Czerwony przykład rozstrzyga przepis. Po zmianie danych albo wyniku potrzebne jest nowe `[sprawdzenie]`.
- Brak wartości albo odpowiedzi to odmowa z wyjaśnieniem, nigdy zero ani „nie”.
- Formy przykładu (`forma`, `ksiega`, `opodatkowanie`, `vat`) bierze się z `DOPUSZCZALNE` albo `DOPUSZCZALNE_WSPOLNIKA`, zależnie od `Wybor` modułu.

### Skąd bierze się fakt

- Wartość bierze się z brzmienia jednostki w `src/eliczydlo/przepisy/jednostki/<ELI>.toml` (plik zapisuje `akty_eli.py brzmienia`), a nie z pamięci ani z przykładu.
- Akt musi być w `akty.toml`, a `odczytano_z` wskazuje jego `eli_tekstu`. `od` to najstarszy przeczytany tekst.
- Dzień przed `od` daje `przepisy.brak_reguly` z wyboru, a nie `przepisy.brak_wartosci` z faktu.
- Pokrycie porównania liczy tylko przykład w odległości jednego kroku (grosz dla zł) od progu. Potrzebne są przykłady tuż poniżej, równo i tuż powyżej.

### Wzór `opis.toml`

Plik leży w `src/przyklady/<modul>/<regula>/opis.toml` i powstaje przed przykładami. `dzien` przyjmuje jedną z wartości `czytaj_na` z danych przepisów: `dzien_zdarzenia`, `koniec_okresu`, `poczatek_roku_podatkowego`, `koniec_roku_podatkowego`, `poczatek_roku_obrotowego` albo `dzien_bilansowy`.

```toml
pytanie = "Czy przychód z ewidencji za miesiąc przekroczył próg z przepisu?"
dzien = "dzien_zdarzenia"

# Pola z `dane.py`: nazwa pola = znaczenie. Każde pole musi wystąpić w `z`, `[[pominiete]]` albo `brak`.
[pola]
przychod_miesiaca = "przychód z ewidencji za miesiąc, w złotych"

# Kwoty wyniku: klucz = nazwa kroku, który ją podaje.
[kwoty]
zaliczka = "zaliczka do zapłaty za miesiąc"

# Ustalenia: klucz = nazwa kroku.
[ustalenia]
prog_przekroczony = "czy przychód przekroczył próg"

# Kody odmów tej reguły, alfabetycznie. Kod z kropką trzeba zapisać w cudzysłowie.
[odmowy]
"modul.brak_danych" = "brak pola wymaganego do rachunku"

# Opcjonalnie: strona, której przykład nie osiągnie, z powodem.
# [[nieosiagalne]]
# klucz = "zaliczka"
# strona = "rowna"
# powod = "opis, dlaczego strony nie da się osiągnąć"

# Opcjonalnie: wątpliwość odczytu przepisu, która idzie do kart doradcy albo do właściciela.
# [[watpliwosc]]
# pole = "przychod_miesiaca"
# jednostka = "art. 44 ust. 3 pkt 1"
# opis = "dwa dopuszczalne odczyty jednostki"
```

### Zlecenia dla A, B i C

| Rola | Dostaje | Nie dostaje | Oddaje |
|---|---|---|---|
| Planista modułu | akty, wiersze zbioru przepisów | | `dane.py`, `opis.toml`, kody odmów |
| A, autor przykładów | `dane.py`, `opis.toml`, kody odmów, akty, fakty z danych przepisów | `reguly.py`, `reguly_<temat>.py`, stary kod, stare testy | przykłady bez `[sprawdzenie]` |
| Czytelnik starych testów | stare testy i listę przykładów | | sytuacje, których brakuje, bez kwot |
| B, sprawdzający | wydruk `zaslon` i całe akty | repozytorium, notatki z planowania, jednostki wybrane przez A | `[sprawdzenie]` z własnymi jednostkami i rachunkiem |
| C, autor kodu | gotowe przykłady i akty | prawo zmiany `src/przyklady/` | `reguly.py`, `reguly_<temat>.py` |
| Prowadzący | różnice odczytów A i B | | rozstrzygnięcie z jednostką przepisu |

Sesja B dostaje wydruk `zaslon` poza repozytorium. Wydruk nie zawiera `opis`, faktów, podstaw ani wyniku.

Kontrola przykładów z `src/` (polecenia `przyklady.kontrola`):

```
python -m przyklady.kontrola sprawdz [--modul M]
python -m przyklady.kontrola zaslon ID
python -m przyklady.kontrola pokrycie --modul M
```

## 2. Usunięcie starego modułu

Krok usunięcia wykonuje się, gdy żadna firma nie używa starego modułu. Tego warunku polecenie nie sprawdza: stan firm pochodzi z przejścia firm.

Polecenie, z katalogu `src/`:

```
python scripts/los_testow.py usun --modul M
```

Wypisuje pliki modułu gotowe do usunięcia, po jednym w wierszu. Odmawia, gdy:

- moduł nie ma żadnego wiersza w `LOS.tsv`;
- wiersz modułu ma los `DO_DECYZJI` albo stan `CZEKA`;
- wiersz ma następcę, a jego stan nie jest `ZASTAPIONY`;
- plik modułu ma też wiersze innego modułu albo losu `ZOSTAJE`, bo takiego pliku nie da się usunąć w całości.

Odmowa idzie na stderr, z kodem wyjścia 1. Polecenie niczego nie kasuje.

Po usunięciu plików krok:

1. Zmienia `stan` wierszy tych plików na `USUNIETY`, a `commit` na commit usunięcia. Wiersz usuniętego testu zostaje w `LOS.tsv`.
2. Usuwa stary kod, testy i fixtury tego modułu, także ze `src/tests/stare_fikstury.py`.
3. Sprawdza `python scripts/los_testow.py sprawdz --wobec main`, którego wynik ma być zielony.
