"""`zdarzenia dodaj --rodzaj wykreslenie_krs` w wierszu poleceń: data idzie do dziennika,
a skrzynka pokazuje termin zgłoszenia do CRBR.

Regułę terminu liczy `uslugi.skrzynka` (14 dni roboczych od dnia wykreślenia, jak przy wpisie
i zbyciu). Wykreślenie 1.03.2027 (poniedziałek) daje termin 19.03.2027: 14 dni roboczych
2, 3, 4, 5, 8, 9, 10, 11, 12, 15, 16, 17, 18, 19 marca.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import NIP_TESTOWY_SPOLKA, kontekst_testowy


@pytest.fixture
def spolka(tmp_path: Path) -> inicjacja.WynikZalozenia:
    return inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu spółki", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka wykreślenia CLI",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )


def test_cli_wpisuje_wykreslenie_krs_i_skrzynka_pokazuje_termin_crbr(
    spolka, capsys: pytest.CaptureFixture[str]
) -> None:
    kod = main([
        "--config", str(spolka.plik_config),
        "zdarzenia", "dodaj", "--rodzaj", "wykreslenie_krs", "--data", "2027-03-01",
    ])

    assert kod == 0
    assert "Zapisano zdarzenie wykreslenie_krs z dnia 2027-03-01." in capsys.readouterr().out
    conn: sqlite3.Connection = db.polacz(spolka.sciezka_bazy)
    try:
        wpisy = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'podmiot.zdarzenie.wykreslenie_krs'"
        ).fetchall()
    finally:
        conn.close()
    assert [json.loads(str(w[0]))["data"] for w in wpisy] == ["2027-03-01"]

    kod = main(["--config", str(spolka.plik_config), "rozliczenie", "skrzynka", "--na-dzien", "2027-03-02"])

    linie = capsys.readouterr().out.splitlines()
    assert kod == 0
    indeks = next(
        i for i, linia in enumerate(linie) if "Zgłoszenie do CRBR po wykreśleniu z KRS z 2027-03-01" in linia
    )
    assert any("termin:" in linia for linia in linie[indeks : indeks + 4])

    cfg = core_config.wczytaj(sciezka_config=spolka.plik_config)
    conn = db.polacz(spolka.sciezka_bazy)
    try:
        terminy = [(t.data, t.opis) for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 3, 2))]
    finally:
        conn.close()
    assert (date(2027, 3, 19), "Zgłoszenie do CRBR po wykreśleniu z KRS z 2027-03-01") in terminy
