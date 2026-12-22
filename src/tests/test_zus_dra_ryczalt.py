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
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zus import kedu
from tests.conftest import XSD_DIR
from tests.test_uslugi_ryczalt import _dodaj, _zbuduj_baze
from tests.test_zus_kedu import DZIS, _baza, _dane_dra, _pole


def test_skladka_ryczaltu_w_dra_liczy_sie_z_ewidencji(tmp_path):
    _cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        wynik, podstawa, przychod = uslugi_zus._zdrowotna_wlasciciela(
            conn, "2026-03", Decimal("3499.50"), _cfg.data_rozpoczecia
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


def test_dra_ryczaltu_odejmuje_skladki_spoleczne_od_przychodu_do_progu(tmp_path):
    # Art. 81 ust. 2g: przychód 65 000 zł minus składki społeczne 10 000 zł zapłacone do czerwca to próg 55 000 zł.
    # Składka z 60 % przeciętnego wynagrodzenia: 5 537,18 zł × 9 % = 498,35 zł. DRA niesie w p13 właśnie 55 000 zł.
    _cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(conn, kwota="65000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 1, 15))
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            data_wplaty=date(2026, 6, 20),
            okres="2026-01",
            kwota=Decimal("10000"),
        )
        wynik, podstawa, przychod = uslugi_zus._zdrowotna_wlasciciela(
            conn, "2026-06", Decimal("3499.50"), _cfg.data_rozpoczecia
        )
    finally:
        conn.close()
    assert przychod == Decimal("55000")
    assert podstawa == Decimal("5537.18")
    assert wynik.skladka == Decimal("498.35")


def test_dra_ryczaltu_przy_skladkach_wyzszych_od_przychodu_niesie_zero(tmp_path):
    # Przychód stycznia 1 000 zł, składki społeczne za styczeń 1 926 zł: wynik minus 926 zł. Ujemnej kwoty KEDU nie
    # przyjmuje, więc p13 to 0 zł (jak przy stracie w bloku XI). Próg 60 % daje podstawę 5 537,18 zł i składkę
    # 498,35 zł, jak przy zerowym przychodzie.
    _cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(conn, kwota="1000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 1, 15))
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            data_wplaty=date(2026, 1, 25),
            okres="2026-01",
            kwota=Decimal("1926"),
        )
        wynik, podstawa, przychod = uslugi_zus._zdrowotna_wlasciciela(
            conn, "2026-01", Decimal("3499.50"), _cfg.data_rozpoczecia
        )
    finally:
        conn.close()
    assert przychod == Decimal("0")
    assert podstawa == Decimal("5537.18")
    assert wynik.skladka == Decimal("498.35")


def test_skladka_ryczaltu_w_dra_przy_braku_przychodu_jest_minimalna_podstawa_zero(tmp_path):
    # Próg niski (60 %) obejmuje także zero przychodów narastająco, więc bez wpisów podstawa
    # to te same 60 % przeciętnego wynagrodzenia.
    _cfg, conn = _zbuduj_baze(tmp_path)
    try:
        wynik, podstawa, _przychod = uslugi_zus._zdrowotna_wlasciciela(
            conn, "2026-03", Decimal("3499.50"), _cfg.data_rozpoczecia
        )
    finally:
        conn.close()
    assert wynik.forma == "ryczalt"
    assert podstawa == Decimal("5537.18")
    assert wynik.skladka == Decimal("498.35")


def test_kwiecien_ryczaltu_bez_rocznego_rozliczenia_nie_odmawia(tmp_path):
    # Ryczałt nie ma rocznego rozliczenia w art. 81 ust. 2 (tylko art. 27, 30c, 30ca), więc
    # `_roczne_rozliczenie_wlasciciela` zwraca None zamiast odmowy. Bez poprawki woła
    # `rozliczenie_roczne_skladki` i pada na formie ryczałtu, a kwiecień traci całą DRA.
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        roczna = uslugi_zus._roczne_rozliczenie_wlasciciela(cfg, conn, "2026-04", date(2026, 5, 10), "051000")
    finally:
        conn.close()
    assert roczna is None
    dane = _dane_dra(
        okres="2026-04", forma="ryczalt", dochod_podstawy=Decimal("0"), przychod_roku=Decimal("10000"),
        podstawa=Decimal("5537.18"), skladka=Decimal("498.35"), roczna=None,
    )
    xml = kedu.buduj_xml(dane, katalog_xsd=XSD_DIR)
    assert etree.fromstring(xml).xpath("/k:KEDU/k:ZUSDRA/k:XII", namespaces={"k": kedu.PRZESTRZEN_NAZW}) == []


def test_dra_kedu_wlasciciela_na_ryczalcie_powyzej_60_tys_niesie_plik_z_kwotami(tmp_path):
    # Przez publiczną ścieżkę `dra_kedu` (JDG bez płatnika, bez osób), nie przez prywatne funkcje.
    # Ręcznie (art. 81 ust. 2f ustawy o świadczeniach): przychód narastająco 65 000 zł jest powyżej progu
    # 60 000 zł, więc 100 % przeciętnego wynagrodzenia: 9 228,64 zł. Składka 9 228,64 × 9 % = 830,5776,
    # po zaokrągleniu 830,58 zł. Plik niesie XI p13 = 65 000,00, p16 = 9228.64, p17 = 830.58 i IX.02 = 830.58
    # (sama zdrowotna, zakres bez składek społecznych).
    _plik_config, cfg, conn = _baza(
        tmp_path, forma_profilu="ryczalt", od=date(2026, 1, 1), podstawa_er_z_etatu=None
    )
    try:
        _dodaj(conn, kwota="65000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 1, 15))
        wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-03", dzis=DZIS)
    finally:
        conn.close()
    assert wynik.forma == "ryczalt"
    assert wynik.przychod_roku == Decimal("65000")
    assert wynik.podstawa == Decimal("9228.64")
    assert wynik.skladka == Decimal("830.58")
    assert wynik.do_zaplaty == Decimal("830.58")
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p13") == "65000.00"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p16") == "9228.64"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p17") == "830.58"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "830.58"
