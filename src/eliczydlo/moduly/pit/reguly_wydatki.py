"""Reguła `pit.wylaczenie_kosztu`: czy wydatek jest kosztem uzyskania przychodów, według rodzaju z art. 23 ust. 1."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.pit.dane_wydatki import DaneWydatku, RodzajWydatku
from eliczydlo.moduly.pit.podstawy import (
    PIT_23_1_15,
    PIT_23_1_19,
    PIT_23_1_23,
    PIT_23_1_33,
    PIT_23_1_37,
    PIT_23_1_38,
    PIT_23_1_44,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_kosztow_ryczalt, brak_nie_osoba
from eliczydlo.silnik.firma import Ksiega, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Przed tym dniem program nie zna brzmienia przepisu, więc odmawia brakiem reguły zamiast liczyć.
OD = date(2024, 2, 6)

KODY_ODMOW: tuple[str, ...] = ("pit.kwota_ujemna", "pit.wydatek_brak_odpowiedzi")


def wylaczenie_kosztu(r: Rachunek, d: DaneWydatku) -> Obliczenie:
    if d.kwota < 0:
        # Zwrot wydatku to storno, a nie ujemny koszt, więc ujemnej kwoty program nie przyjmuje.
        raise Odmowa(
            "pit.kwota_ujemna",
            "Kwota nie może być ujemna.",
            "Podaj kwotę z dokumentu. Zwrot zapisz stornem.",
            pole="kwota",
        )
    kwota = r.dana("wydatek", "Wydatek", d.kwota, Jednostka.ZL)
    match d.rodzaj:
        case RodzajWydatku.REPREZENTACJA:
            return _nie_koszt(r, PIT_23_1_23, "Koszty reprezentacji nie są kosztem uzyskania przychodów.")
        case RodzajWydatku.GRZYWNA:
            return _nie_koszt(
                r,
                PIT_23_1_15,
                "Grzywna i kara pieniężna z postępowania nie są kosztem, także odsetki od nich.",
            )
        case RodzajWydatku.KARA_ZA_WADY_LUB_ZWLOKE:
            return _nie_koszt(
                r,
                PIT_23_1_19,
                "Kara umowna za wady albo zwłokę w dostawie lub usłudze nie jest kosztem.",
            )
        case RodzajWydatku.KARA_UMOWNA_INNA:
            # Przepis wymienia tylko kary za wady i zwłokę, więc inna kara umowna zostaje kosztem.
            return _koszt(r, kwota, PIT_23_1_19, "Kara umowna spoza wyliczenia w pkt 19 jest kosztem.")
        case RodzajWydatku.FINANSOWANIE_INWESTYCJI:
            if d.inwestycja_trwa is None:
                raise _brak_odpowiedzi("inwestycja_trwa", PIT_23_1_33)
            if d.inwestycja_trwa:
                return _nie_koszt(
                    r,
                    PIT_23_1_33,
                    "Odsetki od pożyczki na trwającą inwestycję zwiększają jej koszt, więc nie są kosztem teraz.",
                )
            return _koszt(r, kwota, PIT_23_1_33, "Odsetki od pożyczki na zakończoną inwestycję są kosztem.")
        case RodzajWydatku.SKLADKI_OD_NAGROD_Z_ZYSKU:
            return _nie_koszt(
                r,
                PIT_23_1_37,
                "Składki od nagród wypłaconych z dochodu po opodatkowaniu nie są kosztem.",
            )
        case RodzajWydatku.PAPIERY_WARTOSCIOWE:
            return _nie_koszt(
                r,
                PIT_23_1_38,
                "Wydatek na papiery wartościowe nie jest kosztem w tym roku.",
                przy_zbyciu=True,
            )
        case RodzajWydatku.UBYTEK_AKCYZOWY:
            if d.ubytek_zwolniony_z_akcyzy is None:
                raise _brak_odpowiedzi("ubytek_zwolniony_z_akcyzy", PIT_23_1_44)
            if not d.ubytek_zwolniony_z_akcyzy:
                return _nie_koszt(
                    r,
                    PIT_23_1_44,
                    "Ubytek akcyzowy nieobjęty zwolnieniem z akcyzy nie jest kosztem.",
                )
            return _koszt(r, kwota, PIT_23_1_44, "Ubytek akcyzowy objęty zwolnieniem z akcyzy jest kosztem.")
        case _:
            assert_never(d.rodzaj)


def _nie_koszt(r: Rachunek, podstawa: Podstawa, powod: str, *, przy_zbyciu: bool = False) -> Obliczenie:
    r.ustal("jest_kosztem", "Wydatek jest kosztem", False, powod, (podstawa,))
    if przy_zbyciu:
        # Wydatek wraca jako koszt przy zbyciu, więc program zapisuje to osobnym ustaleniem.
        r.ustal(
            "koszt_przy_zbyciu",
            "Koszt przy zbyciu",
            True,
            "Wydatek staje się kosztem przy odpłatnym zbyciu albo umorzeniu papierów wartościowych.",
            (podstawa,),
        )
    zero = r.zero("koszt", "Koszt uzyskania przychodów", powod, (podstawa,))
    return r.wynik(zero)


def _koszt(r: Rachunek, kwota: Kwota, podstawa: Podstawa, opis: str) -> Obliczenie:
    r.ustal("jest_kosztem", "Wydatek jest kosztem", True, opis, (podstawa,))
    koszt = r.suma("koszt", "Koszt uzyskania przychodów", kwota, przepisy=(podstawa,))
    return r.wynik(koszt)


def _brak_odpowiedzi(pole: str, podstawa: Podstawa) -> Odmowa:
    # Nieodpowiedziane pytanie to odmowa, bo brak odpowiedzi nie może się stać zerem ani „nie”.
    return Odmowa(
        "pit.wydatek_brak_odpowiedzi",
        "Brakuje odpowiedzi, od której zależy, czy wydatek jest kosztem.",
        "Uzupełnij wskazane pole.",
        pole=pole,
        przepisy=(podstawa,),
    )


# Jeden wiersz na grupę liczącą: firma na skali albo podatku liniowym oraz spółka cywilna z KPiR albo księgami
# liczą tę samą regułę. Ryczałt i spółka z o.o. dostają odmowę zamiast wyniku.
WYLACZENIE_KOSZTU = Wybor[DaneWydatku](
    klucz="pit.wylaczenie_kosztu",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)), wylaczenie_kosztu, Okno(OD, None)),
        Wiersz(
            Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE), opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            wylaczenie_kosztu,
            Okno(OD, None),
        ),
        brak_kosztow_ryczalt(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA,),
)

WYBORY: tuple[Wybor[DaneWydatku], ...] = (WYLACZENIE_KOSZTU,)
