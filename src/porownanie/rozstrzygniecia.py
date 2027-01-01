"""Rozstrzygnięte różnice porównania: wpisy TOML, które mówią, czemu nowy wynik różni się od starego."""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum
from pathlib import Path

from porownanie.model import Obserwacja, Rodzaj, Roznica
from przyklady.format import Oczekiwane, Przyklad

KATALOG = Path(__file__).resolve().parent / "rozstrzygniecia"
PREFIKS_PRZYKLADU = "przyklad:"

type WartoscOczekiwana = Decimal | date | bool | str


class Racja(Enum):
    NOWY = "NOWY"
    OBA_DOPUSZCZALNE = "OBA_DOPUSZCZALNE"


class BladRozstrzygniecia(Exception):
    """Plik wpisu ma zły kształt. Wiadomość podaje plik i pole."""


@dataclass(frozen=True, slots=True)
class Miejsce:
    przypadek: str
    pole: str
    stary: Obserwacja
    nowy: Obserwacja
    rachunek: str


@dataclass(frozen=True, slots=True)
class Rozstrzygniecie:
    racja: Racja
    przyklad: str
    opis: str
    miejsca: tuple[Miejsce, ...]


def wczytaj(modul: str) -> tuple[Rozstrzygniecie, ...]:
    """Czyta wpisy modułu w kolejności nazw plików. Brak katalogu oznacza brak wpisów."""
    return tuple(_czytaj(plik) for plik in sorted((KATALOG / modul).glob("*.toml")))


def lista_zmian(modul: str) -> str:
    """Jedno zdanie na wpis, z opisem przeznaczonym dla użytkownika programu."""
    return "".join(f"{wpis.opis}\n" for wpis in wczytaj(modul))


def zastosuj(
    roznice: tuple[Roznica, ...],
    rozstrzygniecia: tuple[Rozstrzygniecie, ...],
    przyklady: tuple[Przyklad, ...],
    przypadki: frozenset[str],
) -> tuple[str, ...]:
    """Zwraca braki wpisów. Pusta krotka znaczy, że każdy wpis jest kompletny i aktualny.

    Sprawdza tylko wpisy o przypadkach z tego przebiegu (`przypadki`), bo wpis innego przebiegu nie ma tu swoich różnic.
    Wpis o przypadku z przebiegu, którego różnica zniknęła, zostaje zgłoszony jako nieaktualny.
    """
    po_id = {p.id: p for p in przyklady}
    braki: list[str] = []
    for wpis in rozstrzygniecia:
        if _sprawdzany(wpis, przypadki, po_id):
            braki.extend(_braki_wpisu(wpis, roznice, po_id))
    return tuple(braki)


def _sprawdzany(wpis: Rozstrzygniecie, przypadki: frozenset[str], przyklady: Mapping[str, Przyklad]) -> bool:
    if any(m.przypadek in przypadki for m in wpis.miejsca):
        return True
    # Przykład bez [sprawdzenie] albo bez istnienia nie trafia do przebiegu, więc jego wpis sprawdza się tu,
    # a błąd nazywa przykład. Bez tego wpis znikałby po cichu. Wpis firmowy (bez przykładu) sprawdza bieg firmy.
    if not wpis.przyklad:
        return False
    przyklad = przyklady.get(wpis.przyklad)
    return przyklad is None or przyklad.sprawdzenie is None

def _braki_wpisu(
    wpis: Rozstrzygniecie,
    roznice: tuple[Roznica, ...],
    przyklady: Mapping[str, Przyklad],
) -> tuple[str, ...]:
    if not wpis.przyklad:
        # Wpis firmowy nie ma przykładu, bo rozstrzyga różnicę firmy (przed przełączeniem), a nie przykład z przepisu.
        return _braki_firmowego(wpis, roznice)
    przyklad = przyklady.get(wpis.przyklad)
    if przyklad is None:
        return (f"{wpis.przyklad}: wpis bez przykładu",)
    sprawdzenie = przyklad.sprawdzenie
    if sprawdzenie is None:
        return (f"{wpis.przyklad}: przykład bez [sprawdzenie]",)

    id_przypadku = f"{PREFIKS_PRZYKLADU}{wpis.przyklad}"
    braki: list[str] = []
    pierwsze = wpis.miejsca[0]
    # Przykład jest pierwszym miejscem, bo to on pokazuje, że nowy wynik jest poprawny.
    # Wyjątek to stary program bez funkcji, którego wynik nie istnieje do porównania.
    if pierwsze.przypadek != id_przypadku and pierwsze.stary.rodzaj is not Rodzaj.BRAK_FUNKCJI:
        braki.append(f"{wpis.przyklad}: pierwsze miejsce nie jest przykładem")
    for miejsce in wpis.miejsca:
        if miejsce.przypadek == id_przypadku:
            if not _wynik_zgodny(miejsce.nowy, sprawdzenie.oczekiwane):
                braki.append(f"{wpis.przyklad}: wynik przykładu różni się od nowego")
        elif not miejsce.rachunek:
            # Rachunek na miejscu firmowym pokazuje użytkownikowi, skąd wzięła się kwota.
            braki.append(f"{wpis.przyklad}: miejsce {miejsce.przypadek} bez rachunek")
        if not _aktualne(miejsce, roznice):
            braki.append(
                f"{wpis.przyklad}: miejsce {miejsce.przypadek} {miejsce.pole} "
                "nie zgadza się z porównaniem"
            )
    return tuple(braki)


def _braki_firmowego(wpis: Rozstrzygniecie, roznice: tuple[Roznica, ...]) -> tuple[str, ...]:
    braki: list[str] = []
    for miejsce in wpis.miejsca:
        if not miejsce.przypadek.startswith("firma:"):
            braki.append(f"{wpis.opis[:40]}: miejsce {miejsce.przypadek} bez przykładu nie jest firmowe")
        if not miejsce.rachunek:
            braki.append(f"{miejsce.przypadek}: miejsce firmowe bez rachunek")
        if not _aktualne(miejsce, roznice):
            braki.append(f"{miejsce.przypadek} {miejsce.pole} nie zgadza się z porównaniem")
    return tuple(braki)


def _wynik_zgodny(nowy: Obserwacja, oczekiwane: Oczekiwane) -> bool:
    if nowy.rodzaj is Rodzaj.ODMOWA:
        return oczekiwane.odmowa is not None and oczekiwane.odmowa.kod == nowy.wartosc
    wartosci: dict[str, WartoscOczekiwana] = {
        **dict(oczekiwane.kwoty),
        **dict(oczekiwane.ustalenia),
    }
    if nowy.rodzaj is Rodzaj.WYNIK:
        # Wynik złożony z kilku pól zapisuje się jako `pole=wartość; pole=wartość`.
        return all(_para_zgodna(para, wartosci) for para in nowy.wartosc.split("; "))
    return _pole_zgodne(nowy.pole, nowy.wartosc, wartosci)


def _para_zgodna(para: str, wartosci: Mapping[str, WartoscOczekiwana]) -> bool:
    klucz, znak, wartosc = para.partition("=")
    return bool(znak) and _pole_zgodne(klucz, wartosc, wartosci)


# Wartość „nie ma” mówi wprost, że wynik nie ma tego pola. Zgadza się tylko wtedy, gdy przykład tego pola nie wymienia,
# bo klucze `[sprawdzenie]` są równe kluczom wyniku (kontrakt FE, punkt 4). Pominięte pole (brak w obserwacji) to dalej błąd.
BRAK_POLA_WYNIKU = "nie ma"


def _pole_zgodne(
    klucz: str, wartosc: str, wartosci: Mapping[str, WartoscOczekiwana]
) -> bool:
    if wartosc == BRAK_POLA_WYNIKU:
        return klucz not in wartosci
    return klucz in wartosci and _zgodna(wartosc, wartosci[klucz])


def _zgodna(wartosc: str, oczekiwana: WartoscOczekiwana) -> bool:
    if isinstance(oczekiwana, Decimal):
        liczba = _liczba(wartosc)
        return liczba is not None and liczba == oczekiwana
    if isinstance(oczekiwana, bool):
        return wartosc == ("true" if oczekiwana else "false")
    if isinstance(oczekiwana, date):
        return wartosc == oczekiwana.isoformat()
    return wartosc == oczekiwana


def _aktualne(miejsce: Miejsce, roznice: tuple[Roznica, ...]) -> bool:
    # Wpis przestaje pasować, gdy zmieni się którakolwiek ze stron różnicy.
    return any(
        r.przypadek == miejsce.przypadek
        and r.pole == miejsce.pole
        and _ta_sama(r.stary, miejsce.stary)
        and _ta_sama(r.nowy, miejsce.nowy)
        for r in roznice
    )


def _ta_sama(a: Obserwacja, b: Obserwacja) -> bool:
    return a.rodzaj is b.rodzaj and _rowna(a.rodzaj, a.wartosc, b.wartosc)


def _rowna(rodzaj: Rodzaj, a: str, b: str) -> bool:
    # Kwoty porównuje się jako liczby, więc `500` i `500.00` są tą samą wartością.
    if rodzaj in (Rodzaj.KWOTA, Rodzaj.LICZBA):
        liczba = _liczba(a)
        return liczba is not None and liczba == _liczba(b)
    return a == b


def _liczba(tekst: str) -> Decimal | None:
    try:
        liczba = Decimal(tekst)
    except InvalidOperation:
        return None
    return liczba if liczba.is_finite() else None


def _czytaj(plik: Path) -> Rozstrzygniecie:
    try:
        tab: Mapping[str, object] = tomllib.loads(plik.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as blad:
        raise BladRozstrzygniecia(f"{plik.name}: niepoprawny TOML: {blad}") from blad
    _klucze(plik, "wpis", tab, frozenset({"racja", "opis", "miejsce"}), frozenset({"przyklad"}))
    miejsca = tuple(_miejsce(plik, v) for v in _lista(plik, "miejsce", tab["miejsce"]))
    if not miejsca:
        raise BladRozstrzygniecia(f"{plik.name}: miejsce: brak miejsc")
    return Rozstrzygniecie(
        racja=_racja(plik, tab["racja"]),
        przyklad=_napis(plik, "przyklad", tab["przyklad"]) if "przyklad" in tab else "",
        opis=_napis(plik, "opis", tab["opis"]),
        miejsca=miejsca,
    )


def _racja(plik: Path, v: object) -> Racja:
    if isinstance(v, str) and v in Racja.__members__:
        return Racja[v]
    raise BladRozstrzygniecia(f"{plik.name}: racja: oczekiwano NOWY albo OBA_DOPUSZCZALNE")


def _miejsce(plik: Path, v: object) -> Miejsce:
    tab = _tabela(plik, "miejsce", v)
    _klucze(
        plik,
        "miejsce",
        tab,
        frozenset({"przypadek", "pole", "stary", "nowy"}),
        frozenset({"rachunek"}),
    )
    pole = _napis(plik, "miejsce.pole", tab["pole"])
    rachunek = _tekst(plik, "miejsce.rachunek", tab["rachunek"]) if "rachunek" in tab else ""
    return Miejsce(
        przypadek=_napis(plik, "miejsce.przypadek", tab["przypadek"]),
        pole=pole,
        stary=_obserwacja(plik, "miejsce.stary", tab["stary"], pole),
        nowy=_obserwacja(plik, "miejsce.nowy", tab["nowy"], pole),
        rachunek=rachunek,
    )


def _obserwacja(plik: Path, pole_tabeli: str, v: object, pole: str) -> Obserwacja:
    tab = _tabela(plik, pole_tabeli, v)
    _klucze(plik, pole_tabeli, tab, frozenset({"rodzaj", "wartosc"}))
    nazwa = tab["rodzaj"]
    if not (isinstance(nazwa, str) and nazwa in Rodzaj.__members__):
        raise BladRozstrzygniecia(f"{plik.name}: {pole_tabeli}.rodzaj: nieznany rodzaj")
    rodzaj = Rodzaj[nazwa]
    wartosc = _tekst(plik, f"{pole_tabeli}.wartosc", tab["wartosc"])
    if rodzaj in (Rodzaj.KWOTA, Rodzaj.LICZBA) and _liczba(wartosc) is None:
        raise BladRozstrzygniecia(f"{plik.name}: {pole_tabeli}.wartosc: oczekiwano liczby")
    return Obserwacja(pole=pole, rodzaj=rodzaj, wartosc=wartosc)


def _klucze(
    plik: Path,
    pole: str,
    tab: Mapping[str, object],
    wymagane: frozenset[str],
    opcjonalne: frozenset[str] = frozenset(),
) -> None:
    for klucz in tab:
        if klucz not in wymagane and klucz not in opcjonalne:
            raise BladRozstrzygniecia(f"{plik.name}: {pole}: nieznane pole {klucz}")
    for klucz in wymagane:
        if klucz not in tab:
            raise BladRozstrzygniecia(f"{plik.name}: {pole}: brak pola {klucz}")


def _tabela(plik: Path, pole: str, v: object) -> Mapping[str, object]:
    if not isinstance(v, Mapping):
        raise BladRozstrzygniecia(f"{plik.name}: {pole}: oczekiwano tabeli")
    return v


def _lista(plik: Path, pole: str, v: object) -> list[object]:
    if not isinstance(v, list):
        raise BladRozstrzygniecia(f"{plik.name}: {pole}: oczekiwano listy tabel")
    return v


def _tekst(plik: Path, pole: str, v: object) -> str:
    if not isinstance(v, str):
        raise BladRozstrzygniecia(f"{plik.name}: {pole}: oczekiwano napisu")
    return v


def _napis(plik: Path, pole: str, v: object) -> str:
    tekst = _tekst(plik, pole, v)
    if not tekst.strip():
        raise BladRozstrzygniecia(f"{plik.name}: {pole}: napis jest pusty")
    return tekst
