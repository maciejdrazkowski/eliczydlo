"""Wybór prawa do odliczenia VAT z formularzy (CLI, okno, strona) dla nabyć z UE i importu usług.

Jedno miejsce dla tłumaczenia wyboru na prawo i proporcję, żeby WNT, import towarów
i import usług liczyły tak samo (reguła 4 `AGENTS.md`)."""

from __future__ import annotations

import sqlite3
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import korekty_vat

#: Wybór prawa do odliczenia z formularzy. Tłumaczy go `prawo_do_odliczenia`.
ODLICZENIA = ("pelne", "pojazd-50", "proporcja-art90", "brak")


def prawo_do_odliczenia(
    conn: sqlite3.Connection, wybor: str | None, rok: int
) -> tuple[rv.PrawoDoOdliczenia, Decimal | None, rv.PodstawaCzesciowego | None]:
    """Prawo, proporcja i źródło proporcji zapisywane w rejestrze według wyboru z formularza.

    `pojazd-50` to połowa VAT z art. 86a ust. 1 (`pojazd_86a`). `proporcja-art90` to współczynnik z obrotu roku
    poprzedniego (`korekty_vat.proporcja_roku`, `art90`). Gdy program go nie ma, odmawia: nie zgaduje.
    Źródło jest tylko przy `czesciowe`; przy `pelne` i `brak` jest `None`.
    """
    if wybor == "pelne":
        return "pelne", None, None
    if wybor == "brak":
        return "brak", None, None
    if wybor == "pojazd-50":
        return "czesciowe", Decimal("0.5"), "pojazd_86a"
    if wybor == "proporcja-art90":
        proporcja = korekty_vat.proporcja_roku(conn, rok).proporcja
        if proporcja is None:
            raise NieprawidloweDaneError(
                f"Za {rok} program nie ma proporcji z art. 90: obrót roku {rok - 1} jest zerowy albo poniżej "
                "30 000 zł, a wtedy prewspółczynnik szacunkowy podaje podatnik (art. 90 ust. 8). "
                "Wybierz pelne, pojazd-50 albo brak.",
                kod="rejestr_vat.nabycie_proporcja",
            )
        if proporcja == 1:
            return "pelne", None, None
        if proporcja == 0:
            return "brak", None, None
        return "czesciowe", proporcja, "art90"
    raise NieprawidloweDaneError(
        f"Wybierz prawo do odliczenia VAT: {', '.join(ODLICZENIA)}. Brak wyboru to odmowa zapisu.",
        kod="rejestr_vat.nabycie_odliczenie",
    )
