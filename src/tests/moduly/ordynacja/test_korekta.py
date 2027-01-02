"""Prawo do korekty przy postępowaniach z art. 81b. Oczekiwane wartości są z przykładów 6-11 do 6-22 w N11-1-6, nie z kodu."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import usluga_korekta
from eliczydlo.moduly.ordynacja.dane_korekta import DaneKorekty81b
from eliczydlo.moduly.ordynacja.dane_postepowania import PodatekPostepowania, Postepowanie, RodzajPostepowania
from eliczydlo.moduly.ordynacja.reguly_korekta import PRAWO_DO_KOREKTY
from eliczydlo.moduly.ordynacja.usluga_korekta import sprawdz_korekte
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
OKRES = Okres(date(2026, 4, 1), date(2026, 4, 30))
KONTROLA = RodzajPostepowania.KONTROLA
POSTEPOWANIE = RodzajPostepowania.POSTEPOWANIE
UNIKANIE = RodzajPostepowania.UNIKANIE


def _sprawa(
    rodzaj: RodzajPostepowania,
    wszczeto: date,
    *,
    zakonczono: date | None = None,
    decyzja: bool | None = None,
    doreczono: date | None = None,
    id_: int = 1,
) -> Postepowanie:
    return Postepowanie(
        id=id_,
        rodzaj=rodzaj,
        organ="Urząd testowy",
        podatek=PodatekPostepowania.PIT,
        okres=OKRES,
        wszczeto=wszczeto,
        zakonczono=zakonczono,
        decyzja=decyzja,
        doreczono_zawiadomienie=doreczono,
    )


def _licz(dzien: date, sprawy: tuple[Postepowanie, ...] = (), korekty: tuple[date, ...] = ()) -> tuple[bool, str, bool]:
    dane = DaneKorekty81b(dzien=dzien, postepowania=sprawy, korekty_zlozone=korekty)
    obliczenie = policz(PRAWO_DO_KOREKTY, dane, cechy=JDG, na_dzien=dzien, przepisy=PRZEPISY)
    wolno = obliczenie.ustalenie("wolno").wartosc
    przyczyna = obliczenie.ustalenie("przyczyna").wartosc
    uzasadnienie = obliczenie.ustalenie("wymaga_uzasadnienia").wartosc
    assert isinstance(wolno, bool)
    assert isinstance(przyczyna, str)
    assert isinstance(uzasadnienie, bool)
    return wolno, przyczyna, uzasadnienie


# (dzień, postępowania, korekty z poprzednich dni, oczekiwane: wolno, przyczyna, wymaga uzasadnienia)
@pytest.mark.parametrize(
    ("dzien", "sprawy", "korekty", "oczekiwane"),
    [
        pytest.param(date(2026, 4, 9), (), (), (True, "BRAK", False), id="6-11"),
        pytest.param(
            date(2026, 4, 9),
            (_sprawa(KONTROLA, date(2026, 4, 10)),),
            (),
            (True, "BRAK", False),
            id="6-12-przed-wszczeciem",
        ),
        pytest.param(
            date(2026, 4, 10),
            (_sprawa(KONTROLA, date(2026, 4, 10)),),
            (),
            (False, "TRWA", False),
            id="6-12-trwa",
        ),
        pytest.param(
            date(2026, 5, 21),
            (_sprawa(KONTROLA, date(2026, 4, 10), zakonczono=date(2026, 5, 20)),),
            (),
            (True, "BRAK", False),
            id="6-13",
        ),
        pytest.param(
            date(2026, 5, 21),
            (_sprawa(POSTEPOWANIE, date(2026, 4, 10), zakonczono=date(2026, 5, 20), decyzja=True),),
            (),
            (False, "DECYZJA", False),
            id="6-14",
        ),
        pytest.param(
            date(2026, 5, 20),
            (_sprawa(KONTROLA, date(2026, 4, 10), zakonczono=date(2026, 5, 20)),),
            (),
            (False, "TRWA", False),
            id="6-15",
        ),
        pytest.param(
            date(2026, 4, 24),
            (_sprawa(UNIKANIE, date(2026, 4, 10), doreczono=date(2026, 4, 10)),),
            (),
            (True, "BRAK", True),
            id="6-16-w-terminie",
        ),
        pytest.param(
            date(2026, 4, 25),
            (_sprawa(UNIKANIE, date(2026, 4, 10), doreczono=date(2026, 4, 10)),),
            (),
            (False, "PO_TERMINIE_119G", False),
            id="6-16-po-terminie",
        ),
        pytest.param(
            date(2026, 4, 24),
            (_sprawa(UNIKANIE, date(2026, 4, 10), doreczono=date(2026, 4, 10)),),
            (date(2026, 4, 15),),
            (False, "PO_TERMINIE_119G", False),
            id="6-17-korekta-po-doreczeniu",
        ),
        pytest.param(
            date(2026, 4, 24),
            (_sprawa(UNIKANIE, date(2026, 4, 10), doreczono=date(2026, 4, 10)),),
            (date(2026, 4, 9),),
            (True, "BRAK", True),
            id="6-17-korekta-przed-doreczeniem",
        ),
        pytest.param(
            date(2026, 5, 21),
            (_sprawa(POSTEPOWANIE, date(2026, 4, 10), zakonczono=date(2026, 5, 20), decyzja=False),),
            (),
            (True, "BRAK", False),
            id="6-21",
        ),
        pytest.param(
            date(2026, 4, 9),
            (_sprawa(UNIKANIE, date(2026, 3, 1), doreczono=date(2026, 4, 10)),),
            (date(2026, 4, 9),),
            (False, "TRWA", False),
            id="6-22",
        ),
        pytest.param(
            date(2026, 4, 10),
            (
                _sprawa(KONTROLA, date(2026, 4, 1), zakonczono=date(2026, 4, 5), id_=1),
                _sprawa(POSTEPOWANIE, date(2026, 4, 1), id_=2),
            ),
            (),
            (False, "TRWA", False),
            id="jeden-wynik-nie-rozstrzyga-calosci",
        ),
        pytest.param(
            date(2026, 4, 10),
            (_sprawa(POSTEPOWANIE, date(2026, 4, 20), decyzja=True),),
            (),
            (True, "BRAK", False),
            id="postepowanie-wszczete-po-dniu-pominiete",
        ),
    ],
)
def test_przyklady_prawa_do_korekty(
    dzien: date,
    sprawy: tuple[Postepowanie, ...],
    korekty: tuple[date, ...],
    oczekiwane: tuple[bool, str, bool],
) -> None:
    assert _licz(dzien, sprawy, korekty) == oczekiwane


def test_termin_119g_przesuwa_sie_z_soboty_na_nastepny_dzien_roboczy() -> None:
    # Doręczenie 11.04.2026 daje 14 dni na 25.04.2026, czyli sobotę; termin kończy się 27.04.2026.
    sprawa = _sprawa(UNIKANIE, date(2026, 4, 1), doreczono=date(2026, 4, 11))
    assert _licz(date(2026, 4, 27), (sprawa,)) == (True, "BRAK", True)
    assert _licz(date(2026, 4, 28), (sprawa,)) == (False, "PO_TERMINIE_119G", False)


def test_termin_119g_z_tekstu_z_2025_roku() -> None:
    # Dla 2025 roku termin liczy się z tekstu DU/2025/111: doręczenie 10.01.2025 daje 24.01.2025.
    sprawa = _sprawa(UNIKANIE, date(2025, 1, 1), doreczono=date(2025, 1, 10))
    assert _licz(date(2025, 1, 24), (sprawa,)) == (True, "BRAK", True)
    assert _licz(date(2025, 1, 25), (sprawa,)) == (False, "PO_TERMINIE_119G", False)


def test_przyklad_6_18_unikanie_bez_doreczenia_odmawia_z_kodem() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(date(2026, 4, 24), (_sprawa(UNIKANIE, date(2026, 4, 10)),))
    assert blad.value.kod == "ordynacja.korekta_119g_bez_doreczenia"
    assert blad.value.pole == "postepowania.0.doreczono_zawiadomienie"


def test_przyklad_6_19_zakonczone_postepowanie_bez_wyniku_odmawia_z_kodem() -> None:
    sprawa = _sprawa(POSTEPOWANIE, date(2026, 4, 10), zakonczono=date(2026, 5, 20), decyzja=None)
    with pytest.raises(Odmowa) as blad:
        _licz(date(2026, 5, 21), (sprawa,))
    assert blad.value.kod == "ordynacja.brak_wyniku_postepowania"
    assert blad.value.pole == "postepowania.0.decyzja"


def test_odmowa_wskazuje_pole_postepowania_z_jego_numerem_w_liscie() -> None:
    # Pierwsze postępowanie jest zakończone przed korektą, więc odpada; odmowa dotyczy drugiego, z indeksem 1.
    zakonczone = _sprawa(KONTROLA, date(2026, 4, 1), zakonczono=date(2026, 4, 5), id_=1)
    unikanie = _sprawa(UNIKANIE, date(2026, 4, 10), id_=2)
    with pytest.raises(Odmowa) as blad:
        _licz(date(2026, 4, 24), (zakonczone, unikanie))
    assert blad.value.kod == "ordynacja.korekta_119g_bez_doreczenia"
    assert blad.value.pole == "postepowania.1.doreczono_zawiadomienie"


@pytest.fixture
def kontekst(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "korekta.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=PRZEPISY)
    conn.close()


@pytest.mark.parametrize(
    ("dzien", "sprawa", "kod"),
    [
        pytest.param(
            date(2026, 4, 10),
            _sprawa(KONTROLA, date(2026, 4, 10)),
            "ordynacja.korekta_zawieszona",
            id="6-20-trwa",
        ),
        pytest.param(
            date(2026, 5, 21),
            _sprawa(POSTEPOWANIE, date(2026, 4, 10), zakonczono=date(2026, 5, 20), decyzja=True),
            "ordynacja.korekta_po_decyzji",
            id="6-20-decyzja",
        ),
        pytest.param(
            date(2026, 4, 25),
            _sprawa(UNIKANIE, date(2026, 4, 10), doreczono=date(2026, 4, 10)),
            "ordynacja.korekta_119g_po_terminie",
            id="6-20-po-terminie",
        ),
    ],
)
def test_przyklad_6_20_sprawdz_korekte_odmawia_z_kodem(
    monkeypatch: pytest.MonkeyPatch,
    kontekst: Kontekst,
    dzien: date,
    sprawa: Postepowanie,
    kod: str,
) -> None:
    monkeypatch.setattr(usluga_korekta, "postepowania", lambda k, podatek, okres: (sprawa,))
    with pytest.raises(Odmowa) as blad:
        sprawdz_korekte(kontekst, PodatekPostepowania.PIT, OKRES, dzien, ())
    assert blad.value.kod == kod


def test_sprawdz_korekte_przepuszcza_gdy_wolno(monkeypatch: pytest.MonkeyPatch, kontekst: Kontekst) -> None:
    sprawa = _sprawa(POSTEPOWANIE, date(2026, 4, 10), zakonczono=date(2026, 5, 20), decyzja=False)
    monkeypatch.setattr(usluga_korekta, "postepowania", lambda k, podatek, okres: (sprawa,))
    sprawdz_korekte(kontekst, PodatekPostepowania.PIT, OKRES, date(2026, 5, 21), ())
