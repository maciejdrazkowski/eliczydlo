"""Ekran „Faktura zaliczkowa i rozliczeniowa” (ZAL i ROZ).

Strona zleca wystawienie przez kolejkę (`faktura_zaliczkowa`), tak jak kreator FV: wysyłka do KSeF
idzie wyłącznie przez workera, środowisko bierze z sesji, a odmowy (zły zestaw, spółka, numer
zaliczki) wychodzą PRZED kolejką i nie zużywają tokenu operacji. Ten sam adapter co okno i CLI
(`klienci.polecenia.wystaw_zaliczke_z_formularza`).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError
from eliczydlo.uslugi import kolejka
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, otworz, rok_z_napisu, sprawdz_potwierdzenie, strona_ekranu
from eliczydlo.web.ekrany_gui import TOR_KSIEGI_HANDLOWE
from eliczydlo.web.srodowisko_ksef import srodowisko_ksef
from eliczydlo.web.trasy.zadania import fragment_zadania

router = APIRouter()
EKRAN = Ekran(klucz="faktury_zaliczkowe", sciezka="/faktury-zaliczkowe", pokrywa=())

_RODZAJE = {"ZAL": "faktura zaliczkowa", "ROZ": "faktura rozliczeniowa"}


def _fraza(srodowisko: str, nip: str) -> str:
    return f"WYSLIJ {srodowisko.upper()} {nip}"


@router.get(EKRAN.sciezka)
def strona(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        widok: dict[str, Any] = {
            "rok": kon.rok_biezacy,
            "token_wystawu": operacje.nowy_token(),
            "srodowisko": srodowisko_ksef(kon.sesja, kon.cfg),
        }
        return strona_ekranu(request, kon, "faktury_zaliczkowe/strona.html", widok)


@router.post("/faktury-zaliczkowe/wystaw")
def wystaw(
    request: Request,
    token_operacji: str = Form(""),
    potwierdzenie: str = Form(""),
    rodzaj: str = Form(""),
    rok: str = Form(""),
    nabywca_nip: str = Form(""),
    nabywca_nazwa: str = Form(""),
    nabywca_adres_l1: str = Form(""),
    nabywca_adres_l2: str = Form(""),
    sprzedawca_adres_l1: str = Form(""),
    sprzedawca_adres_l2: str = Form(""),
    miejsce: str = Form(""),
    data_wystawienia: str = Form(""),
    data_sprzedazy: str = Form(""),
    tryb_vat: str = Form("vat"),
    pozycja_nazwa: str = Form(""),
    pozycja_ilosc: str = Form("1"),
    pozycja_jm: str = Form("szt"),
    pozycja_cena_netto: str = Form(""),
    pozycja_stawka_vat: str = Form("23"),
    kwota_zaplaty: str = Form(""),
    stawka_zaliczki: str = Form(""),
    data_otrzymania: str = Form(""),
    zaliczki: str = Form(""),
    termin: str = Form(""),
) -> Response:
    """Krok 2 kreatora: zlecenie wystawienia ZAL albo ROZ workerowi. Każda odmowa
    (rodzaj, formularz, potwierdzenie) wychodzi PRZED kolejką i nie zużywa tokenu."""
    token = operacje.sprawdz_token(token_operacji)
    if rodzaj not in _RODZAJE:
        raise HTTPException(status_code=400, detail="Rodzaj: ZAL (zaliczka) albo ROZ (rozliczenie).")
    with otworz(request, EKRAN) as kon:
        rok_wartosc = rok_z_napisu(rok, kon.rok_biezacy)
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
        sprawdz_potwierdzenie(potwierdzenie, _fraza(srodowisko, nabywca_nip))
        # Sprzedawca (NIP, nazwa) idzie z konfiguracji w adapterze; tu tylko nagłówek formularza,
        # w zestawie pól, który adapter przyjmuje (nieznane pole to odmowa).
        pola = {
            "data_wystawienia": data_wystawienia,
            "data_sprzedazy": data_sprzedazy or data_wystawienia,
            "miejsce_wystawienia": miejsce,
            "sprzedawca_adres_l1": sprzedawca_adres_l1,
            "sprzedawca_adres_l2": sprzedawca_adres_l2,
            "nabywca_nazwa": nabywca_nazwa,
            "nabywca_adres_l1": nabywca_adres_l1,
            "nabywca_adres_l2": nabywca_adres_l2,
            "tryb_vat": tryb_vat,
            "usluga_budowlana": "nie",
        }
        pozycje = [
            {
                "nazwa": pozycja_nazwa,
                "ilosc": pozycja_ilosc,
                "jm": pozycja_jm,
                "cena_netto": pozycja_cena_netto,
                "stawka_vat": pozycja_stawka_vat,
                "zalacznik_15": "nie",
            }
        ]
        parametry: dict[str, Any] = {
            "rodzaj": rodzaj,
            "rok": rok_wartosc,
            "nabywca_nip": nabywca_nip,
            "srodowisko": srodowisko,
            "pola": pola,
            "pozycje": pozycje,
        }
        if rodzaj == "ZAL":
            parametry.update(
                kwota_zaplaty=kwota_zaplaty,
                stawka=stawka_zaliczki,
                data_otrzymania=data_otrzymania or data_wystawienia,
            )
        else:
            parametry["zaliczki"] = zaliczki
            parametry["termin"] = termin
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "faktura_zaliczkowa",
                parametry,
                kontekst=kon.kontekst(f"strona: {_RODZAJE[rodzaj]} dla NIP {nabywca_nip} ({srodowisko})"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)
