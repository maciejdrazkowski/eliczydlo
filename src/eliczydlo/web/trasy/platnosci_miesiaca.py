"""Ekran „Rozliczenie miesiąca — Płatności” (krok 6 z 7) na stronie.

Tylko odczyt, jak `gui/screens/platnosci_miesiaca.py`: zobowiązania za
miesiąc z terminem, odbiorcą, rachunkiem i tytułem przelewu to gotowe
napisy `pobierz_platnosci_miesiaca`. Wpłatę rejestruje się na ekranie
„Podatki” (ewidencja wpłat), nie tutaj.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web.ekrany import Ekran, otworz, strona_ekranu
from eliczydlo.web.formaty import WALUTA, kwota_do_przelewu, kwota_lub_tekst
from eliczydlo.web.okres_miesiaca import nazwa_miesiaca, odczyt_lub_odmowa, okres_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="platnosci_miesiaca", sciezka="/platnosci")

ETYKIETY_STATUSU = {
    "nieoplacone": "Nieopłacone",
    "czesciowo": "Częściowo opłacone",
    "oplacone": "Opłacone",
}
RODZAJE_STATUSU = {
    "nieoplacone": "uwaga",
    "czesciowo": "info",
    "oplacone": "ok",
}


@router.get(EKRAN.sciezka)
def platnosci(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        okres = okres_ekranu(request, kon.teraz)
        dane, odmowa = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_platnosci_miesiaca(
                kon.cfg, kon.conn, okres, kontekst=kon.kontekst("płatności miesiąca")
            )
        )
        kontekst: dict[str, object] = {"okres": okres, "okres_nazwa": nazwa_miesiaca(okres), "odmowa": odmowa, "dane": None}
        if dane is not None:
            kontekst["dane"] = {
                "wiersze": [
                    {
                        "nazwa": p.nazwa,
                        # Kwota z tej kolumny idzie do przelewu: bez separatora tysięcy.
                        "kwota": p.kwota_tekst if p.kwota is None else f"{kwota_do_przelewu(p.kwota)} {WALUTA}",
                        "zaplacono": kwota_lub_tekst(p.zaplacono, p.zaplacono_tekst),
                        "termin": p.termin,
                        "odbiorca": p.odbiorca or "—",
                        "rachunek": p.rachunek or "—",
                        "tytul": p.tytul_przelewu,
                        "status": ETYKIETY_STATUSU.get(p.status, p.status),
                        "status_rodzaj": RODZAJE_STATUSU.get(p.status, "neutralny"),
                    }
                    for p in dane.pozycje
                ],
                "razem": kwota_lub_tekst(dane.razem, dane.razem_tekst),
                "zarejestrowano": kwota_lub_tekst(dane.zarejestrowano, dane.zarejestrowano_tekst),
                "pozostalo": kwota_lub_tekst(dane.pozostalo, dane.pozostalo_tekst),
                "zablokowane": dane.zablokowane,
                "powod_blokady": dane.powod_blokady,
            }
    return strona_ekranu(request, kon, "platnosci_miesiaca/platnosci.html", kontekst)
