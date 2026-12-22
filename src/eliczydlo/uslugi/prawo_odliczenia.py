"""Wybór prawa do odliczenia VAT z formularzy (CLI, okno, strona) dla nabyć z UE i importu usług.

Jedno miejsce dla tłumaczenia wyboru na prawo i proporcję, żeby WNT, import towarów
i import usług liczyły tak samo (reguła 4 `AGENTS.md`)."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import korekty_vat

#: Wybór prawa do odliczenia z formularzy. Tłumaczy go `prawo_do_odliczenia`.
ODLICZENIA = ("pelne", "pojazd-50", "proporcja-art90", "brak")


class Wybor(NamedTuple):
    """Wynik wyboru z formularza: prawo, proporcja i źródło proporcji (tylko przy częściowym) oraz udział pojazdu
    (tylko przy `pojazd-50`, `None` to udział 100 %). Udział zapisuje się przy wierszu, bo korekta roczna
    (art. 91 ust. 1) liczy od niego."""

    prawo: rv.PrawoDoOdliczenia | None
    proporcja: Decimal | None
    podstawa: rv.PodstawaCzesciowego | None
    udzial: Decimal | None


def prawo_do_odliczenia(conn: sqlite3.Connection, wybor: str | None, rok: int) -> Wybor:
    """Prawo, proporcja, źródło proporcji i udział zapisywane w rejestrze według wyboru z formularza.

    `pojazd-50` to udział z rejestru stawek (dziś połowa VAT, art. 86a ust. 1) razy proporcja art. 90 roku
    odliczenia, tak samo jak wpis pojazdu (`korekty_vat.odliczenie_pojazdu`), ze źródłem `pojazd_86a`.
    `proporcja-art90` to współczynnik z obrotu roku poprzedniego (`korekty_vat.proporcja_roku`, źródło `art90`).
    Gdy program go nie ma, odmawia: nie zgaduje. Źródło jest tylko przy `czesciowe`; przy `pelne` i `brak` jest
    `None`.
    """
    if wybor == "pelne":
        return Wybor("pelne", None, None, None)
    if wybor == "brak":
        return Wybor("brak", None, None, None)
    if wybor == "pojazd-50":
        udzial = korekty_vat.udzial_pojazdu_mieszanego(date(rok, 1, 1))
        prawo, proporcja, _zrodlo = korekty_vat.odliczenie_pojazdu(
            conn,
            rok=rok,
            udzial=udzial,
            kod="rejestr_vat.nabycie_proporcja",
        )
        return Wybor(prawo, proporcja, "pojazd_86a" if prawo == "czesciowe" else None, udzial)
    if wybor == "proporcja-art90":
        proporcja = korekty_vat.proporcja_roku(conn, rok).proporcja
        if proporcja is None:
            raise NieprawidloweDaneError(
                f"Za {rok} program nie ma proporcji z art. 90: obrót roku {rok - 1} jest zerowy albo poniżej "
                "30 000 zł, a z danych nie wynika proporcja 100 % (jest sprzedaż zwolniona albo brak sprzedaży "
                f"w {rok}). Proporcję wylicza się wtedy szacunkowo (art. 90 ust. 8), a program jej nie zgaduje. "
                "Wybierz brak, dopóki proporcja nie jest znana.",
                kod="rejestr_vat.nabycie_proporcja",
            )
        if proporcja == 1:
            return Wybor("pelne", None, None, None)
        if proporcja == 0:
            return Wybor("brak", None, None, None)
        return Wybor("czesciowe", proporcja, "art90", None)
    raise NieprawidloweDaneError(
        f"Wybierz prawo do odliczenia VAT: {', '.join(ODLICZENIA)}. Brak wyboru to odmowa zapisu.",
        kod="rejestr_vat.nabycie_odliczenie",
    )
