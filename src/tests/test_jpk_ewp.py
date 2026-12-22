"""JPK_EWP(4): generator (`jpk/ewp.py`) i walidacja wobec schematu MF.

Schemat `JPK_EWP(4)_schemat.xsd` to kopia bajt w bajt z MF (SHA-256 sprawdzona
przy dodaniu do repo); test waliduje realny XML, nie maskę.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.jpk import ewp
from eliczydlo.podatki import ryczalt

_NS = {"jpk": "http://jpk.mf.gov.pl/wzor/2024/10/30/10301/"}
_WYTWORZONO = datetime(2027, 2, 1, 10, 0, 0, tzinfo=UTC)
_XSD = SCHEMATY_XSD_DOMYSLNE / ewp.NAZWA_XSD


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


def _xml(
    wiersze: tuple[ewp.WierszEWP, ...] | None = None,
    wytworzenie: datetime = _WYTWORZONO,
    cel_zlozenia: int = ewp.CEL_NA_ZADANIE,
) -> bytes:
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
        data_wytworzenia=wytworzenie,
        cel_zlozenia=cel_zlozenia,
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
    ewp.waliduj(_xml(), _XSD)


def test_schemat_odrzuca_stawke_spoza_enumeracji_k_9():
    with pytest.raises(PodatkiError) as blad:
        ewp.waliduj(_xml(_wiersze(stawka_drugiego="9")), _XSD)
    assert blad.value.kod == "ryczalt.jpk_ewp_poza_schematem"


#: Punkt 1b (stawka 17%) obowiązuje od 1.01.2027, więc na 2026 nie ma stawki do przepuszczenia przez K_9.
_PUNKT_OD_ROKU = {"1b": 2027}


@pytest.mark.parametrize(
    ("punkt", "dzien"),
    [
        (punkt, dzien)
        for punkt in sorted(ryczalt.STAWKI_PUNKTOW)
        for dzien in (date(2026, 6, 1), date(2027, 6, 1))
        if dzien.year >= _PUNKT_OD_ROKU.get(punkt, 0)
    ],
)
def test_kazda_stawka_rejestru_przechodzi_enumeracje_k_9(punkt, dzien):
    """Każda stawka, którą ewidencja zapisuje, musi przejść enumerację K_9 w XSD
    MF. Inaczej program zapisałby wpis, który urząd odrzuci."""
    stawka = ryczalt.stawka_procent_tekst(ryczalt.stawka_punktu(punkt, dzien))
    wiersz = ewp.WierszEWP(
        lp=1,
        data_wpisu=dzien,
        data_uzyskania=dzien,
        numer_dowodu="FV/2026/1",
        kwota=Decimal("100.00"),
        stawka_procent=stawka,
    )
    ewp.waliduj(_xml((wiersz,)), _XSD)


def test_kolumny_5_7_faktury_w_ksef_sa_w_pliku_i_przechodza_schemat():
    # Faktura w KSeF: K_5 numer KSeF, K_6 kod kraju, K_7 identyfikator kontrahenta, w kolejności wzoru (po K_4).
    wiersz = ewp.WierszEWP(
        lp=1,
        data_wpisu=date(2026, 3, 1),
        data_uzyskania=date(2026, 3, 1),
        numer_dowodu="FV/1",
        kwota=Decimal("1000"),
        stawka_procent="8.5",
        nr_ksef="5260000000-20260115-0123AB-456CDE-7F",
        kontrahent_kraj="PL",
        kontrahent_id="5260000000",
    )
    xml = _xml((wiersz,))

    ewp.waliduj(xml, _XSD)
    kolumny = {
        etree.QName(el).localname: el.text
        for el in etree.fromstring(xml).iter()
        if etree.QName(el).localname.startswith("K_")
    }
    assert list(kolumny) == ["K_1", "K_2", "K_3", "K_4", "K_5", "K_6", "K_7", "K_8", "K_9"]
    assert kolumny["K_5"] == "5260000000-20260115-0123AB-456CDE-7F"
    assert (kolumny["K_6"], kolumny["K_7"]) == ("PL", "5260000000")


def test_naiwny_czas_wytworzenia_odrzucony():
    with pytest.raises(ValueError):
        _xml(wytworzenie=datetime(2027, 2, 1, 10, 0, 0))


def test_naglowek_niesie_czas_utc_niezaleznie_od_strefy():
    """Nagłówek ma literę `Z`, więc wartość musi być w UTC. Czas o godzinę
    późniejszy w strefie +01:00 to ta sama chwila co 10:00 UTC."""
    o_godzine_pozniej = timezone(timedelta(hours=1))
    korzen = etree.fromstring(_xml(wytworzenie=datetime(2027, 2, 1, 11, 0, 0, tzinfo=o_godzine_pozniej)))
    assert korzen.findtext("jpk:Naglowek/jpk:DataWytworzeniaJPK", namespaces=_NS) == "2027-02-01T10:00:00Z"


def test_cel_zlozenia_trafia_do_naglowka_i_przechodzi_schemat():
    """HIGH 1: CelZlozenia 0 (na żądanie), 1 (po raz pierwszy) i 2 (korekta) idą do nagłówka i
    przechodzą XSD. Schemat MF dopuszcza 0, 1 i 2 w TCelZlozenia."""
    for cel in (0, 1, 2):
        assert etree.fromstring(_xml(cel_zlozenia=cel)).findtext(
            "jpk:Naglowek/jpk:CelZlozenia", namespaces=_NS
        ) == str(cel)
        ewp.waliduj(_xml(cel_zlozenia=cel), _XSD)


def test_cel_spoza_schematu_odrzucony_przed_xml():
    """Wartość spoza TCelZlozenia (0, 1, 2) nie dochodzi do XML."""
    with pytest.raises(ValueError):
        _xml(cel_zlozenia=3)


def test_ujemna_korekta_k_8_przechodzi_schemat_i_pomniejsza_sume():
    """HIGH 2: korekta to wiersz z ujemnym K_8. TKwotowy nie ma dolnej granicy, więc schemat
    MF ma ją przyjąć, a SumaPrzychodow to suma ze znakiem."""
    wiersze = (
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
            data_uzyskania=date(2026, 3, 5),
            numer_dowodu="KFV/2026/1",
            kwota=Decimal("-250.00"),
            stawka_procent="17",
        ),
    )
    korzen = etree.fromstring(_xml(wiersze))
    assert korzen.findtext("jpk:EWPCtrl/jpk:SumaPrzychodow", namespaces=_NS) == "750.00"
    assert [w.findtext("jpk:K_8", namespaces=_NS) for w in korzen.findall("jpk:EWPWiersz", namespaces=_NS)] == [
        "1000.00",
        "-250.00",
    ]
    ewp.waliduj(_xml(wiersze), _XSD)
