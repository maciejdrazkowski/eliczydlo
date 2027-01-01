"""Testy `uslugi.podatki.pobierz_dane_pit36_roczny` / `zapisz_wydruk_pit36`
 — warstwa usług nad `podatki.pit36_roczny` (skala), odpowiednik
`gui.polecenia.pobierz_dane_pit36l_roczny` / `zapisz_wydruk_pit36l` dla
liniowca, ale w `uslugi/`, nie w adapterze GUI."""

from __future__ import annotations

from eliczydlo.bledy import KpirError, PodatkiError
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import pit36_roczny, profil as podatki_profil, stawki
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.stare_fikstury import zasiej_pit11_bez_wyplat, zasiej_zbieg_tytulow


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nazwa": "Testowa Firma",
                "nip": "1122003017",
                # PIT-36 to podatek osoby fizycznej — od brama
                # `uslugi.kpir.wymagaj_kpir` pyta o formę prawną w samej
                # usłudze, więc konfiguracja bez niej nie ma prawa przejść.
                "forma_prawna": "jdg",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    zasiej_pit11_bez_wyplat(polaczenie, rok=2026)
    yield polaczenie
    polaczenie.close()


def _profil_skala(
    conn: sqlite3.Connection, *, zaliczki_sposob: str | None = None, wczesniejsza_dzialalnosc: bool | None = None
) -> int:
    return podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
        zaliczki_sposob=zaliczki_sposob,
        wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
    )


def _rok_2026_skala_gotowy(
    conn: sqlite3.Connection, *, zaliczki_sposob: str | None = None, wczesniejsza_dzialalnosc: bool | None = None
) -> None:
    _profil_skala(conn, zaliczki_sposob=zaliczki_sposob, wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-01",
        data_zdarzenia=date(2026, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura 1",
        kwota_netto=Decimal("50000.00"),
        nip_pracodawcow=[],
    )
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )


def test_pobierz_dane_pit36_roczny_deleguje_do_modulu_domenowego(tmp_path, conn):
    _rok_2026_skala_gotowy(conn)

    dane = uslugi_podatki.pobierz_dane_pit36_roczny(_cfg(tmp_path), conn, 2026)

    assert isinstance(dane, pit36_roczny.DaneRoczneP36)
    assert dane.dochod_roczny == Decimal("50000.00")
    assert dane.podatek_nalezny_roczny == Decimal("2400")


def test_zaliczki_kwartalne_nie_blokuja_pit36_roczny(tmp_path, conn):
    """Skala z zaliczkami kwartalnymi, rok startu 2026 = rok zeznania, więc kwartalne przysługują bez limitu.
    Ręcznie: dochód 50 000 zł, 12% × 50 000 − 3 600 = 2 400 zł. Przed poprawką usługa odmawiała
    `podatki.zaliczki_brak_roku_startu`, bo nie przekazywała daty rozpoczęcia z configu."""
    _rok_2026_skala_gotowy(conn, zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)

    dane = uslugi_podatki.pobierz_dane_pit36_roczny(_cfg(tmp_path), conn, 2026)

    assert dane.dochod_roczny == Decimal("50000.00")
    assert dane.podatek_nalezny_roczny == Decimal("2400")


def test_pobierz_dane_pit36_roczny_propaguje_bledy_bez_zmiany_typu(tmp_path, conn):
    with pytest.raises(PodatkiError, match="2028"):
        uslugi_podatki.pobierz_dane_pit36_roczny(_cfg(tmp_path), conn, 2028)


def test_zapisz_wydruk_pit36_zapisuje_plik(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _rok_2026_skala_gotowy(conn)

    sciezka = uslugi_podatki.zapisz_wydruk_pit36(cfg, conn, 2026)

    assert sciezka.exists()
    assert sciezka.name == "2026-pit36.md"
    tresc = sciezka.read_text(encoding="utf-8")
    assert "PIT-36" in tresc
    assert "2400" in tresc


def test_zapisz_wydruk_pit36_rok_niekompletny_odmawia_bez_zapisu_pliku(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil_skala(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    # Remanent końcowy brakuje -> rok niekompletny.
    with pytest.raises(KpirError):
        uslugi_podatki.zapisz_wydruk_pit36(cfg, conn, 2026)
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.md").exists()
