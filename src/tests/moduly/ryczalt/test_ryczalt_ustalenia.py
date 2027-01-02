"""Ustalenia podatnika ryczałtu (N02-1-12): przykłady W1 do W15 z opisu kroku, odmowy i odczyty.

Oczekiwane wartości są przepisane z tabeli przykładów i z opisu kroku, a nie policzone funkcjami, które testujemy.
Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import baza
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen.dane_firma import TrybZaliczekPit
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_profile import ZmienPit
from eliczydlo.moduly.rdzen.usluga_firma import tryb_zaliczek
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, wspolnicy, zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_profile import zmien_profil_pit
from eliczydlo.moduly.ryczalt import usluga_ustalenia as usluga
from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ustalenia import (
    CofnijUstalenie,
    KolejnoscDnia,
    PokazUstalenia,
    PotwierdzPunkt4Poza,
    RozliczenieNajmu,
    SposobWplat,
    TabelaUstalen,
    ZapiszPunkt4Poza,
    ZapiszRozliczenieNajmu,
    ZapiszSposobWplat,
)
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP = "1234567890"
POCZATEK = date(2026, 1, 1)
ROK_2026 = Okres.rok(2026)
DZIEN_WSPOLNIKOW = date(2026, 12, 31)
PESEL_ANNY = "85030700009"
PESEL_BEATY = "44051401458"
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.ZWOLNIONY)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "ustalenia.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    # Domyślna firma testowa: JDG na skali, KPiR, od 1.01.2026.
    return kontekst_testowy(conn)


@pytest.fixture
def k_ryczalt(conn: sqlite3.Connection) -> Kontekst:
    # Baza z formą i VAT, którą czyta zapis profilu PIT, oraz firma na ryczałcie w całym roku.
    k_bazowy = kontekst_testowy(conn)
    teraz = k_bazowy.zegar.teraz()
    with transakcja(conn):
        baza.wstaw_podmiot(conn, NIP, POCZATEK, teraz)
        zmien_od(
            conn,
            "forma_prawna",
            POCZATEK,
            {"forma": Forma.JDG.name, "ksiega": Ksiega.EWIDENCJA_RYCZALTU.name},
            teraz=teraz,
        )
        zmien_od(
            conn,
            "profil_vat",
            POCZATEK,
            {"status": "czynny", "czestotliwosc_jpk": "miesieczna", "metoda_kasowa": 0, "podstawa": "start"},
            teraz=teraz,
        )
    return _firma(k_bazowy, _caly_rok(JDG_RYCZALT))


def _firma(k: Kontekst, okresy: tuple[OkresCech, ...], wspolnicy: tuple[Wspolnik, ...] = ()) -> Kontekst:
    return replace(k, firma=Firma(id="firma-testowa", nazwa="Firma testowa", okresy=okresy, wspolnicy=wspolnicy))


def _caly_rok(cechy: Cechy) -> tuple[OkresCech, ...]:
    return (OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),)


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


def _udzial(osoba_id: int) -> UdzialWspolnika:
    return UdzialWspolnika(osoba_id=osoba_id, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA)


def _odswiez(k: Kontekst) -> Kontekst:
    """Firma wczytuje wspólników z bazy, tak jak przy każdym poleceniu programu."""
    wiersze = k.conn.execute(
        'SELECT id, nazwa, udzial_licznik, udzial_mianownik, forma, od, "do" FROM wspolnik ORDER BY id'
    ).fetchall()
    wspolnicy_firmy = tuple(
        Wspolnik(
            id=str(wid),
            nazwa=nazwa,
            udzial_licznik=licznik,
            udzial_mianownik=mianownik,
            opodatkowanie=Opodatkowanie[forma],
            okno=Okno(date.fromisoformat(od), None if do is None else date.fromisoformat(do)),
        )
        for wid, nazwa, licznik, mianownik, forma, od, do in wiersze
    )
    return replace(k, firma=replace(k.firma, wspolnicy=wspolnicy_firmy))


def _spolka(k: Kontekst) -> tuple[Kontekst, int, int]:
    """Spółka cywilna od 2026 roku z dwiema osobami po 1/2, wczytana z bazy."""
    k = _firma(k, _caly_rok(SPOLKA_CYWILNA))
    anna = _osoba(k, "Anna", PESEL_ANNY)
    beata = _osoba(k, "Beata", PESEL_BEATY)
    ustaw_wspolnikow(k, UstawWspolnikow(od=POCZATEK, wspolnicy=(_udzial(anna), _udzial(beata))))
    return _odswiez(k), anna, beata


def _wspolnik_id(k: Kontekst, osoba_id: int) -> str:
    for wiersz in wspolnicy(k, DZIEN_WSPOLNIKOW):
        if wiersz.osoba_id == osoba_id:
            return wiersz.id
    raise AssertionError("Na ten dzień nie ma wspólnika tej osoby.")


def _punkt4(kwota: str, dzien: date = date(2026, 3, 1), numer: str = "1") -> ZapiszPunkt4Poza:
    return ZapiszPunkt4Poza(
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        wspolnik_id=None,
        dzien=dzien,
        numer=numer,
        kwota=Decimal(kwota),
        kolejnosc=KolejnoscDnia.PRZED,
    )


def _nie_do_31_03() -> PotwierdzPunkt4Poza:
    return PotwierdzPunkt4Poza(
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        wspolnik_id=None,
        rok=2026,
        do=date(2026, 3, 31),
        ma_przychody=False,
    )


# W1: WEDLUG_UDZIALU 1/2 od 1.01.2026, `do` puste → wiersz `wedlug_udzialu:1/2`, koniec 31.12.2026.
def test_w1_wedlug_udzialu_bez_konca_konczy_sie_na_koniec_roku(k: Kontekst) -> None:
    usluga.zapisz_rozliczenie_najmu(
        k, ZapiszRozliczenieNajmu(POCZATEK, None, RozliczenieNajmu.WEDLUG_UDZIALU, 1, 2, None)
    )
    wiersz = rdzen_zapisy.oswiadczenie(k, usluga.RODZAJ_NAJMU, usluga.KOD_NAJMU, ROK_2026)
    assert wiersz is not None
    assert wiersz.wartosc == "wedlug_udzialu:1/2"
    assert wiersz.do == date(2026, 12, 31)


# W2: WEDLUG_UDZIALU bez udziału → `ryczalt.brak_danych_oswiadczenia`, nic nie zapisane.
def test_w2_wedlug_udzialu_bez_udzialu_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_rozliczenie_najmu(
            k, ZapiszRozliczenieNajmu(POCZATEK, None, RozliczenieNajmu.WEDLUG_UDZIALU, None, None, None)
        )
    assert blad.value.kod == "ryczalt.brak_danych_oswiadczenia"
    assert rdzen_zapisy.oswiadczenia(k, usluga.RODZAJ_NAJMU, ROK_2026) == ()


# W3: CALOSC_PODATNIK bez daty → odmowa; z datą 10.02.2026 → zapis z tą datą.
def test_w3_calosc_bez_daty_odmawia_a_z_data_zapisuje(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_rozliczenie_najmu(
            k, ZapiszRozliczenieNajmu(POCZATEK, None, RozliczenieNajmu.CALOSC_PODATNIK, None, None, None)
        )
    assert blad.value.kod == "ryczalt.brak_danych_oswiadczenia"

    usluga.zapisz_rozliczenie_najmu(
        k,
        ZapiszRozliczenieNajmu(POCZATEK, None, RozliczenieNajmu.CALOSC_PODATNIK, None, None, date(2026, 2, 10)),
    )
    wiersz = rdzen_zapisy.oswiadczenie(k, usluga.RODZAJ_NAJMU, usluga.KOD_NAJMU, ROK_2026)
    assert wiersz is not None
    assert wiersz.data_oswiadczenia == date(2026, 2, 10)


# W4: drugie rozliczenie w tym samym oknie → `ryczalt.ustalenie_nachodzi`.
def test_w4_drugie_rozliczenie_w_tym_samym_oknie_nachodzi(k: Kontekst) -> None:
    usluga.zapisz_rozliczenie_najmu(
        k, ZapiszRozliczenieNajmu(POCZATEK, None, RozliczenieNajmu.WEDLUG_UDZIALU, 1, 2, None)
    )
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_rozliczenie_najmu(
            k,
            ZapiszRozliczenieNajmu(date(2026, 3, 1), None, RozliczenieNajmu.TYLKO_PODATNIK, None, None, None),
        )
    assert blad.value.kod == "ryczalt.ustalenie_nachodzi"


# W5: punkt 4 spoza firmy: 1.03.2026, 80 000, PRZED → 8 000 000 gr, czyli 80 000 zł.
def test_w5_punkt4_spoza_firmy_zapisuje_kwote_przed_wpisami_firmy(k: Kontekst) -> None:
    usluga.zapisz_punkt4_poza(k, _punkt4("80000"))
    kwota = rdzen_zapisy.kwota_wpisana(
        k, usluga.RODZAJ_KWOT_POZA_FIRMA, "dzialalnosc/przed/1", Okres(date(2026, 3, 1), date(2026, 3, 1))
    )
    assert kwota == Decimal("80000")


# W6: po W5 odpowiedź „nie” do 31.03.2026 → `ryczalt.punkt4_sprzeczne`.
def test_w6_nie_do_31_03_przy_kwocie_w_zakresie_sprzeczne(k: Kontekst) -> None:
    usluga.zapisz_punkt4_poza(k, _punkt4("80000"))
    with pytest.raises(Odmowa) as blad:
        usluga.potwierdz_punkt4_poza(k, _nie_do_31_03())
    assert blad.value.kod == "ryczalt.punkt4_sprzeczne"


# W7: kwota 0 → `ryczalt.kwota_niedodatnia`, nic nie zapisane.
def test_w7_kwota_zero_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_punkt4_poza(k, _punkt4("0"))
    assert blad.value.kod == "ryczalt.kwota_niedodatnia"
    assert rdzen_zapisy.kwoty_wpisane(k, usluga.RODZAJ_KWOT_POZA_FIRMA, ROK_2026) == ()


# W8: cofnięcie W5, potem W6 → oba przyjęte.
def test_w8_po_cofnieciu_kwoty_nie_do_31_03_jest_przyjete(k: Kontekst) -> None:
    wynik = usluga.zapisz_punkt4_poza(k, _punkt4("80000"))
    usluga.cofnij_ustalenie(k, CofnijUstalenie(TabelaUstalen.KWOTA, wynik.id, "Pomyłka w dowodzie."))
    usluga.potwierdz_punkt4_poza(k, _nie_do_31_03())
    odpowiedz = rdzen_zapisy.oswiadczenie(
        k, usluga.RODZAJ_POTWIERDZENIA, "dzialalnosc", Okres(date(2026, 1, 1), date(2026, 3, 31))
    )
    assert odpowiedz is not None
    assert odpowiedz.wartosc == "nie"


# W9: wspólnik, sposób wpłat 2026, KWARTALNIE → oświadczenie `kwartalne` z osoba_id; sposob_wplat daje KWARTALNIE.
def test_w9_wspolnik_zapisuje_oswiadczenie_z_osoba_i_odczytuje_kwartalnie(k: Kontekst) -> None:
    spolka, anna, _beata = _spolka(k)
    wspolnik_id = _wspolnik_id(spolka, anna)
    usluga.zapisz_sposob_wplat(spolka, ZapiszSposobWplat(2026, wspolnik_id, SposobWplat.KWARTALNE))
    wiersz = rdzen_zapisy.oswiadczenie(spolka, usluga.RODZAJ_SPOSOBU, usluga.KOD_SPOSOBU, ROK_2026, anna)
    assert wiersz is not None
    assert wiersz.wartosc == "kwartalne"
    assert usluga.sposob_wplat(spolka, 2026, wspolnik_id) is SposobWplat.KWARTALNE


# W10: JDG na ryczałcie od 1.01.2026, KWARTALNIE → zmiana `profil_pit.zaliczki` od 1.01.2026, bez oświadczenia.
def test_w10_jdg_na_ryczalcie_zapisuje_zaliczki_w_profilu_pit(k_ryczalt: Kontekst) -> None:
    usluga.zapisz_sposob_wplat(k_ryczalt, ZapiszSposobWplat(2026, None, SposobWplat.KWARTALNE))
    assert tryb_zaliczek(k_ryczalt, POCZATEK) is TrybZaliczekPit.KWARTALNE
    assert rdzen_zapisy.oswiadczenia(k_ryczalt, usluga.RODZAJ_SPOSOBU, ROK_2026) == ()


# W11: JDG na ryczałcie: zaliczki puste / uproszczone / miesięczne do 30.06 i kwartalne od 1.07 → None / None / zmiana.
def test_w11_puste_zaliczki_daja_none(k_ryczalt: Kontekst) -> None:
    with transakcja(k_ryczalt.conn):
        zmien_profil_pit(k_ryczalt, ZmienPit(POCZATEK, Opodatkowanie.RYCZALT, None))
    assert usluga.sposob_wplat(k_ryczalt, 2026, None) is None


def test_w11_uproszczone_zaliczki_daja_none(k_ryczalt: Kontekst) -> None:
    with transakcja(k_ryczalt.conn):
        zmien_profil_pit(k_ryczalt, ZmienPit(POCZATEK, Opodatkowanie.RYCZALT, TrybZaliczekPit.UPROSZCZONE))
    assert usluga.sposob_wplat(k_ryczalt, 2026, None) is None


def test_w11_miesieczne_do_30_06_i_kwartalne_od_1_07_zmiana_sposobu(k_ryczalt: Kontekst) -> None:
    with transakcja(k_ryczalt.conn):
        zmien_profil_pit(k_ryczalt, ZmienPit(POCZATEK, Opodatkowanie.RYCZALT, TrybZaliczekPit.MIESIECZNE))
        zmien_profil_pit(
            k_ryczalt, ZmienPit(date(2026, 7, 1), Opodatkowanie.RYCZALT, TrybZaliczekPit.KWARTALNE)
        )
    with pytest.raises(Odmowa) as blad:
        usluga.sposob_wplat(k_ryczalt, 2026, None)
    assert blad.value.kod == "ryczalt.zmiana_sposobu"


# W12: JDG na skali z najmem, MIESIECZNIE → oświadczenie `miesieczne`, osoba_id puste.
def test_w12_jdg_na_skali_zapisuje_oswiadczenie_bez_osoby(k: Kontekst) -> None:
    usluga.zapisz_sposob_wplat(k, ZapiszSposobWplat(2026, None, SposobWplat.MIESIECZNE))
    wiersz = rdzen_zapisy.oswiadczenie(k, usluga.RODZAJ_SPOSOBU, usluga.KOD_SPOSOBU, ROK_2026)
    assert wiersz is not None
    assert wiersz.wartosc == "miesieczne"
    assert wiersz.osoba_id is None
    assert usluga.sposob_wplat(k, 2026, None) is SposobWplat.MIESIECZNE


# W13: W3 z 2026 r., pytanie o 15.03.2027 bez nowego ustalenia → CALOSC_PODATNIK.
def test_w13_po_koncu_rozliczenia_obowiazuje_ostatnie_ustalenie(k: Kontekst) -> None:
    usluga.zapisz_rozliczenie_najmu(
        k,
        ZapiszRozliczenieNajmu(POCZATEK, None, RozliczenieNajmu.CALOSC_PODATNIK, None, None, date(2026, 2, 10)),
    )
    ustalenie = usluga.rozliczenie_najmu(k, date(2027, 3, 15))
    assert ustalenie is not None
    assert ustalenie.sposob is RozliczenieNajmu.CALOSC_PODATNIK


# W14: rozliczenie od 1.12.2026 do 31.01.2027 → `ryczalt.ustalenie_jeden_rok`.
def test_w14_rozliczenie_przez_dwa_lata_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_rozliczenie_najmu(
            k,
            ZapiszRozliczenieNajmu(
                date(2026, 12, 1), date(2027, 1, 31), RozliczenieNajmu.TYLKO_PODATNIK, None, None, None
            ),
        )
    assert blad.value.kod == "ryczalt.ustalenie_jeden_rok"


# W15: sposób wpłat: spółka cywilna bez wspólnika / spółka z o.o. → `ryczalt.u_wspolnika` / `ryczalt.spolka_zoo`.
def test_w15_spolka_cywilna_bez_wspolnika_odmawia(k: Kontekst) -> None:
    spolka = _firma(k, _caly_rok(SPOLKA_CYWILNA))
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_sposob_wplat(spolka, ZapiszSposobWplat(2026, None, SposobWplat.KWARTALNE))
    assert blad.value.kod == "ryczalt.u_wspolnika"


def test_w15_spolka_z_oo_odmawia(k: Kontekst) -> None:
    spolka = _firma(k, _caly_rok(SPOLKA_ZOO))
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_sposob_wplat(spolka, ZapiszSposobWplat(2026, None, SposobWplat.KWARTALNE))
    assert blad.value.kod == "ryczalt.spolka_zoo"


# Odczyty i cofnięcie: lista pokazuje wpisy roku, cofnięcie nie rusza wpisów spoza ustaleń ryczałtu.
def test_lista_ustalen_pokazuje_najem_i_kwote_punktu_4(k: Kontekst) -> None:
    usluga.zapisz_rozliczenie_najmu(
        k, ZapiszRozliczenieNajmu(POCZATEK, None, RozliczenieNajmu.WEDLUG_UDZIALU, 1, 2, None)
    )
    usluga.zapisz_punkt4_poza(k, _punkt4("80000"))
    lista = usluga.ustalenia(k, PokazUstalenia(2026, None))
    assert [(w.rodzaj, w.tabela) for w in lista.wiersze] == [
        (usluga.RODZAJ_NAJMU, TabelaUstalen.OSWIADCZENIE),
        (usluga.RODZAJ_KWOT_POZA_FIRMA, TabelaUstalen.KWOTA),
    ]
    assert lista.wiersze[1].kwota == Decimal("80000")


def test_cofniecie_cudzego_wpisu_odmawia(k: Kontekst) -> None:
    wpis_id = rdzen_zapisy.zapisz_oswiadczenie(k, "rdzen.inny", "kod", ROK_2026, "tak", None)
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_ustalenie(k, CofnijUstalenie(TabelaUstalen.OSWIADCZENIE, wpis_id, "Pomyłka."))
    assert blad.value.kod == "rdzen.wpisu_nie_ma"
