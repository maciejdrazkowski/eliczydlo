"""Usługa terminu zapłaty w umowie między firmami: liczy termin bez zapisu, na podstawie danych z formularza."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_termin_zaplaty import DaneTerminuZaplaty, SprawdzTerminZaplaty, WynikTerminuZaplaty
from eliczydlo.moduly.ordynacja.reguly_termin_zaplaty import TERMIN_ZAPLATY_UMOWY
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import dzien_po
from eliczydlo.silnik.slad import Obliczenie


def termin_zaplaty(k: Kontekst, p: SprawdzTerminZaplaty) -> WynikTerminuZaplaty:
    obliczenie = policz(
        TERMIN_ZAPLATY_UMOWY,
        DaneTerminuZaplaty(
            dluznik=p.dluznik,
            duzy_wobec_mniejszego=p.duzy_wobec_mniejszego,
            otrzymanie=p.otrzymanie,
            doreczenie=p.doreczenie,
            badanie_zakonczone=p.badanie_zakonczone,
            termin_umowny=p.termin_umowny,
            dluzszy_uzgodniony=p.dluzszy_uzgodniony,
        ),
        cechy=k.firma.na_dzien(p.zawarcie),
        na_dzien=p.zawarcie,
        przepisy=k.przepisy,
    )
    return wynik_z_obliczenia(obliczenie)


def wynik_z_obliczenia(obliczenie: Obliczenie) -> WynikTerminuZaplaty:
    najpozniejszy = _data(obliczenie, "najpozniejszy_dzien_zaplaty")
    return WynikTerminuZaplaty(
        najpozniejszy_dzien_zaplaty=najpozniejszy,
        pierwszy_dzien_opoznienia=dzien_po(najpozniejszy),
        limit=_data(obliczenie, "limit"),
        przekracza_limit=_prawda(obliczenie, "przekracza_limit"),
        termin_ustawowy=_prawda(obliczenie, "termin_ustawowy"),
        mozna_odstapic=_prawda(obliczenie, "mozna_odstapic"),
        obliczenie=obliczenie,
    )


def _data(obliczenie: Obliczenie, klucz: str) -> date:
    termin = obliczenie.termin(klucz)
    if termin is None:
        raise ValueError(f"Reguła terminu zapłaty nie zapisała terminu {klucz}.")
    return termin.dzien


def _prawda(obliczenie: Obliczenie, klucz: str) -> bool:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} reguły terminu zapłaty nie jest wartością logiczną.")
    return wartosc
