"""Ewidencja przychodów ryczałtowca (`uslugi.ryczalt`) na prawdziwej bazie
(migracja 0066): stawka z dnia uzyskania, odmowy przed zapisem, ewidencja roku,
odmowa JPK_EWP(4) bez wpisów w okresie i wybór punktów na formularzu."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import kontekst_testowy, oznacz_podmiot


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "dane/test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def baza(tmp_path):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _dodaj(conn, *, kwota: str = "1000", punkt: str = "1", dowod: str = "FV/1", data_uzyskania=date(2026, 3, 1)):
    return uslugi_ryczalt.dodaj_przychod(
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=data_uzyskania,
        kwota=Decimal(kwota),
        punkt=punkt,
        numer_dowodu=dowod,
        data_wpisu=date(2026, 3, 2),
    )


def _liczba(conn, sql: str) -> int:
    return int(conn.execute(sql).fetchone()[0])


def test_wpis_zapisuje_stawke_z_dnia_uzyskania_i_dziennik(baza):
    _cfg_, conn = baza
    wpis = _dodaj(conn, kwota="1000.5", punkt=" 1 ", dowod=" FV/1 ")
    assert wpis.stawka_procent == "17"
    assert wpis.kwota == Decimal("1000.50")
    assert wpis.numer_dowodu == "FV/1"
    wiersz = conn.execute("SELECT punkt, stawka_procent, kwota, numer_dowodu FROM ryczalt_przychod").fetchone()
    assert tuple(wiersz) == ("1", "17", "1000.50", "FV/1")
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_przychod_dodaj'") == 1


@pytest.mark.parametrize("punkt", ["4", "8", "1b", "9"])
def test_odmowa_punktu_nie_zostawia_wiersza(baza, punkt):
    _cfg_, conn = baza
    with pytest.raises(PodatkiError):
        _dodaj(conn, punkt=punkt)
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 0


@pytest.mark.parametrize(
    ("kwota", "kod"),
    [
        ("0", "ryczalt.kwota_niedodatnia"),
        ("-5", "ryczalt.kwota_niedodatnia"),
        ("10.001", "ryczalt.kwota_za_dokladna"),
    ],
)
def test_zla_kwota_odmawia_przed_zapisem(baza, kwota, kod):
    _cfg_, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(conn, kwota=kwota)
    assert blad.value.kod == kod
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 0


def test_pusty_numer_dowodu_odmawia(baza):
    _cfg_, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(conn, dowod="   ")
    assert blad.value.kod == "ryczalt.numer_dowodu_pusty"


def test_ewidencja_roku_od_najstarszego_i_suma(baza):
    _cfg_, conn = baza
    _dodaj(conn, kwota="200", dowod="FV/2", data_uzyskania=date(2026, 5, 1))
    _dodaj(conn, kwota="100", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _dodaj(conn, kwota="50", dowod="FV/3", data_uzyskania=date(2025, 12, 31))
    ewidencja = uslugi_ryczalt.ewidencja(conn, 2026)
    assert [w.numer_dowodu for w in ewidencja.wiersze] == ["FV/1", "FV/2"]
    assert ewidencja.suma == Decimal("300")


def test_jpk_ewp_okres_bez_wpisow_odmawia_bez_pliku(baza, tmp_path):
    cfg, conn = baza
    _dodaj(conn, data_uzyskania=date(2026, 3, 1))
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zapisz_jpk_ewp(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            od=date(2025, 1, 1),
            do=date(2025, 12, 31),
            data_wytworzenia=datetime(2026, 1, 1, 9, 0, 0),
        )
    assert blad.value.kod == "ryczalt.jpk_ewp_brak_wpisow"
    assert not any(tmp_path.rglob("JPK_EWP_*"))


def test_jpk_ewp_okres_odwrocony_odmawia(baza):
    cfg, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ryczalt.zapisz_jpk_ewp(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            od=date(2026, 2, 1),
            do=date(2026, 1, 1),
            data_wytworzenia=datetime(2026, 1, 1, 9, 0, 0),
        )
    assert blad.value.kod == "ryczalt.okres_odwrocony"


def test_punkty_do_wyboru_w_kolejnosci_artykulu_z_odmowami_widocznymi():
    punkty = uslugi_ryczalt.punkty_do_wyboru()
    assert [p for p, _ in punkty] == ["1", "1b", "2", "2a", "2b", "3", "4", "5", "6", "7", "8"]
    etykiety = dict(punkty)
    assert etykiety["1"] == "pkt 1"
    assert etykiety["4"] == "pkt 4 (program tego punktu nie przyjmuje)"
