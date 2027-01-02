"""Termin dosłania faktury offline: wartości z ręcznie policzonych przykładów, odmowy z kodami i polami."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.faktury.dane_doslanie import DaneDoslania, KomunikatAwarii, TrybOffline
from eliczydlo.moduly.faktury.reguly import TERMIN_DOSLANIA
from eliczydlo.przepisy.kalendarz import czy_roboczy
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

# Spółka z o.o. na księgach rachunkowych. Termin nie zależy od formy, co sprawdza osobny test.
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
JDG_KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.ZWOLNIONY,
)


def _komunikat(zamieszczono: date, koniec: date | None = None, srodki: bool = False) -> KomunikatAwarii:
    return KomunikatAwarii(zamieszczono=zamieszczono, koniec=koniec, srodki_przekazu=srodki)


def _policz(wystawiono: date, dane: DaneDoslania, cechy: Cechy = SPOLKA_ZOO) -> Obliczenie:
    return policz(TERMIN_DOSLANIA, dane, cechy=cechy, na_dzien=wystawiono, przepisy=PRZEPISY)


def _dosylka(wynik: Obliczenie) -> bool:
    wartosc = wynik.ustalenie("dosylka_wymagana").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


# Dosyłka jest wymagana, a termin wypada w dniu wyliczonym ręcznie z dni roboczych i komunikatów.
@pytest.mark.parametrize(
    ("wystawiono", "dane", "termin", "w_terminie"),
    [
        pytest.param(date(2026, 2, 6), DaneDoslania(TrybOffline.OFFLINE24, None, ()), date(2026, 2, 9), {}, id="001"),
        pytest.param(date(2027, 4, 30), DaneDoslania(TrybOffline.OFFLINE24, None, ()), date(2027, 5, 4), {}, id="002"),
        pytest.param(date(2026, 12, 23), DaneDoslania(TrybOffline.OFFLINE24, None, ()), date(2026, 12, 28), {}, id="003"),
        pytest.param(
            date(2027, 1, 2), DaneDoslania(TrybOffline.NIEDOSTEPNOSC, date(2027, 1, 5), ()), date(2027, 1, 7), {}, id="004"
        ),
        pytest.param(
            date(2027, 1, 4), DaneDoslania(TrybOffline.AWARIA, date(2027, 1, 4), ()), date(2027, 1, 14), {}, id="005"
        ),
        pytest.param(
            date(2027, 1, 4),
            DaneDoslania(TrybOffline.AWARIA, date(2027, 1, 4), (_komunikat(date(2027, 1, 13), date(2027, 1, 15)),)),
            date(2027, 1, 26),
            {0: True},
            id="006",
        ),
        pytest.param(
            date(2027, 1, 4),
            DaneDoslania(TrybOffline.AWARIA, date(2027, 1, 4), (_komunikat(date(2027, 1, 14), date(2027, 1, 15)),)),
            date(2027, 1, 26),
            {0: True},
            id="007",
        ),
        pytest.param(
            date(2027, 1, 4),
            DaneDoslania(TrybOffline.AWARIA, date(2027, 1, 4), (_komunikat(date(2027, 1, 15), date(2027, 1, 15)),)),
            date(2027, 1, 14),
            {0: False},
            id="008",
        ),
        pytest.param(
            date(2027, 1, 2),
            DaneDoslania(TrybOffline.NIEDOSTEPNOSC, date(2027, 1, 5), (_komunikat(date(2027, 1, 7), date(2027, 1, 8)),)),
            date(2027, 1, 19),
            {0: True},
            id="012",
        ),
        pytest.param(
            date(2026, 2, 6),
            DaneDoslania(TrybOffline.OFFLINE24, None, (_komunikat(date(2026, 2, 9), date(2026, 2, 10)),)),
            date(2026, 2, 19),
            {0: True},
            id="013",
        ),
        pytest.param(
            date(2026, 2, 6),
            DaneDoslania(TrybOffline.OFFLINE24, None, (_komunikat(date(2026, 2, 10), date(2026, 2, 11)),)),
            date(2026, 2, 9),
            {0: False},
            id="014",
        ),
        pytest.param(date(2026, 2, 1), DaneDoslania(TrybOffline.OFFLINE24, None, ()), date(2026, 2, 2), {}, id="020"),
    ],
)
def test_termin_dosylki_z_przykladu(
    wystawiono: date, dane: DaneDoslania, termin: date, w_terminie: dict[int, bool]
) -> None:
    wynik = _policz(wystawiono, dane)
    assert _dosylka(wynik) is True
    assert wynik.ustalenie("termin_doslania").wartosc == termin
    for i, oczekiwane in w_terminie.items():
        assert wynik.ustalenie(f"w_terminie.{i}").wartosc is oczekiwane


# Komunikat w środkach przekazu albo awaria całkowita znoszą dosyłkę, a od tego zależy, czy komunikat jest w terminie.
@pytest.mark.parametrize(
    ("wystawiono", "dane", "w_terminie"),
    [
        pytest.param(date(2027, 1, 4), DaneDoslania(TrybOffline.AWARIA_CALKOWITA, None, ()), {}, id="009"),
        pytest.param(
            date(2027, 1, 4),
            DaneDoslania(TrybOffline.AWARIA, date(2027, 1, 4), (_komunikat(date(2027, 1, 8), srodki=True),)),
            {0: True},
            id="010",
        ),
        pytest.param(
            date(2027, 1, 2),
            DaneDoslania(TrybOffline.NIEDOSTEPNOSC, date(2027, 1, 5), (_komunikat(date(2027, 1, 7), srodki=True),)),
            {0: True},
            id="011",
        ),
        pytest.param(
            date(2026, 2, 6),
            DaneDoslania(TrybOffline.OFFLINE24, None, (_komunikat(date(2026, 2, 10), srodki=True),)),
            {0: False},
            id="015",
        ),
        pytest.param(
            date(2026, 2, 6),
            DaneDoslania(TrybOffline.OFFLINE24, None, (_komunikat(date(2026, 2, 9), srodki=True),)),
            {0: True},
            id="022",
        ),
    ],
)
def test_komunikat_w_srodkach_przekazu_znosi_dosylke(
    wystawiono: date, dane: DaneDoslania, w_terminie: dict[int, bool]
) -> None:
    wynik = _policz(wystawiono, dane)
    assert _dosylka(wynik) is False
    assert not any(ustalenie.klucz == "termin_doslania" for ustalenie in wynik.ustalenia)
    for i, oczekiwane in w_terminie.items():
        assert wynik.ustalenie(f"w_terminie.{i}").wartosc is oczekiwane


# Odmowa podaje kod i pole formularza. Bez granicy terminu nie wolno go zgadywać, więc jest odmowa.
@pytest.mark.parametrize(
    ("wystawiono", "dane", "kod", "pole"),
    [
        pytest.param(
            date(2027, 1, 4),
            DaneDoslania(TrybOffline.AWARIA, None, ()),
            "faktury.przyczyna_trwa",
            "koniec_przyczyny",
            id="016",
        ),
        pytest.param(
            date(2027, 1, 2),
            DaneDoslania(TrybOffline.NIEDOSTEPNOSC, None, ()),
            "faktury.przyczyna_trwa",
            "koniec_przyczyny",
            id="016-niedostepnosc",
        ),
        pytest.param(
            date(2027, 1, 4),
            DaneDoslania(TrybOffline.AWARIA, date(2027, 1, 4), (_komunikat(date(2027, 1, 13)),)),
            "faktury.przyczyna_trwa",
            "koniec_przyczyny",
            id="017",
        ),
        # Koniec pierwotnej awarii nie jest znany, więc kolejny komunikat o awarii nie wyznacza terminu.
        pytest.param(
            date(2027, 1, 4),
            DaneDoslania(TrybOffline.AWARIA, None, (_komunikat(date(2027, 1, 5), date(2027, 1, 8)),)),
            "faktury.przyczyna_trwa",
            "koniec_przyczyny",
            id="021",
        ),
        pytest.param(
            date(2026, 2, 6),
            DaneDoslania(TrybOffline.OFFLINE24, None, (_komunikat(date(2026, 2, 5), date(2026, 2, 9)),)),
            "faktury.komunikat_przed_wystawieniem",
            "kolejne.0.zamieszczono",
            id="018",
        ),
        pytest.param(
            date(2026, 2, 6),
            DaneDoslania(TrybOffline.OFFLINE24, None, (_komunikat(date(2026, 2, 9), date(2026, 2, 8)),)),
            "faktury.koniec_przed_poczatkiem",
            "kolejne.0.koniec",
            id="019",
        ),
    ],
)
def test_odmowa_z_kodem_i_polem(wystawiono: date, dane: DaneDoslania, kod: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(wystawiono, dane)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


def test_komunikaty_nieposortowane_to_blad_wywolania() -> None:
    dane = DaneDoslania(
        TrybOffline.OFFLINE24, None, (_komunikat(date(2026, 2, 9)), _komunikat(date(2026, 2, 7), date(2026, 2, 8)))
    )
    with pytest.raises(ValueError):
        _policz(date(2026, 2, 6), dane)


def test_termin_nie_zalezy_od_formy() -> None:
    dane = DaneDoslania(TrybOffline.OFFLINE24, None, ())
    wynik = _policz(date(2026, 2, 6), dane, cechy=JDG_KPIR)
    assert wynik.ustalenie("termin_doslania").wartosc == date(2026, 2, 9)


@pytest.mark.parametrize(
    "klucz", ["faktury.doslanie_offline24", "faktury.doslanie_awaria", "faktury.doslanie_niedostepnosc"]
)
def test_termin_wypada_w_dniu_roboczym(klucz: str) -> None:
    # Termin po dniach roboczych nie wymaga przesunięcia, więc zawsze wypada w dzień roboczy.
    for zdarzenie in (date(2026, 12, 23), date(2027, 1, 2), date(2027, 4, 30)):
        assert czy_roboczy(PRZEPISY.termin(klucz, zdarzenie).dzien)


def test_wigilia_2025_jest_dniem_wolnym() -> None:
    assert czy_roboczy(date(2025, 12, 24)) is False
    assert czy_roboczy(date(2024, 12, 24)) is True
