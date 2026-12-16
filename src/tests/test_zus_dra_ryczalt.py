"""Składka zdrowotna ryczałtu w DRA płatnika (`uslugi.zus._zdrowotna_wlasciciela`): kwota
z ewidencji przychodów (art. 81 ust. 2f ustawy o świadczeniach), nie z dochodu.

Ręcznie: przychód narastająco 10 000 zł do progu niskiego, czyli 60 % przeciętnego
wynagrodzenia z IV kwartału 2025 r. 9 228,64 zł (obwieszczenie GUS, M.P. 2026 poz. 117):
podstawa 9 228,64 × 60 % = 5 537,184, po zaokrągleniu 5 537,18 zł; składka 5 537,18 × 9 % =
498,3462, po zaokrągleniu 498,35 zł (art. 79 ust. 1). Ta sama kwota jest w planie kroku K2.18.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zus import kedu
from tests.conftest import XSD_DIR
from tests.test_uslugi_ryczalt import _dodaj, _zbuduj_baze
from tests.test_zus_kedu import _dane_dra


def test_skladka_ryczaltu_w_dra_liczy_sie_z_ewidencji(tmp_path):
    _cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        # Tryb składek społecznych nie dotyczy zdrowotnej ryczałtu, więc przekazujemy None.
        wynik, podstawa, przychod = uslugi_zus._zdrowotna_wlasciciela(
            conn, "2026-03", None, Decimal("3499.50"), _cfg.data_rozpoczecia
        )
    finally:
        conn.close()
    assert wynik.forma == "ryczalt"
    assert podstawa == Decimal("5537.18")
    # Ryczałt nie ma dochodu: podstawa idzie do XI p16, przychód narastająco do p13.
    assert wynik.dochod_podstawy == Decimal("0")
    assert przychod == Decimal("10000")
    assert wynik.stopa == Decimal("0.09")
    assert wynik.skladka == Decimal("498.35")


def test_dra_ryczaltu_niesie_przychod_w_xi_p13_i_podstawe_w_p16(tmp_path):
    # Blok XI przy ryczałcie to p12–p17 wg EWD 2.27 (III.E): p12 forma ryczałt, p13 suma przychodów
    # w bieżącym roku, p14 „false” (składka od przychodów bieżącego roku, nie poprzedniego), p16 podstawa
    # wymiaru, p17 należna składka. Podstawa 5 537,18 zł i składka 498,35 zł jak wyżej.
    dane = _dane_dra(
        okres="2026-03",
        forma="ryczalt",
        dochod_podstawy=Decimal("0"),
        przychod_roku=Decimal("10000"),
        podstawa=Decimal("5537.18"),
        skladka=Decimal("498.35"),
    )
    xml = kedu.buduj_xml(dane, katalog_xsd=XSD_DIR)
    xi = {el.tag.rsplit("}", 1)[-1]: el.text for el in etree.fromstring(xml).xpath("//*[local-name()='XI']/*")}
    assert xi == {
        "p12": "true",
        "p13": "10000.00",
        "p14": "false",
        "p16": "5537.18",
        "p17": "498.35",
    }


def test_dra_ryczaltu_bez_przychodu_odmawia():
    with pytest.raises(NieprawidloweDaneError):
        kedu.buduj_xml(_dane_dra(okres="2026-03", forma="ryczalt"), katalog_xsd=XSD_DIR)


def test_skladka_ryczaltu_w_dra_przy_braku_przychodu_jest_minimalna_podstawa_zero(tmp_path):
    # Próg niski (60 %) obejmuje także zero przychodów narastająco, więc bez wpisów podstawa
    # to te same 60 % przeciętnego wynagrodzenia.
    _cfg, conn = _zbuduj_baze(tmp_path)
    try:
        wynik, podstawa, _przychod = uslugi_zus._zdrowotna_wlasciciela(
            conn, "2026-03", None, Decimal("3499.50"), _cfg.data_rozpoczecia
        )
    finally:
        conn.close()
    assert wynik.forma == "ryczalt"
    assert podstawa == Decimal("5537.18")
    assert wynik.skladka == Decimal("498.35")
