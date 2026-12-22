"""Kontrole i postępowania podatkowe (art. 81b Ordynacji), odpowiednik `gui/screens/postepowania_podatkowe.py`.

Odczyt: `polecenia.lista_postepowan_podatkowych` (ta sama funkcja co CLI `podatki postepowanie lista`).
Każdy POST woła funkcję z `klienci/polecenia.py`, którą woła też CLI i okno. Ekran jest dla obu torów
(JDG, spółka cywilna i spółka z o.o.), bo kontrola urzędu dotyczy każdej formy.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="postepowania_podatkowe", sciezka="/postepowania-podatkowe")

KOLUMNY_POSTEPOWAN = (
    Kolumna("id", "Nr"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("podatek", "Podatek"),
    Kolumna("organ", "Organ"),
    Kolumna("okresy", "Okresy"),
    Kolumna("wszczecie", "Wszczęcie"),
    Kolumna("zakonczenie", "Zakończenie"),
    Kolumna("decyzja", "Decyzja"),
)
RODZAJE_POSTEPOWAN = (
    ("kontrola", "Kontrola podatkowa"),
    ("postepowanie", "Postępowanie podatkowe"),
    ("postepowanie_119g", "Postępowanie z art. 119g (unikanie opodatkowania)"),
)
PODATKI_POSTEPOWAN = (("VAT", "VAT"), ("PIT", "PIT"), ("CIT", "CIT"))
DECYZJE_POSTEPOWAN = (("tak", "Tak, decyzja określa zobowiązanie"), ("nie", "Nie"))


@router.get(EKRAN.sciezka)
def postepowania_podatkowe(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dzisiaj = kon.teraz.date()
        wpisy = polecenia.lista_postepowan_podatkowych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kontrole i postępowania podatkowe")
        )
        postepowania = [
            {
                "id": str(w.id),
                "rodzaj": dict(RODZAJE_POSTEPOWAN)[w.rodzaj],
                "podatek": w.podatek,
                "organ": w.organ,
                "okresy": f"{w.okres_od} do {w.okres_do}",
                "wszczecie": w.data_wszczecia.isoformat(),
                "zakonczenie": w.data_zakonczenia.isoformat() if w.data_zakonczenia else "trwa",
                "decyzja": "tak" if w.decyzja else "nie",
            }
            for w in wpisy
        ]
        opcje_postepowan = [
            (str(w.id), f"{w.id}: {dict(PODATKI_POSTEPOWAN)[w.podatek]}, {w.okres_od} do {w.okres_do}")
            for w in wpisy
            if w.data_zakonczenia is None
        ]
        opcje_zakonczonych = [
            (
                str(w.id),
                f"{w.id}: {dict(PODATKI_POSTEPOWAN)[w.podatek]}, {w.okres_od} do {w.okres_do}, "
                f"zakończenie {w.data_zakonczenia.isoformat()}",
            )
            for w in wpisy
            if w.data_zakonczenia is not None
        ]
        opcje_doreczenia = [
            (str(w.id), f"{w.id}: {dict(PODATKI_POSTEPOWAN)[w.podatek]}, {w.okres_od} do {w.okres_do}")
            for w in wpisy
            if w.rodzaj == "postepowanie_119g" and w.data_doreczenia is None
        ]
    return strona_ekranu(
        request,
        kon,
        "postepowania_podatkowe/lista.html",
        {
            "kolumny_postepowan": KOLUMNY_POSTEPOWAN,
            "postepowania": postepowania,
            "opcje_postepowan": opcje_postepowan,
            "opcje_doreczenia": opcje_doreczenia,
            "opcje_zakonczonych": opcje_zakonczonych,
            "rodzaje_postepowan": RODZAJE_POSTEPOWAN,
            "podatki_postepowan": PODATKI_POSTEPOWAN,
            "decyzje_postepowan": DECYZJE_POSTEPOWAN,
            "token_postepowanie": operacje.nowy_token(),
            "token_zakoncz_postepowanie": operacje.nowy_token(),
            "token_doreczenie_postepowania": operacje.nowy_token(),
            "token_anuluj_zakonczenie": operacje.nowy_token(),
            "korekta_119g_dni": rejestr_regul.liczba_tekst(rejestr_regul.KOREKTA_119G_TERMIN_DNI, dzisiaj),
        },
    )


@router.post(f"{EKRAN.sciezka}/dodaj")
def dodaj_postepowanie(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    organ: str = Form(""),
    podatek: str = Form(""),
    okres_od: str = Form(""),
    okres_do: str = Form(""),
    data_wszczecia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "rodzaj": rodzaj,
                "organ": organ,
                "podatek": podatek,
                "okres od": okres_od,
                "okres do": okres_do,
                "data wszczęcia": data_wszczecia,
            }
        )
        nowy_id = polecenia.zapisz_postepowanie_podatkowe(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: kontrola albo postępowanie {podatek} od {data_wszczecia.strip()}"),
            rodzaj=rodzaj,
            organ=organ,
            podatek=podatek,
            okres_od=okres_od,
            okres_do=okres_do,
            data_wszczecia=data_wszczecia,
        )
        return f"Zapisano kontrolę albo postępowanie nr {nowy_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="postepowanie_dodaj",
        tytul="Kontrola albo postępowanie podatkowe",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/zakoncz")
def zakoncz_postepowanie(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_zakonczenia: str = Form(""),
    decyzja: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"wpis": str(wpis_id), "data zakończenia": data_zakonczenia, "decyzja": decyzja})
        if decyzja not in ("tak", "nie"):
            raise ValueError(
                "Odpowiedz tak albo nie: czy postępowanie zakończyła decyzja określająca zobowiązanie."
            )
        polecenia.zakoncz_postepowanie_podatkowe(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zakończenie kontroli albo postępowania nr {wpis_id}"),
            wpis_id=wpis_id,
            data_zakonczenia=data_zakonczenia,
            decyzja=decyzja == "tak",
        )
        return f"Zakończono wpis nr {wpis_id} z dnia {data_zakonczenia.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="postepowanie_zakoncz",
        tytul="Zakończenie kontroli albo postępowania",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/anuluj-zakonczenie")
def anuluj_zakonczenie_postepowania(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    powod: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"wpis": str(wpis_id), "powód": powod})
        polecenia.anuluj_zakonczenie_postepowania(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: anulowanie zakończenia wpisu nr {wpis_id}"),
            wpis_id=wpis_id,
            powod=powod,
        )
        return f"Anulowano zakończenie wpisu nr {wpis_id}. Wpis znów trwa."

    return uruchom(
        request,
        EKRAN,
        operacja="postepowanie_anuluj_zakonczenie",
        tytul="Anulowanie zakończenia kontroli albo postępowania",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/doreczenie")
def doreczenie_postepowania(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_doreczenia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"wpis": str(wpis_id), "data doręczenia": data_doreczenia})
        polecenia.zapisz_doreczenie_postepowania(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: doręczenie zawiadomienia wpisu nr {wpis_id}"),
            wpis_id=wpis_id,
            data_doreczenia=data_doreczenia,
        )
        return f"Zapisano doręczenie zawiadomienia dla wpisu nr {wpis_id} z dnia {data_doreczenia.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="postepowanie_doreczenie",
        tytul="Doręczenie zawiadomienia z art. 200 § 3",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )
