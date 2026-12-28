"""Sprzedaż miesiąca i karta faktury: filtry, stany i czynności liczy usługa. Okno i strona dostają gotowe napisy."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bank import rozrachunki
from eliczydlo.bledy import FakturyError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import sprzedaz_widok
from tests.test_uslugi_ksiegi_dokumenty import _wstaw_fakture_sprzedazy, jdg

DZIS = date(2027, 12, 23)


def _bez_zaleglosci() -> rozrachunki.RaportRozrachunkow:
    return rozrachunki.RaportRozrachunkow(dzien_kontrolny=DZIS, nieoplacone_faktury=(), wplaty_bez_faktury=())


def _po_terminie(faktura_id: int, dni: int) -> rozrachunki.RaportRozrachunkow:
    nieoplacona = rozrachunki.FakturaNieoplacona(
        faktura_id=faktura_id,
        numer="FV/2027/1",
        nabywca_nazwa="Gmina Testowa",
        brutto=Decimal("4674.00"),
        do_zaplaty=Decimal("4674.00"),
        waluta="PLN",
        data_wystawienia=date(2027, 11, 30),
        termin_platnosci=date(2027, 11, 30),
        dni_po_terminie=dni,
        powod_bez_terminu=None,
    )
    return rozrachunki.RaportRozrachunkow(
        dzien_kontrolny=DZIS, nieoplacone_faktury=(nieoplacona,), wplaty_bez_faktury=()
    )


def _wiersz(sprzedaz: sprzedaz_widok.SprzedazMiesiaca, faktura_id: int) -> sprzedaz_widok.WierszSprzedazy:
    (wiersz,) = [w for w in sprzedaz.wiersze if w.faktura_id == faktura_id]
    return wiersz


def test_po_terminie_daje_stan_dni_i_czynnosc_wezwania(jdg, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1", data_wystawienia=date(2027, 11, 30))
    monkeypatch.setattr(rozrachunki, "zbuduj_raport", lambda conn, dzien: _po_terminie(faktura, 23))
    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2027-11", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, faktura)
    assert "po_terminie" in wiersz.filtry
    assert wiersz.stan_tekst == "po terminie 23 dni"
    assert "wezwanie" in wiersz.czynnosci


def test_dzien_terminu_nie_jest_po_terminie_i_nie_ma_wezwania(jdg, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1", data_wystawienia=date(2027, 11, 30))
    monkeypatch.setattr(rozrachunki, "zbuduj_raport", lambda conn, dzien: _po_terminie(faktura, 0))
    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2027-11", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, faktura)
    assert "po_terminie" not in wiersz.filtry
    assert "wezwanie" not in wiersz.czynnosci


def test_niezaksiegowana_faktura_jest_do_zalatwienia_a_nie_w_innym_miesiacu(
    jdg, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/2", data_wystawienia=date(2027, 12, 10))
    monkeypatch.setattr(rozrachunki, "zbuduj_raport", lambda conn, dzien: _bez_zaleglosci())
    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2028-01", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, faktura)
    assert "do_zalatwienia" in wiersz.filtry
    assert "wszystkie" not in wiersz.filtry
    assert sprzedaz.liczniki.wszystkie == 0
    assert sprzedaz.liczniki.do_zalatwienia >= 1


def test_odrzucona_niezastapiona_jest_do_zalatwienia_a_zastapiona_nie(jdg, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, conn = jdg
    odrzucona = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/3", data_wystawienia=date(2027, 12, 10))
    conn.execute("UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = 'test' WHERE id = ?", (odrzucona,))
    conn.commit()
    monkeypatch.setattr(rozrachunki, "zbuduj_raport", lambda conn, dzien: _bez_zaleglosci())

    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2027-12", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, odrzucona)
    assert "do_zalatwienia" in wiersz.filtry
    assert wiersz.stan_tekst == "Odrzucona przez KSeF"
    assert "komplet" not in wiersz.stan_tekst
    assert "wystaw_zastepcza" in wiersz.czynnosci

    zastepca = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/4", data_wystawienia=date(2027, 12, 11))
    conn.execute("UPDATE faktura_sprzedazy SET zastepuje_fakture_id = ? WHERE id = ?", (odrzucona, zastepca))
    conn.commit()
    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2027-12", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, odrzucona)
    assert "do_zalatwienia" not in wiersz.filtry
    assert "wystaw_zastepcza" not in wiersz.czynnosci


@pytest.mark.parametrize(
    "status,stan",
    [("robocza", "Niedokończona"), ("wyslana", "Wysyłka w toku, KSeF jeszcze nie odpowiedział")],
)
def test_stan_szkicu_i_wysylki_w_toku_bez_slowa_komplet(
    jdg, monkeypatch: pytest.MonkeyPatch, status: str, stan: str
) -> None:
    cfg, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/5", data_wystawienia=date(2027, 12, 10))
    conn.execute("UPDATE faktura_sprzedazy SET status = ?, nr_ksef = NULL WHERE id = ?", (status, faktura))
    conn.commit()
    monkeypatch.setattr(rozrachunki, "zbuduj_raport", lambda conn, dzien: _bez_zaleglosci())
    sprzedaz = sprzedaz_widok.sprzedaz_miesiaca(cfg, conn, "2027-12", dzisiaj=DZIS, srodowisko="test")
    wiersz = _wiersz(sprzedaz, faktura)
    assert wiersz.stan_tekst == stan
    assert "komplet" not in wiersz.stan_tekst
    assert "offline" not in wiersz.stan_tekst


def test_dane_zastepczej_z_odrzuconej_faktury_z_adresem_i_data(jdg) -> None:
    _, conn = jdg
    faktura = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/6", data_sprzedazy=date(2027, 11, 10), data_wystawienia=date(2027, 11, 10))
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = 'test', nabywca_adres = ? WHERE id = ?",
        ("ul. Testowa 1, 00-001 Warszawa", faktura),
    )
    conn.commit()
    dane = sprzedaz_widok.dane_zastepczej(conn, faktura)
    assert (dane.nabywca_adres_l1, dane.nabywca_adres_l2) == ("ul. Testowa 1", "00-001 Warszawa")
    assert dane.data_sprzedazy == "2027-11-10"
    assert dane.zaliczki == ()


def test_dane_zastepczej_odmawia_obcego_id(jdg) -> None:
    _, conn = jdg
    with pytest.raises(FakturyError) as blad:
        sprzedaz_widok.dane_zastepczej(conn, 999_999)
    assert blad.value.kod == "faktury.wystaw_faktury"
