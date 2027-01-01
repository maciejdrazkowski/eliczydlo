"""Przelew za kilka faktur jednego dostawcy na liście „Do zapłaty” (art. 108g ustawy o VAT).

Testy jadą przez `main(argv)`, czyli tą samą drogą co właściciel. Przypadek z zlecenia: trzy faktury
zakupu KSeF od jednego dostawcy płacone razem. Gdy identyfikator zbiorczy jest w bazie, tytuł go niesie.
Gdy go nie ma, tytuł wymienia numery KSeF i wskazuje polecenie, które go pobierze.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

_NIP_DOSTAWCY = "1111111111"
_IDENTYFIKATOR = "1111111111-IZ202703-65ED02180000-E7"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zasiej_faktury(repo: Path, numery: list[str]) -> None:
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    for numer in numery:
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
            (f"KSEF-{numer}", numer, _NIP_DOSTAWCY, NIP_TESTOWY),
        )
    conn.commit()
    conn.close()


def _zapisz_czlonkow(repo: Path, numery: list[str]) -> None:
    conn = db.polacz(repo / "dane" / "k.db")
    conn.executemany(
        "INSERT INTO ksef_identyfikator_zbiorczy (identyfikator, nr_ksef) VALUES (?, ?)",
        [(_IDENTYFIKATOR, f"KSEF-{numer}") for numer in numery],
    )
    conn.commit()
    conn.close()


def test_trzy_faktury_jednego_dostawcy_bez_identyfikatora_niosa_numery_i_polecenie(repo, capsys):
    _zasiej_faktury(repo, ["FZ/1", "FZ/2", "FZ/3"])

    assert _uruchom(repo, "kontrahenci", "do-zaplaty") == 0

    wyjscie = capsys.readouterr().out
    assert "Przelew za kilka faktur jednego dostawcy" in wyjscie
    assert f"dostawca NIP {_NIP_DOSTAWCY}: tytuł przelewu: Za faktury KSeF: KSEF-FZ/1; KSEF-FZ/2; KSEF-FZ/3" in wyjscie
    assert "ksef pull" in wyjscie


def test_z_identyfikatorem_zbiorczym_tytul_go_podaje(repo, capsys):
    numery = ["FZ/1", "FZ/2", "FZ/3"]
    _zasiej_faktury(repo, numery)
    _zapisz_czlonkow(repo, numery)

    assert _uruchom(repo, "kontrahenci", "do-zaplaty") == 0

    wyjscie = capsys.readouterr().out
    assert f"tytuł przelewu: Identyfikator zbiorczy KSeF {_IDENTYFIKATOR}" in wyjscie
    assert "Za faktury KSeF" not in wyjscie


def test_jedna_faktura_nie_dostaje_tytulu_zbiorczego(repo, capsys):
    _zasiej_faktury(repo, ["FZ/1"])

    assert _uruchom(repo, "kontrahenci", "do-zaplaty") == 0

    assert "Przelew za kilka faktur" not in capsys.readouterr().out


def test_zaplata_nieustalona_nie_pisze_o_braku_numeru_ksef(repo, capsys):
    """Faktura 18 450 EUR z numerem KSeF, zapłacona z rachunku w PLN bez kursu: wydruk mówi, że zapłaty nie
    ustalono, a nie „numer KSeF: brak”. Numer KSeF jest w bazie."""
    _zasiej_faktury(repo, ["FZ/EUR/1"])
    conn = db.polacz(repo / "dane" / "k.db")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE numer_faktury = 'FZ/EUR/1'")
    conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
             hash_pozycji, faktura_zakupu_id)
        VALUES ('RACHUNEK-TESTOWY-PLN', '2027-03-10', '-18450.00', 'przelew', 'wyciag-fikcyjny.csv', 'csv',
                'h-eur-cli-1', (SELECT id FROM faktura_zakupu WHERE numer_faktury = 'FZ/EUR/1'))
        """
    )
    conn.commit()
    conn.close()

    assert _uruchom(repo, "kontrahenci", "do-zaplaty") == 0

    wyjscie = capsys.readouterr().out
    assert "    nie ustalono zapłaty: tytuł przelewu nie jest podany" in wyjscie
    assert "numer KSeF: brak" not in wyjscie
