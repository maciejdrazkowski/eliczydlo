"""Obowiązek przesłania JPK_EWP, urząd właściwy i termin. Kwoty i wiersze liczy usługa, tu są tylko ustalenia."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ryczalt.dane_jpk_ewp import DaneJpkEwp, MiejsceUrzedu
from eliczydlo.moduly.ryczalt.podstawy import (
    INNA_FORMA,
    JPK_15_13,
    JPK_66_1_1,
    JPK_66_1_2,
    JPK_WYKAZ,
    SPOLKA_ZOO,
    odmowa_brak_odpowiedzi,
)
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Przesyłanie JPK_EWP obowiązuje od ewidencji za 2026 r.
OD = date(2026, 1, 1)


def _urzad(r: Rachunek, d: DaneJpkEwp) -> MiejsceUrzedu:
    if r.cechy.forma is Forma.JDG:
        return MiejsceUrzedu.ZAMIESZKANIE
    if d.miejsce_ustalone is None:
        raise odmowa_brak_odpowiedzi("miejsce_ustalone")
    # Gdy pierwsze zdanie nie daje urzędu, urząd ustala się po wspólniku, a liczba miejsc nie ma znaczenia.
    if not d.miejsce_ustalone:
        return MiejsceUrzedu.ZAMIESZKANIE_WSPOLNIKA
    if d.miejsca is None:
        raise odmowa_brak_odpowiedzi("miejsca")
    if d.miejsca < 1:
        raise ValueError("Spółka ma co najmniej jedno miejsce prowadzenia ewidencji.")
    # Jedno miejsce prowadzenia wskazuje urząd tego miejsca, a więcej miejsc urząd siedziby.
    return MiejsceUrzedu.MIEJSCE_PROWADZENIA if d.miejsca == 1 else MiejsceUrzedu.SIEDZIBA


def obowiazek_jpk(r: Rachunek, d: DaneJpkEwp) -> Obliczenie:
    if d.vat_miesieczny:
        obowiazek = r.obowiazuje("ryczalt.jpk_ewp_vat_miesieczny", d.rok.od)
        podstawa = JPK_66_1_1
        opis = "Podatnik rozliczał VAT miesięcznie w roku, więc JPK_EWP przesyła się za ten rok."
    else:
        obowiazek = r.obowiazuje("ryczalt.jpk_ewp_pozostali", d.rok.od)
        podstawa = JPK_66_1_2
        opis = "Podatnik nie rozliczał VAT miesięcznie, więc JPK_EWP przesyła się od ewidencji za 2027 r."
    r.ustal("obowiazek", "Obowiązek przesłania JPK_EWP", obowiazek, opis, (podstawa,))

    # Zwolnienie z wykazu środków trwałych dotyczy lat 2026 do 2028, a sprawdza się je na dzień końca roku.
    zwolniony = r.obowiazuje("rdzen.zwolnienie_wykazu_ryczalt")
    r.ustal(
        "wykaz_st_zwolniony",
        "Zwolnienie z prowadzenia wykazu środków trwałych",
        zwolniony,
        "Wykaz środków trwałych nie jest przesyłany programem, bo rozporządzenie zwalnia z tego obowiązku.",
        (JPK_WYKAZ,),
    )

    urzad = _urzad(r, d)
    r.ustal(
        "urzad_jpk",
        "Urząd właściwy do przesłania JPK_EWP",
        urzad.name,
        "Urząd ustala się według miejsca zamieszkania, miejsca prowadzenia ewidencji albo siedziby spółki.",
        (JPK_15_13,),
    )

    if obowiazek:
        r.termin("ryczalt.termin_jpk_ewp", d.rok.do)
    return r.wynik()


JPK_EWP = Wybor(
    klucz="ryczalt.jpk_ewp",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)), regula=obowiazek_jpk, okno=Okno(OD, None)),
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,), ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)),
            regula=obowiazek_jpk,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE)),
            stan=Stan.NIE_DOTYCZY,
            kod=INNA_FORMA.kod,
            komunikat=INNA_FORMA.komunikat,
            co_dalej=INNA_FORMA.co_dalej,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,), ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE)),
            stan=Stan.NIE_DOTYCZY,
            kod=INNA_FORMA.kod,
            komunikat=INNA_FORMA.komunikat,
            co_dalej=INNA_FORMA.co_dalej,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            stan=Stan.NIE_DOTYCZY,
            kod=SPOLKA_ZOO.kod,
            komunikat=SPOLKA_ZOO.komunikat,
            co_dalej=SPOLKA_ZOO.co_dalej,
            okno=Okno(OD, None),
        ),
    ),
)

# Kody odmów, które rzuca usługa JPK_EWP. Kody z wierszy `Brak` są w spisie już same.
KODY_ODMOW: tuple[str, ...] = (
    "ryczalt.jpk_okres_nie_rok",
    "ryczalt.jpk_rok_trwa",
    "ryczalt.jpk_bez_obowiazku",
    "ryczalt.jpk_brak_pierwszego",
    "ryczalt.jpk_powod_korekty",
    "ryczalt.jpk_brak_wpisow",
    "ryczalt.jpk_brak_stawki",
    "ryczalt.jpk_stawka",
    "ryczalt.jpk_numer_dowodu",
    "ryczalt.jpk_kwota",
    "ryczalt.jpk_brak_danych_podmiotu",
    "ryczalt.jpk_niezgodny",
)
