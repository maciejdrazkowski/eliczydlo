"""Gałęzie odmów PCC i opisy ustaleń: przypadki, których wcześniej żaden test nie sprawdzał.

Kwoty są z istniejących przykładów: pożyczka 1000,01 zł daje 5 zł i termin 24.11, a 50 000 zł dla I grupy daje 69 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pcc.dane import DanePcc, DeklaracjaRodziny, FormaUmowy, Pozyczkodawca, Rodzaj, RodzajZmiany
from eliczydlo.moduly.pcc.reguly import wybor_dla
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
DZIEN = date(2026, 11, 10)
DZIEN_UMOWY = date(2027, 3, 10)
POWOLANIE = date(2027, 9, 15)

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


def _licz(dane: DanePcc, cechy: Cechy, dzien: date = DZIEN) -> Obliczenie:
    return policz(wybor_dla(dane.rodzaj), dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _odmowa(dane: DanePcc, cechy: Cechy, dzien: date = DZIEN) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        _licz(dane, cechy, dzien)
    return blad.value


def test_akt_nie_ma_opisu_umowy_u_notariusza() -> None:
    ob = _licz(
        DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("1000.01"), Pozyczkodawca.INNY, akt_notarialny=False),
        JDG,
    )
    akt = ob.ustalenie("akt")
    assert akt.wartosc is False
    assert akt.opis == "Umowa nie ma formy aktu notarialnego, więc notariusz nie pobiera podatku, art. 10 ust. 2."
    assert ob.kwota("podatek").wartosc == Decimal("5")
    assert ob.termin("pcc.termin_zaplaty").dzien == date(2026, 11, 24)


def test_akt_tak_ma_opis_umowy_u_notariusza() -> None:
    ob = _licz(
        DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("1000.01"), Pozyczkodawca.INNY, akt_notarialny=True),
        JDG,
    )
    akt = ob.ustalenie("akt")
    assert akt.wartosc is True
    assert akt.opis == "Umowa zawarta u notariusza, art. 10 ust. 2."


@pytest.mark.parametrize(
    ("pozyczkodawca", "oprocentowana"),
    [(Pozyczkodawca.INNY, None), (Pozyczkodawca.PODATNIK_VAT, False)],
    ids=["inny", "podatnik_vat_bez_odsetek"],
)
def test_pozyczka_zaciagnieta_z_aktem_placi_notariusz_bez_terminu(
    pozyczkodawca: Pozyczkodawca, oprocentowana: bool | None
) -> None:
    ob = _licz(
        DanePcc(
            Rodzaj.POZYCZKA_ZACIAGNIETA,
            Decimal("1000.01"),
            pozyczkodawca,
            oprocentowana=oprocentowana,
            akt_notarialny=True,
        ),
        JDG,
    )
    assert ob.kwota("podatek").wartosc == Decimal("5")
    assert ob.ustalenie("platnik").wartosc == "notariusz"
    assert ob.termin("pcc.termin_zaplaty") is None


def test_krag_nie_ma_opisu_osoby_z_kregu() -> None:
    ob = _licz(
        DanePcc(
            Rodzaj.POZYCZKA_ZACIAGNIETA,
            Decimal("50000.00"),
            Pozyczkodawca.I_GRUPA,
            wczesniej_od_tej_osoby=Decimal("0"),
            akt_notarialny=False,
            osoba_z_art_4a=False,
        ),
        JDG,
    )
    krag = ob.ustalenie("krag")
    assert krag.wartosc is False
    assert krag.opis == "Osoba nie jest z kręgu, o którym mowa w art. 4a ust. 1 SD."


def test_krag_tak_ma_opis_osoby_z_kregu() -> None:
    ob = _licz(
        DanePcc(
            Rodzaj.POZYCZKA_ZACIAGNIETA,
            Decimal("50000.00"),
            Pozyczkodawca.I_GRUPA,
            wczesniej_od_tej_osoby=Decimal("0"),
            akt_notarialny=False,
            osoba_z_art_4a=True,
            pieniadze_na_rachunek=True,
            deklaracja=DeklaracjaRodziny.ZLOZONA_W_TERMINIE,
        ),
        JDG,
    )
    krag = ob.ustalenie("krag")
    assert krag.wartosc is True
    assert krag.opis == "Osoba z kręgu, o którym mowa w art. 4a ust. 1 SD."


@pytest.mark.parametrize(
    "rodzaj_zmiany",
    [RodzajZmiany.WKLAD, RodzajZmiany.UZYWANIE_NIEODPLATNE],
    ids=["wklad", "uzywanie"],
)
def test_zmiana_spolki_zoo_nie_obejmuje_wkladu_ani_uzywania(rodzaj_zmiany: RodzajZmiany) -> None:
    dane = DanePcc(
        Rodzaj.ZMIANA_UMOWY_SPOLKI,
        Decimal("10000.00"),
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=rodzaj_zmiany,
    )
    blad = _odmowa(dane, SPOLKA_ZOO)
    assert (blad.kod, blad.pole) == ("pcc.zmiana_nie_dotyczy_formy", "rodzaj_zmiany")


def test_zmiana_spolki_cywilnej_bez_formy_pyta_o_forme() -> None:
    dane = DanePcc(Rodzaj.ZMIANA_UMOWY_SPOLKI, Decimal("10000.00"), rodzaj_zmiany=RodzajZmiany.WKLAD)
    blad = _odmowa(dane, SPOLKA_CYWILNA)
    assert (blad.kod, blad.pole) == ("pcc.brak_formy_umowy", "forma_umowy")


def test_zmiana_spolki_cywilnej_s24_nie_dotyczy_spolki_cywilnej() -> None:
    dane = DanePcc(
        Rodzaj.ZMIANA_UMOWY_SPOLKI,
        Decimal("10000.00"),
        forma_umowy=FormaUmowy.S24,
        rodzaj_zmiany=RodzajZmiany.WKLAD,
    )
    blad = _odmowa(dane, SPOLKA_CYWILNA)
    assert (blad.kod, blad.pole) == ("pcc.s24_nie_dotyczy_spolki_cywilnej", "forma_umowy")


def test_ujawniona_od_wspolnika_w_jdg_odmawia_bez_wspolnikow() -> None:
    dane = DanePcc(Rodzaj.POZYCZKA_UJAWNIONA, Decimal("10000.00"), Pozyczkodawca.WSPOLNIK, dzien_umowy=DZIEN_UMOWY)
    blad = _odmowa(dane, JDG, POWOLANIE)
    assert (blad.kod, blad.pole) == ("pcc.jdg_bez_wspolnikow", "pozyczkodawca")


@pytest.mark.parametrize(
    ("pozyczkodawca", "kod"),
    [
        (Pozyczkodawca.WSPOLNIK, "pcc.ujawniona_od_wspolnika"),
        (Pozyczkodawca.I_GRUPA, "pcc.pozyczka_i_grupa"),
    ],
    ids=["wspolnik", "i_grupa"],
)
def test_ujawniona_w_spolce_cywilnej_odmawia_wlasnym_kodem(pozyczkodawca: Pozyczkodawca, kod: str) -> None:
    dane = DanePcc(Rodzaj.POZYCZKA_UJAWNIONA, Decimal("10000.00"), pozyczkodawca, dzien_umowy=DZIEN_UMOWY)
    blad = _odmowa(dane, SPOLKA_CYWILNA, POWOLANIE)
    assert (blad.kod, blad.pole) == (kod, "pozyczkodawca")


def test_ujawniona_od_wspolnika_w_spolce_zoo_nie_ma_podatku() -> None:
    dane = DanePcc(Rodzaj.POZYCZKA_UJAWNIONA, Decimal("10000.00"), Pozyczkodawca.WSPOLNIK, dzien_umowy=DZIEN_UMOWY)
    ob = _licz(dane, SPOLKA_ZOO, POWOLANIE)
    assert ob.kwota("podatek").wartosc == Decimal("0")
