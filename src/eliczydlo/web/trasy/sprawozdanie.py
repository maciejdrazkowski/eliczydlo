"""Sprawozdanie finansowe (księgi handlowe) — odpowiednik
`gui/screens/sprawozdanie.py`.

Odczyt: `polecenia.pobierz_sprawozdanie` (bilans i RZiS ostatniego okresu
obrotowego; kwoty jako gotowe napisy). Progi (kategoria jednostki i pozycje do
zrobienia): `polecenia.pobierz_progi`, kurs EUR z zapytania. Zatrudnienie, podpis
i badanie: POST → `polecenia.zapisz_zatrudnienie` / `zapisz_podpis`, tę samą funkcję
co CLI `ksiegi zatrudnienie` / `ksiegi podpis`. Wydruk: POST →
`polecenia.eksportuj_sprawozdanie`, który liczy sprawozdanie OD NOWA,
zapisuje plik w `20_BIEZACE/{rok}/sprawozdanie/` i wpis w dzienniku
zdarzeń; odpowiedzią jest pobranie tego pliku (token operacji: powtórka
oddaje ten sam plik, nie generuje drugiego). To NIE jest e-Sprawozdanie
w strukturze MF — takiego pliku program nie wytwarza. Tor: księgi
handlowe (KPiR: 404).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.web import operacje
from eliczydlo.web.akcje import plik_po_operacji
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.wynik_strony import widok_wyniku

router = APIRouter()
EKRAN = Ekran(klucz="sprawozdanie", sciezka="/sprawozdanie", pokrywa=("dialogi_sprawozdanie",))

#: Wybór rodzaju zarządu w formularzu podpisu: wartość i napis dla człowieka.
_ZARZADY: tuple[tuple[str, str], ...] = (
    ("", "nie wpisano"),
    ("jednoosobowy", "jednoosobowy"),
    ("wieloosobowy", "wieloosobowy (wpisz pozostałych członków)"),
)

KOLUMNY = (
    Kolumna("pozycja", "Pozycja"),
    Kolumna("tytul", "Tytuł"),
    Kolumna("kwota", "Kwota", liczba=True),
    Kolumna("kwota_poprzedni", "Rok poprzedni", liczba=True),
)


def _wiersze(zrodlo: tuple[polecenia.WierszSprawozdania, ...]) -> list[dict[str, str]]:
    return [
        {"pozycja": w.pozycja, "tytul": w.tytul, "kwota": w.kwota, "kwota_poprzedni": w.kwota_poprzedni}
        for w in zrodlo
    ]


def _strona(
    request: Request,
    kon: KontekstEkranu,
    kurs_eur: str = "",
    wynik: tuple[str, str] | None = None,
) -> Response:
    """Cała strona sprawozdania. `wynik` to (rodzaj, tekst) po zapisie formularza albo `None`."""
    try:
        dane = polecenia.pobierz_sprawozdanie(kon.cfg, kon.conn, kontekst=kon.kontekst("sprawozdanie finansowe"))
        sprawozdanie_blad = ""
    except KsiegiError as blad:
        # Brak zatrudnienia, roku poprzedniego albo załącznika ponad progami to odmowa: pokazujemy ją
        # zamiast stron błędu. Odmowa to nie brak okresu, więc pusty `okres_nazwa` tu nic nie znaczy.
        dane = polecenia.DaneSprawozdania("", "", "", "", (), (), (), "", "", "", "", True)
        sprawozdanie_blad = str(blad)
    try:
        progi = polecenia.pobierz_progi(
            kon.cfg, kon.conn, kontekst=kon.kontekst("sprawozdanie: progi"), kurs_eur=kurs_eur
        )
        progi_blad = ""
    except (NieprawidloweDaneError, KsiegiError) as blad:
        # Odmowa progów (brak zatrudnienia, zły kurs) to komunikat na stronie, nie błąd strony.
        progi = polecenia.DaneProgowSprawozdania("", "", "", "", "", ())
        progi_blad = str(blad)
    widok = {
        "okres": f"{dane.okres_nazwa} (na dzień {dane.na_dzien})" if dane.okres_nazwa else "",
        "polityka": f"Załącznik nr {dane.zalacznik}, rachunek zysków i strat: wariant {dane.wariant_rzis}",
        "aktywa": _wiersze(dane.aktywa),
        "pasywa": _wiersze(dane.pasywa),
        "rzis": _wiersze(dane.rzis),
        "wynik": f"Wynik netto: {dane.wynik_netto} (z sald kont wynikowych: {dane.wynik_z_sald})",
        "sumy": f"Suma aktywów: {dane.suma_aktywow}. Suma pasywów: {dane.suma_pasywow}.",
        "zgadza_sie": dane.zgadza_sie,
        "sprawozdanie_blad": sprawozdanie_blad,
        "brak_okresu": not dane.okres_nazwa and not sprawozdanie_blad,
        "progi": progi,
        "progi_blad": progi_blad,
        "kurs_eur": kurs_eur,
        "zarzady": _ZARZADY,
        "wynik_rodzaj": "" if wynik is None else wynik[0],
        "wynik_tekst": "" if wynik is None else wynik[1],
    }
    return strona_ekranu(
        request,
        kon,
        "sprawozdanie/sprawozdanie.html",
        {
            "kolumny": KOLUMNY,
            "token_eksportu": operacje.nowy_token(),
            "token_dokumentacji": operacje.nowy_token(),
            "token_zatrudnienia": operacje.nowy_token(),
            "token_podpisu": operacje.nowy_token(),
            "token_xml": operacje.nowy_token(),
            "token_tekstow": operacje.nowy_token(),
            **widok,
        },
    )


@router.get(EKRAN.sciezka)
def sprawozdanie(request: Request, kurs_eur: str = "") -> Response:
    with otworz(request, EKRAN) as kon:
        return _strona(request, kon, kurs_eur=kurs_eur)


def _zapis_formularza(
    request: Request,
    operacja: str,
    token: str,
    kurs_eur: str,
    wykonaj_zapis: Callable[[KontekstEkranu], None],
    tytul: str,
) -> Response:
    """Zapis przez tę samą funkcję co CLI. Błąd danych (zła data, liczba, członek) wraca na
    stronę z komunikatem; powtórka tokenu nie zapisuje drugi raz."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            try:
                wykonaj_zapis(kon)
            except (NieprawidloweDaneError, KsiegiError) as blad:
                return {"blad": str(blad)}
            return {"tekst": f"{tytul} zapisany."}

        wynik, stan = operacje.jednorazowo(kon.ust, operacja, token, wykonaj)
        opis, _kod = widok_wyniku(wynik, stan, tytul)
        return _strona(request, kon, kurs_eur=kurs_eur, wynik=(opis["rodzaj"], opis["tekst"]))


@router.post(f"{EKRAN.sciezka}/zatrudnienie")
def zatrudnienie(
    request: Request,
    token_operacji: str = Form(""),
    kurs_eur: str = Form(""),
    etaty: str = Form(""),
    oswiadczyl: str = Form(""),
    dzien: str = Form(""),
) -> Response:
    def zapis(kon: KontekstEkranu) -> None:
        polecenia.zapisz_zatrudnienie(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: zatrudnienie do sprawozdania"),
            etaty=etaty,
            oswiadczyl=oswiadczyl,
            dzien=dzien,
        )

    return _zapis_formularza(request, "sprawozdanie_zatrudnienie", token_operacji, kurs_eur, zapis, "Zatrudnienie")


@router.post(f"{EKRAN.sciezka}/podpis")
def podpis(
    request: Request,
    token_operacji: str = Form(""),
    kurs_eur: str = Form(""),
    podpisal: str = Form(""),
    dzien: str = Form(""),
    dzialalnosc_dzien: str = Form(""),
    badanie_firma: str = Form(""),
    badanie_umowa_dzien: str = Form(""),
    zarzad: str = Form(""),
    czlonkowie_tekst: str = Form(""),
) -> Response:
    def zapis(kon: KontekstEkranu) -> None:
        polecenia.zapisz_podpis(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: podpis i badanie sprawozdania"),
            podpisal=podpisal,
            dzien=dzien,
            dzialalnosc_dzien=dzialalnosc_dzien,
            badanie_firma=badanie_firma,
            badanie_umowa_dzien=badanie_umowa_dzien,
            zarzad=zarzad,
            czlonkowie_tekst=czlonkowie_tekst,
        )

    return _zapis_formularza(request, "sprawozdanie_podpis", token_operacji, kurs_eur, zapis, "Podpis sprawozdania")


@router.post(f"{EKRAN.sciezka}/teksty")
def teksty(
    request: Request,
    token_operacji: str = Form(""),
    kurs_eur: str = Form(""),
    uproszczenia: str = Form(""),
    kontynuacja: str = Form(""),
    zagrozenie: str = Form(""),
    zagrozenie_opis: str = Form(""),
    informacja_dodatkowa: str = Form(""),
) -> Response:
    def zapis(kon: KontekstEkranu) -> None:
        polecenia.zapisz_teksty_sprawozdania(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: teksty e-Sprawozdania"),
            uproszczenia=uproszczenia,
            kontynuacja=kontynuacja,
            zagrozenie=zagrozenie,
            zagrozenie_opis=zagrozenie_opis,
            informacja_dodatkowa=informacja_dodatkowa,
        )

    return _zapis_formularza(request, "sprawozdanie_teksty", token_operacji, kurs_eur, zapis, "Teksty e-Sprawozdania")


@router.post(f"{EKRAN.sciezka}/xml")
def xml(request: Request, token_operacji: str = Form(""), kurs_eur: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Path:
        wynik = polecenia.eksportuj_sprawozdanie_xml(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: e-Sprawozdanie XML"),
            kurs_eur=kurs_eur,
        )
        return wynik.sciezka

    return plik_po_operacji(
        request,
        EKRAN,
        operacja="sprawozdanie_xml",
        tytul="e-Sprawozdanie XML",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/eksport")
def eksport(request: Request, token_operacji: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Path:
        return polecenia.eksportuj_sprawozdanie(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: wydruk sprawozdania finansowego")
        )

    return plik_po_operacji(
        request,
        EKRAN,
        operacja="sprawozdanie_eksport",
        tytul="Wydruk sprawozdania",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/dokumentacja-polityki")
def dokumentacja_polityki(request: Request, token_operacji: str = Form("")) -> Response:
    """Dokumentacja polityki na dzień ostatniego okresu, ten sam dzień co okno
    (`dzien_dokumentacji_polityki`). Odmowa sprawozdania jej nie blokuje."""

    def wykonaj(kon: KontekstEkranu) -> Path:
        dzien = polecenia.dzien_dokumentacji_polityki(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: dokumentacja polityki")
        )
        if not dzien:
            raise KsiegiError(
                "Brak okresu obrotowego, więc nie ma dnia, na który opisać politykę.",
                kod="ksiegi.okres_brak",
            )
        return polecenia.wydruk_dokumentacji_polityki(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: dokumentacja polityki"),
            na_dzien=date.fromisoformat(dzien),
        )

    return plik_po_operacji(
        request,
        EKRAN,
        operacja="dokumentacja_polityki",
        tytul="Dokumentacja polityki",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )
