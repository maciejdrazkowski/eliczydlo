"""Stałe przepisowe widziane z perspektywy roku 2027.

OD TO JEST WIDOK, NIE ŹRÓDŁO. Kwoty i ich daty obowiązywania
mieszkają w `podatki/rejestr_regul.py`; ten moduł tylko odpytuje rejestr
na dzień w środku 2027 r. i wystawia wynik pod nazwami, których używa
reszta programu. Układ ten sam co w `stawki_2026.py` — jeden wzorzec dla
wszystkich lat.

Dzień odczytu to środek roku, nie 1 stycznia: styczeń 2027 należy jeszcze
do poprzedniego roku składkowego (01.02.2026 – 31.01.2027) i miałby inną
minimalną składkę. Wyliczenia, którym data robi różnicę (składka
miesięczna), pytają rejestr WPROST o konkretny dzień (`deklaracja
._skladka_za_miesiac_ze_stawka`, `uslugi.zus`); te stałe zostają dla
miejsc, gdzie rok wystarcza.

Co jest ogłoszone na 2027 r.:

* minimalne wynagrodzenie 4 950,00 zł od 01.01.2027 — § 1 rozporządzenia
  Rady Ministrów o minimalnym wynagrodzeniu w 2027 r. (Dz.U. 2026 poz.
  1213), stąd minimalna składka zdrowotna 9% × 4 950,00 = 445,50 zł
  na rok składkowy 01.02.2027 – 31.01.2028 (art. 79a ust. 1 pkt 1 i art. 81
  ust. 2 ustawy o świadczeniach opieki zdrowotnej finansowanych ze środków
  publicznych, t.j. Dz.U. 2025 poz. 1461); komunikat ZUS z gotową kwotą na
  2027 r. nie był ogłoszony, a kwota wynika wprost z ustawy i
  rozporządzenia;
* limit odliczenia składki zdrowotnej 15 100 zł — obwieszczenie Ministra
  Finansów i Gospodarki (M.P. 2026 poz. 1163), na podstawie
  art. 30c ust. 2c ustawy o PIT;
* limit zwolnienia podmiotowego z VAT 240 000 zł — art. 113 ust. 1 ustawy
  o VAT (t.j. Dz.U. 2026 poz. 1263), kwota niezmieniona wobec 2026 r.;
* stawki ustawowe bezterminowe (19%, 4,9%, 9%) — t.j. Dz.U. 2026 poz. 592
  (ustawa o PIT) i Dz.U. 2025 poz. 1461 (ustawa o świadczeniach opieki
  zdrowotnej), bez zmian na 2027 r.

Gdyby którejś z tych reguł w rejestrze zabrakło, import tego modułu
odmówi przez `stawki.BrakStawekDlaRokuError` z nazwą brakującej reguły i
jej źródłem — pole nie dostaje wartości z innego roku.

Wszystkie kwoty jako `Decimal` — zero `float` w module domenowym.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.podatki import rejestr_regul

#: Dzień, na który odczytywany jest rejestr. Środek roku, nie 1 stycznia:
#: styczeń 2027 należy jeszcze do POPRZEDNIEGO roku składkowego i ma
#: minimalną składkę 432,54 zł, nie 445,50 zł.
_DZIEN_ODCZYTU: date = date(2027, 7, 1)

#: Podatek liniowy PIT-36L — 19% od dochodu.
#: Źródło: art. 30c ust. 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592), stawka
#: niezmieniona od wprowadzenia podatku liniowego (sprawdzone u źródła,
#: patrz rejestr reguł).
PIT_LINIOWY_STAWKA: Decimal = rejestr_regul.wartosc(
    rejestr_regul.PIT_LINIOWY_STAWKA, _DZIEN_ODCZYTU
)

#: Składka zdrowotna dla podatku liniowego — 4,9% podstawy wymiaru, nie
#: mniej niż SKLADKA_ZDROWOTNA_MINIMUM.
#: Źródło: art. 79a ust. 1 ustawy o świadczeniach opieki zdrowotnej
#: finansowanych ze środków publicznych (t.j. Dz.U. 2025 poz. 1461);
#: sprawdzone u źródła (patrz rejestr reguł).
SKLADKA_ZDROWOTNA_STAWKA: Decimal = rejestr_regul.wartosc(
    rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA, _DZIEN_ODCZYTU
)

#: Minimalna miesięczna składka zdrowotna dla podatku liniowego i skali —
#: 9% podstawy wymiaru = 9% ze 100% minimalnego wynagrodzenia (4 950,00 zł
#: od 01.01.2027). Obowiązuje przez CAŁY rok składkowy 01.02.2027-31.01.2028
#: (za styczeń 2027 — ostatni miesiąc poprzedniego roku składkowego —
#: obowiązuje jeszcze 432,54 zł, ale to leży w rejestrze, nie w tej stałej).
#:
#: ŹRÓDŁO: § 1 rozporządzenia Rady Ministrów w sprawie
#: wysokości minimalnego wynagrodzenia za pracę oraz wysokości minimalnej
#: stawki godzinowej w 2027 r. (Dz.U. 2026 poz. 1213) w połączeniu z art. 79a
#: ust. 1 pkt 1 ustawy o świadczeniach opieki zdrowotnej finansowanych ze
#: środków publicznych (t.j. Dz.U. 2025 poz. 1461): 9% × 4 950,00 zł =
#: 445,50 zł. Komunikat ZUS „Informacja w sprawie podstawy wymiaru składki
#: oraz kwoty składki na ubezpieczenie zdrowotne w 2027 r." nie był
#: ogłoszony (odczyt strony zus.pl: 404); kwota nie zależy
#: od komunikatu, tylko od rozporządzenia i ustawy.
SKLADKA_ZDROWOTNA_MINIMUM: Decimal = rejestr_regul.wartosc(
    rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, _DZIEN_ODCZYTU
)

#: Podstawa minimalnej składki zdrowotnej — 100% minimalnego wynagrodzenia
#: obowiązującego w pierwszym dniu roku składkowego 2027/2028, czyli
#: 01.02.2027: 4 950,00 zł (Dz.U. 2026 poz. 1213 § 1).
PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ: Decimal = rejestr_regul.wartosc(
    rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, _DZIEN_ODCZYTU
)

#: UWAGA — pułapka: minimalna składka (445,50 zł) NIE jest liczona stawką
#: 4,9% (ta stosuje się do faktycznego dochodu POWYŻEJ minimum). Sam próg
#: minimalny wynika z ogólnej stawki zdrowotnej 9% zastosowanej do
#: PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ (art. 79a ust. 1: „nie mniej niż
#: kwota odpowiadająca 9% minimalnego wynagrodzenia"). Stała tylko do testu
#: spójności z tą stałą, NIE do liczenia składki miesięcznej (do tego służy
#: wyłącznie SKLADKA_ZDROWOTNA_MINIMUM jako gotowa dolna granica w
#: podatki/obliczenia.py). Rozliczenie ROCZNE składki używa tej samej
#: stawki do minimalnej składki rocznej — czyta ją z rejestru, nie stąd.
_STAWKA_OGOLNA_UZYTA_DO_WYLICZENIA_MINIMUM: Decimal = rejestr_regul.wartosc(
    rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA, _DZIEN_ODCZYTU
)

#: Roczny limit odliczenia zapłaconej składki zdrowotnej od podstawy
#: zaliczki na PIT-36L (liniowy) w 2027 r. — 15 100,00 zł.
#: Źródło: obwieszczenie Ministra Finansów i Gospodarki w
#: sprawie wysokości kwoty składki na ubezpieczenie zdrowotne zaliczanej do
#: kosztów uzyskania przychodów lub odliczanej od dochodu, w roku 2027
#: (M.P. 2026 poz. 1163), wydane na podstawie art. 30c ust. 2c ustawy o PIT
#: (t.j. Dz.U. 2026 poz. 592). Kwota ogłaszana co roku osobnym
#: obwieszczeniem do końca roku poprzedzającego. Sprawdzone u źródła
#: (patrz rejestr reguł).
SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY: Decimal = rejestr_regul.wartosc(
    rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, _DZIEN_ODCZYTU
)

#: Składki społeczne opłacane z działalności gospodarczej. Zero, bo program
#: liczy tylko zbieg tytułów: przedsiębiorca ma umowę o pracę z
#: wynagrodzeniem co najmniej minimalnym, ubezpieczenia społeczne opłaca z
#: niej, a z działalności WYŁĄCZNIE składkę zdrowotną (ZUS ZZA, kod 05 10).
#: Zaliczka i DRA sprawdzają ten kod w okresie ubezpieczenia właściciela
#: (`podatki.ubezpieczenie.wymagaj_zbiegu_tytulow`) i przy innym odmawiają.
#: To decyzja programu, nie kwota z przepisu — bez zmian na 2027 r.
SKLADKI_SPOLECZNE_Z_DZIALALNOSCI: Decimal = Decimal("0.00")
#: Roczny limit zwolnienia podmiotowego z VAT (art. 113 ust. 1 ustawy o VAT)
#: — sprzedaż bez podatku w poprzednim ani bieżącym roku podatkowym nie
#: wyższa niż ta kwota. W roku rozpoczęcia działalności limit przyjmuje się
#: w proporcji do okresu prowadzenia działalności (art. 113 ust. 9).
#: ŹRÓDŁO: art. 113 ust. 1 ustawy o VAT (tekst jednolity Dz.U. 2026
#: poz. 1263) — 240 000 zł, ta sama kwota co w 2026 r.; zmiany na 2027 r.
#: nie ogłoszono, a reguła rejestru domyka rok datą 31.12.2027, żeby
#: grudniowa karta gotowości roku zapytała o 2028. Czyta ją licznik
#: pozycji skrzynki (`uslugi.zwolnienie_vat`), nic poza tym.
LIMIT_ZWOLNIENIA_VAT_ART113: Decimal = rejestr_regul.wartosc(
    rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113, _DZIEN_ODCZYTU
)
