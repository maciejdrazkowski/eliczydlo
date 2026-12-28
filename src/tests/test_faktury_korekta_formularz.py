"""Data, w której przyczyna podwyżki powstała, od formularza do usługi (`koryguj_fakture_z_formularza`).

Okno, strona i CLI zlecają korektę tą samą funkcją. Gdy formularz zgubi datę, usługa odpowiada prośbą
„Podaj datę”. Test dowodzi więc przekazania, a nie tylko odmowy: odmowa z inną treścią znaczy, że data doszła.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import BladFormularzaFakturyError, FakturyError
from eliczydlo.faktury import numeracja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.klienci import polecenia
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy
from tests.test_faktury_korekta import conn, cfg, fv2, ksef  # noqa: F401  (fixtury: FV/2026/2 z 10.10.2026, 600,00 zł netto)

_PRZYCZYNA = "Błędna cena na fakturze pierwotnej; zmiana terminu płatności"


class _Zegar(date):
    """Zegar adaptera w listopadzie 2026: korekta online ma datę wystawienia równą dzisiejszej."""

    @classmethod
    def today(cls) -> date:
        return date(2026, 11, 16)

    @classmethod
    def fromisoformat(cls, napis: str) -> date:
        return date.fromisoformat(napis)


def _liczba_faktur(conn) -> int:
    return conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0]


def _zleca(cfg, conn, ksef, **zmiany):
    """Korekta FV/2026/2 z napisów formularza: 600,00 zł netto podnoszone do 900,00 zł w listopadzie 2026."""
    argumenty = dict(
        kontekst=kontekst_testowy("korekta podwyżki w innym miesiącu"),
        numer_korygowanej="FV/2026/2",
        pozycje=["1:900,00"],
        przyczyna=_PRZYCZYNA,
        typ_korekty=2,
        data_wystawienia="2026-11-16",
        termin="2026-11-30",
        srodowisko="test",
        http=ksef,
        przyczyna_od_wystawienia=False,
        data_przyczyny="2026-10-15",
    )
    argumenty.update(zmiany)
    return polecenia.koryguj_fakture_z_formularza(cfg, conn, **argumenty)


def test_data_przyczyny_dociera_do_uslugi_i_odmawia_przed_numerem_i_wysylka(cfg, conn, ksef, fv2, monkeypatch):
    """Ręcznie: FV/2026/2 sprzedana 10.10.2026 na 600,00 zł netto. Korekta TypKorekty=2 podnosi ją do 900,00 zł netto,
    czyli +300,00 zł netto i +69,00 zł VAT (23 %). Przyczyna powstała 15.10.2026, a korekta idzie w listopadzie,
    więc program odmawia, bo przyczyna należy do miesiąca obowiązku faktury. Odmowa idzie przed numerem i wysyłką."""

    def nie_wysylaj(*_a, **_k):
        raise AssertionError("wysyłka korekty mimo odmowy z przyczyną podwyżki")

    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(nie_wysylaj))
    monkeypatch.setattr(polecenia, "date", _Zegar)
    przed = _liczba_faktur(conn)

    with pytest.raises(FakturyError) as blad:
        _zleca(cfg, conn, ksef)

    assert blad.value.kod == "faktury.korekta_niedozwolona"
    # Odmowa niesie datę z formularza (nie prośbę o nią) i dotyczy przyczyny z datą, a nie braku wyboru „tak/nie”.
    assert "Podaj datę" not in str(blad.value)
    assert "2026-10-15" in str(blad.value)
    assert _liczba_faktur(conn) == przed
    assert conn.execute(
        "SELECT count(*) FROM faktura_sprzedazy WHERE koryguje_fakture_id IS NOT NULL"
    ).fetchone()[0] == 0
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None


def test_bez_daty_przyczyny_usluga_prosi_o_date(cfg, conn, ksef, fv2, monkeypatch):
    """Kontrola dla testu wyżej: ta sama korekta bez daty dostaje prośbę „Podaj datę”, więc inna odmowa
    w tamtym teście znaczy, że data doszła do usługi."""
    monkeypatch.setattr(polecenia, "date", _Zegar)
    przed = _liczba_faktur(conn)

    with pytest.raises(FakturyError, match="Podaj datę") as blad:
        _zleca(cfg, conn, ksef, data_przyczyny=None)

    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert _liczba_faktur(conn) == przed
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None


@pytest.mark.parametrize("zla_data", ["15.10.2026", "2026-13-45"])
def test_zla_zapis_daty_przyczyny_to_blad_formularza_przed_numerem(cfg, conn, ksef, fv2, monkeypatch, zla_data):
    monkeypatch.setattr(polecenia, "date", _Zegar)
    przed = _liczba_faktur(conn)

    with pytest.raises(BladFormularzaFakturyError) as blad:
        _zleca(cfg, conn, ksef, data_przyczyny=zla_data)

    assert blad.value.pole == "data_przyczyny"
    assert _liczba_faktur(conn) == przed
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None
