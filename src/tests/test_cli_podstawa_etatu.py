"""`podatki podstawa-etatu` z wiersza poleceń: okna podstawy z etatu w kartotece osoby.

Test od strony właściciela: polecenie przez `main(argv)`, asercje na wiersz w
`podstawa_etatu`, na wpis w `dziennik_zdarzen` i na odmowę z komunikatem.
"""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy
from tests.test_cli_parytet_polecenia import _dziennik, _uruchom, _zapytaj, _zbuduj_repo


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _zbuduj_repo(tmp_path)


@pytest.fixture
def spolka(tmp_path: Path) -> tuple[Path, Path]:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    return wynik.plik_config, wynik.sciezka_bazy


def _osoba(repo: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO("87010112349\n"))
    assert _uruchom(
        repo, "podatki", "profil-ubezpieczonego",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rola", "wlasciciel",
    ) == 0
    return int(_zapytaj(repo, "SELECT id FROM ubezpieczony")[0]["id"])


def test_kolejne_okno_zamyka_poprzednie_miesiac_wczesniej(repo, monkeypatch):
    """Pole: 4 806,00 zł od 07.2026, potem 4 950,00 zł od 01.2027. Okno 2026 kończy
    się na 12.2026, a dziennik ma dwa wpisy zapisu."""
    osoba = _osoba(repo, monkeypatch)

    assert _uruchom(
        repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba),
        "--od", "2026-07", "--kwota", "4806,00",
    ) == 0
    assert _uruchom(
        repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba),
        "--od", "2027-01", "--kwota", "4950,00",
    ) == 0

    okna = _zapytaj(
        repo, "SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu ORDER BY miesiac_od"
    )
    assert [tuple(w) for w in okna] == [
        ("2026-07", "2026-12", "4806.00"),
        ("2027-01", None, "4950.00"),
    ]
    assert len(_dziennik(repo, "podstawa_etatu_zapisana")) == 2


def test_lista_wypisuje_okna_od_najnowszego(repo, monkeypatch, capsys):
    osoba = _osoba(repo, monkeypatch)
    _uruchom(
        repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba),
        "--od", "2026-07", "--kwota", "4806,00",
    )
    _uruchom(
        repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba),
        "--od", "2027-01", "--kwota", "4950,00",
    )
    capsys.readouterr()

    assert _uruchom(repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba), "--lista") == 0
    wyjscie = capsys.readouterr().out
    assert wyjscie.index("od 2027-01 do nadal: 4950,00 zł") < wyjscie.index("od 2026-07 do 2026-12: 4806,00 zł")


def test_okno_nachodzace_na_zamkniete_to_odmowa_bez_zapisu(repo, monkeypatch, capsys):
    """Okno 10.2026 obok zamkniętego okna 07.2026–12.2026 to odmowa: jeden miesiąc
    ma jedną podstawę. Baza zostaje bez zmian."""
    osoba = _osoba(repo, monkeypatch)
    assert _uruchom(
        repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba),
        "--od", "2026-07", "--do", "2026-12", "--kwota", "4806,00",
    ) == 0
    capsys.readouterr()

    assert _uruchom(
        repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba),
        "--od", "2026-10", "--kwota", "5000,00",
    ) == 1
    assert "nachodzi" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM podstawa_etatu")) == 1


def test_dodanie_bez_od_albo_kwoty_to_odmowa_z_poleceniem(repo, monkeypatch, capsys):
    osoba = _osoba(repo, monkeypatch)
    capsys.readouterr()

    assert _uruchom(repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba)) == 1
    assert "--od RRRR-MM i --kwota KWOTA" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT id FROM podstawa_etatu") == []


def test_podstawa_etatu_dla_spolki_zapisuje_okno_przez_cli(spolka: tuple[Path, Path]) -> None:
    """Zleceniobiorca spółki w zbiegu z etatem: kartoteka podstaw jest o osobie, więc
    `podatki podstawa-etatu` zapisuje okno także przy formie spółki. Brama KPiR by tę
    komendę odmówiła, a zbieg spółki bez tej podstawy nie przechodzi."""
    plik, sciezka_bazy = spolka
    conn = db.polacz(sciezka_bazy)
    osoba = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Ewa", nazwisko="Testowa", pesel="87010112349", rola="pracownik"
    )
    conn.commit()
    conn.close()

    assert main([
        "--config", str(plik), "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba),
        "--od", "2027-01", "--kwota", "4950,00",
    ]) == 0

    conn = db.polacz(sciezka_bazy)
    try:
        okna = conn.execute(
            "SELECT ubezpieczony_id, miesiac_od, miesiac_do, kwota FROM podstawa_etatu"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in okna] == [(osoba, "2027-01", None, "4950.00")]
