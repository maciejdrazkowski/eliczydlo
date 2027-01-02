"""Proporcja VAT: przykłady X-01 do X-15 z opisu kroku N04-2-7, zapis, odczyt i związek proporcji."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.vat import reguly_proporcja
from eliczydlo.moduly.vat import usluga_proporcja as usluga
from eliczydlo.moduly.vat.dane_proporcja import CelProporcji, DaneProporcji, RodzajProporcji
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.obliczenie import wczytaj_obliczenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Dzień, w którym firma jest czynna przez cały rok 2026, więc każdy fakt z przepisów już obowiązuje.
DZIEN = date(2026, 12, 31)


def _cechy(vat: StatusVat) -> Cechy:
    return Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=vat)


def _firma(*okresy: OkresCech) -> Firma:
    return Firma(id="firma-testowa", nazwa="Firma testowa", okresy=okresy)


def _czynna_2026() -> Firma:
    return _firma(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=_cechy(StatusVat.CZYNNY)))


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    yield replace(kontekst_testowy(conn), firma=_czynna_2026(), przepisy=wczytaj())
    conn.close()


def _dane(
    licznik: str,
    mianownik: str,
    *,
    rodzaj: RodzajProporcji = RodzajProporcji.SPRZEDAZ,
    cel: CelProporcji = CelProporcji.WSTEPNA,
    niereprezentatywna: bool = False,
    szacunkowa: str | None = None,
    uproszczenie: bool = False,
    nieodliczony: str | None = None,
    pierwsze: date | None = None,
    jpk: date | None = None,
) -> DaneProporcji:
    return DaneProporcji(
        rodzaj=rodzaj,
        cel=cel,
        licznik=Decimal(licznik),
        mianownik=Decimal(mianownik),
        niereprezentatywna=niereprezentatywna,
        szacunkowa=None if szacunkowa is None else Decimal(szacunkowa),
        uproszczenie=uproszczenie,
        nieodliczony_rok=None if nieodliczony is None else Decimal(nieodliczony),
        pierwsze_zastosowanie=pierwsze,
        przeslanie_jpk=jpk,
    )


def _proporcja(k: Kontekst, d: DaneProporcji, dzien: date = DZIEN) -> Decimal:
    return usluga.proporcja(k, d, dzien).kwota("proporcja").wartosc


def test_x01_proporcja_zaokragla_w_gore_do_procenta(k: Kontekst) -> None:
    assert _proporcja(k, _dane("72000", "100000")) == Decimal("0.72")
    assert _proporcja(k, _dane("72001", "100000")) == Decimal("0.73")


def test_x02_uproszczenie_do_100_procent_gdy_nieodliczony_ponizej_10000(k: Kontekst) -> None:
    assert _proporcja(k, _dane("98000", "100000", uproszczenie=True, nieodliczony="9999.00")) == Decimal("0.98")
    assert _proporcja(k, _dane("98001", "100000", uproszczenie=True, nieodliczony="9999.00")) == Decimal("1")


def test_x03_nieodliczony_rowny_lub_wiekszy_od_10000_nie_daje_100_procent(k: Kontekst) -> None:
    assert _proporcja(k, _dane("98001", "100000", uproszczenie=True, nieodliczony="10000.00")) == Decimal("0.99")
    assert _proporcja(k, _dane("98001", "100000", uproszczenie=True, nieodliczony="10001.00")) == Decimal("0.99")


def test_x04_uproszczenie_do_2_procent_daje_zero(k: Kontekst) -> None:
    assert _proporcja(k, _dane("1000", "100000", uproszczenie=True)) == Decimal("0")
    assert _proporcja(k, _dane("2000", "100000", uproszczenie=True)) == Decimal("0")
    assert _proporcja(k, _dane("2001", "100000", uproszczenie=True)) == Decimal("0.03")


def test_x05_bez_uproszczenia_98_001_daje_099(k: Kontekst) -> None:
    assert _proporcja(k, _dane("98001", "100000")) == Decimal("0.99")


def test_x06_prog_30000_zl_decyduje_o_proporcji_szacunkowej(k: Kontekst) -> None:
    ponizej = usluga.proporcja(k, _dane("15000", "29999", szacunkowa="0.60"), DZIEN)
    assert ponizej.kwota("proporcja").wartosc == Decimal("0.60")
    assert ponizej.ustalenie("szacunek").wartosc is True
    rowny = usluga.proporcja(k, _dane("15000", "30000", szacunkowa="0.60"), DZIEN)
    assert rowny.kwota("proporcja").wartosc == Decimal("0.50")
    assert rowny.ustalenie("szacunek").wartosc is False
    assert _proporcja(k, _dane("15000", "30001", szacunkowa="0.60")) == Decimal("0.50")


def test_x07_zawiadomienie_wczesniej_przez_dzien_przeslania_jpk(k: Kontekst) -> None:
    d = _dane(
        "50000", "100000", niereprezentatywna=True, szacunkowa="0.605",
        pierwsze=date(2026, 9, 10), jpk=date(2026, 10, 20),
    )
    o = usluga.proporcja(k, d, DZIEN)
    assert o.kwota("proporcja").wartosc == Decimal("0.61")
    assert o.ustalenie("termin_zawiadomienia").wartosc == date(2026, 10, 20)


def test_x08_bez_dnia_jpk_zawiadomienie_w_terminie_ustawowym(k: Kontekst) -> None:
    d = _dane("50000", "100000", niereprezentatywna=True, szacunkowa="0.605", pierwsze=date(2026, 9, 10))
    o = usluga.proporcja(k, d, DZIEN)
    assert o.ustalenie("termin_zawiadomienia").wartosc == date(2026, 10, 26)


def test_x09_szacunek_bez_proporcji_szacunkowej_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.proporcja(k, _dane("5000", "10000"), DZIEN)
    assert blad.value.kod == "vat.proporcja_szacunkowa_brak"
    assert blad.value.pole == "szacunkowa"


def test_x10_uproszczenie_bez_nieodliczonego_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.proporcja(k, _dane("99000", "100000", uproszczenie=True), DZIEN)
    assert blad.value.kod == "vat.nieodliczony_nieznany"
    assert blad.value.pole == "nieodliczony_rok"


def test_x11_dzialalnosc_zaokragla_w_gore_i_zerowy_mianownik_to_odmowa(k: Kontekst) -> None:
    assert _proporcja(k, _dane("1501", "2000", rodzaj=RodzajProporcji.DZIALALNOSC)) == Decimal("0.76")
    with pytest.raises(Odmowa) as blad:
        usluga.proporcja(k, _dane("1501", "0", rodzaj=RodzajProporcji.DZIALALNOSC), DZIEN)
    assert blad.value.kod == "vat.proporcja_bez_obrotu"


def test_x12_firma_zwolniona_nie_liczy_proporcji_za_rok(k: Kontekst) -> None:
    zwolniona = replace(
        k,
        firma=_firma(OkresCech(okno=Okno(od=date(2025, 1, 1), do=None), cechy=_cechy(StatusVat.ZWOLNIONY))),
    )
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_proporcje(zwolniona, 2025, _dane("72001", "100000"))
    assert blad.value.kod == "vat.tylko_czynny"
    # Ta sama dana dla firmy czynnej daje 0,73.
    assert _proporcja(k, _dane("72001", "100000")) == Decimal("0.73")


def test_x13_zakonczony_rok_nie_szacuje_i_nie_zawiadamia(k: Kontekst) -> None:
    d = _dane(
        "10000", "20000", cel=CelProporcji.ZAKONCZONY_ROK, niereprezentatywna=True,
        szacunkowa="0.80", pierwsze=date(2026, 9, 10),
    )
    o = usluga.proporcja(k, d, DZIEN)
    assert o.kwota("proporcja").wartosc == Decimal("0.50")
    assert o.ustalenie("szacunek").wartosc is False
    with pytest.raises(KeyError):
        o.ustalenie("termin_zawiadomienia")


def test_x14_rok_zapisuje_proporcje_z_ostatniego_dnia_czynnej_czesci(k: Kontekst) -> None:
    czesciowo = replace(
        k,
        firma=_firma(
            OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 6, 30)), cechy=_cechy(StatusVat.ZWOLNIONY)),
            OkresCech(okno=Okno(od=date(2026, 7, 1), do=None), cechy=_cechy(StatusVat.CZYNNY)),
        ),
    )
    numer = usluga.zapisz_proporcje(czesciowo, 2026, _dane("72001", "100000"))
    o = wczytaj_obliczenie(k.conn, numer)
    assert o is not None
    assert o.dzien == DZIEN
    assert o.kwota("proporcja").wartosc == Decimal("0.73")


def test_x15_zwiazek_mnozy_zapisane_proporcje_wstepne(k: Kontekst) -> None:
    usluga.zapisz_proporcje(k, 2026, _dane("80", "100", rodzaj=RodzajProporcji.DZIALALNOSC))
    usluga.zapisz_proporcje(k, 2026, _dane("70000", "100000"))
    assert usluga.zwiazek(k, 2026) == Decimal("0.56")


def test_x15_zwiazek_bez_zapisow_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zwiazek(k, 2026)
    assert blad.value.kod == "vat.brak_proporcji"
    assert blad.value.komunikat == "Nie zapisano proporcji za 2026."


def test_x15_brak_proporcji_jest_kodem_uslugi_a_nie_reguly() -> None:
    assert "vat.brak_proporcji" in usluga.KODY_ODMOW
    assert "vat.brak_proporcji" not in reguly_proporcja.KODY_ODMOW
