"""Koszt podatkowy płac: dzień, w którym kwota z listy płac, składek albo PPK jest kosztem w PIT lub w CIT.

Reguły czytają tylko dane wejścia i przepisy. Termin wypłaty, składek i PPK podaje wołający,
bo zależy od umowy i miesiąca.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import assert_never

from eliczydlo.moduly.place.dane_koszt_plac import DaneKosztuPlac, RodzajKosztuPlac
from eliczydlo.moduly.place.podstawy import (
    CIT_15_4E,
    CIT_15_4G,
    CIT_15_4GA,
    CIT_15_4H,
    CIT_16_1_57,
    CIT_16_1_57A,
    CIT_16_1_57AA,
    CIT_16_7D,
    PIT_22_6B,
    PIT_22_6BA,
    PIT_22_6BB,
    PIT_22_6BC,
    PIT_23_1_55,
    PIT_23_1_55A,
    PIT_23_1_55AA,
    PIT_23_3D,
)
from eliczydlo.silnik.firma import Ksiega, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_przed
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Tabela obowiązuje od 9 stycznia 2025 r. W CIT przepisy zaczynają się dopiero 18 marca 2026 r.
OD_KOSZTU = date(2025, 1, 9)
OD_CIT = date(2026, 3, 18)

KLUCZ_DZIEN = "dzien_kosztu"
KLUCZ_KWOTA = "kwota"
KLUCZ_KOSZT = "koszt"
KLUCZ_POZA = "poza_kosztami"


@dataclass(frozen=True, slots=True)
class _Przepisy:
    # Podstawy jednego podatku: koszt zapłacony w terminie, po terminie, dzień rachunku i wstrzymanie nieopłaconych.
    w_terminie: tuple[Podstawa, ...]
    po_terminie: tuple[Podstawa, ...]
    dowod: tuple[Podstawa, ...]
    wylaczenie: tuple[Podstawa, ...]


_PIT = _Przepisy(
    w_terminie=(PIT_22_6BA, PIT_22_6BB, PIT_22_6BC),
    po_terminie=(PIT_23_1_55, PIT_23_1_55A, PIT_23_1_55AA, PIT_23_3D),
    dowod=(PIT_22_6B,),
    wylaczenie=(PIT_23_1_55,),
)

_CIT = _Przepisy(
    w_terminie=(CIT_15_4G, CIT_15_4GA, CIT_15_4H),
    po_terminie=(CIT_16_1_57, CIT_16_1_57A, CIT_16_1_57AA, CIT_16_7D),
    dowod=(CIT_15_4E,),
    wylaczenie=(CIT_16_1_57,),
)


def _kwota(r: Rachunek, d: DaneKosztuPlac) -> Kwota:
    return r.dana(KLUCZ_KWOTA, "Kwota należności", d.kwota, Jednostka.ZL)


def _nie_zaplacono(r: Rachunek, kwota: Kwota, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    # Niezapłacona kwota nie ma dnia kosztu, więc ustalenie dnia się nie zapisuje.
    koszt = r.zero(KLUCZ_KOSZT, "Koszt podatkowy", "Kwota nie została zapłacona, więc nie jest kosztem.", przepisy)
    poza = r.suma(KLUCZ_POZA, "Kwota poza kosztami", kwota, przepisy=przepisy)
    return r.wynik(koszt, poza)


def _zaplacono(r: Rachunek, kwota: Kwota, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    koszt = r.suma(KLUCZ_KOSZT, "Koszt podatkowy", kwota, przepisy=przepisy)
    poza = r.zero(KLUCZ_POZA, "Kwota poza kosztami", "Kwota została zapłacona, więc cała jest kosztem.", przepisy)
    return r.wynik(koszt, poza)


def _z_terminem(r: Rachunek, d: DaneKosztuPlac, p: _Przepisy) -> Obliczenie:
    if d.termin is None:
        raise Odmowa(
            "place.brak_terminu_kosztu",
            "Nie wiadomo, do kiedy trzeba było zapłacić tę kwotę.",
            "Podaj termin wypłaty, składek albo wpłaty PPK.",
            pole="termin",
        )
    kwota = _kwota(r, d)
    if d.zaplacono is None:
        return _nie_zaplacono(r, kwota, p.wylaczenie)
    if r.porownaj_dni(
        "w_terminie", "Zapłacono najpóźniej w terminie", d.zaplacono, Relacja.NIE_WIEKSZE, d.termin, p.w_terminie,
    ):
        r.ustal(
            KLUCZ_DZIEN, "Dzień kosztu", r.dzien,
            "Zapłacono w terminie, więc koszt przypada na miesiąc należności.", p.w_terminie,
        )
        return _zaplacono(r, kwota, p.w_terminie)
    r.ustal(
        KLUCZ_DZIEN, "Dzień kosztu", d.zaplacono,
        "Zapłacono po terminie, więc koszt przypada na dzień zapłaty.", p.po_terminie,
    )
    return _zaplacono(r, kwota, p.po_terminie)


def _z_dowodem(r: Rachunek, d: DaneKosztuPlac, p: _Przepisy) -> Obliczenie:
    if d.dzien_dowodu is None:
        raise Odmowa(
            "place.brak_dnia_dowodu",
            "Nie podano dnia rachunku.",
            "Wpisz dzień rachunku.",
            pole="dzien_dowodu",
        )
    kwota = _kwota(r, d)
    if d.zaplacono is None:
        return _nie_zaplacono(r, kwota, p.wylaczenie)
    przepisy = p.dowod + p.wylaczenie
    if r.porownaj_dni(
        "zaplata_po_dowodzie", "Zapłata po dniu rachunku", d.dzien_dowodu, Relacja.MNIEJSZE, d.zaplacono, przepisy,
    ):
        dzien = d.zaplacono
    else:
        dzien = d.dzien_dowodu
    r.ustal(KLUCZ_DZIEN, "Dzień kosztu", dzien, "Późniejszy z dnia rachunku i dnia zapłaty.", przepisy)
    return _zaplacono(r, kwota, przepisy)


def _skladki_zlecenia(r: Rachunek, d: DaneKosztuPlac, p: _Przepisy) -> Obliczenie:
    kwota = _kwota(r, d)
    if d.zaplacono is None:
        return _nie_zaplacono(r, kwota, p.wylaczenie)
    r.ustal(
        KLUCZ_DZIEN, "Dzień kosztu", d.zaplacono, "Składki od zlecenia są kosztem w dniu zapłaty.", p.po_terminie,
    )
    return _zaplacono(r, kwota, p.po_terminie)


def _koszt(r: Rachunek, d: DaneKosztuPlac, p: _Przepisy) -> Obliczenie:
    match d.rodzaj:
        case RodzajKosztuPlac.NALEZNOSC_PRACOWNIKA | RodzajKosztuPlac.SKLADKI_PLATNIKA_PRACOWNIK | RodzajKosztuPlac.PPK:
            return _z_terminem(r, d, p)
        case RodzajKosztuPlac.ZLECENIE | RodzajKosztuPlac.WYNAGRODZENIE_ZARZADU:
            return _z_dowodem(r, d, p)
        case RodzajKosztuPlac.SKLADKI_PLATNIKA_ZLECENIE:
            return _skladki_zlecenia(r, d, p)
        case _:
            assert_never(d.rodzaj)


def koszt_plac_pit(r: Rachunek, d: DaneKosztuPlac) -> Obliczenie:
    return _koszt(r, d, _PIT)


def koszt_plac_cit(r: Rachunek, d: DaneKosztuPlac) -> Obliczenie:
    return _koszt(r, d, _CIT)


WYBOR_KOSZT_PLAC: Wybor[DaneKosztuPlac] = Wybor(
    klucz="place.koszt_plac",
    od=OD_KOSZTU,
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            regula=koszt_plac_pit,
            okno=Okno(OD_KOSZTU, None),
        ),
        Wiersz(
            gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE), opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            regula=koszt_plac_pit,
            okno=Okno(OD_KOSZTU, None),
        ),
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT,)),
            regula=koszt_plac_cit,
            okno=Okno(OD_CIT, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT,)),
            stan=Stan.NIEOBSLUGIWANE,
            kod="place.koszt_plac_cit_dawny",
            komunikat="Program nie ma przepisów CIT sprzed 18 marca 2026 r.",
            co_dalej="Ustal dzień kosztu z księgowym.",
            okno=Okno(OD_KOSZTU, dzien_przed(OD_CIT)),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
            stan=Stan.NIE_DOTYCZY,
            kod="place.koszt_nie_dotyczy_ryczaltu",
            komunikat="Przy ryczałcie nie ma kosztów podatkowych.",
            co_dalej="Nic nie trzeba robić.",
            okno=Okno(OD_KOSZTU, None),
        ),
        Brak(
            gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,), opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            stan=Stan.NIE_DOTYCZY,
            kod="place.koszt_nie_dotyczy_ryczaltu",
            komunikat="Przy ryczałcie nie ma kosztów podatkowych.",
            co_dalej="Nic nie trzeba robić.",
            okno=Okno(OD_KOSZTU, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT_ESTONSKI,)),
            stan=Stan.NIE_DOTYCZY,
            kod="place.koszt_nie_dotyczy_estonskiego",
            komunikat="Przy estońskim CIT podatek nie zależy od kosztów podatkowych.",
            co_dalej="Ujmij płace tylko w księgach.",
            okno=Okno(OD_KOSZTU, None),
        ),
    ),
)
