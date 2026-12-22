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
    conn: sqlite3.Connection,
    wybor: str | None,
    rok: int,
    *,
    proporcja_szacunkowa: Decimal | None = None,
) -> tuple[rv.PrawoDoOdliczenia, Decimal | None]:
    """Prawo i proporcja zapisywane w rejestrze według wyboru z formularza.

    `pojazd-50` to połowa VAT z art. 86a ust. 1, mnożona przez proporcję z art. 90, gdy program ją zna
    (pojazd w użyciu mieszanym przy sprzedaży mieszanej). Bez proporcji zostaje sama połowa.
    `proporcja-art90` to współczynnik z obrotu roku poprzedniego (`korekty_vat.proporcja_roku`).
    Gdy program go nie ma (obrót zerowy albo poniżej 30 000 zł), podatnik przyjmuje proporcję
    wyliczoną szacunkowo (art. 90 ust. 8): podaje ją człowiek w `proporcja_szacunkowa`. Bez niej
    program odmawia: nie zgaduje. Gdy program zna proporcję, szacunkowa jest odmową, a nie cichym
    zastąpieniem.
    """
    if proporcja_szacunkowa is not None and wybor != "proporcja-art90":
        raise NieprawidloweDaneError(
            "Proporcja szacunkowa dotyczy tylko prawa do odliczenia „proporcja-art90”. "
            "Usuń ją albo wybierz to prawo.",
            kod="rejestr_vat.proporcja_szacunkowa_bez_art90",
        )
    if wybor == "pelne":
        return "pelne", None
    if wybor == "brak":
        return "brak", None
    if wybor == "pojazd-50":
        proporcja = korekty_vat.proporcja_roku(conn, rok).proporcja
        if proporcja is None:
            return "czesciowe", Decimal("0.5")
        udzial = Decimal("0.5") * proporcja
        if udzial == 0:
            return "brak", None
        return "czesciowe", udzial
    if wybor == "proporcja-art90":
        proporcja = korekty_vat.proporcja_roku(conn, rok).proporcja
        if proporcja is not None and proporcja_szacunkowa is not None:
            raise NieprawidloweDaneError(
                f"Za {rok} program zna proporcję z art. 90 ({proporcja}), więc proporcja szacunkowa "
                "nie jest potrzebna. Usuń ją.",
                kod="rejestr_vat.proporcja_szacunkowa_zbedna",
            )
        if proporcja is None:
            if proporcja_szacunkowa is None:
                raise NieprawidloweDaneError(
                    f"Za {rok} program nie ma proporcji z art. 90: obrót roku {rok - 1} jest zerowy albo "
                    "poniżej 30 000 zł. Wtedy podatnik przyjmuje proporcję wyliczoną szacunkowo "
                    "(art. 90 ust. 8): podaj ją jako proporcję szacunkową, np. 60 %, albo wybierz "
                    "pelne, pojazd-50 albo brak.",
                    kod="rejestr_vat.nabycie_proporcja",
                )
            if not Decimal("0") <= proporcja_szacunkowa <= Decimal("1"):
                raise NieprawidloweDaneError(
                    f"Proporcja szacunkowa {proporcja_szacunkowa} jest poza przedziałem 0–1 (0–100 %).",
                    kod="rejestr_vat.proporcja_szacunkowa_zakres",
                )
            proporcja = proporcja_szacunkowa
        if proporcja == 1:
            return "pelne", None
        if proporcja == 0:
            return "brak", None
        return "czesciowe", proporcja
    raise NieprawidloweDaneError(
        f"Wybierz prawo do odliczenia VAT: {', '.join(ODLICZENIA)}. Brak wyboru to odmowa zapisu.",
        kod="rejestr_vat.nabycie_odliczenie",
    )
