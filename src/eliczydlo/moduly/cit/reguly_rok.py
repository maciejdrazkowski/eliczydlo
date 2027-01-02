"""Reguła `cit.rok_podatkowy`: czy długość i granice roku zgadzają się z art. 8 ustawy o CIT, i tabela wyboru."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.cit.dane import DaneRokPodatkowy, RodzajRoku, ostatni_dzien_miesiaca, rozpoczete_miesiace
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_8_1,
    CIT_8_2,
    CIT_8_2A,
    CIT_8_3,
    CIT_8_6,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.rok_podatkowy_niedozwolony",)

_PRZEPISY_ROKU = (CIT_8_1, CIT_8_2, CIT_8_2A, CIT_8_3, CIT_8_6)


def _poczatek_miesiaca(r: Rachunek, okres_od: date) -> bool:
    poczatek = okres_od.day == 1
    r.ustal(
        "poczatek_miesiaca",
        "Rok zaczyna się pierwszego dnia miesiąca",
        poczatek,
        "Liczy się od pierwszego dnia miesiąca, bo art. 8 mówi o miesiącach kalendarzowych.",
        (CIT_8_1,),
    )
    return poczatek


def _koniec_miesiaca(r: Rachunek, okres_do: date) -> bool:
    koniec = okres_do == ostatni_dzien_miesiaca(okres_do)
    r.ustal(
        "koniec_miesiaca",
        "Rok kończy się ostatniego dnia miesiąca",
        koniec,
        "Rok kończy się na koniec miesiąca kalendarzowego, bo art. 8 mówi o miesiącach kalendarzowych.",
        (CIT_8_1,),
    )
    return koniec


def _dozwolony(r: Rachunek, d: DaneRokPodatkowy, miesiace: Kwota, dwanascie: Kwota, maks_po_zmianie: Kwota) -> bool:
    okres = d.okres
    match d.rodzaj:
        case RodzajRoku.ZWYKLY:
            rowny = r.porownaj(
                "dwanascie_miesiecy", "Liczba miesięcy roku równa 12", miesiace, Relacja.ROWNE, dwanascie, (CIT_8_1,)
            )
            poczatek = _poczatek_miesiaca(r, okres.od)
            koniec = _koniec_miesiaca(r, okres.do)
            return rowny and poczatek and koniec
        case RodzajRoku.PIERWSZY:
            nie_dluzszy = r.porownaj(
                "nie_dluzszy_niz_12",
                "Liczba miesięcy roku nie większa niż 12",
                miesiace,
                Relacja.NIE_WIEKSZE,
                dwanascie,
                (CIT_8_2,),
            )
            koniec = _koniec_miesiaca(r, okres.do)
            # Pierwszy rok dłuższy niż 12 miesięcy wolno tylko od drugiej połowy roku do 31 grudnia następnego roku.
            od_lipca = r.porownaj_dni(
                "start_od_lipca",
                "Rok zaczął się 1 lipca albo później",
                date(okres.od.year, 7, 1),
                Relacja.NIE_WIEKSZE,
                okres.od,
                (CIT_8_2A,),
            )
            do_grudnia = r.porownaj_dni(
                "koniec_31_grudnia_nastepnego",
                "Rok kończy się 31 grudnia następnego roku",
                okres.do,
                Relacja.ROWNE,
                date(okres.od.year + 1, 12, 31),
                (CIT_8_2A,),
            )
            return koniec and (nie_dluzszy or (od_lipca and do_grudnia))
        case RodzajRoku.SKROCONY:
            return r.porownaj(
                "nie_dluzszy_niz_12",
                "Liczba miesięcy roku nie większa niż 12",
                miesiace,
                Relacja.NIE_WIEKSZE,
                dwanascie,
                (CIT_8_6,),
            )
        case RodzajRoku.PO_ZMIANIE:
            od_dwunastu = r.porownaj(
                "od_12_miesiecy", "Liczba miesięcy roku co najmniej 12", dwanascie, Relacja.NIE_WIEKSZE, miesiace, (CIT_8_3,)
            )
            nie_wiecej = r.porownaj(
                "do_23_miesiecy",
                "Liczba miesięcy roku nie większa niż 23",
                miesiace,
                Relacja.NIE_WIEKSZE,
                maks_po_zmianie,
                (CIT_8_3,),
            )
            poczatek = _poczatek_miesiaca(r, okres.od)
            koniec = _koniec_miesiaca(r, okres.do)
            return od_dwunastu and nie_wiecej and poczatek and koniec
        case _:
            assert_never(d.rodzaj)


def rok_podatkowy(r: Rachunek, d: DaneRokPodatkowy) -> Obliczenie:
    """Sprawdza rok podatkowy według art. 8 ustawy o CIT. Liczba rozpoczętych miesięcy to wynik, a odmowa wskazuje okres."""
    miesiace = r.dana(
        "miesiace",
        "Liczba rozpoczętych miesięcy roku",
        Decimal(rozpoczete_miesiace(d.okres)),
        Jednostka.MIESIACE,
    )
    # Granice miesięcy są danymi przepisu, więc zmiana art. 8 zmienia wartość, a nie kod.
    dwanascie = r.przepis("cit.rok_podatkowy_miesiace")
    maks_po_zmianie = r.przepis("cit.rok_po_zmianie_max_miesiecy")
    if not _dozwolony(r, d, miesiace, dwanascie, maks_po_zmianie):
        raise Odmowa(
            kod="cit.rok_podatkowy_niedozwolony",
            komunikat="Długość roku podatkowego nie zgadza się z art. 8 ustawy o CIT.",
            co_dalej="Popraw okres obrotowy albo rodzaj roku.",
            pole="okres",
            przepisy=_PRZEPISY_ROKU,
        )
    r.ustal(
        "rok_poprawny",
        "Rok podatkowy poprawny",
        True,
        "Długość i granice roku zgadzają się z art. 8 ustawy o CIT.",
        (CIT_8_1,),
    )
    return r.wynik(miesiace)


WYBOR_ROK_PODATKOWY: Wybor[DaneRokPodatkowy] = Wybor(
    klucz="cit.rok_podatkowy",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            regula=rok_podatkowy,
            okno=Okno(OD_ROKU_PODATKOWEGO, None),
        ),
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneRokPodatkowy], ...] = (WYBOR_ROK_PODATKOWY,)
