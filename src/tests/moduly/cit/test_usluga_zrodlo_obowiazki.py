"""Obowiązki podatku u źródła: oświadczenie, dalsze oświadczenie, IFT-2R, CIT-10Z, opinia i zwrot.

Wartości oczekiwane są wpisane ręcznie z przepisów i z rachunku na kartce, nie liczone funkcjami testowanymi.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.cit import usluga_rezydencja, usluga_rok, usluga_zrodlo, usluga_zrodlo_obowiazki
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_zrodlo import PodstawaPreferencji, TytulWyplaty, WyplacZrodlo, ZapiszRezydencje
from eliczydlo.moduly.cit.dane_zrodlo_obowiazki import (
    CofnijZlozenieZrodla,
    DaneObowiazkowZrodla,
    DaneOpinii,
    DaneZwrotu,
    ObowiazekZrodla,
    Wnioskodawca,
    ZapiszOswiadczenieZrodla,
)
from eliczydlo.moduly.cit.reguly_zrodlo_obowiazki import (
    KLUCZE_TERMINOW,
    WYBOR_OBOWIAZKI_ZRODLA,
    WYBOR_OPINIA_PREFERENCJI,
    WYBOR_ZWROT_ZRODLA,
)
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.rdzen import usluga_kontrahent, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_kontrahent import DodajKontrahenta
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj_przepisy()
SPOLKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
KONIEC_2026 = date(2026, 12, 31)


def _obowiazki(dane: DaneObowiazkowZrodla) -> Obliczenie:
    return policz(WYBOR_OBOWIAZKI_ZRODLA, dane, cechy=SPOLKA, na_dzien=KONIEC_2026, przepisy=PRZEPISY)


def _dane(
    *,
    byly_wyplaty: bool = False,
    byl_nierezydent: bool = False,
    pobrano_podatek: bool = False,
    dzien_przekroczenia: date | None = None,
    oswiadczenie_zlozono: date | None = None,
    dalsze_wyplaty: bool = False,
) -> DaneObowiazkowZrodla:
    return DaneObowiazkowZrodla(
        koniec_roku=KONIEC_2026,
        byly_wyplaty=byly_wyplaty,
        byl_nierezydent=byl_nierezydent,
        pobrano_podatek=pobrano_podatek,
        dzien_przekroczenia=dzien_przekroczenia,
        oswiadczenie_zlozono=oswiadczenie_zlozono,
        dalsze_wyplaty=dalsze_wyplaty,
        dzien_wyplaty_zakladowi=None,
        dzien_wniosku_informacji=None,
    )


# Termin IFT-2R roczna: koniec trzeciego miesiąca po roku, czyli 31.03.2027 (środa, bez przesunięcia).
def test_ift2r_roczna_dla_nierezydenta_konczy_sie_31_marca() -> None:
    wynik = _obowiazki(_dane(byly_wyplaty=True, byl_nierezydent=True))
    assert wynik.termin(KLUCZE_TERMINOW[ObowiazekZrodla.IFT2R]).dzien == date(2027, 3, 31)


# CIT-10Z: koniec pierwszego miesiąca po roku, 31.01.2027 to niedziela, więc przesunięcie na 1.02.2027 (Ordynacja art. 12 § 5).
def test_cit10z_z_niedzielnym_terminem_przesuwa_sie_na_poniedzialek() -> None:
    wynik = _obowiazki(_dane(byly_wyplaty=True, pobrano_podatek=True))
    assert wynik.termin(KLUCZE_TERMINOW[ObowiazekZrodla.CIT10Z]).dzien == date(2027, 2, 1)


def test_cit10z_bez_poboru_podatku_nie_ma_terminu() -> None:
    wynik = _obowiazki(_dane(byly_wyplaty=True, pobrano_podatek=False))
    assert wynik.termin(KLUCZE_TERMINOW[ObowiazekZrodla.CIT10Z]) is None


# Oświadczenie: ostatni dzień drugiego miesiąca po przekroczeniu, art. 26 ust. 7c. Przekroczenie 15.05.2026 daje 31.07.2026.
def test_oswiadczenie_po_przekroczeniu_progu_ma_termin_dwa_miesiace_pozniej() -> None:
    wynik = _obowiazki(_dane(byly_wyplaty=True, dzien_przekroczenia=date(2026, 5, 15)))
    assert wynik.termin(KLUCZE_TERMINOW[ObowiazekZrodla.OSWIADCZENIE]).dzien == date(2026, 7, 31)


# Dalsze oświadczenie, art. 26 ust. 7g: ostatni dzień miesiąca po końcu roku, czyli 31.01.2027, to niedziela,
# więc termin przesuwa się na 1.02.2027.
def test_dalsze_oswiadczenie_z_niedzielnym_terminem_przesuwa_sie_na_poniedzialek() -> None:
    wynik = _obowiazki(
        _dane(
            byly_wyplaty=True,
            dzien_przekroczenia=date(2026, 5, 15),
            oswiadczenie_zlozono=date(2026, 6, 5),
            dalsze_wyplaty=True,
        )
    )
    assert wynik.termin(KLUCZE_TERMINOW[ObowiazekZrodla.OSWIADCZENIE_DALSZE]).dzien == date(2027, 2, 1)


def test_bez_dalszych_wyplat_nie_ma_terminu_dalszego_oswiadczenia() -> None:
    wynik = _obowiazki(
        _dane(
            byly_wyplaty=True,
            dzien_przekroczenia=date(2026, 5, 15),
            oswiadczenie_zlozono=date(2026, 6, 5),
            dalsze_wyplaty=False,
        )
    )
    assert wynik.termin(KLUCZE_TERMINOW[ObowiazekZrodla.OSWIADCZENIE_DALSZE]) is None


def test_bez_wyplat_nie_ma_zadnego_obowiazku() -> None:
    wynik = _obowiazki(_dane())
    assert all(wynik.termin(klucz) is None for klucz in KLUCZE_TERMINOW.values())


# Opinia o stosowaniu preferencji: opłata 2000 zł, opłata w 7 dni (8.06.2026), opinia w 6 miesięcy (1.12.2026).
def test_opinia_plata_2000_i_dwa_terminy_od_wniosku() -> None:
    wynik = policz(
        WYBOR_OPINIA_PREFERENCJI,
        DaneOpinii(dzien_wniosku=date(2026, 6, 1)),
        cechy=SPOLKA,
        na_dzien=date(2026, 6, 1),
        przepisy=PRZEPISY,
    )
    assert wynik.kwota("oplata").wartosc == Decimal("2000")
    assert wynik.termin("cit.opinia_oplata_termin").dzien == date(2026, 6, 8)
    assert wynik.termin("cit.opinia_termin").dzien == date(2026, 12, 1)


# Należny 50 000 × 5 % = 2 500 zł, pobrano 10 000 zł, zwrot 7 500 zł.
def test_zwrot_to_pobrany_minus_nalezny() -> None:
    wynik = policz(
        WYBOR_ZWROT_ZRODLA,
        DaneZwrotu(
            pobrany=Decimal("10000"),
            podstawa=Decimal("50000"),
            stawka_nalezna=Decimal("0.05"),
            wnioskodawca=Wnioskodawca.PODATNIK,
            wlasne_srodki=False,
            dzien_wniosku=date(2026, 6, 10),
        ),
        cechy=SPOLKA,
        na_dzien=date(2026, 6, 10),
        przepisy=PRZEPISY,
    )
    assert wynik.kwota("nalezny").wartosc == Decimal("2500")
    assert wynik.kwota("zwrot").wartosc == Decimal("7500")


# Należny 10 002,50 × 15 % = 1 500,375 zł, po zaokrągleniu do złotych 1 500 zł, zwrot z 2 000 zł to 500 zł.
def test_zwrot_zaokragla_nalezny_do_pelnych_zlotych() -> None:
    wynik = policz(
        WYBOR_ZWROT_ZRODLA,
        DaneZwrotu(
            pobrany=Decimal("2000"),
            podstawa=Decimal("10002.50"),
            stawka_nalezna=Decimal("0.15"),
            wnioskodawca=Wnioskodawca.PODATNIK,
            wlasne_srodki=False,
            dzien_wniosku=date(2026, 6, 10),
        ),
        cechy=SPOLKA,
        na_dzien=date(2026, 6, 10),
        przepisy=PRZEPISY,
    )
    assert wynik.kwota("nalezny").wartosc == Decimal("1500")
    assert wynik.kwota("zwrot").wartosc == Decimal("500")


# Termin wydania decyzji o zwrocie: 6 miesięcy od wniosku z 10.06.2026, czyli 10.12.2026.
def test_zwrot_termin_szesc_miesiecy_od_wniosku() -> None:
    wynik = policz(
        WYBOR_ZWROT_ZRODLA,
        DaneZwrotu(
            pobrany=Decimal("10000"),
            podstawa=Decimal("50000"),
            stawka_nalezna=Decimal("0.05"),
            wnioskodawca=Wnioskodawca.PODATNIK,
            wlasne_srodki=False,
            dzien_wniosku=date(2026, 6, 10),
        ),
        cechy=SPOLKA,
        na_dzien=date(2026, 6, 10),
        przepisy=PRZEPISY,
    )
    assert wynik.termin("cit.zrodlo_zwrot_termin").dzien == date(2026, 12, 10)


def test_zwrot_platnik_bez_wlasnych_srodkow_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            WYBOR_ZWROT_ZRODLA,
            DaneZwrotu(
                pobrany=Decimal("10000"),
                podstawa=Decimal("50000"),
                stawka_nalezna=Decimal("0.05"),
                wnioskodawca=Wnioskodawca.PLATNIK,
                wlasne_srodki=False,
                dzien_wniosku=date(2026, 6, 10),
            ),
            cechy=SPOLKA,
            na_dzien=date(2026, 6, 10),
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "cit.zwrot_platnik_bez_ciezaru"


def test_zwrot_bez_poboru_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            WYBOR_ZWROT_ZRODLA,
            DaneZwrotu(
                pobrany=Decimal("0"),
                podstawa=Decimal("50000"),
                stawka_nalezna=Decimal("0.05"),
                wnioskodawca=Wnioskodawca.PODATNIK,
                wlasne_srodki=False,
                dzien_wniosku=date(2026, 6, 10),
            ),
            cechy=SPOLKA,
            na_dzien=date(2026, 6, 10),
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "cit.zwrot_brak_poboru"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "obowiazki.sqlite")
    firma = Firma(
        id="spolka-obowiazki",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=wczytaj_przepisy(),
        zegar=Zegar(datetime(2026, 6, 10, 12, 0, tzinfo=WARSZAWA)),
    )
    # Okres od 1.04.2026 jak w testach podatku u źródła, bo okres od 1.01.2026 się nie otwiera.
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
    kontrahent_id = usluga_kontrahent.dodaj_kontrahenta(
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
    # Certyfikat od 15.05.2025 bez końca, jak w przykładzie z testów podatku u źródła.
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
    return kontrahent_id


def _wyplac(k: Kontekst, kontrahent_id: int, dzien: date, kwota: str) -> None:
    # Odsetki z umową 5 %, a suma sprzed programu wpisana jako 0, bo rok zaczął się przed ewidencją.
    usluga_zrodlo.zapisz_wyplate(
        k,
        WyplacZrodlo(
            kontrahent_id=kontrahent_id,
            tytul=TytulWyplaty.ODSETKI_I_LICENCJE,
            dzien=dzien,
            waluta="PLN",
            kwota=Decimal(kwota),
            preferencja=PodstawaPreferencji.UMOWA,
            stawka_umowna=Decimal("0.05"),
            wyplacono_poza_programem=Decimal("0"),
        ),
    )


def test_przekroczenie_progu_sumuje_narastajaco_i_daje_oswiadczenie(k: Kontekst) -> None:
    kontrahent_id = _kontrahent(k)
    _wyplac(k, kontrahent_id, date(2026, 4, 20), "1200000")
    _wyplac(k, kontrahent_id, date(2026, 6, 10), "900000")
    # 1 200 000 zł i 900 000 zł to 2 100 000 zł. Próg 2 000 000 zł przekracza wypłata 10.06.2026, a termin 31.08.2026.
    zobowiazania = usluga_zrodlo_obowiazki.zobowiazania_zrodlo_obowiazki(k, Okres.rok(2026))
    oswiadczenia = [z for z in zobowiazania if z.klucz == "cit.zrodlo_oswiadczenie"]
    assert len(oswiadczenia) == 1
    assert oswiadczenia[0].termin.dzien == date(2026, 8, 31)
    assert oswiadczenia[0].zalatwiono is None


def test_oswiadczenie_jeden_wiersz_zalatwiono_po_zlozeniu_i_none_po_cofnieciu(k: Kontekst) -> None:
    kontrahent_id = _kontrahent(k)
    _wyplac(k, kontrahent_id, date(2026, 5, 15), "2100000")
    okres = Okres.rok(2026)

    przed = list(usluga_zrodlo_obowiazki.zobowiazania_zrodlo_obowiazki(k, okres))
    assert [z.klucz for z in przed] == ["cit.zrodlo_oswiadczenie"]
    assert przed[0].zalatwiono is None

    zlozenie_id = usluga_zrodlo_obowiazki.zapisz_oswiadczenie_zrodla(
        k,
        ZapiszOswiadczenieZrodla(
            rok=2026,
            zlozono=date(2026, 6, 5),
            identyfikator="OSW-1",
            skladajacy="Anna Kowalska",
            kierownik=True,
        ),
    )
    po_zlozeniu = list(usluga_zrodlo_obowiazki.zobowiazania_zrodlo_obowiazki(k, okres))
    assert len(po_zlozeniu) == 1
    assert po_zlozeniu[0].zalatwiono == date(2026, 6, 5)

    usluga_zrodlo_obowiazki.cofnij_zlozenie_zrodla(
        k, CofnijZlozenieZrodla(zlozenie_id=zlozenie_id, powod="Złożono na zły rok")
    )
    po_cofnieciu = list(usluga_zrodlo_obowiazki.zobowiazania_zrodlo_obowiazki(k, okres))
    assert len(po_cofnieciu) == 1
    assert po_cofnieciu[0].zalatwiono is None


def test_oswiadczenie_skladany_przez_pelnomocnika_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_zrodlo_obowiazki.zapisz_oswiadczenie_zrodla(
            k,
            ZapiszOswiadczenieZrodla(
                rok=2026,
                zlozono=date(2026, 6, 5),
                identyfikator=None,
                skladajacy="Jan Nowak",
                kierownik=False,
            ),
        )
    assert blad.value.kod == "cit.zrodlo_oswiadczenie_pelnomocnik"


def test_wniosek_opinii_zapisuje_zlozenie_i_zwraca_oplate_i_terminy(k: Kontekst) -> None:
    wynik = usluga_zrodlo_obowiazki.wniosek_opinii(k, DaneOpinii(dzien_wniosku=date(2026, 6, 1)))
    assert wynik.oplata == Decimal("2000")
    assert wynik.termin_oplaty == date(2026, 6, 8)
    assert wynik.termin_wydania == date(2026, 12, 1)
    zlozone = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "CIT-OPINIA", "2026")
    assert [z.id for z in zlozone] == [wynik.id]


def test_zwrot_oblicza_przez_usluge_z_danymi_firmy(k: Kontekst) -> None:
    wynik = usluga_zrodlo_obowiazki.zwrot_zrodla_oblicz(
        k,
        DaneZwrotu(
            pobrany=Decimal("10000"),
            podstawa=Decimal("50000"),
            stawka_nalezna=Decimal("0.05"),
            wnioskodawca=Wnioskodawca.PODATNIK,
            wlasne_srodki=False,
            dzien_wniosku=date(2026, 6, 10),
        ),
    )
    assert wynik.kwota("zwrot").wartosc == Decimal("7500")
