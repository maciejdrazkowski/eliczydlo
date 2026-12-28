"""Plik KEDU 5.7 płatnika z osobami zgłoszonymi (E3b): ZUSDRA + ZUSRCA z
zatwierdzonych list płac.

Liczby oczekiwane policzone ręcznie, nie odczytane z programu:

* pracownik 6000 zł (umowa o pracę, kod 01 10 00), E2a (test_place_lista.py):
  ub E 585,60, ub R 90,00, ub chorobowe 147,00; płatnik E 585,60, R 390,00,
  W 100,20; FP+FS 147,00, FGŚP 6,00; zdrowotna 465,97 = (6000 − 822,60) × 9%;
* zleceniobiorca 3000 zł (kod 04 11 00, bez chorobowego): płatnik E 292,80,
  R 195,00, W 50,10, FGŚP 3,00 (E2a); FP+FS 0,00 (podstawa poniżej 4806 zł,
  E2a); ub E 292,80 (9,76%), ub R 45,00 (1,5%, tak jak we wzorcowym
  DRA_RCA.xml ZUS); zdrowotna = (3000 − 292,80 − 45,00) × 9% = 239,598 → 239,60;
* członek zarządu 2000 zł (powołanie, kod 22 50 00, tylko zdrowotne, E2a):
  zdrowotna 2000 × 9% = 180,00.

Sumy DRA: IV.37 = (585,60 + 292,80) + (585,60 + 292,80) + (90 + 45) + (390 + 195)
+ 147,00 + (100,20 + 50,10) = 2774,10; VI.07 = 465,97 + 239,60 + 180,00 = 885,57;
VII.03 = 147,00 + 6,00 + 3,00 = 156,00; IX.02 = 2774,10 + 885,57 + 156,00 = 3815,67.

JDG z pracownikiem (E3d): właściciel 05 10 na pełnym ZUS, podstawa 5652,00 (ta sama
kartoteka co `test_zus_kedu.py::test_d2`, ur. 1975-03-15, więc FP płaci), ręcznie:
E 19,52% × 5652 = 1103,27; R 8% = 452,16; W 1,67% = 94,39 (94,3884); chorobowa
2,45% = 138,47 (138,474); FP+FS 2,45% = 138,47. Składki społeczne 1788,29. Dochód
miesiąca poprzedzającego (bez wpisów KPiR) 0 − 1788,29 jest poniżej minimum, więc
podstawa zdrowotna 4806,00 i składka 9% = 432,54. Pracownica Anna (E2a, 6000 zł)
jak wyżej: IV.37 1898,40, VI.07 465,97, VII.03 147,00 + 6,00. Razem: IV.37 3686,69,
VI.07 898,51, VII.03 291,47, IX.02 4876,67 = 2359,30 (właściciel) + 2517,37 (Anna).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import sqlite3
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
from lxml import etree

import eliczydlo
from eliczydlo.__main__ import main
from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.ksiegi import osoba as ksiegi_osoba
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import zasilek_zus as place_zasilek_zus
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul, skladka_roczna, skladki_spoleczne, wplaty
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import place as uslugi_place
from tests.test_place_lista import wpis_choroby_na_liscie
from tests.test_uslugi_ryczalt import _dodaj
from tests.test_zus_kedu import _baza, _sciezka, _wpis_kpir
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import wynagrodzenie_platnika as uslugi_wynagrodzenie
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zus import kedu_platnika
from eliczydlo.zus.kedu import PRZESTRZEN_NAZW, DaneDraCz2
from tests.conftest import NIP_TESTOWY, czas_pracy_tak, kontekst_testowy, oznacz_podmiot, zasiej_ksiege_2025_z_nadplata

PESEL_PRACOWNIK = "90010100009"  # 1990-01-01, jak w test_place_lista.py
PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20, jak w test_place_lista.py
PESEL_ZARZAD = "76010100003"  # 1976-01-01, suma kontrolna sprawdzona ręcznie
PESEL_WLASCICIEL = "75031500005"  # 1975-03-15, jak w test_zus_kedu.py (d2)
DATA_URODZENIA_WLASCICIELA = date(1975, 3, 15)
NAZWA = "PRZYKLAD SP Z O O"
DZIS = date(2026, 12, 10)
NS = {"k": PRZESTRZEN_NAZW}
KATALOG_XSD = Path(eliczydlo.__file__).parent / "core" / "schematy_xsd"


def _godziny_zlecenia(conn, umowa_id: int, brutto_tekst: str) -> str | None:
    """Godziny pozycji zlecenia w teście: brutto // 40, czyli stawka 40 zł za godzinę (powyżej
    minimum 31,40 zł z 2026 r. i 32,30 zł z 2027 r.). Dla umowy innej niż zlecenie None."""
    rodzaj = conn.execute("SELECT rodzaj FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0]
    if rodzaj != "umowa_zlecenia":
        return None
    return str(int(Decimal(brutto_tekst.replace(",", ".")) // 40))


def _cfg(
    tmp_path,
    *,
    forma: str = "sp_zoo",
    nazwa: str | None = NAZWA,
    pobiera: bool | None = True,
    rozpoczecie: date = date(2026, 1, 1),
) -> Konfiguracja:
    zus = {} if nazwa is None else {"nazwa_skrocona_platnika": nazwa}
    if pobiera is not None:
        zus["platnik_pobiera_wynagrodzenie"] = pobiera
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": forma},
            "dzialalnosc": {"data_rozpoczecia": rozpoczecie},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "zus": zus,
            # Płatnik JDG to osoba fizyczna: DRA bierze II.p7–p9 z tej sekcji.
            **(
                {"podatnik": {"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": DATA_URODZENIA_WLASCICIELA}}
                if forma == "jdg"
                else {}
            ),
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _stopa(cfg, conn: sqlite3.Connection, kontekst, stopa_tekst: str = "1,67") -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst=stopa_tekst,
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


def _umowa(cfg, conn, kontekst, **kw) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        **{
            "imie": "Anna",
            "nazwisko": "Testowa",
            "pesel": PESEL_PRACOWNIK,
            "rodzaj": "umowa_o_prace",
            "obowiazuje_od_tekst": "2026-01-01",
            "obowiazuje_do_tekst": None,
            "wynagradzany": True,
            "kod_tytulu": "011000",
            "kup": "podstawowe",
            "pit2": False,
            "ppk": "nie_uczestniczy",
            "dobrowolne_chorobowe": False,
            "wymiar_etatu": "1/1" if kw.get("rodzaj", "umowa_o_prace") == "umowa_o_prace" else None,
            **kw,
        },
    )


def _lista(cfg, conn, kontekst) -> int:
    """Lista za listopad 2026 (miesiąc należności), wypłata 10.12.2026."""
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )


def _lista_z_pozycjami(cfg, conn, kontekst, *, miesiac: str, wyplata: str, numer: str, pozycje) -> None:
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst=miesiac, data_wyplaty_tekst=wyplata, numer_tekst=numer,
    )
    for umowa_id, brutto in pozycje:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst=brutto, godziny_tekst=_godziny_zlecenia(conn, umowa_id, brutto),
        )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def _trzy_osoby_zatwierdzone(cfg, conn, kontekst) -> None:
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycje = (
        (_umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa"), "6000.00"),
        (
            _umowa(
                cfg, conn, kontekst, imie="Jan", nazwisko="Zlecenie",
                pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                kod_tytulu="041100", kup="procent20", naleznosc_umowy_tekst="3000,00",
            ),
            "3000.00",
        ),
        (
            _umowa(
                cfg, conn, kontekst, imie="Piotr", nazwisko="Zarzad",
                pesel=PESEL_ZARZAD, rodzaj="powolanie", zarzad_inny_platnik=False, kod_tytulu="225000",
                naleznosc_nieokreslona=True,
            ),
            "2000.00",
        ),
    )
    for umowa_id, brutto in pozycje:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst=brutto,
            godziny_tekst=_godziny_zlecenia(conn, umowa_id, brutto),
        )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def _okresy_rsa(xml) -> list[tuple[str, str, str, str]]:
    """Wiersze ZUSRSA pliku: PESEL, kod świadczenia, od, do."""
    return [
        (_pole(b, "k:A/k:p4"), _pole(b, "k:B/k:p2"), _pole(b, "k:B/k:p3"), _pole(b, "k:B/k:p4"))
        for b in xml.xpath("/k:KEDU/k:ZUSRSA/k:III", namespaces=NS)
    ]


def _pole(wezel, sciezka: str) -> str:
    znalezione = wezel.xpath(sciezka, namespaces=NS)
    assert len(znalezione) == 1, sciezka
    return znalezione[0].text


def test_trzy_osoby_sumy_dra_i_rca_jak_policzone_recznie(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.liczba_osob == 3
    assert wynik.skladki_spoleczne == Decimal("2774.10")  # IV.37
    assert wynik.zdrowotna == Decimal("885.57")  # VI.07
    assert wynik.fp_fs_fgsp == Decimal("156.00")  # VII.03
    assert wynik.do_zaplaty == Decimal("3815.67")  # IX.02

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "2774.10"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p7") == "885.57"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VII/k:p3") == "156.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "3815.67"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:I/k:p1") == "3"  # sp. z o.o.: do 15. dnia, art. 47 ust. 1 pkt 3
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:III/k:p1") == "3"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:III/k:p3") == "1.67"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:II/k:p6") == NAZWA

    # Jeden blok ZUSRCA III na osobę; składki z bloków dają sumy z DRA
    # (III.B p29 = IV.37, III.C p4 = VI.02) — ta sama kontrola, którą robi generator.
    bloki = xml.xpath("/k:KEDU/k:ZUSRCA/k:III", namespaces=NS)
    assert len(bloki) == 3
    kody = sorted(
        "".join(b.xpath(f"string(k:B/k:p1/k:{pole})", namespaces=NS) for pole in ("p1", "p2", "p3"))
        for b in bloki
    )
    assert kody == ["011000", "041100", "225000"]
    assert sum((Decimal(_pole(b, "k:B/k:p29")) for b in bloki), Decimal("0")) == Decimal("2774.10")
    assert sum((Decimal(_pole(b, "k:C/k:p4")) for b in bloki), Decimal("0")) == Decimal("885.57")
    # Wymiar czasu pracy 1/1 tylko przy umowie o pracę (kod 01 10 00).
    assert sum(1 for b in bloki if b.xpath("k:B/k:p3", namespaces=NS)) == 1

    # Każdy blok RCA pole po polu, z kwotami liczonymi ręcznie. Stawki: E 9,76 % (ubezpieczony i płatnik),
    # R 1,5 % ubezpieczony i 6,5 % płatnik, chorobowe 2,45 %, wypadkowe 1,67 %, zdrowotna 9 %.
    pracownik = _blok_rca(xml, PESEL_PRACOWNIK)
    assert _pole(pracownik, "k:B/k:p1/k:p1") == "0110"
    assert _pole(pracownik, "k:B/k:p3/k:p1") == "001"  # wymiar 1/1
    assert _pole(pracownik, "k:B/k:p3/k:p2") == "001"
    assert _pole(pracownik, "k:B/k:p4") == "6000.00"  # podstawa E i R: brutto
    assert _pole(pracownik, "k:B/k:p5") == "6000.00"  # podstawa chorobowego: brutto
    assert _pole(pracownik, "k:B/k:p6") == "6000.00"  # podstawa wypadkowego: brutto
    assert _pole(pracownik, "k:B/k:p7") == "585.60"  # 6000 x 9,76 %
    assert _pole(pracownik, "k:B/k:p8") == "90.00"  # 6000 x 1,5 %
    assert _pole(pracownik, "k:B/k:p9") == "147.00"  # 6000 x 2,45 %
    assert pracownik.xpath("k:B/k:p10", namespaces=NS) == []  # wypadkową finansuje płatnik
    assert _pole(pracownik, "k:B/k:p11") == "585.60"  # płatnik: 6000 x 9,76 %
    assert _pole(pracownik, "k:B/k:p12") == "390.00"  # płatnik: 6000 x 6,5 %
    assert _pole(pracownik, "k:B/k:p14") == "100.20"  # płatnik: 6000 x 1,67 %
    assert _pole(pracownik, "k:B/k:p29") == "1898.40"  # 585,60 + 90,00 + 147,00 + 585,60 + 390,00 + 100,20
    assert _pole(pracownik, "k:C/k:p1") == "5177.40"  # 6000 - 585,60 - 90,00 - 147,00
    assert _pole(pracownik, "k:C/k:p4") == "465.97"  # 5177,40 x 9 %

    zleceniobiorca = _blok_rca(xml, PESEL_ZLECENIUSZ)
    assert _pole(zleceniobiorca, "k:B/k:p1/k:p1") == "0411"
    assert zleceniobiorca.xpath("k:B/k:p3", namespaces=NS) == []  # zlecenie bez wymiaru etatu
    assert zleceniobiorca.xpath("k:B/k:p5", namespaces=NS) == []  # bez chorobowego
    assert _pole(zleceniobiorca, "k:B/k:p4") == "3000.00"
    assert _pole(zleceniobiorca, "k:B/k:p6") == "3000.00"
    assert _pole(zleceniobiorca, "k:B/k:p7") == "292.80"  # 3000 x 9,76 %
    assert _pole(zleceniobiorca, "k:B/k:p8") == "45.00"  # 3000 x 1,5 %
    assert zleceniobiorca.xpath("k:B/k:p9", namespaces=NS) == []
    assert zleceniobiorca.xpath("k:B/k:p10", namespaces=NS) == []
    assert _pole(zleceniobiorca, "k:B/k:p11") == "292.80"  # płatnik: 3000 x 9,76 %
    assert _pole(zleceniobiorca, "k:B/k:p12") == "195.00"  # płatnik: 3000 x 6,5 %
    assert _pole(zleceniobiorca, "k:B/k:p14") == "50.10"  # płatnik: 3000 x 1,67 %
    assert _pole(zleceniobiorca, "k:B/k:p29") == "875.70"
    assert _pole(zleceniobiorca, "k:C/k:p1") == "2662.20"  # 3000 - 292,80 - 45,00
    assert _pole(zleceniobiorca, "k:C/k:p4") == "239.60"  # 2662,20 x 9 % = 239,598

    # Powołanie z wynagrodzeniem podlega tylko zdrowotnemu: w bloku są kod, p29 i sekcja C.
    zarzad = _blok_rca(xml, PESEL_ZARZAD)
    assert _pole(zarzad, "k:B/k:p1/k:p1") == "2250"
    assert zarzad.xpath("k:B/*[not(self::k:p1 or self::k:p29)]", namespaces=NS) == []
    assert _pole(zarzad, "k:B/k:p29") == "0.00"
    assert _pole(zarzad, "k:C/k:p1") == "2000.00"  # nic nie potrącone, bo brak składek społecznych
    assert _pole(zarzad, "k:C/k:p4") == "180.00"  # 2000 x 9 %

    # Plik na dysku to dokładnie te bajty, a skrót idzie z nich.
    assert wynik.sciezka.name == "2026-12-dra-platnika-kedu.xml"
    assert wynik.sciezka.read_bytes() == wynik.xml
    assert wynik.sha256 == hashlib.sha256(wynik.xml).hexdigest()

    # Wydruk kontrolny: bez PESEL-u i bez nazwisk, z sumami.
    wydruk = uslugi_zus.opis_wyniku_platnika(wynik)
    assert "Do zapłaty z DRA: 3815.67 zł" in wydruk
    assert PESEL_PRACOWNIK not in wydruk and PESEL_ZLECENIUSZ not in wydruk

    # Te same dane dają te same bajty.
    assert uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS).sha256 == wynik.sha256


def test_brak_zatwierdzonej_listy_za_okres_odmowa_bez_pliku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_listy"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-11").exists()


def test_koniec_jedynej_umowy_po_wyplacie_dra_i_rca_za_grudzien_powstaja(tmp_path, conn, kontekst):
    """Jedyna umowa Anny kończy się 30.11, a lista za listopad wypłacona 10.12 niesie składki z kodem tytułu. Płatnik
    nie ma już żadnej umowy, a DRA i RCA za grudzień (miesiąc wypłaty) powstają z tej listy. Ręcznie: 6000 zł brutto,
    składki ubezpieczonego 822,60 (9,76 % + 1,5 % + 2,45 %), płatnika 1075,80 (9,76 % + 6,5 % + 1,67 %), IV.37 =
    1898,40. Zdrowotna (9 % od 6000 − 822,60) = 465,97. FP+FS 2,45 % i FGŚ 0,1 % = 153,00. IX.02 = 2517,37.
    Za styczeń nikt nie jest do zgłoszenia, więc DRA odmawia z powodem, a pliku nie ma."""
    cfg = _cfg(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst)
    umowa_id = conn.execute("SELECT id FROM umowa_placowa").fetchone()[0]
    uslugi_place.zakoncz_umowe_placowa(cfg, conn, kontekst=kontekst, umowa_id=umowa_id, obowiazuje_do_tekst="2026-11-30")

    assert uslugi_zus.wymog_dra_rca(conn, "2026-12").wymagana is True
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.liczba_osob == 1
    assert wynik.skladki_spoleczne == Decimal("1898.40")
    assert wynik.zdrowotna == Decimal("465.97")
    assert wynik.fp_fs_fgsp == Decimal("153.00")
    assert wynik.do_zaplaty == Decimal("2517.37")
    assert _blok_rca(etree.fromstring(wynik.xml), PESEL_PRACOWNIK) is not None

    assert uslugi_zus.wymog_dra_rca(conn, "2027-01").wymagana is False
    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2027-01", dzis=date(2027, 1, 10))
    assert odmowa.value.kod == "zus.dra_rca_brak_osob"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2027-01").exists()


PESEL_DZIELO = "85010100029"  # 1985-01-01, jak w test_place_dzielo_bez_tytulu.py


def _dzielo_bez_tytulu_na_liscie(
    cfg, conn, kontekst, *, z_pracownica: bool = True, pracownica_na_zasilku: bool = False
) -> None:
    """Zatwierdzona lista za listopad (wypłata 10.12.2026) ma tylko umowę o dzieło bez tytułu. Pracownica
    z umową od 1.12.2026 jest zgłoszona w grudniu, więc DRA za grudzień jest wymagana, a żadna zatwierdzona
    lista nie ma pozycji z tytułem ubezpieczenia. `pracownica_na_zasilku` dodaje jej zasiłek ZUS za cały grudzień,
    a `z_pracownica=False` zostawia płatnika bez nikogo zgłoszonego."""
    _stopa(cfg, conn, kontekst)
    if z_pracownica:
        anna = _umowa(cfg, conn, kontekst, obowiazuje_od_tekst="2026-12-01")
        if pracownica_na_zasilku:
            uslugi_place.dodaj_nieobecnosc_zus_rsa(
                cfg, conn, kontekst=kontekst,
                **_zasilek(
                    anna, miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-01", okres_do_tekst="2026-12-31"
                ),
            )
    dzielo = _umowa(
        cfg, conn, kontekst, imie="Ewa", nazwisko="Dzielo", pesel=PESEL_DZIELO,
        rodzaj="umowa_o_dzielo", kod_tytulu=None, kup="procent20", dzielo_na_rzecz_pracodawcy=False,
        naleznosc_umowy_tekst="5000,00",
    )
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=dzielo, brutto_tekst="5000.00",
        godziny_tekst=None,
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def test_dzielo_na_liscie_a_pracownica_od_grudnia_daje_dra_z_jej_zerowym_blokiem(tmp_path, conn, kontekst):
    # Anna podlega ubezpieczeniom od 1.12.2026, a jej pierwsza płaca wypada w styczniu, więc za grudzień należy się
    # za nią zerowy raport RCA (poradnik ZUS RCA, przykład 3: zatrudniony 27 lipca, płaca z sierpniem, zerowy raport
    # za lipiec). Lista z samym dziełem tego nie zmienia: dzieło nie ma tytułu i nie wchodzi do RCA. Składek nie ma
    # od czego policzyć, więc wszystkie sumy to 0,00.
    cfg = _cfg(tmp_path)
    _dzielo_bez_tytulu_na_liscie(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.sciezka.exists()
    assert wynik.liczba_osob == 1
    assert wynik.osob_bez_wyplaty == 1
    assert wynik.skladki_spoleczne == Decimal("0")
    assert wynik.zdrowotna == Decimal("0")
    assert wynik.fp_fs_fgsp == Decimal("0")
    assert wynik.do_zaplaty == Decimal("0")
    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:III/k:p1") == "1"
    anna = _blok_rca(xml, PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p29") == "0.00"
    assert anna.xpath("k:C", namespaces=NS) == []
    assert PESEL_DZIELO.encode() not in wynik.xml


def test_dzielo_na_liscie_bez_nikogo_zgloszonego_odmawia_brakiem_osob(tmp_path, conn, kontekst):
    # Spółka ma tylko umowę o dzieło bez tytułu: w grudniu nie ma kogo zgłosić, więc DRA nie jest wymagana.
    cfg = _cfg(tmp_path)
    _dzielo_bez_tytulu_na_liscie(cfg, conn, kontekst, z_pracownica=False)

    assert uslugi_zus.wymog_dra_rca(conn, "2026-12").wymagana is False
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_osob"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_dzielo_na_liscie_a_jedyna_osoba_caly_grudzien_na_zasilku_daje_dra_z_samym_rsa(tmp_path, conn, kontekst):
    # Anna jest cały grudzień na zasiłku ZUS, więc zerowego bloku nie ma, a jej przerwę niesie RSA tej samej DRA.
    # Lista z samym dziełem niczego nie wnosi: nikogo w RCA, sumy 0,00.
    cfg = _cfg(tmp_path)
    _dzielo_bez_tytulu_na_liscie(cfg, conn, kontekst, pracownica_na_zasilku=True)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.liczba_osob == 0
    assert wynik.do_zaplaty == Decimal("0")
    xml = etree.fromstring(wynik.xml)
    assert xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS) == []
    assert _okresy_rsa(xml) == [(PESEL_PRACOWNIK, "313", "2026-12-01", "2026-12-31")]


def test_cli_potwierdzenie_braku_wyplat_odmawia_dla_spolki(tmp_path, capsys):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY),
        nip=NIP_TESTOWY,
        nazwa="Testowa spółka potwierdzeń",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )

    kod = main(["--config", str(wynik.plik_config), "zus", "potwierdz-brak-wyplat", "--okres", "2026-12"])

    assert kod == 1
    assert "Spółka nie ma w 2026-12 osoby z umową z obowiązkiem" in capsys.readouterr().err
    conn = db.polacz(wynik.sciezka_bazy)
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE encja = 'zus_brak_wyplat'").fetchone()[0] == 0
    conn.close()


def test_lista_robocza_za_okres_odmowa(tmp_path, conn, kontekst):
    # Robocza lista wypadłaby z sum DRA: odmowa, nie cicha niepełna deklaracja.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id,
        umowa_id=_umowa(cfg, conn, kontekst), brutto_tekst="6000.00",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_lista_robocza"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_bez_nazwy_skroconej_odmowa_bez_pliku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, nazwa=None)
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst)

    with pytest.raises(KonfiguracjaError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "konfiguracja.zus_nazwa_skrocona_brak"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_nazwa_skrocona_ponad_31_znakow_odmowa(tmp_path):
    cfg = _cfg(tmp_path, nazwa="A" * 32)
    with pytest.raises(KonfiguracjaError) as blad:
        _ = cfg.zus_nazwa_skrocona_platnika
    assert blad.value.kod == "konfiguracja.zus_nazwa_skrocona_dlugosc"


@pytest.mark.parametrize(
    "umowa_od, zasilek_od, zasilek_do, umowa_do, odmowa, zerowy_blok",
    [
        # Zasiłek przez cały listopad, umowa trwa: Jan nie ma pozycji na liście, listopad niesie RSA za listopad, a grudzień,
        # w którym podlega ubezpieczeniom bez wypłaty, zerowy blok RCA.
        ("2026-01-01", "2026-11-01", "2026-11-30", None, False, True),
        # Zasiłek do 15.11, a 16.–30.11 bez pozycji i bez zasiłku: luka, DRA odmawia.
        ("2026-01-01", "2026-11-01", "2026-11-15", None, True, False),
        # Umowa kończy się 20.11; zasiłek do 20.11 pokrywa cały jej czas w listopadzie. W grudniu umowy nie ma,
        # więc Jana w DRA za grudzień nie ma wcale.
        ("2026-01-01", "2026-11-01", "2026-11-20", "2026-11-20", False, False),
        # Umowa do 20.11, zasiłek do 19.11: 20.11 to luka mimo końca umowy.
        ("2026-01-01", "2026-11-01", "2026-11-19", "2026-11-20", True, False),
        # Umowa od 16.11 (zatrudnienie w połowie miesiąca): zasiłek od 16.11 do 30.11 pokrywa cały jej czas.
        ("2026-11-16", "2026-11-16", "2026-11-30", None, False, True),
        # Ta sama umowa od 16.11, zasiłek tylko do 29.11: 30.11 to luka.
        ("2026-11-16", "2026-11-16", "2026-11-29", None, True, False),
    ],
)
def test_pracownik_caly_listopad_na_zasilku_ma_w_dra_za_grudzien_tylko_zerowy_blok(
    tmp_path, conn, kontekst, umowa_od, zasilek_od, zasilek_do, umowa_do, odmowa, zerowy_blok
):
    # Stawki i sumy jak w `test_powolanie_bez_wynagrodzenia_przepuszczone_bez_pozycji`: Anna
    # (6000 zł, E2a) sama na liście, więc IV.37 = 1898,40, VI.07 = 465,97, VII.03 = 147 + 6,
    # IX.02 = 2517,37. Jan (umowa o pracę, kod 01 10 00, zasiłek ZUS 313 od 1.11.2026) nie
    # wchodzi do tych sum, bo nie ma wynagrodzenia z listy. Art. 61 ust. 2: na 30.11.2025 nikogo nie
    # było, a w pierwszym miesiącu zgłoszenia (2026-01) są co najwyżej dwie osoby, więc ≤ 20 i ZUS wypłaca.
    # Zasiłek z ZUS idzie do RSA za miesiąc choroby, więc DRA za grudzień listopadowej przerwy nie niesie. Gdy umowa trwa
    # w grudniu bez wypłaty, płatnik składa zerowy RCA. Składek z niego nie ma, więc sumy są w obu przypadkach te same.
    cfg = _cfg(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst)
    pesel_jana = _pesel_nr(1)
    jan = _osoba(
        cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy",
        obowiazuje_od_tekst=umowa_od, obowiazuje_do_tekst=umowa_do,
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(jan, okres_od_tekst=zasilek_od, okres_do_tekst=zasilek_do)
    )

    if odmowa:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
        assert blad.value.kod == "zus.dra_rca_brak_pozycji_umowy"
        assert "Jan Zasilkowy" in str(blad.value)
        assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()
        return

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert wynik.sciezka.exists()  # przeszedł schemat KEDU, inaczej `buduj_xml` odmówiłby
    assert wynik.liczba_osob == (2 if zerowy_blok else 1)
    assert wynik.osob_bez_wyplaty == (1 if zerowy_blok else 0)
    assert wynik.skladki_spoleczne == Decimal("1898.40")
    assert wynik.zdrowotna == Decimal("465.97")
    assert wynik.fp_fs_fgsp == Decimal("153.00")
    assert wynik.do_zaplaty == Decimal("2517.37")

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "1898.40"
    assert len(xml.xpath("/k:KEDU/k:ZUSRCA/k:III", namespaces=NS)) == (2 if zerowy_blok else 1)
    if zerowy_blok:
        jan_rca = _blok_rca(xml, pesel_jana)
        assert _pole(jan_rca, "k:B/k:p29") == "0.00"
        assert jan_rca.xpath("k:C", namespaces=NS) == []
    assert _okresy_rsa(xml) == []


@pytest.mark.parametrize(
    "zasilek_do, osob",
    [
        ("2026-12-31", 1),  # cały grudzień na zasiłku: bez zerowego bloku, w DRA jest sama Anna
        ("2026-12-15", 2),  # od 16.12 Jan podlega ubezpieczeniom bez zasiłku i bez wypłaty: zerowy blok
    ],
)
def test_zasilek_za_miesiac_dra_zdejmuje_zerowy_blok_tylko_gdy_pokrywa_caly_miesiac(
    tmp_path, conn, kontekst, zasilek_do, osob
):
    cfg = _cfg(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-12-01")
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek(jan, miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-01", okres_do_tekst=zasilek_do),
    )

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.liczba_osob == osob
    assert wynik.osob_bez_wyplaty == osob - 1
    assert wynik.skladki_spoleczne == Decimal("1898.40")  # tylko Anna, 6000 zł
    assert _okresy_rsa(etree.fromstring(wynik.xml)) == [(_pesel_nr(1), "313", "2026-12-01", zasilek_do)]


def test_kolejne_umowy_jednej_osoby_bez_wyplaty_to_jeden_zerowy_blok(tmp_path, conn, kontekst):
    # Jan ma w grudniu trzy umowy o pracę jedna po drugiej, wszystkie z kodem 01 10 00 i bez wypłaty. Pierwsza jest
    # cała na zasiłku, dwie następne nie, a blok jest jeden: na osobę i kod tytułu, nie na umowę.
    cfg = _cfg(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst)
    pierwsza = _osoba(
        cfg, conn, kontekst, 1, imie="Jan", nazwisko="Kolejny",
        obowiazuje_od_tekst="2026-12-01", obowiazuje_do_tekst="2026-12-10",
    )
    for od, do in (("2026-12-11", "2026-12-20"), ("2026-12-21", None)):
        _osoba(
            cfg, conn, kontekst, 1, imie="Jan", nazwisko="Kolejny", obowiazuje_od_tekst=od, obowiazuje_do_tekst=do,
        )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek(pierwsza, miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-01", okres_do_tekst="2026-12-10"),
    )

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.liczba_osob == 2
    xml = etree.fromstring(wynik.xml)
    assert len(xml.xpath("/k:KEDU/k:ZUSRCA/k:III", namespaces=NS)) == 2
    assert _pole(_blok_rca(xml, _pesel_nr(1)), "k:B/k:p29") == "0.00"


@pytest.mark.parametrize(
    "okres, miesiac",
    [("2026-12", "2026-11"), ("2026-01", "2025-12"), ("2026-04", "2026-03")],
)
def test_podpowiedz_miesiaca_naleznosci_to_poprzedni_miesiac_takze_dla_kwietnia(okres, miesiac):
    # Kwiecień jako okres DRA odmawia deklaracja (blok XII), ale podpowiedź dla formularza
    # zasiłku to tylko kalendarz: poprzedni miesiąc, bez odmowy.
    assert uslugi_zus.miesiac_naleznosci_dla_dra(okres) == miesiac


def test_podpowiedz_miesiaca_odrzuca_zly_okres():
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.miesiac_naleznosci_dla_dra("2026-13")
    assert blad.value.kod == "zus.dra_kedu"


def _wlasciciel_jdg(conn: sqlite3.Connection, od: date = date(2026, 1, 1), podstawa: str = "5652.00") -> None:
    """Właściciel 05 10 na pełnym ZUS, podstawa 5652,00, jak d2 w test_zus_kedu.py. `od` to początek okresu,
    domyślnie 1.01.2026; rozliczenie roczne za 2025 wymaga okresu JDG w 2025 roku, więc jego scena podaje 1.01.2025.
    DRA za 2027 rok wymaga `podstawa` co najmniej 6019,80 (60 % z 10 033,00 zł).

    Stawki z tekstu aktu (sprawdzone 09.12.2026 przez prawo-pl-eli):
    - u.s.u.s., t.j. Dz.U. 2026 poz. 1474, art. 22 ust. 1 pkt 1: "19,52 % podstawy wymiaru
      – na ubezpieczenie emerytalne" (pkt 2: "8,00 % ... na ubezpieczenia rentowe",
      pkt 3: "2,45 % ... na ubezpieczenie chorobowe"); pkt 4: "od 0,40 % do 8,12 %" na
      wypadkowe, więc 1,67% to stopa płatnika z zakładu, a nie stawka ustawowa.
    - FP i FS: ustawa budżetowa na 2026, Dz.U. 2026 poz. 62, art. 25 "wynosi 1,0 %"
      (Fundusz Pracy) i art. 26 "1,45 %" (Fundusz Solidarnościowy), razem 2,45%.
      FGŚP: art. 27 "0,10 %" podstawy emerytalnej i rentowej.
    - Podział składki na należną od ubezpieczonego i płatnika (art. 41 ust. 3 pkt 4
      lit. c, Dz.U. 2026 poz. 1474): "kwocie składki w podziale na należną od ubezpieczonego
      i płatnika składek oraz z innych źródeł finansowania".
    - Termin DRA płatnika bez osobowości prawnej (JDG): art. 47 ust. 1 pkt 4 "do 20 dnia
      następnego miesiąca – dla pozostałych płatników składek" (pkt 3: 15. dzień tylko dla
      osób prawnych). Ten termin nie jest asertowany w tym pliku.
    """
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIEL, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        # Od `od` (domyślnie 1.01.2026, jak `data_rozpoczecia` w configu): zaliczka PIT za grudzień liczy składki
        # narastająco od stycznia, a okres od 14.07 zostawiał styczeń bez tytułu (odmowa).
        obowiazuje_od=od,
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana=podstawa,
    )


def _anna_zatwierdzona(cfg, conn, kontekst) -> None:
    """Jedna pracownica, 6000 zł (E2a), lista za listopad, wypłata 10.12.2026."""
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000.00",
        godziny_tekst=_godziny_zlecenia(conn, umowa_id, "6000.00"),
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def _blok_rca(xml, pesel: str):
    """Jedyny blok III ZUSRCA dla osoby o tym PESEL-u."""
    znalezione = xml.xpath(f"/k:KEDU/k:ZUSRCA/k:III[k:A/k:p4='{pesel}']", namespaces=NS)
    assert len(znalezione) == 1, pesel
    return znalezione[0]


def test_jdg_z_pracownikiem_wlasciciel_w_tej_samej_dra(tmp_path, conn, kontekst):
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.liczba_osob == 2
    assert wynik.skladki_spoleczne == Decimal("3686.69")  # IV.37: 1788,29 + 1898,40
    assert wynik.zdrowotna == Decimal("898.51")  # VI.07: 432,54 + 465,97
    assert wynik.fp_fs_fgsp == Decimal("291.47")  # VII.03: FP+FS 138,47 + 147,00, FGŚ 6,00
    assert wynik.ix02 == Decimal("4876.67")  # IX.02
    # To samo, co dwie osobne deklaracje policzone ręcznie: właściciel 2359,30 i Anna 2517,37.
    assert wynik.ix02 == Decimal("2359.30") + Decimal("2517.37")
    # Składka zdrowotna (432,54) i składki społeczne właściciela (1788,29 + FP/FS 138,47 = 1926,76) mają własne pozycje
    # i wpłaty. Z DRA płaci się resztę: 4876,67 − 432,54 − 1926,76 = 2517,37, czyli składki Anny (1898,40 + 465,97 + 153,00).
    assert wynik.zdrowotna_wlasciciela == Decimal("432.54")
    assert wynik.skladki_spoleczne_wlasciciela == Decimal("1926.76")
    assert wynik.do_zaplaty == Decimal("2517.37")

    xml = etree.fromstring(wynik.xml)
    # II płatnika JDG to osoba fizyczna (PESEL, nazwisko, imię, data urodzenia) i nazwa skrócona z configu w p6:
    # poradnik ZUS DRA wpisuje ją także dla JDG.
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:II/k:p3") == PESEL_WLASCICIEL
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:II/k:p6") == NAZWA
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:II/k:p7") == "TESTOWY"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:II/k:p8") == "JAN"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:II/k:p9") == "1975-03-15"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:I/k:p1") == "6"  # JDG: do 20. dnia, art. 47 ust. 1 pkt 4
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:III/k:p1") == "2"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "4876.67"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VII/k:p1") == "285.47"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VII/k:p3") == "291.47"
    # Wypadkowa właściciela (94,39 = 5652 × 1,67 %) finansowana przez niego samego (art. 16 ust. 4
    # pkt 1 u.s.u.s.): IV.23. Wypadkowa Anny (100,20, art. 16 ust. 3): IV.26. IV.20 = 94,39 + 100,20.
    # Chorobowa ubezpieczonych (IV.19 = IV.22): właściciel 138,47 + Anna 147,00 (6000 × 2,45 %) = 285,47.
    # IV.21 = 285,47 + 94,39 + 100,20 = 480,06. IV.24 = 285,47 + 94,39 = 379,86.
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p19") == "285.47"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p20") == "194.59"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p21") == "480.06"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p23") == "94.39"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p24") == "379.86"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p26") == "100.20"

    # Dwa bloki RCA: właściciel z kodem swojego okresu i Anna z kodem 01 10 00.
    wlasciciel = _blok_rca(xml, PESEL_WLASCICIEL)
    assert _pole(wlasciciel, "k:B/k:p1/k:p1") == "0510"
    assert _pole(wlasciciel, "k:B/k:p1/k:p2") == "0"
    assert _pole(wlasciciel, "k:B/k:p1/k:p3") == "0"
    assert wlasciciel.xpath("k:B/k:p3", namespaces=NS) == []  # bez wymiaru czasu pracy
    assert _pole(wlasciciel, "k:B/k:p4") == "5652.00"
    assert _pole(wlasciciel, "k:B/k:p7") == "1103.27"
    assert _pole(wlasciciel, "k:B/k:p8") == "452.16"
    assert _pole(wlasciciel, "k:B/k:p9") == "138.47"
    assert _pole(wlasciciel, "k:B/k:p10") == "94.39"
    assert wlasciciel.xpath("k:B/k:p14", namespaces=NS) == []
    assert _pole(wlasciciel, "k:B/k:p29") == "1788.29"
    assert _pole(wlasciciel, "k:C/k:p1") == "4806.00"
    assert _pole(wlasciciel, "k:C/k:p4") == "432.54"
    anna = _blok_rca(xml, PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p1/k:p1") == "0110"
    assert _pole(anna, "k:B/k:p29") == "1898.40"
    assert _pole(anna, "k:C/k:p4") == "465.97"
    assert _pole(anna, "k:B/k:p9") == "147.00"
    assert _pole(anna, "k:B/k:p14") == "100.20"
    assert anna.xpath("k:B/k:p10", namespaces=NS) == []

    # Te same dane dają te same bajty.
    assert uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS).sha256 == wynik.sha256


def test_jdg_z_pracownikiem_blok_iii_e_wlasciciela_a_pracownik_bez(tmp_path, conn, kontekst):
    # Werdykt C087#2: RCA właściciela JDG z pracownikami niesie III.E (forma, dochód, podstawa, składka), a blok
    # pracownika go nie ma. Dochód bez wpisów KPiR to 0 − 1788,29 zł, więc podstawa to minimum 4806,00 zł, a składka
    # to 9 % tej płacy minimalnej: 432,54 zł (art. 79a ust. 1 pkt 1 u.ś.o.z. przy liniowym). Kwotę od księgi
    # sprawdzają testy `test_iii_e_*_z_ksiegi_*` poniżej.
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    xml = etree.fromstring(uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS).xml)

    wlasciciel = _blok_rca(xml, PESEL_WLASCICIEL)
    assert _pole(wlasciciel, "k:E/k:p5") == "true"
    assert wlasciciel.xpath("k:E/k:p1", namespaces=NS) == []
    assert _pole(wlasciciel, "k:E/k:p6") is not None  # dochód miesiąca poprzedzającego
    assert _pole(wlasciciel, "k:E/k:p7") == _pole(wlasciciel, "k:C/k:p1") == "4806.00"
    assert _pole(wlasciciel, "k:E/k:p8") == _pole(wlasciciel, "k:C/k:p4") == "432.54"
    anna = _blok_rca(xml, PESEL_PRACOWNIK)
    assert anna.xpath("k:E", namespaces=NS) == []


def _profil_skala(conn: sqlite3.Connection) -> None:
    """Profil skali od 1.01.2025, jak `_profil_liniowy`: składka właściciela idzie stawką 9 %."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )


def _profil_ryczalt(conn: sqlite3.Connection) -> None:
    """Profil ryczałtu od 1.01.2025, jak `_profil_liniowy`; przychody wpisuje `_dodaj` (ewidencja ryczałtu)."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )


def _jdg_z_pracownica_i_listopadem(tmp_path, conn, kontekst, przychod_listopad: str) -> Konfiguracja:
    """JDG z pracownicą Anną (6000 zł, zatwierdzona lista) i przychodem KPiR za listopad 2026. Dochód właściciela
    za listopad to `przychod_listopad` − 11 × 1788,29: odlicza się składki społeczne ZAPŁACONE w roku (odliczenie
    kasowe, `odliczenie_zaplacone_do_miesiaca`), więc każdy miesiąc od stycznia ma wpłatę 1788,29 zł. Miesiące bez
    przychodu dają dochód 0."""
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    for miesiac in range(1, 12):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            data_wplaty=date(2026, miesiac, 10),
            okres=f"2026-{miesiac:02d}",
            kwota=Decimal("1788.29"),
        )
    _anna_zatwierdzona(cfg, conn, kontekst)
    _wpis_kpir(conn, "2026-11", przychod_listopad, "0.00")
    return cfg


def test_iii_e_liniowy_z_ksiegi_dochod_10000_daje_skladke_490(tmp_path, conn, kontekst):
    # Ręcznie: przychód listopada 29 671,19 zł, koszty 0, składki społeczne właściciela 11 × 1 788,29 zł od stycznia,
    # więc dochód narastający i dochód listopada to 10 000,00 zł. Liniowy: 4,9 % × 10 000,00 = 490,00 zł (art. 79a ust. 1 u.ś.o.z.), powyżej minimum 432,54 zł.
    # III.E p6 = p7 = 10 000,00, p8 = 490,00 = III.C p4. VI.07 = 490,00 + 465,97; IX.02 = 3686,69 + 955,97 + 291,47 = 4934,13 zł.
    _profil_liniowy(conn)
    cfg = _jdg_z_pracownica_i_listopadem(tmp_path, conn, kontekst, "29671.19")

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    xml = etree.fromstring(wynik.xml)

    wlasciciel = _blok_rca(xml, PESEL_WLASCICIEL)
    assert _pole(wlasciciel, "k:E/k:p5") == "true"
    assert _pole(wlasciciel, "k:E/k:p6") == "10000.00"
    assert _pole(wlasciciel, "k:E/k:p7") == "10000.00"
    assert _pole(wlasciciel, "k:E/k:p8") == "490.00"
    assert _pole(wlasciciel, "k:C/k:p4") == "490.00"
    assert wynik.ix02 == Decimal("4934.13")


def test_iii_e_skala_z_ksiegi_dochod_10000_daje_skladke_900(tmp_path, conn, kontekst):
    # Ten sam dochod 10 000,00 zł na skali: 9 % × 10 000,00 = 900,00 zł (art. 79 ust. 1 u.ś.o.z.). III.E p2 dochód,
    # p3 podstawa, p4 składka; VI.07 = 900,00 + 465,97; IX.02 = 3686,69 + 1365,97 + 291,47 = 5344,13 zł.
    _profil_skala(conn)
    cfg = _jdg_z_pracownica_i_listopadem(tmp_path, conn, kontekst, "29671.19")

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    xml = etree.fromstring(wynik.xml)

    wlasciciel = _blok_rca(xml, PESEL_WLASCICIEL)
    assert _pole(wlasciciel, "k:E/k:p1") == "true"
    assert _pole(wlasciciel, "k:E/k:p2") == "10000.00"
    assert _pole(wlasciciel, "k:E/k:p3") == "10000.00"
    assert _pole(wlasciciel, "k:E/k:p4") == "900.00"
    assert wlasciciel.xpath("k:E/k:p5", namespaces=NS) == []
    assert _pole(wlasciciel, "k:C/k:p4") == "900.00"
    assert wynik.ix02 == Decimal("5344.13")


def test_jdg_ryczalt_z_pracownica_niesie_iii_e_ryczaltu_zamiast_odmowy(tmp_path, conn, kontekst):
    # Werdykt G-F03-1 (krytyczna): właściciel na ryczałcie z pracownicą dostawał odmowę bez pliku. Ręcznie:
    # przychód 10 000,00 zł w ewidencji (marzec 2026, punkt 2b) to próg niski: podstawa 60 % przeciętnego wynagrodzenia
    # 9 228,64 zł = 5 537,18 zł (jak w test_zus_dra_ryczalt), składka 9 % = 498,35 zł. III.E: p12 true, p13 przychód
    # 10 000,00, p14 false, p16 podstawa 5 537,18, p17 składka 498,35. VI.07 = 498,35 + 465,97; IX.02 = 3686,69 + 964,32 + 291,47.
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_ryczalt(conn)
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    xml = etree.fromstring(wynik.xml)

    wlasciciel = _blok_rca(xml, PESEL_WLASCICIEL)
    assert _pole(wlasciciel, "k:E/k:p12") == "true"
    assert _pole(wlasciciel, "k:E/k:p13") == "10000.00"
    assert _pole(wlasciciel, "k:E/k:p14") == "false"
    assert _pole(wlasciciel, "k:E/k:p16") == "5537.18"
    assert _pole(wlasciciel, "k:E/k:p17") == "498.35"
    assert _pole(wlasciciel, "k:C/k:p4") == "498.35"
    for pole in ("p1", "p2", "p3", "p5", "p6", "p7", "p8"):
        assert wlasciciel.xpath(f"k:E/k:{pole}", namespaces=NS) == []
    assert wynik.ix02 == Decimal("4942.48")
    # Składka zdrowotna właściciela (498,35) i jego składki społeczne (IV.37 1788,29 + VII.03 138,47 = 1926,76) mają
    # własne pozycje w płatnościach. Płatnik zostaje z reszty: 4942,48 − 498,35 − 1926,76 = 2517,37, czyli pracownica.
    assert uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, "2026-12", DZIS) == Decimal("2517.37")


def test_cli_stanowiska_fep_zly_format_odmawia_przed_listami(tmp_path, capsys):
    # `--stanowiska-fep` idzie do tej samej usługi co okno i strona: zły zapis odmawia, zanim program sięgnie po listy.
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY),
        nip=NIP_TESTOWY,
        nazwa="Testowa spółka VIII",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )

    kod = main(
        ["--config", str(wynik.plik_config), "zus", "dra-rca-kedu", "--okres", "2026-12", "--stanowiska-fep", "1,5"]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD: Liczba stanowisk FEP (VIII.02) to liczba całkowita od 1 w górę" in wyjscie
    assert "Plik DRA płatnika NIE powstał." in wyjscie


def test_jdg_stara_dra_wlasciciela_odmawia_przy_osobach(tmp_path, conn, kontekst):
    # Deklaracja właściciela bez osoby zgłoszonej. Z pracownikiem odmawia i wskazuje
    # `dra-rca-kedu`, a plik za ten miesiąc nie powstaje.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_kedu_osoby"
    assert "dra-rca-kedu" in str(blad.value)
    assert not uslugi_zus.sciezka_pliku(cfg, "2026-12").exists()


def _reczny_wpis_zus_dra() -> dict:
    """Wpis ZUS DRA z `zlozenia dodaj` (ten sam, co okno i strona), bez pliku płatnika."""
    return dict(
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        zlozono="2027-01-15",
        status="wyslane",
        okres="2026-12",
        identyfikator=None,
        kwota=None,
        sciezka_potwierdzenia=None,
        uwagi=None,
    )


def test_odnotowanie_dra_kedu_bez_daty_zlozenia_odmawia_bez_wpisu(tmp_path, conn, kontekst):
    """Data złożenia jest wymagana (AGENTS.md, reguła 5): pusty tekst z okna to odmowa z kodem
    `ksiegi.zla_data`, a nie data domyślna. Odmowa przychodzi przed sprawdzeniem pliku i zostawia zero
    wierszy w rejestrze złożeń."""
    cfg = _cfg(tmp_path, forma="jdg")
    with pytest.raises(NieprawidloweDaneError) as blad:
        polecenia.odnotuj_zlozenie_dra_kedu(
            cfg, conn, "2026-12", kontekst=kontekst, zlozono="",
            identyfikator=None, oczekiwany_sha256="0" * 64,
        )
    assert blad.value.kod == "ksiegi.zla_data"
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0


def test_jdg_z_pracownikiem_dra_wlasciciela_odmawia_obiema_drogami(tmp_path, conn, kontekst):
    _profil_liniowy(conn)
    # Właściciel z pracownicą w grudniu jest blokiem III w DRA płatnika. Odnotowanie jego DRA
    # odmawia z odesłaniem do płatnika: i przez plik właściciela (okno, strona), i przez ręczny wpis
    # (`zlozenia dodaj`). Obie odmowy zostawiają zero wierszy, czy plik płatnika już leży, czy nie.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    def _odmowa_obu_drog() -> None:
        with pytest.raises(NieprawidloweDaneError) as plik:
            polecenia.odnotuj_zlozenie_dra_kedu(
                cfg, conn, "2026-12", kontekst=kontekst, zlozono="2027-01-15",
                identyfikator=None, oczekiwany_sha256="0" * 64,
            )
        assert plik.value.kod == "zus.dra_platnika_inna_droga"
        assert "dra-rca-kedu-zlozenie" in str(plik.value)
        with pytest.raises(NieprawidloweDaneError) as reczny:
            polecenia.odnotuj_zlozenie(cfg, conn, kontekst=kontekst, **_reczny_wpis_zus_dra())
        assert reczny.value.kod == "zus.dra_platnika_inna_droga"
        assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0

    _odmowa_obu_drog()  # bez pliku płatnika: odmowa z odesłaniem do płatnika
    uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    _odmowa_obu_drog()  # z plikiem płatnika na dysku ta sama odmowa


def test_jdg_bez_pracownikow_reczny_wpis_dra_wlasciciela_przechodzi(tmp_path, conn, kontekst):
    # Bez osób zgłoszonych DRA właściciela zostaje przy sobie: nie ma płatnika, do którego
    # można by odesłać, więc ręczny wpis przechodzi. Podstawa: art. 47 ust. 2 u.s.u.s.
    # (Dz.U. 2026 poz. 1474, ze źródła): płatnik opłacający składki wyłącznie za siebie „przesyła jedynie
    # deklarację rozliczeniową”.
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)

    polecenia.odnotuj_zlozenie(cfg, conn, kontekst=kontekst, **_reczny_wpis_zus_dra())

    assert conn.execute(
        "SELECT COUNT(*) FROM zlozenie WHERE kanal = 'zus_dra' AND okres = '2026-12'"
    ).fetchone()[0] == 1


def test_jdg_bez_zatwierdzonej_listy_odmowa_bez_pliku(tmp_path, conn, kontekst):
    # Jest pracownica z kodem tytułu w grudniu, więc DRA z osobami wchodzi, a listy nie ma.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _stopa(cfg, conn, kontekst)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")

    assert uslugi_zus.wymog_dra_rca(conn, "2026-12").wymagana is True
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_listy"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_jdg_z_umowa_w_miesiacu_dra_bez_listy_odmawia_nie_zgadujac_wyplaty(tmp_path, conn, kontekst):
    # Anna zatrudniona od 1.12.2026. Za grudzień nie ma zatwierdzonej listy: program nie wie, czy płaca za grudzień
    # wypłacona w grudniu (wtedy DRA za grudzień musi ją nieść), czy w styczniu. Bez potwierdzenia braku wypłat
    # odmawia `zus.dra_rca_brak_listy` przed zapisem pliku i pokazuje polecenie potwierdzenia.
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _stopa(cfg, conn, kontekst)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2026-12-01")

    assert uslugi_zus.dra_za_okres(cfg, conn, "2026-12") is True
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_listy"
    assert "zus potwierdz-brak-wyplat --okres 2026-12" in str(blad.value)
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_jdg_z_umowa_w_miesiacu_po_potwierdzeniu_braku_wyplat_dra_z_blokiem_wlasciciela_i_zerowym_blokiem(
    tmp_path, conn, kontekst
):
    # Ta sama kartoteka: Anna od 1.12.2026, płaca za grudzień wypłacona 10.01.2027, więc w DRA 12/2026 nie ma wypłaty.
    # Właściciel potwierdza brak wypłat w 12/2026. Anna nie ma pozycji ani nieobecności, więc dostaje zerowy blok RCA
    # (`_dodaj_osoby_bez_wyplaty`, bez III.C): III.01 = 2, a sumy nie zmieniają się. Ręcznie: właściciel 05 10,
    # podstawa 5652,00: E 1103,27 + R 452,16 + chorobowe 138,47 + wypadkowe 94,39 = IV.37 1788,29; zdrowotna
    # 9 % x 4806,00 = 432,54 (VI.07); FP+FS 2,45 % = 138,47 (VII.03, FGSP płaci płatnik tylko za pracownika: 0,00).
    # IX.02 = 1788,29 + 432,54 + 138,47 = 2359,30. Zdrowotna 432,54 i składki społeczne właściciela 1926,76 (1788,29 + FP/FS
    # 138,47) mają własne wpłaty, więc z DRA nic nie zostaje: 2359,30 - 432,54 - 1926,76 = 0,00 (Anna z zerowym blokiem nie ma składek).
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _stopa(cfg, conn, kontekst)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2026-12-01")

    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.sciezka.exists()
    assert wynik.liczba_osob == 2  # właściciel i Anna z zerowym blokiem
    assert wynik.skladki_spoleczne == Decimal("1788.29")  # IV.37
    assert wynik.zdrowotna == Decimal("432.54")  # VI.07
    assert wynik.fp_fs_fgsp == Decimal("138.47")  # VII.03
    assert wynik.ix02 == Decimal("2359.30")  # IX.02
    assert wynik.skladki_spoleczne_wlasciciela == Decimal("1926.76")
    assert wynik.do_zaplaty == Decimal("0.00")

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:III/k:p1") == "2"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "2359.30"
    wlasciciel = _blok_rca(xml, PESEL_WLASCICIEL)
    assert _pole(wlasciciel, "k:B/k:p4") == "5652.00"
    assert _pole(wlasciciel, "k:B/k:p29") == "1788.29"
    assert _pole(wlasciciel, "k:C/k:p4") == "432.54"
    anna = _blok_rca(xml, PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p29") == "0.00"
    assert anna.xpath("k:C", namespaces=NS) == []
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE encja = 'zus_brak_wyplat'").fetchone()[0] == 1


def test_jdg_nowa_osoba_bez_pozycji_przy_zatwierdzonej_liscie_dostaje_zerowy_blok(tmp_path, conn, kontekst):
    # Anna ma płatę za listopad na liście zatwierdzonej z wypłatą 10.12.2026, więc lista istnieje i potwierdzenie nie jest
    # potrzebne. Ewa od 1.12.2026 nie ma pozycji ani nieobecności, więc idzie do RCA jako zerowy blok (III.01 = 3), a nie znika
    # po cichu. Sumy jak w `test_jdg_z_pracownikiem_wlasciciel_w_tej_samej_dra`: Ewa nie wnosi składek, więc IV.37 = 1788,29 +
    # 1898,40 = 3686,69, a VI.07 = 432,54 + 465,97 = 898,51.
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    _osoba(cfg, conn, kontekst, 7, imie="Ewa", nazwisko="Nowa", obowiazuje_od_tekst="2026-12-01")

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.liczba_osob == 3
    # Wydruk mówi o Ewie, bo brak jej listy może być przeoczeniem, a nie brakiem wypłaty.
    assert wynik.osob_bez_wyplaty == 1
    assert "osoby z umową bez wypłaty w 2026-12: 1." in uslugi_zus.opis_wyniku_platnika(wynik)
    assert wynik.skladki_spoleczne == Decimal("3686.69")
    assert wynik.zdrowotna == Decimal("898.51")
    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:III/k:p1") == "3"
    ewa = _blok_rca(xml, _pesel_nr(7))
    assert _pole(ewa, "k:B/k:p29") == "0.00"
    assert ewa.xpath("k:C", namespaces=NS) == []
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE encja = 'zus_brak_wyplat'").fetchone()[0] == 0


def test_potwierdzenie_braku_wyplat_odmawia_przy_liscie_z_wyplata_w_tym_miesiacu(tmp_path, conn, kontekst):
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)  # lista za 11/2026, wypłata 10.12.2026

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)
    assert blad.value.kod == "zus.brak_wyplat_jest_lista"
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE encja = 'zus_brak_wyplat'").fetchone()[0] == 0


def test_potwierdzenie_braku_wyplat_spolka_bez_umowy_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)  # spółka bez osoby z umową w grudniu: nie ma czego potwierdzać
    _stopa(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)
    assert blad.value.kod == "zus.brak_wyplat_bez_umowy"
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE encja = 'zus_brak_wyplat'").fetchone()[0] == 0


def test_spolka_po_potwierdzeniu_sklada_dra_z_zerowym_blokiem_osoby(tmp_path, conn, kontekst):
    # Spółka, Anna od 1.12.2026 bez listy: potwierdzenie przechodzi, a DRA ma jeden blok III (Anna, zero), bez ZUSDRA II,
    # bo spółka nie ma osoby fizycznej w II. Bez wypłaty nie ma składek, więc sumy są zerowe: IV.37, VI.07, VII.03 i IX.02
    # to 0,00 (brak podstawy, brak zdrowotnej, brak FP i FS, brak kwoty do zapłaty).
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2026-12-01")

    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.sciezka.exists()
    assert wynik.liczba_osob == 1
    assert wynik.skladki_spoleczne == Decimal("0")
    assert wynik.zdrowotna == Decimal("0")
    assert wynik.fp_fs_fgsp == Decimal("0")
    assert wynik.do_zaplaty == Decimal("0")
    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:III/k:p1") == "1"
    assert xml.xpath("/k:KEDU/k:ZUSDRA/k:II/k:p3", namespaces=NS) == []
    anna = _blok_rca(xml, PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p29") == "0.00"
    assert anna.xpath("k:C", namespaces=NS) == []


def test_potwierdzenie_braku_wyplat_nie_powtarza_sie(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="jdg")
    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)
    assert blad.value.kod == "zus.brak_wyplat_juz_potwierdzony"
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE encja = 'zus_brak_wyplat'").fetchone()[0] == 1


def test_potwierdzenie_nie_zastepuje_umowy_za_miesiac_naleznosci(tmp_path, conn, kontekst):
    # Anna od 1.11.2026: umowa za listopad (miesiąc należności DRA za grudzień) nie jest na zasiłku i nie ma listy,
    # więc potwierdzenie braku wypłat w grudniu nie wystarcza: program nie wie, czy jej płaca za listopad wypadła.
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _stopa(cfg, conn, kontekst)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2026-11-01")
    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_listy"
    assert "potwierdzono brak wypłat" in str(blad.value)
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_jdg_z_umowa_styczen_z_lista_idzie_zwykla_droga(tmp_path, conn, kontekst, monkeypatch):
    # Płaca za grudzień (lista 12/2026) wypłacona 10.01.2027: DRA za styczeń bierze ją z listy, bez potwierdzenia.
    # Sprawdzana jest droga danych (`do_pliku=False`): plik za styczeń wymaga zamkniętego roku 2026 dla rocznej
    # składki zdrowotnej, a ten test go nie zamyka. Liczy się tylko to, że lista wchodzi, a odmowy brak listy nie ma.
    # Właściciel deklaruje 6019,80: tyle wynosi najniższa podstawa w 2027 r. (60 % z 10 033,00), a w 2026 r. wolno ją
    # zadeklarować, bo jest wyższa od 5652,00.
    # Ustawy budżetowej na 2027 w programie nie ma, więc program nie zna FP ani FS za 2027 i słusznie odmawia.
    # Scena podstawia stawki FP, FS i FGŚP z 2026 na 2027 (jak `rejestr_2027` w test_place_dzielo_bez_tytulu.py);
    # sprawdza ona drogę listy, a nie kwotę FP.
    kopie = tuple(
        dataclasses.replace(regula, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None)
        for regula in rejestr_regul.REGULY
        if regula.klucz in (rejestr_regul.FP_STAWKA, rejestr_regul.FS_STAWKA, rejestr_regul.FGSP_STAWKA)
        and regula.obowiazuje(date(2026, 12, 31))
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + kopie)
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn, podstawa="6019.80")
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2026-12-01")
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-12", wyplata="2027-01-10", numer="12/2026", pozycje=[(umowa_id, "6000.00")]
    )

    dane, _uwaga = uslugi_zus._dane_platnika(cfg, conn, "2027-01", date(2027, 1, 10), do_pliku=False)

    assert len({osoba.pesel for osoba in dane.osoby}) == 2  # Anna z listy i właściciel
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE encja = 'zus_brak_wyplat'").fetchone()[0] == 0


def test_spolka_bez_wyplaty_i_bez_umowy_za_naleznosci_dalej_odmawia(tmp_path, conn, kontekst):
    # Ta sama kartoteka co wyżej, ale spółka: bez listy i bez umowy za listopad program nie składa DRA bez
    # blokiem właściciela, bo spółka nie płaci składek za siebie. Odmowa przed zapisem pliku, jak dotąd.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2026-12-01")

    assert uslugi_zus.dra_za_okres(cfg, conn, "2026-12") is False
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_listy"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_dwa_miesiace_naleznosci_z_roznymi_wyplatami_nie_odmawiaja_dra(tmp_path, conn, kontekst):
    # Anna (od 1.01) ma listę za październik wypłaconą 10.11 i listę za listopad wypłaconą 10.12. Jan (zlecenie od 1.11)
    # ma listę za listopad wypłaconą 28.11. DRA za listopad (wypłaty w listopadzie) niesie Annę z października i Jana
    # z listopada. Pozycja Anny za listopad jest na liście wypłacanej w grudniu, więc odmowa
    # `zus.dra_rca_brak_pozycji_umowy` była błędna. Bez poprawki ta DRA odmawiała.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    anna = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    jan = _umowa(
        cfg, conn, kontekst, imie="Jan", nazwisko="Zlecenie", pesel=PESEL_ZLECENIUSZ,
        rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20", obowiazuje_od_tekst="2026-11-01",
        naleznosc_umowy_tekst="3000,00",
    )
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-10", wyplata="2026-11-10", numer="10/2026",
        pozycje=((anna, "6000.00"),),
    )
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-11-28", numer="11/2026",
        pozycje=((jan, "3000.00"),),
    )
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-12-10", numer="11b/2026",
        pozycje=((anna, "6000.00"),),
    )

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    assert wynik.liczba_osob == 2
    assert uslugi_zus.sciezka_pliku_platnika(cfg, "2026-11").exists()


def test_wymog_z_osobami_jest_wymagany(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst)

    wymog = uslugi_zus.wymog_dra_rca(conn, "2026-12")
    assert wymog.wymagana is True
    assert wymog.okres == "2026-12"
    assert wymog.zdanie == (
        "DRA i RCA płatnika za 2026-12 jest wymagana: w tym miesiącu płatnik ma osoby zgłoszone."
    )


def test_bez_osob_wymog_mowi_nie_jest_wymagana_i_odmowa_ma_ten_sam_powod(tmp_path, conn, kontekst):
    # Właściciel JDG bez pracowników: nie ma kogo zgłaszać, więc DRA z osobami nie wchodzi.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)

    wymog = uslugi_zus.wymog_dra_rca(conn, "2026-12")
    assert wymog.wymagana is False
    assert wymog.zdanie == (
        "DRA i RCA płatnika za 2026-12 nie jest wymagana: brak osób zgłoszonych, "
        "bo żadna umowa z kodem tytułu nie obejmuje tego miesiąca i nie ma w nim zatwierdzonej listy "
        "z wypłatą z kodem tytułu."
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_osob"
    assert str(blad.value) == wymog.zdanie
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_umowa_z_kodem_bez_pozycji_na_liscie_odmowa_bez_pliku(tmp_path, conn, kontekst):
    # Jan ma umowę zlecenia aktywną w listopadzie, a nie ma go na liście: bez tej
    # odmowy DRA wyszłaby bez niego po cichu.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id,
        umowa_id=_umowa(cfg, conn, kontekst), brutto_tekst="6000.00",
    )
    _umowa(
        cfg, conn, kontekst, imie="Jan", nazwisko="Zlecenie", pesel=PESEL_ZLECENIUSZ,
        rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_pozycji_umowy"
    assert "Jan Zlecenie" in str(blad.value)
    assert PESEL_ZLECENIUSZ not in str(blad.value)
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_powolanie_bez_wynagrodzenia_przepuszczone_bez_pozycji(tmp_path, conn, kontekst):
    # Członek zarządu bez wynagrodzenia nie ma kodu ani zakresu w kartotece, więc
    # brak pozycji na liście to nie odmowa. Liczby policzone ręcznie dla samej Anny
    # (6000 zł, E2a): IV.37 = (585,60 + 90 + 147) + (585,60 + 390 + 100,20) = 1898,40;
    # VI.07 = (6000 − 822,60) × 9% = 465,97; VII.03 = FP+FS 147 + FGŚP 6 = 153;
    # IX.02 = 1898,40 + 465,97 + 153 = 2517,37.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id,
        umowa_id=_umowa(cfg, conn, kontekst), brutto_tekst="6000.00",
    )
    _umowa(
        cfg, conn, kontekst, imie="Piotr", nazwisko="Nieplatny", pesel=PESEL_ZARZAD,
        rodzaj="powolanie", wynagradzany=False, kod_tytulu=None, kup="brak",
        zarzad_inny_platnik=False,
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.liczba_osob == 1
    assert wynik.skladki_spoleczne == Decimal("1898.40")
    assert wynik.zdrowotna == Decimal("465.97")
    assert wynik.fp_fs_fgsp == Decimal("153.00")
    assert wynik.do_zaplaty == Decimal("2517.37")
    xml = etree.fromstring(wynik.xml)
    assert len(xml.xpath("/k:KEDU/k:ZUSRCA/k:III", namespaces=NS)) == 1
    assert b"NIEPLATNY" not in wynik.xml
    assert wynik.sciezka.exists()


def _anna_z_chorobowym(cfg, conn, kontekst) -> None:
    """Anna 6000 zł z chorobą 3 dni listopada przy „brak”: 6000 / 30 × 3 × 0,80 = 480,00 (kod 331).
    Podstawa 6000 z 12 zatwierdzonych list (art. 36 KP), ewidencja czasu pracy przed wpisem (art. 149 § 1)."""
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2025-01-01")
    wpis_choroby_na_liscie(cfg, conn, kontekst, umowa_id)
    lista_id = conn.execute("SELECT id FROM lista_plac WHERE miesiac_naleznosci = '2026-11'").fetchone()[0]
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="6000.00",
        godziny_tekst=_godziny_zlecenia(conn, umowa_id, "6000.00"),
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def test_nieobecnosc_chorobowa_w_zusrsa_i_sumy_dra(tmp_path, conn, kontekst):
    # Podstawa wynagrodzenia 6000 − chorobowe 480 = 5520 (art. 18 ust. 2 u.s.u.s.).
    # Ubezpieczony: E 9,76 % 538,752 → 538,75; R 1,5 % 82,80; chorobowe 2,45 % 135,24 → 756,79.
    # Płatnik: E 538,75; R 6,5 % 358,80; wypadkowa 1,67 % 92,184 → 92,18 → 989,73.
    # RCA III.B p29 = IV.37 = 756,79 + 989,73 = 1746,52.
    # Zdrowotna: (6000 − 756,79) × 9 % = 471,8889 → 471,89.
    # FP+FS 2,45 % 135,24 + FGŚP 0,1 % 5,52 = 140,76.
    # IX.02 = 1746,52 + 471,89 + 140,76 = 2359,17.
    # ZUSRSA: kod 331, III.B p6 = 480,00 (3 dni × 80 % z podstawy 6000 / 30 dni).
    cfg = _cfg(tmp_path)
    _anna_z_chorobowym(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.skladki_spoleczne == Decimal("1746.52")
    assert wynik.zdrowotna == Decimal("471.89")
    assert wynik.fp_fs_fgsp == Decimal("140.76")
    assert wynik.do_zaplaty == Decimal("2359.17")

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "1746.52"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p7") == "471.89"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VII/k:p3") == "140.76"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "2359.17"

    anna = _blok_rca(xml, PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p29") == "1746.52"
    assert _pole(anna, "k:C/k:p4") == "471.89"

    # Jeden ZUSRSA z jednym blokiem III na nieobecność.
    rsa = xml.xpath("/k:KEDU/k:ZUSRSA", namespaces=NS)
    assert len(rsa) == 1
    assert _pole(xml, "/k:KEDU/k:ZUSRSA/k:I/k:p1/k:p1") == "01"
    assert _pole(xml, "/k:KEDU/k:ZUSRSA/k:I/k:p1/k:p2") == _pole(
        xml, "/k:KEDU/k:ZUSRCA/k:I/k:p1/k:p2"
    )
    assert _pole(xml, "/k:KEDU/k:ZUSRSA/k:II/k:p6") == NAZWA
    assert _pole(xml, "/k:KEDU/k:ZUSRSA/k:XI/k:p1") == _pole(
        xml, "/k:KEDU/k:ZUSRCA/k:IV/k:p1"
    )
    bloki = xml.xpath("/k:KEDU/k:ZUSRSA/k:III", namespaces=NS)
    assert len(bloki) == 1
    blok = bloki[0]
    assert _pole(blok, "k:A/k:p1") == "TESTOWA"
    assert _pole(blok, "k:A/k:p2") == "ANNA"
    assert _pole(blok, "k:A/k:p3") == "P"
    assert _pole(blok, "k:A/k:p4") == PESEL_PRACOWNIK
    assert _pole(blok, "k:B/k:p1/k:p1") == "0110"
    assert _pole(blok, "k:B/k:p1/k:p2") == "0"
    assert _pole(blok, "k:B/k:p1/k:p3") == "0"
    assert _pole(blok, "k:B/k:p2") == "331"
    assert _pole(blok, "k:B/k:p3") == "2026-11-01"
    assert _pole(blok, "k:B/k:p4") == "2026-11-03"
    assert _pole(blok, "k:B/k:p5") == "3"
    assert _pole(blok, "k:B/k:p6") == "480.00"


def test_bez_nieobecnosci_brak_zusrsa(tmp_path, conn, kontekst):
    # Plik bez nieobecności nie niesie ZUSRSA: zmiana dotyczy tylko płatników z chorobą.
    cfg = _cfg(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    assert xml.xpath("/k:KEDU/k:ZUSRSA", namespaces=NS) == []


def _umowa_anny(cfg, conn, kontekst) -> int:
    _stopa(cfg, conn, kontekst)
    return _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")


def _zasilek(umowa_id: int, **zmiany) -> dict:
    dane = {
        "umowa_id": umowa_id,
        "miesiac_naleznosci": "2026-11",
        "kod_swiadczenia": "313",
        "okres_od_tekst": "2026-11-02",
        "okres_do_tekst": "2026-11-04",
    }
    dane.update(zmiany)
    if dane["kod_swiadczenia"] == "313":
        dane.setdefault("przyczyna_100", "brak")
    if dane["kod_swiadczenia"] == "319":
        # Pola art. 31 ust. 3f-3g i 4a są wymagane przy 319; w testach płatnika to odpowiedzi „cała część drugiego
        # rodzica zero, pełny etat, urlop wykorzystany”, a brak tych pól odmawia test_place_zasilki_macierzynski_art31.
        dane.setdefault("dni_czesci_drugiego_rodzica_tekst", "0")
        dane.setdefault("wymiar_pracy_tekst", "0")
        dane.setdefault("nie_wykorzystano_urlopu_rodzicielskiego", False)
    dane.setdefault("czas_pracy_tekst", czas_pracy_tak(dane["miesiac_naleznosci"]))
    return dane


def _pesel_nr(nr: int) -> str:
    # Osoba urodzona 1 stycznia 1980 (800101): numer w pozycjach 7-9, cyfra płci w 10.,
    # suma kontrolna z wag 1,3,7,9,1,3,7,9,1,3 (ta sama reguła co PESEL_PRACOWNIK).
    cyfry = [int(c) for c in f"800101{nr:03d}0"]
    wagi = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
    kontrolna = (10 - sum(c * w for c, w in zip(cyfry, wagi)) % 10) % 10
    return "".join(str(c) for c in cyfry) + str(kontrolna)


def _osoba(cfg, conn, kontekst, nr: int, **kw) -> int:
    return _umowa(
        cfg,
        conn,
        kontekst,
        **{"imie": "Osoba", "nazwisko": f"Nr{nr}", "pesel": _pesel_nr(nr), **kw},
    )


def _zatrudnij(
    cfg, conn, kontekst, *, ile: int, od: str = "2025-01-01", do: str | None = None
) -> list[int]:
    """`ile` osób z umową o pracę od `od` do `do` (bez końca, gdy None); zwraca id umów
    w kolejności numerów. Woła się raz na test, bo stopa wypadkowa jest zapisywana raz."""
    _stopa(cfg, conn, kontekst)
    return [
        _osoba(cfg, conn, kontekst, nr, obowiazuje_od_tekst=od, obowiazuje_do_tekst=do)
        for nr in range(1, ile + 1)
    ]


def _dziennik_zasilku(conn) -> dict:
    (dane,) = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'nieobecnosc_zus_rsa_dodana'"
    ).fetchone()
    return json.loads(dane)


def _liczba_zasilkow(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0]


def test_zasilek_zus_313_w_zusrsa_bez_dni_i_kwoty(tmp_path, conn, kontekst):
    # Jedna osoba (Anna) od 1 stycznia 2026. Na 30 listopada 2025 nikogo nie zgłoszono, więc liczy
    # się pierwszy miesiąc zgłoszenia, styczeń 2026, z jedną osobą (art. 61 ust. 2 zdanie drugie).
    # 1 nie przekracza 20, więc ZUS wypłaca. Zasiłek 2026-12-02..04 idzie w ZUSRSA za grudzień
    # kodem 313 i okresem.
    # III.B p5 (dni) i p6 (kwota) są opcjonalne w XSD (kedu_5_7.xsd, t_DDORSA_B), więc
    # ich nie ma w bloku. Plik DRA za grudzień niesie listopadową listę i grudniową przerwę.
    cfg = _cfg(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst)
    umowa_id = conn.execute("SELECT id FROM umowa_placowa").fetchone()[0]
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek(
            umowa_id, miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-02", okres_do_tekst="2026-12-04"
        ),
    )

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    bloki = xml.xpath("/k:KEDU/k:ZUSRSA/k:III", namespaces=NS)
    assert len(bloki) == 1
    blok = bloki[0]
    assert _pole(blok, "k:A/k:p4") == PESEL_PRACOWNIK
    assert _pole(blok, "k:B/k:p1/k:p1") == "0110"
    assert _pole(blok, "k:B/k:p2") == "313"
    assert _pole(blok, "k:B/k:p3") == "2026-12-02"
    assert _pole(blok, "k:B/k:p4") == "2026-12-04"
    assert blok.xpath("k:B/k:p5", namespaces=NS) == []
    assert blok.xpath("k:B/k:p6", namespaces=NS) == []


def test_zasilek_zus_314_wypadkowy_zapisuje_kod_314_bez_dni_i_kwoty(tmp_path, conn, kontekst):
    # Zasiłek wypadkowy (ustawa wypadkowa art. 9 ust. 1: 100 % podstawy). Jedna osoba, więc ZUS wypłaca
    # (art. 61 ust. 1 pkt 2 lit. a ustawy zasiłkowej): w ZUSRSA kod 314 i okres, bez dni i kwoty.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_anny(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowa_id, kod_swiadczenia="314"))
    assert conn.execute(
        "SELECT kod_swiadczenia, liczba_dni, kwota FROM nieobecnosc_zus_rsa"
    ).fetchone() == ("314", None, None)


@pytest.mark.parametrize(
    "zmiany, wzorzec",
    [
        ({"kod_swiadczenia": "329"}, "nie jest obsługiwany"),
        ({"okres_do_tekst": "2026-12-01"}, "wychodzi poza miesiąc"),
        ({"miesiac_naleznosci": "2026-13"}, "2026-13"),
    ],
)
def test_zasilek_zus_odmowa_nie_zapisuje_wiersza(tmp_path, conn, kontekst, zmiany, wzorzec):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_anny(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match=wzorzec):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowa_id, **zmiany))
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0


def test_zasilek_zus_nakladajacy_sie_okres_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_anny(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowa_id))
    with pytest.raises(NieprawidloweDaneError, match="nachodzi"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, **_zasilek(umowa_id, okres_od_tekst="2026-11-04")
        )
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 1


def test_art_61_ust_2_dwadziescia_osob_na_30_listopada_zus_wyplaca(tmp_path, conn, kontekst):
    # Stan na 30.11.2025 (zasiłek za 2026 rok): 20 osób z umową o pracę i chorobowym. 20 nie
    # przekracza progu „powyżej 20” (art. 61 ust. 1 pkt 1), więc wpis przechodzi z liczbą 20.
    cfg = _cfg(tmp_path)
    umowy = _zatrudnij(cfg, conn, kontekst, ile=20)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
    zapis = _dziennik_zasilku(conn)
    assert zapis["zgloszonych_do_chorobowego"] == 20
    assert zapis["podstawa_liczby"] == "stan na 2025-11-30"
    assert _liczba_zasilkow(conn) == 1


def test_art_61_ust_2_dwadziescia_jeden_osob_bez_dwunastu_list_odmawia(tmp_path, conn, kontekst):
    # 21 osób na 30.11.2025 przekracza 20, więc zasiłek wypłaca płatnik: kwota idzie z podstawy z 12
    # zatwierdzonych list (art. 36 ust. 1). Bez list nie ma podstawy, więc odmowa przed zapisem.
    cfg = _cfg(tmp_path)
    umowy = _zatrudnij(cfg, conn, kontekst, ile=21)
    with pytest.raises(NieprawidloweDaneError, match="wynosi zero"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
    assert _liczba_zasilkow(conn) == 0


def test_umowa_zakonczona_przed_30_listopada_sie_nie_liczy(tmp_path, conn, kontekst):
    # 20 osób aktywnych 30.11.2025 i jedna, której umowa kończy się 29.11.2025. Na dzień stanu
    # jest 20, nie 21: zakończona umowa nie obejmuje 30.11.
    cfg = _cfg(tmp_path)
    umowy = _zatrudnij(cfg, conn, kontekst, ile=20)
    _osoba(cfg, conn, kontekst, 21, obowiazuje_od_tekst="2025-01-01", obowiazuje_do_tekst="2025-11-29")
    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
    assert _dziennik_zasilku(conn)["zgloszonych_do_chorobowego"] == 20


@pytest.mark.parametrize("dobrowolne, wpis_przechodzi", [(False, True), (True, False)])
def test_zlecenie_liczy_sie_tylko_z_dobrowolnym_chorobowym(tmp_path, conn, kontekst, dobrowolne, wpis_przechodzi):
    # 20 pracowników plus zleceniobiorca. Bez dobrowolnego chorobowego zlecenie nie wchodzi do
    # liczby: 20, zasiłek przechodzi. Z dobrowolnym chorobowym liczba to 21: odmowa.
    cfg = _cfg(tmp_path)
    umowy = _zatrudnij(cfg, conn, kontekst, ile=20)
    _osoba(
        cfg,
        conn,
        kontekst,
        21,
        rodzaj="umowa_zlecenia",
        kod_tytulu="041100",
        kup="procent20",
        obowiazuje_od_tekst="2025-01-01",
        dobrowolne_chorobowe=dobrowolne,
    )
    if wpis_przechodzi:
        uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
        assert _dziennik_zasilku(conn)["zgloszonych_do_chorobowego"] == 20
    else:
        with pytest.raises(NieprawidloweDaneError, match="wynosi zero"):
            uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
        assert _liczba_zasilkow(conn) == 0


def test_art_61_ust_2_zdanie_drugie_gdy_na_30_listopada_nikogo_pierwszy_miesiac_zgloszenia(
    tmp_path, conn, kontekst
):
    # Na 30.11.2025 nikogo, bo 21 osób zaczyna umowy 1.12.2025. Liczy się pierwszy miesiąc
    # zgłoszenia, grudzień 2025, z 21 osobami: zasiłek wypłaca płatnik (art. 61 ust. 2 zdanie drugie),
    # więc program idzie w ścieżkę kwoty, a bez 12 list odmawia.
    cfg = _cfg(tmp_path)
    umowy = _zatrudnij(cfg, conn, kontekst, ile=21, od="2025-12-01")
    with pytest.raises(NieprawidloweDaneError, match="wynosi zero"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
    assert _liczba_zasilkow(conn) == 0


def test_art_61_ust_2_zdanie_drugie_przy_wczesniejszych_zgloszeniach_odmowa(tmp_path, conn, kontekst):
    # 20 osób zgłoszonych do 30.06.2025, a na 30.11.2025 nikogo. Zdanie drugie dotyczy miesiąca
    # pierwszego zgłoszenia, a płatnik zgłaszał już w 2025 roku: tekst nie wskazuje, czy liczy się
    # czerwiec 2025, czy późniejsze zgłoszenie. Program nie wybiera, więc odmawia.
    cfg = _cfg(tmp_path)
    _zatrudnij(cfg, conn, kontekst, ile=20, do="2025-06-30")
    umowa_id = _osoba(cfg, conn, kontekst, 21, obowiazuje_od_tekst="2026-01-01")
    with pytest.raises(NieprawidloweDaneError, match="nie rozstrzyga"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowa_id))
    assert _liczba_zasilkow(conn) == 0


def test_art_61_ust_2_zdanie_drugie_dwadziescia_osob_zus_wyplaca(tmp_path, conn, kontekst):
    # To samo co wyżej z 20 osobami od 1.12.2025: liczba z grudnia to 20, więc ZUS wypłaca.
    cfg = _cfg(tmp_path)
    umowy = _zatrudnij(cfg, conn, kontekst, ile=20, od="2025-12-01")
    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
    zapis = _dziennik_zasilku(conn)
    assert zapis["zgloszonych_do_chorobowego"] == 20
    assert zapis["podstawa_liczby"] == "pierwszy miesiąc zgłoszenia 2025-12"


# --- punkt 3: płatnik, którego jedyna osoba jest cały miesiąc na zasiłku, bez listy płac ----------


def _jan_caly_listopad_na_zasilku(cfg, conn, kontekst) -> int:
    """Jedyny pracownik płatnika (umowa o pracę od 1.01.2026, kod 01 10 00) cały listopad 2026 na
    zasiłku ZUS, bez żadnej listy płac. Zwraca id zasiłku w ZUSRSA."""
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-01-01")
    return uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(jan, okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30"),
    ).id


def _jan_caly_listopad_i_grudzien_na_zasilku(cfg, conn, kontekst) -> int:
    """Jak `_jan_caly_listopad_na_zasilku`, plus cały grudzień 2026 na zasiłku (zasiłek za grudzień, miesiąc
    należności 2026-12). Od `eba68896e` DRA za grudzień bez zatwierdzonej listy wymaga, żeby umowa z obowiązkiem
    w miesiącu DRA też była cały czas na zasiłku, bo inaczej program nie wie, czy płaca za grudzień nie wypadła
    w grudniu. Zwraca id zasiłku za grudzień (ten, który DRA za grudzień niesie w ZUSRSA)."""
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-01-01")
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(jan, okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30"),
    )
    return uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            jan, miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-01", okres_do_tekst="2026-12-31"
        ),
    ).id


def test_wszyscy_na_zasilku_dra_bez_listy_przechodzi_z_zerowymi_sumami(tmp_path, conn, kontekst):
    # Ręcznie: zasiłek płaci ZUS, więc płatnik nie odprowadza składek od tej osoby. IV.37, VI.07,
    # VII.03 i IX.02 są zerami. Jan nie ma pozycji na liście, więc nie wchodzi do RCA (ani z zerem,
    # ani wcale); ZUSRSA niesie tylko zasiłek 313 za grudzień, bo listopadowy należy do DRA za listopad.
    # DRA ma ZUSDRA z zerowymi sumami i zero osób w III.p1.
    cfg = _cfg(tmp_path)
    _jan_caly_listopad_i_grudzien_na_zasilku(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.sciezka.exists()  # przeszedł schemat KEDU, inaczej `buduj_xml` odmówiłby
    assert wynik.liczba_osob == 0
    assert wynik.skladki_spoleczne == Decimal("0")
    assert wynik.zdrowotna == Decimal("0")
    assert wynik.fp_fs_fgsp == Decimal("0")
    assert wynik.do_zaplaty == Decimal("0")
    xml = etree.fromstring(wynik.xml)
    assert Decimal(_pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37")) == 0
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:III/k:p1") == "0"
    assert xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS) == []
    bloki_rsa = xml.xpath("/k:KEDU/k:ZUSRSA/k:III", namespaces=NS)
    assert len(bloki_rsa) == 1
    assert _pole(xml, "/k:KEDU/k:ZUSRSA/k:I/k:p1/k:p2") == "2026-12"
    # Bez RCA numer dokumentu RSA to kolejny po ZUSDRA, bez dziury (2, nie 3).
    assert xml.xpath("/k:KEDU/k:ZUSRSA", namespaces=NS)[0].get("id_dokumentu") == "2"
    assert _pole(bloki_rsa[0], "k:B/k:p2") == "313"
    assert _pole(bloki_rsa[0], "k:B/k:p3") == "2026-12-01"
    assert _pole(bloki_rsa[0], "k:B/k:p4") == "2026-12-31"


def test_wszyscy_na_zasilku_z_luka_w_miesiacu_odmawia_bez_pliku(tmp_path, conn, kontekst):
    # Zasiłek tylko 1–15 listopada: 16–30 Jan pracuje bez listy, więc nie ma czego zgłosić bez wynagrodzenia.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-01-01")
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek(jan, okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-15"),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_listy"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_zasilek_tylko_za_listopad_nie_wystarcza_gdy_umowa_trwa_w_grudniu(tmp_path, conn, kontekst):
    # Jan cały listopad na zasiłku, umowa trwa dalej, a za grudzień nie ma ani listy, ani zasiłku. Program nie wie,
    # czy płaca za grudzień nie wypadła w grudniu, więc odmawia `zus.dra_rca_brak_listy` (reguła z `eba68896e`).
    cfg = _cfg(tmp_path)
    _jan_caly_listopad_na_zasilku(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_listy"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_placa_w_miesiacu_pracy_a_caly_grudzien_na_zasilku_daje_dra_z_samym_rsa(tmp_path, conn, kontekst):
    # Jan dostał płacę za listopad 30.11, więc jej składki są w DRA za listopad. Cały grudzień jest na zasiłku z ZUS:
    # DRA za grudzień nie ma listy ani osoby w RCA, niesie tylko RSA, a do zapłaty jest zero.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-01-01")
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-11-30", numer="11/2026", pozycje=((jan, "6000.00"),)
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek(jan, miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-01", okres_do_tekst="2026-12-31"),
    )

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.liczba_osob == 0
    assert wynik.do_zaplaty == Decimal("0")
    xml = etree.fromstring(wynik.xml)
    assert xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS) == []
    assert _okresy_rsa(xml) == [(_pesel_nr(1), "313", "2026-12-01", "2026-12-31")]


def test_placa_w_miesiacu_pracy_i_praca_w_grudniu_bez_listy_wymaga_potwierdzenia(tmp_path, conn, kontekst):
    # Jan dostał płacę za listopad 30.11 i pracuje w grudniu. Program nie wie, czy płaca za grudzień nie wypadła w grudniu,
    # więc odmawia i podaje polecenie potwierdzenia. Po potwierdzeniu Jan ma zerowy blok.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Pracujacy", obowiazuje_od_tekst="2026-01-01")
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-11-30", numer="11/2026", pozycje=((jan, "6000.00"),)
    )

    with pytest.raises(NieprawidloweDaneError, match="potwierdz-brak-wyplat --okres 2026-12") as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_listy"

    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert (wynik.liczba_osob, wynik.osob_bez_wyplaty) == (1, 1)
    assert wynik.do_zaplaty == Decimal("0")


def test_caly_listopad_na_zasilku_idzie_do_rsa_za_listopad(tmp_path, conn, kontekst):
    # Jan od 1.11.2026, cały listopad na zasiłku z ZUS. Niesie go DRA za listopad, bez listy i bez osoby w RCA.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-11-01")
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(jan, okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30")
    )

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSRSA/k:I/k:p1/k:p2") == "2026-11"
    assert _okresy_rsa(xml) == [(_pesel_nr(1), "313", "2026-11-01", "2026-11-30")]
    assert xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS) == []


# --- punkt 2: usuwanie zasiłku ZUS przed złożeniem DRA ------------------------------------


def test_usuniecie_zasilku_przed_zlozeniem_dra_oznacza_plik_nieaktualny(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    zasilek_id = _jan_caly_listopad_i_grudzien_na_zasilku(cfg, conn, kontekst)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)

    # Zostaje zasiłek za listopad, tylko grudniowy znika.
    assert _liczba_zasilkow(conn) == 1
    assert not wynik.sciezka.exists()
    assert wynik.sciezka.with_name(wynik.sciezka.name + ".nieaktualny").exists()


def test_usuniecie_zasilku_po_zlozeniu_dra_odmawia_bez_zmiany(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    zasilek_id = _jan_caly_listopad_i_grudzien_na_zasilku(cfg, conn, kontekst)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    polecenia.odnotuj_zlozenie_dra_rca_kedu(
        cfg,
        conn,
        "2026-12",
        kontekst=kontekst,
        zlozono="2027-01-15",
        identyfikator=None,
        oczekiwany_sha256=wynik.sha256,
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)
    assert blad.value.kod == "place.zasilek"
    assert _liczba_zasilkow(conn) == 2
    assert wynik.sciezka.exists()


def test_dodanie_zasilku_oznacza_nieaktualny_tylko_plik_za_miesiac_choroby(tmp_path, conn, kontekst):
    # Plik DRA za grudzień niesie grudniowy zasiłek Jana. Zasiłek Anny za listopad jego treści nie zmienia, więc plik
    # zostaje. Jej zasiłek za grudzień zmienia (nowa pozycja ZUSRSA), więc plik dostaje nazwę `.nieaktualny`.
    cfg = _cfg(tmp_path)
    _jan_caly_listopad_i_grudzien_na_zasilku(cfg, conn, kontekst)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    anna = _osoba(cfg, conn, kontekst, 2, imie="Anna", nazwisko="Zasilkowa", obowiazuje_od_tekst="2026-01-01")

    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(anna, okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30")
    )
    assert wynik.sciezka.exists()

    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek(anna, miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-01", okres_do_tekst="2026-12-31"),
    )
    assert _liczba_zasilkow(conn) == 4
    assert not wynik.sciezka.exists()
    assert wynik.sciezka.with_name(wynik.sciezka.name + ".nieaktualny").exists()


def _zloz_dra(cfg, conn, kontekst, okres: str, zlozono: str, sha256: str) -> None:
    polecenia.odnotuj_zlozenie_dra_rca_kedu(
        cfg, conn, okres, kontekst=kontekst, zlozono=zlozono, identyfikator=None, oczekiwany_sha256=sha256,
    )


def test_zasilek_na_przelomie_miesiecy_idzie_do_dra_kazdego_miesiaca(tmp_path, conn, kontekst):
    # Anna choruje od 16.11 do 10.12. Każdy miesiąc ma własny wpis, a DRA niesie tylko swoją część.
    cfg = _cfg(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst)
    anna = conn.execute("SELECT id FROM umowa_placowa").fetchone()[0]
    for miesiac, od, do in (("2026-11", "2026-11-16", "2026-11-30"), ("2026-12", "2026-12-01", "2026-12-10")):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst,
            **_zasilek(anna, miesiac_naleznosci=miesiac, okres_od_tekst=od, okres_do_tekst=do),
        )

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert _okresy_rsa(etree.fromstring(wynik.xml)) == [(PESEL_PRACOWNIK, "313", "2026-12-01", "2026-12-10")]
    assert wynik.liczba_osob == 1  # ma wypłatę za listopad, więc zerowego bloku nie dostaje
    assert wynik.korekty_rsa == ()  # DRA za listopad nie jest złożona, więc nie ma czego korygować
    listopad = [r for r in uslugi_zus._nieobecnosci_zus_rsa(cfg, conn, "2026-11", ("2026-10",))]
    assert [(r.okres_od, r.okres_do) for r in listopad] == [(date(2026, 11, 16), date(2026, 11, 30))]


def test_zasilek_po_zlozeniu_dra_za_miesiac_choroby_zapisuje_sie_i_wskazuje_korekte(tmp_path, conn, kontekst):
    # DRA za listopad złożona bez zasiłku Jana: tak wygląda i zasiłek dopisany po złożeniu, i DRA z dawnego układu, w którym
    # zasiłek szedł do grudnia. Zasiłek się zapisuje, a program nazywa osobę, okres i DRA do korekty.
    # Złożony plik zostaje bez zmian, a DRA za grudzień listopadowego zasiłku nie bierze, tylko o nim mówi.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-11-01")
    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-11", kontekst=kontekst)
    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    _zloz_dra(cfg, conn, kontekst, "2026-11", "2027-01-15", listopad.sha256)

    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(jan, okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30")
    )

    assert listopad.sciezka.read_bytes() == listopad.xml
    (wpis,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11")
    assert "Jan Zasilkowy, zasiłek z ZUS (kod 313) od 2026-11-01 do 2026-11-30" in wpis.korekta
    assert "Skoryguj w ePłatniku DRA i RSA za 2026-11" in wpis.korekta
    assert _pesel_nr(1) not in wpis.korekta
    assert wpis.usuwalny  # złożony plik go nie niesie

    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)
    grudzien = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert _okresy_rsa(etree.fromstring(grudzien.xml)) == []
    assert grudzien.korekty_rsa == (wpis.korekta,)
    assert f"UWAGA, KOREKTA: {wpis.korekta}" in uslugi_zus.opis_wyniku_platnika(grudzien)

    # Ponowna budowa DRA za listopad daje inne bajty niż złożone: odmowa z tym samym zdaniem o korekcie.
    with pytest.raises(NieprawidloweDaneError, match="jest już złożona") as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    assert wpis.korekta in str(blad.value)


def _dra_za_grudzien_w_dawnym_ukladzie(cfg, conn, kontekst, umowa_id: int) -> tuple[Path, bytes, int]:
    """W dawnym układzie zasiłek z listopada szedł do RSA za grudzień. Taki plik powstaje tu z pliku z zasiłkiem 2-4.12,
    w którym daty przerwy zamieniono na 2-4.11. W bazie zostaje zasiłek 2-4.11. Zwraca ścieżkę pliku DRA za grudzień,
    jego treść i id zasiłku; plik leży na dysku, złożenia nie ma."""
    grudniowy = uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek(umowa_id, miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-02", okres_do_tekst="2026-12-04"),
    ).id
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    stary = wynik.xml.replace(b"2026-12-02", b"2026-11-02").replace(b"2026-12-04", b"2026-11-04")
    assert stary != wynik.xml
    uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=grudniowy)
    listopadowy = uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowa_id)).id
    wynik.sciezka.write_bytes(stary)
    return wynik.sciezka, stary, listopadowy


def test_usuniecie_zasilku_oznacza_niezlozony_plik_z_dawnego_ukladu(tmp_path, conn, kontekst):
    # Niezłożona DRA za grudzień niesie zasiłek z listopada. Po jego usunięciu jest nieaktualna, choć to nie jej miesiąc.
    cfg = _cfg(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst)
    anna = conn.execute("SELECT id FROM umowa_placowa").fetchone()[0]
    sciezka, stary, listopadowy = _dra_za_grudzien_w_dawnym_ukladzie(cfg, conn, kontekst, anna)

    uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=listopadowy)

    assert not sciezka.exists()
    assert stary in [p.read_bytes() for p in sciezka.parent.glob(f"{sciezka.name}.nieaktualny*")]


def test_zlozona_dra_za_miesiac_choroby_bez_pliku_kaze_sprawdzic_i_nie_pozwala_usunac(tmp_path, conn, kontekst):
    # DRA za listopad złożona razem z zasiłkiem Jana, a jej plik zniknął z dysku. Program nie zgaduje, co w niej było.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-11-01")
    zasilek_id = uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(jan, okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30")
    ).id
    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    _zloz_dra(cfg, conn, kontekst, "2026-11", "2027-01-15", listopad.sha256)
    (wpis,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11")
    assert wpis.korekta == ""  # złożony plik ma ten zasiłek
    listopad.sciezka.unlink()

    (wpis,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11")
    assert "DRA za 2026-11 jest złożona, a programowi brakuje jej pliku: sprawdź w ePłatniku" in wpis.korekta
    assert not wpis.usuwalny
    with pytest.raises(NieprawidloweDaneError, match="pliku nie ma na dysku") as blad:
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)
    assert blad.value.kod == "place.zasilek"
    assert _liczba_zasilkow(conn) == 1


def test_obie_dra_zlozone_w_dawnym_ukladzie_daja_dwa_zdania_o_korekcie(tmp_path, conn, kontekst):
    # DRA za listopad złożona bez zasiłku Jana, DRA za grudzień złożona z nim. Do poprawienia są obie: w listopadzie
    # zasiłek trzeba dopisać, w grudniu usunąć.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-11-01")
    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-11", kontekst=kontekst)
    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    _zloz_dra(cfg, conn, kontekst, "2026-11", "2026-12-10", listopad.sha256)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-12-10", numer="11/2026", pozycje=((jan, "6000.00"),)
    )
    _sciezka_dra, stary, listopadowy = _dra_za_grudzien_w_dawnym_ukladzie(cfg, conn, kontekst, jan)
    _zloz_dra(cfg, conn, kontekst, "2026-12", "2027-01-15", hashlib.sha256(stary).hexdigest())

    (wpis,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11")

    assert wpis.id == listopadowy
    assert "Skoryguj w ePłatniku DRA i RSA za 2026-11: dopisz ten okres" in wpis.korekta
    assert "Skoryguj w ePłatniku DRA i RSA za 2026-12: usuń stamtąd ten okres" in wpis.korekta
    assert "nie jest złożona" not in wpis.korekta


def test_dawny_uklad_z_wyplata_dwa_miesiace_pozniej_jest_rozpoznany(tmp_path, conn, kontekst):
    # Lista za listopad wypłacona dopiero 10.01.2027 wkładała w dawnym układzie zasiłek z listopada do DRA za styczeń.
    # Plik tej DRA to plik grudniowy z dawnego układu z zamienionym miesiącem.
    cfg = _cfg(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst)
    anna = conn.execute("SELECT id FROM umowa_placowa").fetchone()[0]
    sciezka, stary, listopadowy = _dra_za_grudzien_w_dawnym_ukladzie(cfg, conn, kontekst, anna)
    sciezka.unlink()
    uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-11", data_wyplaty_tekst="2027-01-10", numer_tekst="11b/2026",
    )
    styczen = stary.replace(b"2026-12", b"2027-01")
    sciezka_stycznia = uslugi_zus.sciezka_pliku_platnika(cfg, "2027-01")
    sciezka_stycznia.parent.mkdir(parents=True, exist_ok=True)
    sciezka_stycznia.write_bytes(styczen)
    _zloz_dra(cfg, conn, kontekst, "2027-01", "2027-02-15", hashlib.sha256(styczen).hexdigest())

    wpisy = [w for w in uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2027-01") if w.id == listopadowy]

    assert len(wpisy) == 1
    assert "Złożona DRA za 2027-01 ma ten zasiłek w RSA za zły miesiąc" in wpisy[0].korekta
    with pytest.raises(NieprawidloweDaneError, match="DRA za 2027-01 jest już złożona"):
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=listopadowy)
    assert sciezka_stycznia.read_bytes() == styczen


def test_zlozona_dra_w_starym_ukladzie_jest_rozpoznana_po_tresci_pliku(tmp_path, conn, kontekst):
    # DRA za grudzień z zasiłkiem z listopada (`_dra_za_grudzien_w_dawnym_ukladzie`) jest złożona. Program ma powiedzieć, że grudzień trzeba skorygować, a do niezłożonej
    # DRA za listopad wpisze zasiłek sam. Zasiłku nie wolno usunąć, bo złożona DRA go niesie.
    cfg = _cfg(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst)
    anna = conn.execute("SELECT id FROM umowa_placowa").fetchone()[0]
    sciezka, stary, listopadowy = _dra_za_grudzien_w_dawnym_ukladzie(cfg, conn, kontekst, anna)
    _zloz_dra(cfg, conn, kontekst, "2026-12", "2027-01-15", hashlib.sha256(stary).hexdigest())

    (wpis,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-12")
    assert wpis.id == listopadowy
    assert "Anna Testowa" in wpis.korekta
    assert "Skoryguj w ePłatniku DRA i RSA za 2026-12: usuń stamtąd ten okres" in wpis.korekta
    assert "DRA za 2026-11 nie jest złożona: program wpisze do niej ten zasiłek." in wpis.korekta
    with pytest.raises(NieprawidloweDaneError, match="niesie zasiłek za 2026-11") as blad:
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=listopadowy)
    assert blad.value.kod == "place.zasilek"
    with pytest.raises(NieprawidloweDaneError, match="jest już złożona") as odmowa:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert wpis.korekta in str(odmowa.value)
    assert sciezka.read_bytes() == stary

    # Bez pliku złożonej DRA program nie zgaduje, co w niej było.
    sciezka.unlink()
    (wpis,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-12")
    assert "DRA za 2026-12 jest złożona, a programowi brakuje jej pliku" in wpis.korekta
    with pytest.raises(NieprawidloweDaneError, match="pliku nie ma na dysku"):
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=listopadowy)


# --- płatnik ponad 20: kwota z podstawy z 12 list, blok V i IX.02 w DRA -----------------------


def _stopa_od_2025(cfg, conn, kontekst) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2025-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


def _wyplata_po(miesiac: str) -> str:
    """Ostatni dzień wypłaty za `miesiac` (art. 85 § 2 i 3 KP): 10. dzień, a przy dniu wolnym wcześniej."""
    return uslugi_place.termin_wyplaty_wynagrodzenia(miesiac).isoformat()


def _lista_zatwierdzona(cfg, conn, kontekst, miesiac: str, pozycje: list[tuple[int, str]]) -> None:
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=_wyplata_po(miesiac),
        numer_tekst=f"{miesiac[5:]}/{miesiac[:4]}",
    )
    for umowa_id, brutto in pozycje:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg,
            conn,
            kontekst=kontekst,
            lista_id=lista_id,
            umowa_id=umowa_id,
            brutto_tekst=brutto,
            godziny_tekst=_godziny_zlecenia(conn, umowa_id, brutto),
        )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst) -> list[int]:
    """21 pracowników od 1.01.2025. Pierwszy ma 5000,00 brutto w każdym z 12 miesięcy przed
    listopadem 2026 (podstawa z art. 36). Listy listopada nie zakłada: zasiłek za listopad wpisuje się
    przed pozycjami tego miesiąca, a wołający dodaje listę po nim."""
    _stopa_od_2025(cfg, conn, kontekst)
    umowy = [_osoba(cfg, conn, kontekst, nr, obowiazuje_od_tekst="2025-01-01") for nr in range(1, 22)]
    miesiace = ["2025-11", "2025-12"] + [f"2026-{m:02d}" for m in range(1, 11)]
    for miesiac in miesiace:
        _lista_zatwierdzona(cfg, conn, kontekst, miesiac, [(umowy[0], "5000.00")])
    return umowy


def test_platnik_powyzej_20_zasilek_v02_v05_i_ix02_w_dra(tmp_path, conn, kontekst):
    # Ręcznie. Podstawa: brutto 5000,00 − emerytalne 488,00 (9,76 %) − rentowe 75,00 (1,5 %) −
    # chorobowe 122,50 (2,45 %) = 4314,50 w każdym z 12 miesięcy (art. 3 pkt 3, art. 36 ust. 1, art. 38 ust. 1).
    # Średnia 4314,50 jest wyżej niż minimum 4806,00 × 0,8629 = 4147,10 (art. 45 ust. 1).
    # Zasiłek za 3 dni (2–4.11.2026): 4314,50 × 3 × 0,8 / 30 = 345,16 (art. 11 ust. 1 i 5, art. 36 ust. 3).
    # Zasiłek wchodzi do ZUSRSA z dniami i kwotą oraz na listę listopada jako przychód z innych źródeł.
    # V.02 (§ 1 rozporządzenia MPiPS z 14.12.1998, Dz.U. 1998 nr 153 poz. 1005): 0,1 % × 345,16 = 0,34516 → 0,35.
    # V.05 = V.01 + V.02 = 345,16 + 0,35 = 345,51. IX.02 = IV.37 + VI.07 + VII.03 − V.05 = 33222,00 + 8154,51 +
    # 2677,50 − 345,51 = 43708,50 (te same składniki co w teście zasiłku 314, z zasiłkiem 313 zamiast 314).
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)

    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
    assert conn.execute("SELECT liczba_dni, kwota FROM nieobecnosc_zus_rsa").fetchone() == (3, "345.16")

    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa, "5000.00") for umowa in umowy])
    assert conn.execute(
        "SELECT p.zasilek_platnika FROM pozycja_listy_plac AS p "
        "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE p.umowa_placowa_id = ? AND l.miesiac_naleznosci = '2026-11'",
        (umowy[0],),
    ).fetchone() == ("345.16",)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p1") == "345.16"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p2") == "0.35"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p5") == "345.51"
    assert wynik.zasilki_do_potracenia == Decimal("345.51")
    assert uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, "2026-12", DZIS) == Decimal("43708.50")


def test_zasilek_platnika_z_listy_wyplaconej_w_listopadzie_nie_wchodzi_do_dra_za_grudzien(tmp_path, conn, kontekst):
    # Lista za listopad wypłacona 30.11 ma swoją DRA, razem z zasiłkiem płatnika 345,16 (rachunek w teście wyżej). DRA za
    # grudzień, po potwierdzeniu braku wypłat, ma 21 zerowych bloków, pustą RSA i nic do potrącenia.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-11-30", numer="11/2026",
        pozycje=[(umowa, "5000.00") for umowa in umowy],
    )
    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert (wynik.liczba_osob, wynik.osob_bez_wyplaty) == (21, 21)
    assert wynik.zasilki_do_potracenia == Decimal("0")
    assert wynik.do_zaplaty == Decimal("0")
    assert _okresy_rsa(etree.fromstring(wynik.xml)) == []


@pytest.mark.parametrize("zasilek_w_liscie_listopadowej", [True, False])
def test_dwie_listy_za_jeden_miesiac_zasilek_platnika_jest_w_jednej_dra(
    tmp_path, conn, kontekst, zasilek_w_liscie_listopadowej
):
    # Listopad ma dwie listy: A na 20 osób wypłacona 28.11 i B na jedną osobę wypłacona 10.12, każda po 5000,00 brutto.
    # Ręcznie na osobę: IV.37 1582,00 (E 488,00 x 2 + R 75,00 + 325,00 + chorobowe 122,50 + wypadkowe 83,50), zdrowotna
    # 388,31 (9 % z 4314,50), FP+FS 122,50 i FGŚP 5,00; razem 2097,81. DRA za listopad: 20 x 2097,81 = 41956,20.
    # DRA za grudzień: 2097,81. Zasiłek 345,16 z wynagrodzeniem płatnika 0,35 zmniejsza o 345,51 tylko tę DRA, w której
    # jest lista z pozycją chorego: 41956,20 - 345,51 = 41610,69 albo 2097,81 - 345,51 = 1752,30.
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    umowy = [_osoba(cfg, conn, kontekst, nr, obowiazuje_od_tekst="2025-01-01") for nr in range(1, 22)]
    chory = umowy[0]
    # Podstawa zasiłku z 12 miesięcy; płaca idzie w miesiącu pracy, więc DRA za listopad nie ma listy za październik.
    for miesiac in ["2025-11", "2025-12"] + [f"2026-{m:02d}" for m in range(1, 11)]:
        _lista_z_pozycjami(
            cfg, conn, kontekst, miesiac=miesiac, wyplata=f"{miesiac}-28", numer=miesiac, pozycje=((chory, "5000.00"),)
        )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(chory))
    assert conn.execute("SELECT kwota FROM nieobecnosc_zus_rsa").fetchone() == ("345.16",)
    lista_a, lista_b = (umowy[:20], umowy[20:]) if zasilek_w_liscie_listopadowej else (umowy[1:], umowy[:1])
    for wyplata, numer, osoby in (("2026-11-28", "11a/2026", lista_a), ("2026-12-10", "11b/2026", lista_b)):
        _lista_z_pozycjami(
            cfg, conn, kontekst, miesiac="2026-11", wyplata=wyplata, numer=numer,
            pozycje=[(umowa, "5000.00") for umowa in osoby],
        )

    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    grudzien = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    wiersz = [(_pesel_nr(1), "313", "2026-11-02", "2026-11-04")]
    z_zasilkiem, bez_zasilku = (listopad, grudzien) if zasilek_w_liscie_listopadowej else (grudzien, listopad)
    assert z_zasilkiem.zasilki_do_potracenia == Decimal("345.51")
    assert _okresy_rsa(etree.fromstring(z_zasilkiem.xml)) == wiersz
    assert bez_zasilku.zasilki_do_potracenia == Decimal("0")
    assert _okresy_rsa(etree.fromstring(bez_zasilku.xml)) == []
    assert (listopad.do_zaplaty, grudzien.do_zaplaty) == (
        (Decimal("41610.69"), Decimal("2097.81"))
        if zasilek_w_liscie_listopadowej
        else (Decimal("41956.20"), Decimal("1752.30"))
    )


def _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst, *, zasilek: bool = True) -> tuple[int, list[int]]:
    """21 osób, listopad. Lista A z wypłatą 28.11 ma 20 osób po 5000,00, bez chorego, którego umowa kończy się 30.11.
    Zasiłek płatnika za cały listopad, ręcznie: 4314,50 x 30 x 0,8 / 30 = 3451,60, wynagrodzenie płatnika 0,1 % = 3,45,
    razem 3455,05. Jedna osoba z 5000,00 to 2097,81 w DRA (rachunek w teście dwóch list), 20 osób to 41956,20."""
    _stopa_od_2025(cfg, conn, kontekst)
    chory = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2025-01-01", obowiazuje_do_tekst="2026-11-30")
    pozostali = [_osoba(cfg, conn, kontekst, nr, obowiazuje_od_tekst="2025-01-01") for nr in range(2, 22)]
    for miesiac in ["2025-11", "2025-12"] + [f"2026-{m:02d}" for m in range(1, 11)]:
        _lista_z_pozycjami(
            cfg, conn, kontekst, miesiac=miesiac, wyplata=f"{miesiac}-28", numer=miesiac, pozycje=((chory, "5000.00"),)
        )
    if zasilek:
        _zasilek_za_caly_listopad(cfg, conn, kontekst, chory)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-11-28", numer="11a/2026",
        pozycje=[(umowa, "5000.00") for umowa in pozostali],
    )
    return chory, pozostali


def _zasilek_za_caly_listopad(cfg, conn, kontekst, umowa_id: int) -> int:
    zasilek_id = uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(umowa_id, okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30")
    ).id
    # Wiersze jako krotki: połączenie może mieć `row_factory = sqlite3.Row`, a Row nie jest równy krotce.
    assert [tuple(w) for w in conn.execute("SELECT kwota FROM nieobecnosc_zus_rsa").fetchall()] == [("3451.60",)]
    return zasilek_id


def _lista_b_z_zasilkiem(
    cfg, conn, kontekst, chory: int, *, wyplata: str = "2026-12-10"
) -> tuple[int, uslugi_place.WynikPozycjiListy]:
    """Robocza lista B za listopad z wypłatą `wyplata` (domyślnie 10.12) i pozycją chorego: brutto 0, sam zasiłek."""
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-11", data_wyplaty_tekst=wyplata, numer_tekst="11b/2026",
    )
    wynik = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=chory, brutto_tekst="0"
    )
    wiersz = conn.execute(
        "SELECT zasilek_platnika FROM pozycja_listy_plac WHERE id = ?", (wynik.id,)
    ).fetchone()
    assert tuple(wiersz) == ("3451.60",)
    return lista_id, wynik


def _dra_za_grudzien_z_lista_b(cfg, conn, kontekst, lista_b: int, pozostali: list[int]):
    """Zatwierdza listę B i listę za grudzień (20 osób po 5000,00, wypłata 28.12), potem buduje DRA za grudzień."""
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-12", wyplata="2026-12-28", numer="12/2026",
        pozycje=[(umowa, "5000.00") for umowa in pozostali],
    )
    return uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)


def _dra_za_listopad_ze_zgadnietym_zasilkiem(cfg, conn, monkeypatch):
    """Plik DRA za listopad z dawnej reguły: zasiłek bez pozycji szedł do DRA pierwszej wypłaty listy za ten miesiąc."""
    with monkeypatch.context() as dawna_regula:
        dawna_regula.setattr(uslugi_zus, "okres_dra_zasilku_platnika", lambda *_: "2026-11")
        wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    assert wynik.do_zaplaty == Decimal("38501.15")  # 41956,20 - 3455,05
    assert len(_okresy_rsa(etree.fromstring(wynik.xml))) == 1
    return wynik


def test_zasilek_wchodzi_do_dra_bez_wiersza_w_pliku_oznacza_plik(tmp_path, conn, kontekst):
    # Plik DRA za listopad powstał, gdy zasiłek chorego szedł do DRA za grudzień (lista B, wypłata 10.12).
    # Potem lista B znika, a chory dostaje pozycję na liście za listopad wypłaconej 29.11. Zasiłek wchodzi teraz do DRA za
    # listopad, więc plik bez jego wiersza jest nieaktualny. Bez tej zmiany zostawał pod bieżącą nazwą i dałby się
    # zaimportować bez zasiłku. Ręcznie: 20 osób po 2097,81 = 41956,20 (na osobę 976 + 400 + 122,50 + 83,50 + 388,31 + 127,50).
    cfg = _cfg(tmp_path)
    chory, _pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    lista_b, _pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    assert listopad.do_zaplaty == Decimal("41956.20")
    assert listopad.sciezka.exists()

    uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)
    lista_c = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-11", data_wyplaty_tekst="2026-11-29", numer_tekst="11c/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_c, umowa_id=chory, brutto_tekst="0"
    )

    assert not listopad.sciezka.exists()
    assert listopad.sciezka.with_name(listopad.sciezka.name + ".nieaktualny").exists()


def test_nieudana_zmiana_nazwy_po_zapisie_pozycji_to_ostrzezenie_nie_odmowa(tmp_path, conn, kontekst, monkeypatch):
    # Pozycja jest już zapisana w bazie, a zmiana nazwy pliku DRA się nie udaje. To udany zapis z ostrzeżeniem w wyniku,
    # nie wyjątek: pozycja zostaje, a ostrzeżenie mówi, że zmiana jest w bazie, który plik zmienić i że go nie wolno składać.
    cfg = _cfg(tmp_path)
    chory, _pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    lista_b, _pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)
    lista_c = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-11", data_wyplaty_tekst="2026-11-29", numer_tekst="11c/2026",
    )
    _podstaw_blad_nazwy(monkeypatch, listopad.sciezka.name)

    wynik = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_c, umowa_id=chory, brutto_tekst="0"
    )
    assert len(wynik.uwagi) == 1
    assert wynik.uwagi[0].startswith("Zmiana jest zapisana w bazie, ale nie udało się zmienić nazwy pliku DRA ")
    assert listopad.sciezka.name in wynik.uwagi[0]
    assert "plik zablokowany przez inny program" in wynik.uwagi[0]
    assert "Nie składaj ani nie importuj tego pliku do ePłatnika" in wynik.uwagi[0]
    assert tuple(
        conn.execute(
            "SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ? AND umowa_placowa_id = ?", (lista_c, chory)
        ).fetchone()
    ) == (1,)
    assert listopad.sciezka.exists()


def test_swiezy_plik_dra_z_zasilkiem_zostaje_pod_swoja_nazwa_po_drugiej_liscie_tego_miesiaca(tmp_path, conn, kontekst):
    # Świeża, poprawna DRA za grudzień niesie wiersz zasiłku listopadowego z listy B (wypłata 10.12).
    # Druga lista listopadowa z inną datą wypłaty (28.01.2027) zmienia zbiór DRA za listopad, ale nie zasiłek, więc plik
    # za grudzień zostaje pod swoją nazwą z tymi samymi bajtami. Kod, który zawsze oznacza okres zasiłku, zmieniłby mu nazwę.
    cfg = _cfg(tmp_path)
    chory, pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    lista_b, _pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    grudzien = _dra_za_grudzien_z_lista_b(cfg, conn, kontekst, lista_b, pozostali)
    assert len(_okresy_rsa(etree.fromstring(grudzien.xml))) == 1
    assert grudzien.zasilki_do_potracenia == Decimal("3455.05")
    bajty = grudzien.sciezka.read_bytes()

    nowa = _osoba(cfg, conn, kontekst, 22, obowiazuje_od_tekst="2025-01-01")
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2027-01-28", numer="11d/2026", pozycje=((nowa, "5000.00"),),
    )

    assert grudzien.sciezka.read_bytes() == bajty
    assert grudzien.sciezka.exists()
    assert not grudzien.sciezka.with_name(grudzien.sciezka.name + ".nieaktualny").exists()


def test_zdanie_zasilku_bez_pozycji_radzi_nie_dopisywac_pozycji_zamiast_zakazu(tmp_path, conn, kontekst):
    # Zdanie o zasiłku bez pozycji nie zakazuje składania DRA, tylko radzi nie dopisywać pozycji,
    # gdy RSA złożonej DRA już go niesie. DRA za listopad jest złożona, a jej pliku nie ma, więc program nie wie.
    cfg = _cfg(tmp_path)
    _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono="2026-12-15", okres="2026-11",
    )
    (zasilek,) = uslugi_zus.zasilki_platnika_bez_pozycji(cfg, conn, "2026-12")

    zdania = uslugi_zus.zasilek_do_sprawdzenia(cfg, conn, zasilek, "2026-12", bez_pozycji=True)

    assert zdania
    for zdanie in zdania:
        assert "DRA za 2026-11 jest złożona" in zdanie
        assert zdanie.endswith("Jeśli jej RSA niesie ten zasiłek, nie dopisuj pozycji; sprawdź w ePłatniku.")
        assert "nie składaj" not in zdanie


def test_zasilek_z_listy_za_listopad_w_zlozonej_dra_bez_pliku_jest_w_wykazie_a_nie_w_dra_grudnia(tmp_path, conn, kontekst):
    # Chory ma zasiłek za cały listopad (3451,60) na roboczej liście B z wypłatą 30.11, więc idzie do DRA za listopad.
    # DRA za listopad złożona bez pliku: program nie wie, czy go niesie. DRA za grudzień go nie niesie. 20 osób po 5000,00,
    # każda po 2097,81 (976 + 400 + 122,50 + 83,50 + 388,31 + 127,50), razem 20 × 2097,81 = 41956,20.
    cfg = _cfg(tmp_path)
    chory, pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    lista_b, _pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory, wyplata="2026-11-30")
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono="2026-12-15", okres="2026-11",
    )
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-12", wyplata="2026-12-28", numer="12/2026",
        pozycje=[(umowa, "5000.00") for umowa in pozostali],
    )

    grudzien = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    zdanie = (
        "DRA za 2026-11 jest złożona, a programowi brakuje jej pliku, więc nie wie, czy niesie ten zasiłek. "
        "Sprawdź w ePłatniku RSA za 2026-11; jeśli go tam nie ma, skoryguj DRA i RSA za 2026-11. "
        "Do DRA za 2026-12 go nie dopisuj."
    )
    assert grudzien.do_zaplaty == Decimal("41956.20")
    assert grudzien.zasilki_do_potracenia == Decimal("0")
    assert _okresy_rsa(etree.fromstring(grudzien.xml)) == []
    (ostrzezenie,) = grudzien.do_sprawdzenia
    assert zdanie in ostrzezenie
    assert zdanie in uslugi_zus.opis_wyniku_platnika(grudzien)
    (wpis_grudnia,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-12")
    assert zdanie in wpis_grudnia.opis
    assert not wpis_grudnia.usuwalny
    # Przy wpisie DRA za listopad ten sam zasiłek ma zdanie bez dopisku o grudniu.
    (wpis_listopada,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11")
    assert (
        "DRA za 2026-11 jest złożona, a programowi brakuje jej pliku, więc nie wie, czy niesie ten zasiłek. "
        "Sprawdź w ePłatniku RSA za 2026-11; jeśli go tam nie ma, skoryguj DRA i RSA za 2026-11."
    ) in wpis_listopada.opis
    assert "Do DRA za 2026-12" not in wpis_listopada.opis


def test_zasilek_w_programie_przed_zlozeniem_a_nie_w_pliku_ma_korekte_w_wykazie_grudnia(tmp_path, conn, kontekst):
    # Plik DRA za listopad powstał, gdy lista B z wypłatą 10.12 kierowała zasiłek do DRA za grudzień, i z tym plikiem DRA
    # złożono. Przed złożeniem wypłatę listy B zmieniono na 30.11, więc zasiłek należy do DRA za listopad, a plik na dysku
    # go nie niesie. Program wie to na pewno: zdanie jest korektą. DRA za grudzień z 20 osobami po 5000,00 nie niesie zasiłku: 20 × 2097,81 = 41956,20.
    cfg = _cfg(tmp_path)
    chory, pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    lista_grudniowa, _pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    assert _okresy_rsa(etree.fromstring(listopad.xml)) == []
    uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_grudniowa)
    lista_b, _pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory, wyplata="2026-11-30")
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)
    # Zmiana wypłaty odsunęła niezłożony plik na `.nieaktualny`. Do ePłatnika poszedł plik sprzed zmiany, więc wraca
    # pod swoją nazwę i dopiero teraz odnotowuje się jego złożenie.
    listopad.sciezka.write_bytes(listopad.xml)
    _zloz_dra(cfg, conn, kontekst, "2026-11", "2026-12-15", listopad.sha256)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-12", wyplata="2026-12-28", numer="12/2026",
        pozycje=[(umowa, "5000.00") for umowa in pozostali],
    )

    grudzien = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    zdanie = (
        "DRA za 2026-11 jest złożona i nie ma tego zasiłku: skoryguj DRA i RSA za 2026-11. "
        "Do DRA za 2026-12 go nie dopisuj. "
        "Program nie wie, czy korekta została złożona w ePłatniku: jeśli tak, pomiń ten komunikat."
    )
    assert grudzien.do_zaplaty == Decimal("41956.20")
    (ostrzezenie,) = grudzien.do_sprawdzenia
    assert zdanie in ostrzezenie
    assert zdanie in uslugi_zus.opis_wyniku_platnika(grudzien)
    (wpis_grudnia,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-12")
    assert zdanie in wpis_grudnia.opis
    # Wpis DRA za listopad ma to samo zdanie bez dopisku o grudniu.
    (wpis_listopada,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11")
    assert "DRA za 2026-11 jest złożona i nie ma tego zasiłku: skoryguj DRA i RSA za 2026-11." in wpis_listopada.opis
    assert "Do DRA za 2026-11" not in wpis_listopada.opis
    assert "Do DRA za 2026-12" not in wpis_listopada.opis


def test_zasilek_dopisany_po_zlozeniu_dra_bez_pliku_ma_korekte_w_wykazie_grudnia(tmp_path, conn, kontekst):
    # DRA za listopad złożona bez pliku, a zasiłek dopisano po złożeniu: złożona deklaracja go nie niesie, więc
    # zdanie mówi o korekcie. Ten sam zasiłek na roboczej liście z wypłatą 30.11 idzie do DRA za listopad.
    cfg = _cfg(tmp_path)
    chory, _pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst, zasilek=False)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono="2026-12-15", okres="2026-11",
    )
    _zasilek_za_caly_listopad(cfg, conn, kontekst, chory)
    _lista_b_z_zasilkiem(cfg, conn, kontekst, chory, wyplata="2026-11-30")

    (wpis_grudnia,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-12")
    assert (
        "DRA za 2026-11 jest złożona i nie ma tego zasiłku: skoryguj DRA i RSA za 2026-11. "
        "Do DRA za 2026-12 go nie dopisuj."
    ) in wpis_grudnia.opis
    (wpis_listopada,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11")
    assert "DRA za 2026-11 jest złożona i nie ma tego zasiłku: skoryguj DRA i RSA za 2026-11." in wpis_listopada.opis


def test_lista_z_pozniejsza_wyplata_nie_ostrzega_przy_wykazie_listopada(tmp_path, conn, kontekst):
    # Zasiłek chorego za listopad ma pozycję na liście z wypłatą 10.12, więc idzie do DRA za grudzień, a nie za listopad.
    # DRA za grudzień złożona bez pliku: ostrzeżenie jest przy wpisie grudnia, a wykaz listopada nie może o nim mówić.
    cfg = _cfg(tmp_path)
    chory, _pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono="2027-01-15", okres="2026-12",
    )

    wpisy_listopada = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11")
    assert not any("UWAGA" in wpis.opis for wpis in wpisy_listopada)
    (wpis_grudnia,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-12")
    assert (
        "DRA za 2026-12 jest złożona, a programowi brakuje jej pliku, więc nie wie, czy niesie ten zasiłek. "
        "Sprawdź w ePłatniku RSA za 2026-12; jeśli go tam nie ma, skoryguj DRA i RSA za 2026-12."
    ) in wpis_grudnia.opis


def test_plik_niezlozonej_dra_nieczytelny_po_dopisaniu_zasilku_to_ostrzezenie(tmp_path, conn, kontekst, monkeypatch):
    # Plik niezłożonej DRA, którego nie da się przeczytać po dopisaniu zasiłku, daje ostrzeżenie
    # w wyniku, a nie wyjątek. Zasiłek jest już zapisany, więc plik zostaje pod swoją nazwą.
    cfg = _cfg(tmp_path)
    jan = _jan_caly_listopad_na_zasilku(cfg, conn, kontekst)
    zasilek = place_zasilek_zus.odczytaj(conn, jan)
    assert zasilek is not None
    sciezka = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_bytes(b"<KEDU/>")
    # Okres zasiłku bywa też w DRA późniejszej, więc jej plik trzeba przeczytać; czytanie pada przez `PermissionError`.
    monkeypatch.setattr(uslugi_zus, "okresy_rsa_zasilku", lambda _conn, miesiac: (miesiac, "2026-12"))

    def niedostepny(_sciezka_pliku, *_args):
        raise PermissionError(13, "Brak dostępu", str(sciezka))

    monkeypatch.setattr(uslugi_zus, "_wiersz_zasilku_w_pliku", niedostepny)

    uwagi = uslugi_zus.oznacz_pliki_z_zasilkiem(cfg, conn, zasilek)

    assert len(uwagi) == 1
    assert "nie udało się odczytać pliku DRA" in uwagi[0]
    assert sciezka.name in uwagi[0]
    assert sciezka.exists()


def test_nieczytelny_zlozony_plik_przy_zmianie_listy_to_ostrzezenie_a_nie_wyjatek(tmp_path, conn, kontekst, monkeypatch):
    # Zmiana listy zapisuje się w bazie, a złożona DRA z zasiłkiem nie daje się przeczytać. Wynikiem jest
    # ostrzeżenie z nazwą pliku, a nie wyjątek. Program nie zgaduje okresu, więc ten zasiłek nie zmienia nazw plików.
    cfg = _cfg(tmp_path)
    _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    zlozony = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12")

    def niedostepny(_cfg_, _conn, _zasilek):
        raise PermissionError(13, "Brak dostępu", str(zlozony))

    monkeypatch.setattr(uslugi_zus, "okres_dra_zasilku_platnika", niedostepny)

    uwagi = uslugi_zus.oznacz_pliki_bez_zasilku_platnika(cfg, conn, "2026-11", "2026-12-10")

    assert len(uwagi) == 1
    assert "Zmiana jest zapisana w bazie" in uwagi[0]
    assert zlozony.name in uwagi[0]
    assert "Brak dostępu" in uwagi[0]


def test_korekta_z_nieczytelnym_zlozonym_plikiem_to_zdanie_a_nie_wyjatek(tmp_path, conn, kontekst, monkeypatch):
    # Dopisany zasiłek z ZUS jest zapisany. Korekta z nieczytelnym złożonym plikiem to zdanie dla
    # CLI, okna i strony, a nie wyjątek, i nie wskazuje, która DRA niesie zasiłek.
    cfg = _cfg(tmp_path)
    jan = _jan_caly_listopad_na_zasilku(cfg, conn, kontekst)
    zasilek = place_zasilek_zus.odczytaj(conn, jan)
    assert zasilek is not None
    zlozony = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-11")

    def niedostepny(_cfg_, _conn, _zasilek, _okres):
        raise PermissionError(13, "Brak dostępu", str(zlozony))

    monkeypatch.setattr(uslugi_zus, "zasilek_w_zlozonej_dra", niedostepny)

    korekta = uslugi_zus.korekta_rsa_zasilku(cfg, conn, zasilek)

    assert "Nie udało się odczytać złożonego pliku DRA" in korekta
    assert zlozony.name in korekta
    assert "Brak dostępu" in korekta


def test_zasilek_platnika_bez_pozycji_starszy_niz_poprzedni_miesiac_wraca_w_panelu(tmp_path, conn, kontekst):
    # Zasiłek za listopad bez pozycji. Panel DRA za grudzień pokazuje go, bo miesiąc M-1 to listopad. Panel DRA za
    # styczeń już nie, bo bierze tylko listy z wypłatą w styczniu i w grudniu. Bez poprawki wpis znikał z panelu, a zasiłek
    # dalej nie miał pozycji. Za grudzień wpis jest jeden, bez duplikatu.
    cfg = _cfg(tmp_path)
    _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)

    (w_grudniu,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-12")
    (w_styczniu,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2027-01")
    for wpis in (w_grudniu, w_styczniu):
        assert wpis.zrodlo == "zus"
        assert wpis.usuwalny
        assert "zasiłek płatnika za należności 2026-11, bez pozycji na liście płac" in wpis.opis


def test_zasilek_platnika_bez_pozycji_zatrzymuje_dra_az_do_wpisania_na_liste(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    chory, pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError, match="brutto 0") as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_zasilek_bez_pozycji"
    # Zdanie to samo, co w panelu DRA (`web/szablony/dra_rca_platnika/_panel.html`).
    assert (
        "Dopisz pozycję tej umowy z zasiłkiem (brutto 0, gdy osoba nie ma wynagrodzenia) na liście, którą go wypłacasz, "
        "także roboczej z późniejszą wypłatą."
    ) in str(blad.value)
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-11").exists()
    (wpis,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11")
    assert wpis.usuwalny
    assert "bez pozycji na liście płac" in wpis.opis

    lista_b, pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    assert not any("Złożona DRA" in uwaga for uwaga in pozycja.uwagi)
    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    grudzien = _dra_za_grudzien_z_lista_b(cfg, conn, kontekst, lista_b, pozostali)

    assert listopad.do_zaplaty == Decimal("41956.20")
    assert _okresy_rsa(etree.fromstring(listopad.xml)) == []
    assert grudzien.do_zaplaty == Decimal("38501.15")  # 41956,20 - 3455,05
    assert grudzien.zasilki_do_potracenia == Decimal("3455.05")
    assert _okresy_rsa(etree.fromstring(grudzien.xml)) == [(_pesel_nr(1), "313", "2026-11-01", "2026-11-30")]


def test_pozycja_na_pozniejszej_liscie_uniewaznia_niezlozony_plik_z_zasilkiem(tmp_path, conn, kontekst, monkeypatch):
    cfg = _cfg(tmp_path)
    chory, _pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    listopad = _dra_za_listopad_ze_zgadnietym_zasilkiem(cfg, conn, monkeypatch)

    _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)

    assert not listopad.sciezka.exists()
    assert listopad.sciezka.with_name(listopad.sciezka.name + ".nieaktualny").exists()
    assert uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS).do_zaplaty == Decimal("41956.20")


def test_zasilek_ze_zlozonej_dra_nie_przechodzi_do_dra_pozniejszej_listy(tmp_path, conn, kontekst, monkeypatch):
    # DRA za listopad złożona z zasiłkiem. Lista B wypłaca go choremu, ale DRA za grudzień już go nie potrąca.
    cfg = _cfg(tmp_path)
    chory, pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    listopad = _dra_za_listopad_ze_zgadnietym_zasilkiem(cfg, conn, monkeypatch)
    # V.02 tej DRA to 3,45 zł przychodu spółki w dniu złożenia, więc dekret potrzebuje otwartego roku, planu kont i osoby.
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31)
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1))
    ksiegi_osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    _zloz_dra(cfg, conn, kontekst, "2026-11", "2026-12-15", listopad.sha256)
    wiersze = conn.execute("SELECT kwota, dekret_id IS NOT NULL FROM wynagrodzenie_platnika_dra").fetchall()
    assert [tuple(wiersz) for wiersz in wiersze] == [("3.45", 1)]
    tresc = listopad.sciezka.read_bytes()

    lista_b, pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    grudzien = _dra_za_grudzien_z_lista_b(cfg, conn, kontekst, lista_b, pozostali)

    assert any("Złożona DRA za 2026-11 niesie już zasiłek" in uwaga for uwaga in pozycja.uwagi)
    assert grudzien.do_zaplaty == Decimal("41956.20")
    assert grudzien.zasilki_do_potracenia == Decimal("0")
    assert _okresy_rsa(etree.fromstring(grudzien.xml)) == []
    assert listopad.sciezka.read_bytes() == tresc


def test_zasilek_platnika_po_zlozeniu_dra_za_listopad_idzie_lista_b_do_dra_za_grudzien(tmp_path, conn, kontekst):
    # DRA za listopad jest złożona, zanim zasiłek trafił do programu. DRA za grudzień może go nieść, więc zapis przechodzi.
    cfg = _cfg(tmp_path)
    chory, pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst, zasilek=False)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono="2026-12-15", okres="2026-11",
    )

    pomylka = _zasilek_za_caly_listopad(cfg, conn, kontekst, chory)
    uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=pomylka)
    assert _liczba_zasilkow(conn) == 0

    _zasilek_za_caly_listopad(cfg, conn, kontekst, chory)
    lista_b, pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    grudzien = _dra_za_grudzien_z_lista_b(cfg, conn, kontekst, lista_b, pozostali)
    assert grudzien.do_zaplaty == Decimal("38501.15")
    # Zasiłek wpisano po złożeniu DRA za listopad, więc nie mógł w niej być: nie ma czego sprawdzać.
    assert not any("programowi brakuje" in uwaga for uwaga in pozycja.uwagi)
    assert grudzien.do_sprawdzenia == ()


def test_zasilku_platnika_z_zatwierdzonej_listy_nie_da_sie_usunac(tmp_path, conn, kontekst):
    # DRA za listopad złożona, lista B zatwierdzona, DRA za grudzień jeszcze nie. Bez odmowy lista miałaby 3451,60 zasiłku,
    # którego DRA nie potrąca, a zatwierdzonej listy nie da się już zmienić.
    cfg = _cfg(tmp_path)
    chory, pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst, zasilek=False)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono="2026-12-15", okres="2026-11",
    )
    zasilek_id = _zasilek_za_caly_listopad(cfg, conn, kontekst, chory)
    lista_b, _pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)

    with pytest.raises(NieprawidloweDaneError, match="Lista jest zatwierdzona") as blad:
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)

    assert blad.value.kod == "place.zasilek"
    assert _liczba_zasilkow(conn) == 1
    (wpis,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-12")
    assert not wpis.usuwalny


def test_zasilek_platnika_z_roboczej_listy_usuwa_sie_dopiero_po_pozycji(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    chory, _pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst, zasilek=False)
    zasilek_id = _zasilek_za_caly_listopad(cfg, conn, kontekst, chory)
    _lista_b, pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)

    with pytest.raises(NieprawidloweDaneError, match="pozycja-usun") as blad:
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)
    assert blad.value.kod == "place.zasilek"
    assert _liczba_zasilkow(conn) == 1

    uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja.id)
    uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)
    assert _liczba_zasilkow(conn) == 0


def test_brak_pliku_zlozonej_dra_jest_w_uwadze_pozycji_wyniku_dra_i_nieobecnosciach(tmp_path, conn, kontekst):
    # Zasiłek był w programie przed złożeniem DRA za listopad, a jej pliku nie ma: mogła go już ponieść. DRA za grudzień
    # powstaje i go potrąca, ale program mówi o tym w każdym z trzech miejsc.
    cfg = _cfg(tmp_path)
    chory, pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono="2026-12-15", okres="2026-11",
    )

    lista_b, pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    grudzien = _dra_za_grudzien_z_lista_b(cfg, conn, kontekst, lista_b, pozostali)
    (wpis,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-12")

    assert grudzien.do_zaplaty == Decimal("38501.15")
    zdanie = "DRA za 2026-11 jest złożona, a programowi brakuje złożonego pliku"
    assert any(zdanie in uwaga for uwaga in pozycja.uwagi)
    assert zdanie in uslugi_zus.opis_wyniku_platnika(grudzien)
    assert zdanie in wpis.opis


def test_wpis_i_usuniecie_zasilku_platnika_nie_ruszaja_zlozonego_pliku(tmp_path, conn, kontekst):
    # DRA za listopad złożona z plikiem bez zasiłku, bo zasiłek był na roboczej liście z wypłatą w grudniu.
    cfg = _cfg(tmp_path)
    chory, _pozostali = _chory_caly_listopad_poza_lista_a(cfg, conn, kontekst, zasilek=False)
    pierwszy = _zasilek_za_caly_listopad(cfg, conn, kontekst, chory)
    lista_b, _pozycja = _lista_b_z_zasilkiem(cfg, conn, kontekst, chory)
    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    _zloz_dra(cfg, conn, kontekst, "2026-11", "2026-12-15", listopad.sha256)
    tresc = listopad.sciezka.read_bytes()
    uslugi_place.usun_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_b)

    uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=pierwszy)
    assert listopad.sciezka.read_bytes() == tresc
    drugi = _zasilek_za_caly_listopad(cfg, conn, kontekst, chory)
    assert listopad.sciezka.read_bytes() == tresc
    uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=drugi)

    assert listopad.sciezka.read_bytes() == tresc
    assert not listopad.sciezka.with_name(listopad.sciezka.name + ".nieaktualny").exists()


def test_zasilek_platnika_za_poprzedni_miesiac_nie_blokuje_dra_po_potwierdzeniu_braku_wyplat(tmp_path, conn, kontekst):
    # Zasiłek za cały listopad wypłaci się dopiero w styczniu. W grudniu nie było wypłat: 21 zerowych bloków, pusta RSA.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    _zasilek_za_caly_listopad(cfg, conn, kontekst, umowy[0])
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-11-28", numer="11a/2026",
        pozycje=[(umowa, "5000.00") for umowa in umowy[1:]],
    )
    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert (wynik.liczba_osob, wynik.osob_bez_wyplaty) == (21, 21)
    assert wynik.zasilki_do_potracenia == Decimal("0")
    assert _okresy_rsa(etree.fromstring(wynik.xml)) == []


def test_zasilek_platnika_za_miesiac_dra_wyplacany_pozniej_zostawia_zerowy_blok(tmp_path, conn, kontekst):
    # Chory ma zasiłek płatnika za cały grudzień, a wypłata będzie w styczniu, więc jego RSA jest w DRA za styczeń. DRA za
    # grudzień nie ma ani jego wypłaty, ani przerwy: bez zerowego bloku osoba znikłaby z niej po cichu.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-11-30", numer="11/2026",
        pozycje=[(umowa, "5000.00") for umowa in umowy],
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek(umowy[0], miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-01", okres_do_tekst="2026-12-31"),
    )
    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    assert _okresy_rsa(xml) == []
    assert (wynik.liczba_osob, wynik.osob_bez_wyplaty) == (21, 21)
    assert _pole(_blok_rca(xml, _pesel_nr(1)), "k:B/k:p29") == "0.00"


def test_zasilek_platnika_przez_caly_miesiac_bez_listy_wymaga_potwierdzenia_braku_wyplat(tmp_path, conn, kontekst):
    # W grudniu umowę ma tylko chory: 20 pozostałych skończyło 30.11. Jego zasiłek za cały grudzień wypłaca płatnik, a listy
    # nie ma, więc program nie wie, czy wypłata wypadła w grudniu, i odmawia. Po potwierdzeniu jest zerowy blok, bez RSA.
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    chory = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2025-01-01")
    pozostali = [
        _osoba(cfg, conn, kontekst, nr, obowiazuje_od_tekst="2025-01-01", obowiazuje_do_tekst="2026-11-30")
        for nr in range(2, 22)
    ]
    for miesiac in ["2025-12"] + [f"2026-{m:02d}" for m in range(1, 11)]:
        _lista_z_pozycjami(
            cfg, conn, kontekst, miesiac=miesiac, wyplata=f"{miesiac}-28", numer=miesiac, pozycje=((chory, "5000.00"),)
        )
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-11-30", numer="11/2026",
        pozycje=[(umowa, "5000.00") for umowa in (chory, *pozostali)],
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek(chory, miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-01", okres_do_tekst="2026-12-31"),
    )
    assert conn.execute("SELECT kwota FROM nieobecnosc_zus_rsa").fetchone()[0] is not None

    with pytest.raises(NieprawidloweDaneError, match="potwierdz-brak-wyplat --okres 2026-12") as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_brak_listy"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()

    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-12", kontekst=kontekst)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert (wynik.liczba_osob, wynik.osob_bez_wyplaty) == (1, 1)
    assert wynik.zasilki_do_potracenia == Decimal("0")
    assert _okresy_rsa(etree.fromstring(wynik.xml)) == []


def test_zasilek_dopisany_po_zlozeniu_dra_bez_pliku_da_sie_usunac(tmp_path, conn, kontekst):
    # DRA za listopad złożona, potem jej plik zniknął, a zasiłek dopisano po złożeniu. Złożona DRA nie mogła go nieść, więc
    # pomyłkę wolno usunąć. Program każe sprawdzić deklarację w ePłatniku, bo treści pliku nie zna.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-11-01")
    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-11", kontekst=kontekst)
    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    _zloz_dra(cfg, conn, kontekst, "2026-11", "2027-01-15", listopad.sha256)
    listopad.sciezka.unlink()
    zasilek_id = uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(jan)).id

    (wpis,) = uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, "2026-11")
    assert wpis.usuwalny
    assert "Złożona DRA za 2026-11 nie ma pliku na dysku: sprawdź w ePłatniku" in wpis.po_usunieciu

    uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)
    assert _liczba_zasilkow(conn) == 0


def test_zasilku_dopisanego_przed_odnotowaniem_korekty_bez_pliku_nie_da_sie_usunac(tmp_path, conn, kontekst):
    # Zasiłek dopisano po pierwszym złożeniu, ale przed odnotowaniem korekty, więc korekta mogła go nieść. Pliku nie ma.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-11-01")
    uslugi_zus.potwierdz_brak_wyplat(cfg, conn, "2026-11", kontekst=kontekst)
    listopad = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-11", dzis=DZIS)
    _zloz_dra(cfg, conn, kontekst, "2026-11", "2027-01-15", listopad.sha256)
    zasilek_id = uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(jan)).id
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono="2027-01-20", okres="2026-11",
    )
    listopad.sciezka.unlink()

    with pytest.raises(NieprawidloweDaneError, match="pliku nie ma na dysku") as blad:
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)
    assert blad.value.kod == "place.zasilek"
    assert _liczba_zasilkow(conn) == 1


def _dra_za_grudzien_zlozona_poza_programem(cfg, conn, kontekst) -> tuple[Path, bytes]:
    """Złożenie DRA za grudzień odnotowane bez pliku z programu; na dysku leży plik pod nazwą tej DRA."""
    sciezka = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    tresc = b"<plik DRA za grudzien/>"
    sciezka.write_bytes(tresc)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono="2027-01-15", okres="2026-12",
    )
    return sciezka, tresc


def test_zasilek_platnika_po_zlozeniu_dra_odmawia_bez_zapisu(tmp_path, conn, kontekst):
    # Zasiłek płatnika za listopad zmienia blok V DRA za grudzień. Złożonej deklaracji program nie zmienia, więc odmawia.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    sciezka, tresc = _dra_za_grudzien_zlozona_poza_programem(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError, match="DRA za 2026-12 jest już złożona") as blad:
        uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))

    assert blad.value.kod == "place.zasilek"
    assert _liczba_zasilkow(conn) == 0
    assert sciezka.read_bytes() == tresc


def test_usuniecie_zasilku_platnika_po_zlozeniu_dra_odmawia_bez_zmiany(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    zasilek_id = uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0])).id
    sciezka, tresc = _dra_za_grudzien_zlozona_poza_programem(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError, match="DRA za 2026-12 jest już złożona") as blad:
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)

    assert blad.value.kod == "place.zasilek"
    assert conn.execute("SELECT kwota FROM nieobecnosc_zus_rsa").fetchall() == [("345.16",)]
    assert sciezka.read_bytes() == tresc


def test_zasilek_chorobowy_za_caly_grudzien_zapisuje_31_dni(tmp_path, conn, kontekst):
    # Ręcznie. Grudzień 2026 ma 31 dni, a zasiłek chorobowy liczy się za każdy dzień niezdolności,
    # także wolny od pracy (art. 11 ust. 4 ustawy zasiłkowej). Podstawa 4314,50 zł jak w teście wyżej
    # (12 list po 5000,00 zł brutto, od grudnia 2025 do listopada 2026).
    # Kwota: 4314,50 × 31 × 0,8 / 30 = 3566,6533 → 3566,65 zł.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa, "5000.00") for umowa in umowy])

    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            miesiac_naleznosci="2026-12",
            okres_od_tekst="2026-12-01",
            okres_do_tekst="2026-12-31",
        ),
    )
    assert conn.execute("SELECT liczba_dni, kwota FROM nieobecnosc_zus_rsa").fetchone() == (31, "3566.65")


def test_v02_przelacznik_nie_pobiera_daje_zero_i_v05_bez_wynagrodzenia(tmp_path, conn, kontekst):
    # Ręcznie. Płatnik nie dopisuje wynagrodzenia (pobiera_wynagrodzenie=False, jawnie, mimo true w configu):
    # V.02 = 0,00, V.05 = V.01 = 345,16, IX.02 = 33222,00 + 8154,51 + 2677,50 − 345,16 = 43708,85.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]), pobiera_wynagrodzenie=False
    )
    assert _dziennik_zasilku(conn)["pobiera_wynagrodzenie"] is False
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa, "5000.00") for umowa in umowy])

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p1") == "345.16"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p2") == "0.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p5") == "345.16"
    assert uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, "2026-12", DZIS) == Decimal("43708.85")


def test_v02_bez_klucza_w_configu_odmawia_przy_platniku_wyplacajacym_zasilek(tmp_path, conn, kontekst):
    # Brak `[zus] platnik_pobiera_wynagrodzenie` przy zasiłku płatnika: odmowa z nazwą klucza, bez wiersza.
    cfg = _cfg(tmp_path, pobiera=None)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    with pytest.raises(KonfiguracjaError, match="platnik_pobiera_wynagrodzenie") as blad:
        uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
    assert blad.value.kod == "konfiguracja.zus_pobiera_wynagrodzenie_brak"
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0


def test_v02_jedna_decyzja_za_miesiac_odmawia_zasilku_z_inna(tmp_path, conn, kontekst):
    # Pierwszy zasiłek za listopad idzie z configu (true). Drugi tego samego miesiąca z false odmawia,
    # bo wynagrodzenie (V.02) jest jedną decyzją za cały miesiąc. Wiersz nie powstaje.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0]))
    with pytest.raises(NieprawidloweDaneError, match="inną decyzją"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(umowy[0], okres_od_tekst="2026-11-10", okres_do_tekst="2026-11-11"),
            pobiera_wynagrodzenie=False,
        )
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 1


def test_platnik_powyzej_20_zasilek_wypadkowy_314_w_dra_jako_v03_z_xsd(tmp_path, conn, kontekst):
    # Ręcznie. Podstawa 4314,50 (jak w teście zasiłku chorobowego, 12 list po 5000,00 brutto).
    # Zasiłek wypadkowy 3 dni (2–4.11.2026), 100 % podstawy (art. 9 ust. 1 ustawy wypadkowej):
    # 4314,50 × 3 × 1,00 / 30 = 431,45. DRA: V.01 = 0,00 (brak chorobowego), V.02 = 0,00 (art. 3 ust. 2
    # u.s.u.s. dotyczy tylko chorobowego, więc 314 nie ma wynagrodzenia płatnika), V.03 = 431,45, V.05 = 431,45.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowy[0], kod_swiadczenia="314"))
    assert conn.execute("SELECT liczba_dni, kwota FROM nieobecnosc_zus_rsa").fetchone() == (3, "431.45")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa, "5000.00") for umowa in umowy])

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p1") == "0.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p2") == "0.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p3") == "431.45"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p5") == "431.45"
    bloki_rsa = xml.xpath("/k:KEDU/k:ZUSRSA/k:III", namespaces=NS)
    assert len(bloki_rsa) == 1
    assert _pole(bloki_rsa[0], "k:B/k:p2") == "314"
    assert _pole(bloki_rsa[0], "k:B/k:p5") == "3"
    assert _pole(bloki_rsa[0], "k:B/k:p6") == "431.45"
    assert wynik.zasilki_do_potracenia == Decimal("431.45")
    # IX.02 ręcznie: IV.37 33222,00 + VI.07 8154,51 + VII.03 2677,50 (105000 × 2,55 %) − V.05 431,45 = 43622,56.
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VII/k:p3") == "2677.50"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "43622.56"
    assert wynik.do_zaplaty == Decimal("43622.56")


def test_v05_obejmuje_zasilki_wypadkowe_v03():
    # Poradnik DRA, blok V: V.05 = p. 01 + p. 02 + p. 03 + p. 04. Zasiłek chorobowy 345,16 zł (V.01, bez V.02)
    # plus wypadkowy 431,45 zł (V.03, 3 dni przy 4314,50 zł i 100 %): 345,16 + 431,45 = 776,61 zł.
    dane = kedu_platnika.DaneDraRca(
        okres="2026-11",
        nip=NIP_TESTOWY,
        regon=None,
        nazwa_skrocona="Testowa",
        platnik_osoba=None,
        stopa_wypadkowa="1.67",
        fp_fs=Decimal("0.00"),
        fgsp=Decimal("0.00"),
        osoby=(),
        data_wypelnienia=DZIS,
        producent="Test",
        symbol="TEST",
        wersja="0",
        termin_przesylania="6",
        fep=Decimal("0.00"),
        liczba_pracownikow_fep=0,
        zasilki_z_ubezpieczenia_chorobowego=Decimal("345.16"),
        wynagrodzenie_od_zasilkow=Decimal("0.00"),
        zasilki_wypadkowe=Decimal("431.45"),
    )
    assert kedu_platnika.suma_v05(dane) == Decimal("776.61")


def test_zasilki_wieksze_niz_skladki_odmawiaja_bez_zwrotu_z_zus():
    # IX.01 (zwrot z ZUS) nie jest obsługiwany: nadwyżka zasiłków nad składkami to odmowa, nie ujemne IX.02.
    dane = kedu_platnika.DaneDraRca(
        okres="2026-11",
        nip=NIP_TESTOWY,
        regon=None,
        nazwa_skrocona="Testowa",
        platnik_osoba=None,
        stopa_wypadkowa="1.67",
        fp_fs=Decimal("0.00"),
        fgsp=Decimal("0.00"),
        osoby=(),
        data_wypelnienia=DZIS,
        producent="Test",
        symbol="TEST",
        wersja="0",
        termin_przesylania="6",
        fep=Decimal("0.00"),
        liczba_pracownikow_fep=0,
        zasilki_z_ubezpieczenia_chorobowego=Decimal("100.00"),
        wynagrodzenie_od_zasilkow=Decimal("0.10"),
    )
    with pytest.raises(NieprawidloweDaneError, match="Zwrot z ZUS") as blad:
        kedu_platnika.kwota_do_zaplaty(dane)
    assert blad.value.kod == "zus.dra_rca_zasilki_nadwyzka"


def _wlasciciel_kwiecien(roczna: kedu_platnika.RocznaSkladkaWlasciciela | None) -> kedu_platnika.OsobaRca:
    # Właściciel 05 10 00 na pełnym ZUS, podstawa 5652,00 (jak `_wlasciciel_jdg`). Ręcznie: ub. emerytalne
    # 1103,27 + rentowe 452,16 + chorobowe 138,47 + wypadkowe 94,39 = 1788,29; zdrowotna 9 % × 4806,00 = 432,54.
    return kedu_platnika.OsobaRca(
        nazwisko="TESTOWY",
        imie="JAN",
        pesel=PESEL_WLASCICIEL,
        kod_tytulu="051000",
        wymiar=None,
        podstawa_emerytalna=Decimal("5652.00"),
        podstawa_chorobowa=Decimal("5652.00"),
        podstawa_wypadkowa=Decimal("5652.00"),
        emerytalne_ub=Decimal("1103.27"),
        rentowe_ub=Decimal("452.16"),
        chorobowe_ub=Decimal("138.47"),
        emerytalne_pl=Decimal("0.00"),
        rentowe_pl=Decimal("0.00"),
        wypadkowe_pl=Decimal("0.00"),
        wypadkowe_ub=Decimal("94.39"),
        podstawa_zdrowotna=Decimal("4806.00"),
        zdrowotna=Decimal("432.54"),
        roczna=roczna,
    )


def _dane_jdg_kwiecien(roczna: kedu_platnika.RocznaSkladkaWlasciciela | None) -> kedu_platnika.DaneDraRca:
    return kedu_platnika.DaneDraRca(
        okres="2026-04",
        nip=NIP_TESTOWY,
        regon=None,
        nazwa_skrocona="Testowa",
        platnik_osoba=kedu_platnika.PlatnikOsoba(
            pesel=PESEL_WLASCICIEL, nazwisko="Testowy", imie="Jan", data_urodzenia=DATA_URODZENIA_WLASCICIELA
        ),
        stopa_wypadkowa="1.67",
        fp_fs=Decimal("138.47"),
        fgsp=Decimal("0.00"),
        osoby=(_wlasciciel_kwiecien(roczna),),
        data_wypelnienia=DZIS,
        producent="Test",
        symbol="TEST",
        wersja="0",
        termin_przesylania="6",
        fep=Decimal("0.00"),
        liczba_pracownikow_fep=0,
        zasilki_z_ubezpieczenia_chorobowego=Decimal("0.00"),
        wynagrodzenie_od_zasilkow=Decimal("0.00"),
    )


def test_kwiecien_jdg_iii_f_przechodzi_xsd_i_sumy_policzone_recznie():
    # Rozliczenie za rok 2025 (rok składkowy 01.02.2025–31.01.2026), liniowy, bez zbycia: dochód 60000,00,
    # składka roczna 2940,00 (4,9 % × 60000,00), suma miesięcznych 2000,00, więc dopłata 940,00.
    # VI.02 = 432,54 + 940,00 = 1372,54; IX.02 = IV.37 1788,29 + VI.07 1372,54 + VII.03 138,47 = 3299,30.
    roczna = kedu_platnika.RocznaSkladkaWlasciciela(
        rok=2025,
        dochod=Decimal("60000.00"),
        podstawa=Decimal("60000.00"),
        skladka_roczna=Decimal("2940.00"),
        suma_miesiecznych=Decimal("2000.00"),
        zbycie_wliczone=False,
        forma="liniowy",
    )
    dane = _dane_jdg_kwiecien(roczna)
    xml = etree.fromstring(kedu_platnika.buduj_xml(dane, katalog_xsd=KATALOG_XSD))

    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p1") == "2025"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p13") == "true"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p14") == "60000.00"
    assert xml.xpath("/k:KEDU/k:ZUSRCA/k:III/k:F/k:p15", namespaces=NS) == []  # zbycie nie wliczone
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p16") == "60000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p17") == "2940.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p18") == "2000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p19") == "940.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p28") == "940.00"
    assert xml.xpath("/k:KEDU/k:ZUSDRA/k:XII", namespaces=NS) == []  # JDG z pracownikiem: nie blok XII

    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "1788.29"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "1372.54"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p7") == "1372.54"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VII/k:p3") == "138.47"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "3299.30"
    assert kedu_platnika.kwota_do_zaplaty(dane) == Decimal("3299.30")
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:C/k:p4") == "432.54"  # składka za miesiąc, bez dopłaty


def test_skala_kwiecien_iii_f_z_doplata_skali_i_vi_02_powiekszony():
    # Forma skali (werdykt C086#1): roczna podstawa 120 000,00, składka 9 % = 10 800,00, suma miesięcznych
    # 10 000,00, dopłata 800,00. III.F: p4 forma skali, p5 dochód, p8 podstawa, p9 składka, p10 suma, p11 dopłata,
    # p28 łączna dopłata; bez p13 (pole liniowego). VI.02 = 432,54 + 800,00 = 1232,54;
    # IX.02 = 1788,29 + 1232,54 + 138,47 = 3159,30.
    roczna = kedu_platnika.RocznaSkladkaWlasciciela(
        rok=2025,
        dochod=Decimal("120000.00"),
        podstawa=Decimal("120000.00"),
        skladka_roczna=Decimal("10800.00"),
        suma_miesiecznych=Decimal("10000.00"),
        zbycie_wliczone=False,
        forma="skala",
    )
    dane = _dane_jdg_kwiecien(roczna)
    xml = etree.fromstring(kedu_platnika.buduj_xml(dane, katalog_xsd=KATALOG_XSD))

    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p4") == "true"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p5") == "120000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p8") == "120000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p9") == "10800.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p10") == "10000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p11") == "800.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p28") == "800.00"
    for pole in ("p13", "p14", "p17", "p18", "p19", "p20", "p29"):
        assert xml.xpath(f"/k:KEDU/k:ZUSRCA/k:III/k:F/k:{pole}", namespaces=NS) == [], pole
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:C/k:p4") == "432.54"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "1232.54"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "3159.30"


def test_zwrot_rocznego_rozliczenia_idzie_do_iii_f_p20_p29():
    # Suma miesięcznych 5190,00 > składka roczna 2940,00: nadpłata 2250,00 w bloku III.F (p20, p29), bez p19 i p28.
    # Poradnik ZUS DRA (przypis 18): jedna kwota, do zwrotu (p. 29). Przypis 8: ZUS zalicza nadpłatę z urzędu, więc
    # VI.02 i IX.02 zostają jak za samą składkę za kwiecień: VI.02 = 432,54; IX.02 = 1788,29 + 432,54 + 138,47 = 2359,30.
    roczna = kedu_platnika.RocznaSkladkaWlasciciela(
        rok=2025,
        dochod=Decimal("60000.00"),
        podstawa=Decimal("60000.00"),
        skladka_roczna=Decimal("2940.00"),
        suma_miesiecznych=Decimal("5190.00"),
        zbycie_wliczone=False,
        forma="liniowy",
    )
    dane = _dane_jdg_kwiecien(roczna)
    xml = etree.fromstring(kedu_platnika.buduj_xml(dane, katalog_xsd=KATALOG_XSD))

    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p20") == "2250.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p29") == "2250.00"
    assert xml.xpath("/k:KEDU/k:ZUSRCA/k:III/k:F/k:p19", namespaces=NS) == []
    assert xml.xpath("/k:KEDU/k:ZUSRCA/k:III/k:F/k:p28", namespaces=NS) == []
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "432.54"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "2359.30"
    assert kedu_platnika.kwota_do_zaplaty(dane) == Decimal("2359.30")


def _profil_liniowy(conn: sqlite3.Connection, od: date = date(2025, 1, 1)) -> None:
    """Profil liniowy bez odmowy `podatki.brak_profilu` przy liczeniu składek."""
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )


def _wlasciciel_zbieg_od_2025(conn: sqlite3.Connection) -> None:
    """Właściciel 05 10 00 od 1.01.2025 z zakresem wyłącznie zdrowotnym (zbieg z etatem, `tryb_skladek_w_miesiacu`):
    bez składek społecznych i FP/FS z działalności, więc IV.37 i VII.03 nioszą tylko pracowniczkę. Składka
    zdrowotna właściciela liczy się jak zawsze z dochodu poprzedniego miesiąca (tu 0, czyli minimum 432,54)."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIEL, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("zdrowotne",),
        podstawa_deklarowana=None,
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2025-01", miesiac_do=None, kwota=Decimal("5000.00")
    )


def test_jdg_kwiecien_z_pracownica_zwrot_z_ksiegi_2025_bez_atrapy(tmp_path, conn, kontekst):
    # Bez monkeypatch: roczne rozliczenie liczy `rozliczenie_roczne_skladki` z księgi 2025 w bazie testowej
    # (`zasiej_ksiege_2025_z_nadplata`: dochód 60000,00, miesięcy 5000,00 po 12). Ręcznie:
    # III.F p16 = 60000,00 (większa z dochodu i minimum 41994,00 = 12 × 3499,50), p17 = 3779,46, p18 = 3779,52, p20 = p29 = 0,06.
    # Miesięczne kwoty jak w `test_jdg_kwiecien_z_pracownica_iii_f_w_dra_platnika`, ale bez składek właściciela (zbieg):
    # IV.37 = Anna 1898,40; VI.07 = 432,54 (właściciel) + 465,97 (Anna) = 898,51; VII.03 = 147,00 + 6,00 = 153,00;
    # IX.02 = 1898,40 + 898,51 + 153,00 = 2949,91. Nadpłata nie zmienia VI ani IX (poradnik ZUS DRA, przypis 8).
    cfg = _cfg(tmp_path, forma="jdg", rozpoczecie=date(2025, 1, 1))
    _wlasciciel_zbieg_od_2025(conn)
    zasiej_ksiege_2025_z_nadplata(conn)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-03", [(umowa_id, "6000.00")])

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-04", dzis=DZIS)

    assert wynik.liczba_osob == 2
    assert wynik.skladki_spoleczne == Decimal("1898.40")
    assert wynik.zdrowotna == Decimal("898.51")
    assert wynik.doplata_roczna == Decimal("0.00")
    assert wynik.zwrot_roczny == Decimal("0.06")
    assert wynik.fp_fs_fgsp == Decimal("153.00")
    assert wynik.ix02 == Decimal("2949.91")

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "898.51"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "2949.91"
    assert xml.xpath("/k:KEDU/k:ZUSDRA/k:XII", namespaces=NS) == []
    wlasciciel = _blok_rca(xml, PESEL_WLASCICIEL)
    assert _pole(wlasciciel, "k:F/k:p1") == "2025"
    assert _pole(wlasciciel, "k:F/k:p14") == "60000.00"
    assert _pole(wlasciciel, "k:F/k:p16") == "60000.00"
    assert _pole(wlasciciel, "k:F/k:p17") == "3779.46"
    assert _pole(wlasciciel, "k:F/k:p18") == "3779.52"
    assert _pole(wlasciciel, "k:F/k:p20") == "0.06"
    assert _pole(wlasciciel, "k:F/k:p29") == "0.06"
    assert wlasciciel.xpath("k:F/k:p19", namespaces=NS) == []
    assert wlasciciel.xpath("k:F/k:p28", namespaces=NS) == []


def _rozliczenie_2025_doplata() -> skladka_roczna.RozliczenieRoczneSkladki:
    # Rozliczenie za rok składkowy 2025 podstawione zamiast księgi 2025 (fixture, nie wynik `wylicz`).
    # Dochód 40000,00; minimum roczne 41994,00 (75 % minimalnego wynagrodzenia × 12) wygrywa: 9 % × 41994,00
    # = 3779,46 > 4,9 % × 40000,00 = 1960,00. Suma miesięcznych 3000,00: dopłata 779,46.
    return skladka_roczna.RozliczenieRoczneSkladki(
        rok_skladkowy=2025,
        okres_od=date(2025, 2, 1),
        okres_do=date(2026, 1, 31),
        miesiace=(),
        suma_skladek_naleznych=Decimal("3000.00"),
        suma_skladek_zaplaconych=Decimal("3000.00"),
        rok_dochodu=2025,
        roczna_podstawa=Decimal("40000.00"),
        skladki_spoleczne_odliczone=Decimal("0.00"),
        przychod_zbycia_majatku=Decimal("0.00"),
        koszt_zbycia_majatku=Decimal("0.00"),
        zbycie_wliczone=False,
        miesiecy_podlegania_w_roku_dochodu=12,
        minimalna_roczna_podstawa=Decimal("41994.00"),
        skladka_od_dochodu=Decimal("1960.00"),
        skladka_od_minimum=Decimal("3779.46"),
        skladka_roczna=Decimal("3779.46"),
        roznica=Decimal("-779.46"),
        miesiecy_podlegania_w_roku_skladkowym=12,
        skladka_roczna_wariant_zus=Decimal("3779.46"),
        wersja_regul="test",
        forma_roku="liniowy",
    )


def _podstaw_rozliczenie_roczne(monkeypatch: pytest.MonkeyPatch) -> None:
    rozliczenie = _rozliczenie_2025_doplata()
    monkeypatch.setattr(uslugi_podatki, "rozliczenie_roczne_skladki", lambda *_, **__: rozliczenie)


def test_jdg_kwiecien_z_pracownica_iii_f_w_dra_platnika(tmp_path, conn, kontekst, monkeypatch):
    _profil_liniowy(conn)
    # Kwiecień 2026: lista za marzec (wypłata 10.04.2026), Anna 6000,00 jak w grudniu. Ręcznie, kwoty
    # miesięczne jak w `test_jdg_z_pracownikiem_wlasciciel_w_tej_samej_dra`: IV.37 = 1788,29 + 1898,40 = 3686,69;
    # VI.07 miesięczne = 432,54 + 465,97 = 898,51; VII.03 = 138,47 + 147,00 + 6,00 = 291,47.
    # Dopłata z rocznego rozliczenia 779,46 wchodzi do VI.02, VI.07 i IX.02: VI.07 = 898,51 + 779,46 = 1677,97;
    # IX.02 = 3686,69 + 1677,97 + 291,47 = 5656,13.
    # Scena: JDG od 1.01.2025, bo roczne rozliczenie za 2025 istnieje tylko dla działalności w tym roku
    # (warunek w `_roczne_rozliczenie_wlasciciela`); przy starcie 1.01.2026 dopłaty nie ma.
    cfg = _cfg(tmp_path, forma="jdg", rozpoczecie=date(2025, 1, 1))
    _wlasciciel_jdg(conn, od=date(2025, 1, 1))
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-03", [(umowa_id, "6000.00")])
    _podstaw_rozliczenie_roczne(monkeypatch)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-04", dzis=DZIS)

    assert wynik.liczba_osob == 2
    assert wynik.skladki_spoleczne == Decimal("3686.69")
    assert wynik.zdrowotna == Decimal("1677.97")
    assert wynik.doplata_roczna == Decimal("779.46")
    assert wynik.fp_fs_fgsp == Decimal("291.47")
    assert wynik.ix02 == Decimal("5656.13")

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "1677.97"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "5656.13"
    assert xml.xpath("/k:KEDU/k:ZUSDRA/k:XII", namespaces=NS) == []
    wlasciciel = _blok_rca(xml, PESEL_WLASCICIEL)
    assert _pole(wlasciciel, "k:B/k:p1/k:p1") == "0510"
    assert _pole(wlasciciel, "k:F/k:p1") == "2025"
    assert _pole(wlasciciel, "k:F/k:p13") == "true"
    assert _pole(wlasciciel, "k:F/k:p14") == "40000.00"
    assert _pole(wlasciciel, "k:F/k:p16") == "41994.00"
    assert _pole(wlasciciel, "k:F/k:p17") == "3779.46"
    assert _pole(wlasciciel, "k:F/k:p18") == "3000.00"
    assert _pole(wlasciciel, "k:F/k:p19") == "779.46"
    assert _pole(wlasciciel, "k:F/k:p28") == "779.46"
    assert wlasciciel.xpath("k:F/k:p15", namespaces=NS) == []
    anna = _blok_rca(xml, PESEL_PRACOWNIK)
    assert anna.xpath("k:F", namespaces=NS) == []  # roczne rozliczenie tylko u właściciela


def test_jdg_kwiecien_z_pracownikiem_reczny_wpis_dra_wlasciciela_odmawia(tmp_path, conn, kontekst):
    # Ten sam predykat co w innych miesiącach: płatnik z osobami składa DRA płatnika (z III.F), a ręczny
    # wpis nie sprawdza pliku i nie ujmuje V.02, więc za kwiecień odmawia tak samo jak za grudzień.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")

    with pytest.raises(NieprawidloweDaneError) as blad:
        polecenia.odnotuj_zlozenie(
            cfg, conn, kontekst=kontekst,
            **dict(_reczny_wpis_zus_dra(), okres="2026-04", zlozono="2026-05-18"),
        )
    assert blad.value.kod == "zus.dra_platnika_inna_droga"
    assert conn.execute(
        "SELECT COUNT(*) FROM zlozenie WHERE kanal = 'zus_dra' AND okres = '2026-04'"
    ).fetchone()[0] == 0


def test_jdg_bez_pracownikow_kwiecien_reczny_wpis_dra_wlasciciela_przechodzi(tmp_path, conn, kontekst):
    # Ręczny wpis odnotowuje złożoną DRA bez budowania pliku, więc działa również bez osób zgłoszonych (tam kwiecień buduje blok XII w `zus dra-kedu`).
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)

    polecenia.odnotuj_zlozenie(
        cfg, conn, kontekst=kontekst,
        **dict(_reczny_wpis_zus_dra(), okres="2026-04", zlozono="2026-05-18"),
    )

    assert conn.execute(
        "SELECT COUNT(*) FROM zlozenie WHERE kanal = 'zus_dra' AND okres = '2026-04'"
    ).fetchone()[0] == 1


def _pesel_pracownika(nr: int) -> str:
    """PESEL z poprawną cyfrą kontrolną: osoba urodzona 1990-01-01, numer porządkowy `nr`."""
    cyfry = [int(c) for c in f"900101{nr:04d}"]
    wagi = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
    kontrola = (10 - sum(w * c for w, c in zip(wagi, cyfry)) % 10) % 10
    return "".join(map(str, cyfry)) + str(kontrola)


def _pracownicy_bez_listy(cfg, conn, kontekst, ilu: int) -> list[tuple[int, str]]:
    return [
        (
            _umowa(
                cfg, conn, kontekst, imie=f"Pracownik{nr}", nazwisko="Testowy",
                pesel=_pesel_pracownika(nr),
            ),
            "6000.00",
        )
        for nr in range(1, ilu + 1)
    ]


def test_jdg_z_dziewiecioma_pracownikami_wypadkowa_wlasciciela_wg_stopy_z_zawiadomienia(
    tmp_path, conn, kontekst
):
    _profil_liniowy(conn)
    # Dziewięciu pracowników i właściciel to 10 ubezpieczonych (art. 28 ust. 2 ustawy wypadkowej), więc
    # stopa 1,20 % z kartoteki. Ręcznie: 5652,00 × 1,20 % = 67,824, czyli 67,82 zł (przy 1,67 % byłoby 94,39 zł).
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _stopa(cfg, conn, kontekst, stopa_tekst="1,20")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", _pracownicy_bez_listy(cfg, conn, kontekst, 9))

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.liczba_osob == 10
    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:III/k:p3") == "1.20"
    assert _pole(_blok_rca(xml, PESEL_WLASCICIEL), "k:B/k:p10") == "67.82"


def test_jdg_z_osmioma_pracownikami_wypadkowa_wlasciciela_zostaje_przy_1_67(tmp_path, conn, kontekst):
    # Ośmiu pracowników i właściciel to 9 ubezpieczonych: art. 28 ust. 1 daje stawkę zryczałtowaną, więc
    # stopa z kartoteki nie zmienia składki właściciela. Ręcznie: 5652,00 × 1,67 % = 94,3884, czyli 94,39 zł.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _stopa(cfg, conn, kontekst, stopa_tekst="1,20")
    _pracownicy_bez_listy(cfg, conn, kontekst, 8)

    wynik = skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")

    assert wynik.wypadkowe == Decimal("94.39")


def test_jdg_z_dziewiecioma_pracownikami_bez_stopy_w_kartotece_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _pracownicy_bez_listy(cfg, conn, kontekst, 9)

    with pytest.raises(PodatkiError, match="Program nie zgaduje stopy") as blad:
        skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12")
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def test_roczne_rozliczenie_bez_dzialalnosci_w_roku_skladkowym_to_brak(tmp_path, conn):
    # JDG od 1.03.2027 nie ma roku składkowego 2026 do rozliczenia, więc kwiecień 2027 idzie bez bloku XII.
    cfg = _cfg(tmp_path, forma="jdg", rozpoczecie=date(2027, 3, 1))
    assert uslugi_zus._roczne_rozliczenie_wlasciciela(cfg, conn, "2027-04", DZIS) is None


def _wlasciciel_zbieg_z_ulga_2025(conn: sqlite3.Connection, kod: str) -> None:
    """Właściciel na zbiegu z etatem (zakres zdrowotny, etat 5000,00 od 1.01.2025) z kodem tytułu `kod` i ulgą zapisaną
    tak jak `podatki ulga-skladkowa`. Ulga na start trwa 6 miesięcy (art. 18 ust. 1 ustawy Prawo przedsiębiorców), więc
    okres 05 40 00 kończy się 30.06.2025, a od 1.07.2025 jest 05 10 00 na zbiegu. Preferencyjne (24 miesiące) i Mały ZUS Plus
    idą przez cały 2025 rok, bez końca okresu."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIEL, rola="wlasciciel"
    )
    if kod == "054000":
        okres = podatki_ubezpieczenie.zapisz_okres(
            conn, ubezpieczony_id=uid, kod_tytulu=kod, obowiazuje_od=date(2025, 1, 1),
            obowiazuje_do=date(2025, 6, 30), podstawa_zdrowotnej="dochod", podstawa_deklarowana=None,
            zakres_skladek=("zdrowotne",),
        )
        podatki_ubezpieczenie.zapisz_ulge(
            conn, okres_ubezpieczenia_id=okres, rodzaj="ulga_na_start", obowiazuje_od=date(2025, 1, 1),
            obowiazuje_do=date(2025, 6, 30), podstawa_prawna="art. 18 ust. 1 ustawy Prawo przedsiębiorców",
            byly_pracodawca=False, data_rozpoczecia=date(2025, 1, 1),
        )
        podatki_ubezpieczenie.zapisz_okres(
            conn, ubezpieczony_id=uid, kod_tytulu="051000", obowiazuje_od=date(2025, 7, 1),
            obowiazuje_do=None, podstawa_zdrowotnej="dochod", podstawa_deklarowana=None,
            zakres_skladek=("zdrowotne",),
        )
    else:
        okres = podatki_ubezpieczenie.zapisz_okres(
            conn, ubezpieczony_id=uid, kod_tytulu=kod, obowiazuje_od=date(2025, 1, 1), obowiazuje_do=None,
            podstawa_zdrowotnej="dochod", podstawa_deklarowana=None, zakres_skladek=("zdrowotne",),
        )
        if kod == "057000":
            podatki_ubezpieczenie.zapisz_ulge(
                conn, okres_ubezpieczenia_id=okres, rodzaj="preferencyjne_skladki", obowiazuje_od=date(2025, 1, 1),
                obowiazuje_do=None, podstawa_prawna="art. 18a ust. 1 ustawy o systemie ubezpieczeń społecznych",
                byly_pracodawca=False, data_rozpoczecia=date(2025, 1, 1),
            )
        else:
            podatki_ubezpieczenie.zapisz_ulge(
                conn, okres_ubezpieczenia_id=okres, rodzaj="maly_zus_plus", obowiazuje_od=date(2025, 1, 1),
                obowiazuje_do=None, podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń społecznych",
            )
            # Podstawa Małego ZUS Plus idzie na rok kalendarzowy (art. 18c ust. 3): styczeń 2026 w roku składkowym 2025/2026 potrzebuje podstawy na 2026.
            for rok in (2025, 2026):
                podatki_ubezpieczenie.zapisz_podstawe_mzp(
                    conn, ubezpieczony_id=uid, rok=rok, kwota=Decimal("2465.76")
                )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2025-01", miesiac_do=None, kwota=Decimal("5000.00")
    )
    conn.commit()


# Baza trzyma kod tytułu w postaci kanonicznej (sześć cyfr, bez spacji, `kody_tytulu.znormalizuj`), a `05 40 00` to
# tylko zapis do czytania. Parametr musi być kanoniczny, inaczej CHECK w migracji 0026 odrzuci zapis.
@pytest.mark.parametrize("kod", ["054000", "057000", "059000"])
def test_roczne_rozliczenie_zdrowotnej_z_dzialalnosci_nie_odmawia_przez_kod(tmp_path, conn, kontekst, kod):
    # Ulga na start (05 40), preferencyjne (05 70) i Mały ZUS Plus (05 90) płacą zdrowotną z działalności, więc kod
    # tytułu nie jest powodem odmowy. Kwoty czyta księga 2025 z kartoteki zbiegu tego testu, a nie kod, więc wynik jest ten
    # sam co w `test_jdg_kwiecien_z_pracownica_zwrot_z_ksiegi_2025_bez_atrapy`. Test pilnuje odmowy, nie kwot DRA dla tych kodów.
    # Ręcznie: dochód 60 000,00 zł; minimum 12 × 3 499,50 = 41 994,00 zł; składka roczna = max(4,9 % × 60 000,00 = 2 940,00;
    # 9 % × 41 994,00 = 3 779,46) = 3 779,46 zł.
    cfg = _cfg(tmp_path, forma="jdg", rozpoczecie=date(2025, 1, 1))
    _wlasciciel_zbieg_z_ulga_2025(conn, kod)
    zasiej_ksiege_2025_z_nadplata(conn)
    _stopa(cfg, conn, kontekst)

    wynik = uslugi_zus._roczne_rozliczenie_wlasciciela(cfg, conn, "2026-04", DZIS)

    assert wynik.rok == 2025
    assert wynik.dochod == Decimal("60000.00")
    assert wynik.skladka_roczna == Decimal("3779.46")


def test_roczne_rozliczenie_przy_zbiegu_ze_wspolnikiem_liczy_z_okresu_jdg(tmp_path, conn, kontekst):
    # Wspólnik (05 43 00) od 1.04.2026 w kwietniowej DRA właściciela: tryb miesiąca to 054300, ale roczne rozliczenie
    # składki z działalności (rok 2025) bierze kod z okresu JDG 05 10 00. Dawna odmowa `zus.dra_rca_roczne_kod` wynikała
    # z kodu miesiąca. Kwoty jak w `test_roczne_rozliczenie_zdrowotnej_z_dzialalnosci_nie_odmawia_przez_kod`:
    # dochód 60 000,00 zł; składka roczna 3 779,46 zł.
    cfg = _cfg(tmp_path, forma="jdg", rozpoczecie=date(2025, 1, 1))
    _wlasciciel_zbieg_od_2025(conn)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 4, 1), obowiazuje_do=None, tytul_skladek="wspolnik"
    )
    zasiej_ksiege_2025_z_nadplata(conn)
    _stopa(cfg, conn, kontekst)

    wynik = uslugi_zus._roczne_rozliczenie_wlasciciela(cfg, conn, "2026-04", DZIS)

    assert wynik.rok == 2025
    assert wynik.dochod == Decimal("60000.00")
    assert wynik.skladka_roczna == Decimal("3779.46")


def test_roczne_rozliczenie_bez_okresu_jdg_w_roku_odmawia(tmp_path, conn):
    # Właściciel działa od 1.01.2025 (rok składkowy 2025/2026 ma działalność), ale nie ma żadnego okresu ubezpieczenia:
    # nie wiadomo, który kod tytułu wpisać, więc program odmawia. Start 1.01.2026 nie testuje tej odmowy, bo
    # `_roczne_rozliczenie_wlasciciela` uznaje, że za 2025 nie było działalności.
    cfg = _cfg(tmp_path, forma="jdg", rozpoczecie=date(2025, 1, 1))
    _profil_liniowy(conn)
    podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIEL, rola="wlasciciel"
    )
    conn.commit()
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus._roczne_rozliczenie_wlasciciela(cfg, conn, "2026-04", DZIS)
    assert blad.value.kod == "zus.dra_rca_roczne_kod"


NAZWA_SPOLKI_CYWILNEJ = "PRZYKLAD SP CYWILNA"


def test_spolka_cywilna_dra_platnikiem_jest_spolka_bez_osoby_fizycznej(tmp_path, conn, kontekst):
    """Spółka cywilna nie ma osobowości prawnej, ale płatnikiem składek jest ona sama: II.p6 niesie
    nazwę skróconą spółki, a II.p3 i p7–p9 (osoba fizyczna) zostają puste. Składek wspólników w pliku nie
    ma, więc sumy są takie jak dla samych pracowników i zleceniobiorców z listy."""
    cfg = _cfg(tmp_path, forma="sp_cywilna", nazwa=NAZWA_SPOLKI_CYWILNEJ)
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:II/k:p6") == NAZWA_SPOLKI_CYWILNEJ
    for pole in ("p3", "p7", "p8", "p9"):
        assert xml.xpath(f"/k:KEDU/k:ZUSDRA/k:II/k:{pole}", namespaces=NS) == []
    kody = sorted(
        "".join(b.xpath(f"string(k:B/k:p1/k:{czesc})", namespaces=NS) for czesc in ("p1", "p2", "p3"))
        for b in xml.xpath("/k:KEDU/k:ZUSRCA/k:III", namespaces=NS)
    )
    # Trzy osoby z listy i żadnego bloku właściciela (kod 05 10 00 nie występuje w pliku spółki).
    assert kody == ["011000", "041100", "225000"]
    assert wynik.skladki_spoleczne == Decimal("2774.10")  # IV.37, bez składek wspólników
    assert wynik.do_zaplaty == Decimal("3815.67")  # IX.02


def test_spolka_cywilna_bez_nazwy_skroconej_odmowa_bez_pliku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="sp_cywilna", nazwa=None)
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst)

    with pytest.raises(KonfiguracjaError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert blad.value.kod == "konfiguracja.zus_nazwa_skrocona_brak"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_spolka_cywilna_nie_dostaje_dra_wlasciciela_bo_nie_placi_skladek_za_siebie(tmp_path, conn):
    """DRA właściciela (`dra_kedu`) to składki JDG za siebie. Spółka cywilna ich nie płaci, więc
    odmowa idzie przed zapisem pliku, z kodem bramy księgi podatkowej spółki."""
    cfg = _cfg(tmp_path, forma="sp_cywilna", nazwa=NAZWA_SPOLKI_CYWILNEJ)

    with pytest.raises(KonfiguracjaError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-12", dzis=DZIS)

    assert blad.value.kod == "konfiguracja.forma_prawna_bez_pit_spolki"
    assert not uslugi_zus.sciezka_pliku(cfg, "2026-12").exists()


def test_spolka_cywilna_platnosci_maja_dra_platnika_bez_pit(tmp_path, conn, kontekst):
    """Krok 6 spółki cywilnej niesie DRA płatnika z zatwierdzonej listy (tak jak spółka z o.o.),
    a nie PIT-36L ani składkę zdrowotną wspólnika."""
    cfg = _cfg(tmp_path, forma="sp_cywilna", nazwa=NAZWA_SPOLKI_CYWILNEJ)
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst)

    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-12", dzisiaj=DZIS)

    rodzaje = [p.rodzaj for p in wynik.pozycje]
    assert wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA in rodzaje
    assert wplaty.RODZAJ_ZALICZKA_PIT not in rodzaje
    assert wplaty.RODZAJ_SKLADKA_ZDROWOTNA not in rodzaje



# --- RCA cz. II (ZUSRCA2): właściciel JDG na Małym ZUS Plus, płatnik zgłasza osoby ---

ZAKRES_MZP = ("emerytalne", "rentowe", "chorobowe", "wypadkowe")
PODSTAWA_MZP_RCA = "2465.76"


def _wlasciciel_mzp(conn: sqlite3.Connection) -> None:
    """Właściciel 05 90 00 od 1.11.2024 (61 dni w roku przed ulgą, art. 18c ust. 11 pkt 3) z zakresem jak w MZP i podstawą 2 465,76 zł (jak `_baza_mzp`
    w test_zus_kedu.py), ulga maly_zus_plus. Profil podatkowy dokłada wołający."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIEL, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 90 00",
        obowiazuje_od=date(2024, 11, 1),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=ZAKRES_MZP,
        podstawa_deklarowana=None,
    )
    # Podstawa Małego ZUS Plus idzie na rok (migracja 0251). Dochód z 2025 pomniejszają składki z tego roku.
    for rok in (2025, 2026, 2027):
        podatki_ubezpieczenie.zapisz_podstawe_mzp(
            conn, ubezpieczony_id=uid, rok=rok, kwota=Decimal(PODSTAWA_MZP_RCA)
        )
    okres_id = conn.execute("SELECT id FROM okres_ubezpieczenia").fetchone()[0]
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres_id,
        rodzaj="maly_zus_plus",
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń społecznych",
    )


def test_jdg_mzp_w_styczniu_niesie_zusrca2_z_danymi_wlasciciela(tmp_path, conn, kontekst):
    # Styczeń 2026: właściciel na Małym ZUS Plus zgłasza w tym samym płatniku Annę (lista za grudzień 2025,
    # wypłata 10.01.2026). Blok cz. II (art. 18c ust. 9 pkt 1 u.s.u.s., imienny raport miesięczny) niesie to,
    # co DRA cz. II niesie dla właściciela bez osób: przychód i dochód za 2025 z `zasiej_ksiege_2025_z_nadplata`
    # (5 000,00 zł × 12, bez kosztów: 60 000,00 i 60 000,00), podstawę 2 465,76 z kartoteki, formę liniową.
    cfg = _cfg(tmp_path, forma="jdg", rozpoczecie=date(2025, 1, 1))
    _wlasciciel_mzp(conn)
    zasiej_ksiege_2025_z_nadplata(conn)
    kpir_zamkniecie_roku.zamknij_rok(conn, 2025)
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _umowa(
        cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2025-01-01"
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2025-12", [(umowa_id, "6000.00")])

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-01", dzis=DZIS)

    assert wynik.cz2 == DaneDraCz2(
        przychod=Decimal("60000.00"),
        dochod=Decimal("60000.00"),
        podstawa=Decimal(PODSTAWA_MZP_RCA),
        forma="liniowy",
    )
    xml = etree.fromstring(wynik.xml)
    assert xml.xpath("/k:KEDU/k:ZUSDRA2", namespaces=NS) == []
    rca2 = xml.xpath("/k:KEDU/k:ZUSRCA2", namespaces=NS)
    assert len(rca2) == 1 and rca2[0].get("id_dokumentu") == "3"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA2/k:I/k:p1") == "01"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA2/k:I/k:p2") == "2026"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA2/k:II/k:p3") == PESEL_WLASCICIEL
    assert _pole(xml, "/k:KEDU/k:ZUSRCA2/k:III/k:p1") == "60000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA2/k:III/k:p2") == PODSTAWA_MZP_RCA
    assert _pole(xml, "/k:KEDU/k:ZUSRCA2/k:III/k:p3") == "60000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA2/k:IV/k:p5") == "60000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA2/k:IV/k:p6") == "60000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA2/k:V/k:p1") == DZIS.isoformat()
    # Blok RCA właściciela jak zawsze z kodem 05 90 00 i składkami z tego samego trybu.
    assert _pole(_blok_rca(xml, PESEL_WLASCICIEL), "k:B/k:p1/k:p1") == "0590"
    assert "RCA cz. II (ZUSRCA2, art. 18c ust. 9 pkt 1): przychód za 2025 60000.00 zł" in (
        uslugi_zus.opis_wyniku_platnika(wynik)
    )


def test_jdg_mzp_w_styczniu_bez_zamknietego_roku_odmawia_bez_pliku(tmp_path, conn, kontekst):
    # Bez zamkniętego 2025 roku w KPiR program nie zna przychodu i dochodu do bloku cz. II: odmowa przed plikiem.
    cfg = _cfg(tmp_path, forma="jdg", rozpoczecie=date(2025, 1, 1))
    _wlasciciel_mzp(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _umowa(
        cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2025-01-01"
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2025-12", [(umowa_id, "6000.00")])

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-01", dzis=DZIS)

    assert blad.value.kod == "zus.dra_cz2_rok_niezamkniety"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-01").exists()


def test_jdg_bez_mzp_rca_bez_zusrca2(tmp_path, conn, kontekst):
    # Właściciel 05 10 na pełnym ZUS: blok cz. II nie powstaje, a wydruk go nie wymienia.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _profil_liniowy(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.cz2 is None
    xml = etree.fromstring(wynik.xml)
    assert xml.xpath("/k:KEDU/k:ZUSRCA2", namespaces=NS) == []
    assert "RCA cz. II" not in uslugi_zus.opis_wyniku_platnika(wynik)


def zasiej_kpir_2026(conn: sqlite3.Connection, *, zamknij: bool) -> None:
    """Rok 2026 w KPiR jak `zasiej_ksiege_2025_z_nadplata`: przychód 5000,00 w każdym z dwunastu miesięcy,
    zero kosztów, remanenty zerowe. Ręcznie: przychód i dochód roczny 12 × 5000,00 = 60000,00. `zamknij=True`
    zamyka miesiące i rok tą samą usługą co program (`kpir zamknij-rok`), `False` zostawia rok otwarty."""
    if not kpir_model.czy_remanent_istnieje(conn, 2026, "poczatkowy"):
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    for m in range(1, 13):
        miesiac = f"2026-{m:02d}"
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac=miesiac,
            data_zdarzenia=date(2026, m, 15),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Kontrahent Testowy",
            opis="Usługa programistyczna",
            kwota_netto=Decimal("5000.00"),
            nip_pracodawcow=[],
        )
        zamkniecie.zamknij_miesiac(conn, miesiac)
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0"))
    if zamknij:
        kpir_zamkniecie_roku.zamknij_rok(conn, 2026)


def przygotuj_mzp_styczen_2027(cfg, conn, kontekst, *, rok_zamkniety: bool = True) -> None:
    """JDG na Małym ZUS Plus (05 90 00 od 1.01.2025, podstawa 2 465,76 zł) z jedną pracownicą: lista za grudzień
    2026, wypłata 10.01.2027. Styczeń 2027 niesie blok cz. II (ZUSRCA2), gdy rok 2026 jest zamknięty w KPiR."""
    _wlasciciel_mzp(conn)
    # Podmiot z `oznacz_podmiot` może już mieć profil od 2026; drugi, nakładający się, odmówiłby zapisu.
    if not podatki_profil.lista(conn):
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2025, 1, 1),
            obowiazuje_do=None,
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="US Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
        )
    zasiej_kpir_2026(conn, zamknij=rok_zamkniety)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2026-01-01")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-12", [(umowa_id, "6000.00")])


# --- okres zasiłkowy: art. 8 ust. 1 i art. 9 ustawy zasiłkowej ----------------------------------


def _zasilki_chorobowe_miesiac_po_miesiacu(cfg, conn, kontekst, jan, zakresy, *, przyczyna_100: str = "brak") -> None:
    for miesiac, od, do in zakresy:
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                jan,
                miesiac_naleznosci=miesiac,
                okres_od_tekst=od,
                okres_do_tekst=do,
                przyczyna_100=przyczyna_100,
            ),
        )


def test_chorobowy_ponad_182_dni_okresu_zasilkowego_odmawia_przed_zapisem(tmp_path, conn, kontekst):
    # Ręcznie: marzec 31 + kwiecień 30 + maj 31 + czerwiec 30 + lipiec 31 = 153 dni, sierpień 1–29 to 29 dni,
    # razem 182 (dopuszczalne). Wrzesień 1 dzień daje 182 + 1 = 183 > 182, a przerwa od 29.08 do 1.09 to 2 dni (≤ 60).
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-01-01")
    _zasilki_chorobowe_miesiac_po_miesiacu(
        cfg,
        conn,
        kontekst,
        jan,
        [
            ("2026-03", "2026-03-01", "2026-03-31"),
            ("2026-04", "2026-04-01", "2026-04-30"),
            ("2026-05", "2026-05-01", "2026-05-31"),
            ("2026-06", "2026-06-01", "2026-06-30"),
            ("2026-07", "2026-07-01", "2026-07-31"),
            ("2026-08", "2026-08-01", "2026-08-29"),
        ],
    )
    assert _liczba_zasilkow(conn) == 6

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zasilki_chorobowe_miesiac_po_miesiacu(
            cfg, conn, kontekst, jan, [("2026-09", "2026-09-01", "2026-09-01")]
        )
    assert blad.value.kod == "place.okres_zasilkowy"
    assert _liczba_zasilkow(conn) == 6


def test_chorobowy_w_ciazy_limit_270_dni_odmawia_przy_275(tmp_path, conn, kontekst):
    # Ręcznie: marzec–październik to 31+30+31+30+31+31+30+31 = 245 dni (wszystkie zasiłki w ciąży, bez przerw),
    # więc listopad 1–30 daje 245 + 30 = 275 > 270 (art. 8 ust. 1, niezdolność w trakcie ciąży).
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    jan = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-01-01")
    miesiace = [
        ("2026-03", "2026-03-01", "2026-03-31"),
        ("2026-04", "2026-04-01", "2026-04-30"),
        ("2026-05", "2026-05-01", "2026-05-31"),
        ("2026-06", "2026-06-01", "2026-06-30"),
        ("2026-07", "2026-07-01", "2026-07-31"),
        ("2026-08", "2026-08-01", "2026-08-31"),
        ("2026-09", "2026-09-01", "2026-09-30"),
        ("2026-10", "2026-10-01", "2026-10-31"),
    ]
    _zasilki_chorobowe_miesiac_po_miesiacu(cfg, conn, kontekst, jan, miesiace, przyczyna_100="ciaza")
    assert _liczba_zasilkow(conn) == 8

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zasilki_chorobowe_miesiac_po_miesiacu(
            cfg, conn, kontekst, jan, [("2026-11", "2026-11-01", "2026-11-30")], przyczyna_100="ciaza"
        )
    assert blad.value.kod == "place.okres_zasilkowy"
    assert _liczba_zasilkow(conn) == 8


def test_chorobowy_liczy_okres_zasilkowy_po_osobie_a_nie_po_umowie(tmp_path, conn, kontekst):
    # Art. 9 ust. 1 ustawy zasiłkowej: wlicza się wszystkie okresy niezdolności, bez względu na umowę tej samej osoby.
    # Ręcznie: umowa A 1.01–30.06.2026 to 31 + 28 + 31 + 30 + 31 + 30 = 181 dni zasiłku. Na umowie B od 1.07.2026
    # zasiłek 1–31.07 (31 dni) daje 181 + 31 = 212 > 182: odmowa. Dzień 1.07 sam daje 181 + 1 = 182, czyli dokładnie
    # limit: wolno. Przed poprawką licznik na umowie B startował od zera i zasiłek 1–31.07 przechodził.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_a = _osoba(
        cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst="2026-06-30",
    )
    umowa_b = _osoba(
        cfg, conn, kontekst, 1, imie="Jan", nazwisko="Zasilkowy", obowiazuje_od_tekst="2026-07-01",
    )
    _zasilki_chorobowe_miesiac_po_miesiacu(
        cfg,
        conn,
        kontekst,
        umowa_a,
        [
            ("2026-01", "2026-01-01", "2026-01-31"),
            ("2026-02", "2026-02-01", "2026-02-28"),
            ("2026-03", "2026-03-01", "2026-03-31"),
            ("2026-04", "2026-04-01", "2026-04-30"),
            ("2026-05", "2026-05-01", "2026-05-31"),
            ("2026-06", "2026-06-01", "2026-06-30"),
        ],
    )
    assert _liczba_zasilkow(conn) == 6

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zasilki_chorobowe_miesiac_po_miesiacu(
            cfg, conn, kontekst, umowa_b, [("2026-07", "2026-07-01", "2026-07-31")]
        )
    assert blad.value.kod == "place.okres_zasilkowy"
    assert _liczba_zasilkow(conn) == 6

    _zasilki_chorobowe_miesiac_po_miesiacu(
        cfg, conn, kontekst, umowa_b, [("2026-07", "2026-07-01", "2026-07-01")]
    )
    assert _liczba_zasilkow(conn) == 7


def test_dwie_listy_z_roznych_miesiecy_naleznosci_wchodza_do_jednej_dra(tmp_path, conn, kontekst):
    # Płace za listopad wypłacone 10.12.2026 (Anna, 6000 zł, umowa do 30.11) i zlecenie za grudzień wypłacone
    # 29.12.2026 (Jan, 3000 zł, umowa od 1.12): jedna DRA za grudzień. Każda umowa ma pozycję na swojej liście.
    # Ręcznie, stawki z E2a (stopa 1,67 %): Anna IV.37 = 585,60 + 585,60 + 90,00 + 390,00 + 147,00 + 100,20 = 1898,40,
    # zdrowotna (6000 − 822,60) × 9 % = 465,97; zlecenie IV.37 = 292,80 + 292,80 + 45,00 + 195,00 + 50,10 = 875,70,
    # zdrowotna (3000 − 292,80 − 45,00) × 9 % = 239,60. Razem IV.37 = 2774,10, VI.07 = 705,57.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    anna = _umowa(cfg, conn, kontekst, obowiazuje_do_tekst="2026-11-30")
    zlecenie = _umowa(
        cfg, conn, kontekst, imie="Jan", nazwisko="Zlecenie", pesel=PESEL_ZLECENIUSZ,
        rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20", obowiazuje_od_tekst="2026-12-01",
        naleznosc_umowy_tekst="3000,00",
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(anna, "6000.00")])
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-12", data_wyplaty_tekst="2026-12-29", numer_tekst="12/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=zlecenie, brutto_tekst="3000.00",
        godziny_tekst=_godziny_zlecenia(conn, zlecenie, "3000.00"),
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.skladki_spoleczne == Decimal("2774.10")
    assert wynik.zdrowotna == Decimal("705.57")


def test_jdg_zawieszona_w_calym_miesiacu_z_osoba_na_zleceniu_dra_bez_bloku_wlasciciela(tmp_path, conn, kontekst):
    # JDG zawieszona w sierpniu 2026 (art. 36a ust. 3 u.s.u.s.), bez okresu wspólnika. Lista za lipiec wypłacona 28.08:
    # zlecenie 3000 zł (procent20, stopa 1,67 %). Ręcznie: IV.37 = 292,80 + 292,80 + 45,00 + 195,00 + 50,10 = 875,70;
    # zdrowotna (3000 − 292,80 − 45,00) × 9 % = 239,60. Blok właściciela (zdrowotna z minimum 4806 × 9 % = 432,54,
    # FP i FS, FGŚ) nie wchodzi, więc VI.07 = 239,60 i IV.37 bez składek właściciela.
    # Bez poprawki `_platnik_jdg` liczy zdrowotną z minimum i odmawia, a zawieszenie daje odmowę.
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _stopa(cfg, conn, kontekst)
    zlecenie = _umowa(
        cfg, conn, kontekst, imie="Jan", nazwisko="Zlecenie", pesel=PESEL_ZLECENIUSZ,
        rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20", obowiazuje_od_tekst="2026-07-01",
        naleznosc_umowy_tekst="3000,00",
    )
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2026-08-01', '2026-08-31', 'wniosek testowy')"
    )
    conn.commit()
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-07", data_wyplaty_tekst="2026-08-28", numer_tekst="07/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=zlecenie, brutto_tekst="3000.00",
        godziny_tekst=_godziny_zlecenia(conn, zlecenie, "3000.00"),
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-08", dzis=DZIS)

    assert wynik.liczba_osob == 1
    assert wynik.skladki_spoleczne == Decimal("875.70")
    assert wynik.zdrowotna == Decimal("239.60")
    xml = etree.fromstring(wynik.sciezka.read_bytes())
    # Jedna osoba w RCA (zlecenie), bez bloku właściciela: nie ma zdrowotnej z minimum 432,54 ani FP/FS właściciela.
    assert len(xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS)) == 1
    assert xml.xpath("count(/k:KEDU/k:ZUSDRA/k:II)", namespaces=NS) == 1


def test_jdg_po_koncu_dzialalnosci_dra_z_wyplata_bez_bloku_wlasciciela(tmp_path, conn, kontekst):
    # Działalność i umowa Anny do 31.07.2026, lista za lipiec wypłacona w sierpniu, więc DRA jest za sierpień. Właściciel
    # po lipcu nie ma tytułu, choć jego okres w kartotece nie ma daty końca. Ręcznie dla 6000 zł i stopy 1,67 %:
    # IV.37 = 585,60 + 585,60 + 90,00 + 390,00 + 147,00 + 100,20 = 1898,40; zdrowotna (6000 − 822,60) × 9 % = 465,97.
    # Składki właściciela od 5652 zł i jego zdrowotna nie wchodzą.
    cfg = _cfg(tmp_path, forma="jdg")
    cfg.dane_surowe["dzialalnosc"]["data_zakonczenia"] = date(2026, 7, 31)
    _wlasciciel_jdg(conn)
    _stopa(cfg, conn, kontekst)
    anna = _umowa(cfg, conn, kontekst, obowiazuje_do_tekst="2026-07-31")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-07", [(anna, "6000.00")])

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-08", dzis=DZIS)

    assert wynik.liczba_osob == 1
    assert wynik.skladki_spoleczne == Decimal("1898.40")
    assert wynik.zdrowotna == Decimal("465.97")
    xml = etree.fromstring(wynik.sciezka.read_bytes())
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:II/k:p3") == PESEL_WLASCICIEL
    assert len(xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS)) == 1


def test_stopa_wypadkowa_dra_idzie_z_miesiaca_wyplaty(tmp_path, conn, kontekst, monkeypatch):
    # Płace za marzec 2026 wypłacone 10.04.2026 niosą składki DRA za kwiecień, więc stopa to stopa kwietnia.
    # Płatnik ma 10 ubezpieczonych (stopa z kartoteki): do 31.03 1,20 %, od 1.04 2,00 %. Anna 6000 zł:
    # W = 6000 × 2,00 % = 120,00 (przed poprawką 6000 × 1,20 % = 72,00). Ręcznie IV.37 = 585,60 + 585,60 +
    # 90,00 + 390,00 + 147,00 + 120,00 = 1918,20 (przed poprawką 1870,20).
    monkeypatch.setattr(place_kartoteka, "liczba_ubezpieczonych_do_stopy", lambda *a, **k: Fraction(10))
    cfg = _cfg(tmp_path)
    uslugi_place.zapisz_stope_wypadkowa(
        cfg, conn, kontekst=kontekst, obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst="2026-03-31",
        stopa_tekst="1,20", podstawa="art. 28 ust. 2 ustawy wypadkowej",
    )
    uslugi_place.zapisz_stope_wypadkowa(
        cfg, conn, kontekst=kontekst, obowiazuje_od_tekst="2026-04-01", obowiazuje_do_tekst=None,
        stopa_tekst="2,00", podstawa="art. 28 ust. 2 ustawy wypadkowej",
    )
    anna = _umowa(cfg, conn, kontekst)
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-03", [(anna, "6000.00")])

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-04", dzis=DZIS)

    assert wynik.skladki_spoleczne == Decimal("1918.20")


def test_przekroczenie_limitu_daje_rca_iii_b_p2_a_bez_niego_pola_nie_ma():
    # Ręcznie: III.B p2 to tekst "2" (informacja o przekroczeniu, płatnik składek). Składki właściciela z
    # `_wlasciciel_kwiecien` nie zmieniają się: IV.37 = p29 = 1788,29 zł, bez względu na p2.
    osoba = _wlasciciel_kwiecien(None)
    dane = _dane_jdg_kwiecien(None)

    xml = etree.fromstring(kedu_platnika.buduj_xml(
        dataclasses.replace(dane, osoby=(dataclasses.replace(osoba, przekroczenie_limitu=True),)),
        katalog_xsd=KATALOG_XSD,
    ))
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:B/k:p2") == "2"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III/k:B/k:p29") == "1788.29"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "1788.29"

    xml = etree.fromstring(kedu_platnika.buduj_xml(dane, katalog_xsd=KATALOG_XSD))
    assert xml.xpath("/k:KEDU/k:ZUSRCA/k:III/k:B/k:p2", namespaces=NS) == []


def test_limit_er_w_pozycji_ustawia_przekroczenie_tylko_gdy_e_lub_r_w_zakresie():
    # Ręcznie: podstawa społeczna 30 000,00 zł, a E i R po wyczerpaniu rocznego limitu 0,00 zł. Z E i R w zakresie to
    # przekroczenie. Bez E i R w zakresie podstawa E i R też wynosi 0,00 zł, ale to nie jest limit: flaga zostaje False.
    pozycja = SimpleNamespace(
        podstawa_er=Decimal("0.00"), podstawa_spoeczna=Decimal("30000.00"),
        emerytalne_ubezpieczonego=Decimal("0.00"), rentowe_ubezpieczonego=Decimal("0.00"),
        chorobowe_ubezpieczonego=Decimal("600.00"), emerytalne_platnika=Decimal("0.00"),
        rentowe_platnika=Decimal("0.00"), wypadkowe_platnika=Decimal("500.00"),
        podstawa_zdrowotnej=Decimal("30000.00"), zdrowotna=Decimal("2700.00"),
    )
    z_er = uslugi_zus._ZbiorOsoby(nazwisko="Nowak", imie="Anna", pesel="00000000000", kod="0110 00", wymiar=None)
    uslugi_zus._dodaj_pozycje(z_er, pozycja, ("emerytalne", "rentowe", "chorobowe", "wypadkowe"), Decimal("30000.00"))
    assert z_er.przekroczenie_limitu is True

    bez_er = uslugi_zus._ZbiorOsoby(nazwisko="Nowak", imie="Anna", pesel="00000000000", kod="0110 00", wymiar=None)
    uslugi_zus._dodaj_pozycje(bez_er, pozycja, ("chorobowe", "wypadkowe"), Decimal("30000.00"))
    assert bez_er.przekroczenie_limitu is False


def _dane_wakacje_wlasciciela(osoby, osoby_budzetowe) -> kedu_platnika.DaneDraRca:
    # Dane jak `_dane_jdg_kwiecien`, bez innych kwot (zasiłki, FEP, FP/FS, nieobecności), żeby IX.02 było tylko
    # składką właściciela i jego wakacji.
    return dataclasses.replace(
        _dane_jdg_kwiecien(None),
        osoby=osoby,
        osoby_budzetowe=osoby_budzetowe,
        fp_fs=Decimal("0.00"),
        fgsp=Decimal("0.00"),
        fep=Decimal("0.00"),
        liczba_pracownikow_fep=0,
        nieobecnosci=(),
        zasilki_z_ubezpieczenia_chorobowego=Decimal("0.00"),
        wynagrodzenie_od_zasilkow=Decimal("0.00"),
        zasilki_wypadkowe=Decimal("0.00"),
    )


def _wlasciciel_za_siebie(**skladki: Decimal) -> kedu_platnika.OsobaRca:
    # Raport właściciela za siebie (kod zwykły 05 10 00). Zdrowotna 9 % × 4806,00 = 432,54 zł, jak w `_wlasciciel_kwiecien`.
    # Składki E, R, W i chorobowe zostają zerowe, gdy idą z budżetu; `skladki` nadpisuje to, co właściciel płaci sam.
    return kedu_platnika.OsobaRca(
        nazwisko="Testowy", imie="Jan", pesel="44051401458", kod_tytulu="051000", wymiar=None,
        podstawa_emerytalna=Decimal("0.00"), podstawa_wypadkowa=Decimal("0.00"),
        emerytalne_ub=skladki.get("emerytalne_ub", Decimal("0.00")),
        rentowe_ub=skladki.get("rentowe_ub", Decimal("0.00")),
        chorobowe_ub=skladki.get("chorobowe_ub", Decimal("0.00")),
        emerytalne_pl=Decimal("0.00"), rentowe_pl=Decimal("0.00"), wypadkowe_pl=Decimal("0.00"),
        podstawa_zdrowotna=Decimal("4806.00"), zdrowotna=Decimal("432.54"),
        podstawa_chorobowa=skladki.get("podstawa_chorobowa", Decimal("0.00")),
    )


def _raport_budzetowy_wlasciciela(**skladki: Decimal) -> kedu_platnika.OsobaRca:
    # Raport z kodem wakacyjnym 05 14 00 (budżet, III.B p15–p18). Bez zdrowotnej: ta idzie w raporcie za siebie.
    return kedu_platnika.OsobaRca(
        nazwisko="Testowy", imie="Jan", pesel="44051401458", kod_tytulu="051400", wymiar=None,
        podstawa_emerytalna=skladki.get("podstawa_emerytalna", Decimal("0.00")),
        podstawa_chorobowa=skladki.get("podstawa_chorobowa", Decimal("0.00")),
        podstawa_wypadkowa=skladki.get("podstawa_wypadkowa", Decimal("0.00")),
        emerytalne_ub=Decimal("0.00"), rentowe_ub=Decimal("0.00"), chorobowe_ub=Decimal("0.00"),
        emerytalne_pl=Decimal("0.00"), rentowe_pl=Decimal("0.00"), wypadkowe_pl=Decimal("0.00"),
        podstawa_zdrowotna=Decimal("0.00"), zdrowotna=Decimal("0.00"),
        budzet_emerytalne=skladki.get("budzet_emerytalne", Decimal("0.00")),
        budzet_rentowe=skladki.get("budzet_rentowe", Decimal("0.00")),
        budzet_chorobowe=skladki.get("budzet_chorobowe", Decimal("0.00")),
        budzet_wypadkowe=skladki.get("budzet_wypadkowe", Decimal("0.00")),
        ma_zdrowotna=False,
    )


def test_wakacje_chorobowa_z_budzetu_dwa_raporty_rca_i_dra_sumuja_sie():
    # Przykład z instrukcji ZUS (wakacje, pełny ZUS 05 10 00 → 05 14 00), przeliczony na stawki 2026 (podstawa 5652,00 zł,
    # jak w `_wlasciciel_kwiecien`). Ręcznie: E 19,52 % = 1103,27 zł, R 8 % = 452,16 zł, chorobowe 2,45 % = 138,47 zł,
    # wypadkowe 1,67 % = 94,39 zł; razem 1788,29 zł. Zwolnienie obejmuje wszystko, więc właściciel nie płaci nic z tego,
    # a zdrowotna 432,54 zł idzie w jego raporcie.
    # Oczekiwane: raport budżetowy niesie 1788,29 zł w III.B p15–p18 i p29, DRA IV.10 1103,27, IV.11 452,16, IV.12 1555,43,
    # IV.28 138,47, IV.29 94,39, IV.30 232,86; IV.37 = 0,00; IX.02 = 432,54 (sama zdrowotna).
    budzet = _raport_budzetowy_wlasciciela(
        podstawa_emerytalna=Decimal("5652.00"), podstawa_chorobowa=Decimal("5652.00"),
        podstawa_wypadkowa=Decimal("5652.00"),
        budzet_emerytalne=Decimal("1103.27"), budzet_rentowe=Decimal("452.16"),
        budzet_chorobowe=Decimal("138.47"), budzet_wypadkowe=Decimal("94.39"),
    )
    dane = _dane_wakacje_wlasciciela(osoby=(_wlasciciel_za_siebie(),), osoby_budzetowe=(budzet,))

    xml = etree.fromstring(kedu_platnika.buduj_xml(dane, katalog_xsd=KATALOG_XSD))
    assert len(xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS)) == 2
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p1/k:p1") == "0514"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p4") == "5652.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p15") == "1103.27"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p16") == "452.16"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p17") == "138.47"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p18") == "94.39"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p29") == "1788.29"
    assert xml.xpath("/k:KEDU/k:ZUSRCA[1]/k:III/k:C", namespaces=NS) == []
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[2]/k:III/k:B/k:p1/k:p1") == "0510"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[2]/k:III/k:B/k:p29") == "0.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[2]/k:III/k:C/k:p4") == "432.54"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p10") == "1103.27"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p11") == "452.16"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p12") == "1555.43"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p28") == "138.47"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p29") == "94.39"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p30") == "232.86"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "0.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "432.54"


def test_wakacje_chorobowa_placona_samodzielnie_budzet_tylko_eir_i_wypadkowa():
    # Ten sam miesiąc, ale właściciel sam płaci chorobowe 138,47 zł (dobrowolne, poza zwolnieniem). Budżet niesie E, R i W:
    # 1103,27 + 452,16 + 94,39 = 1649,82 zł. Raport właściciela: podstawa chorobowa 5652,00, p9 = 138,47 zł, p29 = 138,47 zł.
    # Ręcznie: IV.37 = 138,47 (tylko składka właściciela), IV.12 = 1555,43, IV.30 = 94,39, IX.02 = 138,47 + 432,54 = 571,01 zł.
    budzet = _raport_budzetowy_wlasciciela(
        podstawa_emerytalna=Decimal("5652.00"), podstawa_wypadkowa=Decimal("5652.00"),
        budzet_emerytalne=Decimal("1103.27"), budzet_rentowe=Decimal("452.16"),
        budzet_wypadkowe=Decimal("94.39"),
    )
    za_siebie = _wlasciciel_za_siebie(chorobowe_ub=Decimal("138.47"), podstawa_chorobowa=Decimal("5652.00"))
    dane = _dane_wakacje_wlasciciela(osoby=(za_siebie,), osoby_budzetowe=(budzet,))

    xml = etree.fromstring(kedu_platnika.buduj_xml(dane, katalog_xsd=KATALOG_XSD))
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p29") == "1649.82"
    assert xml.xpath("/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p17", namespaces=NS) == []
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[2]/k:III/k:B/k:p5") == "5652.00"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[2]/k:III/k:B/k:p9") == "138.47"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[2]/k:III/k:B/k:p29") == "138.47"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p12") == "1555.43"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p30") == "94.39"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "138.47"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "571.01"


def test_dra_platnika_po_zlozeniu_nastepnego_dnia_odtwarza_zlozony_plik(tmp_path, conn, kontekst):
    # DRA 12/2026 złożona 15.01.2027 z datą wypełnienia z pierwszego wygenerowania (10.12.2026). Dzień później
    # ponowne wygenerowanie tych samych danych ma dać te same bajty, a nie odmowę „innego pliku”.
    cfg = _cfg(tmp_path)
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst)
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    polecenia.odnotuj_zlozenie_dra_rca_kedu(
        cfg,
        conn,
        "2026-12",
        kontekst=kontekst,
        zlozono="2027-01-15",
        identyfikator=None,
        oczekiwany_sha256=wynik.sha256,
    )

    ponowny = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=date(2027, 1, 16))

    assert ponowny.sha256 == wynik.sha256
    assert ponowny.sciezka.read_bytes() == wynik.xml


def test_odrzucona_dra_platnika_nie_blokuje_poprawionego_pliku(tmp_path, conn, kontekst):
    # Złożenie odrzucone przez ZUS nie jest złożeniem. Poprawiony plik powstaje pod tą samą nazwą, a odrzucony zostaje
    # obok z dopiskiem `.odrzucony` jako dowód tego, co poszło do ZUS. Następnego dnia bez złożonego pliku data
    # wypełnienia to dzisiejsza, więc nowy plik ma inny SHA-256. Na starym kodzie odrzucony plik niósł swoją datę
    # wypełnienia: skrót wychodzi ten sam co przy pierwszym zapisie, a `.odrzucony` nie powstaje.
    cfg = _cfg(tmp_path)
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst)
    pierwszy = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    polecenia.odnotuj_zlozenie_dra_rca_kedu(
        cfg,
        conn,
        "2026-12",
        kontekst=kontekst,
        zlozono="2027-01-15",
        identyfikator=None,
        oczekiwany_sha256=pierwszy.sha256,
    )
    zlozenie = uslugi_zlozenia.lista(conn, kanal="zus_dra", okres="2026-12")[0]
    uslugi_zlozenia.zmien_status(conn, kontekst=kontekst, id_wpisu=zlozenie.id, status="odrzucone")

    poprawiony = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=date(2026, 12, 11))

    assert poprawiony.sha256 != pierwszy.sha256
    assert poprawiony.sciezka == pierwszy.sciezka
    assert poprawiony.sciezka.read_bytes() == poprawiony.xml
    odrzucony = pierwszy.sciezka.with_name(pierwszy.sciezka.name + ".odrzucony")
    assert odrzucony.read_bytes() == pierwszy.xml


def test_korekta_umowy_nie_zdejmuje_chorobowego_z_pozycji_zatwierdzonej_listy(tmp_path, conn, kontekst):
    # Zlecenie 3000,00 z dobrowolnym chorobowym, lista zatwierdzona, potem korekta umowy zdejmuje chorobowe. Pozycja niesie
    # zakres z chwili liczenia, więc RCA dalej ma podstawę chorobową 3000,00 i składkę 73,50 (2,45 %).
    # Ręcznie: 3000,00 × 2,45 % = 73,50. Przed poprawką DRA brała zakres z karty (bez chorobowego), więc podstawa
    # chorobowa znikała z III.B p5 i asercja na p5 padała.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    umowa_id = _umowa(
        cfg, conn, kontekst, imie="Jan", nazwisko="Zlecenie", pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
        kod_tytulu="041100", kup="procent20", naleznosc_umowy_tekst="3000,00", dobrowolne_chorobowe=True,
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="3000.00", godziny_tekst=_godziny_zlecenia(conn, umowa_id, "3000.00"),
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    uslugi_place.skoryguj_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, rodzaj="umowa_zlecenia", obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None, wynagradzany=True, kod_tytulu="041100", kup="procent20", pit2=False,
        ppk="nie_uczestniczy", dobrowolne_chorobowe=False, pit2_platnikow=1, wniosek_31c=False,
        naleznosc_umowy_tekst="3000,00",
    )

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    blok = _blok_rca(etree.fromstring(wynik.xml), PESEL_ZLECENIUSZ)
    assert _pole(blok, "k:B/k:p5") == "3000.00"
    assert _pole(blok, "k:B/k:p9") == "73.50"


def _ustaw_tryb_wakacji(monkeypatch, tryb: skladki_spoleczne.SkladkiSpoleczne) -> None:
    monkeypatch.setattr(skladki_spoleczne, "tryb_skladek_w_miesiacu", lambda conn_, miesiac, **_: tryb)


def _pracownik_rca(pesel: str) -> kedu_platnika.OsobaRca:
    """Pracownik na płacy 4300 zł, kod 01 10 00 (przykład 4 instrukcji wakacyjnej). Ręcznie: E ubezpieczonego 9,76 % =
    419,68 zł, R 1,5 % = 64,50 zł, chorobowe 2,45 % = 105,35 zł; E płatnika 419,68 zł, R płatnika 6,5 % = 279,50 zł,
    wypadkowe płatnika 1,67 % = 71,81 zł. Razem 1360,52 zł. Zdrowotna z 3710,47 zł (4300 minus E, R i chorobowe
    ubezpieczonego) × 9 % = 333,94 zł."""
    return kedu_platnika.OsobaRca(
        nazwisko="NOWAK", imie="ANNA", pesel=pesel, kod_tytulu="011000", wymiar=(1, 1),
        podstawa_emerytalna=Decimal("4300.00"), podstawa_chorobowa=Decimal("4300.00"),
        podstawa_wypadkowa=Decimal("4300.00"), emerytalne_ub=Decimal("419.68"),
        rentowe_ub=Decimal("64.50"), chorobowe_ub=Decimal("105.35"),
        emerytalne_pl=Decimal("419.68"), rentowe_pl=Decimal("279.50"), wypadkowe_pl=Decimal("71.81"),
        podstawa_zdrowotna=Decimal("3710.47"), zdrowotna=Decimal("333.94"),
    )


def test_kazdy_raport_rca_osobny_zusrca_z_jednym_blokiem_iii():
    # Przykład 4 instrukcji wakacyjnej: raport z budżetem, raport właściciela i raport pracownika to trzy osobne
    # ZUSRCA. Wcześniej pracownik szedł do ZUSRCA właściciela jako drugi blok III, a przykłady tak nie wpisują.
    budzet = kedu_platnika.OsobaRca(
        nazwisko="Testowy", imie="Jan", pesel=PESEL_WLASCICIEL, kod_tytulu="051400", wymiar=None,
        podstawa_emerytalna=Decimal("5652.00"), podstawa_chorobowa=Decimal("0.00"),
        podstawa_wypadkowa=Decimal("5652.00"), emerytalne_ub=Decimal("0.00"), rentowe_ub=Decimal("0.00"),
        chorobowe_ub=Decimal("0.00"), emerytalne_pl=Decimal("0.00"), rentowe_pl=Decimal("0.00"),
        wypadkowe_pl=Decimal("0.00"), podstawa_zdrowotna=Decimal("0.00"), zdrowotna=Decimal("0.00"),
        budzet_emerytalne=Decimal("1103.27"), budzet_rentowe=Decimal("452.16"),
        budzet_wypadkowe=Decimal("94.39"), ma_zdrowotna=False,
    )
    dane = _dane_wakacje_wlasciciela(
        osoby=(_wlasciciel_za_siebie(), _pracownik_rca(_pesel_pracownika(2))), osoby_budzetowe=(budzet,)
    )

    xml = etree.fromstring(kedu_platnika.buduj_xml(dane, katalog_xsd=KATALOG_XSD))
    rca = xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS)
    assert len(rca) == 3
    assert all(len(raport.xpath("k:III", namespaces=NS)) == 1 for raport in rca)
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p1/k:p1") == "0514"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[2]/k:III/k:B/k:p1/k:p1") == "0510"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[3]/k:III/k:A/k:p4") == _pesel_pracownika(2)
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[3]/k:III/k:B/k:p1/k:p1") == "0110"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[3]/k:III/k:B/k:p29") == "1360.52"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA[3]/k:III/k:C/k:p4") == "333.94"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:III/k:p1") == "2"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "1360.52"


def test_wakacje_limit_30_krotnosci_przy_osiagnieciu_w_miesiacu_p2_i_podstawa_er(tmp_path, conn, monkeypatch):
    # Przykład 6 instrukcji wakacyjnej: limit rocznej podstawy E i R osiągnięty w grudniu, zostaje 2 720,00 zł.
    # Ręcznie: E 2 720 × 19,52 % = 530,94 zł, R 2 720 × 8 % = 217,60 zł, chorobowe 4 694,40 × 2,45 % = 115,01 zł,
    # wypadkowe 4 694,40 × 1,67 % = 78,40 zł; razem 941,95 zł, z budżetu. Raport z budżetem niesie p2 = 2 i podstawę
    # E/R po limicie (p4); raport właściciela za siebie p2 nie niesie. IV.37 = 0,00, IX.02 = zdrowotna 432,54 zł.
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _ustaw_tryb_wakacji(monkeypatch, skladki_spoleczne.SkladkiSpoleczne(
        kod_tytulu="051000", podstawa=Decimal("4694.40"), podstawa_chorobowej=Decimal("4694.40"),
        emerytalne=Decimal("530.94"), rentowe=Decimal("217.60"), chorobowe=Decimal("115.01"),
        wypadkowe=Decimal("78.40"), budzet_emerytalne=Decimal("530.94"), budzet_rentowe=Decimal("217.60"),
        budzet_chorobowe=Decimal("115.01"), budzet_wypadkowe=Decimal("78.40"),
        er_po_limicie=Decimal("2720.00"),
    ))

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-12", dzis=DZIS)

    assert isinstance(wynik, uslugi_zus.PlikDraRcaKedu)
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p2") == "2"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p4") == "2720.00"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p5") == "4694.40"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p6") == "4694.40"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p15") == "530.94"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p16") == "217.60"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p17") == "115.01"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p18") == "78.40"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p29") == "941.95"
    assert len(etree.fromstring(wynik.xml).xpath("/k:KEDU/k:ZUSRCA/k:III/k:B/k:p2", namespaces=NS)) == 1
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSDRA/k:IV/k:p12") == "748.54"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSDRA/k:IV/k:p30") == "193.41"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "0.00"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "432.54"


def test_wakacje_limit_30_krotnosci_w_poprzednim_miesiacu_zero_er_i_p2(tmp_path, conn, monkeypatch):
    # Przykład 5 instrukcji wakacyjnej: limit osiągnięty w październiku, więc w grudniu E i R są zerowe. Ręcznie:
    # chorobowe 4 694,40 × 2,45 % = 115,01 zł, wypadkowe 4 694,40 × 1,67 % = 78,40 zł, razem 193,41 zł z budżetu.
    # Raport z budżetem ma p2 = 2 i nie ma p4, p15 ani p16.
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _ustaw_tryb_wakacji(monkeypatch, skladki_spoleczne.SkladkiSpoleczne(
        kod_tytulu="051000", podstawa=Decimal("4694.40"), podstawa_chorobowej=Decimal("4694.40"),
        emerytalne=Decimal("0.00"), rentowe=Decimal("0.00"), chorobowe=Decimal("115.01"),
        wypadkowe=Decimal("78.40"), budzet_chorobowe=Decimal("115.01"), budzet_wypadkowe=Decimal("78.40"),
        er_po_limicie=Decimal("0.00"),
    ))

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-12", dzis=DZIS)

    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p2") == "2"
    assert len(etree.fromstring(wynik.xml).xpath("/k:KEDU/k:ZUSRCA/k:III/k:B/k:p2", namespaces=NS)) == 1
    for pole in ("p4", "p15", "p16"):
        assert not etree.fromstring(wynik.xml).xpath(f"/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:{pole}", namespaces=NS)
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p29") == "193.41"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSDRA/k:IV/k:p21") == "193.41"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSDRA/k:IV/k:p3") == "0.00"
    assert _pole(etree.fromstring(wynik.xml), "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "0.00"


def test_zwykly_miesiac_z_pracownikiem_niesie_jeden_zusrca_z_dwoma_blokami_iii():
    # Miesiąc bez wakacji: układ jak przed rundą 8, czyli jeden ZUSRCA z blokami III właściciela (id 1) i
    # pracownika (id 2). EWD 2.27 (tabele 9 i 10) i XSD t_RCA dopuszczają kilka bloków III w jednym raporcie. Osobny
    # ZUSRCA na każdą parę wraca tylko w miesiącu wakacji. Ręcznie: właściciel E 1103,27 + R 452,16 + chorobowe 138,47
    # + wypadkowe 94,39 = 1788,29 zł; pracownik 1360,52 zł (jak w `_pracownik_rca`); IV.37 = 1788,29 + 1360,52 = 3148,81 zł.
    dane = dataclasses.replace(
        _dane_jdg_kwiecien(None),
        osoby=(_wlasciciel_kwiecien(None), _pracownik_rca(_pesel_pracownika(2))),
    )

    xml = etree.fromstring(kedu_platnika.buduj_xml(dane, katalog_xsd=KATALOG_XSD))

    assert len(xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS)) == 1
    assert xml.xpath("/k:KEDU/k:ZUSRCA/k:III/@id_bloku", namespaces=NS) == ["1", "2"]
    assert _pole(_blok_rca(xml, PESEL_WLASCICIEL), "k:B/k:p29") == "1788.29"
    assert _pole(_blok_rca(xml, _pesel_pracownika(2)), "k:B/k:p29") == "1360.52"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "3148.81"


def test_zwykly_miesiac_limit_30_krotnosci_niesie_p2_p4_i_p29_wlasciciela(tmp_path, conn, monkeypatch):
    # Grudzień 2026 bez wakacji: właściciel JDG wyczerpuje roczny limit 30-krotności w tym miesiącu, zostaje 2 720,00 zł
    # E i R (kwota z przykładu 6 instrukcji). Ręcznie: E 2 720 × 19,52 % = 530,94 zł, R 2 720 × 8 % = 217,60 zł,
    # chorobowe 4 694,40 × 2,45 % = 115,01 zł, wypadkowe 4 694,40 × 1,67 % = 78,40 zł; p29 = 941,95 zł.
    # III.B p2 = 2 (pole 02: płatnik przekazuje informację o przekroczeniu), p4 = podstawa E i R po limicie.
    # Bez poprawki p2 w raporcie za siebie nie powstaje, bo `_platnik_jdg` nie ustawia flagi poza wakacjami.
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _ustaw_tryb_wakacji(monkeypatch, skladki_spoleczne.SkladkiSpoleczne(
        kod_tytulu="051000", podstawa=Decimal("4694.40"), podstawa_chorobowej=Decimal("4694.40"),
        emerytalne=Decimal("530.94"), rentowe=Decimal("217.60"), chorobowe=Decimal("115.01"),
        wypadkowe=Decimal("78.40"), er_po_limicie=Decimal("2720.00"),
    ))

    # Bez pracowników `dra_rca_kedu_platnika` odmawia wymogiem; ta sama dana (`_dane_platnika`) idzie do `buduj_xml`.
    dane, _uwaga = uslugi_zus._dane_platnika(cfg, conn, "2026-12", DZIS)
    xml = etree.fromstring(kedu_platnika.buduj_xml(dane, katalog_xsd=KATALOG_XSD))

    assert len(xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS)) == 1
    blok = _blok_rca(xml, PESEL_WLASCICIEL)
    assert _pole(blok, "k:B/k:p1/k:p1") == "0510"
    assert _pole(blok, "k:B/k:p2") == "2"
    assert _pole(blok, "k:B/k:p4") == "2720.00"
    assert _pole(blok, "k:B/k:p5") == "4694.40"
    assert _pole(blok, "k:B/k:p6") == "4694.40"
    assert _pole(blok, "k:B/k:p7") == "530.94"
    assert _pole(blok, "k:B/k:p8") == "217.60"
    assert _pole(blok, "k:B/k:p9") == "115.01"
    assert _pole(blok, "k:B/k:p10") == "78.40"
    assert _pole(blok, "k:B/k:p29") == "941.95"


def test_zwykly_miesiac_bez_przekroczenia_nie_niesie_p2_a_p4_to_pelna_podstawa(tmp_path, conn, monkeypatch):
    # Ten sam właściciel w miesiącu bez przekroczenia limitu: p2 nie ma, p4 = pełna podstawa 4 694,40 zł.
    # Ręcznie: E 916,35 zł (19,52 %), R 375,55 zł (8 %), chorobowe 115,01 zł, wypadkowe 78,40 zł; p29 = 1 485,31 zł
    # (jak w przykładzie 1 instrukcji: 1.485,31 zł). Test pilnuje, że zwykły miesiąc nie dostaje p2 z poprawki.
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _ustaw_tryb_wakacji(monkeypatch, skladki_spoleczne.SkladkiSpoleczne(
        kod_tytulu="051000", podstawa=Decimal("4694.40"), podstawa_chorobowej=Decimal("4694.40"),
        emerytalne=Decimal("916.35"), rentowe=Decimal("375.55"), chorobowe=Decimal("115.01"),
        wypadkowe=Decimal("78.40"),
    ))

    dane, _uwaga = uslugi_zus._dane_platnika(cfg, conn, "2026-12", DZIS)
    xml = etree.fromstring(kedu_platnika.buduj_xml(dane, katalog_xsd=KATALOG_XSD))

    blok = _blok_rca(xml, PESEL_WLASCICIEL)
    assert blok.xpath("k:B/k:p2", namespaces=NS) == []
    assert _pole(blok, "k:B/k:p4") == "4694.40"
    assert _pole(blok, "k:B/k:p29") == "1485.31"


# --- Wakacje składkowe a DRA właściciela ---


def _budzet_wakacje_wlasciciela() -> skladki_spoleczne.SkladkiSpoleczne:
    """Miesiąc wakacji składkowych właściciela na pełnym ZUS: składki za wszystkie ubezpieczenia finansuje budżet.
    Ta sama kwota co w `test_dra_wakacje_skladkowe_bez_pracownikow_daje_plik_z_dwoma_rca`."""
    return skladki_spoleczne.SkladkiSpoleczne(
        kod_tytulu="051000",
        podstawa=Decimal("5652.00"),
        podstawa_chorobowej=Decimal("5652.00"),
        emerytalne=Decimal("1103.27"),
        rentowe=Decimal("452.16"),
        chorobowe=Decimal("138.47"),
        wypadkowe=Decimal("94.39"),
        budzet_emerytalne=Decimal("1103.27"),
        budzet_rentowe=Decimal("452.16"),
        budzet_chorobowe=Decimal("138.47"),
        budzet_wypadkowe=Decimal("94.39"),
    )


def test_dra_sprawdza_okres_i_platnika_zanim_rozpozna_wakacje(tmp_path, monkeypatch):
    """Wakacje rozpoznaje się dopiero po sprawdzeniach z `_zbuduj_dra`. Spy na `wakacje_wlasciciela` wybucha,
    więc test pada, gdyby wakacje liczono przed okresem, regułami i danymi płatnika. Wtedy odmowa szłaby przez tryb
    składek: innym wyjątkiem i innym komunikatem. Bez poprawki ten test jest czerwony."""
    _plik_config, cfg, conn = _baza(tmp_path, platnik=False)

    def _nie_wolno(*_args, **_kwargs):
        raise AssertionError("wakacje rozpoznane przed sprawdzeniami DRA")

    monkeypatch.setattr(uslugi_zus, "wakacje_wlasciciela", _nie_wolno)
    try:
        with pytest.raises(KonfiguracjaError):
            uslugi_zus.dra_kedu(cfg, conn, "2026-06", dzis=DZIS)
        with pytest.raises(NieprawidloweDaneError, match="PESEL"):
            uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
        with pytest.raises(NieprawidloweDaneError, match="PESEL"):
            uslugi_zus.skladki_zus_wlasciciela_do_zaplaty(cfg, conn, "2026-09", DZIS)
    finally:
        conn.close()
    assert not _sciezka(cfg, "2026-09").exists()


def test_odnotowanie_dra_wakacji_idzie_droga_platnika(tmp_path, monkeypatch):
    """W miesiącu wakacji plik DRA to komplet płatnika (dwa RCA), więc odnotowanie idzie przez
    `odnotuj_zlozenie_dra_rca` z SHA-256 z wydruku i wpisuje się do rejestru. Bez poprawki odmawia zawsze
    (`zus.dra_platnika_inna_droga`), bo plik płatnika już leży na dysku, i nie zostawia wpisu."""
    _plik_config, cfg, conn = _baza(tmp_path)
    _ustaw_tryb_wakacji(monkeypatch, _budzet_wakacje_wlasciciela())
    try:
        wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-12", dzis=DZIS)
        oznacz_podmiot(conn)
        id_wpisu = polecenia.odnotuj_zlozenie_dra_kedu(
            cfg, conn, "2026-12", kontekst=kontekst_testowy(), zlozono="2027-01-15",
            identyfikator=None, oczekiwany_sha256=wynik.sha256,
        )
        skroty = {z.sha256_pliku for z in uslugi_zlozenia.lista(conn, kanal="zus_dra", okres="2026-12")}
    finally:
        conn.close()
    assert isinstance(wynik, uslugi_zus.PlikDraRcaKedu)
    assert "wpis #" in id_wpisu
    assert wynik.sha256 in skroty


_OKRES_WAKACJI = "2026-12"
_OKRES_BEZ_WAKACJI = "2026-11"
_ZLOZONO_PLATNIKA = "2027-01-15"


def _zlozenia_dra(cfg) -> list[tuple[str, str | None]]:
    """Wpisy `zus_dra` w rejestrze: okres i SHA-256 pliku (ręczny wpis go nie ma)."""
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return conn.execute("SELECT okres, sha256_pliku FROM zlozenie WHERE kanal = 'zus_dra' ORDER BY id").fetchall()
    finally:
        conn.close()


def _tryb_wakacje_w(monkeypatch, miesiace_z_wakacjami: set[str]) -> None:
    """Wakacje składkowe (budżet na pełnym ZUS) tylko za podane miesiące; pozostałe to zwykły miesiąc bez budżetu."""

    def _tryb(conn_, miesiac, **_):
        if miesiac in miesiace_z_wakacjami:
            return _budzet_wakacje_wlasciciela()
        return skladki_spoleczne.SkladkiSpoleczne(
            kod_tytulu="051000",
            podstawa=Decimal("5652.00"),
            podstawa_chorobowej=Decimal("5652.00"),
            emerytalne=Decimal("1103.27"),
            rentowe=Decimal("452.16"),
            chorobowe=Decimal("138.47"),
            wypadkowe=Decimal("94.39"),
        )

    monkeypatch.setattr(skladki_spoleczne, "tryb_skladek_w_miesiacu", _tryb)


def _argumenty_zlozenia_dra_cli(plik_config, okres: str) -> list[str]:
    return [
        "--config", str(plik_config), "zlozenia", "dodaj", "--kanal", "zus_dra", "--rodzaj", "ZUS DRA",
        "--okres", okres, "--zlozono", _ZLOZONO_PLATNIKA,
    ]


def test_wakacje_kedu_oddaje_zdanie_uslugi_nie_samo_id(tmp_path, monkeypatch):
    """W wakacjach `odnotuj_zlozenie_dra_kedu` oddaje zdanie z `odnotuj_zlozenie_dra_rca` (ujęcie i eksport), a nie
    sam numer wpisu. Przed poprawką zwracało `zlozenie_id`, więc okno i strona nie mogły powiedzieć, że eksport nie powstał."""
    _plik_config, cfg, conn = _baza(tmp_path)
    _ustaw_tryb_wakacji(monkeypatch, _budzet_wakacje_wlasciciela())
    zdanie = (
        "Odnotowano złożenie ZUS DRA płatnika za 2026-12 (wpis #7 w rejestrze złożeń). "
        "Plik eksportu KPiR za 2027 NIE powstał: test."
    )
    monkeypatch.setattr(
        uslugi_wynagrodzenie,
        "odnotuj_zlozenie_dra_rca",
        lambda *args, **kwargs: uslugi_wynagrodzenie.WynikZlozeniaDra(zlozenie_id=7, zdanie=zdanie),
    )
    try:
        wynik = uslugi_zus.dra_kedu(cfg, conn, _OKRES_WAKACJI, dzis=DZIS)
        oznacz_podmiot(conn)
        odpowiedz = polecenia.odnotuj_zlozenie_dra_kedu(
            cfg, conn, _OKRES_WAKACJI, kontekst=kontekst_testowy(), zlozono=_ZLOZONO_PLATNIKA,
            identyfikator=None, oczekiwany_sha256=wynik.sha256,
        )
    finally:
        conn.close()
    assert odpowiedz == zdanie


def test_zlozenie_dra_w_wakacjach_odmawia_cli_i_okna_przed_zapisem(tmp_path, monkeypatch, capsys):
    """Miesiąc wakacji: ręczne „ZUS DRA” z CLI i z okna ogólnego odmawia przed zapisem. Odmowa niesie miesiąc,
    dosłowne polecenie płatnika i miejsce w oknie. Bez poprawki wpis przechodzi i zostaje wiersz w rejestrze."""
    plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    _tryb_wakacje_w(monkeypatch, {_OKRES_WAKACJI})
    try:
        with pytest.raises(NieprawidloweDaneError) as blad:
            polecenia.odnotuj_zlozenie(
                cfg,
                conn,
                kontekst=kontekst_testowy("ręczny wpis"),
                kanal="zus_dra",
                rodzaj="ZUS DRA",
                zlozono=_ZLOZONO_PLATNIKA,
                status="wyslane",
                okres=_OKRES_WAKACJI,
                identyfikator=None,
                kwota=None,
                sciezka_potwierdzenia=None,
                uwagi=None,
            )
    finally:
        conn.close()
    assert blad.value.kod == "zus.dra_wakacje_inna_droga"
    assert "Za 2026-12 właściciel ma wakacje składkowe" in str(blad.value)
    assert "zus dra-rca-kedu-zlozenie --okres 2026-12 --zlozono RRRR-MM-DD --sha256" in str(blad.value)
    assert "Podatki" in str(blad.value)
    assert _zlozenia_dra(cfg) == []

    assert main(_argumenty_zlozenia_dra_cli(plik_config, _OKRES_WAKACJI)) == 1
    assert "zus dra-rca-kedu-zlozenie --okres 2026-12 --zlozono RRRR-MM-DD --sha256" in capsys.readouterr().err
    assert _zlozenia_dra(cfg) == []


def test_zlozenie_dra_w_wakacjach_poleceniem_platnika_zapisuje_zlozenie(tmp_path, monkeypatch, capsys):
    """Polecenie podane w odmowie przechodzi: `zus dra-rca-kedu-zlozenie` z SHA-256 z pliku płatnika zapisuje
    złożenie z tym skrótem. Skrót liczy program z pliku na dysku, nie test."""
    plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    _ustaw_tryb_wakacji(monkeypatch, _budzet_wakacje_wlasciciela())
    try:
        wynik = uslugi_zus.dra_kedu(cfg, conn, _OKRES_WAKACJI, dzis=DZIS)
    finally:
        conn.close()
    assert isinstance(wynik, uslugi_zus.PlikDraRcaKedu)

    kod = main(
        [
            "--config", str(plik_config), "zus", "dra-rca-kedu-zlozenie", "--okres", _OKRES_WAKACJI,
            "--zlozono", _ZLOZONO_PLATNIKA, "--sha256", wynik.sha256,
        ]
    )

    assert kod == 0
    assert "Odnotowano złożenie ZUS DRA płatnika za 2026-12" in capsys.readouterr().out
    assert _zlozenia_dra(cfg) == [(_OKRES_WAKACJI, wynik.sha256)]


def test_okno_dra_wakacji_nadal_idzie_droga_platnika(tmp_path, monkeypatch):
    """Okno (`odnotuj_zlozenie_dra_kedu`) w miesiącu wakacji woła `odnotuj_zlozenie_dra_rca`, a nie zwykły wpis.
    Odmowa ręcznego wpisu z okna ogólnego jest w teście wyżej."""
    _plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    _ustaw_tryb_wakacji(monkeypatch, _budzet_wakacje_wlasciciela())
    wolane: list[str] = []
    oryginal = uslugi_wynagrodzenie.odnotuj_zlozenie_dra_rca

    def _spy(*args, **kwargs):
        wolane.append(kwargs["okres"])
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(uslugi_wynagrodzenie, "odnotuj_zlozenie_dra_rca", _spy)
    try:
        wynik = uslugi_zus.dra_kedu(cfg, conn, _OKRES_WAKACJI, dzis=DZIS)
        polecenia.odnotuj_zlozenie_dra_kedu(
            cfg, conn, _OKRES_WAKACJI, kontekst=kontekst_testowy(), zlozono=_ZLOZONO_PLATNIKA,
            identyfikator=None, oczekiwany_sha256=wynik.sha256,
        )
    finally:
        conn.close()
    assert wolane == [_OKRES_WAKACJI]
    assert _zlozenia_dra(cfg) == [(_OKRES_WAKACJI, wynik.sha256)]


def test_zlozenie_dra_sasiedni_miesiac_bez_wakacji_zapisuje_jak_dotad(tmp_path, monkeypatch, capsys):
    """Miesiąc bez wakacji obok miesiąca wakacji: ręczny wpis „ZUS DRA” przechodzi z CLI i zapisuje wiersz."""
    plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    _tryb_wakacje_w(monkeypatch, {_OKRES_WAKACJI})
    conn.close()

    assert main(_argumenty_zlozenia_dra_cli(plik_config, _OKRES_BEZ_WAKACJI)) == 0
    assert "Odnotowano złożenie" in capsys.readouterr().out
    assert _zlozenia_dra(cfg) == [(_OKRES_BEZ_WAKACJI, None)]


def test_zlozenie_dra_bez_rozpoznanych_skladek_nie_wybucha_i_zapisuje(tmp_path, monkeypatch):
    """Brak danych o składkach (tu: brak tytułu właściciela w kartotece) to nie wakacje: kontrola nie wybucha,
    a ręczny wpis idzie jak dotąd."""
    plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)

    def _brak_danych(conn_, miesiac, **_):
        raise PodatkiError(f"Kartoteka ubezpieczonych nie ma aktywnej osoby w roli właściciela za {miesiac}.")

    monkeypatch.setattr(skladki_spoleczne, "tryb_skladek_w_miesiacu", _brak_danych)
    conn.close()

    assert main(_argumenty_zlozenia_dra_cli(plik_config, _OKRES_WAKACJI)) == 0
    assert _zlozenia_dra(cfg) == [(_OKRES_WAKACJI, None)]


@pytest.mark.parametrize(
    ("blad", "kod_odmowy"),
    [
        # Brak okresu ubezpieczenia (np. brak właściciela w kartotece) to brak danych: wpis odnotowuje gotową DRA.
        (
            PodatkiError(
                "Kartoteka ubezpieczonych nie ma aktywnej osoby w roli właściciela.",
                kod="podatki.brak_okresu_ubezpieczenia",
            ),
            None,
        ),
        # Błąd bez kodu nie jest odmową z powodem, której program mógłby kogoś poprawnie pouczyć, więc też przechodzi.
        (PodatkiError("Kartoteka ubezpieczonych nie ma aktywnej osoby w roli właściciela."), None),
        # Brak listy płac (spółka bez osób) to brak danych o wypłatach: DRA płatnika nie jest wymagana, wpis przechodzi.
        (
            NieprawidloweDaneError("Nie ma zatwierdzonej listy płac z wypłatą w 2026-12.", kod="zus.dra_rca_brak_listy"),
            None,
        ),
        # Odmowa z kodem zostaje odmową: płatnik z osobami nie składa DRA ręcznym wpisem.
        (
            NieprawidloweDaneError("Za okres jest okres wspólnika, DRA idzie drogą płatnika.", kod="zus.dra_rca_wspolnik"),
            "zus.dra_rca_wspolnik",
        ),
    ],
)
def test_reczny_wpis_rozroznia_brak_danych_od_odmowy_z_powodem(tmp_path, monkeypatch, kontekst, blad, kod_odmowy):
    """Ten sam ręczny wpis DRA za grudzień 2026, a błąd z `tryb_skladek_w_miesiacu` zmieniany tylko w jednym miejscu.
    Brak danych (okres ubezpieczenia, lista płac, błąd bez kodu) nie blokuje odnotowania DRA, która już jest złożona.
    Odmowa z kodem zostaje odmową z tym kodem. Na kodzie, który zgłasza każdy błąd spoza listy, trzy pierwsze
    przypadki (braki danych) kończą się wyjątkiem z `odnotuj_zlozenie`, a ostatni (odmowa
    `zus.dra_rca_wspolnik`) zostaje odmową z kodem. Ten sam wpis za grudzień 2026, zmienia się tylko błąd z `tryb_skladek_w_miesiacu`."""
    plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)

    def _tryb_z_bledem(*_argumenty, **_opcje):
        raise blad

    monkeypatch.setattr(skladki_spoleczne, "tryb_skladek_w_miesiacu", _tryb_z_bledem)
    try:
        if kod_odmowy is None:
            polecenia.odnotuj_zlozenie(cfg, conn, kontekst=kontekst, **_reczny_wpis_zus_dra())
            assert conn.execute(
                "SELECT COUNT(*) FROM zlozenie WHERE kanal = 'zus_dra' AND okres = '2026-12'"
            ).fetchone()[0] == 1
        else:
            with pytest.raises(NieprawidloweDaneError) as odmowa:
                polecenia.odnotuj_zlozenie(cfg, conn, kontekst=kontekst, **_reczny_wpis_zus_dra())
            assert odmowa.value.kod == kod_odmowy
            assert conn.execute(
                "SELECT COUNT(*) FROM zlozenie WHERE kanal = 'zus_dra' AND okres = '2026-12'"
            ).fetchone()[0] == 0
    finally:
        conn.close()


def test_usuniecie_wakacji_po_komplecie_platnika_chowa_jego_plik(tmp_path):
    """Usunięcie ulgi po komplecie: niezłożony plik płatnika za ten miesiąc dostaje `.nieaktualny` po zapisie
    DRA właściciela. Stary komplet nie może zostać pod swoją nazwą i wyglądać jak bieżący."""
    _plik_config, cfg, conn = _baza(tmp_path)
    komplet = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-09")
    komplet.parent.mkdir(parents=True, exist_ok=True)
    komplet.write_bytes(b"komplet platnika z wakacjami")
    try:
        wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    finally:
        conn.close()
    assert isinstance(wynik, uslugi_zus.PlikDraKedu)
    assert not komplet.exists()
    assert komplet.with_name(komplet.name + ".nieaktualny").read_bytes() == b"komplet platnika z wakacjami"


def test_wakacje_wpisane_po_dra_wlasciciela_chowaja_jej_plik(tmp_path, monkeypatch):
    """Wpisanie wakacji po DRA: plik właściciela za ten miesiąc, zapisany bez budżetu, dostaje `.nieaktualny`
    po zapisie kompletu płatnika (dwa RCA)."""
    _plik_config, cfg, conn = _baza(tmp_path)
    wlasciciel = _sciezka(cfg, "2026-12")
    wlasciciel.parent.mkdir(parents=True, exist_ok=True)
    wlasciciel.write_bytes(b"dra wlasciciela bez wakacji")
    _ustaw_tryb_wakacji(monkeypatch, _budzet_wakacje_wlasciciela())
    try:
        wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-12", dzis=DZIS)
    finally:
        conn.close()
    assert isinstance(wynik, uslugi_zus.PlikDraRcaKedu)
    assert not wlasciciel.exists()
    assert wlasciciel.with_name(wlasciciel.name + ".nieaktualny").read_bytes() == b"dra wlasciciela bez wakacji"
    assert wynik.sciezka.exists()


def test_zlozony_plik_drugiej_drogi_zostaje_pod_swoja_nazwa(tmp_path):
    """Złożony komplet płatnika nie dostaje `.nieaktualny` po porządkowaniu drugiej drogi. Porządkowanie
    wołane wprost, bo przy złożonym komplecie sam zapis DRA właściciela odmawia wcześniej (`już złożona`)."""
    _plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    komplet = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-09")
    komplet.parent.mkdir(parents=True, exist_ok=True)
    komplet.write_bytes(b"zlozony komplet")
    try:
        uslugi_zlozenia.odnotuj(
            conn, kontekst=kontekst_testowy(), kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-09",
            zlozono="2026-10-20 10:00", plik_zlozony=komplet,
        )
        uslugi_zus._przenies_druga_droge_nieaktualny(cfg, conn, "2026-09", zapisano_platnika=False)
    finally:
        conn.close()
    assert komplet.read_bytes() == b"zlozony komplet"
    assert not komplet.with_name(komplet.name + ".nieaktualny").exists()


def test_podglad_dra_platnika_bez_pliku(tmp_path, conn, kontekst):
    # Podgląd spółki z zatwierdzoną listą: katalog zus zostaje pusty, a kwoty są te same co w późniejszym zapisie.
    cfg = _cfg(tmp_path)
    _trzy_osoby_zatwierdzone(cfg, conn, kontekst)
    katalog = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").parent

    podglad = uslugi_zus.podglad_dra(cfg, conn, "2026-12", dzis=DZIS)

    assert not katalog.exists() or not any(katalog.iterdir())
    assert isinstance(podglad, uslugi_zus.PlikDraRcaKedu)
    zapisany = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert podglad.ix02 == zapisany.ix02
    assert podglad.sha256 == zapisany.sha256


def test_podglad_korekty_przy_osobach_odmawia(tmp_path, conn, kontekst):
    # Korekta wymaga złożonej DRA (tu odnotowanej bez pliku). Przy osobach na etacie odmowa `zus.dra_kedu_osoby`
    # przychodzi przed zapisem, więc podgląd nie zostawia żadnego pliku.
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-12", zlozono="2027-01-15 10:00",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.podglad_dra(cfg, conn, "2026-12", dzis=DZIS, korekta=True)

    assert blad.value.kod == "zus.dra_kedu_osoby"
    assert not uslugi_zus.sciezka_pliku(cfg, "2026-12", 2).exists()
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_podglad_i_zapis_ze_skrotem_jdg_z_osoba_daja_ten_sam_plik(tmp_path, conn, kontekst):
    # Osoba na etacie zamienia DRA właściciela na DRA płatnika. Podgląd i zapis z jego skrótem idą tą samą drogą,
    # więc plik na dysku ma te same bajty co pokazany wydruk.
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    podglad = uslugi_zus.podglad_dra(cfg, conn, "2026-12", dzis=DZIS)
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()

    zapisany = uslugi_zus.zapisz_dra(cfg, conn, "2026-12", dzis=DZIS, oczekiwany_sha256=podglad.sha256)

    assert isinstance(zapisany, uslugi_zus.PlikDraRcaKedu)
    assert zapisany.sha256 == podglad.sha256
    assert zapisany.sciezka.read_bytes() == podglad.xml


def test_zapis_jdg_z_osoba_bez_skrotu_odmawia_jak_dotad(tmp_path, conn, kontekst):
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.zapisz_dra(cfg, conn, "2026-12", dzis=DZIS)

    assert blad.value.kod == "zus.dra_kedu_osoby"
    assert not uslugi_zus.sciezka_pliku(cfg, "2026-12").exists()
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_zapis_ze_starym_skrotem_jdg_z_osoba_odmawia_bez_pliku(tmp_path, conn, kontekst):
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.zapisz_dra(cfg, conn, "2026-12", dzis=DZIS, oczekiwany_sha256="0" * 64)

    assert blad.value.kod == "zus.dra_podglad_nieaktualny"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").exists()


def test_jdg_z_lista_tylko_bez_tytulu_nie_odmawia_dra_wlasciciela(tmp_path, conn, kontekst):
    """W JDG zatwierdzona lista z samą umową o dzieło bez tytułu nie zamyka DRA płatnika, bo blok właściciela
    dokłada się niżej. Test idzie całą drogą do pliku:
    umowa bez tytułu nie wchodzi do RCA, więc w deklaracji są dwie osoby: właściciel i Anna, która od 1.12.2026
    podlega ubezpieczeniom bez wypłaty i ma zerowy blok. Składki społeczne są więc tylko właściciela, od 5652,00:
    1103,27 + 452,16 + 138,47 + 94,39 = 1788,29."""
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _dzielo_bez_tytulu_na_liscie(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert wynik.sciezka.exists()
    assert wynik.liczba_osob == 2
    assert wynik.osob_bez_wyplaty == 1
    assert wynik.skladki_spoleczne == Decimal("1788.29")
    assert PESEL_DZIELO.encode() not in wynik.xml


def _podstaw_blad_nazwy(monkeypatch, nazwa_starego: str) -> None:
    """Zmiana nazwy na `.nieaktualny` nie udaje się tylko dla starego pliku (`OSError`); reszta idzie do prawdziwej funkcji."""
    oryginalna = uslugi_zus.oznacz_plik_nieaktualny

    def _podstawiona(sciezka, *, nadpisz_poprzedni):
        if sciezka.name == nazwa_starego:
            raise OSError("plik zablokowany przez inny program")
        return oryginalna(sciezka, nadpisz_poprzedni=nadpisz_poprzedni)

    monkeypatch.setattr(uslugi_zus, "oznacz_plik_nieaktualny", _podstawiona)


def test_dra_wlasciciela_bez_zmiany_nazwy_pliku_platnika_zostawia_nowy_plik(tmp_path, monkeypatch):
    """Zmiana nazwy starego pliku drugiej drogi nie udaje się (podstawiony `OSError`): nowy plik właściciela
    zostaje pod swoją nazwą, a odmowa wskazuje stary plik płatnika jako nieaktualny. Wcześniej błąd szedł przez
    `except` wokół zapisu, więc nowy plik dostawał `.nieaktualny`."""
    _plik_config, cfg, conn = _baza(tmp_path)
    stary = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-09")
    stary.parent.mkdir(parents=True, exist_ok=True)
    stary.write_bytes(b"komplet platnika sprzed zmiany")
    _podstaw_blad_nazwy(monkeypatch, stary.name)
    try:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    finally:
        conn.close()
    assert blad.value.kod == "zus.dra_druga_droga"
    assert stary.name in str(blad.value)
    assert stary.exists()
    nowy = uslugi_zus.sciezka_pliku(cfg, "2026-09")
    assert nowy.exists()
    assert not nowy.with_name(nowy.name + ".nieaktualny").exists()


def test_dra_platnika_bez_zmiany_nazwy_pliku_wlasciciela_zostawia_nowy_plik(tmp_path, conn, kontekst, monkeypatch):
    """Ta sama reguła z drugiej strony: nieudana zmiana nazwy starego pliku właściciela nie oznacza nowego
    pliku DRA płatnika jako nieaktualnego, a odmowa wskazuje stary plik."""
    _profil_liniowy(conn)
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    stary = uslugi_zus.sciezka_pliku(cfg, "2026-12")
    stary.parent.mkdir(parents=True, exist_ok=True)
    stary.write_bytes(b"dra wlasciciela sprzed zmiany")
    _podstaw_blad_nazwy(monkeypatch, stary.name)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    assert blad.value.kod == "zus.dra_druga_droga"
    assert stary.name in str(blad.value)
    assert stary.exists()
    nowy = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12")
    assert nowy.exists()
    assert not nowy.with_name(nowy.name + ".nieaktualny").exists()
