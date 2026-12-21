"""Rachunek VAT: liczby z art. 108b, 108c ust. 2 i 108d ustawy o VAT.

Moduł nie dotyka bazy. Terminy i kwoty liczy z przepisu, a wartości stałe bierze z rejestru reguł.
Postanowienie naczelnika i stopę referencyjną NBP wpisuje człowiek; program ich nie zna.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy

_JEDEN_ZLOTY = Decimal("1")
_PROCENT = Decimal("100")

#: Pierwszy dzień, od którego art. 108b ustawy o VAT (rachunek VAT, wniosek o przekazanie środków)
#: obowiązuje. Wcześniejsza data w rejestrze reguł nie ma sensu, a wniosek z takim dniem to pomyłka w roku.
POCZATEK_ART_108B = date(2018, 7, 1)


def termin_postanowienia(data_zlozenia: date) -> date:
    """Ostatni dzień terminu na postanowienie naczelnika (art. 108b ust. 3 ustawy o VAT).

    Początkiem terminu jest dzień złożenia wniosku, który się nie wlicza (art. 12 § 1 Ordynacji
    podatkowej). Gdy ostatni dzień wypada w sobotę albo dzień ustawowo wolny, termin kończy się
    następnym dniem roboczym (art. 12 § 5 Ordynacji)."""
    dni = int(rejestr_regul.wartosc(rejestr_regul.VAT_RACHUNEK_TERMIN_POSTANOWIENIA_DNI, data_zlozenia))
    return przesun_na_dzien_roboczy(data_zlozenia + timedelta(days=dni))


def dni_do_terminu(data_zaplaty: date, termin: date) -> int:
    """Liczba n z art. 108d ust. 1: dni od dnia obciążenia rachunku, z wyłączeniem tego dnia,
    do terminu zapłaty podatku, włącznie z tym dniem."""
    return (termin - data_zaplaty).days


def obnizenie(zobowiazanie: Decimal, stopa_procent: Decimal, dni: int, na_dzien: date) -> Decimal:
    """Kwota S = Z x r x n / 360 z art. 108d ust. 1, w pełnych złotych (art. 108d ust. 2 i art. 63 § 1
    Ordynacji podatkowej: końcówka od 50 gr w górę, poniżej 50 gr w dół).

    `stopa_procent` to r w procentach, tak jak ją podaje komunikat NBP (5,75 znaczy 5,75 %)."""
    dzielnik = rejestr_regul.wartosc(rejestr_regul.VAT_RACHUNEK_DZIELNIK_OBNIZENIA, na_dzien)
    r = stopa_procent / _PROCENT
    surowe = zobowiazanie * r * Decimal(dni) / dzielnik
    return surowe.quantize(_JEDEN_ZLOTY, rounding=ROUND_HALF_UP)


def ocen_prog_udzialu_mpp(
    naliczony: Decimal, z_mpp: Decimal, z_mpp_najwyzej: Decimal, na_dzien: date
) -> bool | None:
    """Czy co najmniej 95 % podatku naliczonego pochodzi z faktur zapłaconych w MPP (art. 108c ust. 2).

    `naliczony` to podatek naliczony z deklaracji. `z_mpp` to część z zapłat już oznaczonych jako MPP
    (dolna granica licznika), `z_mpp_najwyzej` to licznik, gdyby każda zapłata bez oznaczenia była MPP.
    Wynik `True`, gdy już dolna granica sięga progu; `False`, gdy nawet górna nie sięga; `None`, gdy
    wynik zależy od zapłat bez oznaczenia (wtedy program nie orzeka, nie zgaduje).
    Zero naliczonego daje `None`: udziału nie ma czego liczyć.
    Porównanie idzie bez dzielenia, żeby próg nie zależał od zaokrąglenia procentu."""
    if naliczony == 0:
        return None
    prog = rejestr_regul.wartosc(rejestr_regul.VAT_RACHUNEK_PROG_UDZIALU_MPP, na_dzien)
    if z_mpp >= naliczony * prog:
        return True
    if z_mpp_najwyzej < naliczony * prog:
        return False
    return None


def udzial_mpp_procent(naliczony: Decimal, z_mpp: Decimal) -> Decimal | None:
    """Udział zapłat MPP w podatku naliczonym w procentach, z dokładnością do 0,01. `None` bez naliczonego."""
    if naliczony == 0:
        return None
    return (z_mpp / naliczony * _PROCENT).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
