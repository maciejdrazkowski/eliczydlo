"""Usługi kursu do VAT: dzień kursu, dzień obowiązku najmu i mediów oraz zmiana zasady kursu.

Odczyty niczego nie zapisują. Zmiana zasady sprawdza regułę przed zapisem, a zapis ustawienia robi rdzeń.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_usluga_zapisy
from eliczydlo.moduly.vat.baza_kurs import poczatek_po_dochodowej, zasada_na
from eliczydlo.moduly.vat.dane_kurs import (
    KLUCZ_ZASADY,
    DaneKursu,
    DaneZmianyZasady,
    ZasadaKursu,
    ZmienionaZasada,
    ZmienZasadeKursu,
    wartosc_ustawienia,
)
from eliczydlo.moduly.vat.dane_obowiazek import DaneMediaNajem
from eliczydlo.moduly.vat.reguly_kurs import WYBOR_KURS, WYBOR_ZMIANA_ZASADY
from eliczydlo.moduly.vat.reguly_obowiazek import WYBOR_MEDIA_NAJEM
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def dzien_kursu(k: Kontekst, d: DaneKursu) -> Obliczenie:
    return policz(WYBOR_KURS, d, cechy=k.firma.na_dzien(d.obowiazek), na_dzien=d.obowiazek, przepisy=k.przepisy)


def moment_media_najem(k: Kontekst, d: DaneMediaNajem) -> Obliczenie:
    return policz(WYBOR_MEDIA_NAJEM, d, cechy=k.firma.na_dzien(d.wykonanie), na_dzien=d.wykonanie, przepisy=k.przepisy)


def _dzien_ustalenia(o: Obliczenie, klucz: str) -> date | None:
    for ustalenie in o.ustalenia:
        if ustalenie.klucz == klucz:
            if not isinstance(ustalenie.wartosc, date):
                raise ValueError(f"Ustalenie {klucz} nie jest datą.")
            return ustalenie.wartosc
    return None


def zmien_zasade_kursu(k: Kontekst, p: ZmienZasadeKursu) -> ZmienionaZasada:
    okno = zasada_na(k.conn, p.wniosek)
    # Brak okna znaczy NBP bez początku. Za początek przyjmuje się dzień wniosku, więc przy luce zmiana jest ostrożna.
    obecna, obecna_od = (ZasadaKursu.NBP, p.wniosek) if okno is None else okno
    dane = DaneZmianyZasady(
        obecna=obecna,
        nowa=p.zasada,
        obecna_od=obecna_od,
        poczatek_po_dochodowej=poczatek_po_dochodowej(k.conn, obecna_od),
        wniosek=p.wniosek,
    )
    o = policz(WYBOR_ZMIANA_ZASADY, dane, cechy=k.firma.na_dzien(p.wniosek), na_dzien=p.wniosek, przepisy=k.przepisy)
    obowiazuje_od = _dzien_ustalenia(o, "obowiazuje_od")
    if obowiazuje_od is None:
        raise ValueError("Zmiana zasady kursu bez dnia obowiązywania to błąd programu.")
    rdzen_usluga_zapisy.zmien_ustawienie(k, KLUCZ_ZASADY, wartosc_ustawienia(p.zasada), obowiazuje_od)
    return ZmienionaZasada(
        zasada=p.zasada,
        obowiazuje_od=obowiazuje_od,
        najwczesniejsza_zmiana=_dzien_ustalenia(o, "najwczesniejsza_zmiana"),
    )
