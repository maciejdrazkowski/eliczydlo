"""Historia (ekran `historia`): dziennik zdarzeń z filtrami i szczegółami.

Strona dziennika i listy filtrów idą przez `klienci.polecenia.
pobierz_strone_historii` i `pobierz_slowniki_historii`, szczegóły wpisu
przez `pobierz_wpis_historii` — te same adaptery co okno. Wszystko tylko do
odczytu (`uslugi.historia` nie ma ani jednej instrukcji zapisu), więc
otwarcie ekranu nie zostawia wpisu w dzienniku.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.historia import FiltrHistorii
from eliczydlo.web.ekrany import Ekran, Kolumna, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="historia", sciezka="/historia")

BRAK = "—"
STATUSY = (("wszystkie", "Wszystkie"), ("udane", "Udane"), ("nieudane", "Nieudane"))
KOLUMNY = (
    Kolumna("data", "Data"),
    Kolumna("operacja", "Operacja"),
    Kolumna("encja", "Encja"),
    Kolumna("status", "Status"),
    Kolumna("zrodlo", "Źródło"),
)
_POLA_FILTRU = ("okres", "encja", "operacja", "zrodlo")


def zdanie_stanu(strona: Any) -> str:
    """Trzy przypadki jak w oknie: są wpisy, filtr wyciął wszystko,
    dziennik jest pusty."""
    if strona.wpisy:
        return f"{strona.zakres_tekst} zdarzeń."
    if strona.pusta_z_filtru:
        return "Filtr nie przepuścił żadnego zdarzenia. Dziennik NIE jest pusty — zmień zawężenie albo wyczyść filtry."
    return (
        "Dziennik zdarzeń jest pusty — program nie zapisał jeszcze żadnej operacji w tej bazie. "
        "To normalny stan świeżej instalacji, nie błąd."
    )


def fakty_wpisu(wpis: Any) -> list[tuple[str, str]]:
    """Fakty panelu „Szczegóły zdarzenia” (te same pozycje co okno)."""
    encja = wpis.encja if wpis.encja_id is None else f"{wpis.encja} (id {wpis.encja_id})"
    return [
        ("Kiedy", wpis.data_tekst or wpis.ts),
        ("Okres zapisu", wpis.okres or BRAK),
        ("Encja", encja),
        ("Źródło", wpis.zrodlo or "nie zapisano"),
        ("Powód", wpis.powod or "nie podano"),
        ("Identyfikator polecenia", wpis.command_id or BRAK),
    ]


def _adres_strony(wartosci: dict[str, str], status: str, numer: int) -> str:
    return "/historia?" + urlencode({**wartosci, "status": status, "strona": numer})


@router.get(EKRAN.sciezka)
def historia(request: Request) -> Response:
    parametry = request.query_params
    wartosci = {pole: parametry.get(pole, "").strip() for pole in _POLA_FILTRU}
    status = parametry.get("status", "wszystkie").strip() or "wszystkie"
    if status not in {klucz for klucz, _ in STATUSY}:
        raise HTTPException(status_code=400, detail=f"Zły status: {status!r}.")
    numer_tekst = parametry.get("strona", "1").strip() or "1"
    if not numer_tekst.isdigit() or int(numer_tekst) < 1:
        raise HTTPException(status_code=400, detail=f"Zły numer strony: {numer_tekst!r}.")
    filtr = FiltrHistorii(status=status, **wartosci)  # type: ignore[arg-type]
    with otworz(request, EKRAN) as kon:
        kontekst = kon.kontekst("historia")
        slowniki = polecenia.pobierz_slowniki_historii(kon.cfg, kon.conn, kontekst=kontekst)
        try:
            strona = polecenia.pobierz_strone_historii(kon.cfg, kon.conn, filtr, int(numer_tekst), kontekst=kontekst)
        except NieprawidloweDaneError as blad:
            # Zły filtr (np. okres inny niż RRRR-MM) to błąd zapytania, nie awaria serwera.
            raise HTTPException(status_code=400, detail=str(blad)) from blad
    okresy, encje, operacje, zrodla = slowniki
    opcje = {"okres": okresy, "encja": encje, "operacja": operacje, "zrodlo": zrodla}
    wiersze = [
        {
            "id": str(w.id),
            "data": w.data_tekst or w.ts,
            "operacja": w.operacja,
            "encja": w.encja,
            "status": "Udana" if w.udana else "NIEUDANA",
            "status_rodzaj": "ok" if w.udana else "blad",
            "zrodlo": w.zrodlo or BRAK,
        }
        for w in strona.wpisy
    ]
    return strona_ekranu(
        request,
        kon,
        "historia/lista.html",
        {
            "kolumny": KOLUMNY,
            "wiersze": wiersze,
            "filtry": [{"nazwa": nazwa, "wartosc": wartosci[nazwa], "opcje": list(opcje[nazwa])} for nazwa in _POLA_FILTRU],
            "statusy": STATUSY,
            "status": status,
            "zdanie": zdanie_stanu(strona),
            "strona_nr": str(strona.strona),
            "stron": str(strona.liczba_stron),
            "poprzednia": _adres_strony(wartosci, status, strona.strona - 1) if strona.strona > 1 else "",
            "nastepna": (
                _adres_strony(wartosci, status, strona.strona + 1) if strona.strona < strona.liczba_stron else ""
            ),
        },
    )


@router.get("/historia/{wpis_id}")
def wpis_historii(request: Request, wpis_id: int) -> Response:
    with otworz(request, EKRAN) as kon:
        wpis = polecenia.pobierz_wpis_historii(kon.cfg, kon.conn, wpis_id, kontekst=kon.kontekst("historia: wpis"))
    if wpis is None:
        raise HTTPException(status_code=404, detail="Nie ma takiego wpisu w dzienniku.")
    return strona_ekranu(
        request,
        kon,
        "historia/wpis.html",
        {
            "tytul_wpisu": f"{wpis.operacja} — {wpis.encja}",
            "status": "Udana" if wpis.udana else "NIEUDANA",
            "status_rodzaj": "ok" if wpis.udana else "blad",
            "fakty": fakty_wpisu(wpis),
            "dane_przed": wpis.dane_przed or BRAK,
            "dane_po": wpis.dane_po or BRAK,
        },
    )
