"""Nieodpłatne przekazania VAT: przykłady 8-01 do 8-25 z planu N11-1-8 (art. 7 i 8 ustawy o VAT).

Przypadki z limitem prezentów (art. 7 ust. 4) idą na dzień 10.04.2026 z planu. Fakty limitów w `vat.toml`
mają wersję od 26.08.2026, więc te przypadki zależą od danych faktów (patrz raport wykonawcy).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.vat import usluga_przekazanie as usluga
from eliczydlo.moduly.vat.dane_przekazanie import (
    CofnijPrzekazanie,
    PolecenieRoku,
    RodzajPrzekazania,
    WyborStawki,
    WynikPrzekazania,
    ZapiszPrzekazanie,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Dzień przykładów planu. Stawka 23 % ma wersję od 2024 r., a limity prezentów od 26.08.2026 (patrz moduł).
DZIEN = date(2026, 4, 10)
# Stawki 8 % i 5 % mają wersję od 26.08.2026, więc przykłady 8-19 idą na dzień po tej dacie.
DZIEN_STAWKI = date(2026, 9, 10)


def _cechy(vat: StatusVat) -> Cechy:
    return Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=vat)


def _firma(vat: StatusVat) -> Firma:
    okres = OkresCech(okno=Okno(od=date(2025, 1, 1), do=None), cechy=_cechy(vat))
    return Firma(id="firma-testowa", nazwa="Firma testowa", okresy=(okres,))


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    yield replace(kontekst_testowy(conn), firma=_firma(StatusVat.CZYNNY), przepisy=wczytaj())
    conn.close()


def _zapisz(
    k: Kontekst,
    rodzaj: RodzajPrzekazania = RodzajPrzekazania.TOWAR_CELE_OSOBISTE,
    *,
    dzien: date = DZIEN,
    osoba: str | None = None,
    wartosc: Decimal = Decimal(200),
    cena: Decimal | None = None,
    cel_firmowy: bool = False,
    prawo: bool | None = True,
    probka: bool | None = None,
    pojazd_50: bool = False,
    stawka: WyborStawki = WyborStawki.PODSTAWOWA,
) -> WynikPrzekazania:
    polecenie = ZapiszPrzekazanie(
        rodzaj=rodzaj,
        dzien=dzien,
        opis="Przykład",
        osoba=osoba,
        wartosc=wartosc,
        cena_jednostkowa=cena,
        cel_firmowy=cel_firmowy,
        prawo_do_odliczenia=prawo,
        probka_spelnia_warunki=probka,
        pojazd_50=pojazd_50,
        stawka=stawka,
    )
    return usluga.zapisz_przekazanie(k, polecenie)


def _podatek(wynik: WynikPrzekazania) -> Decimal:
    return wynik.obliczenie.kwota("podatek").wartosc


def _kwoty(k: Kontekst, wpis_id: int) -> dict[str, int]:
    wiersze: list[tuple[str, int]] = k.conn.execute(
        "SELECT pole, kwota_gr FROM vat_wpis_kwota WHERE wpis_id = ?", (wpis_id,)
    ).fetchall()
    return dict(wiersze)


def _wpisow(k: Kontekst) -> int:
    liczba: int = k.conn.execute("SELECT COUNT(*) FROM vat_wpis WHERE rodzaj_zapisu = 'pierwotny'").fetchone()[0]
    return liczba


def _suma_pola(k: Kontekst, pole: str) -> int:
    # Suma po pierwotnych i stornach daje wartość netto, więc cofnięty wpis znika z sumy.
    suma: int = k.conn.execute("SELECT COALESCE(SUM(kwota_gr), 0) FROM vat_wpis_kwota WHERE pole = ?", (pole,)).fetchone()[0]
    return suma


def _vat_prezentu(k: Kontekst, prezent_id: int, pole: str) -> int:
    kwota: int = k.conn.execute(
        "SELECT kw.kwota_gr FROM vat_wpis_kwota kw JOIN vat_wpis w ON w.id = kw.wpis_id "
        "WHERE w.dowod = ? AND w.rodzaj_zapisu = 'pierwotny' AND kw.pole = ?",
        (f"PREZENT-{prezent_id}", pole),
    ).fetchone()[0]
    return kwota


def _suma_roku(k: Kontekst) -> list[tuple[str, Decimal, int]]:
    return [(s.osoba, s.suma_roku, s.liczba) for s in usluga.prezenty(k, PolecenieRoku(rok=2026))]


# 8-01 do 8-03: towary i darowizny.


def test_8_01_towar_na_cele_osobiste_z_odliczeniem_daje_46(k: Kontekst) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.TOWAR_CELE_OSOBISTE, wartosc=Decimal(200))
    assert wynik.wpis_id is not None
    assert _podatek(wynik) == Decimal("46.00")
    assert _kwoty(k, wynik.wpis_id) == {"K_19": 20000, "K_20": 4600}


def test_8_02_towar_bez_prawa_do_odliczenia_nie_podlega_opodatkowaniu(k: Kontekst) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.TOWAR_CELE_OSOBISTE, prawo=False)
    assert wynik.wpis_id is None
    assert _podatek(wynik) == Decimal(0)
    assert _wpisow(k) == 0


def test_8_03_darowizna_200_daje_46(k: Kontekst) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.TOWAR_DAROWIZNA, wartosc=Decimal(200))
    assert _podatek(wynik) == Decimal("46.00")


# 8-04 i 8-05: progi prezentów art. 7 ust. 4. Zależą od faktów `vat.prezent_limit_*`.


@pytest.mark.parametrize(
    ("suma", "opodatkowane"),
    [(Decimal("99.99"), False), (Decimal("100"), False), (Decimal("100.01"), True)],
)
def test_8_04_prezent_z_osoba_prog_100_zl_roku(k: Kontekst, suma: Decimal, opodatkowane: bool) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=suma, cel_firmowy=True)
    if opodatkowane:
        assert wynik.wpis_id is not None
        assert _podatek(wynik) == Decimal("23.00")
    else:
        assert wynik.wpis_id is None


@pytest.mark.parametrize(
    ("cena", "opodatkowane"),
    [(Decimal("19.99"), False), (Decimal("20"), False), (Decimal("20.01"), True)],
)
def test_8_05_prezent_bez_osoby_prog_20_zl_ceny(k: Kontekst, cena: Decimal, opodatkowane: bool) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.PREZENT, wartosc=Decimal(20), cena=cena, cel_firmowy=True)
    if opodatkowane:
        assert _podatek(wynik) == Decimal("4.60")
    else:
        assert wynik.wpis_id is None


def test_8_06_prezent_20_zl_bez_celu_firmowego_jak_darowizna(k: Kontekst) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.PREZENT, wartosc=Decimal(20), cel_firmowy=False)
    assert _podatek(wynik) == Decimal("4.60")


@pytest.mark.parametrize(("probka", "opodatkowane"), [(True, False), (False, True)])
def test_8_07_probka_warunki_spelnione_albo_nie(k: Kontekst, probka: bool, opodatkowane: bool) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.PROBKA, wartosc=Decimal(10), cel_firmowy=True, probka=probka)
    if opodatkowane:
        assert _podatek(wynik) == Decimal("2.30")
    else:
        assert wynik.wpis_id is None


def test_8_08_uzycie_towaru_koszt_100_daje_23(k: Kontekst) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.UZYCIE_TOWARU, wartosc=Decimal(100))
    assert _podatek(wynik) == Decimal("23.00")


def test_8_08_pojazd_z_odliczeniem_50_procent_nie_podlega(k: Kontekst) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.UZYCIE_TOWARU, wartosc=Decimal(100), pojazd_50=True)
    assert wynik.wpis_id is None


def test_8_08_uzycie_towaru_na_cele_firmowe_nie_podlega_opodatkowaniu(k: Kontekst) -> None:
    # Użycie towaru z firmy na cele firmowe nie jest użyciem z art. 8 ust. 2 pkt 1, więc VAT nie trafia do wpisu.
    wynik = _zapisz(k, RodzajPrzekazania.UZYCIE_TOWARU, wartosc=Decimal(1000), cel_firmowy=True)
    assert wynik.wpis_id is None
    assert _podatek(wynik) == Decimal(0)


def test_8_09_usluga_na_cele_osobiste_koszt_100_daje_23(k: Kontekst) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.USLUGA_CELE_OSOBISTE, wartosc=Decimal(100))
    assert _podatek(wynik) == Decimal("23.00")


@pytest.mark.parametrize(("cel_firmowy", "opodatkowane"), [(True, False), (False, True)])
def test_8_10_usluga_inna_zalezy_od_celu_firmowego(k: Kontekst, cel_firmowy: bool, opodatkowane: bool) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.USLUGA_INNA, wartosc=Decimal(100), cel_firmowy=cel_firmowy)
    if opodatkowane:
        assert _podatek(wynik) == Decimal("23.00")
    else:
        assert wynik.wpis_id is None


@pytest.mark.parametrize(("wartosc", "podatek"), [(Decimal("10.02"), Decimal("2.30")), (Decimal("10.03"), Decimal("2.31"))])
def test_8_11_zaokraglenie_do_grosza(k: Kontekst, wartosc: Decimal, podatek: Decimal) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.TOWAR_DAROWIZNA, wartosc=wartosc)
    assert _podatek(wynik) == podatek


def test_8_12_brak_odpowiedzi_o_odliczeniu_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, RodzajPrzekazania.TOWAR_CELE_OSOBISTE, prawo=None)
    assert blad.value.kod == "vat.przekazanie_brak_odliczenia"


def test_8_13_prezent_bez_osoby_i_ceny_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, RodzajPrzekazania.PREZENT, cel_firmowy=True)
    assert blad.value.kod == "vat.prezent_brak_ceny"


def test_8_14_probka_bez_odpowiedzi_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, RodzajPrzekazania.PROBKA, wartosc=Decimal(10), cel_firmowy=True, probka=None)
    assert blad.value.kod == "vat.probka_brak_odpowiedzi"


def test_8_15_wartosc_zero_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, RodzajPrzekazania.TOWAR_CELE_OSOBISTE, wartosc=Decimal(0))
    assert blad.value.kod == "vat.przekazanie_kwota"


def test_8_16_towar_z_dnia_2_01_2025_daje_46(k: Kontekst) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.TOWAR_CELE_OSOBISTE, dzien=date(2025, 1, 2), wartosc=Decimal(200))
    assert _podatek(wynik) == Decimal("46.00")


# 8-17 do 8-25: suma roku prezentów osoby, cofnięcia i poprawki.


def test_8_17_drugi_prezent_przekracza_100_i_pierwszy_dostaje_wpis(k: Kontekst) -> None:
    pierwszy = _zapisz(
        k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(60), cel_firmowy=True, dzien=date(2026, 3, 10)
    )
    assert pierwszy.wpis_id is None
    drugi = _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(50), cel_firmowy=True)
    assert drugi.wpis_id is not None
    assert _podatek(drugi) == Decimal("11.50")
    assert drugi.do_poprawy == (pierwszy.prezent_id,)
    assert _vat_prezentu(k, pierwszy.prezent_id, "K_20") == 1380


def test_8_18_cofniecie_drugiego_zdejmuje_vat_z_pierwszego(k: Kontekst) -> None:
    pierwszy = _zapisz(
        k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(60), cel_firmowy=True, dzien=date(2026, 3, 10)
    )
    drugi = _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(50), cel_firmowy=True)
    assert drugi.prezent_id is not None
    assert pierwszy.prezent_id is not None

    wynik = usluga.cofnij_przekazanie(k, CofnijPrzekazanie(prezent_id=drugi.prezent_id, wpis_id=None, powod="Błąd"))

    assert wynik.zdjeto_vat == (pierwszy.prezent_id,)
    assert _suma_roku(k) == [("Anna", Decimal(60), 1)]
    poprawka: list[tuple[int | None]] = k.conn.execute(
        "SELECT vat_wpis_id FROM vat_prezent WHERE koryguje_id = ? AND rodzaj_zapisu = 'poprawka'",
        (pierwszy.prezent_id,),
    ).fetchall()
    assert poprawka == [(None,)]


def test_8_19_darowizna_8_i_5_procent(k: Kontekst) -> None:
    osma = _zapisz(
        k, RodzajPrzekazania.TOWAR_DAROWIZNA, wartosc=Decimal(200), stawka=WyborStawki.OBNIZONA, dzien=DZIEN_STAWKI
    )
    piata = _zapisz(
        k, RodzajPrzekazania.TOWAR_DAROWIZNA, wartosc=Decimal(200), stawka=WyborStawki.OBNIZONA_DRUGA, dzien=DZIEN_STAWKI
    )
    assert osma.wpis_id is not None and piata.wpis_id is not None
    assert _kwoty(k, osma.wpis_id) == {"K_17": 20000, "K_18": 1600}
    assert _kwoty(k, piata.wpis_id) == {"K_15": 20000, "K_16": 1000}


def test_8_20_trzeci_prezent_dostaje_wpis_i_poprawki_brak(k: Kontekst) -> None:
    _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(60), cel_firmowy=True, dzien=date(2026, 3, 10))
    _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(50), cel_firmowy=True)
    trzeci = _zapisz(
        k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(30), cel_firmowy=True, dzien=date(2026, 5, 11)
    )
    assert _podatek(trzeci) == Decimal("6.90")
    assert trzeci.do_poprawy == ()
    # Podatek roku to 13,80 + 11,50 + 6,90.
    assert _suma_pola(k, "K_20") == 3220


def test_8_21_cofniecie_drugiego_zdejmuje_vat_z_pierwszego_i_trzeciego(k: Kontekst) -> None:
    pierwszy = _zapisz(
        k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(60), cel_firmowy=True, dzien=date(2026, 3, 10)
    )
    drugi = _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(50), cel_firmowy=True)
    trzeci = _zapisz(
        k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(30), cel_firmowy=True, dzien=date(2026, 5, 11)
    )
    assert drugi.prezent_id is not None and pierwszy.prezent_id is not None and trzeci.prezent_id is not None

    wynik = usluga.cofnij_przekazanie(k, CofnijPrzekazanie(prezent_id=drugi.prezent_id, wpis_id=None, powod="Błąd"))

    assert wynik.zdjeto_vat == (pierwszy.prezent_id, trzeci.prezent_id)
    assert _suma_pola(k, "K_20") == 0


def test_8_22_cofniecie_trzeciego_zostawia_vat_pierwszego_i_drugiego(k: Kontekst) -> None:
    _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(60), cel_firmowy=True, dzien=date(2026, 3, 10))
    _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(50), cel_firmowy=True)
    trzeci = _zapisz(
        k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(30), cel_firmowy=True, dzien=date(2026, 5, 11)
    )
    assert trzeci.prezent_id is not None

    wynik = usluga.cofnij_przekazanie(k, CofnijPrzekazanie(prezent_id=trzeci.prezent_id, wpis_id=None, powod="Błąd"))

    assert wynik.zdjeto_vat == ()
    assert _suma_pola(k, "K_20") == 2530


def test_8_23_cofniecie_darowizny_po_wpis_id_wystornowuje_wpis(k: Kontekst) -> None:
    wynik = _zapisz(k, RodzajPrzekazania.TOWAR_DAROWIZNA, wartosc=Decimal(200))
    assert wynik.wpis_id is not None

    usluga.cofnij_przekazanie(k, CofnijPrzekazanie(prezent_id=None, wpis_id=wynik.wpis_id, powod="Błąd"))

    storno: int = k.conn.execute(
        "SELECT COUNT(*) FROM vat_wpis WHERE koryguje_id = ? AND rodzaj_zapisu = 'storno'", (wynik.wpis_id,)
    ).fetchone()[0]
    assert storno == 1


def test_8_24_cofniecie_bez_wskazania_albo_z_dwoma_polami_to_odmowa(k: Kontekst) -> None:
    for prezent_id, wpis_id in ((None, None), (1, 5)):
        with pytest.raises(Odmowa) as blad:
            usluga.cofnij_przekazanie(k, CofnijPrzekazanie(prezent_id=prezent_id, wpis_id=wpis_id, powod="x"))
        assert blad.value.kod == "vat.przekazanie_wskazanie"


def test_8_24_wpis_prezentu_to_odmowa_przez_prezent(k: Kontekst) -> None:
    # 110 zł przekracza limit 100 zł, więc prezent dostaje wpis VAT i wpis należy do prezentu.
    prezent = _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(110), cel_firmowy=True)
    assert prezent.wpis_id is not None
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_przekazanie(k, CofnijPrzekazanie(prezent_id=None, wpis_id=prezent.wpis_id, powod="x"))
    assert blad.value.kod == "vat.przekazanie_to_prezent"


def test_8_25_pierwszy_bez_prawa_do_odliczenia_nie_dostaje_vat(k: Kontekst) -> None:
    pierwszy = _zapisz(
        k,
        RodzajPrzekazania.PREZENT,
        osoba="Anna",
        wartosc=Decimal(60),
        cel_firmowy=True,
        prawo=False,
        dzien=date(2026, 3, 10),
    )
    assert pierwszy.wpis_id is None
    drugi = _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(50), cel_firmowy=True)
    assert _podatek(drugi) == Decimal("11.50")
    assert drugi.do_poprawy == ()


# Pozostałe zasady: zwolniony podatnik, podgląd bez zapisu, lista sum.


def test_zwolniona_firma_nie_nalicza_podatku_od_przekazania(k: Kontekst) -> None:
    zwolniona = replace(k, firma=_firma(StatusVat.ZWOLNIONY))
    with pytest.raises(Odmowa) as blad:
        _zapisz(zwolniona, RodzajPrzekazania.TOWAR_CELE_OSOBISTE, wartosc=Decimal(200))
    assert blad.value.kod == "vat.przekazanie_zwolniony"


def test_podglad_zapisu_nic_nie_zapisuje(k: Kontekst) -> None:
    przed = _wpisow(k)
    podglad = usluga.podglad_zapisu(
        k,
        ZapiszPrzekazanie(
            rodzaj=RodzajPrzekazania.TOWAR_CELE_OSOBISTE,
            dzien=DZIEN,
            opis="Przykład",
            osoba=None,
            wartosc=Decimal(200),
            cena_jednostkowa=None,
            cel_firmowy=False,
            prawo_do_odliczenia=True,
            probka_spelnia_warunki=None,
            pojazd_50=False,
            stawka=WyborStawki.PODSTAWOWA,
        ),
    )
    assert podglad.podatek == Decimal("46.00")
    assert _wpisow(k) == przed


def test_suma_prezentow_osoby_liczy_czynne_prezenty_roku(k: Kontekst) -> None:
    _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(20), cel_firmowy=True, prawo=False)
    _zapisz(k, RodzajPrzekazania.PREZENT, osoba="Anna", wartosc=Decimal(30), cel_firmowy=True)
    assert _suma_roku(k) == [("Anna", Decimal(50), 2)]
