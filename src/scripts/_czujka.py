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
  żeby dało się je odfiltrować;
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

    `etykiety` to dodatkowe etykiety zgłoszenia, poza etykietą czujki. Dziś żaden wywołujący ich nie podaje:
    mechanizm czeka na raport ustawy zmieniającej, który je ustawi.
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


#: Najdłuższa treść zgłoszenia w GitHub razem z dopiskiem o skróceniu.
GRANICA_TRESCI = 60_000


def skroc_tresc(tresc: str) -> str:
    """Treść zgłoszenia najwyżej `GRANICA_TRESCI` znaków, cięta na końcu wiersza.

    Dopisek liczy się do limitu, bo zgłoszenie ma się zmieścić w całości. Wiersz,
    którego nie mieści nawet sam, ucina się na znaku, żeby limit był twardy.
    """
    if len(tresc) <= GRANICA_TRESCI:
        return tresc
    wiersze = tresc.split("\n")
    zachowane = 0
    dlugosc = 0
    for k in range(1, len(wiersze) + 1):
        nowa = dlugosc + len(wiersze[k - 1]) + (1 if k > 1 else 0)
        if nowa + len(_ogon(len(wiersze) - k)) > GRANICA_TRESCI:
            break
        dlugosc = nowa
        zachowane = k
    if zachowane == 0:
        # Pierwszy wiersz sam nie mieści się w limicie, więc tnie się go na znaku.
        return tresc[: GRANICA_TRESCI - len(_ogon(len(wiersze)))] + _ogon(len(wiersze))
    return "\n".join(wiersze[:zachowane]) + _ogon(len(wiersze) - zachowane)


def _ogon(pominiete: int) -> str:
    return f"\n\nTreść skrócona, pominięto {pominiete} wierszy. Pełna jest w logu biegu."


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


def _utworz(
    wykonaj: Wykonaj, etykieta: str, dodatkowe: tuple[str, ...], tytul: str, tresc: str
) -> subprocess.CompletedProcess[str]:
    etykiety = [arg for nazwa in (etykieta, *dodatkowe) for arg in ("--label", nazwa)]
    return wykonaj("issue", "create", *etykiety, "--title", tytul, "--body", tresc)


def zglos(raport: Raport, wykonaj: Wykonaj = _gh, etykieta: str = ETYKIETA) -> list[str]:
    """Tworzy zgłoszenia z etykietą `etykieta`, bez otwartego zgłoszenia o tym tytule.

    Zwraca tytuły utworzonych zgłoszeń. Błąd listy albo tworzenia trafia do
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
            # Dopisek zgłoszenia mówi, że pełna treść jest w logu, więc tu ją drukujemy.
            print(f"Pełna treść zgłoszenia {zmiana.tytul!r}:")
            print(zmiana.tresc)
        wynik = _utworz(wykonaj, etykieta, zmiana.etykiety, zmiana.tytul, tresc)
        if wynik.returncode != 0 and zmiana.etykiety:
            # Dodatkowa etykieta może nie istnieć w repozytorium; zgłoszenie ma powstać choćby bez niej.
            # Przyczynę pierwszej próby zachowujemy, bo gdy padnie też druga, jej wyjście nie mówi, co się stało.
            przyczyna = skroc(wynik.stderr or wynik.stdout)
            ponowienie = _utworz(wykonaj, etykieta, (), zmiana.tytul, tresc)
            if ponowienie.returncode == 0:
                wynik = ponowienie
                raport.ostrzezenia.append(
                    f"zgłoszenie bez etykiety {', '.join(zmiana.etykiety)}: {zmiana.tytul!r}; z etykietą odmówiono: {przyczyna}"
                )
            else:
                raport.ostrzezenia.append(
                    f"nie utworzono zgłoszenia {zmiana.tytul!r}: {przyczyna}; bez dodatkowej etykiety: "
                    f"{skroc(ponowienie.stderr or ponowienie.stdout)}"
                )
                continue
        if wynik.returncode != 0:
            raport.ostrzezenia.append(f"nie utworzono zgłoszenia {zmiana.tytul!r}: {skroc(wynik.stderr or wynik.stdout)}")
            continue
        utworzone.append(zmiana.tytul)
        raport.sprawdzone.append(f"zgłoszenie utworzone: {zmiana.tytul}")
    return utworzone
