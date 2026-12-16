# ksiegi — księgi spółki z o.o.

## Różnica kursowa przy zapłacie zobowiązania (art. 15a CIT)

Faktura zakupu w walucie obcej wchodzi do ksiąg w złotych po kursie NBP z dnia
poprzedzającego wystawienie (`dekret_kurs_waluty`, migracja 0178). Zobowiązanie
zapisane w złotych zdejmuje dekret zapłaty, a różnica między tym, co zapłacono,
a tym, co zapisano, idzie osobnym dekretem:

- zapłacono więcej w złotych: koszt finansowy, konto 755 Wn, bank 130 Ma
  (art. 15a ust. 3 pkt 2 ustawy o CIT);
- zapłata mniejsza od zobowiązania: program jej nie rozlicza (patrz niżej).

Różnicę liczy `uslugi.ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu`, czyli ta
sama droga co zwykłe domknięcie z wyciągu. Warunki, przy których pozycja zostaje
pominięta z komunikatem zamiast zapisu:

- rachunek, z którego przyszła zapłata, nie jest w złotych (waluta z kartoteki
  `rachunek_bankowy`); program nie zna kursu zapłaty w walucie obcej;
- zobowiązanie było już częściowo zapłacone (`rozliczono` różne od zera);
- kwota z wyciągu jest mniejsza od zobowiązania po kursie z dnia powstania.

**Zapłata mniejsza od zobowiązania nie zamyka faktury.** Z samej kwoty nie da się
odróżnić części faktury od przychodu kursowego: gdy złoty się umocni, pełna
zapłata w złotych też jest mniejsza od zobowiązania po dawnym kursie. Program nie
zgaduje, więc pozostawia pozycję człowiekowi. Wybór za właściciela: zamknięcie
faktury mniejszą kwotą uznałoby częściową zapłatę za całość i zdjęło z ksiąg dług,
który może jeszcze istnieć. Przychód kursowy (art. 15a ust. 2 pkt 2 ustawy o CIT)
w ten sposób nie jest ujmowany automatycznie.

## Zamknięcie roku a zobowiązania w walucie obcej

`ksiegi.zamkniecie` odmawia zamknięcia okresu, dopóki zobowiązanie w walucie obcej
jest nieopłacone (kod `ksiegi.zamkniecie_waluta`). Powód: UoR art. 30 ust. 1
każe wycenić je na dzień bilansowy po kursie NBP, a program tej wyceny nie
prowadzi. Zamknięcie przy takim zobowiązaniu zdjęłoby z ksiąg różnicę, której
program nie zna. Zobowiązanie zapłacone przed zamknięciem nie blokuje.

## Rozrachunki i termin płatności

Rozrachunek niesie termin płatności (`rozrachunek.termin`). Program liczy z niego
90 dni dla ulgi na złe długi (art. 18f CIT, opisana w `podatki/README.md`) i
pokazuje rozrachunki po terminie w Skrzynce pracy. Zapłata rozlicza rozrachunek
przez `rozliczenie_rozrachunku`, który wskazuje dowód (pozycję wyciągu albo dekret).
