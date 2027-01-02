"""Podatek u źródła: reguła przykładów 001 do 030 i certyfikatu rezydencji, N09-3-11, oraz decyzja o ratach, N09-3-11a.

Oczekiwane wartości są przepisane z przykładów N09-3-11 (`N09-cit-3z4.przyklady.md`), bez poprawek.
Każdy przykład ma osobny test. Wartość oczekiwana nie jest liczona przez testowaną funkcję.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import usluga_rezydencja, usluga_rok, usluga_zrodlo
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_zrodlo import (
    DaneCertyfikatu,
    DaneWyplatyZrodlo,
    PodstawaPreferencji,
    TytulWyplaty,
    WyplacZrodlo,
    WyplatyZrodla,
    ZapiszRezydencje,
    ZapisanaWyplata,
)
from eliczydlo.moduly.cit.reguly_zrodlo import WYBOR_CERTYFIKAT_REZYDENCJI, WYBOR_PODATEK_U_ZRODLA
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ordynacja import usluga as ordynacja_usluga
from eliczydlo.moduly.ordynacja.dane_decyzja import NowaRata, ZapiszDecyzje, Zobowiazanie67a
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.rdzen import usluga_kontrahent, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_kontrahent import DodajKontrahenta
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajWplaty
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.silnik.zobowiazanie import Zobowiazanie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj_przepisy()
SPOLKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.SKALA, StatusVat.CZYNNY)
ESTONSKI = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
WYPLATA = date(2026, 5, 15)


def _odsetki(
    kwota: str,
    wczesniej: str = "0",
    *,
    powiazany: bool | None = True,
    opinia: bool = False,
    oswiadczenie: bool = False,
    cert_od: date | None = date(2025, 5, 15),
    cert_do: date | None = None,
    zmiana: date | None = None,
    stawka: str | None = "0.05",
    miesiace: int = 12,
) -> DaneWyplatyZrodlo:
    """Odsetki od nierezydenta, powiązanego, z umową 5 % i certyfikatem. Domyślnie tak jak w przykładzie 001."""
    return DaneWyplatyZrodlo(
        tytul=TytulWyplaty.ODSETKI_I_LICENCJE,
        kwota=Decimal(kwota),
        odbiorca_nierezydent=True,
        powiazany=powiazany,
        wyplacono_wczesniej=Decimal(wczesniej),
        rozpoczete_miesiace_roku=miesiace,
        preferencja=PodstawaPreferencji.UMOWA,
        stawka_umowna=None if stawka is None else Decimal(stawka),
        dzien_certyfikatu=cert_od,
        certyfikat_wazny_do=cert_do,
        zmiana_siedziby_od=zmiana,
        opinia_wazna=opinia,
        oswiadczenie_platnika=oswiadczenie,
    )


def _uslugi(kwota: str) -> DaneWyplatyZrodlo:
    """Usługi niematerialne od nierezydenta, bez umowy: stawka ustawowa 20 %, bez progu."""
    return DaneWyplatyZrodlo(
        tytul=TytulWyplaty.USLUGI_NIEMATERIALNE,
        kwota=Decimal(kwota),
        odbiorca_nierezydent=True,
        powiazany=None,
        wyplacono_wczesniej=Decimal(0),
        rozpoczete_miesiace_roku=12,
        preferencja=PodstawaPreferencji.BRAK,
        stawka_umowna=None,
        dzien_certyfikatu=None,
        certyfikat_wazny_do=None,
        zmiana_siedziby_od=None,
        opinia_wazna=False,
        oswiadczenie_platnika=False,
    )


def _dywidenda(
    kwota: str,
    *,
    nierezydent: bool,
    preferencja: PodstawaPreferencji = PodstawaPreferencji.BRAK,
    cert_od: date | None = None,
    wczesniej: str = "0",
) -> DaneWyplatyZrodlo:
    return DaneWyplatyZrodlo(
        tytul=TytulWyplaty.DYWIDENDA,
        kwota=Decimal(kwota),
        odbiorca_nierezydent=nierezydent,
        powiazany=True,
        wyplacono_wczesniej=Decimal(wczesniej),
        rozpoczete_miesiace_roku=12,
        preferencja=preferencja,
        stawka_umowna=None,
        dzien_certyfikatu=cert_od,
        certyfikat_wazny_do=None,
        zmiana_siedziby_od=None,
        opinia_wazna=False,
        oswiadczenie_platnika=False,
    )


def _wynik(
    dane: DaneWyplatyZrodlo, cechy: Cechy = SPOLKA, dzien: date = WYPLATA
) -> tuple[Decimal, Decimal, Decimal]:
    obliczenie = policz(WYBOR_PODATEK_U_ZRODLA, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)
    return (
        obliczenie.kwota("podstawa").wartosc,
        obliczenie.kwota("podatek").wartosc,
        obliczenie.kwota("do_wyplaty").wartosc,
    )


def _odmowa_kod(dane: DaneWyplatyZrodlo, cechy: Cechy = SPOLKA, dzien: date = WYPLATA) -> str:
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_PODATEK_U_ZRODLA, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)
    return blad.value.kod


def _certyfikat(
    cert_od: date | None, cert_do: date | None = None, zmiana: date | None = None, dzien: date = WYPLATA
) -> bool:
    obliczenie = policz(
        WYBOR_CERTYFIKAT_REZYDENCJI,
        DaneCertyfikatu(dzien_certyfikatu=cert_od, certyfikat_wazny_do=cert_do, zmiana_siedziby_od=zmiana),
        cechy=SPOLKA,
        na_dzien=dzien,
        przepisy=PRZEPISY,
    )
    wartosc = obliczenie.ustalenie("certyfikat").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


# 001 do 007: próg 2 000 000 zł, art. 26 ust. 2e. Nadwyżka liczy się tylko bez opinii i oświadczenia.
def test_przyklad_001_nadwyzka_ponad_prog_po_stawce_ustawowej_i_umownej() -> None:
    assert _wynik(_odsetki("200000", "1900000")) == (Decimal("200000"), Decimal("25000"), Decimal("175000"))


def test_przyklad_002_kwota_w_calosci_w_progu_po_stawce_umownej() -> None:
    assert _wynik(_odsetki("200000", "1800000"))[1] == Decimal("10000")


def test_przyklad_003_nadwyzka_jednej_zlotowki_zaokragla_sie_do_zlotych() -> None:
    assert _wynik(_odsetki("200000", "1800001"))[1] == Decimal("10000")


def test_przyklad_003_nadwyzka_jednej_zlotowki_ustala_przekroczenie_progu() -> None:
    obliczenie = policz(
        WYBOR_PODATEK_U_ZRODLA, _odsetki("200000", "1800001"), cechy=SPOLKA, na_dzien=WYPLATA, przepisy=PRZEPISY
    )
    assert obliczenie.ustalenie("prog_przekroczony").wartosc is True


def test_przyklad_004_kwota_tuz_ponizej_progu_bez_nadwyzki() -> None:
    assert _wynik(_odsetki("200000", "1799999"))[1] == Decimal("10000")


def test_przyklad_005_opinia_wazna_wylacza_prog() -> None:
    assert _wynik(_odsetki("200000", "1900000", opinia=True))[1] == Decimal("10000")


def test_przyklad_006_oswiadczenie_platnika_wylacza_prog() -> None:
    assert _wynik(_odsetki("200000", "1900000", oswiadczenie=True))[1] == Decimal("10000")


def test_przyklad_007_odbiorca_niepowiazany_bez_progu() -> None:
    assert _wynik(_odsetki("200000", "1900000", powiazany=False))[1] == Decimal("10000")


# 008 i 009: podstawa zaokrąglona do złotych, podatek też. Kwota do wypłaty od kwoty sprzed zaokrąglenia.
def test_przyklad_008_usluga_podstawa_1003_podatek_201_do_wyplaty_801_50() -> None:
    assert _wynik(_uslugi("1002.50")) == (Decimal("1003"), Decimal("201"), Decimal("801.50"))


def test_przyklad_009_usluga_podstawa_1002_podatek_200_do_wyplaty_802_49() -> None:
    assert _wynik(_uslugi("1002.49")) == (Decimal("1002"), Decimal("200"), Decimal("802.49"))


# 010 do 012: dywidenda i raj, stawka 19 %.
def test_przyklad_010_dywidenda_rezydenta_19_procent() -> None:
    assert _wynik(_dywidenda("100000", nierezydent=False))[1] == Decimal("19000")


def test_przyklad_011_dywidenda_rezydenta_zwolnienie_daje_zero() -> None:
    dane = _dywidenda("100000", nierezydent=False, preferencja=PodstawaPreferencji.ZWOLNIENIE)
    assert _wynik(dane)[1] == Decimal("0")


def test_przyklad_012_raj_bez_umowy_19_procent() -> None:
    dane = DaneWyplatyZrodlo(
        tytul=TytulWyplaty.ZYSKI_KAPITALOWE_RAJ,
        kwota=Decimal("100000"),
        odbiorca_nierezydent=True,
        powiazany=None,
        wyplacono_wczesniej=Decimal(0),
        rozpoczete_miesiace_roku=12,
        preferencja=PodstawaPreferencji.BRAK,
        stawka_umowna=None,
        dzien_certyfikatu=None,
        certyfikat_wazny_do=None,
        zmiana_siedziby_od=None,
        opinia_wazna=False,
        oswiadczenie_platnika=False,
    )
    assert _wynik(dane)[1] == Decimal("19000")


# 013: rok 6 rozpoczętych miesięcy, próg 2 000 000 × 6 / 12 = 1 000 000 zł.
def test_przyklad_013_prog_proporcjonalny_do_sześciu_miesiecy() -> None:
    dane = DaneWyplatyZrodlo(
        tytul=TytulWyplaty.ODSETKI_I_LICENCJE,
        kwota=Decimal("100000"),
        odbiorca_nierezydent=True,
        powiazany=True,
        wyplacono_wczesniej=Decimal("1000000"),
        rozpoczete_miesiace_roku=6,
        preferencja=PodstawaPreferencji.BRAK,
        stawka_umowna=None,
        dzien_certyfikatu=None,
        certyfikat_wazny_do=None,
        zmiana_siedziby_od=None,
        opinia_wazna=False,
        oswiadczenie_platnika=False,
    )
    assert _wynik(dane)[1] == Decimal("20000")


# 014 do 016: certyfikat bez okresu ważności obowiązuje 12 miesięcy od wydania, dzień końca włącznie.
def test_przyklad_014_certyfikat_bez_okresu_z_15_05_2025_obowiazuje_15_05_2026() -> None:
    assert _certyfikat(date(2025, 5, 15)) is True
    assert _wynik(_odsetki("100000", cert_od=date(2025, 5, 15)))[1] == Decimal("5000")


def test_przyklad_015_certyfikat_z_14_05_2025_minal_dzien_wczesniej() -> None:
    assert _certyfikat(date(2025, 5, 14)) is False
    assert _odmowa_kod(_odsetki("100000", cert_od=date(2025, 5, 14))) == "cit.zrodlo_brak_certyfikatu"


def test_przyklad_016_certyfikat_z_16_05_2025_wazny() -> None:
    assert _certyfikat(date(2025, 5, 16)) is True
    assert _wynik(_odsetki("100000", cert_od=date(2025, 5, 16)))[1] == Decimal("5000")


# 017 do 025: odmowy i zwolnienia.
def test_przyklad_017_brak_powiazania_odmowa() -> None:
    assert _odmowa_kod(_odsetki("100000", powiazany=None)) == "cit.zrodlo_brak_powiazania"


def test_przyklad_018_umowa_bez_stawki_odmowa() -> None:
    assert _odmowa_kod(_odsetki("100000", stawka=None)) == "cit.zrodlo_brak_stawki_umownej"


def test_przyklad_019_jdg_uslugi_20_procent() -> None:
    assert _wynik(_uslugi("10000"), cechy=JDG)[1] == Decimal("2000")


def test_przyklad_020_jdg_dywidenda_odmowa() -> None:
    assert _odmowa_kod(_dywidenda("10000", nierezydent=False), cechy=JDG) == "cit.zrodlo_dywidenda_forma"


def test_przyklad_021_widowiska_20_procent() -> None:
    dane = DaneWyplatyZrodlo(
        tytul=TytulWyplaty.WIDOWISKA_I_SPORT,
        kwota=Decimal("10000"),
        odbiorca_nierezydent=True,
        powiazany=None,
        wyplacono_wczesniej=Decimal(0),
        rozpoczete_miesiace_roku=12,
        preferencja=PodstawaPreferencji.BRAK,
        stawka_umowna=None,
        dzien_certyfikatu=None,
        certyfikat_wazny_do=None,
        zmiana_siedziby_od=None,
        opinia_wazna=False,
        oswiadczenie_platnika=False,
    )
    assert _wynik(dane)[1] == Decimal("2000")


def test_przyklad_022_zmiana_siedziby_certyfikat_nie_dziala_odmowa() -> None:
    dane = _odsetki("100000", cert_od=date(2025, 5, 15), zmiana=date(2026, 5, 1))
    assert _odmowa_kod(dane) == "cit.zrodlo_brak_certyfikatu"
    assert _certyfikat(date(2025, 5, 15), zmiana=date(2026, 5, 1)) is False


def test_przyklad_023_zwolnienie_dywidendy_nierezydenta_bez_certyfikatu_odmowa() -> None:
    dane = _dywidenda("100000", nierezydent=True, preferencja=PodstawaPreferencji.ZWOLNIENIE)
    assert _odmowa_kod(dane) == "cit.zrodlo_brak_certyfikatu"


def test_przyklad_024_zwolnienie_dla_uslug_niematerialnych_odmowa() -> None:
    dane = DaneWyplatyZrodlo(
        tytul=TytulWyplaty.USLUGI_NIEMATERIALNE,
        kwota=Decimal("100000"),
        odbiorca_nierezydent=True,
        powiazany=True,
        wyplacono_wczesniej=Decimal(0),
        rozpoczete_miesiace_roku=12,
        preferencja=PodstawaPreferencji.ZWOLNIENIE,
        stawka_umowna=None,
        dzien_certyfikatu=date(2025, 5, 15),
        certyfikat_wazny_do=None,
        zmiana_siedziby_od=None,
        opinia_wazna=False,
        oswiadczenie_platnika=False,
    )
    assert _odmowa_kod(dane) == "cit.zrodlo_zwolnienie_tytul"


def test_przyklad_025_dywidenda_zwolnienie_z_certyfikatem_bez_nadwyzki_daje_zero() -> None:
    dane = _dywidenda(
        "100000", nierezydent=True, preferencja=PodstawaPreferencji.ZWOLNIENIE, cert_od=date(2025, 5, 15)
    )
    assert _wynik(dane)[1] == Decimal("0")


# 026 i 027: zaokrąglenie podstawy i podatku do złotych, ZLOTY_OD_50_GR (Ordynacja art. 63 § 1).
def test_przyklad_026_dywidenda_10002_50_podstawa_10003_podatek_1901_do_wyplaty_8101_50() -> None:
    assert _wynik(_dywidenda("10002.50", nierezydent=False)) == (
        Decimal("10003"),
        Decimal("1901"),
        Decimal("8101.50"),
    )


def test_przyklad_027_odsetki_100010_umowa_5_procent_daje_5001() -> None:
    assert _wynik(_odsetki("100010", wczesniej="0"))[1] == Decimal("5001")


def test_przyklad_027_odsetki_100009_umowa_5_procent_daje_5000() -> None:
    assert _wynik(_odsetki("100009", wczesniej="0"))[1] == Decimal("5000")


def test_przyklad_028_wyplata_17_03_2026_przed_przepisem_odmowa() -> None:
    dane = _uslugi("10000")
    assert _odmowa_kod(dane, dzien=date(2026, 3, 17)) == "przepisy.brak_reguly"


def test_przyklad_029_wyplata_18_03_2026_uslugi_20_procent() -> None:
    assert _wynik(_uslugi("10000"), dzien=date(2026, 3, 18))[1] == Decimal("2000")


def test_przyklad_030_cit_estonski_uslugi_20_procent() -> None:
    assert _wynik(_uslugi("10000"), cechy=ESTONSKI)[1] == Decimal("2000")


# U1 do U5: usługa na bazie z migracjami. Zegar stoi na 10.06.2026, więc wpłaty z maja i czerwca są z przeszłości.
WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zrodlo.sqlite")
    firma = Firma(
        id="spolka-zrodlo",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=wczytaj_przepisy(),
        zegar=Zegar(datetime(2026, 6, 10, 12, 0, tzinfo=WARSZAWA)),
    )
    # Okres od 1.04.2026: fakt `ksiegi.rok_obrotowy_miesiace` zna tekst od 26.03.2026, więc okres od 1.01.2026 się nie otwiera.
    # Rok ma 12 rozpoczętych miesięcy, jak w przykładach, a U2 dalej wymaga sumy, bo pierwsza wypłata jest po początku roku.
    ksiegi_usluga.otworz_okres(
        kontekst, OtworzOkres("2026", date(2026, 4, 1), date(2027, 3, 31), RodzajOkresu.ZWYKLY, None, None)
    )
    usluga_rok.opisz_rok(
        kontekst,
        OpiszRok(
            rok=date(2026, 6, 1),
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=1,
        ),
    )
    yield kontekst
    conn.close()


def _kontrahent(k: Kontekst) -> int:
    return usluga_kontrahent.dodaj_kontrahenta(
        k,
        DodajKontrahenta(
            nip=None,
            kraj="DE",
            numer_zagraniczny="DE123456789",
            nazwa="Odbiorca",
            adres=None,
            powiazany=True,
        ),
    )


def _zapisz_certyfikat(k: Kontekst, kontrahent_id: int) -> None:
    # Certyfikat od 15.05.2025 bez okresu ważności, jak w przykładzie 001.
    usluga_rezydencja.zapisz(
        k,
        ZapiszRezydencje(
            kontrahent_id=kontrahent_id,
            osoba_id=None,
            kraj="DE",
            certyfikat_od=date(2025, 5, 15),
            certyfikat_do=None,
            zmiana_siedziby_od=None,
        ),
    )


def _zapisz_odsetki(k: Kontekst, kontrahent_id: int, dzien: date, kwota: str, poza: Decimal | None = None) -> ZapisanaWyplata:
    return usluga_zrodlo.zapisz_wyplate(
        k,
        WyplacZrodlo(
            kontrahent_id=kontrahent_id,
            tytul=TytulWyplaty.ODSETKI_I_LICENCJE,
            dzien=dzien,
            waluta="PLN",
            kwota=Decimal(kwota),
            preferencja=PodstawaPreferencji.UMOWA,
            stawka_umowna=Decimal("0.05"),
            wyplacono_poza_programem=poza,
        ),
    )


def _zapisz_uslugi(k: Kontekst, kontrahent_id: int, dzien: date, kwota: str) -> ZapisanaWyplata:
    # Usługi bez umowy: stawka ustawowa 20 %, bez progu, więc suma sprzed programu nie jest potrzebna.
    return usluga_zrodlo.zapisz_wyplate(
        k,
        WyplacZrodlo(
            kontrahent_id=kontrahent_id,
            tytul=TytulWyplaty.USLUGI_NIEMATERIALNE,
            dzien=dzien,
            waluta="PLN",
            kwota=Decimal(kwota),
            preferencja=PodstawaPreferencji.BRAK,
            stawka_umowna=None,
            wyplacono_poza_programem=None,
        ),
    )


def _wplac(k: Kontekst, data: date, okres: str, kwota: str) -> None:
    usluga_zapisy.zapisz_wplate(
        k,
        NowaWplata(rodzaj=RodzajWplaty.CIT_ZRODLO.value, data=data, okres=okres, kwota=Decimal(kwota)),
    )


def _zobowiazanie(k: Kontekst) -> Zobowiazanie:
    zobowiazania = usluga_zrodlo.zobowiazania_zrodlo(k, Okres.rok(2026))
    assert len(zobowiazania) == 1
    return zobowiazania[0]


def test_u1_wyplata_poza_programem_jak_przyklad_001(k: Kontekst) -> None:
    kontrahent_id = _kontrahent(k)
    _zapisz_certyfikat(k, kontrahent_id)
    wynik = _zapisz_odsetki(k, kontrahent_id, date(2026, 5, 15), "200000", poza=Decimal("1900000"))
    assert wynik.podatek == Decimal("25000")
    assert wynik.do_wyplaty == Decimal("175000")
    assert wynik.termin == date(2026, 6, 8)


def test_u2_brak_sumy_wczesniejszej_odmowa_a_zero_przechodzi(k: Kontekst) -> None:
    kontrahent_id = _kontrahent(k)
    _zapisz_certyfikat(k, kontrahent_id)
    with pytest.raises(Odmowa) as blad:
        _zapisz_odsetki(k, kontrahent_id, date(2026, 5, 15), "200000")
    assert blad.value.kod == "cit.zrodlo_brak_sumy_wczesniejszej"
    wynik = _zapisz_odsetki(k, kontrahent_id, date(2026, 5, 15), "200000", poza=Decimal("0"))
    assert wynik.podatek == Decimal("10000")


def test_u3_zobowiazanie_splata_czesciowa_i_pelna(k: Kontekst) -> None:
    kontrahent_id = _kontrahent(k)
    _zapisz_certyfikat(k, kontrahent_id)
    _zapisz_odsetki(k, kontrahent_id, date(2026, 5, 15), "200000", poza=Decimal("1900000"))
    _wplac(k, date(2026, 6, 1), "2026-05", "10000")
    zobowiazanie = _zobowiazanie(k)
    assert zobowiazanie.kwota == Decimal("25000")
    assert zobowiazanie.zostalo == Decimal("15000")
    assert zobowiazanie.zalatwiono is None
    _wplac(k, date(2026, 6, 5), "2026-05", "15000")
    zobowiazanie = _zobowiazanie(k)
    assert zobowiazanie.zostalo == Decimal("0")
    assert zobowiazanie.zalatwiono == date(2026, 6, 5)


def test_u4_odsetki_po_terminie_zostaja_85_27(k: Kontekst) -> None:
    kontrahent_id = _kontrahent(k)
    _zapisz_uslugi(k, kontrahent_id, date(2026, 4, 20), "50000")
    _wplac(k, date(2026, 6, 6), "2026-04", "10000")
    zobowiazanie = _zobowiazanie(k)
    assert zobowiazanie.kwota == Decimal("10000")
    assert zobowiazanie.termin.dzien == date(2026, 5, 7)
    assert zobowiazanie.zostalo == Decimal("85.27")
    assert zobowiazanie.zalatwiono is None


def test_u5_odsetki_w_progu_nie_naliczane_zalatwiono_06_06(k: Kontekst) -> None:
    kontrahent_id = _kontrahent(k)
    _zapisz_uslugi(k, kontrahent_id, date(2026, 4, 20), "5000")
    _wplac(k, date(2026, 6, 6), "2026-04", "1000")
    zobowiazanie = _zobowiazanie(k)
    assert zobowiazanie.kwota == Decimal("1000")
    assert zobowiazanie.zostalo == Decimal("0")
    assert zobowiazanie.zalatwiono == date(2026, 6, 6)


def test_storno_wyplaty_zostawia_wiersz_i_zdejmuje_sume(k: Kontekst) -> None:
    kontrahent_id = _kontrahent(k)
    _zapisz_certyfikat(k, kontrahent_id)
    wynik = _zapisz_odsetki(k, kontrahent_id, date(2026, 5, 15), "200000", poza=Decimal("1900000"))
    okres = usluga_rok.rok_podatkowy(k, date(2026, 5, 15))
    assert usluga_zrodlo.suma_wyplat(k, kontrahent_id, okres) == Decimal("2100000")
    usluga_zrodlo.stornuj_wyplate(k, wynik.id, "pomyłka")
    assert usluga_zrodlo.suma_wyplat(k, kontrahent_id, okres) == Decimal("1900000")
    assert usluga_zrodlo.wyplaty_roku(k, WyplatyZrodla(rok=2026)).wiersze == ()


# N09-3-11a: decyzja o ratach albo odroczeniu. Przykład jest z maja 2027, więc zegar i okres są z 2027 roku.
def _k_2027(k: Kontekst) -> Kontekst:
    """Kontekst z zegarem w czerwcu 2027 i okresem podatkowym od 1.04.2027, bo fixture `k` stoi w 2026 roku."""
    k27 = replace(k, zegar=Zegar(datetime(2027, 6, 10, 12, 0, tzinfo=WARSZAWA)))
    ksiegi_usluga.otworz_okres(
        k27, OtworzOkres("2027", date(2027, 4, 1), date(2028, 3, 31), RodzajOkresu.ZWYKLY, None, None)
    )
    usluga_rok.opisz_rok(
        k27,
        OpiszRok(
            rok=date(2027, 6, 1),
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=2,
        ),
    )
    return k27


def _odbiorca_2027(k: Kontekst) -> int:
    kontrahent_id = _kontrahent(k)
    # Certyfikat bez okresu ważności obowiązuje 12 miesięcy, więc na maj 2027 jest wydany w styczniu 2027.
    usluga_rezydencja.zapisz(
        k,
        ZapiszRezydencje(
            kontrahent_id=kontrahent_id,
            osoba_id=None,
            kraj="DE",
            certyfikat_od=date(2027, 1, 15),
            certyfikat_do=None,
            zmiana_siedziby_od=None,
        ),
    )
    return kontrahent_id


def _decyzja_2027(k: Kontekst, kwota: str, dzien: date = date(2027, 6, 1)) -> int:
    # Decyzja na podatek maja 2027 z jedną ratą na całą objętą kwotę, bez odsetek w racie.
    return ordynacja_usluga.zapisz_decyzje(
        k,
        ZapiszDecyzje(
            zobowiazanie=Zobowiazanie67a.CIT_ZRODLO,
            okres="2027-05",
            wspolnik_id=None,
            rodzaj=RodzajUlgi.PODATEK,
            wniosek=None,
            data_decyzji=dzien,
            doreczono=None,
            kwota=Decimal(kwota),
            oplata_prolongacyjna=None,
            termin_pierwotny=date(2027, 6, 7),
            raty=(NowaRata(nr=1, termin_podany=date(2027, 6, 7), kwota=Decimal(kwota)),),
            uwagi=None,
            osoba_id=None,
        ),
    )


def _zobowiazanie_2027(k: Kontekst) -> Zobowiazanie:
    zobowiazania = usluga_zrodlo.zobowiazania_zrodlo(k, Okres.rok(2027))
    assert len(zobowiazania) == 1
    return zobowiazania[0]


def test_n09_3_11a_przyjecie_z_decyzja_10000_i_wplata_5000_zostawia_10000(k: Kontekst) -> None:
    k27 = _k_2027(k)
    kontrahent_id = _odbiorca_2027(k27)
    _zapisz_odsetki(k27, kontrahent_id, date(2027, 5, 15), "200000", poza=Decimal("1900000"))
    _decyzja_2027(k27, "10000")
    _wplac(k27, date(2027, 6, 5), "2027-05", "5000")
    zobowiazanie = _zobowiazanie_2027(k27)
    assert zobowiazanie.kwota == Decimal("25000")
    assert zobowiazanie.zostalo == Decimal("10000")
    assert zobowiazanie.powod_braku_kwoty is None


def test_n09_3_11a_przyjecie_bez_decyzji_wplata_5000_zostawia_20000(k: Kontekst) -> None:
    k27 = _k_2027(k)
    kontrahent_id = _odbiorca_2027(k27)
    _zapisz_odsetki(k27, kontrahent_id, date(2027, 5, 15), "200000", poza=Decimal("1900000"))
    _wplac(k27, date(2027, 6, 5), "2027-05", "5000")
    zobowiazanie = _zobowiazanie_2027(k27)
    assert zobowiazanie.kwota == Decimal("25000")
    assert zobowiazanie.zostalo == Decimal("20000")


def test_n09_3_11a_decyzja_obejmujaca_calosc_zeruje_zostalo_i_daje_dzien_wydania(k: Kontekst) -> None:
    k27 = _k_2027(k)
    kontrahent_id = _odbiorca_2027(k27)
    _zapisz_odsetki(k27, kontrahent_id, date(2027, 5, 15), "200000", poza=Decimal("1900000"))
    _decyzja_2027(k27, "25000", date(2027, 6, 1))
    zobowiazanie = _zobowiazanie_2027(k27)
    assert zobowiazanie.kwota == Decimal("25000")
    assert zobowiazanie.zostalo == Decimal("0")
    assert zobowiazanie.zalatwiono == date(2027, 6, 1)


def test_n09_3_11a_rata_bez_podzialu_daje_zostalo_none_z_powodem(k: Kontekst) -> None:
    k27 = _k_2027(k)
    kontrahent_id = _odbiorca_2027(k27)
    _zapisz_odsetki(k27, kontrahent_id, date(2027, 5, 15), "200000", poza=Decimal("1900000"))
    # Rata bez `w_tym_odsetki` to rata przeniesiona bez podziału, więc jej część w podatku nie jest znana.
    with transakcja(k27.conn):
        kursor = k27.conn.execute(
            "INSERT INTO decyzja_organu (zobowiazanie, okres, rodzaj, data_decyzji, kwota_gr, termin_pierwotny, utworzono) "
            "VALUES ('cit-zrodlo', '2027-05', 'podatek', '2027-06-01', 2500000, '2027-06-07', '2027-06-01T12:00:00')"
        )
        decyzja_id = int(kursor.lastrowid or 0)
        k27.conn.execute(
            "INSERT INTO rata (decyzja_organu_id, nr, termin_podany, termin, kwota_gr, w_tym_odsetki_gr, utworzono) "
            "VALUES (?, 1, '2027-06-07', '2027-06-07', 2500000, NULL, '2027-06-01T12:00:00')",
            (decyzja_id,),
        )
    zobowiazanie = _zobowiazanie_2027(k27)
    assert zobowiazanie.kwota == Decimal("25000")
    assert zobowiazanie.zostalo is None
    assert zobowiazanie.zalatwiono is None
    assert zobowiazanie.powod_braku_kwoty is not None
    assert zobowiazanie.powod_braku_kwoty.kod == "ordynacja.podzial_raty_nieznany"
