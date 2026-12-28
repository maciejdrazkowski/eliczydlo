"""XML zeznania CIT-8(35) i załącznika CIT-8/O: walidacja XSD, kolejność, odmowy.

Liczby w danych testowych są podane ręcznie (kwota w złotych, rachunek w komentarzu),
nie wyliczone funkcją, którą testujemy."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from lxml import etree

import eliczydlo
from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import cit8_xml, cit8o_xml
from eliczydlo.podatki.wzory_cit8 import wzor_dla_roku

KATALOG_XSD = Path(eliczydlo.__file__).resolve().parent / "core" / "schematy_xsd"
_SIEDZIBA = {
    "wojewodztwo": "mazowieckie",
    "powiat": "warszawski",
    "gmina": "Warszawa",
    "miejscowosc": "Warszawa",
    "kod_pocztowy": "00-001",
    "nr_domu": "1",
    "ulica": "Przykładowa",
    "nr_lokalu": None,
}
_PODMIOT = cit8_xml.PodmiotCit8(
    nip="1122003017", pelna_nazwa="Testowa sp. z o.o.", siedziba=_SIEDZIBA, kod_urzedu="1471"
)


def _pozycje_bez_straty() -> dict[str, cit8_xml.Wartosc]:
    """Zysk 40 000 zł, bez strat. Podatek 19%: 40 000 × 0,19 = 7 600 zł. Zaliczki zapłacone 0."""
    return {
        "P_26": "3",
        "P_33": "2",
        "P_315": "2",
        "P_316": "2",
        "P_317": "2",
        "P_318": "2",
        "P_320": "2",
        "P_321": "2",
        "P_53": D(100000),
        "P_60": D(0),
        "P_61": D(100000),
        "P_63": D(60000),
        "P_76": D(0),
        "P_77": D(60000),
        "P_78": D(0),
        "P_79": D(40000),
        "P_85": D(40000),
        "P_95": D(40000),
        "P_112": D(0),
        "P_113": D(0),
        "P_114": D(40000),
        "P_119": D(0),
        "P_120": D(40000),
        "P_131": D(40000),
        "P_137": D(0),
        "P_138": D(40000),
        "P_139": D(40000),
        "P_142_1": "1",
        "P_143": D("7600.00"),
        "P_146": D("7600.00"),
        "P_148": D(7600),
        "P_250": D(0),
        "P_259": D(7600),
    }


def _xml(pozycje: dict[str, cit8_xml.Wartosc], rzedy: tuple[cit8o_xml.RzadStraty, ...] | None = None) -> bytes:
    dane = cit8_xml.DaneCit8(
        wzor=wzor_dla_roku(2026),
        podmiot=_PODMIOT,
        okres_od=date(2026, 1, 1),
        okres_do=date(2026, 12, 31),
        cel_zlozenia="1",
        pozycje=pozycje,
        cit8o=rzedy,
    )
    return cit8_xml.buduj_xml(dane, katalog_xsd=KATALOG_XSD)


def _wartosc(xml: bytes, nazwa: str) -> str:
    root = etree.fromstring(xml)
    ns = {"d": wzor_dla_roku(2026).przestrzen_nazw}
    return root.xpath(f"//d:PozycjeSzczegolowe/d:{nazwa}", namespaces=ns)[0].text


def _pole_zalacznika(zalacznik, nazwa: str) -> str | None:
    """Pole sekcji B.2.3 załącznika CIT-8/O: własna przestrzeń nazw, nie ta z formularza głównego.
    `None`, gdy pola nie ma w zeznaniu."""
    ns = {"c": wzor_dla_roku(2026).przestrzen_nazw_cit8o}
    wynik = zalacznik.xpath(f"//c:PozycjeSzczegolowe/c:{nazwa}", namespaces=ns)
    return wynik[0].text if wynik else None


def test_zeznanie_bez_straty_przechodzi_xsd_i_niesie_liczby_z_pozycji():
    xml = _xml(_pozycje_bez_straty())
    assert _wartosc(xml, "P_79") == "40000.00"
    assert _wartosc(xml, "P_142_1") == "1"
    assert _wartosc(xml, "P_259") == "7600"
    assert b"Zalacznik_CIT-8_O" not in xml


def test_strata_z_lat_ubieglych_dodaje_zalacznik_cit8o_i_odlicza_w_poz_109():
    # Strata 100 000 zł z 2024 r., odliczona w 2026 r. w kwocie 30 000 zł (30% < 50%, art. 7 ust. 5 pkt 1).
    # Dochód 40 000 − 30 000 = podstawa 10 000 zł, podatek 10 000 × 0,19 = 1 900 zł.
    pozycje = _pozycje_bez_straty()
    pozycje.update(
        {
            "P_40": "1",
            "P_109": D(30000),
            "P_113": D(30000),
            "P_114": D(10000),
            "P_120": D(10000),
            "P_131": D(10000),
            "P_138": D(10000),
            "P_139": D(10000),
            "P_143": D("1900.00"),
            "P_146": D("1900.00"),
            "P_148": D(1900),
            "P_259": D(1900),
        }
    )
    rzedy = (cit8o_xml.RzadStraty(2024, D(100000), D(0), D(30000)),)
    xml = _xml(pozycje, rzedy)
    assert b"Zalacznik_CIT-8_O" in xml
    assert _wartosc(xml, "P_109") == "30000.00"
    assert _wartosc(xml, "P_259") == "1900"
    # Liczby załącznika: rok 2024, poniesiona 100 000, bez odliczeń wcześniej (poz. 122 pominięta), do odliczenia 30 000.
    zalacznik = etree.fromstring(xml).xpath("//*[local-name()='Zalacznik_CIT-8_O']")[0]
    assert _pole_zalacznika(zalacznik, "P_120") == "2024"
    assert _pole_zalacznika(zalacznik, "P_121") == "100000.00"
    assert _pole_zalacznika(zalacznik, "P_122") is None
    assert _pole_zalacznika(zalacznik, "P_123") == "30000.00"
    assert _pole_zalacznika(zalacznik, "P_140") == "30000.00"
    assert _pole_zalacznika(zalacznik, "P_159") == "30000.00"


def test_zalacznik_cit8o_dwa_rzedy_z_odliczeniem_wczesniejszym():
    # Strata A: 2024, poniesiona 100 000 zł, odliczona w latach ubiegłych 20 000 zł, teraz 30 000 zł (poz. 120-123).
    # Strata B: 2023, poniesiona 40 000 zł, bez wcześniejszych odliczeń, teraz 10 000 zł (poz. 124-127; poz. 126 pominięta).
    # Suma do odliczenia 30 000 + 10 000 = 40 000 zł: poz. 140 i 159.
    wzor = wzor_dla_roku(2026)
    rzedy = (
        cit8o_xml.RzadStraty(2024, D(100000), D(20000), D(30000)),
        cit8o_xml.RzadStraty(2023, D(40000), D(0), D(10000)),
    )
    zalacznik = cit8o_xml.buduj_zalacznik(wzor, okres_od=date(2026, 1, 1), okres_do=date(2026, 12, 31), rzedy=rzedy)
    assert _pole_zalacznika(zalacznik, "P_120") == "2024"
    assert _pole_zalacznika(zalacznik, "P_121") == "100000.00"
    assert _pole_zalacznika(zalacznik, "P_122") == "20000.00"
    assert _pole_zalacznika(zalacznik, "P_123") == "30000.00"
    assert _pole_zalacznika(zalacznik, "P_124") == "2023"
    assert _pole_zalacznika(zalacznik, "P_125") == "40000.00"
    assert _pole_zalacznika(zalacznik, "P_126") is None
    assert _pole_zalacznika(zalacznik, "P_127") == "10000.00"
    assert _pole_zalacznika(zalacznik, "P_140") == "40000.00"
    assert _pole_zalacznika(zalacznik, "P_159") == "40000.00"


def test_kolejnosc_pozycji_jest_kolejnoscia_schematu():
    kolejnosc = [nazwa for nazwa, _ in cit8_xml.kolejnosc_pozycji(KATALOG_XSD / wzor_dla_roku(2026).plik_xsd)]
    assert kolejnosc.index("P_26") < kolejnosc.index("P_33") < kolejnosc.index("P_138")
    assert kolejnosc.index("P_148") < kolejnosc.index("P_259")
    assert len(kolejnosc) == len(set(kolejnosc))


def test_brak_pozycji_wymaganej_przez_schemat_odrzuca_plik():
    pozycje = _pozycje_bez_straty()
    del pozycje["P_148"]
    with pytest.raises(PodatkiError) as blad:
        _xml(pozycje)
    assert blad.value.kod == "podatki.zeznanie_niezgodne_z_schematem"


def test_kwota_w_pelnych_zlotych_nie_przyjmuje_groszy():
    pozycje = _pozycje_bez_straty()
    pozycje["P_259"] = D("7600.50")
    with pytest.raises(PodatkiError) as blad:
        _xml(pozycje)
    assert blad.value.kod == "podatki.cit8_pelne_zlote"


def test_pozycja_spoza_schematu_odrzucona_przed_xml():
    pozycje = _pozycje_bez_straty()
    pozycje["P_999"] = D(1)
    with pytest.raises(PodatkiError) as blad:
        _xml(pozycje)
    assert blad.value.kod == "podatki.cit8_pozycja_spoza_schematu"


def test_zalacznik_cit8o_bez_rzedow_odmowa():
    with pytest.raises(PodatkiError) as blad:
        cit8o_xml.buduj_zalacznik(
            wzor_dla_roku(2026), okres_od=date(2026, 1, 1), okres_do=date(2026, 12, 31), rzedy=()
        )
    assert blad.value.kod == "podatki.cit8o_liczba_rzedow"


def test_zalacznik_cit8o_z_dwiema_stratami_niesie_rzedy_i_sumy():
    # Strata 2024: poniesiona 100 000 zł, wcześniej odliczona 0, w 2026 odliczenie 30 000 zł (poz. 120–123).
    # Strata 2025: poniesiona 50 000 zł, wcześniej odliczona 10 000 zł, w 2026 odliczenie 20 000 zł (poz. 124–127).
    # Suma do odliczenia ręcznie: 30 000 + 20 000 = 50 000 zł (poz. 140 i 159). Poz. 122 jest pusta, bo wcześniejsze
    # odliczenie zero to pominięcie pozycji.
    zalacznik = cit8o_xml.buduj_zalacznik(
        wzor_dla_roku(2026),
        okres_od=date(2026, 1, 1),
        okres_do=date(2026, 12, 31),
        rzedy=(
            cit8o_xml.RzadStraty(2024, D(100000), D(0), D(30000)),
            cit8o_xml.RzadStraty(2025, D(50000), D(10000), D(20000)),
        ),
    )
    ns = {"d": wzor_dla_roku(2026).przestrzen_nazw_cit8o}

    def wartosc(nazwa: str) -> str | None:
        wynik = zalacznik.xpath(f"d:PozycjeSzczegolowe/d:{nazwa}", namespaces=ns)
        return wynik[0].text if wynik else None

    assert wartosc("P_120") == "2024"
    assert wartosc("P_121") == "100000.00"
    assert wartosc("P_122") is None
    assert wartosc("P_123") == "30000.00"
    assert wartosc("P_124") == "2025"
    assert wartosc("P_125") == "50000.00"
    assert wartosc("P_126") == "10000.00"
    assert wartosc("P_127") == "20000.00"
    assert wartosc("P_140") == "50000.00"
    assert wartosc("P_159") == "50000.00"
