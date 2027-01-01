"""Reguły odliczenia wpłat na IKZE od dochodu: limit zależy od działalności, a podstawa od sposobu opodatkowania."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_odliczenia import DaneIkze
from eliczydlo.moduly.pit.podstawy import PIT_26_1_2B, PIT_30C_2_3, RYCZALT_11_1
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Odliczenie IKZE działa od 1 kwietnia 2026 r., wcześniejsze dni dają odmowę braku reguły.
OD = date(2026, 4, 1)

KODY_ODMOW: tuple[str, ...] = ("pit.kwota_ujemna",)


def odliczenie_ikze(r: Rachunek, d: DaneIkze) -> Obliczenie:
    if d.wplaty < 0:
        raise Odmowa(
            "pit.kwota_ujemna",
            "Wpłaty na IKZE nie mogą być ujemne.",
            "Wpisz sumę wpłat w roku bez wypłat transferowych.",
            pole="wplaty",
        )
    podstawa = _podstawa(r.cechy.opodatkowanie)
    wplaty = r.dana("wplaty", "Wpłaty na IKZE w roku", d.wplaty, Jednostka.ZL)
    limit = _limit(r, d)
    # Bez zaokrągleń: limit z obwieszczenia ma grosze i wynik ma je zachować.
    odliczenie = r.mniejsza("odliczenie", "Odliczenie z wpłat na IKZE", wplaty, limit, przepisy=(podstawa,))
    ponad_limit = r.roznica("ponad_limit", "Wpłaty ponad limit", wplaty, odliczenie, przepisy=(podstawa,))
    return r.wynik(odliczenie, ponad_limit)


def _limit(r: Rachunek, d: DaneIkze) -> Kwota:
    # Limit osoby z działalnością przyjmuje się, gdy prowadziła ją choć jeden dzień roku,
    # bo przepis nie dzieli limitu na miesiące.
    if d.prowadzi_dzialalnosc:
        return r.przepis("pit.ikze_limit_dzialalnosc")
    return r.przepis("pit.ikze_limit_ogolny")


def _podstawa(opodatkowanie: Opodatkowanie) -> Podstawa:
    # Ta sama reguła liczy każdą formę, ale powołuje się na przepis tej formy, bo każda ma inny artykuł.
    match opodatkowanie:
        case Opodatkowanie.SKALA:
            return PIT_26_1_2B
        case Opodatkowanie.LINIOWY:
            return PIT_30C_2_3
        case Opodatkowanie.RYCZALT:
            return RYCZALT_11_1
        case _:
            raise ValueError(f"Odliczenie IKZE nie ma podstawy dla opodatkowania {opodatkowanie.name}.")


ODLICZENIE_IKZE = Wybor[DaneIkze](
    klucz="pit.odliczenie_ikze",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), odliczenie_ikze, Okno(OD, None)),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), odliczenie_ikze, Okno(OD, None)),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), odliczenie_ikze, Okno(OD, None)),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneIkze], ...] = (ODLICZENIE_IKZE,)
