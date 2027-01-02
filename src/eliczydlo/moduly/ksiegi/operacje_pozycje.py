"""Operacje pozycji sprawozdania: lista przypisań, przypisanie konta i cofnięcie przypisania. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_pozycje import (
    KontoPozycje,
    ListaPozycji,
    PokazPozycje,
    PrzypiszKonto,
    StronaPrzypisania,
    Uklad,
    WierszPozycjiKonta,
    WycofajPrzypisanie,
    ZrodloPrzypisania,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.kontekst import Kontekst

_NAZWY_UKLADU = (
    (Uklad.BILANS, "Bilans"),
    (Uklad.RZIS_POR, "Rachunek zysków i strat, wariant porównawczy"),
    (Uklad.RZIS_KALK, "Rachunek zysków i strat, wariant kalkulacyjny"),
)

_NAZWY_STRONY = (
    (StronaPrzypisania.WN, "Wn"),
    (StronaPrzypisania.MA, "Ma"),
    (StronaPrzypisania.OBIE, "Obie"),
)

_NAZWY_ZRODLA = (
    (ZrodloPrzypisania.WLASNE, "Własne"),
    (ZrodloPrzypisania.NADRZEDNE, "Z konta nadrzędnego"),
    (ZrodloPrzypisania.WZORCOWE, "Wzorcowe"),
    (ZrodloPrzypisania.POLITYKA, "Z polityki"),
    (ZrodloPrzypisania.BRAK, "Brak"),
)


def _dzis(k: Kontekst) -> str:
    return k.zegar.dzis().isoformat()


def _zdanie_przypisania(w: KontoPozycje) -> str:
    return f"Zapisano przypisanie konta {w.numer}."


def _zdanie_wycofania(w: KontoPozycje) -> str:
    return f"Wycofano przypisanie konta {w.numer}."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPozycji = (
    Operacja[PokazPozycje, ListaPozycji, WierszPozycjiKonta, Never]
    | Operacja[PrzypiszKonto, KontoPozycje, Never, Never]
    | Operacja[WycofajPrzypisanie, KontoPozycje, Never, Never]
)

OPERACJE: tuple[OperacjaPozycji, ...] = (
    Operacja(
        klucz="ksiegi.konta_pozycje",
        nazwa="Pozycje sprawozdania przy kontach",
        opis="Każde konto z przypisaniem do pozycji dla każdego układu i strony, ze źródłem. Filtr pokazuje konta bez pozycji",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPozycje,
        wykonaj=usluga.pokaz_pozycje,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień, na który pokazać przypisania", podstaw=_dzis),
            PoleWejscia(
                nazwa="tylko_bez_pozycji",
                etykieta="Tylko konta bez pozycji",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="numer", naglowek="Konto"),
                KolumnaWyniku(nazwa="uklad", naglowek="Układ", nazwy=_NAZWY_UKLADU),
                KolumnaWyniku(nazwa="strona", naglowek="Strona", nazwy=_NAZWY_STRONY),
                KolumnaWyniku(nazwa="pozycja", naglowek="Pozycja"),
                KolumnaWyniku(nazwa="zrodlo", naglowek="Źródło", nazwy=_NAZWY_ZRODLA),
            ),
            pusto="Żadne konto nie ma przypisania do pozycji.",
            dodaj="ksiegi.konto_przypisz",
            panel=(
                KolumnaWyniku(nazwa="nazwa", naglowek="Nazwa"),
                KolumnaWyniku(nazwa="pozycja_po_12", naglowek="Po 12 miesiącach"),
            ),
        ),
        menu=Menu("Księgi", 25),
    ),
    Operacja(
        klucz="ksiegi.konto_przypisz",
        nazwa="Przypisz konto do pozycji",
        opis="Wskazuje pozycję załącznika nr 1 dla konta w układzie i stronie. Poprzednie przypisanie tej pary zostaje wycofane",
        skutek=Skutek.ZAPIS,
        polecenie=PrzypiszKonto,
        wykonaj=usluga.przypisz_konto,
        pola=(
            PoleWejscia(nazwa="konto_id", etykieta="Numer konta"),
            PoleWejscia(nazwa="uklad", etykieta="Układ sprawozdania", nazwy=_NAZWY_UKLADU),
            PoleWejscia(nazwa="strona", etykieta="Strona przypisania", nazwy=_NAZWY_STRONY),
            PoleWejscia(
                nazwa="pozycja",
                etykieta="Kod pozycji, np. AKT.B.II.3.a.1, albo POZA dla rachunku zysków i strat",
            ),
            PoleWejscia(
                nazwa="pozycja_po_12",
                etykieta="Druga pozycja dla podziału na 12 miesięcy, tylko dla należności i zobowiązań z dostaw i usług",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="powiazana", etykieta="Konto dotyczy jednostek powiązanych"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_przypisania),
        cofniecie="Cofnięcie to ponowne przypisanie poprzedniej pozycji. Zapis zostaje w dzienniku.",
    ),
    Operacja(
        klucz="ksiegi.konto_przypisanie_wycofaj",
        nazwa="Wycofaj przypisanie konta",
        opis="Wycofuje czynne przypisanie konta dla układu i strony. Konto bez pozycji zatrzyma sprawozdanie",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajPrzypisanie,
        wykonaj=usluga.wycofaj_przypisanie,
        pola=(
            PoleWejscia(nazwa="konto_id", etykieta="Numer konta"),
            PoleWejscia(nazwa="uklad", etykieta="Układ sprawozdania", nazwy=_NAZWY_UKLADU),
            PoleWejscia(nazwa="strona", etykieta="Strona przypisania", nazwy=_NAZWY_STRONY),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
        cofniecie="Cofnięcie to ponowne przypisanie wycofanej pozycji.",
    ),
)
