"""Ekran „Remanenty”.

Katalog remanentów roku (`polecenia.pobierz_remanenty_roku`), pozycje
wybranego spisu (`pobierz_pozycje_remanentu`), eksport CSV
(`eksportuj_remanenty`, ten sam plik co CLI `kpir eksportuj remanenty`) i
wpis remanentu początkowego/końcowego. Wpis to NIEODWRACALNA operacja w
dwóch krokach, jak w oknie (formularz, potem druga brama nazywająca
zapisywaną treść): `POST /remanenty/podglad` składa spis z formularza TĄ
SAMĄ funkcją co okno (`klienci.formularze_remanentu.zbierz_spis`) i pokazuje
pozycje oraz sumę, a `POST /remanenty/zapisz` po pisemnym potwierdzeniu i
z jednorazowym tokenem składa spis jeszcze raz z pól formularza i woła
`zapisz_remanent_poczatkowy` / `zapisz_remanent_koncowy`. Strona nie sumuje
ani nie mnoży: pozycje i sumę oddaje funkcja wspólna z oknem.

Data remanentu końcowego nie jest polem (domena przyjmuje wyłącznie 31.12
roku). Data remanentu początkowego: pole z podpowiedzią 1 stycznia, jak w
oknie.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.core.kwoty import NieprawidlowaKwotaError
from eliczydlo.klienci import polecenia
from eliczydlo.klienci.formularze_remanentu import (
    BrakPozycjiSpisuError,
    NiezgodnoscZArkuszemError,
    SpisRemanentu,
    zbierz_spis,
)
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import (
    Ekran,
    Kolumna,
    KontekstEkranu,
    otworz,
    rok_z_napisu,
    sprawdz_potwierdzenie,
    strona_ekranu,
)
from eliczydlo.web.formaty import kwota, tekst
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.web.wynik_strony import widok_wyniku

router = APIRouter()
EKRAN = Ekran(klucz="remanenty", sciezka="/remanenty")

_KOLUMNY_REMANENTOW = (
    Kolumna("data", "Data"),
    Kolumna("typ", "Typ"),
    Kolumna("pozycje", "Pozycje", liczba=True),
    Kolumna("wartosc", "Wartość", liczba=True),
)
_KOLUMNY_POZYCJI = (
    Kolumna("lp", "Lp", liczba=True),
    Kolumna("nazwa", "Towar"),
    Kolumna("ilosc", "Ilość", liczba=True),
    Kolumna("jm", "J.m."),
    Kolumna("cena", "Cena", liczba=True),
    Kolumna("wartosc", "Wartość", liczba=True),
)
_RODZAJE = {"poczatkowy": "początkowy", "koncowy": "końcowy"}
_WIERSZE_DOMYSLNIE = 10
_WIERSZE_MAKS = 50


def _puste_wiersze(ile: int) -> list[dict[str, str]]:
    return [{"nazwa": "", "ilosc": "", "jm": "", "cena": "", "arkusz": ""} for _ in range(ile)]


def _liczba_wierszy(napis: str | None) -> int:
    if napis is None or not napis.strip():
        return _WIERSZE_DOMYSLNIE
    if not napis.strip().isdigit() or not (_WIERSZE_DOMYSLNIE <= int(napis) <= _WIERSZE_MAKS):
        raise HTTPException(status_code=400, detail=f"Liczba wierszy spisu: {_WIERSZE_DOMYSLNIE}–{_WIERSZE_MAKS}.")
    return int(napis)


def _widok(
    kon: KontekstEkranu,
    rok: int,
    *,
    remanent_id: str | None = None,
    wiersze_formularza: dict[str, list[dict[str, str]]] | None = None,
    liczba_wierszy: int = _WIERSZE_DOMYSLNIE,
    wynik: dict[str, str] | None = None,
    blad_formularza: dict[str, str] | None = None,
) -> dict[str, Any]:
    kontekst = kon.kontekst("remanenty: odczyt")
    dane = polecenia.pobierz_remanenty_roku(kon.cfg, kon.conn, rok, kontekst=kontekst)
    pozycje: list[dict[str, str]] = []
    wybrany = ""
    if remanent_id is not None and remanent_id.strip():
        if not remanent_id.isdigit():
            raise HTTPException(status_code=400, detail="Zły numer remanentu.")
        wybrany = remanent_id
        pozycje = [
            {
                "lp": str(p.lp),
                "nazwa": p.nazwa,
                "ilosc": p.ilosc,
                "jm": p.jm,
                "cena": f"{p.cena_jednostkowa_tekst} zł",
                "wartosc": f"{p.wartosc_tekst} zł",
            }
            for p in polecenia.pobierz_pozycje_remanentu(kon.cfg, kon.conn, int(remanent_id), kontekst=kontekst)
        ]
    formularze = wiersze_formularza or {}
    return {
        "rok": str(rok),
        "lata": [str(r) for r in range(kon.rok_biezacy - 5, kon.rok_biezacy + 1)],
        "wynik": wynik,
        "blad_formularza": blad_formularza or {},
        "kafle": [
            ("Remanent początkowy", f"{dane.kafel_poczatkowy_tekst} zł" if dane.kafel_poczatkowy_tekst else "—"),
            ("Remanent końcowy", f"{dane.kafel_koncowy_tekst} zł" if dane.kafel_koncowy_tekst else "—"),
        ],
        "kolumny": _KOLUMNY_REMANENTOW,
        "wiersze": [
            {
                "data": w.data,
                "typ": w.typ_tekst,
                "pozycje": str(w.liczba_pozycji),
                "wartosc": f"{w.wartosc_tekst} zł",
            }
            for w in dane.wiersze
        ],
        "szczegoly": [
            {"etykieta": f"{w.typ_tekst} {w.data}", "adres": f"/remanenty?rok={rok}&remanent={w.id}"}
            for w in dane.wiersze
        ],
        "wybrany": wybrany,
        "kolumny_pozycji": _KOLUMNY_POZYCJI,
        "pozycje": pozycje,
        "brak_eksportu": dane.brak_eksportu,
        "token_eksportu": operacje.nowy_token(),
        "formularze": [
            {
                "rodzaj": rodzaj,
                "naglowek": f"Nowy remanent {opis}",
                "blokada": blokada,
                "data_spisu": f"{rok}-01-01" if rodzaj == "poczatkowy" else "",
                "wiersze": formularze.get(rodzaj) or _puste_wiersze(liczba_wierszy),
            }
            for rodzaj, opis, blokada in (
                ("poczatkowy", _RODZAJE["poczatkowy"], dane.blokada_poczatkowy or dane.brak_eksportu),
                ("koncowy", _RODZAJE["koncowy"], dane.blokada_koncowy or dane.brak_eksportu),
            )
        ],
        "liczba_wierszy": liczba_wierszy,
        "wiecej_wierszy": liczba_wierszy < _WIERSZE_MAKS,
    }


def _strona(request: Request, kon: KontekstEkranu, szablon: str, kontekst: dict[str, Any], status: int = 200) -> Response:
    return strona_ekranu(request, kon, szablon, kontekst, status=status)


@router.get(EKRAN.sciezka)
def remanenty(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(request.query_params.get("rok"), kon.rok_biezacy)
        widok = _widok(
            kon,
            rok,
            remanent_id=request.query_params.get("remanent"),
            liczba_wierszy=_liczba_wierszy(request.query_params.get("wiersze")),
        )
        return _strona(request, kon, "remanenty/strona.html", widok)


@router.post("/remanenty/eksport")
def eksportuj(request: Request, token_operacji: str = Form("")) -> Response:
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        sciezka = polecenia.eksportuj_remanenty(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: eksport remanentów (wszystkie lata)")
        )
        if sciezka is None:
            raise HTTPException(status_code=404, detail="Brak remanentów w bazie — nic do wyeksportowania.")
        return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))


# --- wpis remanentu: podgląd (bez zapisu) i zapis ------------------------------


def _rodzaj(napis: str) -> str:
    if napis not in _RODZAJE:
        raise HTTPException(status_code=400, detail="Rodzaj remanentu: początkowy albo końcowy.")
    return napis


def _data_spisu(rodzaj: str, rok: int, napis: str) -> date:
    if rodzaj == "koncowy":
        return date(rok, 12, 31)
    try:
        return date.fromisoformat(napis.strip())
    except ValueError as blad:
        raise HTTPException(status_code=400, detail=f"Zła data spisu (oczekiwano RRRR-MM-DD): {napis!r}.") from blad


def _wiersze(
    nazwa: list[str], ilosc: list[str], jm: list[str], cena: list[str], arkusz: list[str]
) -> list[dict[str, str]]:
    if not (len(nazwa) == len(ilosc) == len(jm) == len(cena) == len(arkusz)):
        raise HTTPException(status_code=400, detail="Wiersze spisu mają różną liczbę pól.")
    if len(nazwa) > _WIERSZE_MAKS:
        raise HTTPException(status_code=400, detail=f"Spis ma najwyżej {_WIERSZE_MAKS} wierszy.")
    return [
        {"nazwa": n, "ilosc": i, "jm": j, "cena": c, "arkusz": a}
        for n, i, j, c, a in zip(nazwa, ilosc, jm, cena, arkusz, strict=True)
    ]


def _spis(wiersze: list[dict[str, str]], spis_pusty: bool) -> SpisRemanentu:
    return zbierz_spis(
        [(w["nazwa"], w["ilosc"], w["jm"], w["cena"], w["arkusz"]) for w in wiersze], spis_pusty=spis_pusty
    )


def _fraza(rodzaj: str, rok: int) -> str:
    return f"ZAPISZ REMANENT {rodzaj.upper()} {rok}"


@router.post("/remanenty/podglad")
def podglad(
    request: Request,
    rodzaj: str = Form(""),
    rok: str = Form(""),
    data_spisu: str = Form(""),
    spis_pusty: str = Form(""),
    nazwa: list[str] = Form([]),
    ilosc: list[str] = Form([]),
    jm: list[str] = Form([]),
    cena: list[str] = Form([]),
    arkusz: list[str] = Form([]),
) -> Response:
    """Krok 1: składa spis i pokazuje, co zostanie zapisane. Niczego nie zapisuje."""
    rodzaj = _rodzaj(rodzaj)
    wiersze = _wiersze(nazwa, ilosc, jm, cena, arkusz)
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, kon.rok_biezacy)
        data = _data_spisu(rodzaj, rok_i, data_spisu)
        try:
            spis = _spis(wiersze, bool(spis_pusty))
        except (NieprawidlowaKwotaError, NiezgodnoscZArkuszemError, BrakPozycjiSpisuError) as blad:
            widok = _widok(
                kon,
                rok_i,
                wiersze_formularza={rodzaj: wiersze},
                liczba_wierszy=max(len(wiersze), _WIERSZE_DOMYSLNIE),
                blad_formularza={"rodzaj": rodzaj, "tekst": str(blad)},
            )
            return _strona(request, kon, "remanenty/strona.html", widok, status=400)
        pozycje = [
            {
                "lp": str(nr),
                "nazwa": p.nazwa,
                "ilosc": tekst(p.ilosc),
                "jm": p.jm,
                "cena": kwota(p.cena_jednostkowa),
                "wartosc": kwota(p.wartosc),
            }
            for nr, p in enumerate(spis.pozycje, start=1)
        ]
        kontekst: dict[str, Any] = {
            "rok": str(rok_i),
            "rodzaj": rodzaj,
            "rodzaj_opis": _RODZAJE[rodzaj],
            "data_spisu": data.isoformat(),
            "spis_pusty": bool(spis_pusty),
            "liczba": str(len(pozycje)),
            "suma": kwota(spis.wartosc),
            "kolumny_pozycji": _KOLUMNY_POZYCJI,
            "pozycje": pozycje,
            "wiersze": wiersze,
            "fraza": _fraza(rodzaj, rok_i),
            "token_zapisu": operacje.nowy_token(),
        }
        return _strona(request, kon, "remanenty/podglad.html", kontekst)


@router.post("/remanenty/zapisz")
def zapisz(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    rok: str = Form(""),
    data_spisu: str = Form(""),
    spis_pusty: str = Form(""),
    potwierdzenie: str = Form(""),
    nazwa: list[str] = Form([]),
    ilosc: list[str] = Form([]),
    jm: list[str] = Form([]),
    cena: list[str] = Form([]),
    arkusz: list[str] = Form([]),
) -> Response:
    """Krok 2: pisemne potwierdzenie, token, zapis (NIEODWRACALNY)."""
    rodzaj = _rodzaj(rodzaj)
    wiersze = _wiersze(nazwa, ilosc, jm, cena, arkusz)
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, kon.rok_biezacy)
        sprawdz_potwierdzenie(potwierdzenie, _fraza(rodzaj, rok_i))
        data = _data_spisu(rodzaj, rok_i, data_spisu)
        try:
            spis = _spis(wiersze, bool(spis_pusty))
        except (NieprawidlowaKwotaError, NiezgodnoscZArkuszemError, BrakPozycjiSpisuError) as blad:
            raise HTTPException(status_code=400, detail=str(blad)) from blad

        def wykonaj() -> dict[str, Any]:
            kontekst = kon.kontekst(f"strona: remanent {_RODZAJE[rodzaj]} roku {rok_i}")
            if rodzaj == "poczatkowy":
                zapisany = polecenia.zapisz_remanent_poczatkowy(
                    kon.cfg, kon.conn, rok_i, data, spis.wartosc, kontekst=kontekst, pozycje=spis.pozycje
                )
                eksport, ciaglosc = zapisany.eksport, zapisany.ciaglosc.stan
            else:
                zapisany_koncowy = polecenia.zapisz_remanent_koncowy(
                    kon.cfg, kon.conn, rok_i, data, spis.wartosc, kontekst=kontekst, pozycje=spis.pozycje
                )
                eksport, ciaglosc = zapisany_koncowy.eksport, zapisany_koncowy.ciaglosc.stan
            return {
                "tekst": f"Remanent {_RODZAJE[rodzaj]} {rok_i} zapisany ({len(spis.pozycje)} pozycji, "
                f"{kwota(spis.wartosc)}). Eksporty: {', '.join(p.name for p in eksport)}. "
                f"Ciągłość z remanentem końcowym roku poprzedniego: {ciaglosc}."
            }

        wynik, stan = operacje.jednorazowo(kon.ust, f"remanent_{rodzaj}", token_operacji, wykonaj)
        opis, kod = widok_wyniku(wynik, stan, f"Remanent {_RODZAJE[rodzaj]} {rok_i}")
        return _strona(request, kon, "remanenty/strona.html", _widok(kon, rok_i, wynik=opis), status=kod)
