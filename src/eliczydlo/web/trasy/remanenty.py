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

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.klienci.formularze_remanentu import (
    SpisRemanentu,
    zbierz_spis,
)
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import rok_domyslny_ekranu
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
EKRAN = Ekran(klucz="remanenty", sciezka="/remanenty", pokrywa=("zakonczenie_dzialalnosci",))

_KOLUMNY_REMANENTOW = (
    Kolumna("data", "Data"),
    Kolumna("typ", "Typ"),
    Kolumna("pozycje", "Pozycje", liczba=True),
    Kolumna("wartosc", "Wartość", liczba=True),
)
_KOLUMNY_MIESIECZNE = (
    Kolumna("miesiac", "Miesiąc"),
    Kolumna("wartosc", "Wartość spisu", liczba=True),
)
_KOLUMNY_POZYCJI = (
    Kolumna("lp", "Lp", liczba=True),
    Kolumna("nazwa", "Towar"),
    Kolumna("ilosc", "Ilość", liczba=True),
    Kolumna("jm", "J.m."),
    Kolumna("cena", "Cena", liczba=True),
    Kolumna("wartosc", "Wartość", liczba=True),
    Kolumna("zbior", "Zbiór"),
)
_KOLUMNY_WYKAZU = (
    Kolumna("lp", "Lp", liczba=True),
    Kolumna("nazwa", "Składnik"),
    Kolumna("data_nabycia", "Data nabycia"),
    Kolumna("wydatki", "Wydatki", liczba=True),
    Kolumna("wartosc", "Wartość początkowa", liczba=True),
    Kolumna("metoda", "Metoda amortyzacji"),
    Kolumna("odpisy", "Suma odpisów", liczba=True),
    Kolumna("koszty", "Zaliczone do kosztów", liczba=True),
)
_RODZAJE = {"poczatkowy": "początkowy", "koncowy": "końcowy"}
#: Pisemne potwierdzenia zapisów zakończenia. Frazę podaje trasa, nie formularz.
_FRAZA_ZAKONCZENIA = "ZAPISZ ZAKOŃCZENIE"
_FRAZA_SPISU_ZAKONCZENIA = "ZAPISZ SPIS ZAKOŃCZENIA"
_FRAZA_PRZEKSZTALCENIA = "ZAPISZ WPIS PRZEKSZTAŁCENIA"
_FRAZA_SPISU_PRZEKSZTALCENIA = "ZAPISZ SPIS PRZEKSZTAŁCENIA"
_FRAZA_KOREKTY_PRZEKSZTALCENIA = "KORYGUJ WPIS PRZEKSZTAŁCENIA"
_WIERSZE_MAKS = 50
#: Spis z natury: krok 1 (podgląd, bez zapisu) i krok 2 (zapis trasą poniżej, z frazą). Podgląd liczy sumy usługą.
_SPISY_NATURY = {
    "zakonczenie": {
        "naglowek": "Spis z natury na dzień zakończenia",
        "akcja": "/remanenty/zakonczenie/spis",
        "fraza": _FRAZA_SPISU_ZAKONCZENIA,
        "przycisk": "Zapisz spis z natury na dzień zakończenia",
    },
    "przeksztalcenie": {
        "naglowek": "Spis z natury na dzień wpisu przekształcenia",
        "akcja": "/remanenty/przeksztalcenie/spis",
        "fraza": _FRAZA_SPISU_PRZEKSZTALCENIA,
        "przycisk": "Zapisz spis z natury na dzień wpisu",
    },
}
_KOLUMNY_SPISU = (
    Kolumna("lp", "Lp", liczba=True),
    Kolumna("wiersz", "Pozycja, jak wpisano"),
)


def _puste_wiersze(ile: int) -> list[dict[str, str]]:
    return [{"nazwa": "", "ilosc": "", "jm": "", "cena": "", "arkusz": ""} for _ in range(ile)]


def _wiersze_formularza(wpisane: list[dict[str, str]] | None) -> list[dict[str, str]]:
    """Formularz spisu ma zawsze `_WIERSZE_MAKS` wierszy: wpisane zostają, reszta to puste. Bez odsyłacza
    „Więcej wierszy”, który przeładowywał stronę i gubił wpisane dane."""
    wpisane = wpisane or []
    return wpisane + _puste_wiersze(_WIERSZE_MAKS - len(wpisane))


def _widok_zakonczenia(kon: KontekstEkranu, kontekst: Any, wyplacone_wspolnikom: str) -> dict[str, Any]:
    """Stan zakończenia z configu i wykaz składników (tylko gdy data jest w configu i wykaz dotyczy podmiotu).
    Spółka cywilna dostaje wykaz dopiero z kwotą wypłaconą wspólnikom z zapytania (art. 24 ust. 3a): program jej nie zna.
    Czyta wyłącznie gotowe odczyty `polecenia`; zapis idzie osobnymi trasami."""
    stan = polecenia.pobierz_stan_zakonczenia(kon.cfg, kon.conn, kontekst=kontekst)
    odczyt = None
    blad: str | None = None
    kwota_podana = bool(wyplacone_wspolnikom.strip())
    if stan.data_zakonczenia is not None and stan.wykaz_dotyczy and (kwota_podana or not stan.wymaga_kwoty_wspolnikom):
        try:
            odczyt = polecenia.pobierz_wykaz_zakonczenia(
                kon.cfg, kon.conn, kontekst=kontekst, wyplacone_wspolnikom=wyplacone_wspolnikom
            )
        except NieprawidloweDaneError as odmowa:
            # Zła kwota albo kwota tam, gdzie jej nie ma (JDG): odmowa z treścią przy formularzu, nie błąd strony.
            blad = str(odmowa)
    wykaz = odczyt.skladniki if odczyt is not None else ()
    return {
        "data": stan.data_zakonczenia.isoformat() if stan.data_zakonczenia is not None else "",
        "konsekwencje": list(stan.konsekwencje),
        "wykaz_dotyczy": stan.wykaz_dotyczy,
        "wymaga_kwoty_wspolnikom": stan.wymaga_kwoty_wspolnikom,
        "wyplacone_wspolnikom_pole": wyplacone_wspolnikom,
        "blad": blad,
        "wykaz_gotowy": odczyt is not None,
        "wyplacone_wspolnikom": odczyt.wyplacone_wspolnikom_zl if odczyt is not None else None,
        "kolumny_wykazu": _KOLUMNY_WYKAZU,
        "wykaz": [
            {
                "lp": str(w.lp),
                "nazwa": w.nazwa,
                "data_nabycia": w.data_nabycia.isoformat(),
                "wydatki": kwota(w.wydatki),
                "koszty": kwota(w.zaliczone_do_kosztow),
                "wartosc": kwota(w.wartosc_poczatkowa),
                "metoda": w.metoda_amortyzacji,
                "odpisy": kwota(w.suma_odpisow),
            }
            for w in wykaz
        ],
        "token_zakonczenia": operacje.nowy_token(),
        "fraza_zakonczenia": _FRAZA_ZAKONCZENIA,
    }


def _widok_przeksztalcenia(kon: KontekstEkranu, kontekst: Any) -> dict[str, Any]:
    """Wpis przekształcenia JDG w spółkę. Wykaz i spis są tylko w bazie JDG, bo tam liczy je usługa;
    baza spółki pokazuje skutki wpisu. Czyta wyłącznie gotowe odczyty `polecenia`."""
    stan = polecenia.pobierz_stan_przeksztalcenia(kon.cfg, kon.conn, kontekst=kontekst)
    wykaz = (
        polecenia.pobierz_wykaz_przeksztalcenia(kon.cfg, kon.conn, kontekst=kontekst)
        if stan.jdg and stan.data_wpisu is not None
        else ()
    )
    return {
        "data": stan.data_wpisu.isoformat() if stan.data_wpisu is not None else "",
        "jdg": stan.jdg,
        "konsekwencje": list(stan.konsekwencje),
        "kolumny_wykazu": _KOLUMNY_WYKAZU,
        "wykaz": [
            {
                "lp": str(w.lp),
                "nazwa": w.nazwa,
                "data_nabycia": w.data_nabycia.isoformat(),
                "wydatki": kwota(w.wydatki),
                "koszty": kwota(w.zaliczone_do_kosztow),
                "wartosc": kwota(w.wartosc_poczatkowa),
                "metoda": w.metoda_amortyzacji,
                "odpisy": kwota(w.suma_odpisow),
            }
            for w in wykaz
        ],
        "token_przeksztalcenia": operacje.nowy_token(),
        "fraza_przeksztalcenia": _FRAZA_PRZEKSZTALCENIA,
        "token_korekty": operacje.nowy_token(),
        "fraza_korekty": _FRAZA_KOREKTY_PRZEKSZTALCENIA,
    }


def _widok(
    kon: KontekstEkranu,
    rok: int,
    *,
    remanent_id: str | None = None,
    wpisane_formularze: dict[str, dict[str, Any]] | None = None,
    wpisane_spisy: dict[str, dict[str, Any]] | None = None,
    wynik: dict[str, str] | None = None,
    blad_formularza: dict[str, str] | None = None,
    wyplacone_wspolnikom: str = "",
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
                "zbior": p.zbior_tekst,
            }
            for p in polecenia.pobierz_pozycje_remanentu(kon.cfg, kon.conn, int(remanent_id), kontekst=kontekst)
        ]
    wpisane = wpisane_formularze or {}
    spisy = wpisane_spisy or {}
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
        "kolumny_miesieczne": _KOLUMNY_MIESIECZNE,
        "miesieczne": [{"miesiac": m, "wartosc": f"{w} zł"} for m, w in dane.miesieczne],
        "token_eksportu": operacje.nowy_token(),
        "formularze": [
            {
                "rodzaj": rodzaj,
                "naglowek": f"Nowy remanent {opis}",
                "blokada": blokada,
                "data_spisu": wpisane.get(rodzaj, {}).get(
                    "data_spisu", f"{rok}-01-01" if rodzaj == "poczatkowy" else ""
                ),
                "spis_pusty": wpisane.get(rodzaj, {}).get("spis_pusty", False),
                "wiersze": _wiersze_formularza(wpisane.get(rodzaj, {}).get("wiersze")),
            }
            for rodzaj, opis, blokada in (
                ("poczatkowy", _RODZAJE["poczatkowy"], dane.blokada_poczatkowy or dane.brak_eksportu),
                ("koncowy", _RODZAJE["koncowy"], dane.blokada_koncowy or dane.brak_eksportu),
            )
        ],
        "wiersze_maks": _WIERSZE_MAKS,
        "zakonczenie": _widok_zakonczenia(kon, kontekst, wyplacone_wspolnikom),
        "przeksztalcenie": _widok_przeksztalcenia(kon, kontekst),
        "spisy": {
            "zakonczenie": spisy.get("zakonczenie", {"pozycje": "", "spis_pusty": False}),
            "przeksztalcenie": spisy.get("przeksztalcenie", {"pozycje": "", "spis_pusty": False}),
        },
    }


def _strona(request: Request, kon: KontekstEkranu, szablon: str, kontekst: dict[str, Any], status: int = 200) -> Response:
    return strona_ekranu(request, kon, szablon, kontekst, status=status)


@router.get(EKRAN.sciezka)
def remanenty(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(request.query_params.get("rok"), rok_domyslny_ekranu(request, kon))
        widok = _widok(
            kon,
            rok,
            remanent_id=request.query_params.get("remanent"),
            wyplacone_wspolnikom=request.query_params.get("wyplacone", ""),
        )
        return _strona(request, kon, "remanenty/strona.html", widok, status=400 if widok["zakonczenie"]["blad"] else 200)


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
        rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))
        data = _data_spisu(rodzaj, rok_i, data_spisu)
        try:
            spis = _spis(wiersze, bool(spis_pusty))
        except NieprawidloweDaneError as blad:
            widok = _widok(
                kon,
                rok_i,
                wpisane_formularze={
                    rodzaj: {"wiersze": wiersze, "data_spisu": data.isoformat(), "spis_pusty": bool(spis_pusty)}
                },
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
                "zbior": polecenia.opis_zbioru(p.zbior),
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
        rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))
        sprawdz_potwierdzenie(potwierdzenie, _fraza(rodzaj, rok_i))
        data = _data_spisu(rodzaj, rok_i, data_spisu)
        try:
            spis = _spis(wiersze, bool(spis_pusty))
        except NieprawidloweDaneError as blad:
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

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"remanent_{rodzaj}",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Remanent {_RODZAJE[rodzaj]} {rok_i}")
        # Po odmowie formularz wraca z wpisanymi wierszami, tak jak w podglądzie, a nie pusty.
        wpisany = (
            {rodzaj: {"wiersze": wiersze, "data_spisu": data.isoformat(), "spis_pusty": bool(spis_pusty)}}
            if kod != 200 else None
        )
        return _strona(
            request, kon, "remanenty/strona.html",
            _widok(kon, rok_i, wynik=opis, wpisane_formularze=wpisany), status=kod,
        )


@router.post("/remanenty/miesieczny")
def zapisz_miesieczny(
    request: Request,
    rok: str = Form(""),
    miesiac: str = Form(""),
    wartosc: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Remanent na koniec miesiąca (art. 44 ust. 2 PIT): ta sama usługa co CLI i okno. Odmowy
    domeny (zamknięty miesiąc, grudzień, brak początkowego, drugi zapis) wracają jako 400 z komunikatem."""
    from eliczydlo.bledy import KpirError

    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))
        sprawdz_potwierdzenie(potwierdzenie, "ZAPISZ REMANENT MIESIECZNY")
        miesiac = miesiac.strip()
        try:
            polecenia.zapisz_remanent_miesieczny(
                kon.cfg,
                kon.conn,
                miesiac,
                wartosc,
                kontekst=kon.kontekst(f"strona: remanent miesięczny {miesiac}"),
            )
        except (KpirError, NieprawidloweDaneError) as blad:
            raise HTTPException(status_code=400, detail=str(blad)) from blad
        opis, _kod = widok_wyniku(
            {"tekst": f"Remanent na koniec {miesiac} zapisany."}, "wykonano", "Remanent miesięczny"
        )
        return _strona(request, kon, "remanenty/strona.html", _widok(kon, rok_i, wynik=opis))


@router.post("/remanenty/miesieczny/wycofanie")
def wycofaj_miesieczny(
    request: Request,
    rok: str = Form(""),
    miesiac: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Wycofanie błędnie zapisanego remanentu miesięcznego: ta sama usługa co CLI i okno. Frazę
    `WYCOFAJ REMANENT <RRRR-MM>` buduje trasa z miesiąca z formularza, więc potwierdzenie musi wskazywać ten sam miesiąc."""
    from eliczydlo.bledy import KpirError

    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))
        miesiac = miesiac.strip()
        sprawdz_potwierdzenie(potwierdzenie, f"WYCOFAJ REMANENT {miesiac}")
        try:
            polecenia.wycofaj_remanent_miesieczny(
                kon.cfg,
                kon.conn,
                miesiac,
                kontekst=kon.kontekst(f"strona: wycofanie remanentu miesięcznego {miesiac}"),
            )
        except KpirError as blad:
            raise HTTPException(status_code=400, detail=str(blad)) from blad
        opis, _kod = widok_wyniku(
            {"tekst": f"Remanent na koniec {miesiac} wycofany. Ślad zostaje w dzienniku zdarzeń."},
            "wykonano",
            "Wycofanie remanentu miesięcznego",
        )
        return _strona(request, kon, "remanenty/strona.html", _widok(kon, rok_i, wynik=opis))


@router.post("/remanenty/zakonczenie/data")
def zakonczenie_data(
    request: Request,
    token_operacji: str = Form(""),
    data: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Zapis daty zakończenia w dzienniku i blok do wklejenia do config.toml.
    Config zmienia człowiek; program go nie przepisuje."""
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, _FRAZA_ZAKONCZENIA)
        try:
            koniec = date.fromisoformat(data.strip())
        except ValueError as blad:
            raise HTTPException(status_code=400, detail="Data zakończenia w zapisie RRRR-MM-DD.") from blad

        def wykonaj() -> dict[str, Any]:
            kontekst = kon.kontekst(f"strona: zakończenie działalności {koniec.isoformat()}")
            wynik = polecenia.zapisz_zakonczenie_dzialalnosci(kon.cfg, kon.conn, koniec, kontekst=kontekst)
            blok = wynik.do_recznego_wklejenia
            return {
                "tekst": f"Zakończenie {koniec.isoformat()} zapisane w dzienniku. Wklej do config.toml w sekcji [dzialalnosc]: "
                f"{blok}. " + " ".join(wynik.konsekwencje)
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "dzialalnosc_zakonczenie",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Zakończenie działalności")
        return _strona(request, kon, "remanenty/strona.html", _widok(kon, kon.rok_biezacy, wynik=opis), status=kod)


@router.post("/remanenty/przeksztalcenie/data")
def przeksztalcenie_data(
    request: Request,
    token_operacji: str = Form(""),
    data: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Zapis daty wpisu do KRS w dzienniku. Skutki liczy usługa według rodzaju ksiąg bazy."""
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, _FRAZA_PRZEKSZTALCENIA)
        try:
            wpis = date.fromisoformat(data.strip())
        except ValueError as blad:
            raise HTTPException(status_code=400, detail="Data wpisu do KRS w zapisie RRRR-MM-DD.") from blad

        def wykonaj() -> dict[str, Any]:
            kontekst = kon.kontekst(f"strona: wpis przekształcenia {wpis.isoformat()}")
            wynik = polecenia.zapisz_przeksztalcenia(kon.cfg, kon.conn, wpis, kontekst=kontekst)
            return {
                "tekst": f"Wpis przekształcenia {wynik.data_wpisu.isoformat()} zapisany w dzienniku. "
                + " ".join(wynik.konsekwencje)
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "przeksztalcenie_zapis",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Wpis przekształcenia")
        return _strona(request, kon, "remanenty/strona.html", _widok(kon, kon.rok_biezacy, wynik=opis), status=kod)


@router.post("/remanenty/przeksztalcenie/korekta")
def przeksztalcenie_korekta(
    request: Request,
    token_operacji: str = Form(""),
    data: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Poprawa błędnie wpisanej daty wpisu: TA SAMA usługa co CLI (`przeksztalcenie korekta`) i okno
    (`klienci.polecenia.korekta_przeksztalcenia`). Brak frazy albo zła data to 400 przed zmianą."""
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, _FRAZA_KOREKTY_PRZEKSZTALCENIA)
        try:
            nowa = date.fromisoformat(data.strip())
        except ValueError as blad:
            raise HTTPException(status_code=400, detail="Data wpisu do KRS w zapisie RRRR-MM-DD.") from blad

        def wykonaj() -> dict[str, str]:
            kontekst = kon.kontekst(f"strona: korekta wpisu przekształcenia na {nowa.isoformat()}")
            wynik = polecenia.korekta_przeksztalcenia(kon.cfg, kon.conn, nowa, kontekst=kontekst)
            return {
                "tekst": f"Wpis przekształcenia poprawiony z {wynik.data_poprzednia.isoformat()} "
                f"na {wynik.data_wpisu.isoformat()}. " + " ".join(wynik.konsekwencje)
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "przeksztalcenie_korekta",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Korekta wpisu przekształcenia")
        return _strona(request, kon, "remanenty/strona.html", _widok(kon, kon.rok_biezacy, wynik=opis), status=kod)


@router.post("/remanenty/przeksztalcenie/spis")
def przeksztalcenie_spis(
    request: Request,
    token_operacji: str = Form(""),
    pozycje: str = Form(""),
    spis_pusty: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Spis z natury na dzień wpisu przekształcenia (JDG): jedna pozycja w wierszu, jak przy zakończeniu."""
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, _FRAZA_SPISU_PRZEKSZTALCENIA)
        wiersze = tuple(linia.strip() for linia in pozycje.splitlines() if linia.strip())

        def wykonaj() -> dict[str, Any]:
            kontekst = kon.kontekst("strona: spis z natury na dzień przekształcenia")
            wynik = polecenia.zapisz_spis_przeksztalcenia(
                kon.cfg, kon.conn, wiersze, kontekst=kontekst, spis_pusty=bool(spis_pusty)
            )
            return {
                "tekst": f"Spis z natury na {wynik.dzien.isoformat()} zapisany: {len(wiersze)} pozycji, "
                f"wartość {kwota(wynik.wartosc)}, podatek należny VAT {kwota(wynik.podatek_vat)}."
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "spis_przeksztalcenia",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Spis z natury na dzień przekształcenia")
        wpisany = {"przeksztalcenie": {"pozycje": pozycje, "spis_pusty": bool(spis_pusty)}} if kod != 200 else None
        return _strona(
            request, kon, "remanenty/strona.html", _widok(kon, kon.rok_biezacy, wynik=opis, wpisane_spisy=wpisany), status=kod
        )


def _podglad_spisu(request: Request, rodzaj: str, pozycje: str, spis_pusty: str) -> Response:
    """Krok 1 spisu z natury: wartość i VAT liczy usługa (`sumy_spisu_zakonczenia`), a pozycje idą tak, jak wpisano.
    Niczego nie zapisuje. Odmowa pozycji wraca do formularza z wpisanym tekstem, ze statusem 400."""
    spis = _SPISY_NATURY[rodzaj]
    wiersze = tuple(linia.strip() for linia in pozycje.splitlines() if linia.strip())
    with otworz(request, EKRAN) as kon:
        try:
            wartosc, podatek_vat = polecenia.sumy_spisu_zakonczenia(wiersze, spis_pusty=bool(spis_pusty))
        except NieprawidloweDaneError as blad:
            wynik = {"rodzaj": "blad", "tytul": spis["naglowek"], "tekst": str(blad), "powtorka": ""}
            widok = _widok(
                kon, kon.rok_biezacy, wynik=wynik,
                wpisane_spisy={rodzaj: {"pozycje": pozycje, "spis_pusty": bool(spis_pusty)}},
            )
            return _strona(request, kon, "remanenty/strona.html", widok, status=400)
        kontekst: dict[str, Any] = {
            "naglowek": spis["naglowek"],
            "akcja": spis["akcja"],
            "fraza": spis["fraza"],
            "przycisk": spis["przycisk"],
            "kolumny": _KOLUMNY_SPISU,
            "pozycje": [{"lp": str(nr), "wiersz": w} for nr, w in enumerate(wiersze, start=1)],
            "pozycje_tekst": "\n".join(wiersze),
            "spis_pusty": bool(spis_pusty),
            "wartosc": kwota(wartosc),
            "vat": kwota(podatek_vat),
            "token": operacje.nowy_token(),
        }
        return _strona(request, kon, "remanenty/podglad_spisu.html", kontekst)


@router.post("/remanenty/zakonczenie/spis/podglad")
def zakonczenie_spis_podglad(request: Request, pozycje: str = Form(""), spis_pusty: str = Form("")) -> Response:
    """Krok 1 spisu z natury na dzień zakończenia: pozycje i obie sumy z usługi, bez zapisu."""
    return _podglad_spisu(request, "zakonczenie", pozycje, spis_pusty)


@router.post("/remanenty/przeksztalcenie/spis/podglad")
def przeksztalcenie_spis_podglad(request: Request, pozycje: str = Form(""), spis_pusty: str = Form("")) -> Response:
    """Krok 1 spisu z natury na dzień wpisu przekształcenia: pozycje i obie sumy z usługi, bez zapisu."""
    return _podglad_spisu(request, "przeksztalcenie", pozycje, spis_pusty)


@router.post("/remanenty/zakonczenie/spis")
def zakonczenie_spis(
    request: Request,
    token_operacji: str = Form(""),
    pozycje: str = Form(""),
    spis_pusty: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Spis z natury na dzień zakończenia: jedna pozycja w wierszu, `NAZWA:ILOSC:JM:CENA:STAWKA_VAT:ZBIOR`."""
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, _FRAZA_SPISU_ZAKONCZENIA)
        wiersze = tuple(linia.strip() for linia in pozycje.splitlines() if linia.strip())

        def wykonaj() -> dict[str, Any]:
            kontekst = kon.kontekst("strona: spis z natury na dzień zakończenia")
            wynik = polecenia.zapisz_spis_zakonczenia(
                kon.cfg, kon.conn, wiersze, kontekst=kontekst, spis_pusty=bool(spis_pusty)
            )
            return {
                "tekst": f"Spis z natury na {wynik.dzien.isoformat()} zapisany: {len(wiersze)} pozycji, "
                f"wartość {kwota(wynik.wartosc)}, podatek należny VAT {kwota(wynik.podatek_vat)}."
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "spis_zakonczenia",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Spis z natury na dzień zakończenia")
        wpisany = {"zakonczenie": {"pozycje": pozycje, "spis_pusty": bool(spis_pusty)}} if kod != 200 else None
        return _strona(
            request, kon, "remanenty/strona.html", _widok(kon, kon.rok_biezacy, wynik=opis, wpisane_spisy=wpisany), status=kod
        )
