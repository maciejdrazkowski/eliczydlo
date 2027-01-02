"""Operacja eksportu dziennika zdarzeń firmy do pliku `dziennik.jsonl`."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_eksport_historii
from eliczydlo.moduly.rdzen.usluga_eksport_historii import EksportHistorii
from eliczydlo.operacje.deklaracja import Operacja, Skutek, WynikPlik
from eliczydlo.silnik.pliki import Plik

# Dziennik rośnie z każdą zmianą firmy, ale eksport ma zmieścić się w pamięci przy pobraniu, jak kopia bazy.
LIMIT_EKSPORTU_BAJTOW = 256 * 1024 * 1024

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaEksportu = Operacja[EksportHistorii, Plik, Never, Never]

OPERACJE_EKSPORTU_HISTORII: tuple[OperacjaEksportu, ...] = (
    Operacja(
        klucz="rdzen.historia_eksport",
        nazwa="Eksport dziennika",
        opis="Zapisuje cały dziennik zdarzeń firmy do pliku dziennik.jsonl, jeden wpis w wierszu, rosnąco po numerze.",
        skutek=Skutek.ODCZYT,
        polecenie=EksportHistorii,
        wykonaj=usluga_eksport_historii.eksport_historii,
        pola=(),
        wynik=WynikPlik(limit_bajtow=LIMIT_EKSPORTU_BAJTOW),
    ),
)
