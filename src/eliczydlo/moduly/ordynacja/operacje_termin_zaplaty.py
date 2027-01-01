"""Operacja sprawdzenia terminu zapłaty w umowie: formularz i karta wyniku, bez zapisu i bez reguł."""

from __future__ import annotations

from enum import Enum
from typing import Never

from eliczydlo.moduly.ordynacja.dane_handlowe import RodzajDluznika
from eliczydlo.moduly.ordynacja.dane_termin_zaplaty import SprawdzTerminZaplaty, WynikTerminuZaplaty
from eliczydlo.moduly.ordynacja.usluga_termin_zaplaty import termin_zaplaty
from eliczydlo.operacje.deklaracja import Menu, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_DLUZNIKA: tuple[tuple[Enum, str], ...] = (
    (RodzajDluznika.NIEPUBLICZNY, "Firma"),
    (RodzajDluznika.PUBLICZNY, "Podmiot publiczny"),
    (RodzajDluznika.PUBLICZNY_LECZNICZY, "Publiczny podmiot leczniczy"),
)


def _zdanie(w: WynikTerminuZaplaty) -> str:
    return (
        f"Zapłata najpóźniej {w.najpozniejszy_dzien_zaplaty:%d.%m.%Y}. "
        f"Opóźnienie liczy się od {w.pierwszy_dzien_opoznienia:%d.%m.%Y}."
    )


OPERACJE: tuple[Operacja[SprawdzTerminZaplaty, WynikTerminuZaplaty, Never, Never], ...] = (
    Operacja(
        klucz="ordynacja.termin_zaplaty_sprawdz",
        nazwa="Termin zapłaty w umowie",
        opis="Sprawdza termin zapłaty z umowy między firmami: najpóźniejszy dzień zapłaty i początek opóźnienia",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzTerminZaplaty,
        wykonaj=termin_zaplaty,
        pola=(
            PoleWejscia(nazwa="zawarcie", etykieta="Dzień zawarcia umowy"),
            PoleWejscia(
                nazwa="dluznik",
                etykieta="Kto ma zapłacić",
                podpowiedz="Prywatna przychodnia albo szpital to zwykła firma.",
                nazwy=_NAZWY_DLUZNIKA,
            ),
            PoleWejscia(
                nazwa="duzy_wobec_mniejszego",
                etykieta="Czy dłużnik jest dużym przedsiębiorcą, a wierzyciel mniejszym?",
            ),
            PoleWejscia(nazwa="otrzymanie", etykieta="Dzień otrzymania towaru lub usługi"),
            PoleWejscia(nazwa="doreczenie", etykieta="Dzień doręczenia faktury", nieobowiazkowe=True),
            PoleWejscia(nazwa="badanie_zakonczone", etykieta="Dzień zakończenia badania towaru", nieobowiazkowe=True),
            PoleWejscia(nazwa="termin_umowny", etykieta="Ostatni dzień zapłaty według umowy"),
            PoleWejscia(
                nazwa="dluzszy_uzgodniony",
                etykieta="Czy dłuższy termin ustalono wyraźnie i uczciwie?",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        menu=Menu(grupa="Rozrachunki", kolejnosc=60),
    ),
)
