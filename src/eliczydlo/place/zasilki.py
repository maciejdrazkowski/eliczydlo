"""Zasiłek chorobowy (313) i wypadkowy (314) wypłacany przez płatnika: wymiar i kwota.

Czyste funkcje na `Decimal`, bez `sqlite3`. Wszystkie odmowy wyrażone są
wyjątkiem `NieprawidloweDaneError`, który wydaje ten moduł; usługa i ekrany mają
przekazać jego komunikat dalej bez zgadywania wartości.

Podstawy przepisów (ustawa z dnia 25 czerwca 1999 r. o świadczeniach
pieniężnych z ubezpieczenia społecznego w razie choroby i macierzyństwa,
jednolity tekst Dz.U. 2026 poz. 854):
- art. 3 pkt 3 i 4: wynagrodzenie to przychód stanowiący podstawę wymiaru
  składek na ubezpieczenie chorobowe, po odliczeniu składek emerytalnej,
  rentowej i chorobowej; dla osób innych niż pracownicy odlicza się 13,71 %;
- art. 11 ust. 1 i 2: miesięczny zasiłek chorobowy wynosi 80 % podstawy,
  a 100 % w wymienionych przypadkach (ciąża, pobranie komórek, wypadek w drodze);
- art. 11 ust. 4 i 5: zasiłek przysługuje za każdy dzień, a miesiąc to 30 dni (31. dzień
  miesiąca nie daje zasiłku);
- art. 36 ust. 1 i 3: podstawa to przeciętne miesięczne wynagrodzenie za 12
  miesięcy kalendarzowych przed miesiącem niezdolności; za jeden dzień
  jedna trzydziesta tej podstawy;
- art. 38 ust. 1: przeciętne wynagrodzenie dzieli się przez liczbę miesięcy,
  w których je osiągnięto;
- art. 45 ust. 1: przy pełnym wymiarze czasu pracy podstawa nie jest niższa
  niż minimalne wynagrodzenie po odliczeniu 13,71 % tego wynagrodzenia;
- art. 61 ust. 1 pkt 1 i 2 lit. a oraz ust. 2: wypłaca płatnik zgłaszający
  do ubezpieczenia chorobowego powyżej 20 ubezpieczonych, według stanu na
  30 listopada poprzedniego roku; przy mniejszej liczbie wypłaca ZUS.

Zasiłek wypadkowy (314) ma 100 % podstawy według ustawy z dnia 30 października 2002 r.
o ubezpieczeniu społecznym z tytułu wypadków przy pracy i chorób zawodowych (t.j. Dz.U. 2025
poz. 1644, art. 9 ust. 1 i 3 pkt 1, s. 10; art. 58 w zakresie dni: ustawa zasiłkowa).

Nieobsługiwane w tym module, więc odmowa z nazwanym powodem: zasiłek opiekuńczy (312)
i macierzyński (311), bo ich okres zależy od danych, których program nie zna (art. 29 ust. 3-6
i art. 33 ust. 1 ustawy zasiłkowej), podstawa z art. 37 i 38 ust. 2-3 (niepełne miesiące,
miesiące bez wynagrodzenia) oraz podstawa z art. 36 ust. 2 (niezdolność przed pełnymi
12 miesiącami).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError

GROSZ = Decimal("0.01")

#: art. 36 ust. 1: 12 miesięcy kalendarzowych poprzedzających miesiąc niezdolności.
MIESIECY_PODSTAWY = 12
#: art. 11 ust. 5 i art. 36 ust. 3: miesiąc zasiłkowy to 30 dni, dzień to 1/30 podstawy.
DNI_W_MIESIACU_ZASILKOWYM = 30
#: art. 11 ust. 1: podstawowa stopa zasiłku chorobowego.
STOPA_ZASILKU_PODSTAWOWA = Decimal("0.80")
#: art. 3 pkt 4 i art. 45 ust. 1: odliczenie 13,71 % od przychodu niepracownika i od minimum.
ODLICZENIE_NA_ZASILEK = Decimal("0.1371")
#: art. 61 ust. 1 pkt 1: płatnik wypłaca zasiłki, gdy zgłasza powyżej 20 ubezpieczonych.
PROG_LICZBY_UBEZPIECZONYCH = 20
#: Stopa zasiłku wypadkowego (314): 100 % podstawy (art. 9 ust. 1 ustawy wypadkowej, t.j.
#: Dz.U. 2025 poz. 1644, s. 10). Podstawa jak przy chorobowym (art. 9 ust. 3 pkt 1 tej ustawy).
STOPA_ZASILKU_WYPADKOWEGO = Decimal("1.00")
#: Wynagrodzenie płatnika (DRA V.02) od zasiłku chorobowego: NIE MA w programie stawki.
#: Art. 3 ust. 2 u.s.u.s. (Dz.U. 2026 poz. 1474, s. 4) daje płatnikowi prawo do wynagrodzenia
#: jako procent kwoty świadczeń, a stopę i tryb rozliczenia ustala rozporządzenie ministra.
#: Takiego rozporządzenia program nie znalazł w ELI (zapytania 10.12.2026), a poradnik ZUS
#: podaje 0,1 % tylko jako przykład (447,20 zł × 0,1 %). Brak źródła = odmowa, nie stała.


def _grosz(kwota: Decimal) -> Decimal:
    return kwota.quantize(GROSZ, rounding=ROUND_HALF_UP)


def wynagrodzenie_do_podstawy(
    podstawa_spoeczna: Decimal,
    emerytalne_ubezpieczonego: Decimal,
    rentowe_ubezpieczonego: Decimal,
    chorobowe_ubezpieczonego: Decimal,
) -> Decimal:
    """Wynagrodzenie w rozumieniu art. 3 pkt 3 ustawy zasiłkowej za jeden miesiąc.

    `podstawa_spoeczna` to przychód po wyłączeniu wynagrodzenia za czas choroby
    (ta podstawa nie zawiera kodu 331), a składki to te, które płatnik potrącił
    z tej podstawy. Odejmujemy je, bo ustawa mówi „po odliczeniu potrąconych
    składek”, a nie o stawce procentowej.
    """
    wynik = podstawa_spoeczna - emerytalne_ubezpieczonego - rentowe_ubezpieczonego - chorobowe_ubezpieczonego
    if wynik < 0:
        raise NieprawidloweDaneError("Składki potrącone z miesiąca są większe niż podstawa składek.")
    return wynik


def podstawa_wymiaru(
    wynagrodzenia: Sequence[Decimal],
    *,
    minimalne_wynagrodzenie: Decimal,
    pelny_wymiar: bool,
) -> Decimal:
    """Podstawa wymiaru zasiłku chorobowego pracownika (art. 36 ust. 1, art. 38 ust. 1, art. 45 ust. 1).

    `wynagrodzenia` to po jednym wpisie za każdy z 12 poprzedzających miesięcy,
    już po `wynagrodzenie_do_podstawy`. Każdy wpis musi być dodatni: miesiąc bez
    wynagrodzenia przy art. 38 ust. 2-3 wymaga uzupełnień, których ten moduł nie robi.
    """
    if len(wynagrodzenia) != MIESIECY_PODSTAWY:
        raise NieprawidloweDaneError(
            f"Podstawa wymaga {MIESIECY_PODSTAWY} pełnych miesięcy wynagrodzenia z zatwierdzonych list, "
            f"a jest {len(wynagrodzenia)}."
        )
    if any(w <= 0 for w in wynagrodzenia):
        raise NieprawidloweDaneError(
            "W którymś z 12 miesięcy nie ma wynagrodzenia. Wymiar z art. 38 ust. 2-3 "
            "nie jest obsługiwany."
        )
    srednia = _grosz(sum(wynagrodzenia, Decimal("0")) / MIESIECY_PODSTAWY)
    if not pelny_wymiar:
        return srednia
    # art. 45 ust. 1: dolna granica przy pełnym wymiarze po odliczeniu 13,71 %.
    dolna = _grosz(minimalne_wynagrodzenie * (Decimal("1") - ODLICZENIE_NA_ZASILEK))
    return max(srednia, dolna)


def liczba_dni_zasilkowych(okres_od: date, okres_do: date) -> int:
    """Dni zasiłkowe okresu zawartego w jednym miesiącu (art. 11 ust. 4 i 5).

    Liczy się każdy dzień niezdolności, także wolny od pracy, ale miesiąc to 30 dni: dzień 31.
    miesiąca nie zwiększa zasiłku, więc wynik jest najwyżej 30.
    """
    if okres_do < okres_od:
        raise NieprawidloweDaneError("Koniec zasiłku jest przed jego początkiem.", kod="place.okres")
    return min((okres_do - okres_od).days + 1, DNI_W_MIESIACU_ZASILKOWYM)


def kwota_zasilku(podstawa: Decimal, dni: int, stopa: Decimal) -> Decimal:
    """Zasiłek za `dni` dni niezdolności przy stopie `stopa` (80 % chorobowy, art. 11 ust. 1;
    100 % wypadkowy, art. 9 ust. 1 ustawy wypadkowej).

    Kwota = podstawa / 30 × dni × stopa. Pełny miesiąc 30-dniowy daje więc `stopa` podstawy
    (art. 11 ust. 5). Zaokrąglenie do grosza dotyczy wyniku końcowego, nie dziennej stawki,
    żeby suma dni nie gubiła groszy.
    """
    if podstawa <= 0:
        raise NieprawidloweDaneError("Podstawa wymiaru musi być dodatnia.")
    if not 1 <= dni <= DNI_W_MIESIACU_ZASILKOWYM:
        raise NieprawidloweDaneError(f"Liczba dni zasiłkowych w miesiącu musi być w przedziale 1-30, jest {dni}.")
    return _grosz(podstawa * dni * stopa / DNI_W_MIESIACU_ZASILKOWYM)


def wynagrodzenie_platnika_od_zasilkow(kwota_zasilkow: Decimal) -> Decimal:
    """DRA V.02: wynagrodzenie płatnika od kwoty zasiłków CHOROBOWYCH (V.01). Bez zasiłków V.02 wynosi 0.

    Z zasiłkiem chorobowym płatnika stawki nie ma: odmowa (art. 3 ust. 2 u.s.u.s., Dz.U. 2026
    poz. 1474, s. 4). Wynagrodzenia nie wolno zgadnąć ani wziąć z przykładu poradnika.
    """
    if kwota_zasilkow < 0:
        raise NieprawidloweDaneError("Kwota zasiłków nie może być ujemna.", kod="place.zasilek")
    if kwota_zasilkow == 0:
        return Decimal("0.00")
    raise NieprawidloweDaneError(
        "Płatnik wypłacił zasiłek chorobowy, a wynagrodzenie płatnika (DRA, pole V.02) nie ma "
        "stawki w programie. Art. 3 ust. 2 u.s.u.s. (Dz.U. 2026 poz. 1474, s. 4) daje płatnikowi "
        "wynagrodzenie jako procent świadczeń i odsyła stopę do rozporządzenia ministra; program "
        "takiego rozporządzenia nie znalazł w ELI, więc DRA nie powstaje. Program nie zgaduje stopy.",
        kod="place.zasilek",
    )


def platnik_wyplaca_zasilki(liczba_ubezpieczonych: int) -> bool:
    """Art. 61 ust. 1 pkt 1 i 2 lit. a oraz ust. 2: czy płatnik wypłaca zasiłek.

    Liczbę ustala usługa z kartoteki (stan na 30 listopada poprzedniego roku albo,
    przy zerze, pierwszy miesiąc zgłoszenia, ust. 2 zdanie drugie). Tu zero nie ma
    znaczenia progowego, więc jest błędem wołającego, a nie wynikiem "ZUS wypłaca".
    Ponad 20 wypłaca płatnik (True), do 20 wypłaca ZUS (False).
    """
    if liczba_ubezpieczonych < 1:
        raise NieprawidloweDaneError(
            "Liczba ubezpieczonych do chorobowego musi być dodatnia: program nie wylicza progu z zera.",
            kod="zasilki.liczba",
        )
    return liczba_ubezpieczonych > PROG_LICZBY_UBEZPIECZONYCH
