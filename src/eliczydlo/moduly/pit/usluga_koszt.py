"""Usługa kosztu PIT: części kosztu po latach, odpowiedź o rozliczeniu memoriałowym i jej zapis.

Odczyty nic nie zapisują, zapis idzie tylko przez `zapisz_rozliczenie_kosztow`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_koszt import CzescKosztu, DaneKosztu, RodzajKosztu, ZapiszRozliczenieKosztow
from eliczydlo.moduly.pit.reguly_koszt import DATA_KOSZTU, KOD_NIE_KPIR
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import Oswiadczenie
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Dostepnosc, Stan

# Odpowiedź trzyma się w oświadczeniach rdzenia, bo dotyczy księgi firmy, a nie osoby (`osoba_id` jest pusty).
RODZAJ_ROZLICZENIA = "pit.rozliczenie_kosztow"
KOD_ROZLICZENIA = "rok"
POWOD_ZMIANY_ODPOWIEDZI = "zmiana odpowiedzi"


def czesci_kosztu(k: Kontekst, dane: DaneKosztu, na_dzien: date) -> tuple[CzescKosztu, ...]:
    cechy = k.firma.na_dzien(na_dzien)
    # Odpowiedź o rozliczeniu ustala się raz, za rok poniesienia, i obowiązuje wszystkie części. Inaczej lata z innym zapisem zmieniałyby kwotę tego samego kosztu.
    dane = _z_odpowiedzia(k, cechy, dane, na_dzien.year)
    # Pierwszy wynik pokazuje, od którego roku koszt się potrąca, a okres mówi, dokąd sięga podział.
    pierwszy_wynik = _licz(k, cechy, _z_rokiem(dane, dane.rok), na_dzien)
    if not _jest_kosztem(pierwszy_wynik):
        return ()
    if dane.rodzaj is RodzajKosztu.ZANIECHANA_INWESTYCJA and dane.data_zbycia_inwestycji is None:
        # Koszt zaniechanej inwestycji czeka na zbycie albo likwidację (art. 22 ust. 5e PIT), więc nie ma jeszcze roku ani części.
        return ()
    pierwszy = _rok_potracenia(pierwszy_wynik)
    ostatni = pierwszy if dane.okres is None else max(pierwszy, dane.okres.do.year)
    czesci: list[CzescKosztu] = []
    for rok in range(pierwszy, ostatni + 1):
        kwota = _kwota_roku(k, cechy, dane, rok, na_dzien)
        if kwota > 0:
            czesci.append(
                CzescKosztu(czesc=len(czesci) + 1, data=_data_czesci(rok, dane, na_dzien), kwota=kwota)
            )
    return tuple(czesci)


def rozliczenie_memorialowe(k: Kontekst, rok: int) -> bool | None:
    cechy = k.firma.na_dzien(date(rok, 12, 31))
    if cechy.forma is Forma.SPOLKA_ZOO:
        # Spółka z o.o. płaci CIT, więc rozdzielanie kosztów na lata z art. 22 ust. 6 PIT jej nie dotyczy.
        return False
    match cechy.ksiega:
        case Ksiega.KSIEGI_RACHUNKOWE:
            return True
        case Ksiega.EWIDENCJA_RYCZALTU:
            return False
        case Ksiega.KPIR:
            wpis = _wpis_roku(k, rok)
            return None if wpis is None else _odpowiedz(wpis)
        case _:
            assert_never(cechy.ksiega)


def zapisz_rozliczenie_kosztow(k: Kontekst, p: ZapiszRozliczenieKosztow) -> None:
    okres = Okres.rok(p.rok)
    wartosc = "memorialowe" if p.memorialowe else "uproszczone"
    with transakcja(k.conn):
        czynny = usluga_zapisy.oswiadczenie(k, RODZAJ_ROZLICZENIA, KOD_ROZLICZENIA, okres)
        if czynny is not None:
            # Dwie czynne odpowiedzi za ten sam rok dawałyby niejednoznaczny odczyt (rdzen.oswiadczenie_niejednoznaczne),
            # więc poprzednia cofa się w tej samej transakcji co nowy zapis.
            usluga_zapisy.cofnij_oswiadczenie(k, czynny.id, POWOD_ZMIANY_ODPOWIEDZI)
        usluga_zapisy.zapisz_oswiadczenie(k, RODZAJ_ROZLICZENIA, KOD_ROZLICZENIA, okres, wartosc, k.zegar.dzis())


def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
    if k.firma.na_dzien(dzien).ksiega is Ksiega.KPIR:
        return Dostepnosc(Stan.LICZY, None)
    return Dostepnosc(
        Stan.NIE_DOTYCZY,
        OpisOdmowy(
            kod=KOD_NIE_KPIR,
            komunikat="Tę odpowiedź podaje się tylko przy prowadzeniu KPiR.",
            co_dalej="Pytanie dotyczy firmy, która prowadzi KPiR.",
            pole=None,
            przepisy=(),
        ),
    )


def _licz(k: Kontekst, cechy: Cechy, dane: DaneKosztu, dzien: date) -> Obliczenie:
    return policz(DATA_KOSZTU, dane, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)


def _kwota_roku(k: Kontekst, cechy: Cechy, dane: DaneKosztu, rok: int, dzien: date) -> Decimal:
    return _licz(k, cechy, _z_rokiem(dane, rok), dzien).kwota("koszt_roku").wartosc


def _z_odpowiedzia(k: Kontekst, cechy: Cechy, dane: DaneKosztu, rok: int) -> DaneKosztu:
    # Brak odpowiedzi w danych uzupełnia się z zapisu za rok poniesienia, a nie za każdy rok części.
    if cechy.ksiega is Ksiega.KPIR and dane.rozliczenie_memorialowe is None:
        return replace(dane, rozliczenie_memorialowe=rozliczenie_memorialowe(k, rok))
    return dane


def _z_rokiem(dane: DaneKosztu, rok: int) -> DaneKosztu:
    return replace(dane, rok=rok)


def _data_czesci(rok: int, dane: DaneKosztu, dzien: date) -> date:
    if dane.rodzaj is RodzajKosztu.ZANIECHANA_INWESTYCJA and dane.data_zbycia_inwestycji is not None:
        return dane.data_zbycia_inwestycji
    if rok == dzien.year:
        return dzien
    if rok > dzien.year:
        # Za późniejszy rok część przypada od pierwszego dnia roku, bo ustawa podaje tylko rok.
        return date(rok, 1, 1)
    # Za wcześniejszy rok część przypada na ostatni dzień roku, bo koszt został poniesiony już po nim.
    return date(rok, 12, 31)


def _jest_kosztem(wynik: Obliczenie) -> bool:
    return wynik.ustalenie("jest_kosztem").wartosc is True


def _rok_potracenia(wynik: Obliczenie) -> int:
    wartosc = wynik.ustalenie("rok_potracenia").wartosc
    if not isinstance(wartosc, str):
        raise ValueError("Rok odliczenia kosztu musi być napisem.")
    return int(wartosc)


def _wpis_roku(k: Kontekst, rok: int) -> Oswiadczenie | None:
    wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_ROZLICZENIA, KOD_ROZLICZENIA, Okres.rok(rok))
    if wpis is not None:
        return wpis
    # Bez wpisu na ten rok obowiązuje ostatni wcześniejszy, bo stałe prowadzenie KPiR trwa z roku na rok.
    wczesniejsze = [
        wczesniejszy
        for wczesniejszy in usluga_zapisy.oswiadczenia(k, RODZAJ_ROZLICZENIA, Okres(date.min, date(rok - 1, 12, 31)))
        if wczesniejszy.kod == KOD_ROZLICZENIA and wczesniejszy.osoba_id is None
    ]
    return max(wczesniejsze, key=lambda wpis_roku: wpis_roku.od, default=None)


def _odpowiedz(wpis: Oswiadczenie) -> bool:
    if wpis.wartosc == "memorialowe":
        return True
    if wpis.wartosc == "uproszczone":
        return False
    raise ValueError(f"Nieznana odpowiedź o rozliczeniu kosztów: {wpis.wartosc}.")
