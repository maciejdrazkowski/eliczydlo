"""Operacje plików po przeniesieniu: lista brakujących plików i ponowienie zapisu oczekujących."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_pliki
from eliczydlo.moduly.rdzen.dane_pliki import BrakujacyPlik, PokazPliki, PonowPliki, StanPlikow, WynikPonowienia
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Menu, Operacja, Skutek, WynikKarta, WynikLista

_KOLUMNY_BRAKUJACYCH: tuple[KolumnaWyniku[BrakujacyPlik], ...] = (
    KolumnaWyniku("nazwa", "Dokument"),
    KolumnaWyniku("sciezka", "Zapisana ścieżka"),
)

# Bez jawnego typu mypy nie wnioskuje typu operacji, której P zostaje Never.
type OperacjaStanuPlikow = Operacja[PokazPliki, StanPlikow, BrakujacyPlik, Never]

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaPonowieniaPlikow = Operacja[PonowPliki, WynikPonowienia, Never, Never]


def zdanie_ponowienia(w: WynikPonowienia) -> str:
    czesci: list[str] = []
    if w.zapisane:
        czesci.append(f"Zapisano: {', '.join(w.zapisane)}.")
    if w.nieudane:
        czesci.append("Nie zapisano: " + " ".join(_z_kropka(przyczyna) for przyczyna in w.nieudane))
    return " ".join(czesci) if czesci else "Nie ma plików czekających na zapis."


def _z_kropka(tekst: str) -> str:
    return tekst if tekst.endswith(".") else f"{tekst}."


OPERACJE_PLIKOW: tuple[OperacjaStanuPlikow | OperacjaPonowieniaPlikow, ...] = (
    Operacja(
        klucz="rdzen.pliki_stan",
        nazwa="Brakujące pliki",
        opis="Wymienia pliki firmy, których nie ma na dysku, i podaje wzór wpisu zamiany dla brakującego katalogu.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPliki,
        wykonaj=usluga_pliki.stan_plikow,
        pola=(),
        wynik=WynikLista(
            kolumny=_KOLUMNY_BRAKUJACYCH,
            pusto="Wszystkie pliki są na miejscu.",
        ),
        menu=Menu("Ustawienia", 45),
    ),
    Operacja(
        klucz="rdzen.pliki_ponow",
        nazwa="Ponów zapis plików",
        opis="Zapisuje na dysk pliki czekające w bazie. Zapisany plik znika z kolejki, nieudany zostaje.",
        skutek=Skutek.ZAPIS,
        polecenie=PonowPliki,
        wykonaj=usluga_pliki.ponow_pliki,
        pola=(),
        wynik=WynikKarta(zdanie=zdanie_ponowienia),
        cofniecie="Zapisany plik możesz usunąć z dysku, księgi się nie zmienią.",
    ),
)
