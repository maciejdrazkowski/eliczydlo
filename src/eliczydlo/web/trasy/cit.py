"""Ekran „Podatek CIT” —
widoczny wyłącznie dla podmiotu prowadzącego księgi handlowe (tor
rozstrzyga rejestr ekranów przez `ekrany.dostepny`; dla JDG 404).

Ekran tylko do odczytu: kartoteka podatkowa i jej historia, ewidencja
różnic, zaliczka CIT narastająco do wskazanego miesiąca i zestawienie
roczne (dane do CIT-8). Wszystkie kwoty i stawki przychodzą z adaptera
jako gotowe napisy; strona niczego nie liczy. Miesiąc zaliczki i okres
zestawienia rocznego nie mają wartości domyślnej (reguła 5): bez wyboru
strona nie liczy, tylko pokazuje formularz. To NIE jest deklaracja CIT-8.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.formaty import opis_odmowy
from eliczydlo.web.okres import okres_z_napisu
from eliczydlo.web.okres_miesiaca import odpowiedz_wyniku

router = APIRouter()
EKRAN = Ekran(klucz="cit", sciezka="/cit")

_KOLUMNY_HISTORII = (
    Kolumna("od", "Obowiązuje od"),
    Kolumna("do", "Obowiązuje do"),
    Kolumna("status", "Status podatnika"),
    Kolumna("czestotliwosc", "Częstotliwość zaliczek"),
    Kolumna("podstawa", "Podstawa"),
)
_KOLUMNY_ROZNIC = (
    Kolumna("data", "Ujęto"),
    Kolumna("kwota", "Kwota", liczba=True),
    Kolumna("kierunek", "Kierunek"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("opis", "Opis"),
    Kolumna("podstawa", "Podstawa prawna"),
)
_KOLUMNY_ROCZNE = (Kolumna("pozycja", "Pozycja"), Kolumna("tytul", "Tytuł"), Kolumna("kwota", "Kwota", liczba=True))

BRAK_PROFILU = (
    "Spółka nie ma jeszcze zapisanej kartoteki podatkowej. Bez niej program nie wie, czy dochód liczyć stawką 9% "
    "czy 19% — zakłada ją polecenie `cit profil ustal`."
)
_BRAK_OKRESU_ROZNICE = (
    "Nie ma żadnego okresu obrotowego, więc nie ma ewidencji różnic do pokazania. "
    "Okres zakłada polecenie `ksiegi okres otworz`."
)
_ROZNICE_PUSTE = (
    "Ewidencja różnic tego okresu jest pusta — dochód podatkowy równa się wynikowi rachunkowemu "
    "(poza różnicą amortyzacyjną, liczoną z kartotek środków trwałych)."
)


def _widok(kon: KontekstEkranu, miesiac: str | None, okres_id: int | None) -> tuple[dict[str, Any], int]:
    kontekst = kon.kontekst("CIT: odczyt")
    profil = polecenia.pobierz_profil_cit(kon.cfg, kon.conn, kontekst=kontekst)
    historia = polecenia.pobierz_historie_cit(kon.cfg, kon.conn, kontekst=kontekst)
    roznice = polecenia.pobierz_roznice_cit(kon.cfg, kon.conn, kontekst=kontekst)
    okresy = polecenia.pobierz_okresy_obrotowe(kon.cfg, kon.conn, kontekst=kontekst)
    widok: dict[str, Any] = {
        "brak_profilu": BRAK_PROFILU,
        "profil": None
        if profil is None
        else [
            ("Obowiązuje od", profil.obowiazuje_od),
            ("Status podatnika", profil.status_podatnika),
            ("Częstotliwość zaliczek", profil.czestotliwosc_zaliczek),
            ("Podstawa", profil.podstawa),
        ],
        "kolumny_historii": _KOLUMNY_HISTORII,
        "historia": [
            {
                "od": h.obowiazuje_od,
                "do": h.obowiazuje_do,
                "status": h.status_podatnika,
                "czestotliwosc": h.czestotliwosc_zaliczek,
                "podstawa": h.podstawa,
            }
            for h in historia
        ],
        "okres_roznic": roznice.okres_nazwa,
        "brak_okresu": _BRAK_OKRESU_ROZNICE,
        "roznice_puste": _ROZNICE_PUSTE,
        "kolumny_roznic": _KOLUMNY_ROZNIC,
        "roznice": [
            {
                "data": r.data_ujecia,
                "kwota": r.kwota,
                "kierunek": r.kierunek,
                "rodzaj": r.rodzaj,
                "opis": r.opis,
                "podstawa": r.podstawa_prawna,
            }
            for r in roznice.wiersze
        ],
        "okresy": [{"id": str(o.okres_id), "etykieta": o.etykieta} for o in okresy],
        "miesiac": miesiac or "",
        "okres_id": "" if okres_id is None else str(okres_id),
        "token_nkup": operacje.nowy_token(),
        "zaliczka": None,
        "roczne": None,
        "kolumny_rocznych": _KOLUMNY_ROCZNE,
        "wiersze_roczne": [],
        "blad": "",
    }
    status = 200
    if profil is None and (miesiac or okres_id is not None):
        widok["blad"] = BRAK_PROFILU
        return widok, 409
    try:
        if miesiac:
            z = polecenia.policz_zaliczke_cit(kon.cfg, kon.conn, kontekst=kontekst, miesiac=miesiac)
            widok["zaliczka"] = [
                ("Miesiąc", z.miesiac),
                ("Status podatnika", z.status_podatnika),
                ("Stawka", z.stawka),
                ("Wynik rachunkowy", z.wynik_rachunkowy),
                ("Suma korekt", z.suma_korekt),
                ("Dochód podatkowy", z.dochod),
                ("Podstawa opodatkowania", z.podstawa),
                ("Podatek narastająco", z.podatek_narastajaco),
                ("Zaliczki zapłacone", z.zaplacono),
                ("DO ZAPŁATY", z.do_zaplaty),
                ("Wersja reguł CIT", z.wersja_regul),
            ]
        if okres_id is not None:
            e = polecenia.pobierz_ewidencje_roczna_cit(kon.cfg, kon.conn, kontekst=kontekst, okres_id=okres_id)
            widok["roczne"] = [
                ("Okres obrotowy", e.okres_nazwa),
                ("Status podatnika", e.status_podatnika),
                ("Częstotliwość zaliczek", e.czestotliwosc_zaliczek),
                ("Podstawa statusu", e.podstawa_statusu),
                ("Stawka", e.stawka),
                ("Dochód podatkowy", e.dochod),
                ("Podstawa opodatkowania", e.podstawa_opodatkowania),
                ("Podatek należny", e.podatek_nalezny),
                ("Zaliczki zapłacone", e.zaliczki_zaplacone),
                ("Dopłata", e.do_zaplaty),
                ("Nadpłata", e.nadplata),
                ("Strata podatkowa", e.strata_podatkowa),
                ("Wersja reguł CIT", e.wersja_regul),
            ]
            widok["wiersze_roczne"] = [{"pozycja": w.pozycja, "tytul": w.tytul, "kwota": w.kwota} for w in e.wiersze]
    except Exception as blad:  # noqa: BLE001 — odmowa usługi (np. miesiąc spoza okresu) to komunikat, nie awaria strony
        widok["blad"] = opis_odmowy(blad)
        status = 409
    return widok, status


@router.post("/cit/roznica/nkup")
def dodaj_nkup(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
    data_ujecia: str = Form(""),
    kwota: str = Form(""),
    opis: str = Form(""),
    podstawa_prawna: str = Form(""),
    dra: str = Form(""),
) -> Response:
    """Ręczny nkup spółki z okresem DRA. Napisy idą wprost do adaptera (ta sama funkcja, co
    CLI i okno); odmowa usługi (brak DRA, DRA bez listy, DRA z nkup) wraca komunikatem,
    a ewidencja zostaje bez wiersza."""
    if not okres_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    operacje.sprawdz_token(token_operacji)
    numer_dra = dra.strip()
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_roznicy = polecenia.dodaj_nkup_reczny(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: nkup ręczny za DRA {numer_dra or 'brak'}"),
                okres_obrotowy_id=int(okres_id),
                data_tekst=data_ujecia,
                kwota_tekst=kwota,
                opis=opis,
                podstawa_prawna=podstawa_prawna,
                dra=numer_dra or None,
                dzisiaj=date.today(),
            )
            return {"tekst": f"Ujęto nkup (różnica nr {id_roznicy}) i związano go z DRA {numer_dra}."}

        wynik, stan = operacje.jednorazowo(kon.ust, "cit_nkup_reczny", token_operacji, wykonaj)
    return odpowiedz_wyniku(request, "Ewidencja różnic", wynik, stan)


@router.get(EKRAN.sciezka)
def cit(request: Request) -> Response:
    napis_okresu = request.query_params.get("okres_id")
    if napis_okresu is not None and napis_okresu.strip() and not napis_okresu.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    miesiac_napis = request.query_params.get("miesiac")
    miesiac = okres_z_napisu(miesiac_napis) if miesiac_napis and miesiac_napis.strip() else None
    okres_id = int(napis_okresu) if napis_okresu is not None and napis_okresu.strip() else None
    with otworz(request, EKRAN) as kon:
        widok, status = _widok(kon, miesiac, okres_id)
        return strona_ekranu(request, kon, "cit/strona.html", widok, status=status)
