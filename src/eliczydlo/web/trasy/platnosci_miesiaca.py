"""Ekran „Rozliczenie miesiąca — Płatności” (krok 6 z 7) na stronie.

Zobowiązania za miesiąc z terminem, odbiorcą, rachunkiem i tytułem
przelewu to gotowe napisy `pobierz_platnosci_miesiaca`; ekran sam niczego
nie liczy. Wpłatę rejestruje się na ekranie „Podatki” (ewidencja wpłat),
nie tutaj.

Kod QR przelewu (standard ZBP 2D) do pobrania: wiersz, przy którym kod powstaje,
ma przycisk, a przy pozostałych stoi powód (`pobierz_platnosci_miesiaca_z_kodem`).
Przycisk POST-em woła ten sam adapter co okno (`zapisz_kod_qr_przelewu`),
a CLI (`podatki qr-przelew`) funkcję `uslugi.przelew_qr.generuj` wprost;
odpowiedź to PNG zapisany także w
`20_BIEZACE/<rok>/przelewy/` — bajty odpowiedzi to bajty pliku, jak przy
wydrukach ekranu „Podatki”. Odmowa domeny (kwota wyrównana, brak rachunku
składkowego ZUS) to 409 z treścią odmowy, nie plik.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, otworz, strona_ekranu
from eliczydlo.web.formaty import WALUTA, kwota_do_przelewu, kwota_lub_tekst
from eliczydlo.web.okres_miesiaca import (
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    okres_ekranu,
    okres_z_napisu,
    wykonaj_lub_409,
)
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem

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
        okres = okres_ekranu(request, kon.teraz, kon.cfg)
        wynik, odmowa = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_platnosci_miesiaca_z_kodem(
                kon.cfg, kon.conn, okres, kontekst=kon.kontekst("płatności miesiąca")
            )
        )
        kontekst: dict[str, object] = {"okres": okres, "okres_nazwa": nazwa_miesiaca(okres), "odmowa": odmowa, "dane": None}
        if wynik is not None:
            dane, powody = wynik
            kontekst["dane"] = {
                "wiersze": [
                    {
                        "nazwa": p.nazwa,
                        # Kwota z tej kolumny idzie do przelewu: reszta po wpłatach, bez separatora tysięcy.
                        "kwota": p.kwota_tekst if p.pozostalo is None else f"{kwota_do_przelewu(p.pozostalo)} {WALUTA}",
                        "zaplacono": kwota_lub_tekst(p.zaplacono, p.zaplacono_tekst),
                        "termin": p.termin,
                        "odbiorca": p.odbiorca or "—",
                        "rachunek": p.rachunek or "—",
                        "tytul": p.tytul_przelewu,
                        "status": ETYKIETY_STATUSU.get(p.status, p.status),
                        "status_rodzaj": RODZAJE_STATUSU.get(p.status, "neutralny"),
                        # Kod QR: rodzaj pozycji wraca do adaptera w POST,
                        # token operacji wygenerowany na ten widok. Pusty powód znaczy, że przycisk jest.
                        "rodzaj": p.rodzaj,
                        "token_qr": operacje.nowy_token(),
                        "powod_kodu": powody.get(p.rodzaj, ""),
                    }
                    for p in dane.pozycje
                ],
                "razem": kwota_lub_tekst(dane.razem, dane.razem_tekst),
                "zarejestrowano": kwota_lub_tekst(dane.zarejestrowano, dane.zarejestrowano_tekst),
                "pozostalo": kwota_lub_tekst(dane.pozostalo, dane.pozostalo_tekst),
                "zablokowane": dane.zablokowane,
                "powod_blokady": dane.powod_blokady,
                "informacje": list(dane.informacje),
            }
    return strona_ekranu(request, kon, "platnosci_miesiaca/platnosci.html", kontekst)


@router.post("/platnosci/qr-przelew")
def kod_qr_przelewu(
    request: Request,
    okres: str = Form(""),
    rodzaj: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Kod QR przelewu (PNG) jako załącznik: ten sam adapter co okno
    (`polecenia.zapisz_kod_qr_przelewu`; CLI idzie wprost do
    `uslugi.przelew_qr.generuj`), ten sam plik na dysku. Powtórny
    POST przepisuje plik tą samą treścią — jak wydruki ekranu „Podatki”."""
    okres_napis = okres_z_napisu(okres or None, "")
    if not okres_napis:
        raise HTTPException(status_code=400, detail="Brak okresu.")
    if not rodzaj.strip():
        raise HTTPException(status_code=400, detail="Brak rodzaju zobowiązania.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        wynik = wykonaj_lub_409(
            lambda: polecenia.zapisz_kod_qr_przelewu(
                kon.cfg,
                kon.conn,
                okres_napis,
                rodzaj.strip(),
                kontekst=kon.kontekst(f"strona: kod QR przelewu {rodzaj.strip()} za {okres_napis}"),
            )
        )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))
