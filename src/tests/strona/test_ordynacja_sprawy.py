"""Ekran „Sprawy urzędowe”: filtry, liczby, pusta lista, panel z odsyłaczami i przyciski „Dodaj” z N11-3-10.

Zegar 20.01.2027. Źródła są fikcyjne i podmieniane na poziomie usług; ekran nic nie liczy, więc sprawdza się to, co składa.
"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from typing import cast
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.ordynacja import (
    usluga_decyzja,
    usluga_interpretacja,
    usluga_mdr,
    usluga_pelnomocnictwo,
    usluga_pisma,
    usluga_postepowania,
)
from eliczydlo.moduly.ordynacja.dane_decyzja import WynikDecyzji
from eliczydlo.moduly.ordynacja.dane_interpretacja import InterpretacjaNaLiscie
from eliczydlo.moduly.ordynacja.dane_pisma import Nadawca, SposobPisma, StanPisma
from eliczydlo.moduly.ordynacja.dane_postepowania import ListaPostepowan
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.dzialy import nieznane_grupy
from eliczydlo.strona.ekrany import EKRANY, StanEkranu
from eliczydlo.strona.ekrany import ordynacja_sprawy as ekran
from eliczydlo.strona.ekrany.ordynacja_sprawy import DaneEkranuSprawy
from eliczydlo.strona.menu import sprawdz_ekrany
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import Rama

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 20, 12, 0, tzinfo=WARSZAWA))
CSRF = "token-testowy"
BLOKADA_ZAKONCZONA = "Ta sprawa jest już zakończona."
DODAJ_OCZEKIWANE = {
    "ordynacja.pismo_zapisz",
    "ordynacja.postepowanie_dodaj",
    "ordynacja.decyzja_dodaj",
    "ordynacja.interpretacja_dodaj",
    "ordynacja.mdr_dodaj",
    "ordynacja.pelnomocnictwo_dodaj",
}


def _pismo(id_: int, *, doreczono: date | None = date(2027, 1, 5), odpowiedz_do: date | None = None,
           odpowiedziano: date | None = None, zalatwiono: date | None = None) -> StanPisma:
    return StanPisma(
        id=id_,
        nadawca=Nadawca.KAS,
        organ="Urząd Skarbowy Testowy",
        znak=f"ZN-{id_}",
        doreczono=doreczono,
        zalozone=True,
        doreczenie_najpozniej=None,
        odpowiedz_do=odpowiedz_do,
        odpowiedziano=odpowiedziano,
        w_terminie=None,
        zalatwiono=zalatwiono,
        uwaga="",
        sposob=SposobPisma.E_DORECZENIE,
        data_odebrania=None,
    )


def _interpretacja(id_: int) -> InterpretacjaNaLiscie:
    return InterpretacjaNaLiscie(
        id=id_,
        znak=f"DKP-{id_}",
        zakres="VAT, usługi transgraniczne",
        wydac_do=date(2027, 3, 1),
        wydano=None,
        otwarta=True,
    )


def _k() -> Kontekst:
    return cast(Kontekst, SimpleNamespace(zegar=ZEGAR))


def _stan(parametry: dict[str, str]) -> StanEkranu:
    return cast(StanEkranu, SimpleNamespace(parametry=tuple(parametry.items()), komunikat=None))


def _zrodla(
    monkeypatch: pytest.MonkeyPatch,
    *,
    pisma: tuple[StanPisma, ...] = (),
    interpretacje: tuple[InterpretacjaNaLiscie, ...] = (),
    interpretacje_blad: Exception | None = None,
) -> None:
    def zrodlo_interpretacji(k: Kontekst) -> tuple[InterpretacjaNaLiscie, ...]:
        if interpretacje_blad is not None:
            raise interpretacje_blad
        return interpretacje

    monkeypatch.setattr(usluga_pisma, "pisma", lambda k: pisma)
    monkeypatch.setattr(usluga_postepowania, "lista_postepowan", lambda k, p: ListaPostepowan(wiersze=(), uwagi=()))
    monkeypatch.setattr(usluga_decyzja, "decyzje", lambda k: WynikDecyzji(wiersze=(), uwagi=()))
    monkeypatch.setattr(usluga_interpretacja, "interpretacje", zrodlo_interpretacji)
    monkeypatch.setattr(usluga_mdr, "mdr", lambda k: ())
    monkeypatch.setattr(usluga_pelnomocnictwo, "pelnomocnictwa", lambda k, dzien: ())


def _dane(
    monkeypatch: pytest.MonkeyPatch,
    parametry: dict[str, str],
    *,
    pisma: tuple[StanPisma, ...] = (),
    interpretacje: tuple[InterpretacjaNaLiscie, ...] = (),
    interpretacje_blad: Exception | None = None,
) -> DaneEkranuSprawy:
    _zrodla(monkeypatch, pisma=pisma, interpretacje=interpretacje, interpretacje_blad=interpretacje_blad)
    return cast(DaneEkranuSprawy, ekran.widok(_k(), _stan(parametry)).dane)


def _html(dane: DaneEkranuSprawy) -> str:
    return zbuduj_srodowisko(lambda: CSRF).get_template("ekrany/ordynacja_sprawy.html").render(rama=Rama(), e=dane)


def _etykiety(dane: DaneEkranuSprawy) -> list[str]:
    return [f.etykieta for f in dane.filtry]


def test_ekran_w_ekranach_i_w_menu_urzad() -> None:
    assert ekran.EKRAN in EKRANY
    assert ekran.EKRAN.menu == Menu("Urząd", 5)
    assert nieznane_grupy(REJESTR, EKRANY) == ()
    assert sprawdz_ekrany(REJESTR, EKRANY) == ()


def test_bez_parametrow_wlaczony_filtr_otwarte(monkeypatch: pytest.MonkeyPatch) -> None:
    dane = _dane(
        monkeypatch,
        {},
        pisma=(_pismo(1, odpowiedz_do=date(2027, 2, 1)), _pismo(2, odpowiedz_do=None, zalatwiono=date(2027, 1, 5))),
    )

    aktywne = {f.etykieta for f in dane.filtry if f.aktywny}
    assert aktywne == {"Otwarte (1)", "Wszystkie rodzaje"}
    assert "Wszystkie (2)" in _etykiety(dane)


def test_filtr_rodzaju_liczy_wybrany_stan(monkeypatch: pytest.MonkeyPatch) -> None:
    pisma = (
        _pismo(1, odpowiedz_do=date(2027, 2, 1)),
        _pismo(2, odpowiedz_do=date(2027, 2, 2)),
        _pismo(3, odpowiedz_do=None, zalatwiono=date(2027, 1, 5)),
    )

    otwarte = _dane(monkeypatch, {"rodzaj": "pismo"}, pisma=pisma)
    wszystkie = _dane(monkeypatch, {"rodzaj": "pismo", "stan": "wszystkie"}, pisma=pisma)

    assert "Pisma (2)" in _etykiety(otwarte)
    assert "Pisma (3)" in _etykiety(wszystkie)


def test_odmowa_zrodla_daje_filtr_ze_znakiem_zapytania(monkeypatch: pytest.MonkeyPatch) -> None:
    dane = _dane(
        monkeypatch,
        {},
        pisma=(_pismo(1, odpowiedz_do=date(2027, 2, 1)),),
        interpretacje_blad=Odmowa("ordynacja.interpretacja_nieznana", "Nie można pokazać wniosków.", "Spróbuj później."),
    )

    assert "Interpretacje (?)" in _etykiety(dane)
    assert [w.id for w in dane.tabela.wiersze] == ["1"]


def test_pusta_lista_otwarte_pokazuje_wszystkie(monkeypatch: pytest.MonkeyPatch) -> None:
    dane = _dane(monkeypatch, {})

    assert dane.tabela.wiersze == ()
    assert dane.tabela.pusto.zdanie == "Nie ma otwartych spraw."
    assert dane.pokaz_wszystkie == "/sprawy?stan=wszystkie"


def test_pusta_lista_wszystkie_bez_odsylacza(monkeypatch: pytest.MonkeyPatch) -> None:
    dane = _dane(monkeypatch, {"stan": "wszystkie"})

    assert dane.tabela.pusto.zdanie == "Nie ma zapisanych spraw."
    assert dane.pokaz_wszystkie == ""


def test_panel_pokazuje_powod_zablokowanej_czynnosci_i_odsylacz_otwartej(monkeypatch: pytest.MonkeyPatch) -> None:
    pisma = (
        _pismo(1, doreczono=None, odpowiedz_do=date(2027, 2, 1)),
        _pismo(2, odpowiedz_do=date(2027, 1, 18), odpowiedziano=date(2027, 1, 18)),
    )

    dane = _dane(monkeypatch, {"stan": "wszystkie", "wiersz": "2"}, pisma=pisma)

    assert dane.wybrana is not None
    powody = [c.powod for c in dane.wybrana.czynnosci if c.powod]
    assert BLOKADA_ZAKONCZONA in powody
    assert all(c.adres == "" for c in dane.wybrana.czynnosci if c.powod)


def test_odsylacz_czynnosci_niesie_numer_wpisu(monkeypatch: pytest.MonkeyPatch) -> None:
    dane = _dane(monkeypatch, {"wiersz": "1"}, pisma=(_pismo(1, doreczono=None, odpowiedz_do=date(2027, 2, 1)),))

    assert dane.wybrana is not None
    adresy = {c.etykieta: c.adres for c in dane.wybrana.czynnosci}
    assert adresy["Dzień odbioru"] == "/op/ordynacja/pismo_odbierz?pismo_id=1"


def test_przyciski_dodaj_sa_w_rejestrze(monkeypatch: pytest.MonkeyPatch) -> None:
    dane = _dane(monkeypatch, {})

    klucze = {c.adres.removeprefix("/op/").replace("/", ".", 1) for c in dane.dodaj}
    assert klucze == DODAJ_OCZEKIWANE
    for klucz in klucze:
        assert REJESTR.operacja(klucz).klucz == klucz


def test_html_pusta_lista_ma_zdanie_i_pokaz_wszystkie(monkeypatch: pytest.MonkeyPatch) -> None:
    html = _html(_dane(monkeypatch, {}))

    assert "Sprawy urzędowe" in html
    assert "Nie ma otwartych spraw." in html
    assert "Pokaż wszystkie" in html


def test_html_panel_pokazuje_blokade_i_odsylacz(monkeypatch: pytest.MonkeyPatch) -> None:
    pisma = (
        _pismo(1, doreczono=None, odpowiedz_do=date(2027, 2, 1)),
        _pismo(2, odpowiedz_do=date(2027, 1, 18), odpowiedziano=date(2027, 1, 18)),
    )

    html = _html(_dane(monkeypatch, {"stan": "wszystkie", "wiersz": "2"}, pisma=pisma))

    assert BLOKADA_ZAKONCZONA in html
    assert "/op/ordynacja/pismo_wycofaj?id=2" in html
