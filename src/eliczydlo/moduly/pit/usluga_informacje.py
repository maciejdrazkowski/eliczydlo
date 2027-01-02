"""Usługa informacji o dochodach: zapis, wycofanie, lista roku i zestawienie źródeł jednej osoby."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit import baza
from eliczydlo.moduly.pit.dane_informacje import (
    DaneDochoduZInformacji,
    DodajInformacje,
    InformacjaPit,
    KwotyInformacji,
    RodzajInformacji,
    WycofajInformacje,
    WynikInformacji,
    ZestawienieInformacji,
    ZestawienieZrodla,
    ZrodloInformacji,
)
from eliczydlo.moduly.pit.osoba import osoba_podatnika
from eliczydlo.moduly.pit.reguly_informacje import DOCHOD_Z_INFORMACJI
from eliczydlo.moduly.rdzen.numery import sprawdz_nip
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa

# Najstarszy rok, który program przyjmuje w informacjach; późniejsze lata sprawdza bieżący zegar.
ROK_OD = 2000
# Przy tych źródłach PIT-11A i PIT-40A nie pasują, bo stosunek pracy i działalność mają własne rodzaje informacji.
_ZRODLA_ZE_STOSUNKU = (ZrodloInformacji.STOSUNEK_PRACY, ZrodloInformacji.DZIALALNOSC_OSOBISTA)
_RODZAJE_BEZ_STOSUNKU = (RodzajInformacji.PIT_11A, RodzajInformacji.PIT_40A)


def nazwa_zrodla(zrodlo: ZrodloInformacji) -> str:
    match zrodlo:
        case ZrodloInformacji.STOSUNEK_PRACY:
            return "Stosunek pracy"
        case ZrodloInformacji.DZIALALNOSC_OSOBISTA:
            return "Działalność osobista"
        case ZrodloInformacji.EMERYTURA_RENTA:
            return "Emerytura albo renta"
        case ZrodloInformacji.INNE_ZRODLA:
            return "Inne źródła, np. zasiłek z ZUS dla przedsiębiorcy"
        case _:
            assert_never(zrodlo)


def dodaj_informacje(k: Kontekst, p: DodajInformacje) -> WynikInformacji:
    osoba_id = osoba_podatnika(k, p.rok, p.wspolnik_id)
    _sprawdz_dodania(k, p)
    informacja_id = baza.dodaj_informacje(k.conn, osoba_id, p, k.zegar.teraz())
    return WynikInformacji(informacja_id, f"Zapisano informację {p.rodzaj.value} od płatnika {p.platnik_nazwa}.")


def wycofaj_informacje(k: Kontekst, p: WycofajInformacje) -> WynikInformacji:
    if not baza.wycofaj_informacje(k.conn, p.id, k.zegar.teraz()):
        raise Odmowa(
            "pit.informacja_nie_ma",
            "Nie ma takiej informacji albo już ją wycofano.",
            "Wybierz informację z listy.",
            pole="id",
        )
    return WynikInformacji(p.id, f"Wycofano informację {p.id}.")


def informacje_roku(k: Kontekst, rok: int, wspolnik_id: str | None = None) -> tuple[InformacjaPit, ...]:
    _sprawdz_rok(k, rok)
    return baza.czynne_informacje(k.conn, rok, osoba_podatnika(k, rok, wspolnik_id))


def zestawienie_informacji(k: Kontekst, rok: int, wspolnik_id: str | None = None) -> ZestawienieInformacji:
    informacje = informacje_roku(k, rok, wspolnik_id)
    # Zestawienie liczy się na koniec roku, bo to dzień, na który obowiązują przepisy dochodu z informacji.
    dzien = date(rok, 12, 31)
    cechy = k.firma.na_dzien(dzien)
    wiersze: list[ZestawienieZrodla] = []
    uwagi: list[str] = []
    for nr, zrodlo in enumerate(ZrodloInformacji, start=1):
        grupa = tuple(informacja for informacja in informacje if informacja.zrodlo is zrodlo)
        dane = DaneDochoduZInformacji(zrodlo, tuple(KwotyInformacji(i.przychod, i.koszty) for i in grupa))
        obliczenie = policz(DOCHOD_Z_INFORMACJI, dane, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)
        zwolnione = _zwolnione(grupa)
        if zwolnione is None:
            uwagi.append(
                f"Brak odpowiedzi o przychód zwolniony w źródle „{nazwa_zrodla(zrodlo)}”, "
                "więc zestawienie nie podaje sumy zwolnionych."
            )
        wiersze.append(
            ZestawienieZrodla(
                id=nr,
                zrodlo=zrodlo,
                przychod=obliczenie.kwota("przychod_zrodla").wartosc,
                koszty=obliczenie.kwota("koszty_zrodla").wartosc,
                dochod=obliczenie.kwota("dochod").wartosc,
                strata=obliczenie.kwota("strata").wartosc,
                zaliczka=_suma(i.zaliczka for i in grupa),
                skladki_spoleczne=_suma(i.skladki_spoleczne for i in grupa),
                zwolnione=zwolnione,
            )
        )
    return ZestawienieInformacji(
        rok=rok,
        wiersze=tuple(wiersze),
        # Strata jednego źródła nie zmniejsza dochodu innego, więc obie sumy idą osobno.
        razem_dochody=_suma(w.dochod for w in wiersze),
        razem_straty=_suma(w.strata for w in wiersze),
        uwagi=tuple(uwagi),
    )


def _sprawdz_rok(k: Kontekst, rok: int) -> None:
    if not ROK_OD <= rok <= k.zegar.dzis().year:
        raise Odmowa(
            "pit.informacja_rok",
            f"Informacja może dotyczyć lat od {ROK_OD} do bieżącego.",
            "Popraw rok.",
            pole="rok",
        )


def _sprawdz_dodania(k: Kontekst, p: DodajInformacje) -> None:
    _sprawdz_rok(k, p.rok)
    if not sprawdz_nip(p.platnik_nip):
        raise Odmowa(
            "pit.informacja_nip",
            "NIP płatnika ma błędną cyfrę kontrolną.",
            "Przepisz NIP z dokumentu.",
            pole="platnik_nip",
        )
    if p.rodzaj in _RODZAJE_BEZ_STOSUNKU and p.zrodlo in _ZRODLA_ZE_STOSUNKU:
        raise Odmowa(
            "pit.informacja_zrodlo",
            "To źródło nie pasuje do rodzaju informacji.",
            "Wybierz emeryturę, rentę albo inne źródła.",
            pole="zrodlo",
        )
    kwoty = (
        ("przychod", p.przychod),
        ("koszty", p.koszty),
        ("zaliczka", p.zaliczka),
        ("skladki_spoleczne", p.skladki_spoleczne),
        ("zwolnione", p.zwolnione),
    )
    for pole, kwota in kwoty:
        if kwota is not None and kwota < 0:
            raise Odmowa("pit.kwota_ujemna", "Kwota nie może być ujemna.", "Wpisz kwotę bez minusa.", pole=pole)
    if p.zwolnione is not None and p.zwolnione > p.przychod:
        raise Odmowa(
            "pit.informacja_zwolnione",
            "Przychód zwolniony jest większy niż przychód razem.",
            "Wpisz przychód razem ze zwolnionym.",
            pole="zwolnione",
        )


def _zwolnione(grupa: tuple[InformacjaPit, ...]) -> Decimal | None:
    # Jedna informacja bez odpowiedzi zostawia sumę bez wartości, a dochodu to nie zmienia.
    if any(informacja.zwolnione is None for informacja in grupa):
        return None
    return _suma(informacja.zwolnione for informacja in grupa if informacja.zwolnione is not None)


def _suma(kwoty: Iterable[Decimal]) -> Decimal:
    return sum(kwoty, Decimal(0))
