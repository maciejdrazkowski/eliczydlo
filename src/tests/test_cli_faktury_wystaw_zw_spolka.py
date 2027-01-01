"""Faktura zwolniona z VAT (art. 113 ustawy o VAT) na spółce z o.o. — przez CLI.

Spółka ma kartotekę statusu VAT `zwolniony` od 1 stycznia 2027 r. (`vat-spolki
ustal`, migracja 0093). Ta sama predykat, którym działa JDG, decyduje o limicie:
program nie ma osobnej ścieżki dla spółki.

1. Faktura zw w granicy limitu księguje się w księgach rachunkowych: dekret
   zbilansowany (Wn = Ma), bez konta VAT należnego (zw ma VAT = 0, wiersz wypada).
2. Faktura zw ponad limit (art. 113 ust. 5) jest odmówiona przed rezerwacją
   numeru: w bazie nie ma nowej faktury ani dekretu.

Liczby: rejestr 239 000,00 zł netto (sprzedaż 5 sierpnia 2027 r.), limit 240 000,00 zł.
Faktura 1 000,00 zł mieści się (razem 240 000,00 zł, granica, nie przekroczenie).
Faktura 2 000,00 zł przekracza (razem 241 000,00 zł).

Dowody czytane z bazy SELECT-em, nie z komunikatu.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_IBAN_WLASNY = "PL61109010140000071219812874"
_NIP_NABYWCY = "1111111111"
_DATA_ZW = "2027-09-10"
_TERMIN = "2027-10-10"
_SPRZEDAZ_Z_REJESTRU = "239000.00"


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main(["--config", str(plik), "ksiegi", "okres", "otworz",
                 "--nazwa", "2027", "--od", _START.isoformat(),
                 "--do", _KONIEC.isoformat()]) == 0
    main(["--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", _START.isoformat()])
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej",
                 "--od", _START.isoformat()]) == 0
    assert main(["--config", str(plik), "bank", "rachunek", "dodaj", "--waluta", "PLN",
                 "--nazwa", "Testowa sp. z o.o.",
                 "--iban", _IBAN_WLASNY, "--domyslny"]) == 0
    assert main(["--config", str(plik), "vat-spolki", "ustal",
                 "--od", _START.isoformat(),
                 "--status-vat", "zwolniony",
                 "--podstawa", "zwolnienie z art. 113 od początku roku"]) == 0
    _zasiej_sprzedaz_z_rejestru(plik)
    return plik


def _zasiej_sprzedaz_z_rejestru(plik: Path) -> None:
    """Sprzedaż 239 000,00 zł netto w rejestrze VAT, tuż pod limitem. Ta sama
    droga co w teście JDG (`test_cli_faktury_wystaw_odmowa_limitu_vat.py`)."""
    conn: sqlite3.Connection = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        faktura_id = _dodaj_fakture_sprzedazy(
            conn,
            numer="FV/2027/1",
            data="2027-08-05",
            pozycje=(("23", _SPRZEDAZ_Z_REJESTRU, "0.00"),),
        )
        rv.zasilanie_sprzedaz(conn, faktura_id)
    finally:
        conn.close()


def _baza(plik: Path) -> sqlite3.Connection:
    return db.polacz(plik.parent / "dane" / "eliczydlo.db")


def _wystaw_zw(plik: Path, netto: str) -> int:
    return main([
        "--config", str(plik), "faktury", "wystaw",
        "--rok", "2027",
        "--data", _DATA_ZW,
        "--miejsce", "Gdańsk",
        "--sprzedawca-adres-l1", "ul. Testowa 1",
        "--sprzedawca-adres-l2", "80-000 Gdańsk",
        "--nip", _NIP_NABYWCY,
        "--nazwa", "Kontrahent Testowy",
        "--adres-l1", "ul. Nabywcy 2",
        "--adres-l2", "80-002 Gdańsk",
        "--pozycja", f"Usługa zwolniona:1:szt:{netto}:zw",
        "--jst", "nie", "--gv", "nie", "--tryb-vat", "zwolniony_113",
        "--tryb", "offline",
        "--awaria", "niedostepnosc",
        "--termin", _TERMIN,
    ])


def test_zw_w_granicy_limitu_ksiegowana_z_wn_rownym_ma(spolka: Path, capsys) -> None:
    """Dowód 1: zw spółki w granicy limitu daje dekret zbilansowany. Zw ma VAT
    0,00, więc wiersz VAT należnego wypada; zostają należność (Wn) i przychód (Ma)
    na tę samą kwotę brutto = netto."""
    assert _wystaw_zw(spolka, "1000.00") == 0
    capsys.readouterr()

    conn = _baza(spolka)
    try:
        assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 1
        zapisy = conn.execute(
            "SELECT z.konto_numer, z.strona, z.kwota_grosze FROM zapis z "
            "JOIN dekret d ON d.id = z.dekret_id"
        ).fetchall()
    finally:
        conn.close()

    wn = sum(kwota for _, strona, kwota in zapisy if strona == "Wn")
    ma = sum(kwota for _, strona, kwota in zapisy if strona == "Ma")
    assert wn == ma == 100_000, "dekret zw spółki musi być zbilansowany na 1 000,00 zł"
    assert {konto for konto, strona, _ in zapisy if strona == "Ma"} == {"700"}
    assert all(konto != "221" for konto, _, _ in zapisy), (
        "zw nie niesie VAT należnego: konto 221 nie może mieć zapisu"
    )


def test_zw_dla_nabywcy_z_ue_wystawia_z_ostrzezeniem_w_cli(spolka: Path, capsys) -> None:
    """Zwolnienie z art. 113 dla nabywcy z numerem VAT UE: faktura się wystawia, a wiersz poleceń
    pokazuje ostrzeżenie, że program nie odróżnia towaru od usługi. Usługa dla podatnika z UE ma
    miejsce świadczenia w jego państwie (art. 28b ust. 1 ustawy o VAT), więc wtedy właściwa jest
    stawka np. Baza: faktura i dekret zapisane jak zwykła zw."""
    kod = main([
        "--config", str(spolka), "faktury", "wystaw",
        "--rok", "2027",
        "--data", _DATA_ZW,
        "--miejsce", "Gdańsk",
        "--sprzedawca-adres-l1", "ul. Testowa 1",
        "--sprzedawca-adres-l2", "80-000 Gdańsk",
        "--nip", "123456789",
        "--nabywca-kraj", "DE",
        "--nabywca-rodzaj-id", "vat_ue",
        "--nazwa", "Kontrahent Niemiecki",
        "--adres-l1", "Hauptstr. 2",
        "--adres-l2", "10115 Berlin",
        "--pozycja", "Usługa zwolniona:1:szt:1000.00:zw",
        "--jst", "nie", "--gv", "nie", "--tryb-vat", "zwolniony_113",
        "--tryb", "offline",
        "--awaria", "niedostepnosc",
        "--termin", _TERMIN,
    ])

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "UWAGA VAT UE" in wydruk
    assert "art. 28b ust. 1" in wydruk
    assert "Wystawiono fakturę" in wydruk

    conn = _baza(spolka)
    try:
        assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 1
    finally:
        conn.close()


def test_zw_ponad_limit_odmawia_przed_numerem_i_dekretem(spolka: Path, capsys) -> None:
    """Dowód 2: zw ponad limit (art. 113 ust. 5) kończy się kodem 1 i komunikatem
    na terminalu. Baza: zostaje faktura zasiewu, nie powstaje nowa faktura (numer
    nie zarezerwowany), nie powstaje dekret."""
    kod = _wystaw_zw(spolka, "2000.00")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD: Ta sprzedaż przekroczyłaby limit zwolnienia z VAT" in wydruk
    assert "241000,00 z 240000,00 zł" in wydruk
    assert "Wystawiono fakturę" not in wydruk

    conn = _baza(spolka)
    try:
        assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 1
        assert conn.execute("SELECT MAX(nr_w_roku) FROM faktura_sprzedazy").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == 0
    finally:
        conn.close()
