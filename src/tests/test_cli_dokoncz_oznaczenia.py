"""`faktury dokoncz-ksiegowanie` z GTU i TP przez `main(argv)`.

Faktura sprzed migracji 0316 ma GTU i TP NULL. Bez podanych oznaczeń polecenie odmawia
kodem `rejestr_vat.gtu_nieznane`, a `--gtu` i `--tp`/`--no-tp` je podają. Te same reguły
dla toru ksiąg (spółka) i toru KPiR (JDG), bo oba tory przechodzą przez jedną funkcję
adaptera. Kwoty liczone ręcznie: netto 1000,00, VAT 230,00, brutto 1230,00 zł, fikcyjne dane.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import httpx
import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_SPRZEDAZ = date(2027, 3, 10)
_TERMIN = date(2027, 3, 24)
_NIP_ODBIORCY = "1111111111"


def _spolka(katalog: Path) -> Path:
    """Spółka z o.o. z okresem obrotowym i planem kont, tak jak w `test_cli_ksiegi_dekret.py`."""
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main(["--config", str(plik), "ksiegi", "okres", "otworz",
                 "--nazwa", "2027", "--od", _START.isoformat(),
                 "--do", _KONIEC.isoformat()]) == 0
    main(["--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", _START.isoformat()])
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej", "--od", _START.isoformat()]) == 0
    return plik


def _jdg(katalog: Path) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa Jan Kowalski",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    return wynik.plik_config


def _baza(plik: Path) -> Path:
    return plik.parent / "dane" / "eliczydlo.db"


def _liczba(plik: Path, zapytanie: str) -> int:
    conn = db.polacz(_baza(plik))
    try:
        return int(conn.execute(zapytanie).fetchone()[0])
    finally:
        conn.close()


def _wstaw_fakture(plik: Path, *, gtu: str | None, tp: int | None) -> int:
    """Wystawiona faktura sprzedaży z dowodem, z oznaczeniami wprost: `None` to stan sprzed migracji 0316."""
    conn = db.polacz(_baza(plik))
    try:
        numer = "FV/2027/1"
        cur = conn.execute(
            """
            INSERT INTO faktura_sprzedazy (
                numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
                sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
                netto, vat, brutto, status, tryb_wystawienia, sciezka_xml, gtu, tp
            ) VALUES (?, 2027, 1, ?, ?, ?, ?, ?, 'vat', '1000.00', '230.00',
                      '1230.00', 'przyjeta', 'online', ?, ?, ?)
            """,
            (
                numer,
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
                NIP_TESTOWY,
                _NIP_ODBIORCY,
                "Gmina Testowa",
                "20_BIEZACE/2027/sprzedaz/FV_2027_1.xml",
                gtu,
                tp,
            ),
        )
        faktura_id = int(cur.lastrowid or 0)
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto
            ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', '1000.00',
                      '1000.00', '23', '230.00', '1230.00')
            """,
            (faktura_id,),
        )
        conn.execute(
            """
            INSERT INTO dokument (
                rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu,
                kwota_brutto, sciezka, zrodlo, encja_typ, encja_id
            ) VALUES ('faktura_sprzedazy', ?, ?, ?, '1230.00', ?,
                      'wystawienie', 'faktura_sprzedazy', ?)
            """,
            (numer, _NIP_ODBIORCY, _SPRZEDAZ.isoformat(), "20_BIEZACE/2027/sprzedaz/FV_2027_1.xml", faktura_id),
        )
        conn.commit()
        return faktura_id
    finally:
        conn.close()


def _argv_spolka(plik: Path, faktura_id: int, *dodatkowe: str) -> list[str]:
    return [
        "--config", str(plik), "faktury", "dokoncz-ksiegowanie",
        "--faktura", str(faktura_id), "--termin", _TERMIN.isoformat(), *dodatkowe,
    ]


def _argv_jdg(plik: Path, faktura_id: int, *dodatkowe: str) -> list[str]:
    return ["--config", str(plik), "faktury", "dokoncz-ksiegowanie", "--faktura", str(faktura_id), *dodatkowe]


def _zapisane(plik: Path, faktura_id: int) -> tuple[str | None, int | None]:
    conn = db.polacz(_baza(plik))
    try:
        return conn.execute("SELECT gtu, tp FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    finally:
        conn.close()


def _brak_wpisow_ksiag(plik: Path) -> bool:
    return (
        _liczba(plik, "SELECT COUNT(*) FROM dekret") == 0
        and _liczba(plik, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz") == 0
    )


# --- tor ksiąg (spółka) ---------------------------------------------------


def test_spolka_zapisane_oznaczenia_zasilaja_rejestr_bez_opcji(tmp_path: Path, capsys) -> None:
    """Faktura z zapisanym GTU_12 i TP=tak: polecenie bez opcji zapisuje księgi tymi samymi oznaczeniami
    (GTU_12 = 1, TP = 1). Scena nie ma pliku XML, więc PDF nie powstaje i kod wyjścia to 1 (commit 79ab13e2d:
    odmowa PDF-u wynikiem to niedokończony zapis, którego kod wyjścia nie gubi)."""
    plik = _spolka(tmp_path / "spolka")
    faktura_id = _wstaw_fakture(plik, gtu="12", tp=1)

    assert main(_argv_spolka(plik, faktura_id)) == 1
    assert "Plik XML faktury FV/2027/1 nie istnieje" in capsys.readouterr().out

    assert _liczba(plik, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz") == 1
    assert _zapisane(plik, faktura_id) == ("12", 1)
    conn = db.polacz(_baza(plik))
    try:
        wiersz = conn.execute("SELECT gtu_12, gtu_10, tp FROM rejestr_vat_sprzedaz").fetchone()
    finally:
        conn.close()
    assert tuple(wiersz) == (1, 0, 1)


def test_spolka_bez_zapisanych_i_bez_opcji_odmawia_kodem_gtu_nieznane(tmp_path: Path, capsys) -> None:
    """Faktura sprzed migracji 0316 (NULL), bez opcji: odmowa z wyjściem 1, komunikatem o `--gtu` i `--tp`,
    a w bazie ani dekretu, ani wiersza rejestru VAT, ani zmiany oznaczeń."""
    plik = _spolka(tmp_path / "spolka")
    faktura_id = _wstaw_fakture(plik, gtu=None, tp=None)

    assert main(_argv_spolka(plik, faktura_id)) == 1

    wyjscie = capsys.readouterr().out
    assert "--gtu" in wyjscie and "--tp" in wyjscie
    assert _brak_wpisow_ksiag(plik)
    assert _zapisane(plik, faktura_id) == (None, None)


def test_spolka_z_opcjami_zapisuje_oznaczenia_i_zasila_rejestr(tmp_path: Path, capsys) -> None:
    """Faktura bez zapisanych oznaczeń, z `--gtu 12 --tp`: oznaczenia zapisane przy fakturze, rejestr VAT
    ma GTU_12 = 1 i TP = 1. Brak XML w scenie daje odmowę PDF-u, więc kod wyjścia to 1 (commit 79ab13e2d)."""
    plik = _spolka(tmp_path / "spolka")
    faktura_id = _wstaw_fakture(plik, gtu=None, tp=None)

    assert main(_argv_spolka(plik, faktura_id, "--gtu", "12", "--tp")) == 1
    assert "Plik XML faktury FV/2027/1 nie istnieje" in capsys.readouterr().out

    assert _zapisane(plik, faktura_id) == ("12", 1)
    wiersz = db.polacz(_baza(plik)).execute(
        "SELECT gtu_12, tp FROM rejestr_vat_sprzedaz"
    ).fetchone()
    assert tuple(wiersz) == (1, 1)


def test_spolka_gtu_pusty_napis_i_no_tp_to_bez_gtu_bez_tp(tmp_path: Path, capsys) -> None:
    """`--gtu ""` znaczy wprost: bez GTU; `--no-tp` znaczy: nabywca nie jest TP. Oba wpisy są zapisane
    jako jawna wartość (pusty napis i 0), a nie jako brak. Kod wyjścia to 1 z powodu PDF-u bez XML w scenie."""
    plik = _spolka(tmp_path / "spolka")
    faktura_id = _wstaw_fakture(plik, gtu=None, tp=None)

    assert main(_argv_spolka(plik, faktura_id, "--gtu", "", "--no-tp")) == 1
    assert "Plik XML faktury FV/2027/1 nie istnieje" in capsys.readouterr().out

    assert _zapisane(plik, faktura_id) == ("", 0)


def test_spolka_sprzeczne_opcje_odmawiaja_bez_zapisu(tmp_path: Path, capsys) -> None:
    """Zapisane GTU_12 i TP=tak, podane `--gtu 10 --no-tp`: odmowa kodem `rejestr_vat.oznaczenia_sprzeczne`
    (wyjście 1), bez dekretu, bez wiersza VAT i bez zmiany oznaczeń na fakturze."""
    plik = _spolka(tmp_path / "spolka")
    faktura_id = _wstaw_fakture(plik, gtu="12", tp=1)

    assert main(_argv_spolka(plik, faktura_id, "--gtu", "10", "--no-tp")) == 1

    wyjscie = capsys.readouterr().out
    assert "oznaczenia zapisane przy wystawieniu" in wyjscie
    assert _brak_wpisow_ksiag(plik)
    assert _zapisane(plik, faktura_id) == ("12", 1)


# --- tor KPiR (JDG) ------------------------------------------------------
# Pełne domknięcie KPiR wymaga remanentu i rachunku własnego (fixture `conn` z
# `test_integracja_faktury_kpir.py`), więc tor KPiR mierzy tam. Tu: sama odmowa bez opcji.


def test_jdg_bez_zapisanych_i_bez_opcji_odmawia_przed_wpisem_kpir(tmp_path: Path, capsys) -> None:
    """JDG: faktura bez oznaczeń, bez opcji, kod 1, KPiR i rejestr VAT puste. Ta sama reguła co w spółce."""
    plik = _jdg(tmp_path / "jdg")
    faktura_id = _wstaw_fakture(plik, gtu=None, tp=None)

    assert main(_argv_jdg(plik, faktura_id)) == 1

    assert "--gtu" in capsys.readouterr().out
    assert _liczba(plik, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz") == 0
    assert _zapisane(plik, faktura_id) == (None, None)
