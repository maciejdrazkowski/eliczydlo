"""CLI `place pit11-pobierz`: kopia wystawionego PIT-11 osoby do wskazanego pliku.

Test od strony właściciela: polecenie przez `main(argv)`, skutek w pliku (bajty równe wystawionej informacji,
skrót zgodny z rejestrem) albo w komunikacie odmowy. Wystawienie idzie przez usługę, jak w testach PIT-11.
Dane fikcyjne: PESEL pracownika z testów listy płac, PESEL-e z poprawną sumą kontrolną.
"""

from __future__ import annotations

import hashlib
import io
from datetime import date
from pathlib import Path

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_place_pit11 import KATALOG_XSD, PESEL_PRACOWNIK, _adres_pracownika, _zatwierdzona_lista_pracownika

PESEL_SPOZA_KARTOTEKI = "85020212343"  # 1985-02-02, nie ma go w kartotece tego testu
_DZIS_PO_ROKU = date(2027, 1, 15)


def _config(tmp_path: Path) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text(
        "[firma]\n"
        'nazwa = "Testowa Spółka"\n'
        f'nip = "{NIP_TESTOWY}"\n'
        'forma_prawna = "sp_zoo"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        f"[sciezki]\nbaza_danych = \"test.db\"\neksport = \"eksport\"\nbiezace = \"biezace\"\nxsd = '{KATALOG_XSD}'\n"
        "[baza]\nmigracja_przy_starcie = true\n"
        '[sekrety]\nzrodlo = "dpapi"\n'
        '[harmonogram]\nsystem = "schtasks"\n',
        encoding="utf-8",
        newline="\n",
    )
    return plik


def _wystaw_pit11(tmp_path: Path, plik: Path) -> tuple[bytes, str]:
    """Wystawia PIT-11 za 2026 dla pracownika z zatwierdzoną wypłatą; zwraca bajty i skrót z rejestru."""
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        kontekst = kontekst_testowy(reason="zasiew CLI PIT-11")
        _zatwierdzona_lista_pracownika(cfg, conn, kontekst)
        _adres_pracownika(cfg, conn, kontekst)
        wynik = uslugi_place.wystaw_pit11(
            cfg,
            conn,
            kontekst=kontekst,
            rok=2026,
            katalog=cfg.sciezka("biezace") / "2026" / "pit11",
            pesel=PESEL_PRACOWNIK,
            dzis=_DZIS_PO_ROKU,
        ).wyniki[0]
    finally:
        conn.close()
    return wynik.sciezka.read_bytes(), wynik.sha256


def test_cli_pit11_pobierz_kopiuje_bajty_wystawionej_informacji(tmp_path: Path, capsys, monkeypatch) -> None:
    plik = _config(tmp_path)
    bajty, sha = _wystaw_pit11(tmp_path, plik)
    cel = tmp_path / "kopia" / "PIT-11.xml"
    cel.parent.mkdir()
    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_PRACOWNIK + "\n"))

    kod = main(
        ["--config", str(plik), "place", "pit11-pobierz", "--rok", "2026", "--do", str(cel)]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert f"PIT-11 za 2026 zapisany do {cel}." in wyjscie
    assert cel.read_bytes() == bajty
    assert hashlib.sha256(cel.read_bytes()).hexdigest() == sha


def test_cli_pit11_pobierz_odmawia_osoby_spoza_kartoteki(tmp_path: Path, capsys, monkeypatch) -> None:
    plik = _config(tmp_path)
    _wystaw_pit11(tmp_path, plik)
    cel = tmp_path / "PIT-11.xml"
    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_SPOZA_KARTOTEKI + "\n"))

    kod = main(
        ["--config", str(plik), "place", "pit11-pobierz", "--rok", "2026", "--do", str(cel)]
    )

    assert kod == 1
    assert "ODMOWA: Nie ma osoby o tym PESEL-u w kartotece." in capsys.readouterr().out
    assert not cel.exists()
