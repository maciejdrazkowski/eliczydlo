"""JPK_EWP(4): generator (`jpk/ewp.py`) i walidacja wobec schematu MF.

Schemat `JPK_EWP(4)_schemat.xsd` to kopia bajt w bajt z MF (SHA-256 sprawdzona
przy dodaniu do repo); test waliduje realny XML, nie maskę.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
import xmlschema
from lxml import etree

from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.jpk import ewp

_NS = {"jpk": "http://jpk.mf.gov.pl/wzor/2024/10/30/10301/"}
_WYTWORZONO = datetime(2027, 2, 1, 10, 0, 0)


def _wiersze(stawka_drugiego: str = "8.5") -> tuple[ewp.WierszEWP, ...]:
    return (
        ewp.WierszEWP(
            lp=1,
            data_wpisu=date(2026, 3, 2),
            data_uzyskania=date(2026, 3, 1),
            numer_dowodu="FV/2026/1",
            kwota=Decimal("1000.00"),
            stawka_procent="17",
        ),
        ewp.WierszEWP(
            lp=2,
            data_wpisu=date(2026, 3, 5),
            data_uzyskania=date(2026, 3, 4),
            numer_dowodu="FV/2026/2",
            kwota=Decimal("250.5"),
            stawka_procent=stawka_drugiego,
        ),
    )


def _xml(wiersze: tuple[ewp.WierszEWP, ...] | None = None) -> bytes:
    return ewp.buduj_xml(
        wiersze if wiersze is not None else _wiersze(),
        nip="1122003017",
        imie="Jan",
        nazwisko="Testowy",
        data_urodzenia=date(1990, 1, 1),
        email="eliczydlo@example.test",
        kod_urzedu="0202",
        data_od=date(2026, 1, 1),
        data_do=date(2026, 12, 31),
        data_wytworzenia=_WYTWORZONO,
    )


def test_suma_i_liczba_wierszy_w_ctrl():
    korzen = etree.fromstring(_xml())
    assert korzen.findtext("jpk:EWPCtrl/jpk:LiczbaWierszy", namespaces=_NS) == "2"
    assert korzen.findtext("jpk:EWPCtrl/jpk:SumaPrzychodow", namespaces=_NS) == "1250.50"


def test_wiersze_niosa_pola_k_zgodne_z_ewidencja():
    wiersze = etree.fromstring(_xml()).findall("jpk:EWPWiersz", namespaces=_NS)
    assert [w.findtext("jpk:K_9", namespaces=_NS) for w in wiersze] == ["17", "8.5"]
    assert [w.findtext("jpk:K_8", namespaces=_NS) for w in wiersze] == ["1000.00", "250.50"]
    assert wiersze[0].findtext("jpk:K_3", namespaces=_NS) == "2026-03-01"
    assert wiersze[0].findtext("jpk:K_4", namespaces=_NS) == "FV/2026/1"


def test_generowanie_jest_deterministyczne_przy_wstrzyknietej_dacie():
    assert _xml() == _xml()


def test_plik_przechodzi_walidacje_schematu_mf():
    ewp.waliduj(_xml(), SCHEMATY_XSD_DOMYSLNE / ewp.NAZWA_XSD)


def test_schemat_odrzuca_stawke_spoza_enumeracji_k_9():
    with pytest.raises(xmlschema.XMLSchemaValidationError):
        ewp.waliduj(_xml(_wiersze(stawka_drugiego="9")), SCHEMATY_XSD_DOMYSLNE / ewp.NAZWA_XSD)
