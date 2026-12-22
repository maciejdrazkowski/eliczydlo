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

#: Wybory, które czytają proporcję art. 90 i przyjmują szacunek z ust. 8, gdy program proporcji nie zna.
_Z_PROPORCJA_SZACUNKOWA = ("pojazd-50", "proporcja-art90")


def prawo_do_odliczenia(
    conn: sqlite3.Connection,
    wybor: str | None,
    rok: int,
    *,
    proporcja_szacunkowa: Decimal | None = None,
) -> tuple[rv.PrawoDoOdliczenia, Decimal | None, rv.PodstawaCzesciowego | None]:
    """Prawo, proporcja i źródło proporcji zapisywane w rejestrze według wyboru z formularza.

    Źródło jest tylko przy `czesciowe`; przy `pelne` i `brak` jest `None`. Proporcję z art. 90 i jej źródło daje
    `korekty_vat.proporcja_art90_albo_szacunek`, ta sama funkcja co przy wpisie pojazdu.
    `pojazd-50` to połowa VAT z art. 86a ust. 1 (`pojazd_86a`), mnożona przez proporcję, gdy program ją zna.
    Gdy program proporcji nie zna, zostaje sama połowa.
    `proporcja-art90` to współczynnik z obrotu roku poprzedniego (`art90`). Gdy program go nie ma (obrót
    mieszany poniżej 30 000 zł albo brak obrotu), podatnik przyjmuje proporcję wyliczoną szacunkowo (art. 90
    ust. 8): podaje ją człowiek w `proporcja_szacunkowa` (`szacunek_ust8`). Bez niej program odmawia: nie zgaduje.
    Gdy program zna proporcję, szacunkowa jest odmową, a nie cichym zastąpieniem: art. 90 ust. 9 (obrót
    niereprezentatywny) program nie obsługuje.
    Ta sama reguła dla `pojazd-50` i `proporcja-art90`: gdy sprzedaż roku poprzedniego ma „np I” obok zwolnionej
    (`korekty.np_bez_wskazania`), szacunek podatnika jest proporcją, a bez niego odmowa mówi, co podać.
    """
    if proporcja_szacunkowa is not None and wybor not in _Z_PROPORCJA_SZACUNKOWA:
        raise NieprawidloweDaneError(
            "Proporcja szacunkowa dotyczy tylko prawa „pojazd-50” albo „proporcja-art90”. "
            "Usuń ją albo wybierz jedno z nich.",
            kod="rejestr_vat.proporcja_szacunkowa_bez_art90",
        )
    if wybor == "pelne":
        return "pelne", None, None
    if wybor == "brak":
        return "brak", None, None
    if wybor == "pojazd-50":
        wyliczona = korekty_vat.proporcja_art90_albo_szacunek(conn, rok, proporcja_szacunkowa)
        if wyliczona is None:
            return "czesciowe", Decimal("0.5"), "pojazd_86a"
        udzial = Decimal("0.5") * wyliczona[0]
        if udzial == 0:
            return "brak", None, None
        return "czesciowe", udzial, "pojazd_86a"
    if wybor == "proporcja-art90":
        wyliczona = korekty_vat.proporcja_art90_albo_szacunek(conn, rok, proporcja_szacunkowa)
        if wyliczona is None:
            raise NieprawidloweDaneError(
                f"Za {rok} program nie ma proporcji z art. 90: obrót roku {rok - 1} jest zerowy albo "
                "poniżej 30 000 zł. Wtedy podatnik przyjmuje proporcję wyliczoną szacunkowo "
                "(art. 90 ust. 8): podaj ją jako proporcję szacunkową, np. 60 %, albo wybierz "
                "pelne, pojazd-50 albo brak.",
                kod="rejestr_vat.nabycie_proporcja",
            )
        proporcja, podstawa = wyliczona
        if proporcja == 1:
            return "pelne", None, None
        if proporcja == 0:
            return "brak", None, None
        return "czesciowe", proporcja, podstawa
    raise NieprawidloweDaneError(
        f"Wybierz prawo do odliczenia VAT: {', '.join(ODLICZENIA)}. Brak wyboru to odmowa zapisu.",
        kod="rejestr_vat.nabycie_odliczenie",
    )
