"""Reguła sprawozdania o terminach zapłaty: składa je spółka z o.o. na liście Ministra Finansów, jeśli nie jest wyłączona."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_sprawozdanie import DaneSprawozdania
from eliczydlo.moduly.ordynacja.podstawy import OPOZ_13A_1
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KLUCZ_WYBORU = "ordynacja.sprawozdanie_zaplaty"
KLUCZ_TERMINU = "ordynacja.sprawozdanie_zaplaty_termin"
# Obowiązek z art. 13a pojawił się w przepisach od 2023 r., więc dla wcześniejszych dni program nie ma reguły.
OD = date(2023, 1, 1)


def sprawozdanie_zaplaty(r: Rachunek, d: DaneSprawozdania) -> Obliczenie:
    # Bez odpowiedzi nie wiadomo, czy firma jest na liście, więc program odmawia zamiast zakładać „nie”.
    if d.na_liscie is None:
        raise Odmowa(
            kod="ordynacja.sprawozdanie_brak_danych",
            komunikat="Nie zapisano, czy dane firmy są na liście Ministra Finansów.",
            co_dalej="Sprawdź listę podatników CIT i zapisz odpowiedź.",
            pole="na_liscie",
            przepisy=(OPOZ_13A_1,),
        )
    skladane = d.na_liscie and not d.wylaczony
    r.ustal(
        "skladane",
        "Składa sprawozdanie o terminach zapłaty",
        skladane,
        "Dane firmy są na liście Ministra Finansów i podmiot nie jest wyłączony.",
        (OPOZ_13A_1,),
    )
    if skladane:
        # Termin liczy się od dnia 31 grudnia roku danych, a przepis nie każe go przesuwać na dzień roboczy.
        r.termin(KLUCZ_TERMINU, r.dzien)
    return r.wynik()


SPRAWOZDANIE = Wybor(
    klucz=KLUCZ_WYBORU,
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=sprawozdanie_zaplaty, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            stan=Stan.NIE_DOTYCZY,
            kod="ordynacja.sprawozdanie_nie_dotyczy",
            komunikat="Sprawozdanie o terminach zapłaty składają tylko najwięksi podatnicy CIT.",
            co_dalej="Nic nie trzeba robić.",
            okno=Okno(OD, None),
            przepisy=(OPOZ_13A_1,),
        ),
    ),
)

KODY_ODMOW: tuple[str, ...] = ("ordynacja.sprawozdanie_brak_danych",)
