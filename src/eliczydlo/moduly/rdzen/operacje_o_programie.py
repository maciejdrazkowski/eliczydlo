"""Operacja ekranu „O programie”: odczyt wersji, miejsc i rozmiaru bazy. Niczego nie zapisuje."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_o_programie
from eliczydlo.moduly.rdzen.dane_o_programie import OProgramie, PokazOProgramie
from eliczydlo.operacje.deklaracja import Operacja, Skutek, WynikKarta

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaOProgramie = Operacja[PokazOProgramie, OProgramie, Never, Never]


def _zdanie_o_programie(w: OProgramie) -> str:
    return f"Program ma wersję {w.wersja}."


OPERACJE_O_PROGRAMIE: tuple[OperacjaOProgramie, ...] = (
    Operacja(
        klucz="rdzen.o_programie",
        nazwa="O programie",
        opis="Pokazuje wersję programu, folder danych, plik ustawień, folder logów i rozmiar bazy.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazOProgramie,
        wykonaj=usluga_o_programie.o_programie,
        pola=(),
        wynik=WynikKarta(_zdanie_o_programie),
        ekran="/o-programie",
    ),
)
