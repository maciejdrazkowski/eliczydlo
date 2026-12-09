"""Ekran „Bank” (krok 2 z 7) na stronie.

Odpowiednik `gui/screens/bank.py` plus import wyciągu MT940, którego okno
nie ma (CLI `bank import-mt940`): kontrola kroku 2, nierozliczone pozycje
wyciągu okresu, dopasowanie automatyczne, ręczne rozstrzygnięcie jednej
pozycji (do faktury sprzedaży, do faktury zakupu albo „brak dopasowania”)
i — wyłącznie dla ksiąg handlowych — domknięcie rozrachunków z wyciągu.

Widok to wynik tych samych funkcji adaptera co okno; ekran niczego nie
liczy. Tor ksiąg handlowych rozstrzyga `ekrany.dostepny` (jedyny predykat
toru strony), a nie porównanie `rodzaj_ksiegi`.

Upload MT940: limit 1 MiB po stronie aplikacji (`EKRAN.limity_wgrywania`,
middleware `limity.LimitTresci` odcina za duże żądanie przed rozebraniem
formularza, `wgrywanie.wczytaj_plik` pilnuje go drugi raz), Caddy 2 MiB
na tej trasie. Plik nie jest wykonywany ani czytany ze ścieżki od
użytkownika: bajty idą do adaptera `importuj_mt940_i_eksportuj`, który
sam decyduje, gdzie leży kopia oryginału.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import ekrany_gui, operacje
from eliczydlo.web.ekrany import (
    LIMIT_MT940,
    Ekran,
    KontekstEkranu,
    dostepny,
    otworz,
    strona_ekranu,
)
from eliczydlo.web.formaty import kwota
from eliczydlo.web.okres_miesiaca import (
    Odsylacze,
    kroki_jako_wiersze,
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    odpowiedz_wyniku,
    okres_ekranu,
    okres_z_napisu,
    problemy_jako_wiersze,
)
from eliczydlo.web.wgrywanie import wczytaj_plik

router = APIRouter()
EKRAN = Ekran(
    klucz="bank",
    sciezka="/bank",
    pokrywa=("dialogi",),
    limity_wgrywania={"/bank/mt940": LIMIT_MT940},
)

ROZSZERZENIA_MT940 = frozenset({".mt940", ".sta"})
_TYPY_FAKTUR = {"sprzedaz", "zakup"}
_KROK = 2


def _opis_kandydata(kandydat: Any) -> str:
    if kandydat is None:
        return "brak propozycji"
    return f"faktura {kandydat.typ} {kandydat.numer} ({kandydat.pewnosc}, {kandydat.powod})"


def _strona(
    request: Request,
    kon: KontekstEkranu,
    okres: str,
    wynik_importu: dict[str, Any] | None = None,
    status: int = 200,
) -> Response:
    kontekst_polecenia = kon.kontekst("bank: widok kroku 2")
    stan, odmowa = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_stan_rozliczenia_miesiaca(kon.cfg, kon.conn, okres, kontekst=kontekst_polecenia)
    )
    pozycje, odmowa_pozycji = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_nierozliczone_pozycje_wyciagu(kon.cfg, kon.conn, okres, kontekst=kontekst_polecenia)
    )
    kontekst: dict[str, Any] = {
        "okres": okres,
        "okres_nazwa": nazwa_miesiaca(okres),
        "odmowa": odmowa or odmowa_pozycji,
        "stan": None,
        "pozycje": [],
        "liczba_pozycji": "0",
        "ksiegi_handlowe": dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg),
        "token_dopasuj": operacje.nowy_token(),
        "token_domknij": operacje.nowy_token(),
        "token_mt940": operacje.nowy_token(),
        "limit_mt940": "1 MiB",
        "wynik_importu": wynik_importu,
    }
    if stan is not None:
        problemy = stan.kroki[_KROK - 1].problemy
        odsylacze = Odsylacze(request, kon.cfg, okres, EKRAN.klucz)
        kontekst["stan"] = {
            "kroki": kroki_jako_wiersze(stan, odsylacze),
            "problemy": problemy_jako_wiersze(problemy, odsylacze),
            "liczba_problemow": str(len(problemy)),
        }
    if pozycje is not None:
        kontekst["pozycje"] = [
            {
                "id": str(p.pozycja_id),
                "data": p.data_waluty.isoformat(),
                "kwota": kwota(p.kwota),
                "opis": p.opis,
                "token": operacje.nowy_token(),
            }
            for p in pozycje
        ]
        kontekst["liczba_pozycji"] = str(len(pozycje))
    return strona_ekranu(request, kon, "bank/bank.html", kontekst, status=status)


@router.get(EKRAN.sciezka)
def bank(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        return _strona(request, kon, okres_ekranu(request, kon.teraz))


@router.post("/bank/dopasuj")
def dopasuj(request: Request, token_operacji: str = Form("")) -> Response:
    """Dopasowanie automatyczne CAŁEGO wyciągu (jak CLI `bank dopasuj`,
    bez okresu); wynik wraca z listą pozycji do ręcznego rozstrzygnięcia."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.dopasuj_wyciag_i_eksportuj(
                kon.cfg, kon.conn, kontekst=kon.kontekst("strona: dopasowanie automatyczne wyciągu")
            )
            przejrzenie = "; ".join(
                f"pozycja #{w.pozycja_id}, {kwota(w.kwota)}, {w.opis} — "
                + (_opis_kandydata(w.kandydat) if w.kandydat is not None else w.powod_braku or "brak propozycji")
                for w in wynik.do_przejrzenia
            )
            tekst = (
                f"Dopasowano automatycznie: {len(wynik.dopasowane_automatycznie)}. "
                f"Do ręcznego rozstrzygnięcia: {len(wynik.do_przejrzenia)}."
            )
            return {"tekst": f"{tekst} {przejrzenie}".strip()}

        wynik, stan = operacje.jednorazowo(kon.ust, "bank_dopasuj", token_operacji, wykonaj)
    return odpowiedz_wyniku(request, "Dopasowanie wyciągu", wynik, stan)


@router.post("/bank/rozstrzygnij")
def rozstrzygnij(
    request: Request,
    pozycja_id: str = Form(""),
    wybor: str = Form(""),
    faktura_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Ręczne rozstrzygnięcie JEDNEJ pozycji: `sprzedaz`/`zakup` (z id
    faktury) albo `brak`. Zły kształt pól to 400 przed zużyciem tokenu."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    if wybor not in _TYPY_FAKTUR | {"brak"}:
        raise HTTPException(
            status_code=400, detail="Wybierz: faktura sprzedaży, faktura zakupu albo brak dopasowania."
        )
    if wybor != "brak" and not faktura_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Podaj dodatnią liczbę całkowitą — id faktury.")
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            if wybor == "brak":
                polecenia.oznacz_bez_dopasowania(
                    kon.cfg,
                    kon.conn,
                    pozycja,
                    kontekst=kon.kontekst(f"strona: pozycja wyciągu #{pozycja} — brak dopasowania"),
                )
                return {"tekst": f"Pozycja #{pozycja}: zapisano „brak dopasowania”."}
            polecenia.zatwierdz_dopasowanie(
                kon.cfg,
                kon.conn,
                pozycja,
                faktura_id=int(faktura_id),
                typ=wybor,
                kontekst=kon.kontekst(
                    f"strona: pozycja wyciągu #{pozycja} — dopasowanie do faktury {wybor} id={int(faktura_id)}"
                ),
            )
            return {"tekst": f"Pozycja #{pozycja}: dopasowana do faktury {wybor} id={int(faktura_id)}."}

        wynik, stan = operacje.jednorazowo(kon.ust, f"bank_rozstrzygnij:{pozycja}", token_operacji, wykonaj)
    return odpowiedz_wyniku(request, "Rozstrzygnięcie pozycji", wynik, stan)


@router.post("/bank/domknij-rozrachunki")
def domknij_rozrachunki(request: Request, token_operacji: str = Form("")) -> Response:
    """Tor ksiąg handlowych: dekrety wpłat i rozliczenia rozrachunków z
    dopasowań bankowych. Dla KPiR 404 (ekran nie ma tej akcji)."""
    with otworz(request, EKRAN) as kon:
        if not dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg):
            raise HTTPException(status_code=404, detail="Domknięcie rozrachunków dotyczy ksiąg handlowych.")

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.domknij_rozrachunki_z_wyciagu(
                kon.cfg, kon.conn, kontekst=kon.kontekst("strona: domknięcie rozrachunków z wyciągu")
            )
            tekst = f"Domknięto rozrachunków: {len(wynik.domkniete)}."
            if wynik.pominiete:
                tekst += f" Pominięto: {len(wynik.pominiete)} (faktura bez dekretu)."
            return {"tekst": tekst}

        wynik, stan = operacje.jednorazowo(kon.ust, "bank_domknij_rozrachunki", token_operacji, wykonaj)
    return odpowiedz_wyniku(request, "Domknięcie rozrachunków", wynik, stan)


@router.post("/bank/mt940")
async def wgraj_mt940(
    request: Request,
    plik: UploadFile,
    token_operacji: str = Form(""),
    okres: str = Form(""),
) -> Response:
    """Import wyciągu MT940 z uploadu (limit `LIMIT_MT940`, rozszerzenia
    `.mt940`/`.sta`). Parser odmawia z numerem linii, nigdy nie pomija
    po cichu; ponowny import tego samego pliku nie dubluje pozycji."""
    operacje.sprawdz_token(token_operacji)
    nazwa, tresc = await wczytaj_plik(plik, limit=LIMIT_MT940, rozszerzenia=ROZSZERZENIA_MT940)
    with otworz(request, EKRAN) as kon:
        okres_widoku = okres_z_napisu(okres or None, okres_ekranu(request, kon.teraz))

        def wykonaj() -> dict[str, Any]:
            wynik, sciezka = polecenia.importuj_mt940_i_eksportuj(
                kon.cfg,
                kon.conn,
                nazwa,
                tresc,
                kontekst=kon.kontekst(f"strona: import wyciągu MT940 {nazwa}"),
            )
            return {
                "tekst": (
                    f"Wyciąg {sciezka.name}: {wynik.liczba_pozycji} pozycji w pliku, "
                    f"zaimportowane {len(wynik.zaimportowane)}, pominięte duplikaty {wynik.pominiete_duplikaty}."
                )
            }

        wynik, stan = operacje.jednorazowo(kon.ust, "bank_mt940", token_operacji, wykonaj)
        wynik_importu = {
            "tekst": str(wynik.get("tekst", wynik.get("blad", ""))),
            "blad": "blad" in wynik,
            "powtorka": stan == "powtorka",
        }
        return _strona(request, kon, okres_widoku, wynik_importu, status=409 if stan == "w_toku" else 200)
