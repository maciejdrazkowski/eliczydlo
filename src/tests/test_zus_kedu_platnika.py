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
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zus.kedu import PRZESTRZEN_NAZW
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

PESEL_PRACOWNIK = "90010100009"  # 1990-01-01, jak w test_place_lista.py
PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20, jak w test_place_lista.py
PESEL_ZARZAD = "76010100003"  # 1976-01-01, suma kontrolna sprawdzona ręcznie
NAZWA = "PRZYKLAD SP Z O O"
DZIS = date(2026, 12, 10)
NS = {"k": PRZESTRZEN_NAZW}


def _cfg(tmp_path, *, forma: str = "sp_zoo", nazwa: str | None = NAZWA) -> Konfiguracja:
    zus = {} if nazwa is None else {"nazwa_skrocona_platnika": nazwa}
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": forma},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "zus": zus,
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _stopa(cfg, conn: sqlite3.Connection, kontekst) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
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


def _trzy_osoby_zatwierdzone(cfg, conn, kontekst) -> None:
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycje = (
        (_umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa"), "6000.00"),
        (
            _umowa(
                cfg, conn, kontekst, imie="Jan", nazwisko="Zlecenie",
                pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
                kod_tytulu="041100", kup="procent20",
            ),
            "3000.00",
        ),
        (
            _umowa(
                cfg, conn, kontekst, imie="Piotr", nazwisko="Zarzad",
                pesel=PESEL_ZARZAD, rodzaj="powolanie", kod_tytulu="225000",
            ),
            "2000.00",
        ),
    )
    for umowa_id, brutto in pozycje:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst=brutto,
        )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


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

    # Plik na dysku to dokładnie te bajty, a skrót idzie z nich.
    assert wynik.sciezka.name == "2026-12-dra-platnika-kedu.xml"
    assert wynik.sciezka.read_bytes() == wynik.xml
    assert wynik.sha256 == hashlib.sha256(wynik.xml).hexdigest()

    # Wydruk kontrolny: bez PESEL-u i bez nazwisk, z sumami.
    wydruk = uslugi_zus.opis_wyniku_platnika(wynik)
    assert "Do zapłaty (IX.02): 3815.67 zł" in wydruk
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


def test_jdg_odmowa_bez_pliku(tmp_path, conn, kontekst):
    # Tor JDG z pracownikami to osobny etap (E3d): tu odmowa, zanim cokolwiek ruszy.
    cfg = _cfg(tmp_path, forma="jdg")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_rca_forma"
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
