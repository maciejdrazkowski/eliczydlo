"""Ekran „Rozliczenie miesiąca — Zamknięcie” (krok 7 z 7) na stronie.

Odpowiednik `gui/screens/zamkniecie_krok7.py`: lista kontrolna siedmiu
kroków, kwoty miesiąca, artefakty (pliki do pobrania) i jedna mutacja —
`domknij_miesiac`. To adapter wybiera czynność właściwą dla toru
(pieczęć miesiąca KPiR z eksportami audytowymi albo miękkie domknięcie
miesiąca ksiąg rachunkowych); strona jej nie wybiera, tylko dobiera
napisy i frazę potwierdzenia przez `uslugi.nawigacja.dostepny`.

Operacja jest nieodwracalna (KPiR: program nie ma funkcji otwierającej
miesiąc z powrotem), więc formularz wymaga pisemnego potwierdzenia
(`ZAMKNIJ RRRR-MM`, dla ksiąg handlowych `DOMKNIJ RRRR-MM`) i tokenu
operacji. Bramkę (`mozna_zamknac`, miesiąc już zamknięty, poza zakresem
księgi) sprawdza usługa wewnątrz `domknij_miesiac` i jej odmowa wraca
jako komunikat; strona nie powtarza tych warunków po swojemu, więc drugi
POST z tym samym tokenem dostaje wynik pierwszego.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.uslugi import nawigacja
from eliczydlo.web.ekrany import (
    Ekran,
    Kolumna,
    KontekstEkranu,
    dostepny,
    otworz,
    sprawdz_potwierdzenie,
    strona_ekranu,
)
from eliczydlo.web.formaty import kwota_lub_tekst
from eliczydlo.web.okres_miesiaca import (
    Odsylacze,
    kroki_jako_wiersze,
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    okres_ekranu,
    okres_z_napisu,
)
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem

router = APIRouter()
EKRAN = Ekran(klucz="zamkniecie_krok7", sciezka="/zamkniecie", pokrywa=("dialogi",))

KOLUMNY_LISTY = (
    Kolumna("numer", "Nr"),
    Kolumna("nazwa", "Krok"),
    Kolumna("status", "Status"),
    Kolumna("powod", "Powód"),
)
KOLUMNY_KWOT = (Kolumna("nazwa", "Pozycja"), Kolumna("kwota", "Kwota", liczba=True))
KOLUMNY_ARTEFAKTOW = (
    Kolumna("nazwa", "Artefakt"),
    Kolumna("format", "Format"),
    Kolumna("stan", "Stan"),
    Kolumna("pobierz", "Pobierz"),
)


def fraza_zamkniecia(okres: str, ksiegi_handlowe: bool) -> str:
    return f"{'DOMKNIJ' if ksiegi_handlowe else 'ZAMKNIJ'} {okres}"


def _strona(
    request: Request,
    kon: KontekstEkranu,
    okres: str,
    wynik: dict[str, Any] | None = None,
    status: int = 200,
) -> Response:
    pods, odmowa = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_podsumowanie_zamkniecia(
            kon.cfg, kon.conn, okres, kontekst=kon.kontekst("zamknięcie miesiąca: podsumowanie")
        )
    )
    stan, _ = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_stan_rozliczenia_miesiaca(
            kon.cfg, kon.conn, okres, kontekst=kon.kontekst("zamknięcie miesiąca: kroki procesu")
        )
    )
    ksiegi_handlowe = dostepny(nawigacja.TOR_KSIEGI_HANDLOWE, kon.cfg)
    kontekst: dict[str, Any] = {
        "okres": okres,
        "okres_nazwa": nazwa_miesiaca(okres),
        "kroki": kroki_jako_wiersze(stan, Odsylacze(request, kon.cfg, kon.conn, okres, EKRAN.klucz)) if stan is not None else [],
        "odmowa": odmowa,
        "pods": None,
        "wynik": wynik,
        "ksiegi_handlowe": ksiegi_handlowe,
        "fraza": fraza_zamkniecia(okres, ksiegi_handlowe),
        "token": operacje.nowy_token(),
        "token_pobrania": operacje.nowy_token(),
        "token_mimo": operacje.nowy_token(),
        "kolumny_listy": KOLUMNY_LISTY,
        "kolumny_kwot": KOLUMNY_KWOT,
        "kolumny_artefaktow": KOLUMNY_ARTEFAKTOW,
    }
    if pods is not None:
        kontekst["pods"] = {
            "okres_obrotowy": pods.okres_obrotowy_nazwa,
            "lista": [
                {"numer": str(k.numer), "nazwa": k.nazwa, "status": k.status, "powod": k.powod_blokady}
                for k in pods.lista_kontrolna
            ],
            "kwoty": [
                {"nazwa": nazwa, "kwota": kwota_lub_tekst(liczba, tekst_kwoty)}
                for (nazwa, tekst_kwoty), liczba in zip(pods.kwoty, pods.kwoty_dec, strict=True)
            ],
            "razem": kwota_lub_tekst(pods.razem, pods.razem_tekst),
            "artefakty": [
                {
                    "indeks": str(i),
                    "nazwa": a.nazwa,
                    "format": a.format,
                    "stan": "gotowy" if a.gotowy else "brak pliku",
                    "pobierz": a.gotowy,
                }
                for i, a in enumerate(pods.artefakty)
            ],
            "suma_kontrolna": pods.suma_kontrolna,
            "wersja_regul": pods.wersja_regul,
            "mozna_zamknac": pods.mozna_zamknac,
            "powod_odmowy": pods.powod_odmowy,
            "zamkniety": pods.zamkniety,
            "zamknieto_ts": pods.zamknieto_ts,
            "poza_zakresem": pods.poza_zakresem_ksiegi,
            "pusty": pods.pusty,
            "ostrzezenie_regul": pods.ostrzezenie_regul,
            "furtka": pods.furtka,
            "problemy_obchodzalne": [p.opis for p in pods.problemy_obchodzalne],
        }
    return strona_ekranu(request, kon, "zamkniecie_krok7/zamkniecie.html", kontekst, status=status)


@router.get(EKRAN.sciezka)
def zamkniecie(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        return _strona(request, kon, okres_ekranu(request, kon.teraz, kon.cfg))


def _odpowiedz_po_domknieciu(
    request: Request,
    kon: KontekstEkranu,
    okres: str,
    token_operacji: str,
    wykonaj: Callable[[], dict[str, str]],
) -> Response:
    # Skrót danych zostaje w kluczu w obu torach. W KPiR zamknięcie miesiąca jest nieodwracalne, ale cel jest we frazie
    # potwierdzenia, a ponowne zamknięcie tego samego miesiąca odmawia usługa. W księgach handlowych domknięcie to
    # odwracalny ślad w dzienniku, a powtórne z innymi danymi dopisuje kolejny. Inny okres ma osobną nazwę operacji.
    wynik, stan = operacje.jednorazowo(
        kon.ust,
        f"zamkniecie:{okres}",
        token_operacji,
        wykonaj,
        skrot_danych=request.state.skrot_danych,
        odmowa_zwalnia_token=True,
    )
    widok = {
        "tekst": str(wynik.get("tekst", wynik.get("blad", ""))),
        "blad": "blad" in wynik,
        "powtorka": stan == "powtorka",
    }
    return _strona(request, kon, okres, widok, status=409 if stan == "w_toku" else 200)


@router.post("/zamkniecie/zamknij")
def zamknij(
    request: Request,
    okres: str = Form(""),
    potwierdzenie: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    okres = okres_z_napisu(okres or None, "")
    if not okres:
        raise HTTPException(status_code=400, detail="Brak okresu.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        ksiegi_handlowe = dostepny(nawigacja.TOR_KSIEGI_HANDLOWE, kon.cfg)
        sprawdz_potwierdzenie(potwierdzenie, fraza_zamkniecia(okres, ksiegi_handlowe))

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.domknij_miesiac(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zamknięcie miesiąca {okres}"),
                okres=okres,
            )
            return {"tekst": wynik.komunikat}

        return _odpowiedz_po_domknieciu(request, kon, okres, token_operacji, wykonaj)


@router.post("/zamkniecie/zamknij-mimo-ostrzezen")
def zamknij_mimo_ostrzezen(
    request: Request,
    okres: str = Form(""),
    potwierdzenie: str = Form(""),
    uzasadnienie: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Furtka na blokady WYŁĄCZNIE obchodzalne. Brak uzasadnienia albo potwierdzenia odmawia przed tokenem;
    usługa zapisuje uzasadnienie i listę obejść w dzienniku."""
    okres = okres_z_napisu(okres or None, "")
    if not okres:
        raise HTTPException(status_code=400, detail="Brak okresu.")
    if not uzasadnienie.strip():
        raise HTTPException(status_code=400, detail="Zamknięcie mimo ostrzeżeń wymaga uzasadnienia.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        ksiegi_handlowe = dostepny(nawigacja.TOR_KSIEGI_HANDLOWE, kon.cfg)
        sprawdz_potwierdzenie(potwierdzenie, fraza_zamkniecia(okres, ksiegi_handlowe))

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.domknij_miesiac(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zamknięcie miesiąca {okres} mimo ostrzeżeń"),
                okres=okres,
                mimo_ostrzezen=True,
                uzasadnienie=uzasadnienie.strip(),
            )
            return {"tekst": wynik.komunikat}

        return _odpowiedz_po_domknieciu(request, kon, okres, token_operacji, wykonaj)


@router.post("/zamkniecie/pobierz")
def pobierz_artefakt(
    request: Request,
    okres: str = Form(""),
    indeks: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Plik eksportu z listy artefaktów kroku Ścieżkę podaje adapter
    (`pobierz_artefakty_miesiaca`), z formularza przychodzi tylko
    numer pozycji listy."""
    okres = okres_z_napisu(okres or None, "")
    if not okres or not indeks.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły okres albo numer artefaktu.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        artefakty = polecenia.pobierz_artefakty_miesiaca(
            kon.cfg, kon.conn, okres, kontekst=kon.kontekst("zamknięcie miesiąca: pobranie artefaktu")
        )
        numer = int(indeks)
        if numer >= len(artefakty) or not artefakty[numer].sciezka:
            raise HTTPException(status_code=404, detail="Nie ma takiego artefaktu.")
        return odpowiedz_plikiem(Path(artefakty[numer].sciezka), korzenie=dozwolone_korzenie(kon.cfg))
