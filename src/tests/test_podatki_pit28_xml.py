"""Generator PIT-28(28) wzór 14369: rachunek pozycji i zgodność z XSD (bez bazy).

Ręczne liczby: przychód 10 000 zł w stawce 12 % (art. 12 ust. 1 pkt 2b), połowa składki
zdrowotnej 498,35 zł z przepisu art. 11 ust. 1a to 249,18 zł (zaokrąglenie połowy w górę do grosza).
Przychód po odliczeniu 10 000 − 249,18 = 9 750,82 zł, podstawa z pełnych złotych (poz. 202) to
9 751 zł, ryczałt 9 751 × 12 % = 1 170,12 zł (poz. 217), należny w pełnych złotych 1 170 zł (poz. 232).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import pit28_xml
from eliczydlo.podatki.pit36_xml import AdresPolski, DanePodatnikaP36
from tests.stare_fikstury import XSD_DIR

_NS = {"p": pit28_xml.NAMESPACE_PIT28}


def _podatnik() -> DanePodatnikaP36:
    adres = AdresPolski(
        wojewodztwo="mazowieckie",
        powiat="Testowy",
        gmina="Testowo",
        miejscowosc="Testowo",
        kod_pocztowy="00-001",
        nr_domu="1",
        ulica="Testowa",
    )
    return DanePodatnikaP36(
        nip="1122003017",
        imie="Jan",
        nazwisko="Testowy",
        data_urodzenia=date(1944, 5, 14),
        adres=adres,
        kod_urzedu="0202",
    )


def _dane(
    *,
    przychody: dict[Decimal, Decimal],
    odliczenie: str = "0",
    skladki: str = "0",
    zaliczki: list[str] | None = None,
    kwartalnie: bool = False,
    rok: int = 2026,
) -> pit28_xml.DanePit28:
    if zaliczki is None:
        zaliczki = ["0"] * 12
    return pit28_xml.DanePit28(
        rok=rok,
        przychody=przychody,
        odliczenie_zdrowotnej=Decimal(odliczenie),
        skladki_spoleczne=Decimal(skladki),
        zaliczki=[Decimal(z) for z in zaliczki],
        kwartalnie=kwartalnie,
    )


def _xml_pozycje(xml: bytes) -> dict[str, str]:
    korzen = etree.fromstring(xml)
    return {el.tag.rsplit("}", 1)[-1]: el.text or "" for el in korzen.xpath("//p:PozycjeSzczegolowe/*", namespaces=_NS)}


def test_jedna_stawka_z_odliczeniem_zgodnie_z_reczna_kalkulacja():
    obl = pit28_xml.wylicz(
        _dane(przychody={Decimal("12"): Decimal("10000")}, odliczenie="249.18", zaliczki=["1170.10"] + ["0"] * 11)
    )
    assert obl.poz["P_30"] == Decimal("10000.00")
    assert obl.poz["P_125"] == Decimal("249.18")
    assert obl.poz["P_137"] == Decimal("9750.82")
    assert obl.poz["P_202"] == Decimal("9751")
    assert obl.poz["P_217"] == Decimal("1170.12")
    assert obl.poz["P_232"] == Decimal("1170")
    assert obl.poz["P_236"] == Decimal("1170")
    # Zaliczki i należny równe: ani dopłaty, ani nadpłaty.
    assert obl.do_zaplaty == Decimal("0")
    assert obl.nadplata == Decimal("0")


def test_odliczenie_rozklada_sie_proporcjonalnie_do_przychodow_stawek():
    # Art. 11 ust. 3: 249,18 zł na 10 000 zł (12 %) i 5 000 zł (17 %): 249,18 × 2/3 = 166,12 zł
    # i 249,18 × 1/3 = 83,06 zł, obie kwoty już równe groszowi, więc bez reszty.
    obl = pit28_xml.wylicz(
        _dane(
            przychody={Decimal("12"): Decimal("10000"), Decimal("17"): Decimal("5000")},
            odliczenie="249.18",
        )
    )
    assert obl.poz["P_125"] == Decimal("166.12")
    assert obl.poz["P_129"] == Decimal("83.06")


def test_reszta_grosza_odliczenia_idzie_na_najwieksza_stawke():
    # 0,01 zł rozłożone na 10 000 i 5 000 zł daje 0,0066 i 0,0033: w dół to 0,00 i 0,00, a grosz
    # dostaje stawka o największym przychodzie, żeby suma odliczeń równała się składce.
    obl = pit28_xml.wylicz(
        _dane(
            przychody={Decimal("12"): Decimal("10000"), Decimal("17"): Decimal("5000")},
            odliczenie="0.01",
        )
    )
    assert obl.poz["P_125"] == Decimal("0.01")
    assert obl.poz["P_129"] == Decimal("0.00")


def test_zaliczki_w_pelnych_zlotych_i_nadplata():
    # 10 000 zł × 3 % = 300 zł należnego. Zaliczki 100,50 zł + 11 × 100 zł: po zaokrągleniu do pełnych
    # złotych 101 + 11 × 100 = 1 201 zł zapłaconych, nadpłata 1 201 − 300 = 901 zł.
    zaliczki = ["100.50"] + ["100"] * 11
    obl = pit28_xml.wylicz(_dane(przychody={Decimal("3"): Decimal("10000")}, zaliczki=zaliczki))
    assert obl.poz["P_232"] == Decimal("300")
    # 100,50 zł zaokrągla się w górę do 101 zł, poz. 239 to pełne złote.
    assert obl.poz["P_239"] == Decimal("101")
    assert obl.poz["P_236"] == Decimal("1201")
    assert obl.nadplata == Decimal("901")
    assert "P_238" in obl.poz
    assert "P_237" not in obl.poz


def test_wplaty_kwartalne_wpisuja_sume_kwartalu_w_miesiac_trzeci():
    # Zaliczki 1..12 zł, każda inna, żeby błędny wycinek (np. `miesieczne[numer : numer + 3]`) dał inną sumę.
    # Ręcznie: I kw. 1+2+3 = 6, II kw. 4+5+6 = 15, III kw. 7+8+9 = 24, IV kw. 10+11+12 = 33, razem 78 (P_236).
    zaliczki = [str(m) for m in range(1, 13)]
    obl = pit28_xml.wylicz(_dane(przychody={Decimal("3"): Decimal("10000")}, zaliczki=zaliczki, kwartalnie=True))
    assert obl.poz["P_241"] == Decimal("6")
    assert obl.poz["P_244"] == Decimal("15")
    assert obl.poz["P_247"] == Decimal("24")
    assert obl.poz["P_250"] == Decimal("33")
    assert obl.poz["P_236"] == Decimal("78")
    assert "P_239" not in obl.poz
    assert obl.poz["P_267"] == Decimal("1")


@pytest.mark.parametrize("rok", [2025, 2027])
def test_rok_bez_wzoru_odmawia_z_kodem(rok):
    with pytest.raises(PodatkiError) as blad:
        pit28_xml.wylicz(_dane(przychody={Decimal("12"): Decimal("1")}, rok=rok))
    assert blad.value.kod == pit28_xml.KOD_BRAK_WZORU


@pytest.mark.parametrize("stawka", ["2", "8", "4"])
def test_stawka_bez_pozycji_odmawia(stawka):
    # 2 % to punkt 8 (odmowa w programie), 8 % i 4 % nie ma w art. 12 ust. 1.
    with pytest.raises(PodatkiError) as blad:
        pit28_xml.wylicz(_dane(przychody={Decimal(stawka): Decimal("1000")}))
    assert blad.value.kod == pit28_xml.KOD_NIEOBSLUGIWANE


def test_odliczenie_zdrowotnej_wieksze_od_przychodu_obcina_sie_do_przychodu():
    # Przychód 100 zł, połowa składki 249,18 zł: zeznanie odlicza 100 zł, a nadwyżka przepada.
    obl = pit28_xml.wylicz(_dane(przychody={Decimal("12"): Decimal("100")}, odliczenie="249.18"))
    assert obl.poz["P_105"] == Decimal("100.00")
    assert obl.poz["P_137"] == Decimal("0.00")
    assert obl.ryczalt_nalezny == Decimal("0")


@pytest.mark.parametrize("kwartalnie", [False, True])
def test_xml_przechodzi_xsd_i_niesie_pozycje_z_rachunku(kwartalnie):
    zaliczki = ["100"] * 12
    obl = pit28_xml.wylicz(
        _dane(
            przychody={Decimal("12"): Decimal("10000"), Decimal("17"): Decimal("5000")},
            odliczenie="249.18",
            zaliczki=zaliczki,
            kwartalnie=kwartalnie,
        )
    )
    xml = pit28_xml.buduj_xml(obl, _podatnik(), rok=2026, katalog_xsd=XSD_DIR)
    pozycje = _xml_pozycje(xml)
    assert pozycje["P_125"] == "166.12"
    assert pozycje["P_129"] == "83.06"
    # 12 %: 10 000 − 166,12 = 9 833,88 zł, podstawa 9 834 zł, ryczałt 9 834 × 12 % = 1 180,08 zł.
    # 17 %: 5 000 − 83,06 = 4 916,94 zł, podstawa 4 917 zł, ryczałt 4 917 × 17 % = 835,89 zł;
    # razem 2 015,97 zł, należny w pełnych złotych 2 016 zł.
    assert pozycje["P_222"] == "835.89"
    assert pozycje["P_224"] == "2015.97"
    assert pozycje["P_232"] == str(obl.ryczalt_nalezny)
    # Zero w stawce bez przychodu nie trafia do pliku, a suma P_35 zostaje.
    assert "P_26" not in pozycje
    assert pozycje["P_35"] == "15000.00"
    if kwartalnie:
        assert pozycje["P_267"] == "1"
        assert "P_239" not in pozycje
    else:
        assert pozycje["P_239"] == "100"
        assert "P_267" not in pozycje


def test_xml_nie_ma_zalacznikow_i_pouczenia_sa_potwierdzone():
    obl = pit28_xml.wylicz(_dane(przychody={Decimal("12"): Decimal("10000")}))
    xml = pit28_xml.buduj_xml(obl, _podatnik(), rok=2026, katalog_xsd=XSD_DIR)
    korzen = etree.fromstring(xml)
    assert korzen.xpath("//p:Zalaczniki", namespaces=_NS) == []
    assert korzen.xpath("string(//p:Pouczenia)", namespaces=_NS) == "1"
    assert korzen.xpath("string(//p:CelZlozenia/@poz)", namespaces=_NS) == "P_6"


def test_xsd_wzoru_ma_rok_od_2026_i_domyslne_nazwy_pozycji():
    # Schemat wzoru 14369: `Rok` z minInclusive 2026, bez wyższej granicy; program trzyma się tej
    # wartości jako roku, za który wzór obowiązuje.
    drzewo = etree.parse(str(XSD_DIR / pit28_xml.PLIK_XSD))
    minimum = drzewo.xpath(
        "//xsd:element[@name='Rok']//xsd:minInclusive/@value",
        namespaces={"xsd": "http://www.w3.org/2001/XMLSchema"},
    )
    assert minimum == ["2026"]
    assert pit28_xml.NAMESPACE_PIT28 == "http://crd.gov.pl/wzor/2026/09/14/14369/"
    assert Path(XSD_DIR / pit28_xml.PLIK_XSD).exists()


def test_skladki_spoleczne_w_poz_98_104_i_f1_na_stawke():
    # Ręcznie: przychód 10 000 zł (12 %), składki społeczne 1 000 zł (art. 11 ust. 1), połowa składki
    # zdrowotnej 249,18 zł. Poz. 98 i 104 = 1 000 zł, poz. 100 = 10 000 − 1 000 = 9 000 zł, F.1 (poz. 114)
    # = 1 000 zł, F.2 (poz. 125) = 249,18 zł, po odliczeniach 10 000 − 1 000 − 249,18 = 8 750,82 zł,
    # podstawa 8 751 zł, ryczałt 8 751 × 12 % = 1 050,12 zł, należny 1 050 zł.
    obl = pit28_xml.wylicz(
        _dane(
            przychody={Decimal("12"): Decimal("10000")},
            odliczenie="249.18",
            skladki="1000",
            zaliczki=["1050"] + ["0"] * 11,
        )
    )
    assert obl.poz["P_98"] == Decimal("1000.00")
    assert obl.poz["P_104"] == Decimal("1000.00")
    assert obl.poz["P_100"] == Decimal("9000.00")
    assert obl.poz["P_114"] == Decimal("1000.00")
    assert obl.poz["P_125"] == Decimal("249.18")
    assert obl.poz["P_137"] == Decimal("8750.82")
    assert obl.poz["P_202"] == Decimal("8751")
    assert obl.poz["P_232"] == Decimal("1050")
    pozycje = _xml_pozycje(pit28_xml.buduj_xml(obl, _podatnik(), rok=2026, katalog_xsd=XSD_DIR))
    assert pozycje["P_98"] == "1000.00"
    assert pozycje["P_114"] == "1000.00"


def test_skladki_spoleczne_rozkladaja_sie_na_stawki_proporcjonalnie():
    # Art. 11 ust. 3: 1 500 zł na przychody 10 000 zł (12 %) i 5 000 zł (17 %) to 1 000 zł i 500 zł.
    obl = pit28_xml.wylicz(
        _dane(
            przychody={Decimal("12"): Decimal("10000"), Decimal("17"): Decimal("5000")},
            skladki="1500",
        )
    )
    assert obl.poz["P_114"] == Decimal("1000.00")
    assert obl.poz["P_119"] == Decimal("500.00")
    assert obl.poz["P_100"] == Decimal("13500.00")


def test_odliczenie_wieksze_od_przychodu_obcina_sie_do_przychodu():
    # Ręcznie: przychód 1 000 zł, składki społeczne 800 zł, połowa składki zdrowotnej 500 zł. Składki
    # mieszczą się, zdrowotna dostaje tylko resztę 200 zł. Nadwyżka 300 zł przepada, zeznanie nie odmawia.
    obl = pit28_xml.wylicz(
        _dane(przychody={Decimal("12"): Decimal("1000")}, odliczenie="500", skladki="800")
    )
    assert obl.poz["P_105"] == Decimal("200.00")
    assert obl.poz["P_100"] == Decimal("200.00")
    assert obl.poz["P_232"] == Decimal("0")
    assert _xml_pozycje(pit28_xml.buduj_xml(obl, _podatnik(), rok=2026, katalog_xsd=XSD_DIR))["P_105"] == "200.00"
