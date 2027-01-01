"""`serwis migruj`: jedyna droga migracji bazy przy
`[baza] migracja_przy_starcie = false`. Dowodem są pliki i wiersze:
zrzut sprzed migracji na dysku, schemat bazy po migracji, wpis w
dzienniku — nie komunikat."""

from __future__ import annotations

import shutil
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import sesja
from eliczydlo.uslugi import przeniesienie
from tests.stare_fikstury import NIP_TESTOWY


def _cfg(tmp_path: Path, **sekcje: dict) -> Konfiguracja:
    dane: dict = {
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"baza_danych": "dane/eliczydlo.db", "eksport": "dane/eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "baza": {"migracja_przy_starcie": False},
        "backup": {"zrzuty_katalog_lokalny": "dane/backup"},
    }
    dane.update(sekcje)
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def _baza(tmp_path: Path) -> Path:
    return tmp_path / "dane" / "eliczydlo.db"


def _migracje_w(sciezka: Path) -> set[str]:
    conn = sqlite3.connect(sciezka)
    try:
        return {r[0] for r in conn.execute("SELECT wersja FROM schema_migrations")}
    finally:
        conn.close()


def _baza_bez_dwoch_ostatnich(tmp_path: Path) -> list[str]:
    """Baza zmigrowana wszystkim poza dwiema ostatnimi migracjami —
    tak wygląda baza serwera po podmianie koła z nowszym programem."""
    wszystkie = db.dostepne_migracje()
    czesc = tmp_path / "migracje_czesc"
    czesc.mkdir()
    for p in wszystkie[:-2]:
        shutil.copy(p, czesc / p.name)
    _baza(tmp_path).parent.mkdir(parents=True)
    conn = db.polacz(_baza(tmp_path))
    try:
        db.migruj(conn, katalog=czesc)
    finally:
        conn.close()
    return [p.stem for p in wszystkie[-2:]]


def test_oczekujace_migracje_zrzut_przed_i_wpis_w_dzienniku(tmp_path):
    brakujace = _baza_bez_dwoch_ostatnich(tmp_path)
    cfg = _cfg(tmp_path)

    # zwykłe otwarcie na serwerze odmawia — to jest powód istnienia polecenia
    with pytest.raises(BazaError, match="serwis migruj"):
        sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")

    conn, zastosowane, zrzut = sesja.migruj_z_zrzutem(cfg, zrodlo="test")
    try:
        przeniesienie.zapisz_migracje(
            conn,
            kontekst=sesja.nowy_kontekst(NIP_TESTOWY, zrodlo="test"),
            zastosowane=zastosowane,
            zrzut=zrzut,
        )
        wpisy = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = ?",
            (przeniesienie.OPERACJA_MIGRACJI,),
        ).fetchall()
    finally:
        conn.close()

    assert zastosowane == brakujace
    assert zrzut is not None and zrzut.is_file()
    # zrzut to stan SPRZED migracji — rollback = odtworzenie tego pliku
    assert not (set(brakujace) & _migracje_w(zrzut))
    assert set(brakujace) <= _migracje_w(_baza(tmp_path))
    assert len(wpisy) == 1
    assert all(m in wpisy[0][0] for m in brakujace)
    assert zrzut.name in wpisy[0][0]


def test_baza_aktualna_bez_zrzutu_i_bez_wpisu(tmp_path):
    cfg_start = _cfg(tmp_path, baza={"migracja_przy_starcie": True})
    sesja.otworz_baze(cfg_start, zrodlo="test", tryb_migracji="wedlug_configu").close()
    cfg = _cfg(tmp_path)

    conn, zastosowane, zrzut = sesja.migruj_z_zrzutem(cfg, zrodlo="test")
    try:
        przeniesienie.zapisz_migracje(
            conn,
            kontekst=sesja.nowy_kontekst(NIP_TESTOWY, zrodlo="test"),
            zastosowane=zastosowane,
            zrzut=zrzut,
        )
        wpisy = conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?",
            (przeniesienie.OPERACJA_MIGRACJI,),
        ).fetchone()[0]
    finally:
        conn.close()

    assert zastosowane == []
    assert zrzut is None
    assert not (tmp_path / "dane" / "backup").exists()
    assert wpisy == 0


def test_nowa_baza_wszystkie_migracje_bez_zrzutu(tmp_path):
    cfg = _cfg(tmp_path)
    conn, zastosowane, zrzut = sesja.migruj_z_zrzutem(cfg, zrodlo="test")
    conn.close()
    assert zastosowane == [p.stem for p in db.dostepne_migracje()]
    assert zrzut is None
    assert set(zastosowane) == _migracje_w(_baza(tmp_path))


def test_przeniesiona_baza_odmowa_bez_zrzutu_i_bez_migracji(tmp_path):
    brakujace = _baza_bez_dwoch_ostatnich(tmp_path)
    cfg = _cfg(tmp_path, tryb={"przeniesiono_na": "https://eliczydlo.kowalski.example"})
    with pytest.raises(BazaError, match="eliczydlo.kowalski.example"):
        sesja.migruj_z_zrzutem(cfg, zrodlo="test")
    assert not (tmp_path / "dane" / "backup").exists()
    assert not (set(brakujace) & _migracje_w(_baza(tmp_path)))


def test_cli_serwis_migruj(tmp_path, capsys):
    brakujace = _baza_bez_dwoch_ostatnich(tmp_path)
    plik = tmp_path / "config.toml"
    plik.write_text(
        "[firma]\n"
        'nazwa = "Testowa Firma"\n'
        f'nip = "{NIP_TESTOWY}"\n'
        'forma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\n'
        'nazwisko = "Testowy"\n'
        "[dzialalnosc]\n"
        "data_rozpoczecia = 2026-07-14\n"
        "[sciezki]\n"
        'baza_danych = "dane/eliczydlo.db"\n'
        'eksport = "dane/eksport"\n'
        "[ksef]\n"
        'srodowisko_domyslne = "test"\n'
        "[baza]\n"
        "migracja_przy_starcie = false\n"
        "[backup]\n"
        'zrzuty_katalog_lokalny = "dane/backup"\n',
        encoding="utf-8",
        newline="\n",
    )

    assert main(["--config", str(plik), "serwis", "migruj"]) == 0
    wyjscie = capsys.readouterr().out
    assert "Zastosowano migracji: 2" in wyjscie
    assert set(brakujace) <= _migracje_w(_baza(tmp_path))
    zrzuty = list((tmp_path / "dane" / "backup").glob("eliczydlo-*.db"))
    assert len(zrzuty) == 1

    # Wpis dziennika ma pisać polecenie CLI (nie ręczne wywołanie usługi): obie migracje i nazwa zrzutu.
    conn = sqlite3.connect(_baza(tmp_path))
    try:
        wpisy = [r[0] for r in conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = ?",
            (przeniesienie.OPERACJA_MIGRACJI,),
        )]
    finally:
        conn.close()
    assert len(wpisy) == 1
    assert all(m in wpisy[0] for m in brakujace)
    assert zrzuty[0].name in wpisy[0]

    # drugi bieg: nic do migrowania, żadnego nowego zrzutu ani wpisu
    assert main(["--config", str(plik), "serwis", "migruj"]) == 0
    assert "Baza aktualna" in capsys.readouterr().out
    assert len(list((tmp_path / "dane" / "backup").glob("eliczydlo-*.db"))) == 1
    conn = sqlite3.connect(_baza(tmp_path))
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?",
            (przeniesienie.OPERACJA_MIGRACJI,),
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_cli_serwis_migruj_z_wzglednym_configiem(tmp_path, capsys, monkeypatch):
    """Config podany jako względna ścieżka daje względną ścieżkę bazy (`katalog_glowny` = `.`). Zrzut
    musi ją rozwiązać przed `as_uri()`, bo ta funkcja odrzuca ścieżkę względną (ValueError)."""
    brakujace = _baza_bez_dwoch_ostatnich(tmp_path)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text(
        "[firma]\n"
        'nazwa = "Testowa Firma"\n'
        f'nip = "{NIP_TESTOWY}"\n'
        'forma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\n'
        'nazwisko = "Testowy"\n'
        "[dzialalnosc]\n"
        "data_rozpoczecia = 2026-07-14\n"
        "[sciezki]\n"
        'baza_danych = "dane/eliczydlo.db"\n'
        'eksport = "dane/eksport"\n'
        "[ksef]\n"
        'srodowisko_domyslne = "test"\n'
        "[baza]\n"
        "migracja_przy_starcie = false\n"
        "[backup]\n"
        'zrzuty_katalog_lokalny = "dane/backup"\n',
        encoding="utf-8",
        newline="\n",
    )

    assert main(["--config", "config.toml", "serwis", "migruj"]) == 0
    assert "Zastosowano migracji: 2" in capsys.readouterr().out
    assert set(brakujace) <= _migracje_w(_baza(tmp_path))
    assert len(list((tmp_path / "dane" / "backup").glob("eliczydlo-*.db"))) == 1
