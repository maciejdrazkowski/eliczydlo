"""Stałe przepisowe widziane z perspektywy roku 2026.

OD TO JEST WIDOK, NIE ŹRÓDŁO. Kwoty i ich daty obowiązywania
mieszkają w `podatki/rejestr_regul.py`; ten moduł tylko odpytuje rejestr
na dzień w środku 2026 r. i wystawia wynik pod nazwami, których używa
reszta programu.

Powód zmiany jest konkretny: minimalna składka zdrowotna obowiązuje przez
ROK SKŁADKOWY (1 lutego – 31 stycznia), a nie kalendarzowy. Plik na rok
kalendarzowy albo trzymałby tę samą kwotę w dwóch miejscach — i rozjechał
się przy pierwszej poprawce — albo liczyłby styczeń kwotą nowego roku,
czyli źle. Wyliczenia, którym data robi różnicę (składka miesięczna),
pytają rejestr WPROST o konkretny dzień; te stałe zostają dla miejsc,
gdzie rok wystarcza.

Wszystkie kwoty jako `Decimal` — zero `float` w module domenowym.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.podatki import rejestr_regul

#: Dzień, na który odczytywany jest rejestr. Środek roku, nie 1 stycznia:
#: styczeń 2026 należy jeszcze do POPRZEDNIEGO roku składkowego i miałby
#: inną minimalną składkę. Dla tego programu jest to bez znaczenia
#: (pierwszy rok działalności zaczyna się w lipcu), ale wpisanie tu 1 stycznia byłoby cichą
#: pułapką na następnego czytelnika.
_DZIEN_ODCZYTU: date = date(2026, 7, 1)

#: Podatek liniowy PIT-36L — 19% od dochodu.
#: Źródło: art. 30c ustawy o PIT (stawka niezmieniona od lat).
PIT_LINIOWY_STAWKA: Decimal = rejestr_regul.wartosc(
    rejestr_regul.PIT_LINIOWY_STAWKA, _DZIEN_ODCZYTU
)

#: Składka zdrowotna dla podatku liniowego — 4,9% dochodu, nie mniej niż
#: SKLADKA_ZDROWOTNA_MINIMUM.
#: Źródło: art. 81 ust. 2 ustawy o świadczeniach opieki zdrowotnej
#: finansowanych ze środków publicznych.
SKLADKA_ZDROWOTNA_STAWKA: Decimal = rejestr_regul.wartosc(
    rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA, _DZIEN_ODCZYTU
)

#: Minimalna miesięczna składka zdrowotna dla podatku liniowego i skali —
#: 9% podstawy wymiaru = 9% ze 100% minimalnego wynagrodzenia (4 806,00 zł
#: od 01.01.2026). Obowiązuje przez CAŁY rok składkowy 01.02.2026-31.01.2027
#: (dla samego stycznia 2026 — ostatniego miesiąca poprzedniego roku
#: składkowego — obowiązywała jeszcze stara podstawa 75% i kwota 314,96 zł,
#: ale to poza zakresem tego programu: działalność rozpoczęta w lipcu 2026).
#:
# ŹRÓDŁO ZWERYFIKOWANE (nie zgadywane — 
#: wymagał potwierdzenia u źródła, nie w serwisie branżowym):
#: ZUS, komunikat "Informacja w sprawie podstawy wymiaru składki oraz
#: kwoty składki na ubezpieczenie zdrowotne w 2026 r.",
#: https://www.zus.pl/-/informacja-w-sprawie-podstawy-wymiaru-sk%C5%82adki-oraz-kwoty-sk%C5%82adki-na-ubezpieczenie-zdrowotne-w-2026-r.
#: Cytat ze strony: "osób, które prowadzą pozarolniczą
#: działalność albo korzystają z ulgi na start i osiągają przychody z
#: działalności gospodarczej oraz stosują opodatkowanie w formie skali,
#: podatku liniowego, [...]: [...] Miesięczna podstawa wymiaru składki w
#: całym roku składkowym (1 lutego 2026 r. - 31 stycznia 2027 r.) nie może
#: być niższa od kwoty 100% minimalnego wynagrodzenia obowiązującego w
#: pierwszym dniu roku składkowego – 4.806,00 zł. Składka nie może być
#: niższa od kwoty: [...] 432,54 zł (za miesiące od lutego 2026 r. do
#: stycznia 2027 r.; tj. 9% podstawy wymiaru składki – 4.806,00 zł)."
#: Sprawdzone (pobrane bezpośrednio ze strony zus.pl).
SKLADKA_ZDROWOTNA_MINIMUM: Decimal = rejestr_regul.wartosc(
    rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, _DZIEN_ODCZYTU
)

#: Podstawa minimalnej składki zdrowotnej — 100% minimalnego wynagrodzenia
#: obowiązującego 01.01.2026.
PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ: Decimal = rejestr_regul.wartosc(
    rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, _DZIEN_ODCZYTU
)

#: UWAGA — pułapka: minimalna składka (432,54 zł) NIE jest liczona stawką
#: 4,9% (ta stosuje się do faktycznego dochodu POWYŻEJ minimum). Sam próg
#: minimalny wynika z ogólnej stawki zdrowotnej 9% zastosowanej do
#: PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ — tak liczy to ZUS w cytowanym
#: komunikacie ("Składka [...] wynosi 432,54 zł (tj. 9% podstawy wymiaru
#: składki)"). Stała tylko do testu spójności z tą stałą, NIE do liczenia
#: składki miesięcznej (do tego służy wyłącznie SKLADKA_ZDROWOTNA_MINIMUM
#: jako gotowa dolna granica w podatki/obliczenia.py). Rozliczenie ROCZNE
#: składki używa tej samej stawki do minimalnej składki rocznej — czyta ją
#: z rejestru, nie stąd.
_STAWKA_OGOLNA_UZYTA_DO_WYLICZENIA_MINIMUM: Decimal = rejestr_regul.wartosc(
    rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA, _DZIEN_ODCZYTU
)

#: Roczny limit odliczenia zapłaconej składki zdrowotnej od podstawy
#: zaliczki na PIT-36L (liniowy) w 2026 r.
#: Źródło: obwieszczenie Ministra Finansów o kwocie składki zdrowotnej
#: odliczanej od dochodu na dany rok (Monitor Polski); w rejestrze reguł
#: leży dokładny akt z pozycją (sprawdzone u źródła).
SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY: Decimal = rejestr_regul.wartosc(
    rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, _DZIEN_ODCZYTU
)

#: Składki społeczne opłacane z działalności gospodarczej. Zero, bo program
#: liczy tylko zbieg tytułów: przedsiębiorca ma umowę o pracę z
#: wynagrodzeniem co najmniej minimalnym, ubezpieczenia społeczne opłaca z
#: niej, a z działalności WYŁĄCZNIE składkę zdrowotną (ZUS ZZA, kod 05 10).
#: Zaliczka i DRA sprawdzają ten kod w okresie ubezpieczenia właściciela
#: (`podatki.ubezpieczenie.wymagaj_zbiegu_tytulow`) i przy innym odmawiają.
SKLADKI_SPOLECZNE_Z_DZIALALNOSCI: Decimal = Decimal("0.00")

#: Roczny limit zwolnienia podmiotowego z VAT (art. 113 ust. 1 ustawy o VAT)
#: — sprzedaż bez podatku w poprzednim ani bieżącym roku podatkowym nie
#: wyższa niż ta kwota. W roku rozpoczęcia działalności limit przyjmuje się
#: w proporcji do okresu prowadzenia działalności (art. 113 ust. 9).
#: ŹRÓDŁO: art. 113 ust. 1 ustawy o VAT w brzmieniu nadanym ustawą z
#: 24.06.2025 r. (Dz.U. 2025 poz. 896, w życie od 1.01.2026), tekst
#: jednolity Dz.U. 2026 poz. 1263 — 240 000 zł (do 31.12.2025 było to
#: 200 000 zł); dokładny akt i okna obowiązywania leżą w rejestrze reguł.
#: Reguła ma zakres INFORMACYJNY, więc nie zmienia stempla miesięcznego
#: zamknięcia, a grudniowa karta gotowości roku pyta o brak na rok
#: następny (`stawki.braki_roku`).
LIMIT_ZWOLNIENIA_VAT_ART113: Decimal = rejestr_regul.wartosc(
    rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113, _DZIEN_ODCZYTU
)
