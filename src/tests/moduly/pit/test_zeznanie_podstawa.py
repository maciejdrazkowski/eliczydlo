"""Podstawa zeznania PIT-36 na skali: przykłady 5-01 do 5-22 z opisu kroku N01-2-5 i odmowy z tabeli."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_ulgi_firmy import RodzajUlgi
from eliczydlo.moduly.pit.dane_rozliczenie_ulg import KwotaUlgi
from eliczydlo.moduly.pit.dane_zagranica import PodatekZagraniczny
from eliczydlo.moduly.pit.dane_zeznanie_liniowe import RozliczenieDlugow
from eliczydlo.moduly.pit.dane_zeznanie_skala import (
    DanePodstawySkali,
    DochodZrodla,
    MalzonekSkali,
    OdliczeniaPodatnika,
    Rozliczenie,
    ZrodloSkali,
)
from eliczydlo.moduly.pit.dane_wspolne import DaneWspolne, Sposob
from eliczydlo.moduly.pit.dane_zwolnienia import DaneKosztowPracowniczych
from eliczydlo.moduly.pit.reguly_wspolne_rozliczenie import PODATEK_ROCZNY_WSPOLNY
from eliczydlo.moduly.pit.reguly_zeznanie_podstawa import ZEZNANIE_SKALA_PODSTAWA
from eliczydlo.moduly.pit.reguly_zwolnienia import KOSZTY_PRZY_ZWOLNIENIU
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie

DZIEN = date(2026, 12, 31)

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _dzialalnosc(dochod: str = "0", strata: str = "0") -> DochodZrodla:
    return DochodZrodla(zrodlo=ZrodloSkali.DZIALALNOSC, dochod=Decimal(dochod), strata=Decimal(strata))


def _zrodlo(zrodlo: ZrodloSkali, dochod: str) -> DochodZrodla:
    return DochodZrodla(zrodlo=zrodlo, dochod=Decimal(dochod), strata=Decimal(0))


def _odl(
    strata_z_lat: str = "0",
    spoleczne: str = "0",
    pozostale: str = "0",
    ulga_br: str = "0",
    ulgi: tuple[KwotaUlgi, ...] = (),
    doliczenia_ulg: str = "0",
    doliczenie_dochodu: str = "0",
    dlugi: RozliczenieDlugow | None = None,
) -> OdliczeniaPodatnika:
    return OdliczeniaPodatnika(
        strata_z_lat=Decimal(strata_z_lat),
        spoleczne=Decimal(spoleczne),
        pozostale=Decimal(pozostale),
        ulga_br=Decimal(ulga_br),
        ulgi_firmowe=ulgi,
        doliczenia_ulg=Decimal(doliczenia_ulg),
        doliczenie_dochodu=Decimal(doliczenie_dochodu),
        dlugi=dlugi,
    )


def _dane(
    zrodla: tuple[DochodZrodla, ...],
    odliczenia: OdliczeniaPodatnika | None = None,
    rozliczenie: Rozliczenie = Rozliczenie.SAMODZIELNIE,
    malzonek: MalzonekSkali | None = None,
    doliczenie_po_zwolnieniu: str = "0",
    rok_bez_zaliczek: bool = False,
    kraje: tuple[PodatekZagraniczny, ...] = (),
    zwrot: str = "0",
) -> DanePodstawySkali:
    return DanePodstawySkali(
        rozliczenie=rozliczenie,
        zrodla=zrodla,
        ip_wylaczony=Decimal(0),
        doliczenie_po_zwolnieniu=Decimal(doliczenie_po_zwolnieniu),
        rok_bez_zaliczek=rok_bez_zaliczek,
        odliczenia=odliczenia if odliczenia is not None else _odl(),
        malzonek=malzonek,
        kraje=kraje,
        dochod_zwolniony=Decimal(0),
        zwrot_od_podatku=Decimal(zwrot),
    )


def _licz(przepisy: Przepisy, d: DanePodstawySkali, cechy: Cechy = JDG_SKALA) -> Obliczenie:
    return policz(ZEZNANIE_SKALA_PODSTAWA, d, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)


def _wartosc(przepisy: Przepisy, d: DanePodstawySkali, klucz: str) -> Decimal:
    return _licz(przepisy, d).kwota(klucz).wartosc


def test_5_01_dzialalnosc_z_skladkami_spolecznymi(przepisy: Przepisy) -> None:
    d = _dane((_dzialalnosc("120000"),), _odl(spoleczne="19000"))
    wynik = _licz(przepisy, d)
    assert wynik.kwota("podstawa_podatnika").wartosc == Decimal(101000)
    assert wynik.kwota("podatek").wartosc == Decimal(8520)


def test_5_02_strata_dzialalnosci_nie_zmniejsza_pracy(przepisy: Przepisy) -> None:
    d = _dane(
        (_dzialalnosc("0", "10000"), _zrodlo(ZrodloSkali.PRACA, "57000")),
        _odl(spoleczne="8226"),
    )
    wynik = _licz(przepisy, d)
    assert wynik.kwota("podstawa_podatnika").wartosc == Decimal(48774)
    assert wynik.kwota("strata_do_odliczenia").wartosc == Decimal(10000)
    assert wynik.kwota("podatek").wartosc == Decimal("2252.88")


def test_5_03_rozliczenie_z_malzonkiem_dzieli_dochod_na_pol(przepisy: Przepisy) -> None:
    d = _dane(
        (_dzialalnosc("160000"),),
        rozliczenie=Rozliczenie.Z_MALZONKIEM,
        malzonek=MalzonekSkali(przychod=Decimal(40000), koszty=Decimal(0), spoleczne=Decimal(0)),
    )
    assert _wartosc(przepisy, d, "podatek") == Decimal(16800)


def test_5_04_samotny_rodzic_dzieli_dochod_na_pol(przepisy: Przepisy) -> None:
    d = _dane((_dzialalnosc("100000"),), rozliczenie=Rozliczenie.SAMOTNY_RODZIC)
    assert _wartosc(przepisy, d, "podatek") == Decimal(4800)


def test_5_05_po_smierci_malzonka_z_zerowym_dochodem_malzonka(przepisy: Przepisy) -> None:
    d = _dane(
        (_dzialalnosc("100000"),),
        rozliczenie=Rozliczenie.PO_SMIERCI_MALZONKA,
        malzonek=MalzonekSkali(przychod=Decimal(0), koszty=Decimal(0), spoleczne=Decimal(0)),
    )
    assert _wartosc(przepisy, d, "podatek") == Decimal(4800)


def test_5_06_prog_skali_przy_120_tys(przepisy: Przepisy) -> None:
    assert _wartosc(przepisy, _dane((_dzialalnosc("120000"),)), "podatek") == Decimal(10800)


def test_5_06b_nadwyzka_ponad_prog_ma_stawke_32_procent(przepisy: Przepisy) -> None:
    # Podatek przed zaokrągleniem: 14 400 + 32 % z 1 zł nadwyżki minus 3 600 zł.
    assert _wartosc(przepisy, _dane((_dzialalnosc("120001"),)), "podatek") == Decimal("10800.32")


def test_5_07_bru_ogranicza_sie_do_dochodu_z_dzialalnosci(przepisy: Przepisy) -> None:
    d = _dane(
        (_dzialalnosc("20000"), _zrodlo(ZrodloSkali.PRACA, "50000")),
        _odl(ulga_br="30000"),
    )
    wynik = _licz(przepisy, d)
    assert wynik.kwota("odl_br").wartosc == Decimal(20000)
    assert wynik.kwota("podatek").wartosc == Decimal(2400)


def test_5_08_skladki_malzonka_ograniczone_do_jego_dochodu(przepisy: Przepisy) -> None:
    d = _dane(
        (_dzialalnosc("90000"),),
        rozliczenie=Rozliczenie.Z_MALZONKIEM,
        malzonek=MalzonekSkali(przychod=Decimal(10000), koszty=Decimal(0), spoleczne=Decimal(12000)),
    )
    wynik = _licz(przepisy, d)
    assert wynik.kwota("podstawa_malzonka").wartosc == Decimal(0)
    assert wynik.kwota("podatek").wartosc == Decimal(3600)


def test_5_09_zrodla_inne_niz_dzialalnosc_sie_sumuja(przepisy: Przepisy) -> None:
    d = _dane(
        (
            _zrodlo(ZrodloSkali.EMERYTURA, "20000"),
            _zrodlo(ZrodloSkali.OSOBISTA, "8000"),
            _zrodlo(ZrodloSkali.INNE, "12000"),
        )
    )
    assert _wartosc(przepisy, d, "podatek") == Decimal(1200)


def test_5_10_odliczenia_doliczenie_i_dlugi_na_podstawie(przepisy: Przepisy) -> None:
    dlugi = RozliczenieDlugow(
        zwiekszenie=Decimal(3000),
        zmniejszenie_roku=Decimal(8000),
        zmniejszenie_z_lat=Decimal(0),
        strata_po=Decimal(0),
    )
    d = _dane((_dzialalnosc("100000"),), _odl(pozostale="10000", doliczenie_dochodu="5000", dlugi=dlugi))
    wynik = _licz(przepisy, d)
    assert wynik.kwota("podstawa").wartosc == Decimal(90000)
    assert wynik.kwota("podatek").wartosc == Decimal(7200)


def test_5_11_strata_z_lat_wyzsza_niz_dochod_roku_jest_odmowa(przepisy: Przepisy) -> None:
    d = _dane((_dzialalnosc("5000"), _zrodlo(ZrodloSkali.PRACA, "50000")), _odl(strata_z_lat="5000.01"))
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, d)
    assert blad.value.kod == "pit.strata_ponad_dochod"
    assert blad.value.pole == "strata_z_lat"


def test_5_12_wspolne_rozliczenie_bez_danych_malzonka_jest_odmowa(przepisy: Przepisy) -> None:
    d = _dane((_dzialalnosc("100000"),), rozliczenie=Rozliczenie.Z_MALZONKIEM)
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, d)
    assert blad.value.kod == "pit.zeznanie_brak_malzonka"
    assert blad.value.pole == "malzonek"


def test_5_13_samodzielnie_z_danymi_malzonka_jest_odmowa(przepisy: Przepisy) -> None:
    d = _dane(
        (_dzialalnosc("100000"),),
        rozliczenie=Rozliczenie.SAMODZIELNIE,
        malzonek=MalzonekSkali(przychod=Decimal(0), koszty=Decimal(0), spoleczne=Decimal(0)),
    )
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, d)
    assert blad.value.kod == "pit.zeznanie_zbedny_malzonek"
    assert blad.value.pole == "malzonek"


def test_5_14_to_samo_zrodlo_dwa_razy_jest_odmowa(przepisy: Przepisy) -> None:
    d = _dane((_zrodlo(ZrodloSkali.PRACA, "10000"), _zrodlo(ZrodloSkali.PRACA, "20000")))
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, d)
    assert blad.value.kod == "pit.zrodlo_powtorzone"
    assert blad.value.pole == "zrodla"


def test_5_15_zwrot_od_podatku_dolicza_sie_do_podatku(przepisy: Przepisy) -> None:
    d = _dane((_dzialalnosc("100000"),), zwrot="300")
    assert _wartosc(przepisy, d, "podatek") == Decimal(8700)


def test_5_16_rok_bez_zaliczek_nie_laczy_dzialalnosci_z_praca(przepisy: Przepisy) -> None:
    d = _dane(
        (_dzialalnosc("100000"), _zrodlo(ZrodloSkali.PRACA, "57000")),
        rok_bez_zaliczek=True,
    )
    wynik = _licz(przepisy, d)
    assert wynik.kwota("dochod/dzialalnosc").wartosc == Decimal(100000)
    assert wynik.kwota("podatek").wartosc == Decimal(3240)


def test_5_17_doliczenie_po_zwolnieniu_laczy_sie_z_dochodem(przepisy: Przepisy) -> None:
    d = _dane((_dzialalnosc("80000"),), doliczenie_po_zwolnieniu="20000")
    assert _wartosc(przepisy, d, "podatek") == Decimal(8400)


def test_5_18_termomodernizacja_odlicza_sie_od_dochodu(przepisy: Przepisy) -> None:
    ulgi = (KwotaUlgi(rodzaj=RodzajUlgi.TERMOMODERNIZACJA, odliczenie=Decimal(53000)),)
    d = _dane((_dzialalnosc("100000"),), _odl(ulgi=ulgi))
    assert _wartosc(przepisy, d, "podatek") == Decimal(2040)


def test_5_19_zmniejszenie_z_dlugow_roku_i_lat(przepisy: Przepisy) -> None:
    dlugi = RozliczenieDlugow(
        zwiekszenie=Decimal(0),
        zmniejszenie_roku=Decimal(8000),
        zmniejszenie_z_lat=Decimal(2000),
        strata_po=Decimal(0),
    )
    d = _dane((_dzialalnosc("100000"),), _odl(dlugi=dlugi))
    assert _wartosc(przepisy, d, "podatek") == Decimal(7200)


def test_5_20_strata_z_dzialalnosci_przy_zwiekszeniu_dlugow(przepisy: Przepisy) -> None:
    dlugi = RozliczenieDlugow(
        zwiekszenie=Decimal(2000),
        zmniejszenie_roku=Decimal(0),
        zmniejszenie_z_lat=Decimal(0),
        strata_po=Decimal(0),
    )
    d = _dane((_dzialalnosc("0", "10000"), _zrodlo(ZrodloSkali.PRACA, "50000")), _odl(dlugi=dlugi))
    wynik = _licz(przepisy, d)
    assert wynik.kwota("podstawa").wartosc == Decimal(52000)
    assert wynik.kwota("strata_do_odliczenia").wartosc == Decimal(0)
    assert wynik.kwota("podatek").wartosc == Decimal(2640)


def test_5_21_ulga_dzialalnosci_ponad_jej_dochod_jest_odmowa(przepisy: Przepisy) -> None:
    ulgi = (KwotaUlgi(rodzaj=RodzajUlgi.ROBOTYZACJA, odliczenie=Decimal("20000.01")),)
    d = _dane((_dzialalnosc("20000"), _zrodlo(ZrodloSkali.PRACA, "50000")), _odl(ulgi=ulgi))
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, d)
    assert blad.value.kod == "pit.odliczenie_ponad_dochod"


def test_5_22_kraje_ponad_dochod_z_dzialalnosci_sa_odmowa(przepisy: Przepisy) -> None:
    kraje = (PodatekZagraniczny(kraj="DE", dochod=Decimal("10000.01"), podatek=Decimal(0)),)
    d = _dane((_zrodlo(ZrodloSkali.PRACA, "50000"), _dzialalnosc("10000")), kraje=kraje)
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, d)
    assert blad.value.kod == "pit.zagranica_ponad_dochod"
    assert blad.value.pole == "kraje"


def test_zagranica_odlicza_nie_wiecej_niz_udzial_w_podatku(przepisy: Przepisy) -> None:
    # Udział kraju w dochodzie 20 000 / 100 000 daje limit 8 400 × 0,2 = 1 680, mniejszy niż podatek 2 000.
    kraje = (PodatekZagraniczny(kraj="A", dochod=Decimal(20000), podatek=Decimal(2000)),)
    d = _dane((_dzialalnosc("100000"),), kraje=kraje)
    wynik = _licz(przepisy, d)
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal(1680)
    assert wynik.kwota("podatek").wartosc == Decimal(6720)


def test_bez_zagranicy_i_zwrotow_rownie_sie_podatkowi_wspolnemu(przepisy: Przepisy) -> None:
    d = _dane(
        (_dzialalnosc("160000"),),
        rozliczenie=Rozliczenie.Z_MALZONKIEM,
        malzonek=MalzonekSkali(przychod=Decimal(40000), koszty=Decimal(0), spoleczne=Decimal(0)),
    )
    wspolny = policz(
        PODATEK_ROCZNY_WSPOLNY,
        DaneWspolne(
            sposob=Sposob.MALZONKOWIE,
            dochod=Decimal(160000),
            odliczenia=Decimal(0),
            dochod_malzonka=Decimal(40000),
            odliczenia_malzonka=Decimal(0),
        ),
        cechy=JDG_SKALA,
        na_dzien=DZIEN,
        przepisy=przepisy,
    )
    assert _wartosc(przepisy, d, "podatek") == wspolny.kwota("podatek").wartosc


def test_liniowy_nie_skladal_zeznania_na_skali(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _dane((_dzialalnosc("100000"),)), cechy=JDG_LINIOWY)
    assert blad.value.kod == "pit.zeznanie_inna_forma"


def test_ryczalt_nie_liczy_podatku_od_dochodu(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _dane((_dzialalnosc("100000"),)), cechy=JDG_RYCZALT)
    assert blad.value.kod == "pit.przy_ryczalcie"


def test_koszty_przy_zwolnieniu_na_skali_licza_sie(przepisy: Przepisy) -> None:
    dane = DaneKosztowPracowniczych(przychod=Decimal(50000), zwolnione=Decimal(0), koszty=Decimal(20000))
    wynik = policz(KOSZTY_PRZY_ZWOLNIENIU, dane, cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert wynik.kwota("koszty_uznane").wartosc == Decimal(20000)


def test_koszty_przy_zwolnieniu_na_liniowym_i_ryczalcie_sa_odmowa(przepisy: Przepisy) -> None:
    # Krok zeznania na skali woła tę regułę także dla liniowego i ryczałtu, gdzie koszty się nie liczą.
    dane = DaneKosztowPracowniczych(przychod=Decimal(50000), zwolnione=Decimal(0), koszty=Decimal(20000))
    for cechy in (JDG_LINIOWY, JDG_RYCZALT):
        with pytest.raises(Odmowa) as blad:
            policz(KOSZTY_PRZY_ZWOLNIENIU, dane, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)
        assert blad.value.kod == "pit.koszty_pracownicze_tylko_skala"
