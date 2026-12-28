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
plik ląduje i czy zawartość zgadza się z rozszerzeniem. Formularz pyta o datę
dokumentu (RRRR-MM-DD, w roku panelu): lista roku przypisuje dokumenty po tej dacie,
więc bez niej załącznik nie wracałby na listę.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import rok_domyslny_ekranu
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
from eliczydlo.web.wynik_operacji import data_iso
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


def _widok_strat(kon: KontekstEkranu, rok: int) -> dict[str, Any]:
    """Ewidencja strat dla ekranu. Każdy formularz ma swój token: jednorazowy zapis."""
    wiersze = polecenia.pobierz_straty_na_rok(
        kon.cfg, kon.conn, rok=rok, kontekst=kon.kontekst("rozliczenie roczne: straty, odczyt")
    )
    return {
        "wskazowka": polecenia.wskazowka_strat(rok),
        "wiersze": [
            {
                "id": str(w.id),
                "rok": str(w.rok_powstania),
                "kwota": w.kwota,
                "skad": w.skad,
                "przed": w.odliczono_przed,
                "pozostalo": w.pozostalo,
                "maks_udzial": w.maks_udzial,
                "maks_jednorazowo": w.maks_jednorazowo,
                "token_usun": operacje.nowy_token(),
                "odliczenia": [
                    {"id": str(o.id), "tekst": o.tekst, "token": operacje.nowy_token()} for o in w.odliczenia
                ],
            }
            for w in wiersze
        ],
        "token_dodaj": operacje.nowy_token(),
        "token_z_ksiag": operacje.nowy_token(),
        "token_odlicz": operacje.nowy_token(),
    }


def _numer(tekst: str, nazwa: str) -> int:
    try:
        return int(tekst.strip())
    except ValueError as blad:
        raise ValueError(f"{nazwa} musi być liczbą, a jest „{tekst}”.") from blad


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
        "straty": _widok_strat(kon, rok),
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
        return _strona(request, kon, rok_z_napisu(request.query_params.get("rok"), rok_domyslny_ekranu(request, kon)))


@router.post("/rozliczenie-roczne/zamknij")
def przygotuj_rozliczenie(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))
        sprawdz_potwierdzenie(potwierdzenie, f"ZAMKNIJ ROK {rok_i}")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zamknij_rok(
                kon.cfg, kon.conn, rok_i, kontekst=kon.kontekst(f"strona: rozliczenie roczne, zamknięcie roku {rok_i}")
            )
            return {
                "tekst": f"Rok {wynik.rok} zamknięty, suma kontrolna {wynik.suma_kontrolna}. "
                f"Eksporty: {', '.join(p.name for p in wynik.eksport)}."
            }

        # Odmowa zwalnia token: bramki gotowości i zamknięcie są w jednej transakcji, a błąd eksportu po niej to
        # `BazaError`, który tokenu nie zwalnia. Zamkniętego roku usługa drugi raz nie zamyka.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "rozliczenie_zamknij_rok",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Rozliczenie roczne {rok_i}")
        return _strona(request, kon, rok_i, wynik=opis, status=kod)


@router.post("/rozliczenie-roczne/zalacznik")
async def dodaj_zalacznik(
    request: Request,
    plik: UploadFile = File(...),
    token_operacji: str = Form(""),
    rok: str = Form(""),
    data_dokumentu: str = Form(""),
) -> Response:
    data = data_iso(data_dokumentu, "data dokumentu")
    nazwa, bajty = await wczytaj_plik(
        plik, limit=LIMIT_ZALACZNIK_ROCZNY, rozszerzenia=set(polecenia.ROZSZERZENIA_ZALACZNIKOW_ROCZNYCH)
    )

    def rejestruj() -> Response:
        with otworz(request, EKRAN) as kon:
            rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))

            def wykonaj() -> dict[str, Any]:
                # Duplikat (DuplikatDokumentuError) jest odmową domeny: `operacje.jednorazowo`
                # pokaże go jako blad, nie jako sukces.
                polecenia.zarejestruj_zalacznik_roczny_z_bajtow(
                    kon.cfg,
                    kon.conn,
                    rok_i,
                    nazwa,
                    bajty,
                    data,
                    kontekst=kon.kontekst(f"strona: załącznik roczny {rok_i}: {nazwa}"),
                )
                return {
                    "tekst": f"Plik „{nazwa}” wszedł do rejestru dokumentów z datą {data}. "
                    f"Pojawi się na liście „Załączniki roczne” roku {rok_i}."
                }

            # Odmowa zwalnia token: adapter sprawdza rozszerzenie, pusty plik i sygnaturę, zanim zapisze bajty,
            # a plik, który sam utworzył, usuwa przy każdym wyjątku. Po odmowie nic nie zostaje, więc poprawione
            # wysłanie tym tokenem ma się wykonać, a nie oddać zapamiętaną odmowę.
            wynik, stan = operacje.jednorazowo(
                kon.ust,
                "zalacznik_roczny",
                token_operacji,
                wykonaj,
                skrot_danych=request.state.skrot_danych,
                odmowa_zwalnia_token=True,
            )
            opis, kod = widok_wyniku(wynik, stan, f"Załącznik roczny {rok_i}")
            return _strona(request, kon, rok_i, wynik=opis, status=kod)

    return await run_in_threadpool(rejestruj)


@router.post("/rozliczenie-roczne/straty/dodaj")
def dodaj_strate(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    rok_powstania: str = Form(""),
    kwota: str = Form(""),
    odliczono_przed: str = Form(""),
    jednorazowe_przed_programem: str = Form(""),
    uwagi: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))

        def wykonaj() -> dict[str, Any]:
            id_nowy = polecenia.dodaj_strate(
                kon.cfg,
                kon.conn,
                rok_powstania=_numer(rok_powstania, "Rok powstania"),
                kwota=kwota,
                odliczono_przed=odliczono_przed,
                jednorazowe_przed_programem=jednorazowe_przed_programem,
                uwagi=uwagi,
                kontekst=kon.kontekst(f"strona: strata z {rok_powstania}, dodanie"),
            )
            return {"tekst": f"Zapisano stratę nr {id_nowy} z roku {rok_powstania}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "straty_dodaj",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Straty {rok_i}")
        return _strona(request, kon, rok_i, wynik=opis, status=kod)


@router.post("/rozliczenie-roczne/straty/z-ksiag")
def wylicz_strate(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    rok_powstania: str = Form(""),
    odliczono_przed: str = Form(""),
    jednorazowe_przed_programem: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))

        def wykonaj() -> dict[str, Any]:
            id_nowy = polecenia.wylicz_strate_z_ksiag(
                kon.cfg,
                kon.conn,
                rok_powstania=_numer(rok_powstania, "Rok powstania"),
                odliczono_przed=odliczono_przed,
                jednorazowe_przed_programem=jednorazowe_przed_programem,
                kontekst=kon.kontekst(f"strona: strata z ksiąg {rok_powstania}"),
            )
            return {"tekst": f"Zapisano stratę nr {id_nowy} wyliczoną z ksiąg roku {rok_powstania}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "straty_z_ksiag",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Straty {rok_i}")
        return _strona(request, kon, rok_i, wynik=opis, status=kod)


@router.post("/rozliczenie-roczne/straty/odlicz")
def odlicz_strate(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    strata: str = Form(""),
    kwota: str = Form(""),
    jednorazowe: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))

        def wykonaj() -> dict[str, Any]:
            id_nowy = polecenia.odlicz_strate(
                kon.cfg,
                kon.conn,
                strata_id=_numer(strata, "Numer straty"),
                rok=rok_i,
                kwota=kwota,
                jednorazowe=jednorazowe == "1",
                kontekst=kon.kontekst(f"strona: odliczenie straty za {rok_i}"),
            )
            return {"tekst": f"Zapisano odliczenie nr {id_nowy} za {rok_i} rok."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "straty_odlicz",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Straty {rok_i}")
        return _strona(request, kon, rok_i, wynik=opis, status=kod)


@router.post("/rozliczenie-roczne/straty/odliczenie-usun")
def usun_odliczenie_straty(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    odliczenie_id: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))
        sprawdz_potwierdzenie(potwierdzenie, f"USUŃ ODLICZENIE {odliczenie_id.strip()}")

        def wykonaj() -> dict[str, Any]:
            polecenia.usun_odliczenie_straty(
                kon.cfg,
                kon.conn,
                odliczenie_id=_numer(odliczenie_id, "Numer odliczenia"),
                kontekst=kon.kontekst("strona: odliczenie straty, usunięcie"),
            )
            return {"tekst": f"Usunięto odliczenie nr {odliczenie_id}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "straty_odliczenie_usun",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Straty {rok_i}")
        return _strona(request, kon, rok_i, wynik=opis, status=kod)


@router.post("/rozliczenie-roczne/straty/usun")
def usun_strate(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    strata_id: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))
        sprawdz_potwierdzenie(potwierdzenie, f"USUŃ STRATĘ {strata_id.strip()}")

        def wykonaj() -> dict[str, Any]:
            polecenia.usun_strate(
                kon.cfg,
                kon.conn,
                strata_id=_numer(strata_id, "Numer straty"),
                kontekst=kon.kontekst("strona: strata, usunięcie"),
            )
            return {"tekst": f"Usunięto stratę nr {strata_id}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "straty_usun",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Straty {rok_i}")
        return _strona(request, kon, rok_i, wynik=opis, status=kod)
