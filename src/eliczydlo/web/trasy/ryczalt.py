"""Ekran „Ryczałt" na stronie: ewidencja przychodów ryczałtowca (art. 12 ust. 1
ustawy o zryczałtowanym podatku dochodowym), dopisanie przychodu, korekta wpisu
i JPK_EWP(4) za okres.

Ta sama droga usługowa (`uslugi.ryczalt`) co CLI `ryczalt` i okno. Wszystkie POST-y
idą przez `operacje.jednorazowo` (token operacji), więc powtórne wysłanie tego
samego formularza nie dopisuje drugi raz ani nie zapisuje drugiego pliku.
Odmowa programu (punkt poza wersją, brak wpisów w okresie, korekta ponad wpis)
wraca jako treść strony, nie jako 500.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Form, Request, Response

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.web import ekrany, formaty, operacje
from eliczydlo.web.ekrany import otworz

router = APIRouter()
EKRAN = ekrany.Ekran(klucz="ryczalt", sciezka="/ryczalt")

_KOLUMNY = [
    ekrany.Kolumna("nr", "Nr"),
    ekrany.Kolumna("data", "Data uzyskania"),
    ekrany.Kolumna("wpis", "Wpisano"),
    ekrany.Kolumna("punkt", "Punkt"),
    ekrany.Kolumna("stawka", "Stawka"),
    ekrany.Kolumna("kwota", "Kwota", liczba=True),
    ekrany.Kolumna("dowod", "Numer dowodu"),
    ekrany.Kolumna("korekta", "Korekta wpisu"),
]


def _wiersz(w: Any) -> dict[str, str]:
    return {
        "nr": str(w.id),
        "data": w.data_uzyskania.isoformat(),
        "wpis": w.data_wpisu.isoformat(),
        "punkt": w.punkt,
        "stawka": f"{w.stawka_procent} %",
        "kwota": formaty.kwota(w.kwota),
        "dowod": w.numer_dowodu,
        "korekta": "" if w.korygowany_id is None else f"nr {w.korygowany_id}",
    }


def _data(tekst: str) -> date:
    try:
        return date.fromisoformat(tekst)
    except ValueError:
        raise NieprawidloweDaneError(
            "Data musi mieć postać RRRR-MM-DD.", kod="ryczalt.data_niepoprawna"
        ) from None


def _data_opcjonalna(tekst: str) -> date | None:
    """Pusta data wpisu znaczy „dziś” (adapter to ustala); zła data jest odmową."""
    return None if not tekst.strip() else _data(tekst.strip())


def _nr_wpisu(tekst: str) -> int:
    try:
        return int(tekst.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            "Nr wpisu musi być liczbą całkowitą z kolumny „Nr” w ewidencji.",
            kod="ryczalt.nr_wpisu_niepoprawny",
        ) from None


def _widok_wyniku(wynik: dict[str, Any], stan: str) -> dict[str, Any]:
    return {
        "tekst": str(wynik.get("tekst", wynik.get("blad", ""))),
        "blad": "blad" in wynik,
        "powtorka": stan == "powtorka",
    }


def _strona(
    request: Request,
    kon: Any,
    *,
    wynik_przychodu: dict[str, Any] | None = None,
    wynik_korekty: dict[str, Any] | None = None,
    wynik_jpk: dict[str, Any] | None = None,
    status: int = 200,
) -> Response:
    # Bez `?rok=` strona pokazuje bieżący rok podatkowy; `?rok=RRRR` wybiera inny.
    surowy_rok = (request.query_params.get("rok") or "").strip()
    rok = ekrany.rok_z_napisu(surowy_rok, kon.rok_biezacy) if surowy_rok else kon.rok_biezacy
    ewidencja = polecenia.pobierz_ewidencje_ryczalt(
        kon.cfg, kon.conn, rok, kontekst=kon.kontekst("strona: ewidencja ryczałtu")
    )
    lata = sorted({int(r) for r in ekrany.lata_do_wyboru(kon.rok_biezacy, rok)}, reverse=True)
    kontekst: dict[str, Any] = {
        "rok_napis": str(rok),
        "zakladki_lat": [
            {"etykieta": str(r), "adres": f"{EKRAN.sciezka}?rok={r}", "aktywna": r == rok} for r in lata
        ],
        "kolumny": _KOLUMNY,
        "wiersze": [_wiersz(w) for w in ewidencja.wiersze],
        "liczba": str(len(ewidencja.wiersze)),
        "suma": formaty.kwota(ewidencja.suma),
        "punkty": [{"wartosc": p, "etykieta": e} for p, e in uslugi_ryczalt.punkty_do_wyboru()],
        "token_przychod": operacje.nowy_token(),
        "token_korekta": operacje.nowy_token(),
        "token_jpk": operacje.nowy_token(),
    }
    if wynik_przychodu is not None:
        kontekst["wynik_przychodu"] = wynik_przychodu
    if wynik_korekty is not None:
        kontekst["wynik_korekty"] = wynik_korekty
    if wynik_jpk is not None:
        kontekst["wynik_jpk"] = wynik_jpk
    return ekrany.strona_ekranu(request, kon, "ryczalt/ryczalt.html", kontekst, status=status)


@router.get(EKRAN.sciezka)
def ryczalt(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        return _strona(request, kon)


@router.post("/ryczalt/przychod")
def post_przychod(
    request: Request,
    data: str = Form(""),
    kwota: str = Form(""),
    punkt: str = Form(""),
    dowod: str = Form(""),
    data_wpisu: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Dopisanie przychodu do ewidencji (ta sama usługa co CLI `ryczalt przychod dodaj`)."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wpis = polecenia.dodaj_przychod_ryczalt(
                kon.cfg,
                kon.conn,
                data_uzyskania=_data(data),
                kwota=kwota,
                punkt=punkt,
                numer_dowodu=dowod,
                data_wpisu=_data_opcjonalna(data_wpisu),
                kontekst=kon.kontekst("strona: przychód ryczałtu"),
            )
            return {
                "tekst": f"Zapisano przychód {formaty.kwota(wpis.kwota)} "
                f"(pkt {wpis.punkt}, stawka {wpis.stawka_procent} %)."
            }

        wynik, stan = operacje.jednorazowo(kon.ust, "ryczalt_przychod", token_operacji, wykonaj)
        return _strona(
            request,
            kon,
            wynik_przychodu=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/korekta")
def post_korekta(
    request: Request,
    nr: str = Form(""),
    data: str = Form(""),
    kwota: str = Form(""),
    dowod: str = Form(""),
    data_wpisu: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Korekta wpisu: osobny wiersz z kwotą ujemną (ta sama usługa co CLI `ryczalt przychod skoryguj`)."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            korekta = polecenia.skoryguj_przychod_ryczalt(
                kon.cfg,
                kon.conn,
                id_wpisu=_nr_wpisu(nr),
                kwota=kwota,
                numer_dowodu=dowod,
                data_uzyskania=_data(data),
                data_wpisu=_data_opcjonalna(data_wpisu),
                kontekst=kon.kontekst("strona: korekta wpisu ryczałtu"),
            )
            return {
                "tekst": f"Zapisano korektę nr {korekta.id} wpisu nr {korekta.korygowany_id} "
                f"na kwotę {formaty.kwota(-korekta.kwota)}."
            }

        wynik, stan = operacje.jednorazowo(kon.ust, "ryczalt_korekta", token_operacji, wykonaj)
        return _strona(
            request,
            kon,
            wynik_korekty=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/jpk-ewp")
def post_jpk_ewp(
    request: Request,
    od: str = Form(""),
    do: str = Form(""),
    pierwsze_zlozenie: str = Form(""),
    korekta: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """JPK_EWP(4) za okres: generowanie, walidacja wobec schematu MF i zapis pliku."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.zapisz_jpk_ewp(
                kon.cfg,
                kon.conn,
                od=_data(od),
                do=_data(do),
                pierwsze_zlozenie=pierwsze_zlozenie == "on",
                korekta=korekta == "on",
                kontekst=kon.kontekst("strona: JPK_EWP(4)"),
            )
            return {
                "tekst": f"JPK_EWP(4) zapisany jako {wynik.sciezka.name}: "
                f"wierszy {wynik.liczba_wierszy}, suma przychodów {formaty.kwota(wynik.suma)}, "
                f"CelZlozenia {wynik.cel_zlozenia}."
            }

        wynik, stan = operacje.jednorazowo(kon.ust, "ryczalt_jpk_ewp", token_operacji, wykonaj)
        return _strona(
            request,
            kon,
            wynik_jpk=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )
