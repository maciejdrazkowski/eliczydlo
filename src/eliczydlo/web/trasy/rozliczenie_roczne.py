"""Ekran „Rozliczenie roczne” (odpowiednik
`gui/screens/rozliczenie_roczne.py`; tor KPiR).

Lista kontrolna gotowości roku przychodzi jednym wywołaniem
`polecenia.pobierz_dane_rozliczenia_rocznego`; strona jej nie liczy.
„Przygotuj rozliczenie roczne” to `polecenia.zamknij_rok` (to samo co
CLI i ekran „Zamknięcia”) i jest NIEODWRACALNE: pisemne potwierdzenie
`ZAMKNIJ ROK RRRR` + jednorazowy token.

Załącznik roczny: `QFileDialog` zastąpiony wgrywaniem pliku. Limit
10 MiB (`EKRAN.limity_wgrywania`, middleware 413 przed rozebraniem
formularza; Caddy ma osobny `handle` z 12 MiB), rozszerzenia z
`polecenia.ROZSZERZENIA_ZALACZNIKOW_ROCZNYCH`; bajty i nazwę oddajemy
adapterowi `zarejestruj_zalacznik_roczny_z_bajtow`, który decyduje, gdzie
plik ląduje i czy zawartość zgadza się z rozszerzeniem. Jak w oknie:
dokument wchodzi do rejestru bez daty, więc na liście roku się nie
pojawia (otwarta kwestia projektowa opisana w ekranie okna).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.dokumenty import DuplikatDokumentuError
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import (
    LIMIT_ZALACZNIK_ROCZNY,
    Ekran,
    Kolumna,
    KontekstEkranu,
    otworz,
    rok_z_napisu,
    sprawdz_potwierdzenie,
    strona_ekranu,
)
from eliczydlo.web.formaty import tekst
from eliczydlo.web.wgrywanie import wczytaj_plik
from eliczydlo.web.wynik_strony import widok_wyniku

router = APIRouter()
EKRAN = Ekran(
    klucz="rozliczenie_roczne",
    sciezka="/rozliczenie-roczne",
    limity_wgrywania={"/rozliczenie-roczne/zalacznik": LIMIT_ZALACZNIK_ROCZNY},
)

_KOLUMNY_POZYCJI = (
    Kolumna("nazwa", "Pozycja"),
    Kolumna("opis", "Opis"),
    Kolumna("status", "Status"),
    Kolumna("powod", "Powód"),
)
_KOLUMNY_BRAKUJACYCH = (Kolumna("tytul", "Element"), Kolumna("opis", "Opis"), Kolumna("akcja", "Co zrobić"))
_KOLUMNY_ZALACZNIKOW = (
    Kolumna("nazwa", "Nazwa"),
    Kolumna("data", "Data"),
    Kolumna("format", "Format"),
    Kolumna("rozmiar", "Rozmiar", liczba=True),
)
_LIMIT_TEKST = "10 MiB"


def _widok(kon: KontekstEkranu, rok: int, *, wynik: dict[str, str] | None = None) -> dict[str, Any]:
    dane = polecenia.pobierz_dane_rozliczenia_rocznego(
        kon.cfg, kon.conn, rok, kontekst=kon.kontekst("rozliczenie roczne: odczyt")
    )
    mozna_przygotowac = not dane.poza_zakresem and not dane.pusty and not dane.brama
    if dane.poza_zakresem:
        komunikat_stanu = f"Działalność nie istniała w {dane.rok} — nie ma za ten rok rozliczenia."
    elif dane.pusty:
        komunikat_stanu = (
            f"Za rok {dane.rok} nie ma jeszcze żadnych wpisów w księdze — rozliczenie roczne nie ma z czego powstać."
        )
    else:
        komunikat_stanu = ""
    return {
        "rok": str(rok),
        "lata": [str(r) for r in range(kon.rok_biezacy - 5, kon.rok_biezacy + 1)],
        "wynik": wynik,
        "kafle": [
            ("Przychody narastająco", tekst(dane.przychody) or "—"),
            ("Koszty narastająco", tekst(dane.koszty) or "—"),
            ("Dochód", tekst(dane.dochod) or "—"),
        ],
        "rok_zamkniety": dane.rok_zamkniety,
        "suma_kontrolna": dane.suma_kontrolna,
        "komunikat_stanu": komunikat_stanu,
        "kolumny_pozycji": _KOLUMNY_POZYCJI,
        "pozycje": [
            {"nazwa": p.nazwa, "opis": p.opis, "status": p.status, "powod": p.powod} for p in dane.pozycje
        ],
        "brama": dane.brama,
        "mozna_przygotowac": mozna_przygotowac,
        "fraza": f"ZAMKNIJ ROK {dane.rok}",
        "token_zamkniecia": operacje.nowy_token(),
        "kolumny_brakujacych": _KOLUMNY_BRAKUJACYCH,
        "brakujace": [{"tytul": b.tytul, "opis": b.opis, "akcja": b.etykieta_akcji} for b in dane.brakujace],
        "kolumny_zalacznikow": _KOLUMNY_ZALACZNIKOW,
        "zalaczniki": [
            {"nazwa": z.nazwa, "data": z.data, "format": z.format, "rozmiar": z.rozmiar} for z in dane.zalaczniki
        ],
        "mozna_dodac_zalacznik": not dane.poza_zakresem,
        "token_zalacznika": operacje.nowy_token(),
        "akceptuj": ",".join(polecenia.ROZSZERZENIA_ZALACZNIKOW_ROCZNYCH),
        "limit_tekst": _LIMIT_TEKST,
    }


def _strona(
    request: Request, kon: KontekstEkranu, rok: int, *, wynik: dict[str, str] | None = None, status: int = 200
) -> Response:
    return strona_ekranu(
        request, kon, "rozliczenie_roczne/strona.html", _widok(kon, rok, wynik=wynik), status=status
    )


@router.get(EKRAN.sciezka)
def rozliczenie_roczne(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        return _strona(request, kon, rok_z_napisu(request.query_params.get("rok"), kon.rok_biezacy))


@router.post("/rozliczenie-roczne/zamknij")
def przygotuj_rozliczenie(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, kon.rok_biezacy)
        sprawdz_potwierdzenie(potwierdzenie, f"ZAMKNIJ ROK {rok_i}")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zamknij_rok(
                kon.cfg, kon.conn, rok_i, kontekst=kon.kontekst(f"strona: rozliczenie roczne, zamknięcie roku {rok_i}")
            )
            return {
                "tekst": f"Rok {wynik.rok} zamknięty, suma kontrolna {wynik.suma_kontrolna}. "
                f"Eksporty: {', '.join(p.name for p in wynik.eksport)}."
            }

        wynik, stan = operacje.jednorazowo(kon.ust, "rozliczenie_zamknij_rok", token_operacji, wykonaj)
        opis, kod = widok_wyniku(wynik, stan, f"Rozliczenie roczne {rok_i}")
        return _strona(request, kon, rok_i, wynik=opis, status=kod)


@router.post("/rozliczenie-roczne/zalacznik")
async def dodaj_zalacznik(
    request: Request,
    plik: UploadFile = File(...),
    token_operacji: str = Form(""),
    rok: str = Form(""),
) -> Response:
    nazwa, bajty = await wczytaj_plik(
        plik, limit=LIMIT_ZALACZNIK_ROCZNY, rozszerzenia=set(polecenia.ROZSZERZENIA_ZALACZNIKOW_ROCZNYCH)
    )

    def rejestruj() -> Response:
        with otworz(request, EKRAN) as kon:
            rok_i = rok_z_napisu(rok, kon.rok_biezacy)

            def wykonaj() -> dict[str, Any]:
                try:
                    polecenia.zarejestruj_zalacznik_roczny_z_bajtow(
                        kon.cfg,
                        kon.conn,
                        rok_i,
                        nazwa,
                        bajty,
                        kontekst=kon.kontekst(f"strona: załącznik roczny {rok_i}: {nazwa}"),
                    )
                except DuplikatDokumentuError as duplikat:
                    return {"tekst": f"Ten plik już jest w rejestrze: {duplikat}"}
                return {
                    "tekst": f"Plik „{nazwa}” wszedł do rejestru dokumentów. Na liście „Załączniki roczne” się NIE "
                    "pojawi: został zarejestrowany bez daty dokumentu, a lista roku przypisuje dokumenty wyłącznie po niej."
                }

            wynik, stan = operacje.jednorazowo(kon.ust, "zalacznik_roczny", token_operacji, wykonaj)
            opis, kod = widok_wyniku(wynik, stan, f"Załącznik roczny {rok_i}")
            return _strona(request, kon, rok_i, wynik=opis, status=kod)

    return await run_in_threadpool(rejestruj)
