"""Ekran „Wspólnicy spółki cywilnej” na stronie: wspólnicy z udziałem L/M i formą opodatkowania,
dopisanie wspólnika oraz zaliczki PIT wspólników za miesiąc. Odpowiednik
`gui/screens/wspolnicy_spolki.py`.

Ekran widzi tylko spółka cywilna (tor `TOR_SPOLKA_CYWILNA` w `web/ekrany_gui.py`). Liczenie
i odmowy należą do `uslugi.spolka_cywilna`, ta sama droga co okno i CLI. Strona niczego nie liczy:
udział przychodzi jako napis `L/M`, a zaliczki pokazuje to, co usługa zapisała.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.web import formaty, operacje
from eliczydlo.web.akcje import Wynik, uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="wspolnicy_spolki", sciezka="/wspolnicy-spolki")


def _udzial(wspolnik: uslugi_spolka.Wspolnik) -> str:
    return f"{wspolnik.udzial.numerator}/{wspolnik.udzial.denominator}"


@router.get(EKRAN.sciezka)
def wspolnicy_spolki(request: Request, miesiac: str = "") -> Response:
    with otworz(request, EKRAN) as kon:
        lista = polecenia.wspolnicy_spolki(kon.cfg, kon.conn, kontekst=kon.kontekst("strona: wspólnicy spółki"))
        zaliczki = (
            polecenia.zaliczki_wspolnikow(
                kon.cfg, kon.conn, miesiac.strip(), kontekst=kon.kontekst("strona: zaliczki wspólników")
            )
            if miesiac.strip()
            else ()
        )
        widok = {
            "miesiac": miesiac.strip(),
            "wspolnicy": [
                {"nazwa": w.nazwa, "udzial": _udzial(w), "forma": w.forma_opodatkowania} for w in lista
            ],
            "zaliczki": [
                {
                    "nazwa": z.nazwa,
                    "udzial": f"{z.udzial.numerator}/{z.udzial.denominator}",
                    "dochod_udzialu": formaty.kwota(z.dochod_udzialu),
                    "podstawa": formaty.kwota(z.podstawa_narastajaco_zl),
                    "zaliczka_narastajaco": formaty.kwota(z.zaliczka_narastajaco),
                    "zaliczka": formaty.kwota(z.zaliczka),
                }
                for z in zaliczki
            ],
            "formy": list(uslugi_spolka.FORMY_OPODATKOWANIA),
            "token_dodaj": operacje.nowy_token(),
            "token_policz": operacje.nowy_token(),
        }
    return strona_ekranu(request, kon, "wspolnicy_spolki/strona.html", widok)


@router.post("/wspolnicy-spolki/dodaj")
def dodaj(
    request: Request,
    token_operacji: str = Form(""),
    nazwa: str = Form(""),
    udzial: str = Form(""),
    forma: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wspolnik = polecenia.dodaj_wspolnika_spolki(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: wspólnik spółki cywilnej"),
            nazwa=nazwa.strip(),
            udzial=udzial.strip(),
            forma_opodatkowania=forma.strip(),
        )
        return Wynik(
            (f"Dopisano wspólnika {wspolnik.nazwa}: udział {_udzial(wspolnik)}, {wspolnik.forma_opodatkowania}.",)
        )

    return uruchom(
        request,
        EKRAN,
        operacja="wspolnik_spolki_dodaj",
        tytul="Wspólnicy spółki cywilnej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post("/wspolnicy-spolki/policz")
def policz(request: Request, token_operacji: str = Form(""), miesiac: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        zaliczki = polecenia.policz_zaliczki_wspolnikow(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zaliczki wspólników za {miesiac.strip()}"),
            miesiac=miesiac.strip(),
        )
        return Wynik((f"Policzono zaliczki wspólników za {miesiac.strip()}: {len(zaliczki)}.",))

    return uruchom(
        request,
        EKRAN,
        operacja="wspolnik_spolki_zaliczki_policz",
        tytul="Wspólnicy spółki cywilnej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )
