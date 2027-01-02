"""Operacje zawiązania spółki z o.o.: umowa, wpis do KRS, cofnięcie zdarzenia i dane zawiązania."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen.dane_zawiazanie import (
    CofnijZdarzenieSpolki,
    PokazZawiazanie,
    WynikZawiazania,
    WynikZdarzenia,
    WycofajZawiazanie,
    ZapiszUmoweSpolki,
    ZapiszWpisKrs,
    ZapiszZawiazanie,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy
from eliczydlo.moduly.rdzen.usluga_spolka import dostepnosc, spolka_zoo_dzis
from eliczydlo.moduly.rdzen.usluga_zawiazanie import (
    cofnij_zdarzenie_spolki,
    wycofaj_zawiazanie,
    zapisz_umowe_spolki,
    zapisz_wpis_krs,
    zapisz_zawiazanie,
    zawiazanie,
)
from eliczydlo.operacje.deklaracja import CofaOperacja, Menu, Operacja, PoleWejscia, Skutek, WynikKarta

_FORMY = (
    (FormaUmowy.S24, "Wzorzec umowy w systemie teleinformatycznym (S24)"),
    (FormaUmowy.NOTARIALNA, "Akt notarialny"),
)

_COFNIJ_ZDARZENIE = CofaOperacja(
    operacja="rdzen.zdarzenie_spolki_cofnij",
    pole_polecenia="zdarzenie_id",
    pole_wyniku="id",
)


def _zdanie_zdarzenia(w: WynikZdarzenia) -> str:
    return w.zdanie


def _zdanie_zawiazania(w: WynikZawiazania) -> str:
    return " ".join((f"Stan spółki: {w.stan.value}.", *w.uwagi))


def _zdanie_wycofania(_w: None) -> str:
    return "Dane zawiązania wycofano."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaZawiazania = (
    Operacja[ZapiszUmoweSpolki, WynikZdarzenia, Never, Never]
    | Operacja[ZapiszWpisKrs, WynikZdarzenia, Never, Never]
    | Operacja[CofnijZdarzenieSpolki, WynikZdarzenia, Never, Never]
    | Operacja[PokazZawiazanie, WynikZawiazania, Never, Never]
    | Operacja[ZapiszZawiazanie, WynikZawiazania, Never, Never]
    | Operacja[WycofajZawiazanie, None, Never, Never]
)

OPERACJE_ZAWIAZANIA: tuple[OperacjaZawiazania, ...] = (
    Operacja(
        klucz="rdzen.umowa_spolki_zapisz",
        nazwa="Umowa spółki",
        opis=(
            "Dzień, forma i kapitał umowy spółki z o.o. Zgłoszenie do sądu liczy się od tego dnia. "
            "Przy wzorcu umowy podajesz też opłatę."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszUmoweSpolki,
        wykonaj=zapisz_umowe_spolki,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień zawarcia umowy"),
            PoleWejscia(nazwa="forma", etykieta="Forma umowy", nazwy=_FORMY),
            PoleWejscia(nazwa="kapital", etykieta="Kapitał zakładowy w złotych z groszami"),
            PoleWejscia(nazwa="udzial", etykieta="Wartość nominalna udziału w złotych z groszami"),
            PoleWejscia(
                nazwa="oplaty",
                etykieta="Opłata od umowy w złotych, wymagana przy wzorcu umowy",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zdarzenia),
        cofniecie="Cofnij umowę spółki i zapisz ją ponownie.",
        cofa_operacja=_COFNIJ_ZDARZENIE,
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.wpis_krs_zapisz",
        nazwa="Wpis do KRS",
        opis="Dzień wpisu spółki do Krajowego Rejestru Sądowego. Bez umowy wpis się zapisuje.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszWpisKrs,
        wykonaj=zapisz_wpis_krs,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień wpisu do KRS"),),
        wynik=WynikKarta(zdanie=_zdanie_zdarzenia),
        cofniecie="Cofnij wpis i zapisz go ponownie.",
        cofa_operacja=_COFNIJ_ZDARZENIE,
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.zdarzenie_spolki_cofnij",
        nazwa="Cofnij umowę albo wpis",
        opis="Cofa zapisaną umowę spółki albo wpis do KRS. Dane zawiązania muszą być najpierw wycofane.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZdarzenieSpolki,
        wykonaj=cofnij_zdarzenie_spolki,
        pola=(
            PoleWejscia(nazwa="zdarzenie_id", etykieta="Numer zdarzenia z listy dat spółki"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zdarzenia),
        cofniecie="Zapisz umowę albo wpis ponownie.",
    ),
    Operacja(
        klucz="rdzen.zawiazanie",
        nazwa="Zawiązanie spółki",
        opis="Stan spółki po umowie i wpisie: terminy zgłoszenia, wkładów i oświadczenia oraz uwagi o odpowiedzialności.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZawiazanie,
        wykonaj=zawiazanie,
        pola=(),
        wynik=WynikKarta(zdanie=_zdanie_zawiazania),
        menu=Menu("Firma", 60, widoczne=spolka_zoo_dzis),
    ),
    Operacja(
        klucz="rdzen.zawiazanie_zapisz",
        nazwa="Dane zawiązania",
        opis=(
            "Zgłoszenie do sądu, podpisy zarządu, wkłady i oświadczenie przy umowie spółki. Sąd i siedzibę "
            "wpisuje się osobno."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZawiazanie,
        wykonaj=zapisz_zawiazanie,
        pola=(
            PoleWejscia(nazwa="umowa_id", etykieta="Numer zdarzenia umowy spółki z listy dat"),
            PoleWejscia(nazwa="siedziba", etykieta="Siedziba spółki na dzień umowy"),
            PoleWejscia(nazwa="przedmiot", etykieta="Przedmiot działalności"),
            PoleWejscia(nazwa="czas_oznaczony", etykieta="Spółka zawarta na czas oznaczony"),
            PoleWejscia(
                nazwa="czas_trwania",
                etykieta="Czas trwania, wymagany przy czasie oznaczonym",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zgloszono",
                etykieta="Dzień zgłoszenia do sądu, puste gdy nie zgłoszono",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="podpisali_wszyscy",
                etykieta="Wniosek podpisali wszyscy członkowie zarządu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="odmowa_prawomocna",
                etykieta="Dzień prawomocnej odmowy rejestracji",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wklady_wniesione",
                etykieta="Dzień ostatniego wkładu pieniężnego",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="oswiadczenie",
                etykieta="Dzień złożenia oświadczenia zarządu do sądu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="oswiadczenie_dolaczono",
                etykieta="Oświadczenie o wkładach dołączono do zgłoszenia, przy wzorcu z dniem wpisu wymagane",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zawiazania),
        cofniecie="Popraw dane tą samą operacją albo wycofaj wpis.",
    ),
    Operacja(
        klucz="rdzen.zawiazanie_wycofaj",
        nazwa="Wycofaj dane zawiązania",
        opis="Wycofuje dane zawiązania. Okno siedziby i sądu zostaje, bo okien się nie usuwa.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajZawiazanie,
        wykonaj=wycofaj_zawiazanie,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer zapisanych danych zawiązania"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
        cofniecie="Zapisz dane ponownie.",
    ),
)
