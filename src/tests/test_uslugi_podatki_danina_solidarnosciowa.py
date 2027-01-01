"""Testy `uslugi.podatki.pobierz_dane_danina_solidarnosciowa` /
`zapisz_wydruk_danina_solidarnosciowa` — warstwa usług nad
`podatki.danina_solidarnosciowa`, ten sam kształt co `test_uslugi_podatki
_pit36_roczny.py` dla PIT-36."""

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
from eliczydlo.podatki import danina_solidarnosciowa, pit37, profil as podatki_profil, stawki
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.stare_fikstury import zasiej_zbieg_tytulow


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nazwa": "Testowa Firma",
                "nip": "1122003017",
                # Danina solidarnościowa to danina osoby fizycznej — od
                # brama `uslugi.kpir.wymagaj_kpir` pyta o formę
                # prawną w samej usłudze.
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
    yield polaczenie
    polaczenie.close()


def _profil_skala(conn: sqlite3.Connection) -> int:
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
    )


def _rok_2026_skala_gotowy(conn: sqlite3.Connection, *, przychod: str = "50000.00") -> None:
    _profil_skala(conn)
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
        kwota_netto=Decimal(przychod),
        nip_pracodawcow=[],
    )
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    # Umowa o pracę obok działalności (zbieg 05 10 z fixture): bez PIT-11 danina odmawia.
    pit37.zapisz(
        conn,
        rok=2026,
        rodzaj_informacji="PIT-11",
        platnik_nazwa="Pracodawca Testowy sp. z o.o.",
        platnik_nip="5252248481",
        zrodlo="stosunek_pracy",
        przychod=Decimal("100000.00"),
        koszty_uzyskania=Decimal("0.00"),
        dochod=Decimal("100000.00"),
        zaliczka=Decimal("11000.00"),
        skladki_spoleczne=Decimal("10000.00"),
        dzisiaj=date(2030, 1, 1),
    )


def test_pobierz_dane_danina_deleguje_do_modulu_domenowego(tmp_path, conn):
    _rok_2026_skala_gotowy(conn, przychod="50000.00")

    dane = uslugi_podatki.pobierz_dane_danina_solidarnosciowa(_cfg(tmp_path), conn, 2026)

    assert isinstance(dane, danina_solidarnosciowa.DaninaSolidarnosciowa)
    # 50 000 z działalności + (100 000 - 10 000) z PIT-11 = 140 000.
    assert dane.podstawa_zrodlowa == Decimal("140000")
    assert dane.czy_nalezna is False


def test_pobierz_dane_danina_propaguje_bledy_bez_zmiany_typu(tmp_path, conn):
    with pytest.raises(PodatkiError, match="2028"):
        uslugi_podatki.pobierz_dane_danina_solidarnosciowa(_cfg(tmp_path), conn, 2028)


def test_zapisz_wydruk_danina_zapisuje_plik_gdy_nalezna(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _rok_2026_skala_gotowy(conn, przychod="1300000.00")

    sciezka = uslugi_podatki.zapisz_wydruk_danina_solidarnosciowa(cfg, conn, 2026)

    assert sciezka.exists()
    assert sciezka.name == "2026-danina-solidarnosciowa.md"
    tresc = sciezka.read_text(encoding="utf-8")
    assert "NALEŻNA" in tresc
    # 1 300 000 + 90 000 = 1 390 000; nadwyżka 390 000 x 4% = 15 600 zł (bez reszty).
    assert "15600 zł" in tresc


def test_zapisz_wydruk_danina_zapisuje_plik_gdy_nie_nalezna(tmp_path, conn):
    """„Nie należy się" jest odpowiedzią wartą zapisania, nie brakiem
    wyniku — plik powstaje w OBU przypadkach."""
    cfg = _cfg(tmp_path)
    _rok_2026_skala_gotowy(conn, przychod="50000.00")

    sciezka = uslugi_podatki.zapisz_wydruk_danina_solidarnosciowa(cfg, conn, 2026)

    assert sciezka.exists()
    tresc = sciezka.read_text(encoding="utf-8")
    assert "NIE JEST należna" in tresc


def test_zapisz_wydruk_danina_rok_niekompletny_odmawia_bez_zapisu_pliku(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil_skala(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    # Remanent końcowy brakuje -> rok niekompletny.
    with pytest.raises(KpirError):
        uslugi_podatki.zapisz_wydruk_danina_solidarnosciowa(cfg, conn, 2026)
    assert not (
        cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-danina-solidarnosciowa.md"
    ).exists()
