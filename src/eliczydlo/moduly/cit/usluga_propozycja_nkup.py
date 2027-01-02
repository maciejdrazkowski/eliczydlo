"""Różnice od płac w propozycji miesiąca: pozycja dla doradcy, przyjęcie, skutek i cofnięcie.

Kwoty i reguły liczy `usluga_roznice_plac`. Ten plik tylko tłumaczy wynik na typy propozycji z silnika,
żeby doradca nie znał szczegółów różnic.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal

from eliczydlo.moduly.cit.dane_roznice_plac import PodgladRoznicPlac, PropozycjaRoznicPlac, WierszPlac
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy
from eliczydlo.moduly.cit.usluga_roznice_plac import (
    cofnij_nkup_miesiaca,
    czynne_nkup,
    miesiace_do_sprawdzenia,
    nkup_skladek,
    podglad_nkup_skladek,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.propozycja import (
    GrupaPozycji,
    ParaPozycji,
    PozycjaMiesiaca,
    SkutekPozycji,
    WariantPozycji,
    WyborPozycji,
)

ZRODLO = "cit.nkup"
KOD_ZAPISU = "zapisz"
# Odmowa podziału pochodzi z `usluga_roznice_plac`, tu tylko się ją rozpoznaje.
KOD_PODZIALU = "cit.skladki_podzial"
PYTANIE_PODZIALU = "Ile składek zapłacono w terminie za każdą grupę?"
UWAGA_PODZIALU = "Składki zapłacono w części i jest więcej grup, więc trzeba podać podział."

KOD_WYBORU = "cit.roznice_plac_wybor"
KOD_BRAKU_ROZNICY = "cit.roznice_plac_brak"

KODY_ODMOW: tuple[str, ...] = (KOD_WYBORU, KOD_BRAKU_ROZNICY)


def _id(okres: Okres) -> str:
    return f"{okres.od:%Y-%m}"


def _okres(para: ParaPozycji) -> Okres:
    if para.zrodlo != ZRODLO:
        raise ValueError(f"Pozycja {para.zrodlo} nie jest różnicą od płac. To błąd programu.")
    return Okres.miesiac(int(para.id[:4]), int(para.id[5:7]))


def _sprawdzany(k: Kontekst, okres: Okres) -> bool:
    return okres in miesiace_do_sprawdzenia(k, rok_podatkowy(k, okres.od))


def _skrot(wiersze: tuple[WierszPlac, ...]) -> str:
    # Skrót idzie z wierszy, od których zależy ujęcie. Zmiana kwoty albo dnia kosztu zmienia skrót.
    dane = "\n".join(
        "|".join(
            (
                w.opis,
                f"{w.dzien_ksiag:%Y-%m-%d}",
                "" if w.dzien_kosztu is None else f"{w.dzien_kosztu:%Y-%m-%d}",
                str(w.kwota),
                "" if w.okres_dra is None else f"{w.okres_dra.od:%Y-%m}",
                "" if w.pozycja_placy_id is None else str(w.pozycja_placy_id),
                str(w.ppk),
            )
        )
        for w in wiersze
    )
    return hashlib.sha256(dane.encode("utf-8")).hexdigest()


def _kwota(podglad: PodgladRoznicPlac) -> Decimal:
    # Każdy wiersz wchodzi w jeden NKUP, więc suma wierszy to suma NKUP miesiąca.
    return sum((w.kwota for w in podglad.wiersze), Decimal(0))


def _pozycja_podzialu(okres: Okres, adres: str) -> PozycjaMiesiaca:
    return PozycjaMiesiaca(
        zrodlo=ZRODLO,
        id=_id(okres),
        rodzaj="nkup",
        nazwa=f"Koszty płac i składek zapłacone po terminie albo niezapłacone za {okres.od:%m.%Y}",
        dzien=okres.do,
        kwota=None,
        waluta="PLN",
        grupa=GrupaPozycji.ODPOWIEDZ,
        kod=None,
        warianty=(WariantPozycji(kod=KOD_ZAPISU, nazwa="Podaj podział i zapisz", adres=adres),),
        pytanie=PYTANIE_PODZIALU,
        uwaga=UWAGA_PODZIALU,
        powod=None,
        zalezy_od=(),
        wplyw_na_vat=False,
        adres=adres,
        # Bez podziału nie ma wierszy do skrótu, więc skrót jest z pustej listy.
        skrot_danych=_skrot(()),
        operacja_reguly="",
    )


def _pozycja_zablokowana(okres: Okres, adres: str, blad: Odmowa) -> PozycjaMiesiaca:
    return PozycjaMiesiaca(
        zrodlo=ZRODLO,
        id=_id(okres),
        rodzaj="nkup",
        nazwa=f"Koszty płac i składek zapłacone po terminie albo niezapłacone za {okres.od:%m.%Y}",
        dzien=okres.do,
        kwota=None,
        waluta="PLN",
        grupa=GrupaPozycji.ZABLOKOWANE,
        kod=None,
        warianty=(),
        pytanie="",
        uwaga="",
        powod=OpisOdmowy(
            kod=blad.kod,
            komunikat=blad.komunikat,
            co_dalej=blad.co_dalej,
            pole=blad.pole,
            przepisy=blad.przepisy,
        ),
        zalezy_od=(),
        wplyw_na_vat=False,
        adres=adres,
        skrot_danych=_skrot(()),
        operacja_reguly="",
    )


def _pozycja_gotowa(okres: Okres, adres: str, podglad: PodgladRoznicPlac) -> PozycjaMiesiaca:
    return PozycjaMiesiaca(
        zrodlo=ZRODLO,
        id=_id(okres),
        rodzaj="nkup",
        nazwa=f"Koszty płac i składek zapłacone po terminie albo niezapłacone za {okres.od:%m.%Y}",
        dzien=okres.do,
        kwota=_kwota(podglad),
        waluta="PLN",
        grupa=GrupaPozycji.GOTOWE,
        kod=KOD_ZAPISU,
        warianty=(WariantPozycji(kod=KOD_ZAPISU, nazwa="Zapisz różnicę od płac"),),
        pytanie="",
        uwaga="",
        powod=None,
        zalezy_od=(),
        wplyw_na_vat=False,
        adres=adres,
        skrot_danych=_skrot(podglad.wiersze),
        operacja_reguly="",
    )


def pozycje_miesiaca(k: Kontekst, okres: Okres) -> tuple[PozycjaMiesiaca, ...]:
    """Pozycja propozycji dla miesiąca, który wymaga sprawdzenia. Poza nim nie ma pozycji."""
    if not _sprawdzany(k, okres):
        return ()
    adres = adres_pozycji(k, ParaPozycji(ZRODLO, _id(okres)))
    try:
        podglad = podglad_nkup_skladek(k, PropozycjaRoznicPlac(okres))
    except Odmowa as blad:
        if blad.kod == KOD_PODZIALU:
            return (_pozycja_podzialu(okres, adres),)
        return (_pozycja_zablokowana(okres, adres, blad),)
    return (_pozycja_gotowa(okres, adres, podglad),)


def przyjmij_pozycje(k: Kontekst, okres: Okres, wybory: tuple[WyborPozycji, ...]) -> tuple[SkutekPozycji, ...]:
    """Zapisuje różnicę miesiąca. Wołający trzyma transakcję, w której zapis idzie."""
    if not wybory or any(wybor.kod != KOD_ZAPISU for wybor in wybory):
        raise Odmowa(
            kod=KOD_WYBORU,
            komunikat="Dla tej pozycji jest tylko zapis różnicy.",
            co_dalej="Wybierz „zapisz”.",
            pole="kod",
        )
    podglad = podglad_nkup_skladek(k, PropozycjaRoznicPlac(okres))
    wynik = nkup_skladek(k, PropozycjaRoznicPlac(okres))
    if not wynik.zapisane and not wynik.cofniete:
        raise Odmowa(
            kod=KOD_BRAKU_ROZNICY,
            komunikat="Nie ma różnicy do zapisania w tym miesiącu.",
            co_dalej="Odśwież listę różnic.",
            pole=None,
        )
    return (
        SkutekPozycji(
            zrodlo=ZRODLO,
            id=_id(okres),
            koszt=None,
            vat_odliczony=None,
            do_przelewu=False,
            opis=f"Koszt niepodatkowy {kwota_tekst(_kwota(podglad))} zł",
        ),
    )


def skutek_trwa(k: Kontekst, para: ParaPozycji) -> bool:
    """Czy zapis nadal obowiązuje: miesiąc ma czynny NKUP i nie wymaga już sprawdzenia."""
    okres = _okres(para)
    return czynne_nkup(k, okres) and not _sprawdzany(k, okres)


def cofnij_pozycje(k: Kontekst, para: ParaPozycji, powod: str) -> tuple[str, ...]:
    """Cofa różnicę miesiąca. Wołający trzyma transakcję. Po złożeniu CIT-8 cofnięcie odmawia usługa różnic."""
    return cofnij_nkup_miesiaca(k, _okres(para), powod)


def adres_pozycji(k: Kontekst, para: ParaPozycji) -> str:
    return f"/op/cit/roznice_plac_zapisz?miesiac={_okres(para).od:%Y-%m}"
