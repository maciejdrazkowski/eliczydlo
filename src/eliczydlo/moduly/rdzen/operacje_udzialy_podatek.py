"""Operacje aportu i udziałów po przekształceniu: trzy odczyty z kartą wyniku. Bez zapisu, bez bazy i bez sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen.dane_udzialy_podatek import (
    AportDochodPolecenie,
    AportWyrownaniePolecenie,
    PrzedmiotAportu,
    WynikRozliczenia,
    ZbyciePolecenie,
)
from eliczydlo.moduly.rdzen.usluga_udzialy_podatek import (
    aport_dochod,
    aport_wyrownanie,
    zbycie_po_przeksztalceniu,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_PRZEDMIOTU = (
    (PrzedmiotAportu.SRODEK_TRWALY, "Środek trwały albo wartość niematerialna i prawna"),
    (PrzedmiotAportu.INNY_SKLADNIK, "Inny składnik majątku"),
    (PrzedmiotAportu.PRZEDSIEBIORSTWO, "Przedsiębiorstwo albo jego zorganizowana część"),
    (PrzedmiotAportu.WIERZYTELNOSC_ALBO_UDZIALY, "Wierzytelność albo udziały"),
)


def _zdanie(w: WynikRozliczenia) -> str:
    return w.zdanie


def _dzien_aportu(p: AportDochodPolecenie) -> date:
    return p.dzien


def _dzien_wyrownania(p: AportWyrownaniePolecenie) -> date:
    return p.dzien


def _dzien_zbycia(p: ZbyciePolecenie) -> date:
    return p.dzien


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaUdzialow = (
    Operacja[AportDochodPolecenie, WynikRozliczenia, Never, Never]
    | Operacja[AportWyrownaniePolecenie, WynikRozliczenia, Never, Never]
    | Operacja[ZbyciePolecenie, WynikRozliczenia, Never, Never]
)

OPERACJE_UDZIALOW: tuple[OperacjaUdzialow, ...] = (
    Operacja(
        klucz="rdzen.aport_dochod",
        nazwa="Aport: dochód z wniesienia wkładu",
        opis=(
            "Dochód z wkładu niepieniężnego do spółki przy przekształceniu JDG. Zmiana od 1.01.2027 dla spółki "
            "powstałej z przekształcenia innej spółki tu nie liczy się."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=AportDochodPolecenie,
        wykonaj=aport_dochod,
        pola=(
            PoleWejscia(nazwa="przedmiot", etykieta="Co wnosisz do spółki", nazwy=_NAZWY_PRZEDMIOTU),
            PoleWejscia(
                nazwa="wartosc_z_umowy",
                etykieta="Wartość wkładu w umowie spółki w złotych z groszami, pusta gdy umowa jej nie podaje",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="wartosc_rynkowa", etykieta="Wartość rynkowa na dzień przeniesienia własności"),
            PoleWejscia(
                nazwa="podstawa_kosztu",
                etykieta="Wartość początkowa, wydatki niezaliczone do kosztów albo wartość z ksiąg podatkowych",
            ),
            PoleWejscia(
                nazwa="odpisy",
                etykieta="Odpisy amortyzacyjne od środka trwałego albo wartości niematerialnej i prawnej, inaczej 0",
            ),
            PoleWejscia(
                nazwa="przejete_wartosci_z_ksiag",
                etykieta="Spółka przejęła wartości składników z ksiąg podatkowych",
            ),
            PoleWejscia(
                nazwa="spolka_opodatkowana_w_ue",
                etykieta="Spółka podlega opodatkowaniu w UE lub EOG od całości dochodów",
            ),
            PoleWejscia(
                nazwa="uzasadnienie_ekonomiczne",
                etykieta="Czy wkład ma uzasadnione przyczyny gospodarcze, a nie niższy podatek jest głównym celem",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="dzien", etykieta="Dzień rejestracji spółki albo wpisu podwyższenia kapitału"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        dzien=_dzien_aportu,
    ),
    Operacja(
        klucz="rdzen.aport_wyrownanie",
        nazwa="Aport: wyrównanie zawyżonego wkładu",
        opis=(
            "Porównanie wartości wkładu z wartością zbywczą w dniu umowy spółki z o.o. Różnica to ryzyko, "
            "a nie dług. Zwolnić z obowiązku wyrównania nie wolno."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=AportWyrownaniePolecenie,
        wykonaj=aport_wyrownanie,
        pola=(
            PoleWejscia(nazwa="wartosc_wkladu", etykieta="Wartość wkładu niepieniężnego w umowie spółki"),
            PoleWejscia(nazwa="wartosc_zbywcza", etykieta="Wartość zbywcza wkładu w dniu zawarcia umowy"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień zawarcia umowy spółki"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        dzien=_dzien_wyrownania,
    ),
    Operacja(
        klucz="rdzen.zbycie_po_przeksztalceniu",
        nazwa="Zbycie udziałów po przekształceniu",
        opis=(
            "Dochód z odpłatnego zbycia udziałów spółki powstałej z przekształcenia JDG. Koszt dzieli się "
            "według liczby udziałów, bo przepis mówi tylko o całości."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=ZbyciePolecenie,
        wykonaj=zbycie_po_przeksztalceniu,
        pola=(
            PoleWejscia(nazwa="przychod", etykieta="Przychód ze zbycia w złotych z groszami"),
            PoleWejscia(
                nazwa="wartosc_podatkowa_majatku",
                etykieta="Suma z wykazu majątku przyjęta dla celów podatkowych",
            ),
            PoleWejscia(
                nazwa="wartosc_z_objecia",
                etykieta="Wartość składników majątku z dnia objęcia udziałów",
            ),
            PoleWejscia(nazwa="udzialy_zbywane", etykieta="Liczba zbywanych udziałów"),
            PoleWejscia(nazwa="udzialy_razem", etykieta="Liczba udziałów objętych w zamian za wkład"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień przeniesienia na nabywcę własności udziałów"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        dzien=_dzien_zbycia,
    ),
)
