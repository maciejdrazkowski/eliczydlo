"""Usługi przelewu na rachunek spoza wykazu: ocena przelewu, dzień wykazu i oświadczenie banku o rachunku."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.moduly.vat.dane_przelew import DaneDniaWykazu, DaneRachunku, ZapiszRachunekBanku
from eliczydlo.moduly.vat.reguly_przelew import WYBOR_PRZELEW, WYBOR_WYKAZ_DZIEN
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

# Rodzaj oświadczeń rdzenia dla rachunków banku. Kod to numer rachunku, a wartość to `tak` albo `nie`.
RODZAJ_RACHUNKU_BANKU = "vat_rachunek_banku"


def ocen_przelew(k: Kontekst, r: DaneRachunku) -> Obliczenie:
    return policz(WYBOR_PRZELEW, r, cechy=k.firma.na_dzien(r.zlecenie), na_dzien=r.zlecenie, przepisy=k.przepisy)


def sprawdz_dzien_wykazu(k: Kontekst, dzien: date) -> Obliczenie:
    zapytanie = k.zegar.dzis()
    polecenie = DaneDniaWykazu(dzien=dzien, zapytanie=zapytanie)
    return policz(
        WYBOR_WYKAZ_DZIEN, polecenie, cechy=k.firma.na_dzien(zapytanie), na_dzien=zapytanie, przepisy=k.przepisy,
    )


def zapisz_rachunek_banku(k: Kontekst, polecenie: ZapiszRachunekBanku) -> Zapisane:
    # Bez końca, bo odpowiedź banku dotyczy rachunku, a nie pojedynczego przelewu.
    wartosc = "tak" if polecenie.z_informacja else "nie"
    oswiadczenie_id = rdzen_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_RACHUNKU_BANKU, polecenie.rachunek, Okres(polecenie.od, date.max), wartosc, None,
    )
    return Zapisane(id=oswiadczenie_id)


def rachunek_banku(k: Kontekst, rachunek: str, dzien: date) -> bool | None:
    # Rodzaj jest wspólny dla wszystkich rachunków firmy, więc odpowiedź wybiera się po numerze rachunku.
    pasujace = [
        wpis
        for wpis in rdzen_zapisy.oswiadczenia(k, RODZAJ_RACHUNKU_BANKU, Okres(dzien, dzien))
        if wpis.kod == rachunek
    ]
    if not pasujace:
        return None
    if len(pasujace) > 1:
        raise Odmowa(
            kod="rdzen.oswiadczenie_niejednoznaczne",
            komunikat="Na ten dzień są dwa różne oświadczenia.",
            co_dalej="Cofnij jedno z nich.",
        )
    wartosc = pasujace[0].wartosc
    if wartosc not in ("tak", "nie"):
        raise ValueError(f"Oświadczenie o rachunku {rachunek} ma wartość {wartosc!r}, to błąd programu.")
    return wartosc == "tak"
