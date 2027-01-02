"""Zawieszenie i niezdolność do pracy: przypadki Z-01 do Z-06, K-01 do K-11 i niezdolności z kroku N07-2-4.

Oczekiwane wartości są przepisane z tabel przykładów i kroku, a nie liczone funkcjami testowanymi.
Dane są fikcyjne. Zegar testowy to 31.12.2026.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_dzialalnosc, usluga_firma
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_niezdolnosc, usluga_tytul, usluga_zawieszenie
from eliczydlo.moduly.zus.dane_przerwy import (
    CofnijNiezdolnosc,
    DaneOpieki,
    DaneSkutkow,
    SprawdzOpieke,
    WynikOpieki,
    ZapiszNiezdolnosc,
)
from eliczydlo.moduly.zus.dane_tytul import OknoPodlegania, RodzajTytulu
from eliczydlo.moduly.zus.reguly_przerwy import WYBOR_OPIEKA, WYBOR_SKUTKI
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
PESEL_PIERWSZY = "85030700009"
DZIEN_DOMYSLNY = date(2020, 1, 1)
DZIECKO_2024 = date(2024, 5, 5)
DZIECKO_2022 = date(2022, 5, 5)
CZERWIEC_2026 = Okres(date(2026, 6, 1), date(2026, 6, 30))
MAJ_2026 = Okres(date(2026, 5, 1), date(2026, 5, 31))


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "przerwy.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma)
    conn.close()


def _ustalenia(obliczenie: Obliczenie) -> dict[str, date | bool | str]:
    return {ustalenie.klucz: ustalenie.wartosc for ustalenie in obliczenie.ustalenia}


def _skutki(
    caly: bool, inni: bool, dobrowolne: bool, chorobowe: bool, dzien: date, przepisy: ZbiorPrzepisow
) -> dict[str, date | bool | str]:
    obliczenie = policz(
        WYBOR_SKUTKI,
        DaneSkutkow(caly_miesiac=caly, inni_ubezpieczeni=inni, dobrowolne_er=dobrowolne, chorobowe_przed=chorobowe),
        cechy=JDG,
        na_dzien=dzien,
        przepisy=przepisy,
    )
    return _ustalenia(obliczenie)


def _czesci_po_30_dniach(liczba: int) -> tuple[Okres, ...]:
    start = date(2026, 3, 1)
    return tuple(
        Okres(start + timedelta(days=30 * numer), start + timedelta(days=30 * numer + 29))
        for numer in range(liczba)
    )


def _opieka(
    przepisy: ZbiorPrzepisow,
    czesci: tuple[Okres, ...],
    urodzenie: date,
    *,
    orzeczenie: bool = False,
    dzialalnosc_od: date = DZIEN_DOMYSLNY,
    skladki: bool = True,
    cechy: Cechy = JDG,
) -> Obliczenie:
    return policz(
        WYBOR_OPIEKA,
        DaneOpieki(
            czesci=czesci,
            urodzenie_dziecka=urodzenie,
            orzeczenie=orzeczenie,
            dzialalnosc_od=dzialalnosc_od,
            skladki_nieprzerwane=skladki,
        ),
        cechy=cechy,
        na_dzien=czesci[0].od,
        przepisy=przepisy,
    )


# Z-01 do Z-06: skutki zawieszenia na koniec miesiąca.
@pytest.mark.parametrize(
    ("przypadek", "caly", "inni", "dobrowolne", "chorobowe", "dzien", "dra", "chorobowe_wraca"),
    [
        ("Z-01", True, False, False, False, date(2026, 6, 30), False, False),
        ("Z-02", False, False, False, False, date(2026, 6, 30), True, False),
        ("Z-03", True, True, False, False, date(2026, 6, 30), True, False),
        ("Z-04", True, False, True, False, date(2026, 6, 30), True, False),
        ("Z-05 chorobowe przed zawieszeniem", True, False, False, True, date(2026, 6, 30), False, True),
        ("Z-05 bez chorobowego przed zawieszeniem", True, False, False, False, date(2026, 6, 30), False, False),
        ("Z-06 luty 2025, najstarszy miesiąc", True, False, False, False, date(2025, 2, 28), False, False),
    ],
)
def test_z_skutki_zawieszenia(
    przepisy: ZbiorPrzepisow,
    przypadek: str,
    caly: bool,
    inni: bool,
    dobrowolne: bool,
    chorobowe: bool,
    dzien: date,
    dra: bool,
    chorobowe_wraca: bool,
) -> None:
    ustalenia = _skutki(caly, inni, dobrowolne, chorobowe, dzien, przepisy)
    assert ustalenia["er_dobrowolne"] is True, przypadek
    assert ustalenia["chorobowe_i_wypadkowe"] is False, przypadek
    assert ustalenia["dra_wymagana"] is dra, przypadek
    assert ustalenia["ponowne_zgloszenie"] is False, przypadek
    assert ustalenia["chorobowe_wraca"] is chorobowe_wraca, przypadek


# K-01 do K-10: zawieszenie na opiekę, bez części wcześniejszych (liczy się sama reguła).
def test_k01_limit_dokladnie_1096_dni_dozwolony(przepisy: ZbiorPrzepisow) -> None:
    czesc = Okres(date(2026, 3, 1), date(2029, 2, 28))
    wynik = _opieka(przepisy, (czesc,), DZIECKO_2024)
    assert _ustalenia(wynik)["najpozniejszy_koniec"] == date(2029, 2, 28)


def test_k02_1097_dni_za_dlugo(przepisy: ZbiorPrzepisow) -> None:
    czesc = Okres(date(2026, 3, 1), date(2029, 3, 1))
    with pytest.raises(Odmowa) as blad:
        _opieka(przepisy, (czesc,), DZIECKO_2024)
    assert blad.value.kod == "zus.opieka_za_dlugo"
    assert blad.value.pole == "do"


def test_k03_szesc_lat_w_2028_dozwolone(przepisy: ZbiorPrzepisow) -> None:
    czesc = Okres(date(2026, 3, 1), date(2028, 12, 31))
    assert _ustalenia(_opieka(przepisy, (czesc,), DZIECKO_2022, orzeczenie=False))["najpozniejszy_koniec"] == date(
        2028, 12, 31
    )


def test_k04_koniec_po_szostych_urodzinach_wiek_dziecka(przepisy: ZbiorPrzepisow) -> None:
    czesc = Okres(date(2026, 3, 1), date(2029, 1, 1))
    with pytest.raises(Odmowa) as blad:
        _opieka(przepisy, (czesc,), DZIECKO_2022)
    assert blad.value.kod == "zus.opieka_wiek_dziecka"
    assert blad.value.pole == "do"


def test_k05_dzialalnosc_krocej_niz_6_miesiecy_za_krotko(przepisy: ZbiorPrzepisow) -> None:
    dozwolone = _opieka(
        przepisy, (Okres(date(2026, 3, 1), date(2026, 3, 30)),), DZIECKO_2024, dzialalnosc_od=date(2025, 9, 1)
    )
    assert _ustalenia(dozwolone)["najpozniejszy_koniec"] == date(2026, 3, 30)
    with pytest.raises(Odmowa) as blad:
        _opieka(przepisy, (Okres(date(2025, 9, 2), date(2025, 10, 1)),), DZIECKO_2024, dzialalnosc_od=date(2025, 9, 1))
    assert blad.value.kod == "zus.opieka_za_krotko"
    assert blad.value.pole == "od"


def test_k06_piec_czesci_po_30_dni_dozwolone(przepisy: ZbiorPrzepisow) -> None:
    czesci = _czesci_po_30_dniach(5)
    assert _ustalenia(_opieka(przepisy, czesci, DZIECKO_2024))["najpozniejszy_koniec"] == czesci[-1].do


def test_k07_szesc_czesci_za_duzo(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _opieka(przepisy, _czesci_po_30_dniach(6), DZIECKO_2024)
    assert blad.value.kod == "zus.opieka_za_duzo_czesci"
    assert blad.value.pole == "od"


def test_k08_orzeczenie_do_dnia_przed_18_urodzinami_dozwolone(przepisy: ZbiorPrzepisow) -> None:
    dziecko = date(2010, 6, 10)
    czesc = Okres(date(2026, 3, 1), date(2028, 6, 9))
    assert _ustalenia(_opieka(przepisy, (czesc,), dziecko, orzeczenie=True))["najpozniejszy_koniec"] == date(
        2028, 6, 9
    )


def test_k08_orzeczenie_do_osiemnastych_urodzin_wiek_dziecka(przepisy: ZbiorPrzepisow) -> None:
    dziecko = date(2010, 6, 10)
    czesc = Okres(date(2026, 3, 1), date(2028, 6, 10))
    with pytest.raises(Odmowa) as blad:
        _opieka(przepisy, (czesc,), dziecko, orzeczenie=True)
    assert blad.value.kod == "zus.opieka_wiek_dziecka"


def test_k09_spolka_zoo_nie_dla_spolki(przepisy: ZbiorPrzepisow) -> None:
    czesc = Okres(date(2026, 3, 1), date(2026, 3, 30))
    with pytest.raises(Odmowa) as blad:
        _opieka(przepisy, (czesc,), DZIECKO_2024, cechy=SPOLKA_ZOO)
    assert blad.value.kod == "zus.opieka_nie_dla_spolki"


def test_k10_skladki_z_przerwa_za_krotko(przepisy: ZbiorPrzepisow) -> None:
    czesc = Okres(date(2026, 3, 1), date(2026, 3, 30))
    with pytest.raises(Odmowa) as blad:
        _opieka(przepisy, (czesc,), DZIECKO_2024, skladki=False)
    assert blad.value.kod == "zus.opieka_za_krotko"


# K-11: usługa bierze wcześniejsze części z rdzenia i pomija okno o tym samym początku.
def _osoba_wlasciciela(k: Kontekst) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowy",
            pesel=PESEL_PIERWSZY,
            data_urodzenia=date(1985, 3, 7),
            kobieta=False,
            nip=None,
            rola=Rola.WLASCICIEL,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def test_k11_wczesniejsza_czesc_bez_konca_odmawia(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    osoba = _osoba_wlasciciela(k)
    monkeypatch.setattr(usluga_dzialalnosc, "okresy_opieki", lambda _k: (Okno(date(2026, 3, 1), None),))
    monkeypatch.setattr(usluga_firma, "poczatek_dzialalnosci", lambda _k: DZIEN_DOMYSLNY)
    with pytest.raises(Odmowa) as blad:
        usluga_zawieszenie.zawieszenie_opieka_sprawdz(
            k,
            SprawdzOpieke(
                osoba_id=osoba,
                od=date(2026, 6, 1),
                do=date(2026, 6, 30),
                urodzenie_dziecka=DZIECKO_2024,
                orzeczenie=False,
                skladki_nieprzerwane=True,
            ),
        )
    assert blad.value.kod == "zus.opieka_czesc_bez_konca"
    assert blad.value.pole == "od"


def test_k11_czesc_juz_zapisana_nie_liczy_sie_dwa_razy(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Pięć zapisanych części i ta sama, sprawdzana po zapisie: podwójne liczenie dałoby szóstą część.
    osoba = _osoba_wlasciciela(k)
    zapisane = tuple(Okno(czesc.od, czesc.do) for czesc in _czesci_po_30_dniach(5))
    monkeypatch.setattr(usluga_dzialalnosc, "okresy_opieki", lambda _k: zapisane)
    monkeypatch.setattr(usluga_firma, "poczatek_dzialalnosci", lambda _k: DZIEN_DOMYSLNY)
    ostatnia = zapisane[-1]
    assert ostatnia.do is not None
    wynik = usluga_zawieszenie.zawieszenie_opieka_sprawdz(
        k,
        SprawdzOpieke(
            osoba_id=osoba,
            od=ostatnia.od,
            do=ostatnia.do,
            urodzenie_dziecka=DZIECKO_2024,
            orzeczenie=False,
            skladki_nieprzerwane=True,
        ),
    )
    assert wynik == WynikOpieki(najpozniejszy_koniec=ostatnia.do)


def test_k11_nowa_czesc_liczy_sie_z_zapisanymi_za_duzo_czesci(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Pięć zapisanych części i szósta, nowa: razem sześć, odmowa na liczbie części.
    osoba = _osoba_wlasciciela(k)
    zapisane = tuple(Okno(czesc.od, czesc.do) for czesc in _czesci_po_30_dniach(5))
    monkeypatch.setattr(usluga_dzialalnosc, "okresy_opieki", lambda _k: zapisane)
    monkeypatch.setattr(usluga_firma, "poczatek_dzialalnosci", lambda _k: DZIEN_DOMYSLNY)
    with pytest.raises(Odmowa) as blad:
        usluga_zawieszenie.zawieszenie_opieka_sprawdz(
            k,
            SprawdzOpieke(
                osoba_id=osoba,
                od=date(2027, 1, 1),
                do=date(2027, 1, 30),
                urodzenie_dziecka=DZIECKO_2024,
                orzeczenie=False,
                skladki_nieprzerwane=True,
            ),
        )
    assert blad.value.kod == "zus.opieka_za_duzo_czesci"


# Niezdolność do pracy: dni z zasiłkiem w miesiącu, zapis, nakładanie i cofnięcie.
@pytest.fixture
def czerwiec_podlega(monkeypatch: pytest.MonkeyPatch) -> None:
    def podleganie(_k: Kontekst, _osoba_id: int, okres: Okres) -> tuple[OknoPodlegania, ...]:
        return (
            OknoPodlegania(
                okres=okres,
                okres_ubezpieczenia_id=1,
                okres_wspolnika_id=None,
                kod_tytulu="0510",
                rodzaj=RodzajTytulu.DZIALALNOSC,
                er_obowiazkowe=True,
                er_dobrowolne=False,
                chorobowe=False,
                wypadkowe=True,
                ulga=None,
                zawieszone=False,
            ),
        )

    monkeypatch.setattr(usluga_tytul, "podleganie", podleganie)


def _zapisz(k: Kontekst, osoba: int, od: date, do: date, zasilek: bool) -> int:
    p = ZapiszNiezdolnosc(osoba_id=osoba, od=od, do=do, warunki_zasilku=zasilek)
    podglad = usluga_niezdolnosc.podglad_zapisz_niezdolnosc(k, p)
    potwierdzony = replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))
    return usluga_niezdolnosc.zapisz_niezdolnosc(potwierdzony, p).id


def test_niezdolnosc_10_do_19_czerwca_z_zasilkiem_daje_10_dni(k: Kontekst, czerwiec_podlega: None) -> None:
    osoba = _osoba_wlasciciela(k)
    _zapisz(k, osoba, date(2026, 6, 10), date(2026, 6, 19), True)
    assert usluga_niezdolnosc.dni_niezdolnosci(k, osoba, CZERWIEC_2026) == 10


def test_niezdolnosc_bez_zasilku_nie_zmniejsza_podstawy(k: Kontekst, czerwiec_podlega: None) -> None:
    osoba = _osoba_wlasciciela(k)
    _zapisz(k, osoba, date(2026, 6, 10), date(2026, 6, 19), False)
    assert usluga_niezdolnosc.dni_niezdolnosci(k, osoba, CZERWIEC_2026) == 0


def test_niezdolnosc_od_25_maja_do_5_czerwca_daje_5_dni_w_czerwcu(k: Kontekst, czerwiec_podlega: None) -> None:
    osoba = _osoba_wlasciciela(k)
    _zapisz(k, osoba, date(2026, 5, 25), date(2026, 6, 5), True)
    assert usluga_niezdolnosc.dni_niezdolnosci(k, osoba, CZERWIEC_2026) == 5
    assert usluga_niezdolnosc.dni_niezdolnosci(k, osoba, MAJ_2026) == 7


def test_niezdolnosc_nakladajaca_sie_odmawia(k: Kontekst, czerwiec_podlega: None) -> None:
    osoba = _osoba_wlasciciela(k)
    _zapisz(k, osoba, date(2026, 6, 10), date(2026, 6, 19), True)
    with pytest.raises(Odmowa) as blad:
        usluga_niezdolnosc.podglad_zapisz_niezdolnosc(
            k, ZapiszNiezdolnosc(osoba_id=osoba, od=date(2026, 6, 15), do=date(2026, 6, 25), warunki_zasilku=True)
        )
    assert blad.value.kod == "zus.niezdolnosc_naklada_sie"
    assert blad.value.pole == "od"


def test_niezdolnosc_koniec_przed_poczatkiem_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_niezdolnosc.podglad_zapisz_niezdolnosc(
            k, ZapiszNiezdolnosc(osoba_id=1, od=date(2026, 6, 19), do=date(2026, 6, 10), warunki_zasilku=True)
        )
    assert blad.value.kod == "zus.niezdolnosc_daty"
    assert blad.value.pole == "do"


def test_niezdolnosc_cofniecie_zdejmuje_dni(k: Kontekst, czerwiec_podlega: None) -> None:
    osoba = _osoba_wlasciciela(k)
    wpis = _zapisz(k, osoba, date(2026, 6, 10), date(2026, 6, 19), True)
    p = CofnijNiezdolnosc(oswiadczenie_id=wpis, powod="pomyłka przy wpisie")
    podglad = usluga_niezdolnosc.podglad_cofnij_niezdolnosc(k, p)
    potwierdzony = replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))
    usluga_niezdolnosc.cofnij_niezdolnosc(potwierdzony, p)
    assert usluga_niezdolnosc.dni_niezdolnosci(k, osoba, CZERWIEC_2026) == 0


def test_niezdolnosc_cofniecie_nieistniejacego_wpisu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_niezdolnosc.podglad_cofnij_niezdolnosc(k, CofnijNiezdolnosc(oswiadczenie_id=999, powod="test"))
    assert blad.value.kod == "rdzen.wpisu_nie_ma"
