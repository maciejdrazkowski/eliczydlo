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


def test_zaliczka_offline_z_awaria_przekazuje_przypadek_do_uslugi(spolka, monkeypatch):
    """`--tryb offline --awaria komunikat` nie może zostać zwykłym offline24: przy komunikacie o awarii
    faktury nie przesyła się do KSeF (art. 106nha pkt 2). Test sprawdza przekazanie przypadek do usługi:
    szpieg zapisuje argumenty i kończy wołanie wyjątkiem, bo do zapisu tu nie dochodzi."""
    from eliczydlo.klienci import polecenia as klienci_polecenia

    wolania: list[dict] = []

    def szpieg(*_args, **kwargs):
        wolania.append(kwargs)
        raise RuntimeError("szpieg")

    monkeypatch.setattr(klienci_polecenia, "wystaw_zaliczke_lub_rozliczenie", szpieg)
    with pytest.raises(RuntimeError, match="szpieg"):
        main([
            "--config", str(spolka), "faktury", "zaliczka", *_WSPOLNE,
            "--kwota-zaplaty", "1230.00", "--stawka", "23", "--data-otrzymania", "2027-03-10",
            "--tryb", "offline", "--awaria", "komunikat",
        ])
    assert len(wolania) == 1
    assert wolania[0]["tryb"] == "offline"
    assert wolania[0]["offline_przypadek"] == "komunikat"


def test_rozliczenie_okresowe_bez_data_sprzedazy_odmawia_przed_numerem(spolka, capsys):
    """Usługa okresowa na ROZ bez jawnej --data-sprzedazy to odmowa przed numerem: koniec okresu (art. 14 ust. 1e
    PIT) nie jest data wystawienia, a program nie zgaduje jej. Bez poprawki argparse nie zna flagi (kod 2)."""
    kod = main(["--config", str(spolka), "faktury", "rozliczenie", *_WSPOLNE, "--zaliczka", "ZAL/2027/1", "--usluga-okresowa"])
    assert kod == 1
    assert "jawnej --data-sprzedazy" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 0
