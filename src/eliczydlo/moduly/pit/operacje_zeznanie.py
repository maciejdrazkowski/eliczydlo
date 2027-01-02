"""Operacja wyborów do zeznania: jeden zapis z rozliczeniem, prawem do rozliczenia, rachunkiem zwrotu, ulgą abolicyjną, KRS i kwotą OPP."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit.dane_termin import Rezydencja
from eliczydlo.moduly.pit.dane_wspolne import RodzajDziecka, Sposob
from eliczydlo.moduly.pit.dane_zeznanie_skala import Rozliczenie
from eliczydlo.moduly.pit.dane_zeznanie_wybory import WyboryZeznania
from eliczydlo.moduly.pit.dostepnosc import dostepnosc_zeznania
from eliczydlo.moduly.pit.usluga_zeznanie_wybory import zapisz_wybory
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst

_NAZWY_ROZLICZENIA = (
    (Rozliczenie.SAMODZIELNIE, "Sam"),
    (Rozliczenie.Z_MALZONKIEM, "Z małżonkiem"),
    (Rozliczenie.SAMOTNY_RODZIC, "Jako samotny rodzic"),
    (Rozliczenie.PO_SMIERCI_MALZONKA, "Po śmierci małżonka"),
)

_NAZWY_REZYDENCJI = (
    (Rezydencja.POLSKA, "Polska"),
    (Rezydencja.WYJECHAL, "Wyjechał z Polski"),
    (Rezydencja.OGRANICZONY, "Ograniczony obowiązek podatkowy"),
)

_NAZWY_SPOSOBU = (
    (Sposob.MALZONKOWIE, "Z małżonkiem"),
    (Sposob.PO_SMIERCI_MALZONKA, "Po śmierci małżonka"),
    (Sposob.SAMOTNY_RODZIC, "Samotny rodzic"),
)

_NAZWY_RODZAJU_DZIECKA = (
    (RodzajDziecka.MALOLETNIE, "Małoletnie"),
    (RodzajDziecka.ZASILEK_LUB_RENTA, "Z zasiłkiem albo rentą"),
    (RodzajDziecka.UCZACE_SIE, "Uczące się"),
)

# Pola dataklas zagnieżdżonych w wyborach. Nazwy odpowiadają polom dataklas, bo wejście czyta je po nazwie.
_POZYCJE_DZIECKA = (
    PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj dziecka", nazwy=_NAZWY_RODZAJU_DZIECKA),
    PoleWejscia(nazwa="urodzone", etykieta="Data urodzenia"),
    PoleWejscia(nazwa="dochody", etykieta="Dochód dziecka w złotych z groszami"),
)

_POZYCJE_NIEREZYDENTA = (
    PoleWejscia(nazwa="przychody_w_polsce", etykieta="Przychody w Polsce w złotych z groszami"),
    PoleWejscia(nazwa="przychody_calkowite", etykieta="Przychody łącznie w złotych z groszami"),
    PoleWejscia(nazwa="certyfikat", etykieta="Jest certyfikat rezydencji"),
    PoleWejscia(nazwa="wymiana_informacji", etykieta="Jest wymiana informacji z państwem"),
)

_POZYCJE_PRAWA = (
    PoleWejscia(nazwa="sposob", etykieta="Sposób rozliczenia", nazwy=_NAZWY_SPOSOBU),
    PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
    PoleWejscia(nazwa="slub", etykieta="Data ślubu", nieobowiazkowe=True),
    PoleWejscia(nazwa="wspolnosc", etykieta="Wspólność majątkowa trwała w roku"),
    PoleWejscia(nazwa="zgon", etykieta="Data zgonu małżonka", nieobowiazkowe=True),
    PoleWejscia(nazwa="zeznanie", etykieta="Dzień złożenia zeznania", nieobowiazkowe=True),
    PoleWejscia(nazwa="stan_samotny", etykieta="Stan samotnego rodzica"),
    PoleWejscia(nazwa="wychowuje_z_drugim_rodzicem", etykieta="Wychowuje dziecko z drugim rodzicem"),
    PoleWejscia(nazwa="dzieci", etykieta="Dzieci", pozycje=_POZYCJE_DZIECKA),
    PoleWejscia(nazwa="liniowy_lub_ryczalt", etykieta="Ktoś stosuje liniowy albo ryczałt w roku"),
    PoleWejscia(nazwa="tonazowy_lub_okretowy", etykieta="Podatek tonażowy albo przemysł okrętowy"),
    PoleWejscia(nazwa="nierezydent", etykieta="Nierezydent", nieobowiazkowe=True, pozycje=_POZYCJE_NIEREZYDENTA),
)

_POZYCJE_ABOLICJI = (
    PoleWejscia(nazwa="zrodlo_objete", etykieta="Dochód z pracy, usług albo praw autorskich z art. 27g"),
    PoleWejscia(nazwa="kraj_wylaczony", etykieta="Kraj jest na liście wyłączonych", nieobowiazkowe=True),
    PoleWejscia(nazwa="praca_poza_ladem", etykieta="Praca albo usługi poza terytorium lądowym państw"),
)

_POZYCJE_RACHUNKU = (
    PoleWejscia(nazwa="iban", etykieta="Numer rachunku (IBAN)"),
    PoleWejscia(nazwa="prywatny", etykieta="Rachunek prywatny"),
    PoleWejscia(nazwa="kraj", etykieta="Kraj banku, dla zagranicznego", nieobowiazkowe=True),
    PoleWejscia(nazwa="swift", etykieta="Kod SWIFT, dla zagranicznego", nieobowiazkowe=True),
    PoleWejscia(nazwa="waluta", etykieta="Waluta rachunku", nieobowiazkowe=True),
)


def _dzien(p: WyboryZeznania) -> date:
    # Wybory dotyczą całego roku, więc dostępność liczy się na jego ostatni dzień.
    return date(p.rok, 12, 31)


def _zapisz(k: Kontekst, p: WyboryZeznania) -> WyboryZeznania:
    zapisz_wybory(k, p)
    return p


def _zdanie(w: WyboryZeznania) -> str:
    return f"Zapisano wybory do zeznania za {w.rok}."


OPERACJE_ZEZNANIA_WYBOROW: tuple[Operacja[WyboryZeznania, WyboryZeznania, Never, Never], ...] = (
    Operacja(
        klucz="pit.zeznanie_wybory_zapisz",
        nazwa="Wybory do zeznania",
        opis=(
            "Sposób rozliczenia, rachunek zwrotu, odpowiedzi do ulgi abolicyjnej, KRS i kwota OPP za rok. "
            "Nowy zapis cofa poprzedni wpis za ten rok."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=WyboryZeznania,
        wykonaj=_zapisz,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="rozliczenie",
                etykieta="Sposób rozliczenia",
                podpowiedz="Tylko przy skali. Przy podatku liniowym zostaw puste.",
                nazwy=_NAZWY_ROZLICZENIA,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="prawo",
                etykieta="Odpowiedzi o małżeństwie i dzieciach",
                nieobowiazkowe=True,
                pozycje=_POZYCJE_PRAWA,
            ),
            PoleWejscia(
                nazwa="abolicja",
                etykieta="Odpowiedzi do ulgi abolicyjnej",
                nieobowiazkowe=True,
                pozycje=_POZYCJE_ABOLICJI,
            ),
            PoleWejscia(nazwa="opp_krs", etykieta="KRS organizacji OPP", nieobowiazkowe=True),
            PoleWejscia(nazwa="opp_kwota", etykieta="Kwota dla OPP", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="rachunek",
                etykieta="Rachunek do zwrotu",
                nieobowiazkowe=True,
                pozycje=_POZYCJE_RACHUNKU,
            ),
            PoleWejscia(nazwa="rezydencja", etykieta="Rezydencja podatkowa", nazwy=_NAZWY_REZYDENCJI),
            PoleWejscia(nazwa="urzad_zagraniczny", etykieta="Urząd zagraniczny", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="dzien_zeznania",
                etykieta="Dzień złożenia zeznania",
                podpowiedz="Zapłata liczy się do tego dnia, więc zmiana dnia zmienia podatek.",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Cofnij wpis na liście wpisów.",
        dzien=_dzien,
        dostepnosc=dostepnosc_zeznania,
        ekran="/pit/wybory",
    ),
)
