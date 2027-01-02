"""Terminy zgłoszeń do ZUS umów płacowych: przykłady 1 do 17 z opisu kroku.

Oczekiwane daty są przepisane z przykładów opisu, a nie liczone usługą. Osoby i firma są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place.dane_terminy_zgloszen import (
    DaneTerminuZgloszenia,
    DokumentZus,
    PytanieTerminow,
    ZdarzenieZgloszenia,
)
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, InnyTytul, Kup, RodzajUmowy
from eliczydlo.moduly.place.reguly_terminy_zgloszen import WYBOR_TERMIN_ZGLOSZENIA_SZCZEGOLNY
from eliczydlo.moduly.place.usluga_terminy_zgloszen import terminy_umowy, zobowiazania_zgloszenia
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    KanalZlozenia,
    NoweZlozenie,
    StatusZlozenia,
    ZrodloZlozenia,
)
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_zlozenia import zapisz_zlozenie
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import WARSZAWA
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "terminy_zgloszen.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2024, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(polaczenie), firma=firma, przepisy=przepisy)
    polaczenie.close()


def _odmowa(kod: str, wywolanie: Callable[[], object]) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    assert blad.value.kod == kod
    return blad.value


def _termin_reguly(
    przepisy: ZbiorPrzepisow,
    zdarzenie: ZdarzenieZgloszenia,
    dzien: date,
    termin_skladek: date | None = None,
) -> date:
    o = policz(
        WYBOR_TERMIN_ZGLOSZENIA_SZCZEGOLNY,
        DaneTerminuZgloszenia(zdarzenie=zdarzenie, termin_skladek=termin_skladek),
        cechy=JDG,
        na_dzien=dzien,
        przepisy=przepisy,
    )
    wartosc = o.ustalenie("termin").wartosc
    assert isinstance(wartosc, date)
    return wartosc


def _osoba(k: Kontekst, data_urodzenia: date = date(1980, 1, 1)) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowy",
            pesel=None,
            data_urodzenia=data_urodzenia,
            kobieta=False,
            nip=None,
            rola=Rola.PRACOWNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _umowa(
    k: Kontekst,
    osoba_id: int,
    rodzaj: RodzajUmowy,
    od: date,
    do: date | None = None,
    *,
    skladki: tuple[Skladka, ...] = WSZYSTKIE_SKLADKI,
    inny_tytul: InnyTytul | None = None,
) -> int:
    pracownik = rodzaj is RodzajUmowy.UMOWA_O_PRACE
    return dodaj_umowe(
        k,
        DodajUmowe(
            osoba_id=osoba_id,
            rodzaj=rodzaj,
            kontrakt_menedzerski=False,
            od=od,
            do=do,
            wynagradzany=True,
            kup=Kup.PODSTAWOWE,
            pit2=False,
            pit2_platnikow=None,
            wniosek_31c=False,
            inny_tytul=inny_tytul,
            inny_tytul_data=None,
            zarzad_inny_platnik=None,
            wymiar_licznik=1 if pracownik else None,
            wymiar_mianownik=1 if pracownik else None,
            norma_dobowa=Decimal(8) if pracownik else None,
            dzielo_na_rzecz_pracodawcy=None,
            zwolnienie_fp=None,
            zwolnienie_fp_data=None,
            naleznosc_umowy=None,
            naleznosc_nieokreslona=False,
            dzialalnosc_oswiadczenie_data=None,
            skladki=skladki,
        ),
    ).umowa_id


def _pytanie(
    umowa_id: int,
    *,
    art_18_ust_12: bool = False,
    termin_skladek: date | None = None,
    zmiana_danych: date | None = None,
    zmiana_tytulu: date | None = None,
    decyzja_pip: date | None = None,
) -> PytanieTerminow:
    return PytanieTerminow(
        umowa_id=umowa_id,
        art_18_ust_12=art_18_ust_12,
        termin_skladek=termin_skladek,
        zmiana_danych=zmiana_danych,
        zmiana_tytulu=zmiana_tytulu,
        decyzja_pip=decyzja_pip,
    )


# Przykłady 3, 4, 6, 9, 10, 11, 12 z opisu: sama reguła terminu szczególnego.


def test_przyklad_3_pracownik_art18_termin_skladek(przepisy: ZbiorPrzepisow) -> None:
    dzien = _termin_reguly(
        przepisy, ZdarzenieZgloszenia.POWSTANIE_ART_18, date(2027, 6, 1), termin_skladek=date(2027, 7, 15)
    )
    assert dzien == date(2027, 7, 15)


def test_przyklad_4_pracownik_art18_brak_terminu_skladek(przepisy: ZbiorPrzepisow) -> None:
    odmowa = _odmowa(
        "place.brak_terminu_skladek",
        lambda: _termin_reguly(przepisy, ZdarzenieZgloszenia.POWSTANIE_ART_18, date(2027, 6, 1), None),
    )
    assert odmowa.pole == "termin_skladek"


def test_przyklad_6_ustanie_art18_30_dni(przepisy: ZbiorPrzepisow) -> None:
    assert _termin_reguly(przepisy, ZdarzenieZgloszenia.USTANIE_ART_18, date(2027, 5, 31)) == date(2027, 6, 30)


def test_przyklad_9_umowa_o_dzielo_rud_7_dni(przepisy: ZbiorPrzepisow) -> None:
    assert _termin_reguly(przepisy, ZdarzenieZgloszenia.UMOWA_O_DZIELO, date(2027, 6, 1)) == date(2027, 6, 8)


def test_przyklad_10_decyzja_pip_7_dni(przepisy: ZbiorPrzepisow) -> None:
    assert _termin_reguly(przepisy, ZdarzenieZgloszenia.DECYZJA_PIP, date(2027, 6, 1)) == date(2027, 6, 8)


def test_przyklad_11_rud_sobota_przesuwa_na_poniedzialek(przepisy: ZbiorPrzepisow) -> None:
    assert _termin_reguly(przepisy, ZdarzenieZgloszenia.UMOWA_O_DZIELO, date(2027, 5, 1)) == date(2027, 5, 10)


def test_przyklad_12_rud_niedziela_przesuwa_na_poniedzialek(przepisy: ZbiorPrzepisow) -> None:
    assert _termin_reguly(przepisy, ZdarzenieZgloszenia.UMOWA_O_DZIELO, date(2026, 10, 4)) == date(2026, 10, 12)


def test_przyklad_12_zdarzenie_przed_od_reguly_brak_reguly(przepisy: ZbiorPrzepisow) -> None:
    _odmowa(
        "przepisy.brak_reguly",
        lambda: _termin_reguly(przepisy, ZdarzenieZgloszenia.UMOWA_O_DZIELO, date(2026, 10, 3)),
    )


# Przykłady 1, 2, 5, 7, 8, 13 do 17: usługa na umowach w bazie testowej.


def test_przyklad_1_umowa_o_prace_zua_7_dni(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, RodzajUmowy.UMOWA_O_PRACE, date(2027, 6, 1))
    wynik = terminy_umowy(k, _pytanie(umowa))
    assert [(t.dokument, t.termin) for t in wynik] == [(DokumentZus.ZUA, date(2027, 6, 8))]


def test_przyklad_2_umowa_od_5_12_2026_termin_przesuniety_na_poniedzialek(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, RodzajUmowy.UMOWA_O_PRACE, date(2026, 12, 5))
    wynik = terminy_umowy(k, _pytanie(umowa))
    assert [(t.dokument, t.termin) for t in wynik] == [(DokumentZus.ZUA, date(2026, 12, 14))]


def test_przyklad_5_koniec_31_05_2027_zwua_do_7_06(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, RodzajUmowy.UMOWA_O_PRACE, date(2026, 1, 1), date(2027, 5, 31))
    wynik = terminy_umowy(k, _pytanie(umowa))
    assert (DokumentZus.ZWUA, date(2027, 6, 7)) in [(t.dokument, t.termin) for t in wynik]


def test_przyklad_7_zmiana_danych_ziua_do_8_06(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, RodzajUmowy.UMOWA_O_PRACE, date(2026, 1, 1))
    wynik = terminy_umowy(k, _pytanie(umowa, zmiana_danych=date(2027, 6, 1)))
    assert [(t.dokument, t.termin) for t in wynik if t.dokument is DokumentZus.ZIUA] == [
        (DokumentZus.ZIUA, date(2027, 6, 8))
    ]


def test_przyklad_8_zmiana_tytulu_zwua_i_zua_do_8_06(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, RodzajUmowy.UMOWA_O_PRACE, date(2026, 1, 1))
    wynik = terminy_umowy(k, _pytanie(umowa, zmiana_tytulu=date(2027, 6, 1)))
    assert [(t.dokument, t.termin) for t in wynik if t.dokument is DokumentZus.ZWUA_I_ZUA] == [
        (DokumentZus.ZWUA_I_ZUA, date(2027, 6, 8))
    ]


def test_przyklad_13_umowa_zakonczona_zobowiazanie_wyrejestrowanie_7_06(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, RodzajUmowy.UMOWA_O_PRACE, date(2026, 1, 1), date(2027, 5, 31))
    zobowiazania = zobowiazania_zgloszenia(k, Okres(date(2027, 6, 1), date(2027, 6, 30)))
    assert len(zobowiazania) == 1
    zobowiazanie = zobowiazania[0]
    assert zobowiazanie.nazwa == "Wyrejestrowanie z ZUS"
    assert zobowiazanie.termin.dzien == date(2027, 6, 7)
    assert zobowiazanie.kwota is None
    assert zobowiazanie.encja == "umowa_placowa"
    assert zobowiazanie.encja_id == f"{umowa}:ZWUA:2027-05-31"
    assert zobowiazanie.zalatwiono is None


def test_przyklad_14_dzielo_z_wlasnym_pracownikiem_bez_rud(k: Kontekst) -> None:
    osoba = _osoba(k)
    _umowa(k, osoba, RodzajUmowy.UMOWA_O_PRACE, date(2027, 1, 1))
    dzielo = _umowa(k, osoba, RodzajUmowy.UMOWA_O_DZIELO, date(2027, 6, 1))
    assert terminy_umowy(k, _pytanie(dzielo)) == ()


def test_przyklad_15_student_bez_tytulu_bez_zua_i_zza(k: Kontekst) -> None:
    osoba = _osoba(k, data_urodzenia=date(2002, 1, 1))
    umowa = _umowa(
        k,
        osoba,
        RodzajUmowy.UMOWA_ZLECENIA,
        date(2027, 6, 1),
        inny_tytul=InnyTytul.STUDENT_DO_26,
    )
    assert terminy_umowy(k, _pytanie(umowa)) == ()


def test_przyklad_16_powolanie_z_sama_zdrowotna_zza_do_8_06(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, RodzajUmowy.POWOLANIE, date(2027, 6, 1), skladki=(Skladka.ZDROWOTNE,))
    wynik = terminy_umowy(k, _pytanie(umowa))
    assert [(t.dokument, t.termin) for t in wynik] == [(DokumentZus.ZZA, date(2027, 6, 8))]


def test_przyklad_17_odnotowane_zwua_ma_zalatwiono(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, RodzajUmowy.UMOWA_O_PRACE, date(2026, 1, 1), date(2027, 5, 31))
    zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.ZUS,
            rodzaj="ZWUA",
            okres="2027-05-31",
            zlozono=datetime(2027, 6, 3, 9, 0, tzinfo=WARSZAWA),
            status=StatusZlozenia.PRZYJETE,
            zrodlo=ZrodloZlozenia.RECZNIE,
            osoba_id=osoba,
            uwagi=f"umowa {umowa}",
        ),
    )
    zobowiazania = zobowiazania_zgloszenia(k, Okres(date(2027, 6, 1), date(2027, 6, 30)))
    assert len(zobowiazania) == 1
    assert zobowiazania[0].zalatwiono == date(2027, 6, 3)
