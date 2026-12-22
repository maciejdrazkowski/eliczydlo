"""Faktura VAT RR (art. 116 ustawy o VAT): nabycie produktów rolnych od rolnika ryczałtowego.

Moduł bez bazy: zwrot podatku, termin wystawienia, tytuł przelewu i decyzja o prawie do odliczenia
z art. 116 ust. 6. Numeracja, zapis i księgowanie należą do `uslugi.vat_rr`.

Zwrot liczy się od wartości netto produktów (bez zwrotu): stawka z art. 115 ust. 2 i art. 116 ust. 2
pkt 9–10 jest procentem tej wartości, a nabywca płaci rolnikowi netto plus zwrot. Zaokrąglenie do grosza
idzie w górę od połowy grosza (art. 116 ust. 2c)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError

GROSZ = Decimal("0.01")

#: Art. 116 ust. 5b: faktura VAT RR wystawiana najpóźniej 7. dnia od dnia nabycia produktów rolnych.
DNI_NA_WYSTAWIENIE = 7

#: Art. 116 ust. 5c: przy dostawie ciągłej dłuższej niż miesiąc faktura VAT RR wystawiana najpóźniej 7. dnia
#: miesiąca następującego po miesiącu, w którym wykonywane były te dostawy.
DZIEN_MIESIACA_DOSTAWY_CIAGLEJ = 7

FORMY_ZAPLATY = ("przelew", "gotowka")


@dataclass(frozen=True)
class Zwrot:
    netto: Decimal
    kwota: Decimal
    brutto: Decimal


def zwrot(netto: Decimal, stawka: Decimal) -> Zwrot:
    """Zwrot zryczałtowany z wartości netto i stawki z rejestru reguł (ułamek, np. 0,07)."""
    kwota = (netto * stawka).quantize(GROSZ, rounding=ROUND_HALF_UP)
    return Zwrot(netto=netto, kwota=kwota, brutto=netto + kwota)


def najpozniej_wystawiona(data_nabycia: date, *, dostawa_ciagla: bool) -> date:
    """Termin wystawienia: 7 dni od nabycia (ust. 5b), a przy dostawie ciągłej 7. dnia miesiąca po miesiącu dostaw (ust. 5c).
    Dostawy z jednego miesiąca to jedna faktura, więc miesiąc bierze się z dnia nabycia."""
    if not dostawa_ciagla:
        return data_nabycia + timedelta(days=DNI_NA_WYSTAWIENIE)
    rok, miesiac = (data_nabycia.year + 1, 1) if data_nabycia.month == 12 else (data_nabycia.year, data_nabycia.month + 1)
    return date(rok, miesiac, DZIEN_MIESIACA_DOSTAWY_CIAGLEJ)


def numer(rok: int, numer_kolejny: int) -> str:
    return f"RR/{rok}/{numer_kolejny:04d}"


def tytul_podpowiedz(numer: str, data_wystawienia: date) -> str:
    """Tytuł przelewu z numerem i datą faktury, który spełnia art. 116 ust. 6 pkt 3. Ta sama treść
    idzie na listę faktur do zapłaty, żeby człowiek nie układał jej sam."""
    return f"Zapłata faktury VAT {numer} z {data_wystawienia.strftime('%d.%m.%Y')}"


def tytul_korekty_podpowiedz(numer_korekty: str, data_korekty: date) -> str:
    """Tytuł zwrotu albo dopłaty z numerem i datą korekty (art. 116 ust. 6c). Ta sama treść idzie na listę."""
    return f"Rozliczenie korekty VAT RR {numer_korekty} z {data_korekty.strftime('%d.%m.%Y')}"


def tytul_wskazuje_numer_i_date(tytul: str, numer: str, data_wystawienia: date) -> bool:
    """Czy tytuł przelewu niesie numer i datę faktury RR (art. 116 ust. 6 pkt 3). Numer nie może być
    fragmentem dłuższego numeru, a data (DD.MM.RRRR albo RRRR-MM-DD) fragmentem dłuższej liczby."""
    ma_numer = re.search(rf"(?<![0-9A-Za-z/]){re.escape(numer)}(?![0-9])", tytul) is not None
    daty = (data_wystawienia.strftime("%d.%m.%Y"), data_wystawienia.isoformat())
    ma_date = any(re.search(rf"(?<![0-9]){re.escape(data)}(?![0-9])", tytul) for data in daty)
    return ma_numer and ma_date


def znormalizuj_rachunek(tekst: str) -> str:
    """Numer NRB z 26 cyframi, bez spacji i myślników. Zły zapis to odmowa, nie zgadywanie."""
    czysty = tekst.replace(" ", "").replace("-", "")
    if len(czysty) != 26 or not czysty.isdigit():
        raise NieprawidloweDaneError(
            f"Rachunek {tekst!r} nie jest numerem NRB z 26 cyframi.", kod="rr.rachunek_zle_dane"
        )
    return czysty


@dataclass(frozen=True)
class DecyzjaOdliczenia:
    ma_prawo: bool
    #: Przepis i powód, który trafia do listy faktur RR i do wydruku.
    powod: str


def decyzja_rozliczenia_korekty(
    *,
    zwrot_wzrasta: bool,
    nabywca_vat_czynny: bool,
    rachunek_zaplaty: str | None,
    rachunek_rolnika: str | None,
    tytul_wskazuje_korekte: bool,
    dokument_podany: bool,
) -> DecyzjaOdliczenia:
    """Czy przepływ rozliczający korektę po zapłacie zmienia podatek naliczony nabywcy.

    Zwrot (kwota zryczałtowanego zwrotu spada) zawsze zmniejsza odliczenie w okresie zwrotu przez rolnika
    (art. 116 ust. 6a pkt 1). Dopłata (kwota rośnie) daje odliczenie tylko wtedy, gdy trafia na rachunek bankowy
    rolnika (art. 116 ust. 6b). Dokument zwrotu albo dopłaty ma nieść numer i datę korekty (ust. 6c). Brak tego
    to dopłata bez odliczenia, nie odmowa: program wpisuje przepływ, a koszt zwrotu idzie do KPiR."""
    if not zwrot_wzrasta:
        return DecyzjaOdliczenia(
            ma_prawo=True,
            powod="zwrot kwoty zryczałtowanej przez rolnika: zmniejszenie odliczenia w okresie zwrotu (art. 116 ust. 6a pkt 1 ustawy o VAT)",
        )
    if not nabywca_vat_czynny:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="nabywca nie jest VAT czynnym na dzień dopłaty, więc nie odlicza podatku (art. 88 ust. 4 ustawy o VAT)",
        )
    if rachunek_rolnika is None:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="rolnik nie ma zapisanego rachunku bankowego, więc dopłata nie może na niego trafić (art. 116 ust. 6b ustawy o VAT)",
        )
    if rachunek_zaplaty != rachunek_rolnika:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="dopłata nie na rachunek bankowy rolnika (art. 116 ust. 6b ustawy o VAT)",
        )
    if not tytul_wskazuje_korekte and not dokument_podany:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="tytuł przelewu bez numeru i daty korekty ani dokument dopłaty bez danych korekty (art. 116 ust. 6c ustawy o VAT)",
        )
    wskazanie = (
        "tytuł przelewu z numerem i datą korekty"
        if tytul_wskazuje_korekte
        else "dane identyfikacyjne dokumentu dopłaty z numerem i datą korekty"
    )
    return DecyzjaOdliczenia(
        ma_prawo=True,
        powod=f"dopłata na rachunek bankowy rolnika (art. 116 ust. 6b ustawy o VAT), {wskazanie} (ust. 6c)",
    )


def decyzja_odliczenia(
    *,
    zwiazane_z_dostawa: bool,
    nabywca_vat_czynny: bool,
    forma: str,
    rachunek_zaplaty: str | None,
    rachunek_rolnika: str | None,
    tytul_wskazuje_fakture: bool,
    dokument_zaplaty_podany: bool = False,
) -> DecyzjaOdliczenia:
    """Czy zwrot zwiększa podatek naliczony nabywcy (art. 116 ust. 6).

    Warunek 1 to nabycie związane z dostawą opodatkowaną, a warunek 2 to zapłata
    na rachunek bankowy rolnika, z zwrotem włącznie. Warunek 3 (dokument zapłaty niesie
    numer i datę faktury) wołający podaje jako `tytul_wskazuje_fakture`, z tytułu przelewu
    przez `tytul_wskazuje_numer_i_date`. Drugi wariant tego warunku to dane identyfikacyjne dokumentu
    zapłaty podane na fakturze (`dokument_zaplaty_podany`). Brak warunku to zapłata bez odliczenia, nie odmowa.

    Termin zapłaty nie jest warunkiem: ustawa go nie wprowadza, więc zapłata po dłuższym
    czasie nie odbiera prawa, o ile spełnione są warunki z ust. 6."""
    if not zwiazane_z_dostawa:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="nabycie niezwiązane z dostawą opodatkowaną (art. 116 ust. 6 pkt 1 ustawy o VAT)",
        )
    if not nabywca_vat_czynny:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="nabywca nie jest VAT czynnym na dzień zapłaty, więc nie odlicza podatku (art. 88 ust. 4 ustawy o VAT)",
        )
    if forma == "gotowka":
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="zapłata gotówką, nie na rachunek bankowy rolnika (art. 116 ust. 6 pkt 2 ustawy o VAT)",
        )
    if rachunek_rolnika is None:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="rolnik nie ma zapisanego rachunku bankowego, więc zapłata nie może na niego trafić (art. 116 ust. 6 pkt 2 ustawy o VAT)",
        )
    if rachunek_zaplaty != rachunek_rolnika:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="zapłata nie na rachunek bankowy rolnika (art. 116 ust. 6 pkt 2 ustawy o VAT)",
        )
    if not tytul_wskazuje_fakture and not dokument_zaplaty_podany:
        return DecyzjaOdliczenia(
            ma_prawo=False,
            powod="tytuł przelewu bez numeru i daty faktury RR, a na fakturze nie ma danych dokumentu zapłaty (art. 116 ust. 6 pkt 3 ustawy o VAT)",
        )
    wskazanie = (
        "tytuł przelewu z numerem i datą faktury"
        if tytul_wskazuje_fakture
        else "dane identyfikacyjne dokumentu zapłaty na fakturze"
    )
    return DecyzjaOdliczenia(
        ma_prawo=True,
        powod=(
            f"zapłata na rachunek bankowy rolnika (art. 116 ust. 6 pkt 2 ustawy o VAT), {wskazanie} (pkt 3), "
            "zwrot w okresie zapłaty"
        ),
    )
