"""Wybory do zeznania rocznego PIT: przykłady 7a-01 do 7a-08 z planu, na bazie SQLite i prawdziwej usłudze zapisu."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.pit.dane_termin import Rezydencja
from eliczydlo.moduly.pit.dane_zeznanie_skala import Rozliczenie
from eliczydlo.moduly.pit.dane_zeznanie_wybory import RachunekZwrotu, WyboryZeznania
from eliczydlo.moduly.pit.usluga_zeznanie_wybory import RODZAJ_WYBOROW, wybory_zeznania, zapisz_wybory
from eliczydlo.moduly.rdzen import baza, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, zapisz_osobe
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP = "1234567890"
ROZPOCZECIE = date(2024, 1, 10)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)

# Polski IBAN z sumą MOD 97 zgodną, a ostatnia cyfra zmieniona daje sumę niezgodną.
IBAN_POLSKI = "PL61109010140000071219812874"
IBAN_POLSKI_ZLY = "PL61109010140000071219812875"
IBAN_ZAGRANICZNY = "DE89370400440532013000"

RACHUNEK_PRYWATNY = RachunekZwrotu(iban=IBAN_POLSKI, prywatny=True, kraj=None, swift=None, waluta=None)

# Przykład 7a-01: skala, samodzielnie, dzień złożenia 10.03.2027 za rok 2026.
BAZA = WyboryZeznania(
    rok=2026,
    wspolnik_id=None,
    rozliczenie=Rozliczenie.SAMODZIELNIE,
    prawo=None,
    abolicja=None,
    opp_krs=None,
    opp_kwota=None,
    rachunek=None,
    rezydencja=Rezydencja.POLSKA,
    urzad_zagraniczny=None,
    dzien_zeznania=date(2027, 3, 10),
)


def _firma(cechy: Cechy, wspolnicy: tuple[Wspolnik, ...] = ()) -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
        wspolnicy=wspolnicy,
    )


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "wybory_zeznania.sqlite")
    k_firmy = replace(kontekst_testowy(conn), firma=_firma(JDG_SKALA))
    # Zapis oświadczenia wymaga podmiotu, tak jak w testach firmy.
    with transakcja(k_firmy.conn):
        baza.wstaw_podmiot(k_firmy.conn, NIP, ROZPOCZECIE, k_firmy.zegar.teraz())
    yield k_firmy
    conn.close()


def _osoba(k: Kontekst, imie: str, pesel: str) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _spolka(k: Kontekst) -> tuple[Kontekst, tuple[str, str]]:
    """Spółka cywilna z dwoma wspólnikami. Zwraca kontekst z tą firmą i ich id.

    Dwóch, bo spółka z jednym wspólnikiem nie przechodzi walidacji składu.
    """
    k_spolki = replace(k, firma=_firma(SPOLKA_CYWILNA))
    anna = _osoba(k_spolki, "Anna", "85030700009")
    beata = _osoba(k_spolki, "Beata", "44051401458")
    ustaw_wspolnikow(
        k_spolki,
        UstawWspolnikow(
            od=date(2026, 1, 1),
            wspolnicy=(
                UdzialWspolnika(osoba_id=anna, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA),
                UdzialWspolnika(osoba_id=beata, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA),
            ),
        ),
    )
    wiersze = k.conn.execute("SELECT id, osoba_id FROM wspolnik ORDER BY id").fetchall()
    imiona = ("Anna", "Beata")
    wspolnicy = tuple(
        Wspolnik(
            id=str(wiersz[0]),
            nazwa=imie,
            udzial_licznik=1,
            udzial_mianownik=2,
            opodatkowanie=Opodatkowanie.SKALA,
            okno=Okno(od=date(2026, 1, 1), do=None),
        )
        for wiersz, imie in zip(wiersze, imiona, strict=True)
    )
    return replace(k, firma=_firma(SPOLKA_CYWILNA, wspolnicy)), (str(wiersze[0][0]), str(wiersze[1][0]))


# 7a-01: zapis i odczyt dają te same dane.
def test_7a_01_zapis_i_odczyt_daja_te_same_dane(k: Kontekst) -> None:
    zapisz_wybory(k, BAZA)
    assert wybory_zeznania(k, 2026, None) == BAZA


def test_7a_01_brak_wpisu_daje_none(k: Kontekst) -> None:
    assert wybory_zeznania(k, 2026, None) is None


# 7a-02: zmiana dnia zostawia jeden czynny wpis z nowym dniem.
def test_7a_02_zmiana_dnia_zostawia_jeden_czynny_wpis(k: Kontekst) -> None:
    zapisz_wybory(k, BAZA)
    zapisz_wybory(k, replace(BAZA, dzien_zeznania=date(2027, 3, 12)))
    wybory = wybory_zeznania(k, 2026, None)
    assert wybory is not None
    assert wybory.dzien_zeznania == date(2027, 3, 12)
    assert len(usluga_zapisy.oswiadczenia(k, RODZAJ_WYBOROW, Okres.rok(2026))) == 1


# 7a-03: skala bez rozliczenia.
def test_7a_03_skala_bez_rozliczenia_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_wybory(k, replace(BAZA, rozliczenie=None))
    assert blad.value.kod == "pit.zeznanie_brak_rozliczenia"
    assert blad.value.pole == "rozliczenie"


# 7a-04: liniowy z rozliczeniem małżeńskim.
def test_7a_04_liniowy_z_rozliczeniem_odmawia(k: Kontekst) -> None:
    k_liniowy = replace(k, firma=_firma(JDG_LINIOWY))
    with pytest.raises(Odmowa) as blad:
        zapisz_wybory(k_liniowy, replace(BAZA, rozliczenie=Rozliczenie.Z_MALZONKIEM))
    assert blad.value.kod == "pit.zeznanie_zbedne_rozliczenie"


def test_liniowy_bez_rozliczenia_zapisuje_sie(k: Kontekst) -> None:
    k_liniowy = replace(k, firma=_firma(JDG_LINIOWY))
    zapisz_wybory(k_liniowy, replace(BAZA, rozliczenie=None))
    wybory = wybory_zeznania(k_liniowy, 2026, None)
    assert wybory is not None
    assert wybory.rozliczenie is None


# 7a-05: rozliczenie z małżonkiem bez odpowiedzi o prawo do niego.
def test_7a_05_z_malzonkiem_bez_prawa_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_wybory(k, replace(BAZA, rozliczenie=Rozliczenie.Z_MALZONKIEM))
    assert blad.value.kod == "pit.zeznanie_brak_prawa"
    assert blad.value.pole == "prawo"


# 7a-06: zwrot na rachunek firmowy.
def test_7a_06_rachunek_firmowy_odmawia(k: Kontekst) -> None:
    firmowy = replace(RACHUNEK_PRYWATNY, prywatny=False)
    with pytest.raises(Odmowa) as blad:
        zapisz_wybory(k, replace(BAZA, rachunek=firmowy))
    assert blad.value.kod == "pit.rachunek_firmowy"
    assert blad.value.pole == "rachunek"


# 7a-07: numer z błędną cyfrą kontrolną.
def test_7a_07_zla_cyfra_kontrolna_odmawia(k: Kontekst) -> None:
    zly = replace(RACHUNEK_PRYWATNY, iban=IBAN_POLSKI_ZLY)
    with pytest.raises(Odmowa) as blad:
        zapisz_wybory(k, replace(BAZA, rachunek=zly))
    assert blad.value.kod == "pit.rachunek_bledny"


# 7a-07b: zagraniczny rachunek bez SWIFT.
def test_7a_07b_zagraniczny_bez_swift_odmawia(k: Kontekst) -> None:
    bez_swift = RachunekZwrotu(iban=IBAN_ZAGRANICZNY, prywatny=True, kraj="DE", swift=None, waluta="EUR")
    with pytest.raises(Odmowa) as blad:
        zapisz_wybory(k, replace(BAZA, rachunek=bez_swift))
    assert blad.value.kod == "pit.rachunek_bledny"


def test_zagraniczny_z_krajem_i_swift_zapisuje_sie(k: Kontekst) -> None:
    z_swift = RachunekZwrotu(iban=IBAN_ZAGRANICZNY, prywatny=True, kraj="DE", swift="COBADEFFXXX", waluta="EUR")
    zapisz_wybory(k, replace(BAZA, rachunek=z_swift))
    wybory = wybory_zeznania(k, 2026, None)
    assert wybory is not None
    assert wybory.rachunek == z_swift


# 7a-08: każdy wspólnik ma własny wpis.
def test_7a_08_wspolnicy_maja_wlasne_wpisy(k: Kontekst) -> None:
    k_spolki, (pierwszy, drugi) = _spolka(k)
    zapisz_wybory(k_spolki, replace(BAZA, wspolnik_id=pierwszy, dzien_zeznania=date(2027, 3, 10)))
    zapisz_wybory(k_spolki, replace(BAZA, wspolnik_id=drugi, dzien_zeznania=date(2027, 3, 12)))
    wybory_pierwszego = wybory_zeznania(k_spolki, 2026, pierwszy)
    wybory_drugiego = wybory_zeznania(k_spolki, 2026, drugi)
    assert wybory_pierwszego is not None and wybory_pierwszego.dzien_zeznania == date(2027, 3, 10)
    assert wybory_drugiego is not None and wybory_drugiego.dzien_zeznania == date(2027, 3, 12)
