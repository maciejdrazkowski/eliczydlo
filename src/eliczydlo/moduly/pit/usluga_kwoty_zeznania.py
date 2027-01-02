"""Usługa kwot dodatkowych zeznania: zapis i cofnięcie wpisu, odczyt kwot roku. Nie liczy podatku."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_kwoty_zeznania import (
    CofnijKwoteZeznania,
    KwotaZeznania,
    KwotyZeznania,
    ListaKwotZeznania,
    PokazKwotyZeznania,
    RodzajKwotyZeznania,
    ZapiszKwoteZeznania,
)
from eliczydlo.moduly.pit.dane_zagranica import PodatekZagraniczny
from eliczydlo.moduly.rdzen.dane_zapisy import KwotaWpisana, PokazWpisy, TabelaWpisu
from eliczydlo.moduly.rdzen.usluga_osoby import osoba_wspolnika
from eliczydlo.moduly.rdzen.usluga_zapisy import cofnij_kwote, kwoty_wpisane, wpisz_kwote, wpisy
from eliczydlo.silnik.firma import Cechy, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.wybor import Dostepnosc, Stan

# Rdzeń trzyma kwoty pod nazwą z przedrostkiem, więc wpisy zeznania nie mieszają się z cudzymi.
PREFIKS_RODZAJU = "pit_zeznanie_"
# Rdzeń wymaga niepustego kodu, a przy rodzajach bez kraju kod jest tylko znacznikiem.
KOD_BEZ_KRAJU = "-"
_Z_KRAJEM = frozenset(
    {
        RodzajKwotyZeznania.ZAGRANICA_DOCHOD,
        RodzajKwotyZeznania.ZAGRANICA_PODATEK,
        RodzajKwotyZeznania.ZAGRANICA_ZWOLNIONY,
    }
)
_ZDROWOTNA = frozenset({RodzajKwotyZeznania.ZDROWOTNA_PODATNIKA, RodzajKwotyZeznania.ZDROWOTNA_MALZONKA})
# Składka zdrowotna służy tylko zwrotowi niewykorzystanej ulgi na dzieci, a ta liczy się od podatku ze skali.
_ZDROWOTNA_BEZ_UZYCIA = frozenset(
    {Opodatkowanie.LINIOWY, Opodatkowanie.RYCZALT, Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI}
)
# Kwoty zeznania dotyczą podatku od dochodów osób fizycznych, więc spółka płacąca CIT ich nie ma.
_OPODATKOWANIE_PIT = frozenset(
    {Opodatkowanie.SKALA, Opodatkowanie.LINIOWY, Opodatkowanie.RYCZALT, Opodatkowanie.U_WSPOLNIKOW}
)
# Kwotę wpisuje użytkownik na ekranie, więc źródło jest stałe i nie trafia do polecenia.
_ZRODLO_UZYTKOWNIKA = "uzytkownik"
# Cofnięcie szuka wpisu po numerze, a nie po roku, więc zakres obejmuje wszystkie lata.
_WSZYSTKIE_LATA = Okres(date(2000, 1, 1), date(9999, 12, 31))


def zapisz_kwote_zeznania(k: Kontekst, p: ZapiszKwoteZeznania) -> KwotaZeznania:
    kraj = _kraj(p)
    _sprawdz_kwote(p)
    opodatkowanie = _cechy(k, p.wspolnik_id, date(p.rok, 12, 31)).opodatkowanie
    if p.rodzaj is RodzajKwotyZeznania.ZAGRANICA_ZWOLNIONY and opodatkowanie is Opodatkowanie.LINIOWY:
        # Zwolnienie z art. 27 ust. 8 zmienia podatek tylko na skali, więc na liniowym wpis nic by nie dał.
        raise Odmowa(
            "pit.zagranica_zwolniony_tylko_skala",
            "Dochód zwolniony z zagranicy zmienia podatek tylko na skali.",
            "Nie wpisuj go przy podatku liniowym.",
            pole="rodzaj",
        )
    if p.rodzaj in _ZDROWOTNA and opodatkowanie in _ZDROWOTNA_BEZ_UZYCIA:
        # Odmowa zamiast przyjęcia kwoty, bo zapisana składka nie wpłynęłaby na żaden wynik.
        raise Odmowa(
            "pit.zeznanie_kwota_zdrowotna_bez_uzycia",
            "Przy tej formie składka zdrowotna nie wchodzi do zwrotu ulgi na dzieci.",
            "Nie wpisuj składki zdrowotnej przy tej formie.",
            pole="rodzaj",
        )
    if p.rodzaj is RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA and opodatkowanie is Opodatkowanie.SKALA:
        # Darowizna z art. 26 ust. 1 pkt 9 lit. d odlicza się od dochodu tylko w podatku liniowym. Przy skali skala bierze darowizny z odliczeń, więc ta kwota przepadłaby.
        raise Odmowa(
            "pit.darowizna_zawodowa_tylko_liniowy",
            "Ta darowizna wchodzi tylko do podatku liniowego. Przy skali nie wchodzi w tej pozycji.",
            "Wpisz ją w odliczeniach: pit.darowizna_dodaj, rodzaj Kształcenie zawodowe.",
            pole="rodzaj",
        )
    try:
        kwota_id = wpisz_kwote(
            k,
            _klucz(p.rodzaj),
            kraj or KOD_BEZ_KRAJU,
            Okres.rok(p.rok),
            p.kwota,
            _ZRODLO_UZYTKOWNIKA,
            osoba_wspolnika(k, p.wspolnik_id),
        )
    except Odmowa as blad:
        if blad.kod != "baza.jest_czynny":
            raise
        # Wyzwalacz bazy pilnuje jednego czynnego wpisu na rodzaj, kraj i rok, a użytkownik dostaje wskazówkę.
        raise Odmowa(
            "pit.zeznanie_kwota_jest",
            "Taka kwota jest już wpisana za ten rok.",
            "Cofnij poprzedni wpis i dodaj nowy.",
            pole="rodzaj",
        ) from blad
    return KwotaZeznania(kwota_id, p.rodzaj, kraj, p.kwota, _ZRODLO_UZYTKOWNIKA)


def dostepnosc_kwot_zeznania(k: Kontekst, dzien: date) -> Dostepnosc:
    # Operacje kwot pokazują się tylko firmom z podatkiem PIT, a przy CIT odmawiają z powodem.
    if k.firma.na_dzien(dzien).opodatkowanie in _OPODATKOWANIE_PIT:
        return Dostepnosc(Stan.LICZY, None)
    return Dostepnosc(
        Stan.NIE_DOTYCZY,
        OpisOdmowy(
            kod="pit.zeznanie_kwoty_nie_dotycza",
            komunikat="Kwoty zeznania dotyczą podatku od dochodów osób fizycznych.",
            co_dalej="Ta operacja jest dla firmy rozliczającej PIT.",
            pole=None,
            przepisy=(),
        ),
    )


def cofnij_kwote_zeznania(k: Kontekst, p: CofnijKwoteZeznania) -> None:
    # Czynność dotyczy tylko kwot zeznania, więc wpis z innego tematu dostaje odmowę jak brakujący.
    czynne = wpisy(k, PokazWpisy(TabelaWpisu.KWOTA_WPISANA, _WSZYSTKIE_LATA)).wiersze
    if not any(w.id == p.kwota_id and w.rodzaj.startswith(PREFIKS_RODZAJU) for w in czynne):
        raise Odmowa(
            "rdzen.wpisu_nie_ma",
            "Nie ma czynnego wpisu o tym numerze.",
            "Wybierz wpis z listy.",
            pole="kwota_id",
        )
    cofnij_kwote(k, p.kwota_id, p.powod)


def kwoty_zeznania(k: Kontekst, rok: int, wspolnik_id: str | None) -> KwotyZeznania:
    osoba_id = osoba_wspolnika(k, wspolnik_id)
    okres = Okres.rok(rok)
    wpisane = {rodzaj: kwoty_wpisane(k, _klucz(rodzaj), okres, osoba_id) for rodzaj in RodzajKwotyZeznania}
    dochody = {w.kod: w.kwota for w in wpisane[RodzajKwotyZeznania.ZAGRANICA_DOCHOD]}
    podatki = {w.kod: w.kwota for w in wpisane[RodzajKwotyZeznania.ZAGRANICA_PODATEK]}
    for kraj in podatki:
        if kraj not in dochody:
            raise Odmowa(
                "pit.zagranica_podatek_bez_dochodu",
                "Jest podatek zapłacony za granicą, ale brakuje dochodu z tego kraju.",
                "Wpisz dochód z tego kraju.",
                pole="kraj",
            )
    return KwotyZeznania(
        kraje=tuple(
            PodatekZagraniczny(kraj=kraj, dochod=dochod, podatek=podatki.get(kraj, Decimal(0)))
            for kraj, dochod in dochody.items()
        ),
        # Dochód zwolniony nie płaci podatku w tym kraju, więc podatek to zero.
        zwolnione=tuple(
            PodatekZagraniczny(kraj=w.kod, dochod=w.kwota, podatek=Decimal(0))
            for w in wpisane[RodzajKwotyZeznania.ZAGRANICA_ZWOLNIONY]
        ),
        darowizna=_suma(wpisane[RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA]),
        zwrot_od_dochodu=_suma(wpisane[RodzajKwotyZeznania.ZWROT_OD_DOCHODU]),
        zwrot_od_podatku=_suma(wpisane[RodzajKwotyZeznania.ZWROT_OD_PODATKU]),
        zdrowotna_podatnika=_jedna(wpisane[RodzajKwotyZeznania.ZDROWOTNA_PODATNIKA]),
        zdrowotna_malzonka=_jedna(wpisane[RodzajKwotyZeznania.ZDROWOTNA_MALZONKA]),
    )


def lista_kwot_zeznania(k: Kontekst, p: PokazKwotyZeznania) -> ListaKwotZeznania:
    osoba_id = osoba_wspolnika(k, p.wspolnik_id)
    okres = Okres.rok(p.rok)
    wiersze = [
        # Zapis programu zawsze podaje źródło, więc pusty tekst to tylko typ kolumny z bazy.
        KwotaZeznania(w.id, rodzaj, _kraj_z_kodu(w.kod), w.kwota, w.zrodlo or "")
        for rodzaj in RodzajKwotyZeznania
        for w in kwoty_wpisane(k, _klucz(rodzaj), okres, osoba_id)
    ]
    return ListaKwotZeznania(tuple(sorted(wiersze, key=lambda w: w.id)))


def _klucz(rodzaj: RodzajKwotyZeznania) -> str:
    return PREFIKS_RODZAJU + rodzaj.name.lower()


def _kraj(p: ZapiszKwoteZeznania) -> str | None:
    # Pusty tekst z formularza to brak kraju, bo pole kraju zostaje często puste przy innych rodzajach.
    kraj = (p.kraj or "").strip() or None
    if p.rodzaj in _Z_KRAJEM and kraj is None:
        raise Odmowa(
            "pit.zeznanie_kwota_brak_kraju",
            "Podaj kraj, z którego pochodzi dochód.",
            "Wybierz kraj z listy.",
            pole="kraj",
        )
    if p.rodzaj not in _Z_KRAJEM and kraj is not None:
        raise Odmowa(
            "pit.zeznanie_kwota_zbedny_kraj",
            "Ta kwota nie dotyczy zagranicy.",
            "Wyczyść pole kraju.",
            pole="kraj",
        )
    return kraj


def _sprawdz_kwote(p: ZapiszKwoteZeznania) -> None:
    if p.rodzaj in _ZDROWOTNA:
        # Zero jest prawidłową odpowiedzią przy składkach zdrowotnych, bo oznacza brak składki.
        if p.kwota < 0:
            raise Odmowa(
                "pit.zeznanie_kwota_ujemna",
                "Kwota nie może być ujemna.",
                "Popraw kwotę.",
                pole="kwota",
            )
        return
    if p.kwota <= 0:
        raise Odmowa(
            "pit.zeznanie_kwota_ujemna",
            "Kwota musi być większa od zera.",
            "Popraw kwotę.",
            pole="kwota",
        )


def _cechy(k: Kontekst, wspolnik_id: str | None, dzien: date) -> Cechy:
    # Podatek liczy się od dochodu firmy albo od udziału wspólnika, więc cechy bierze się od tego, kogo pytamy.
    if wspolnik_id is None:
        return k.firma.na_dzien(dzien)
    return k.firma.cechy_wspolnika(wspolnik_id, dzien)


def _kraj_z_kodu(kod: str) -> str | None:
    return None if kod == KOD_BEZ_KRAJU else kod


def _suma(wiersze: tuple[KwotaWpisana, ...]) -> Decimal:
    return sum((w.kwota for w in wiersze), Decimal(0))


# Rdzeń nie dopuszcza dwóch czynnych wpisów tego samego rodzaju za ten rok, więc najwyżej jeden wiersz.
def _jedna(wiersze: tuple[KwotaWpisana, ...]) -> Decimal | None:
    return wiersze[0].kwota if wiersze else None
