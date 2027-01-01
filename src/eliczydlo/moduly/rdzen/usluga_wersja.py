"""Usługa nowej wersji: odczyt numeru wydania, porównanie i odmowy. Sprawdzenie niczego nie zapisuje w księgach."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from eliczydlo import __version__
from eliczydlo.moduly.rdzen.dane_wersja import SprawdzWersje, WynikWersji
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.wersja_nieznana",
    "rdzen.wersja_nieczytelna",
)

# Numer wydania: opcjonalne `v`, potem co najmniej dwie liczby rozdzielone kropkami. Tylko cyfry ASCII,
# bo `int` przyjąłby też cyfry innych alfabetów, a wtedy liczba nie byłaby tym, co wpisał wydawca.
_NUMER = re.compile(r"v?([0-9]+(?:\.[0-9]+)+)")
_ZRODLO_SYSTEMD = "systemd-credentials"
_CO_DALEJ_LOKALNIE = "Zamknij program i uruchom nowy instalator. Kopia ksiąg powstanie przed ich aktualizacją."
_CO_DALEJ_SERWER = "Nową wersję instaluje administrator serwera."


def wersja_programu() -> str:
    return __version__


def na_serwerze(config: Path) -> bool:
    """Prawda, gdy hasła firmy czyta systemd na serwerze. Wtedy nową wersję instaluje administrator serwera."""
    with config.open("rb") as plik:
        dane = tomllib.load(plik)
    sekrety = dane.get("sekrety", {})
    zrodlo = sekrety.get("zrodlo") if isinstance(sekrety, dict) else None
    return isinstance(zrodlo, str) and zrodlo == _ZRODLO_SYSTEMD


def porownaj_wersje(a: str, b: str) -> int:
    """Ujemne, gdy `a` jest starsza od `b`, zero przy tej samej wersji, dodatnie, gdy nowsza.

    Porównują się liczby, nie napisy, więc `v0.10.0` jest nowsza od `0.9.0`. Krótszy numer dopełnia się zerami,
    więc `0.2` i `v0.2.0` to jedna wersja. Numer spoza formatu to `ValueError`, bo wołający sprawdza go wcześniej.
    """
    liczby_a = _liczby(a)
    liczby_b = _liczby(b)
    dlugosc = max(len(liczby_a), len(liczby_b))
    dopelnione_a = liczby_a + (0,) * (dlugosc - len(liczby_a))
    dopelnione_b = liczby_b + (0,) * (dlugosc - len(liczby_b))
    return (dopelnione_a > dopelnione_b) - (dopelnione_a < dopelnione_b)


def sprawdz_wersje(k: Kontekst, p: SprawdzWersje) -> WynikWersji:
    """Jedno zapytanie o najnowsze wydanie i porównanie z wersją programu.

    Odmowa, gdy numer albo adres wydania są nieczytelne. Awarię sieci zgłasza sam port.
    """
    lokalna = wersja_programu()
    wydanie = k.porty.wydania.najnowsze()
    if not (_czytelny(lokalna) and _czytelny(wydanie.numer) and _adres_github(wydanie.adres)):
        raise odmowa_nieczytelna()
    return WynikWersji(
        lokalna=lokalna,
        najnowsza=wydanie.numer,
        jest_nowa=porownaj_wersje(wydanie.numer, lokalna) > 0,
        adres=wydanie.adres,
        co_dalej=_CO_DALEJ_SERWER if na_serwerze(k.config) else _CO_DALEJ_LOKALNIE,
    )


def odmowa_nieznana() -> Odmowa:
    """Sieć nie dała odpowiedzi, więc nie wiadomo, czy wydanie jest nowsze."""
    return Odmowa(
        kod="rdzen.wersja_nieznana",
        komunikat="Nie udało się sprawdzić nowej wersji.",
        co_dalej="Spróbuj później.",
    )


def odmowa_nieczytelna() -> Odmowa:
    """Odpowiedź przyszła, ale nie ma w niej numeru ani adresu wydania, które program rozumie."""
    return Odmowa(
        kod="rdzen.wersja_nieczytelna",
        komunikat="Program nie rozumie numeru wydania.",
        co_dalej="Sprawdź wydania na stronie projektu.",
    )


def _czytelny(numer: str) -> bool:
    return _NUMER.fullmatch(numer) is not None


def _liczby(numer: str) -> tuple[int, ...]:
    dopasowanie = _NUMER.fullmatch(numer)
    if dopasowanie is None:
        raise ValueError(f"{numer!r} nie jest numerem wydania")
    return tuple(int(czesc) for czesc in dopasowanie.group(1).split("."))


def _adres_github(adres: str) -> bool:
    # Adres wydania trafia do okna jako odnośnik, więc przyjmuje się tylko HTTPS z hosta github.com.
    try:
        czesci = urlsplit(adres)
    except ValueError:
        return False
    return czesci.scheme == "https" and czesci.hostname == "github.com"
