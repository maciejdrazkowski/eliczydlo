"""Testy kodeka łącza zdalnego (`klienci/zdalne_kodek.py`).

Kształty wyników i argumentów pochodzą z adnotacji adapterów
`klienci/polecenia.py`, a lista klas wyjątków rozpoznawanych przez ekrany
ze skanu AST `gui/**` (`isinstance(wyjatek, ...)`). Dane są fikcyjne:
wartości dla dataclass buduje się z ich adnotacji, NIP ma poprawną sumę
kontrolną (1122003129).
"""

from __future__ import annotations

import ast
import builtins
import dataclasses
import importlib
import inspect
import json
import pkgutil
import sqlite3
import sys
import types
import typing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import httpx
import pytest

import eliczydlo

from eliczydlo.klienci import polecenia, zdalne, zdalne_kodek as kodek
from eliczydlo.bledy import BladFormularzaFakturyError, KodekZdalnyError, RozliczenieError
from eliczydlo.klienci.zdalne_kodek import (

    OdmowaZdalnaError,
    do_json,
    odkoduj,
    odkoduj_wyjatek,
    z_json,
    zakoduj,
    zakoduj_wyjatek,
)

PAKIET = Path(eliczydlo.__file__).resolve().parent
GUI = PAKIET / "gui"

#: Adaptery zapisów okna (tabela zapisów) razem z zdalnymi odpowiednikami
#: wywołań niesionych plikami i formularzem oraz odczyty środowiska serwera.
#: `wystaw_fakture` (argument `Callable`) celowo go nie ma: nie da się go
#: przesłać, a jego zdalnym odpowiednikiem jest `wystaw_fakture_z_formularza`.
ADAPTERY_ZDALNE = (
    "eksportuj_ksiege", "dopasuj_wyciag_i_eksportuj", "domknij_rozrachunki_z_wyciagu",
    "oznacz_bez_dopasowania", "zatwierdz_dopasowanie", "ustaw_date_zlecenia", "ustaw_znacznik_mpp", "uzupelnij_roznice_kursowa",
    "zrob_kopie_zapasowa",
    "sprawdz_integralnosc_bazy", "testuj_odtworzenie_kopii", "wyslij_kopie_do_celow",
    "zapisz_ustawienia_firmy", "zmien_srodowisko_ksef", "ustaw_date_dokumentu",
    "powiaz_dokument_z_encja", "odwiaz_dokument_z_encja", "oznacz_dokument_duplikatem", "oznacz_dokumenty_rozne",
    "dokoncz_ksiegowanie", "zadekretuj_fakture_sprzedazy", "wykonaj_ksef_pull",
    "zaksieguj_fakture_zakupu", "dodaj_zakup_zagraniczny", "zadekretuj_fakture_zakupu",
    "cofnij_pominiecie_faktury_zakupu", "pomin_fakture_zakupu", "sprawdz_kontrahenta",
    "sprawdz_rachunek_dostawcy", "oznacz_kontrole_zakonczona", "generuj_jpk_v7m",
    "wyslij_jpk_v7m", "generuj_jpk_pkpir", "generuj_jpk_st", "odnotuj_zlozenie",
    "zapisz_dra_kedu", "odnotuj_zlozenie_dra_kedu", "zapisz_xml_pit36l", "zapisz_kalendarz",
    "rozstrzygnij_probe_ksef", "rozstrzygnij_probe_ksef_recznie", "odrzuc_numer_zajety",
    "ponow_wysylke_zapisanej", "zamknij_szkic_nie_do_ponowienia",
    "wystaw_fakture_z_formularza", "zapisz_wydruk_zaliczki", "zapisz_wydruk_skladki", "zapisz_zwolnienie_sme", "rezygnuj_zwolnienie_sme", "popraw_kurs_waluty_sme",
    "popraw_kurs_euro_sme", "ustaw_uprzednie_powiadomienie_sme", "dezaktywuj_numer_ex_sme",
    "zapisz_wplate", "usun_wplate", "zapisz_wydruk_pit36l", "zapisz_kod_qr_przelewu",
    "wyslij_zeznanie_testowo_edeklaracje", "zapisz_plik_zeznania_z_bajtow",
    "zapisz_profil_podatkowy", "zaplanuj_zmiane_profilu_podatkowego",
    "zapisz_profil_ubezpieczonego", "zapisz_okres_ubezpieczenia", "zapisz_ulge_skladkowa", "usun_ulge_skladkowa", "zapisz_skladke_reczna",
    "dodaj_rachunek", "ustaw_rachunek_domyslny", "dezaktywuj_rachunek",
    "eksportuj_remanenty", "zapisz_remanent_poczatkowy", "zapisz_remanent_koncowy",
    "zamknij_rok", "wycen_zobowiazania_walutowe", "cofnij_wycene_zobowiazania",
    "zarejestruj_zalacznik_roczny", "zarejestruj_zalacznik_roczny_z_bajtow",
    "eksportuj_sprawozdanie", "przyjmij_srodek_trwaly", "zaksieguj_odpis", "stornuj_odpis",
    "uzupelnij_dane_jpk_st", "zamknij_miesiac", "domknij_miesiac",
    "wystaw_wezwanie_do_zaplaty",
    "pobierz_stan_kopii", "pobierz_diagnostyke", "pobierz_opis_srodowiska",
    "pobierz_dane_firmy", "pobierz_podmioty_rejestru", "podsumowanie_ponowienia",
)

#: Parametry dokładane przez wykonawcę na serwerze; łącze ich nie niesie.
PARAMETRY_SERWERA = {"cfg", "conn", "kontekst", "client", "http"}

#: Wyniki odczytów liczonych lokalnie na kopii (`uzgodnij_kpir_jpk`): ekran
#: sprawdza ich klasę, ale nie przychodzą łączem, więc nie ma ich w rejestrze.
#: Odczyt kartoteki statusu VAT spółki (`pobierz_kartoteke_vat_spolki`) jest w ODCZYTY_LOKALNE,
#: więc jego wynik też nie przechodzi łączem. Zestawienia PFRON i ZFŚS są w rejestrze kodeka.
WYNIKI_ODCZYTOW_LOKALNYCH = {
    "eliczydlo.jpk.uzgodnienie.RaportUzgodnienia",
    "eliczydlo.uslugi.vat_spolki.DaneKartoteki",
}

#: Po porządku klas błędów żadnej: dawne oknowe odmowy (`okno.przelaczenie`,
#: `okno.brak_polaczenia`, `okno.wynik_nierozstrzygniety`) mieszkają w
#: `eliczydlo.bledy` (`OknoError` i jego podklasy) i kodek przenosi je
#: za łączem jak każde inne.
WYJATKI_OKNA: set[str] = set()

# ---------------------------------------------------------------------------
# Pomocnicy: przestrzenie nazw z AST, adnotacje, wartości fikcyjne
# ---------------------------------------------------------------------------

def _importy(drzewo: ast.AST, modul: str, pakiet: bool = False) -> dict[str, tuple[str, str | None]]:
    """Nazwa lokalna -> (modul, atrybut) ze wszystkich importów w drzewie."""
    wynik: dict[str, tuple[str, str | None]] = {}
    czesci = modul.split(".")
    for wezel in ast.walk(drzewo):
        if isinstance(wezel, ast.ImportFrom):
            if wezel.level:
                podstawa = czesci if pakiet else czesci[:-1]
                podstawa = podstawa[: len(podstawa) - (wezel.level - 1)]
                zrodlo = ".".join([*podstawa, *([wezel.module] if wezel.module else [])])
            else:
                zrodlo = wezel.module or ""
            for alias in wezel.names:
                wynik[alias.asname or alias.name] = (zrodlo, alias.name)
        elif isinstance(wezel, ast.Import):
            for alias in wezel.names:
                if alias.asname:
                    wynik[alias.asname] = (alias.name, None)
                else:
                    wynik[alias.name.split(".")[0]] = (alias.name.split(".")[0], None)
    return wynik

def _zaladuj(modul: str, atrybut: str | None) -> Any:
    try:
        obiekt = importlib.import_module(modul)
        if atrybut is None:
            return obiekt
        try:
            return getattr(obiekt, atrybut)
        except AttributeError:
            return importlib.import_module(f"{modul}.{atrybut}")
    except ImportError:
        return None

_PRZESTRZENIE: dict[str, dict[str, Any]] = {}

def _przestrzen(modul: types.ModuleType) -> dict[str, Any]:
    """Globalne modułu plus importy ukryte pod `TYPE_CHECKING`."""
    if modul.__name__ not in _PRZESTRZENIE:
        zrodlo = Path(modul.__file__).read_text(encoding="utf-8")
        ns = dict(vars(modul))
        for nazwa, (m, a) in _importy(ast.parse(zrodlo), modul.__name__).items():
            if nazwa not in ns:
                obiekt = _zaladuj(m, a)
                if obiekt is not None:
                    ns[nazwa] = obiekt
        _PRZESTRZENIE[modul.__name__] = ns
    return _PRZESTRZENIE[modul.__name__]

def _adnotacja(adnotacja: Any, modul: types.ModuleType) -> Any:
    return eval(adnotacja, _przestrzen(modul)) if isinstance(adnotacja, str) else adnotacja

def _typy_skladowe(adnotacja: Any) -> list[Any]:
    """Wszystkie typy napotkane w adnotacji (bez `Literal`, `Ellipsis`, `Any`)."""
    if adnotacja is None or adnotacja is Ellipsis or adnotacja is typing.Any:
        return []
    if isinstance(adnotacja, (list, tuple)):
        return [t for a in adnotacja for t in _typy_skladowe(a)]
    pochodzenie = typing.get_origin(adnotacja)
    if pochodzenie is typing.Literal:
        return []
    if pochodzenie is not None or isinstance(adnotacja, types.UnionType):
        return [t for a in typing.get_args(adnotacja) for t in _typy_skladowe(a)]
    return [adnotacja]

def _osiagalne_typy(adnotacje: list[tuple[Any, types.ModuleType]]) -> tuple[set[type], set[type]]:
    """(dataclassy, pozostale typy) osiągalne z adnotacji, w głąb pól dataclass."""
    dataclassy: set[type] = set()
    inne: set[type] = set()
    kolejka = [t for a, m in adnotacje for t in _typy_skladowe(_adnotacja(a, m))]
    while kolejka:
        typ = kolejka.pop()
        if dataclasses.is_dataclass(typ):
            if typ in dataclassy:
                continue
            dataclassy.add(typ)
            modul = sys.modules[typ.__module__]
            for pole in dataclasses.fields(typ):
                kolejka.extend(_typy_skladowe(_adnotacja(pole.type, modul)))
        else:
            inne.add(typ)
    return dataclassy, inne

def _adnotacje_adapterow(nazwy: tuple[str, ...]) -> list[tuple[Any, types.ModuleType]]:
    wynik: list[tuple[Any, types.ModuleType]] = []
    for nazwa in nazwy:
        funkcja = getattr(polecenia, nazwa)
        for parametr, adnotacja in funkcja.__annotations__.items():
            if parametr not in PARAMETRY_SERWERA:
                wynik.append((adnotacja, polecenia))
    return wynik

#: Pola napisowe z walidacją w `__post_init__` dataclass.
_NAPISY_SZCZEGOLNE = {"stawka_vat": "23"}

# Pola dataclass z regułami w `__post_init__` (`Podmiot`, `KursNbp`, `DaneFaktury`): generator
# nie zna reguł, więc klucz to (nazwa klasy, nazwa pola). Klucz po samej nazwie pola zaśmiecałby
# inne klasy o tym samym polu (np. `waluta` w `DaneFaktury` musi być PLN bez kursów).
_POLA_KLASY: dict[tuple[str, str], Any] = {
    ("Podmiot", "kod_kraju"): "PL",
    ("KursNbp", "waluta"): "EUR",
    ("KursNbp", "tabela"): "172/A/NBP/2026",
    ("DaneFaktury", "waluta"): "PLN",
    # Usługa budowlana i usługa z art. 19a ust. 5 pkt 4 wykluczają się (`__post_init__`): fikcja ma jedną z nich.
    ("DaneFaktury", "usluga_budowlana"): False,
    # Usługa z art. 19a ust. 3 i 4 i z ust. 5 pkt 4 wykluczają się (`__post_init__`): fikcja ma ust. 5 pkt 4, z terminem
    # i okresem, które generator wypełnia, więc flaga ust. 3 i 4 zostaje wyłączona.
    ("DaneFaktury", "usluga_art19a_ust3_4"): False,
    ("OssPozycja", "rodzaj"): "wsto",
    ("PozycjaRemanentu", "zbior"): "remanent",
    ("PozycjaRemanentu", "stawka_vat"): None,
    ("OssPozycja", "stawka_panstwa"): Decimal("19"),
    ("DaneFaktury", "kurs"): None,
    ("DaneFaktury", "kurs_pit"): None,
    # Wybory przy wystawieniu: prawda bez np I, pośrednika albo zwolnienia odrzuca `__post_init__`.
    ("DaneFaktury", "nabywca_rozlicza_podatek"): None,
    ("DaneFaktury", "vat_ue_posrednik"): False,
    ("DaneFaktury", "vat_ue_ostatni"): None,
    ("DaneFaktury", "zwolnienie_ust_9"): False,
    # Zwolnienie SME tylko z numerem EX i państwem: wartości `None` nie wybierają trybu SME.
    ("DaneFaktury", "zwolnienie_sme_kraj"): None,
    ("DaneFaktury", "zwolnienie_sme_ex"): None,
    # Potwierdzenie wywozu wymaga stawki 0 EX (`__post_init__`), a fikcja ma 23: flaga zostaje wyłączona.
    ("DaneFaktury", "potwierdzenie_wywozu"): False,
    # Znaczniki JST/GV i Podmiot3 mają reguły (rola 8/10, „tak” wymaga podmiotu): wartość fikcyjna to brak odpowiedzi.
    ("DaneFaktury", "jst"): None,
    ("DaneFaktury", "gv"): None,
    ("DaneFaktury", "podmiot3"): (),
    ("PodmiotTrzeci", "rola"): 8,
    ("PodmiotTrzeci", "nip"): "1234563218",
    # Odpowiedzi szablonu cyklicznego na JST i GV: „tak” niesie NIP podmiotu (10 cyfr), „nie” bez podmiotu.
    ("SzablonCykliczny", "jst"): True,
    ("SzablonCykliczny", "jst_nip"): "1234563218",
    ("SzablonCykliczny", "jst_nazwa"): "Gmina Testowa",
    ("SzablonCykliczny", "gv"): False,
    ("SzablonCykliczny", "gv_nip"): None,
    ("SzablonCykliczny", "gv_nazwa"): None,
}
#: Pola, których wartość fikcyjna to `None`, bo wypełnienie ich razem z drugim
#: polem odrzuca `__post_init__`: faktura zaliczkowa i korygująca się wykluczają.
#: ZAL wewnątrz `DaneFaktury` sprawdza `test_faktura_zaliczkowa_przechodzi_lacze`.
_POLA_BEZ_WARTOSCI_FIKCYJNEJ = {
    "eliczydlo.faktury.model:DaneFaktury.zaliczka",
    "eliczydlo.faktury.model:DaneFaktury.rozliczone_zaliczki",
    # Stan zaliczki przed korektą tylko dla KOR_ZAL: spójność z `rodzaj_korygowanej` pilnuje `DaneKorekty`.
    # Fikcja ma `rodzaj_korygowanej` = VAT, a taka korekta wymaga `kwota_przed`, więc to pole dostaje liczbę.
    "eliczydlo.faktury.model:DaneKorekty.zaliczka_przed",
}

def _fikcyjna_wartosc(adnotacja: Any, modul: types.ModuleType, nazwa_pola: str = "") -> Any:
    """Wartość fikcyjna zgodna z adnotacją (dla dataclass: rekurencyjnie)."""
    adnotacja = _adnotacja(adnotacja, modul)
    pochodzenie = typing.get_origin(adnotacja)
    argumenty = typing.get_args(adnotacja)
    if adnotacja is typing.Any:
        return "wartość"
    if pochodzenie is typing.Literal:
        return argumenty[0]
    if isinstance(adnotacja, types.UnionType) or pochodzenie is typing.Union:
        return _fikcyjna_wartosc(next(a for a in argumenty if a is not type(None)), modul, nazwa_pola)
    if pochodzenie is tuple:
        if len(argumenty) == 2 and argumenty[1] is Ellipsis:
            return (_fikcyjna_wartosc(argumenty[0], modul, nazwa_pola),) * 2
        return tuple(_fikcyjna_wartosc(a, modul, nazwa_pola) for a in argumenty)
    if pochodzenie is frozenset and argumenty == (str,):
        return frozenset({"12", "01"})
    if pochodzenie is list:
        return [_fikcyjna_wartosc(argumenty[0], modul, nazwa_pola)] * 2
    if pochodzenie is dict:
        return {
            _fikcyjna_wartosc(argumenty[0], modul, nazwa_pola): _fikcyjna_wartosc(argumenty[1], modul, nazwa_pola)
        }
    if adnotacja is bool:
        return True
    if adnotacja is int:
        return 7
    if adnotacja is str:
        return _NAPISY_SZCZEGOLNE.get(nazwa_pola, "Zażółć gęślą jaźń")
    if adnotacja is bytes:
        return b"<xml>\xff\x00</xml>"
    if adnotacja is Decimal:
        return Decimal("1234.50")
    if adnotacja is Fraction:
        return Fraction(1, 3)
    if adnotacja is datetime:
        return datetime(2026, 12, 2, 21, 15, 3)
    if adnotacja is date:
        return date(2026, 12, 2)
    if adnotacja is Path:
        return Path("/var/lib/eliczydlo/dane/eksport/kpir_2026.csv")
    if adnotacja is None or adnotacja is type(None):
        return None
    if dataclasses.is_dataclass(adnotacja):
        wewnetrzny = sys.modules[adnotacja.__module__]
        klucz = adnotacja.__name__
        return adnotacja(
            **{
                p.name: (
                    _POLA_KLASY[(klucz, p.name)]
                    if (klucz, p.name) in _POLA_KLASY
                    else None
                    if f"{adnotacja.__module__}:{adnotacja.__qualname__}.{p.name}"
                    in _POLA_BEZ_WARTOSCI_FIKCYJNEJ
                    else _fikcyjna_wartosc(p.type, wewnetrzny, p.name)
                )
                for p in dataclasses.fields(adnotacja)
                if p.init
            }
        )
    if adnotacja is Exception:
        # Przyczyna przerwanej dosyłki (`from blad`) to konkretny wyjątek z warstwy HTTP, nie ogólny `Exception`.
        return httpx.ConnectTimeout("Przekroczono czas")
    raise AssertionError(f"Brak wartości fikcyjnej dla typu {adnotacja!r}")

def _identyczne(a: Any, b: Any) -> bool:
    """Równość z kontrolą typów: `Decimal('5') == 5` tu NIE przechodzi."""
    if dataclasses.is_dataclass(a) and not isinstance(a, type):
        return type(a) is type(b) and all(
            _identyczne(getattr(a, p.name), getattr(b, p.name)) for p in dataclasses.fields(a)
        )
    if isinstance(a, Decimal):
        return type(b) is Decimal and a.as_tuple() == b.as_tuple()
    if isinstance(a, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(_identyczne(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return (
            type(b) is dict
            and list(a) == list(b)
            and all(type(ka) is type(kb) for ka, kb in zip(a, b))
            and all(_identyczne(a[k], b[k]) for k in a)
        )
    if isinstance(a, Path):
        return isinstance(b, Path) and str(a) == str(b)
    return type(a) is type(b) and a == b

def _wokol(wartosc: Any) -> Any:
    return z_json(do_json(wartosc))

# ---------------------------------------------------------------------------
# Skan AST okna: klasy sprawdzane przez isinstance
# ---------------------------------------------------------------------------

def _nazwa_pelna(wyrazenie: ast.expr, importy: dict[str, tuple[str, str | None]]) -> str | None:
    if isinstance(wyrazenie, ast.Name):
        if wyrazenie.id in importy:
            modul, atrybut = importy[wyrazenie.id]
            return f"{modul}.{atrybut}" if atrybut else modul
        return f"builtins.{wyrazenie.id}" if hasattr(builtins, wyrazenie.id) else None
    if isinstance(wyrazenie, ast.Attribute):
        baza = _nazwa_pelna(wyrazenie.value, importy)
        return f"{baza}.{wyrazenie.attr}" if baza else None
    return None

def _rozwiaz(nazwa: str) -> Any:
    modul, _, atrybut = nazwa.rpartition(".")
    return _zaladuj(modul, atrybut) if modul else None

def _klasy_isinstance_okna() -> dict[str, list[str]]:
    """Pełna nazwa klasy -> miejsca `isinstance(x, Klasa)` w `gui/**`."""
    wynik: dict[str, list[str]] = {}
    for plik in sorted(GUI.rglob("*.py")):
        sciezka_modulu = ".".join(plik.relative_to(PAKIET.parent).with_suffix("").parts)
        pakiet = plik.name == "__init__.py"
        modul = sciezka_modulu.removesuffix(".__init__")
        drzewo = ast.parse(plik.read_text(encoding="utf-8"))
        importy = _importy(drzewo, modul, pakiet=pakiet)
        for wezel in ast.walk(drzewo):
            if not (
                isinstance(wezel, ast.Call)
                and isinstance(wezel.func, ast.Name)
                and wezel.func.id == "isinstance"
                and len(wezel.args) == 2
            ):
                continue
            drugi = wezel.args[1]
            wyrazenia = drugi.elts if isinstance(drugi, ast.Tuple) else [drugi]
            for wyrazenie in wyrazenia:
                nazwa = _nazwa_pelna(wyrazenie, importy)
                if nazwa:
                    wynik.setdefault(nazwa, []).append(f"{plik.relative_to(PAKIET)}:{wezel.lineno}")
    return wynik

def _wyjatki_isinstance_okna() -> dict[str, type]:
    wynik = {}
    for nazwa in _klasy_isinstance_okna():
        if nazwa in WYJATKI_OKNA:
            continue
        klasa = _rozwiaz(nazwa)
        if isinstance(klasa, type) and issubclass(klasa, BaseException):
            if klasa is BaseException:
                continue  # zawężenie typu w `assert isinstance(...)`, nie rozstrzygnięcie ekranu
            if klasa.__module__.startswith("eliczydlo.gui"):
                continue  # powstaje lokalnie w oknie, nie przychodzi z serwera
            wynik[kodek.nazwa_typu(klasa)] = klasa
    return wynik

# ---------------------------------------------------------------------------
# Wartości: typy z adnotacji adapterów
# ---------------------------------------------------------------------------

def test_skan_okna_znajduje_klasy_wyjatkow_z_ekranow():
    """Zabezpieczenie skanu: bez niego pozostałe testy mogłyby przejść na pustym zbiorze."""
    nazwy = set(_wyjatki_isinstance_okna())
    assert {
        "eliczydlo.bledy.OknoError",
        "eliczydlo.bledy.KonfiguracjaError",
        "eliczydlo.bledy.BazaError",
        "eliczydlo.bledy.BackupError",
        "eliczydlo.bledy.NieprawidloweDaneError",
        "eliczydlo.bledy.WynikNierozstrzygniety",
        "eliczydlo.bledy.PodatkiError",
        "eliczydlo.bledy.FakturyError",
        "eliczydlo.bledy.DuplikatDokumentuError",
        "httpx.TransportError",
    } <= nazwy
    # `httpx.RequestError` okna nie sprawdzają od 8505baddd (łapią `TransportError`), więc nie ma jej w skanie.
    # Rodzinę RequestError pilnuje `test_wszystkie_klasy_httpx_z_rodziny_request_error_sa_w_rejestrze`.

def test_typy_wynikow_i_argumentow_adapterow_sa_w_rejestrze():
    dataclassy, inne = _osiagalne_typy(_adnotacje_adapterow(ADAPTERY_ZDALNE))
    assert len(dataclassy) > 40  # skan adnotacji nie jest pusty
    brakujace = sorted(kodek.nazwa_typu(t) for t in dataclassy - set(kodek.klasy_danych()))
    assert not brakujace, f"Typy z adnotacji adapterów bez wpisu w _DANE: {brakujace}"
    dozwolone = {
        bool, int, str, bytes, Decimal, date, datetime, Path, type(None), dict, list, tuple,
        typing.Any,
    }
    obce = sorted(repr(t) for t in inne - dozwolone)
    assert not obce, f"Typy bez obsługi w kodeku: {obce}"
    assert float not in inne

def test_typy_wynikow_wszystkich_adapterow_z_list_zdalnych_sa_w_rejestrze():
    """Nie tylko ręczna lista `ADAPTERY_ZDALNE`: każdy zapis i odczyt serwera z
    `klienci/zdalne.py` zwraca przez łącze typy, które kodek zna.

    Wyjątek: adapter z argumentem `LOKALNY_TYLKO` nigdy nie idzie łączem, bo wykonawca
    odmawia przed jego wywołaniem, więc jego wynik nie jest częścią protokołu. Zbiór
    wyjątków jest wyprowadzony z rodzaju argumentu i sprawdzany równością, żeby każde
    nowe wyłączenie było świadome."""
    wszystkie = tuple(sorted(set(zdalne.ZAPISY) | set(zdalne.ODCZYTY_SERWERA)))
    assert len(wszystkie) > 60
    lokalne = {
        nazwa
        for nazwa, opis in zdalne.ZAPISY.items()
        if any(plik.rodzaj == zdalne.LOKALNY_TYLKO for plik in opis.pliki)
    }
    assert lokalne == {"zaloz_podmiot"}
    nazwy = tuple(nazwa for nazwa in wszystkie if nazwa not in lokalne)
    dataclassy, inne = _osiagalne_typy(_adnotacje_adapterow(nazwy))
    brakujace = sorted(kodek.nazwa_typu(t) for t in dataclassy - set(kodek.klasy_danych()))
    assert not brakujace, f"Typy z adnotacji adapterów z list zdalnych bez wpisu w _DANE: {brakujace}"
    assert float not in inne

def _zbiory_w_adnotacjach(adnotacje: list[tuple[Any, types.ModuleType]]) -> list[Any]:
    """Każda adnotacja `set`/`frozenset` osiągalna z adnotacji, w głąb pól dataclass."""
    wynik: list[Any] = []
    kolejka = list(adnotacje)
    widziane: set[type] = set()
    while kolejka:
        adnotacja, modul = kolejka.pop()
        adnotacja = _adnotacja(adnotacja, modul)
        pochodzenie = typing.get_origin(adnotacja)
        if pochodzenie is typing.Literal:
            continue
        if pochodzenie in (set, frozenset):
            wynik.append(adnotacja)
        if pochodzenie is not None or isinstance(adnotacja, types.UnionType):
            kolejka.extend((a, modul) for a in typing.get_args(adnotacja))
        elif dataclasses.is_dataclass(adnotacja) and adnotacja not in widziane:
            widziane.add(adnotacja)
            modul_klasy = sys.modules[adnotacja.__module__]
            kolejka.extend((pole.type, modul_klasy) for pole in dataclasses.fields(adnotacja))
    return wynik

def test_zbiory_na_lacze_sa_zbiorami_napisow():
    """Zbiór w argumencie albo wyniku adaptera (kody GTU) idzie łączem wyłącznie jako `frozenset[str]`."""
    nazwy = tuple(sorted(set(zdalne.ZAPISY) | set(zdalne.ODCZYTY_SERWERA)))
    zbiory = _zbiory_w_adnotacjach(_adnotacje_adapterow(nazwy))
    assert zbiory, "dokoncz_ksiegowanie ma argument gtu: frozenset[str] | None"
    assert all(typing.get_origin(z) is frozenset and typing.get_args(z) == (str,) for z in zbiory), zbiory

def test_klasy_isinstance_z_wynikami_w_oknie_sa_w_rejestrze():
    """`isinstance(wynik, DaneOkresuJPK)` itp. w ekranach: klasa przechodzi łączem."""
    potrzebne = {}
    for nazwa in _klasy_isinstance_okna():
        klasa = _rozwiaz(nazwa) if not nazwa.startswith("eliczydlo.gui") else None
        if dataclasses.is_dataclass(klasa):
            potrzebne[nazwa] = klasa
    assert len(potrzebne) >= 6
    brakujace = {kodek.nazwa_typu(k) for k in set(potrzebne.values()) - set(kodek.klasy_danych())}
    assert brakujace == WYNIKI_ODCZYTOW_LOKALNYCH

def test_wyjatek_od_wartosci_fikcyjnej_wskazuje_istniejace_pole():
    """Klucz wyjątku musi wskazywać istniejące pole; po zmianie nazwy pola
    stary klucz zostałby po cichu i wyłączyłby inne pole o tej nazwie."""
    for klucz in _POLA_BEZ_WARTOSCI_FIKCYJNEJ:
        modul, _, sciezka = klucz.partition(":")
        klasa_nazwa, _, pole = sciezka.partition(".")
        klasa = getattr(importlib.import_module(modul), klasa_nazwa)
        assert pole in {f.name for f in dataclasses.fields(klasa)}, klucz


def test_faktura_zaliczkowa_przechodzi_lacze_bez_zmian():
    """ZAL przez łącze: generator wyżej nie wypełnia `zaliczka`, więc ta
    ścieżka ma własny test z poprawnymi pozycjami (stawka zamówienia = stawka zaliczki)."""
    from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury

    podmiot = Podmiot(nip="1234563218", nazwa="Podmiot Testowy", adres_l1="ul. Testowa 1", adres_l2="00-001 Testowo")
    faktura = DaneFaktury(
        jst=False, gv=False,
        numer="ZAL/2026/1",
        data_wystawienia=date(2026, 3, 10),
        data_sprzedazy=date(2026, 3, 10),
        miejsce_wystawienia="Testowo",
        sprzedawca=podmiot,
        nabywca=podmiot,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Projekt instalacji",
                ilosc=Decimal("1"),
                jm="szt.",
                cena_netto=Decimal("1000.00"),
                stawka_vat="23",
            ),
        ),
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("123.00"), stawka="23", data_otrzymania=date(2026, 3, 10)),
    )
    assert _identyczne(faktura, _wokol(faktura))


def test_faktura_z_podmiot3_przechodzi_lacze_bez_zmian():
    """JST (rola 8) i GV (rola 10) przez łącze: `PodmiotTrzeci` musi być w `_DANE`. Bez tego okno zdalne
    dostaje błąd kodeka już po wysyłce do KSeF i zapisie faktury, a to ryzyko drugiej faktury."""
    from eliczydlo.faktury.model import (
        ROLA_PODMIOT3_GV,
        ROLA_PODMIOT3_JST,
        DaneFaktury,
        Podmiot,
        PodmiotTrzeci,
        PozycjaFaktury,
    )

    sprzedawca = Podmiot(nip="1234563218", nazwa="Sprzedawca Testowy", adres_l1="ul. Testowa 1", adres_l2="00-001 Testowo")
    nabywca = Podmiot(nip="1234567883", nazwa="Nabywca Testowy", adres_l1="ul. Nabywcy 2", adres_l2="00-002 Testowo")
    pozycja = PozycjaFaktury(
        nazwa="Usługa testowa",
        ilosc=Decimal("1"),
        jm="szt.",
        cena_netto=Decimal("1000.00"),
        stawka_vat="23",
    )
    jst_podmiot = PodmiotTrzeci(rola=ROLA_PODMIOT3_JST, nip="1111111111", nazwa="Gmina Testowa")
    gv_podmiot = PodmiotTrzeci(rola=ROLA_PODMIOT3_GV, nip="2222222222", nazwa="Członek Testowy")
    for faktura in (
        DaneFaktury(
            jst=True, gv=False, numer="FV/2026/JST", data_wystawienia=date(2026, 3, 10),
            data_sprzedazy=date(2026, 3, 10), miejsce_wystawienia="Testowo", sprzedawca=sprzedawca,
            nabywca=nabywca, tryb_vat="vat", pozycje=(pozycja,), podmiot3=(jst_podmiot,),
        ),
        DaneFaktury(
            jst=False, gv=True, numer="FV/2026/GV", data_wystawienia=date(2026, 3, 10),
            data_sprzedazy=date(2026, 3, 10), miejsce_wystawienia="Testowo", sprzedawca=sprzedawca,
            nabywca=nabywca, tryb_vat="vat", pozycje=(pozycja,), podmiot3=(gv_podmiot,),
        ),
    ):
        wynik = _wokol(faktura)
        assert _identyczne(faktura, wynik)
        assert wynik.podmiot3 == faktura.podmiot3


def test_faktura_rozliczeniowa_przechodzi_lacze_bez_zmian():
    """ROZ przez łącze: generator wyżej nie wypełnia `rozliczone_zaliczki` (ROZ nie ma
    `korekta` ani `zaliczka`, a model to odrzuca), więc ta ścieżka ma własny test."""
    from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury, ZaliczkaRozliczana

    podmiot = Podmiot(nip="1234563218", nazwa="Podmiot Testowy", adres_l1="ul. Testowa 1", adres_l2="00-001 Testowo")
    faktura = DaneFaktury(
        jst=False, gv=False,
        numer="ROZ/2026/1",
        data_wystawienia=date(2026, 4, 30),
        data_sprzedazy=date(2026, 4, 30),
        miejsce_wystawienia="Testowo",
        sprzedawca=podmiot,
        nabywca=podmiot,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Projekt instalacji",
                ilosc=Decimal("1"),
                jm="szt.",
                cena_netto=Decimal("3000.00"),
                stawka_vat="23",
            ),
        ),
        rozliczone_zaliczki=(
            ZaliczkaRozliczana(
                numer="ZAL/2026/1",
                nr_ksef=None,
                zaliczka=DaneZaliczki(
                    kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 3, 10)
                ),
            ),
        ),
    )
    assert _identyczne(faktura, _wokol(faktura))


def test_round_trip_kazdej_dataclassy_z_rejestru():
    for klasa in kodek.klasy_danych():
        oryginal = _fikcyjna_wartosc(klasa, sys.modules[klasa.__module__])
        odtworzony = _wokol(oryginal)
        assert _identyczne(oryginal, odtworzony), kodek.nazwa_typu(klasa)

def test_round_trip_wyniku_kazdego_adaptera_z_listy():
    sprawdzone = 0
    for nazwa in ADAPTERY_ZDALNE:
        adnotacja = getattr(polecenia, nazwa).__annotations__["return"]
        oryginal = _fikcyjna_wartosc(adnotacja, polecenia)
        assert _identyczne(oryginal, _wokol(oryginal)), nazwa
        sprawdzone += 1
    assert sprawdzone == len(ADAPTERY_ZDALNE) == len(set(ADAPTERY_ZDALNE))

def test_round_trip_argumentow_adapterow_z_listy():
    sprawdzone = 0
    for nazwa in ADAPTERY_ZDALNE:
        for parametr, adnotacja in getattr(polecenia, nazwa).__annotations__.items():
            if parametr in PARAMETRY_SERWERA or parametr == "return":
                continue
            wartosc = _fikcyjna_wartosc(adnotacja, polecenia, parametr)
            assert _identyczne(wartosc, _wokol(wartosc)), f"{nazwa}({parametr})"
            sprawdzone += 1
    assert sprawdzone > 100

def test_wynik_zapisu_numeru_ex_przechodzi_lacze():
    """`zapisz_zwolnienie_sme` zapisuje wiersz na serwerze i oddaje `Zwolnienie`. Typ musi być w rejestrze,
    inaczej okno dostaje „wynik nieprzesyłalny” po udanym zapisie."""
    from eliczydlo.uslugi.sme import PanstwoZwolnienia, Zwolnienie

    okresy = (
        PanstwoZwolnienia(kod="CZ", od=date(2026, 1, 1), do=None),
        PanstwoZwolnienia(kod="DE", od=date(2026, 1, 1), do=None),
    )
    zwolnienie = Zwolnienie(numer_ex="PL123456EX", od=date(2026, 1, 1), numer_do=None, okresy=okresy)
    assert _identyczne(zwolnienie, _wokol(zwolnienie))
    assert kodek.zakoduj(zwolnienie)["k"] == "eliczydlo.uslugi.sme.Zwolnienie"


def test_wynik_pozycji_listy_z_uwagami_przechodzi_lacze():
    """`dodaj_pozycje_listy_plac` oddaje `id` i uwagi bez odmowy (zero wpłat PPK 55+ bez wniosku). Okno zdalne
    pokazuje uwagi z tego wyniku, więc typ i krotka uwag muszą przejść łącze bez zmiany."""
    from eliczydlo.uslugi.place import WynikPozycjiListy

    wynik = WynikPozycjiListy(
        id=7,
        uwagi=("Uczestnik PPK skończył 55 lat (art. 23 ust. 9 ustawy o PPK). Wniosek wpisuje się zmianą umowy.",),
    )
    assert _identyczne(wynik, _wokol(wynik))
    assert kodek.zakoduj(wynik)["k"] == "eliczydlo.uslugi.place.WynikPozycjiListy"
    assert _wokol(wynik).uwagi == wynik.uwagi


@pytest.mark.parametrize("uwaga", ["", "Zapłata ponad próg ma wpis w KPiR: popraw koszt w KPiR."])
def test_cofnieta_zaplata_przechodzi_lacze_tam_i_z_powrotem(uwaga):
    """`cofnij_zaplate_bez_rachunku` oddaje `CofnietaZaplata`. Okno połączone z serwerem czyta z niego kwotę
    i uwagę o korekcie kosztu, więc typ musi być w `_DANE`, a wartość wraca bez zmiany."""
    from eliczydlo.uslugi.kontrahenci import CofnietaZaplata

    wynik = CofnietaZaplata(kwota=Decimal("123.45"), uwaga=uwaga)
    odtworzony = _wokol(wynik)
    assert _identyczne(wynik, odtworzony)
    assert type(odtworzony) is CofnietaZaplata
    assert odtworzony.kwota == Decimal("123.45") and odtworzony.uwaga == uwaga
    assert kodek.zakoduj(wynik)["k"] == "eliczydlo.uslugi.kontrahenci.CofnietaZaplata"


@pytest.mark.parametrize("poprzedni", [False, True])
def test_wynik_kursu_oryginalu_przechodzi_lacze_tam_i_z_powrotem(poprzedni):
    """`zapisz_kurs_oryginalu_korekty` oddaje `WynikKursuOryginalu`: nowy `wpis` (typ `KursOryginaluWpisany`) i
    `poprzedni`, który jest `None` przy pierwszym wpisie. Okno i strona zdalne czytają z niego zdanie o zastąpieniu,
    więc typy pól muszą być w `_DANE`, a wartość wraca bez zmiany. Pole `poprzedni` jest opcjonalne, stąd dwa przypadki."""
    from eliczydlo.rejestr_vat.model import KursOryginaluWpisany
    from eliczydlo.uslugi.kursy import WynikKursuOryginalu

    wpis = KursOryginaluWpisany(
        kurs_pit="4.3000", tabela_pit="173/A/NBP/2026", kurs_vat="4.3100", tabela_vat="173/B/NBP/2026",
        data_kursu="2026-12-23",
    )
    stary = KursOryginaluWpisany(
        kurs_pit="4.2000", tabela_pit="172/A/NBP/2026", kurs_vat="4.2500", tabela_vat="172/B/NBP/2026",
        data_kursu="2026-12-22",
    )
    wynik = WynikKursuOryginalu(wpis=wpis, poprzedni=stary if poprzedni else None)

    odtworzony = _wokol(wynik)
    assert _identyczne(wynik, odtworzony)
    assert type(odtworzony) is WynikKursuOryginalu
    assert type(odtworzony.wpis) is KursOryginaluWpisany
    assert odtworzony.wpis == wpis
    assert odtworzony.poprzedni == (stary if poprzedni else None)
    assert odtworzony.zdanie_o_zastapieniu == wynik.zdanie_o_zastapieniu
    assert kodek.zakoduj(wynik)["k"] == "eliczydlo.uslugi.kursy.WynikKursuOryginalu"


def test_golden_ksztalt_wiadomosci_dla_znanego_wyniku():
    """Pierwszy kształt na drucie jest częścią umowy z serwerem: zmiana
    formatu ma czerwienić test, a nie rozjeżdżać dwie wersje programu."""
    firma = _adnotacja(polecenia.pobierz_dane_firmy.__annotations__["return"], polecenia)
    wartosc = firma(
        nazwa="Jan Kowalski Usługi Testowe",
        nip="1122003129",
        regon="123456785",
        adres="ul. Testowa 1, 00-001 Warszawa",
        status_vat="czynny",
        kod_urzedu_skarbowego="1471",
        email="jan@example.test",
        data_rozpoczecia_tekst="2020-01-01",
        pkd="62.01.Z",
        skrot_configu="ab" * 32,
    )
    tekst = do_json(wartosc)
    assert tekst == (
        '{"$t":"dc","k":"eliczydlo.uslugi.ustawienia.DaneFirmy","v":{'
        '"nazwa":"Jan Kowalski Usługi Testowe","nip":"1122003129","regon":"123456785",'
        '"adres":"ul. Testowa 1, 00-001 Warszawa","status_vat":"czynny",'
        '"kod_urzedu_skarbowego":"1471","email":"jan@example.test",'
        '"data_rozpoczecia_tekst":"2020-01-01","pkd":"62.01.Z","skrot_configu":"' + "ab" * 32 + '"}}'
    )
    assert _identyczne(wartosc, z_json(tekst))

def test_golden_wynik_z_kwotami_krotkami_i_sciezkami():
    zakup = _adnotacja(polecenia.dodaj_zakup_zagraniczny.__annotations__["return"], polecenia)
    wartosc = zakup(
        faktura_zakupu_id=11,
        kpir_wpis_id=12,
        rejestr_import_id=13,
        rejestr_zakup_id=14,
        okres="2026-10",
        okres_vat="2026-10",
        pola_jpk="K_25",
        netto_pln=Decimal("1000.10"),
        koszt_pln=Decimal("1000.10"),
        podatek_import_pln=Decimal("230.02"),
        eksport=[Path("/var/lib/eliczydlo/dane/eksport/kpir_2026.csv")],
        opis_kosztu="Koszt w KPiR: 1000.10 zł.",
        opis_vat="Import usług w rejestrze VAT za 2026-10: K_25, VAT należny = naliczony 230.02 zł.",
    )
    surowe = json.loads(do_json(wartosc))
    assert surowe["v"]["netto_pln"] == {"$t": "decimal", "v": "1000.10"}
    assert surowe["v"]["opis_kosztu"] == "Koszt w KPiR: 1000.10 zł."
    assert surowe["v"]["eksport"] == [
        {"$t": "path_posix", "v": "/var/lib/eliczydlo/dane/eksport/kpir_2026.csv"}
    ]
    assert _identyczne(wartosc, z_json(do_json(wartosc)))

# ---------------------------------------------------------------------------
# Wartości proste: kwoty, daty, typy kontenerów
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "tekst",
    ["0", "0.10", "-0.00", "0.005", "1234567890123456789012345678901234567890.123456789", "100.00"],
)
def test_decimal_wraca_bez_utraty_groszy_i_wykladnika(tekst):
    oryginal = Decimal(tekst)
    odtworzony = _wokol(oryginal)
    assert type(odtworzony) is Decimal
    assert odtworzony.as_tuple() == oryginal.as_tuple()
    assert str(odtworzony) == tekst

@pytest.mark.parametrize(
    ("kwota", "na_drucie"),
    [
        (Decimal("1E+2"), "100"),
        (Decimal("1E-7"), "0.0000001"),
        (Decimal("0E-10"), "0.0000000000"),
        (Decimal("-1.5E-8"), "-0.000000015"),
    ],
)
def test_decimal_z_wykladnikiem_idzie_zapisem_pozycyjnym(kwota, na_drucie):
    assert zakoduj(kwota)["v"] == na_drucie
    odtworzony = _wokol(kwota)
    assert type(odtworzony) is Decimal and odtworzony == kwota

@pytest.mark.parametrize(
    "napis", ["1E+2", "1e2", "+1", " 1", "1 ", "1.", ".5", "١٢", "1_0", "--1", "", "0x10", "1,5", "NaN", "-Infinity"]
)
def test_kwota_na_drucie_musi_byc_dokladna_liczba_dziesietna(napis):
    with pytest.raises(KodekZdalnyError):
        odkoduj({"$t": "decimal", "v": napis})

def test_kwota_nigdy_nie_jest_liczba_json():
    wartosc = {"netto": Decimal("1000.10"), "lista": [Decimal("0.01")], "krotka": (Decimal("2.50"),)}
    tekst = do_json(wartosc)

    def zabron(liczba: str) -> None:
        raise AssertionError(f"liczba JSON w wiadomości: {liczba}")

    json.loads(tekst, parse_float=zabron, parse_int=zabron)
    assert '"1000.10"' in tekst and '"0.01"' in tekst and '"2.50"' in tekst

@pytest.mark.parametrize("wartosc", [1.5, 0.0, float("nan"), float("inf"), [1.25], {"k": 2.5}])
def test_float_jest_odmowa_po_stronie_nadawcy(wartosc):
    with pytest.raises(KodekZdalnyError, match="Decimal"):
        zakoduj(wartosc)

@pytest.mark.parametrize("wartosc", [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")])
def test_decimal_nieskonczony_jest_odmowa(wartosc):
    with pytest.raises(KodekZdalnyError):
        zakoduj(wartosc)

@pytest.mark.parametrize(
    "tekst",
    [
        "1.5",
        "[1.5]",
        '{"$t":"decimal","v":1.5}',
        "1e3",
        "NaN",
        "Infinity",
        "-Infinity",
        '{"a":1}',
        '{"$t":"decimal","v":"x"}',
        '{"$t":"decimal","v":"NaN"}',
        '{"$t":"decimal","v":"Infinity"}',
        '{"$t":"nieznany","v":1}',
        '{"$t":"decimal"}',
        '{"$t":"decimal","v":"1","x":2}',
        '{"$t":"date","v":"2026-03-02T00:00:00"}',
        '{"$t":"date","v":"20260302"}',
        '{"$t":"date","v":"2026-02-30"}',
        '{"$t":"datetime","v":"2026-03-02 10:15:00"}',
        '{"$t":"bytes","v":"!!!"}',
        '{"$t":"tuple","v":"abc"}',
        '{"$t":"dict","v":[[1]]}',
        '{"$t":"dict","v":[[[1],2]]}',
        '{"$t":"path_posix","v":5}',
        "{nie json",
    ],
)
def test_odmowy_po_stronie_odbiorcy(tekst):
    with pytest.raises(KodekZdalnyError):
        z_json(tekst)

def test_bool_i_int_nie_myla_sie_i_krotka_nie_staje_sie_lista():
    oryginal = [True, 1, False, 0, (1, 2), [1, 2], (), []]
    odtworzony = _wokol(oryginal)
    assert _identyczne(oryginal, odtworzony)
    assert odtworzony[0] is True and odtworzony[2] is False
    assert type(odtworzony[4]) is tuple and type(odtworzony[5]) is list

def test_slownik_zachowuje_typy_kluczy_i_kolejnosc():
    oryginal = {"2026-01": (1,), 2: "b", date(2026, 1, 2): None}
    odtworzony = _wokol(oryginal)
    assert _identyczne(oryginal, odtworzony)

def test_slownik_o_kluczu_znacznika_nie_jest_mylony_z_obiektem():
    oryginal = {"$t": "decimal", "v": "1"}
    odtworzony = _wokol(oryginal)
    assert odtworzony == oryginal and type(odtworzony["v"]) is str

def test_daty_i_czas_ze_strefa_wracaja_dokladnie():
    z_strefa = datetime(2026, 12, 2, 21, 15, 3, 123456, tzinfo=timezone(timedelta(hours=1)))
    bez_strefy = datetime(2026, 12, 2, 21, 15, 3)
    dzien = date(2026, 12, 2)
    for wartosc in (z_strefa, bez_strefy, dzien):
        odtworzony = _wokol(wartosc)
        assert type(odtworzony) is type(wartosc) and odtworzony == wartosc
    assert _wokol(z_strefa).utcoffset() == timedelta(hours=1)
    assert type(_wokol(dzien)) is date

def test_bajty_wracaja_bez_zmian_nawet_gdy_to_nie_utf8():
    oryginal = bytes(range(256)) + "łódź".encode("cp1250")
    assert _wokol(oryginal) == oryginal

def test_krotka_zaliczek_i_wynik_zestawu_wracaja_z_zagniezdzona_dataclassa():
    """Okno wysyła zaznaczone zaliczki jedną krotką id, a wynik niesie krotkę `WykonanaZaliczka`. Oba muszą wrócić
    po drodze zdalnej tym samym typem, inaczej okno dostanie listy albo słownika zamiast dataklasy."""
    from eliczydlo.uslugi.faktury import WykonanaZaliczka, WynikWykonaniaZaliczki

    wynik = WynikWykonaniaZaliczki(
        zaliczki=(WykonanaZaliczka(faktura_id=11, numer="ZAL/2026/1", kpir_wpis_id=3, netto=Decimal("500.00")),),
        netto=Decimal("500.00"),
        eksport=[],
    )
    odtworzony = _wokol(wynik)
    assert odtworzony == wynik
    assert type(odtworzony.zaliczki) is tuple and type(odtworzony.zaliczki[0]) is WykonanaZaliczka
    assert _wokol((11, 12)) == (11, 12) and type(_wokol((11, 12))) is tuple


def test_jedna_linia_json_i_polskie_znaki_bez_ucieczek():
    wartosc = "Zażółć\ngęślą\r\njaźń"
    tekst = do_json(wartosc)
    assert "\n" not in tekst and "\r" not in tekst
    assert "Zażółć" in tekst and "\\u" not in tekst
    assert _wokol(wartosc) == wartosc

def test_sqlite_row_idzie_jako_slownik():
    polaczenie = sqlite3.connect(":memory:")
    polaczenie.row_factory = sqlite3.Row
    wiersz = polaczenie.execute("SELECT 1 AS id, 'x' AS nazwa").fetchone()
    odtworzony = _wokol(wiersz)
    assert type(odtworzony) is dict and odtworzony == {"id": 1, "nazwa": "x"}

def test_sciezka_serwera_wraca_jako_path_na_posix_i_jako_czysta_sciezka_na_windows():
    tekst = "/var/lib/eliczydlo/20_BIEZACE/FV_2026_6.pdf"
    odtworzona = _wokol(Path(tekst))
    assert isinstance(odtworzona, Path) and odtworzona.as_posix() == tekst
    na_windows = kodek._sciezka_serwera(tekst, "nt")
    assert type(na_windows) is PurePosixPath and str(na_windows) == tekst
    na_linuxie = kodek._sciezka_serwera(tekst, "posix")
    assert isinstance(na_linuxie, Path) and str(na_linuxie) == tekst
    assert type(kodek._sciezka_windows(r"C:\dane\x.xml", "posix")) is PureWindowsPath
    assert _wokol(PureWindowsPath(r"C:\dane\x.xml")) == PureWindowsPath(r"C:\dane\x.xml")

@dataclass(frozen=True)
class _ObcaDataclassa:
    x: int

class _ObcaKlasa:
    pass

@pytest.mark.parametrize(
    "wartosc",
    [
        _ObcaDataclassa(1), _ObcaKlasa(), {1, 2}, {"12"}, frozenset({1}), frozenset({"12", 1}),
        frozenset({Decimal("1")}), frozenset({Path("x")}), 3 + 4j, object(), range(3), timedelta(1),
    ],
)
def test_typ_spoza_rejestru_jest_odmowa_nadawcy(wartosc):
    with pytest.raises(KodekZdalnyError):
        zakoduj(wartosc)

def test_zbior_napisow_idzie_jako_posortowana_lista_bez_powtorzen():
    assert zakoduj(frozenset({"12", "01"})) == {"$t": "frozenset", "v": ["01", "12"]}
    assert _identyczne(frozenset(), _wokol(frozenset()))
    assert _identyczne(frozenset({"12", "01"}), _wokol(frozenset({"12", "01"})))
    assert type(_wokol(frozenset({"12"}))) is frozenset

@pytest.mark.parametrize(
    "tekst",
    [
        '{"$t":"frozenset","v":"12"}',
        '{"$t":"frozenset","v":[1]}',
        '{"$t":"frozenset","v":["12","01"]}',
        '{"$t":"frozenset","v":["01","01"]}',
        '{"$t":"frozenset","v":[{"$t":"date","v":"2026-01-02"}]}',
    ],
)
def test_zly_zbior_napisow_jest_odmowa_odbiorcy(tekst):
    with pytest.raises(KodekZdalnyError):
        z_json(tekst)

def test_dataclassa_spoza_rejestru_w_wiadomosci_jest_odmowa_odbiorcy():
    obca = '{"$t":"dc","k":"os.system","v":{}}'
    with pytest.raises(KodekZdalnyError, match="rejestr"):
        z_json(obca)
    with pytest.raises(KodekZdalnyError):
        z_json('{"$t":"dc","k":"tests.test_zdalne_kodek._ObcaDataclassa","v":{"x":1}}')

def test_rozjazd_pol_dataclassy_jest_odmowa_a_nie_domyslna_wartoscia():
    nazwa = "eliczydlo.uslugi.ustawienia.DaneFirmy"
    klasa = _adnotacja(polecenia.pobierz_dane_firmy.__annotations__["return"], polecenia)
    pelne = json.loads(do_json(_fikcyjna_wartosc(klasa, polecenia)))
    del pelne["v"]["pkd"]
    with pytest.raises(KodekZdalnyError, match="DaneFirmy"):
        odkoduj(pelne)
    pelne = json.loads(do_json(_fikcyjna_wartosc(klasa, polecenia)))
    pelne["v"]["nowe_pole"] = "x"
    with pytest.raises(KodekZdalnyError, match=nazwa):
        odkoduj(pelne)

# ---------------------------------------------------------------------------
# Wyjątki
# ---------------------------------------------------------------------------

def _wyjatek_testowy(klasa: type[BaseException]) -> BaseException:
    """Instancja z fikcyjnymi argumentami konstruktora (z jego adnotacji)."""
    if "__init__" not in klasa.__dict__:
        return klasa("Komunikat testowy: brak danych")
    modul = sys.modules[klasa.__module__]
    podpis = inspect.signature(klasa.__init__)
    args, kwargs = [], {}
    for nazwa, parametr in list(podpis.parameters.items())[1:]:
        if parametr.kind is inspect.Parameter.VAR_POSITIONAL:
            args.append("Komunikat testowy: brak danych")
            continue
        if parametr.default is not inspect.Parameter.empty:
            continue
        wartosc = _fikcyjna_wartosc(parametr.annotation, modul, nazwa)
        if parametr.kind is inspect.Parameter.KEYWORD_ONLY:
            kwargs[nazwa] = wartosc
        else:
            args.append(wartosc)
    return klasa(*args, **kwargs)

def _wyjatki_do_testu() -> list[type[BaseException]]:
    return sorted(kodek.klasy_wyjatkow(), key=kodek.nazwa_typu)

@pytest.mark.parametrize("klasa", _wyjatki_do_testu(), ids=kodek.nazwa_typu)
def test_round_trip_kazdego_wyjatku_z_rejestru(klasa):
    oryginal = _wyjatek_testowy(klasa)
    oryginal.add_note("Plik zeznania zmieniono na .nieaktualny.")
    odtworzony = _wokol(oryginal)
    assert type(odtworzony) is klasa
    assert str(odtworzony) == str(oryginal)
    assert odtworzony.__notes__ == ["Plik zeznania zmieniono na .nieaktualny."]
    if "__init__" in klasa.__dict__ and not issubclass(klasa, httpx.HTTPError):
        assert _identyczne(vars(oryginal) | {"__notes__": None}, vars(odtworzony) | {"__notes__": None})

def test_kazda_klasa_wyjatku_sprawdzana_przez_isinstance_w_oknie_przechodzi_round_trip():
    wymagane = _wyjatki_isinstance_okna()
    assert wymagane
    for nazwa, klasa in wymagane.items():
        assert klasa in kodek.klasy_wyjatkow(), f"{nazwa} sprawdzana w oknie, brak w rejestrze"
        oryginal = _wyjatek_testowy(klasa)
        odtworzony = _wokol(oryginal)
        assert type(odtworzony) is klasa, nazwa
        assert isinstance(odtworzony, klasa) and str(odtworzony) == str(oryginal)

def _podklasy(korzen: type) -> set[type]:
    wynik = {korzen}
    for podklasa in korzen.__subclasses__():
        wynik |= _podklasy(podklasa)
    return wynik

# Wykonawca na serwerze woła adaptery z `klienci/`, więc do okna wracają
# tylko wyjątki domeny. Klasy z tych pakietów (np. `KonfiguracjaError`
# strony) nie przechodzą łączem; test ich nie ładuje i nie liczy, nawet gdy
# inny plik testów zaimportował je wcześniej w tym samym procesie.
_POZA_DOMENA = ("eliczydlo.gui", "eliczydlo.web", "eliczydlo.worker", "eliczydlo.proxy", "eliczydlo.__main__")

def _z_domeny(nazwa_modulu: str) -> bool:
    return nazwa_modulu.startswith("eliczydlo") and not nazwa_modulu.startswith(_POZA_DOMENA)

def _zaladuj_domene() -> None:
    for informacja in pkgutil.walk_packages(eliczydlo.__path__, "eliczydlo."):
        if not _z_domeny(informacja.name):
            continue
        importlib.import_module(informacja.name)

def test_podklasy_wyjatkow_z_okna_tez_sa_w_rejestrze():
    """Podklasa klasy sprawdzanej w oknie, której nie ma w rejestrze, wróciłaby
    jako `OdmowaZdalnaError` i ekran straciłby swoje `isinstance`."""
    _zaladuj_domene()
    rejestr = set(kodek.klasy_wyjatkow())
    for klasa in _wyjatki_isinstance_okna().values():
        for podklasa in _podklasy(klasa):
            if _z_domeny(podklasa.__module__):
                assert podklasa in rejestr, f"{kodek.nazwa_typu(podklasa)} pochodzi od {klasa.__name__}"

def test_wszystkie_klasy_httpx_z_rodziny_request_error_sa_w_rejestrze():
    rejestr = set(kodek.klasy_wyjatkow())
    for podklasa in _podklasy(httpx.RequestError):
        if podklasa.__module__.split(".")[0] == "httpx":
            assert podklasa in rejestr, kodek.nazwa_typu(podklasa)

def test_odmowy_domenowe_strony_sa_w_rejestrze():
    """`web/formaty.py` `ODMOWY_DOMENOWE`: to samo, co strona uznaje za odmowę
    z treścią dla człowieka (czytane z AST, bez importu FastAPI)."""
    plik = PAKIET / "web" / "formaty.py"
    drzewo = ast.parse(plik.read_text(encoding="utf-8"))
    importy = _importy(drzewo, "eliczydlo.web.formaty")
    krotka = next(
        w.value
        for w in ast.walk(drzewo)
        if isinstance(w, ast.AnnAssign)
        and isinstance(w.target, ast.Name)
        and w.target.id == "ODMOWY_DOMENOWE"
    )
    klasy = [_rozwiaz(_nazwa_pelna(e, importy)) for e in krotka.elts]
    assert len(klasy) >= 2 and all(isinstance(k, type) for k in klasy)
    assert set(klasy) <= set(kodek.klasy_wyjatkow())

class _ObcyBladError(RuntimeError):
    pass

@pytest.mark.parametrize(
    ("wyjatek", "typ", "tresc"),
    [
        (TypeError("zły typ argumentu"), "builtins.TypeError", "zły typ argumentu"),
        (KeyError("brak"), "builtins.KeyError", "'brak'"),
        (_ObcyBladError("obca odmowa"), kodek.nazwa_typu(_ObcyBladError), "obca odmowa"),
        (httpx.HTTPStatusError("503", request=httpx.Request("GET", "https://x.test"), response=httpx.Response(503)), "httpx.HTTPStatusError", "503"),
    ],
)
def test_klasa_spoza_rejestru_wraca_jako_odmowa_zdalna_z_nazwa_typu(wyjatek, typ, tresc):
    odtworzony = _wokol(wyjatek)
    assert type(odtworzony) is OdmowaZdalnaError
    assert isinstance(odtworzony, RuntimeError)
    assert odtworzony.typ == typ and odtworzony.tresc == tresc
    assert str(odtworzony) == f"{typ.rsplit('.', 1)[-1]}: {tresc}"

def test_odmowa_zdalna_przechodzi_przez_kodek_bez_podwojnego_opakowania():
    pierwsza = _wokol(TypeError("x"))
    druga = _wokol(pierwsza)
    assert type(druga) is OdmowaZdalnaError
    assert druga.typ == "builtins.TypeError" and druga.tresc == "x"
    assert str(druga) == str(pierwsza)

def test_klasa_z_rejestru_z_atrybutem_nie_do_przeslania_wraca_jako_odmowa_zdalna():

    wyjatek = _wyjatek_testowy(RozliczenieError)
    wyjatek.problemy = object()
    odtworzony = _wokol(wyjatek)
    assert type(odtworzony) is OdmowaZdalnaError
    assert odtworzony.typ == "eliczydlo.bledy.RozliczenieError"
    assert odtworzony.tresc == str(wyjatek)

def test_notatki_wyjatku_przechodza_dla_klasy_z_rejestru_i_spoza_niego():
    for wyjatek in (ValueError("a"), TypeError("b")):
        wyjatek.add_note("pierwsza")
        wyjatek.add_note("druga")
        assert _wokol(wyjatek).__notes__ == ["pierwsza", "druga"]

def test_wyjatek_w_wiadomosci_o_zlym_ksztalcie_jest_odmowa():
    dobry = zakoduj_wyjatek(ValueError("x"))
    for zepsuty in (
        {**dobry, "typ": 5},
        {**dobry, "notatki": "x"},
        {k: v for k, v in dobry.items() if k != "tresc"},
        {**dobry, "obce": 1},
    ):
        with pytest.raises(KodekZdalnyError):
            odkoduj_wyjatek(zepsuty)

def test_nieznany_typ_wyjatku_w_wiadomosci_to_odmowa_zdalna_a_nie_import():
    dane = {**zakoduj_wyjatek(ValueError("x")), "typ": "os.system", "tresc": "ls"}
    odtworzony = odkoduj_wyjatek(dane)
    assert type(odtworzony) is OdmowaZdalnaError and odtworzony.typ == "os.system"

@pytest.mark.parametrize("nazwa", ["__class__", "__foo__", "a b", "1x", ""])
def test_niedozwolone_nazwy_atrybutow_wyjatku_daja_odmowe_zdalna(nazwa):
    dane = zakoduj_wyjatek(ValueError("x"))
    dane["atrybuty"] = {nazwa: "z"}
    assert type(odkoduj_wyjatek(dane)) is OdmowaZdalnaError

def test_odtworzony_wyjatek_o_innej_tresci_niz_oryginal_to_odmowa_zdalna():
    dane = zakoduj_wyjatek(ValueError("x"))
    dane["tresc"] = "inna"
    odtworzony = odkoduj_wyjatek(dane)
    assert type(odtworzony) is OdmowaZdalnaError and odtworzony.tresc == "inna"

# ---------------------------------------------------------------------------
# Rozstrzygnięcie: wyjątki httpx z samego typu i komunikatu
# ---------------------------------------------------------------------------

def test_odmowa_zapisu_sytuacji_wraca_jako_ta_sama_klasa_z_kodem():
    """Odmowy zapisu sytuacji (`sytuacje.ktos_zdecydowal` i inne) są `BladProgramuError`, nie ogólną odmową zdalną:
    okno i serwer pokazują ten sam komunikat i odczytują ten sam kod."""
    from eliczydlo.bledy import BladProgramuError

    odtworzony = _wokol(BladProgramuError("Ktoś już zapisał decyzję w tej sprawie.", kod="sytuacje.ktos_zdecydowal"))

    assert type(odtworzony) is BladProgramuError
    assert str(odtworzony) == "Ktoś już zapisał decyzję w tej sprawie."
    assert odtworzony.kod == "sytuacje.ktos_zdecydowal"


def test_odmowa_waluty_zakupu_dociera_do_okna_z_polem_i_komunikatem():
    """Okno pokazuje odmowę dekretu w walucie obcej tak samo jak odmowę formularza:
    klasa wraca z polem `waluta` i komunikatem, a nie jako ogólna odmowa zdalna."""
    blad = BladFormularzaFakturyError("waluta", "faktura w walucie obcej nie jest obsługiwana")
    odtworzony = odkoduj_wyjatek(zakoduj_wyjatek(blad))
    assert type(odtworzony) is BladFormularzaFakturyError
    assert (odtworzony.pole, odtworzony.komunikat) == (
        "waluta",
        "faktura w walucie obcej nie jest obsługiwana",
    )


def test_httpx_transport_error_wraca_z_typu_i_komunikatu_bez_obiektu_request():
    zadanie = httpx.Request("POST", "https://ksef.example.test/api/online/Session/Send")
    oryginal = httpx.ReadTimeout("The read operation timed out", request=zadanie)
    odtworzony = _wokol(oryginal)
    assert type(odtworzony) is httpx.ReadTimeout
    assert isinstance(odtworzony, httpx.TransportError)
    assert isinstance(odtworzony, httpx.RequestError)
    assert str(odtworzony) == "The read operation timed out"
    # obiekt request nie przechodzi łączem; ekrany go nie czytają
    with pytest.raises(RuntimeError):
        odtworzony.request

def test_ekrany_rozpoznaja_zdalny_transport_error_tak_samo_jak_lokalny():
    """Dokładnie ten warunek sprawdzają kreator faktury, zakupy, JPK i wysyłki."""
    for klasa in (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError, httpx.ProxyError):
        odtworzony = _wokol(klasa("połączenie zerwane"))
        assert isinstance(odtworzony, httpx.TransportError)
        assert isinstance(odtworzony, httpx.RequestError)
        assert not isinstance(odtworzony, OdmowaZdalnaError)

def test_sqlite_bledy_z_ekranu_awaryjnego_zachowuja_klase():
    assert type(_wokol(sqlite3.OperationalError("database is locked"))) is sqlite3.OperationalError
    assert type(_wokol(sqlite3.DatabaseError("file is not a database"))) is sqlite3.DatabaseError
    assert type(_wokol(sqlite3.IntegrityError("x"))) is OdmowaZdalnaError

def test_rejestry_nie_maja_powtorzen_i_dataclassy_sa_dataclassami():
    assert len(kodek.klasy_danych()) == len(set(kodek.klasy_danych())) == len(kodek._DANE)
    assert len(kodek.klasy_wyjatkow()) == len(set(kodek.klasy_wyjatkow())) == len(kodek._WYJATKI)
    assert all(dataclasses.is_dataclass(k) for k in kodek.klasy_danych())


def test_skrot_rejestru_jest_krotki_szesnastkowy_i_zalezy_od_rejestru(monkeypatch):
    """Skrót to jedyne, co okno i serwer porównują przy `kopia` i `wykonaj`:
    ma być stały dla tej samej kompilacji, niezależny od kolejności wpisów
    i zmieniać się, gdy zmieni się wpis rejestru."""
    skrot = kodek.skrot_rejestru()
    assert len(skrot) == 12 and set(skrot) <= set("0123456789abcdef")
    assert kodek.skrot_rejestru() == skrot
    dane, wyjatki = kodek._DANE, kodek._WYJATKI
    monkeypatch.setattr(kodek, "_DANE", tuple(reversed(dane)))
    assert kodek.skrot_rejestru() == skrot
    monkeypatch.setattr(kodek, "_WYJATKI", (*wyjatki, ("builtins:KeyError", "atrybuty")))
    assert kodek.skrot_rejestru() != skrot
    monkeypatch.setattr(kodek, "_WYJATKI", wyjatki)
    _modul_z_klasa(monkeypatch, "eliczydlo_proba_rejestru", _KLASA_WYNIKU.format(pola="    pole: int = 0\n"))
    monkeypatch.setattr(kodek, "_DANE", (*dane, "eliczydlo_proba_rejestru:Wynik"))
    assert kodek.skrot_rejestru() != skrot


_KLASA_WYNIKU = "from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass Wynik:\n{pola}"


def _modul_z_klasa(monkeypatch, nazwa: str, zrodlo: str) -> None:
    """Moduł z dataclassem do rejestru kodeka, podstawiony w `sys.modules` tylko na czas testu."""
    modul = types.ModuleType(nazwa)
    monkeypatch.setitem(sys.modules, nazwa, modul)
    exec(compile(zrodlo, f"<{nazwa}>", "exec"), modul.__dict__)


def test_skrot_rejestru_zmienia_sie_z_polem_wyniku(monkeypatch):
    # Dopisane pole wyniku bez nowej klasy i bez nowej migracji to inna kompilacja: skrót ma to widzieć.
    monkeypatch.setattr(kodek, "_DANE", (*kodek._DANE, "eliczydlo_proba_pola:Wynik"))
    _modul_z_klasa(monkeypatch, "eliczydlo_proba_pola", _KLASA_WYNIKU.format(pola="    kwota: int = 0\n"))
    skrot = kodek.skrot_rejestru()
    _modul_z_klasa(
        monkeypatch,
        "eliczydlo_proba_pola",
        _KLASA_WYNIKU.format(pola="    kwota: int = 0\n    dodatkowe: int = 0\n"),
    )
    assert kodek.skrot_rejestru() != skrot


def test_skrot_rejestru_zmienia_sie_z_sygnatura_adaptera(monkeypatch):
    # Wykonawca wiąże argumenty adaptera po jego sygnaturze, więc zmiana parametru to inny kodek.
    skrot = kodek.skrot_rejestru()

    def pobierz_skrzynke_pracy(cfg, conn, okres, *, kontekst, nowy=None):
        return None

    monkeypatch.setattr(polecenia, "pobierz_skrzynke_pracy", pobierz_skrzynke_pracy)
    assert kodek.skrot_rejestru() != skrot


def test_pola_sytuacji_przechodza_przez_kodek():
    """Pola dopisane do wyników sytuacji (`Wykryte.zastrzezenie`, `WidokKarty.sygnal_brak`) jadą łączem jak pozostałe:
    po zakodowaniu i odtworzeniu są równe oryginałowi, a wartość nie znika po drodze."""
    from eliczydlo.uslugi.sytuacje import silnik

    wykryte = silnik.Wykryte(
        na_dzien=date(2026, 12, 23), wiersze=(), na_miesiac=(), pozostalo=0, nie_sprawdzono=(),
        zastrzezenie="Zastrzeżenie testowe.",
    )
    assert _wokol(wykryte) == wykryte
    assert _wokol(wykryte).zastrzezenie == "Zastrzeżenie testowe."

    widok = silnik.WidokKarty(
        kod="B01", klucz="zgloszona:2026-12-23", tytul="Test", najpierw="", do_kiedy="", ile="", sytuacja="",
        pytania=(), do_policzenia=(), do_ustalenia=(), wyjscia=(), wstrzymane=(), liczby=(), poza_skala=(),
        mity=(), kiedy_do_doradcy="", wazna=True, sygnal_brak=True, komunikat="Brak.", zastrzezenie="Z.",
        stan_prawny_na=date(2026, 12, 28), kod_stanu="{}", stan_kodu="{}",
    )
    odtworzony = _wokol(widok)
    assert odtworzony == widok
    assert odtworzony.sygnal_brak is True


def test_wynik_cofniecia_wykonania_zaliczki_przechodzi_przez_kodek_w_obie_strony():
    """Cofnięcie wykonania zaliczki idzie łączem: wynik `WynikCofnieciaWykonania` (z listą `Path` w `eksport`) i podgląd
    `PodgladCofniecia` (kwota `Decimal` ujemna, data) po zakodowaniu i odtworzeniu są tej samej klasy i równe oryginałowi.
    Przed poprawką oba typy nie są w rejestrze `_DANE`, więc `zakoduj` odmawia kodem `kodek.typ_nieobslugiwany`
    ("nie jest w rejestrze kodeka zdalnego; dopisz go do _DANE") i test pada na pierwszym `_wokol`."""
    from decimal import Decimal as D

    from eliczydlo.uslugi import faktury as uslugi_faktury

    wynik = uslugi_faktury.WynikCofnieciaWykonania(
        faktura_id=7,
        numer="ZAL/2026/1",
        kpir_wpis_id=12,
        netto=D("-1000.00"),
        miesiac="2026-08",
        eksport=[Path("dane/eksport/kpir-2026.csv")],
    )
    podglad = uslugi_faktury.PodgladCofniecia(
        faktura_id=7,
        numer="ZAL/2026/1",
        netto=D("1000.00"),
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 26),
    )

    for oryginal in (wynik, podglad):
        odtworzony = _wokol(oryginal)
        assert type(odtworzony) is type(oryginal)
        assert _identyczne(odtworzony, oryginal)
        assert odtworzony.netto == oryginal.netto


def test_lista_do_zaplaty_przechodzi_lacze_z_faktura_i_obowiazkiem_108g():
    """`pobierz_do_zaplaty` oddaje `PlatnoscDoZaplaty` z `FakturaDoSprawdzenia`, `Obowiazek108g` i `TytulZbiorczy`
    w polach. Okno połączone z serwerem dostaje tę listę łączem, więc każdy z tych typów musi być w rejestrze kodeka.
    Dziś te typy nie mają wpisu w `_DANE` i wynik nie daje się zakodować (`kodek.typ_nieobslugiwany`)."""
    from decimal import Decimal

    from eliczydlo.bank.dopasowanie import Obowiazek108g
    from eliczydlo.uslugi.kontrahenci import FakturaDoSprawdzenia, PlatnoscDoZaplaty

    faktura = FakturaDoSprawdzenia(
        faktura_zakupu_id=7,
        numer_faktury="FV/1/2026",
        sprzedawca_nip="1111111111",
        sprzedawca_nazwa="Dostawca testowy",
        brutto=Decimal("1230.00"),
        data_wystawienia="2026-12-10",
        waluta="PLN",
        brutto_pln=Decimal("1230.00"),
        nr_ksef="KSEF-TESTOWY-1",
    )
    wynik = PlatnoscDoZaplaty(
        faktura=faktura,
        tytul_przelewu="KSEF-TESTOWY-1",
        komunikat_mpp=None,
        obowiazek_108g=Obowiazek108g("nie", "przepis obowiązuje od 1.01.2027, a płatność jest wcześniejsza"),
    )
    assert kodek.z_json(kodek.do_json({"wynik": (wynik,)}))["wynik"] == (wynik,)



def test_przerwana_dosylka_przenosi_przyczyne_przez_lacze():
    """Dosyłka przerwana po pierwszej wysyłce: `DosylkaPrzerwanaError` trafia do okna po kodeku jako ta sama klasa,
    z zachowanymi `pozycje` i treścią. Przyczyna (`from blad`) nie jest atrybutem wyjątku, więc przechodzi przez treść
    (`_tresc_przerwanej_dosylki`: nazwa i treść przyczyny). Przyczyna to `httpx.ConnectTimeout` z treścią „Przekroczono
    czas”. Ręcznie: zero pozycji, treść zawiera „Dosyłka przerwana” i „Przekroczono czas”. Na starym kodzie test pada
    na wartości fikcyjnej `Exception` w adnotacji konstruktora."""
    from eliczydlo.uslugi.ksef import DosylkaPrzerwanaError

    przyczyna = httpx.ConnectTimeout("Przekroczono czas")
    oryginal = DosylkaPrzerwanaError([], przyczyna, None)

    odtworzony = _wokol(oryginal)

    assert type(odtworzony) is DosylkaPrzerwanaError
    assert odtworzony.pozycje == []
    assert str(odtworzony) == str(oryginal)
    assert "Dosyłka przerwana" in str(odtworzony)
    assert "Przekroczono czas" in str(odtworzony)
