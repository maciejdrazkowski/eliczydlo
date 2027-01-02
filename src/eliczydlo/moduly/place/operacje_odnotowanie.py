"""Operacje podglądu i odnotowania zgłoszenia ZUS: podgląd pliku, odnotowanie złożenia i jego cofnięcie. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Never

from eliczydlo.moduly.place import usluga_odnotowanie as usluga
from eliczydlo.moduly.place.dane_kedu_zgloszenia import (
    Inicjatywa,
    PrzyczynaWyrejestrowania,
    PrzygotujZgloszenie,
    RodzajZgloszenia,
    UstanieStosunkuPracy,
)
from eliczydlo.moduly.place.dane_odnotowanie import CofnijOdnotowanie, OdnotujZgloszenie, TekstZgloszenia
from eliczydlo.operacje.deklaracja import CofaOperacja, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA

_NAZWY_RODZAJU: tuple[tuple[Enum, str], ...] = (
    (RodzajZgloszenia.ZUA, "ZUA, zgłoszenie do ubezpieczeń"),
    (RodzajZgloszenia.ZZA, "ZZA, zgłoszenie zmiany danych"),
    (RodzajZgloszenia.ZWUA, "ZWUA, wyrejestrowanie"),
)
_NAZWY_PRZYCZYNY: tuple[tuple[Enum, str], ...] = (
    (PrzyczynaWyrejestrowania.USTANIE_TYTULU, "ustanie tytułu do ubezpieczeń"),
    (PrzyczynaWyrejestrowania.ZGON, "zgon osoby ubezpieczonej"),
    (PrzyczynaWyrejestrowania.INNA, "inna przyczyna wyrejestrowania"),
    (PrzyczynaWyrejestrowania.ZAWIESZENIE_DZIALALNOSCI, "zawieszenie działalności"),
    (PrzyczynaWyrejestrowania.ZAWIESZENIE_MARYNARZA, "zawieszenie marynarza"),
    (PrzyczynaWyrejestrowania.PRZEJSCIE_ZAKLADU, "przejście zakładu pracy"),
)
_NAZWY_INICJATYWY: tuple[tuple[Enum, str], ...] = (
    (Inicjatywa.PRACOWNIK, "pracownik"),
    (Inicjatywa.PRACODAWCA, "pracodawca"),
)


@dataclass(frozen=True, slots=True)
class FormaPokazu:
    """Płaski formularz podglądu: ustanie stosunku pracy ma pola osobno, bo formularz nie zagnieżdża dataklas."""

    umowa_id: int
    rodzaj: RodzajZgloszenia
    przyczyna: PrzyczynaWyrejestrowania | None
    ustanie_ostatni_dzien: date | None
    ustanie_kod_trybu: str | None
    ustanie_kod_podstawy: str | None
    ustanie_podstawa_opis: str | None
    ustanie_inicjatywa: Inicjatywa | None


@dataclass(frozen=True, slots=True)
class FormaOdnotowania:
    umowa_id: int
    rodzaj: RodzajZgloszenia
    zdarzenie: date
    dzien_zlozenia: date
    numer: str | None


@dataclass(frozen=True, slots=True)
class FormaCofniecia:
    zlozenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WynikOdnotowania:
    id: int


_POLA_POKAZU: tuple[PoleWejscia, ...] = (
    PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
    PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj", nazwy=_NAZWY_RODZAJU),
    PoleWejscia(
        nazwa="przyczyna",
        etykieta="Przyczyna wyrejestrowania",
        nazwy=_NAZWY_PRZYCZYNY,
        nieobowiazkowe=True,
    ),
    PoleWejscia(
        nazwa="ustanie_ostatni_dzien",
        etykieta="Ostatni dzień umowy pracownika",
        podpowiedz="Tylko dla ZWUA pracownika przy przyczynie 100 albo 500.",
        nieobowiazkowe=True,
    ),
    PoleWejscia(nazwa="ustanie_kod_trybu", etykieta="Kod trybu ustania, np. 22R", nieobowiazkowe=True),
    PoleWejscia(
        nazwa="ustanie_kod_podstawy",
        etykieta="Kod podstawy prawnej, 400 do 463 albo 550",
        nieobowiazkowe=True,
    ),
    PoleWejscia(nazwa="ustanie_podstawa_opis", etykieta="Przepis przy kodzie 550", nieobowiazkowe=True),
    PoleWejscia(
        nazwa="ustanie_inicjatywa",
        etykieta="Kto zaproponował zakończenie",
        nazwy=_NAZWY_INICJATYWY,
        nieobowiazkowe=True,
    ),
)

_POLA_ODNOTOWANIA: tuple[PoleWejscia, ...] = (
    PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
    PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj", nazwy=_NAZWY_RODZAJU),
    PoleWejscia(
        nazwa="zdarzenie",
        etykieta="Dzień zdarzenia",
        podpowiedz="Początek umowy albo jej ostatni dzień.",
    ),
    PoleWejscia(nazwa="dzien_zlozenia", etykieta="Dzień złożenia w ZUS"),
    PoleWejscia(nazwa="numer", etykieta="Numer potwierdzenia", nieobowiazkowe=True),
)

_POLA_COFNIECIA: tuple[PoleWejscia, ...] = (
    PoleWejscia(nazwa="zlozenie_id", etykieta="Numer złożenia"),
    PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
)


def _ustanie(f: FormaPokazu) -> UstanieStosunkuPracy | None:
    pola = (f.ustanie_ostatni_dzien, f.ustanie_kod_trybu, f.ustanie_kod_podstawy, f.ustanie_inicjatywa)
    if all(pole is None for pole in pola):
        # Brak danych końca umowy sprawdza usługa, bo zależy od tego, czy to pracownik.
        return None
    if (
        f.ustanie_ostatni_dzien is None
        or f.ustanie_kod_trybu is None
        or f.ustanie_kod_podstawy is None
        or f.ustanie_inicjatywa is None
    ):
        raise _brak_ustania()
    return UstanieStosunkuPracy(
        ostatni_dzien=f.ustanie_ostatni_dzien,
        kod_trybu=f.ustanie_kod_trybu,
        kod_podstawy=f.ustanie_kod_podstawy,
        podstawa_opis=f.ustanie_podstawa_opis,
        inicjatywa=f.ustanie_inicjatywa,
    )


def _brak_ustania() -> Odmowa:
    return Odmowa(
        "place.zgloszenie_brak_ustania",
        "Wyrejestrowanie pracownika wymaga danych o końcu umowy.",
        "Wpisz tryb, podstawę i kto zakończył umowę.",
        pole="ustanie",
    )


def _pokaz(k: Kontekst, f: FormaPokazu) -> TekstZgloszenia:
    return usluga.pokaz_zgloszenie(
        k,
        PrzygotujZgloszenie(
            umowa_id=f.umowa_id,
            rodzaj=f.rodzaj,
            przyczyna=f.przyczyna,
            ustanie=_ustanie(f),
        ),
    )


def _odnotuj(k: Kontekst, f: FormaOdnotowania) -> WynikOdnotowania:
    # Ręczne złożenie nie ma godziny, więc zapisuje się o północy dnia, w którym je złożono.
    zlozono = datetime(f.dzien_zlozenia.year, f.dzien_zlozenia.month, f.dzien_zlozenia.day, tzinfo=WARSZAWA)
    zlozenie_id = usluga.odnotuj_zgloszenie(
        k,
        OdnotujZgloszenie(
            umowa_id=f.umowa_id,
            rodzaj=f.rodzaj,
            zdarzenie=f.zdarzenie,
            zlozono=zlozono,
            numer=f.numer,
        ),
    )
    return WynikOdnotowania(id=zlozenie_id)


def _cofnij(k: Kontekst, f: FormaCofniecia) -> None:
    usluga.cofnij_odnotowanie(k, CofnijOdnotowanie(zlozenie_id=f.zlozenie_id, powod=f.powod))


def _zdanie_pokazu(t: TekstZgloszenia) -> str:
    return " ".join([f"{t.tytul}.", *(f"{pole.nazwa}: {pole.wartosc}." for pole in t.pola), *t.uwagi])


def _zdanie_odnotowania(_w: WynikOdnotowania) -> str:
    return "Zgłoszenie odnotowano. Pozycja zniknęła z listy terminów."


def _zdanie_cofniecia(_w: None) -> str:
    return "Odnotowanie cofnięto. Pozycja wraca na listę terminów."


type OperacjaOdnotowania = (
    Operacja[FormaPokazu, TekstZgloszenia, Never, Never]
    | Operacja[FormaOdnotowania, WynikOdnotowania, Never, Never]
    | Operacja[FormaCofniecia, None, Never, Never]
)

OPERACJE_ODNOTOWANIA: tuple[OperacjaOdnotowania, ...] = (
    Operacja(
        klucz="place.zgloszenie_pokaz",
        nazwa="Podgląd zgłoszenia do ZUS",
        opis="Pokazuje dane zgłoszenia ZUA, ZZA albo ZWUA zwykłym tekstem. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=FormaPokazu,
        wykonaj=_pokaz,
        pola=_POLA_POKAZU,
        wynik=WynikKarta(zdanie=_zdanie_pokazu),
        ekran="/place/zgloszenie",
    ),
    Operacja(
        klucz="place.zgloszenie_odnotuj",
        nazwa="Odnotowanie zgłoszenia do ZUS",
        opis="Zapisuje, że zgłoszenie złożono w ZUS. Nic nie wysyła.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaOdnotowania,
        wykonaj=_odnotuj,
        pola=_POLA_ODNOTOWANIA,
        wynik=WynikKarta(zdanie=_zdanie_odnotowania),
        ekran="/place/zgloszenie",
        cofniecie="Cofnij złożenie na liście terminów.",
        cofa_operacja=CofaOperacja(
            operacja="place.zgloszenie_odnotowanie_cofnij",
            pole_polecenia="zlozenie_id",
            pole_wyniku="id",
        ),
    ),
    Operacja(
        klucz="place.zgloszenie_odnotowanie_cofnij",
        nazwa="Cofnięcie odnotowania zgłoszenia",
        opis="Cofa odnotowanie złożenia z podaniem powodu. Pozycja wraca na listę terminów.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaCofniecia,
        wykonaj=_cofnij,
        pola=_POLA_COFNIECIA,
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Odnotuj złożenie jeszcze raz.",
        ekran="/place/zgloszenie",
    ),
)
