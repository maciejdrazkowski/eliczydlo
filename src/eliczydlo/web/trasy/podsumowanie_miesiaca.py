"""Ekran „Rozliczenie miesiąca — Podsumowanie” na stronie.

Tekst miesiąca prostym językiem — ten sam napis co okno, CLI i PDF
(`DanePodsumowania.tekst` z `uslugi.podsumowanie`); trasa niczego nie
liczy i niczego nie przerabia. PDF do pobrania idzie POST-em przez ten
sam adapter co okno (`zapisz_podsumowanie_pdf`), odpowiedź to bajty
pliku zapisanego także w `20_BIEZACE/<rok>/podsumowania/` (jak wydruki
i kod QR). E-mail jest jedyną operacją sieciową i NIE wychodzi z
procesu strony: trasa tylko ZLECA rodzaj `podsumowanie_email` do
kolejki workera (`uslugi.kolejka.zlec`), który woła ten sam adapter co
okno i CLI. Liczby wstępne dostają w nagłówku dopisek „wstępne”, a zdanie o przyczynie
banera podaje `DanePodsumowania.baner` —
decyzje podejmuje warstwa usług (`DanePodsumowania.wstepne` i `baner`), nie
szablon.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import kolejka
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, otworz, strona_ekranu
from eliczydlo.web.okres_miesiaca import (
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    okres_ekranu,
    okres_z_napisu,
    wykonaj_lub_409,
)
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.web.trasy.zadania import fragment_zadania

router = APIRouter()
EKRAN = Ekran(klucz="podsumowanie_miesiaca", sciezka="/podsumowanie")

#: Rozdzielacze listy odbiorców — tak samo tolerancyjne jak pole okna
#: (`gui/screens/podsumowanie_miesiaca.py`) i CLI (`--do` powtórzone);
#: adresy sprawdza dopiero `uslugi.mail._odbiorcy` przed połączeniem.
_ROZDZIELACZE_ODBIORCOW = re.compile(r"[,;\s]+")


@router.get(EKRAN.sciezka)
def podsumowanie(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        okres = okres_ekranu(request, kon.teraz)
        dane, odmowa = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_podsumowanie(
                kon.cfg,
                kon.conn,
                okres,
                kontekst=kon.kontekst("podsumowanie miesiąca"),
                dzisiaj=kon.teraz.date(),
            )
        )
        kontekst: dict[str, object] = {
            "okres": okres,
            "okres_nazwa": nazwa_miesiaca(okres),
            "odmowa": odmowa,
            "dane": None,
            "token_pdf": operacje.nowy_token(),
            "token_email": operacje.nowy_token(),
        }
        if dane is not None:
            kontekst["dane"] = {
                "wstepne": dane.wstepne,
                "baner": dane.baner,
                "tekst": dane.tekst,
                "razem": dane.razem_tekst,
            }
    return strona_ekranu(request, kon, "podsumowanie_miesiaca/podsumowanie.html", kontekst)


@router.post("/podsumowanie/pdf")
def podsumowanie_pdf(
    request: Request,
    okres: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """PDF podsumowania jako załącznik odpowiedzi: ten sam adapter co
    okno i CLI, ten sam plik na dysku (powtórny POST przepisuje go tą
    samą treścią, jak wydruki ekranu „Podatki”). Odmowa domeny to 409 z
    treścią odmowy, nie plik."""
    okres_napis = okres_z_napisu(okres or None, "")
    if not okres_napis:
        raise HTTPException(status_code=400, detail="Brak okresu.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        sciezka = wykonaj_lub_409(
            lambda: polecenia.zapisz_podsumowanie_pdf(
                kon.cfg,
                kon.conn,
                okres_napis,
                kontekst=kon.kontekst(f"strona: PDF podsumowania miesiąca {okres_napis}"),
                dzisiaj=kon.teraz.date(),
            )
        )
        return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/podsumowanie/email")
def podsumowanie_email(
    request: Request,
    okres: str = Form(""),
    token_operacji: str = Form(""),
    odbiorcy: str = Form(""),
    tresc: str = Form(""),
) -> Response:
    """Zlecenie wysyłki podsumowania (PDF w załączniku) — WYŁĄCZNIE przez
    worker (rodzaj `podsumowanie_email`), bo strona nie ma sieci. Odmowy
    usługi (zły adres, brak konfiguracji czy hasła SMTP) nie da się
    rzucić przed zleceniem bez wołania usługi, więc lecą jako wynik
    zadania w kolejce; `fragment_zadania` pokaże je tam."""
    token = operacje.sprawdz_token(token_operacji)
    okres_napis = okres_z_napisu(okres or None, "")
    if not okres_napis:
        return fragment_zadania(request, None, blad="Podaj okres w formacie RRRR-MM.", status=400)
    adresy = [a for a in _ROZDZIELACZE_ODBIORCOW.split(odbiorcy) if a]
    if not adresy:
        return fragment_zadania(request, None, blad="Podaj co najmniej jednego odbiorcę.", status=400)
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "podsumowanie_email",
                {"okres": okres_napis, "odbiorcy": adresy, "tresc": tresc or None},
                kontekst=kon.kontekst("strona: wysyłka podsumowania miesiąca e-mailem"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)
