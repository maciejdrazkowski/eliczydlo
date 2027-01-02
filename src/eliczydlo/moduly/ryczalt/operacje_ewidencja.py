"""Operacje ewidencji ryczałtu: dopisanie przychodu z dowodu. Bez reguł, SQL i sieci; liczy to usługa."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ryczalt import usluga
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, WynikWpisu
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.wybor import Gdy

_NAZWY_ZRODLA = (
    (ZrodloPrzychodu.DZIALALNOSC, "Działalność"),
    (ZrodloPrzychodu.NAJEM_PRYWATNY, "Najem prywatny"),
)
_NAZWY_PUNKTU = (
    (Punkt.P1, "Punkt 1"),
    (Punkt.P1B, "Punkt 1b"),
    (Punkt.P2, "Punkt 2"),
    (Punkt.P2A, "Punkt 2a"),
    (Punkt.P2B, "Punkt 2b"),
    (Punkt.P3, "Punkt 3"),
    (Punkt.P4, "Punkt 4"),
    (Punkt.P5, "Punkt 5"),
    (Punkt.P6, "Punkt 6"),
    (Punkt.P7, "Punkt 7"),
    (Punkt.P8, "Punkt 8"),
    (Punkt.ZBYCIE_PRAW, "Zbycie praw"),
)


def _zdanie(w: WynikWpisu) -> str:
    wiersze = len(w.wpisy)
    return f"Zapisano przychód z dowodu {w.numer_dowodu}. Wierszy w ewidencji: {wiersze}, razem {kwota_tekst(w.kwota_razem)} zł."


def _adres_miesiaca(w: WynikWpisu) -> str:
    return f"/op/ryczalt/ewidencja?miesiac={w.miesiac.od:%Y-%m}"


def _dzien(p: DodajPrzychod) -> date:
    return p.data_uzyskania


type OperacjaEwidencji = Operacja[DodajPrzychod, WynikWpisu, Never, Never]

OPERACJE_EWIDENCJI: tuple[OperacjaEwidencji, ...] = (
    Operacja(
        klucz="ryczalt.przychod_dodaj",
        nazwa="Nowy przychód",
        opis="Przychód z dowodu wpisany do ewidencji ryczałtu. Program liczy przychód z kwoty i VAT oraz termin wpisu.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajPrzychod,
        wykonaj=usluga.dodaj_przychod,
        pola=(
            PoleWejscia(nazwa="faktura_sprzedazy_id", etykieta="Faktura", ukryte=True),
            PoleWejscia(nazwa="zaplata_id", etykieta="Zapłata", ukryte=True),
            PoleWejscia(
                nazwa="data_uzyskania",
                etykieta="Data uzyskania przychodu",
                podpowiedz="Dzień, w którym przychód powstał. Przy korekcie zwiększającej podaj dzień dokumentu.",
            ),
            PoleWejscia(nazwa="numer_dowodu", etykieta="Numer dowodu"),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodu", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(
                nazwa="bez_kontrahenta",
                etykieta="Brak nabywcy",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="nr_ksef", etykieta="Numer KSeF", nieobowiazkowe=True),
            PoleWejscia(nazwa="kontrahent_kraj", etykieta="Kraj nabywcy", nieobowiazkowe=True),
            PoleWejscia(nazwa="kontrahent_numer", etykieta="Numer nabywcy", nieobowiazkowe=True),
            PoleWejscia(nazwa="data_otrzymania", etykieta="Data otrzymania dokumentu", nieobowiazkowe=True),
            PoleWejscia(nazwa="uwagi", etykieta="Uwagi", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="korekta_zwiekszajaca",
                etykieta="Dokument zwiększa przychód z wcześniejszego okresu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Pozycje dowodu",
                pozycje=(
                    PoleWejscia(
                        nazwa="punkt",
                        etykieta="Punkt",
                        nazwy=_NAZWY_PUNKTU,
                        podpowiedz=(
                            "Punkt 1b: własność intelektualna od podmiotu powiązanego, także w najmie prywatnym."
                        ),
                    ),
                    PoleWejscia(
                        nazwa="kwota",
                        etykieta="Kwota z dowodu w złotych z groszami. Przy najmie prywatnym kwota otrzymana",
                    ),
                    PoleWejscia(
                        nazwa="vat_nalezny",
                        etykieta="VAT należny w złotych z groszami",
                        gdy=Gdy(vat=(StatusVat.CZYNNY,)),
                        nieobowiazkowe=True,
                    ),
                    PoleWejscia(nazwa="powiazany", etykieta="Podmiot powiązany", nieobowiazkowe=True),
                ),
            ),
        ),
        wynik=WynikKarta(
            zdanie=_zdanie,
            pola=(KolumnaWyniku(nazwa="miesiac", naglowek="Pokaż miesiąc", adres=_adres_miesiaca),),
        ),
        cofniecie="Wpis poprawisz stornem. Pierwotny zapis zostaje w ewidencji.",
        dzien=_dzien,
        dostepnosc=usluga.dostepnosc_ewidencji,
        ekran="/ryczalt/nowy",
    ),
)
