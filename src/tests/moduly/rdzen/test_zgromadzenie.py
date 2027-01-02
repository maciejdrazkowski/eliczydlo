"""Zgromadzenie wspólników: każdy wiersz przykładów planu to osobny test. Wartości są z opisu kroku, nie z kodu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.rdzen.dane_uchwaly import RodzajUchwaly
from eliczydlo.moduly.rdzen.dane_zgromadzenie import (
    DaneStraty,
    DaneZadania,
    DaneZgody,
    DanePelnomocnika,
    DanePorzadku,
    DaneZwolania,
    FormaZgody,
    SposobZawiadomienia,
    ZawiadomienieWspolnika,
)
from eliczydlo.moduly.rdzen.reguly_zgromadzenie import (
    W_PELNOMOCNIK,
    W_PORZADEK,
    W_STRATA,
    W_WYDANIE,
    W_ZGODA,
    W_ZWOLANIE,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.moduly.rdzen.test_firma import przepisy  # noqa: F401

_CECHY_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)


def _zgoda(przepisy: ZbiorPrzepisow, forma: FormaZgody, umowa: bool, dzien: date) -> bool:
    obliczenie = policz(
        W_ZGODA,
        DaneZgody(forma=forma, umowa_wymaga_pisemnej=umowa),
        cechy=_CECHY_ZOO,
        na_dzien=dzien,
        przepisy=przepisy,
    )
    return obliczenie.ustalenie("zgoda_wazna").wartosc is True


def _zwolanie(przepisy: ZbiorPrzepisow, dzien: date, zawiadomienia: tuple[ZawiadomienieWspolnika, ...]) -> Obliczenie:
    return policz(
        W_ZWOLANIE,
        DaneZwolania(zawiadomienia=zawiadomienia),
        cechy=_CECHY_ZOO,
        na_dzien=dzien,
        przepisy=przepisy,
    )


def _brakuje(obliczenie: Obliczenie) -> set[str]:
    return {u.klucz for u in obliczenie.ustalenia if u.klucz.startswith("brakuje.")}


def _porzadek(przepisy: ZbiorPrzepisow, rodzaje: tuple[RodzajUchwaly, ...], wynik: str, poza: bool) -> Obliczenie:
    return policz(
        W_PORZADEK,
        DanePorzadku(rodzaje=rodzaje, wynik_roku=Decimal(wynik), podzial_poza_zgromadzeniem=poza),
        cechy=_CECHY_ZOO,
        na_dzien=date(2027, 6, 30),
        przepisy=przepisy,
    )


def _strata(przepisy: ZbiorPrzepisow, strata_roku: str, ubiegle: str, dzien: date = date(2025, 12, 31)) -> Obliczenie:
    return policz(
        W_STRATA,
        DaneStraty(
            strata_roku=Decimal(strata_roku),
            straty_ubiegle=Decimal(ubiegle),
            kapital_zapasowy=Decimal("10000"),
            kapitaly_rezerwowe=Decimal("5000"),
            kapital_zakladowy=Decimal("50000"),
        ),
        cechy=_CECHY_ZOO,
        na_dzien=dzien,
        przepisy=przepisy,
    )


def _zwolac(obliczenie: Obliczenie) -> bool:
    return obliczenie.ustalenie("zwolac_niezwlocznie").wartosc is True


# zgoda/001 do zgoda/004
@pytest.mark.parametrize(
    ("forma", "umowa", "dzien", "wazna"),
    [
        (FormaZgody.DOKUMENTOWA, False, date(2026, 12, 2), False),
        (FormaZgody.DOKUMENTOWA, False, date(2026, 12, 3), True),
        (FormaZgody.PISEMNA, False, date(2026, 12, 2), True),
        (FormaZgody.PISEMNA, False, date(2026, 12, 3), True),
        (FormaZgody.DOKUMENTOWA, True, date(2026, 12, 3), False),
        (FormaZgody.BRAK, False, date(2026, 12, 3), False),
    ],
)
def test_zgoda_na_zawiadomienie_po_i_przed_zmiana(
    przepisy: ZbiorPrzepisow, forma: FormaZgody, umowa: bool, dzien: date, wazna: bool
) -> None:
    assert _zgoda(przepisy, forma, umowa, dzien) is wazna


# zwolanie/001: zgromadzenie 20.01.2027, termin 6.01.2027 (dwa tygodnie przed)
def test_zwolanie_list_wyslany_6_01_przechodzi(przepisy: ZbiorPrzepisow) -> None:
    list_6 = ZawiadomienieWspolnika(1, SposobZawiadomienia.LIST_POLECONY, date(2027, 1, 6), True)
    obliczenie = _zwolanie(przepisy, date(2027, 1, 20), (list_6,))
    assert obliczenie.ustalenie("wyslac_do").wartosc == date(2027, 1, 6)


def test_zwolanie_list_wyslany_5_01_przechodzi(przepisy: ZbiorPrzepisow) -> None:
    list_5 = ZawiadomienieWspolnika(1, SposobZawiadomienia.LIST_POLECONY, date(2027, 1, 5), True)
    _zwolanie(przepisy, date(2027, 1, 20), (list_5,))


def test_zwolanie_list_wyslany_7_01_za_pozno(przepisy: ZbiorPrzepisow) -> None:
    list_7 = ZawiadomienieWspolnika(1, SposobZawiadomienia.LIST_POLECONY, date(2027, 1, 7), True)
    with pytest.raises(Odmowa) as blad:
        _zwolanie(przepisy, date(2027, 1, 20), (list_7,))
    assert blad.value.kod == "rdzen.zawiadomienie_za_pozno"
    assert blad.value.pole == "zawiadomienia.0.wyslano"


# zwolanie/002: e-mail bez ważnej zgody, e-Doręczenia ze zgodą, kurier
def test_zwolanie_email_bez_waznej_zgody_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    email = ZawiadomienieWspolnika(1, SposobZawiadomienia.EMAIL, date(2027, 1, 5), False)
    with pytest.raises(Odmowa) as blad:
        _zwolanie(przepisy, date(2027, 1, 20), (email,))
    assert blad.value.kod == "rdzen.zawiadomienie_bez_zgody"
    assert blad.value.pole == "zawiadomienia.0.sposob"


def test_zwolanie_e_doreczenia_ze_zgoda_przechodzi(przepisy: ZbiorPrzepisow) -> None:
    edoreczenia = ZawiadomienieWspolnika(1, SposobZawiadomienia.E_DORECZENIA, date(2027, 1, 5), True)
    _zwolanie(przepisy, date(2027, 1, 20), (edoreczenia,))


def test_zwolanie_kurier_bez_zgody_przechodzi(przepisy: ZbiorPrzepisow) -> None:
    kurier = ZawiadomienieWspolnika(1, SposobZawiadomienia.KURIER, date(2027, 1, 5), False)
    _zwolanie(przepisy, date(2027, 1, 20), (kurier,))


# pelnomocnik/001 do pelnomocnik/003
def _pelnomocnik(przepisy: ZbiorPrzepisow, dzien: date, forma: FormaZgody, umowa: bool, firma: bool) -> None:
    policz(
        W_PELNOMOCNIK,
        DanePelnomocnika(forma=forma, umowa_wymaga_pisemnej=umowa, czlonek_zarzadu_lub_pracownik=firma),
        cechy=_CECHY_ZOO,
        na_dzien=dzien,
        przepisy=przepisy,
    )


def test_pelnomocnictwo_dokumentowe_przed_zmiana_zla_forma(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _pelnomocnik(przepisy, date(2026, 12, 2), FormaZgody.DOKUMENTOWA, False, False)
    assert blad.value.kod == "rdzen.pelnomocnictwo_zla_forma"


def test_pelnomocnictwo_dokumentowe_po_zmianie_przechodzi(przepisy: ZbiorPrzepisow) -> None:
    _pelnomocnik(przepisy, date(2026, 12, 3), FormaZgody.DOKUMENTOWA, False, False)


def test_pelnomocnictwo_dokumentowe_gdy_umowa_wymaga_pisemnej_zla_forma(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _pelnomocnik(przepisy, date(2026, 12, 3), FormaZgody.DOKUMENTOWA, True, False)
    assert blad.value.kod == "rdzen.pelnomocnictwo_zla_forma"


def test_pelnomocnik_pracownik_spolki_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _pelnomocnik(przepisy, date(2026, 12, 3), FormaZgody.PISEMNA, False, True)
    assert blad.value.kod == "rdzen.pelnomocnik_z_firmy"
    assert blad.value.pole == "czlonek_zarzadu_lub_pracownik"


# dokumenty/001 i dokumenty/002: dni powszednie od dnia żądania, sobota się liczy
@pytest.mark.parametrize(
    ("zadanie", "wydac_do"),
    [
        (date(2027, 1, 12), date(2027, 1, 14)),
        (date(2027, 1, 15), date(2027, 1, 18)),
    ],
)
def test_wydanie_dokumentow_dwa_dni_powszednie(przepisy: ZbiorPrzepisow, zadanie: date, wydac_do: date) -> None:
    obliczenie = policz(W_WYDANIE, DaneZadania(), cechy=_CECHY_ZOO, na_dzien=zadanie, przepisy=przepisy)
    assert obliczenie.ustalenie("wydac_do").wartosc == wydac_do


# porzadek/001 do porzadek/004
def test_porzadek_zysk_bez_podzialu_brakuje_podzialu_zysku(przepisy: ZbiorPrzepisow) -> None:
    rodzaje = (RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA, RodzajUchwaly.ABSOLUTORIUM)
    obliczenie = _porzadek(przepisy, rodzaje, "1", poza=False)
    assert _brakuje(obliczenie) == {"brakuje.podzial_zysku"}


def test_porzadek_strata_z_pokryciem_pelny(przepisy: ZbiorPrzepisow) -> None:
    rodzaje = (
        RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA,
        RodzajUchwaly.ABSOLUTORIUM,
        RodzajUchwaly.POKRYCIE_STRATY,
    )
    obliczenie = _porzadek(przepisy, rodzaje, "-1", poza=False)
    assert _brakuje(obliczenie) == set()
    assert any(u.klucz == "porzadek_pelny" for u in obliczenie.ustalenia)


def test_porzadek_wynik_zero_brakuje_zatwierdzenia_i_absolutorium(przepisy: ZbiorPrzepisow) -> None:
    obliczenie = _porzadek(przepisy, (), "0", poza=False)
    assert _brakuje(obliczenie) == {"brakuje.zatwierdzenie_sprawozdania", "brakuje.absolutorium"}


def test_porzadek_sprawy_wylaczone_spod_zgromadzenia_nic_nie_brakuje(przepisy: ZbiorPrzepisow) -> None:
    rodzaje = (RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA, RodzajUchwaly.ABSOLUTORIUM)
    for wynik in ("1", "-1"):
        obliczenie = _porzadek(przepisy, rodzaje, wynik, poza=True)
        assert _brakuje(obliczenie) == set()
        assert any(u.klucz == "porzadek_pelny" for u in obliczenie.ustalenia)


# strata/001 do strata/003: próg 10 000 + 5 000 + połowa kapitału 50 000 = 40 000
@pytest.mark.parametrize(
    ("strata_roku", "ubiegle", "zwolac"),
    [
        ("39999.99", "0", False),
        ("40000", "0", False),
        ("40000.01", "0", True),
        ("30000", "20000", True),
        ("30000", "0", False),
    ],
)
def test_strata_kapitalu_prog_polowy_kapitalu(
    przepisy: ZbiorPrzepisow, strata_roku: str, ubiegle: str, zwolac: bool
) -> None:
    assert _zwolac(_strata(przepisy, strata_roku, ubiegle)) is zwolac


def test_strata_kapitalu_liczy_najstarszy_okres(przepisy: ZbiorPrzepisow) -> None:
    obliczenie = _strata(przepisy, "50000", "0", dzien=date(2025, 12, 31))
    assert _zwolac(obliczenie) is True
    assert [k.wartosc for k in obliczenie.kwoty if k.klucz == "prog"] == [Decimal("40000")]
