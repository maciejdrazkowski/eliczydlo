"""Faktury zaliczkowe przez wiersz polece\u0144 na sp\u00f3\u0142ce z o.o.: odmowa przed numeracj\u0105.

`faktury zaliczka` i `faktury rozliczenie` id\u0105 t\u0105 sam\u0105 drog\u0105 co okno i strona (adapter
`klienci.polecenia.wystaw_zaliczke_lub_rozliczenie`). Sp\u00f3\u0142ka nie ma dekretacji zaliczek, wi\u0119c
odmowa pada PRZED rezerwacj\u0105 numeru i wysy\u0142k\u0105. Dow\u00f3d czyta baz\u0119 SELECT-em po odmowie."""

from __future__ import annotations

from pathlib import Path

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


def test_zal_na_spolce_odmawia_przed_numeracja(spolka, capsys):
    kod = main(
        ["--config", str(spolka), "faktury", "zaliczka", *_WSPOLNE, "--kwota-zaplaty", "1230.00", "--stawka", "23"]
    )
    assert kod == 1
    assert "tylko w KPiR" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 0
    assert _ile(spolka, "kpir_wpis") == 0


def test_rozliczenie_na_spolce_nie_rezerwuje_numeru(spolka, capsys):
    kod = main(["--config", str(spolka), "faktury", "rozliczenie", *_WSPOLNE, "--zaliczka", "ZAL/2027/1"])
    assert kod == 1
    assert "Nie ma faktury zaliczkowej ZAL/2027/1" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 0
