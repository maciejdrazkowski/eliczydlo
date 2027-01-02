"""Ulga na start, preferencje i okna ulg (N07-1-4). Wartości oczekiwane są z przykładów K, U, P i O, nie z funkcji testowanych."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.place import usluga_osoba as place_osoba
from eliczydlo.moduly.place.dane_osoba import RodzajStatusu, ZapiszStatus
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_tytul, usluga_ulgi
from eliczydlo.moduly.zus.dane_kartoteka import PodstawaZdrowotnej, RodzajUlgi, Skladka, ZapiszOkres, ZmianaPodstawy
from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu
from eliczydlo.moduly.zus.dane_ulgi import DaneKoncaUlgi, DanePreferencji, DaneUlgiNaStart, ZapiszUlge
from eliczydlo.moduly.zus.reguly_ulgi import WYBOR_KONIEC_ULGI, WYBOR_PREFERENCJI, WYBOR_ULGA_NA_START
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
DZIALALNOSC = RodzajTytulu.DZIALALNOSC
ZAKRES_SPOLECZNY = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _licz_koniec(przepisy: ZbiorPrzepisow, dane: DaneKoncaUlgi, cechy: Cechy = JDG) -> Obliczenie:
    return policz(WYBOR_KONIEC_ULGI, dane, cechy=cechy, na_dzien=dane.liczona_od, przepisy=przepisy)


def _licz_start(
    przepisy: ZbiorPrzepisow, dane: DaneUlgiNaStart, dzien: date, cechy: Cechy = JDG
) -> Obliczenie:
    return policz(WYBOR_ULGA_NA_START, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


def _licz_pref(
    przepisy: ZbiorPrzepisow, dane: DanePreferencji, dzien: date, cechy: Cechy = JDG
) -> Obliczenie:
    return policz(WYBOR_PREFERENCJI, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


def _start(
    poczatek: date,
    *,
    rodzaj: RodzajTytulu = DZIALALNOSC,
    pierwsza: bool | None = True,
    koniec: date | None = None,
    byly: bool | None = False,
    rolnik: bool | None = False,
    objecie: date | None = None,
) -> DaneUlgiNaStart:
    return DaneUlgiNaStart(
        rodzaj=rodzaj,
        poczatek_dzialalnosci=poczatek,
        pierwsza_dzialalnosc=pierwsza,
        koniec_poprzedniej_dzialalnosci=koniec,
        praca_dla_bylego_pracodawcy=byly,
        ubezpieczenie_rolnicze_art_5a=rolnik,
        objecie_ubezpieczeniami_od=objecie,
    )


def _pref(
    poczatek: date,
    objecie: date,
    *,
    rodzaj: RodzajTytulu = DZIALALNOSC,
    pierwsza: bool | None = True,
    koniec: date | None = None,
    inna: bool = False,
    byly: bool | None = False,
) -> DanePreferencji:
    return DanePreferencji(
        rodzaj=rodzaj,
        poczatek_dzialalnosci=poczatek,
        objecie_ubezpieczeniami_od=objecie,
        pierwsza_dzialalnosc=pierwsza,
        koniec_poprzedniej_dzialalnosci=koniec,
        inna_dzialalnosc_trwa=inna,
        praca_dla_bylego_pracodawcy=byly,
    )


# Koniec ulgi (K-01 do K-06): pierwszy dzień po ulgach, bez dnia początkowego.


@pytest.mark.parametrize(
    ("przyklad", "dane", "oczekiwane"),
    [
        ("K-01", DaneKoncaUlgi(RodzajUlgi.ULGA_NA_START, date(2026, 10, 1)), date(2027, 4, 1)),
        ("K-02", DaneKoncaUlgi(RodzajUlgi.ULGA_NA_START, date(2026, 10, 2)), date(2027, 4, 2)),
        ("K-03", DaneKoncaUlgi(RodzajUlgi.ULGA_NA_START, date(2025, 1, 1)), date(2025, 7, 1)),
        ("K-04", DaneKoncaUlgi(RodzajUlgi.PREFERENCYJNE, date(2027, 4, 1)), date(2029, 4, 1)),
        ("K-05", DaneKoncaUlgi(RodzajUlgi.PREFERENCYJNE, date(2027, 1, 15)), date(2029, 2, 1)),
    ],
)
def test_koniec_ulgi_przyklady(przepisy: ZbiorPrzepisow, przyklad: str, dane: DaneKoncaUlgi, oczekiwane: date) -> None:
    wynik = _licz_koniec(przepisy, dane)
    assert wynik.ustalenie("pierwszy_dzien_po").wartosc == oczekiwane, przyklad


def test_koniec_ulgi_spolka_zoo_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_koniec(przepisy, DaneKoncaUlgi(RodzajUlgi.ULGA_NA_START, date(2027, 1, 1)), SPOLKA_ZOO)
    assert blad.value.kod == "zus.ulga_tylko_dla_dzialalnosci"


# Ulga na start (U-01 do U-18).


def test_u01_przed_koncem_ulgi_nie_ma_obowiazku(przepisy: ZbiorPrzepisow) -> None:
    wynik = _licz_start(przepisy, _start(date(2026, 10, 1)), date(2027, 3, 31))
    assert wynik.ustalenie("po_uldze").wartosc == date(2027, 4, 1)
    assert wynik.ustalenie("obowiazek_spoleczny").wartosc is False


def test_u02_pierwszy_dzien_po_uldze_jest_obowiazek(przepisy: ZbiorPrzepisow) -> None:
    wynik = _licz_start(przepisy, _start(date(2026, 10, 1)), date(2027, 4, 1))
    assert wynik.ustalenie("po_uldze_wedlug_zus").wartosc == date(2027, 4, 1)
    assert wynik.ustalenie("obowiazek_spoleczny").wartosc is True


def test_u03_dzien_po_uldze_jest_obowiazek(przepisy: ZbiorPrzepisow) -> None:
    wynik = _licz_start(przepisy, _start(date(2026, 10, 1)), date(2027, 4, 2))
    assert wynik.ustalenie("obowiazek_spoleczny").wartosc is True


def test_u04_bez_objecia_zus_liczy_od_nastepnego_miesiaca(przepisy: ZbiorPrzepisow) -> None:
    wynik = _licz_start(przepisy, _start(date(2026, 10, 2)), date(2027, 4, 2))
    assert wynik.ustalenie("po_uldze").wartosc == date(2027, 4, 2)
    assert wynik.ustalenie("po_uldze_wedlug_zus").wartosc == date(2027, 5, 1)
    assert wynik.ustalenie("obowiazek_od").wartosc == date(2027, 4, 2)
    assert wynik.ustalenie("obowiazek_spoleczny").wartosc is True


def test_u05_objecie_w_odczycie_zus_bez_obowiazku(przepisy: ZbiorPrzepisow) -> None:
    dane = _start(date(2026, 10, 2), objecie=date(2027, 5, 1))
    wynik = _licz_start(przepisy, dane, date(2027, 4, 30))
    assert wynik.ustalenie("odczyt_zus").wartosc is True
    assert wynik.ustalenie("obowiazek_spoleczny").wartosc is False


def test_u06_objecie_po_zakonczeniu_ulgi_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = _start(date(2026, 10, 2), objecie=date(2027, 5, 2))
    with pytest.raises(Odmowa) as blad:
        _licz_start(przepisy, dane, date(2027, 4, 30))
    assert blad.value.kod == "zus.objecie_po_uldze"


def test_u07_przerwa_mija_w_dniu_startu_nie_ma_prawa(przepisy: ZbiorPrzepisow) -> None:
    dane = _start(date(2027, 3, 14), pierwsza=False, koniec=date(2022, 3, 15))
    wynik = _licz_start(przepisy, dane, date(2027, 3, 14))
    assert wynik.ustalenie("przerwa_minela").wartosc == date(2027, 3, 15)
    assert wynik.ustalenie("prawo_do_ulgi").wartosc is False
    assert wynik.ustalenie("obowiazek_od").wartosc == date(2027, 3, 14)


def test_u08_w_dniu_konca_przerwy_nie_ma_prawa(przepisy: ZbiorPrzepisow) -> None:
    dane = _start(date(2027, 3, 15), pierwsza=False, koniec=date(2022, 3, 15))
    wynik = _licz_start(przepisy, dane, date(2027, 3, 15))
    assert wynik.ustalenie("prawo_do_ulgi").wartosc is False
    assert wynik.ustalenie("obowiazek_od").wartosc == date(2027, 3, 15)


def test_u09_dzien_po_przerwie_ma_prawo(przepisy: ZbiorPrzepisow) -> None:
    dane = _start(date(2027, 3, 16), pierwsza=False, koniec=date(2022, 3, 15))
    wynik = _licz_start(przepisy, dane, date(2027, 3, 16))
    assert wynik.ustalenie("prawo_do_ulgi").wartosc is True


def test_u10_byly_pracodawca_bez_ulgi(przepisy: ZbiorPrzepisow) -> None:
    wynik = _licz_start(przepisy, _start(date(2026, 10, 1), byly=True), date(2026, 10, 1))
    assert wynik.ustalenie("prawo_do_ulgi").wartosc is False
    assert wynik.ustalenie("obowiazek_od").wartosc == date(2026, 10, 1)


def test_u11_art_5a_bez_ulgi(przepisy: ZbiorPrzepisow) -> None:
    wynik = _licz_start(przepisy, _start(date(2026, 10, 1), rolnik=True), date(2026, 10, 1))
    assert wynik.ustalenie("prawo_do_ulgi").wartosc is False
    assert wynik.ustalenie("obowiazek_od").wartosc == date(2026, 10, 1)


def test_u12_brak_odpowiedzi_o_pierwszej_dzialalnosci(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_start(przepisy, _start(date(2026, 10, 1), pierwsza=None), date(2026, 10, 1))
    assert blad.value.kod == "zus.brak_odpowiedzi"
    assert blad.value.pole == "pierwsza_dzialalnosc"


def test_u13_brak_odpowiedzi_o_byly_pracodawcy(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_start(przepisy, _start(date(2026, 10, 1), byly=None), date(2026, 10, 1))
    assert blad.value.kod == "zus.brak_odpowiedzi"
    assert blad.value.pole == "praca_dla_bylego_pracodawcy"


def test_u14_rezygnacja_z_objeciem_od_startu(przepisy: ZbiorPrzepisow) -> None:
    dane = _start(date(2026, 10, 1), objecie=date(2026, 10, 1))
    wynik = _licz_start(przepisy, dane, date(2026, 10, 31))
    assert wynik.ustalenie("obowiazek_od").wartosc == date(2026, 10, 1)
    assert wynik.ustalenie("obowiazek_spoleczny").wartosc is True


def test_u15_wspolnik_spolki_zoo_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_start(przepisy, _start(date(2026, 10, 1)), date(2026, 10, 1), SPOLKA_ZOO)
    assert blad.value.kod == "zus.ulga_tylko_dla_dzialalnosci"


def test_u16_start_z_poczatku_2025_konczy_sie_1_lipca(przepisy: ZbiorPrzepisow) -> None:
    wynik = _licz_start(przepisy, _start(date(2025, 1, 1)), date(2025, 6, 30))
    assert wynik.ustalenie("po_uldze").wartosc == date(2025, 7, 1)
    assert wynik.ustalenie("obowiazek_spoleczny").wartosc is False


def test_u17_osoba_wspolpracujaca_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = _start(date(2026, 10, 1), rodzaj=RodzajTytulu.OSOBA_WSPOLPRACUJACA)
    with pytest.raises(Odmowa) as blad:
        _licz_start(przepisy, dane, date(2026, 10, 1))
    assert blad.value.kod == "zus.ulga_nie_dla_tytulu"


def test_u18_brak_konca_poprzedniej_dzialalnosci(przepisy: ZbiorPrzepisow) -> None:
    dane = _start(date(2026, 10, 1), pierwsza=False, koniec=None)
    with pytest.raises(Odmowa) as blad:
        _licz_start(przepisy, dane, date(2026, 10, 1))
    assert blad.value.kod == "zus.brak_konca_poprzedniej"


# Preferencje (P-01 do P-13).


def test_p01_do_konca_preferencji(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 4, 1), date(2027, 4, 1))
    wynik = _licz_pref(przepisy, dane, date(2029, 3, 31))
    assert wynik.ustalenie("po_okresie_preferencji").wartosc == date(2029, 4, 1)
    assert wynik.ustalenie("preferencja").wartosc is True


def test_p02_pierwszy_dzien_po_preferencjach_bez_nich(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 4, 1), date(2027, 4, 1))
    wynik = _licz_pref(przepisy, dane, date(2029, 4, 1))
    assert wynik.ustalenie("preferencja").wartosc is False


def test_p03_dzien_po_koncu_preferencji_bez_nich(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 4, 1), date(2027, 4, 1))
    wynik = _licz_pref(przepisy, dane, date(2029, 4, 2))
    assert wynik.ustalenie("preferencja").wartosc is False


def test_p04_objecie_w_polowie_miesiaca_bieg_od_nastepnego(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 1, 15), date(2027, 1, 15))
    wynik = _licz_pref(przepisy, dane, date(2029, 1, 31))
    assert wynik.ustalenie("po_okresie_preferencji").wartosc == date(2029, 2, 1)
    assert wynik.ustalenie("preferencja").wartosc is True


def test_p05_przerwa_kalendarzowa_konczy_sie_w_kwietniu(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 3, 31), date(2027, 3, 31), pierwsza=False, koniec=date(2022, 3, 15))
    wynik = _licz_pref(przepisy, dane, date(2027, 3, 31))
    assert wynik.ustalenie("przerwa_kalendarzowa").wartosc == date(2027, 4, 1)
    assert wynik.ustalenie("preferencja").wartosc is False


def test_p06_start_pierwszego_kwietnia_ma_preferencje(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 4, 1), date(2027, 4, 1), pierwsza=False, koniec=date(2022, 3, 15))
    wynik = _licz_pref(przepisy, dane, date(2027, 4, 1))
    assert wynik.ustalenie("preferencja").wartosc is True


def test_p07_start_drugiego_kwietnia_ma_preferencje(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 4, 2), date(2027, 4, 2), pierwsza=False, koniec=date(2022, 3, 15))
    wynik = _licz_pref(przepisy, dane, date(2027, 4, 2))
    assert wynik.ustalenie("preferencja").wartosc is True


def test_p08_byly_pracodawca_bez_preferencji(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 4, 1), date(2027, 4, 1), byly=True)
    wynik = _licz_pref(przepisy, dane, date(2027, 4, 1))
    assert wynik.ustalenie("preferencja").wartosc is False


def test_p09_inna_dzialalnosc_trwa_bez_preferencji(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 4, 1), date(2027, 4, 1), inna=True)
    wynik = _licz_pref(przepisy, dane, date(2027, 4, 1))
    assert wynik.ustalenie("preferencja").wartosc is False


def test_p10_brak_odpowiedzi_o_pierwszej_dzialalnosci(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 4, 1), date(2027, 4, 1), pierwsza=None)
    with pytest.raises(Odmowa) as blad:
        _licz_pref(przepisy, dane, date(2027, 4, 1))
    assert blad.value.kod == "zus.brak_odpowiedzi"


def test_p11_wspolnik_spolki_zoo_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 4, 1), date(2027, 4, 1))
    with pytest.raises(Odmowa) as blad:
        _licz_pref(przepisy, dane, date(2027, 4, 1), SPOLKA_ZOO)
    assert blad.value.kod == "zus.ulga_tylko_dla_dzialalnosci"


def test_p12_osoba_wspolpracujaca_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2027, 4, 1), date(2027, 4, 1), rodzaj=RodzajTytulu.OSOBA_WSPOLPRACUJACA)
    with pytest.raises(Odmowa) as blad:
        _licz_pref(przepisy, dane, date(2027, 4, 1))
    assert blad.value.kod == "zus.ulga_nie_dla_tytulu"


def test_p13_objecie_w_styczniu_2025_ma_preferencje(przepisy: ZbiorPrzepisow) -> None:
    dane = _pref(date(2025, 1, 1), date(2025, 1, 1))
    wynik = _licz_pref(przepisy, dane, date(2025, 1, 31))
    assert wynik.ustalenie("preferencja").wartosc is True


# Okna ulg na bazie z migracjami (O-20 do O-24).


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "ulgi.sqlite")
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


def _ulga(
    okres_id: int,
    rodzaj: RodzajUlgi,
    od: date,
    do: date | None,
    *,
    poczatek: date,
    pierwsza: bool | None = True,
    koniec: date | None = None,
    byly: bool | None = False,
) -> ZapiszUlge:
    return ZapiszUlge(
        id=None,
        okres_id=okres_id,
        rodzaj=rodzaj,
        od=od,
        do=do,
        poczatek_dzialalnosci=poczatek,
        pierwsza_dzialalnosc=pierwsza,
        koniec_poprzedniej=koniec,
        byly_pracodawca=byly,
        rolnik_art_5a=False,
        podstawa_prawna="DU/2018/646 art. 18 ust. 1",
    )


def _zapisz(k: Kontekst, p: ZapiszUlge) -> int:
    podglad = usluga_ulgi.podglad_zapisz_ulge(k, p)
    return usluga_ulgi.zapisz_ulge(_potwierdzony(k, podglad), p).id


def test_o20_ulga_na_start_konczy_sie_dzien_przed_objeciem(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    okres_ulgi = _okres(k, wlasciciel, date(2026, 10, 1), date(2027, 3, 31), ())
    _okres(k, wlasciciel, date(2027, 4, 1), None, ZAKRES_SPOLECZNY)
    p = _ulga(okres_ulgi, RodzajUlgi.ULGA_NA_START, date(2026, 10, 1), None, poczatek=date(2026, 10, 1))
    podglad = usluga_ulgi.podglad_zapisz_ulge(k, p)
    assert "31.03.2027" in podglad.po
    _zapisz(k, p)
    okna = usluga_ulgi.ulgi_okresu(k, okres_ulgi)
    assert okna[0].do == date(2027, 3, 31)
    podleganie = usluga_tytul.podleganie(k, wlasciciel, Okres(date(2027, 3, 31), date(2027, 4, 1)))
    assert podleganie[0].ulga is RodzajUlgi.ULGA_NA_START
    assert podleganie[0].er_obowiazkowe is False
    assert podleganie[-1].er_obowiazkowe is True


def test_o21_preferencje_konczą_sie_w_marcu_2029(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    okres = _okres(k, wlasciciel, date(2027, 4, 1), None, ZAKRES_SPOLECZNY)
    _zapisz(
        k,
        _ulga(okres, RodzajUlgi.PREFERENCYJNE, date(2027, 4, 1), None, poczatek=date(2027, 4, 1), pierwsza=True),
    )
    assert usluga_ulgi.ulgi_okresu(k, okres)[0].do == date(2029, 3, 31)
    okna = usluga_tytul.podleganie(k, wlasciciel, Okres(date(2029, 3, 1), date(2029, 4, 30)))
    assert okna[0].ulga is RodzajUlgi.PREFERENCYJNE
    assert okna[-1].ulga is None


def test_o22_preferencje_po_31_marca_2029_to_odmowa(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    okres = _okres(k, wlasciciel, date(2027, 4, 1), None, ZAKRES_SPOLECZNY)
    _zapisz(
        k,
        _ulga(okres, RodzajUlgi.PREFERENCYJNE, date(2027, 4, 1), date(2029, 3, 31), poczatek=date(2027, 4, 1)),
    )
    p = _ulga(okres, RodzajUlgi.PREFERENCYJNE, date(2027, 4, 1), date(2029, 4, 1), poczatek=date(2027, 4, 1))
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi.podglad_zapisz_ulge(k, p)
    assert blad.value.kod == "zus.ulga_nie_przysluguje"
    assert blad.value.pole == "do"


def test_o23_wiersz_przeniesiony_bez_odpowiedzi_konczy_sie_jak_o20(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    okres_ulgi = _okres(k, wlasciciel, date(2026, 10, 1), date(2027, 3, 31), ())
    _okres(k, wlasciciel, date(2027, 4, 1), None, ZAKRES_SPOLECZNY)
    # Wiersz przeniesiony nie ma ani końca, ani odpowiedzi, więc dopisuje się go wprost.
    k.conn.execute(
        "INSERT INTO ulga_skladkowa (okres_ubezpieczenia_id, rodzaj, od, \"do\", podstawa_prawna, liczona_od, "
        "pierwsza_dzialalnosc, koniec_poprzedniej, byly_pracodawca, rolnik_art_5a, utworzono) "
        "VALUES (?, 'ulga_na_start', '2026-10-01', NULL, 'przeniesiony', NULL, NULL, NULL, NULL, NULL, "
        "'2026-01-01T00:00:00.000Z')",
        (okres_ulgi,),
    )
    assert usluga_ulgi.ulgi_okresu(k, okres_ulgi)[0].do == date(2027, 3, 31)


def test_o24_ulgi_osoby_to_jedno_okno(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    okres_ulgi = _okres(k, wlasciciel, date(2026, 10, 1), date(2027, 3, 31), ())
    _okres(k, wlasciciel, date(2027, 4, 1), None, ZAKRES_SPOLECZNY)
    _zapisz(k, _ulga(okres_ulgi, RodzajUlgi.ULGA_NA_START, date(2026, 10, 1), None, poczatek=date(2026, 10, 1)))
    okna = usluga_ulgi.ulgi_osoby(k, wlasciciel)
    assert len(okna) == 1
    assert okna[0].od == date(2026, 10, 1)
    assert okna[0].do == date(2027, 3, 31)
