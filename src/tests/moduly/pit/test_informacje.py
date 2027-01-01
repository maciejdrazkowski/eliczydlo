"""Informacje PIT-11, PIT-11A i PIT-40A: reguła dochodu źródła, odmowy, zapis i odczyt oraz zestawienie roku.

Wartości oczekiwane są policzone ręcznie z opisu kroku, a nie tą samą funkcją, którą test sprawdza.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga
from eliczydlo.moduly.pit.dane_informacje import (
    DaneDochoduZInformacji,
    DodajInformacje,
    KwotyInformacji,
    RodzajInformacji,
    WycofajInformacje,
    ZrodloInformacji,
)
from eliczydlo.moduly.pit.reguly_informacje import DOCHOD_Z_INFORMACJI
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Fikcyjny NIP z poprawną cyfrą kontrolną, i ten sam z popsutą cyfrą.
NIP = "1234563218"
NIP_ZLY = "1234563219"
DZIEN = date(2026, 12, 31)
JDG_KPIR_SKALA = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)

_BAZA = DodajInformacje(
    rok=2026,
    rodzaj=RodzajInformacji.PIT_11,
    platnik_nazwa="Płatnik testowy",
    platnik_nip=NIP,
    zrodlo=ZrodloInformacji.STOSUNEK_PRACY,
    przychod=Decimal("10000"),
    koszty=Decimal("0"),
    zaliczka=Decimal("0"),
    skladki_spoleczne=Decimal("0"),
    zwolnione=None,
    uwagi=None,
)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "informacje.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def _regula(k: Kontekst, pozycje: tuple[tuple[str, str], ...]) -> Obliczenie:
    dane = DaneDochoduZInformacji(
        ZrodloInformacji.STOSUNEK_PRACY,
        tuple(KwotyInformacji(Decimal(p), Decimal(s)) for p, s in pozycje),
    )
    return policz(DOCHOD_Z_INFORMACJI, dane, cechy=JDG_KPIR_SKALA, na_dzien=DZIEN, przepisy=k.przepisy)


def _wartosc(obliczenie: Obliczenie, klucz: str) -> Decimal:
    return obliczenie.kwota(klucz).wartosc


# Reguła dochodu: przychód minus koszty jednego źródła, nadwyżka albo zero, strata odwrotnie.


def test_dochod_to_przychod_minus_koszty(k: Kontekst) -> None:
    wynik = _regula(k, (("3000", "1000"),))
    assert _wartosc(wynik, "dochod") == Decimal("2000")
    assert _wartosc(wynik, "strata") == Decimal("0")


def test_strata_gdy_koszty_wieksze_a_dochod_zero(k: Kontekst) -> None:
    wynik = _regula(k, (("500", "800"),))
    assert _wartosc(wynik, "dochod") == Decimal("0")
    assert _wartosc(wynik, "strata") == Decimal("300")
    assert wynik.ustalenie("jest_dochod").wartosc is False


def test_pozycje_jednego_zrodla_sie_sumuja_i_maja_klucze_od_jeden(k: Kontekst) -> None:
    wynik = _regula(k, (("1000", "200"), ("500", "900")))
    assert _wartosc(wynik, "przychod.1") == Decimal("1000")
    assert _wartosc(wynik, "koszty.2") == Decimal("900")
    assert _wartosc(wynik, "przychod_zrodla") == Decimal("1500")
    assert _wartosc(wynik, "koszty_zrodla") == Decimal("1100")
    assert _wartosc(wynik, "dochod") == Decimal("400")
    assert _wartosc(wynik, "strata") == Decimal("0")


def test_pusta_lista_pozycji_daje_zero_i_dochod_nie_mniejszy(k: Kontekst) -> None:
    wynik = _regula(k, ())
    assert _wartosc(wynik, "dochod") == Decimal("0")
    assert _wartosc(wynik, "strata") == Decimal("0")
    assert wynik.ustalenie("jest_dochod").wartosc is True


def test_regula_dotyczy_jdg_i_spolki_cywilnej_a_nie_spolki_zoo() -> None:
    cechy_spolki_cywilnej = Cechy(
        forma=Forma.SPOLKA_CYWILNA,
        ksiega=Ksiega.KPIR,
        opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
        vat=StatusVat.ZWOLNIONY,
    )
    assert DOCHOD_Z_INFORMACJI.dostepnosc(JDG_KPIR_SKALA, DZIEN).stan is Stan.LICZY
    assert DOCHOD_Z_INFORMACJI.dostepnosc(cechy_spolki_cywilnej, DZIEN).stan is Stan.LICZY
    brak = DOCHOD_Z_INFORMACJI.dostepnosc(SPOLKA_ZOO, DZIEN)
    assert brak.stan is Stan.NIE_DOTYCZY
    assert brak.odmowa is not None and brak.odmowa.kod == "pit.podatnik_nie_osoba"


def test_regula_od_dnia_9_stycznia_2025() -> None:
    with pytest.raises(Odmowa) as przed:
        DOCHOD_Z_INFORMACJI.dostepnosc(JDG_KPIR_SKALA, date(2025, 1, 8))
    assert przed.value.kod == "przepisy.brak_reguly"
    assert DOCHOD_Z_INFORMACJI.dostepnosc(JDG_KPIR_SKALA, date(2025, 1, 9)).stan is Stan.LICZY


# Odmowy zapisu: każdy kod z tabeli kroku ma własny przykład.


@pytest.mark.parametrize(
    ("zmiana", "kod", "pole"),
    [
        (lambda b: replace(b, platnik_nip=NIP_ZLY), "pit.informacja_nip", "platnik_nip"),
        (lambda b: replace(b, rok=1999), "pit.informacja_rok", "rok"),
        (lambda b: replace(b, rok=2027), "pit.informacja_rok", "rok"),
        (lambda b: replace(b, rodzaj=RodzajInformacji.PIT_11A), "pit.informacja_zrodlo", "zrodlo"),
        (
            lambda b: replace(
                b, rodzaj=RodzajInformacji.PIT_40A, zrodlo=ZrodloInformacji.DZIALALNOSC_OSOBISTA
            ),
            "pit.informacja_zrodlo",
            "zrodlo",
        ),
        (lambda b: replace(b, koszty=Decimal("-1")), "pit.kwota_ujemna", "koszty"),
        (lambda b: replace(b, zwolnione=Decimal("10000.01")), "pit.informacja_zwolnione", "zwolnione"),
    ],
)
def test_odmowa_zapisu_ma_kod_i_pole(
    k: Kontekst, zmiana: Callable[[DodajInformacje], DodajInformacje], kod: str, pole: str
) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_informacje(k, zmiana(_BAZA))
    assert (blad.value.kod, blad.value.pole) == (kod, pole)


def test_pit_11a_z_emerytura_jest_dopuszczony(k: Kontekst) -> None:
    wynik = usluga.dodaj_informacje(
        k, replace(_BAZA, rodzaj=RodzajInformacji.PIT_11A, zrodlo=ZrodloInformacji.EMERYTURA_RENTA)
    )
    assert wynik.id > 0


def test_wycofanie_nieistniejacej_informacji_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.wycofaj_informacje(k, WycofajInformacje(999))
    assert blad.value.kod == "pit.informacja_nie_ma"


# Zapis i odczyt: te same wartości, brak odpowiedzi zostaje brakiem, wycofany wpis znika z listy.


def test_zapis_i_odczyt_oddaje_te_same_wartosci(k: Kontekst) -> None:
    usluga.dodaj_informacje(
        k,
        replace(
            _BAZA,
            przychod=Decimal("3500.50"),
            koszty=Decimal("120.25"),
            zaliczka=Decimal("400.00"),
            skladki_spoleczne=Decimal("1000.10"),
            zwolnione=Decimal("200.00"),
            uwagi="Uwaga testowa",
        ),
    )
    (wiersz,) = usluga.informacje_roku(k, 2026)
    assert (wiersz.przychod, wiersz.koszty) == (Decimal("3500.50"), Decimal("120.25"))
    assert wiersz.dochod == Decimal("3380.25")
    assert (wiersz.zaliczka, wiersz.skladki_spoleczne) == (Decimal("400.00"), Decimal("1000.10"))
    assert wiersz.zwolnione == Decimal("200.00")
    assert wiersz.uwagi == "Uwaga testowa"
    assert wiersz.rodzaj is RodzajInformacji.PIT_11
    assert wiersz.zrodlo is ZrodloInformacji.STOSUNEK_PRACY


def test_brak_odpowiedzi_o_zwolnione_zostaje_none(k: Kontekst) -> None:
    usluga.dodaj_informacje(k, replace(_BAZA, zwolnione=None))
    (wiersz,) = usluga.informacje_roku(k, 2026)
    assert wiersz.zwolnione is None


def test_dochod_moze_byc_ujemny(k: Kontekst) -> None:
    usluga.dodaj_informacje(k, replace(_BAZA, przychod=Decimal("100"), koszty=Decimal("350")))
    (wiersz,) = usluga.informacje_roku(k, 2026)
    assert wiersz.dochod == Decimal("-250")


def test_wycofany_wpis_znika_z_listy_a_ponowne_wycofanie_to_odmowa(k: Kontekst) -> None:
    wynik = usluga.dodaj_informacje(k, _BAZA)
    usluga.wycofaj_informacje(k, WycofajInformacje(wynik.id))
    assert usluga.informacje_roku(k, 2026) == ()
    with pytest.raises(Odmowa) as blad:
        usluga.wycofaj_informacje(k, WycofajInformacje(wynik.id))
    assert blad.value.kod == "pit.informacja_nie_ma"


def test_lista_jest_osobna_dla_kazdego_roku(k: Kontekst) -> None:
    usluga.dodaj_informacje(k, _BAZA)
    assert usluga.informacje_roku(k, 2025) == ()
    assert len(usluga.informacje_roku(k, 2026)) == 1


# Zestawienie roku: każde źródło osobno, sumy osobno, zwolnione bez sumy przy braku odpowiedzi.


def test_zestawienie_sumuje_dochody_i_straty_osobno(k: Kontekst) -> None:
    usluga.dodaj_informacje(k, replace(_BAZA, przychod=Decimal("3000"), koszty=Decimal("1000")))
    usluga.dodaj_informacje(
        k,
        replace(
            _BAZA,
            zrodlo=ZrodloInformacji.EMERYTURA_RENTA,
            przychod=Decimal("500"),
            koszty=Decimal("800"),
        ),
    )
    zestawienie = usluga.zestawienie_informacji(k, 2026)
    assert [w.id for w in zestawienie.wiersze] == [1, 2, 3, 4]
    przez_zrodlo = {w.zrodlo: w for w in zestawienie.wiersze}
    assert (przez_zrodlo[ZrodloInformacji.STOSUNEK_PRACY].dochod, przez_zrodlo[ZrodloInformacji.STOSUNEK_PRACY].strata) == (
        Decimal("2000"),
        Decimal("0"),
    )
    assert (przez_zrodlo[ZrodloInformacji.EMERYTURA_RENTA].dochod, przez_zrodlo[ZrodloInformacji.EMERYTURA_RENTA].strata) == (
        Decimal("0"),
        Decimal("300"),
    )
    assert zestawienie.razem_dochody == Decimal("2000")
    assert zestawienie.razem_straty == Decimal("300")


def test_zestawienie_zwolnione_bez_sumy_gdy_jedna_informacja_bez_odpowiedzi(k: Kontekst) -> None:
    usluga.dodaj_informacje(k, replace(_BAZA, zwolnione=Decimal("100")))
    usluga.dodaj_informacje(k, replace(_BAZA, zwolnione=None))
    zestawienie = usluga.zestawienie_informacji(k, 2026)
    (wiersz,) = (w for w in zestawienie.wiersze if w.zrodlo is ZrodloInformacji.STOSUNEK_PRACY)
    assert wiersz.zwolnione is None
    assert wiersz.dochod == Decimal("20000")
    assert len(zestawienie.uwagi) == 1


def test_zestawienie_zwolnione_to_suma_gdy_wszystkie_odpowiedziane(k: Kontekst) -> None:
    usluga.dodaj_informacje(k, replace(_BAZA, zwolnione=Decimal("100")))
    usluga.dodaj_informacje(k, replace(_BAZA, zwolnione=Decimal("50")))
    zestawienie = usluga.zestawienie_informacji(k, 2026)
    (wiersz,) = (w for w in zestawienie.wiersze if w.zrodlo is ZrodloInformacji.STOSUNEK_PRACY)
    assert wiersz.zwolnione == Decimal("150")
    assert zestawienie.uwagi == ()


def test_zestawienie_roku_bez_reguly_to_odmowa_przepisu(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zestawienie_informacji(k, 2024)
    assert blad.value.kod == "przepisy.brak_reguly"
