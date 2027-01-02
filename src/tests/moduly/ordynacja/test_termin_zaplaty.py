"""Przykłady terminu zapłaty w umowie między firmami. Oczekiwane wartości są z tabeli przykładów N11-3-1, nie z kodu."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from eliczydlo.moduly.ordynacja.dane_handlowe import RodzajDluznika
from eliczydlo.moduly.ordynacja.dane_termin_zaplaty import DaneTerminuZaplaty, WynikTerminuZaplaty
from eliczydlo.moduly.ordynacja.reguly_termin_zaplaty import TERMIN_ZAPLATY_UMOWY
from eliczydlo.moduly.ordynacja.usluga_termin_zaplaty import wynik_z_obliczenia
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa

PRZEPISY = wczytaj()

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)

# Domyślny przykład z tabeli: zawarcie 1.03.2027, firma, otrzymanie i doręczenie 11.03.2027, bez badania, bez uzgodnienia.
ZAWARCIE = date(2027, 3, 1)
BAZA = DaneTerminuZaplaty(
    dluznik=RodzajDluznika.NIEPUBLICZNY,
    duzy_wobec_mniejszego=False,
    otrzymanie=date(2027, 3, 11),
    doreczenie=date(2027, 3, 11),
    badanie_zakonczone=None,
    termin_umowny=date(2027, 5, 10),
    dluzszy_uzgodniony=False,
)


def _d(**zmiany: object) -> DaneTerminuZaplaty:
    return replace(BAZA, **zmiany)


def _licz(zawarcie: date, dane: DaneTerminuZaplaty, cechy: Cechy = JDG) -> WynikTerminuZaplaty:
    obliczenie = policz(TERMIN_ZAPLATY_UMOWY, dane, cechy=cechy, na_dzien=zawarcie, przepisy=PRZEPISY)
    return wynik_z_obliczenia(obliczenie)


# (zawarcie, dane, najpóźniejszy dzień zapłaty, przekracza limit, termin ustawowy, można odstąpić)
PRZYKLADY = [
    pytest.param(ZAWARCIE, _d(termin_umowny=date(2027, 5, 9)), date(2027, 5, 10), False, False, False, id="001"),
    pytest.param(ZAWARCIE, _d(termin_umowny=date(2027, 5, 10)), date(2027, 5, 10), False, False, False, id="002"),
    pytest.param(ZAWARCIE, _d(termin_umowny=date(2027, 5, 11)), date(2027, 5, 10), True, True, False, id="003"),
    pytest.param(
        ZAWARCIE, _d(termin_umowny=date(2027, 5, 11), dluzszy_uzgodniony=True),
        date(2027, 5, 11), True, False, False, id="004",
    ),
    pytest.param(
        ZAWARCIE, _d(duzy_wobec_mniejszego=True, termin_umowny=date(2027, 5, 11), dluzszy_uzgodniony=True),
        date(2027, 5, 10), True, True, False, id="006",
    ),
    pytest.param(
        ZAWARCIE,
        _d(dluznik=RodzajDluznika.PUBLICZNY, otrzymanie=date(2027, 3, 8), doreczenie=date(2027, 3, 8),
           termin_umowny=date(2027, 4, 6)),
        date(2027, 4, 6), False, False, False, id="007",
    ),
    pytest.param(
        ZAWARCIE,
        _d(dluznik=RodzajDluznika.PUBLICZNY, otrzymanie=date(2027, 3, 8), doreczenie=date(2027, 3, 8),
           termin_umowny=date(2027, 4, 7)),
        date(2027, 4, 7), False, False, False, id="008",
    ),
    pytest.param(
        ZAWARCIE,
        _d(dluznik=RodzajDluznika.PUBLICZNY, otrzymanie=date(2027, 3, 8), doreczenie=date(2027, 3, 8),
           termin_umowny=date(2027, 4, 8)),
        date(2027, 4, 7), True, True, False, id="009",
    ),
    pytest.param(
        ZAWARCIE, _d(dluznik=RodzajDluznika.PUBLICZNY_LECZNICZY, termin_umowny=date(2027, 5, 10)),
        date(2027, 5, 10), False, False, False, id="010",
    ),
    pytest.param(
        ZAWARCIE, _d(dluznik=RodzajDluznika.PUBLICZNY_LECZNICZY, termin_umowny=date(2027, 5, 11)),
        date(2027, 5, 10), True, True, False, id="011",
    ),
    pytest.param(ZAWARCIE, _d(termin_umowny=date(2027, 7, 8)), date(2027, 5, 10), True, True, False, id="012"),
    pytest.param(ZAWARCIE, _d(termin_umowny=date(2027, 7, 9)), date(2027, 5, 10), True, True, False, id="013"),
    pytest.param(ZAWARCIE, _d(termin_umowny=date(2027, 7, 10)), date(2027, 5, 10), True, True, True, id="014"),
    pytest.param(
        ZAWARCIE, _d(duzy_wobec_mniejszego=True, termin_umowny=date(2027, 7, 9)),
        date(2027, 5, 10), True, True, False, id="015",
    ),
    pytest.param(
        ZAWARCIE, _d(doreczenie=None, termin_umowny=date(2027, 5, 10)),
        date(2027, 5, 10), False, False, False, id="016",
    ),
    pytest.param(
        ZAWARCIE, _d(doreczenie=date(2027, 3, 10), termin_umowny=date(2027, 5, 10)),
        date(2027, 5, 10), False, False, False, id="017",
    ),
    pytest.param(
        ZAWARCIE, _d(doreczenie=date(2027, 3, 12), termin_umowny=date(2027, 5, 12)),
        date(2027, 5, 11), True, True, False, id="018",
    ),
    pytest.param(
        ZAWARCIE,
        _d(badanie_zakonczone=date(2027, 3, 18), doreczenie=date(2027, 3, 17), termin_umowny=date(2027, 5, 18)),
        date(2027, 5, 17), True, True, False, id="019",
    ),
    pytest.param(
        ZAWARCIE,
        _d(badanie_zakonczone=date(2027, 3, 18), doreczenie=date(2027, 3, 18), termin_umowny=date(2027, 5, 18)),
        date(2027, 5, 17), True, True, False, id="020",
    ),
    pytest.param(
        ZAWARCIE,
        _d(badanie_zakonczone=date(2027, 3, 18), doreczenie=date(2027, 3, 19), termin_umowny=date(2027, 5, 18)),
        date(2027, 5, 18), False, False, False, id="021",
    ),
    pytest.param(
        ZAWARCIE,
        _d(otrzymanie=date(2027, 3, 10), doreczenie=date(2027, 3, 10), termin_umowny=date(2027, 5, 11)),
        date(2027, 5, 10), True, True, False, id="022",
    ),
    pytest.param(
        ZAWARCIE,
        _d(otrzymanie=date(2027, 6, 2), doreczenie=date(2027, 6, 2), termin_umowny=date(2027, 7, 31)),
        date(2027, 8, 2), False, False, False, id="023",
    ),
    pytest.param(
        ZAWARCIE,
        _d(otrzymanie=date(2027, 7, 2), doreczenie=date(2027, 7, 2), termin_umowny=date(2027, 8, 31)),
        date(2027, 8, 31), False, False, False, id="024",
    ),
    pytest.param(
        date(2025, 1, 2),
        _d(otrzymanie=date(2025, 1, 2), doreczenie=date(2025, 1, 2), termin_umowny=date(2025, 3, 3)),
        date(2025, 3, 3), False, False, False, id="025",
    ),
    pytest.param(
        date(2020, 1, 1),
        _d(otrzymanie=date(2020, 1, 2), doreczenie=date(2020, 1, 2), termin_umowny=date(2020, 3, 3)),
        date(2020, 3, 2), True, True, False, id="027",
    ),
    pytest.param(
        ZAWARCIE,
        _d(badanie_zakonczone=date(2027, 4, 9), termin_umowny=date(2027, 6, 8)),
        date(2027, 6, 8), False, False, False, id="031",
    ),
    pytest.param(
        ZAWARCIE,
        _d(badanie_zakonczone=date(2027, 4, 10), termin_umowny=date(2027, 6, 10)),
        date(2027, 6, 9), True, True, False, id="032",
    ),
]


@pytest.mark.parametrize(("zawarcie", "dane", "najpozniejszy", "przekracza", "ustawowy", "mozna"), PRZYKLADY)
def test_przyklad_terminu_zaplaty(
    zawarcie: date,
    dane: DaneTerminuZaplaty,
    najpozniejszy: date,
    przekracza: bool,
    ustawowy: bool,
    mozna: bool,
) -> None:
    wynik = _licz(zawarcie, dane)
    assert wynik.najpozniejszy_dzien_zaplaty == najpozniejszy
    assert wynik.przekracza_limit is przekracza
    assert wynik.termin_ustawowy is ustawowy
    assert wynik.mozna_odstapic is mozna


# (zawarcie, dane, kod odmowy, pole formularza)
ODMOWY = [
    pytest.param(ZAWARCIE, _d(termin_umowny=date(2027, 5, 11), dluzszy_uzgodniony=None),
                 "ordynacja.termin_bez_oceny", "dluzszy_uzgodniony", id="005"),
    pytest.param(date(2019, 12, 31), _d(), "przepisy.brak_reguly", None, id="026"),
    pytest.param(ZAWARCIE, _d(badanie_zakonczone=date(2027, 3, 10)),
                 "ordynacja.badanie_przed_otrzymaniem", "badanie_zakonczone", id="028"),
    pytest.param(ZAWARCIE, _d(dluznik=RodzajDluznika.PUBLICZNY, duzy_wobec_mniejszego=True),
                 "ordynacja.sprzeczny_dluznik", "duzy_wobec_mniejszego", id="029"),
    pytest.param(ZAWARCIE, _d(badanie_zakonczone=date(2027, 4, 11), termin_umowny=date(2027, 5, 10)),
                 "ordynacja.badanie_za_dlugie", "badanie_zakonczone", id="033"),
]


@pytest.mark.parametrize(("zawarcie", "dane", "kod", "pole"), ODMOWY)
def test_odmowa_terminu_zaplaty(zawarcie: date, dane: DaneTerminuZaplaty, kod: str, pole: str | None) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(zawarcie, dane)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


@pytest.mark.parametrize(
    ("dane", "pierwszy_dzien"),
    [
        pytest.param(_d(termin_umowny=date(2027, 5, 10)), date(2027, 5, 11), id="002"),
        pytest.param(_d(termin_umowny=date(2027, 5, 11), dluzszy_uzgodniony=True), date(2027, 5, 12), id="004"),
        pytest.param(
            _d(otrzymanie=date(2027, 6, 2), doreczenie=date(2027, 6, 2), termin_umowny=date(2027, 7, 31)),
            date(2027, 8, 3), id="023",
        ),
    ],
)
def test_pierwszy_dzien_opoznienia(dane: DaneTerminuZaplaty, pierwszy_dzien: date) -> None:
    assert _licz(ZAWARCIE, dane).pierwszy_dzien_opoznienia == pierwszy_dzien


def test_spolka_zoo_ma_ten_sam_wynik_co_przyklad_002() -> None:
    wynik = _licz(ZAWARCIE, _d(termin_umowny=date(2027, 5, 10)), SPOLKA_ZOO)
    assert wynik.najpozniejszy_dzien_zaplaty == date(2027, 5, 10)
    assert wynik.przekracza_limit is False


def test_duzy_dluznik_ponad_120_dni_dodaje_uwage_o_dwoch_odczytach() -> None:
    # Termin 10.07.2027 przekracza 120 dni od 11.03.2027. Odczyt B dawałby odstąpienie, więc program zostawia odczyt A i pokazuje uwagę.
    obliczenie = policz(
        TERMIN_ZAPLATY_UMOWY, _d(duzy_wobec_mniejszego=True, termin_umowny=date(2027, 7, 10)),
        cechy=JDG, na_dzien=ZAWARCIE, przepisy=PRZEPISY,
    )
    assert obliczenie.ustalenie("mozna_odstapic").wartosc is False
    assert "uwaga" in {ustalenie.klucz for ustalenie in obliczenie.ustalenia}


def test_duzy_dluznik_rowno_120_dni_bez_uwagi() -> None:
    obliczenie = policz(
        TERMIN_ZAPLATY_UMOWY, _d(duzy_wobec_mniejszego=True, termin_umowny=date(2027, 7, 9)),
        cechy=JDG, na_dzien=ZAWARCIE, przepisy=PRZEPISY,
    )
    assert obliczenie.ustalenie("ponad_120_dni").wartosc is False
    assert "uwaga" not in {ustalenie.klucz for ustalenie in obliczenie.ustalenia}
