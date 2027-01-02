"""Operacja sprawdzenia korekty dokumentów ZUS. Nic nie zapisuje, pokazuje tylko, czy korygować i do kiedy."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.zus import usluga_korekta
from eliczydlo.moduly.zus.dane_korekta import DaneKorekty, PrzyczynaKorekty
from eliczydlo.moduly.zus.reguly_korekta import KLUCZ_TERMINU, KLUCZ_TERMINU_PO_KONTROLI
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaKorekty = Operacja[DaneKorekty, Obliczenie, Never, Never]

_NAZWY_PRZYCZYNY = (
    (PrzyczynaKorekty.WLASNA, "Stwierdzenie w firmie"),
    (PrzyczynaKorekty.ZAWIADOMIENIE, "Zawiadomienie ZUS o nieprawidłowości"),
    (PrzyczynaKorekty.DECYZJA, "Prawomocna decyzja ZUS"),
    (PrzyczynaKorekty.KONTROLA, "Protokół kontroli ZUS"),
)


def _zdanie(w: Obliczenie) -> str:
    if w.ustalenie("korekta_wymagana").wartosc is False:
        return "Korekty nie trzeba składać. Różnica mieści się w progu."
    termin = w.termin(KLUCZ_TERMINU)
    if termin is None:
        termin = w.termin(KLUCZ_TERMINU_PO_KONTROLI)
    if termin is None:
        raise ValueError("Obliczenie korekty wymaga terminu, a nie ma go w wyniku.")
    if w.ustalenie("raport_korygujacy").wartosc is True:
        return f"Złóż korektę deklaracji i raport korygujący najpóźniej {termin.dzien:%d.%m.%Y}."
    return f"Złóż korektę samej deklaracji najpóźniej {termin.dzien:%d.%m.%Y}."


OPERACJE: tuple[OperacjaKorekty, ...] = (
    Operacja(
        klucz="zus.korekta_sprawdz",
        nazwa="Sprawdź korektę dokumentów ZUS",
        opis="Czy trzeba złożyć korektę deklaracji i raportu oraz do kiedy. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=DaneKorekty,
        wykonaj=usluga_korekta.korekta_dokumentow,
        pola=(
            PoleWejscia(nazwa="przyczyna", etykieta="Przyczyna korekty", nazwy=_NAZWY_PRZYCZYNY),
            PoleWejscia(
                nazwa="dzien",
                etykieta="Dzień stwierdzenia, zawiadomienia, uprawomocnienia albo protokołu",
                podpowiedz="Od tego dnia liczy się termin korekty",
            ),
            PoleWejscia(
                nazwa="roznica_podstawy",
                etykieta="Różnica podstawy wymiaru w złotych",
                podpowiedz="Znak nie ma znaczenia. Puste znaczy, że podstawa się nie zmieniła",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="podstawa_deklarowana", etykieta="Podstawa jest kwotą zadeklarowaną"),
            PoleWejscia(nazwa="obnizenie_deklarowanej", etykieta="Chodzi o obniżenie zadeklarowanej podstawy"),
            PoleWejscia(nazwa="tylko_deklaracja", etykieta="Zmiana dotyczy tylko deklaracji"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
)
