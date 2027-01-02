"""Uchwały wspólników: reguła `uchwala`, usługa z bazą i cofnięcie z blokadą użycia.

Wartości oczekiwane są przepisane z opisu kroku N10-3-3 i z tekstu KSH (DU/2000/1037 t.j. 2024 poz. 18), a nie liczone
funkcjami testowanymi. Zegar testowy to 1.07.2026 w Warszawie, uchwały są z 25.06.2026, umowa z 1.03.2026.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_uchwaly
from eliczydlo.moduly.rdzen.dane_uchwaly import (
    CofnijUchwale,
    DaneUchwaly,
    FormaProtokolu,
    PokazUchwaly,
    RodzajUchwaly,
    TrybUchwaly,
    ZapiszUchwale,
)
from eliczydlo.moduly.rdzen.dane_zawiazanie import ZapiszUmoweSpolki
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy
from eliczydlo.moduly.rdzen.reguly_uchwaly import W_UCHWALA
from eliczydlo.moduly.rdzen.usluga_zawiazanie import zapisz_umowe_spolki
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.klasy import TABELE, Klasa, OpisTabeli
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

_DZIEN = date(2026, 6, 25)
_UMOWA = date(2026, 3, 1)
_CECHY_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)
_CECHY_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.ZWOLNIONY,
)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "uchwaly.sqlite")
    firma = Firma(
        id="firma-uchwaly",
        nazwa="Przykładowa spółka",
        okresy=(OkresCech(okno=Okno(od=date(2023, 1, 1), do=None), cechy=_CECHY_ZOO),),
    )
    zegar = Zegar(staly=datetime(2026, 7, 1, 12, 0, tzinfo=WARSZAWA))
    yield replace(kontekst_testowy(conn), przepisy=wczytaj(), firma=firma, zegar=zegar)
    conn.close()


def _uchwala(
    rodzaj: RodzajUchwaly = RodzajUchwaly.INNA,
    tryb: TrybUchwaly = TrybUchwaly.ZGROMADZENIE,
    forma: FormaProtokolu = FormaProtokolu.ZWYKLA,
    *,
    za: int | None = None,
    przeciw: int | None = None,
    wstrzymane: int | None = None,
    dzien: date = _DZIEN,
    bilans: date | None = None,
    kwota: Decimal | None = None,
    glosy_wylaczone: int = 0,
    wszyscy_zgodzili: bool | None = None,
    wszyscy_glosowali: bool | None = None,
    zmienia_umowe: bool | None = None,
    zwieksza_swiadczenia: bool = False,
    zgoda_dotyczonych: bool | None = None,
    strata_art_233: bool = False,
    umowa_licznik: int | None = None,
    umowa_mianownik: int | None = None,
) -> ZapiszUchwale:
    return ZapiszUchwale(
        dzien=dzien,
        rodzaj=rodzaj,
        tryb=tryb,
        forma=forma,
        tresc="Uchwała testowa.",
        bilans=bilans,
        kwota=kwota,
        glosy_za=za,
        glosy_przeciw=przeciw,
        glosy_wstrzymane=wstrzymane,
        glosy_wylaczone=glosy_wylaczone,
        wszyscy_zgodzili=wszyscy_zgodzili,
        wszyscy_glosowali=wszyscy_glosowali,
        zmienia_umowe=zmienia_umowe,
        zwieksza_swiadczenia=zwieksza_swiadczenia,
        zgoda_dotyczonych=zgoda_dotyczonych,
        strata_art_233=strata_art_233,
        umowa_licznik=umowa_licznik,
        umowa_mianownik=umowa_mianownik,
    )


def _podjeta(
    u: ZapiszUchwale,
    *,
    umowa_z_wzorca: bool = False,
    rok_zawieszony: bool | None = None,
    ksiegi_zamkniete: bool | None = None,
    cechy: Cechy = _CECHY_ZOO,
    dzien: date = _DZIEN,
) -> bool:
    dane = DaneUchwaly(
        uchwala=u,
        umowa_z_wzorca=umowa_z_wzorca,
        rok_zawieszony=rok_zawieszony,
        ksiegi_zamkniete=ksiegi_zamkniete,
    )
    wynik = policz(W_UCHWALA, dane, cechy=cechy, na_dzien=dzien, przepisy=wczytaj())
    podjeta = wynik.ustalenie("podjeta").wartosc
    assert isinstance(podjeta, bool)
    return podjeta


def _ksiega(u: ZapiszUchwale, *, umowa_z_wzorca: bool = False) -> str:
    dane = DaneUchwaly(uchwala=u, umowa_z_wzorca=umowa_z_wzorca, rok_zawieszony=None, ksiegi_zamkniete=None)
    wynik = policz(W_UCHWALA, dane, cechy=_CECHY_ZOO, na_dzien=_DZIEN, przepisy=wczytaj())
    tekst = wynik.ustalenie("ksiega_protokolow").wartosc
    assert isinstance(tekst, str)
    return tekst


def _umowa(k: Kontekst, forma: FormaUmowy) -> None:
    oplaty = Decimal("19.00") if forma is FormaUmowy.S24 else None
    zapisz_umowe_spolki(k, ZapiszUmoweSpolki(_UMOWA, forma, Decimal("5000.00"), Decimal("50.00"), oplaty))


# Reguła na danych wpisanych wprost. Kwoty są z opisu, np. 51/49 to 51 za i 49 przeciw.


@pytest.mark.parametrize(
    ("u", "oczekiwana"),
    [
        # 3-01: 50 × 2 = 100 nie jest większe od 50 × 1 = 50 × 2, więc niepodjęta.
        (_uchwala(za=50, przeciw=50, wstrzymane=0), False),
        # 3-02: 51 × 2 = 102 > 101, podjęta.
        (_uchwala(za=51, przeciw=50, wstrzymane=0), True),
        # 3-03: 100 wobec 100 i 100 wobec 101, obie niepodjęte.
        (_uchwala(za=50, przeciw=40, wstrzymane=10), False),
        (_uchwala(za=50, przeciw=51, wstrzymane=0), False),
    ],
)
def test_bezwzgledna_wiekszosc_jak_w_przykladach(u: ZapiszUchwale, oczekiwana: bool) -> None:
    assert _podjeta(u) is oczekiwana


@pytest.mark.parametrize(
    ("za", "oczekiwana"),
    [
        # 3-04: 199 × 3 = 597 < 299 × 2 = 598, niepodjęta.
        (199, False),
        # 3-05: 200 × 3 = 600 = 600, podjęta.
        (200, True),
        # 3-06: 201 × 3 = 603 > 602, podjęta.
        (201, True),
    ],
)
def test_zmiana_umowy_dwie_trzecie_na_granicy(za: int, oczekiwana: bool) -> None:
    u = _uchwala(rodzaj=RodzajUchwaly.ZMIANA_UMOWY, za=za, przeciw=100, wstrzymane=0)
    assert _podjeta(u) is oczekiwana


@pytest.mark.parametrize(
    ("za", "przeciw", "oczekiwana"),
    [
        # 3-07: 74 × 4 = 296 < 99 × 3 = 297 nie; 75 × 4 = 300 = 300 tak; 76 × 4 = 304 > 303 tak.
        (74, 25, False),
        (75, 25, True),
        (76, 25, True),
    ],
)
def test_istotna_zmiana_przedmiotu_trzy_czwarte(za: int, przeciw: int, oczekiwana: bool) -> None:
    u = _uchwala(rodzaj=RodzajUchwaly.ISTOTNA_ZMIANA_PRZEDMIOTU, za=za, przeciw=przeciw, wstrzymane=0)
    assert _podjeta(u) is oczekiwana


def test_rozwiazanie_bez_straty_ma_dwie_trzecie() -> None:
    # 3-08: 51 × 3 = 153 < 49 + 51 = 100 × 2 = 200, niepodjęta.
    u = _uchwala(rodzaj=RodzajUchwaly.ROZWIAZANIE_SPOLKI, za=51, przeciw=49, wstrzymane=0)
    assert _podjeta(u) is False


def test_rozwiazanie_ze_strata_z_art_233_ma_bezwzgledna() -> None:
    # 3-09: 51 × 2 = 102 > 100 × 1, podjęta (art. 246 § 2 KSH).
    u = _uchwala(rodzaj=RodzajUchwaly.ROZWIAZANIE_SPOLKI, za=51, przeciw=49, wstrzymane=0, strata_art_233=True)
    assert _podjeta(u) is True


@pytest.mark.parametrize(
    ("za", "przeciw", "oczekiwana"),
    [
        # 3-10: umowa 3 na 4 zastępuje bezwzględną; 74 × 4 = 296 < 99 × 3 = 297 nie, 75 tak, 76 tak.
        (74, 25, False),
        (75, 25, True),
        (76, 25, True),
    ],
)
def test_umowa_3_na_4_zastepuje_bezwzgledna(za: int, przeciw: int, oczekiwana: bool) -> None:
    u = _uchwala(za=za, przeciw=przeciw, wstrzymane=0, umowa_licznik=3, umowa_mianownik=4)
    assert _podjeta(u) is oczekiwana


def test_umowa_1_na_2_nie_laguzi_dwoch_trzecich() -> None:
    # 3-11: 60 × 3 = 180 < 100 × 2 = 200, niepodjęta; umowa 1 na 2 nie łagodzi dwóch trzecich.
    u = _uchwala(
        rodzaj=RodzajUchwaly.ZMIANA_UMOWY, za=60, przeciw=40, wstrzymane=0, umowa_licznik=1, umowa_mianownik=2
    )
    assert _podjeta(u) is False


@pytest.mark.parametrize(("zgoda", "oczekiwana"), [(False, False), (True, True)])
def test_zwiekszenie_swiadczen_wymaga_zgody(zgoda: bool, oczekiwana: bool) -> None:
    # 3-12: bez zgody niepodjęta, ze zgodą podjęta przy 100 za i 0 przeciw (art. 246 § 3 KSH).
    u = _uchwala(za=100, przeciw=0, wstrzymane=0, zwieksza_swiadczenia=True, zgoda_dotyczonych=zgoda)
    assert _podjeta(u) is oczekiwana


@pytest.mark.parametrize(("na_tresc", "oczekiwana"), [(True, True), (False, False)])
def test_pisemna_zgoda_zalezy_od_zgody_wszystkich(na_tresc: bool, oczekiwana: bool) -> None:
    # 3-13: wszyscy tak, podjęta; nie, niepodjęta (art. 227 § 2 KSH).
    u = _uchwala(tryb=TrybUchwaly.PISEMNA_ZGODA, wszyscy_zgodzili=na_tresc)
    assert _podjeta(u) is oczekiwana


def test_glosowanie_pisemne_60_na_40_jest_podjete() -> None:
    # 3-14: 60 × 2 = 120 > 100, podjęta przy zgodzie wszystkich na tryb.
    u = _uchwala(tryb=TrybUchwaly.GLOSOWANIE_PISEMNE, za=60, przeciw=40, wstrzymane=0, wszyscy_zgodzili=True)
    assert _podjeta(u) is True


def test_glosowanie_pisemne_bez_zgody_na_tryb_jest_odmowa() -> None:
    # 3-15: brak zgody wszystkich na tryb to odmowa, nie niepodjęcie.
    u = _uchwala(tryb=TrybUchwaly.GLOSOWANIE_PISEMNE, za=60, przeciw=40, wstrzymane=0, wszyscy_zgodzili=False)
    with pytest.raises(Odmowa) as blad:
        _podjeta(u)
    assert blad.value.kod == "rdzen.uchwala_brak_zgody_na_tryb"


@pytest.mark.parametrize(("wszyscy", "oczekiwana"), [(True, True), (False, False)])
def test_wzorzec_s24_zalezy_od_glosowania_wszystkich(wszyscy: bool, oczekiwana: bool) -> None:
    # 3-16 i 3-17: umowa S24, 100 za i 0 przeciw, podjęta tylko gdy głosowali wszyscy (art. 240(1) KSH).
    u = _uchwala(
        tryb=TrybUchwaly.WZORZEC_S24,
        forma=FormaProtokolu.WZORZEC,
        za=100,
        przeciw=0,
        wstrzymane=0,
        wszyscy_glosowali=wszyscy,
    )
    assert _podjeta(u, umowa_z_wzorca=True) is oczekiwana


def test_wzorzec_s24_przy_umowie_notarialnej_jest_odmowa() -> None:
    # 3-18: wzorzec wymaga umowy zawartej w S24.
    u = _uchwala(tryb=TrybUchwaly.WZORZEC_S24, za=100, przeciw=0, wstrzymane=0, wszyscy_glosowali=True)
    with pytest.raises(Odmowa) as blad:
        _podjeta(u, umowa_z_wzorca=False)
    assert blad.value.kod == "rdzen.uchwala_bez_wzorca"


def test_absolutorium_wylaczony_glos_jest_odmowa() -> None:
    # 3-19: wspólnik wyłączony z głosowania, zakaz z art. 244 KSH.
    u = _uchwala(rodzaj=RodzajUchwaly.ABSOLUTORIUM, za=60, przeciw=0, wstrzymane=0, glosy_wylaczone=1)
    with pytest.raises(Odmowa) as blad:
        _podjeta(u)
    assert blad.value.kod == "rdzen.uchwala_glos_wylaczony"


def test_absolutorium_bez_wylaczonego_glosu_jest_podjete() -> None:
    # 3-19: bez wyłączenia 60 × 2 = 120 > 60, podjeta.
    u = _uchwala(rodzaj=RodzajUchwaly.ABSOLUTORIUM, za=60, przeciw=0, wstrzymane=0, bilans=date(2025, 12, 31))
    assert _podjeta(u) is True


def test_absolutorium_bez_bilansu_jest_odmowa() -> None:
    # Absolutorium dotyczy roku obrotowego, więc bez dnia bilansu nie ma czego zatwierdzić.
    u = _uchwala(rodzaj=RodzajUchwaly.ABSOLUTORIUM, za=60, przeciw=0, wstrzymane=0)
    with pytest.raises(Odmowa) as blad:
        _podjeta(u)
    assert blad.value.kod == "rdzen.uchwala_bez_bilansu"


def test_zerowe_glosy_sa_odmowa() -> None:
    # 3-20: 0/0/0 nie jest uchwałą niepodjętą, tylko błędem danych.
    u = _uchwala(za=0, przeciw=0, wstrzymane=0)
    with pytest.raises(Odmowa) as blad:
        _podjeta(u)
    assert blad.value.kod == "rdzen.uchwala_bez_glosow"


def test_bez_zgromadzenia_przy_zawieszeniu_przez_caly_rok_jest_podjeta() -> None:
    # 3-21: rok zawieszony i księgi otwarte, 100 za i 0 przeciw, podjęta (art. 231 § 6 KSH).
    u = _uchwala(
        rodzaj=RodzajUchwaly.BEZ_ZGROMADZENIA_ZAWIESZENIE, za=100, przeciw=0, wstrzymane=0, bilans=date(2025, 12, 31)
    )
    assert _podjeta(u, rok_zawieszony=True, ksiegi_zamkniete=False) is True


def test_bez_zgromadzenia_bez_zawieszenia_jest_odmowa() -> None:
    # 3-21: rok niezawieszony to odmowa.
    u = _uchwala(
        rodzaj=RodzajUchwaly.BEZ_ZGROMADZENIA_ZAWIESZENIE, za=100, przeciw=0, wstrzymane=0, bilans=date(2025, 12, 31)
    )
    with pytest.raises(Odmowa) as blad:
        _podjeta(u, rok_zawieszony=False, ksiegi_zamkniete=False)
    assert blad.value.kod == "rdzen.uchwala_rok_nie_zawieszony"


def test_bez_zgromadzenia_przy_zamknietych_ksiegach_jest_odmowa() -> None:
    # 3-27: księgi roku zamknięte, odmowa mimo zawieszenia.
    u = _uchwala(
        rodzaj=RodzajUchwaly.BEZ_ZGROMADZENIA_ZAWIESZENIE, za=100, przeciw=0, wstrzymane=0, bilans=date(2025, 12, 31)
    )
    with pytest.raises(Odmowa) as blad:
        _podjeta(u, rok_zawieszony=True, ksiegi_zamkniete=True)
    assert blad.value.kod == "rdzen.uchwala_ksiegi_zamkniete"


def test_samej_umowy_bez_drugiej_liczby_jest_odmowa() -> None:
    # 3-22: większość z umowy wymaga licznika i mianownika.
    u = _uchwala(za=100, przeciw=0, wstrzymane=0, umowa_licznik=3)
    with pytest.raises(Odmowa) as blad:
        _podjeta(u)
    assert blad.value.kod == "rdzen.uchwala_wiekszosc_umowy"


@pytest.mark.parametrize(
    "u",
    [
        _uchwala(za=-1, przeciw=50, wstrzymane=0),
        _uchwala(za=50, przeciw=-1, wstrzymane=0),
        _uchwala(za=50, przeciw=0, wstrzymane=-1),
        _uchwala(za=50, przeciw=0, wstrzymane=0, glosy_wylaczone=-1),
    ],
)
def test_ujemna_liczba_glosow_jest_odmowa(u: ZapiszUchwale) -> None:
    # Kolumny głosów mają CHECK >= 0, więc ujemną liczbę odrzuca reguła, a nie baza.
    with pytest.raises(Odmowa) as blad:
        _podjeta(u)
    assert blad.value.kod == "rdzen.uchwala_glos_ujemny"
    assert blad.value.komunikat == "Liczba głosów nie może być ujemna."


@pytest.mark.parametrize(
    ("licznik", "mianownik", "pole"),
    [(3, 0, "umowa_mianownik"), (0, 4, "umowa_licznik"), (-3, 4, "umowa_licznik"), (3, -4, "umowa_mianownik")],
)
def test_zerowa_lub_ujemna_liczba_umowy_jest_odmowa(licznik: int, mianownik: int, pole: str) -> None:
    # Kolumny większości z umowy mają CHECK > 0, więc zerowy mianownik też zatrzymuje reguła.
    u = _uchwala(za=100, przeciw=0, wstrzymane=0, umowa_licznik=licznik, umowa_mianownik=mianownik)
    with pytest.raises(Odmowa) as blad:
        _podjeta(u)
    assert blad.value.kod == "rdzen.uchwala_wiekszosc_umowy_zero"
    assert blad.value.pole == pole


def test_pisemna_zgoda_z_zerowa_umowa_nie_dochodzi_do_bazy(k: Kontekst) -> None:
    # Zgoda na piśmie nie ma głosów, ale zerowa liczba z umowy też nie przechodzi do zapisu i nie zostawia wiersza.
    u = _uchwala(tryb=TrybUchwaly.PISEMNA_ZGODA, wszyscy_zgodzili=True, umowa_licznik=1, umowa_mianownik=0)
    with pytest.raises(Odmowa) as blad:
        usluga_uchwaly.zapisz_uchwale(k, u)
    assert blad.value.kod == "rdzen.uchwala_wiekszosc_umowy_zero"
    assert k.conn.execute("SELECT COUNT(*) FROM uchwala_wspolnikow").fetchone()[0] == 0


def test_jdg_nie_ma_uchwal_wspolnikow() -> None:
    # 3-23: uchwały wspólników są tylko dla spółki z o.o.
    u = _uchwala(za=51, przeciw=49, wstrzymane=0)
    with pytest.raises(Odmowa) as blad:
        _podjeta(u, cechy=_CECHY_JDG)
    assert blad.value.kod == "rdzen.tylko_spolka_zoo"


def test_uchwala_z_2_stycznia_2025_jest_podjeta() -> None:
    # 3-24: najstarszy okres, 51 za i 49 przeciw.
    u = _uchwala(za=51, przeciw=49, wstrzymane=0, dzien=date(2025, 1, 2))
    assert _podjeta(u, dzien=date(2025, 1, 2)) is True


@pytest.mark.parametrize(
    ("rodzaj", "oczekiwana"),
    [
        # 3-25: 51 × 2 = 102 > 49 bezwzględna podjęta; 153 < 200 zmiana umowy niepodjęta.
        (RodzajUchwaly.ABSOLUTORIUM, True),
        (RodzajUchwaly.OBNIZENIE_KAPITALU, False),
        (RodzajUchwaly.ZBYCIE_PRZEDSIEBIORSTWA, False),
    ],
)
def test_rodzaje_uchwal_maja_wlasna_wiekszosc(rodzaj: RodzajUchwaly, oczekiwana: bool) -> None:
    u = _uchwala(rodzaj=rodzaj, za=51, przeciw=49, wstrzymane=0, bilans=date(2025, 12, 31))
    assert _podjeta(u) is oczekiwana


@pytest.mark.parametrize(
    ("zmienia_umowe", "oczekiwana"),
    [
        # 3-28: nie zmienia umowy, 51 × 2 = 102 > 49 podjęta; zmienia, 153 < 200 niepodjęta.
        (False, True),
        (True, False),
    ],
)
def test_podwyzszenie_kapitalu_zalezy_od_zmiany_umowy(zmienia_umowe: bool, oczekiwana: bool) -> None:
    u = _uchwala(
        rodzaj=RodzajUchwaly.PODWYZSZENIE_KAPITALU, za=51, przeciw=49, wstrzymane=0, zmienia_umowe=zmienia_umowe
    )
    assert _podjeta(u) is oczekiwana


def test_podwyzszenie_bez_odpowiedzi_o_zmianie_umowy_jest_odmowa() -> None:
    # 3-28: puste pole zmiany umowy to odmowa.
    u = _uchwala(rodzaj=RodzajUchwaly.PODWYZSZENIE_KAPITALU, za=51, przeciw=49, wstrzymane=0)
    with pytest.raises(Odmowa) as blad:
        _podjeta(u)
    assert blad.value.kod == "rdzen.uchwala_brak_odpowiedzi"


def test_podzial_zysku_bez_kwoty_jest_odmowa() -> None:
    # 3-29: podział zysku musi podać kwotę dla wspólników.
    u = _uchwala(rodzaj=RodzajUchwaly.PODZIAL_ZYSKU, za=51, przeciw=49, wstrzymane=0, bilans=date(2025, 12, 31))
    with pytest.raises(Odmowa) as blad:
        _podjeta(u)
    assert blad.value.kod == "rdzen.uchwala_bez_kwoty"


def test_wzorzec_s24_zapisuje_wydruk_a_notarialna_wypis() -> None:
    # 3-26: notarialna uchwała zgromadzenia ma wypis, wzorzec S24 ma wydruk z podpisami zarządu.
    notarialna = _uchwala(forma=FormaProtokolu.NOTARIALNA, za=51, przeciw=49, wstrzymane=0)
    wzorzec = _uchwala(
        tryb=TrybUchwaly.WZORZEC_S24,
        forma=FormaProtokolu.WZORZEC,
        za=100,
        przeciw=0,
        wstrzymane=0,
        wszyscy_glosowali=True,
    )
    assert "wypis" in _ksiega(notarialna)
    assert "Wydruk" in _ksiega(wzorzec, umowa_z_wzorca=True)


def test_rok_zawieszenia_pokrywa_caly_rok() -> None:
    # 3-40: zawieszenia 1.01–30.06 i 1.07–31.12 pokrywają rok 2025, a 2.07 zostawia dzień bez zawieszenia.
    rok = Okres(date(2025, 1, 1), date(2025, 12, 31))
    pokryty = (Okno(od=date(2025, 1, 1), do=date(2025, 6, 30)), Okno(od=date(2025, 7, 1), do=date(2025, 12, 31)))
    dziura = (Okno(od=date(2025, 1, 1), do=date(2025, 6, 30)), Okno(od=date(2025, 7, 2), do=date(2025, 12, 31)))
    assert usluga_uchwaly.pokryty_rok(rok, pokryty) is True
    assert usluga_uchwaly.pokryty_rok(rok, dziura) is False


# Usługa z bazą: zapis, lista, umowa z bazy i cofnięcie z blokadą użycia.


def test_zatwierdzenie_sprawozdania_ma_uwage_o_ksiegach(k: Kontekst) -> None:
    # Zatwierdzenie nie wpisuje daty w księgach, więc usługa mówi o tym wprost.
    p = _uchwala(rodzaj=RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA, za=51, przeciw=49, wstrzymane=0, bilans=date(2025, 12, 31))
    podglad = usluga_uchwaly.podglad_zapisz_uchwale(k, p)
    assert usluga_uchwaly.UWAGA_ZATWIERDZENIA in podglad.skutki


def test_wzorzec_s24_czyta_umowe_z_bazy(k: Kontekst) -> None:
    # Umowa S24 w bazie daje `umowa_z_wzorca`, więc wzorzec z głosowaniem wszystkich się zapisuje i zapada.
    _umowa(k, FormaUmowy.S24)
    p = _uchwala(
        tryb=TrybUchwaly.WZORZEC_S24,
        forma=FormaProtokolu.WZORZEC,
        za=100,
        przeciw=0,
        wstrzymane=0,
        wszyscy_glosowali=True,
    )
    assert usluga_uchwaly.zapisz_uchwale(k, p).podjeta is True


def test_niepodjeta_uchwala_zapisuje_sie_z_podjeta_false(k: Kontekst) -> None:
    uchwala = usluga_uchwaly.zapisz_uchwale(k, _uchwala(za=50, przeciw=50, wstrzymane=0))
    assert uchwala.podjeta is False
    assert uchwala.wycofano is False


def test_podzial_zysku_z_kwota_10_000_zlotych_zapisuje_kwote(k: Kontekst) -> None:
    # 3-29: z kwotą 10 000 zł, kwota wraca z `Uchwala.kwota`.
    p = _uchwala(
        rodzaj=RodzajUchwaly.PODZIAL_ZYSKU,
        za=51,
        przeciw=49,
        wstrzymane=0,
        kwota=Decimal("10000.00"),
        bilans=date(2025, 12, 31),
    )
    assert usluga_uchwaly.zapisz_uchwale(k, p).kwota == Decimal("10000.00")


def test_bez_zgromadzenia_bez_roku_obrotowego_jest_odmowa(k: Kontekst) -> None:
    # 3-41: bilans 30.11.2025, takiego roku obrotowego nie ma.
    p = _uchwala(
        rodzaj=RodzajUchwaly.BEZ_ZGROMADZENIA_ZAWIESZENIE, za=100, przeciw=0, wstrzymane=0, bilans=date(2025, 11, 30)
    )
    with pytest.raises(Odmowa) as blad:
        usluga_uchwaly.podglad_zapisz_uchwale(k, p)
    assert blad.value.kod == "rdzen.brak_roku_obrotowego"


def test_lista_pokazuje_zatwierdzenie_z_uwaga(k: Kontekst) -> None:
    usluga_uchwaly.zapisz_uchwale(
        k,
        _uchwala(
            rodzaj=RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA,
            za=51,
            przeciw=49,
            wstrzymane=0,
            bilans=date(2025, 12, 31),
        ),
    )
    lista = usluga_uchwaly.lista_uchwal(k, PokazUchwaly(rok=2026))
    assert len(lista.wiersze) == 1
    assert usluga_uchwaly.UWAGA_ZATWIERDZENIA in lista.uwagi


def test_cofniecie_uchwaly_bez_zapisow_przechodzi(k: Kontekst) -> None:
    uchwala = usluga_uchwaly.zapisz_uchwale(k, _uchwala(za=51, przeciw=49, wstrzymane=0))
    cofnieta = usluga_uchwaly.cofnij_uchwale(k, CofnijUchwale(uchwala.id, "Pomyłka w dniu."))
    assert cofnieta.wycofano is True


def test_cofniecie_z_czynnym_zapisem_jest_odmowa_a_po_wycofaniu_przechodzi(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Tabela próbna o kolumnie `uchwala_id` zachowuje się jak zapis, który korzysta z uchwały.
    monkeypatch.setitem(TABELE, "proba_uchwaly", OpisTabeli(Klasa.DECYZJA, "rdzen"))
    k.conn.execute(
        "CREATE TABLE proba_uchwaly (id INTEGER PRIMARY KEY, uchwala_id INTEGER NOT NULL, "
        "cofa_id INTEGER UNIQUE, utworzono TEXT NOT NULL)"
    )
    uchwala = usluga_uchwaly.zapisz_uchwale(k, _uchwala(za=51, przeciw=49, wstrzymane=0))
    k.conn.execute("INSERT INTO proba_uchwaly (uchwala_id, utworzono) VALUES (?, '2026-07-01')", (uchwala.id,))
    with pytest.raises(Odmowa) as blad:
        usluga_uchwaly.cofnij_uchwale(k, CofnijUchwale(uchwala.id, "Za wcześnie."))
    assert blad.value.kod == "rdzen.uchwala_uzyta"
    assert "proba_uchwaly" in blad.value.komunikat

    # Cofnięcie wiersza próbnego zdejmuje blokadę, bo czynny wiersz znika.
    k.conn.execute(
        "INSERT INTO proba_uchwaly (uchwala_id, cofa_id, utworzono) VALUES (?, 1, '2026-07-01')", (uchwala.id,)
    )
    cofnieta = usluga_uchwaly.cofnij_uchwale(k, CofnijUchwale(uchwala.id, "Zdjęta blokada."))
    assert cofnieta.wycofano is True


def test_cofnieta_uchwala_nie_ma_sie_cofnac_drugi_raz(k: Kontekst) -> None:
    # 3-43: cofnięcie uchwały już cofniętej to odmowa, że nie ma czynnej uchwały.
    uchwala = usluga_uchwaly.zapisz_uchwale(k, _uchwala(za=51, przeciw=49, wstrzymane=0))
    usluga_uchwaly.cofnij_uchwale(k, CofnijUchwale(uchwala.id, "Pierwsze."))
    with pytest.raises(Odmowa) as blad:
        usluga_uchwaly.cofnij_uchwale(k, CofnijUchwale(uchwala.id, "Drugie."))
    assert blad.value.kod == "rdzen.uchwaly_nie_ma"
