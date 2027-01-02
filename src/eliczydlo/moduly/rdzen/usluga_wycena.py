"""Usługa wyceny likwidacyjnej: liczy wycenę majątku i mówi, jak ją wprowadzić do ksiąg. Niczego nie zapisuje."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_wycena import DaneWyceny, PozycjaWyceny, WierszWyceny, WycenMajatek, WynikWyceny
from eliczydlo.moduly.rdzen.reguly_wycena import WYBOR
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = ("rdzen.wycena_kwota", "rdzen.wycena_brak_pozycji")

_GROSZ = Decimal("0.01")
# Wycena nie zmienia ksiąg sama, bo dekret to osobna operacja. Użytkownik musi wiedzieć, której operacji użyć.
UWAGA_DEKRET = (
    "Dekret wprowadza się w księgach operacją ksiegi.dekret_zapisz na kapitał z aktualizacji wyceny, "
    "a konto tego kapitału dodaje ksiegi.konto_dodaj."
)


def wycen_majatek(k: Kontekst, p: WycenMajatek) -> WynikWyceny:
    if not p.pozycje:
        raise Odmowa(
            kod="rdzen.wycena_brak_pozycji",
            komunikat="Nie podano majątku do wyceny.",
            co_dalej="Dodaj co najmniej jedną pozycję.",
            pole="pozycje",
        )
    _sprawdz_kwoty(p)
    cechy = k.firma.na_dzien(p.dzien)
    obliczenia = tuple(
        policz(
            WYBOR,
            DaneWyceny(
                cena_sprzedazy_netto=pozycja.cena_sprzedazy_netto,
                cena_nabycia=pozycja.cena_nabycia,
                umorzenie=pozycja.umorzenie,
                odpisy_utraty=pozycja.odpisy_utraty,
            ),
            cechy=cechy,
            na_dzien=p.dzien,
            przepisy=k.przepisy,
        )
        for pozycja in p.pozycje
    )
    wiersze = tuple(
        _wiersz(numer, pozycja, ob) for numer, (pozycja, ob) in enumerate(zip(p.pozycje, obliczenia, strict=True))
    )
    razem = sum((wiersz.wycena for wiersz in wiersze), Decimal(0))
    roznica = sum((wiersz.roznica for wiersz in wiersze), Decimal(0))
    na_kapital = roznica - p.rezerwa_na_koszty
    # Karta pokazuje tylko tabelę i uwagi, więc sumy idą do uwag, a nie do zdania.
    uwagi = [
        f"Wycena razem {wartosc_tekst(razem, Jednostka.ZL)}, na kapitał z aktualizacji wyceny "
        f"{wartosc_tekst(na_kapital, Jednostka.ZL)}.",
    ]
    if any(wiersz.wartosc_zbywcza is not None for wiersz in wiersze):
        zbywcza = sum((wiersz.wartosc_zbywcza for wiersz in wiersze if wiersz.wartosc_zbywcza is not None), Decimal(0))
        uwagi.append(f"Wartość zbywcza razem {wartosc_tekst(zbywcza, Jednostka.ZL)}.")
    uwagi.append(UWAGA_DEKRET)
    return WynikWyceny(
        wiersze=wiersze,
        uwagi=tuple(uwagi),
        razem_wycena=razem,
        na_kapital_z_aktualizacji=na_kapital,
    )


def _sprawdz_kwoty(p: WycenMajatek) -> None:
    for numer, pozycja in enumerate(p.pozycje):
        for pole, wartosc in (
            ("cena_sprzedazy_netto", pozycja.cena_sprzedazy_netto),
            ("cena_nabycia", pozycja.cena_nabycia),
            ("umorzenie", pozycja.umorzenie),
            ("odpisy_utraty", pozycja.odpisy_utraty),
        ):
            _sprawdz_kwote(wartosc, f"pozycje.{numer}.{pole}")
    _sprawdz_kwote(p.rezerwa_na_koszty, "rezerwa_na_koszty")


def _sprawdz_kwote(wartosc: Decimal, pole: str) -> None:
    if wartosc < 0 or wartosc != wartosc.quantize(_GROSZ):
        raise Odmowa(
            kod="rdzen.wycena_kwota",
            komunikat="Kwota nie może być ujemna i musi mieć pełne grosze.",
            co_dalej="Popraw kwotę.",
            pole=pole,
        )


def _wiersz(numer: int, pozycja: PozycjaWyceny, ob: Obliczenie) -> WierszWyceny:
    return WierszWyceny(
        id=numer,
        nazwa=pozycja.nazwa,
        wartosc_ksiegowa=ob.kwota("wartosc_ksiegowa").wartosc,
        wycena=ob.kwota("wycena").wartosc,
        roznica=ob.kwota("roznica").wartosc,
        wartosc_zbywcza=_wartosc_zbywcza(ob),
    )


def _wartosc_zbywcza(ob: Obliczenie) -> Decimal | None:
    # Reguła spółki z o.o. ma tę kwotę, a pozostałe reguły nie, więc brak klucza to brak wartości zbywczej.
    return next((kwota.wartosc for kwota in ob.kwoty if kwota.klucz == "wartosc_zbywcza"), None)
