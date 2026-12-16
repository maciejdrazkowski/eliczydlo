# Księgi handlowe (`ksiegi`)

Moduł ksiąg spółki z o.o.: plan kont, dziennik i dekretacja, rozrachunki, amortyzacja, bilans
otwarcia, obroty i salda, polityka rachunkowości, zamknięcie okresu i sprawozdanie finansowe.
Jednoosobowa działalność prowadzi KPiR i tego modułu nie używa.

## Co tu jest

- `polityka.py`: polityka rachunkowości jako wersjonowany wiersz z datą obowiązywania. `ustal`
  wymaga uchwały i zapisuje nową wersję, a poprzednią domyka dniem poprzedzającym (nie nadpisuje
  jej). `obowiazujaca` odmawia, gdy na dany dzień nie ma polityki, bo program nie wybiera wariantu
  sprawozdania ani uproszczeń za jednostkę. Zmiana wchodzi od pierwszego dnia roku obrotowego
  (UoR art. 8 ust. 2). Amortyzacja bilansowa spółki kapitałowej może być tylko własna (UoR art. 32
  ust. 8 pkt 2).
- `zamkniecie.py`: zamknięcie okresu z pieczęcią, która zapisuje politykę, na którą liczono wynik.
- `sprawozdanie.py`: bilans i RZiS; wariant RZiS i załącznik biorą się z polityki, nie z argumentu.

## Kto wywołuje politykę

- Okno (`gui/screens/ksiegi_polityka.py`) i strona (`web/trasy/ksiegi_polityka.py`) wołają
  `klienci/polecenia.py` (`pobierz_polityke_rachunkowosci`, `ustal_polityke_rachunkowosci`), które
  przechodzą przez `uslugi/ksiegi.py`.
- Wiersz poleceń `ksiegi polityka ustal` i `ksiegi polityka pokaz` wywołuje `uslugi/ksiegi.py`
  wprost. Wszystkie trzy drogi zapisują ten sam wiersz i pokazują tę samą odmowę.
