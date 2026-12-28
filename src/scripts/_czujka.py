"""Wspólna część czujek źródeł zewnętrznych: pobieranie, raport, zgłoszenia.

Korzystają z niej `sprawdz_wzory.py` (wzory dokumentów MF i ZUS) i
`sprawdz_ksef_openapi.py` (specyfikacja OpenAPI KSeF). Obie czujki biegną
w GitHub Actions według harmonogramu i mają jeden sygnał dla człowieka:
zgłoszenie w repozytorium. Zmiana bez ostrzeżeń kończy się zielonym biegiem
i wpisem w logu.

Zasady, których pilnują testy:

* błąd sieci (połączenie, kod HTTP, przekroczenie czasu, odpowiedź w innym
  układzie niż oczekiwany) to `BladZrodla`. Czujka zamienia go na ostrzeżenie
  i nie tworzy zgłoszenia, bo „nie udało się pobrać” nie jest zmianą wzoru;
* zgłoszenie o tej samej zmianie ma ten sam tytuł, więc otwarte zgłoszenie o
  tym tytule blokuje duplikat;
* zgłoszenia mają etykietę podaną przez czujkę (`wzory-mf` albo `przepisy`),
  żeby dało się je odfiltrować; zmiana może dołożyć własne etykiety, a gdy
  GitHub odrzuci ich brak, zgłoszenie powstaje z samą główną i ostrzeżeniem;
* treść zgłoszenia nie przekracza `GRANICA_TRESCI` znaków: dłuższą obcina się
  na pełnym wierszu, a pełną treść zostawia w logu biegu;
* kod wyjścia 0 także przy zmianach: zgłoszenie jest sygnałem, czerwony bieg
  oznaczałby usterkę samej czujki;
* kod wyjścia 1 przy ostrzeżeniach: bieg, w którym część źródeł się nie
  sprawdziła, jest ślepy i nie może być zielony, choć zgłoszenia pozostałych
  źródeł zostały utworzone.
"""

from __future__ import annotations

import hashlib
import html as html_mod
import http.client
import json
import os
import re
import subprocess
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

#: Funkcja `pobierz(adres, naglowki=None) -> bajty`. Testy podstawiają
#: słownik fikcyjnych odpowiedzi, produkcja używa `pobierz`.
Pobieracz = Callable[..., bytes]

#: Wywołanie `gh` z argumentami; testy podstawiają funkcję zapisującą wywołania.
Wykonaj = Callable[..., subprocess.CompletedProcess[str]]

#: Maksymalna długość fragmentu komunikatu błędu w ostrzeżeniu.
GRANICA_KOMUNIKATU = 300
#: Najdłuższa treść zgłoszenia; limit GitHuba jest wyższy, zapas zostawia miejsce na dopisek.
GRANICA_TRESCI = 60_000
#: Domyślna etykieta zgłoszeń czujek; czy się powtarza, rozstrzyga tytuł,
#: nie etykieta. Czujki podają własną przez `zglos(..., etykieta=...)`
#: (wzory MF i ZUS zostają przy `wzory-mf`, czujka przepisów używa `przepisy`).
ETYKIETA = "wzory-mf"


class BladZrodla(Exception):
    """Źródło niedostępne albo w innym układzie niż oczekiwany; nie zmiana wzoru."""


def pobierz(adres: str, naglowki: dict[str, str] | None = None) -> bytes:
    """Pobiera dokument i podnosi każdy błąd sieci do `BladZrodla`."""
    zadanie = urllib.request.Request(adres, headers={"Accept": "*/*", **(naglowki or {})})
    try:
        with urllib.request.urlopen(zadanie, timeout=60) as odpowiedz:
            return odpowiedz.read()
    except (OSError, http.client.HTTPException) as blad:
        raise BladZrodla(f"nie udało się pobrać {adres}: {blad}") from blad


def tekst(bajty: bytes) -> str:
    return bajty.decode("utf-8", "replace")


def sha256(bajty: bytes) -> str:
    return hashlib.sha256(bajty).hexdigest()


_WZOR_ODNOSNIKA = re.compile(r'<a\b[^>]*?\bhref="([^"]*)"[^>]*>(.*?)</a>', re.S | re.I)
_ZNAKI_NIEWIDOCZNE = re.compile(r"[\u200b\ufeff]")


def linki(strona: str) -> list[tuple[str, str]]:
    """Pary (adres, tekst) ze wszystkich odnośników strony.

    Tekst jest bez znaczników, bez znaków zerowej szerokości (gov.pl wstawia
    je do nazw plików) i z powtórzonymi białymi znakami ściśniętymi do jednej
    spacji. Adres wraca w postaci z atrybutu, bez doklejania bazy.
    """
    wynik: list[tuple[str, str]] = []
    for adres, zawartosc in _WZOR_ODNOSNIKA.findall(strona):
        czysty = html_mod.unescape(re.sub(r"<[^>]+>", " ", zawartosc))
        czysty = _ZNAKI_NIEWIDOCZNE.sub("", czysty)
        wynik.append((html_mod.unescape(adres), " ".join(czysty.split())))
    return wynik


@dataclass(frozen=True)
class Zmiana:
    """Jedna zmiana u źródła: jedno zgłoszenie o stałym tytule.

    `etykiety` to dodatkowe etykiety zgłoszenia, obok etykiety czujki.
    """

    zrodlo: str
    tytul: str
    tresc: str
    etykiety: tuple[str, ...] = ()


@dataclass
class Raport:
    zmiany: list[Zmiana] = field(default_factory=list)
    ostrzezenia: list[str] = field(default_factory=list)
    sprawdzone: list[str] = field(default_factory=list)

    def markdown(self) -> str:
        linie = [
            "# Czujka źródeł zewnętrznych",
            "",
            f"Sprawdzone bez zmian: {len(self.sprawdzone)}. Ostrzeżenia: {len(self.ostrzezenia)}. Zmiany: {len(self.zmiany)}.",
            "",
        ]
        linie.extend(f"- OK: {wpis}" for wpis in self.sprawdzone)
        linie.extend(f"- OSTRZEŻENIE: {ostrzezenie}" for ostrzezenie in self.ostrzezenia)
        linie.extend(f"- ZMIANA ({zmiana.zrodlo}): {zmiana.tytul}" for zmiana in self.zmiany)
        linie.append("")
        return "\n".join(linie)


def wypisz(raport: Raport) -> None:
    """Pisze raport do logu, ostrzeżenia także jako adnotacje, podsumowanie do kroku."""
    for wpis in raport.sprawdzone:
        print(f"OK         {wpis}")
    for ostrzezenie in raport.ostrzezenia:
        print(f"OSTRZEŻENIE {ostrzezenie}")
        print(f"::warning::{' '.join(ostrzezenie.split())}")
    for zmiana in raport.zmiany:
        print(f"ZMIANA     [{zmiana.zrodlo}] {zmiana.tytul}")
    sciezka = os.environ.get("GITHUB_STEP_SUMMARY")
    if sciezka:
        Path(sciezka).write_text(raport.markdown(), encoding="utf-8", newline="\n")


def skroc(komunikat: str) -> str:
    komunikat = " ".join(komunikat.split())
    return komunikat if len(komunikat) <= GRANICA_KOMUNIKATU else komunikat[:GRANICA_KOMUNIKATU] + "…"


def skroc_tresc(tresc: str) -> str:
    """Treść najwyżej `GRANICA_TRESCI` znaków: dłuższa obcięta na końcu pełnego wiersza z dopiskiem o pominiętych.

    Zostaje najdłuższy początek, którego razem z dopiskiem mieści się w granicy. Wiersz nigdy nie jest ucinany w połowie.
    """
    if len(tresc) <= GRANICA_TRESCI:
        return tresc
    linie = tresc.splitlines(keepends=True)
    dlugosci = [0]
    for linia in linie:
        dlugosci.append(dlugosci[-1] + len(linia))
    zachowane = len(linie) - 1
    while dlugosci[zachowane] + len(_dopisek_skroconej(len(linie) - zachowane)) > GRANICA_TRESCI:
        zachowane -= 1
    return "".join(linie[:zachowane]) + _dopisek_skroconej(len(linie) - zachowane)


def odmien(n: int, jeden: str, dwa: str, piec: str) -> str:
    """Forma rzeczownika zgodna z liczbą: 1 → `jeden`, 2-4 (bez 12-14) → `dwa`, reszta → `piec`."""
    if n == 1:
        return jeden
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return dwa
    return piec


def _dopisek_skroconej(pominiete: int) -> str:
    return f"Treść skrócona, pominięto {pominiete} {odmien(pominiete, 'wiersz', 'wiersze', 'wierszy')}. Pełna jest w logu biegu."


def _gh(*argumenty: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["gh", *argumenty], capture_output=True, text=True)


def otwarte_tytuly(wykonaj: Wykonaj) -> list[str]:
    """Tytuły otwartych zgłoszeń repozytorium bieżącego katalogu."""
    wynik = wykonaj("issue", "list", "--state", "open", "--limit", "1000", "--json", "number,title")
    if wynik.returncode != 0:
        raise BladZrodla(f"gh issue list: {skroc(wynik.stderr or wynik.stdout)}")
    try:
        pozycje = json.loads(wynik.stdout)
        return [pozycja["title"] for pozycja in pozycje]
    except (ValueError, KeyError, TypeError) as blad:
        raise BladZrodla(f"gh issue list: niezrozumiała odpowiedź: {blad}") from blad


def _argumenty_etykiet(*etykiety: str) -> list[str]:
    return [argument for etykieta in etykiety for argument in ("--label", etykieta)]


def zglos(raport: Raport, wykonaj: Wykonaj = _gh, etykieta: str = ETYKIETA) -> list[str]:
    """Tworzy zgłoszenia z etykietą `etykieta` i etykietami zmiany, bez otwartego zgłoszenia o tym tytule.

    Gdy GitHub odrzuci zgłoszenie z dodatkowymi etykietami, próbuje raz z samą `etykieta` i zapisuje
    to w ostrzeżeniach. Zwraca tytuły utworzonych zgłoszeń. Błąd listy albo tworzenia trafia do
    ostrzeżeń raportu i nie przerywa pozostałych zmian.
    """
    try:
        otwarte = set(otwarte_tytuly(wykonaj))
    except BladZrodla as blad:
        raport.ostrzezenia.append(str(blad))
        return []
    utworzone: list[str] = []
    for zmiana in raport.zmiany:
        if zmiana.tytul in otwarte:
            raport.sprawdzone.append(f"zgłoszenie już otwarte: {zmiana.tytul}")
            continue
        tresc = skroc_tresc(zmiana.tresc)
        if tresc != zmiana.tresc:
            print(f"Pełna treść skróconego zgłoszenia {zmiana.tytul!r}:\n{zmiana.tresc}")
        wynik = wykonaj("issue", "create", *_argumenty_etykiet(etykieta, *zmiana.etykiety), "--title", zmiana.tytul, "--body", tresc)
        if wynik.returncode != 0 and zmiana.etykiety:
            przyczyna = skroc(wynik.stderr or wynik.stdout)
            wynik = wykonaj("issue", "create", *_argumenty_etykiet(etykieta), "--title", zmiana.tytul, "--body", tresc)
            if wynik.returncode == 0:
                raport.ostrzezenia.append(
                    f"zgłoszenie bez etykiety {', '.join(zmiana.etykiety)}: {zmiana.tytul}, bo pierwsza próba: {przyczyna}"
                )
        if wynik.returncode != 0:
            raport.ostrzezenia.append(f"nie utworzono zgłoszenia {zmiana.tytul!r}: {skroc(wynik.stderr or wynik.stdout)}")
            continue
        utworzone.append(zmiana.tytul)
        raport.sprawdzone.append(f"zgłoszenie utworzone: {zmiana.tytul}")
    return utworzone
