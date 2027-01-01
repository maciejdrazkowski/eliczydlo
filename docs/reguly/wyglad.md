# Wygląd i straż wyglądu

Ekran składa się wyłącznie z makr z `src/eliczydlo/strona/szablony/skladniki.html`. Ekran nie ma własnego CSS, własnych klas ani własnego HTML. Brakujący składnik dopisujesz do składników, nie do ekranu.

## Gdzie co leży

- Wartości kolorów, odstępów i pisma: `strona/statyczne/zmienne.css`. Kolor szesnastkowy stoi tylko tutaj.
- Siatka i rama: `strona/statyczne/uklad.css`. Składniki: `strona/statyczne/skladniki.css`.
- Wzornik: `strona/wzornik.py` (`strony()` i `zapisz(katalog)`). Strony wzornika leżą w `strona/szablony/wzornik/`. Wzornik nie ma trasy w programie.
- Straż: `src/tests/strona/test_wyglad.py`. Każda reguła ma próbę, która daje naruszenie.

## Reguły straży

1. Szablon ekranu (rozszerza `baza.html`) nie ma `style=`, `class=` ani własnego znacznika HTML.
2. Każdy import makr z `skladniki.html` kończy się `with context`, bo makra czytają `rama` i wołają `csrf()`.
3. Kolor szesnastkowy jest tylko w `zmienne.css`.
4. W arkuszach nie ma `box-shadow`, `text-shadow`, `drop-shadow` ani gradientu.
5. Ekran ma najwyżej jeden przycisk główny (`pasek-glowna` albo `przycisk-nieodwracalny`) i jedną `kwota_glowna`.
6. Każdy formularz `warianty` ma zastrzeżenie.
7. `strona/` nie importuje `decimal` ani `sqlite3`.
8. W szablonach nie ma arytmetyki.
9. W szablonach i w `strona/ekrany` nie ma `sum()`, `Decimal(`, działań na kwotach ani porównań formy prawnej, opodatkowania i rodzaju księgi. Decyzje i sumy przychodzą gotowe z usługi. Ta reguła nie ma wyjątków.

Powód: program księgowy pokazuje wyniki liczone przez silnik. Ekran, który liczy albo porównuje formę firmy, rozjeżdża się z silnikiem i pokazuje wynik dopasowany do jednej firmy.

## Co zrobić po zmianie wyglądu

- Dodajesz stan makra do `wzornik.strony()`, żeby każde makro było widoczne w każdym stanie.
- Uruchamiasz `test_wyglad.py` w biegu grupy. Nie uruchamiasz testów dla pojedynczego kroku.
- Zrzuty 1280 × 860, 1180 × 820 i 390 × 844 w obu trybach ogląda człowiek przy scaleniu.
