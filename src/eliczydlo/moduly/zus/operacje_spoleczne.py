"""Operacje składek społecznych właściciela: kwota wpisana ręcznie, jej cofnięcie i odczyt składek za miesiące."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_reczna, usluga_spoleczne
from eliczydlo.moduly.zus.dane_kartoteka import RodzajSkladki, SkutekZapisu, WynikZapisu
from eliczydlo.moduly.zus.dane_spoleczne import SkladkiMiesiaca
from eliczydlo.moduly.zus.usluga_reczna import CofnijReczna, ZapiszSkladkeReczna
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.okres import Okres

_ROLE_SKLADEK = (Rola.WLASCICIEL, Rola.OSOBA_WSPOLPRACUJACA)

_NAZWY_RODZAJU = (
    (RodzajSkladki.SPOLECZNE, "Emerytalna i rentowa"),
    (RodzajSkladki.ZDROWOTNA, "Zdrowotna"),
    (RodzajSkladki.FP_FS, "Fundusz Pracy i FGŚP"),
)

_DANE_POTWIERDZENIA = (
    KolumnaWyniku(nazwa="przed", naglowek="Było"),
    KolumnaWyniku(nazwa="po", naglowek="Będzie"),
    KolumnaWyniku(nazwa="do_korekty", naglowek="Do korekty"),
    KolumnaWyniku(nazwa="uwagi", naglowek="Uwagi"),
)


@dataclass(frozen=True, slots=True)
class PokazSkladki:
    osoba_id: int
    okres: Okres


def _wybory_osob(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple(
        (str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None) if o.rola in _ROLE_SKLADEK
    )


def _zdanie_zapisu(w: WynikZapisu) -> str:
    return f"Zapisano składkę wpisaną ręcznie (wpis {w.id})."


def _zdanie_cofniecia(w: WynikZapisu) -> str:
    return f"Cofnięto składkę wpisaną ręcznie (wpis {w.id})."


def _pytanie_zapisu(p: SkutekZapisu) -> str:
    return f"Zapisać składkę? Było: {p.przed}. Będzie: {p.po}."


def _pytanie_cofniecia(p: SkutekZapisu) -> str:
    return f"Cofnąć składkę? Była: {p.przed}."


def _kwota_miesiaca(m: SkladkiMiesiaca) -> str:
    if m.reczna is not None:
        return f"{kwota_tekst(m.reczna)} zł wpisane ręcznie"
    if m.obliczenie is None:
        return "brak danych"
    # Za miesiąc bez emerytalnego i rentowego `razem` też jest, bo reguła zwraca zera.
    razem = Decimal(0) if not any(kwota.klucz == "razem" for kwota in m.obliczenie.kwoty) else m.obliczenie.kwota("razem").wartosc
    return f"{kwota_tekst(razem)} zł"


def _zdanie_skladek(w: tuple[SkladkiMiesiaca, ...]) -> str:
    if not w:
        return "Nie ma składek za ten okres."
    return " ".join(f"{m.miesiac.od:%m.%Y}: {_kwota_miesiaca(m)}." for m in w)


def _pokaz(k: Kontekst, p: PokazSkladki) -> tuple[SkladkiMiesiaca, ...]:
    return usluga_spoleczne.skladki_spoleczne_okresu(k, p.osoba_id, p.okres)


type OperacjaSpoleczna = (
    Operacja[ZapiszSkladkeReczna, WynikZapisu, Never, SkutekZapisu]
    | Operacja[CofnijReczna, WynikZapisu, Never, SkutekZapisu]
    | Operacja[PokazSkladki, tuple[SkladkiMiesiaca, ...], Never, Never]
)

OPERACJE: tuple[OperacjaSpoleczna, ...] = (
    Operacja(
        klucz="zus.reczna_zapisz",
        nazwa="Składka wpisana ręcznie",
        opis=(
            "Zapisuje kwotę składek za miesiąc właściciela albo zapłatę wspólnika spółki cywilnej. Kwota zastępuje "
            "obliczenie i nie podaje podstawy, więc nie da się jej połączyć z limitem rocznym."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszSkladkeReczna,
        wykonaj=usluga_reczna.zapisz_skladke_reczna,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob, nieobowiazkowe=True),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Numer wspólnika", nieobowiazkowe=True),
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc", podpowiedz="Za który miesiąc jest składka albo zapłata."),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj składki", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="kwota", etykieta="Kwota", podpowiedz="Zero jest wpisem, nie brakiem."),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Wpisz kwotę jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_reczna.podglad_zapisz_skladke_reczna,
            pytanie=_pytanie_zapisu,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zapisz składkę",
        ),
    ),
    Operacja(
        klucz="zus.reczna_cofnij",
        nazwa="Cofnij składkę wpisaną ręcznie",
        opis="Cofa czynny wpis kwoty ręcznej z podaniem powodu. Wpis zostaje w historii.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijReczna,
        wykonaj=usluga_reczna.cofnij_reczna,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Wpisz kwotę jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_reczna.podglad_cofnij_reczna,
            pytanie=_pytanie_cofniecia,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Cofnij wpis",
        ),
    ),
    Operacja(
        klucz="zus.skladki_pokaz",
        nazwa="Składki społeczne za miesiące",
        opis="Składki emerytalne, rentowe i Fundusz Pracy właściciela za wskazany okres. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazSkladki,
        wykonaj=_pokaz,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="okres", etykieta="Okres", podpowiedz="Miesiąc, kilka miesięcy albo rok."),
        ),
        wynik=WynikKarta(zdanie=_zdanie_skladek),
    ),
)
