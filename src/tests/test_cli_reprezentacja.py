"""Klient wiersza poleceń dla reprezentacji i korekty VAT po utracie zwolnienia.

Skutek jest w bazie (wiersz faktury, wpis KPiR), a nie tylko w tekście wyjścia.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "1122003017"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _remanent(repo: Path) -> None:
    assert (
        _uruchom(
            repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-07-14",
            "--wartosc", "0", "--spis-pusty",
        )
        == 0
    )


def _faktura_zakupu(repo: Path) -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        cur = conn.execute(
            """
            INSERT INTO faktura_zakupu (
                nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
                data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
                netto, vat, brutto, waluta, sciezka_xml, zrodlo, status_walidacji_xsd
            ) VALUES ('ks-cli-1', 'FV/CLI/1', '1112223344', 'Restauracja Testowa', '1122003017',
                      '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                      '1000.00', '230.00', '1230.00', 'PLN', 'zakup.xml', 'ksef', 'ok')
            """
        )
        conn.commit()
        return db.wymagany_lastrowid(cur)
    finally:
        conn.close()


def _flaga(repo: Path, faktura_id: int) -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return conn.execute("SELECT reprezentacja FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0]
    finally:
        conn.close()


def test_kpir_reprezentacja_oznacza_i_cofa_flage_w_bazie(repo, capsys):
    _remanent(repo)
    faktura = _faktura_zakupu(repo)

    assert _uruchom(repo, "kpir", "reprezentacja", "--faktura-id", str(faktura)) == 0
    assert _flaga(repo, faktura) == 1
    assert "oznaczony jako reprezentacja" in capsys.readouterr().out

    assert _uruchom(repo, "kpir", "reprezentacja", "--faktura-id", str(faktura), "--cofnij") == 0
    assert _flaga(repo, faktura) == 0


def test_kpir_reprezentacja_brakujacej_faktury_zwraca_blad(repo, capsys):
    _remanent(repo)
    assert _uruchom(repo, "kpir", "reprezentacja", "--faktura-id", "999") == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_kpir_korekta_vat_bez_utraty_zwraca_blad_i_nic_nie_zapisuje(repo, capsys):
    _remanent(repo)
    assert _uruchom(repo, "kpir", "korekta-vat", "--rok", "2026") == 1
    assert "Nie ma czego korygować" in capsys.readouterr().out
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0
    finally:
        conn.close()
