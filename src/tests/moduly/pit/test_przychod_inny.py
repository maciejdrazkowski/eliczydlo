"""Przychody z art. 14 ust. 2 PIT: każdy punkt kroku ma test z wartością z opisu albo z ręcznego rachunku."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_przychod import DanePrzychoduInnego, RodzajPrzychoduInnego
from eliczydlo.moduly.pit.reguly_przychod import PRZYCHOD_INNY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

PRZEPISY = wczytaj()
DZIEN = date(2026, 6, 15)
# Dotacja otrzymana w 2026 r. ma termin oświadczenia na 30 kwietnia 2027 r., to piątek, więc nie przesuwa się.
TERMIN_2027 = date(2027, 4, 30)

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _dane(
    rodzaj: RodzajPrzychoduInnego,
    kwota: str = "1000",
    *,
    zwolnione_art_21: bool = False,
    na_srodek_trwaly: bool | None = False,
    z_agencji_z_budzetu: bool | None = False,
    data_oswiadczenia: date | None = None,
    umorzenie_wylaczone: bool | None = False,
    odplatnosc: str | None = None,
    wierzytelnosc_ogolem: str | None = None,
    odpisano_w_kosztach: str | None = None,
) -> DanePrzychoduInnego:
    return DanePrzychoduInnego(
        rodzaj=rodzaj,
        kwota=Decimal(kwota),
        zwolnione_art_21=zwolnione_art_21,
        na_srodek_trwaly=na_srodek_trwaly,
        z_agencji_z_budzetu=z_agencji_z_budzetu,
        data_oswiadczenia=data_oswiadczenia,
        umorzenie_wylaczone=umorzenie_wylaczone,
        odplatnosc=None if odplatnosc is None else Decimal(odplatnosc),
        wierzytelnosc_ogolem=None if wierzytelnosc_ogolem is None else Decimal(wierzytelnosc_ogolem),
        odpisano_w_kosztach=None if odpisano_w_kosztach is None else Decimal(odpisano_w_kosztach),
    )


def _licz(dane: DanePrzychoduInnego, cechy: Cechy = JDG, dzien: date = DZIEN) -> Obliczenie:
    return policz(PRZYCHOD_INNY, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _odmowa(dane: DanePrzychoduInnego) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    return blad.value


# Zestaw A liczy dla JDG i spółki cywilnej, a spółka z o.o. dostaje odmowę z powodem.
def test_zestaw_a_liczy_dla_jdg_i_spolki_cywilnej() -> None:
    assert PRZYCHOD_INNY.dostepnosc(JDG, DZIEN).stan is Stan.LICZY
    assert PRZYCHOD_INNY.dostepnosc(SPOLKA_CYWILNA, DZIEN).stan is Stan.LICZY


def test_zestaw_a_odmawia_spolce_zoo_brakiem_podatnika() -> None:
    dostepnosc = PRZYCHOD_INNY.dostepnosc(SPOLKA_ZOO, DZIEN)
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == "pit.podatnik_nie_osoba"


@pytest.mark.parametrize("cechy", DOPUSZCZALNE)
def test_zestaw_a_odpowiada_na_kazdy_dopuszczalny_zestaw(cechy: Cechy) -> None:
    assert PRZYCHOD_INNY.dostepnosc(cechy, DZIEN).stan in {Stan.LICZY, Stan.NIE_DOTYCZY}


# Zwolnienie z art. 21 wyłącza kwotę przed sprawdzaniem pól rodzaju, więc brak odpowiedzi o dotacji tu nie odmawia.
def test_zwolnienie_art_21_daje_zero_i_nie_jest_przychodem() -> None:
    ob = _licz(_dane(RodzajPrzychoduInnego.DOTACJA, zwolnione_art_21=True, na_srodek_trwaly=None, z_agencji_z_budzetu=None))
    assert ob.kwota("kwota").wartosc == Decimal("1000")
    assert ob.kwota("przychod").wartosc == Decimal("0")
    assert ob.ustalenie("jest_przychodem").wartosc is False


def test_dotacja_bez_odpowiedzi_o_srodku_trwalym_odmawia() -> None:
    blad = _odmowa(_dane(RodzajPrzychoduInnego.DOTACJA, na_srodek_trwaly=None))
    assert blad.kod == "pit.przychod_brak_danych"
    assert blad.pole == "na_srodek_trwaly"
    assert blad.komunikat == "Brakuje danych do ustalenia przychodu."
    assert blad.co_dalej == "Uzupełnij wskazane pole."


def test_dotacja_bez_odpowiedzi_o_agencji_odmawia() -> None:
    blad = _odmowa(_dane(RodzajPrzychoduInnego.DOTACJA, na_srodek_trwaly=False, z_agencji_z_budzetu=None))
    assert blad.kod == "pit.przychod_brak_danych"
    assert blad.pole == "z_agencji_z_budzetu"


@pytest.mark.parametrize(
    ("data_oswiadczenia", "przychod", "w_terminie"),
    [
        (date(2027, 4, 30), "1000", True),
        (date(2027, 5, 1), "0", False),
    ],
    ids=["w_terminie_ostatni_dzien", "po_terminie"],
)
def test_dotacja_na_srodek_trwaly_wymaga_oswiadczenia_w_terminie(
    data_oswiadczenia: date, przychod: str, w_terminie: bool
) -> None:
    ob = _licz(_dane(RodzajPrzychoduInnego.DOTACJA, na_srodek_trwaly=True, data_oswiadczenia=data_oswiadczenia))
    termin = ob.termin("pit.dotacja_oswiadczenie")
    assert termin is not None
    assert termin.dzien == TERMIN_2027
    assert ob.ustalenie("oswiadczenie_w_terminie").wartosc is w_terminie
    assert ob.kwota("przychod").wartosc == Decimal(przychod)
    assert ob.ustalenie("jest_przychodem").wartosc is w_terminie


def test_dotacja_na_srodek_trwaly_bez_oswiadczenia_daje_zero() -> None:
    ob = _licz(_dane(RodzajPrzychoduInnego.DOTACJA, na_srodek_trwaly=True, data_oswiadczenia=None))
    assert ob.kwota("przychod").wartosc == Decimal("0")
    assert ob.ustalenie("jest_przychodem").wartosc is False


def test_dotacja_od_agencji_z_budzetu_liczy_sie_po_oswiadczeniu() -> None:
    w_terminie = _licz(
        _dane(
            RodzajPrzychoduInnego.DOTACJA,
            na_srodek_trwaly=False,
            z_agencji_z_budzetu=True,
            data_oswiadczenia=date(2027, 4, 29),
        )
    )
    assert w_terminie.kwota("przychod").wartosc == Decimal("1000")
    bez_oswiadczenia = _licz(
        _dane(RodzajPrzychoduInnego.DOTACJA, na_srodek_trwaly=False, z_agencji_z_budzetu=True, data_oswiadczenia=None)
    )
    assert bez_oswiadczenia.kwota("przychod").wartosc == Decimal("0")


def test_dotacja_spoza_wylaczen_jest_cala_kwota() -> None:
    ob = _licz(_dane(RodzajPrzychoduInnego.DOTACJA, na_srodek_trwaly=False, z_agencji_z_budzetu=False))
    assert ob.kwota("przychod").wartosc == Decimal("1000")
    assert ob.ustalenie("jest_przychodem").wartosc is True


def test_umorzenie_bez_odpowiedzi_odmawia() -> None:
    blad = _odmowa(_dane(RodzajPrzychoduInnego.ZOBOWIAZANIE_UMORZONE, umorzenie_wylaczone=None))
    assert blad.kod == "pit.przychod_brak_danych"
    assert blad.pole == "umorzenie_wylaczone"


@pytest.mark.parametrize(("wylaczone", "przychod"), [(True, "0"), (False, "1000")], ids=["wylaczone", "nie_wylaczone"])
def test_umorzenie_wylaczone_daje_zero(wylaczone: bool, przychod: str) -> None:
    ob = _licz(_dane(RodzajPrzychoduInnego.ZOBOWIAZANIE_UMORZONE, umorzenie_wylaczone=wylaczone))
    assert ob.kwota("przychod").wartosc == Decimal(przychod)


def test_wierzytelnosc_bez_calosci_odmawia() -> None:
    blad = _odmowa(_dane(RodzajPrzychoduInnego.WIERZYTELNOSC_ZWROCONA, "250", odpisano_w_kosztach="600"))
    assert blad.kod == "pit.przychod_brak_danych"
    assert blad.pole == "wierzytelnosc_ogolem"


def test_wierzytelnosc_zwrot_wiekszy_niz_calosc_odmawia() -> None:
    blad = _odmowa(
        _dane(RodzajPrzychoduInnego.WIERZYTELNOSC_ZWROCONA, "1100", wierzytelnosc_ogolem="1000", odpisano_w_kosztach="600")
    )
    assert blad.kod == "pit.wierzytelnosc_kwoty"
    assert blad.pole == "kwota"
    assert blad.komunikat == "Zwrot i odpis nie mogą być większe niż cała wierzytelność."
    assert blad.co_dalej == "Popraw kwoty."


def test_wierzytelnosc_odpis_wiekszy_niz_calosc_odmawia() -> None:
    blad = _odmowa(
        _dane(RodzajPrzychoduInnego.WIERZYTELNOSC_ZWROCONA, "100", wierzytelnosc_ogolem="1000", odpisano_w_kosztach="1100")
    )
    assert blad.kod == "pit.wierzytelnosc_kwoty"
    assert blad.pole == "kwota"


def test_wierzytelnosc_zero_calosci_z_niezerowym_zwrotem_odmawia() -> None:
    blad = _odmowa(
        _dane(RodzajPrzychoduInnego.WIERZYTELNOSC_ZWROCONA, "1", wierzytelnosc_ogolem="0", odpisano_w_kosztach="0")
    )
    assert blad.kod == "pit.wierzytelnosc_kwoty"


def test_wierzytelnosc_zero_calosci_bez_zwrotu_daje_zero() -> None:
    ob = _licz(_dane(RodzajPrzychoduInnego.WIERZYTELNOSC_ZWROCONA, "0", wierzytelnosc_ogolem="0", odpisano_w_kosztach="0"))
    assert ob.kwota("przychod").wartosc == Decimal("0")


# Przychód to odpis w kosztach razy udział zwróconej części w całej wierzytelności, zaokrąglony do grosza od połowy.
@pytest.mark.parametrize(
    ("zwrot", "calosc", "odpisano", "przychod"),
    [
        ("250", "1000", "600", "150.00"),
        ("1000", "1000", "600", "600.00"),
        ("100", "300", "100", "33.33"),
        ("1", "2", "0.03", "0.02"),
    ],
    ids=["czesc", "pelny_zwrot", "ulamek_w_dol", "od_polowy_w_gore"],
)
def test_wierzytelnosc_przychod_proporcjonalny_do_zwrotu(zwrot: str, calosc: str, odpisano: str, przychod: str) -> None:
    ob = _licz(
        _dane(
            RodzajPrzychoduInnego.WIERZYTELNOSC_ZWROCONA,
            zwrot,
            wierzytelnosc_ogolem=calosc,
            odpisano_w_kosztach=odpisano,
        )
    )
    assert ob.kwota("przychod").wartosc == Decimal(przychod)


def test_swiadczenie_nieodplatne_bez_odplatnosci_odmawia() -> None:
    blad = _odmowa(_dane(RodzajPrzychoduInnego.SWIADCZENIE_NIEODPLATNE, odplatnosc=None))
    assert blad.kod == "pit.przychod_brak_danych"
    assert blad.pole == "odplatnosc"


@pytest.mark.parametrize(
    ("odplatnosc", "przychod"),
    [("0", "1000"), ("400", "600"), ("1000", "0"), ("1500", "0")],
    ids=["bez_oplaty", "czesciowo_platne", "rownowartosc", "zaplata_wieksza"],
)
def test_swiadczenie_nieodplatne_przychodem_jest_nadwyzka_ponad_zaplate(odplatnosc: str, przychod: str) -> None:
    ob = _licz(_dane(RodzajPrzychoduInnego.SWIADCZENIE_NIEODPLATNE, odplatnosc=odplatnosc))
    assert ob.kwota("przychod").wartosc == Decimal(przychod)


def test_kwota_ujemna_odmawia_wskazaniem_pola() -> None:
    blad = _odmowa(_dane(RodzajPrzychoduInnego.KARA_UMOWNA, "-1"))
    assert blad.kod == "pit.kwota_ujemna"
    assert blad.pole == "kwota"
    assert blad.komunikat == "Kwota nie może być ujemna."
    assert blad.co_dalej == "Wpisz kwotę bez minusa."


def test_zaplata_ujemna_odmawia_wskazaniem_pola() -> None:
    blad = _odmowa(_dane(RodzajPrzychoduInnego.SWIADCZENIE_NIEODPLATNE, "1000", odplatnosc="-5"))
    assert blad.kod == "pit.kwota_ujemna"
    assert blad.pole == "odplatnosc"


@pytest.mark.parametrize(
    "rodzaj",
    [
        RodzajPrzychoduInnego.KARA_UMOWNA,
        RodzajPrzychoduInnego.ODSETKI_RACHUNKU,
        RodzajPrzychoduInnego.ZOBOWIAZANIE_PRZEDAWNIONE,
        RodzajPrzychoduInnego.WYNAGRODZENIE_PPE,
        RodzajPrzychoduInnego.WYNAGRODZENIE_PLATNIKA,
    ],
)
def test_pozostale_rodzaje_sa_cala_kwota(rodzaj: RodzajPrzychoduInnego) -> None:
    ob = _licz(_dane(rodzaj, "1000"))
    assert ob.kwota("przychod").wartosc == Decimal("1000")
    assert ob.ustalenie("jest_przychodem").wartosc is True
