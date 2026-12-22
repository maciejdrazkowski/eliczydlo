"""Napisy dla szablonów: strona pokazuje gotowe napisy, nie liczy (reguła 16).

Adaptery i usługi oddają kwoty jako `Decimal`, a daty jako `date`/napisy
ISO; trasa zamienia je tu na napisy przed renderem, dokładnie tymi samymi
funkcjami co okno (`core.kwoty.formatuj_kwote`). Typy wartości są `Any`,
bo `web/**` nie importuje `decimal` (reguła 12) — funkcja nie robi na nich
żadnego działania, tylko je formatuje.
"""

from __future__ import annotations

import re
from typing import Any

from eliczydlo.bledy import BladProgramuError, KpirError
from eliczydlo.core.kwoty import formatuj_kwote

WALUTA = "zł"

#: Separator tysięcy na stronie: wąska twarda spacja (U+202F), jak w
#: polskiej typografii. Tylko warstwa strony — `core.kwoty.formatuj_kwote`
#: (CSV, wydruki, okno) zostaje bez separatora.
SEPARATOR_TYSIECY = "\u202f"


def _z_separatorem(napis: str) -> str:
    """`-12950,50` → `-12 950,50` (grupy po trzy cyfry od przecinka)."""
    znak = "-" if napis.startswith("-") else ""
    calosc, _, grosze = napis.lstrip("-").partition(",")
    grupy: list[str] = []
    while len(calosc) > 3:
        grupy.insert(0, calosc[-3:])
        calosc = calosc[:-3]
    grupy.insert(0, calosc)
    wynik = znak + SEPARATOR_TYSIECY.join(grupy)
    return f"{wynik},{grosze}" if grosze else wynik


def oznaczenie_waluty(kod: Any) -> str:
    """Kod waluty faktury → napis przy kwocie: PLN to `zł`, obca waluta to swój kod ISO (`EUR`).
    Pusty kod to PLN, tak jak w adapterze (`pola.get("waluta") or "PLN"`)."""
    kod_norm = str(kod or "").strip().upper()
    return WALUTA if kod_norm in ("", "PLN") else kod_norm


def kwota(wartosc: Any, waluta: str = WALUTA) -> str:
    """`Decimal("12950.5")` → `12 950,50 zł` (separator tysięcy U+202F,
    reszta jak w oknie); `waluta` to napis z `oznaczenie_waluty`, więc faktura
    w EUR pokazuje `1 230,00 EUR`. `None` → pusty napis, bo brak kwoty nie jest
    zerem."""
    if wartosc is None:
        return ""
    return f"{_z_separatorem(formatuj_kwote(wartosc))} {waluta}"


def kwota_encji(wartosc: Any, kod_waluty: Any) -> str:
    """Kwota encji z listy do powiązania: `zł` dla PLN, kod ISO dla obcej waluty (`1 230,00 EUR`). Bez znanej waluty
    sama liczba, bo `zł` byłby zgadywaniem. `None` w kwocie to pusty napis."""
    if wartosc is None:
        return ""
    if kod_waluty is None:
        return _z_separatorem(formatuj_kwote(wartosc))
    return kwota(wartosc, oznaczenie_waluty(kod_waluty))


def euro(wartosc: Any) -> str:
    """`Decimal("100000")` → `100 000,00 euro` (kwota w euro z limitu i obrotu SME); `None` → pusty napis."""
    if wartosc is None:
        return ""
    return f"{_z_separatorem(formatuj_kwote(wartosc))} euro"


def kwota_do_przelewu(wartosc: Any, zapas: str = "") -> str:
    """`Decimal("1862")` → `1862,00` — kwota do przepisania albo wklejenia do
    banku, DRA/ePłatnika: bez separatora tysięcy i bez waluty, bo systemy
    zewnętrzne nie przyjmują spacji w kwocie. `None` (kwota nieznana) →
    `zapas`; brak wiedzy nie staje się zerem."""
    return zapas if wartosc is None else formatuj_kwote(wartosc)


def kwota_lub_tekst(wartosc: Any, zapas: str) -> str:
    """`kwota(wartosc)`, a gdy usługa nie podała liczby (kwota nieznana: `None`)
    — gotowy napis usługi (`—`, `Nie dotyczy`); brak wiedzy nie staje się zerem."""
    return zapas if wartosc is None else kwota(wartosc)


def tekst(wartosc: Any) -> str:
    """`None` → pusty napis; reszta przez `str` (daty ISO zostają ISO)."""
    return "" if wartosc is None else str(wartosc)


def tak_nie(wartosc: bool | None) -> str:
    return "" if wartosc is None else ("tak" if wartosc else "nie")


#: Wstęp zdania dla odmów, których treść sama nie mówi, czego dotyczy.
#: Dopasowanie idzie po klasie dziedziny i kodzie powodu (nazwa klasy
#: wyjątku nie trafia na ekran); nieznany kod pokazuje samą treść odmowy.
_WSTEP_ODMOWY: tuple[tuple[type[BaseException], str, str], ...] = (
    (KpirError, "kpir.rok_niekompletny", "Rok nie jest jeszcze kompletny. "),
)

#: Odmowy domenowe (brak stawek, miesiąc niegotowy, zły napis kwoty…) to
#: odmowy programu (`BladProgramuError` dziedziczy po `RuntimeError`, a
#: `NieprawidloweDaneError` dodatkowo po `ValueError`). Każdy inny
#: wyjątek (`TypeError`, `KeyError`, `sqlite3.Error`…) to błąd programu:
#: strona nie pokazuje jego treści, tylko odsyła do logu.
ODMOWY_DOMENOWE: tuple[type[Exception], ...] = (
    RuntimeError,
    ValueError,
)

BLAD_PROGRAMU = "Błąd programu — szczegóły w logu."

#: SHA-256 pliku z wydruku, który wraca z formularza (pobranie, odnotowanie).
SKROT_SHA256 = re.compile(r"[0-9a-f]{64}")


def odmowa_xml(
    blad: BaseException, *, wstep: str = "Plik XML nie powstał. ", polecenie_cli: str = "podatki pit36l-xml"
) -> str:
    """Odmowa domeny dla strony: tylko pierwszy wiersz komunikatu. Dalsze
    wiersze błędu schematu XSD mogą cytować wartości z pliku (NIP, nazwisko,
    datę urodzenia, PESEL w DRA), więc zostają w wierszu poleceń."""
    tresc = opis_odmowy(blad)
    pierwszy, reszta = tresc.partition("\n")[::2]
    if reszta:
        pierwszy = pierwszy.rstrip(":. ") + f". Szczegóły podaje wiersz poleceń (`{polecenie_cli}`)."
    # Notatki usługi (`add_note`), np. że poprzedni plik dostał nazwę „.nieaktualny”.
    notatki = "".join(f" {n}" for n in getattr(blad, "__notes__", ()))
    return wstep + pierwszy + notatki


def opis_odmowy(blad: BaseException) -> str:
    """Odmowa domeny jako zwykłe zdanie po polsku (bez nazwy wyjątku)."""
    tresc = str(blad).strip() or "Operacja została odrzucona."
    if tresc[-1] not in ".!?…":
        tresc += "."
    kod = blad.kod if isinstance(blad, BladProgramuError) else ""
    wstep = next(
        (
            tekst
            for klasa, kod_wzorca, tekst in _WSTEP_ODMOWY
            if isinstance(blad, klasa) and kod == kod_wzorca
        ),
        "",
    )
    return wstep + tresc
