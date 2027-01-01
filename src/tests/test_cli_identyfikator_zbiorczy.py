"""`ksef identyfikator-zbiorczy` (art. 108g ust. 1 ustawy o VAT) przez `main(argv)`.

Testy odmów idą przed jakimkolwiek połączeniem z KSeF: zestaw z dwoma dostawcami albo jedną fakturą
kończy się komunikatem i kodem 1, a środowisko różne od configu bez `--potwierdzam-srodowisko`
kończy się odmową przed otwarciem sesji. Skutek sprawdzany jest na wyjściu i w bazie (brak wierszy).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

_NIP_DOSTAWCY = "1111111111"
_NIP_INNEGO = "2222222222"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zasiej_faktury(repo: Path, dostawcy: list[str]) -> list[int]:
    """Faktury zakupu z KSeF, po jednej na każdego dostawcę z listy. Zwraca ich id."""
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    for numer, nip in enumerate(dostawcy, start=1):
        conn.execute(
            """
            INSERT INTO faktura_zakupu
                (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
                 nabywca_nip, data_wystawienia, data_przyjecia_ksef,
                 data_nadania_numeru, data_trwalego_zapisu, waluta,
                 netto, vat, brutto,
                 sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
            VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, '2027-03-02',
                    '2027-03-02T10:00:00Z', '2027-03-02T10:00:00Z',
                    '2027-03-02T10:00:00Z', 'PLN', '15000.00', '0.00', '18450.00',
                    'x.xml', 'hash', 'ok')
            """,
            (f"KSEF-{numer}", f"FZ/{numer}", nip, NIP_TESTOWY),
        )
    conn.commit()
    ids = [w[0] for w in conn.execute("SELECT id FROM faktura_zakupu ORDER BY id").fetchall()]
    conn.close()
    return ids


def _liczba_czlonkow(repo: Path) -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return conn.execute("SELECT COUNT(*) FROM ksef_identyfikator_zbiorczy").fetchone()[0]
    finally:
        conn.close()


def test_dwoch_dostawcow_odmawia_przed_wyslaniem(repo, capsys):
    ids = _zasiej_faktury(repo, [_NIP_DOSTAWCY, _NIP_INNEGO])

    kod = _uruchom(repo, "ksef", "identyfikator-zbiorczy", "--faktura", str(ids[0]), "--faktura", str(ids[1]))

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie
    assert "jeden sprzedawca" in wyjscie
    assert "Identyfikator zbiorczy KSeF:" not in wyjscie
    assert _liczba_czlonkow(repo) == 0


def test_jedna_faktura_odmawia_przed_wyslaniem(repo, capsys):
    ids = _zasiej_faktury(repo, [_NIP_DOSTAWCY])

    kod = _uruchom(repo, "ksef", "identyfikator-zbiorczy", "--faktura", str(ids[0]))

    assert kod == 1
    assert "co najmniej dwóch faktur" in capsys.readouterr().out


def test_srodowisko_inne_niz_config_wymaga_potwierdzenia(repo, capsys):
    ids = _zasiej_faktury(repo, [_NIP_DOSTAWCY, _NIP_DOSTAWCY])

    kod = _uruchom(
        repo,
        "ksef",
        "identyfikator-zbiorczy",
        "--faktura",
        str(ids[0]),
        "--faktura",
        str(ids[1]),
        "--srodowisko",
        "prod",
    )

    assert kod != 0
    assert "Identyfikator zbiorczy KSeF:" not in capsys.readouterr().out
    assert _liczba_czlonkow(repo) == 0
