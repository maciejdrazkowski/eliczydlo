"""Ekran „Wspólnicy spółki cywilnej” na stronie: wspólnicy z udziałem L/M, formą opodatkowania i okresem,
dopisanie wspólnika, poprawka i zakończenie udziału oraz zaliczki PIT wspólników za miesiąc. Odpowiednik
`gui/screens/wspolnicy_spolki.py`.

Ekran widzi tylko spółka cywilna (tor `TOR_SPOLKA_CYWILNA` w `web/ekrany_gui.py`). Liczenie
i odmowy należą do `uslugi.spolka_cywilna`, ta sama droga co okno i CLI. Strona niczego nie liczy:
udział przychodzi jako napis `L/M`, daty jako napisy, a zaliczki pokazuje to, co usługa zapisała.
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.web import formaty, operacje
from eliczydlo.web.akcje import Wynik, uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.okres_miesiaca import odczyt_lub_odmowa

router = APIRouter()
EKRAN = Ekran(klucz="wspolnicy_spolki", sciezka="/wspolnicy-spolki")


def _udzial(wspolnik: uslugi_spolka.Wspolnik) -> str:
    return f"{wspolnik.udzial.numerator}/{wspolnik.udzial.denominator}"


def _okres(wspolnik: uslugi_spolka.Wspolnik) -> str:
    od = "brak (popraw wpis)" if wspolnik.obowiazuje_od is None else wspolnik.obowiazuje_od.isoformat()
    do = "bez końca" if wspolnik.obowiazuje_do is None else wspolnik.obowiazuje_do.isoformat()
    return f"od {od}, do {do}"


def _wybrany(lista: tuple[uslugi_spolka.Wspolnik, ...], wybrany: str) -> uslugi_spolka.Wspolnik | None:
    """Wspólnik, którego dane pokazuje poprawka: wskazany w zapytaniu, a bez wskazania (albo gdy nie ma go na liście) pierwszy."""
    if not lista:
        return None
    if wybrany.strip().isdigit():
        for w in lista:
            if w.id == int(wybrany):
                return w
    return lista[0]


#: Ta sama reguła co `uslugi.spolka_cywilna`: miesiąc `2027-13` to odmowa na stronie, a nie pusty odczyt.
_MIESIAC = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


def _odmowa_miesiaca(miesiac: str) -> str:
    """Zły format miesiąca to komunikat na stronie. Usługa składek bierze rok z czterech pierwszych znaków,
    więc bez tej kontroli `01-2027` kończyłoby się błędem roku."""
    return "" if _MIESIAC.fullmatch(miesiac) else f"Miesiąc {miesiac!r} w formacie RRRR-MM, np. 2027-01."


def _odswiez_miesiac(miesiac: str) -> str:
    """Link po wyniku prowadzi na ekran z tym miesiącem, więc zaliczki za niego są widoczne po odświeżeniu."""
    return f"{EKRAN.sciezka}?{urlencode({'miesiac': miesiac.strip()})}"


@router.get(EKRAN.sciezka)
def wspolnicy_spolki(request: Request, miesiac: str = "", wybrany: str = "") -> Response:
    miesiac_tekst = miesiac.strip()
    odmowa = _odmowa_miesiaca(miesiac_tekst) if miesiac_tekst else ""
    with otworz(request, EKRAN) as kon:
        lista = polecenia.wspolnicy_spolki(kon.cfg, kon.conn, kontekst=kon.kontekst("strona: wspólnicy spółki"))
        pokazany = _wybrany(lista, wybrany)
        zaliczki = (
            polecenia.zaliczki_wspolnikow(
                kon.cfg, kon.conn, miesiac_tekst, kontekst=kon.kontekst("strona: zaliczki wspólników")
            )
            if miesiac_tekst and not odmowa
            else ()
        )
        uwaga_kpir = (
            polecenia.uwaga_zmiany_kpir_wspolnikow(
                kon.cfg, kon.conn, miesiac_tekst, kontekst=kon.kontekst("strona: uwaga zmiany KPiR przy zaliczkach")
            )
            if miesiac_tekst and not odmowa
            else None
        )
        skladki: tuple[uslugi_spolka.SkladkiWspolnika, ...] = ()
        if pokazany is not None and miesiac_tekst and not odmowa:
            wczytane, odmowa = odczyt_lub_odmowa(
                lambda: polecenia.skladki_wspolnika_spolki(
                    kon.cfg,
                    kon.conn,
                    kontekst=kon.kontekst("strona: składki wspólnika"),
                    wspolnik_id=pokazany.id,
                    rok=miesiac_tekst[:4],
                )
            )
            skladki = wczytane or ()
        widok = {
            "miesiac": miesiac_tekst,
            "odmowa": odmowa,
            "skladki": [
                {
                    "miesiac": s.miesiac,
                    "spoleczne": formaty.kwota(s.spoleczne),
                    "zdrowotna": formaty.kwota(s.zdrowotna),
                }
                for s in skladki
            ],
            "token_skladki": operacje.nowy_token(),
            "wspolnicy": [
                {
                    "id": w.id,
                    "nazwa": w.nazwa,
                    "udzial": _udzial(w),
                    "forma": w.forma_opodatkowania,
                    "okres": _okres(w),
                    "etykieta": f"{w.nazwa}, nr {w.id}, {_okres(w)}",
                }
                for w in lista
            ],
            "poprawka": (
                {
                    "id": pokazany.id,
                    "nazwa": pokazany.nazwa,
                    "udzial": _udzial(pokazany),
                    "forma": pokazany.forma_opodatkowania,
                    "od": "" if pokazany.obowiazuje_od is None else pokazany.obowiazuje_od.isoformat(),
                }
                if pokazany is not None
                else {"id": 0, "nazwa": "", "udzial": "", "forma": "", "od": ""}
            ),
            "zaliczki": [
                {
                    "nazwa": z.nazwa,
                    "udzial": f"{z.udzial.numerator}/{z.udzial.denominator}",
                    "dochod_udzialu": formaty.kwota(z.dochod_udzialu),
                    "podstawa": formaty.kwota(z.podstawa_narastajaco_zl),
                    "zaliczka_narastajaco": formaty.kwota(z.zaliczka_narastajaco),
                    "zaliczka": formaty.kwota(z.zaliczka),
                    "odliczenia": z.opis_odliczen,
                }
                for z in zaliczki
            ],
            "uwaga_kpir": uwaga_kpir,
            "formy": list(uslugi_spolka.FORMY_OPODATKOWANIA),
            "token_dodaj": operacje.nowy_token(),
            "token_popraw": operacje.nowy_token(),
            "token_zakoncz": operacje.nowy_token(),
            "token_usun": operacje.nowy_token(),
            "token_policz": operacje.nowy_token(),
            "token_cofnij": operacje.nowy_token(),
        }
    return strona_ekranu(request, kon, "wspolnicy_spolki/strona.html", widok)


@router.post("/wspolnicy-spolki/dodaj")
def dodaj(
    request: Request,
    token_operacji: str = Form(""),
    nazwa: str = Form(""),
    udzial: str = Form(""),
    forma: str = Form(""),
    obowiazuje_od: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wspolnik = polecenia.dodaj_wspolnika_spolki(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: wspólnik spółki cywilnej"),
            nazwa=nazwa.strip(),
            udzial=udzial.strip(),
            forma_opodatkowania=forma.strip(),
            obowiazuje_od=obowiazuje_od.strip(),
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
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/wspolnicy-spolki/popraw")
def popraw(
    request: Request,
    token_operacji: str = Form(""),
    wspolnik_id: int = Form(...),
    udzial: str = Form(""),
    forma: str = Form(""),
    obowiazuje_od: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wspolnik = polecenia.popraw_wspolnika_spolki(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: poprawka wspólnika nr {wspolnik_id}"),
            wspolnik_id=wspolnik_id,
            udzial=udzial.strip(),
            forma_opodatkowania=forma.strip(),
            obowiazuje_od=obowiazuje_od.strip(),
        )
        return Wynik(
            (f"Poprawiono wspólnika {wspolnik.nazwa}: udział {_udzial(wspolnik)}, {wspolnik.forma_opodatkowania}.",)
        )

    return uruchom(
        request,
        EKRAN,
        operacja="wspolnik_spolki_popraw",
        tytul="Wspólnicy spółki cywilnej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/wspolnicy-spolki/zakoncz")
def zakoncz(
    request: Request,
    token_operacji: str = Form(""),
    wspolnik_id: int = Form(...),
    obowiazuje_do: str = Form(""),
    bez_konca: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wspolnik = polecenia.zakoncz_wspolnika_spolki(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zakończenie udziału wspólnika nr {wspolnik_id}"),
            wspolnik_id=wspolnik_id,
            obowiazuje_do=obowiazuje_do.strip(),
            bez_konca=bez_konca,
        )
        if bez_konca:
            return Wynik((f"Usunięto koniec udziału wspólnika {wspolnik.nazwa}.",))
        return Wynik((f"Zakończono udział wspólnika {wspolnik.nazwa} z dniem {obowiazuje_do.strip()}.",))

    return uruchom(
        request,
        EKRAN,
        operacja="wspolnik_spolki_zakoncz",
        tytul="Wspólnicy spółki cywilnej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/wspolnicy-spolki/usun")
def usun(
    request: Request,
    token_operacji: str = Form(""),
    wspolnik_id: int = Form(...),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wspolnik = polecenia.usun_wspolnika_spolki(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie wspólnika nr {wspolnik_id}"),
            wspolnik_id=wspolnik_id,
        )
        return Wynik((f"Usunięto wspólnika {wspolnik.nazwa}. Ślad zostaje w dzienniku.",))

    return uruchom(
        request,
        EKRAN,
        operacja="wspolnik_spolki_usun",
        tytul="Wspólnicy spółki cywilnej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/wspolnicy-spolki/skladki")
def skladki_zapisz(
    request: Request,
    token_operacji: str = Form(""),
    wspolnik_id: int = Form(...),
    miesiac: str = Form(""),
    spoleczne: str = Form(""),
    zdrowotna: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wpis = polecenia.zapisz_skladki_wspolnika_spolki(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: składki wspólnika nr {wspolnik_id} za {miesiac.strip()}"),
            wspolnik_id=wspolnik_id,
            miesiac=miesiac.strip(),
            spoleczne=spoleczne.strip(),
            zdrowotna=zdrowotna.strip(),
        )
        return Wynik(
            (
                f"Zapisano składki wspólnika za {wpis.miesiac}: społeczne {formaty.kwota(wpis.spoleczne)}, "
                f"zdrowotna {formaty.kwota(wpis.zdrowotna)}.",
            )
        )

    return uruchom(
        request,
        EKRAN,
        operacja="wspolnik_spolki_skladki",
        tytul="Wspólnicy spółki cywilnej",
        token=token_operacji,
        wykonaj=wykonaj,
        # Wynik niesie kwoty, więc przeładowanie by je zgubiło: odsyłacz na miesiąc. Skrót danych sprawia, że
        # kolejny zapis z tego formularza (inny miesiąc albo kwota) to nowy zapis, a nie powtórka.
        odswiez=_odswiez_miesiac(miesiac),
        odmowa_zwalnia_token=True,
        skrot_danych=True,
        ustawia_stan=True,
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
        linie = [f"Policzono zaliczki wspólników za {miesiac.strip()}: {len(zaliczki)}."]
        if zaliczki:
            linie.extend(f"{z.nazwa}: {z.opis_odliczen}" for z in zaliczki)
        return Wynik(tuple(linie))

    return uruchom(
        request,
        EKRAN,
        operacja="wspolnik_spolki_zaliczki_policz",
        tytul="Wspólnicy spółki cywilnej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=_odswiez_miesiac(miesiac),
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post("/wspolnicy-spolki/cofnij")
def cofnij(request: Request, token_operacji: str = Form(""), miesiac: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        usunieto = polecenia.cofnij_zaliczki_wspolnikow(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: cofnięcie zaliczek wspólników za {miesiac.strip()}"),
            miesiac=miesiac.strip(),
        )
        return Wynik((f"Usunięto zaliczki wspólników za {miesiac.strip()}: {usunieto}. Możesz policzyć je jeszcze raz.",))

    return uruchom(
        request,
        EKRAN,
        operacja="wspolnik_spolki_zaliczki_cofnij",
        tytul="Wspólnicy spółki cywilnej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=_odswiez_miesiac(miesiac),
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )
