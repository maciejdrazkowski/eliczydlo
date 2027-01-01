"""Stan stopy wypadkowej dla okna i strony: komunikat o braku wpisu i zakres z rejestru.

Do dziewięciu ubezpieczonych stopę daje rozporządzenie (50 % najwyższej stopy, 1,67 %), więc
brak wpisu w kartotece nie jest brakiem. Od dziesięciu płatnik wpisuje stopę sam i bez niej
komunikat „Brak wpisanej stopy” jest uzasadniony. Liczbę zgłoszonych podmieniamy, bo test
pozycji zgłoszeń nie ma tu znaczenia; sprawdzamy tylko, który tekst wychodzi do okna i strony.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

DZIEN = date(2026, 11, 15)


def _cfg(tmp_path, forma: str = "sp_zoo") -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": forma},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _liczba_zgloszonych(monkeypatch, liczba: int) -> None:
    monkeypatch.setattr(
        place_kartoteka,
        "liczba_ubezpieczonych_do_stopy",
        lambda conn, dzien, *, dolicz_wlasciciela: Fraction(liczba + dolicz_wlasciciela),
    )


def _stopa(cfg, conn, kontekst) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


def test_do_dziewieciu_bez_wpisu_nie_pokazuje_braku_stopy(tmp_path, conn, monkeypatch):
    # 9 ubezpieczonych: 50 % z 3,33 % daje 1,665, czyli 1,67 % z rozporządzenia; wpis nie jest potrzebny.
    _liczba_zgloszonych(monkeypatch, 9)
    stan = uslugi_place.stan_stop_wypadkowych(_cfg(tmp_path), conn, dzisiaj=DZIEN)
    assert stan.stopy == []
    assert stan.komunikat is not None
    assert "1,67 %" in stan.komunikat
    assert "Brak wpisanej stopy" not in stan.komunikat


def test_od_dziesieciu_bez_wpisu_brakuje_stopy(tmp_path, conn, monkeypatch):
    _liczba_zgloszonych(monkeypatch, 10)
    stan = uslugi_place.stan_stop_wypadkowych(_cfg(tmp_path), conn, dzisiaj=DZIEN)
    assert stan.stopy == []
    assert stan.komunikat is not None
    assert stan.komunikat.startswith("Brak wpisanej stopy wypadkowej.")


def test_od_dziesieciu_ze_wpisem_komunikatu_nie_ma(tmp_path, conn, kontekst, monkeypatch):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    _liczba_zgloszonych(monkeypatch, 10)
    stan = uslugi_place.stan_stop_wypadkowych(cfg, conn, dzisiaj=DZIEN)
    assert len(stan.stopy) == 1
    assert stan.komunikat is None


def test_wlasciciel_jdg_dolicza_sie_do_progu(tmp_path, conn, monkeypatch):
    # Dziewięciu ubezpieczonych i właściciel JDG to dziesięciu: od tego progu wpis jest obowiązkowy.
    _liczba_zgloszonych(monkeypatch, 9)
    stan = uslugi_place.stan_stop_wypadkowych(_cfg(tmp_path, forma="jdg"), conn, dzisiaj=DZIEN)
    assert stan.komunikat is not None
    assert stan.komunikat.startswith("Brak wpisanej stopy wypadkowej.")


def test_zakres_stopy_z_rejestru(tmp_path, conn, monkeypatch):
    # Najmniejsza 0,40 % i największa 8,12 % z rejestru reguł, tak jak przy wpisie stopy.
    _liczba_zgloszonych(monkeypatch, 0)
    stan = uslugi_place.stan_stop_wypadkowych(_cfg(tmp_path), conn, dzisiaj=DZIEN)
    assert stan.zakres == "od 0,40 do 8,12 %"
