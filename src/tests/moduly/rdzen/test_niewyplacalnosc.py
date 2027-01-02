"""Niewypłacalność i odpowiedzialność zarządu: wiersze tabeli przykładów z N10-2-12 i akapit „Usługa”.

Oczekiwania są przepisane z tabeli przykładów (`N10-cykl-zycia-wspolnicy-2z4.przyklady.md`, N10-2-12), a nie liczone
funkcjami testowanymi. Przykład niewyplacalnosc/002 nie podaje najstarszego terminu, więc bierze termin 1.10.2026
z przykładu 001. Przykład niewyplacalnosc/009 leży przed wersją przepisu z DU/2026/913 (od 10.06.2026), więc reguła
odmawia; jego oczekiwany wynik z planu idzie do odstępstw.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_niewyplacalnosc
from eliczydlo.moduly.rdzen.dane_likwidacja import DaneUpadlosci, StanUpadlosci
from eliczydlo.moduly.rdzen.dane_niewyplacalnosc import (
    KoniecOstrzezenia,
    RodzajDlugu,
    SprawdzNiewyplacalnosc,
    SprawdzOdpowiedzialnosc,
    SprawdzTerminDecyzji,
    ZamknijOstrzezenie,
)
from eliczydlo.moduly.rdzen.podstawy import KC_864, KSH_270_3, OP_116_2, PU_21_2
from eliczydlo.moduly.rdzen.reguly_likwidacja import UPADLOSC
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.ZWOLNIONY,
)
ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)
# Po 20.01.2027 w Warszawie: zapisy z tych dni nie są z przyszłości.
ZEGAR_2027 = Zegar(datetime(2027, 1, 21, 12, 0, tzinfo=UTC))
TERMIN_1_10_2026 = date(2026, 10, 1)


def _firma(cechy: Cechy) -> Firma:
    return Firma(
        id="firma-niewyplacalnosci",
        nazwa="Firma niewypłacalności",
        okresy=(OkresCech(okno=Okno(od=date(2024, 1, 1), do=None), cechy=cechy),),
    )


def _kontekst(sciezka: Path, cechy: Cechy, zegar: Zegar | None = None) -> Kontekst:
    conn = baza_testowa(sciezka)
    k = replace(kontekst_testowy(conn), przepisy=wczytaj(), firma=_firma(cechy))
    return k if zegar is None else replace(k, zegar=zegar)


@pytest.fixture
def jdg(tmp_path: Path) -> Iterator[Kontekst]:
    k = _kontekst(tmp_path / "jdg.sqlite", JDG)
    yield k
    k.conn.close()


@pytest.fixture
def jdg_2027(tmp_path: Path) -> Iterator[Kontekst]:
    k = _kontekst(tmp_path / "jdg_2027.sqlite", JDG, ZEGAR_2027)
    yield k
    k.conn.close()


@pytest.fixture
def cywilna(tmp_path: Path) -> Iterator[Kontekst]:
    k = _kontekst(tmp_path / "cywilna.sqlite", SPOLKA_CYWILNA)
    yield k
    k.conn.close()


@pytest.fixture
def zoo(tmp_path: Path) -> Iterator[Kontekst]:
    k = _kontekst(tmp_path / "zoo.sqlite", ZOO)
    yield k
    k.conn.close()


def _sprawdz(
    dzien: date,
    *,
    termin: date | None = None,
    utrata: date | None = None,
    dlugi: str | None = None,
    majatek: str | None = None,
    przewaga: date | None = None,
) -> SprawdzNiewyplacalnosc:
    return SprawdzNiewyplacalnosc(
        dzien=dzien,
        najstarszy_termin=termin,
        utrata_zdolnosci=utrata,
        dlugi=None if dlugi is None else Decimal(dlugi),
        majatek=None if majatek is None else Decimal(majatek),
        przewaga_od=przewaga,
    )


def _niewyplacalny(o: Obliczenie) -> bool:
    return o.ustalenie("niewyplacalny").wartosc is True


def _termin_wniosku(o: Obliczenie) -> date:
    termin = o.termin("rdzen.termin_wniosku_o_upadlosc")
    assert termin is not None
    return termin.dzien


def _odpowiedzialnosc(rodzaj: RodzajDlugu, **zmiany: bool | str) -> SprawdzOdpowiedzialnosc:
    # Domyślnie: dług przypada na czas pełnienia funkcji, bez żadnego zwolnienia. Kwota 50 000 zł.
    pola: dict[str, bool | str] = {
        "egzekucja_bezskuteczna": True,
        "w_kadencji": True,
        "wniosek_albo_restrukturyzacja_w_czasie": False,
        "bez_winy": False,
        "bez_szkody": False,
        "wskazano_mienie": False,
        "egzekucja_przez_zarzad": False,
        "byly_czlonek": False,
        "postepowanie_po_odejsciu": False,
        "dlug_nie_istnieje": False,
    }
    pola.update(zmiany)
    return SprawdzOdpowiedzialnosc(
        dzien=date(2026, 12, 31),
        rodzaj=rodzaj,
        kwota=Decimal("50000"),
        egzekucja_bezskuteczna=bool(pola["egzekucja_bezskuteczna"]),
        w_kadencji=bool(pola["w_kadencji"]),
        wniosek_albo_restrukturyzacja_w_czasie=bool(pola["wniosek_albo_restrukturyzacja_w_czasie"]),
        bez_winy=bool(pola["bez_winy"]),
        bez_szkody=bool(pola["bez_szkody"]),
        wskazano_mienie=bool(pola["wskazano_mienie"]),
        egzekucja_przez_zarzad=bool(pola["egzekucja_przez_zarzad"]),
        byly_czlonek=bool(pola["byly_czlonek"]),
        postepowanie_po_odejsciu=bool(pola["postepowanie_po_odejsciu"]),
        dlug_nie_istnieje=bool(pola["dlug_nie_istnieje"]),
    )


def _do_zaplaty(o: Obliczenie) -> Decimal:
    return o.kwota("do_zaplaty").wartosc


# niewyplacalnosc/001 do 009: osoba fizyczna i spółka cywilna liczą płynność, spółka z o.o. także majątek.


def test_niewyplacalnosc_001_jdg_koniec_opoznienia_nie_przekracza_dnia_badania(jdg: Kontekst) -> None:
    for dzien in (date(2026, 12, 31), date(2027, 1, 1)):
        o = usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(jdg, _sprawdz(dzien, termin=TERMIN_1_10_2026))
        assert o.ustalenie("opoznienie_koniec").wartosc == date(2027, 1, 1)
        assert not _niewyplacalny(o)
        assert o.termin("rdzen.termin_wniosku_o_upadlosc") is None


def test_niewyplacalnosc_002_jdg_podstawa_2_01_2027_wniosek_do_1_02_2027(jdg: Kontekst) -> None:
    o = usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(jdg, _sprawdz(date(2027, 1, 2), termin=TERMIN_1_10_2026))
    assert _niewyplacalny(o)
    assert o.ustalenie("podstawa_od").wartosc == date(2027, 1, 2)
    assert _termin_wniosku(o) == date(2027, 2, 1)


def test_niewyplacalnosc_003_zoo_przewaga_od_1_01_2025_podstawa_2_01_2027(zoo: Kontekst) -> None:
    for dzien in (date(2026, 12, 31), date(2027, 1, 1)):
        o = usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(
            zoo, _sprawdz(dzien, dlugi="100001", majatek="100000", przewaga=date(2025, 1, 1))
        )
        assert not _niewyplacalny(o)
    o = usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(
        zoo, _sprawdz(date(2027, 1, 2), dlugi="100001", majatek="100000", przewaga=date(2025, 1, 1))
    )
    assert _niewyplacalny(o)
    assert o.ustalenie("podstawa_od").wartosc == date(2027, 1, 2)
    assert _termin_wniosku(o) == date(2027, 2, 1)
    assert o.ustalenie("obowiazani_czlonkowie_zarzadu").wartosc == "każdy członek zarządu, samodzielnie lub łącznie"
    assert PU_21_2 in o.ustalenie("obowiazani_czlonkowie_zarzadu").przepisy


def test_niewyplacalnosc_004_majatek_rowny_lub_wiekszy_od_dlugow_nie_daje_podstawy(zoo: Kontekst) -> None:
    for dlugi in ("99999", "100000"):
        o = usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(zoo, _sprawdz(date(2027, 1, 2), dlugi=dlugi, majatek="100000"))
        assert not _niewyplacalny(o)


def test_niewyplacalnosc_005_utrata_zdolnosci_10_12_2026_wniosek_do_11_01_2027(zoo: Kontekst) -> None:
    o = usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(
        zoo,
        _sprawdz(
            date(2027, 1, 2),
            utrata=date(2026, 12, 10),
            dlugi="100001",
            majatek="100000",
            przewaga=date(2025, 1, 1),
        ),
    )
    assert o.ustalenie("podstawa_od").wartosc == date(2026, 12, 10)
    # 30 dni wypada w sobotę 9.01.2027, więc wniosek przechodzi na poniedziałek (art. 115 k.c.).
    assert _termin_wniosku(o) == date(2027, 1, 11)
    assert o.termin("rdzen.termin_wniosku_o_upadlosc").dzien_ustawowy == date(2027, 1, 9)


def test_niewyplacalnosc_006_dlugi_wieksze_bez_dnia_przewagi_odmawia(zoo: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(zoo, _sprawdz(date(2027, 1, 2), dlugi="100001", majatek="100000"))
    assert blad.value.kod == "rdzen.brak_dnia_przewagi"
    assert blad.value.pole == "przewaga_od"


def test_niewyplacalnosc_007_nic_nie_podano_odmawia_brakiem_danych(zoo: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(zoo, _sprawdz(date(2027, 1, 2)))
    assert blad.value.kod == "rdzen.brak_danych_niewyplacalnosci"


def test_niewyplacalnosc_007_same_dlugi_odmawia_brakiem_danych(zoo: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(zoo, _sprawdz(date(2027, 1, 2), dlugi="100001"))
    assert blad.value.kod == "rdzen.brak_danych_niewyplacalnosci"


def test_niewyplacalnosc_008_spolka_cywilna_jak_002_dluznik_kazdy_wspolnik(cywilna: Kontekst) -> None:
    o = usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(
        cywilna, _sprawdz(date(2027, 1, 2), termin=TERMIN_1_10_2026)
    )
    assert _niewyplacalny(o)
    assert o.ustalenie("podstawa_od").wartosc == date(2027, 1, 2)
    assert _termin_wniosku(o) == date(2027, 2, 1)
    assert o.ustalenie("dluznik_kazdy_wspolnik").wartosc == "każdy wspólnik"
    # Spółka cywilna nie jest osobą prawną, więc art. 21 ust. 2 PU nie ma tu zastosowania; podstawa to art. 864 KC.
    assert KC_864 in o.ustalenie("dluznik_kazdy_wspolnik").przepisy
    assert PU_21_2 not in o.ustalenie("dluznik_kazdy_wspolnik").przepisy


def test_niewyplacalnosc_009_przed_wersja_przepisu_odmawia_odstepstwo_od_planu(jdg: Kontekst) -> None:
    # Plan oczekuje podstawy 2.01.2025 i wniosku do 1.02.2025. Wersja z DU/2026/913 zaczyna się 10.06.2026,
    # więc przed nią reguła odmawia. Ten wynik idzie do odstępstw.
    with pytest.raises(Odmowa) as blad:
        usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(jdg, _sprawdz(date(2025, 1, 15), termin=date(2024, 10, 1)))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_niewyplacalnosc_010_podstawa_przed_znanym_brzmieniem_odmawia_terminem(jdg: Kontekst) -> None:
    # Najstarszy termin 15.01.2026 daje podstawę 16.04.2026. Termin liczy się z dnia podstawy, a znane brzmienie
    # art. 21 ust. 1 zaczyna się 10.06.2026. Dzień badania tego nie zmienia, więc odmowa jest zamierzona.
    with pytest.raises(Odmowa) as blad:
        usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(jdg, _sprawdz(date(2027, 1, 2), termin=date(2026, 1, 15)))
    assert blad.value.kod == "przepisy.brak_wartosci"


# upadlosc: ogłoszenie rozwiązuje spółkę, a zakończenie z art. 289 § 2 KSH to jedyny wyjątek.


def _upadlosc(stan: StanUpadlosci) -> Obliczenie:
    dane = DaneUpadlosci(ogloszenie=date(2027, 3, 1), stan=stan)
    return policz(UPADLOSC, dane, cechy=ZOO, na_dzien=date(2027, 3, 1), przepisy=wczytaj())


def test_upadlosc_001_trwa_rozwiazuje_spolke_a_wniosek_sklada_syndyk() -> None:
    o = _upadlosc(StanUpadlosci.TRWA)
    assert o.ustalenie("rozwiazanie").wartosc is True
    assert KSH_270_3 in o.ustalenie("rozwiazanie").przepisy
    assert o.ustalenie("wniosek_sklada").wartosc == "syndyk"


def test_upadlosc_002_zakonczona_bez_wyjatku_jak_trwa() -> None:
    o = _upadlosc(StanUpadlosci.ZAKONCZONA)
    assert o.ustalenie("rozwiazanie").wartosc is True
    assert o.ustalenie("wniosek_sklada").wartosc == "syndyk"


@pytest.mark.parametrize(
    "stan",
    [StanUpadlosci.ZASPOKOJENIE_WSZYSTKICH, StanUpadlosci.UKLAD, StanUpadlosci.UCHYLONA_ALBO_UMORZONA],
    ids=["zaspokojenie", "uklad", "uchylona_albo_umorzona"],
)
def test_upadlosc_003_wyjatek_289_2_nie_rozwiazuje_i_wniosku_nikt(stan: StanUpadlosci) -> None:
    o = _upadlosc(stan)
    assert o.ustalenie("rozwiazanie").wartosc is False
    assert o.ustalenie("wniosek_sklada").wartosc == "nikt"


# odpowiedzialnosc/001 do 007: spółka z o.o., zaległość 50 000 zł.


def test_odpowiedzialnosc_001_cywilny_bezskuteczna_egzekucja_solidarnie(zoo: Kontekst) -> None:
    o = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(zoo, _odpowiedzialnosc(RodzajDlugu.CYWILNY))
    assert _do_zaplaty(o) == Decimal("50000")
    assert o.ustalenie("solidarnie").wartosc is True


@pytest.mark.parametrize(
    "zmiana",
    [
        {"wniosek_albo_restrukturyzacja_w_czasie": True},
        {"bez_winy": True},
        {"bez_szkody": True},
        {"egzekucja_przez_zarzad": True},
    ],
    ids=["wniosek_w_czasie", "brak_winy", "brak_szkody", "egzekucja_przez_zarzad"],
)
def test_odpowiedzialnosc_002_kazde_zwolnienie_cywilne_daje_zero(zoo: Kontekst, zmiana: dict[str, bool]) -> None:
    o = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(zoo, _odpowiedzialnosc(RodzajDlugu.CYWILNY, **zmiana))
    assert _do_zaplaty(o) == Decimal("0")


def test_odpowiedzialnosc_003_podatkowy_bez_szkody_nie_zwalnia_mienie_zwalnia(zoo: Kontekst) -> None:
    bez_szkody = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.PODATKOWY, bez_szkody=True)
    )
    z_mieniem = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.PODATKOWY, wskazano_mienie=True)
    )
    assert _do_zaplaty(bez_szkody) == Decimal("50000")
    assert _do_zaplaty(z_mieniem) == Decimal("0")


def test_odpowiedzialnosc_004_cywilny_wskazanie_mienia_nie_zwalnia(zoo: Kontekst) -> None:
    o = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.CYWILNY, wskazano_mienie=True)
    )
    assert _do_zaplaty(o) == Decimal("50000")


def test_odpowiedzialnosc_005_dlug_nie_istnieje_tylko_dla_bylego_czlonka_po_odejsciu(zoo: Kontekst) -> None:
    zwolniony = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo,
        _odpowiedzialnosc(
            RodzajDlugu.CYWILNY, dlug_nie_istnieje=True, byly_czlonek=True, postepowanie_po_odejsciu=True
        ),
    )
    wczesniej = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo,
        _odpowiedzialnosc(
            RodzajDlugu.CYWILNY, dlug_nie_istnieje=True, byly_czlonek=True, postepowanie_po_odejsciu=False
        ),
    )
    obecny = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.CYWILNY, dlug_nie_istnieje=True)
    )
    assert _do_zaplaty(zwolniony) == Decimal("0")
    assert _do_zaplaty(wczesniej) == Decimal("50000")
    assert _do_zaplaty(obecny) == Decimal("50000")


def test_odpowiedzialnosc_006_skuteczna_egzekucja_albo_poza_kadencja_daje_zero(zoo: Kontekst) -> None:
    skuteczna = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.CYWILNY, egzekucja_bezskuteczna=False)
    )
    poza_kadencja = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.CYWILNY, w_kadencji=False)
    )
    assert _do_zaplaty(skuteczna) == Decimal("0")
    assert _do_zaplaty(poza_kadencja) == Decimal("0")


def test_odpowiedzialnosc_007_restrukturyzacja_w_czasie_zwalnia_cywilny_i_podatkowy(zoo: Kontekst) -> None:
    cywilny = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.CYWILNY, wniosek_albo_restrukturyzacja_w_czasie=True)
    )
    podatkowy = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.PODATKOWY, wniosek_albo_restrukturyzacja_w_czasie=True)
    )
    assert _do_zaplaty(cywilny) == Decimal("0")
    assert _do_zaplaty(podatkowy) == Decimal("0")


def test_odpowiedzialnosc_008_podatkowy_termin_w_kadencji_odpowiada_mimo_egzekucji_po_odejsciu(zoo: Kontekst) -> None:
    # Termin płatności 25.03.2024 przypada na kadencję od 2020 do 2025, egzekucja jest po odejściu. Art. 116 § 2 i § 4 OP.
    o = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.PODATKOWY, w_kadencji=True, byly_czlonek=True)
    )
    assert _do_zaplaty(o) == Decimal("50000")
    assert OP_116_2 in o.ustalenie("w_kadencji").przepisy


def test_odpowiedzialnosc_009_podatkowy_termin_przed_kadencja_nie_odpowiada_mimo_egzekucji_w_kadencji(
    zoo: Kontekst,
) -> None:
    # Członek od 1.01.2026, dług z terminem płatności 25.03.2024, egzekucja w 2026.
    # Sama egzekucja w kadencji nie wystarcza, bo art. 116 § 2 OP patrzy na termin płatności.
    o = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.PODATKOWY, w_kadencji=False)
    )
    assert o.ustalenie("bezskutecznosc").wartosc is True
    assert _do_zaplaty(o) == Decimal("0")


def test_odpowiedzialnosc_slad_pokazuje_bezskutecznosc_i_kadencje(zoo: Kontekst) -> None:
    # Oba warunki wejścia są w śladzie zawsze, także gdy zaległość wychodzi zerem.
    poza_kadencja = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.CYWILNY, w_kadencji=False)
    )
    assert poza_kadencja.ustalenie("bezskutecznosc").wartosc is True
    assert poza_kadencja.ustalenie("w_kadencji").wartosc is False
    skuteczna = usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(
        zoo, _odpowiedzialnosc(RodzajDlugu.PODATKOWY, egzekucja_bezskuteczna=False)
    )
    assert skuteczna.ustalenie("bezskutecznosc").wartosc is False
    assert skuteczna.ustalenie("w_kadencji").wartosc is True


def test_odpowiedzialnosc_jdg_odmawia_brakiem_zoo(jdg: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_niewyplacalnosc.sprawdz_odpowiedzialnosc(jdg, _odpowiedzialnosc(RodzajDlugu.CYWILNY))
    assert blad.value.kod == "rdzen.tylko_spolka_zoo"


# decyzja/001 i 002: termin na decyzję o odpowiedzialności osoby trzeciej.


def test_decyzja_001_termin_30_12_2026_zaleglosc_31_12_2026_decyzja_do_31_12_2031(zoo: Kontekst) -> None:
    o = usluga_niewyplacalnosc.sprawdz_termin_decyzji(zoo, SprawdzTerminDecyzji(termin_platnosci=date(2026, 12, 30)))
    assert o.ustalenie("zaleglosc").wartosc == date(2026, 12, 31)
    assert o.ustalenie("decyzja_najpozniej").wartosc == date(2031, 12, 31)


def test_decyzja_002_termin_31_12_2026_zaleglosc_1_01_2027_decyzja_do_31_12_2032(zoo: Kontekst) -> None:
    o = usluga_niewyplacalnosc.sprawdz_termin_decyzji(zoo, SprawdzTerminDecyzji(termin_platnosci=date(2026, 12, 31)))
    assert o.ustalenie("zaleglosc").wartosc == date(2027, 1, 1)
    assert o.ustalenie("decyzja_najpozniej").wartosc == date(2032, 12, 31)


# Usługa: sprawdzenie nie zapisuje, zapis ostrzeżenia tworzy zobowiązanie, zamknięcie je załatwia.


def test_usluga_sprawdzenie_niczego_nie_zapisuje(jdg_2027: Kontekst) -> None:
    okres = Okres(od=date(2027, 1, 1), do=date(2027, 2, 28))
    usluga_niewyplacalnosc.sprawdz_niewyplacalnosc(jdg_2027, _sprawdz(date(2027, 1, 2), termin=TERMIN_1_10_2026))
    liczba = jdg_2027.conn.execute("SELECT COUNT(*) FROM obliczenie_zapisane").fetchone()[0]
    assert liczba == 0
    assert usluga_niewyplacalnosc.zobowiazania_niewyplacalnosc(jdg_2027, okres) == ()


def test_usluga_zapis_ostrzezenia_daje_zobowiazanie_z_terminem_1_02_2027(jdg_2027: Kontekst) -> None:
    numer = usluga_niewyplacalnosc.zapisz_ostrzezenie(
        jdg_2027, _sprawdz(date(2027, 1, 2), termin=TERMIN_1_10_2026)
    )
    (zobowiazanie,) = usluga_niewyplacalnosc.zobowiazania_niewyplacalnosc(
        jdg_2027, Okres(od=date(2027, 2, 1), do=date(2027, 2, 1))
    )
    assert zobowiazanie.termin.dzien == date(2027, 2, 1)
    assert zobowiazanie.encja_id == str(numer)
    assert zobowiazanie.zalatwiono is None


def test_usluga_zamkniecie_wnioskiem_zalatwia_zobowiazanie_20_01_2027(jdg_2027: Kontekst) -> None:
    numer = usluga_niewyplacalnosc.zapisz_ostrzezenie(
        jdg_2027, _sprawdz(date(2027, 1, 2), termin=TERMIN_1_10_2026)
    )
    usluga_niewyplacalnosc.zamknij_ostrzezenie(
        jdg_2027,
        ZamknijOstrzezenie(obliczenie_id=numer, sposob=KoniecOstrzezenia.WNIOSEK_ZLOZONY, dzien=date(2027, 1, 20)),
    )
    (zobowiazanie,) = usluga_niewyplacalnosc.zobowiazania_niewyplacalnosc(
        jdg_2027, Okres(od=date(2027, 2, 1), do=date(2027, 2, 1))
    )
    assert zobowiazanie.zalatwiono == date(2027, 1, 20)


def test_usluga_zamkniecie_ustaniem_zalatwia_zobowiazanie_20_01_2027(jdg_2027: Kontekst) -> None:
    numer = usluga_niewyplacalnosc.zapisz_ostrzezenie(
        jdg_2027, _sprawdz(date(2027, 1, 2), termin=TERMIN_1_10_2026)
    )
    usluga_niewyplacalnosc.zamknij_ostrzezenie(
        jdg_2027,
        ZamknijOstrzezenie(obliczenie_id=numer, sposob=KoniecOstrzezenia.STAN_USTAL, dzien=date(2027, 1, 20)),
    )
    (zobowiazanie,) = usluga_niewyplacalnosc.zobowiazania_niewyplacalnosc(
        jdg_2027, Okres(od=date(2027, 2, 1), do=date(2027, 2, 1))
    )
    assert zobowiazanie.zalatwiono == date(2027, 1, 20)


def test_usluga_ostrzezenie_bez_podstawy_odmawia_brakiem_podstawy(jdg_2027: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_niewyplacalnosc.zapisz_ostrzezenie(jdg_2027, _sprawdz(date(2026, 12, 31), termin=TERMIN_1_10_2026))
    assert blad.value.kod == "rdzen.brak_podstawy_upadlosci"


def test_usluga_zamkniecie_nieznanego_ostrzezenia_odmawia(jdg_2027: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_niewyplacalnosc.zamknij_ostrzezenie(
            jdg_2027,
            ZamknijOstrzezenie(obliczenie_id=999, sposob=KoniecOstrzezenia.WNIOSEK_ZLOZONY, dzien=date(2027, 1, 20)),
        )
    assert blad.value.kod == "rdzen.brak_ostrzezenia"
    assert blad.value.pole == "obliczenie_id"


def test_usluga_zapis_ostrzezenia_nie_przyjmuje_przyszlego_dnia(jdg: Kontekst) -> None:
    # Zegar ze 1.01.2027 widzi dzień 2.01.2027 jako przyszły, więc zapis go nie przyjmie.
    with pytest.raises(Odmowa):
        usluga_niewyplacalnosc.zapisz_ostrzezenie(jdg, _sprawdz(date(2027, 1, 2), termin=TERMIN_1_10_2026))


def test_usluga_zamkniecie_zapisuje_zlozenie_urzedu(jdg_2027: Kontekst) -> None:
    numer = usluga_niewyplacalnosc.zapisz_ostrzezenie(
        jdg_2027, _sprawdz(date(2027, 1, 2), termin=TERMIN_1_10_2026)
    )
    usluga_niewyplacalnosc.zamknij_ostrzezenie(
        jdg_2027,
        ZamknijOstrzezenie(obliczenie_id=numer, sposob=KoniecOstrzezenia.WNIOSEK_ZLOZONY, dzien=date(2027, 1, 20)),
    )
    liczba = jdg_2027.conn.execute(
        "SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'UPADLOSC' AND okres = ?",
        (f"niewyplacalnosc:{numer}",),
    ).fetchone()[0]
    assert liczba == 1

