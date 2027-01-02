"""Zgłoszenia do ZUS (N07-2-6). Oczekiwane wartości są z przykładów B-01 do B-08 i z opisu kroku, nie z funkcji testowanych."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_osoby import Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_zgloszenia
from eliczydlo.moduly.zus.dane_kartoteka import RodzajWspolnika, ZapiszOkresWspolnika, ZmianaPodstawy
from eliczydlo.moduly.zus.dane_terminy import Platnik
from eliczydlo.moduly.zus.dane_zgloszenia import (
    DaneZgloszeniaPlatnika,
    OdnotujZgloszenie,
    RodzajDokumentu,
    ZdarzeniePlatnika,
)
from eliczydlo.moduly.zus.reguly_zgloszenia import WYBOR_ZGLOSZENIA_PLATNIKA
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
BRAK_ADRESU_WSPOLNIKA = None
PESEL_WSPOLNIKA = "85030700009"
NIP_WSPOLNIKA = "5260250274"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _wynik(przepisy: ZbiorPrzepisow, dane: DaneZgloszeniaPlatnika, cechy: Cechy) -> Obliczenie:
    return policz(WYBOR_ZGLOSZENIA_PLATNIKA, dane, cechy=cechy, na_dzien=dane.dzien, przepisy=przepisy)


# Przykłady B-01 do B-08 kroku 6: forma, płatnik, zdarzenie, dzień, termin, droga i dokument.
@pytest.mark.parametrize(
    ("numer", "cechy", "platnik", "zdarzenie", "dzien", "termin", "droga", "dokument"),
    [
        ("B-01", JDG, Platnik.FIRMA, ZdarzeniePlatnika.NOWY_PLATNIK, date(2026, 10, 1), date(2026, 10, 8), "CEIDG_ALBO_ZUS", "wpis do CEIDG"),
        ("B-02", SPOLKA_ZOO, Platnik.FIRMA, ZdarzeniePlatnika.NOWY_PLATNIK, date(2026, 10, 1), date(2026, 10, 8), "URZAD_SKARBOWY", "dane uzupełniające, bez ZPA"),
        ("B-03", SPOLKA_ZOO, Platnik.FIRMA, ZdarzeniePlatnika.ZMIANA_DANYCH_PLATNIKA, date(2027, 3, 1), date(2027, 3, 8), "URZAD_SKARBOWY", "dane uzupełniające, bez ZPA"),
        ("B-04", SPOLKA_CYWILNA, Platnik.FIRMA, ZdarzeniePlatnika.NOWY_PLATNIK, date(2028, 10, 31), date(2028, 11, 7), "ZUS", "ZPA"),
        ("B-06", SPOLKA_CYWILNA, Platnik.WLASCICIEL, ZdarzeniePlatnika.NOWY_PLATNIK, date(2026, 10, 1), date(2026, 10, 8), "CEIDG_ALBO_ZUS", "wpis do CEIDG"),
        ("B-07", SPOLKA_ZOO, Platnik.WLASCICIEL, ZdarzeniePlatnika.NOWY_PLATNIK, date(2026, 10, 1), date(2026, 10, 8), "ZUS", "ZFA"),
        ("B-08", JDG, Platnik.FIRMA, ZdarzeniePlatnika.NOWY_PLATNIK, date(2025, 2, 7), date(2025, 2, 14), "CEIDG_ALBO_ZUS", "wpis do CEIDG"),
    ],
)
def test_zgloszenie_platnika_przyklady_b(
    przepisy: ZbiorPrzepisow,
    numer: str,
    cechy: Cechy,
    platnik: Platnik,
    zdarzenie: ZdarzeniePlatnika,
    dzien: date,
    termin: date,
    droga: str,
    dokument: str,
) -> None:
    wynik = _wynik(przepisy, DaneZgloszeniaPlatnika(zdarzenie=zdarzenie, dzien=dzien, platnik=platnik), cechy)
    assert wynik.termin("zus.termin_zgloszenia") is not None, numer
    assert wynik.termin("zus.termin_zgloszenia").dzien == termin, numer
    assert wynik.ustalenie("droga").wartosc == droga, numer
    assert wynik.ustalenie("dokument").wartosc == dokument, numer


def test_b05_spolka_cywilna_od_1_11_2028_to_odmowa_ceidg(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneZgloszeniaPlatnika(
        zdarzenie=ZdarzeniePlatnika.NOWY_PLATNIK, dzien=date(2028, 11, 1), platnik=Platnik.FIRMA
    )
    with pytest.raises(Odmowa) as blad:
        _wynik(przepisy, dane, SPOLKA_CYWILNA)
    assert blad.value.kod == "zus.spolka_cywilna_przez_ceidg"


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zgloszenia.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR, firma=firma)
    conn.close()


def _wspolnik(k: Kontekst) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Anna",
            nazwisko="Testowa",
            pesel=PESEL_WSPOLNIKA,
            data_urodzenia=None,
            kobieta=True,
            nip=NIP_WSPOLNIKA,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU_WSPOLNIKA,
            kod_urzedu_skarbowego=None,
        ),
    )


def _potwierdzony(k: Kontekst, podglad: object) -> Kontekst:
    return replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))


def _zapis_okresu(
    k: Kontekst, osoba_id: int, id_okresu: int | None, od: date, do: date | None, trwa: bool
) -> int:
    p = ZapiszOkresWspolnika(
        id=id_okresu,
        osoba_id=osoba_id,
        rodzaj=RodzajWspolnika.JEDNOOSOBOWA_ZOO,
        kod_tytulu="0510",
        od=od,
        do=do,
        trwa=trwa,
        zgloszono=None,
        chorobowa=False,
        wniosek_er=False,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
    )
    podglad = usluga_kartoteka.podglad_zapisz_okres_wspolnika(k, p)
    return usluga_kartoteka.zapisz_okres_wspolnika(_potwierdzony(k, podglad), p).id


def _odnotuj(k: Kontekst, osoba_id: int, okres_id: int, rodzaj: RodzajDokumentu, zdarzenie: date, zlozono: date) -> int:
    return usluga_zgloszenia.odnotuj_zgloszenie(
        k,
        OdnotujZgloszenie(
            osoba_id=osoba_id,
            rodzaj=rodzaj,
            zdarzenie=zdarzenie,
            zlozono=zlozono,
            kanal=KanalZlozenia.CEIDG,
            okres_wspolnika_id=okres_id,
        ),
    )


def test_odnotowanie_blokuje_zmiane_okresu(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _zapis_okresu(k, wspolnik, None, date(2026, 1, 1), None, trwa=True)
    assert usluga_zgloszenia.zgloszenie_zlozone(k, okres) is False
    _odnotuj(k, wspolnik, okres, RodzajDokumentu.ZUA, date(2026, 1, 1), date(2026, 1, 5))
    assert usluga_zgloszenia.zgloszenie_zlozone(k, okres) is True
    zmiana = ZapiszOkresWspolnika(
        id=okres,
        osoba_id=wspolnik,
        rodzaj=RodzajWspolnika.JEDNOOSOBOWA_ZOO,
        kod_tytulu="0510",
        od=date(2026, 2, 1),
        do=None,
        trwa=True,
        zgloszono=None,
        chorobowa=False,
        wniosek_er=False,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_kartoteka.podglad_zapisz_okres_wspolnika(k, zmiana)
    assert blad.value.kod == "zus.okres_zgloszony"
    assert blad.value.pole == "okres_wspolnika_id"


def test_cofniecie_zdejmuje_blokade_zmiany_okresu(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _zapis_okresu(k, wspolnik, None, date(2026, 1, 1), None, trwa=True)
    zlozenie = _odnotuj(k, wspolnik, okres, RodzajDokumentu.ZUA, date(2026, 1, 1), date(2026, 1, 5))
    usluga_zlozenia.cofnij_zlozenie(k, zlozenie, "Wpisano omyłkowo.")
    assert usluga_zgloszenia.zgloszenie_zlozone(k, okres) is False
    _zapis_okresu(k, wspolnik, okres, date(2026, 2, 1), None, trwa=True)


def test_zgloszenie_z_przyszlosci_to_odmowa(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _zapis_okresu(k, wspolnik, None, date(2026, 1, 1), None, trwa=True)
    with pytest.raises(Odmowa) as blad:
        _odnotuj(k, wspolnik, okres, RodzajDokumentu.ZUA, date(2026, 1, 1), date(2027, 1, 3))
    assert blad.value.kod == "zus.zgloszenie_z_przyszlosci"
    assert blad.value.pole == "zlozono"


def test_zwua_na_koniec_grudnia_2026_ma_termin_7_01_2027_i_zalatwiono_po_odnotowaniu(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _zapis_okresu(k, wspolnik, None, date(2026, 1, 1), date(2026, 12, 31), trwa=False)
    przed = usluga_zgloszenia.zobowiazania_zgloszen(k, Okres.miesiac(2026, 12))
    zwua = [z for z in przed if z.encja_id == f"{okres}:ZWUA"]
    assert len(zwua) == 1
    assert zwua[0].termin.dzien == date(2027, 1, 7)
    assert zwua[0].zalatwiono is None
    po_zlozeniu = replace(k, zegar=Zegar(datetime(2027, 1, 6, 12, 0, tzinfo=WARSZAWA)))
    _odnotuj(po_zlozeniu, wspolnik, okres, RodzajDokumentu.ZWUA, date(2026, 12, 31), date(2027, 1, 5))
    po = usluga_zgloszenia.zobowiazania_zgloszen(po_zlozeniu, Okres.miesiac(2026, 12))
    zwua_po = [z for z in po if z.encja_id == f"{okres}:ZWUA"]
    assert len(zwua_po) == 1
    assert zwua_po[0].zalatwiono == date(2027, 1, 5)
