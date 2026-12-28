"""Ekran „JPK_KR_PD” na stronie: plik JPK_KR_PD(1) spółki z o.o. za zamknięty
okres obrotowy, potwierdzenie zer w RPD i podgląd sum z pliku.

Trasa niczego nie liczy: kwoty i sumy idą z adapterów `klienci.polecenia`
(te same, co okno i CLI). Odmowa generatora albo potwierdzenia to wynik
strony (409 z komunikatem), a nie wyjątek. Tor księgowy pilnuje `otworz`
(404 dla KPiR), bo ekran ma tor `ksiegi_handlowe` w tabeli ekranów.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import KsiegiError
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.jpk_kr_pd import ZAKRESY_NIEWYKRYWALNE
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.formaty import opis_odmowy
from eliczydlo.web.okres_miesiaca import wykonaj_lub_409
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem

router = APIRouter()
EKRAN = Ekran(klucz="jpk_kr_pd", sciezka="/jpk-kr-pd")

_KOD_BRAK_PLIKU = "ksiegi.jpk_kr_pd_brak_pliku"

#: Napis przy każdym zakresie, którego program nie wykrywa. Zaznaczenie to potwierdzenie, że spółka NIE jest
#: w tym zakresie, więc napis mówi to wprost, tak jak okno. Kod zakresu zostaje w wartości pola.
_ETYKIETY_ZAKRESOW = {
    "zalacznik_3": "Potwierdzam, że spółka NIE jest jednostką z Załącznika nr 3 (PPP): ten zakres program nie wykrywa.",
}


def _okres_id(napis: str | None) -> int | None:
    """Numer okresu z formularza. Pusty napis to brak wyboru, nie zero."""
    if napis is None or not napis.strip():
        return None
    if not napis.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    return int(napis)


def _okres_id_wymagany(napis: str) -> int:
    wynik = _okres_id(napis)
    if wynik is None:
        raise HTTPException(status_code=400, detail="Nie wybrano okresu obrotowego.")
    return wynik


def _strona(
    request: Request,
    kon: KontekstEkranu,
    okres_id: int | None,
    *,
    sukces: str = "",
    ostrzezenia: tuple[str, ...] = (),
    blad: str = "",
    status: int = 200,
) -> Response:
    kontekst = kon.kontekst("strona: JPK_KR_PD")
    okresy = polecenia.pobierz_okresy_obrotowe(kon.cfg, kon.conn, kontekst=kontekst)
    widok: dict[str, Any] = {
        "okresy": [{"id": str(o.okres_id), "etykieta": o.etykieta} for o in okresy],
        "okres_id": "" if okres_id is None else str(okres_id),
        "zera": [],
        "do_potwierdzenia": [],
        "potwierdzone": [],
        "podglad": None,
        "niezgodnosci": [],
        "token_generuj": operacje.nowy_token(),
        "token_zera": operacje.nowy_token(),
        "token_zakres": operacje.nowy_token(),
        "token_pobierz": operacje.nowy_token(),
        "zakresy_niewykrywalne": [(zakres, _ETYKIETY_ZAKRESOW[zakres]) for zakres in ZAKRESY_NIEWYKRYWALNE],
        "sukces": sukces,
        "ostrzezenia": list(ostrzezenia),
        "blad": blad,
    }
    if okres_id is not None:
        try:
            stan = polecenia.stan_zer_jpk_kr_pd(kon.cfg, kon.conn, okres_id, kontekst=kontekst)
            widok["zera"] = list(stan.zera)
            widok["do_potwierdzenia"] = list(stan.do_potwierdzenia)
            widok["potwierdzone"] = list(stan.potwierdzone)
            try:
                podglad = polecenia.podglad_jpk_kr_pd(kon.cfg, kon.conn, okres_id, kontekst=kontekst)
            except KsiegiError as brak:
                if brak.kod != _KOD_BRAK_PLIKU:
                    raise
            else:
                widok["podglad"] = [
                    ("Okres od", podglad.okres_od),
                    ("Okres do", podglad.okres_do),
                    ("Kod urzędu", podglad.kod_urzedu),
                    ("Dekrety", podglad.liczba_dekretow),
                    ("Zapisy", podglad.liczba_zapisow),
                    ("C_1 liczba dekretów", podglad.c_1),
                    ("C_2 suma D_11", podglad.c_2),
                    ("C_3 liczba zapisów Z", podglad.c_3),
                    ("C_4 suma Z_4", podglad.c_4),
                    ("C_5 suma Z_7", podglad.c_5),
                    *((f"RPD {pole}", wartosc) for pole, wartosc in podglad.rpd.items()),
                ]
                widok["niezgodnosci"] = list(podglad.niezgodnosci)
        except Exception as wyjatek:  # noqa: BLE001 — odmowa usługi to komunikat na stronie, nie awaria
            # Odmowa generowania (`blad`) zostaje, bo wyjaśnia, co się stało z zapisem. Odmowa podglądu tylko ją uzupełnia.
            widok["blad"] = blad or opis_odmowy(wyjatek)
            status = 409
    return strona_ekranu(request, kon, "jpk_kr_pd/strona.html", widok, status=status)


@router.get(EKRAN.sciezka)
def jpk_kr_pd(request: Request) -> Response:
    okres_id = _okres_id(request.query_params.get("okres_id"))
    with otworz(request, EKRAN) as kon:
        return _strona(request, kon, okres_id)


@router.post("/jpk-kr-pd/generuj")
def generuj(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
    nadpisz: str = Form(""),
    korekta: str = Form(""),
) -> Response:
    operacje.sprawdz_token(token_operacji)
    id_okresu = _okres_id_wymagany(okres_id)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.generuj_jpk_kr_pd(
                kon.cfg,
                kon.conn,
                id_okresu,
                kontekst=kon.kontekst(f"strona: JPK_KR_PD za okres {id_okresu}"),
                nadpisz=nadpisz == "1",
                korekta=korekta == "1",
            )
        except Exception as blad:  # noqa: BLE001 — odmowa generatora jest wynikiem strony
            return _strona(request, kon, id_okresu, blad=opis_odmowy(blad), status=409)
        return _strona(
            request,
            kon,
            id_okresu,
            sukces=f"Zapisano plik {wynik.sciezka_xml.name}.",
            ostrzezenia=wynik.ostrzezenia,
        )


@router.post("/jpk-kr-pd/potwierdz-zera")
def potwierdz_zera(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
    pola: list[str] = Form([]),
) -> Response:
    operacje.sprawdz_token(token_operacji)
    id_okresu = _okres_id_wymagany(okres_id)
    with otworz(request, EKRAN) as kon:
        try:
            polecenia.potwierdz_zera_jpk_kr_pd(
                kon.cfg,
                kon.conn,
                id_okresu,
                pola,
                kontekst=kon.kontekst(f"strona: potwierdzenie zer JPK_KR_PD za okres {id_okresu}"),
            )
        except Exception as blad:  # noqa: BLE001 — odmowa potwierdzenia jest wynikiem strony
            return _strona(request, kon, id_okresu, blad=opis_odmowy(blad), status=409)
        return _strona(
            request,
            kon,
            id_okresu,
            sukces=f"Potwierdzono zera w dzienniku: {', '.join(pola)}.",
        )


@router.post("/jpk-kr-pd/potwierdz-zakres")
def potwierdz_zakres(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
    zakresy: list[str] = Form([]),
) -> Response:
    operacje.sprawdz_token(token_operacji)
    id_okresu = _okres_id_wymagany(okres_id)
    with otworz(request, EKRAN) as kon:
        try:
            polecenia.potwierdz_zakres_jpk_kr_pd(
                kon.cfg,
                kon.conn,
                id_okresu,
                zakresy,
                kontekst=kon.kontekst(f"strona: potwierdzenie zakresu JPK_KR_PD za okres {id_okresu}"),
            )
        except Exception as blad:  # noqa: BLE001 — odmowa potwierdzenia jest wynikiem strony
            return _strona(request, kon, id_okresu, blad=opis_odmowy(blad), status=409)
        return _strona(
            request,
            kon,
            id_okresu,
            sukces=f"Potwierdzono zakres w dzienniku: {', '.join(zakresy)}.",
        )


@router.post("/jpk-kr-pd/pobierz")
def pobierz(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
) -> Response:
    """Plik JPK_KR_PD za okres do pobrania. Ścieżkę daje usługa (ta sama, co podgląd), nigdy formularz."""
    operacje.sprawdz_token(token_operacji)
    id_okresu = _okres_id_wymagany(okres_id)
    with otworz(request, EKRAN) as kon:
        sciezka = wykonaj_lub_409(
            lambda: polecenia.sciezka_jpk_kr_pd(
                kon.cfg,
                kon.conn,
                id_okresu,
                kontekst=kon.kontekst(f"strona: pobranie JPK_KR_PD za okres {id_okresu}"),
            )
        )
        return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))
