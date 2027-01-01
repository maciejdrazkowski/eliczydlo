"""Plan „wystaw podobną” pyta o odpowiedzi JST i GV (Podmiot3) zamiast przepisywać je ze starej faktury.

W starym XML program wpisywał „nie” bez pytania, więc odpowiedź z faktury źródłowej nie jest dowodem. Plan bez
odpowiedzi człowieka odmawia PRZED numerem i PRZED zapisem planu (kod `kartoteka.znaczniki_brak`). Odpowiedź „tak”
przechodzi do faktury z Podmiot3 z właściwą rolą: 8 dla JST, 10 dla członka grupy VAT.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury.model import DaneFaktury
from eliczydlo.uslugi import kartoteka as uslugi_kartoteka
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot

# Fikstury i pomocnicze CLI z `test_kartoteka`: ta sama konfiguracja i baza co reszta planów.
from tests.test_kartoteka import (  # noqa: F401
    NIP_NABYWCY,
    _baza_do_wystawienia,
    _uruchom,
    _zapytaj,
    conn,
    repo,
)


def _podobna(repo: Path, *dodatkowe: str) -> int:
    return _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", *dodatkowe)


def _faktura_z_planu_odtworzona(repo: Path, faktura_id: int) -> DaneFaktury:
    """Faktura z planu odtworzona z XML zapisanego w bazie: ten sam dowód, co wysyłka niesie w treści."""
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    oznacz_podmiot(polaczenie)
    try:
        return faktury_odtworz.odtworz_z_bazy(polaczenie, faktura_id)
    finally:
        polaczenie.close()


def test_plan_podobnej_bez_odpowiedzi_odmawia_kodem_przed_zrodlem(conn):
    """Brak odpowiedzi to odmowa z kodem, zanim program sięgnie po źródło: w tej bazie faktury FV/2026/1 nie ma,
    więc gdyby odpowiedź nie była sprawdzana pierwsza, błąd brzmiałby „Nie ma faktury”."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kartoteka.plan_podobnej(
            conn, numer_zrodlowy="FV/2026/1",
            data_wystawienia=date(2026, 8, 1), data_sprzedazy=date(2026, 8, 1),
            jst=None, jst_nip=None, jst_nazwa=None, gv=False, gv_nip=None, gv_nazwa=None,
            kontekst=kontekst_testowy("podobna"),
        )
    assert blad.value.kod == "kartoteka.znaczniki_brak"
    assert conn.execute("SELECT count(*) FROM plan_faktury").fetchone()[0] == 0


def test_stara_faktura_z_nie_bez_odpowiedzi_odmawia_bez_planu_i_numeru(repo, capsys):
    """Faktura źródłowa ma JST i GV „nie” w XML, ale pytanie zostaje: bez odpowiedzi nie ma planu ani nowego numeru."""
    _baza_do_wystawienia(repo, capsys)

    assert _podobna(repo) == 1
    assert "jednostki podrzędnej JST" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT id FROM plan_faktury") == []
    assert len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy")) == 1


def test_podobna_z_jst_tak_daje_w_fakturze_podmiot3_z_rola_8(repo, capsys):
    _baza_do_wystawienia(repo, capsys)
    assert _podobna(
        repo, "--jst", "tak", "--jst-nip", "1234563218", "--jst-nazwa", "Gmina Testowa", "--gv", "nie",
    ) == 0
    capsys.readouterr()

    pola = json.loads(_zapytaj(repo, "SELECT pola FROM plan_faktury")[0]["pola"])
    assert (pola["jst"], pola["jst_nip"], pola["jst_nazwa"]) == (True, "1234563218", "Gmina Testowa")
    assert (pola["gv"], pola["gv_nip"], pola["gv_nazwa"]) == (False, None, None)

    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    ) == 0
    capsys.readouterr()
    dane = _faktura_z_planu_odtworzona(repo, 2)
    assert dane.jst is True and dane.gv is False
    assert [(p.rola, p.nip, p.nazwa) for p in dane.podmiot3] == [(8, "1234563218", "Gmina Testowa")]


def test_podobna_z_gv_tak_daje_w_fakturze_podmiot3_z_rola_10(repo, capsys):
    _baza_do_wystawienia(repo, capsys)
    assert _podobna(
        repo, "--jst", "nie", "--gv", "tak", "--gv-nip", "1234567890", "--gv-nazwa", "Członek Grupy Sp. z o.o.",
    ) == 0
    capsys.readouterr()

    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    ) == 0
    capsys.readouterr()
    dane = _faktura_z_planu_odtworzona(repo, 2)
    assert dane.gv is True and dane.jst is False
    assert [(p.rola, p.nip, p.nazwa) for p in dane.podmiot3] == [(10, "1234567890", "Członek Grupy Sp. z o.o.")]


def test_podobna_gv_tak_z_nip_nabywcy_odmawia_bez_planu(repo, capsys):
    """Przy GV nabywcą jest grupa VAT: członek z NIP nabywcy to odmowa przed planem, a nie błąd przy wysyłce."""
    _baza_do_wystawienia(repo, capsys)
    assert _podobna(
        repo, "--jst", "nie", "--gv", "tak", "--gv-nip", NIP_NABYWCY, "--gv-nazwa", "Członek",
    ) == 1
    assert "NIP członka nie może być NIP nabywcy" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT id FROM plan_faktury") == []


def test_podobna_jst_tak_bez_nip_odmawia_bez_planu(repo, capsys):
    _baza_do_wystawienia(repo, capsys)
    assert _podobna(repo, "--jst", "tak", "--gv", "nie") == 1
    assert "ODMOWA" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT id FROM plan_faktury") == []
