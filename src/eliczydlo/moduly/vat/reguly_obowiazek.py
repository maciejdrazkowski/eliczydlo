"""Moment obowiązku przy najmie, mediach i obsłudze stałej (art. 19a ust. 5, 5a i 7 ustawy o VAT).

Usługa z importu ma inny moment i jest odmową. Od 1.01.2027 procedury szczególne wyłączają usługę z ust. 5,
więc
wtedy liczy się dzień wykonania, jak dla zwykłej sprzedaży.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.vat.dane import DaneMomentu, RodzajSprzedazy
from eliczydlo.moduly.vat.dane_obowiazek import DaneMediaNajem
from eliczydlo.moduly.vat.podstawy import (
    ART_106I_3_PKT_4,
    ART_19A_5,
    ART_19A_5_PKT_4,
    ART_19A_5A,
    ART_19A_5A_PKT_1,
    ART_19A_7,
    OD_T,
)
from eliczydlo.moduly.vat.reguly_moment import WYBOR_MOMENT
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Wyłączenie procedur szczególnych z art. 19a ust. 5a obowiązuje od 1.01.2027.
KLUCZ_WYLACZENIE = "vat.media_wylaczenie_procedur"

KODY_ODMOW: tuple[str, ...] = ("vat.moment_import_uslug", "vat.moment_brak_terminu")


def _import_uslug() -> Odmowa:
    return Odmowa(
        kod="vat.moment_import_uslug",
        komunikat="Usługa kupiona za granicą ma inny dzień obowiązku.",
        co_dalej="Zapisz ją jako import usług.",
        pole="import_uslug",
        przepisy=(ART_19A_5_PKT_4,),
    )


def _brak_terminu() -> Odmowa:
    return Odmowa(
        kod="vat.moment_brak_terminu",
        komunikat="Bez terminu płatności nie ustalimy dnia obowiązku.",
        co_dalej="Wpisz termin płatności z umowy.",
        pole="termin_platnosci",
        przepisy=(ART_19A_7, ART_106I_3_PKT_4),
    )


def _dzien(obliczenie: Obliczenie) -> date:
    wartosc = obliczenie.ustalenie("dzien_obowiazku").wartosc
    if not isinstance(wartosc, date):
        raise ValueError("Moment obowiązku bez dnia to błąd programu.")
    return wartosc


def moment_media_najem(r: Rachunek, d: DaneMediaNajem) -> Obliczenie:
    if d.import_uslug:
        raise _import_uslug()
    r.ustal(
        "import_uslug", "Usługa z importu", False,
        "Usługa nie jest z importu, więc zasada z art. 19a ust. 5 pkt 4 obowiązuje.", (ART_19A_5_PKT_4,),
    )
    wylaczenie = d.procedura_szczegolna and r.obowiazuje(KLUCZ_WYLACZENIE) and (
        d.faktura is None or r.obowiazuje(KLUCZ_WYLACZENIE, d.faktura, jako="faktura_po_zmianie")
    )
    r.ustal(
        "procedura_szczegolna", "Procedura szczególna wyłącza zasadę z faktury", bool(wylaczenie),
        "Procedura szczególna z art. 19a ust. 5a wyłącza zasadę z faktury, gdy wyłączenie obowiązuje.",
        (ART_19A_5A_PKT_1,),
    )
    if wylaczenie:
        wewnetrzne = r.policz(
            WYBOR_MOMENT,
            DaneMomentu(RodzajSprzedazy.OGOLNA, d.wykonanie, d.faktura, None, None),
            na_dzien=d.wykonanie,
        )
        r.ustal(
            "dzien_obowiazku", "Dzień powstania obowiązku", _dzien(wewnetrzne),
            "Procedura szczególna od 1.01.2027 wyłącza zasadę z faktury, więc liczy się dzień wykonania.",
            (ART_19A_5A,),
        )
        return r.wynik()
    termin = d.termin_platnosci
    if termin is None:
        raise _brak_terminu()
    podstawa: tuple[Podstawa, ...]
    if d.faktura is not None and r.porownaj_dni(
        "faktura_w_terminie", "Faktura wystawiona w terminie płatności", d.faktura, Relacja.NIE_WIEKSZE, termin,
        (ART_19A_5, ART_106I_3_PKT_4),
    ):
        dzien, podstawa = d.faktura, (ART_19A_5,)
    else:
        # Brak faktury albo faktura po terminie: obowiązek powstaje z chwilą upływu terminu płatności.
        dzien, podstawa = termin, (ART_19A_7, ART_106I_3_PKT_4)
    r.ustal(
        "dzien_obowiazku", "Dzień powstania obowiązku", dzien,
        "Dzień powstania obowiązku wynika z faktury wystawionej w terminie albo z terminu płatności.", podstawa,
    )
    return r.wynik()


WYBOR_MEDIA_NAJEM = Wybor(
    klucz="vat.moment_media_najem",
    od=OD_T,
    wiersze=(Wiersz(gdy=Gdy(), regula=moment_media_najem, okno=Okno(OD_T, None)),),
)

WYBORY: tuple[Wybor[DaneMediaNajem], ...] = (WYBOR_MEDIA_NAJEM,)
