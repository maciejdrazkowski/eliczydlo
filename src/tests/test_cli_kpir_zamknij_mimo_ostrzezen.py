"""`kpir zamknij --mimo-ostrzezen --uzasadnienie` z wiersza poleceń (V-13).

Przed tą zmianą furtka `uslugi.kpir.zamknij_miesiac_i_eksportuj(...,
mimo_ostrzezen=, uzasadnienie=)` istniała WYŁĄCZNIE w warstwie usług —
z terminala nie dało się jej użyć, a `MiesiacNiepewnyError` dochodził do
właściciela jako nieprzechwycony traceback zamiast czytelnego komunikatu
(ten sam wzorzec, którym `_polecenie_faktury_dokoncz_ksiegowanie` łapie
`faktury.brak_niedokonczonego_ksiegowania`/`faktury.bez_daty_wystawienia`).

Testy jadą przez `main(argv)`, tą samą drogą co właściciel."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db, zegar
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.stare_fikstury import NIP_TESTOWY

MIESIAC = "2026-08"

@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path

def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])

def _dwa_dokumenty_o_tym_samym_numerze(repo: Path) -> None:
    """Blokada OBCHODZALNA (`kod=duplikat_dokumentu`,
    `uslugi.rozliczenie._problemy_duplikatow` /
    `uslugi.dokumenty.mozliwe_duplikaty_okresu`) — jedyna klasa, którą
    `--mimo-ostrzezen` wolno ominąć.

    `encja_typ`/`encja_id` są ustawione celowo: bez nich oba wiersze
    dodatkowo trafiają do `uslugi.dokumenty.lezace_bez_ksiegowania` i
    dokładają NIEOBCHODZALNĄ blokadę „dokument niezaksięgowany" — a ta
    scenariusza „furtka na samym duplikacie" by nie sprawdzała, bo
    `waliduj_gotowosc_miesiaca` po scaleniu dwóch bramek
    czyta WSZYSTKIE problemy naraz z `uslugi.rozliczenie.stan_miesiaca`."""
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    for i, encja_id in ((1, 101), (2, 102)):
        conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                                  data_dokumentu, hash_sha256, sciezka, zrodlo,
                                  encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'F/1', '1112223344', ?, ?, ?, 'recznie',
                    'faktura_zakupu', ?)
            """,
            (f"{MIESIAC}-15", f"hash-v13-{i}", f"plik-v13-{i}.pdf", encja_id),
        )
    conn.commit()
    conn.close()

def _czy_zamkniety(repo: Path) -> bool:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersz = conn.execute(
            "SELECT 1 FROM zamkniecie_miesiaca WHERE okres = ?", (MIESIAC,)
        ).fetchone()
        return wiersz is not None
    finally:
        conn.close()

def test_bez_flag_blokada_konczy_sie_kodem_1_i_czytelnym_bledem(repo, capsys):
    """Regres na `MiesiacNiepewnyError` docierający jako traceback: musi
    być złapany i pokazany jako `BŁĄD: ...`, tak jak inne odmowy CLI."""
    _dwa_dokumenty_o_tym_samym_numerze(repo)

    assert _uruchom(repo, "kpir", "zamknij", "--okres", MIESIAC) == 1

    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk
    assert "duplikat" in wydruk.lower() or MIESIAC in wydruk
    assert not _czy_zamkniety(repo)

def test_mimo_ostrzezen_bez_uzasadnienia_dalej_odmawia(repo, capsys):
    """`--mimo-ostrzezen` sam nie wystarcza — `uslugi.kpir
    .odmow_gdy_niepewny` wymaga też `--uzasadnienie`, inaczej ślad w
    dzienniku nie mówiłby, co właściciel sprawdził."""
    _dwa_dokumenty_o_tym_samym_numerze(repo)

    kod = _uruchom(repo, "kpir", "zamknij", "--okres", MIESIAC, "--mimo-ostrzezen")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert not _czy_zamkniety(repo)

def test_mimo_ostrzezen_z_uzasadnieniem_zamyka_miesiac(repo, capsys):
    """Furtka działa wyłącznie na blokadzie OBCHODZALNEJ — dokładnie ten
    przypadek, który bez flag jest odmawiany wyżej."""
    _dwa_dokumenty_o_tym_samym_numerze(repo)

    kod = _uruchom(
        repo,
        "kpir",
        "zamknij",
        "--okres",
        MIESIAC,
        "--mimo-ostrzezen",
        "--uzasadnienie",
        "sprawdziłem oba pliki — korekta tej samej faktury, nie duplikat",
    )

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert f"Miesiąc {MIESIAC} zamknięty" in wydruk
    assert _czy_zamkniety(repo)

def test_czysty_miesiac_zamyka_sie_bez_flag(repo, capsys):
    """Kontrapunkt: miesiąc bez żadnej blokady zamyka się normalnie, flagi
    V-13 nie są potrzebne i się nie narzucają."""
    assert _uruchom(repo, "kpir", "zamknij", "--okres", MIESIAC) == 0
    assert _czy_zamkniety(repo)

def test_miesiac_jeszcze_trwa_nie_zamyka_sie(repo, capsys, monkeypatch):
    """14.08.2026 sierpień trwa do 31.08 włącznie: zamknięcia nie da się cofnąć, więc odmowa."""
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 8, 14, 10, 0).astimezone())

    assert _uruchom(repo, "kpir", "zamknij", "--okres", MIESIAC) == 1

    wydruk = capsys.readouterr().out
    assert "Miesiąc 2026-08 jeszcze trwa" in wydruk
    assert not _czy_zamkniety(repo)

def test_miesiac_zamyka_sie_pierwszego_dnia_po_koncu(repo, capsys, monkeypatch):
    """1.09.2026 sierpień już się skończył i zamyka się normalnie."""
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 9, 1, 8, 0).astimezone())

    assert _uruchom(repo, "kpir", "zamknij", "--okres", MIESIAC) == 0
    assert _czy_zamkniety(repo)

def test_rok_jeszcze_trwa_nie_zamyka_sie(repo, capsys, monkeypatch):
    """14.08.2026 rok 2026 trwa do 31.12 włącznie, a remanent i miesiące nie mają znaczenia dla tej odmowy."""
    # Bramka roku czyta dzień z `uslugi.kpir._dzis`, a conftest ustawia go na date.max, więc dzień podstawiamy tutaj.
    monkeypatch.setattr(uslugi_kpir, "_dzis", lambda: date(2026, 8, 14))

    assert _uruchom(repo, "kpir", "zamknij-rok", "--rok", "2026") == 1

    wydruk = capsys.readouterr().out
    assert "trwa do 31.12.2026 włącznie, więc zamknąć go można najwcześniej od 01.01.2027" in wydruk
