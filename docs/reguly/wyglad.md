# Wygląd i straż wyglądu

## Obowiązujący wygląd

- Paleta jest zielona. Trzy warstwy tła, kolory i odstępy stoją w `strona/statyczne/zmienne.css`.
- Motyw jest jasny albo ciemny. Domyślnie wybiera go system, a użytkownik może ustawić jasny albo ciemny na stronie Więcej.
- Górny pasek ma znak programu, pięć działów i liczbę spraw czekających na odpowiedź. Na telefonie pięć działów stoi na stałym dolnym pasku.
- Zestawienia i księgi są gęste, wiersz ma 36 px. Listy robocze mają wiersz około 60 px.
- Na ekranie jest najwyżej jedna duża kwota. Jej rozmiar bierze się z tabeli pisma w `zmienne.css`.
- Na ekranie jest najwyżej jeden główny przycisk. Główny przycisk ma klasę `przycisk-glowny` i liczy się także w nagłówku i w formularzu.
- Cień jest tylko jeden: `box-shadow: var(--cien-papieru)`, pod dokumentem. Gradientów nie ma.
- Ikona nie jest ozdobą. Stoi w dolnym pasku, przy szybkich czynnościach i w przyciskach, nigdy przy nazwie działu ani przy kwocie.

## Gdzie co leży

- Wartości kolorów, odstępów i pisma: `strona/statyczne/zmienne.css`. Kolor szesnastkowy, `rgb()` i `rgba()` stoją tylko tutaj.
- Siatka i rama: `strona/statyczne/uklad.css`. Składniki: `strona/statyczne/skladniki.css`.
- Wzornik: `strona/wzornik.py` (`strony()` i `zapisz(katalog)`). Strony wzornika leżą w `strona/szablony/wzornik/`. Wzornik nie ma trasy w programie.
- Straż: `src/tests/strona/test_wyglad.py`. Każda reguła ma próbę, która daje naruszenie.

## Ekran i składniki

Ekran składa się wyłącznie z makr z `src/eliczydlo/strona/szablony/skladniki.html`. Ekran nie ma własnego CSS, własnych klas ani własnego HTML. Brakujący składnik dopisujesz do składników, nie do ekranu.

## Reguły straży

1. Szablon ekranu (rozszerza `baza.html`) nie ma `style=`, `class=` ani własnego znacznika HTML.
2. Każdy import makr z `skladniki.html` kończy się `with context`, bo makra czytają `rama` i wołają `csrf()`.
3. Kolor szesnastkowy, `rgb()` i `rgba()` są tylko w `zmienne.css`.
4. W arkuszach jedynym cieniem jest `box-shadow: var(--cien-papieru)`. `text-shadow`, `drop-shadow` i gradient są zakazane, a każdy inny `box-shadow` też.
5. Ekran ma najwyżej jeden główny przycisk, czyli element z klasą `przycisk-glowny`, `przycisk-nieodwracalny` albo oboma. Liczą się także przyciski w nagłówku i w formularzu. Ekran ma najwyżej jedną `kwota_glowna`.
6. Każdy formularz `warianty` ma zastrzeżenie.
7. `strona/` nie importuje `decimal` ani `sqlite3`.
8. W szablonach nie ma arytmetyki.
9. W szablonach i w `strona/ekrany` nie ma `sum()`, `Decimal(`, działań na kwotach ani porównań formy prawnej, opodatkowania i rodzaju księgi. Decyzje i sumy przychodzą gotowe z usługi. Ta reguła nie ma wyjątków.

Straż nie liczy ikon ani konkretnych kolorów. Pilnuje klas, wzorców w tekście i liczby elementów, więc zmiana palety nie wymaga zmiany testów.

Powód: program księgowy pokazuje wyniki liczone przez silnik. Ekran, który liczy albo porównuje formę firmy, rozjeżdża się z silnikiem i pokazuje wynik dopasowany do jednej firmy.

## Co zrobić po zmianie wyglądu

- Dodajesz stan makra do `wzornik.strony()`, żeby każde makro było widoczne w każdym stanie.
- Każda nowa reguła straży dostaje próbę, która ją łamie, i próbę, która ją przepuszcza.
- Uruchamiasz `test_wyglad.py` w biegu grupy. Nie uruchamiasz testów dla pojedynczego kroku.
- Zrzuty 1280 × 860, 1180 × 820 i 390 × 844 w obu trybach ogląda człowiek przy scaleniu.
