"""Zamienia wynik badania karty (`<kod>.json`) na plik TOML wydania: eliczydlo/podatki/karty/<kod>.toml.

    python3 scripts/zamien_karty.py --zrodlo KATALOG --kody B01,A03 [--pamiec KATALOG]

Każdy kod czyta obowiązkową nakładkę scripts/karty_nakladki/<KOD>.toml, w której człowiek
nadaje wyjściom fakty, pytania, liczenia i kroki. Cytaty z podstaw sprawdza w tekście aktu
z ELI: cytat, którego nie ma, wstrzymuje tylko swoje wyjście. Karta, której zamiana albo
kontrola się nie powiodła, nie zapisuje pliku, a jej stary plik z wyniku znika; reszta partii idzie dalej. Na końcu indeks.json
z wszystkich kart w katalogu wyjściowym. Kod wyjścia 1, gdy choć jedna karta nie przeszła.

Skrypt pobiera ustawy z ELI, więc działa tylko u wykonawcy, nie w testach i nie w programie.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import sprawdz_przepisy as sp  # noqa: E402
from _czujka import Pobieracz  # noqa: E402
from eliczydlo.podatki import karty_sytuacji as ks  # noqa: E402

KARTY_WYNIK = HERE.parent / "eliczydlo" / "podatki" / "karty"
NAKLADKI = HERE / "karty_nakladki"
KARTY_AKTOW = HERE / "karty_akty.toml"

NAKLADKA_POLA = frozenset(
    {
        "formy",
        "vat",
        "rodzaj",
        "przykrywa",
        "slowa",
        "skrot_listy",
        "sytuacja",
        "okno_czasu",
        "wazna_do_najpozniej",
        "najpierw",
        "pytanie",
        "warunek",
        "warunek_dodatkowy",
        "licz",
        "krok",
    }
)
WYMAGANE_W_NAKLADCE = ("formy", "vat", "rodzaj", "skrot_listy", "przykrywa", "slowa", "najpierw")
WYMAGANE_W_NAKLADCE_NAJPIERW = ("tekst", "do_kiedy", "ile", "tekst_bez_kwoty", "ile_bez_kwoty", "podstawa")
WYMAGANE_W_JSON = ("tytul", "sytuacja", "okno_czasu", "poza_skala", "mity", "kiedy_do_doradcy", "warianty")
PEWNOSCI = ("PRZEPIS_WPROST", "UTRWALONA_LINIA", "SPORNE", "BRAK_ZAKAZU", "RYZYKOWNE")
STRONY = ("za", "przeciw", "neutralne")
OCENY = ("program", "czlowiek", "urzad")
RODZAJE_PYTAN = ("wybor", "data", "kwota")
ADRES_BAZA = "BAZA LOKALNA"
WSTRZYMANE = "Wstrzymane: nie potwierdziliśmy cytatu z {jednostka} w tekście aktu."
#: Wynik zależny od urzędu, organu, sądu, ZUS, kontroli albo decyzji dostaje warunek dla urzędu.
URZAD = re.compile(r"urz|organ|sąd|ZUS|kontrol|decyzj", re.IGNORECASE)
#: Pozycja aktu w napisie nazwy: „DU 2026 poz. 1213”, „Dz.U. 2026 poz. 622”, „MP 2026 poz. 1”.
POZYCJA = re.compile(r"(Dz\.\s*U\.|DU|MP)\s+(\d{4})\s+poz\.\s*(\d+)")
# Dozwolone klucze tabel nakładki. Klucz spoza listy to błąd, a nie cicha dowolność.
POLA_NAJPIERW = frozenset({"tekst", "do_kiedy", "ile", "tekst_bez_kwoty", "ile_bez_kwoty", "podstawa"})
POLA_PODSTAWY_NAJPIERW = frozenset({"akt", "jednostka", "cytat"})
POLA_PYTANIA = frozenset({"fakt", "tresc", "typ", "odpowiedzi", "po_co"})
POLA_WARUNKU = frozenset({"wyjscie", "numer", "fakt", "rowne", "ocenia"})
POLA_WARUNKU_DODATKOWEGO = frozenset({"wyjscie", "tekst", "fakt", "rowne", "ocenia"})
POLA_KROKU = frozenset({"wyjscie", "numer", "operacja", "dane"})
POLA_LICZ = frozenset({"numer", "etykieta", "nazwa", "rodzaj", "parametry", "wzor", "dane"})


class BladKarty(Exception):
    """Karta nie przechodzi zamiany. Komunikat zaczyna się od kodu karty."""


@dataclass(frozen=True)
class WynikCytatu:
    znaleziony: bool
    wycinana: bool
    skrot: str


def _porownaj(tekst: str) -> str:
    """Tekst bez znaków innych niż litery i cyfry, małymi literami: spacje i interpunkcja z PDF nie liczą się."""
    return "".join(znak for znak in tekst if znak.isalnum()).lower()


def sprawdz_cytat(cytat: str, jednostka: str, tekst: str, nowelizacje: Sequence[str] = ()) -> WynikCytatu:
    """Szuka cytatu najpierw w jednostce, potem w całym akcie, potem w nowelizacjach po tekście jednolitym.

    Tylko trafienie w jednostce daje `wycinana = True` i skrót brzmienia. Jednostka, której
    nie da się wyciąć (np. „objaśnienie 21”), daje wyszukiwanie w całym akcie bez skrótu.
    """
    szukany = _porownaj(cytat)
    if sp.JEDNOSTKA.match(jednostka) is not None:
        fragment = sp.wytnij_jednostke(tekst, jednostka)
        if fragment is not None and szukany in _porownaj(fragment):
            return WynikCytatu(True, True, sp.skrot_brzmienia(fragment)[:12])
    if szukany in _porownaj(tekst):
        return WynikCytatu(True, False, "")
    if any(szukany in _porownaj(nowelizacja) for nowelizacja in nowelizacje):
        return WynikCytatu(True, False, "")
    return WynikCytatu(False, False, "")


class CzytnikAktow:
    """Tekst aktów z ELI i rozpoznawanie nazw aktów z kart po identyfikatorze ELI."""

    def __init__(self, pobierz_: Pobieracz, znane: Mapping[str, str]) -> None:
        self.pobierz = pobierz_
        self.znane = dict(znane)
        self._teksty: dict[str, tuple[str, tuple[str, ...]]] = {}

    def rozpoznaj(self, napis: str, kod: str, w_karcie: dict[str, str]) -> str:
        """Identyfikator ELI dla napisu z karty.

        Napis z pozycją („KKS, Dz.U. 2025 poz. 633”) daje akt, a gdy jego metadane mają odnośnik
        „Tekst jednolity dla aktu”, akt bazowy. Nazwa użyta z pozycją zostaje w `w_karcie`,
        więc dalej wystarcza sama nazwa. Potem sprawdza `karty_akty.toml`.
        """
        dopasowanie = POZYCJA.search(napis)
        if dopasowanie is not None:
            nazwa = napis[: dopasowanie.start()].strip(" ,")
            prefiks = "MP" if dopasowanie[1] == "MP" else "DU"
            eli = self._tekst_jednolity(f"{prefiks}/{dopasowanie[2]}/{dopasowanie[3]}")
            if nazwa:
                w_karcie[nazwa] = eli
            return eli
        if napis in w_karcie:
            return w_karcie[napis]
        if napis in self.znane:
            return self.znane[napis]
        raise BladKarty(f"{kod}: nieznany akt „{napis}”, dopisz go do karty_akty.toml")

    def _tekst_jednolity(self, eli: str) -> str:
        odnosniki = sp._odnosniki(sp._metadane(self.pobierz, eli), sp.TEKST_JEDNOLITY)
        return odnosniki[0] if odnosniki else eli

    def tekst(self, eli: str) -> tuple[str, tuple[str, ...]]:
        """Tekst bieżącego tekstu jednolitego aktu i identyfikatory nowelizacji po nim."""
        if eli not in self._teksty:
            tekst_jednolity, nowelizacje = sp.biezacy_tekst(self.pobierz, eli)
            self._teksty[eli] = (sp.tekst_aktu(self.pobierz, tekst_jednolity), tuple(nowelizacje))
        return self._teksty[eli]

    def tekst_aktu(self, eli: str) -> str:
        return sp.tekst_aktu(self.pobierz, eli)


def _z_pamiecia(pobierz_: Pobieracz, katalog: Path | None) -> Pobieracz:
    """Pamięć PDF-ów ustaw w katalogu, żeby kolejny bieg nie pobierał tego samego tekstu."""
    if katalog is None:
        return pobierz_
    katalog.mkdir(parents=True, exist_ok=True)

    def z_pamiecia(adres: str) -> bytes:
        if not adres.endswith("text.pdf"):
            return pobierz_(adres)
        plik = katalog / f"{hashlib.sha256(adres.encode('utf-8')).hexdigest()}.pdf"
        if not plik.is_file():
            plik.write_bytes(pobierz_(adres))
        return plik.read_bytes()

    return z_pamiecia


def _jest_tabela(wartosc: Any) -> bool:
    return isinstance(wartosc, dict) or (
        isinstance(wartosc, list) and bool(wartosc) and all(isinstance(element, dict) for element in wartosc)
    )


def _klucz_toml(klucz: str) -> str:
    return klucz if re.fullmatch(r"[A-Za-z0-9_-]+", klucz) else json.dumps(klucz, ensure_ascii=False)


def _wartosc_toml(wartosc: Any) -> str:
    if isinstance(wartosc, bool):
        return "true" if wartosc else "false"
    if isinstance(wartosc, int):
        return str(wartosc)
    if isinstance(wartosc, date):
        return wartosc.isoformat()
    if isinstance(wartosc, str):
        # Napis zapisany tak jak JSON: polskie litery zostają czytelne, a ucieczki są zgodne z TOML.
        return json.dumps(wartosc, ensure_ascii=False)
    if isinstance(wartosc, list):
        return "[" + ", ".join(_wartosc_toml(element) for element in wartosc) + "]"
    raise BladKarty(f"nie da się zapisać w TOML wartości {wartosc!r}")


def _pisz_tabele(sciezka: list[str], tabela: Mapping[str, Any], linie: list[str]) -> None:
    for klucz, wartosc in tabela.items():
        if not _jest_tabela(wartosc):
            linie.append(f"{_klucz_toml(klucz)} = {_wartosc_toml(wartosc)}")
    for klucz, wartosc in tabela.items():
        if not _jest_tabela(wartosc):
            continue
        nazwa = [*sciezka, _klucz_toml(klucz)]
        if isinstance(wartosc, dict):
            linie.extend(["", f"[{'.'.join(nazwa)}]"])
            _pisz_tabele(nazwa, wartosc, linie)
        else:
            for element in wartosc:
                linie.extend(["", f"[[{'.'.join(nazwa)}]]"])
                _pisz_tabele(nazwa, element, linie)


def toml_tekst(dane: dict[str, Any]) -> str:
    """Zapis TOML karty. Po zapisie odczytuje go `tomllib` i porównuje z danymi; różnica to błąd karty."""
    kod = str(dane.get("kod", "?"))
    linie: list[str] = []
    _pisz_tabele([], dane, linie)
    tekst = "\n".join(linie).lstrip("\n") + "\n"
    try:
        odczyt = tomllib.loads(tekst)
    except tomllib.TOMLDecodeError as blad:
        raise BladKarty(f"{kod}: zapis TOML nie przechodzi odczytu: {blad}") from blad
    if odczyt != dane:
        raise BladKarty(f"{kod}: zapis TOML różni się od danych")
    return tekst


def _kontrola_programu(karta: dict[str, Any]) -> tuple[str, ...]:
    """Czyta kartę tak, jak program (`karty_sytuacji.wczytaj`), i zwraca jej błędy."""
    with tempfile.TemporaryDirectory() as katalog:
        plik = Path(katalog) / f"{karta['kod']}.toml"
        plik.write_text(toml_tekst(karta), encoding="utf-8", newline="\n")
        try:
            gotowa = ks.wczytaj(plik)
        except ks.NieprawidloweDaneError as blad:
            raise BladKarty(str(blad)) from blad
    return ks.bledy_karty(gotowa, fakty=ks.FAKTY_PROGRAMU, rodzaje_liczen=ks.RODZAJE_LICZEN)


def _lista(obiekt: Mapping[str, Any], kod: str, pole: str) -> list[Any]:
    wartosc = obiekt.get(pole, [])
    if not isinstance(wartosc, list):
        raise BladKarty(f"{kod}: pole {pole} ma być listą")
    return wartosc


def _wymagany(obiekt: Mapping[str, Any], kod: str, pole: str, zrodlo: str) -> Any:
    if pole not in obiekt:
        raise BladKarty(f"{kod}: {zrodlo} nie ma pola {pole}")
    return obiekt[pole]


def _pary(tabela: Mapping[str, Any]) -> list[list[str]]:
    return [[str(klucz), str(wartosc)] for klucz, wartosc in tabela.items()]


def _data(wartosc: Any, kod: str, pole: str) -> date:
    if isinstance(wartosc, date):
        return wartosc
    try:
        return date.fromisoformat(str(wartosc))
    except ValueError as blad:
        raise BladKarty(f"{kod}, pole {pole}: „{wartosc}” nie jest datą RRRR-MM-DD") from blad


def _bez_roku(kod: str, pole: str, tekst: str) -> None:
    """Data bez roku w polu, które czyta człowiek jako termin, to błąd: rok albo {termin}."""
    for dopasowanie in ks._DATA_BEZ_ROKU.finditer(tekst):
        raise BladKarty(f"{kod}, pole {pole}: data bez roku ({dopasowanie.group(0)}); podaj rok albo {{termin}}")


def _wpisy(kod: str, tabela: Mapping[str, Any], nazwa: str, dozwolone: frozenset[str]) -> list[Any]:
    """Tablica tabel z nakładki (`[[nazwa]]`): każdy wpis to tabela o kluczach z listy dozwolonych."""
    wpisy = _lista(tabela, kod, nazwa)
    for wpis in wpisy:
        if not isinstance(wpis, dict):
            raise BladKarty(f"{kod}: wpis {nazwa} nie jest tabelą")
        for klucz in wpis:
            if klucz not in dozwolone:
                raise BladKarty(f"{kod}: {nazwa} ma nieznane pole {klucz}")
    return wpisy


def _sprawdz_nakladke(kod: str, nakladka: Mapping[str, Any]) -> None:
    for pole in nakladka:
        if pole not in NAKLADKA_POLA:
            raise BladKarty(f"{kod}: nakładka ma nieznane pole {pole}")
    for pole in WYMAGANE_W_NAKLADCE:
        if pole not in nakladka:
            raise BladKarty(f"{kod}: nakładka nie ma pola {pole}")
    najpierw = nakladka["najpierw"]
    if not isinstance(najpierw, dict):
        raise BladKarty(f"{kod}: najpierw nie jest tabelą")
    for klucz in najpierw:
        if klucz not in POLA_NAJPIERW:
            raise BladKarty(f"{kod}: najpierw ma nieznane pole {klucz}")
    for pole in WYMAGANE_W_NAKLADCE_NAJPIERW:
        if pole not in najpierw:
            raise BladKarty(f"{kod}: nakładka nie ma pola najpierw.{pole}")
    _wpisy(kod, najpierw, "podstawa", POLA_PODSTAWY_NAJPIERW)
    _wpisy(kod, nakladka, "pytanie", POLA_PYTANIA)
    _wpisy(kod, nakladka, "warunek", POLA_WARUNKU)
    _wpisy(kod, nakladka, "warunek_dodatkowy", POLA_WARUNKU_DODATKOWEGO)
    _wpisy(kod, nakladka, "krok", POLA_KROKU)
    _wpisy(kod, nakladka, "licz", POLA_LICZ)


def _sprawdz_uzycie(kod: str, nakladka: Mapping[str, Any], dane: Mapping[str, Any]) -> None:
    """Każdy wpis nakładki o warunku albo kroku ma swój element w JSON; inaczej wpis zniknąłby bez śladu."""
    warianty = _lista(dane, kod, "warianty")
    for pole, lista_json in (("warunek", "warunki"), ("krok", "kroki")):
        for wpis in _lista(nakladka, kod, pole):
            nr = wpis.get("wyjscie")
            if not isinstance(nr, int) or not 1 <= nr <= len(warianty):
                raise BladKarty(f"{kod}: wpis {pole} ma wyjscie {nr}, a karta ma {len(warianty)} wyjść")
            numer = wpis.get("numer")
            if not isinstance(numer, int) or not 1 <= numer <= len(_lista(warianty[nr - 1], kod, lista_json)):
                raise BladKarty(f"{kod} wyjście {nr}: wpis {pole} nr {numer} nie ma odpowiadającego elementu w JSON")
    for wpis in _lista(nakladka, kod, "warunek_dodatkowy"):
        nr = wpis.get("wyjscie")
        if not isinstance(nr, int) or not 1 <= nr <= len(warianty):
            raise BladKarty(f"{kod}: wpis warunek_dodatkowy ma wyjscie {nr}, a karta ma {len(warianty)} wyjść")


def _podstawa(
    kod: str,
    miejsce: str,
    akt: str,
    jednostka: str,
    cytat: str,
    akty: CzytnikAktow,
    w_karcie: dict[str, str],
    raport: list[str],
) -> tuple[dict[str, Any], bool]:
    """Podstawa karty i to, czy cytat stoi w tekście aktu. Uwagi o cytacie i nowelizacjach trafiają do raportu."""
    eli = akty.rozpoznaj(akt, kod, w_karcie)
    tekst, nowelizacje = akty.tekst(eli)
    wynik = sprawdz_cytat(cytat, jednostka, tekst, [akty.tekst_aktu(n) for n in nowelizacje])
    if wynik.znaleziony and not wynik.wycinana and sp.JEDNOSTKA.match(jednostka) is not None:
        raport.append(f"{kod} {miejsce}: cytat z {jednostka} nie stoi w tej jednostce albo jej nie da się wyciąć; w akcie jest, skrót brzmienia pusty")
    if nowelizacje:
        raport.append(f"{kod} {miejsce}: po tekście jednolitym {eli} są nowelizacje {', '.join(nowelizacje)}; sprawdź, czy zmieniły {jednostka}")
    podstawa = {"eli": eli, "jednostka": jednostka, "cytat": cytat, "skrot": wynik.skrot, "wycinana": wynik.wycinana}
    return podstawa, wynik.znaleziony


def _trzy_czesci(kod: str, miejsce: str, tekst: str) -> tuple[str, str, str]:
    czesci = [czesc.strip() for czesc in tekst.split(" | ")]
    if len(czesci) != 3:
        raise BladKarty(f"{kod} {miejsce}: podstawa ma {len(czesci)} części zamiast 3: {tekst}")
    return czesci[0], czesci[1], czesci[2]


def _rozstrzygniecie(kod: str, nr: int, tekst: str) -> dict[str, str]:
    czesci = [czesc.strip() for czesc in tekst.split(" | ")]
    if len(czesci) != 6:
        raise BladKarty(f"{kod} wyjście {nr}: rozstrzygnięcie ma {len(czesci)} części zamiast 6: {tekst}")
    sygnatura, data, strona, teza, adres, rodzaj = czesci
    if strona not in STRONY:
        raise BladKarty(f"{kod} wyjście {nr}: strona „{strona}” spoza za, przeciw, neutralne")
    _data(data, kod, f"wyjście {nr}.rozstrzygniecie")
    return {
        "sygnatura": sygnatura,
        "data": data,
        "strona": strona,
        "teza": teza,
        "adres": "" if adres == ADRES_BAZA else adres,
        "rodzaj": rodzaj,
    }


def _warunek(kod: str, nr: int, tekst: str, wpis: Mapping[str, Any]) -> dict[str, Any]:
    ocenia = str(_wymagany(wpis, kod, "ocenia", f"warunek wyjścia {nr}"))
    if ocenia not in OCENY:
        raise BladKarty(f"{kod} wyjście {nr}: ocena „{ocenia}” nieznana")
    return {
        "tekst": tekst,
        "fakt": str(_wymagany(wpis, kod, "fakt", f"warunek wyjścia {nr}")),
        "rowne": [str(x) for x in _lista(wpis, kod, "rowne")],
        "ocenia": ocenia,
    }


def _pytanie(kod: str, wpis: Mapping[str, Any]) -> dict[str, Any]:
    fakt = str(_wymagany(wpis, kod, "fakt", "pytanie"))
    typ = str(_wymagany(wpis, kod, "typ", f"pytanie {fakt}"))
    if typ not in RODZAJE_PYTAN:
        raise BladKarty(f"{kod}: pytanie {fakt} ma typ „{typ}” spoza wybor, data, kwota")
    odpowiedzi = []
    for para in _lista(wpis, kod, "odpowiedzi"):
        if not isinstance(para, list) or len(para) != 2:
            raise BladKarty(f"{kod}: odpowiedź pytania {fakt} ma być parą [kod, etykieta]")
        odpowiedzi.append([str(para[0]), str(para[1])])
    return {
        "fakt": fakt,
        "tresc": str(_wymagany(wpis, kod, "tresc", f"pytanie {fakt}")),
        "typ": typ,
        "odpowiedzi": odpowiedzi,
        "po_co": str(_wymagany(wpis, kod, "po_co", f"pytanie {fakt}")),
    }


def _wyjscie(
    kod: str,
    nr: int,
    wariant: Mapping[str, Any],
    nakladka: Mapping[str, Any],
    akty: CzytnikAktow,
    w_karcie: dict[str, str],
    raport: list[str],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Wyjście z wariantu i pytania dla warunków, które nakładka nie opisuje."""
    kl = kod.lower()
    warunki: list[dict[str, Any]] = []
    pytania: list[dict[str, Any]] = []
    wpisy_warunkow = [w for w in _lista(nakladka, kod, "warunek") if w.get("wyjscie") == nr]

    for i, tekst in enumerate(_lista(wariant, kod, "warunki"), start=1):
        wpis = next((w for w in wpisy_warunkow if w.get("numer") == i), None)
        if wpis is not None:
            warunki.append(_warunek(kod, nr, str(tekst), wpis))
            continue
        fakt = f"{kl}.w{nr}.{i}"
        warunki.append({"tekst": str(tekst), "fakt": fakt, "rowne": ["tak"], "ocenia": "czlowiek"})
        pytania.append(
            {
                "fakt": fakt,
                "tresc": f"Czy to się zgadza: {tekst}",
                "typ": "wybor",
                "odpowiedzi": [["tak", "Tak"], ["nie", "Nie"]],
                "po_co": "",
            }
        )

    zalezy = str(_wymagany(wariant, kod, "wynik_zalezy_od", f"wariant {nr}"))
    if zalezy != "NIC" and URZAD.search(zalezy):
        warunki.append({"tekst": zalezy, "fakt": f"{kl}.w{nr}.urzad", "rowne": ["tak"], "ocenia": "urzad"})
    for wpis in _lista(nakladka, kod, "warunek_dodatkowy"):
        if wpis.get("wyjscie") == nr:
            tekst = str(_wymagany(wpis, kod, "tekst", f"warunek_dodatkowy wyjścia {nr}"))
            warunki.append(_warunek(kod, nr, tekst, wpis))

    kroki: list[dict[str, Any]] = []
    for i, tekst in enumerate(_lista(wariant, kod, "kroki"), start=1):
        krok: dict[str, Any] = {"tekst": str(tekst), "dane": []}
        for wpis in _lista(nakladka, kod, "krok"):
            if wpis.get("wyjscie") == nr and wpis.get("numer") == i:
                if "operacja" in wpis:
                    krok["operacja"] = str(wpis["operacja"])
                krok["dane"] = _pary(wpis.get("dane", {}))
        kroki.append(krok)

    podstawy: list[dict[str, Any]] = []
    wstrzymane = ""
    for tekst in _lista(wariant, kod, "podstawy"):
        akt, jednostka, cytat = _trzy_czesci(kod, f"wyjście {nr}", str(tekst))
        podstawa, znaleziony = _podstawa(kod, f"wyjście {nr}", akt, jednostka, cytat, akty, w_karcie, raport)
        podstawy.append(podstawa)
        if not znaleziony:
            raport.append(f"{kod} wyjście {nr}: cytat z {jednostka} nie stoi w tekście aktu: „{cytat}”")
            wstrzymane = wstrzymane or WSTRZYMANE.format(jednostka=jednostka)

    pewnosc = str(_wymagany(wariant, kod, "pewnosc", f"wariant {nr}"))
    if pewnosc not in PEWNOSCI:
        raise BladKarty(f"{kod} wyjście {nr}: pewność „{pewnosc}” nieznana")

    wyjscie: dict[str, Any] = {
        "kod": f"w{nr}",
        "nazwa": str(_wymagany(wariant, kod, "nazwa", f"wariant {nr}")),
        "warunki": warunki,
        "kroki": kroki,
        "do_kiedy": str(_wymagany(wariant, kod, "do_kiedy", f"wariant {nr}")),
        "co_zamyka": str(_wymagany(wariant, kod, "co_zamyka", f"wariant {nr}")),
        "koszt": str(_wymagany(wariant, kod, "koszt_i_zysk", f"wariant {nr}")),
        "ryzyko": str(_wymagany(wariant, kod, "ryzyko", f"wariant {nr}")),
        "pewnosc": pewnosc,
        "zalezy_od": zalezy,
        "ochrona": str(_wymagany(wariant, kod, "ochrona", f"wariant {nr}")),
        "skutek_w_ksiegach": str(_wymagany(wariant, kod, "skutek_w_ksiegach", f"wariant {nr}")),
        "operacja_w_programie": str(_wymagany(wariant, kod, "operacja_w_programie", f"wariant {nr}")),
        "dowody": [[f"d{i}", str(tekst)] for i, tekst in enumerate(_lista(wariant, kod, "dowody"), start=1)],
        "podstawy": podstawy,
        "rozstrzygniecia": [_rozstrzygniecie(kod, nr, str(t)) for t in _lista(wariant, kod, "rozstrzygniecia")],
        "wstrzymane": wstrzymane,
    }
    return wyjscie, pytania


def _liczenia(kod: str, dane: Mapping[str, Any], nakladka: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Każde wyliczenie z JSON staje się liczeniem; nakładka nadaje mu nazwę, rodzaj i parametry."""
    zrodlowe = _lista(dane, kod, "wyliczenia")
    wpisy = _lista(nakladka, kod, "licz")
    uzyte = [False] * len(wpisy)
    wynik: list[dict[str, Any]] = []
    for nr, wyliczenie in enumerate(zrodlowe, start=1):
        etykieta = str(_wymagany(wyliczenie, kod, "co", f"wyliczenie {nr}"))
        wzor = str(_wymagany(wyliczenie, kod, "wzor", f"wyliczenie {nr}"))
        dane_liczenia = str(_wymagany(wyliczenie, kod, "dane", f"wyliczenie {nr}"))
        indeks = next(
            (
                i
                for i, wpis in enumerate(wpisy)
                if wpis.get("numer") == nr or ("numer" not in wpis and wpis.get("etykieta") == etykieta)
            ),
            None,
        )
        if indeks is None:
            nazwa, rodzaj, parametry = f"licz{nr}", "wzor", {}
        else:
            uzyte[indeks] = True
            wpis = wpisy[indeks]
            nazwa = str(_wymagany(wpis, kod, "nazwa", f"licz wyliczenia {nr}"))
            rodzaj = str(wpis.get("rodzaj", "wzor"))
            parametry = wpis.get("parametry", {})
            # Nakładka może zastąpić etykietę, wzór i dane z JSON, np. gdy przepis poda wzór inaczej niż wynik badania.
            etykieta = str(wpis.get("etykieta", etykieta))
            wzor = str(wpis.get("wzor", wzor))
            dane_liczenia = str(wpis.get("dane", dane_liczenia))
        wynik.append(
            {
                "nazwa": nazwa,
                "etykieta": etykieta,
                "rodzaj": rodzaj,
                "parametry": _pary(parametry),
                "wzor": wzor,
                "dane": dane_liczenia,
            }
        )
    for i, wpis in enumerate(wpisy):
        if uzyte[i]:
            continue
        if "numer" in wpis:
            raise BladKarty(f"{kod}: nakładka licz wskazuje wyliczenie {wpis['numer']}, którego nie ma w JSON")
        wynik.append(
            {
                "nazwa": str(_wymagany(wpis, kod, "nazwa", "licz")),
                "etykieta": str(_wymagany(wpis, kod, "etykieta", "licz")),
                "rodzaj": str(wpis.get("rodzaj", "wzor")),
                "parametry": _pary(wpis.get("parametry", {})),
                "wzor": str(_wymagany(wpis, kod, "wzor", "licz")),
                "dane": str(_wymagany(wpis, kod, "dane", "licz")),
            }
        )
    return wynik


def zamien(
    dane: dict[str, Any],
    nakladka: dict[str, Any],
    akty: CzytnikAktow,
    dzis: date,
) -> tuple[dict[str, Any], list[str]]:
    """Karta TOML-owa z wyniku badania i nakładki oraz lista uwag do raportu.

    Błędy zamiany (nakładka, daty bez roku, rozstrzygnięcia) to `BladKarty`. Cytat bez pokrycia
    wstrzymuje wyjście i trafia do uwag. Błąd kontroli programu daje stan `szkic` i uwagę.
    """
    kod = str(dane.get("kod", ""))
    if not kod:
        raise BladKarty("JSON karty nie ma pola kod")
    _sprawdz_nakladke(kod, nakladka)
    for pole in WYMAGANE_W_JSON:
        if pole not in dane:
            raise BladKarty(f"{kod}: JSON karty nie ma pola {pole}")
    _sprawdz_uzycie(kod, nakladka, dane)

    raport: list[str] = []
    w_karcie: dict[str, str] = {}

    sytuacja = str(nakladka.get("sytuacja", dane["sytuacja"]))
    okno_czasu = str(nakladka.get("okno_czasu", dane["okno_czasu"]))
    skrot_listy = str(nakladka["skrot_listy"])
    _bez_roku(kod, "sytuacja", sytuacja)
    _bez_roku(kod, "okno_czasu", okno_czasu)
    _bez_roku(kod, "skrot_listy", skrot_listy)

    najpierw_nakladka = nakladka["najpierw"]
    for pole in ("tekst", "do_kiedy", "ile", "tekst_bez_kwoty", "ile_bez_kwoty"):
        _bez_roku(kod, f"najpierw.{pole}", str(najpierw_nakladka[pole]))
    najpierw_podstawy: list[dict[str, Any]] = []
    for wpis in _lista(najpierw_nakladka, kod, "podstawa"):
        akt = str(_wymagany(wpis, kod, "akt", "najpierw.podstawa"))
        jednostka = str(_wymagany(wpis, kod, "jednostka", "najpierw.podstawa"))
        cytat = str(_wymagany(wpis, kod, "cytat", "najpierw.podstawa"))
        podstawa, znaleziony = _podstawa(kod, "najpierw", akt, jednostka, cytat, akty, w_karcie, raport)
        if not znaleziony:
            raise BladKarty(f"{kod}: najpierw, cytat z {jednostka} nie stoi w tekście aktu: „{cytat}”")
        najpierw_podstawy.append(podstawa)
    najpierw = {
        "tekst": str(najpierw_nakladka["tekst"]),
        "do_kiedy": str(najpierw_nakladka["do_kiedy"]),
        "ile": str(najpierw_nakladka["ile"]),
        "tekst_bez_kwoty": str(najpierw_nakladka["tekst_bez_kwoty"]),
        "ile_bez_kwoty": str(najpierw_nakladka["ile_bez_kwoty"]),
        "podstawy": najpierw_podstawy,
    }

    do_ustalenia: list[str] = []
    for tekst in _lista(dane, kod, "pytania"):
        czesci = str(tekst).split("|", 2)
        if len(czesci) != 3:
            raise BladKarty(f"{kod}: pytanie z JSON nie ma trzech części oddzielonych „|”: {tekst}")
        do_ustalenia.extend([czesci[0].strip(), czesci[2].strip()])

    pytania = [_pytanie(kod, wpis) for wpis in _lista(nakladka, kod, "pytanie")]
    wyjscia: list[dict[str, Any]] = []
    for nr, wariant in enumerate(_lista(dane, kod, "warianty"), start=1):
        wyjscie, pytania_warunkow = _wyjscie(kod, nr, wariant, nakladka, akty, w_karcie, raport)
        wyjscia.append(wyjscie)
        pytania.extend(pytania_warunkow)
    if wyjscia and all(wyjscie["wstrzymane"] for wyjscie in wyjscia):
        raise BladKarty(f"{kod}: wszystkie wyjścia wstrzymane, karta nie powstaje")

    liczenia = _liczenia(kod, dane, nakladka)

    wszystkie_podstawy = najpierw_podstawy + [p for wyjscie in wyjscia for p in wyjscie["podstawy"]]
    miesiace = 6 if any(not p["wycinana"] for p in wszystkie_podstawy) else 12
    wazna_do = ks._dodaj_miesiace(dzis, miesiace)
    if "wazna_do_najpozniej" in nakladka:
        wazna_do = min(wazna_do, _data(nakladka["wazna_do_najpozniej"], kod, "wazna_do_najpozniej"))

    karta: dict[str, Any] = {
        "kod": kod,
        "tytul": str(dane["tytul"]),
        "skrot_listy": skrot_listy,
        "sytuacja": sytuacja,
        "okno_czasu": okno_czasu,
        "formy": [str(x) for x in nakladka["formy"]],
        "vat": str(nakladka["vat"]),
        "rodzaj": str(nakladka["rodzaj"]),
        "stan": "szkic",
        "sprawdzono": dzis,
        "wazna_do": wazna_do,
        "przykrywa": [str(x) for x in nakladka["przykrywa"]],
        "slowa": [str(x) for x in nakladka["slowa"]],
        "najpierw": najpierw,
        "pytania": pytania,
        "do_ustalenia": do_ustalenia,
        "liczenia": liczenia,
        "wyjscia": wyjscia,
        "poza_skala": [str(x) for x in _lista(dane, kod, "poza_skala")],
        "mity": [str(x) for x in _lista(dane, kod, "mity")],
        "kiedy_do_doradcy": str(dane["kiedy_do_doradcy"]),
    }
    bledy = _kontrola_programu(karta)
    raport.extend(bledy)
    karta["stan"] = "szkic" if bledy else "do_pokazania"
    return karta, raport


def wczytaj_akty_kart() -> dict[str, str]:
    with KARTY_AKTOW.open("rb") as plik:
        return {str(nazwa): str(eli) for nazwa, eli in tomllib.load(plik).items()}


def _nakladka(kod: str) -> dict[str, Any]:
    sciezka = NAKLADKI / f"{kod}.toml"
    if not sciezka.is_file():
        raise BladKarty(f"{kod}: brak nakładki {sciezka.name} w karty_nakladki")
    with sciezka.open("rb") as plik:
        return tomllib.load(plik)


def zapisz_indeks(katalog: Path) -> None:
    """Indeks wszystkich kart w katalogu, nie tylko z tej partii."""
    wpisy = []
    for plik in sorted(katalog.glob("*.toml")):
        with plik.open("rb") as dane:
            karta = tomllib.load(dane)
        wpisy.append({pole: karta[pole] for pole in ("kod", "tytul", "skrot_listy", "slowa", "formy", "vat", "rodzaj", "przykrywa")})
    (katalog / "indeks.json").write_text(json.dumps(wpisy, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def _usun_stary_plik(kod: str) -> None:
    """Poprzednia wersja karty nie może zostać w wydaniu, skoro nowa nie powstała: cytaty były już inne."""
    plik = KARTY_WYNIK / f"{kod}.toml"
    if plik.exists():
        plik.unlink()
        print(f"{kod}: stary plik {kod}.toml usunięto z wyniku, nowy nie powstał")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zamienia wynik badania kart na TOML z kontrolą cytatów w ELI.")
    parser.add_argument("--zrodlo", required=True, type=Path, help="katalog z <kod>.json")
    parser.add_argument("--kody", required=True, help="kody kart po przecinku, np. B01,A03")
    parser.add_argument("--pamiec", type=Path, default=None, help="katalog z pobranymi PDF-ami ustaw")
    args = parser.parse_args(argv)
    kody = [kod.strip() for kod in args.kody.split(",") if kod.strip()]
    if not kody:
        parser.error("--kody nie zawiera żadnego kodu")

    akty = CzytnikAktow(_z_pamiecia(sp.pobierz, args.pamiec), wczytaj_akty_kart())
    dzis = date.today()
    niezaliczone = 0
    for kod in kody:
        try:
            dane = json.loads((args.zrodlo / f"{kod}.json").read_text(encoding="utf-8"))
            karta, raport = zamien(dane, _nakladka(kod), akty, dzis)
        except (BladKarty, sp.BladZrodla, OSError, ValueError) as blad:
            print(f"{kod}: {blad}")
            niezaliczone += 1
            _usun_stary_plik(kod)
            continue
        except (KeyError, TypeError, AttributeError) as blad:
            print(f"{kod}: zły kształt danych karty ({type(blad).__name__}: {blad})")
            niezaliczone += 1
            _usun_stary_plik(kod)
            continue
        for linia in raport:
            print(f"{kod}: {linia}")
        if karta["stan"] != "do_pokazania":
            print(f"{kod}: karta nie przeszła kontroli, pliku nie zapisano")
            niezaliczone += 1
            _usun_stary_plik(kod)
            continue
        KARTY_WYNIK.mkdir(parents=True, exist_ok=True)
        (KARTY_WYNIK / f"{kod}.toml").write_text(toml_tekst(karta), encoding="utf-8", newline="\n")
        print(f"{kod}: zapisano {kod}.toml")
    KARTY_WYNIK.mkdir(parents=True, exist_ok=True)
    zapisz_indeks(KARTY_WYNIK)
    return 1 if niezaliczone else 0


if __name__ == "__main__":
    sys.exit(main())
