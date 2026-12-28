"""Ekran „PIT-11 i danina” (odpowiednik `gui/screens/pit11_danina.py`).

Odczyt: `polecenia.pobierz_informacje_pit11` (lista za rok) i
`polecenia.pobierz_dane_danina_solidarnosciowa` (wynik daniny albo odmowa
usługi, którą strona pokazuje pod wynikiem). Zapis: dodanie informacji
(`zapisz_informacje_pit11`), usunięcie (`usun_informacje_pit11`) i wydruk
daniny (`zapisz_wydruk_danina_solidarnosciowa`), każdy przez `uruchom`
z jednorazowym tokenem. Strona niczego nie liczy: kwoty w tabeli są
napisami z `web.formaty.kwota`, a odmowy idą z usługi bez zmiany treści.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom, uzupelnij, wybor_z
from eliczydlo.web.ekrany import (
    Ekran,
    Kolumna,
    KontekstEkranu,
    lata_do_wyboru,
    otworz,
    rok_z_napisu,
    strona_ekranu,
)
from eliczydlo.web.formaty import kwota

if TYPE_CHECKING:
    from eliczydlo.podatki.danina_solidarnosciowa import DaninaSolidarnosciowa

router = APIRouter()
EKRAN = Ekran(klucz="pit11_danina", sciezka="/pit11-danina")

KOLUMNY = (
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("platnik", "Płatnik"),
    Kolumna("nip", "NIP"),
    Kolumna("zrodlo", "Źródło"),
    Kolumna("przychod", "Przychód", liczba=True),
    Kolumna("koszty", "Koszty", liczba=True),
    Kolumna("dochod", "Dochód", liczba=True),
    Kolumna("zaliczka", "Zaliczka", liczba=True),
    Kolumna("skladki", "Składki społeczne", liczba=True),
)


def _widok(kon: KontekstEkranu, rok: int) -> dict[str, object]:
    try:
        informacje = polecenia.pobierz_informacje_pit11(
            kon.cfg, kon.conn, rok, kontekst=kon.kontekst(f"pit-11 i danina: odczyt informacji {rok}")
        )
    except polecenia.KLASY_ODMOWY_DANINY as blad:
        # Rok poza zakresem programu (przyszły odmawia w `pit37.sprawdz_rok`) to
        # odmowa odczytu listy, nie błąd strony: komunikat idzie pod listę, tak
        # jak odmowa daniny niżej.
        informacje = ()
        werdykt = f"Informacje od płatnika nie zostały wczytane. {blad}"
    else:
        werdykt = "" if informacje else polecenia.KOMUNIKAT_BRAK_PIT11.format(rok=rok)
    wiersze = [
        {
            "rodzaj": i.rodzaj_informacji,
            "platnik": i.platnik_nazwa,
            "nip": i.platnik_nip,
            "zrodlo": i.zrodlo_nazwa,
            "przychod": kwota(i.przychod),
            "koszty": kwota(i.koszty_uzyskania),
            "dochod": kwota(i.dochod),
            "zaliczka": kwota(i.zaliczka),
            "skladki": kwota(i.skladki_spoleczne),
        }
        for i in informacje
    ]
    pary: list[tuple[str, str]] = []
    rozstrzygniecie = ""
    zastrzezenia: tuple[str, ...] = ()
    odmowa_daniny = ""
    try:
        dane = polecenia.pobierz_dane_danina_solidarnosciowa(
            kon.cfg, kon.conn, rok, kontekst=kon.kontekst(f"pit-11 i danina: odczyt daniny {rok}")
        )
        opis = polecenia.opisz_danine(dane)
        pary = list(opis.pary)
        rozstrzygniecie = opis.rozstrzygniecie
        zastrzezenia = opis.zastrzezenia
    except polecenia.KLASY_ODMOWY_DANINY as blad:
        # Odmowa usługi to stan roku, nie błąd strony: pokazujemy jej treść pod wynikiem.
        odmowa_daniny = f"Danina nie została policzona. {blad}"
    return {
        "rok": str(rok),
        "lata": lata_do_wyboru(kon.rok_biezacy, rok),
        "kolumny": KOLUMNY,
        "wiersze": wiersze,
        "werdykt": werdykt,
        "opcje_usun": [
            (str(i.id), f"nr {i.id}: {i.platnik_nazwa} ({i.rodzaj_informacji})") for i in informacje
        ],
        "rodzaje": [(r, r) for r in polecenia.RODZAJE_INFORMACJI_PIT11],
        "zrodla": [(z, polecenia.NAZWY_ZRODEL_PIT11[z]) for z in polecenia.ZRODLA_PIT11],
        "pary": pary,
        "rozstrzygniecie": rozstrzygniecie,
        "zastrzezenia": zastrzezenia,
        "odmowa_daniny": odmowa_daniny,
        "token_dodaj": operacje.nowy_token(),
        "token_usun": operacje.nowy_token(),
        "token_wydruk": operacje.nowy_token(),
    }


@router.get(EKRAN.sciezka)
def pit11_danina(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        # Informacja od płatnika dotyczy roku minionego, więc domyślnie rok poprzedni.
        rok = rok_z_napisu(request.query_params.get("rok"), kon.rok_biezacy - 1)
        return strona_ekranu(request, kon, "pit11_danina/strona.html", _widok(kon, rok))


@router.post(f"{EKRAN.sciezka}/dodaj")
def dodaj(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    rodzaj_informacji: str = Form(""),
    platnik_nazwa: str = Form(""),
    platnik_nip: str = Form(""),
    zrodlo: str = Form(""),
    przychod: str = Form(""),
    koszty: str = Form(""),
    dochod: str = Form(""),
    zaliczka: str = Form(""),
    skladki: str = Form(""),
    uwagi: str = Form(""),
    osobna_za_inny_okres: str = Form(""),
) -> Response:
    rok_i = rok_z_napisu(rok, date.today().year)

    def wykonaj(kon: KontekstEkranu) -> str:
        wybor_z(rodzaj_informacji, polecenia.RODZAJE_INFORMACJI_PIT11, "Rodzaj informacji")
        wybor_z(zrodlo, polecenia.ZRODLA_PIT11, "Źródło przychodu")
        uzupelnij(
            {
                "płatnik": platnik_nazwa,
                "NIP płatnika": platnik_nip,
                "przychód": przychod,
                "koszty uzyskania": koszty,
                "dochód": dochod,
                "zaliczka": zaliczka,
                "składki społeczne": skladki,
            }
        )
        id_nowy = polecenia.zapisz_informacje_pit11(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: informacja od płatnika za {rok_i}"),
            rok=rok_i,
            rodzaj_informacji=rodzaj_informacji,
            platnik_nazwa=platnik_nazwa.strip(),
            platnik_nip=platnik_nip.strip(),
            zrodlo=zrodlo,
            przychod_tekst=przychod.strip(),
            koszty_tekst=koszty.strip(),
            dochod_tekst=dochod.strip(),
            zaliczka_tekst=zaliczka.strip(),
            skladki_tekst=skladki.strip(),
            uwagi=uwagi.strip() or None,
            osobna_za_inny_okres=bool(osobna_za_inny_okres),
        )
        return f"Zapisano informację od płatnika nr {id_nowy} za {rok_i}."

    return uruchom(
        request,
        EKRAN,
        operacja="pit11_informacja_dodaj",
        tytul="Informacja od płatnika",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=f"{EKRAN.sciezka}?rok={rok_i}",
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/usun")
def usun(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    id_informacji: int = Form(...),
) -> Response:
    rok_i = rok_z_napisu(rok, date.today().year)

    def wykonaj(kon: KontekstEkranu) -> str:
        polecenia.usun_informacje_pit11(
            kon.cfg,
            kon.conn,
            id_informacji,
            kontekst=kon.kontekst(f"strona: usunięcie informacji od płatnika nr {id_informacji}"),
        )
        return f"Informacja nr {id_informacji} usunięta. Jej treść została w dzienniku zdarzeń."

    return uruchom(
        request,
        EKRAN,
        operacja="pit11_informacja_usun",
        tytul="Usunięcie informacji od płatnika",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=f"{EKRAN.sciezka}?rok={rok_i}",
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/wydruk")
def wydruk(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    rok_i = rok_z_napisu(rok, date.today().year)

    def wykonaj(kon: KontekstEkranu) -> str:
        sciezka = polecenia.zapisz_wydruk_danina_solidarnosciowa(
            kon.cfg, kon.conn, rok_i, kontekst=kon.kontekst(f"strona: wydruk daniny za {rok_i}")
        )
        return f"Wydruk daniny za {rok_i} zapisany w katalogu deklaracji roku: {sciezka.name}."

    return uruchom(
        request,
        EKRAN,
        operacja="pit11_danina_wydruk",
        tytul="Wydruk daniny solidarnościowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odmowa_zwalnia_token=True,
    )
