"""Małe składniki widoku wspólne dla ekranów: plakietki w komórkach
tabel i zakładki miesięcy.

Tylko warstwa strony. Szablon niczego nie wybiera ani nie liczy (reguła 16):
rodzaj plakietki, liczniki zakładek i adresy przychodzą stąd jako gotowe
napisy. Tekst plakietki zawsze równa się opisowi z adaptera, więc testy
porównujące tekst komórki z `status_opis` nadal stoją.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from fastapi import HTTPException
from markupsafe import Markup, escape

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.faktury.widok import STATUSY_BEZ_KSIEGOWANIA

#: Rodzaje plakietek zdefiniowane w `static/styl.css` (`.plakietka-<rodzaj>`).
RODZAJE = ("ok", "uwaga", "blad", "info", "neutralny")

#: Status faktury sprzedaży (`faktury.widok._OPIS_STATUSU`, klucz = kod
#: statusu w bazie) → rodzaj plakietki. Nieznany kod = „neutralny”.
_RODZAJ_STATUSU_SPRZEDAZY = {
    "przyjeta": "ok",
    "wyslana": "info",
    "robocza": "uwaga",
    "offline": "uwaga",
    "odrzucona": "blad",
}

_MIESIACE = (
    "Styczeń",
    "Luty",
    "Marzec",
    "Kwiecień",
    "Maj",
    "Czerwiec",
    "Lipiec",
    "Sierpień",
    "Wrzesień",
    "Październik",
    "Listopad",
    "Grudzień",
)


def nr_ksef_html(nr: str | None) -> Markup:
    """Numer KSeF w komórce: łamie się po myślnikach (`<wbr>` nie zmienia tekstu)."""
    return Markup('<span class="nr-ksef">{}</span>').format(Markup("-<wbr>").join(escape(c) for c in (nr or "").split("-")))


def plakietka(rodzaj: str, tekst: str) -> Markup:
    """Plakietka statusu jako HTML komórki (tekst jest escapowany)."""
    rodzaj = rodzaj if rodzaj in RODZAJE else "neutralny"
    return Markup('<span class="plakietka plakietka-{}">{}</span>').format(rodzaj, tekst)


def plakietka_statusu_sprzedazy(status: str, opis: str) -> Markup:
    return plakietka(_RODZAJ_STATUSU_SPRZEDAZY.get(status, "neutralny"), opis)


def plakietka_statusu_zakupu(w: Any) -> Markup:
    """Status faktury zakupu z wiersza adaptera; kolejność jak w
    `ksef.widok._opis_statusu` (wycofana wygrywa, potem kwarantanna XSD, a pominięcie dopiero potem)."""
    if w.wycofana:
        rodzaj = "neutralny"
    elif w.status_walidacji_xsd == "blad":
        rodzaj = "blad"
    elif w.status_walidacji_xsd == "nieznany":
        rodzaj = "uwaga"
    elif w.pominieta:
        rodzaj = "neutralny"
    elif w.status_ksiegowania == "zaksiegowana":
        rodzaj = "ok"
    else:
        rodzaj = "uwaga"
    return plakietka(rodzaj, w.status_opis)


def plakietka_ksiegowania(braki: str, status: str) -> Markup:
    """Kolumna „Księgi”: komplet = zielona, braki = pomarańczowa (tekst jak w oknie).

    Faktura przerwana albo odrzucona nie weszła do ksiąg, więc dostaje myślnik zamiast „komplet”.
    """
    if braki:
        return plakietka("uwaga", f"BRAK: {braki}")
    if status in STATUSY_BEZ_KSIEGOWANIA:
        return plakietka("neutralny", "—")
    return plakietka("ok", "komplet")


def dzien_z_formularza(napis: str, pole: str) -> date:
    """Dzień z pola formularza w postaci RRRR-MM-DD. Pusty albo zły zapis to odmowa z nazwą pola,
    a nie zgadywanie (reguła 5)."""
    try:
        return date.fromisoformat(napis.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"{pole}: podaj dzień w postaci RRRR-MM-DD.", kod="web.formularz_dzien"
        ) from None


def numer_z_formularza(napis: str, pole: str) -> int:
    """Numer (id wiersza) z pola formularza. Pusty albo nie-liczba to odmowa z nazwą pola."""
    tekst = napis.strip()
    if not tekst.isdigit():
        raise NieprawidloweDaneError(f"{pole}: podaj numer całkowity.", kod="web.formularz_numer")
    return int(tekst)


def miesiac_z_zapytania(napis: str | None) -> str | None:
    """Filtr miesiąca z `?miesiac=MM`; pusty = bez filtra, zły zapis = 400."""
    if not napis:
        return None
    if len(napis) == 2 and napis.isdigit() and 1 <= int(napis) <= 12:
        return napis
    raise HTTPException(status_code=400, detail="Miesiąc musi mieć postać od 01 do 12.")


def zakladki_miesiecy(
    daty: Iterable[str | None], adres: str, rok: str, wybrany: str | None, okres: str
) -> list[dict[str, Any]]:
    """Zakładki „Wszystkie” + miesiące, w których są dokumenty (po `RRRR-MM-DD`
    daty), z licznikami jako napisami. `adres` to ścieżka ekranu; wybrany
    miesiąc bez dokumentów też dostaje zakładkę (żeby dało się z niej wrócić)."""
    liczniki: dict[str, int] = {}
    wszystkie = 0
    for d in daty:
        wszystkie += 1
        if d and len(d) >= 7:
            liczniki[d[5:7]] = liczniki.get(d[5:7], 0) + 1
    if wybrany is not None:
        liczniki.setdefault(wybrany, 0)
    zakladki: list[dict[str, Any]] = [
        {"etykieta": "Wszystkie", "licznik": str(wszystkie), "adres": f"{adres}?rok={rok}&okres={okres}", "aktywna": wybrany is None}
    ]
    for mm in sorted(liczniki):
        zakladki.append(
            {
                "etykieta": _MIESIACE[int(mm) - 1],
                "licznik": str(liczniki[mm]),
                "adres": f"{adres}?rok={rok}&miesiac={mm}&okres={okres}",
                "aktywna": mm == wybrany,
            }
        )
    return zakladki


def w_miesiacu(data: str | None, miesiac: str | None) -> bool:
    """Czy data `RRRR-MM-DD` wypada w miesiącu `MM` (brak filtra = tak)."""
    return miesiac is None or (data is not None and data[5:7] == miesiac)
