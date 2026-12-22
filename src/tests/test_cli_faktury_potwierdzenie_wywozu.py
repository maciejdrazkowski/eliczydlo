"""Eksport 0 EX do nabywcy z UE przez `faktury wystaw`: flaga `--potwierdzenie-wywozu`.

Art. 2 pkt 8 lit. a ustawy o VAT: program nie zgaduje miejsca wysyłki, więc 0 EX dla nabywcy z UE
wymaga potwierdzenia wywozu. Z flagą faktura przechodzi (wiersz w bazie z `potwierdzenie_wywozu = 1`),
bez flagi program odmawia przed rezerwacją numeru (w bazie nie ma żadnej faktury).

Dowody czytane z bazy SELECT-em, nie z komunikatu.
"""

from __future__ import annotations

import json
from pathlib import Path

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.test_cli_faktury_brak_id import jdg  # noqa: F401  (fixture JDG na KPiR z remanentem i rachunkiem)


def _wystaw_eksport(plik: Path, *dodatkowe: str) -> int:
    return main([
        "--config", str(plik), "faktury", "wystaw",
        "--rok", "2026",
        "--data", "2026-10-01",
        "--miejsce", "Warszawa",
        "--sprzedawca-adres-l1", "ul. Testowa 1",
        "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--nip", "123456789",
        "--nazwa", "Muster GmbH",
        "--adres-l1", "Hauptstr. 1",
        "--adres-l2", "10115 Berlin",
        "--nabywca-kraj", "DE",
        "--nabywca-rodzaj-id", "vat_ue",
        "--pozycja", "Towar:1:szt:1000,00:0 EX",
        "--tryb-vat", "vat",
        "--tryb", "offline",
        "--termin", "2026-10-15",
        # Znaczniki JST i GV bez wartości domyślnej: brak odpowiedzi to odmowa przed numerem (reguła 5).
        "--jst", "nie", "--gv", "nie",
        *dodatkowe,
    ])


def _liczba_faktur(plik: Path) -> int:
    conn = db.polacz(plik.parent / "dane" / "k.db")
    try:
        return conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]
    finally:
        conn.close()


def test_eksport_0_ex_do_nabywcy_z_ue_z_flaga_przechodzi_i_zapisuje_potwierdzenie(jdg, capsys):
    assert _wystaw_eksport(jdg, "--potwierdzenie-wywozu") == 0
    capsys.readouterr()

    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        wiersz = conn.execute(
            "SELECT nabywca_rodzaj_id, potwierdzenie_wywozu, brutto FROM faktura_sprzedazy"
        ).fetchone()
    finally:
        conn.close()
    # Ręcznie: 0 EX to 1000,00 zł bez VAT, więc brutto = netto = 1000,00 zł.
    assert tuple(wiersz) == ("vat_ue", 1, "1000.00")


def test_eksport_0_ex_do_nabywcy_z_ue_bez_flagi_odmawia_przed_numerem(jdg, capsys):
    assert _wystaw_eksport(jdg) != 0
    capsys.readouterr()

    assert _liczba_faktur(jdg) == 0


def test_plan_podobnej_nie_niesie_potwierdzenia_wywozu_i_zatwierdzenie_go_wymaga(jdg, capsys):
    """Plan „podobnej” z eksportu 0 EX do nabywcy z UE nie dziedziczy potwierdzenia wywozu: zatwierdzenie bez
    `--potwierdzenie-wywozu` odmawia przed numerem i nie zostawia faktury, a z flagą wystawia FV/2026/2 z potwierdzeniem.
    Ręcznie: 1000,00 zł netto, 0 EX, VAT 0,00 zł, brutto 1000,00 zł."""
    assert _wystaw_eksport(jdg, "--potwierdzenie-wywozu") == 0
    capsys.readouterr()
    assert main([
        "--config", str(jdg), "faktury", "podobna", "--faktura", "FV/2026/1",
        "--data", "2026-10-02", "--jst", "nie", "--gv", "nie",
    ]) == 0
    capsys.readouterr()

    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        pola, status = conn.execute("SELECT pola, status FROM plan_faktury").fetchone()
    finally:
        conn.close()
    assert json.loads(pola)["potwierdzenie_wywozu"] is False
    assert status == "czeka"

    assert main([
        "--config", str(jdg), "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-10-02", "--tryb", "offline",
    ]) != 0
    capsys.readouterr()
    assert _liczba_faktur(jdg) == 1

    assert main([
        "--config", str(jdg), "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-10-02", "--tryb", "offline", "--potwierdzenie-wywozu",
    ]) == 0
    capsys.readouterr()

    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        wiersz = conn.execute(
            "SELECT numer, potwierdzenie_wywozu FROM faktura_sprzedazy WHERE numer = 'FV/2026/2'"
        ).fetchone()
    finally:
        conn.close()
    assert tuple(wiersz) == ("FV/2026/2", 1)
