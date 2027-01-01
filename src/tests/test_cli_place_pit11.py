"""CLI PIT-11 płatnika JDG: `place pit11`, `place pit11-wniosek` i `place pit8`.

Test od strony właściciela: polecenie przez `main(argv)`, skutek w pliku w katalogu wyjścia,
w wierszu bazy albo w komunikacie na wyjściu. Dane (umowa, wypłata, adres) wpisują usługi
na tej samej bazie, którą CLI otwiera z `config.toml`.

Dane fikcyjne: PESEL z poprawną sumą kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_place_pit11 import (
    _adres_pracownika,
    _cfg_jdg,
    _dzielo_z_prawami_autorskimi_i_pracownik,
    _wyplata_60000_z_zasilkiem,
    zasiej_osobe_blokowana_ppk,
)
from tests.test_place_lista import PESEL_PRACOWNIK, PESEL_ZLECENIUSZ


def _config_jdg(katalog: Path) -> Path:
    (katalog / "dane").mkdir(exist_ok=True)
    plik = katalog / "config.toml"
    plik.write_text(
        "[firma]\n"
        'nazwa = "Testowa JDG"\n'
        f'nip = "{NIP_TESTOWY}"\n'
        'forma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Anna"\nnazwisko = "Testowa"\n'
        'data_urodzenia = "1980-05-05"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        '[sekrety]\nzrodlo = "dpapi"\n'
        '[harmonogram]\nsystem = "schtasks"\n',
        encoding="utf-8",
        newline="\n",
    )
    return plik


def _zasiej_jdg(katalog: Path, *, z_adresem: bool) -> None:
    """Wypłata 60 000 zł za 2026 (zasiłek chorobowy 313, wiersz 15) i, gdy trzeba, adres osoby.
    Usługi piszą na tę samą bazę, którą otworzy CLI."""
    cfg = _cfg_jdg(katalog)
    conn = db.polacz(katalog / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        kontekst = kontekst_testowy(reason="zasiew CLI PIT-11")
        _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
        if z_adresem:
            _adres_pracownika(cfg, conn, kontekst)
            # Wniosek osoby: bez niego PIT-11 za rok, który trwa, nie wychodzi.
            conn.execute(
                "INSERT INTO wniosek_pit11 (rok, ubezpieczony_id, data_wniosku) SELECT 2026, id, '2026-12-20' FROM ubezpieczony"
            )
            conn.commit()
    finally:
        conn.close()


def _zasiej_blokowana_ppk(katalog: Path, *, z_pracownikiem: bool = True) -> None:
    cfg = _cfg_jdg(katalog)
    conn = db.polacz(katalog / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        kontekst = kontekst_testowy(reason="zasiew CLI PIT-11 z zablokowana osoba")
        zasiej_osobe_blokowana_ppk(cfg, conn, kontekst, z_pracownikiem=z_pracownikiem)
        # Wniosek osoby: bez niego PIT-11 za rok, który trwa, nie wychodzi.
        conn.execute(
            "INSERT INTO wniosek_pit11 (rok, ubezpieczony_id, data_wniosku) SELECT 2026, id, '2026-12-20' FROM ubezpieczony"
        )
        conn.commit()
    finally:
        conn.close()


def test_cli_pit11_pokazuje_zablokowana_osobe_obok_wystawionej(tmp_path: Path, capsys) -> None:
    """CLI wypisuje osobę zablokowaną z powodem i PESEL-em zamaskowanym, a Anna dostaje plik."""
    _config_jdg(tmp_path)
    _zasiej_blokowana_ppk(tmp_path)
    katalog = tmp_path / "wyjscie"

    kod = main(
        ["--config", str(tmp_path / "config.toml"), "place", "pit11", "--rok", "2026", "--katalog", str(katalog)]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert len(list(katalog.glob("PIT-11_2026_*.xml"))) == 1
    assert (
        "Nie wystawiono PIT-11 dla Jan Drugi (PESEL 850202" + "•" * 5 + "): PIT-11 za 2026 r. dla tej osoby nie powstaje"
        in wyjscie
    )


def test_cli_pit11_bez_nikogo_do_wystawienia_to_odmowa(tmp_path: Path, capsys) -> None:
    """Gdy jedyna osoba z wypłatą jest zablokowana, CLI odmawia (kod 1) i nie zapisuje pliku."""
    _config_jdg(tmp_path)
    _zasiej_blokowana_ppk(tmp_path, z_pracownikiem=False)
    katalog = tmp_path / "wyjscie"

    kod = main(
        ["--config", str(tmp_path / "config.toml"), "place", "pit11", "--rok", "2026", "--katalog", str(katalog)]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "ODMOWA: Nie wystawiono PIT-11 za 2026 r. żadnej osobie." in wyjscie
    assert "Jan Drugi (PESEL 850202" in wyjscie
    assert not katalog.exists()


def test_cli_pit11_jdg_wystawia_plik_z_platnikiem_osoba_fizyczna(tmp_path: Path, capsys) -> None:
    _config_jdg(tmp_path)
    _zasiej_jdg(tmp_path, z_adresem=True)
    katalog = tmp_path / "wyjscie"

    kod = main(
        ["--config", str(tmp_path / "config.toml"), "place", "pit11", "--rok", "2026", "--katalog", str(katalog)]
    )

    assert kod == 0, capsys.readouterr().out
    pliki = sorted(katalog.glob("PIT-11_2026_*.xml"))
    assert len(pliki) == 1
    xml = pliki[0].read_bytes()
    # Płatnik JDG to osoba fizyczna z NIP (wymóg wzoru PIT-11 dla JDG), nie osoba niefizyczna.
    assert b"<OsobaFizyczna" in xml and b"<OsobaNiefizyczna" not in xml
    assert NIP_TESTOWY.encode() in xml
    assert "PIT-11 za 2026" in capsys.readouterr().out


def test_cli_pit11_wymienia_osobe_pominieta_z_powodem_i_wystawia_pozostale(tmp_path: Path, capsys) -> None:
    # Dwie osoby na liście: pracownik dostaje plik, dzieło z prawami autorskimi nie ma wiersza w programie.
    _config_jdg(tmp_path)
    cfg = _cfg_jdg(tmp_path)
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        _dzielo_z_prawami_autorskimi_i_pracownik(cfg, conn, kontekst_testowy(reason="zasiew CLI PIT-11"))
        conn.execute(
            "INSERT INTO wniosek_pit11 (rok, ubezpieczony_id, data_wniosku) SELECT 2026, id, '2026-12-20' FROM ubezpieczony"
        )
        conn.commit()
    finally:
        conn.close()
    katalog = tmp_path / "wyjscie"

    kod = main(
        ["--config", str(tmp_path / "config.toml"), "place", "pit11", "--rok", "2026", "--katalog", str(katalog)]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert len(list(katalog.glob("PIT-11_2026_*.xml"))) == 1
    assert "Nie wystawiono PIT-11 dla" in wyjscie and "wiersza 9" in wyjscie
    assert PESEL_ZLECENIUSZ not in wyjscie


def test_cli_pit11_wniosek_zapisuje_date_i_podaje_termin(tmp_path: Path, capsys, monkeypatch) -> None:
    _config_jdg(tmp_path)
    _zasiej_jdg(tmp_path, z_adresem=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_PRACOWNIK + "\n"))

    kod = main(
        [
            "--config", str(tmp_path / "config.toml"), "place", "pit11-wniosek",
            "--rok", "2026", "--data", "2026-11-20",
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "Informacja do 04.12.2026" in wyjscie
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        wiersze = conn.execute("SELECT rok, data_wniosku FROM wniosek_pit11").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(2026, "2026-11-20")]


def test_cli_pit11_wniosek_z_przyszlosci_to_odmowa_bez_wiersza(tmp_path: Path, capsys, monkeypatch) -> None:
    # Wniosek z 2099 r. jest z przyszłości niezależnie od daty uruchomienia: odmowa bez wiersza. Po końcu roku
    # wniosek jest przyjmowany (art. 39 ust. 2), więc odmowa wynika wyłącznie z daty z przyszłości.
    _config_jdg(tmp_path)
    _zasiej_jdg(tmp_path, z_adresem=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_PRACOWNIK + "\n"))

    kod = main(
        [
            "--config", str(tmp_path / "config.toml"), "place", "pit11-wniosek",
            "--rok", "2026", "--data", "2099-03-03",
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1, wyjscie
    assert "ODMOWA" in wyjscie
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        liczba = conn.execute("SELECT COUNT(*) FROM wniosek_pit11").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0


@pytest.mark.parametrize("rodzaj", ["8C"])
def test_cli_pit8_odmawia_i_mowi_gdzie_zlozyc(tmp_path: Path, capsys, rodzaj: str) -> None:
    _config_jdg(tmp_path)

    kod = main(["--config", str(tmp_path / "config.toml"), "place", "pit8", "--rodzaj", rodzaj, "--rok", "2026"])

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert f"ODMOWA: PIT-{rodzaj}" in wyjscie
    assert "e-Deklaracjach" in wyjscie
    assert not list(tmp_path.rglob("*.xml"))
