"""Reguła `pit.odliczenia_od_dochodu`: składki na związki, ulga na internet i darowizny, w tym krew."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_odliczenia import DaneOdliczen, DarowiznaRoku, RodzajDarowizny
from eliczydlo.moduly.pit.podstawy import (
    DU_2026_1541_ART_5_2,
    PIT_26_1_2C,
    PIT_26_1_6A,
    PIT_26_5,
    RYCZALT_11_1,
)
from eliczydlo.moduly.pit.reguly_odliczenia import ODLICZENIA_OD_DOCHODU
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie

_PODSTAWA_KREW_REKOMPENSATY = Podstawa("DU/2017/235", "§ 3 pkt 1 lit. a")

# Wartości z ustawy o PIT, DU/2026/592 i DU/2026/1541: związki 840 zł, internet 760 zł do 31.12.2026, 6 % dochodu,
# rekompensata 130 zł, mnożnik krwi 1 w 2026 r. i 2 od 2027 r.
_WARTOSCI: dict[str, tuple[Wartosc, ...]] = {
    "pit.zwiazki_limit": (
        Wartosc(
            "pit.zwiazki_limit",
            "Limit odliczenia składek na związki zawodowe",
            Decimal("840"),
            Jednostka.ZL,
            Okno(date(2026, 4, 1), None),
            (PIT_26_1_2C,),
        ),
    ),
    "pit.internet_limit": (
        Wartosc(
            "pit.internet_limit",
            "Limit ulgi internetowej",
            Decimal("760"),
            Jednostka.ZL,
            Okno(date(2026, 4, 1), date(2026, 12, 31)),
            (PIT_26_1_6A,),
        ),
    ),
    "pit.darowizny_limit_udzial": (
        Wartosc(
            "pit.darowizny_limit_udzial",
            "Udział dochodu, do którego odlicza się darowizny",
            Decimal("0.06"),
            Jednostka.ULAMEK,
            Okno(date(2026, 4, 1), None),
            (PIT_26_5,),
        ),
    ),
    "pit.krew_rekompensata": (
        Wartosc(
            "pit.krew_rekompensata",
            "Rekompensata za litr oddanej krwi",
            Decimal("130"),
            Jednostka.ZL,
            Okno(date(2025, 2, 11), None),
            (_PODSTAWA_KREW_REKOMPENSATY,),
        ),
    ),
    "pit.krew_mnoznik": (
        Wartosc(
            "pit.krew_mnoznik",
            "Mnożnik rekompensaty za oddaną krew",
            Decimal("1"),
            Jednostka.SZTUKI,
            Okno(date(2026, 4, 1), date(2026, 12, 31)),
            (PIT_26_1_2C,),
        ),
        Wartosc(
            "pit.krew_mnoznik",
            "Mnożnik rekompensaty za oddaną krew",
            Decimal("2"),
            Jednostka.SZTUKI,
            Okno(date(2027, 1, 1), None),
            (PIT_26_1_2C,),
        ),
    ),
}


class _Przepisy:
    """Protokół `Przepisy` tylko dla wartości i stosowania używanych przez regułę odliczeń od dochodu."""

    stan_prawny = date(2027, 1, 1)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for wartosc in _WARTOSCI.get(klucz, ()):
            if wartosc.okno.zawiera(dzien):
                return wartosc
        raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        if klucz != "pit.internet_bez_ulgi":
            raise KeyError(klucz)
        return Stosowanie(
            klucz,
            "Brak ulgi na internet od 2027 r.",
            dzien >= date(2027, 1, 1),
            None,
            (DU_2026_1541_ART_5_2,),
        )

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Terminy nie są używane przez regułę odliczeń od dochodu.")

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez regułę odliczeń od dochodu.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez regułę odliczeń od dochodu.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez regułę odliczeń od dochodu.")


JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)

ROK_2026 = date(2026, 12, 31)
ROK_2027 = date(2027, 12, 31)


def _pozytek(kwota: str, *, obdarowany: bool = False, koszt: bool = False) -> DarowiznaRoku:
    return DarowiznaRoku(RodzajDarowizny.POZYTEK, Decimal(kwota), None, obdarowany, koszt)


def _licz(
    *,
    zwiazki: str = "0",
    internet: str = "0",
    pierwszy: int | None = None,
    darowizny: tuple[DarowiznaRoku, ...] = (),
    dochod: str = "100000",
    cechy: Cechy = JDG_SKALA,
    dzien: date = ROK_2026,
) -> Obliczenie:
    dane = DaneOdliczen(
        zwiazki=Decimal(zwiazki),
        internet=Decimal(internet),
        internet_pierwszy_rok=pierwszy,
        darowizny=darowizny,
        dochod=Decimal(dochod),
    )
    return policz(ODLICZENIA_OD_DOCHODU, dane, cechy=cechy, na_dzien=dzien, przepisy=_Przepisy())


def test_wybor_ma_klucz_reguly() -> None:
    assert ODLICZENIA_OD_DOCHODU.klucz == "pit.odliczenia_od_dochodu"


@pytest.mark.parametrize(
    ("zaplacone", "odliczenie"),
    [
        pytest.param("1000", "840", id="ponad-limit"),
        pytest.param("840", "840", id="rowno-z-limitem"),
        pytest.param("500", "500", id="ponizej-limitu"),
    ],
)
def test_zwiazki_tna_do_limitu_840(zaplacone: str, odliczenie: str) -> None:
    assert _licz(zwiazki=zaplacone).kwota("zwiazki").wartosc == Decimal(odliczenie)


def test_zwiazki_ujemne_daja_odmowe() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(zwiazki="-1")
    assert blad.value.kod == "pit.kwota_ujemna"
    assert blad.value.pole == "zwiazki"


@pytest.mark.parametrize(
    ("cechy", "podstawa"),
    [
        pytest.param(JDG_SKALA, PIT_26_1_2C, id="skala"),
        pytest.param(JDG_RYCZALT, RYCZALT_11_1, id="ryczalt"),
    ],
)
def test_podstawa_zwiazkow_zalezy_od_opodatkowania(cechy: Cechy, podstawa: Podstawa) -> None:
    assert _licz(zwiazki="100", cechy=cechy).kwota("zwiazki").przepisy == (podstawa,)


def test_internet_zero_daje_zero_bez_roku() -> None:
    assert _licz(internet="0").kwota("internet").wartosc == Decimal("0")


def test_internet_dodatni_bez_roku_daje_odmowe() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(internet="100", pierwszy=None)
    assert blad.value.kod == "pit.internet_brak_roku"
    assert blad.value.pole == "internet_pierwszy_rok"


def test_internet_ujemny_daje_odmowe() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(internet="-5", pierwszy=2026)
    assert blad.value.kod == "pit.kwota_ujemna"
    assert blad.value.pole == "internet"


@pytest.mark.parametrize(
    ("dzien", "pierwszy", "wydatki", "odliczenie"),
    [
        pytest.param(date(2026, 12, 31), 2026, "1000", "760", id="rok-pierwszy-limit-760"),
        pytest.param(date(2026, 12, 31), 2025, "1000", "760", id="rok-nastepny-limit-760"),
        pytest.param(date(2026, 12, 31), 2026, "500", "500", id="ponizej-limitu"),
        pytest.param(date(2027, 12, 31), 2026, "1000", "760", id="2027-limit-z-konca-2026"),
        pytest.param(date(2027, 12, 31), 2026, "300", "300", id="2027-ponizej-limitu"),
    ],
)
def test_internet_ma_prawo_i_limit_760(dzien: date, pierwszy: int, wydatki: str, odliczenie: str) -> None:
    obliczenie = _licz(internet=wydatki, pierwszy=pierwszy, dzien=dzien)
    assert obliczenie.kwota("internet").wartosc == Decimal(odliczenie)


@pytest.mark.parametrize(
    ("dzien", "pierwszy"),
    [
        pytest.param(date(2026, 12, 31), 2024, id="2026-po-dwoch-latach"),
        pytest.param(date(2027, 12, 31), 2025, id="2027-po-dwoch-latach"),
        pytest.param(date(2027, 12, 31), 2027, id="2027-rok-pierwszy-2027"),
        pytest.param(date(2028, 12, 31), 2026, id="2028-spoza-pary"),
    ],
)
def test_internet_bez_prawa_daje_odmowe(dzien: date, pierwszy: int) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(internet="1000", pierwszy=pierwszy, dzien=dzien)
    assert blad.value.kod == "pit.internet_brak_prawa"
    assert blad.value.pole == "internet_pierwszy_rok"


@pytest.mark.parametrize(
    ("dzien", "litry", "odliczenie"),
    [
        pytest.param(ROK_2026, "0.45", "58.50", id="2026-mnoznik-1"),
        pytest.param(ROK_2027, "0.45", "117.00", id="2027-mnoznik-2"),
    ],
)
def test_krew_mnozy_przez_rok_zeznania(dzien: date, litry: str, odliczenie: str) -> None:
    krew = DarowiznaRoku(RodzajDarowizny.KREW, None, Decimal(litry), None, None)
    obliczenie = _licz(darowizny=(krew,), dzien=dzien)
    assert obliczenie.kwota("darowizna.0").wartosc == Decimal(odliczenie)


@pytest.mark.parametrize(
    ("dzien", "odliczenie"),
    [
        pytest.param(ROK_2026, "59.371", id="2026-mnoznik-1"),
        pytest.param(ROK_2027, "118.742", id="2027-mnoznik-2"),
    ],
)
def test_krew_nie_zaokragla_do_groszy(dzien: date, odliczenie: str) -> None:
    # 0,4567 l razy 130 zł to 59,371 zł, a w 2027 r. razy 2 to 118,742 zł.
    krew = DarowiznaRoku(RodzajDarowizny.KREW, None, Decimal("0.4567"), None, None)
    obliczenie = _licz(darowizny=(krew,), dzien=dzien)
    assert obliczenie.kwota("darowizna.0").wartosc == Decimal(odliczenie)


def test_krew_ilosc_idzie_w_litrach() -> None:
    krew = DarowiznaRoku(RodzajDarowizny.KREW, None, Decimal("0.45"), None, None)
    obliczenie = _licz(darowizny=(krew,), dzien=ROK_2026)
    ilosc = obliczenie.kwota("darowizna.0.litry")
    assert ilosc.jednostka is Jednostka.LITRY
    assert wartosc_tekst(ilosc.wartosc, ilosc.jednostka) == "0,45 l"


def test_krew_bez_litrow_daje_odmowe() -> None:
    krew = DarowiznaRoku(RodzajDarowizny.KREW, None, None, None, None)
    with pytest.raises(Odmowa) as blad:
        _licz(darowizny=(krew,))
    assert blad.value.kod == "pit.darowizna_brak_ilosci"
    assert blad.value.pole == "darowizny.0.litry"


def test_darowizny_tna_do_6_procent_dochodu() -> None:
    # 6 % z 10 000 zł to 600 zł, a darowizny 700 zł, więc odlicza się 600 zł.
    obliczenie = _licz(
        dochod="10000",
        darowizny=(_pozytek("400"), DarowiznaRoku(RodzajDarowizny.KULT, Decimal("300"), None, False, False)),
    )
    assert obliczenie.kwota("darowizny.limit").wartosc == Decimal("600")
    assert obliczenie.kwota("darowizny").wartosc == Decimal("600")


@pytest.mark.parametrize(
    ("dochod", "limit"),
    [
        pytest.param("100000.74", "6000.0444", id="6000-0444"),
        pytest.param("100000.75", "6000.045", id="6000-045"),
        pytest.param("1234.56", "74.0736", id="74-0736"),
    ],
)
def test_limit_darowizn_nie_zaokragla_do_groszy(dochod: str, limit: str) -> None:
    obliczenie = _licz(dochod=dochod, darowizny=(_pozytek("100000"),))
    assert obliczenie.kwota("darowizny.limit").wartosc == Decimal(limit)
    assert obliczenie.kwota("darowizny").wartosc == Decimal(limit)


def test_darowizna_odrebna_jest_poza_limitem() -> None:
    odrebna = DarowiznaRoku(RodzajDarowizny.ODREBNA, Decimal("1000"), None, False, False)
    obliczenie = _licz(dochod="10000", darowizny=(odrebna, _pozytek("700")))
    assert obliczenie.kwota("darowizny").wartosc == Decimal("600")
    assert obliczenie.kwota("darowizny_odrebne").wartosc == Decimal("1000")


def test_strata_nie_daje_limitu_darowizn() -> None:
    obliczenie = _licz(dochod="-500", darowizny=(_pozytek("100"),))
    assert obliczenie.kwota("darowizny.limit").wartosc == Decimal("0")
    assert obliczenie.kwota("darowizny").wartosc == Decimal("0")


@pytest.mark.parametrize(
    "darowizna",
    [
        pytest.param(_pozytek("100", obdarowany=True), id="obdarowany-wylaczony"),
        pytest.param(_pozytek("100", koszt=True), id="w-kosztach"),
    ],
)
def test_darowizna_wylaczona_daje_zero(darowizna: DarowiznaRoku) -> None:
    obliczenie = _licz(darowizny=(darowizna,))
    assert obliczenie.kwota("darowizna.0").wartosc == Decimal("0")


def test_brak_odpowiedzi_o_obdarowanym_daje_odmowe() -> None:
    darowizna = DarowiznaRoku(RodzajDarowizny.POZYTEK, Decimal("100"), None, None, False)
    with pytest.raises(Odmowa) as blad:
        _licz(darowizny=(darowizna,))
    assert blad.value.kod == "pit.darowizna_brak_odpowiedzi"
    assert blad.value.pole == "darowizny.0.obdarowany_wylaczony"


def test_brak_odpowiedzi_o_kosztach_daje_odmowe() -> None:
    darowizna = DarowiznaRoku(RodzajDarowizny.POZYTEK, Decimal("100"), None, False, None)
    with pytest.raises(Odmowa) as blad:
        _licz(darowizny=(darowizna,))
    assert blad.value.kod == "pit.darowizna_brak_odpowiedzi"
    assert blad.value.pole == "darowizny.0.w_kosztach"


def test_darowizna_bez_kwoty_daje_odmowe() -> None:
    darowizna = DarowiznaRoku(RodzajDarowizny.POZYTEK, None, None, False, False)
    with pytest.raises(Odmowa) as blad:
        _licz(darowizny=(darowizna,))
    assert blad.value.kod == "pit.darowizna_brak_ilosci"
    assert blad.value.pole == "darowizny.0.kwota"


def test_liniowy_nie_ma_odliczenia_od_dochodu() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(zwiazki="100", cechy=JDG_LINIOWY)
    assert blad.value.kod == "pit.odliczenie_nie_dla_liniowego"


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(SPOLKA_ZOO, "pit.podatnik_nie_osoba", id="spolka-zoo"),
        pytest.param(SPOLKA_CYWILNA, "pit.licz_dla_wspolnika", id="spolka-cywilna"),
    ],
)
def test_odliczenia_bez_pit_dla_spolki_daje_odmowe(cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(zwiazki="100", cechy=cechy)
    assert blad.value.kod == kod
