"""Operacje zgłoszeń do ZUS: terminy i zgłoszenie płatnika, odnotowanie złożenia i plik zgłoszenia."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.place.dane_kedu_zgloszenia import PrzyczynaWyrejestrowania
from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia
from eliczydlo.moduly.zus import usluga_zgloszenia, usluga_zgloszenia_plik
from eliczydlo.moduly.zus.dane_terminy import DaneZgloszenia, DrogaZgloszenia, Platnik, Zdarzenie
from eliczydlo.moduly.zus.dane_zgloszenia import (
    DaneZgloszeniaPlatnika,
    OdnotujZgloszenie,
    PlikZgloszenia,
    RodzajDokumentu,
    WynikZgloszeniaPlatnika,
    ZdarzeniePlatnika,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta, WynikPlik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.pliki import Plik

# Osoby, których zgłoszenie składa płatnik: właściciel, wspólnik i osoba współpracująca.
_ROLE_ZGLOSZEN = (Rola.WLASCICIEL, Rola.WSPOLNIK, Rola.OSOBA_WSPOLPRACUJACA)

_RODZAJE = {
    RodzajDokumentu.ZUA: "ZUA, zgłoszenie do ubezpieczeń",
    RodzajDokumentu.ZZA: "ZZA, zgłoszenie do ubezpieczenia zdrowotnego",
    RodzajDokumentu.ZWUA: "ZWUA, zgłoszenie wyrejestrowania",
}
_KANALY = {
    KanalZlozenia.URZAD: "Urząd",
    KanalZlozenia.ZUS: "ZUS",
    KanalZlozenia.CEIDG: "CEIDG",
    KanalZlozenia.KRS: "KRS",
    KanalZlozenia.CRBR: "CRBR",
    KanalZlozenia.GUS: "GUS",
}
_ZDARZENIA = {
    Zdarzenie.POWSTANIE_OBOWIAZKU: "Powstanie obowiązku",
    Zdarzenie.WYGASNIECIE_TYTULU: "Wygaśnięcie tytułu",
    Zdarzenie.ZMIANA_DANYCH: "Zmiana danych",
    Zdarzenie.ZMIANA_TYTULU: "Zmiana tytułu",
}
_ZDARZENIA_PLATNIKA = {
    ZdarzeniePlatnika.NOWY_PLATNIK: "Nowy płatnik",
    ZdarzeniePlatnika.ZMIANA_DANYCH_PLATNIKA: "Zmiana danych płatnika",
}
_PRZYCZYNY = {
    PrzyczynaWyrejestrowania.USTANIE_TYTULU: "Ustanie tytułu do ubezpieczeń",
    PrzyczynaWyrejestrowania.ZGON: "Zgon osoby ubezpieczonej",
    PrzyczynaWyrejestrowania.INNA: "Inna przyczyna",
    PrzyczynaWyrejestrowania.ZAWIESZENIE_DZIALALNOSCI: "Zawieszenie działalności",
    PrzyczynaWyrejestrowania.ZAWIESZENIE_MARYNARZA: "Zawieszenie umowy marynarza",
    PrzyczynaWyrejestrowania.PRZEJSCIE_ZAKLADU: "Przejście zakładu pracy",
}
_PLATNICY = {Platnik.FIRMA: "Firma", Platnik.WLASCICIEL: "Właściciel"}
_DROGI = {
    DrogaZgloszenia.CEIDG_ALBO_ZUS: "CEIDG albo ZUS",
    DrogaZgloszenia.ZUS: "ZUS",
    DrogaZgloszenia.URZAD_SKARBOWY: "urząd skarbowy",
}


def _wybory_osob(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple(
        (str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None) if o.rola in _ROLE_ZGLOSZEN
    )


def _wybory_kanalow(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    # Zgłoszenie do ZUS idzie tylko tymi dwiema drogami.
    return tuple((kanal.name, _KANALY[kanal]) for kanal in (KanalZlozenia.CEIDG, KanalZlozenia.ZUS))


def _zdanie_terminu(termin: date) -> str:
    return f"Zgłoszenie trzeba złożyć do {termin:%d.%m.%Y}."


def _zdanie_zgloszenia(w: WynikZgloszeniaPlatnika) -> str:
    return f"Zgłoszenie płatnika: {w.dokument}, droga {_DROGI[w.droga]}, do {w.termin:%d.%m.%Y}."


def _zdanie_odnotowania(zlozenie_id: int) -> str:
    return f"Odnotowano złożenie zgłoszenia (numer {zlozenie_id})."


type OperacjaZgloszen = (
    Operacja[DaneZgloszenia, date, Never, Never]
    | Operacja[DaneZgloszeniaPlatnika, WynikZgloszeniaPlatnika, Never, Never]
    | Operacja[OdnotujZgloszenie, int, Never, Never]
    | Operacja[PlikZgloszenia, Plik, Never, Never]
)

OPERACJE: tuple[OperacjaZgloszen, ...] = (
    Operacja(
        klucz="zus.termin_zgloszenia_pokaz",
        nazwa="Termin zgłoszenia do ZUS",
        opis="Podaje termin zgłoszenia dla zdarzenia płatnika albo osoby. Przy Małym ZUS Plus liczy się z jego terminem.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneZgloszenia,
        wykonaj=usluga_zgloszenia.termin_zgloszenia_pokaz,
        pola=(
            PoleWejscia(nazwa="zdarzenie", etykieta="Zdarzenie", nazwy=tuple(_ZDARZENIA.items())),
            PoleWejscia(nazwa="dzien", etykieta="Dzień zdarzenia", podpowiedz="Dzień, w którym zdarzenie się stało."),
            PoleWejscia(nazwa="mzp", etykieta="Mały ZUS Plus"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_terminu),
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="zus.zgloszenie_platnika_pokaz",
        nazwa="Zgłoszenie płatnika do ZUS",
        opis="Podaje dokument i drogę zgłoszenia płatnika: przez CEIDG, ZUS albo urząd skarbowy.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneZgloszeniaPlatnika,
        wykonaj=usluga_zgloszenia.podglad_zgloszenia_platnika,
        pola=(
            PoleWejscia(
                nazwa="zdarzenie", etykieta="Zdarzenie", nazwy=tuple(_ZDARZENIA_PLATNIKA.items())
            ),
            PoleWejscia(nazwa="dzien", etykieta="Dzień zdarzenia", podpowiedz="Dzień zatrudnienia albo zmiany."),
            PoleWejscia(nazwa="platnik", etykieta="Płatnik", nazwy=tuple(_PLATNICY.items())),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zgloszenia),
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="zus.zgloszenie_odnotuj",
        nazwa="Odnotuj złożenie do ZUS",
        opis="Zapisuje złożenie ZUA, ZZA albo ZWUA zrobione poza programem, z kanałem i dniem złożenia.",
        skutek=Skutek.ZAPIS,
        polecenie=OdnotujZgloszenie,
        wykonaj=usluga_zgloszenia.odnotuj_zgloszenie,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj", nazwy=tuple(_RODZAJE.items())),
            PoleWejscia(nazwa="zdarzenie", etykieta="Dzień zdarzenia", podpowiedz="Pierwszy dzień tytułu albo ostatni."),
            PoleWejscia(nazwa="zlozono", etykieta="Dzień złożenia", podpowiedz="Nie może być późniejszy niż dzisiaj."),
            PoleWejscia(nazwa="kanal", etykieta="Kanał", nazwy=tuple(_KANALY.items()), wybory=_wybory_kanalow),
            PoleWejscia(
                nazwa="okres_wspolnika_id",
                etykieta="Okres wspólnika",
                podpowiedz="Dla wspólnika wskaż okres, którego dotyczy złożenie.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_odnotowania),
        cofniecie="Cofnij złożenie z podaniem powodu.",
        dzien=lambda p: p.zlozono,
    ),
    Operacja(
        klucz="zus.zgloszenie_plik",
        nazwa="Plik zgłoszenia do ZUS",
        opis="Składa plik ZUA, ZZA albo ZWUA dla osoby. Program pliku nie wysyła i nie uznaje go za złożony.",
        skutek=Skutek.ODCZYT,
        polecenie=PlikZgloszenia,
        wykonaj=usluga_zgloszenia_plik.plik_zgloszenia,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj", nazwy=tuple(_RODZAJE.items())),
            PoleWejscia(nazwa="zdarzenie", etykieta="Dzień zdarzenia", podpowiedz="Pierwszy dzień tytułu albo ostatni."),
            PoleWejscia(
                nazwa="przyczyna",
                etykieta="Przyczyna wyrejestrowania",
                nazwy=tuple(_PRZYCZYNY.items()),
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikPlik(limit_bajtow=1_000_000),
        dzien=lambda p: p.zdarzenie,
    ),
)
