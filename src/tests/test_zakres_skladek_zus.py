"""Składki ZUS tylko przy zbiegu tytułów: zaliczka PIT liczy się wyłącznie
wtedy, gdy okres ubezpieczenia właściciela w każdym liczonym miesiącu ma
kod tytułu 05 10 xx. Inny kod, brak okresu albo okres urwany w trakcie
przebiegu to odmowa z komunikatem, nie zaliczka z zerowymi składkami
społecznymi. Ten sam komunikat w usłudze (okno i strona) i w CLI.

Odmowę DRA sprawdzają `test_zus_kedu.py` (usługa, CLI),
`web/test_web_podatki_dra_kedu.py` i `test_gui_podatki_dra_kedu.py`."""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.conftest import oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.test_pit36l_xml import _config

#: Działalność od 2026-07-14 (`_config`); okres ubezpieczenia zaczyna się
#: tego samego dnia, czyli w środku pierwszego miesiąca przebiegu.
START = date(2026, 7, 14)


def _baza(tmp_path: Path) -> tuple[Path, core_config.Konfiguracja, sqlite3.Connection]:
    plik_config = _config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_profil_vat(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=START, wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Faktura testowa",
        kwota_netto=Decimal("10000.00"),
        nip_pracodawcow=[],
    )
    return plik_config, cfg, conn


def _okres(conn: sqlite3.Connection, kod: str, *, do: date | None = None) -> None:
    zasiej_zbieg_tytulow(conn, od=START, kod_tytulu=kod)
    if do is not None:
        conn.execute("UPDATE okres_ubezpieczenia SET obowiazuje_do = ?", (do.isoformat(),))
        conn.commit()


def test_kod_preferencyjny_bez_ulgi_w_kartotece_to_odmowa(tmp_path: Path):
    _plik, cfg, conn = _baza(tmp_path)
    _okres(conn, "05 70 00")

    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")
    conn.close()

    tekst = str(blad.value)
    assert "05 70 00" in tekst and "2026-07" in tekst
    assert "nie ma zapisanej ulgi" in tekst
    assert "`podatki ulga-skladkowa`" in tekst


def test_bez_okresu_ubezpieczenia_odmowa_mowi_co_uzupelnic(tmp_path: Path):
    _plik, cfg, conn = _baza(tmp_path)

    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")
    conn.close()

    tekst = str(blad.value)
    assert "nie ma aktywnej osoby w roli właściciela" in tekst
    assert podatki_ubezpieczenie.ZAKRES_SKLADEK in tekst
    assert "Uzupełnij profil ubezpieczeniowy" in tekst
    assert "`podatki okres-ubezpieczenia`" in tekst


def test_okres_urwany_przed_koncem_miesiaca_to_odmowa(tmp_path: Path):
    """Zaliczka za wrzesień liczy narastająco lipiec, sierpień i wrzesień;
    okres kończy się 15 września, więc wrzesień nie ma potwierdzonego zbiegu."""
    _plik, cfg, conn = _baza(tmp_path)
    _okres(conn, "05 10 00", do=date(2026, 9, 15))

    assert uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08").wynik.miesiac == "2026-08"
    with pytest.raises(PodatkiError, match="całego miesiąca 2026-09"):
        uslugi_podatki.dane_zaliczki(cfg, conn, "2026-09")
    conn.close()


def test_dwoch_aktywnych_wlascicieli_to_odmowa(tmp_path: Path):
    _plik, cfg, conn = _baza(tmp_path)
    _okres(conn, "05 10 00")
    # Drugi wiersz wprost: `zapisz_ubezpieczonego` odmawia drugiego aktywnego właściciela, a ten test sprawdza odmowę
    # liczenia zaliczki, więc kartoteka musi go mieć mimo kontroli zapisu.
    conn.execute(
        "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) VALUES ('Anna', 'Testowa', '90010100023', 'wlasciciel')"
    )

    with pytest.raises(NieprawidloweDaneError, match="więcej niż jedną"):
        uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")
    conn.close()


@pytest.mark.parametrize("kod", ["05 10 00", "05 10 01"])
def test_kod_0510_xx_od_srodka_miesiaca_liczy_zaliczke(tmp_path: Path, kod: str):
    _plik, cfg, conn = _baza(tmp_path)
    _okres(conn, kod)

    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")
    conn.close()

    assert dane.wynik.przychod_narastajaco == Decimal("10000.00")
    assert dane.skladki_spoleczne_miesiac == Decimal("0.00")
    assert "odliczone przy dochodzie za 2026-08: 0,00 zł" in (
        dane.skladki_spoleczne_wyjasnienie
    )
    assert kod in dane.skladki_spoleczne_wyjasnienie


def test_cli_zaliczka_kod_preferencyjny_bez_ulgi_bledem_bez_pliku(tmp_path: Path, capsys):
    plik_config, cfg, conn = _baza(tmp_path)
    _okres(conn, "05 70 00")
    conn.close()

    kod = main(["--config", str(plik_config), "podatki", "zaliczka", "--miesiac", "2026-08"])

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD: Okres ubezpieczenia od 2026-07-14 ma kod tytułu preferencyjnej podstawy (05 70 00)" in wyjscie
    assert "`podatki ulga-skladkowa`" in wyjscie
    assert "Traceback" not in wyjscie
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-08-zaliczka.md").exists()


def test_cli_zaliczka_bez_okresu_bledem_z_tym_co_uzupelnic(tmp_path: Path, capsys):
    plik_config, cfg, conn = _baza(tmp_path)
    conn.close()

    kod = main(["--config", str(plik_config), "podatki", "zaliczka", "--miesiac", "2026-08"])

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD: Kartoteka ubezpieczonych nie ma aktywnej osoby w roli właściciela" in wyjscie
    assert "Uzupełnij profil ubezpieczeniowy" in wyjscie
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-08-zaliczka.md").exists()


def test_cli_zaliczka_kod_0510_zapisuje_wydruk(tmp_path: Path, capsys):
    plik_config, cfg, conn = _baza(tmp_path)
    _okres(conn, "05 10 00")
    conn.close()

    kod = main(["--config", str(plik_config), "podatki", "zaliczka", "--miesiac", "2026-08"])

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    plik = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-08-zaliczka.md"
    tresc = plik.read_text(encoding="utf-8")
    assert "Składki społeczne z działalności | 0.00 zł (odliczenie za 2026-08, kod tytułu 05 10 00)" in tresc
    assert "etat" not in tresc


def test_cli_skladka_roczna_bez_okresu_bledem_bez_tracebacku(tmp_path: Path, capsys):
    plik_config, _cfg, conn = _baza(tmp_path)
    conn.close()

    kod = main(
        ["--config", str(plik_config), "podatki", "skladka-roczna", "--rok-skladkowy", "2026",
         "--na-dzien", "2026-10-01"]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wyjscie and "Uzupełnij profil ubezpieczeniowy" in wyjscie
