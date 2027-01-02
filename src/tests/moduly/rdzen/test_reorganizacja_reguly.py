"""Reguły reorganizacji spółki: wartości z przykładów, odmowy i warunki JDG liczone na prawdziwych danych przepisów."""

from __future__ import annotations

from datetime import date
import pytest

from eliczydlo.moduly.rdzen.dane_reorganizacja import (
    DanePodzialuSpolki,
    DanePolaczenia,
    DanePrzeksztalceniaSpolki,
    DaneOdpowiedzialnosci,
    DaneWarunkowJdg,
    RodzajPodzialu,
    SpolkaDocelowa,
    TrybPolaczenia,
)
from eliczydlo.moduly.rdzen.reguly_reorganizacja import (
    ODPOWIEDZIALNOSC_PRZEKSZTALCENIA,
    PODZIAL_SPOLKI,
    POLACZENIE_SPOLEK,
    PRZEKSZTALCENIE_SPOLKI,
    WARUNKI_PRZEKSZTALCENIA_JDG,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)

UCHWALA = date(2027, 6, 10)
ZGROMADZENIE = date(2027, 6, 10)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _przeksztalcenie(
    pierwsze: date | None,
    drugie: date | None,
    *,
    uchwala: date = UCHWALA,
    w_upadlosci: bool = False,
    dzieli: bool = False,
    wszyscy: bool | None = None,
) -> DanePrzeksztalceniaSpolki:
    return DanePrzeksztalceniaSpolki(
        uchwala=uchwala,
        pierwsze=pierwsze,
        drugie=drugie,
        dzieli_majatek_w_likwidacji=dzieli,
        w_upadlosci=w_upadlosci,
        wszyscy_prowadza_sprawy=wszyscy,
    )


def _liczy[D](wybor: Wybor[D], dane: D, cechy: Cechy, dzien: date, przepisy: ZbiorPrzepisow) -> Obliczenie:
    return policz(wybor, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


def _wartosci(o: Obliczenie, oczekiwane: dict[str, object]) -> dict[str, object]:
    return {klucz: o.ustalenie(klucz).wartosc for klucz in oczekiwane}


def _termin(o: Obliczenie, klucz: str) -> date:
    termin = o.termin(klucz)
    assert termin is not None
    return termin.dzien


# Przykłady rdzen.przeksztalcenie_spolki, numer z tabeli, oczekiwane ustalenia i termin.
PRZEKSZTALCENIE_WYNIKI: list[tuple[str, DanePrzeksztalceniaSpolki, Cechy, dict[str, object]]] = [
    ("001", _przeksztalcenie(None, None), ZOO, {"zawiadomienia_wymagane": True}),
    ("002", _przeksztalcenie(date(2027, 5, 9), None), ZOO, {"pierwsze_w_terminie": True}),
    (
        "003",
        _przeksztalcenie(date(2027, 5, 10), date(2027, 5, 23)),
        ZOO,
        {"pierwsze_w_terminie": True, "odstep_zachowany": False, "drugie_przed_uchwala": True},
    ),
    (
        "004",
        _przeksztalcenie(date(2027, 5, 10), date(2027, 5, 24)),
        ZOO,
        {"pierwsze_w_terminie": True, "odstep_zachowany": True, "drugie_przed_uchwala": True},
    ),
    (
        "005",
        _przeksztalcenie(date(2027, 5, 10), date(2027, 5, 25)),
        ZOO,
        {"pierwsze_w_terminie": True, "odstep_zachowany": True, "drugie_przed_uchwala": True},
    ),
    (
        "006",
        _przeksztalcenie(date(2027, 5, 11), date(2027, 6, 9)),
        ZOO,
        {"pierwsze_w_terminie": False, "odstep_zachowany": True, "drugie_przed_uchwala": True},
    ),
    (
        "007",
        _przeksztalcenie(date(2027, 5, 10), date(2027, 6, 10)),
        ZOO,
        {"odstep_zachowany": True, "drugie_przed_uchwala": False},
    ),
    (
        "008",
        _przeksztalcenie(date(2027, 5, 10), date(2027, 6, 11)),
        ZOO,
        {"drugie_przed_uchwala": False},
    ),
    (
        "010",
        _przeksztalcenie(None, None, w_upadlosci=True),
        ZOO,
        {"przeksztalcenie_dozwolone": False},
    ),
    (
        "011",
        _przeksztalcenie(None, None, dzieli=True),
        ZOO,
        {"przeksztalcenie_dozwolone": False},
    ),
    (
        "012",
        _przeksztalcenie(None, None, wszyscy=True),
        CYWILNA,
        {"zawiadomienia_wymagane": False},
    ),
    (
        "013",
        _przeksztalcenie(date(2027, 5, 10), date(2027, 5, 24), wszyscy=False),
        CYWILNA,
        {"pierwsze_w_terminie": True, "odstep_zachowany": True, "drugie_przed_uchwala": True},
    ),
]


@pytest.mark.parametrize(
    ("numer", "dane", "cechy", "oczekiwane"),
    PRZEKSZTALCENIE_WYNIKI,
    ids=[wiersz[0] for wiersz in PRZEKSZTALCENIE_WYNIKI],
)
def test_przeksztalcenie_wartosci_z_przykladow(
    przepisy: ZbiorPrzepisow,
    numer: str,
    dane: DanePrzeksztalceniaSpolki,
    cechy: Cechy,
    oczekiwane: dict[str, object],
) -> None:
    o = _liczy(PRZEKSZTALCENIE_SPOLKI, dane, cechy, dane.uchwala, przepisy)
    assert _wartosci(o, oczekiwane) == oczekiwane


@pytest.mark.parametrize(
    "dane",
    [_przeksztalcenie(None, None, w_upadlosci=True), _przeksztalcenie(None, None, dzieli=True)],
    ids=["010", "011"],
)
def test_przeksztalcenie_zakaz_nie_ustala_zawiadomien(przepisy: ZbiorPrzepisow, dane: DanePrzeksztalceniaSpolki) -> None:
    # Przy zakazie przepis nie mówi o zawiadomieniach, więc ustalenia w ogóle nie ma.
    o = _liczy(PRZEKSZTALCENIE_SPOLKI, dane, ZOO, dane.uchwala, przepisy)
    assert o.ustalenie("przeksztalcenie_dozwolone").wartosc is False
    with pytest.raises(KeyError):
        o.ustalenie("zawiadomienia_wymagane")


def test_przeksztalcenie_termin_miesiac_wstecz_001(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(PRZEKSZTALCENIE_SPOLKI, _przeksztalcenie(None, None), ZOO, UCHWALA, przepisy)
    assert _termin(o, "rdzen.zawiadomienie_miesiac_przed") == date(2027, 5, 10)


def test_przeksztalcenie_termin_drugiego_zawiadomienia_002(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(PRZEKSZTALCENIE_SPOLKI, _przeksztalcenie(date(2027, 5, 9), None), ZOO, UCHWALA, przepisy)
    assert _termin(o, "rdzen.zawiadomienie_drugie") == date(2027, 5, 23)


def test_przeksztalcenie_najstarszy_okres_016_bierze_ostatni_dzien_lutego(przepisy: ZbiorPrzepisow) -> None:
    dane = _przeksztalcenie(
        date(2025, 2, 28),
        date(2025, 3, 14),
        uchwala=date(2025, 3, 31),
    )
    o = _liczy(PRZEKSZTALCENIE_SPOLKI, dane, ZOO, dane.uchwala, przepisy)
    assert _termin(o, "rdzen.zawiadomienie_miesiac_przed") == date(2025, 2, 28)
    assert _wartosci(o, {"pierwsze_w_terminie": True, "odstep_zachowany": True, "drugie_przed_uchwala": True}) == {
        "pierwsze_w_terminie": True,
        "odstep_zachowany": True,
        "drugie_przed_uchwala": True,
    }


def test_przeksztalcenie_drugie_bez_pierwszego_to_odmowa_009(przepisy: ZbiorPrzepisow) -> None:
    dane = _przeksztalcenie(None, date(2027, 5, 24))
    with pytest.raises(Odmowa) as blad:
        _liczy(PRZEKSZTALCENIE_SPOLKI, dane, ZOO, UCHWALA, przepisy)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.brak_pierwszego_zawiadomienia", "pierwsze")


def test_przeksztalcenie_spolka_cywilna_bez_odpowiedzi_to_odmowa_014(przepisy: ZbiorPrzepisow) -> None:
    dane = _przeksztalcenie(None, None, wszyscy=None)
    with pytest.raises(Odmowa) as blad:
        _liczy(PRZEKSZTALCENIE_SPOLKI, dane, CYWILNA, UCHWALA, przepisy)
    assert blad.value.kod == "rdzen.brak_odpowiedzi_prowadzenie"


def test_przeksztalcenie_jdg_to_odmowa_015(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(PRZEKSZTALCENIE_SPOLKI, _przeksztalcenie(None, None), JDG, UCHWALA, przepisy)
    assert blad.value.kod == "rdzen.przeksztalcenie_jdg_osobno"


# Warunki z art. 584(5) pkt 1 do 5, ułożone tak jak w formularzu.
def _warunki(plan: bool, opinia: bool, oswiadczenie: bool, organy: bool, akt: bool) -> DaneWarunkowJdg:
    return DaneWarunkowJdg(
        plan=plan,
        opinia_bieglego=opinia,
        oswiadczenie=oswiadczenie,
        organy=organy,
        akt_zalozycielski=akt,
    )


@pytest.mark.parametrize(
    ("dane", "dzien", "brakuje", "komplet"),
    [
        (_warunki(True, True, True, True, True), date(2027, 3, 1), "nic", True),
        (_warunki(True, False, True, False, True), date(2027, 3, 1), "opinia biegłego, powołanie organów", False),
        (
            _warunki(False, False, False, False, False),
            date(2027, 3, 1),
            "plan przekształcenia, opinia biegłego, oświadczenie o przekształceniu, powołanie organów, akt założycielski",
            False,
        ),
        (_warunki(True, True, True, True, True), date(2025, 1, 2), "nic", True),
    ],
    ids=["001", "002", "003", "005"],
)
def test_warunki_jdg_wartosci_z_przykladow(
    przepisy: ZbiorPrzepisow,
    dane: DaneWarunkowJdg,
    dzien: date,
    brakuje: str,
    komplet: bool,
) -> None:
    o = _liczy(WARUNKI_PRZEKSZTALCENIA_JDG, dane, JDG, dzien, przepisy)
    assert _wartosci(o, {"brakuje": brakuje, "komplet": komplet}) == {"brakuje": brakuje, "komplet": komplet}


def test_warunki_jdg_spolka_zoo_to_odmowa_004(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(WARUNKI_PRZEKSZTALCENIA_JDG, _warunki(True, True, True, True, True), ZOO, date(2027, 3, 1), przepisy)
    assert blad.value.kod == "rdzen.warunki_tylko_jdg"


# Lata odpowiedzialności idą z faktu LATA, a rok graniczny liczy się od dnia przekształcenia.
@pytest.mark.parametrize(
    ("cechy", "dzien", "docelowa", "do"),
    [
        (JDG, date(2027, 3, 1), SpolkaDocelowa.KAPITALOWA, date(2030, 3, 1)),
        (CYWILNA, date(2027, 3, 1), SpolkaDocelowa.KAPITALOWA, date(2030, 3, 1)),
        (CYWILNA, date(2027, 3, 1), SpolkaDocelowa.OSOBOWA, date(2030, 3, 1)),
        (JDG, date(2028, 2, 29), SpolkaDocelowa.KAPITALOWA, date(2031, 2, 28)),
        (JDG, date(2025, 1, 2), SpolkaDocelowa.KAPITALOWA, date(2028, 1, 2)),
    ],
    ids=["001", "002", "003", "004", "007"],
)
def test_odpowiedzialnosc_wartosci_z_przykladow(
    przepisy: ZbiorPrzepisow,
    cechy: Cechy,
    dzien: date,
    docelowa: SpolkaDocelowa,
    do: date,
) -> None:
    dane = DaneOdpowiedzialnosci(dzien_przeksztalcenia=dzien, docelowa=docelowa)
    o = _liczy(ODPOWIEDZIALNOSC_PRZEKSZTALCENIA, dane, cechy, dzien, przepisy)
    assert _wartosci(o, {"odpowiada_do": do}) == {"odpowiada_do": do}


@pytest.mark.parametrize(
    ("cechy", "docelowa", "kod", "pole"),
    [
        (JDG, SpolkaDocelowa.OSOBOWA, "rdzen.jdg_tylko_kapitalowa", "docelowa"),
        (ZOO, SpolkaDocelowa.KAPITALOWA, "rdzen.odpowiedzialnosc_nie_dotyczy", None),
    ],
    ids=["005", "006"],
)
def test_odpowiedzialnosc_odmowy_z_przykladow(
    przepisy: ZbiorPrzepisow,
    cechy: Cechy,
    docelowa: SpolkaDocelowa,
    kod: str,
    pole: str | None,
) -> None:
    dane = DaneOdpowiedzialnosci(dzien_przeksztalcenia=date(2027, 3, 1), docelowa=docelowa)
    with pytest.raises(Odmowa) as blad:
        _liczy(ODPOWIEDZIALNOSC_PRZEKSZTALCENIA, dane, cechy, dane.dzien_przeksztalcenia, przepisy)
    assert (blad.value.kod, blad.value.pole) == (kod, pole)


# Zgromadzenie 10.06.2027, więc termin planu i pierwszego zawiadomienia to 10.05.2027.
def _polaczenie(
    plan: date | None,
    pierwsze: date | None = None,
    drugie: date | None = None,
    *,
    tryb: TrybPolaczenia = TrybPolaczenia.ZWYKLY,
    sprzeciw: bool = False,
    na_stronie: bool = False,
    zgromadzenie: date = ZGROMADZENIE,
) -> DanePolaczenia:
    return DanePolaczenia(
        tryb=tryb,
        zgromadzenie=zgromadzenie,
        sprzeciw_wspolnika=sprzeciw,
        plan_na_stronie=na_stronie,
        plan_jawny_od=plan,
        pierwsze=pierwsze,
        drugie=drugie,
    )


POLACZENIE_WYNIKI: list[tuple[str, DanePolaczenia, dict[str, object]]] = [
    ("001", _polaczenie(date(2027, 5, 9)), {"plan_w_terminie": True, "sposob_jawnosci": "ogłoszenie", "ogloszenie_wymagane": True}),
    ("002", _polaczenie(date(2027, 5, 10)), {"plan_w_terminie": True}),
    ("003", _polaczenie(date(2027, 5, 11)), {"plan_w_terminie": False}),
    ("004", _polaczenie(None), {"ogloszenie_wymagane": True}),
    (
        "005",
        _polaczenie(date(2027, 5, 10), date(2027, 5, 10), date(2027, 5, 24), na_stronie=True),
        {
            "plan_w_terminie": True,
            "sposob_jawnosci": "strona internetowa",
            "pierwsze_w_terminie": True,
            "odstep_zachowany": True,
            "drugie_przed_uchwala": True,
        },
    ),
    ("006", _polaczenie(None, tryb=TrybPolaczenia.MALE_SPOLKI_OSOB_FIZYCZNYCH), {"ogloszenie_wymagane": False}),
    (
        "007",
        _polaczenie(date(2027, 5, 10), tryb=TrybPolaczenia.MALE_SPOLKI_OSOB_FIZYCZNYCH, sprzeciw=True),
        {"ogloszenie_wymagane": True, "plan_w_terminie": True},
    ),
    (
        "012",
        _polaczenie(date(2027, 5, 10), date(2027, 5, 9)),
        {"plan_w_terminie": True, "pierwsze_w_terminie": True},
    ),
    (
        "013",
        _polaczenie(date(2027, 5, 10), date(2027, 5, 10), date(2027, 5, 23)),
        {"plan_w_terminie": True, "pierwsze_w_terminie": True, "odstep_zachowany": False, "drugie_przed_uchwala": True},
    ),
    (
        "014",
        _polaczenie(date(2027, 5, 10), date(2027, 5, 10), date(2027, 5, 24)),
        {"plan_w_terminie": True, "pierwsze_w_terminie": True, "odstep_zachowany": True, "drugie_przed_uchwala": True},
    ),
    (
        "015",
        _polaczenie(date(2027, 5, 10), date(2027, 5, 10), date(2027, 5, 25)),
        {"plan_w_terminie": True, "pierwsze_w_terminie": True, "odstep_zachowany": True, "drugie_przed_uchwala": True},
    ),
    (
        "016",
        _polaczenie(date(2027, 5, 10), date(2027, 5, 11), date(2027, 6, 9)),
        {"pierwsze_w_terminie": False, "odstep_zachowany": True, "drugie_przed_uchwala": True},
    ),
    (
        "017",
        _polaczenie(date(2027, 5, 10), date(2027, 5, 10), date(2027, 6, 10)),
        {"drugie_przed_uchwala": False},
    ),
    (
        "018",
        _polaczenie(date(2027, 5, 10), date(2027, 5, 10), date(2027, 6, 11)),
        {"drugie_przed_uchwala": False},
    ),
    (
        "011",
        _polaczenie(date(2025, 1, 10), zgromadzenie=date(2025, 2, 10)),
        {"plan_w_terminie": True},
    ),
]


@pytest.mark.parametrize(("numer", "dane", "oczekiwane"), POLACZENIE_WYNIKI, ids=[wiersz[0] for wiersz in POLACZENIE_WYNIKI])
def test_polaczenie_wartosci_z_przykladow(
    przepisy: ZbiorPrzepisow,
    numer: str,
    dane: DanePolaczenia,
    oczekiwane: dict[str, object],
) -> None:
    o = _liczy(POLACZENIE_SPOLEK, dane, ZOO, dane.zgromadzenie, przepisy)
    assert _wartosci(o, oczekiwane) == oczekiwane


def test_polaczenie_termin_planu_004(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(POLACZENIE_SPOLEK, _polaczenie(None), ZOO, ZGROMADZENIE, przepisy)
    assert _termin(o, "rdzen.plan_polaczenia_jawny") == date(2027, 5, 10)


def test_polaczenie_termin_planu_011_w_zgromadzeniu_lutowym(przepisy: ZbiorPrzepisow) -> None:
    dane = _polaczenie(date(2025, 1, 10), zgromadzenie=date(2025, 2, 10))
    o = _liczy(POLACZENIE_SPOLEK, dane, ZOO, dane.zgromadzenie, przepisy)
    assert _termin(o, "rdzen.plan_polaczenia_jawny") == date(2025, 1, 10)


def test_polaczenie_uproszczone_to_odmowa_008(przepisy: ZbiorPrzepisow) -> None:
    dane = _polaczenie(None, tryb=TrybPolaczenia.INNY_UPROSZCZONY)
    with pytest.raises(Odmowa) as blad:
        _liczy(POLACZENIE_SPOLEK, dane, ZOO, ZGROMADZENIE, przepisy)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.polaczenie_uproszczone", "tryb")


def test_polaczenie_jdg_to_odmowa_009(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(POLACZENIE_SPOLEK, _polaczenie(None), JDG, ZGROMADZENIE, przepisy)
    assert blad.value.kod == "rdzen.polaczenie_tylko_spolka"


def test_polaczenie_drugie_bez_pierwszego_to_odmowa_010(przepisy: ZbiorPrzepisow) -> None:
    dane = _polaczenie(date(2027, 5, 10), None, date(2027, 5, 24))
    with pytest.raises(Odmowa) as blad:
        _liczy(POLACZENIE_SPOLEK, dane, ZOO, ZGROMADZENIE, przepisy)
    assert blad.value.kod == "rdzen.brak_pierwszego_zawiadomienia"


# Uchwała 10.06.2027, więc termin planu to 29.04.2027, 42 dni wstecz.
def _podzial(
    rodzaj: RodzajPodzialu,
    plan: date | None,
    pierwsze: date | None = None,
    drugie: date | None = None,
    *,
    uchwala: date = UCHWALA,
    na_stronie: bool = False,
) -> DanePodzialuSpolki:
    return DanePodzialuSpolki(
        rodzaj=rodzaj,
        uchwala=uchwala,
        plan_na_stronie=na_stronie,
        plan_jawny_od=plan,
        pierwsze=pierwsze,
        drugie=drugie,
    )


PODZIAL_WYNIKI: list[tuple[str, DanePodzialuSpolki, dict[str, object]]] = [
    (
        "001",
        _podzial(RodzajPodzialu.PRZEJECIE, date(2027, 4, 28), date(2027, 4, 28), date(2027, 5, 11)),
        {
            "plan_w_terminie": True,
            "pierwsze_w_terminie": True,
            "odstep_zachowany": False,
            "spolka_znika": True,
        },
    ),
    (
        "002",
        _podzial(RodzajPodzialu.NOWE_SPOLKI, date(2027, 4, 29), date(2027, 4, 29), date(2027, 5, 13)),
        {
            "plan_w_terminie": True,
            "pierwsze_w_terminie": True,
            "odstep_zachowany": True,
            "spolka_znika": True,
        },
    ),
    (
        "003",
        _podzial(RodzajPodzialu.PRZEJECIE_I_NOWA_SPOLKA, date(2027, 4, 30), date(2027, 4, 30), date(2027, 5, 15)),
        {
            "plan_w_terminie": False,
            "pierwsze_w_terminie": False,
            "odstep_zachowany": True,
            "spolka_znika": True,
        },
    ),
    ("004", _podzial(RodzajPodzialu.WYDZIELENIE, None), {"spolka_znika": False}),
    (
        "005",
        _podzial(RodzajPodzialu.WYODREBNIENIE, date(2027, 4, 29), na_stronie=True),
        {"plan_w_terminie": True, "sposob_jawnosci": "strona internetowa", "spolka_znika": False},
    ),
    (
        "008",
        _podzial(RodzajPodzialu.PRZEJECIE, date(2025, 1, 2), uchwala=date(2025, 2, 13)),
        {"plan_w_terminie": True},
    ),
    (
        "009",
        _podzial(RodzajPodzialu.PRZEJECIE, date(2027, 4, 29), date(2027, 4, 29), date(2027, 6, 9)),
        {"drugie_przed_uchwala": True},
    ),
    (
        "010",
        _podzial(RodzajPodzialu.PRZEJECIE, date(2027, 4, 29), date(2027, 4, 29), date(2027, 6, 10)),
        {"drugie_przed_uchwala": False},
    ),
    (
        "011",
        _podzial(RodzajPodzialu.PRZEJECIE, date(2027, 4, 29), date(2027, 4, 29), date(2027, 6, 11)),
        {"drugie_przed_uchwala": False},
    ),
]


@pytest.mark.parametrize(("numer", "dane", "oczekiwane"), PODZIAL_WYNIKI, ids=[wiersz[0] for wiersz in PODZIAL_WYNIKI])
def test_podzial_wartosci_z_przykladow(
    przepisy: ZbiorPrzepisow,
    numer: str,
    dane: DanePodzialuSpolki,
    oczekiwane: dict[str, object],
) -> None:
    o = _liczy(PODZIAL_SPOLKI, dane, ZOO, dane.uchwala, przepisy)
    assert _wartosci(o, oczekiwane) == oczekiwane


def test_podzial_termin_planu_004_to_29_kwietnia(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(PODZIAL_SPOLKI, _podzial(RodzajPodzialu.WYDZIELENIE, None), ZOO, UCHWALA, przepisy)
    assert _termin(o, "rdzen.podzial_szesc_tygodni") == date(2027, 4, 29)


def test_podzial_drugie_zawiadomienie_najwczesniej_001(przepisy: ZbiorPrzepisow) -> None:
    dane = _podzial(RodzajPodzialu.PRZEJECIE, date(2027, 4, 28), date(2027, 4, 28), date(2027, 5, 11))
    o = _liczy(PODZIAL_SPOLKI, dane, ZOO, UCHWALA, przepisy)
    assert _termin(o, "rdzen.zawiadomienie_drugie") == date(2027, 5, 12)


def test_podzial_spolka_cywilna_to_odmowa_006(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(PODZIAL_SPOLKI, _podzial(RodzajPodzialu.PRZEJECIE, None), CYWILNA, UCHWALA, przepisy)
    assert blad.value.kod == "rdzen.podzial_spolki_tylko_spolka"


def test_podzial_drugie_bez_pierwszego_to_odmowa_007(przepisy: ZbiorPrzepisow) -> None:
    dane = _podzial(RodzajPodzialu.PRZEJECIE, None, None, date(2027, 5, 13))
    with pytest.raises(Odmowa) as blad:
        _liczy(PODZIAL_SPOLKI, dane, ZOO, UCHWALA, przepisy)
    assert blad.value.kod == "rdzen.brak_pierwszego_zawiadomienia"

