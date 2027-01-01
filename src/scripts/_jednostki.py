"""Wycinanie brzmienia jednostki z tekstu aktu i rozdzielanie zmian zaznaczonych w tekście.

Zapis jednostki jest zgodny z `gramatyka.JEDNOSTKA`. Tekst aktu pochodzi z `akty/`, w tekście
jednolitym artykuł, ustęp, paragraf, punkt i załącznik zaczynają wiersz. Gdy wskazania nie da
się odczytać jednoznacznie, wycięcie zwraca `None`, a jednostkę ocenia agent. Treści nie
zgaduje się.
"""

import ast
import re
import tomllib
import unicodedata
from collections.abc import Mapping
from datetime import date
from pathlib import Path

from eliczydlo.przepisy.gramatyka import JEDNOSTKA
from eliczydlo.silnik.podstawa import Podstawa

# Tekst jednolity oznacza zmiany nawiasami: `<` to treść dodana, `[` to treść uchylona.
_PREFIKS = r"[<\[]?"
_NAGLOWEK = {"art.": "Art.", "§": "§"}
# Kolejność poziomów zgadza się z gramatyką: artykuł, paragraf, ustęp, punkt.
_ZAGNIEZDZENIA = (
    ("art.",),
    ("§",),
    ("art.", "ust."),
    ("art.", "pkt"),
    ("art.", "ust.", "pkt"),
    ("§", "ust."),
    ("§", "pkt"),
    ("§", "ust.", "pkt"),
    ("art.", "§"),
    ("art.", "§", "ust."),
    ("art.", "§", "pkt"),
    ("art.", "§", "ust.", "pkt"),
)
_UST = re.compile(_PREFIKS + r"\d+[a-z]*\.(?:\s|$)")
_PUNKT = re.compile(_PREFIKS + r"\d+[a-z]*\)(?:\s|$)")
_WIERSZ_ZALACZNIKA = re.compile(_PREFIKS + r"\d+[a-z]*\s")
_KONIEC_ARTYKULU = re.compile(_PREFIKS + r"(?:Art\. |Rozdział |Dział |Oddział |Tytuł |Załącznik)")
_KONIEC_PARAGRAFU = re.compile(_PREFIKS + r"(?:§ |Art\. |Rozdział |Dział |Oddział |Tytuł |Załącznik)")
_KONIEC_ZALACZNIKA = re.compile(_PREFIKS + r"(?:Załącznik|Art\. )")
_KONIEC = {"art.": _KONIEC_ARTYKULU, "§": _KONIEC_PARAGRAFU}
# Nagłówek bez numeru to jedyny załącznik aktu, czyli `zał. 1`.
_ZALACZNIK = re.compile(_PREFIKS + r"\s*Załącznik(?:\s+nr\s+(\d+[a-z]*)(?=\s|$)|\s*$)")
_MARGINES = re.compile(r"\[margines:[^\]]*\]")
# Przypisy i margines mają nawiasy kwadratowe, ale nie są zmianą treści.
_ZNACZNIK = re.compile(r"<[^<>]*>|\[(?!margines:|przypis)[^\[\]]*\]")
_DATA_WEJSCIA = re.compile(r"z dn\. (\d{1,2})\.(\d{1,2})\.(\d{4}) r\.")
# Przypisy i nagłówki stron są w tekście PDF osobnymi wierszami, a nie częścią treści jednostki.
_PRZYPIS = re.compile(r"\[przypis\b")
_NAGLOWEK_STRONY = re.compile(r"Dz\. U\. \d{4} poz\. \d+$")
# Stopka wydawcy: data druku, ©Kancelaria Sejmu, numer przypisu na dole strony i numer strony. Nie jest treścią przepisu.
_STOPKA_PDF = re.compile(r"\d{4}-\d{2}-\d{2}\s+©Kancelaria Sejmu\s+(?:\d{1,3}\)\s+)?s\. \d+/\d+\s*")
# Litery wzoru z czcionki matematycznej z PDF, np. 𝑆 zamiast S. Po normalizacji to zwykłe litery.
_LITERY_WZORU = re.compile(r"[\U0001D400-\U0001D7FF]+")
# Wyraz dzielony przy końcu wiersza w PDF: „mate-\nmatyczną”. Dzielone są tylko małe litery po obu stronach.
_ROZDZIELONY_WYRAZ = re.compile(r"(?<=[a-ząćęłńóśźż])-\n(?=[a-ząćęłńóśźż])")
# Znaki, których nie ma w polskim tekście przepisu, a które powstają z błędnie odczytanej czcionki PDF, np. Ê zamiast ś.
ZNAKI_BLEDNEGO_KODOWANIA = frozenset("Êê∏à´")


def normalizuj_zrodlo(tekst: str) -> str:
    """Tekst aktu bez śmieci z PDF: stopek wydawcy, znaku kolejności bajtów i liter wzoru z czcionki matematycznej."""
    bez_stopek = _STOPKA_PDF.sub("", tekst).replace("\ufeff", "")
    scalone = _ROZDZIELONY_WYRAZ.sub("", bez_stopek)
    return _LITERY_WZORU.sub(lambda litery: unicodedata.normalize("NFKC", litery.group()), scalone)


def zepsute_kodowanie(tekst: str) -> str | None:
    """Pierwszy znak z błędnego kodowania PDF w brzmieniu albo `None`, gdy brzmienie jest poprawne."""
    return next((znak for znak in tekst if znak in ZNAKI_BLEDNEGO_KODOWANIA), None)


def wytnij_jednostke(tekst: str, jednostka: str) -> str | None:
    """Brzmienie jednostki z tekstu aktu albo `None`, gdy tekst jej nie wskazuje jednoznacznie.

    Ustęp i punkt wycina się z artykułu albo paragrafu, który je zawiera. Bez ustępu wycina się
    cały artykuł albo paragraf. `zał. N` to cały załącznik, `zał. N poz. X` to wiersz załącznika,
    a `pkt N` i `poz. N` to cały obwieszczenie. Zapis poza gramatyką to błąd wywołania.
    """
    if JEDNOSTKA.fullmatch(jednostka) is None:
        raise ValueError(f"jednostka nie pasuje do gramatyki: {jednostka}")
    czesci = _czesci(jednostka)
    rodzaje = tuple(rodzaj for rodzaj, _ in czesci)
    wartosci = dict(czesci)
    linie = [
        wiersz
        for wiersz in normalizuj_zrodlo(tekst).splitlines()
        if _PRZYPIS.match(wiersz) is None and _NAGLOWEK_STRONY.match(wiersz) is None
    ]
    if rodzaje in (("pkt",), ("poz.",)):
        return _calosc(linie)
    if rodzaje == ("zał.",):
        zalacznik = _zalacznik(linie, wartosci["zał."])
        return None if zalacznik is None else _calosc(zalacznik)
    if rodzaje == ("zał.", "poz."):
        return _wiersz_zalacznika(linie, wartosci["zał."], wartosci["poz."])
    if rodzaje == ("§", "zał."):
        return _paragraf_zalacznika(linie, wartosci["zał."], wartosci["§"])
    if rodzaje in _ZAGNIEZDZENIA:
        return _przepis(linie, czesci)
    return None


def rozdziel_brzmienia(tekst: str) -> tuple[str, str | None, date | None]:
    """Brzmienie przed datą, brzmienie po dacie i data wejścia w życie zaznaczonej zmiany.

    Tekst bez `<...>`, `[...]` i marginesu wraca bez zmian jako `(tekst, None, None)`.
    Automat rozdziela zmiany tylko wtedy, gdy wszystkie marginesy podają tę samą datę.
    Inaczej rzuca `ValueError`, a o treści decyduje agent. Pusta część przed datą znaczy, że
    jednostki wcześniej nie było.
    """
    marginesy = _MARGINES.findall(tekst)
    znaczniki = _ZNACZNIK.findall(tekst)
    if not marginesy and not znaczniki:
        return tekst, None, None
    daty = {_data_marginesu(margines) for margines in marginesy}
    if not znaczniki or len(daty) != 1:
        raise ValueError("zmiany w tekście nie mają jednej daty w marginesie, rozdziela agent")
    (data,) = daty
    bez_marginesow = _MARGINES.sub("", tekst)
    return _brzmienie(bez_marginesow, po_dacie=False), _brzmienie(bez_marginesow, po_dacie=True), data


def _czesci(jednostka: str) -> tuple[tuple[str, str], ...]:
    # Gramatyka daje parzystą liczbę słów: każde słowo kluczowe ma swoją wartość.
    slowa = jednostka.split(" ")
    return tuple((slowa[i], slowa[i + 1]) for i in range(0, len(slowa), 2))


def _calosc(linie: list[str]) -> str | None:
    tekst = "\n".join(linie).strip()
    return tekst or None


def _glebie(linie: list[str]) -> list[int]:
    """Głębokość przytoczenia „…” na początku każdego wiersza.

    Wiersz zaczęty w przytoczeniu nie zaczyna przepisu, bo numer w cudzym tekście nie jest numerem tego aktu.
    """
    wynik: list[int] = []
    glebia = 0
    for wiersz in linie:
        wynik.append(glebia)
        glebia = max(0, glebia + wiersz.count("„") - wiersz.count("”"))
    return wynik


def _pierwszy(linie: list[str], od: int, wzor: re.Pattern[str]) -> int | None:
    return next((i for i in range(od, len(linie)) if wzor.match(linie[i])), None)


def _zakres_przepisu(
    linie: list[str], naglowek: str, numer: str, koniec: re.Pattern[str]
) -> tuple[int, int, str] | None:
    """Pierwszy wiersz przepisu, indeks za jego końcem i reszta wiersza po nagłówku."""
    wzor = re.compile(_PREFIKS + re.escape(naglowek) + " " + re.escape(numer) + r"\.")
    for i, wiersz in enumerate(linie):
        dopasowanie = wzor.match(wiersz)
        if dopasowanie is None:
            continue
        koniec_zakresu = _pierwszy(linie, i + 1, koniec)
        j = len(linie) if koniec_zakresu is None else koniec_zakresu
        reszta = wiersz[dopasowanie.end() :].strip()
        # Spis treści ma nagłówki przepisów bez treści, po nich od razu idzie następny przepis.
        if not reszta and not any(w.strip() for w in linie[i + 1 : j]):
            continue
        return i, j, reszta
    return None


def _przepis(linie: list[str], poziomy: tuple[tuple[str, str], ...]) -> str | None:
    """Wycina kolejne poziomy, np. artykuł, potem ustęp, potem punkt, każdy w tekście poprzedniego."""
    wynik = linie
    cialo = linie
    for rodzaj, numer in poziomy:
        poziom = _poziom(cialo, rodzaj, numer)
        if poziom is None:
            return None
        wynik, cialo = poziom
    return _calosc(wynik)


def _poziom(linie: list[str], rodzaj: str, numer: str) -> tuple[list[str], list[str]] | None:
    """Wycinek z nagłówkiem i tekst, w którym szuka się poziomu niżej."""
    if rodzaj == "ust.":
        ustep = _ustep(linie, numer)
        return None if ustep is None else (ustep, ustep)
    if rodzaj == "pkt":
        punkt = _punkt(linie, numer)
        return None if punkt is None else (punkt, punkt)
    zakres = _zakres_przepisu(linie, _NAGLOWEK[rodzaj], numer, _KONIEC[rodzaj])
    if zakres is None:
        return None
    i, j, reszta = zakres
    # Numer ustępu bywa w tym samym wierszu co nagłówek artykułu: „Art. 113. 1. Zwalnia…”.
    return linie[i:j], ([reszta] if reszta else []) + linie[i + 1 : j]


def _ustep(cialo: list[str], numer: str) -> list[str] | None:
    start = _pierwszy(cialo, 0, re.compile(_PREFIKS + re.escape(numer) + r"\.(?:\s|$)"))
    if start is None:
        return None
    koniec = _pierwszy(cialo, start + 1, _UST)
    return cialo[start : len(cialo) if koniec is None else koniec]


def _punkt(cialo: list[str], numer: str) -> list[str] | None:
    start = _pierwszy(cialo, 0, re.compile(_PREFIKS + re.escape(numer) + r"\)(?:\s|$)"))
    if start is None:
        return None
    # Punkt kończy się przed następnym punktem albo ustępem. Litery i tiret są częścią punktu.
    glebie = _glebie(cialo)
    koniec = next(
        (
            i
            for i in range(start + 1, len(cialo))
            if glebie[i] == 0 and (_PUNKT.match(cialo[i]) or _UST.match(cialo[i]))
        ),
        None,
    )
    return cialo[start : len(cialo) if koniec is None else koniec]


def _zalacznik(linie: list[str], numer: str) -> list[str] | None:
    for i, wiersz in enumerate(linie):
        dopasowanie = _ZALACZNIK.match(wiersz)
        if dopasowanie is None:
            continue
        nr = dopasowanie.group(1)
        if nr == numer or (nr is None and numer == "1"):
            koniec = _pierwszy(linie, i + 1, _KONIEC_ZALACZNIKA)
            return linie[i : len(linie) if koniec is None else koniec]
    return None


def _wiersz_zalacznika(linie: list[str], numer: str, poz: str) -> str | None:
    zalacznik = _zalacznik(linie, numer)
    if zalacznik is None:
        return None
    # Tabele w tekście bywają spłaszczone do jednego wiersza. Wtedy wiersza nie widać i wycięcia nie ma.
    wzor = re.compile(_PREFIKS + re.escape(poz) + r"(?:\s|$)")
    kandydaci = [i for i, wiersz in enumerate(zalacznik) if wzor.match(wiersz)]
    if len(kandydaci) != 1:
        return None
    start = kandydaci[0]
    koniec = _pierwszy(zalacznik, start + 1, _WIERSZ_ZALACZNIKA)
    return _calosc(zalacznik[start : len(zalacznik) if koniec is None else koniec])


def _paragraf_zalacznika(linie: list[str], numer_zalacznika: str, numer: str) -> str | None:
    zalacznik = _zalacznik(linie, numer_zalacznika)
    if zalacznik is None:
        return None
    return _przepis(zalacznik, (("§", numer),))


def _data_marginesu(margines: str) -> date:
    dopasowania = _DATA_WEJSCIA.findall(margines)
    if len(dopasowania) != 1:
        raise ValueError(f"margines bez jednej daty wejścia w życie: {margines}")
    dzien, miesiac, rok = (int(czesc) for czesc in dopasowania[0])
    return date(rok, miesiac, dzien)


def _brzmienie(tekst: str, *, po_dacie: bool) -> str:
    """Tekst po dacie zostawia `<...>` bez nawiasów i kasuje `[...]`. Przed datą jest odwrotnie."""

    def zamien(znacznik: re.Match[str]) -> str:
        wartosc = znacznik.group(0)
        dodany = wartosc.startswith("<")
        return wartosc[1:-1] if dodany == po_dacie else ""

    wiersze = _ZNACZNIK.sub(zamien, tekst).split("\n")
    return "\n".join(wiersz for wiersz in wiersze if wiersz.strip()).strip()


# Pola `Podstawa`, które wolno podać w wywołaniu w regule. Cytat jest tylko dla człowieka.
_POLA_PODSTAWY = ("eli", "jednostka", "cytat")
# Wiersze danych, z których bierze się podstawy, i pola wersji, w których leżą.
_RODZAJE_DANYCH = ("fakt", "okres", "tabela", "termin")


def podstawy_regul(katalog: Path) -> tuple[tuple[str, Podstawa], ...]:
    """Stałe `Podstawa(...)` z `moduly/*/reguly*.py` i `moduly/*/podstawy*.py` pod `katalog`.

    Klucz to ścieżka pliku względem `katalog` i nazwa stałej. `ast` nie liczy wartości, więc każdy
    argument musi być napisem w kodzie. Inny argument to błąd, a nie cicho pominięta podstawa.
    """
    pliki = sorted({*katalog.glob("moduly/*/reguly*.py"), *katalog.glob("moduly/*/podstawy*.py")})
    wynik: list[tuple[str, Podstawa]] = []
    for plik in pliki:
        drzewo = ast.parse(plik.read_text(encoding="utf-8"), filename=str(plik))
        for wezel in drzewo.body:
            stala = _stala_podstawy(wezel)
            if stala is None:
                continue
            nazwa, wywolanie = stala
            wynik.append((f"{plik.relative_to(katalog).as_posix()}:{nazwa}", _podstawa_z_wywolania(wywolanie, plik)))
    return tuple(wynik)


def podstawy_danych(katalog: Path) -> tuple[tuple[str, Podstawa], ...]:
    """Klucz i podstawa każdej wersji faktów, okresów, tabel i terminów z `przepisy/dane/`.

    Wersja daje `od_podstawa` i każdą pozycję `podstawy`. Pytanie o dzień nie wchodzi, więc
    podstawa wygasłej wersji też jest na liście.
    """
    dane = katalog / "przepisy" / "dane"
    if not dane.is_dir():
        raise ValueError(f"brak katalogu danych przepisów: {dane}")
    wynik: list[tuple[str, Podstawa]] = []
    for plik in sorted(dane.glob("*.toml")):
        with plik.open("rb") as otwarty:
            zawartosc = tomllib.load(otwarty)
        for rodzaj in _RODZAJE_DANYCH:
            for wpis in _tablice(zawartosc, rodzaj):
                klucz = _napis(wpis, "klucz")
                for wersja in _tablice(wpis, "wersja"):
                    wynik.extend((klucz, p) for p in _podstawy_wersji(wersja))
    return tuple(wynik)


def _stala_podstawy(wezel: ast.stmt) -> tuple[str, ast.Call] | None:
    """Nazwa stałej i wywołanie `Podstawa(...)`, gdy instrukcja przypisuje taką stałą."""
    if isinstance(wezel, ast.Assign) and len(wezel.targets) == 1:
        cel: ast.expr = wezel.targets[0]
        wartosc: ast.expr | None = wezel.value
    elif isinstance(wezel, ast.AnnAssign):
        cel = wezel.target
        wartosc = wezel.value
    else:
        return None
    if not isinstance(cel, ast.Name) or not isinstance(wartosc, ast.Call):
        return None
    if isinstance(wartosc.func, ast.Name) and wartosc.func.id == "Podstawa":
        return cel.id, wartosc
    return None


def _podstawa_z_wywolania(wywolanie: ast.Call, plik: Path) -> Podstawa:
    if len(wywolanie.args) > len(_POLA_PODSTAWY):
        raise ValueError(f"{plik.name}:{wywolanie.lineno}: Podstawa ma za dużo argumentów")
    pola: dict[str, str] = {}
    for pole, argument in zip(_POLA_PODSTAWY, wywolanie.args):
        pola[pole] = _napis_argumentu(argument, plik, wywolanie.lineno)
    for slowo in wywolanie.keywords:
        nazwa = slowo.arg
        if nazwa is None or nazwa not in _POLA_PODSTAWY or nazwa in pola:
            raise ValueError(f"{plik.name}:{wywolanie.lineno}: Podstawa ma nieznany albo powtórzony argument {nazwa}")
        pola[nazwa] = _napis_argumentu(slowo.value, plik, wywolanie.lineno)
    if "eli" not in pola or "jednostka" not in pola:
        raise ValueError(f"{plik.name}:{wywolanie.lineno}: Podstawa bez eli albo jednostki")
    return Podstawa(eli=pola["eli"], jednostka=pola["jednostka"], cytat=pola.get("cytat", ""))


def _napis_argumentu(argument: ast.expr, plik: Path, wiersz: int) -> str:
    if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
        return argument.value
    raise ValueError(f"{plik.name}:{wiersz}: argument Podstawa nie jest napisem w kodzie")


def _podstawy_wersji(wersja: Mapping[str, object]) -> list[Podstawa]:
    surowe = _tablice(wersja, "podstawy")
    if "od_podstawa" in wersja:
        surowe = [_slownik(wersja, "od_podstawa"), *surowe]
    return [Podstawa(eli=_napis(p, "eli"), jednostka=_napis(p, "jednostka")) for p in surowe]


def _tablice(dane: Mapping[str, object], pole: str) -> list[Mapping[str, object]]:
    surowe = dane.get(pole, [])
    if not isinstance(surowe, list):
        raise ValueError(f"pole {pole} nie jest listą tabel")
    wynik: list[Mapping[str, object]] = []
    for wpis in surowe:
        if not isinstance(wpis, dict):
            raise ValueError(f"pole {pole} zawiera wpis, który nie jest tabelą")
        wynik.append(wpis)
    return wynik


def _slownik(dane: Mapping[str, object], pole: str) -> Mapping[str, object]:
    wartosc = dane.get(pole)
    if not isinstance(wartosc, dict):
        raise ValueError(f"pole {pole} nie jest tabelą")
    return wartosc


def _napis(dane: Mapping[str, object], pole: str) -> str:
    wartosc = dane.get(pole)
    if not isinstance(wartosc, str):
        raise ValueError(f"pole {pole} nie jest napisem")
    return wartosc
