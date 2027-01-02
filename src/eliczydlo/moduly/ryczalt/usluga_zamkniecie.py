"""Zamknięcie ewidencji ryczałtu za miesiąc i rok: zasady zamykania i otwierania, suma kontrolna i podgląd.

Zapis do tabeli `zamkniecie` robi rdzeń. Ten moduł sprawdza, czy okres wolno zamknąć albo otworzyć, liczy sumę
kontrolną wierszy okresu i pisze dziennik operacji zamknięcia.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_zamkniecie as rdzen_zamkniecie
from eliczydlo.moduly.rdzen.dane_zamkniecie import Zamkniecie
from eliczydlo.moduly.ryczalt import baza
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu
from eliczydlo.moduly.ryczalt.dane_odczyt import PokazEwidencje
from eliczydlo.moduly.ryczalt.dane_zamkniecie import (
    OtworzMiesiac,
    OtworzRok,
    PodgladZamkniecia,
    WierszSumy,
    WynikZamkniecia,
    ZamknijMiesiac,
    ZamknijRok,
    ZapisZamkniecia,
    okres_tekst,
)
from eliczydlo.moduly.ryczalt.podstawy import odmowa_miesiace_otwarte
from eliczydlo.moduly.ryczalt.usluga_odczyt import ewidencja, liczba_wpisow
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst, z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KSIEGA = "ryczalt"
OPERACJA_ZAMKNIJ_MIESIAC = "ryczalt.zamknij_miesiac"
OPERACJA_ZAMKNIJ_ROK = "ryczalt.zamknij_rok"

# Kody odmów tej usługi. Kod `ryczalt.miesiace_otwarte` bierze się z podstaw modułu.
KODY_ODMOW_ZAMKNIECIA: tuple[str, ...] = (
    "ryczalt.miesiac_bez_ewidencji",
    "ryczalt.miesiac_trwa",
    "ryczalt.poprzedni_otwarty",
    "ryczalt.miesiac_juz_zamkniety",
    "ryczalt.pozniejszy_zamkniety",
    "ryczalt.miesiac_nie_zamkniety",
    "ryczalt.rok_juz_zamkniety",
    "ryczalt.rok_nie_zamkniety",
)

_SKUTKI_ZAMKNIECIA = (
    "Wpisów z tego okresu nie dopiszesz ani nie poprawisz, dopóki okres jest zamknięty.",
    "Nabywcę wpisu z tego okresu wolno uzupełnić także po zamknięciu.",
)
_SKUTKI_OTWARCIA = ("Po otwarciu wpisy z tego okresu znów można dopisywać i poprawiać.",)

type _Wiersz = tuple[int, str, str, str, str, str, int]


def zamknij_miesiac(k: Kontekst, p: ZamknijMiesiac) -> WynikZamkniecia:
    with transakcja(k.conn):
        zamkniecie_id = zamknij_miesiac_w_transakcji(k, p.miesiac)
    return WynikZamkniecia(zamkniecie_id, p.miesiac, f"Zamknięto ewidencję ryczałtu za {okres_tekst(p.miesiac)}.")


def zamknij_miesiac_w_transakcji(k: Kontekst, miesiac: Okres) -> int:
    """Zamyka ewidencję za miesiąc w transakcji wołającego i zwraca numer zamknięcia. Bez potwierdzenia."""
    wymagaj_aktywnej(k.conn, "ryczalt.zamknij_miesiac_w_transakcji")
    _sprawdz_zamkniecie_miesiaca(k, miesiac)
    return _zamknij(k, miesiac, OPERACJA_ZAMKNIJ_MIESIAC, None)


def otworz_miesiac(k: Kontekst, p: OtworzMiesiac) -> WynikZamkniecia:
    with transakcja(k.conn):
        zamkniecie = _sprawdz_otwarcie_miesiaca(k, p.miesiac)
        cofniecie_id = rdzen_zamkniecie.otworz_ksiege_w_transakcji(k, zamkniecie.id, p.powod)
    return WynikZamkniecia(cofniecie_id, p.miesiac, f"Otwarto ewidencję ryczałtu za {okres_tekst(p.miesiac)}.")


def zamknij_rok(k: Kontekst, p: ZamknijRok) -> WynikZamkniecia:
    with transakcja(k.conn):
        zamkniecie_id = zamknij_rok_w_transakcji(k, p.rok, None)
    return WynikZamkniecia(zamkniecie_id, Okres.rok(p.rok), f"Zamknięto ewidencję ryczałtu za rok {p.rok}.")


def zamknij_rok_w_transakcji(k: Kontekst, rok: int, obliczenie_id: int | None) -> int:
    """Zamyka ewidencję za rok w transakcji wołającego i zwraca numer zamknięcia. Miesiące muszą być już zamknięte."""
    wymagaj_aktywnej(k.conn, "ryczalt.zamknij_rok_w_transakcji")
    _sprawdz_zamkniecie_roku(k, rok)
    return _zamknij(k, Okres.rok(rok), OPERACJA_ZAMKNIJ_ROK, obliczenie_id)


def otworz_rok(k: Kontekst, p: OtworzRok) -> WynikZamkniecia:
    with transakcja(k.conn):
        zamkniecie = _sprawdz_otwarcie_roku(k, p.rok)
        cofniecie_id = rdzen_zamkniecie.otworz_ksiege_w_transakcji(k, zamkniecie.id, p.powod)
    return WynikZamkniecia(cofniecie_id, Okres.rok(p.rok), f"Otwarto ewidencję ryczałtu za rok {p.rok}.")


def podglad_zamknij_miesiac(k: Kontekst, p: ZamknijMiesiac) -> PodgladZamkniecia:
    _sprawdz_zamkniecie_miesiaca(k, p.miesiac)
    return _podglad(k, p.miesiac, _skutki_zamkniecia(k, p.miesiac))


def podglad_otworz_miesiac(k: Kontekst, p: OtworzMiesiac) -> PodgladZamkniecia:
    _sprawdz_otwarcie_miesiaca(k, p.miesiac)
    return _podglad(k, p.miesiac, _SKUTKI_OTWARCIA)


def podglad_zamknij_rok(k: Kontekst, p: ZamknijRok) -> PodgladZamkniecia:
    _sprawdz_zamkniecie_roku(k, p.rok)
    okres = Okres.rok(p.rok)
    return _podglad(k, okres, _skutki_zamkniecia(k, okres))


def podglad_otworz_rok(k: Kontekst, p: OtworzRok) -> PodgladZamkniecia:
    _sprawdz_otwarcie_roku(k, p.rok)
    return _podglad(k, Okres.rok(p.rok), _SKUTKI_OTWARCIA)


def rok_zamkniety(k: Kontekst, rok: int) -> bool:
    """Prawda, gdy czynne zamknięcie obejmuje cały rok. Zamknięcia samych miesięcy się nie liczą."""
    okres = Okres.rok(rok)
    return any(_pokrywa(zamkniecie, okres) for zamkniecie in _zamkniecia(k, okres))


def miesiace_otwarte(k: Kontekst, rok: int) -> tuple[Okres, ...]:
    """Miesiące roku z ewidencją, które nie są zamknięte ani miesięcznie, ani rocznie."""
    return tuple(
        miesiac for miesiac in Okres.rok(rok).miesiace() if _ewidencja_w(k, miesiac) and not _zamkniety(k, miesiac)
    )


def _zamknij(k: Kontekst, okres: Okres, operacja: str, obliczenie_id: int | None) -> int:
    suma = _suma_kontrolna(k, okres)
    wersja = k.przepisy.stan_prawny.isoformat()
    zamkniecie_id = rdzen_zamkniecie.zamknij_ksiege_w_transakcji(k, KSIEGA, okres, suma, wersja, obliczenie_id)
    dziennik.zapisz(k, operacja, "zamkniecie", zamkniecie_id, None, ZapisZamkniecia(okres, suma, wersja))
    return zamkniecie_id


def _sprawdz_zamkniecie_miesiaca(k: Kontekst, miesiac: Okres) -> None:
    if not _ewidencja_w(k, miesiac):
        raise Odmowa(
            "ryczalt.miesiac_bez_ewidencji",
            "W tym okresie firma nie prowadziła ewidencji ryczałtu.",
            "Wybierz inny okres.",
            pole="miesiac",
        )
    # Miesiąc zamyka się dopiero po jego końcu, według dnia programu, a nie dnia wpisu.
    if k.zegar.dzis() <= miesiac.do:
        raise Odmowa(
            "ryczalt.miesiac_trwa",
            "Ten miesiąc jeszcze się nie skończył.",
            f"Zamknij go po {miesiac.do:%d.%m.%Y}.",
            pole="miesiac",
        )
    if _zamkniety(k, miesiac):
        raise Odmowa(
            "ryczalt.miesiac_juz_zamkniety",
            "Ten miesiąc jest już zamknięty.",
            "Nic nie trzeba robić.",
            pole="miesiac",
        )
    otwarty = next(
        (
            wczesniejszy
            for wczesniejszy in Okres.rok(miesiac.od.year).miesiace()
            if wczesniejszy.do < miesiac.od and _ewidencja_w(k, wczesniejszy) and not _zamkniety(k, wczesniejszy)
        ),
        None,
    )
    if otwarty is not None:
        raise Odmowa(
            "ryczalt.poprzedni_otwarty",
            f"Wcześniejszy miesiąc jest otwarty: {okres_tekst(otwarty)}.",
            "Najpierw zamknij ten miesiąc.",
            pole="miesiac",
        )


def _sprawdz_zamkniecie_roku(k: Kontekst, rok: int) -> None:
    otwarte = miesiace_otwarte(k, rok)
    if otwarte:
        raise odmowa_miesiace_otwarte(otwarte)
    if not any(_ewidencja_w(k, miesiac) for miesiac in Okres.rok(rok).miesiace()):
        raise Odmowa(
            "ryczalt.miesiac_bez_ewidencji",
            "W tym okresie firma nie prowadziła ewidencji ryczałtu.",
            "Wybierz inny okres.",
            pole="rok",
        )
    if rok_zamkniety(k, rok):
        raise Odmowa("ryczalt.rok_juz_zamkniety", f"Rok {rok} jest już zamknięty.", "Nic nie trzeba robić.", pole="rok")


def _sprawdz_otwarcie_miesiaca(k: Kontekst, miesiac: Okres) -> Zamkniecie:
    _sprawdz_pozniejsze(k, miesiac, "miesiac")
    zamkniecie = _dokladne(k, miesiac)
    if zamkniecie is None:
        raise Odmowa(
            "ryczalt.miesiac_nie_zamkniety",
            "Ten miesiąc nie jest zamknięty.",
            "Nic nie trzeba robić.",
            pole="miesiac",
        )
    return zamkniecie


def _sprawdz_otwarcie_roku(k: Kontekst, rok: int) -> Zamkniecie:
    okres = Okres.rok(rok)
    _sprawdz_pozniejsze(k, okres, "rok")
    zamkniecie = _dokladne(k, okres)
    if zamkniecie is None:
        raise Odmowa("ryczalt.rok_nie_zamkniety", f"Rok {rok} nie jest zamknięty.", "Nic nie trzeba robić.", pole="rok")
    return zamkniecie


def _sprawdz_pozniejsze(k: Kontekst, okres: Okres, pole: str) -> None:
    # Okresy otwiera się od ostatniego, więc zamknięty późniejszy okres albo rok obejmujący ten okres blokuje otwarcie.
    pozniejsze = tuple(
        zamkniecie
        for zamkniecie in _zamkniecia(k, Okres(okres.do, date.max))
        if zamkniecie.okres != okres and (zamkniecie.okres.od > okres.do or _pokrywa(zamkniecie, okres))
    )
    if pozniejsze:
        ostatni = pozniejsze[-1].okres
        raise Odmowa(
            "ryczalt.pozniejszy_zamkniety",
            f"Późniejszy miesiąc albo rok jest zamknięty: {okres_tekst(ostatni)}.",
            "Najpierw otwórz ten okres.",
            pole=pole,
        )


def _zamkniecia(k: Kontekst, okres: Okres) -> tuple[Zamkniecie, ...]:
    return rdzen_zamkniecie.zamkniecia(k, KSIEGA, okres)


def _dokladne(k: Kontekst, okres: Okres) -> Zamkniecie | None:
    return next((zamkniecie for zamkniecie in _zamkniecia(k, okres) if zamkniecie.okres == okres), None)


def _pokrywa(zamkniecie: Zamkniecie, okres: Okres) -> bool:
    return zamkniecie.okres.od <= okres.od and okres.do <= zamkniecie.okres.do


def _zamkniety(k: Kontekst, okres: Okres) -> bool:
    return any(_pokrywa(zamkniecie, okres) for zamkniecie in _zamkniecia(k, okres))


def _ewidencja_w(k: Kontekst, okres: Okres) -> bool:
    return _forma_ewidencji(k, okres) is not None


def _forma_ewidencji(k: Kontekst, okres: Okres) -> Forma | None:
    return next(
        (czesc.cechy.forma for czesc in k.firma.podziel(okres) if czesc.cechy.ksiega is Ksiega.EWIDENCJA_RYCZALTU),
        None,
    )


def _suma_kontrolna(k: Kontekst, okres: Okres) -> str:
    # Wszystkie wiersze okresu, także storna i poprawki, w kolejności daty uzyskania i numeru wiersza.
    wiersze: list[_Wiersz] = k.conn.execute(
        "SELECT r.id, r.data_uzyskania, r.numer_dowodu, r.rodzaj_wpisu, r.zrodlo, r.punkt, r.kwota_gr "
        f"FROM {sql_czynne(baza.TABELA)} AS r WHERE r.data_uzyskania BETWEEN ? AND ? "
        "ORDER BY r.data_uzyskania, r.id",
        (okres.od.isoformat(), okres.do.isoformat()),
    ).fetchall()
    sumy = tuple(
        WierszSumy(
            id=id_,
            data_uzyskania=date.fromisoformat(data),
            numer_dowodu=numer,
            rodzaj_wpisu=RodzajWpisu(rodzaj),
            zrodlo=ZrodloPrzychodu(zrodlo),
            punkt=Punkt(punkt),
            kwota=z_groszy(kwota_gr),
        )
        for id_, data, numer, rodzaj, zrodlo, punkt, kwota_gr in wiersze
    )
    return hashlib.sha256(do_json(sumy).encode("utf-8")).hexdigest()


def _skutki_zamkniecia(k: Kontekst, okres: Okres) -> tuple[str, ...]:
    skutki = list(_SKUTKI_ZAMKNIECIA)
    forma = _forma_ewidencji(k, okres)
    if forma is Forma.SPOLKA_CYWILNA:
        skutki.append("Zamknięcie dotyczy wspólnej ewidencji spółki.")
    elif forma is Forma.JDG:
        skutki.append("Zamknięcie blokuje też najem prywatny na ryczałcie z tym samym dniem.")
    return tuple(skutki)


def _podglad(k: Kontekst, okres: Okres, skutki: tuple[str, ...]) -> PodgladZamkniecia:
    pokaz = ewidencja(k, PokazEwidencje(okres))
    dzialalnosc = tuple(wiersz for wiersz in pokaz.wiersze if wiersz.zrodlo is ZrodloPrzychodu.DZIALALNOSC)
    kwoty: dict[Decimal, Decimal] = {}
    for wiersz in dzialalnosc:
        for czesc in wiersz.czesci:
            kwoty[czesc.stawka] = kwoty.get(czesc.stawka, Decimal(0)) + czesc.kwota
    # Od najwyższej stawki. Stawka, której suma po storniach wyszła zero, nie pokazuje się.
    wedlug = tuple(
        f"{wartosc_tekst(stawka, Jednostka.ULAMEK)}: {wartosc_tekst(kwota, Jednostka.ZL)}"
        for stawka, kwota in sorted(kwoty.items(), reverse=True)
        if kwota != 0
    )
    return PodgladZamkniecia(
        okres=okres,
        liczba_wpisow=liczba_wpisow(k, okres),
        suma=pokaz.suma,
        suma_najmu=pokaz.suma_najmu,
        wedlug_stawek="; ".join(wedlug),
        bez_stawki=sum((wiersz.kwota for wiersz in dzialalnosc if not wiersz.czesci), Decimal(0)),
        skutki=skutki,
    )
