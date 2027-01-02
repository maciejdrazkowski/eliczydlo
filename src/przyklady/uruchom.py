"""Uruchamianie przykładu reguły: budowa danych, liczenie i porównanie z zapisem przykładu."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable, Mapping
from dataclasses import is_dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from types import UnionType
from typing import Union, assert_never, cast, get_args, get_origin, get_type_hints

from eliczydlo.przepisy.kalendarz import czy_roboczy, dni_wolne
from eliczydlo.przepisy.terminy import DataRoku, DzienMiesiaca, JednostkaOdstepu, Odstep, Przesuniecie, TegoDnia, Wzor
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import Przebieg, przebieg
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Przepisy, Stosowanie, Tabela, Termin, Wartosc, WierszTabeli
from eliczydlo.silnik.slad import Kwota, Ustalenie
from eliczydlo.silnik.wybor import Brak, Wiersz, Wybor
from przyklady.format import KWOTA_NAPISU, FaktPrzykladu, Przyklad, rozwin_pole_odmowy

USTAWA_O_DNIACH_WOLNYCH = "DU/1951/28"


class PrzepisySledzone:
    """Odczyt przepisów, który zapisuje, jakie klucze i dni czytała reguła."""

    def __init__(self, bazowe: Przepisy) -> None:
        self._bazowe = bazowe
        self.stan_prawny: date = bazowe.stan_prawny
        self.odczyty: list[tuple[str, date]] = []
        # Podstawy wszystkich odczytanych wartości, terminów, tabel i stosowań, jako pary (eli, jednostka).
        self.podstawy: set[tuple[str, str]] = set()

    def _zapamietaj(self, podstawy: tuple[Podstawa, ...]) -> None:
        self.podstawy.update((p.eli, p.jednostka) for p in podstawy)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        self.odczyty.append((klucz, dzien))
        wartosc = self._bazowe.wartosc(klucz, dzien)
        self._zapamietaj(wartosc.podstawy)
        return wartosc

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        self.odczyty.append((klucz, okres.od))
        wartosci = self._bazowe.wartosci(klucz, okres)
        for wartosc in wartosci:
            self._zapamietaj(wartosc.podstawy)
        return wartosci

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        self.odczyty.append((klucz, dzien))
        tabela = self._bazowe.tabela(klucz, dzien)
        self._zapamietaj(tabela.podstawy)
        return tabela

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        self.odczyty.append((klucz, zdarzenie))
        termin = self._bazowe.termin(klucz, zdarzenie, wersja_na)
        self._zapamietaj(termin.podstawy)
        return termin

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        self.odczyty.append((klucz, dzien))
        stosowanie = self._bazowe.obowiazuje(klucz, dzien)
        self._zapamietaj(stosowanie.podstawy)
        return stosowanie

    def wzor_terminu(self, klucz: str, dzien: date) -> tuple[Wzor, Przesuniecie, Wzor | None]:
        # Wzór nie jest odczytem wartości, więc nie wchodzi do odczytów.
        return self._bazowe.wzor_terminu(klucz, dzien)

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        # Brzmienie nie jest kluczem faktu, więc nie wchodzi do odczytów.
        return self._bazowe.brzmienie(podstawa, dzien)


def cechy_przykladu(p: Przyklad) -> Cechy:
    return Cechy(
        forma=Forma[p.cechy["forma"]],
        ksiega=Ksiega[p.cechy["ksiega"]],
        opodatkowanie=Opodatkowanie[p.cechy["opodatkowanie"]],
        vat=StatusVat[p.cechy["vat"]],
    )


def typ_danych[D](wybor: Wybor[D]) -> type[D]:
    """Typ danych wyboru z drugiego parametru reguł. Wszystkie reguły jednego wyboru mają ten sam typ."""
    typy: list[object] = []
    for wiersz in wybor.wiersze:
        if isinstance(wiersz, Brak):
            continue
        typy.append(_typ_drugiego_parametru(wiersz))
    if not typy:
        raise ValueError(f"Wybór {wybor.klucz} nie ma żadnej reguły.")
    if any(typ != typy[0] for typ in typy):
        raise ValueError(f"Reguły wyboru {wybor.klucz} mają różne typy danych.")
    return cast(type[D], typy[0])


def wybor_katalogu[D](katalog: str, wybory: Iterable[Wybor[D]]) -> Wybor[D]:
    """Wybór, który ma nazwę katalogu przykładów albo regułę o tej nazwie.

    Katalog z nazwą reguły trzyma jej przykłady, a z nazwą wyboru przykłady wspólne dla jego wierszy, np. gdy
    reguły dzielą się tylko formą firmy. Katalog bez reguły albo z regułą w kilku wyborach to błąd z jego nazwą.
    """
    pasujace = [wybor for wybor in wybory if _pasuje_do_katalogu(wybor, katalog)]
    if not pasujace:
        raise ValueError(f"Katalog {katalog} nie ma reguły w żadnym wyborze.")
    if len(pasujace) > 1:
        klucze = ", ".join(wybor.klucz for wybor in pasujace)
        raise ValueError(f"Katalog {katalog} pasuje do kilku wyborów: {klucze}.")
    return pasujace[0]


def _pasuje_do_katalogu[D](wybor: Wybor[D], katalog: str) -> bool:
    # Wiersz Brak nie ma funkcji, więc jego przykłady też leżą w katalogu z nazwą wyboru, np. umowa_spolki.
    if any(isinstance(wiersz, Wiersz) and wiersz.regula.__name__ == katalog for wiersz in wybor.wiersze):
        return True
    return wybor.klucz.partition(".")[2] == katalog


def _typ_drugiego_parametru[D](wiersz: Wiersz[D]) -> object:
    parametry = list(inspect.signature(wiersz.regula).parameters)
    if len(parametry) != 2:
        raise ValueError("Reguła ma przyjmować rachunek i dane.")
    return get_type_hints(wiersz.regula)[parametry[1]]


def zbuduj_dane[D](typ: type[D], dane: Mapping[str, object], brak: tuple[str, ...] = ()) -> D:
    """Składa dane reguły z przykładu.

    Pole z `brak` dostaje None. Pole bez wpisu dostaje None, gdy typ na to pozwala, bo nie dotyczy reguły.
    Pole z `opis.toml` bez wpisu nie dochodzi tutaj, bo format odrzuca taki przykład wcześniej.
    """
    pola = get_type_hints(typ)
    for nazwa in (*dane, *brak):
        if nazwa not in pola:
            raise ValueError(f"Pole {nazwa} nie należy do danych reguły.")
    argumenty: dict[str, object] = {}
    for nazwa, typ_pola in pola.items():
        if nazwa in brak:
            if not _dopuszcza_brak(typ_pola):
                raise ValueError(f"Pole {nazwa} jest w brak, a nie dopuszcza braku.")
            argumenty[nazwa] = None
        elif nazwa in dane:
            argumenty[nazwa] = _wartosc_pola(nazwa, dane[nazwa], typ_pola)
        elif _dopuszcza_brak(typ_pola):
            argumenty[nazwa] = None
        else:
            raise ValueError(f"Pole {nazwa} nie ma wpisu ani w danych, ani w brak.")
    konstruktor: Callable[..., D] = typ
    return konstruktor(**argumenty)


def _dopuszcza_brak(typ: object) -> bool:
    return typ is type(None) or (get_origin(typ) in (UnionType, Union) and type(None) in get_args(typ))


def _wartosc_pola(pole: str, wartosc: object, typ: object) -> object:
    """Zamienia wartość z przykładu na typ z adnotacji pola albo zgłasza błąd z nazwą pola.

    Napis staje się członkiem Enum po nazwie, a lista tabel krotką dataclass, bo tak zapisuje się to w pliku.
    Liczba całkowita przychodzi jako `Decimal`, więc bez części ułamkowej zamienia się ją na `int`.
    """
    if get_origin(typ) in (UnionType, Union):
        for czesc in get_args(typ):
            if czesc is type(None):
                continue
            try:
                return _wartosc_pola(pole, wartosc, czesc)
            except ValueError:
                continue
        raise ValueError(f"Pole {pole} ma wartość {wartosc!r}, nie pasuje do {typ}.")
    if get_origin(typ) is tuple:
        if not isinstance(wartosc, tuple):
            raise ValueError(f"Pole {pole} ma być listą, a jest {wartosc!r}.")
        element = get_args(typ)[0]
        return tuple(_wartosc_pola(f"{pole}.{numer}", w, element) for numer, w in enumerate(wartosc))
    if isinstance(typ, type) and issubclass(typ, Enum):
        if isinstance(wartosc, str) and wartosc in typ.__members__:
            return typ[wartosc]
        przyklad = next(iter(typ.__members__))
        raise ValueError(
            f"Pole {pole} ma wartość {wartosc!r}, a {typ.__name__} nie ma takiego członka. "
            f"Wpisz nazwę członka, np. {przyklad}, a nie jego wartość."
        )
    if isinstance(typ, type) and is_dataclass(typ):
        if not isinstance(wartosc, Mapping):
            raise ValueError(f"Pole {pole} ma być tabelą, a jest {wartosc!r}.")
        return zbuduj_dane(typ, wartosc)
    if typ in (Decimal, int) and isinstance(wartosc, str) and KWOTA_NAPISU.fullmatch(wartosc):
        # Napis z liczbą zostaje napisem w `[dane]`, a pole liczbowe zamienia go tu, bo tu zna typ pola.
        wartosc = Decimal(wartosc)
    if typ is Decimal and isinstance(wartosc, Decimal):
        return wartosc
    if typ is int and isinstance(wartosc, Decimal) and wartosc == wartosc.to_integral_value():
        return int(wartosc)
    if typ is bool and isinstance(wartosc, bool):
        return wartosc
    if typ is str and isinstance(wartosc, str):
        return wartosc
    if typ is date and isinstance(wartosc, date) and not isinstance(wartosc, datetime):
        # datetime dziedziczy po date, a data w przykładzie to zawsze zwykła data
        return wartosc
    if typ not in (Decimal, int, bool, str, date):
        raise ValueError(f"Pole {pole} ma nieobsługiwany typ {typ}.")
    raise ValueError(f"Pole {pole} ma wartość {wartosc!r}, nie pasuje do {typ}.")


def sprawdz[D](p: Przyklad, wybor: Wybor[D], przepisy: Przepisy) -> tuple[str, ...]:
    """Liczy przykład i zwraca różnice z jego zapisem, w tym fakty wobec przepisów. Pusta krotka znaczy zgodny."""
    return (*sprawdz_wynik(p, wybor, przepisy), *_porownaj_fakty(p, przepisy), *_porownaj_okresy(p, przepisy))


def sprawdz_wynik[D](p: Przyklad, wybor: Wybor[D], przepisy: Przepisy) -> tuple[str, ...]:
    """Różnice wyniku reguły z zapisem przykładu, bez faktów. Wrażliwość czyta tylko tę część.

    Fakty porównuje się z przepisami, więc zmieniony klucz zawsze wywracałby przykład, który go czyta, także
    gdy wynik od niego nie zależy. Wrażliwość pyta więc o wynik, a zgodność faktów zostaje w `sprawdz`.
    """
    try:
        typ = typ_danych(wybor)
        dane = zbuduj_dane(typ, p.dane, p.brak)
        sledzone = PrzepisySledzone(przepisy)
        wynik = przebieg(wybor, dane, cechy=cechy_przykladu(p), na_dzien=p.na_dzien, przepisy=sledzone)
    except (KeyError, ValueError) as blad:
        return (f"{p.id}: {blad}",)
    bledy: list[str] = []
    bledy += _bledy_pola_odmowy_typu(p, typ)
    bledy += _porownaj_wynik(p, wynik)
    if p.oczekiwane.odmowa is None:
        bledy += _porownaj_odczyty(p, sledzone)
    bledy += _porownaj_dni_wolne(p)
    bledy += _porownaj_kroki(p, wynik, sledzone)
    return tuple(bledy)


def _porownaj_wynik(p: Przyklad, wynik: Przebieg) -> list[str]:
    """Kwoty, ustalenia, kod i pole odmowy z zapisu wobec śladu."""
    oczekiwane = p.oczekiwane
    if oczekiwane.odmowa is not None:
        if wynik.odmowa is None:
            return [f"{p.id}: oczekiwano odmowy {oczekiwane.odmowa.kod}, reguła daje wynik"]
        bledy: list[str] = []
        if wynik.odmowa.kod != oczekiwane.odmowa.kod:
            bledy.append(f"{p.id}: kod odmowy {wynik.odmowa.kod}, oczekiwano {oczekiwane.odmowa.kod}")
        if wynik.odmowa.pole != oczekiwane.odmowa.pole:
            bledy.append(f"{p.id}: pole odmowy {wynik.odmowa.pole}, oczekiwano {oczekiwane.odmowa.pole}")
        return bledy
    if wynik.odmowa is not None:
        return [f"{p.id}: reguła odmawia {wynik.odmowa.kod}, oczekiwano wyniku"]
    kwoty: dict[str, Decimal] = {k.klucz: k.wartosc for k in wynik.kwoty}
    ustalenia: dict[str, object] = {u.klucz: u.wartosc for u in wynik.ustalenia}
    bledy = []
    for klucz, oczekiwana in oczekiwane.kwoty:
        if klucz not in kwoty:
            bledy.append(f"{p.id}: brak kwoty {klucz} w śladzie")
        elif kwoty[klucz] != oczekiwana:
            bledy.append(f"{p.id}: kwota {klucz} ma {kwoty[klucz]}, oczekiwano {oczekiwana}")
    for klucz, oczekiwane_ustalenie in oczekiwane.ustalenia:
        if klucz not in ustalenia:
            bledy.append(f"{p.id}: brak ustalenia {klucz} w śladzie")
        elif ustalenia[klucz] != oczekiwane_ustalenie:
            bledy.append(f"{p.id}: ustalenie {klucz} ma {ustalenia[klucz]}, oczekiwano {oczekiwane_ustalenie}")
    return bledy


def _porownaj_odczyty(p: Przyklad, sledzone: PrzepisySledzone) -> list[str]:
    """Klucze odczytane przez regułę muszą być tym samym zbiorem co fakty przykładu."""
    odczytane = {_klucz_faktu(klucz) for klucz, _ in sledzone.odczyty}
    fakty = {_klucz_faktu(fakt.klucz) for fakt in p.fakty} | {_klucz_faktu(okres.klucz) for okres in p.okresy}
    if odczytane == fakty:
        return []
    return [f"{p.id}: reguła czyta {sorted(odczytane)}, a fakty i okresy przykładu to {sorted(fakty)}"]


def _porownaj_fakty(p: Przyklad, przepisy: Przepisy) -> list[str]:
    """Wartość każdego faktu bez części terminu musi być równa wartości z przepisów."""
    bledy: list[str] = []
    for fakt in p.fakty:
        dzien = p.na_dzien if fakt.dzien is None else fakt.dzien
        if fakt.czesc is not None or _jest_terminem(przepisy, fakt.klucz, dzien):
            bledy.extend(_porownaj_czesc_terminu(p, fakt, dzien, przepisy))
            continue
        if not fakt.obecny and not _jest_tabela_bez_kolumn(przepisy, fakt.klucz, dzien):
            bledy.append(f"{p.id}: fakt {fakt.klucz}: obecny = false dotyczy tylko tabeli bez kolumn")
            continue
        if _jest_tabela_bez_kolumn(przepisy, fakt.klucz, dzien):
            bledy.extend(_porownaj_wiersz(p, fakt, dzien, przepisy))
            continue
        if _jest_okresem(przepisy, fakt.klucz, dzien):
            bledy.append(f"{p.id}: fakt {fakt.klucz} to okres, zapisz go w [[okres]], a nie w [[fakt]]")
            continue
        try:
            prawda = _wartosc_przepisu(przepisy, fakt.klucz, dzien)
        except (KeyError, ValueError, Odmowa) as blad:
            bledy.append(f"{p.id}: fakt {fakt.klucz}: {blad}")
            continue
        if prawda != fakt.wartosc:
            bledy.append(f"{p.id}: fakt {fakt.klucz} ma {fakt.wartosc}, przepisy dają {prawda}")
    return bledy


_CZESCI_TERMINU = frozenset({"dzien", "miesiac", "miesiecy_po", "lat_po", "liczba"})


def _porownaj_okresy(p: Przyklad, przepisy: Przepisy) -> list[str]:
    """Obowiązywanie okresu z `[[okres]]` wobec przepisów na dzień przykładu."""
    bledy: list[str] = []
    for okres in p.okresy:
        dzien = p.na_dzien if okres.dzien is None else okres.dzien
        if _jest_faktem(przepisy, okres.klucz, dzien):
            bledy.append(f"{p.id}: okres {okres.klucz} to fakt, zapisz go w [[fakt]], a nie w [[okres]]")
            continue
        try:
            prawda = przepisy.obowiazuje(okres.klucz, dzien).obowiazuje
        except (KeyError, ValueError, Odmowa) as blad:
            bledy.append(f"{p.id}: okres {okres.klucz}: {blad}")
            continue
        if prawda != okres.wartosc:
            bledy.append(f"{p.id}: okres {okres.klucz} ma {okres.wartosc}, przepisy dają {prawda}")
    return bledy


def _jest_faktem(przepisy: Przepisy, klucz: str, dzien: date) -> bool:
    # Fakt ma wartość, a okres, tabela i termin jej nie mają, więc odmowa o wartości z wersją też jest faktem.
    try:
        przepisy.wartosc(klucz, dzien)
    except KeyError:
        return False
    except (ValueError, Odmowa):
        return True
    return True


def _jest_okresem(przepisy: Przepisy, klucz: str, dzien: date) -> bool:
    # Okres ma obowiązywanie. Odmowa o braku wersji też go zdradza, bo klucz jest znany, tylko nie obowiązuje wcześniej.
    if _jest_faktem(przepisy, klucz, dzien):
        return False
    try:
        przepisy.obowiazuje(klucz, dzien)
    except Odmowa:
        return True
    except (KeyError, ValueError):
        return False
    return True


def _jest_tabela_bez_kolumn(przepisy: Przepisy, klucz: str, dzien: date) -> bool:
    # Klucz z ukośnikiem to komórka tabeli, a sama tabela bez kolumn ma fakt z kodem wiersza.
    if "/" in klucz:
        return False
    try:
        przepisy.tabela(klucz, dzien)
    except KeyError:
        return False
    except (ValueError, Odmowa):
        return True
    return True


def _porownaj_wiersz(p: Przyklad, fakt: FaktPrzykladu, dzien: date, przepisy: Przepisy) -> list[str]:
    """Tabela bez kolumn: wartością faktu jest kod wiersza.

    Domyślnie wiersz musi być w tabeli na dzień przykładu. Z `obecny = false` fakt potwierdza brak: wiersz w tabeli to błąd,
    a jego brak przechodzi. Przykład nie może więc przejść tylko dlatego, że nie zapisano wiersza.
    """
    if not isinstance(fakt.wartosc, str | Decimal):
        return [f"{p.id}: fakt {fakt.klucz}: wartością tabeli bez kolumn jest kod wiersza, a jest {fakt.wartosc}"]
    try:
        tabela = przepisy.tabela(fakt.klucz, dzien)
    except (KeyError, ValueError, Odmowa) as blad:
        return [f"{p.id}: fakt {fakt.klucz}: {blad}"]
    kod = fakt.wartosc if isinstance(fakt.wartosc, str) else str(fakt.wartosc)
    jest = any(wiersz.kod == kod for wiersz in tabela.wiersze)
    if jest == fakt.obecny:
        return []
    if fakt.obecny:
        return [f"{p.id}: fakt {fakt.klucz}: wiersza {kod} nie ma w tabeli na {dzien.isoformat()}"]
    return [f"{p.id}: fakt {fakt.klucz}: wiersz {kod} jest w tabeli na {dzien.isoformat()}, a fakt mówi, że go nie ma"]


def _bledy_pola_odmowy_typu(p: Przyklad, typ: type) -> list[str]:
    """Pole odmowy wskazuje istniejące pole dataclassy, a brak odpowiedzi w tabeli tylko w polu, które dopuszcza brak.

    Kalkulator zna dane, nie typy, więc ścieżkę sprawdza ten moduł. Nieistniejąca nazwa pola to błąd z nazwą.
    """
    odmowa = p.oczekiwane.odmowa
    if odmowa is None or odmowa.pole is None:
        return []
    sciezka = rozwin_pole_odmowy(p.dane, p.brak, odmowa.pole)
    obecny: object = typ
    dane: object = p.dane
    for n, czesc in enumerate(sciezka):
        obecny = _bez_braku(obecny)
        if get_origin(obecny) is tuple:
            if not czesc.isdigit():
                return [f"{p.id}: odmowa.pole: {odmowa.pole}: {czesc} nie jest indeksem listy"]
            obecny = get_args(obecny)[0]
            dane = dane[int(czesc)] if isinstance(dane, tuple) and int(czesc) < len(dane) else None
            continue
        if not (isinstance(obecny, type) and is_dataclass(obecny)):
            return [f"{p.id}: odmowa.pole: {odmowa.pole}: {'.'.join(sciezka[:n])} nie jest tabelą"]
        hints = get_type_hints(obecny)
        if czesc not in hints:
            return [f"{p.id}: odmowa.pole: {odmowa.pole}: pola {czesc} nie ma w {obecny.__name__}"]
        brak_wpisu = isinstance(dane, Mapping) and czesc not in dane
        if n == len(sciezka) - 1 and brak_wpisu and not _dopuszcza_brak(hints[czesc]):
            return [f"{p.id}: odmowa.pole: {odmowa.pole}: pole {czesc} nie ma wpisu, a nie dopuszcza braku"]
        dane = dane.get(czesc) if isinstance(dane, Mapping) else None
        obecny = hints[czesc]
    return []


def _bez_braku(typ: object) -> object:
    """Typ bez `None` z `X | None`, bo pole dopuszczające brak ma kształt pola z wartością."""
    if get_origin(typ) in (UnionType, Union):
        czesci = tuple(c for c in get_args(typ) if c is not type(None))
        if len(czesci) == 1:
            return czesci[0]
    return typ


def _jest_terminem(przepisy: Przepisy, klucz: str, dzien: date) -> bool:
    # Termin odpowiada na zapytanie o termin, a fakt go odrzuca z KeyError, więc to rozstrzyga, czym klucz jest.
    try:
        przepisy.termin(klucz, dzien)
    except KeyError:
        return False
    except (ValueError, Odmowa):
        return True
    return True


def _porownaj_czesc_terminu(p: Przyklad, fakt: FaktPrzykladu, dzien: date, przepisy: Przepisy) -> list[str]:
    """Część terminu z faktu wobec terminu z danych przepisów, bez `przepisy.wartosc`.

    Termin liczy się od dnia `dzien`, a jego ustawowy dzień to ten sam dzień, który wynika z wzoru, zanim zadziała
    przesunięcie na dzień roboczy. Dlatego porównuje się go przed przesunięciem.
    """
    if fakt.czesc is None:
        return [f"{p.id}: fakt {fakt.klucz} wskazuje termin, a nie ma pola czesc"]
    if fakt.czesc not in _CZESCI_TERMINU:
        return [f"{p.id}: fakt {fakt.klucz}: nieznana część terminu {fakt.czesc}"]
    try:
        termin = przepisy.termin(fakt.klucz, dzien)
        wzor, _, _ = przepisy.wzor_terminu(fakt.klucz, dzien)
    except (KeyError, ValueError, Odmowa) as blad:
        return [f"{p.id}: fakt {fakt.klucz}: {blad}"]
    try:
        prawda = _czesc_wzoru(wzor, fakt.czesc, dzien, termin.dzien_ustawowy)
    except ValueError as blad:
        return [f"{p.id}: fakt {fakt.klucz}: {blad}"]
    if prawda != fakt.wartosc:
        return [f"{p.id}: fakt {fakt.klucz} część {fakt.czesc} ma {fakt.wartosc}, termin daje {prawda}"]
    return []


def _czesc_wzoru(wzor: Wzor, czesc: str, zdarzenie: date, ustawowy: date) -> Decimal:
    """Wielkość z czesci faktu policzona z dnia ustawowego wzoru i jego rodzaju.

    Część musi być parametrem tego rodzaju wzoru. Liczba odstępu idzie w jednostce wzoru, np. tygodniach albo
    dniach roboczych, a `Termin` jednostki nie niesie, więc bierze się ją z `wzor`.
    """
    if czesc == "dzien" and not isinstance(wzor, TegoDnia):
        return Decimal(ustawowy.day)
    if czesc == "miesiac" and isinstance(wzor, DzienMiesiaca | DataRoku):
        return Decimal(ustawowy.month)
    if czesc == "miesiecy_po" and isinstance(wzor, DzienMiesiaca):
        return Decimal(_miesiecy_miedzy(zdarzenie, ustawowy))
    if czesc == "lat_po" and isinstance(wzor, DataRoku):
        return Decimal(ustawowy.year - zdarzenie.year)
    if czesc == "liczba" and isinstance(wzor, Odstep):
        return Decimal(_liczba_odstepu(wzor, zdarzenie, ustawowy))
    raise ValueError(f"część {czesc} nie jest parametrem wzoru terminu {_rodzaj_wzoru(wzor)}")


def _rodzaj_wzoru(wzor: Wzor) -> str:
    match wzor:
        case DzienMiesiaca():
            return "dzień miesiąca"
        case DataRoku():
            return "data roku"
        case Odstep():
            return f"odstęp ({wzor.jednostka.value})"
        case TegoDnia():
            return "tego dnia"


def _miesiecy_miedzy(zdarzenie: date, ustawowy: date) -> int:
    return (ustawowy.year - zdarzenie.year) * 12 + ustawowy.month - zdarzenie.month


def _liczba_odstepu(odstep: Odstep, zdarzenie: date, ustawowy: date) -> int:
    """Liczba jednostek odstępu, zawsze dodatnia; kierunek `wstecz` zmienia tylko znak różnicy dat."""
    kierunek = -1 if odstep.wstecz else 1
    match odstep.jednostka:
        case JednostkaOdstepu.DNI:
            return (ustawowy - zdarzenie).days * kierunek
        case JednostkaOdstepu.TYGODNIE:
            dni = (ustawowy - zdarzenie).days
            if dni % 7:
                raise ValueError(f"termin {ustawowy} nie wypada w pełnych tygodniach od {zdarzenie}")
            return dni // 7 * kierunek
        case JednostkaOdstepu.MIESIACE:
            return _miesiecy_miedzy(zdarzenie, ustawowy) * kierunek
        case JednostkaOdstepu.LATA:
            miesiace = _miesiecy_miedzy(zdarzenie, ustawowy)
            if miesiace % 12:
                raise ValueError(f"termin {ustawowy} nie wypada w pełnych latach od {zdarzenie}")
            return miesiace // 12 * kierunek
        case JednostkaOdstepu.DNI_ROBOCZE:
            return _dni_miedzy(zdarzenie, ustawowy, czy_roboczy)
        case JednostkaOdstepu.DNI_POWSZEDNIE:
            return _dni_miedzy(zdarzenie, ustawowy, _czy_powszedni)
        case _:
            assert_never(odstep.jednostka)


def _dni_miedzy(zdarzenie: date, ustawowy: date, liczony: Callable[[date], bool]) -> int:
    """Liczba dni liczonych w kierunku terminu. Dzień ustawowy wchodzi do liczby, dzień zdarzenia nie."""
    if ustawowy >= zdarzenie:
        dni = [zdarzenie + timedelta(days=i) for i in range(1, (ustawowy - zdarzenie).days + 1)]
    else:
        dni = [ustawowy + timedelta(days=i) for i in range((zdarzenie - ustawowy).days)]
    return sum(1 for dzien in dni if liczony(dzien))


def _czy_powszedni(dzien: date) -> bool:
    # Powszedni to poniedziałek do soboty poza świętem. Sobota się liczy, niedziela nie.
    return dzien.weekday() < 6 and dzien not in dni_wolne(dzien.year)


def _wartosc_przepisu(przepisy: Przepisy, klucz: str, dzien: date) -> object:
    """Wartość faktu: zwykły klucz czyta `wartosc`, a komórka tabeli `tabela/kod/kolumna`."""
    bazowy, _, reszta = klucz.partition("/")
    if not reszta:
        return przepisy.wartosc(klucz, dzien).wartosc
    kod, _, kolumna = reszta.partition("/")
    wiersz = przepisy.tabela(bazowy, dzien).dla_kodu(kod)
    for wartosc in wiersz.wartosci:
        if wartosc.klucz.rpartition("/")[2] == kolumna:
            return wartosc.wartosc
    raise KeyError(f"Wiersz {kod} tabeli {bazowy} nie ma kolumny {kolumna}.")


def _porownaj_dni_wolne(p: Przyklad) -> list[str]:
    """Każdy wpisany dzień musi być świętem z kalendarza, a sobota i niedziela się nie wpisuje."""
    return [
        f"{p.id}: {dzien.isoformat()} nie jest świętem z kalendarza"
        for dzien in p.dni_wolne
        if dzien.weekday() >= 5 or dzien not in dni_wolne(dzien.year)
    ]


def _porownaj_kroki(p: Przyklad, wynik: Przebieg, sledzone: PrzepisySledzone) -> list[str]:
    """Kroki rachunku wobec śladu.

    Krok spoza śladu nie jest błędem, bo reguła może go nie liczyć. Krok o tej samej nazwie i innej wartości
    jest błędem. Podstawy przykładu mają być gdziekolwiek w śladzie, a brak podstawy w całym śladzie to błąd.
    """
    kwoty = {k.klucz: k for k in wynik.kwoty}
    ustalenia = {u.klucz: u for u in wynik.ustalenia}
    bledy: list[str] = []
    if p.oczekiwane.odmowa is None:
        w_sladzie = sledzone.podstawy | _podstawy_wyniku(wynik)
        cytowane = tuple(n for krok in p.rachunek for n in krok.podstawy)
        brakujace = _pary(p, cytowane) - w_sladzie
        if p.dni_wolne and not _porownaj_dni_wolne(p):
            # Święta zna kalendarz, nie reguła, więc ich ustawy nie ma w śladzie. Dowodem są dni zgodne z kalendarzem.
            brakujace = {para for para in brakujace if para[0] != USTAWA_O_DNIACH_WOLNYCH}
        if brakujace:
            bledy.append(f"{p.id}: podstawy rachunku nie ma w śladzie {sorted(brakujace)}")
    for krok in p.rachunek:
        pozycja: Kwota | Ustalenie | None = kwoty.get(krok.krok, ustalenia.get(krok.krok))
        if pozycja is None:
            continue
        if pozycja.wartosc != krok.wynik:
            bledy.append(f"{p.id}: krok {krok.krok} daje {pozycja.wartosc}, zapis {krok.wynik}")
    # Przy tym kodzie nie ma przeczytanego tekstu na ten dzień, więc odmowa nie ma czego wskazać.
    if (
        p.oczekiwane.odmowa is not None
        and wynik.odmowa is not None
        and wynik.odmowa.kod != "przepisy.brak_reguly"
    ):
        brakujace = _pary(p, p.oczekiwane.odmowa.podstawy) - {(x.eli, x.jednostka) for x in wynik.odmowa.przepisy}
        if brakujace:
            bledy.append(f"{p.id}: odmowa nie ma podstaw {sorted(brakujace)}")
    return bledy


def _podstawy_wyniku(wynik: Przebieg) -> set[tuple[str, str]]:
    """Pary (eli, jednostka) z kwot i ustaleń śladu."""
    # Kwoty i ustalenia to dwa różne typy, więc ich wspólną krotkę mypy widziałby jako object; zbiory łączy się osobno
    z_kwot = {(x.eli, x.jednostka) for kwota in wynik.kwoty for x in kwota.przepisy}
    return z_kwot | {(x.eli, x.jednostka) for ustalenie in wynik.ustalenia for x in ustalenie.przepisy}


def _pary(p: Przyklad, numery: tuple[int, ...]) -> set[tuple[str, str]]:
    """Numery podstaw z przykładu zamienione na pary (eli, jednostka)."""
    return {(p.podstawy[n - 1].eli, p.podstawy[n - 1].jednostka) for n in numery}


def _klucz_faktu(klucz: str) -> str:
    """Klucz komórki tabeli `pit.skala/1/stawka` czyta się jako klucz tabeli `pit.skala`."""
    return klucz.partition("/")[0]


def _przesun_komorke(wiersz: WierszTabeli, kolumna: str, kierunek: int) -> WierszTabeli:
    # Przesuwa się tylko komórkę, bo progi wiersza zostają, a z nimi ich kolejność. Brak kolumny nic nie zmienia,
    # więc przykład, który jej używa, nie wywraca się i brak wrażliwości jest widoczny.
    wartosci = tuple(
        replace(w, wartosc=w.wartosc + kierunek * krok_zmiany(w.jednostka))
        if w.klucz.rpartition("/")[2] == kolumna
        else w
        for w in wiersz.wartosci
    )
    return replace(wiersz, wartosci=wartosci)


def _przesun_prog(
    wiersze: tuple[WierszTabeli, ...], kod: str, granica: str, krok: Decimal
) -> tuple[WierszTabeli, ...]:
    # Górna granica wiersza jest dolną granicą następnego, więc obie przesuwają się razem i między wierszami
    # nie powstaje luka.
    numer = next((n for n, w in enumerate(wiersze) if w.kod == kod), None)
    if numer is None:
        return wiersze
    dolny = numer - 1 if granica == "ponad" else numer
    wynik = list(wiersze)
    if dolny >= 0 and (do := wynik[dolny].do) is not None:
        wynik[dolny] = replace(wynik[dolny], do=do + krok)
    if dolny + 1 < len(wynik) and (ponad := wynik[dolny + 1].ponad) is not None:
        wynik[dolny + 1] = replace(wynik[dolny + 1], ponad=ponad + krok)
    return tuple(wynik)


def krok_zmiany(jednostka: Jednostka) -> Decimal:
    # Ułamek zmienia się o setną, a każda inna wielkość o jeden.
    return Decimal("0.01") if jednostka is Jednostka.ULAMEK else Decimal(1)


class PrzepisyZmienione:
    """Odczyt przepisów, w którym jeden klucz przesunięto o krok w jedną stronę.

    Kwoty i liczby przesuwają się o krok jednostki, termin o dzień, a obowiązywanie zmienia na przeciwne.
    Gdy klucz jest komórką `tabela/kod/kolumna`, przesuwa się tylko tę komórkę, a progi zostają bez zmian.
    Kolumny `ponad` i `do` tabeli progów to granica: przesuwa się ona w obu wierszach, które rozdziela.
    """

    def __init__(self, bazowe: Przepisy, klucz: str, kierunek: int) -> None:
        self._bazowe = bazowe
        self._klucz = klucz
        self._kierunek = kierunek
        self.stan_prawny: date = bazowe.stan_prawny

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wartosc = self._bazowe.wartosc(klucz, dzien)
        if klucz != self._klucz:
            return wartosc
        return replace(wartosc, wartosc=wartosc.wartosc + self._kierunek * krok_zmiany(wartosc.jednostka))

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        wartosci = self._bazowe.wartosci(klucz, okres)
        if klucz != self._klucz:
            return wartosci
        return tuple(
            replace(w, wartosc=w.wartosc + self._kierunek * krok_zmiany(w.jednostka)) for w in wartosci
        )

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        tabela = self._bazowe.tabela(klucz, dzien)
        baza, _, reszta = self._klucz.partition("/")
        if baza != klucz or not reszta:
            return tabela
        kod, _, kolumna = reszta.partition("/")
        if kolumna in ("ponad", "do") and tabela.jednostka_progu is not None:
            krok = self._kierunek * krok_zmiany(tabela.jednostka_progu)
            return replace(tabela, wiersze=_przesun_prog(tabela.wiersze, kod, kolumna, krok))
        return replace(
            tabela,
            wiersze=tuple(
                _przesun_komorke(wiersz, kolumna, self._kierunek) if wiersz.kod == kod else wiersz
                for wiersz in tabela.wiersze
            ),
        )

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        termin = self._bazowe.termin(klucz, zdarzenie, wersja_na)
        if klucz != self._klucz:
            return termin
        przesuniecie = timedelta(days=self._kierunek)
        return replace(
            termin,
            dzien=termin.dzien + przesuniecie,
            dzien_ustawowy=termin.dzien_ustawowy + przesuniecie,
        )

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        stosowanie = self._bazowe.obowiazuje(klucz, dzien)
        if klucz != self._klucz:
            return stosowanie
        return replace(stosowanie, obowiazuje=not stosowanie.obowiazuje)

    def wzor_terminu(self, klucz: str, dzien: date) -> tuple[Wzor, Przesuniecie, Wzor | None]:
        return self._bazowe.wzor_terminu(klucz, dzien)

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        return self._bazowe.brzmienie(podstawa, dzien)
