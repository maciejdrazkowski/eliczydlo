"""Plan kont (księgi handlowe) — odpowiednik `gui/screens/ksiegi_plan_kont.py`.

Odczyt: `polecenia.pobierz_plan_kont` — plan w całości, także konta zamknięte
(data zamknięcia w osobnej kolumnie). Cztery zapisy wołają te same adaptery co
okno i CLI `ksiegi konto …`: zasianie wzorca, dodanie konta, zamknięcie datą i
znacznik JPK_KR. Każdy zapis to operacja z jednorazowym tokenem. Ekran istnieje
wyłącznie dla podmiotu na księgach handlowych (`otworz(request, EKRAN)` daje 404
dla KPiR — rozgałęzienie robi `uslugi.nawigacja.dostepny`, reguły 6 i 13).
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="ksiegi_plan_kont", sciezka="/ksiegi/plan-kont")

KOLUMNY = (
    Kolumna("numer", "Numer"),
    Kolumna("nazwa", "Nazwa"),
    Kolumna("zespol", "Zespół"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("typ_salda", "Typ salda"),
    Kolumna("jpk_kr", "Znacznik JPK_KR"),
    Kolumna("sprawozdanie_jak", "W sprawozdaniu jak"),
    Kolumna("od", "Obowiązuje od"),
    Kolumna("do", "Obowiązuje do"),
)

#: Wybory pól formularza: te same zbiory, co walidacja usługi (`ksiegi.plan_kont`).
WYBORY = {
    "rodzaj": (("bilansowe", "bilansowe"), ("wynikowe", "wynikowe"), ("pozabilansowe", "pozabilansowe")),
    "typ_salda": (("Wn", "Wn"), ("Ma", "Ma"), ("dwustronne", "dwustronne")),
}


@router.get(EKRAN.sciezka)
def plan_kont(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        plan = polecenia.pobierz_plan_kont(kon.cfg, kon.conn, kontekst=kon.kontekst("plan kont"))
        wiersze = [
            {
                "numer": k.numer,
                "nazwa": k.nazwa,
                "zespol": k.zespol,
                "rodzaj": k.rodzaj,
                "typ_salda": k.typ_salda,
                "jpk_kr": k.znacznik_jpk_kr,
                "sprawozdanie_jak": k.sprawozdanie_jak,
                "od": k.obowiazuje_od,
                "do": k.obowiazuje_do,
            }
            for k in plan
        ]
    return strona_ekranu(
        request,
        kon,
        "ksiegi/plan_kont.html",
        {
            "kolumny": KOLUMNY,
            "wiersze": wiersze,
            "wybory": WYBORY,
            "token_zasiej": operacje.nowy_token(),
            "token_dodaj": operacje.nowy_token(),
            "token_zamknij": operacje.nowy_token(),
            "token_znacznik": operacje.nowy_token(),
            "token_sprawozdanie": operacje.nowy_token(),
        },
    )


@router.post(f"{EKRAN.sciezka}/zasiej")
def zasiej(request: Request, token_operacji: str = Form(""), obowiazuje_od_tekst: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"obowiązuje od": obowiazuje_od_tekst})
        ile = polecenia.zasiej_plan_kont(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zasianie planu kont od {obowiazuje_od_tekst.strip()}"),
            obowiazuje_od_tekst=obowiazuje_od_tekst,
        )
        return f"Zasiano {ile} kont. Znaczniki JPK_KR są puste; przypisuje się je osobno."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_plan_kont_zasiej",
        odmowa_zwalnia_token=True,
        tytul="Zasianie wzorcowego planu kont",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )


@router.post(f"{EKRAN.sciezka}/dodaj")
def dodaj(
    request: Request,
    token_operacji: str = Form(""),
    numer: str = Form(""),
    nazwa: str = Form(""),
    rodzaj: str = Form(""),
    typ_salda: str = Form(""),
    obowiazuje_od_tekst: str = Form(""),
    znacznik_jpk_kr: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "numer konta": numer,
                "nazwa konta": nazwa,
                "rodzaj": rodzaj,
                "typ salda": typ_salda,
                "obowiązuje od": obowiazuje_od_tekst,
            }
        )
        polecenia.dodaj_konto(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: dodanie konta {numer.strip()}"),
            numer=numer,
            nazwa=nazwa,
            rodzaj=rodzaj,
            typ_salda=typ_salda,
            obowiazuje_od_tekst=obowiazuje_od_tekst,
            znacznik_jpk_kr=znacznik_jpk_kr,
        )
        return f"Konto {numer.strip()} dodane do planu kont, obowiązuje od {obowiazuje_od_tekst.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_plan_kont_dodaj",
        odmowa_zwalnia_token=True,
        tytul="Dodanie konta",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )


@router.post(f"{EKRAN.sciezka}/zamknij")
def zamknij(
    request: Request, token_operacji: str = Form(""), numer: str = Form(""), obowiazuje_do_tekst: str = Form("")
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"numer konta": numer, "ostatni dzień użycia": obowiazuje_do_tekst})
        polecenia.zamknij_konto(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zamknięcie konta {numer.strip()}"),
            numer=numer,
            obowiazuje_do_tekst=obowiazuje_do_tekst,
        )
        return (
            f"Konto {numer.strip()} zamknięte z dniem {obowiazuje_do_tekst.strip()}. Zapisy sprzed tej "
            "daty zostają, konto z zapisami nie znika z planu."
        )

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_plan_kont_zamknij",
        odmowa_zwalnia_token=True,
        tytul="Zamknięcie konta",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )


@router.post(f"{EKRAN.sciezka}/znacznik")
def znacznik(
    request: Request, token_operacji: str = Form(""), numer: str = Form(""), znacznik: str = Form("")
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"numer konta": numer, "znacznik JPK_KR": znacznik})
        polecenia.ustaw_znacznik_jpk_kr(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: znacznik JPK_KR konta {numer.strip()}"),
            numer=numer,
            znacznik=znacznik,
        )
        return f"Konto {numer.strip()}: znacznik JPK_KR = {znacznik.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_plan_kont_znacznik",
        odmowa_zwalnia_token=True,
        tytul="Znacznik JPK_KR konta",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )


@router.post(f"{EKRAN.sciezka}/sprawozdanie")
def sprawozdanie(
    request: Request, token_operacji: str = Form(""), numer: str = Form(""), jak: str = Form("")
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"numer konta": numer, "konto wzorcowe": jak})
        polecenia.ustaw_konto_sprawozdania(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: konto {numer.strip()} w sprawozdaniu"),
            numer=numer,
            jak=jak,
        )
        return f"Konto {numer.strip()} idzie w sprawozdaniu tak jak konto {jak.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_plan_kont_sprawozdanie",
        odmowa_zwalnia_token=True,
        tytul="Konto w sprawozdaniu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )
