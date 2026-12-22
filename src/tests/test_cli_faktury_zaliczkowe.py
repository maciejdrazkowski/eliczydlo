"""Faktury zaliczkowe przez wiersz polecenia na spółce z o.o.

`faktury zaliczka` i `faktury rozliczenie` idą tą samą drogą co okno i strona (adapter
`klienci.polecenia.wystaw_zaliczke_lub_rozliczenie`). Odmowy KPiR dla spółki już nie ma;
dekret ZAL i ROZ sprawdzają `tests/test_zaliczki_spolka.py`. Tutaj zostaje to, że rozliczenie
z nieistniejącą zaliczką nie rezerwuje numeru."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.test_cli_faktury_wystaw_spolka import spolka  # noqa: F401  (fixture spółki)

_WSPOLNE = (
    "--rok", "2027",
    "--data", "2027-03-10",
    "--miejsce", "Warszawa",
    "--sprzedawca-adres-l1", "ul. Testowa 1",
    "--sprzedawca-adres-l2", "00-001 Testowo",
    "--nip", "1111111111",
    "--nazwa", "Nabywca Testowy",
    "--adres-l1", "ul. Nabywcy 5",
    "--adres-l2", "00-002 Testowo",
    "--pozycja", "Projekt:1:szt:3000.00:23",
    "--tryb-vat", "vat",
)


def _ile(plik: Path, tabela: str) -> int:
    conn = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0])
    finally:
        conn.close()


def test_rozliczenie_na_spolce_nie_rezerwuje_numeru(spolka, capsys):
    kod = main(["--config", str(spolka), "faktury", "rozliczenie", *_WSPOLNE, "--zaliczka", "ZAL/2027/1"])
    assert kod == 1
    assert "Nie ma faktury zaliczkowej ZAL/2027/1" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 0


def test_zaliczka_bez_daty_otrzymania_odmawia_przed_numerem(spolka, capsys):
    """Data otrzymania zapłaty to P_6 zaliczki i nie ma wartości zastępczej: bez niej argparse odmawia."""
    with pytest.raises(SystemExit) as blad:
        main(["--config", str(spolka), "faktury", "zaliczka", *_WSPOLNE, "--kwota-zaplaty", "1230.00", "--stawka", "23"])
    assert blad.value.code == 2
    assert "--data-otrzymania" in capsys.readouterr().err
    assert _ile(spolka, "faktura_sprzedazy") == 0
