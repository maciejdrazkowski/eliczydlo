"""Łańcuch wersji dokumentu i czas zakończenia zadania kolejki: odmowy i mapowanie numerów po przeniesieniu."""

from __future__ import annotations

import pytest

from eliczydlo.przeniesienie.cel import Pochodzenie
from eliczydlo.przeniesienie.moduly import rdzen_dokumenty

KOD = "przeniesienie.zapis_odrzucony"
KOD_WISZACE = "przeniesienie.wiszace_wskazanie"


class _Cel:
    """Zapis bez bazy. Numery nowych wierszy podaje słownik, a wstawienia i odmowy zbiera w listach."""

    def __init__(self, nowe: dict[tuple[str, str, str], int] | None = None) -> None:
        self._nowe = nowe or {}
        self.wstawione: list[tuple[str, dict[str, object]]] = []
        self.odmowy: list[tuple[str, str]] = []

    def nowe_id(self, z: Pochodzenie, nowa_tabela: str) -> int | None:
        return self._nowe.get((z.stara_tabela, z.stare_id, nowa_tabela))

    def wstaw(self, tabela: str, wiersz: dict[str, object], *, zrodla: tuple[Pochodzenie, ...], id: int | None = None,
              zatwierdzono: str | None = None) -> int:
        self.wstawione.append((tabela, dict(wiersz)))
        return 500 + len(self.wstawione)

    def odmowa(self, kod: str, zrodla: tuple[Pochodzenie, ...], opis: str, co_dalej: str) -> None:
        self.odmowy.append((kod, opis))

    def wiersze(self, tabela: str) -> list[dict[str, object]]:
        return [wiersz for nazwa, wiersz in self.wstawione if nazwa == tabela]


def _dokument(id_: int, poprzednia: int | None) -> dict[str, object]:
    return {
        "id": id_,
        "rodzaj": "faktura_zakupu",
        "zrodlo": "import",
        "numer_dokumentu": "FV/1/2026",
        "nr_ksef": None,
        "kontrahent_nip": "1122003017",
        "data_dokumentu": "2026-10-20",
        "kwota_brutto": "1230.00",
        "hash_sha256": None,
        "rozmiar_bajtow": 2048,
        "sciezka": f"skany/{id_}.pdf",
        "wersja": 1 if poprzednia is None else 2,
        "poprzednia_wersja_id": poprzednia,
        "encja_typ": None,
        "encja_id": None,
        "dodano_ts": "2027-01-02T09:00:00.000Z",
    }


def _zadanie(id_: int, stan: str, zakonczono: str | None) -> dict[str, object]:
    return {
        "id": id_,
        "token_operacji": f"tok-{id_}",
        "rodzaj": "eksport",
        "parametry": '{"ile": 2}',
        "stan": stan,
        "wynik": "wynik-tekst",
        "zlecono_ts": "2027-01-02 09:00:00",
        "rozpoczeto_ts": "2027-01-02 09:05:00",
        "zakonczono_ts": zakonczono,
        "command_id": "cmd-1",
        "entity_id": "",
    }


def test_wersja_2_wskazuje_nowy_numer_wersji_1_po_przeniesieniu() -> None:
    # Stary numer wersji 1 to 5, a w nowej bazie ten sam dokument ma numer 42. Wersja 2 ma wskazywać 42.
    c = _Cel({("dokument", "5", "dokument"): 42})

    rdzen_dokumenty._dokument(_dokument(8, poprzednia=5), c)

    assert c.odmowy == []
    assert [w["poprzednia_wersja_id"] for w in c.wiersze("dokument")] == [42]


def test_brak_poprzedniej_wersji_w_nowej_bazie_to_odmowa_bez_dokumentu() -> None:
    c = _Cel({})

    rdzen_dokumenty._dokument(_dokument(8, poprzednia=5), c)

    assert [kod for kod, _ in c.odmowy] == [KOD_WISZACE]
    assert "Poprzednia wersja dokumentu nie ma wiersza w nowej bazie." in c.odmowy[0][1]
    assert c.wstawione == []


def test_dokument_bez_poprzedniej_wersji_zapisuje_brak_wskazania() -> None:
    c = _Cel()

    rdzen_dokumenty._dokument(_dokument(1, poprzednia=None), c)

    assert c.odmowy == []
    assert [w["poprzednia_wersja_id"] for w in c.wiersze("dokument")] == [None]


@pytest.mark.parametrize("stan", ["zakonczone", "blad"])
def test_zadanie_zakonczone_albo_z_bledem_bez_czasu_zakonczenia_to_odmowa(stan: str) -> None:
    c = _Cel()

    rdzen_dokumenty._zadanie(_zadanie(1, stan, None), c)

    assert c.wiersze("wykonanie_operacji") == []
    assert [kod for kod, _ in c.odmowy] == [KOD]
    assert stan in c.odmowy[0][1]


def test_zadanie_w_toku_bez_czasu_zakonczenia_dostaje_czas_rozpoczecia() -> None:
    c = _Cel()

    rdzen_dokumenty._zadanie(_zadanie(2, "w_toku", None), c)

    assert c.odmowy == []
    [wiersz] = c.wiersze("wykonanie_operacji")
    assert wiersz["stan"] == "niepewne"
    assert wiersz["zakonczono"] == "2027-01-02 09:05:00"


def test_zadanie_zakonczone_z_czasem_zachowuje_czas_zakonczenia() -> None:
    c = _Cel()

    rdzen_dokumenty._zadanie(_zadanie(3, "zakonczone", "2027-01-02 09:30:00"), c)

    assert c.odmowy == []
    [wiersz] = c.wiersze("wykonanie_operacji")
    assert wiersz["stan"] == "wykonane"
    assert wiersz["zakonczono"] == "2027-01-02 09:30:00"
