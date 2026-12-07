"""Pozycja skrzynki pracy „Stawki na nowy rok" (`uslugi.skrzynka._pozycje_stawek`).

Od 1 grudnia roku R skrzynka pyta `podatki.stawki.gotowosc_roku(R+1)`,
czy program policzy każdy miesiąc roku następnego. Rok kompletny nie
daje nic; brak modułu stawek albo reguły rejestru daje JEDNĄ pozycję
z listą braków i aktów, z których wartość wziąć. Stan liczy domena
(`podatki.stawki`), skrzynka tylko układa zdanie — okno i strona czytają
tę samą pozycję przez `klienci.polecenia.pobierz_skrzynke_pracy`.

Zdanie idzie za formą prawną tym samym predykatem co reszta programu:
osoba fizyczna dostaje braki PIT, składki zdrowotnej i ZUS, spółka braki
CIT. Limit zwolnienia z VAT jest wspólny obu formom.

Dane w bazie są fikcyjne; skrzynka nie zapisuje niczego."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date

import pytest

from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import stawki as podatki_stawki
from eliczydlo.uslugi import skrzynka
from tests.test_uslugi_skrzynka import cfg, conn  # noqa: F401 — fikstury `cfg`, `conn`
from tests.test_uslugi_skrzynka_spolka import Podmiot, spolka  # noqa: F401 — fikstura spółki

GRUDZIEN_2026 = date(2026, 12, 1)
SYLWESTER_2026 = date(2026, 12, 31)
LISTOPAD_2027 = date(2027, 11, 30)
GRUDZIEN_2027 = date(2027, 12, 15)


def _brakujace_w(rok: int, *klucze: str) -> Callable[[date], tuple[str, ...]]:
    """Rejestr, w którym na `rok` brakuje tych kluczy w każdym miesiącu, a poza
    tym rokiem nic nie brakuje. Podmiana `brakujace`, a nie `REGULY`: usunięcie
    wszystkich reguł klucza zdjęłoby klucz z `klucze_regul()` i jego brak
    znikłby zamiast się pokazać."""

    def brakujace(na_dzien: date) -> tuple[str, ...]:
        return klucze if na_dzien.year == rok else ()

    return brakujace


def test_grudzien_2026_nie_ostrzega_bo_2027_jest_kompletny(
    cfg: Konfiguracja,  # noqa: F811
):
    """`dzisiaj` = date(2026, 12, 1): rok 2027 ma moduł `stawki_2027`
    i komplet reguł
    (Dz.U. 2026 poz. 1213, M.P. 2026 poz. 1163), więc skrzynka milczy:
    nie ostrzega „na wszelki wypadek"."""
    assert skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026) == ()
    assert skrzynka._pozycje_stawek(cfg, SYLWESTER_2026) == ()


def test_listopad_nie_ostrzega_grudzien_ostrzega_o_roku_nastepnym(
    cfg: Konfiguracja,  # noqa: F811
):
    """Granica to 1 grudnia: w listopadzie 2027 nic, w grudniu 2027 jedna
    pozycja o 2028 r. (modułu `stawki_2028` nie ma, rejestr nie zna
    reguł 2028/2029 ani limitu na 2028 r.)."""
    assert skrzynka._pozycje_stawek(cfg, LISTOPAD_2027) == ()

    (pozycja,) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2027)

    assert pozycja.identyfikator == "stawki:2028"
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.waga == "Wysoki"
    assert pozycja.zrodlo == "Stawki"
    assert pozycja.termin == date(2028, 1, 1)
    assert pozycja.termin_tekst == "01.01.2028"
    assert pozycja.tytul == "Brak stawek podatkowych na 2028 r."
    assert pozycja.zdanie.startswith(
        "Program nie policzy zaliczek PIT, składki zdrowotnej ani DRA za 2028 r.: "
    )
    # Lista brakujących pól z aktami: komunikat ZUS (minimum i podstawa,
    # od lutego, bo styczeń 2028 należy jeszcze do roku składkowego
    # 2027/2028) i obwieszczenie MF (limit, od stycznia).
    assert "podatki/stawki_2028.py" in pozycja.zdanie
    assert "skladka_zdrowotna_minimum" in pozycja.zdanie
    assert "podstawa_minimalna_skladki_zdrowotnej" in pozycja.zdanie
    assert "2028-02 do 2028-12" in pozycja.zdanie
    assert "skladka_zdrowotna_limit_odliczenia_roczny" in pozycja.zdanie
    assert "2028-01 do 2028-12" in pozycja.zdanie
    assert "komunikat ZUS" in pozycja.zdanie
    assert "Monitor Polski" in pozycja.zdanie
    assert "podatki gotowosc --na-dzien 2028-02-01" in pozycja.naprawa
    assert pozycja.cel_nawigacji == "Ustawienia firmy"


def test_modul_bez_kompletu_regul_daje_pozycje_o_niekompletnych_stawkach(
    monkeypatch: pytest.MonkeyPatch,
    cfg: Konfiguracja,  # noqa: F811
):
    """Scenariusz „części”: moduł `stawki_2027` istnieje, ale w rejestrze
    nie ma limitu odliczenia na 2027 r. (tak wyglądałoby to między
    ogłoszeniem minimalnego wynagrodzenia a obwieszczeniem MF). Pozycja
    nazywa brakujące pole i akt, a błąd „brak modułu" nie pojawia się,
    bo moduł jest."""
    monkeypatch.setattr(
        rejestr_regul,
        "REGULY",
        tuple(
            r
            for r in rejestr_regul.REGULY
            if not (
                r.klucz == rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
                and r.obowiazuje_od == date(2027, 1, 1)
            )
        ),
    )

    (pozycja,) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026)

    assert pozycja.identyfikator == "stawki:2027"
    assert pozycja.tytul == "Niekompletne stawki podatkowe na 2027 r."
    assert pozycja.zdanie.startswith(
        "Moduł stawek na 2027 r. jest, ale rejestr reguł nie zna części wartości"
    )
    assert "skladka_zdrowotna_limit_odliczenia_roczny" in pozycja.zdanie
    assert "2027-01 do 2027-12" in pozycja.zdanie
    assert "Monitor Polski" in pozycja.zdanie
    assert "podatki/stawki_2027.py" not in pozycja.zdanie
    assert "skladka_zdrowotna_minimum" not in pozycja.zdanie


def test_pit_i_zdrowotna_wchodza_tylko_do_pozycji_osoby_fizycznej(
    monkeypatch: pytest.MonkeyPatch,
    cfg: Konfiguracja,  # noqa: F811
    spolka: Podmiot,  # noqa: F811
):
    """Skutek 1 grudnia: rejestr nie zna PIT i składki zdrowotnej na 2027 r.
    JDG dostaje pozycję o tych dwóch podatkach, spółka nie dostaje żadnej.
    Moduł 2027 jest (`czy_dostepne` nie kłamie), więc to braki rejestru,
    a nie brak modułu, który dotknąłby obu form.

    MUTACJA-DOWOD: usunięcie bramki formy (pozycja budowana zawsze z zestawu
    osoby fizycznej) czerwieni ten test na asercji `== ()` dla spółki."""
    monkeypatch.setattr(
        rejestr_regul,
        "brakujace",
        _brakujace_w(
            2027,
            rejestr_regul.PIT_LINIOWY_STAWKA,
            rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM,
        ),
    )

    (pozycja,) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026)
    assert pozycja.tytul == "Niekompletne stawki podatkowe na 2027 r."
    assert "pit_liniowy_stawka" in pozycja.zdanie
    assert "skladka_zdrowotna_minimum" in pozycja.zdanie

    assert skrzynka._pozycje_stawek(spolka.cfg, GRUDZIEN_2026) == ()


def test_braki_cit_ida_do_spolki_a_nie_do_jdg(
    monkeypatch: pytest.MonkeyPatch,
    cfg: Konfiguracja,  # noqa: F811
    spolka: Podmiot,  # noqa: F811
):
    """Spółka liczy CIT z rejestru wprost, więc brak stawki CIT na 2027 r.
    to jej pozycja. JDG tej stawki nie liczy i nie dostaje z niej nic.

    MUTACJA-DOWOD: pusty zestaw kluczy spółki (`_KLUCZE_SPOLKI`) czerwieni
    ten test na asercji o tytule pozycji spółki."""
    monkeypatch.setattr(
        rejestr_regul,
        "brakujace",
        _brakujace_w(2027, rejestr_regul.CIT_STAWKA_PODSTAWOWA),
    )

    assert skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026) == ()

    (pozycja,) = skrzynka._pozycje_stawek(spolka.cfg, GRUDZIEN_2026)
    assert pozycja.identyfikator == "stawki:2027"
    assert pozycja.tytul == "Niekompletne stawki na 2027 r. dla spółki"
    assert "cit_stawka_podstawowa" in pozycja.zdanie
    assert "PIT" not in pozycja.zdanie
    assert "zdrowotn" not in pozycja.zdanie
    assert pozycja.naprawa.endswith("--na-dzien 2027-01-01")


def test_brak_modulu_stawek_dla_spolki_to_limit_vat_a_nie_pit(
    monkeypatch: pytest.MonkeyPatch,
    cfg: Konfiguracja,  # noqa: F811
    spolka: Podmiot,  # noqa: F811
):
    """Bez modułu `stawki_2027` JDG dostaje odmowę o PIT, zdrowotnej i DRA,
    a spółka dostaje odmowę o limicie zwolnienia z VAT: `uslugi.zwolnienie_vat
    .limit_roku` czyta go z tego modułu. Spółce nie wolno pokazać PIT ani ZUS.

    MUTACJA-DOWOD: odebranie spółce pozycji przy braku modułu (warunek
    `modul_dostepny` tylko dla JDG) czerwieni ten test na asercji o zdaniu."""
    monkeypatch.setattr(podatki_stawki, "czy_dostepne", lambda rok: False)

    (pozycja_jdg,) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026)
    assert pozycja_jdg.tytul == "Brak stawek podatkowych na 2027 r."
    assert pozycja_jdg.zdanie.startswith(
        "Program nie policzy zaliczek PIT, składki zdrowotnej ani DRA za 2027 r.: "
    )
    assert pozycja_jdg.naprawa.endswith("--na-dzien 2027-02-01")

    (pozycja,) = skrzynka._pozycje_stawek(spolka.cfg, GRUDZIEN_2026)
    assert pozycja.tytul == "Brak stawek podatkowych na 2027 r."
    assert pozycja.zdanie.startswith(
        "Program nie policzy na 2027 r. limitu zwolnienia z VAT (art. 113 "
    )
    assert "brak modułu stawek podatki/stawki_2027.py" in pozycja.zdanie
    assert "PIT" not in pozycja.zdanie
    assert "zdrowotn" not in pozycja.zdanie
    assert "ZUS" not in pozycja.zdanie
    assert pozycja.naprawa.endswith("--na-dzien 2027-01-01")


def test_kazdy_klucz_rejestru_nalezy_do_dokladnie_jednej_formy() -> None:
    """Nowy klucz w rejestrze musi dostać formę. Bez tego jego braki zniknęłyby
    z pozycji albo trafiłyby do spółki jako podatek, którego ona nie płaci."""
    formy = (
        skrzynka._KLUCZE_OSOBY_FIZYCZNEJ,
        skrzynka._KLUCZE_SPOLKI,
        skrzynka._KLUCZE_WSPOLNE,
    )
    razem = frozenset().union(*formy)

    assert sum(len(f) for f in formy) == len(razem), "klucz należy do dwóch form"
    assert razem == frozenset(rejestr_regul.klucze_regul()), (
        "klucz rejestru bez formy albo klucz formy spoza rejestru"
    )


def test_skrzynka_pracy_wnosi_pozycje_stawek_do_listy_i_licznikow(
    cfg: Konfiguracja, conn: sqlite3.Connection  # noqa: F811
):
    """Pozycja idzie przez agregat: jest na liście, ma pigułkę „Stawki"
    i liczy się w zakładce „Do decyzji". Grudzień 2026 jej nie ma."""
    w_grudniu = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=GRUDZIEN_2027)
    ze_stawkami = [p for p in w_grudniu.pozycje if p.zrodlo == "Stawki"]
    assert [p.identyfikator for p in ze_stawkami] == ["stawki:2028"]
    assert dict(w_grudniu.liczniki)["Do decyzji"] >= 1
    assert w_grudniu.bledy_zrodel == ()

    w_grudniu_2026 = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=GRUDZIEN_2026)
    assert [p for p in w_grudniu_2026.pozycje if p.zrodlo == "Stawki"] == []
    assert w_grudniu_2026.bledy_zrodel == ()


def test_pozycja_stawek_nie_mutuje_bazy(
    cfg: Konfiguracja, conn: sqlite3.Connection  # noqa: F811
):
    przed = conn.total_changes
    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=GRUDZIEN_2027)
    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=GRUDZIEN_2026)
    assert conn.total_changes == przed
