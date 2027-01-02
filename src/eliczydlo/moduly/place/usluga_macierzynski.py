"""Usługa zasiłku macierzyńskiego i wyrównania: składa dane z bazy i wpisów w dane reguły. Niczego nie zapisuje."""

from __future__ import annotations

from datetime import date, timedelta

from eliczydlo.moduly.place import baza_nieobecnosci
from eliczydlo.moduly.place.dane_macierzynski import (
    CzescMacierzynskiego,
    DaneMacierzynskiego,
    DaneWyrownania,
    PolecenieMacierzynskiego,
    PolecenieWyrownania,
)
from eliczydlo.moduly.place.dane_nieobecnosci import KodNieobecnosci, WierszNieobecnosci
from eliczydlo.moduly.place.dane_platnik import Wyplacajacy
from eliczydlo.moduly.place.reguly_macierzynski import (
    WYBOR_WYROWNANIA_MACIERZYNSKIEGO,
    WYBOR_ZASILKU_MACIERZYNSKIEGO,
)
from eliczydlo.moduly.place.usluga_podstawa_zasilku import podstawa_dla
from eliczydlo.moduly.place.usluga_umowy import umowy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def licz_macierzynski(k: Kontekst, p: PolecenieMacierzynskiego) -> tuple[Obliczenie, ...]:
    wyniki: list[Obliczenie] = []
    for miesiac in p.okres.miesiace():
        # Podstawę liczy się osobno dla każdego miesiąca, bo każdy miesiąc ma własne listy płac i nieobecności.
        podstawa = podstawa_dla(k, p.umowa_id, miesiac.od, p.podstawa).kwota("podstawa_wymiaru").wartosc
        dane = DaneMacierzynskiego(
            rodzaj=p.rodzaj,
            okres=miesiac,
            podstawa=podstawa,
            wniosek=p.wniosek,
            rodzicielski_w_pierwszym_roku=p.rodzicielski_w_pierwszym_roku,
            wymiar_pracy=p.wymiar_pracy,
            zasilek_bezrobotnej=p.zasilek_bezrobotnej,
            ojciec_a_matka_nieubezpieczona=p.ojciec_a_matka_nieubezpieczona,
        )
        cechy = k.firma.na_dzien(miesiac.od)
        wyniki.append(policz(WYBOR_ZASILKU_MACIERZYNSKIEGO, dane, cechy=cechy, na_dzien=miesiac.od, przepisy=k.przepisy))
    return tuple(wyniki)


def licz_wyrownanie(k: Kontekst, p: PolecenieWyrownania) -> Obliczenie:
    okres = Okres(p.porod, _koniec_pierwszego_roku(p.porod))
    wiersze = baza_nieobecnosci.czynne(k.conn, p.umowa_id, okres, (KodNieobecnosci.K311,))
    # Zasiłek wypłacany przez ZUS wyrównuje ZUS, więc program nie liczy go po swojej stronie.
    if any(w.wyplaca is Wyplacajacy.ZUS for w in wiersze):
        raise Odmowa(
            "place.wyrownanie_wyplaca_zus",
            "Zasiłek wypłacał ZUS, więc ZUS wypłaca też wyrównanie.",
            "Złóż wniosek w ZUS.",
            pole="umowa_id",
        )
    if not wiersze:
        raise _brak_czesci()
    dane = DaneWyrownania(
        porod=p.porod,
        rodzicielski_w_pierwszym_roku=p.rodzicielski_poza_firma or _ma_zasilek_rodzicielski(k, p.umowa_id, okres),
        czesci=tuple(_czesc(w) for w in wiersze),
    )
    cechy = k.firma.na_dzien(p.zlozono)
    return policz(WYBOR_WYROWNANIA_MACIERZYNSKIEGO, dane, cechy=cechy, na_dzien=p.zlozono, przepisy=k.przepisy)


def _czesc(w: WierszNieobecnosci) -> CzescMacierzynskiego:
    # Wiersz bez podstawy albo kwoty nie pozwala policzyć części, więc traktuje się go jak brak zasiłku do wyrównania.
    if w.podstawa_wymiaru is None or w.kwota is None:
        raise _brak_czesci()
    return CzescMacierzynskiego(okres=w.okres, podstawa=w.podstawa_wymiaru, wyplacono=w.kwota)


def _brak_czesci() -> Odmowa:
    return Odmowa(
        "place.brak_czesci_do_wyrownania",
        "Nie ma zasiłku macierzyńskiego do wyrównania.",
        "Wpisz najpierw zasiłek.",
        pole="porod",
    )


def _ma_zasilek_rodzicielski(k: Kontekst, umowa_id: int, okres: Okres) -> bool:
    # Sprawdza się osobę, nie umowę: zasiłek za urlop rodzicielski mogła pobrać w innej umowie.
    w_okresie = umowy(k, okres)
    osoba = next((u.osoba_id for u in w_okresie if u.id == umowa_id), None)
    if osoba is None:
        return False
    return any(
        baza_nieobecnosci.czynne(k.conn, u.id, okres, (KodNieobecnosci.K319,))
        for u in w_okresie
        if u.osoba_id == osoba
    )


def _koniec_pierwszego_roku(porod: date) -> date:
    # Rok życia kończy się dzień przed urodzinami. W roku bez 29 lutego urodziny przypadają 1 marca.
    try:
        urodziny = date(porod.year + 1, porod.month, porod.day)
    except ValueError:
        urodziny = date(porod.year + 1, 3, 1)
    return urodziny - timedelta(days=1)
