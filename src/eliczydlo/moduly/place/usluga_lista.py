"""Odczyt pozycji zatwierdzonych list płac: kwoty i składki osoby za wypłaty w okresie.

Zapisy listy są w `usluga_lista_wejscia`. Tutaj nic nie zapisuje się do bazy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place import baza_lista as baza
from eliczydlo.moduly.place.dane import RodzajPodatku
from eliczydlo.moduly.place.dane_kadry import PunktArt21
from eliczydlo.moduly.place.dane_lista import PozycjaZatwierdzona, Skladnik
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.okres import Okres


def pozycje_zatwierdzone(k: Kontekst, wyplaty: Okres) -> tuple[PozycjaZatwierdzona, ...]:
    """Pozycje z czynnych list, których wypłata wpada w okres. Kolejność: data wypłaty, lista, pozycja."""
    skladniki: dict[int, dict[Skladnik, Decimal]] = {}
    for pozycja_id, nazwa, grosze in baza.skladniki_do_wydruku(k.conn, wyplaty):
        skladniki.setdefault(pozycja_id, {})[Skladnik[nazwa.upper()]] = z_groszy(grosze)
    return tuple(
        _pozycja(wiersz, skladniki.get(wiersz[4], {}))
        for wiersz in baza.pozycje_do_wydruku(k.conn, wyplaty)
    )


def _pozycja(wiersz: baza.SurowaPozycja, sk: dict[Skladnik, Decimal]) -> PozycjaZatwierdzona:
    (
        lista_id, miesiac, wyplata, przekazanie_ppk, pozycja_id, osoba_id, umowa_id,
        rodzaj_umowy, kod_tytulu, kod_prawa, kod_niepelnosprawnosci,
        wymiar_licznik, wymiar_mianownik, kraj_rezydencji, rodzaj_podatku, punkt_zwolnienia,
        przekroczono_limit, zwolniona_fp,
    ) = wiersz
    brutto = sk.get(Skladnik.BRUTTO)
    if brutto is None:
        # Każda pozycja zapisuje brutto, więc brak go to błąd danych, a nie kwota do zgadnięcia.
        raise ValueError(f"Pozycja {pozycja_id} nie ma składnika BRUTTO.")
    ekwiwalent = sk.get(Skladnik.EKWIWALENT)
    chorobowe = sk.get(Skladnik.WYNAGRODZENIE_CHOROBOWE)
    emerytalne = sk.get(Skladnik.EMERYTALNA_UBEZPIECZONY)
    rentowe = sk.get(Skladnik.RENTOWA_UBEZPIECZONY)
    chorobowa = sk.get(Skladnik.CHOROBOWA)
    return PozycjaZatwierdzona(
        lista_id=lista_id,
        pozycja_id=pozycja_id,
        osoba_id=osoba_id,
        umowa_id=umowa_id,
        rodzaj_umowy=None if rodzaj_umowy is None else RodzajUmowy[rodzaj_umowy.upper()],
        miesiac_naleznosci=Okres.miesiac(int(miesiac[:4]), int(miesiac[5:7])),
        data_wyplaty=date.fromisoformat(wyplata),
        data_przekazania_ppk=None if przekazanie_ppk is None else date.fromisoformat(przekazanie_ppk),
        kod_tytulu=kod_tytulu,
        kod_prawa=kod_prawa,
        kod_niepelnosprawnosci=kod_niepelnosprawnosci,
        wymiar_licznik=wymiar_licznik,
        wymiar_mianownik=wymiar_mianownik,
        kraj_rezydencji=kraj_rezydencji,
        rodzaj_podatku=None if rodzaj_podatku is None else RodzajPodatku[rodzaj_podatku.upper()],
        punkt_zwolnienia=None if punkt_zwolnienia is None else PunktArt21[punkt_zwolnienia.upper()],
        przekroczono_limit=None if przekroczono_limit is None else bool(przekroczono_limit),
        zwolniona_fp=None if zwolniona_fp is None else bool(zwolniona_fp),
        brutto=brutto,
        # Brak ekwiwalentu albo chorobowego to zero w sumie wynagrodzenia, bo pole nie ma wartości nieznanej.
        wynagrodzenie_razem=brutto + (ekwiwalent or Decimal(0)) + (chorobowe or Decimal(0)),
        zmienne=sk.get(Skladnik.ZMIENNE),
        ekwiwalent=ekwiwalent,
        wynagrodzenie_chorobowe=chorobowe,
        natura=sk.get(Skladnik.NATURA),
        przychod_autorski=sk.get(Skladnik.PRZYCHOD_AUTORSKI),
        ppk_przychod=sk.get(Skladnik.PPK_PRZYCHOD),
        zasilki=sk.get(Skladnik.ZASILKI),
        podstawa_skladek=sk.get(Skladnik.PODSTAWA_SKLADEK),
        podstawa_er=sk.get(Skladnik.PODSTAWA_ER),
        podstawa_chorobowa=sk.get(Skladnik.PODSTAWA_CHOROBOWA),
        podstawa_wypadkowa=sk.get(Skladnik.PODSTAWA_WYPADKOWA),
        podstawa_zdrowotna=sk.get(Skladnik.PODSTAWA_ZDROWOTNA),
        podstawa_do_progu=sk.get(Skladnik.PODSTAWA_DO_PROGU),
        emerytalna_ubezpieczony=emerytalne,
        rentowa_ubezpieczony=rentowe,
        chorobowa_ubezpieczony=chorobowa,
        skladki_ubezpieczonego=_suma_znanych((emerytalne, rentowe, chorobowa)),
        zdrowotna=sk.get(Skladnik.ZDROWOTNA),
        emerytalna_platnik=sk.get(Skladnik.EMERYTALNA_PLATNIK),
        rentowa_platnik=sk.get(Skladnik.RENTOWA_PLATNIK),
        wypadkowa=sk.get(Skladnik.WYPADKOWA),
        fp_fs=sk.get(Skladnik.FP_FS),
        fgsp=sk.get(Skladnik.FGSP),
        fep=sk.get(Skladnik.FEP),
        kup=sk.get(Skladnik.KUP),
        kup_autorski=sk.get(Skladnik.KUP_AUTORSKI),
        skladki_opodatkowane=sk.get(Skladnik.SKLADKI_OPODATKOWANE),
        skladki_zwolnione=sk.get(Skladnik.SKLADKI_ZWOLNIONE),
        zwolnione_wynagrodzenie=sk.get(Skladnik.ZWOLNIONE_WYNAGRODZENIE),
        zwolniony_zasilek=sk.get(Skladnik.ZWOLNIONY_ZASILEK),
        dochod=sk.get(Skladnik.DOCHOD),
        dochod_bez_zwolnienia=sk.get(Skladnik.DOCHOD_BEZ_ZWOLNIENIA),
        pomniejszenie=sk.get(Skladnik.POMNIEJSZENIE),
        podatek=sk.get(Skladnik.PODATEK),
        ppk_uczestnik=sk.get(Skladnik.PPK_UCZESTNIK),
        ppk_pracodawca=sk.get(Skladnik.PPK_PRACODAWCA),
        netto=sk.get(Skladnik.NETTO),
        naleznosc_od_osoby=sk.get(Skladnik.NALEZNOSC_OD_OSOBY),
        koszt_pracodawcy=sk.get(Skladnik.KOSZT_PRACODAWCY),
    )


def _suma_znanych(czesci: tuple[Decimal | None, ...]) -> Decimal | None:
    # Składka, której nie podano, nie liczy się jak zero: suma bez niej jest nieznana.
    if any(czesc is None for czesc in czesci):
        return None
    return sum((czesc for czesc in czesci if czesc is not None), Decimal(0))
