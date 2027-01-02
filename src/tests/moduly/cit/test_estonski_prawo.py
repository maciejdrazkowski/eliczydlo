"""Okres, wyłączenia, utrata prawa, ponowny wybór i oświadczenie wspólnika: wartości z przykładów N09-4-3."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_estonski import (
    DaneOkresu,
    DaneOswiadczeniaWspolnika,
    DanePonownegoWyboru,
    DaneUtraty,
    DaneWylaczen,
    ZdarzenieMajatkowe,
)
from eliczydlo.moduly.cit.reguly_estonski_prawo import (
    WYBOR_OKRES,
    WYBOR_OSWIADCZENIE_WSPOLNIKA,
    WYBOR_PONOWNY_WYBOR,
    WYBOR_UTRATA,
    WYBOR_WYLACZENIA,
)
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

SPOLKA_ESTONSKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
NA_DZIEN_2027 = date(2027, 12, 31)
# Rok od 1.01.2027 to rok domyślny z przykładów wyłączeń.
ROK_2027 = date(2027, 1, 1)


def _liczy[D](wybor: Wybor[D], dane: D, na_dzien: date = NA_DZIEN_2027) -> Obliczenie:
    return policz(wybor, dane, cechy=SPOLKA_ESTONSKA, na_dzien=na_dzien, przepisy=wczytaj_przepisy())


def _wartosc(obliczenie: Obliczenie, klucz: str) -> date | bool | str:
    for ustalenie in obliczenie.ustalenia:
        if ustalenie.klucz == klucz:
            return ustalenie.wartosc
    raise AssertionError(f"Brak ustalenia {klucz}.")


@pytest.mark.parametrize(
    ("numer", "rezygnacja", "ostatni", "skuteczna", "przedluzenie"),
    [
        pytest.param(3, False, False, False, False, id="001"),
        pytest.param(4, False, True, False, True, id="002"),
        pytest.param(4, True, True, True, False, id="003"),
        pytest.param(5, False, False, False, False, id="004"),
        pytest.param(8, True, True, True, False, id="005"),
    ],
)
def test_okres_z_przykladu(
    numer: int, rezygnacja: bool, ostatni: bool, skuteczna: bool, przedluzenie: bool
) -> None:
    obliczenie = _liczy(WYBOR_OKRES, DaneOkresu(numer_roku=numer, rezygnacja_w_cit8e=rezygnacja))
    assert _wartosc(obliczenie, "ostatni_rok_okresu") == ostatni
    assert _wartosc(obliczenie, "rezygnacja_skuteczna") == skuteczna
    assert _wartosc(obliczenie, "przedluzenie") == przedluzenie


def test_rezygnacja_w_innym_roku_to_odmowa() -> None:
    # Przykład 006: rok 3 z rezygnacją w CIT-8E, odmowa wskazuje pole formularza.
    with pytest.raises(Odmowa) as blad:
        _liczy(WYBOR_OKRES, DaneOkresu(numer_roku=3, rezygnacja_w_cit8e=True))
    assert blad.value.kod == "cit.estonski_rezygnacja_za_wczesnie"
    assert blad.value.pole == "rezygnacja_w_cit8e"


def _wylaczenia(
    rok_od: date = ROK_2027,
    *,
    finansowe: bool = False,
    pozyczkowa: bool = False,
    upadlosc: bool = False,
    sse: bool = False,
    wsparcie: bool = False,
    zdarzenie: ZdarzenieMajatkowe | None = None,
    dzien_zdarzenia: date | None = None,
    koniec_roku_po: date | None = None,
    dzien_wkladu: date | None = None,
    tylko_skladniki: bool | None = None,
    wartosc: str | None = None,
    kurs: str | None = None,
) -> DaneWylaczen:
    return DaneWylaczen(
        rok_od=rok_od,
        przedsiebiorstwo_finansowe=finansowe,
        instytucja_pozyczkowa=pozyczkowa,
        dochody_z_zezwolenia_sse=sse,
        dochody_z_decyzji_o_wsparciu=wsparcie,
        upadlosc_lub_likwidacja=upadlosc,
        zdarzenie=zdarzenie,
        dzien_zdarzenia=dzien_zdarzenia,
        koniec_roku_po_zdarzeniu=koniec_roku_po,
        dzien_wkladu=dzien_wkladu,
        tylko_skladniki_majatku=tylko_skladniki,
        wartosc=None if wartosc is None else Decimal(wartosc),
        kurs_euro=None if kurs is None else Decimal(kurs),
    )


def _utworzenie_z_przedsiebiorstwa(
    wartosc: str | None,
    kurs: str | None = "4.2500",
    *,
    rok_od: date = date(2028, 1, 1),
    tylko_skladniki: bool = True,
    dzien_wkladu: date | None = None,
) -> DaneWylaczen:
    # Spółka utworzona 15.03.2027, koniec roku po roku rozpoczęcia to 31.12.2028.
    return _wylaczenia(
        rok_od,
        zdarzenie=ZdarzenieMajatkowe.UTWORZENIE_Z_PRZEDSIEBIORSTWA,
        dzien_zdarzenia=date(2027, 3, 15),
        koniec_roku_po=date(2028, 12, 31),
        dzien_wkladu=dzien_wkladu,
        tylko_skladniki=tylko_skladniki,
        wartosc=wartosc,
        kurs=kurs,
    )


def _calosc_przedsiebiorstwa(rok_od: date) -> DaneWylaczen:
    # Całe przedsiębiorstwo wyłącza bez progu, więc składników i kursu nie podaje się.
    return _utworzenie_z_przedsiebiorstwa(None, None, tylko_skladniki=False, rok_od=rok_od)


def _dzien_wkladu_2028(rok_od: date) -> DaneWylaczen:
    # Wkład składników 10.02.2028 ma miesiąc kursu styczeń 2028, a 24 miesiące liczą się od utworzenia.
    return _utworzenie_z_przedsiebiorstwa("43001", dzien_wkladu=date(2028, 2, 10), rok_od=rok_od)


@pytest.mark.parametrize(
    ("dane", "oczekiwany"),
    [
        pytest.param(_wylaczenia(), False, id="001"),
        pytest.param(_wylaczenia(finansowe=True), True, id="002"),
        pytest.param(_wylaczenia(pozyczkowa=True), True, id="003"),
        pytest.param(_wylaczenia(upadlosc=True), True, id="004"),
        pytest.param(_wylaczenia(ROK_2027, sse=True), False, id="006"),
        pytest.param(_wylaczenia(ROK_2027, wsparcie=True), True, id="007"),
    ],
)
def test_wylaczenia_z_przykladu(dane: DaneWylaczen, oczekiwany: bool) -> None:
    assert _wartosc(_liczy(WYBOR_WYLACZENIA, dane), "wylaczony") == oczekiwany


def test_dochody_sse_w_roku_2026_wylaczaja() -> None:
    # Przykład 005: rok 2026 z dochodami SSE, wyłączenie obowiązuje do 31.12.2026.
    dane = _wylaczenia(date(2026, 1, 1), sse=True)
    assert _wartosc(_liczy(WYBOR_WYLACZENIA, dane, date(2026, 12, 31)), "wylaczony") is True


def test_sse_rok_zaczety_1_lipca_2026_zachowuje_wylaczenie_do_czerwca_2027() -> None:
    # Przykład 023: ostrożny odczyt dnia początku roku, więc rok zaczęty, gdy przepis obowiązywał, zostaje.
    dane = _wylaczenia(date(2026, 7, 1), sse=True)
    assert _wartosc(_liczy(WYBOR_WYLACZENIA, dane, date(2027, 6, 30)), "wylaczony") is True


@pytest.mark.parametrize(
    ("dane", "oczekiwany"),
    [
        pytest.param(_utworzenie_z_przedsiebiorstwa("42999"), False, id="008"),
        pytest.param(_utworzenie_z_przedsiebiorstwa("43000"), False, id="009"),
        pytest.param(_utworzenie_z_przedsiebiorstwa("43001"), True, id="010"),
        pytest.param(_utworzenie_z_przedsiebiorstwa("42001", "4.2499"), True, id="011"),
        pytest.param(_calosc_przedsiebiorstwa(date(2029, 3, 15)), True, id="012"),
        pytest.param(_calosc_przedsiebiorstwa(date(2029, 3, 16)), False, id="013"),
        pytest.param(_calosc_przedsiebiorstwa(date(2029, 3, 14)), True, id="014"),
        pytest.param(_dzien_wkladu_2028(date(2030, 1, 1)), False, id="024"),
    ],
)
def test_wylaczenie_po_zdarzeniu_z_przykladu(dane: DaneWylaczen, oczekiwany: bool) -> None:
    assert _wartosc(_liczy(WYBOR_WYLACZENIA, dane, date(2028, 12, 31)), "wylaczony") == oczekiwany


def test_miesiac_kursu_bierze_sie_z_dnia_wkladu() -> None:
    # Przykład 024: miesiąc kursu z dnia wkładu, a koniec wyłączenia z 24 miesięcy od dnia utworzenia.
    obliczenie = _liczy(WYBOR_WYLACZENIA, _dzien_wkladu_2028(date(2030, 1, 1)), date(2028, 12, 31))
    assert _wartosc(obliczenie, "miesiac_kursu") == date(2028, 1, 1)
    assert _wartosc(obliczenie, "koniec_wylaczenia") == date(2029, 3, 15)


@pytest.mark.parametrize(
    ("dane", "pole"),
    [
        pytest.param(_utworzenie_z_przedsiebiorstwa("43001", None), "kurs_euro", id="021"),
        pytest.param(_utworzenie_z_przedsiebiorstwa(None, "4.25"), "wartosc", id="022"),
    ],
)
def test_brak_wartosci_wkladu_to_odmowa(dane: DaneWylaczen, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(WYBOR_WYLACZENIA, dane, date(2028, 12, 31))
    assert blad.value.kod == "cit.estonski_brak_wartosci_wkladu"
    assert blad.value.pole == pole


@pytest.mark.parametrize("zdarzenie", list(ZdarzenieMajatkowe))
def test_kazde_zdarzenie_bez_progu_wylacza_rok_w_okresie(zdarzenie: ZdarzenieMajatkowe) -> None:
    # Bez składników nie ma progu, a rok 2028 mieści się przed końcem 24 miesięcy od 15.03.2027.
    dane = _wylaczenia(
        date(2028, 1, 1),
        zdarzenie=zdarzenie,
        dzien_zdarzenia=date(2027, 3, 15),
        koniec_roku_po=date(2028, 12, 31),
    )
    assert _wartosc(_liczy(WYBOR_WYLACZENIA, dane, date(2028, 12, 31)), "wylaczony") is True


def _utrata(
    *,
    zatrudnienie_ok: bool = True,
    warunki_formalne_ok: bool = True,
    ksiegi_ok: bool = True,
    pasywne_ok: bool = True,
    przejecie_innego: bool = False,
    przejmowany_na_ryczalcie: bool = False,
    przejmowany_zamknal: bool = False,
    przejecie_przez_innego: bool = False,
    przejmujacy_na_ryczalcie: bool = False,
    rezygnacja: bool = False,
) -> DaneUtraty:
    # Rok 2028, poprzedni rok kończy się 31.12.2027.
    return DaneUtraty(
        koniec_roku=date(2028, 12, 31),
        koniec_roku_poprzedniego=date(2027, 12, 31),
        rezygnacja_skuteczna=rezygnacja,
        przychody_pasywne_ok=pasywne_ok,
        zatrudnienie_ok=zatrudnienie_ok,
        warunki_formalne_ok=warunki_formalne_ok,
        ksiegi_pozwalaja_ustalic_wynik=ksiegi_ok,
        przejecie_innego=przejecie_innego,
        przejmowany_na_ryczalcie=przejmowany_na_ryczalcie,
        przejmowany_zamknal_ksiegi_i_rozliczyl_7aa=przejmowany_zamknal,
        przejecie_przez_innego=przejecie_przez_innego,
        przejmujacy_na_ryczalcie=przejmujacy_na_ryczalcie,
    )


@pytest.mark.parametrize(
    ("dane", "utrata", "przyczyna", "dzien"),
    [
        pytest.param(_utrata(), False, "brak", None, id="001"),
        pytest.param(_utrata(zatrudnienie_ok=False), True, "zatrudnienie", date(2028, 12, 31), id="002"),
        pytest.param(_utrata(warunki_formalne_ok=False), True, "formalne", date(2027, 12, 31), id="003"),
        pytest.param(_utrata(przejecie_innego=True), True, "przejecie", date(2027, 12, 31), id="004"),
        pytest.param(_utrata(przejecie_innego=True, przejmowany_zamknal=True), False, "brak", None, id="005"),
        pytest.param(_utrata(przejecie_innego=True, przejmowany_na_ryczalcie=True), False, "brak", None, id="006"),
        pytest.param(_utrata(przejecie_przez_innego=True), True, "przejety", date(2027, 12, 31), id="007"),
        pytest.param(
            _utrata(przejecie_przez_innego=True, przejmujacy_na_ryczalcie=True), False, "brak", None, id="008"
        ),
        pytest.param(_utrata(ksiegi_ok=False), True, "ksiegi", date(2027, 12, 31), id="009"),
        pytest.param(_utrata(pasywne_ok=False), True, "pasywne", date(2028, 12, 31), id="010"),
        pytest.param(_utrata(rezygnacja=True), True, "rezygnacja", date(2028, 12, 31), id="011"),
        pytest.param(
            _utrata(zatrudnienie_ok=False, warunki_formalne_ok=False),
            True,
            "formalne",
            date(2027, 12, 31),
            id="012",
        ),
    ],
)
def test_utrata_z_przykladu(dane: DaneUtraty, utrata: bool, przyczyna: str, dzien: date | None) -> None:
    obliczenie = _liczy(WYBOR_UTRATA, dane, date(2028, 12, 31))
    assert _wartosc(obliczenie, "utrata") == utrata
    assert _wartosc(obliczenie, "przyczyna") == przyczyna
    if dzien is not None:
        assert _wartosc(obliczenie, "dzien_utraty") == dzien


@pytest.mark.parametrize(
    ("dzien_utraty", "koniec_trzeciego", "karencja", "zawiadomienie"),
    [
        pytest.param(date(2027, 12, 31), date(2030, 12, 31), date(2030, 12, 31), date(2031, 1, 1), id="001"),
        pytest.param(date(2027, 6, 30), date(2030, 6, 30), date(2030, 12, 31), date(2031, 1, 1), id="002"),
        pytest.param(date(2027, 12, 31), date(2031, 3, 31), date(2031, 3, 31), date(2031, 4, 1), id="003"),
    ],
)
def test_ponowny_wybor_z_przykladu(
    dzien_utraty: date, koniec_trzeciego: date, karencja: date, zawiadomienie: date
) -> None:
    dane = DanePonownegoWyboru(dzien_utraty=dzien_utraty, koniec_trzeciego_roku=koniec_trzeciego)
    obliczenie = _liczy(WYBOR_PONOWNY_WYBOR, dane, date(2031, 12, 31))
    assert _wartosc(obliczenie, "koniec_karencji") == karencja
    assert _wartosc(obliczenie, "zawiadomienie_od") == zawiadomienie


@pytest.mark.parametrize(
    ("udzial", "transakcje", "oczekiwany"),
    [
        pytest.param(Decimal("0.04"), False, False, id="001"),
        pytest.param(Decimal("0.05"), True, True, id="002"),
        pytest.param(Decimal("0.06"), True, True, id="003"),
        pytest.param(Decimal("0.50"), False, False, id="004"),
    ],
)
def test_oswiadczenie_wspolnika_z_przykladu(udzial: Decimal, transakcje: bool, oczekiwany: bool) -> None:
    dane = DaneOswiadczeniaWspolnika(udzial=udzial, spolka_ma_transakcje=transakcje)
    assert _wartosc(_liczy(WYBOR_OSWIADCZENIE_WSPOLNIKA, dane), "wymagany") == oczekiwany
