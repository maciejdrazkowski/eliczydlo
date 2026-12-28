"""Wybór prawa do odliczenia VAT z formularzy (CLI, okno, strona) dla nabyć z UE i importu usług.

Jedno miejsce dla tłumaczenia wyboru na prawo i proporcję, żeby WNT, import towarów
i import usług liczyły tak samo (reguła 4 `AGENTS.md`)."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import zegar
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import korekty_vat

#: Wybór prawa do odliczenia z formularzy. Tłumaczy go `prawo_do_odliczenia`.
ODLICZENIA = ("pelne", "pojazd-50", "proporcja-art90", "brak")

#: Wybory, które czytają proporcję art. 90 i przyjmują szacunek z ust. 8, gdy program proporcji nie zna.
_Z_PROPORCJA_SZACUNKOWA = ("pojazd-50", "proporcja-art90")


class Wybor(NamedTuple):
    """Wynik wyboru z formularza: prawo, proporcja i źródło proporcji (tylko przy częściowym) oraz udział pojazdu
    (tylko przy `pojazd-50`, `None` to udział 100 %). Udział zapisuje się przy wierszu, bo korekta roczna
    (art. 91 ust. 1) liczy od niego."""

    prawo: rv.PrawoDoOdliczenia | None
    proporcja: Decimal | None
    podstawa: rv.PodstawaCzesciowego | None
    udzial: Decimal | None


def dzisiaj() -> date:
    """Dzień dla bramki daty zapłaty: dzień z `core.zegar`. Testy zamrażają tę funkcję, a nie cały zegar programu,
    bo reszta testów zapłat i zapisów liczy daty względem tego samego zegara."""
    return zegar.teraz().date()


def data_zaplaty_nie_z_przyszlosci(dzien: date | None) -> date | None:
    """Data zapłaty nie może być późniejsza niż dziś (dzień z `core.zegar`), ani przy zakupie, ani przy sprzedaży na
    metodzie kasowej. Planowany termin to nie zapłata, więc odmowa: inaczej metoda kasowa odliczyłaby VAT przed zapłatą
    albo zapisała wpływ, którego jeszcze nie ma. WNT, import towarów, import usług, art. 17 i zapłaty z `uslugi.vat_kasowy`
    odmawiają tym samym kodem i tym samym zdaniem, przed zapisem."""
    if dzien is not None and dzien > dzisiaj():
        raise NieprawidloweDaneError(
            f"Data zapłaty {dzien.isoformat()} jest późniejsza niż dziś. Podaj dzień, w którym zapłacono, a gdy zapłaty "
            "jeszcze nie ma, zostaw pole puste. Nic nie zapisano.",
            kod="rejestr_vat.data_zaplaty_przyszla",
        )
    return dzien


def prawo_do_odliczenia(
    conn: sqlite3.Connection,
    wybor: str | None,
    rok: int,
    *,
    proporcja_szacunkowa: Decimal | None = None,
) -> Wybor:
    """Prawo, proporcja, źródło proporcji i udział zapisywane w rejestrze według wyboru z formularza.

    `pojazd-50` to udział z rejestru stawek (dziś połowa VAT, art. 86a ust. 1) razy proporcja art. 90 roku
    odliczenia, tak samo jak wpis pojazdu (`korekty_vat.odliczenie_pojazdu`), ze źródłem `pojazd_86a`.
    `proporcja-art90` to współczynnik z obrotu roku poprzedniego (`korekty_vat.proporcja_roku_albo_szacunek`,
    źródło `art90`). Źródło jest przy `czesciowe` i przy `proporcja-art90`, które wyszło 100 % albo 0 %; przy jawnym
    `pelne` i `brak` jest `None`, bo proporcji nie ma.

    Gdy program proporcji nie zna, oba wybory przyjmują proporcję wyliczoną szacunkowo, którą podaje człowiek
    w `proporcja_szacunkowa` (art. 90 ust. 8; przy `proporcja-art90` źródło `szacunek_ust8`), a bez niej
    odmawiają: program nie zgaduje. Przy znanej proporcji szacunkowa to odmowa, a przy `pelne` i `brak` też.
    """
    if proporcja_szacunkowa is not None and wybor not in _Z_PROPORCJA_SZACUNKOWA:
        raise NieprawidloweDaneError(
            "Proporcja szacunkowa dotyczy tylko prawa „pojazd-50” albo „proporcja-art90”. "
            "Usuń ją albo wybierz jedno z nich.",
            kod="rejestr_vat.proporcja_szacunkowa_bez_art90",
        )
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
            szacunek=proporcja_szacunkowa,
        )
        return Wybor(prawo, proporcja, "pojazd_86a" if prawo == "czesciowe" else None, udzial)
    if wybor == "proporcja-art90":
        proporcja_art90, zrodlo = korekty_vat.proporcja_roku_albo_szacunek(
            conn, rok, proporcja_szacunkowa, "rejestr_vat.nabycie_proporcja"
        )
        if proporcja_art90 == 1:
            return Wybor("pelne", None, zrodlo, None)
        if proporcja_art90 == 0:
            return Wybor("brak", None, zrodlo, None)
        return Wybor("czesciowe", proporcja_art90, zrodlo, None)
    raise NieprawidloweDaneError(
        f"Wybierz prawo do odliczenia VAT: {', '.join(ODLICZENIA)}. Brak wyboru to odmowa zapisu.",
        kod="rejestr_vat.nabycie_odliczenie",
    )
