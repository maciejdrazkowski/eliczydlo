"""Ekran „Prognoza gotówki” na stronie.

Saldo z wyciągów, wpływy z nieopłaconych faktur sprzedaży, wydatki z
faktur zakupu i z wpłat podatków oraz ZUS przychodzą gotowe z tej samej
funkcji co okno i CLI `prognoza gotowki`
(`polecenia.pobierz_prognoze_gotowki`); ekran sam niczego nie liczy.
Odczyt jest bez sieci i bez kolejki.

„Bez kwoty” („—”) ma powód na liście pozycji bez kwoty i w uzupelnieniach
okien; szablon nie zamienia odmowy na zero. Brak POST: ekran niczego nie
zapisuje, więc nie ma też tokenów operacji.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.prognoza_gotowki import OknoPrognozy, PrognozaGotowki
from eliczydlo.web.ekrany import Ekran, otworz, strona_ekranu
from eliczydlo.web.okres_miesiaca import odczyt_lub_odmowa

router = APIRouter()
EKRAN = Ekran(klucz="prognoza_gotowki", sciezka="/prognoza-gotowki")


def _widok_okna(okno: OknoPrognozy) -> dict[str, Any]:
    return {
        "etykieta": okno.etykieta,
        "do_dnia": okno.do_dnia.isoformat(),
        "wplywy": okno.wplywy_tekst,
        "wydatki": okno.wydatki_tekst,
        "prognoza": okno.prognoza_tekst,
        "uzupelnienia": list(okno.uzupelnienia),
    }


def _widok_prognozy(dane: PrognozaGotowki) -> dict[str, Any]:
    return {
        "na_dzien": dane.na_dzien.isoformat(),
        "horyzont": dane.horyzont.isoformat(),
        "saldo_razem": dane.saldo_razem_tekst,
        "saldo_powod": dane.saldo_powod,
        "salda": [
            {
                "rachunek": s.rachunek,
                "saldo": s.saldo_tekst or "—",
                "na_dzien": s.na_dzien.isoformat() if s.na_dzien else "",
                "powod": s.powod,
            }
            for s in dane.salda
        ],
        "okno_30": _widok_okna(dane.okno_30),
        "okno_90": _widok_okna(dane.okno_90),
        "wplaty": [
            {
                "termin": w.termin.isoformat(),
                "okno": w.okno,
                "nazwa": f"{w.nazwa} za {w.okres}",
                "do_zaplaty": w.pozostalo_tekst or "—",
                "uwaga": (
                    "szacunek z poprzedniego miesiąca" if w.szacunek else w.status
                ),
            }
            for w in dane.wplaty
        ],
        "naleznosci": [
            {
                "termin": n.termin.isoformat() if n.termin else "—",
                "okno": n.okno,
                "numer": n.numer,
                "kontrahent": n.kontrahent,
                "kwota": n.brutto_tekst,
                "powod_bez_terminu": n.powod_bez_terminu or "",
            }
            for n in dane.naleznosci
        ],
        "zakupy": [
            {
                "numer": z.numer,
                "sprzedawca": z.sprzedawca,
                "kwota": z.brutto_tekst,
                "waluta": z.waluta,
                "termin": z.termin.isoformat() if z.termin else "—",
                "okno": z.okno,
                "powod_bez_terminu": z.powod_bez_terminu or "",
            }
            for z in dane.zakupy
        ],
        "bez_kwoty": [
            {
                "termin": p.termin.isoformat() if p.termin else "—",
                "rodzaj": p.rodzaj,
                "opis": p.opis,
            }
            for p in dane.bez_kwoty
        ],
        "uwagi": list(dane.uwagi),
    }


@router.get(EKRAN.sciezka)
def prognoza_gotowki(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dane, odmowa = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_prognoze_gotowki(
                kon.cfg, kon.conn, kontekst=kon.kontekst("prognoza gotówki")
            )
        )
        kontekst: dict[str, object] = {
            "odmowa": odmowa,
            "dane": _widok_prognozy(dane) if dane is not None else None,
        }
        return strona_ekranu(
            request, kon, "prognoza_gotowki/prognoza_gotowki.html", kontekst
        )
