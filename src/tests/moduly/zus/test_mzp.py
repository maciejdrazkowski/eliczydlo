"""Mały ZUS Plus (N07-1-5). Wartości oczekiwane są z przykładów M-01 do M-22 i L-01 do L-10, nie z funkcji testowanych."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.place import usluga_osoba as place_osoba
from eliczydlo.moduly.place.dane_osoba import RodzajStatusu, ZapiszStatus
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_mzp, usluga_tytul, usluga_ulgi
from eliczydlo.moduly.zus.dane_kartoteka import PodstawaZdrowotnej, RodzajUlgi, Skladka, ZapiszOkres, ZmianaPodstawy
from eliczydlo.moduly.zus.dane_mzp import (
    CzescRoku,
    DaneLimituMzp,
    DaneMzp,
    FormaPoprzedniegoRoku,
    MiesiacMzp,
    UstalMzp,
    WynikMzp,
)
from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu
from eliczydlo.moduly.zus.dane_ulgi import ZapiszUlge
from eliczydlo.moduly.zus.reguly_mzp import WYBOR_LIMIT_MZP, WYBOR_PODSTAWA_MZP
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
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
NIP_WLASCICIELA = "5260250274"
PESEL_WLASCICIELA = "85030700009"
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
DZIALALNOSC = RodzajTytulu.DZIALALNOSC
ZAKRES_SPOLECZNY = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _skala(przychod: str, dochod: str | None, skladki: str | None = "0") -> CzescRoku:
    return CzescRoku(
        forma=FormaPoprzedniegoRoku.SKALA,
        przychod=Decimal(przychod),
        dochod=None if dochod is None else Decimal(dochod),
        skladki_w_kosztach=None if skladki is None else Decimal(skladki),
    )


def _ryczalt(przychod: str) -> CzescRoku:
    return CzescRoku(FormaPoprzedniegoRoku.RYCZALT, Decimal(przychod), None, None)


def _karta(przychod: str) -> CzescRoku:
    return CzescRoku(FormaPoprzedniegoRoku.KARTA, Decimal(przychod), None, None)


def _dane(
    *czesci: CzescRoku,
    dni: int = 365,
    karta: bool = False,
    prefs: bool = False,
    inna: bool | None = False,
    byly: bool | None = False,
    rodzaj: RodzajTytulu = DZIALALNOSC,
    od: Okres | None = None,
) -> DaneMzp:
    return DaneMzp(
        rodzaj=rodzaj,
        od=od if od is not None else Okres.miesiac(2027, 1),
        czesci=czesci,
        dni_dzialalnosci=dni,
        karta_ze_zwolnieniem_vat=karta,
        preferencje_przysluguja=prefs,
        inna_dzialalnosc_w_poprzednim_roku=inna,
        praca_dla_bylego_pracodawcy=byly,
    )


def _podstawa(przepisy: ZbiorPrzepisow, dane: DaneMzp, cechy: Cechy = JDG) -> Obliczenie:
    return policz(WYBOR_PODSTAWA_MZP, dane, cechy=cechy, na_dzien=dane.od.od, przepisy=przepisy)


def _wynik(przepisy: ZbiorPrzepisow, dane: DaneMzp) -> Decimal:
    return _podstawa(przepisy, dane).kwota("podstawa_mzp").wartosc


# Podstawa (M-01 do M-22). Rok 2027 z przykładów: dolna 4950 × 0,30 = 1485,00, górna 10 033 × 0,60 = 6019,80.


def test_m01_skala_dochod_60000_daje_2465_76(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik(przepisy, _dane(_skala("100000", "60000"))) == Decimal("2465.76")


def test_m02_dolna_granica_1485_00(przepisy: ZbiorPrzepisow) -> None:
    wynik = _podstawa(przepisy, _dane(_skala("100000", "30000")))
    assert wynik.kwota("podstawa_mzp").wartosc == Decimal("1485.00")
    assert wynik.kwota("dolna_granica").wartosc == Decimal("1485.00")


def test_m03_skladki_w_kosztach_daja_gorna_granice_6019_80(przepisy: ZbiorPrzepisow) -> None:
    wynik = _podstawa(przepisy, _dane(_skala("119500", "119000", "30000")))
    assert wynik.kwota("dochod_przyjety").wartosc == Decimal("149000")
    assert wynik.kwota("podstawa_mzp").wartosc == Decimal("6019.80")
    assert wynik.kwota("gorna_granica").wartosc == Decimal("6019.80")


def test_m04_ryczalt_przychod_rowny_limitowi_daje_2465_76(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik(przepisy, _dane(_ryczalt("120000"))) == Decimal("2465.76")


def test_m05_ryczalt_przychod_119999_daje_2465_74(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik(przepisy, _dane(_ryczalt("119999.00"))) == Decimal("2465.74")


def test_m06_ryczalt_ponad_limit_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(przepisy, _dane(_ryczalt("120001.00")))
    assert blad.value.kod == "zus.mzp_przychod_ponad_limit"


def test_m07_60_dni_limit_proporcjonalny_daje_2465_76(przepisy: ZbiorPrzepisow) -> None:
    wynik = _podstawa(przepisy, _dane(_ryczalt("19726.03"), dni=60))
    assert wynik.kwota("limit_przychodu").wartosc == Decimal("19726.03")
    assert wynik.kwota("dochod_czesci.0").wartosc == Decimal("9863.02")
    assert wynik.kwota("podstawa_mzp").wartosc == Decimal("2465.76")


def test_m08_59_dni_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(przepisy, _dane(_ryczalt("19726.03"), dni=59))
    assert blad.value.kod == "zus.mzp_za_malo_dni"


def test_m09_61_dni_daje_dolna_granice_1485_00(przepisy: ZbiorPrzepisow) -> None:
    wynik = _podstawa(przepisy, _dane(_ryczalt("10000"), dni=61))
    assert wynik.kwota("limit_przychodu").wartosc == Decimal("20054.79")
    assert wynik.kwota("dochod_czesci.0").wartosc == Decimal("5000")
    assert wynik.kwota("przecietny_dochod").wartosc == Decimal("2459.02")
    assert wynik.kwota("podstawa_mzp").wartosc == Decimal("1485.00")


def test_m10_strata_daje_dolna_granice_1485_00(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik(przepisy, _dane(_skala("10000", "-5000"))) == Decimal("1485.00")


def test_m11_podstawa_na_2026_dolna_1441_80(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(_skala("100000", "30000"), od=Okres.miesiac(2026, 1))
    assert _wynik(przepisy, dane) == Decimal("1441.80")


def test_m12_karta_bez_zwolnienia_daje_1643_84(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik(przepisy, _dane(_karta("80000"))) == Decimal("1643.84")


def test_m13_karta_ze_zwolnieniem_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(przepisy, _dane(_karta("80000"), karta=True))
    assert blad.value.kod == "zus.mzp_karta_zwolniona_z_vat"


def test_m14_preferencje_przysluguja_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(_skala("100000", "60000"), prefs=True, od=Okres.miesiac(2027, 4))
    with pytest.raises(Odmowa) as blad:
        _podstawa(przepisy, dane)
    assert blad.value.kod == "zus.mzp_sa_preferencyjne"


def test_m15_inna_dzialalnosc_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(przepisy, _dane(_skala("100000", "60000"), inna=True))
    assert blad.value.kod == "zus.mzp_inna_dzialalnosc"


def test_m16_byly_pracodawca_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(przepisy, _dane(_skala("100000", "60000"), byly=True))
    assert blad.value.kod == "zus.mzp_byly_pracodawca"


def test_m17_skala_bez_dochodu_to_odmowa_z_polem(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(przepisy, _dane(_skala("100000", None)))
    assert blad.value.kod == "zus.mzp_brak_dochodu"
    assert blad.value.pole == "czesci.0.dochod"


def test_m18_brak_odpowiedzi_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(przepisy, _dane(_skala("100000", "60000"), inna=None))
    assert blad.value.kod == "zus.brak_odpowiedzi"


def test_m19_rok_2025_po_roku_przestepnym(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(_skala("100000", "60000"), dni=366, od=Okres.miesiac(2025, 1))
    wynik = _podstawa(przepisy, dane)
    assert wynik.kwota("przecietny_dochod").wartosc == Decimal("4918.03")
    assert wynik.kwota("podstawa_mzp").wartosc == Decimal("2459.02")
    assert wynik.kwota("dolna_granica").wartosc == Decimal("1399.80")
    assert wynik.kwota("gorna_granica").wartosc == Decimal("5203.80")


def test_m20_spolka_zoo_to_odmowa_ulgi(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(przepisy, _dane(_skala("100000", "60000")), cechy=SPOLKA_ZOO)
    assert blad.value.kod == "zus.ulga_tylko_dla_dzialalnosci"


def test_m21_po_koncu_preferencji_podstawa_z_minimalnego_i_prognozy_z_roku(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(_skala("100000", "60000"), od=Okres.miesiac(2027, 5))
    wynik = _podstawa(przepisy, dane)
    assert wynik.kwota("podstawa_mzp").wartosc == Decimal("2465.76")
    assert wynik.kwota("dolna_granica").wartosc == Decimal("1485.00")


def test_m22_osoba_wspolpracujaca_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(_skala("100000", "60000"), rodzaj=RodzajTytulu.OSOBA_WSPOLPRACUJACA)
    with pytest.raises(Odmowa) as blad:
        _podstawa(przepisy, dane)
    assert blad.value.kod == "zus.ulga_nie_dla_tytulu"


def test_m23_wspolnik_spolki_cywilnej_to_pkt1(przepisy: ZbiorPrzepisow) -> None:
    # Spółka cywilna nie jest w art. 8 ust. 6 pkt 4, więc jej wspólnik podpada pod pkt 1 i MZP mu przysługuje.
    wynik = _podstawa(przepisy, _dane(_skala("100000", "60000")), cechy=SPOLKA_CYWILNA)
    assert wynik.kwota("podstawa_mzp").wartosc == Decimal("2465.76")
    assert wynik.ustalenie("osoba_pkt1").wartosc is True


# Limit (L-01 do L-10). Miesiące to ciągi z dniami działalności; `mzp=1` to miesiąc z podstawą art. 18c.


def _miesiac(rok: int, miesiac: int, *, dni: int = 30, mzp: int = 0) -> MiesiacMzp:
    return MiesiacMzp(miesiac=Okres.miesiac(rok, miesiac), dni_dzialalnosci=dni, mzp=mzp)


def _ciag(rok: int, miesiac: int, ile: int, *, mzp: int = 1, dni: int = 30) -> tuple[MiesiacMzp, ...]:
    wynik: list[MiesiacMzp] = []
    r, m = rok, miesiac
    for _ in range(ile):
        wynik.append(_miesiac(r, m, dni=dni, mzp=mzp))
        r, m = (r + 1, 1) if m == 12 else (r, m + 1)
    return tuple(wynik)


def _limit(przepisy: ZbiorPrzepisow, miesiace: tuple[MiesiacMzp, ...], badany: Okres) -> Obliczenie:
    return policz(
        WYBOR_LIMIT_MZP,
        DaneLimituMzp(miesiace=miesiace, badany=badany),
        cechy=JDG,
        na_dzien=badany.do,
        przepisy=przepisy,
    )


def test_l01_35_miesiecy_dozwolony(przepisy: ZbiorPrzepisow) -> None:
    wynik = _limit(przepisy, _ciag(2026, 1, 35), Okres.miesiac(2028, 12))
    assert wynik.kwota("wykorzystane").wartosc == 35


def test_l02_36_miesiecy_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _limit(przepisy, _ciag(2026, 1, 36), Okres.miesiac(2029, 1))
    assert blad.value.kod == "zus.mzp_limit_miesiecy"


def test_l03_po_60_miesiacach_nowy_okres_z_zerem(przepisy: ZbiorPrzepisow) -> None:
    wynik = _limit(przepisy, _ciag(2026, 1, 60), Okres.miesiac(2031, 1))
    assert wynik.ustalenie("poczatek_okresu").wartosc == date(2031, 1, 1)
    assert wynik.kwota("wykorzystane").wartosc == 0


def test_l04_zawieszony_miesiac_nie_liczy_sie(przepisy: ZbiorPrzepisow) -> None:
    miesiace = _ciag(2026, 1, 5) + (_miesiac(2026, 6, dni=0, mzp=0),) + _ciag(2026, 7, 30)
    wynik = _limit(przepisy, miesiace, Okres.miesiac(2029, 1))
    assert wynik.kwota("wykorzystane").wartosc == 35


def test_l05_mzp_przed_2026_nie_liczy_sie(przepisy: ZbiorPrzepisow) -> None:
    wynik = _limit(przepisy, _ciag(2024, 1, 24), Okres.miesiac(2026, 1))
    assert wynik.ustalenie("poczatek_okresu").wartosc == date(2026, 1, 1)
    assert wynik.kwota("wykorzystane").wartosc == 0


def test_l06_do_2025_36_z_60_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _limit(przepisy, _ciag(2022, 12, 36), Okres.miesiac(2025, 12))
    assert blad.value.kod == "zus.mzp_limit_miesiecy"


def test_l07_do_2025_35_dozwolony(przepisy: ZbiorPrzepisow) -> None:
    wynik = _limit(przepisy, _ciag(2022, 12, 35), Okres.miesiac(2025, 12))
    assert wynik.kwota("wykorzystane").wartosc == 35


def test_l08_37_miesiecy_w_danych_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _limit(przepisy, _ciag(2026, 1, 37), Okres.miesiac(2029, 2))
    assert blad.value.kod == "zus.mzp_limit_miesiecy"


def test_l09_mzp_od_kwietnia_2026_dozwolony_w_marcu_2029(przepisy: ZbiorPrzepisow) -> None:
    miesiace = _ciag(2026, 1, 3, mzp=0) + _ciag(2026, 4, 35)
    wynik = _limit(przepisy, miesiace, Okres.miesiac(2029, 3))
    assert wynik.kwota("wykorzystane").wartosc == 35


def test_l10_mzp_od_kwietnia_2026_odmowa_w_kwietniu_2029(przepisy: ZbiorPrzepisow) -> None:
    miesiace = _ciag(2026, 1, 3, mzp=0) + _ciag(2026, 4, 36)
    with pytest.raises(Odmowa) as blad:
        _limit(przepisy, miesiace, Okres.miesiac(2029, 4))
    assert blad.value.kod == "zus.mzp_limit_miesiecy"


# Preferencje przy ustaleniu: rekord ulgi PREFERENCYJNE, a gdy go nie ma, reguła z N07-1-4 z pól ustalenia.


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "mzp.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR, firma=firma)
    conn.close()


def _wlasciciel(k: Kontekst) -> int:
    wlasciciel = zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowa",
            pesel=PESEL_WLASCICIELA,
            data_urodzenia=None,
            kobieta=None,
            nip=NIP_WLASCICIELA,
            rola=Rola.WLASCICIEL,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )
    place_osoba.zapisz_status(
        k,
        ZapiszStatus(
            osoba_id=wlasciciel,
            rodzaj=RodzajStatusu.EMERYTURA_RENTA,
            od=date(2026, 1, 1),
            do=None,
            wartosc="0",
            podstawa="Oświadczenie osoby",
        ),
    )
    return wlasciciel


def _okres(k: Kontekst, osoba_id: int, od: date, do: date | None, zakres: tuple[Skladka, ...]) -> int:
    p = ZapiszOkres(
        id=None,
        osoba_id=osoba_id,
        kod_tytulu="0510",
        od=od,
        do=do,
        zgloszono=None,
        zakres=zakres,
        podstawa_zdrowotnej=PodstawaZdrowotnej.DOCHOD,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
        rezygnacja_z_ulgi=False,
        wspolpracuje_z=None,
    )
    podglad = usluga_kartoteka.podglad_zapisz_okres(k, p)
    return usluga_kartoteka.zapisz_okres(_potwierdzony(k, podglad), p).id


def _potwierdzony(k: Kontekst, podglad: object) -> Kontekst:
    return replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))


def _rekord_preferencji(k: Kontekst, okres_id: int, od: date) -> None:
    # Ulga od 1.01.2025 z objęciem tego samego dnia: koniec preferencji wypada 31.12.2026 przy zapisie bez końca.
    p = ZapiszUlge(
        id=None,
        okres_id=okres_id,
        rodzaj=RodzajUlgi.PREFERENCYJNE,
        od=od,
        do=None,
        poczatek_dzialalnosci=od,
        pierwsza_dzialalnosc=True,
        koniec_poprzedniej=None,
        byly_pracodawca=False,
        rolnik_art_5a=False,
        podstawa_prawna="DU/2018/646 art. 18 ust. 1",
    )
    podglad = usluga_ulgi.podglad_zapisz_ulge(k, p)
    usluga_ulgi.zapisz_ulge(_potwierdzony(k, podglad), p)


def _ustal(osoba_id: int, od: Okres, *, pierwsza: bool | None = True) -> UstalMzp:
    return UstalMzp(
        osoba_id=osoba_id,
        od=od,
        czesci=(_skala("100000", "60000"),),
        karta_ze_zwolnieniem_vat=False,
        inna_dzialalnosc_w_poprzednim_roku=False,
        praca_dla_bylego_pracodawcy=False,
        pierwsza_dzialalnosc=pierwsza,
        koniec_poprzedniej=None,
    )


def test_preferencje_z_rekordem_ulgi_wlaczaja_odmowe(k: Kontekst) -> None:
    osoba = _wlasciciel(k)
    okres = _okres(k, osoba, date(2025, 1, 1), None, ZAKRES_SPOLECZNY)
    _rekord_preferencji(k, okres, date(2025, 1, 1))
    with pytest.raises(Odmowa) as blad:
        usluga_mzp.podglad_ustal_mzp(k, _ustal(osoba, Okres.miesiac(2026, 6)))
    assert blad.value.kod == "zus.mzp_sa_preferencyjne"


def test_bez_rekordu_preferencje_wygasle_daja_podstawe(k: Kontekst) -> None:
    osoba = _wlasciciel(k)
    _okres(k, osoba, date(2025, 1, 1), None, ZAKRES_SPOLECZNY)
    wynik = usluga_mzp.podglad_ustal_mzp(k, _ustal(osoba, Okres.miesiac(2027, 6)))
    assert wynik.podstawa == Decimal("2465.76")


def test_bez_rekordu_preferencje_trwaja_to_odmowa(k: Kontekst) -> None:
    osoba = _wlasciciel(k)
    _okres(k, osoba, date(2025, 1, 1), None, ZAKRES_SPOLECZNY)
    with pytest.raises(Odmowa) as blad:
        usluga_mzp.podglad_ustal_mzp(k, _ustal(osoba, Okres.miesiac(2026, 6)))
    assert blad.value.kod == "zus.mzp_sa_preferencyjne"


def test_bez_rekordu_i_bez_odpowiedzi_pokazuje_pole(k: Kontekst) -> None:
    osoba = _wlasciciel(k)
    _okres(k, osoba, date(2025, 1, 1), None, ZAKRES_SPOLECZNY)
    with pytest.raises(Odmowa) as blad:
        usluga_mzp.podglad_ustal_mzp(k, _ustal(osoba, Okres.miesiac(2027, 6), pierwsza=None))
    assert blad.value.kod == "zus.brak_odpowiedzi"
    assert blad.value.pole == "pierwsza_dzialalnosc"


# Testy usługi (przykłady "Test usługi" z N07-zus-wlasciciela-1z3.przyklady.md, Krok 5 i 6 MZP).


def _ustal_zapisz(k: Kontekst, p: UstalMzp) -> WynikMzp:
    wynik = usluga_mzp.podglad_ustal_mzp(k, p)
    return usluga_mzp.ustal_mzp(replace(k, potwierdzony_podglad=potwierdzenie.skrot(wynik)), p)


def test_koniec_mzp_na_2029_to_03_2029(k: Kontekst) -> None:
    # MZP od 04.2026 bez końca: 9 + 12 + 12 + 2 miesiące przed 03.2029 to 35, a 04.2029 dałby 36.
    osoba = _wlasciciel(k)
    _okres(k, osoba, date(2022, 1, 1), None, ZAKRES_SPOLECZNY)
    _ustal_zapisz(k, _ustal(osoba, Okres.miesiac(2026, 4)))
    assert usluga_mzp.koniec_mzp(k, osoba, Okres.miesiac(2026, 4), 2029) == Okres.miesiac(2029, 3)


def test_okno_mzp_konczy_sie_31_03_2029_i_podleganie_bez_ulgi_w_04_2029(k: Kontekst) -> None:
    osoba = _wlasciciel(k)
    _okres(k, osoba, date(2022, 1, 1), None, ZAKRES_SPOLECZNY)
    _ustal_zapisz(k, _ustal(osoba, Okres.miesiac(2026, 4)))
    wynik = _ustal_zapisz(k, _ustal(osoba, Okres.miesiac(2029, 1)))
    assert wynik.ostatni_miesiac == Okres.miesiac(2029, 3)
    marzec = usluga_tytul.podleganie(k, osoba, Okres.miesiac(2029, 3))
    kwiecien = usluga_tytul.podleganie(k, osoba, Okres.miesiac(2029, 4))
    assert any(okno.ulga is RodzajUlgi.MZP for okno in marzec)
    assert all(okno.ulga is None for okno in kwiecien)


def test_ustal_od_04_2027_to_odmowa_preferencji(k: Kontekst) -> None:
    # Objęcie 1.05.2025 daje preferencje do 30.04.2027, więc od 04.2027 MZP odmawia.
    osoba = _wlasciciel(k)
    _okres(k, osoba, date(2025, 5, 1), None, ZAKRES_SPOLECZNY)
    with pytest.raises(Odmowa) as blad:
        usluga_mzp.podglad_ustal_mzp(k, _ustal(osoba, Okres.miesiac(2027, 4)))
    assert blad.value.kod == "zus.mzp_sa_preferencyjne"


def test_ustal_od_05_2027_to_podstawa_z_prognozy(k: Kontekst) -> None:
    # Od 05.2027 preferencji nie ma, a granice z 1.01.2027: dolna 4950 x 0,30 i górna 10 033 x 0,60.
    osoba = _wlasciciel(k)
    _okres(k, osoba, date(2025, 5, 1), None, ZAKRES_SPOLECZNY)
    wynik = _ustal_zapisz(k, _ustal(osoba, Okres.miesiac(2027, 5)))
    assert wynik.podstawa == Decimal("2465.76")
    assert wynik.obliczenie.kwota("gorna_granica").wartosc == Decimal("6019.80")
    assert wynik.obliczenie.kwota("dolna_granica").wartosc == Decimal("1485.00")
    assert usluga_mzp.podstawa_mzp(k, osoba, 2027) == Decimal("2465.76")


def test_brak_podstawy_na_rok_to_brak_wartosci(k: Kontekst) -> None:
    # Bez ustalenia podstawy na rok usługa oddaje brak. Odmowę zus.brak_podstawy_mzp pisze składka za miesiąc (N07-1-6).
    osoba = _wlasciciel(k)
    _okres(k, osoba, date(2022, 1, 1), None, ZAKRES_SPOLECZNY)
    assert usluga_mzp.podstawa_mzp(k, osoba, 2027) is None
