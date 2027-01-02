"""Termomodernizacja i zabytki (art. 26h i 26hb ustawy o PIT): przykłady T1 do T19, Z1 do Z16 i O12, O13, O14, O16, O24.

Oczekiwane wartości są przepisane z tabel przykładów planu N02-ryczalt-ulgi-4z4, nie są liczone funkcją testowaną.
Odliczenie z historii (O12, O13, O15) liczy dopiero policz_ulge w N02-4-7, więc tu sprawdzam stan reguły bez historii.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_ulgi, usluga_ulgi_firmy
from eliczydlo.moduly.pit.dane_ulgi import Ulga
from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    DaneDoliczeniaTermo,
    DaneDoliczeniaZabytki,
    DaneTermo,
    DaneZabytki,
    KwotyDoliczeniaTermo,
    KwotyZwrotuZabytku,
    OdliczonoWRoku,
    PozycjaDoliczeniaTermo,
    ResztaUlgiZLat,
    RodzajZabytku,
    WczesniejszeUlgi,
    WydatekTermo,
    WydatekZabytek,
    ZgloszenieDoliczeniaTermo,
    ZgloszenieDoliczeniaZabytki,
    ZgloszenieTermo,
    ZgloszenieZabytki,
    ZwrotZabytku,
)
from eliczydlo.moduly.pit.operacje_ulgi_firmy import OPERACJE_ZGLOSZEN_ULG
from eliczydlo.moduly.pit.reguly_ulgi_domy import (
    DOLICZENIE_TERMOMODERNIZACJA,
    DOLICZENIE_ZABYTKI,
    ULGA_TERMOMODERNIZACJA,
    ULGA_ZABYTKI,
)
from eliczydlo.moduly.pit.usluga_ulgi_firmy import StanTermo, stan_termo
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Liczone na koniec 2026 roku, kiedy obowiązuje stan z DU/2026/592.
DZIEN = date(2026, 12, 31)
# Zabytki i doliczenia z przykładów Z2 do Z16 składa się w 2027 roku.
DZIEN_2027 = date(2027, 12, 31)

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_CIT = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _d(rok: int) -> date:
    return date(rok, 12, 31)


def _poz(
    koniec: date, wydatki: str, vat: str = "0", dofinansowanie: str = "0", ujete: str = "0"
) -> WydatekTermo:
    return WydatekTermo(
        koniec_roku_pierwszego_wydatku=koniec,
        wydatki=Decimal(wydatki),
        vat_odliczony=Decimal(vat),
        dofinansowanie_i_zwroty=Decimal(dofinansowanie),
        ujete_gdzie_indziej=Decimal(ujete),
    )


def _termo(
    *pozycje: WydatekTermo,
    zgloszono: str = "0",
    dochod: str = "100000",
    reszty: tuple[ResztaUlgiZLat, ...] = (),
) -> DaneTermo:
    return DaneTermo(
        pozycje=pozycje,
        zgloszono_wczesniej=Decimal(zgloszono),
        dochod_dostepny=Decimal(dochod),
        dochod_z_dzialalnosci=Decimal(dochod),
        reszty=reszty,
    )


def _reszta(koniec: date, kwota: str) -> ResztaUlgiZLat:
    return ResztaUlgiZLat(koniec_roku_liczenia=koniec, kwota=Decimal(kwota))


def _licz_termo(przepisy: Przepisy, dane: DaneTermo, *, cechy: Cechy = JDG_SKALA, dzien: date = DZIEN) -> Obliczenie:
    return policz(ULGA_TERMOMODERNIZACJA, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


# T1 do T3: limit 53 000 zł i wyłączenia z wydatków (art. 26h ust. 2, 4 i 5).
@pytest.mark.parametrize(
    ("dane", "odliczenie"),
    [
        pytest.param(_termo(_poz(_d(2026), "60000")), "53000", id="T1"),
        pytest.param(
            _termo(_poz(_d(2026), "30000", vat="2000", dofinansowanie="8000", ujete="1000")), "19000", id="T2"
        ),
        pytest.param(_termo(_poz(_d(2026), "20000"), zgloszono="40000"), "13000", id="T3"),
    ],
)
def test_przyklady_limit_i_wylaczenia(przepisy: Przepisy, dane: DaneTermo, odliczenie: str) -> None:
    assert _licz_termo(przepisy, dane).kwota("odliczenie").wartosc == Decimal(odliczenie)


# T4: dochód 30 000 nie pokrywa 50 000, więc 20 000 idzie na kolejne lata, a zapis to cała kwota roku.
def test_t4_dochod_nizszy_zostawia_reszte(przepisy: Przepisy) -> None:
    wynik = _licz_termo(przepisy, _termo(_poz(_d(2026), "50000"), dochod="30000"))
    assert wynik.kwota("odliczenie").wartosc == Decimal("30000")
    assert wynik.kwota("reszta_roku.0").wartosc == Decimal("20000")
    assert wynik.kwota("do_zapisu.0").wartosc == Decimal("50000")


# T5: reszta z 2020 roku (pierwszy wydatek) biegnie 6 lat do 31.12.2026 włącznie, więc się odlicza.
def test_t5_reszta_w_terminie(przepisy: Przepisy) -> None:
    wynik = _licz_termo(przepisy, _termo(reszty=(_reszta(_d(2020), "5000"),)))
    assert wynik.kwota("odliczenie_reszty.0").wartosc == Decimal("5000")


# T6: ta sama reszta z 2019 roku wygasła 31.12.2025, więc przepada bez odmowy.
def test_t6_reszta_po_terminie_przepada(przepisy: Przepisy) -> None:
    wynik = _licz_termo(przepisy, _termo(reszty=(_reszta(_d(2019), "5000"),)))
    assert wynik.kwota("odliczenie_reszty.0").wartosc == Decimal("0")
    assert wynik.kwota("odliczenie").wartosc == Decimal("0")


# T7: na ryczałcie termomodernizacja się odlicza, bo art. 11 ust. 1 i 2 ustawy o ryczałcie jej nie wyklucza.
def test_t7_ryczalt_odlicza(przepisy: Przepisy) -> None:
    wynik = _licz_termo(przepisy, _termo(_poz(_d(2026), "10000")), cechy=JDG_RYCZALT)
    assert wynik.kwota("odliczenie").wartosc == Decimal("10000")


# T8: dwa przedsięwzięcia razem wyczerpują limit 53 000 zł, starsze dostaje pierwsze.
def test_t8_dwie_pozycje_razem_53000(przepisy: Przepisy) -> None:
    dane = _termo(_poz(_d(2025), "40000"), _poz(_d(2026), "20000"), dochod="200000")
    wynik = _licz_termo(przepisy, dane)
    assert wynik.kwota("odliczenie").wartosc == Decimal("53000")
    assert wynik.kwota("do_zapisu.0").wartosc == Decimal("40000")
    assert wynik.kwota("do_zapisu.1").wartosc == Decimal("13000")


# T9 i T10: ulga osobista odmawia spółce z o.o. i spółce cywilnej z kodami z tabeli.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(SPOLKA_CIT, "pit.ulga_nie_dla_spolki", id="T9"),
        pytest.param(SPOLKA_CYWILNA, "pit.ulga_u_wspolnika", id="T10"),
    ],
)
def test_t9_t10_spolki_odmawiaja(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_termo(przepisy, _termo(_poz(_d(2026), "10000")), cechy=cechy)
    assert blad.value.kod == kod


def _kwota(
    koniec: date,
    *,
    zwrot: str = "0",
    odliczenia: tuple[tuple[int, str], ...] = ((2025, "30000"),),
    doliczono: str = "0",
    dzien: date | None = None,
) -> KwotyDoliczeniaTermo:
    suma = sum(Decimal(kwota) for _, kwota in odliczenia)
    return KwotyDoliczeniaTermo(
        koniec_roku_pierwszego_wydatku=koniec,
        zwrot_w_roku=Decimal(zwrot),
        dzien_zakonczenia=dzien,
        odliczono=suma,
        doliczono_wczesniej=Decimal(doliczono),
        odliczenia=tuple(OdliczonoWRoku(rok=rok, kwota=Decimal(kwota)) for rok, kwota in odliczenia),
    )


def _doliczenie_termo(
    przepisy: Przepisy, *pozycje: KwotyDoliczeniaTermo, cechy: Cechy = JDG_SKALA, dzien: date = DZIEN
) -> Obliczenie:
    dane = DaneDoliczeniaTermo(pozycje=pozycje)
    return policz(DOLICZENIE_TERMOMODERNIZACJA, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


# T11 do T18 i O12, O13, O24: doliczenie do dochodu (art. 26h ust. 8 i 9). Termin to 31.12 roku pierwszego wydatku
# plus 3 lata: przedsięwzięcie z 2023 roku kończy się 31.12.2026, z 2024 roku 31.12.2027.
@pytest.mark.parametrize(
    ("pozycje", "doliczenie", "termin", "zwrot"),
    [
        pytest.param([_kwota(_d(2023))], "30000", "30000", "0", id="T11"),
        pytest.param([_kwota(_d(2023), dzien=_d(2026))], "0", "0", "0", id="T12"),
        pytest.param([_kwota(_d(2023), dzien=date(2027, 1, 1))], "30000", "30000", "0", id="T13"),
        pytest.param([_kwota(_d(2023), dzien=date(2026, 12, 30))], "0", "0", "0", id="T14"),
        pytest.param([_kwota(_d(2024), zwrot="4000")], "4000", "0", "4000", id="T15"),
        pytest.param([_kwota(_d(2023), doliczono="4000")], "26000", "26000", "0", id="T16"),
        pytest.param([_kwota(_d(2024), zwrot="4000", doliczono="4000")], "4000", "0", "4000", id="T17"),
        pytest.param([_kwota(_d(2023), zwrot="0")], "30000", "30000", "0", id="O12"),
        pytest.param([_kwota(_d(2023), dzien=date(2026, 12, 1))], "0", "0", "0", id="O13-doliczenie"),
    ],
)
def test_doliczenie_termo_przyklady(
    przepisy: Przepisy, pozycje: list[KwotyDoliczeniaTermo], doliczenie: str, termin: str, zwrot: str
) -> None:
    wynik = _doliczenie_termo(przepisy, *pozycje)
    assert wynik.kwota("doliczenie").wartosc == Decimal(doliczenie)
    assert wynik.kwota("doliczenie_termin").wartosc == Decimal(termin)
    assert wynik.kwota("doliczenie_zwrot").wartosc == Decimal(zwrot)


# T15: zwrot 4 000 z roku 2025 wraca w całości do roku odliczenia, klucz `doliczenie_rok.2025.zwrot`.
def test_t15_klucz_roku_odliczenia(przepisy: Przepisy) -> None:
    wynik = _doliczenie_termo(przepisy, _kwota(_d(2024), zwrot="4000"))
    assert wynik.kwota("doliczenie_rok.2025.zwrot").wartosc == Decimal("4000")


# T18: przy ryczałcie doliczenie zwrotu liczy się tak samo.
def test_t18_doliczenie_ryczalt(przepisy: Przepisy) -> None:
    wynik = _doliczenie_termo(przepisy, _kwota(_d(2024), zwrot="4000"), cechy=JDG_RYCZALT)
    assert wynik.kwota("doliczenie").wartosc == Decimal("4000")


# T19: z 2024 zostaje 6 000 (10 000 odliczono w 2024, 4 000 doliczono wcześniej), z 2025 reszta 2 000 ze zwrotu 8 000.
def test_t19_podzial_zwrotu_na_lata(przepisy: Przepisy) -> None:
    pozycja = _kwota(
        _d(2024), zwrot="8000", odliczenia=((2024, "10000"), (2025, "20000")), doliczono="4000"
    )
    wynik = _doliczenie_termo(przepisy, pozycja)
    assert wynik.kwota("doliczenie").wartosc == Decimal("8000")
    assert wynik.kwota("doliczenie_rok.2024.zwrot").wartosc == Decimal("6000")
    assert wynik.kwota("doliczenie_rok.2025.zwrot").wartosc == Decimal("2000")


# O24: dwa zwroty po 4 000, w 2026 i 2027 roku, pierwszy wydatek 2025, odliczono 30 000 w 2025 roku.
def test_o24_dwa_zwroty_po_4000(przepisy: Przepisy) -> None:
    w_2026 = _doliczenie_termo(przepisy, _kwota(_d(2025), zwrot="4000"), dzien=DZIEN)
    w_2027 = _doliczenie_termo(
        przepisy, _kwota(_d(2025), zwrot="4000", doliczono="4000"), dzien=DZIEN_2027
    )
    assert w_2026.kwota("doliczenie").wartosc == Decimal("4000")
    assert w_2027.kwota("doliczenie").wartosc == Decimal("4000")


# Zabytki: ulga z art. 26hb. Pozycja wchodzi, gdy właściciel, a przy pracach także pozwolenie i zaświadczenie.
def _zabytek(
    rodzaj: RodzajZabytku = RodzajZabytku.PRACE,
    wydatki: str = "40000",
    *,
    pozwolenie: bool | None = True,
    zaswiadczenie: date | None = date(2027, 4, 30),
    wlasciciel: bool = True,
) -> WydatekZabytek:
    return WydatekZabytek(
        rodzaj=rodzaj,
        wydatki=Decimal(wydatki),
        vat_odliczony=Decimal("0"),
        wylaczone=Decimal("0"),
        wlasciciel_w_dniu_wydatku=wlasciciel,
        pozwolenie=pozwolenie,
        dzien_zaswiadczenia=zaswiadczenie,
    )


def _zabytki(*pozycje: WydatekZabytek, dochod: str = "100000") -> DaneZabytki:
    return DaneZabytki(
        dzien_zlozenia_zeznania=date(2027, 4, 30),
        pozycje=pozycje,
        dochod_dostepny=Decimal(dochod),
        dochod_z_dzialalnosci=Decimal(dochod),
        reszty=(),
    )


def _licz_zabytki(
    przepisy: Przepisy, dane: DaneZabytki, *, cechy: Cechy = JDG_SKALA, dzien: date = DZIEN_2027
) -> Obliczenie:
    return policz(ULGA_ZABYTKI, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


# Z1 do Z10: 50 % wydatków (art. 26hb ust. 4), pozwolenie i zaświadczenie (ust. 2 pkt 2 i ust. 7 pkt 2).
@pytest.mark.parametrize(
    ("dane", "odliczenie"),
    [
        pytest.param(
            _zabytki(_zabytek(RodzajZabytku.FUNDUSZ_REMONTOWY, "6000", pozwolenie=None, zaswiadczenie=None)),
            "3000",
            id="Z1",
        ),
        pytest.param(_zabytki(_zabytek()), "20000", id="Z2"),
        pytest.param(_zabytki(_zabytek(zaswiadczenie=date(2027, 4, 29))), "20000", id="Z3"),
        pytest.param(_zabytki(_zabytek(zaswiadczenie=date(2027, 5, 1))), "0", id="Z4"),
        pytest.param(_zabytki(_zabytek(zaswiadczenie=None)), "0", id="Z5"),
        pytest.param(_zabytki(_zabytek(pozwolenie=False)), "0", id="Z6"),
        pytest.param(_zabytki(_zabytek(wlasciciel=False)), "0", id="Z7"),
        pytest.param(_zabytki(_zabytek(), dochod="12000"), "12000", id="Z8"),
        pytest.param(
            _zabytki(_zabytek(RodzajZabytku.FUNDUSZ_REMONTOWY, "100.01", pozwolenie=None, zaswiadczenie=None)),
            "50.01",
            id="Z10",
        ),
    ],
)
def test_zabytki_przyklady(przepisy: Przepisy, dane: DaneZabytki, odliczenie: str) -> None:
    assert _licz_zabytki(przepisy, dane).kwota("odliczenie").wartosc == Decimal(odliczenie)


# Z8: dochód 12 000 nie pokrywa kwoty roku 20 000, więc reszta 8 000 idzie na kolejne lata, a zapis to 20 000.
def test_z8_reszta_i_zapis(przepisy: Przepisy) -> None:
    wynik = _licz_zabytki(przepisy, _zabytki(_zabytek(), dochod="12000"))
    assert wynik.kwota("reszta_roku.0").wartosc == Decimal("8000")
    assert wynik.kwota("do_zapisu.0").wartosc == Decimal("20000")


# Z9: ryczałt nie wyklucza ulgi na zabytek, bo art. 11 ust. 1 i 2 ustawy o ryczałcie jej nie zabrania.
def test_z9_ryczalt_odlicza(przepisy: Przepisy) -> None:
    wynik = _licz_zabytki(
        przepisy,
        _zabytki(_zabytek(RodzajZabytku.FUNDUSZ_REMONTOWY, "6000", pozwolenie=None, zaswiadczenie=None)),
        cechy=JDG_RYCZALT,
    )
    assert wynik.kwota("odliczenie").wartosc == Decimal("3000")


def _zwrot(zwrot: str, odliczono: str, doliczono: str = "0", rok: int = 2026) -> KwotyZwrotuZabytku:
    return KwotyZwrotuZabytku(
        rok_odliczenia=rok,
        zwrot_wydatkow=Decimal(zwrot),
        odliczono=Decimal(odliczono),
        doliczono_wczesniej=Decimal(doliczono),
    )


def _doliczenie_zabytki(
    przepisy: Przepisy, *pozycje: KwotyZwrotuZabytku, cechy: Cechy = JDG_SKALA
) -> Obliczenie:
    dane = DaneDoliczeniaZabytki(pozycje=pozycje)
    return policz(DOLICZENIE_ZABYTKI, dane, cechy=cechy, na_dzien=DZIEN_2027, przepisy=przepisy)


# Z11 do Z16: doliczenie (art. 26hb ust. 10), połowa zwrotu nie więcej niż pozostało do doliczenia.
@pytest.mark.parametrize(
    ("pozycje", "kwota", "cechy"),
    [
        pytest.param([_zwrot("10000", "20000")], "5000", JDG_SKALA, id="Z11"),
        pytest.param([_zwrot("50000", "20000")], "20000", JDG_SKALA, id="Z12"),
        pytest.param([_zwrot("10000", "20000", doliczono="18000")], "2000", JDG_SKALA, id="Z13"),
        pytest.param([_zwrot("100.01", "20000")], "50.01", JDG_SKALA, id="Z14"),
        pytest.param([_zwrot("2000", "5000", rok=2025), _zwrot("4000", "1000")], "2000", JDG_SKALA, id="Z15"),
        pytest.param([_zwrot("10000", "20000")], "5000", JDG_RYCZALT, id="Z16"),
    ],
)
def test_doliczenie_zabytki_przyklady(
    przepisy: Przepisy, pozycje: list[KwotyZwrotuZabytku], kwota: str, cechy: Cechy
) -> None:
    assert _doliczenie_zabytki(przepisy, *pozycje, cechy=cechy).kwota("doliczenie").wartosc == Decimal(kwota)


# Z15: doliczenie rozbite na lata odliczenia, 1 000 z roku 2025 i 1 000 z roku 2026.
def test_z15_klucze_lat(przepisy: Przepisy) -> None:
    wynik = _doliczenie_zabytki(przepisy, _zwrot("2000", "5000", rok=2025), _zwrot("4000", "1000"))
    assert wynik.kwota("doliczenie_rok.2025.zwrot").wartosc == Decimal("1000")
    assert wynik.kwota("doliczenie_rok.2026.zwrot").wartosc == Decimal("1000")


# Zabytki odmawiają spółce cywilnej tak samo jak termomodernizacja.
def test_zabytki_spolka_cywilna_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_zabytki(przepisy, _zabytki(_zabytek()), cechy=SPOLKA_CYWILNA)
    assert blad.value.kod == "pit.ulga_u_wspolnika"


def test_wybory_sa_zarejestrowane() -> None:
    klucze = {w.klucz for w in (ULGA_TERMOMODERNIZACJA, DOLICZENIE_TERMOMODERNIZACJA, ULGA_ZABYTKI, DOLICZENIE_ZABYTKI)}
    assert klucze == {
        "pit.ulga_termomodernizacja",
        "pit.doliczenie_termomodernizacja",
        "pit.ulga_zabytki",
        "pit.doliczenie_zabytki",
    }


def test_operacje_zglosen_termo_i_zabytkow_sa_w_spisie() -> None:
    klucze = {operacja.klucz for operacja in OPERACJE_ZGLOSZEN_ULG}
    assert {
        "pit.ulga_termo_zglos",
        "pit.doliczenie_termo_zglos",
        "pit.ulga_zabytki_zglos",
        "pit.doliczenie_zabytki_zglos",
    } <= klucze


# Usługa: kontrola pól, historia ulgi i stan przedsięwzięcia z bazą SQLite.
@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "domy.sqlite")
    # Osoby testowe nie mają wierszy w tabeli osoba, więc klucz obcy tylko zapisuje numer.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2020-01-01', '')")
    conn.commit()
    katalog = tmp_path / "pliki"
    katalog.mkdir()
    cechy = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    # Stan przedsięwzięcia czyta termin z prawdziwych przepisów, a testowe nie mają tego faktu.
    yield replace(kontekst_testowy(conn), katalog_plikow=katalog, firma=firma, przepisy=przepisy)
    conn.close()


def _zgloszenie_termo(
    wczesniejsze: WczesniejszeUlgi = WczesniejszeUlgi.NIE_BYLO, pozycje: tuple[WydatekTermo, ...] | None = None
) -> ZgloszenieTermo:
    return ZgloszenieTermo(
        rok=2026,
        wspolnik_id=None,
        wczesniejsze=wczesniejsze,
        pozycje=(_poz(_d(2026), "60000"),) if pozycje is None else pozycje,
    )


# O16: zgłoszenie z odpowiedzią WPISANE bez historii odmawia, a z historią przechodzi.
def test_o16_wpisane_bez_historii_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _zgloszenie_termo(WczesniejszeUlgi.WPISANE))
    assert blad.value.kod == "pit.ulga_brak_historii"
    assert blad.value.pole == "wczesniejsze"


def test_wpisane_z_historia_przechodzi(k: Kontekst) -> None:
    usluga_ulgi.zapisz_kwote_ulgi(k, Ulga.TERMOMODERNIZACJA, 2023, 2023, None, Decimal("50000"))
    assert usluga_ulgi_firmy.zglos_ulge(k, _zgloszenie_termo(WczesniejszeUlgi.WPISANE)).id > 0


def test_nie_bylo_nie_wymaga_historii(k: Kontekst) -> None:
    assert usluga_ulgi_firmy.zglos_ulge(k, _zgloszenie_termo()).id > 0


def test_termo_powtorzony_rok_odmawia(k: Kontekst) -> None:
    zgloszenie = _zgloszenie_termo(pozycje=(_poz(_d(2026), "1000"), _poz(_d(2026), "2000")))
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, zgloszenie)
    assert blad.value.kod == "pit.termo_powtorzony_rok"
    assert blad.value.pole == "pozycje.1.koniec_roku_pierwszego_wydatku"


def test_termo_zly_dzien_roku_odmawia(k: Kontekst) -> None:
    zgloszenie = _zgloszenie_termo(pozycje=(_poz(date(2026, 12, 30), "1000"),))
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, zgloszenie)
    assert blad.value.kod == "pit.termo_zly_dzien_roku"


def test_termo_ujemny_wydatek_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _zgloszenie_termo(pozycje=(_poz(_d(2026), "-1"),)))
    assert blad.value.kod == "pit.ulga_kwota_ujemna"
    assert blad.value.pole == "pozycje.0.wydatki"


def test_doliczenie_termo_brak_dnia_odmawia(k: Kontekst) -> None:
    zgloszenie = ZgloszenieDoliczeniaTermo(
        rok=2026,
        wspolnik_id=None,
        wczesniejsze=WczesniejszeUlgi.NIE_BYLO,
        pozycje=(PozycjaDoliczeniaTermo(_d(2023), Decimal("0"), False, None, Decimal("0")),),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, zgloszenie)
    assert blad.value.kod == "pit.termo_brak_dnia"


def test_zabytek_brak_pozwolenia_odmawia(k: Kontekst) -> None:
    zgloszenie = ZgloszenieZabytki(
        rok=2027, wspolnik_id=None, dzien_zlozenia_zeznania=date(2027, 4, 30), pozycje=(_zabytek(pozwolenie=None),)
    )
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, zgloszenie)
    assert blad.value.kod == "pit.zabytek_brak_pozwolenia"
    assert blad.value.pole == "pozycje.0.pozwolenie"


def test_zgloszenie_zabytkow_przechodzi(k: Kontekst) -> None:
    zgloszenie = ZgloszenieZabytki(
        rok=2027, wspolnik_id=None, dzien_zlozenia_zeznania=date(2027, 4, 30), pozycje=(_zabytek(),)
    )
    assert usluga_ulgi_firmy.zglos_ulge(k, zgloszenie).id > 0


def test_doliczenie_zabytki_przechodzi(k: Kontekst) -> None:
    zgloszenie = ZgloszenieDoliczeniaZabytki(
        rok=2027,
        wspolnik_id=None,
        wczesniejsze=WczesniejszeUlgi.NIE_BYLO,
        pozycje=(
            ZwrotZabytku(rok_odliczenia=2026, zwrot_wydatkow=Decimal("10000"), doliczono_poza_programem=Decimal("0")),
        ),
    )
    assert usluga_ulgi_firmy.zglos_ulge(k, zgloszenie).id > 0


def _doliczenie_po_termo(rok: int, koniec: date, dzien: date | None) -> ZgloszenieDoliczeniaTermo:
    return ZgloszenieDoliczeniaTermo(
        rok=rok,
        wspolnik_id=None,
        wczesniejsze=WczesniejszeUlgi.NIE_BYLO,
        pozycje=(
            PozycjaDoliczeniaTermo(
                koniec_roku_pierwszego_wydatku=koniec,
                zwrot_w_roku=Decimal("0"),
                prace_trwaja=dzien is None,
                dzien_zakonczenia=dzien,
                doliczono_poza_programem=Decimal("0"),
            ),
        ),
    )


def test_stan_w_toku_przed_rokiem_terminu(k: Kontekst) -> None:
    # Przedsięwzięcie z 2024 roku ma termin 31.12.2027, więc zeznanie za 2026 rok jest w toku.
    assert stan_termo(k, _d(2024), 2026, None) is StanTermo.W_TOKU


# O14: bez zgłoszenia z roku terminu i przy terminie po 1.04.2026 stan jest nieznany, caller odmawia.
def test_o14_brak_odpowiedzi_bez_pozycji(k: Kontekst) -> None:
    assert stan_termo(k, _d(2023), 2026, None) is StanTermo.BRAK_ODPOWIEDZI


def test_stan_w_terminie_z_doliczenia_roku_terminu(k: Kontekst) -> None:
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_po_termo(2026, _d(2023), _d(2026)))
    assert stan_termo(k, _d(2023), 2026, None) is StanTermo.W_TERMINIE


def test_stan_po_terminie_z_doliczenia_roku_terminu(k: Kontekst) -> None:
    usluga_ulgi_firmy.zglos_ulge(k, _doliczenie_po_termo(2026, _d(2023), date(2027, 1, 1)))
    assert stan_termo(k, _d(2023), 2026, None) is StanTermo.PO_TERMINIE


def test_stan_termin_przed_regula_zostaje_w_terminie(k: Kontekst) -> None:
    # Termin 31.12.2025 jest przed 1.04.2026, więc brak wpisu znaczy zakończenie w terminie.
    assert stan_termo(k, _d(2022), 2026, None) is StanTermo.W_TERMINIE
