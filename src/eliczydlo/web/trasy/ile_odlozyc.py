"""Ekran „Ile odłożyć” na stronie.

Rezerwa miesiąca (wpłaty klientów z VAT-em per wpłata, PIT i składka
zdrowotna za cały miesiąc) i zestawienie „należne a wpłacone w roku”
(VAT, PIT, zdrowotna, CIT) przychodzą gotowe z tych samych funkcji
co okno i CLI `podatki ile-odlozyc` (`polecenia.pobierz_ile_odlozyc`,
`polecenia.pobierz_zestawienie_nalezne_wplacone`); ekran sam niczego
nie liczy. Odczyt jest bez sieci i bez kolejki — jak „Płatności”.

„Nieznana” („—”) ma powód w `powod`; szablon wypisuje go zdaniem pod
tabelą i nie zamienia go na zero. Brak POST: ekran niczego nie zapisuje,
więc nie ma też tokenów operacji.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.ile_odlozyc import (
    DaneIleOdlozyc,
    DaneZestawieniaRocznego,
    Skladnik,
)
from eliczydlo.web.ekrany import Ekran, otworz, strona_ekranu
from eliczydlo.web.okres_miesiaca import (
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    okres_ekranu,
)

router = APIRouter()
EKRAN = Ekran(klucz="ile_odlozyc", sciezka="/ile-odlozyc")


def _skladnik(s: Skladnik) -> dict[str, str]:
    """Kwota albo odmowa jako napisy dla szablonu: reguła „szablony nie
    liczą” obowiązuje tu 1:1 jak dla kwot kroków rozliczenia."""
    return {"napis": s.napis(), "powod": s.powod, "nieznana": str(s.status == "nieznana")}


def _widok_wplat(dane: DaneIleOdlozyc) -> dict[str, Any]:
    return {
        "wiersze": [
            {
                "data": w.data,
                "kwota": w.kwota_tekst,
                "faktura": w.faktura or "—",
                "vat": w.vat_tekst,
                "powod_vat": w.powod_vat,
            }
            for w in dane.wplaty
        ],
        "vat": _skladnik(dane.vat),
        "pit": _skladnik(dane.pit),
        "zdrowotna": _skladnik(dane.zdrowotna),
        "razem": _skladnik(dane.razem),
        "uwagi": list(dane.uwagi),
    }


def _widok_zestawienia(dane: DaneZestawieniaRocznego) -> dict[str, Any]:
    return {
        "rok": str(dane.rok),
        "do_miesiaca": dane.do_miesiaca,
        "wiersze": [
            {
                "nazwa": w.nazwa,
                "nalezne": _skladnik(w.nalezne),
                "wplacone": w.wplacone_tekst(),
                "roznica": w.roznica_tekst,
            }
            for w in dane.wiersze
        ],
        "uwagi": list(dane.uwagi),
    }


@router.get(EKRAN.sciezka)
def ile_odlozyc(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        okres = okres_ekranu(request, kon.teraz, kon.cfg)
        dane, odmowa = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_ile_odlozyc(
                kon.cfg,
                kon.conn,
                okres,
                kontekst=kon.kontekst("ile odłożyć"),
                dzisiaj=kon.teraz.date(),
            )
        )
        zestawienie, odmowa_zestawienia = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_zestawienie_nalezne_wplacone(
                kon.cfg,
                kon.conn,
                int(okres[:4]),
                kontekst=kon.kontekst("należne a wpłacone w roku"),
                dzisiaj=kon.teraz.date(),
            )
        )
        kontekst: dict[str, object] = {
            "okres": okres,
            "okres_nazwa": nazwa_miesiaca(okres),
            "odmowa": odmowa,
            "odmowa_zestawienia": odmowa_zestawienia,
            "dane": _widok_wplat(dane) if dane is not None else None,
            "zestawienie": (
                _widok_zestawienia(zestawienie) if zestawienie is not None else None
            ),
        }
        return strona_ekranu(request, kon, "ile_odlozyc/ile_odlozyc.html", kontekst)
