"""Terminy oświadczeń ryczałtu: wybór, rezygnacja i oświadczenie małżonków liczą termin od pierwszego przychodu.

Daty terminów są w `przepisy/dane/ryczalt.toml`. Ta reguła wybiera, który termin obowiązuje, i ocenia skutek.
"""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ryczalt.dane_oswiadczenia import DaneOswiadczenia, RodzajOswiadczenia
from eliczydlo.moduly.ryczalt.podstawy import SPOLKA_ZOO, U_9_3, U_WSPOLNIKA
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Od tej daty obowiązuje tekst ustawy o ryczałcie (DU/2024/776), na którym stoją terminy.
OD = date(2024, 4, 11)

KLUCZ_WYBORU = "ryczalt.termin_oswiadczenia"


def termin_oswiadczenia(r: Rachunek, d: DaneOswiadczenia) -> Obliczenie:
    # Pierwszy przychód w grudniu ma własny termin, bo oświadczenie składa się wtedy do końca roku.
    grudzien = d.pierwszy_przychod.month == 12
    termin = r.termin(_klucz_terminu(d.rodzaj, grudzien), d.pierwszy_przychod, jako="termin")
    if d.zlozono is None:
        # Bez daty złożenia nie ma skutku do oceny, więc wynik niesie sam termin.
        return r.wynik()
    w_terminie = r.porownaj_dni(
        "w_terminie", "Złożono w terminie", d.zlozono, Relacja.NIE_WIEKSZE, termin.dzien, termin.podstawy
    )
    if w_terminie:
        skutek, opis, przepisy = "przyjete", "Oświadczenie złożono w terminie, więc wybór obowiązuje.", termin.podstawy
    elif d.rodzaj is RodzajOswiadczenia.RYCZALT and d.rozpoczyna:
        # Działalność rozpoczęta w roku bez oświadczenia w terminie rozlicza się na zasadach ogólnych.
        skutek, opis, przepisy = (
            "zasady_ogolne",
            "Działalność rozpoczęta w roku bez oświadczenia w terminie rozlicza się na zasadach ogólnych.",
            (U_9_3,),
        )
    else:
        skutek, opis, przepisy = (
            "bez_zmiany",
            "Oświadczenie złożono po terminie, więc forma opodatkowania się nie zmienia.",
            termin.podstawy,
        )
    r.ustal("skutek", "Skutek", skutek, opis, przepisy)
    return r.wynik()


def _klucz_terminu(rodzaj: RodzajOswiadczenia, grudzien: bool) -> str:
    match rodzaj:
        case RodzajOswiadczenia.RYCZALT | RodzajOswiadczenia.REZYGNACJA:
            return "ryczalt.oswiadczenie_grudzien" if grudzien else "ryczalt.oswiadczenie"
        case RodzajOswiadczenia.MALZONKOWIE | RodzajOswiadczenia.MALZONKOWIE_REZYGNACJA:
            return "ryczalt.oswiadczenie_malzonkow_grudzien" if grudzien else "ryczalt.oswiadczenie_malzonkow"
        case _:
            assert_never(rodzaj)


TERMIN_OSWIADCZENIA = Wybor(
    klucz=KLUCZ_WYBORU,
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT, Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            regula=termin_oswiadczenia,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            stan=Stan.NIE_DOTYCZY,
            kod=U_WSPOLNIKA.kod,
            komunikat=U_WSPOLNIKA.komunikat,
            co_dalej=U_WSPOLNIKA.co_dalej,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod=SPOLKA_ZOO.kod,
            komunikat=SPOLKA_ZOO.komunikat,
            co_dalej=SPOLKA_ZOO.co_dalej,
            okno=Okno(OD, None),
        ),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)
