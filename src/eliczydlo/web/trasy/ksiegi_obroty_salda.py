"""Obroty i salda (księgi handlowe) — odpowiednik
`gui/screens/ksiegi_obroty_salda.py`.

Tylko odczyt: `polecenia.pobierz_obroty_i_salda` (kwoty przychodzą z
adaptera jako gotowe napisy, wiersz sum też; strona niczego nie sumuje).
Niezgodność zestawienia (`zgadza_sie=False`) to werdykt do pokazania, nie
wyjątek. Tor: księgi handlowe (KPiR: 404).
"""

from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, Kolumna, otworz, strona_ekranu
from eliczydlo.web.okres_miesiaca import okres_id_z_napisu, wykonaj_lub_409
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem

router = APIRouter()
EKRAN = Ekran(klucz="ksiegi_obroty_salda", sciezka="/ksiegi/obroty-salda")

KOLUMNY = (
    Kolumna("konto", "Konto"),
    Kolumna("nazwa", "Nazwa"),
    Kolumna("bo_wn", "BO Wn", liczba=True),
    Kolumna("bo_ma", "BO Ma", liczba=True),
    Kolumna("obroty_wn", "Obroty Wn", liczba=True),
    Kolumna("obroty_ma", "Obroty Ma", liczba=True),
    Kolumna("saldo_wn", "Saldo Wn", liczba=True),
    Kolumna("saldo_ma", "Saldo Ma", liczba=True),
    Kolumna("obroty_wn_okres", "Obroty mies. Wn", liczba=True),
    Kolumna("obroty_ma_okres", "Obroty mies. Ma", liczba=True),
)


def _wiersz(w: object) -> dict[str, str]:
    return {
        "konto": w.konto_numer,  # type: ignore[attr-defined]
        "nazwa": w.konto_nazwa,  # type: ignore[attr-defined]
        "bo_wn": w.bo_wn,  # type: ignore[attr-defined]
        "bo_ma": w.bo_ma,  # type: ignore[attr-defined]
        "obroty_wn": w.obroty_wn,  # type: ignore[attr-defined]
        "obroty_ma": w.obroty_ma,  # type: ignore[attr-defined]
        "saldo_wn": w.saldo_wn,  # type: ignore[attr-defined]
        "saldo_ma": w.saldo_ma,  # type: ignore[attr-defined]
        "obroty_wn_okres": w.obroty_wn_okres,  # type: ignore[attr-defined]
        "obroty_ma_okres": w.obroty_ma_okres,  # type: ignore[attr-defined]
    }


@router.get(EKRAN.sciezka)
def obroty_salda(request: Request, okres_id: str = "") -> Response:
    with otworz(request, EKRAN) as kon:
        dane = polecenia.pobierz_obroty_i_salda(
            kon.cfg, kon.conn, kontekst=kon.kontekst("obroty i salda"), okres_id=okres_id_z_napisu(okres_id)
        )
        okresy = polecenia.pobierz_okresy_obrotowe(kon.cfg, kon.conn, kontekst=kon.kontekst("obroty: lista okresów"))
        wiersze = [_wiersz(w) for w in dane.wiersze]
        if dane.sumy is not None:
            wiersze.append(_wiersz(dane.sumy))
        okres = f"{dane.okres_nazwa} (na dzień {dane.na_dzien})" if dane.okres_nazwa else ""
        liczba_kont = len(dane.wiersze)
        zgadza_sie = dane.zgadza_sie
        ostrzezenie = dane.ostrzezenie
    return strona_ekranu(
        request,
        kon,
        "ksiegi/obroty_salda.html",
        {
            "kolumny": KOLUMNY,
            "wiersze": wiersze,
            "okres": okres,
            "liczba_kont": liczba_kont,
            "zgadza_sie": zgadza_sie,
            "ostrzezenie": ostrzezenie,
            "okresy": [{"id": str(o.okres_id), "etykieta": o.etykieta} for o in okresy],
            "okres_wybrany": "" if dane.okres_id is None else str(dane.okres_id),
            "tokeny_wydrukow": {"csv": operacje.nowy_token(), "ksiega": operacje.nowy_token()},
        },
    )


@router.post("/ksiegi/obroty-salda/csv")
def zestawienie_csv(request: Request, token_operacji: str = Form(""), okres_id: str = Form("")) -> Response:
    """Zestawienie obrotów i sald wybranego okresu do pobrania (CSV). Ta sama funkcja co CLI `ksiegi obroty --csv`."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        sciezka = wykonaj_lub_409(
            lambda: polecenia.zapisz_zestawienie_obrotow_csv(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: zestawienie obrotów i sald CSV"),
                okres_id=okres_id_z_napisu(okres_id),
            )
        )
        return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/ksiegi/obroty-salda/ksiega-csv")
def ksiega_konta_csv(
    request: Request,
    konto: str = Form(""),
    z_analityka: bool = Form(False),
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
) -> Response:
    """Księga główna jednego konta wybranego okresu do pobrania (CSV). Ta sama funkcja co CLI `ksiegi ksiega --csv`,
    z `--z-analityka` gdy pole zaznaczone."""
    numer = konto.strip()
    if not numer:
        raise HTTPException(status_code=400, detail="Brak numeru konta.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        sciezka = wykonaj_lub_409(
            lambda: polecenia.zapisz_ksiege_glowna_csv(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: księga konta {numer} CSV"),
                konto_numer=numer,
                okres_id=okres_id_z_napisu(okres_id),
                z_analityka=z_analityka,
            )
        )
        return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))
