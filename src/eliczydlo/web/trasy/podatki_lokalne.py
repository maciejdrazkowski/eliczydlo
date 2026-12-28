"""Ekran „Podatki lokalne” na stronie: decyzje i deklaracje podatku od nieruchomości
i od środków transportowych (JDG i spółki cywilnej) z ratami. Odpowiednik `gui/screens/podatki_lokalne.py`.

Program nie liczy stawek i nie sprawdza górnych granic. Kwoty i terminy rat wpisuje człowiek
z decyzji gminy albo deklaracji. Odmowę (brak kwoty, termin w innym roku, podatek spoza listy)
wydaje usługa `uslugi.podatki_lokalne`, ta sama co okno i CLI.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import koniec_lokalnych
from eliczydlo.uslugi import podatki_lokalne as uslugi_podatki_lokalne
from eliczydlo.web import formaty, operacje
from eliczydlo.web.akcje import Wynik, uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="podatki_lokalne", sciezka="/podatki-lokalne")


def _rok(napis: str) -> int:
    czysty = napis.strip()
    if not czysty.isdigit():
        raise ValueError("Rok podatkowy podaj liczbą, np. 2027.")
    return int(czysty)


@router.get(EKRAN.sciezka)
def podatki_lokalne(request: Request, rok: str = "") -> Response:
    with otworz(request, EKRAN) as kon:
        rok_wybrany = int(rok) if rok.strip().isdigit() else kon.teraz.year
        decyzje = polecenia.stan_podatkow_lokalnych(
            kon.cfg, kon.conn, rok_wybrany, kontekst=kon.kontekst("strona: podatki lokalne")
        )
        konce = polecenia.konce_podatkow_lokalnych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: zapisane ustania podatków lokalnych")
        )
        widok = {
            "rok": rok_wybrany,
            "rok_koniec": rok_wybrany + 1,
            "wskazowka": koniec_lokalnych.wskazowka_konca(rok_wybrany),
            "konce": [
                f"{uslugi_podatki_lokalne.PODATKI[koniec.podatek]}: obowiązek ustał od {koniec.od_roku} r."
                for koniec in konce
            ],
            "podatki": list(uslugi_podatki_lokalne.PODATKI.items()),
            "dokumenty": list(uslugi_podatki_lokalne.DOKUMENTY.items()),
            "decyzje": [
                {
                    "podatek": uslugi_podatki_lokalne.PODATKI[decyzja.podatek],
                    "dokument": uslugi_podatki_lokalne.DOKUMENTY[decyzja.dokument],
                    "raty": [(f"{rata.termin:%d.%m.%Y}", formaty.kwota(rata.kwota)) for rata in decyzja.raty],
                }
                for decyzja in decyzje
            ],
            "token_zapisu": operacje.nowy_token(),
            "token_koniec": operacje.nowy_token(),
            "token_cofnij": operacje.nowy_token(),
        }
    return strona_ekranu(request, kon, "podatki_lokalne/strona.html", widok)


@router.post("/podatki-lokalne/koniec")
def zapisz_koniec(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    podatek: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        rok_liczba = _rok(rok)
        koniec = polecenia.zapisz_koniec_podatku_lokalnego(
            kon.cfg,
            kon.conn,
            podatek.strip(),
            rok_liczba,
            kontekst=kon.kontekst(f"strona: koniec obowiązku {podatek.strip()} od {rok_liczba}"),
        )
        return Wynik(
            (
                f"Zapisano: {uslugi_podatki_lokalne.PODATKI[koniec.podatek]} bez obowiązku od {koniec.od_roku} r.",
            )
        )

    return uruchom(
        request,
        EKRAN,
        operacja="podatek_lokalny_koniec",
        tytul="Podatki lokalne",
        odmowa_zwalnia_token=True,
        skrot_danych=True,
        ustawia_stan=True,
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post("/podatki-lokalne/cofnij-koniec")
def cofnij_koniec(
    request: Request,
    token_operacji: str = Form(""),
    podatek: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        przed = polecenia.cofnij_koniec_podatku_lokalnego(
            kon.cfg,
            kon.conn,
            podatek.strip(),
            kontekst=kon.kontekst(f"strona: cofnięcie końca obowiązku {podatek.strip()}"),
        )
        return Wynik(
            (
                f"Cofnięto: {uslugi_podatki_lokalne.PODATKI[przed.podatek]} znowu pilnowany od {przed.od_roku} r.",
            )
        )

    return uruchom(
        request,
        EKRAN,
        operacja="podatek_lokalny_koniec_cofnij",
        tytul="Podatki lokalne",
        odmowa_zwalnia_token=True,
        skrot_danych=True,
        ustawia_stan=True,
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post("/podatki-lokalne/zapisz")
def zapisz(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    podatek: str = Form(""),
    dokument: str = Form(""),
    raty: str = Form(""),
    korekta: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        rok_liczba = _rok(rok)
        decyzja = polecenia.zapisz_decyzje_podatku_lokalnego(
            kon.cfg,
            kon.conn,
            rok_liczba,
            podatek.strip(),
            dokument.strip(),
            raty,
            kontekst=kon.kontekst(f"strona: podatek lokalny {podatek.strip()} za {rok_liczba}"),
            korekta=korekta == "1",
        )
        return Wynik(
            (
                f"Zapisano: {uslugi_podatki_lokalne.DOKUMENTY[decyzja.dokument]} za {decyzja.rok} r., "
                f"rat: {len(decyzja.raty)}.",
            )
        )

    return uruchom(
        request,
        EKRAN,
        operacja="podatek_lokalny_zapisz",
        tytul="Podatki lokalne",
        odmowa_zwalnia_token=True,
        skrot_danych=True,
        ustawia_stan=True,
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )
