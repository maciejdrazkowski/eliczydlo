"""Usługa kontroli i postępowań podatkowych: odczyt, dodanie i zmiany wpisu z podglądem i dziennikiem."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja import baza
from eliczydlo.moduly.ordynacja.dane_postepowania import (
    DodajPostepowanie,
    ListaPostepowan,
    PodatekPostepowania,
    PodgladDodania,
    PokazPostepowania,
    Postepowanie,
    RodzajPostepowania,
    WycofajPostepowanie,
    WynikPostepowania,
    WznowPostepowanie,
    ZakonczPostepowanie,
    ZapiszDoreczenie,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.postepowanie_nieznane",
    "ordynacja.postepowanie_okres",
    "ordynacja.postepowanie_przyszle",
    "ordynacja.postepowanie_przed_wszczeciem",
    "ordynacja.postepowanie_zakonczone",
    "ordynacja.postepowanie_trwa",
    "ordynacja.postepowanie_bez_decyzji",
    "ordynacja.kontrola_bez_decyzji",
    "ordynacja.postepowanie_nie_unikanie",
)

_TABELA = "postepowanie_podatkowe"
_SKUTEK_DODANIA = "Korekty za ten okres mogą być zablokowane do zakończenia sprawy."


def nazwa_rodzaju(rodzaj: RodzajPostepowania) -> str:
    match rodzaj:
        case RodzajPostepowania.KONTROLA:
            return "Kontrola podatkowa"
        case RodzajPostepowania.POSTEPOWANIE:
            return "Postępowanie podatkowe"
        case RodzajPostepowania.UNIKANIE:
            return "Postępowanie o unikanie opodatkowania"
        case _:
            assert_never(rodzaj)


def postepowania(k: Kontekst, podatek: PodatekPostepowania, okres: Okres) -> tuple[Postepowanie, ...]:
    return baza.dla_podatku_okresu(k.conn, podatek, okres)


def lista_postepowan(k: Kontekst, p: PokazPostepowania) -> ListaPostepowan:
    return ListaPostepowan(wiersze=baza.wszystkie(k.conn), uwagi=())


def podglad_dodaj(k: Kontekst, p: DodajPostepowanie) -> PodgladDodania:
    okres = _sprawdz_dodanie(k, p)
    return PodgladDodania(rodzaj=p.rodzaj, podatek=p.podatek, okres=okres, skutki=(_SKUTEK_DODANIA,))


def dodaj(k: Kontekst, p: DodajPostepowanie) -> WynikPostepowania:
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        podglad = podglad_dodaj(k, p)
        wpis_id = baza.dodaj(k.conn, p, podglad.okres, teraz)
        wpis = _wpis(k, wpis_id)
        dziennik.zapisz(k, "ordynacja.postepowanie_dodaj", _TABELA, wpis_id, None, wpis)
    return WynikPostepowania(wpis_id, wpis, f"Dodano wpis: {nazwa_rodzaju(p.rodzaj)}, {p.podatek.value}.")


def zakoncz(k: Kontekst, p: ZakonczPostepowanie) -> WynikPostepowania:
    with transakcja(k.conn):
        przed = _sprawdz_zakonczenie(k, p)
        baza.zakoncz(k.conn, p.postepowanie_id, p.zakonczono, p.decyzja)
        po = _wpis(k, p.postepowanie_id)
        dziennik.zapisz(k, "ordynacja.postepowanie_zakoncz", _TABELA, p.postepowanie_id, przed, po)
    return WynikPostepowania(p.postepowanie_id, po, "Zakończono wpis.")


def wznow(k: Kontekst, p: WznowPostepowanie) -> WynikPostepowania:
    with transakcja(k.conn):
        przed = _sprawdz_wznowienie(k, p)
        baza.wznow(k.conn, p.postepowanie_id)
        po = _wpis(k, p.postepowanie_id)
        dziennik.zapisz(k, "ordynacja.postepowanie_wznow", _TABELA, p.postepowanie_id, przed, po, powod=p.powod)
    return WynikPostepowania(p.postepowanie_id, po, "Wznowiono wpis.")


def zapisz_doreczenie(k: Kontekst, p: ZapiszDoreczenie) -> WynikPostepowania:
    with transakcja(k.conn):
        przed = _sprawdz_doreczenia(k, p)
        baza.zapisz_doreczenie(k.conn, p.postepowanie_id, p.doreczono)
        po = _wpis(k, p.postepowanie_id)
        dziennik.zapisz(k, "ordynacja.postepowanie_doreczenie", _TABELA, p.postepowanie_id, przed, po)
    return WynikPostepowania(p.postepowanie_id, po, "Zapisano datę doręczenia zawiadomienia.")


def wycofaj(k: Kontekst, p: WycofajPostepowanie) -> WynikPostepowania:
    # Wpis wycofany nie wraca z odczytu, więc wynik niesie stan sprzed wycofania.
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        przed = _wpis(k, p.postepowanie_id)
        baza.wycofaj(k.conn, p.postepowanie_id, teraz)
        dziennik.zapisz(k, "ordynacja.postepowanie_wycofaj", _TABELA, p.postepowanie_id, przed, None, powod=p.powod)
    return WynikPostepowania(p.postepowanie_id, przed, "Wycofano wpis.")


def _wpis(k: Kontekst, postepowanie_id: int) -> Postepowanie:
    wpis = baza.wczytaj(k.conn, postepowanie_id)
    if wpis is None:
        raise Odmowa(
            "ordynacja.postepowanie_nieznane",
            "Nie ma takiego wpisu.",
            "Odśwież listę i wybierz wpis jeszcze raz.",
            pole="postepowanie_id",
        )
    return wpis


def _nie_przyszle(k: Kontekst, dzien: date, pole: str) -> None:
    if dzien > k.zegar.dzis():
        raise Odmowa(
            "ordynacja.postepowanie_przyszle",
            "Ta data jeszcze nie nadeszła.",
            "Wpisz dzień, w którym to się stało.",
            pole=pole,
        )


def _nie_przed_wszczeciem(dzien: date, wszczeto: date, pole: str) -> None:
    if dzien < wszczeto:
        raise Odmowa(
            "ordynacja.postepowanie_przed_wszczeciem",
            "Ta data jest wcześniejsza niż wszczęcie.",
            "Popraw datę.",
            pole=pole,
        )


def _sprawdz_dodanie(k: Kontekst, p: DodajPostepowanie) -> Okres:
    # Sprawdzenie przed zbudowaniem okresu, bo okres z końcem przed początkiem nie da się utworzyć.
    if p.do_miesiaca.do < p.od_miesiaca.od:
        raise Odmowa(
            "ordynacja.postepowanie_okres",
            "Koniec okresu jest przed początkiem.",
            "Popraw miesiące.",
            pole="do_miesiaca",
        )
    _nie_przyszle(k, p.wszczeto, "wszczeto")
    return Okres(p.od_miesiaca.od, p.do_miesiaca.do)


def _sprawdz_zakonczenie(k: Kontekst, p: ZakonczPostepowanie) -> Postepowanie:
    wpis = _wpis(k, p.postepowanie_id)
    if wpis.zakonczono is not None:
        raise Odmowa(
            "ordynacja.postepowanie_zakonczone",
            "Ten wpis jest już zakończony.",
            "Najpierw go wznów.",
            pole="postepowanie_id",
        )
    _nie_przyszle(k, p.zakonczono, "zakonczono")
    _nie_przed_wszczeciem(p.zakonczono, wpis.wszczeto, "zakonczono")
    if wpis.rodzaj is RodzajPostepowania.KONTROLA:
        # Kontrola nie wydaje decyzji o kwocie podatku, więc pole zostaje puste.
        if p.decyzja is not None:
            raise Odmowa(
                "ordynacja.kontrola_bez_decyzji",
                "Kontrola nie kończy się decyzją o kwocie podatku.",
                "Zostaw to pole puste.",
                pole="decyzja",
            )
    elif p.decyzja is None:
        raise Odmowa(
            "ordynacja.postepowanie_bez_decyzji",
            "Podaj, czy postępowanie skończyło się decyzją o kwocie podatku.",
            "Sprawdź pismo z urzędu.",
            pole="decyzja",
        )
    return wpis


def _sprawdz_wznowienie(k: Kontekst, p: WznowPostepowanie) -> Postepowanie:
    wpis = _wpis(k, p.postepowanie_id)
    if wpis.zakonczono is None:
        raise Odmowa(
            "ordynacja.postepowanie_trwa",
            "Ten wpis nie jest zakończony.",
            "Nic nie trzeba wznawiać.",
            pole="postepowanie_id",
        )
    return wpis


def _sprawdz_doreczenia(k: Kontekst, p: ZapiszDoreczenie) -> Postepowanie:
    wpis = _wpis(k, p.postepowanie_id)
    if wpis.rodzaj is not RodzajPostepowania.UNIKANIE:
        raise Odmowa(
            "ordynacja.postepowanie_nie_unikanie",
            "To zawiadomienie dotyczy tylko postępowania o unikanie opodatkowania.",
            "Sprawdź rodzaj wpisu.",
            pole="doreczono",
        )
    _nie_przyszle(k, p.doreczono, "doreczono")
    _nie_przed_wszczeciem(p.doreczono, wpis.wszczeto, "doreczono")
    return wpis
