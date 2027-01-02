"""Usługa interpretacji indywidualnej: stan wniosku, lista spraw urzędowych i zapisy z dziennikiem. Bez SQL poza `baza_interpretacja`."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.cit.usluga import rok_podatkowy
from eliczydlo.moduly.ordynacja import baza_interpretacja as baza
from eliczydlo.moduly.ordynacja.baza_interpretacja import WierszInterpretacji
from eliczydlo.moduly.ordynacja.dane_interpretacja import (
    DaneMilczacej,
    DaneOchrony,
    DaneOplaty,
    DodajInterpretacje,
    InterpretacjaNaLiscie,
    ListaInterpretacji,
    PokazInterpretacje,
    StanInterpretacji,
    UzupelnijInterpretacje,
    WycofajInterpretacje,
    ZamkniecieWniosku,
    ZamknijInterpretacje,
)
from eliczydlo.moduly.ordynacja.reguly_interpretacja import MILCZACA, OCHRONA, OPLATA, sprawdz_stany
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.interpretacja_nieznana",
    "ordynacja.dni_wylaczone_zakres",
    "ordynacja.interpretacja_daty",
    "ordynacja.brak_powodu",
)

_TABELA = "interpretacja_indywidualna"
_MAKS_DNI_WYLACZONYCH = 366


def _dzien(dzien: date) -> str:
    # Dzień bez zera na początku, miesiąc z zerem, tak jak w komunikatach programu.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _data(o: Obliczenie, klucz: str) -> date:
    wartosc = o.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą.")
    return wartosc


def _scal[T](nowa: T | None, zapisana: T | None) -> T | None:
    # Puste pole uzupełnienia nie kasuje daty, która już jest we wniosku.
    return zapisana if nowa is None else nowa


def _flaga(o: Obliczenie, klucz: str) -> bool:
    wartosc = o.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest wartością logiczną.")
    return wartosc


def _koniec_roku(k: Kontekst, doreczono: date) -> date:
    # Spółka z o.o. ma rok podatkowy z zeznania, a JDG i spółka cywilna rok kalendarzowy.
    if k.firma.na_dzien(doreczono).forma is Forma.SPOLKA_ZOO:
        return rok_podatkowy(k, doreczono).do
    return date(doreczono.year, 12, 31)


def _oplata(k: Kontekst, w: WierszInterpretacji) -> tuple[Decimal | None, date | None, Odmowa | None]:
    try:
        o = policz(
            OPLATA,
            DaneOplaty(zlozono=w.zlozono, stany_faktyczne=w.stany_faktyczne),
            cechy=k.firma.na_dzien(w.zlozono),
            na_dzien=w.zlozono,
            przepisy=k.przepisy,
        )
    except Odmowa as odmowa:
        return None, None, odmowa
    termin = o.termin("ordynacja.interpretacja_oplata_termin")
    return o.kwota("oplata_razem").wartosc, None if termin is None else termin.dzien, None


def _milczaca(k: Kontekst, w: WierszInterpretacji) -> tuple[date | None, date | None, Odmowa | None]:
    # Bez dnia otrzymania liczy się od dnia złożenia, bo organ nie podał innego.
    otrzymano = w.otrzymano or w.zlozono
    try:
        o = policz(
            MILCZACA,
            DaneMilczacej(otrzymano=otrzymano, dni_wylaczone=w.dni_wylaczone, wydano=w.wydano),
            cechy=k.firma.na_dzien(otrzymano),
            na_dzien=otrzymano,
            przepisy=k.przepisy,
        )
    except Odmowa as odmowa:
        return None, None, odmowa
    wydac_do = _data(o, "wydac_do")
    milczaca_od = _data(o, "milczaca_od") if _flaga(o, "milczaca") else None
    return wydac_do, milczaca_od, None


def _ochrona(k: Kontekst, w: WierszInterpretacji) -> tuple[date | None, Odmowa | None]:
    # Ochrona liczy się tylko od doręczenia zmienionej interpretacji i rozliczenia, które je wskazuje.
    if w.zmieniono is None or w.rozliczenie is None:
        return None, None
    try:
        o = policz(
            OCHRONA,
            DaneOchrony(
                doreczono_zmiane=w.zmieniono,
                rozliczenie=w.rozliczenie,
                koniec_roku_podatkowego=_koniec_roku(k, w.zmieniono),
            ),
            cechy=k.firma.na_dzien(w.zmieniono),
            na_dzien=w.zmieniono,
            przepisy=k.przepisy,
        )
    except Odmowa as odmowa:
        return None, odmowa
    return _data(o, "chroni_do"), None


def _opis_zamkniecia(zamkniecie: ZamkniecieWniosku) -> str:
    match zamkniecie:
        case ZamkniecieWniosku.BEZ_ROZPATRZENIA:
            return "Wniosek pozostawiono bez rozpatrzenia."
        case ZamkniecieWniosku.ODMOWA_WSZCZECIA:
            return "Odmówiono wszczęcia postępowania."
        case ZamkniecieWniosku.WYCOFANY:
            return "Wniosek wycofany przez wnioskodawcę."
        case ZamkniecieWniosku.PRZYJETA_MILCZACA:
            return "Stanowisko przyjęto z mocy prawa, bo organ nie wydał interpretacji."
        case _:
            assert_never(zamkniecie)


def _opis(
    k: Kontekst,
    w: WierszInterpretacji,
    milczaca_od: date | None,
    odmowa: Odmowa | None,
) -> str:
    # Kolejność: wycofanie, odmowa reguły, zamknięcie, wydanie, milczenie, a dopiero potem czekanie.
    if w.wycofano is not None:
        return f"Wniosek wycofano {_dzien(w.wycofano)}."
    if odmowa is not None:
        return odmowa.komunikat
    if w.zamkniecie is not None:
        return _opis_zamkniecia(w.zamkniecie)
    # Wydanie po upływie terminu nie przerywa milczenia, więc liczy się tylko wydanie przed dniem milczenia.
    if w.wydano is not None and (milczaca_od is None or w.wydano < milczaca_od):
        return "Wydano interpretację."
    if milczaca_od is not None and milczaca_od <= k.zegar.dzis():
        return f"Interpretacja milcząca od {_dzien(milczaca_od)}."
    return "Czekamy na interpretację."


def _stan(k: Kontekst, w: WierszInterpretacji) -> StanInterpretacji:
    oplata, oplata_do, odmowa_oplaty = _oplata(k, w)
    wydac_do, milczaca_od, odmowa_milczacej = _milczaca(k, w)
    chroni_do, odmowa_ochrony = _ochrona(k, w)
    odmowa = odmowa_oplaty or odmowa_milczacej or odmowa_ochrony
    return StanInterpretacji(
        id=w.id,
        znak=w.znak,
        zakres=w.zakres,
        oplata=oplata,
        oplata_do=oplata_do,
        wydac_do=wydac_do,
        milczaca_od=milczaca_od,
        chroni_do=chroni_do,
        opis=_opis(k, w, milczaca_od, odmowa),
    )


def _surowy(k: Kontekst, id_: int) -> WierszInterpretacji:
    w = baza.wiersz(k.conn, id_)
    if w is None:
        raise ValueError(f"Wniosek {id_} zniknął z bazy w trakcie zapisu.")
    return w


def _wczytaj(k: Kontekst, id_: int) -> StanInterpretacji:
    return _stan(k, _surowy(k, id_))


def _czynna(k: Kontekst, id_: int) -> WierszInterpretacji:
    w = baza.wiersz(k.conn, id_)
    if w is None or w.wycofano is not None:
        raise Odmowa("ordynacja.interpretacja_nieznana", "Nie ma takiego wniosku.", "Wybierz wniosek z listy.", pole="id")
    return w


def _sprawdz_dni(dni: int) -> None:
    if not 0 <= dni <= _MAKS_DNI_WYLACZONYCH:
        raise Odmowa(
            "ordynacja.dni_wylaczone_zakres",
            "Podaj liczbę dni od 0 do 366.",
            "Wpisz liczbę dni, a nie datę.",
            pole="dni_wylaczone",
        )


def _sprawdz_pare(pole: str, pozniej: date | None, wczesniej: date | None) -> None:
    if pozniej is not None and wczesniej is not None and pozniej < wczesniej:
        raise Odmowa(
            "ordynacja.interpretacja_daty",
            "Te daty nie pasują do siebie.",
            "Sprawdź daty na piśmie z urzędu.",
            pole=pole,
        )


def _sprawdz_powod(powod: str) -> None:
    if not powod.strip():
        raise Odmowa("ordynacja.brak_powodu", "Podaj powód.", "Napisz krótko, co było pomyłką.", pole="powod")


def stany_interpretacji(k: Kontekst) -> tuple[StanInterpretacji, ...]:
    return tuple(_stan(k, w) for w in baza.czynne(k.conn))


def lista_interpretacji(k: Kontekst, p: PokazInterpretacje) -> ListaInterpretacji:
    return ListaInterpretacji(wiersze=stany_interpretacji(k), uwagi=())


def interpretacje(k: Kontekst) -> tuple[InterpretacjaNaLiscie, ...]:
    dzis = k.zegar.dzis()
    wynik: list[InterpretacjaNaLiscie] = []
    for w in baza.czynne(k.conn):
        wydac_do = _stan(k, w).wydac_do
        # Sprawa jest otwarta, dopóki nic nie wydano, nie zamknięto i termin jeszcze trwa.
        otwarta = (
            w.zamkniecie is None
            and w.wydano is None
            and w.doreczono is None
            and (wydac_do is None or wydac_do >= dzis)
        )
        wynik.append(
            InterpretacjaNaLiscie(
                id=w.id, znak=w.znak, zakres=w.zakres, wydac_do=wydac_do, wydano=w.wydano, otwarta=otwarta,
            )
        )
    return tuple(wynik)


def dodaj_interpretacje(k: Kontekst, p: DodajInterpretacje) -> StanInterpretacji:
    _sprawdz_dni(p.dni_wylaczone)
    sprawdz_stany(p.stany_faktyczne)
    with transakcja(k.conn):
        id_ = baza.wstaw(k.conn, k.zegar.teraz(), p)
        stan = _wczytaj(k, id_)
        dziennik.zapisz(k, "ordynacja.interpretacja_dodaj", _TABELA, id_, None, stan)
    return stan


def uzupelnij_interpretacje(k: Kontekst, p: UzupelnijInterpretacje) -> StanInterpretacji:
    w = _czynna(k, p.id)
    _sprawdz_dni(p.dni_wylaczone)
    # Kontrole idą po datach scalonych z wnioskiem, bo pusty wpis nie kasuje zapisanej daty.
    s = replace(
        p,
        otrzymano=_scal(p.otrzymano, w.otrzymano),
        wydano=_scal(p.wydano, w.wydano),
        doreczono=_scal(p.doreczono, w.doreczono),
        zmieniono=_scal(p.zmieniono, w.zmieniono),
        rozliczenie=_scal(p.rozliczenie, w.rozliczenie),
    )
    _sprawdz_pare("doreczono", s.doreczono, w.zlozono)
    _sprawdz_pare("wydano", s.wydano, w.zlozono)
    _sprawdz_pare("doreczono", s.doreczono, s.wydano)
    _sprawdz_pare("zmieniono", s.zmieniono, s.doreczono)
    # Termin wydania liczy się od dnia wydania, więc samo doręczenie dałoby fałszywe milczenie organu.
    if s.doreczono is not None and s.wydano is None:
        raise Odmowa(
            "ordynacja.interpretacja_daty",
            "Doręczenie wymaga dnia wydania.",
            "Wpisz dzień wydania z pisma z urzędu.",
            pole="wydano",
        )
    # Dzień zmiany i rozliczenie idą razem: bez jednego nie da się ustalić okresu ochrony.
    if (s.zmieniono is None) != (s.rozliczenie is None):
        raise Odmowa(
            "ordynacja.interpretacja_daty",
            "Te daty nie pasują do siebie.",
            "Sprawdź daty na piśmie z urzędu.",
            pole="rozliczenie",
        )
    # Zamknięty wniosek nie ma doręczenia, więc doręczenie po zamknięciu jest sprzecznością dat.
    if s.doreczono is not None and w.zamkniecie is not None:
        raise Odmowa(
            "ordynacja.interpretacja_daty",
            "Te daty nie pasują do siebie.",
            "Sprawdź daty na piśmie z urzędu.",
            pole="doreczono",
        )
    # Dziennik zapisuje surowe wiersze przed i po, bo StanInterpretacji nie ma wszystkich dat.
    with transakcja(k.conn):
        przed = _surowy(k, w.id)
        baza.uzupelnij(k.conn, s)
        po = _surowy(k, w.id)
        dziennik.zapisz(k, "ordynacja.interpretacja_uzupelnij", _TABELA, w.id, przed, po)
        stan = _stan(k, po)
    return stan


def zamknij_interpretacje(k: Kontekst, p: ZamknijInterpretacje) -> StanInterpretacji:
    w = _czynna(k, p.id)
    if w.doreczono is not None:
        raise Odmowa(
            "ordynacja.interpretacja_daty",
            "Te daty nie pasują do siebie.",
            "Sprawdź daty na piśmie z urzędu.",
            pole="zamkniecie",
        )
    # Zmiana interpretacji zostaje w sprawie tylko przy przyjęciu milczącym, bo inne zamknięcia jej nie przewidują.
    if w.zmieniono is not None and p.zamkniecie is not ZamkniecieWniosku.PRZYJETA_MILCZACA:
        raise Odmowa(
            "ordynacja.interpretacja_daty",
            "Te daty nie pasują do siebie.",
            "Sprawdź daty na piśmie z urzędu.",
            pole="zamkniecie",
        )
    przed = _wczytaj(k, w.id)
    with transakcja(k.conn):
        baza.zamknij(k.conn, p)
        po = _wczytaj(k, w.id)
        dziennik.zapisz(k, "ordynacja.interpretacja_zamknij", _TABELA, w.id, przed, po)
    return po


def wycofaj_interpretacje(k: Kontekst, p: WycofajInterpretacje) -> StanInterpretacji:
    _sprawdz_powod(p.powod)
    w = _czynna(k, p.id)
    przed = _wczytaj(k, w.id)
    with transakcja(k.conn):
        baza.wycofaj(k.conn, w.id, k.zegar.dzis(), p.powod)
        po = _wczytaj(k, w.id)
        dziennik.zapisz(k, "ordynacja.interpretacja_wycofaj", _TABELA, w.id, przed, po)
    return po
