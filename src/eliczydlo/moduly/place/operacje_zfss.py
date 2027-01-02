"""Operacje ZFŚS: zapis funduszu i liczb roku oraz odczyt odpisu za rok. Bez reguł, SQL i sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.place import usluga_zfss as usluga
from eliczydlo.moduly.place.dane_zfss import PokazZfss, WynikZfss, ZapiszZfss, ZapisanyZfss
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst


def _dzien_zapisu(p: ZapiszZfss) -> date:
    return p.od


def _zdanie_zapisu(w: ZapisanyZfss) -> str:
    if w.dobrowolny:
        return f"Zapisano fundusz dobrowolny za {w.rok} rok."
    return f"Zapisano brak funduszu dobrowolnego za {w.rok} rok."


def _zdanie_odczytu(w: WynikZfss) -> str:
    if w.obliczenie is None:
        return f"Za {w.rok} rok fundusz nie ma odpisu: poniżej progu i bez zapisanych danych."
    odpis = w.obliczenie.kwota("odpis").wartosc
    if "pierwsza_czesc" not in w.obliczenie.wyniki:
        return f"Za {w.rok} rok fundusz nie powstaje, odpis wynosi {kwota_tekst(odpis)}."
    pierwsza = w.obliczenie.kwota("pierwsza_czesc").wartosc
    return (
        f"Odpis za {w.rok} rok wynosi {kwota_tekst(odpis)}, "
        f"pierwsza część do 31 maja {kwota_tekst(pierwsza)}."
    )


type OperacjaZfss = Operacja[ZapiszZfss, ZapisanyZfss, Never, Never] | Operacja[PokazZfss, WynikZfss, Never, Never]

OPERACJE_ZFSS: tuple[OperacjaZfss, ...] = (
    Operacja(
        klucz="place.zfss_ustaw",
        nazwa="Zakładam fundusz socjalny",
        opis=(
            "Fundusz dobrowolny albo brak funduszu od dnia i trzy liczby roku do odpisu. Zapisuje dane roku. "
            "Regulamin funduszu uzgadnia się z pracownikami wybranymi przez załogę."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZfss,
        wykonaj=usluga.ustaw_zfss,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok odpisu"),
            PoleWejscia(nazwa="od", etykieta="Dzień, od którego fundusz obowiązuje"),
            PoleWejscia(nazwa="dobrowolny", etykieta="Fundusz dobrowolny, na wniosek pracodawcy (nie: brak funduszu)"),
            PoleWejscia(nazwa="przecietna_zwykla", etykieta="Przeciętna liczba zatrudnionych, odpis podstawowy"),
            PoleWejscia(
                nazwa="przecietna_szczegolna",
                etykieta="Przeciętna liczba zatrudnionych, odpis szczególny",
            ),
            PoleWejscia(
                nazwa="niepelnosprawni_do_zwiekszenia",
                etykieta="Zatrudnieni ze znacznym lub umiarkowanym stopniem niepełnosprawności, 0 gdy nie zwiększasz",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Ustaw fundusz jeszcze raz.",
        dzien=_dzien_zapisu,
    ),
    Operacja(
        klucz="place.zfss",
        nazwa="Odpis na fundusz socjalny za rok",
        opis="Odpis i pierwsza część za rok z etatów na 1 stycznia i zapisanych liczb. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZfss,
        wykonaj=usluga.odpis_zfss_roku,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok odpisu"),),
        wynik=WynikKarta(zdanie=_zdanie_odczytu),
    ),
)
