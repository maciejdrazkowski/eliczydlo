"""Wspólne części reguł ryczałtu: układy form firmy i podział kwoty między części przychodu.

Układy form wybierają regułę dla ryczałtu, a przy najmie także dla skali i liniowego. Podział rozdziela kwotę między części
proporcjonalnie do wag, z granicą każdej części.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.podstawy import INNA_FORMA, SPOLKA_ZOO, U_WSPOLNIKA
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota
from eliczydlo.silnik.wybor import Brak, Gdy, Regula, Stan, Wiersz

# Najstarszy okres paczki to styczeń 2026, a najstarszy odczyt stawki też przypada na 1.01.2026.
OD = date(2026, 1, 1)
_OKNO = Okno(OD, None)
_POWOD_BRAK_KWOTY = "Nie ma kwoty do podziału."
_POWOD_BRAK_WAG = "Żadna część nie ma wagi, więc nie dostaje kwoty."
_POWOD_BEZ_WAGI = "Część bez wagi nie dostaje kwoty."


@dataclass(frozen=True, slots=True)
class PozycjaPodzialu:
    kod: str
    waga: Kwota
    # Granica to najwięcej, ile część może oddać. `None` znaczy, że część nie ma limitu.
    granica: Kwota | None


def formy_ryczaltu[D](regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    return (
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), regula=regula, okno=_OKNO),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            stan=Stan.NIE_DOTYCZY,
            kod=INNA_FORMA.kod,
            komunikat=INNA_FORMA.komunikat,
            co_dalej=INNA_FORMA.co_dalej,
            okno=_OKNO,
            przepisy=INNA_FORMA.przepisy,
        ),
        _brak_u_wspolnikow(),
        _brak_spolki_zoo(),
    )


def formy_ryczaltu_i_najmu[D](regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    # Przy skali i liniowym ta sama reguła liczy najem prywatny, a części działalności usługa nie podaje.
    return (
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), regula=regula, okno=_OKNO),
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)), regula=regula, okno=_OKNO),
        _brak_u_wspolnikow(),
        _brak_spolki_zoo(),
    )


def _brak_u_wspolnikow() -> Brak:
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
        stan=Stan.NIE_DOTYCZY,
        kod=U_WSPOLNIKA.kod,
        komunikat=U_WSPOLNIKA.komunikat,
        co_dalej=U_WSPOLNIKA.co_dalej,
        okno=_OKNO,
        przepisy=U_WSPOLNIKA.przepisy,
    )


def _brak_spolki_zoo() -> Brak:
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
        stan=Stan.NIE_DOTYCZY,
        kod=SPOLKA_ZOO.kod,
        komunikat=SPOLKA_ZOO.komunikat,
        co_dalej=SPOLKA_ZOO.co_dalej,
        okno=_OKNO,
        przepisy=SPOLKA_ZOO.przepisy,
    )


def _podziel(
    r: Rachunek, klucz: str, nazwa: str, kwota: Kwota, pozycje: tuple[PozycjaPodzialu, ...]
) -> tuple[Kwota, ...]:
    # Pozycja bez wagi zawsze dostaje zero, a dzieli się tylko między pozycje z dodatnią wagą.
    czynne = tuple(pozycja for pozycja in pozycje if pozycja.waga.wartosc > 0)
    if kwota.wartosc == 0 or not czynne:
        powod = _POWOD_BRAK_KWOTY if kwota.wartosc == 0 else _POWOD_BRAK_WAG
        return tuple(r.zero(f"{klucz}.{p.kod}", f"{nazwa}: {p.kod}", powod, ()) for p in pozycje)
    przydzial: dict[str, Kwota] = {}
    for pozycja in pozycje:
        if pozycja.waga.wartosc <= 0:
            przydzial[pozycja.kod] = r.zero(f"{klucz}.{pozycja.kod}", f"{nazwa}: {pozycja.kod}", _POWOD_BEZ_WAGI, ())
    if _granice_rowne_kwocie(kwota, czynne):
        # Kiedy granice tworzą dokładnie kwotę, każda część dostaje swoją granicę bez dzielenia.
        for pozycja in czynne:
            granica = _granica(pozycja)
            przydzial[pozycja.kod] = r.suma(f"{klucz}.{pozycja.kod}", f"{nazwa}: {pozycja.kod}", granica)
    elif _przekracza_granice(kwota, czynne):
        _podziel_z_granicami(r, klucz, nazwa, kwota, czynne, przydzial)
    else:
        wagi = r.suma(f"{klucz}.wagi", f"Suma wag: {nazwa}", *(pozycja.waga for pozycja in czynne))
        wczesniejsze: list[Kwota] = []
        for pozycja in czynne[:-1]:
            udzial = r.iloraz(f"{klucz}.{pozycja.kod}.udzial", f"Udział: {pozycja.kod}", pozycja.waga, wagi)
            surowa = r.iloczyn(_klucz_surowej(klucz, pozycja), f"{nazwa}: {pozycja.kod}", kwota, udzial)
            przydzial[pozycja.kod] = _ogranicz(r, klucz, nazwa, pozycja, surowa)
            # Kolejne części liczą się od kwoty już przydzielonej, po granicy, żeby suma zgadzała się z kwotą.
            wczesniejsze.append(przydzial[pozycja.kod])
        ostatnia = czynne[-1]
        reszta = r.roznica(_klucz_surowej(klucz, ostatnia), f"{nazwa}: {ostatnia.kod}", kwota, *wczesniejsze)
        przydzial[ostatnia.kod] = _ogranicz(r, klucz, nazwa, ostatnia, reszta)
    return tuple(przydzial[pozycja.kod] for pozycja in pozycje)


def _przekracza_granice(kwota: Kwota, czynne: tuple[PozycjaPodzialu, ...]) -> bool:
    # Udział proporcjonalny jest ponad granicą, gdy część nie może oddać tyle, ile wypada jej z wagi.
    wagi = sum((pozycja.waga.wartosc for pozycja in czynne), Decimal(0))
    return any(
        pozycja.granica is not None and kwota.wartosc * (pozycja.waga.wartosc / wagi) > pozycja.granica.wartosc
        for pozycja in czynne
    )


def _podziel_z_granicami(
    r: Rachunek,
    klucz: str,
    nazwa: str,
    kwota: Kwota,
    czynne: tuple[PozycjaPodzialu, ...],
    przydzial: dict[str, Kwota],
) -> None:
    # Część, która dochodzi do granicy, oddaje nadwyżkę pozostałym częściom z miejscem, proporcjonalnie do wag.
    # Ślad pokazuje udział, udział przed granicą, część po granicy i przydział ponad udział, a suma to ich suma.
    wagi = r.suma(f"{klucz}.wagi", f"Suma wag: {nazwa}", *(pozycja.waga for pozycja in czynne))
    wartosci = _rozdziel(
        kwota.wartosc,
        tuple(
            (pozycja.waga.wartosc, None if pozycja.granica is None else pozycja.granica.wartosc)
            for pozycja in czynne
        ),
    )
    for pozycja, wartosc in zip(czynne, wartosci, strict=True):
        udzial = r.iloraz(f"{klucz}.{pozycja.kod}.udzial", f"Udział: {pozycja.kod}", pozycja.waga, wagi)
        przed = r.iloczyn(f"{klucz}.{pozycja.kod}.przed_granica", f"{nazwa}: {pozycja.kod}", kwota, udzial)
        if pozycja.granica is None:
            po = przed
        else:
            po = r.mniejsza(
                f"{klucz}.{pozycja.kod}.po_granicy", f"{nazwa}: {pozycja.kod}", przed, pozycja.granica
            )
        ponad = r.dana(
            f"{klucz}.{pozycja.kod}.ponad_udzial",
            f"Przydział ponad udział proporcjonalny: {pozycja.kod}",
            wartosc - po.wartosc,
            kwota.jednostka,
        )
        przydzial[pozycja.kod] = r.suma(
            f"{klucz}.{pozycja.kod}", f"{nazwa}: {pozycja.kod}", po, ponad, jednostka=kwota.jednostka
        )


def _rozdziel(kwota: Decimal, pozycje: tuple[tuple[Decimal, Decimal | None], ...]) -> tuple[Decimal, ...]:
    # Proporcjonalnie do wag, a część, która dochodzi do granicy, dostaje granicę i wypada z podziału.
    # Reszta dzieli się między pozostałe części, aż kwota się rozdzieli albo wszystkie granice się zapełnią.
    przydzial = [Decimal(0)] * len(pozycje)
    otwarte = [indeks for indeks, (waga, _) in enumerate(pozycje) if waga > 0]
    pozostalo = kwota
    while otwarte:
        wagi = sum((pozycje[indeks][0] for indeks in otwarte), Decimal(0))
        lam = pozostalo / wagi
        nasycone = [
            (indeks, granica)
            for indeks in otwarte
            if (granica := pozycje[indeks][1]) is not None and granica <= lam * pozycje[indeks][0]
        ]
        if not nasycone:
            for indeks in otwarte:
                przydzial[indeks] = lam * pozycje[indeks][0]
            break
        for indeks, granica in nasycone:
            przydzial[indeks] = granica
            pozostalo -= granica
        wypadle = {indeks for indeks, _ in nasycone}
        otwarte = [indeks for indeks in otwarte if indeks not in wypadle]
    return tuple(przydzial)


def _granice_rowne_kwocie(kwota: Kwota, czynne: tuple[PozycjaPodzialu, ...]) -> bool:
    if any(pozycja.granica is None for pozycja in czynne):
        return False
    return sum((_granica(pozycja).wartosc for pozycja in czynne), Decimal(0)) == kwota.wartosc


def _granica(pozycja: PozycjaPodzialu) -> Kwota:
    if pozycja.granica is None:
        raise ValueError(f"Część {pozycja.kod} nie ma granicy, a podział wymaga granic przy pełnym rozdaniu.")
    return pozycja.granica


def _klucz_surowej(klucz: str, pozycja: PozycjaPodzialu) -> str:
    # Wynik przed granicą dostaje osobny klucz, żeby ślad pokazał, ile część dostałaby bez limitu.
    if pozycja.granica is None:
        return f"{klucz}.{pozycja.kod}"
    return f"{klucz}.{pozycja.kod}.przed_granica"


def _ogranicz(r: Rachunek, klucz: str, nazwa: str, pozycja: PozycjaPodzialu, surowa: Kwota) -> Kwota:
    if pozycja.granica is None:
        return surowa
    return r.mniejsza(f"{klucz}.{pozycja.kod}", f"{nazwa}: {pozycja.kod}", surowa, pozycja.granica)
