"""Ekwiwalent pieniężny za niewykorzystany urlop (art. 171 § 1 Kodeksu pracy) i jego współczynnik.

Podstawa: rozporządzenie Ministra Pracy i Polityki Socjalnej z 8.01.1997 r. w sprawie szczegółowych zasad
udzielania urlopu wypoczynkowego, ustalania i wypłacania wynagrodzenia za czas urlopu oraz ekwiwalentu
pieniężnego za urlop (Dz.U. 1997 nr 2 poz. 14), w brzmieniu po zmianach z Dz.U. 2002 nr 214 poz. 1810,
Dz.U. 2003 nr 230 poz. 2290 i Dz.U. 2009 nr 174 poz. 1353:
- § 18 ust. 1 pkt 1: ekwiwalent za jeden dzień to miesięczna podstawa z § 15-17 podzielona przez współczynnik
  z § 19 (podstawa za jeden miesiąc, a nie suma 12 miesięcy: dzielenie sumy przez miesięczny współczynnik
  dałoby wynik 12 razy za wysoki);
- § 19 ust. 2: współczynnik to liczba dni roku bez niedziel, świąt i dni wolnych z rozkładu w przeciętnie
  pięciodniowym tygodniu pracy, podzielona przez 12;
- § 19 ust. 3: przy niepełnym wymiarze czasu pracy współczynnik obniża się proporcjonalnie do wymiaru.

Czyste funkcje na `Decimal`, bez bazy. Miesięczną podstawę z § 15-17 podaje wołający: wynagrodzenie jednorazowe
 i nagrody z § 6 program nie odróżnia od stałego wynagrodzenia na listach.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz.swieta import swieta_ustawowe

GROSZ = Decimal("0.01")


def dni_robocze_roku(rok: int) -> int:
    """Dni roku, które w przeciętnie pięciodniowym tygodniu pracy są dniami pracy: poniedziałek–piątek bez świąt,
    pomniejszone o święta przypadające w sobotę.

    Art. 130 § 2 KP: każde święto przypadające w innym dniu niż niedziela obniża wymiar czasu pracy o 8 godzin,
    więc święto w sobotę obniża wymiar także przy pięciodniowym tygodniu. 2026: 261 dni pon.–pt., 8 świąt
    w dni robocze i 2 w soboty (15.08, 26.12): 251 dni, czyli 2008 godzin."""
    swieta = swieta_ustawowe(rok)
    dzien = date(rok, 1, 1)
    liczba = 0
    while dzien.year == rok:
        if dzien.weekday() < 5 and dzien not in swieta:
            liczba += 1
        elif dzien.weekday() == 5 and dzien in swieta:
            liczba -= 1
        dzien += timedelta(days=1)
    return liczba


def godziny_wymiaru_w_okresie(od: date, do: date) -> int:
    """Godziny wymiaru czasu pracy przypadające na `[od, do]`: 8 godzin za każdy dzień pon.–pt. bez świąt,
    pomniejszone o 8 godzin za każde święto w sobotę (art. 130 § 2 KP), tak jak `dni_robocze_roku`.

    Za miesiąc to godziny, do których przepracowania pracownik jest zobowiązany w tym miesiącu (§ 12 ust. 1
    rozporządzenia z 29.05.1996), a dla części miesiąca godziny z dat zatrudnienia w tym miesiącu."""
    swieta = swieta_ustawowe(od.year) | swieta_ustawowe(do.year)
    liczba = 0
    dzien = od
    while dzien <= do:
        if dzien.weekday() < 5 and dzien not in swieta:
            liczba += 1
        elif dzien.weekday() == 5 and dzien in swieta:
            liczba -= 1
        dzien += timedelta(days=1)
    return max(liczba, 0) * 8


def wspolczynnik_ekwiwalentu(rok: int, wymiar_etatu: Decimal) -> Decimal:
    """Współczynnik z § 19 ust. 2 i 3 dla roku `rok` i wymiaru etatu z kartoteki (ułamek z przedziału (0, 1]).

    Zaokrąglony do grosza, jak publikowany współczynnik (2026 pełny etat: 20,92, nie 20,916…). Tekst rozporządzenia
    nie jest w repozytorium, więc to zaokrąglenie wymaga potwierdzenia (DECYZJE w raporcie)."""
    if not Decimal(0) < wymiar_etatu <= Decimal(1):
        raise NieprawidloweDaneError(
            f"Wymiar etatu {wymiar_etatu} nie mieści się w przedziale (0, 1]: współczynnik nie do policzenia.",
            kod="place.wymiar",
        )
    dzielnik = rejestr_regul.wartosc(rejestr_regul.EKWIWALENT_DZIELNIK_WSPOLCZYNNIKA, date(rok, 1, 1))
    return (Decimal(dni_robocze_roku(rok)) / dzielnik * wymiar_etatu).quantize(GROSZ, rounding=ROUND_HALF_UP)


def norma_dobowa(stopien: str) -> int:
    """Godzin w dniu urlopu, przez które liczy się ekwiwalent: 7 przy stopniu niepełnosprawności 2 lub 3 w miesiącu
    listy, inaczej 8 (dzień urlopu to 8 godzin, art. 154² § 2 KP)."""
    return 7 if stopien in ("2", "3") else 8


def ekwiwalent_za_godziny(podstawa_miesieczna: Decimal, wspolczynnik: Decimal, godziny: int, norma: int) -> Decimal:
    """Ekwiwalent za `godziny` godzin urlopu (§ 18 ust. 1 pkt 1): miesięczna podstawa / (współczynnik × norma dobowa)
    za jedną godzinę, razy liczba godzin. Zaokrąglenie do grosza dotyczy wyniku końcowego, nie stawki godzinowej.
    Dzień urlopu liczy się normą dobową (art. 154² § 2 KP), a wymiar etatu wchodzi przez współczynnik z § 19, więc
    harmonogram osoby nie zmienia wzoru."""
    if podstawa_miesieczna < 0:
        raise NieprawidloweDaneError("Podstawa miesięczna ekwiwalentu nie może być ujemna.", kod="place.kwota")
    if wspolczynnik <= 0:
        raise NieprawidloweDaneError("Współczynnik ekwiwalentu musi być dodatni.", kod="place.kwota")
    if godziny < 1:
        raise NieprawidloweDaneError("Ekwiwalent wymaga co najmniej jednej godziny urlopu.", kod="place.okres")
    return (podstawa_miesieczna * godziny / (wspolczynnik * norma)).quantize(GROSZ, rounding=ROUND_HALF_UP)
