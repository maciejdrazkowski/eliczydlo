"""Rachunki bankowe (kartoteka) — odpowiednik `gui/screens/rachunki_bankowe.py`.

Odczyt: `polecenia.pobierz_wiersze_rachunkow` (rachunki własne i
kontrahentów w jednej tabeli). Trzy czynności jak w oknie: dodanie
rachunku WŁASNEGO (`dodaj_rachunek`), ustawienie domyślnego
(`ustaw_rachunek_domyslny` — zmienia rachunek drukowany na KOLEJNEJ
fakturze sprzedaży) i dezaktywacja z powodem (`dezaktywuj_rachunek`;
rachunku domyślnego usunąć z użycia nie wolno — odmawia usługa, a lista
wyboru go nie pokazuje). Sprawdzenie na białej liście VAT jest operacją
sieciową ekranu Kontrahenci (kolejka), nie tego ekranu. Walutę trzeba
wpisać (pole jest wstępnie wypełnione PLN, ale puste to odmowa).
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="rachunki_bankowe", sciezka="/rachunki-bankowe")

_TYPY = {"wlasny": "Własny", "kontrahent": "Kontrahent"}
_ZRODLA = {"recznie": "Ręczne", "import_z_banku": "Import z wyciągu", "biala_lista": "Biała lista VAT"}
_STAN_BIALEJ_LISTY = {
    "zweryfikowany": "Zweryfikowany",
    "poza_weryfikacja": "Poza wykazem",
    "niesprawdzony": "Niesprawdzony",
}

KOLUMNY = (
    Kolumna("wlasciciel", "Właściciel"),
    Kolumna("typ", "Typ"),
    Kolumna("iban", "IBAN"),
    Kolumna("bank", "Bank"),
    Kolumna("waluta", "Waluta"),
    Kolumna("zrodlo", "Źródło"),
    Kolumna("biala_lista", "Biała lista VAT"),
    Kolumna("status", "Status"),
    Kolumna("domyslny", "Domyślny"),
    Kolumna("rachunek_vat", "Rachunek VAT"),
)


@router.get(EKRAN.sciezka)
def rachunki_bankowe(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        rachunki = polecenia.pobierz_wiersze_rachunkow(kon.cfg, kon.conn, kontekst=kon.kontekst("rachunki bankowe"))
        wiersze = []
        for r in rachunki:
            biala_lista = _STAN_BIALEJ_LISTY.get(r.biala_lista_status, r.biala_lista_status)
            if r.biala_lista_data:
                dopisek = "błąd zapytania, " if r.biala_lista_status == "niesprawdzony" else ""
                biala_lista += f" ({dopisek}{r.biala_lista_data.isoformat()})"
            wiersze.append(
                {
                    "wlasciciel": r.wlasciciel_nazwa,
                    "typ": _TYPY.get(r.wlasciciel_typ, r.wlasciciel_typ),
                    "iban": r.iban,
                    "bank": r.nazwa_banku or "",
                    "waluta": r.waluta or "",
                    "zrodlo": _ZRODLA.get(r.zrodlo, r.zrodlo),
                    "biala_lista": biala_lista,
                    "status": "Aktywny" if r.aktywny else "NIEAKTYWNY",
                    "domyslny": "Domyślny" if r.domyslny else "",
                    "rachunek_vat": "Tak" if r.rachunek_vat else "",
                }
            )
        aktywne = sum(1 for r in rachunki if r.aktywny)
        ma_domyslny = any(r.wlasciciel_typ == "wlasny" and r.aktywny and r.domyslny for r in rachunki)
        kafelki = (
            ("Rachunków w kartotece", str(len(rachunki))),
            ("Aktywnych", str(aktywne)),
            ("Nieaktywnych", str(len(rachunki) - aktywne)),
            ("Domyślny rachunek własny", "TAK" if ma_domyslny else "BRAK"),
        )
        do_domyslnego = [
            (str(r.rachunek_id), f"{r.wlasciciel_nazwa} — {r.iban}")
            for r in rachunki
            if r.aktywny and not r.domyslny
        ]
        do_dezaktywacji = list(do_domyslnego)
        # Każdy aktywny rachunek, bo usługa sama odmawia zmiany waluty przy rachunku z pozycjami i wyciągiem.
        do_waluty = [
            (str(r.rachunek_id), f"{r.wlasciciel_nazwa}, {r.iban}") for r in rachunki if r.aktywny
        ]
        # Flaga VAT wybiera konto 131 dla wpłat z wyciągu, więc ustawia ją każdy aktywny rachunek własny.
        do_vat = [
            (str(r.rachunek_id), f"{r.wlasciciel_nazwa}, {r.iban}" + (" (oznaczony jako rachunek VAT)" if r.rachunek_vat else ""))
            for r in rachunki
            if r.aktywny and r.wlasciciel_typ == "wlasny"
        ]
        nazwa_firmy = str(kon.cfg.dane_surowe.get("firma", {}).get("nazwa", ""))
    return strona_ekranu(
        request,
        kon,
        "rachunki_bankowe/lista.html",
        {
            "kolumny": KOLUMNY,
            "wiersze": wiersze,
            "kafelki": kafelki,
            "ma_domyslny": ma_domyslny,
            "do_domyslnego": do_domyslnego,
            "do_dezaktywacji": do_dezaktywacji,
            "do_waluty": do_waluty,
            "do_vat": do_vat,
            "nazwa_firmy": nazwa_firmy,
            "token_dodaj": operacje.nowy_token(),
            "token_domyslny": operacje.nowy_token(),
            "token_dezaktywuj": operacje.nowy_token(),
            "token_waluta": operacje.nowy_token(),
            "token_vat": operacje.nowy_token(),
        },
    )


@router.post(f"{EKRAN.sciezka}/dodaj")
def dodaj(
    request: Request,
    token_operacji: str = Form(""),
    wlasciciel_nazwa: str = Form(""),
    iban: str = Form(""),
    nazwa_banku: str = Form(""),
    waluta: str = Form(""),
    domyslny: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"nazwa właściciela": wlasciciel_nazwa, "IBAN": iban, "waluta": waluta})
        rachunek_id = polecenia.dodaj_rachunek(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: dodanie rachunku własnego"),
            wlasciciel_nazwa=wlasciciel_nazwa.strip(),
            iban=iban.strip(),
            nazwa_banku=nazwa_banku.strip() or None,
            waluta=waluta.strip(),
            domyslny=bool(domyslny),
        )
        return f"Dodano rachunek nr {rachunek_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="rachunek_dodaj",
        tytul="Dodanie rachunku",
        token=token_operacji,
        wykonaj=wykonaj,
        odmowa_zwalnia_token=True,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/domyslny")
def ustaw_domyslny(request: Request, token_operacji: str = Form(""), rachunek_id: int = Form(...)) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        polecenia.ustaw_rachunek_domyslny(
            kon.cfg, kon.conn, rachunek_id, kontekst=kon.kontekst(f"strona: rachunek nr {rachunek_id} jako domyślny")
        )
        return (
            f"Rachunek nr {rachunek_id} jest teraz domyślny. Ten rachunek zostanie wydrukowany "
            "na KOLEJNEJ wystawionej fakturze sprzedaży."
        )

    return uruchom(
        request,
        EKRAN,
        operacja="rachunek_domyslny",
        tytul="Rachunek domyślny",
        token=token_operacji,
        wykonaj=wykonaj,
        odmowa_zwalnia_token=True,
        odswiez=EKRAN.sciezka,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/waluta")
def ustaw_walute(
    request: Request, token_operacji: str = Form(""), rachunek_id: int = Form(...), waluta: str = Form("")
) -> Response:
    """Waluta rachunku bez waluty: ta sama usługa co okno i `bank rachunek ustaw-walute`.
    Pusta waluta i odmowa usługi (np. rachunek z pozycjami) to odmowa z powodem, nie cicha zamiana."""

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"waluta": waluta})
        polecenia.ustaw_walute_rachunku(
            kon.cfg,
            kon.conn,
            rachunek_id,
            waluta.strip(),
            kontekst=kon.kontekst(f"strona: waluta rachunku nr {rachunek_id}"),
        )
        return f"Rachunek nr {rachunek_id}: waluta {waluta.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="rachunek_waluta",
        tytul="Waluta rachunku",
        token=token_operacji,
        wykonaj=wykonaj,
        odmowa_zwalnia_token=True,
        odswiez=EKRAN.sciezka,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/vat")
def ustaw_rachunek_vat(
    request: Request, token_operacji: str = Form(""), rachunek_id: str = Form(""), rachunek_vat: str = Form("")
) -> Response:
    """Flaga rachunku VAT: ta sama usługa co okno i `bank rachunek ustaw-vat`. Wybór rachunku i odpowiedź tak albo nie
    są obowiązkowe: brak którejkolwiek to odmowa przed usługą, a nie domyślne „nie”. Powtórzenie tej samej wartości to
    odmowa z powodem, nie cicha zmiana."""

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"Rachunek": rachunek_id, "Czy to rachunek VAT": rachunek_vat})
        if not rachunek_id.isdigit():
            raise ValueError("Wybierz rachunek z listy.")
        if rachunek_vat not in ("tak", "nie"):
            raise ValueError("Wybierz, czy rachunek jest rachunkiem VAT: tak albo nie.")
        numer = int(rachunek_id)
        polecenia.ustaw_rachunek_vat(
            kon.cfg,
            kon.conn,
            numer,
            rachunek_vat == "tak",
            kontekst=kon.kontekst(f"strona: rachunek VAT nr {numer}"),
        )
        stan = "rachunek VAT" if rachunek_vat == "tak" else "zwykły rachunek bieżący (130, chyba że wniosek o przekazanie środków z rachunku VAT wskazuje ten rachunek, wtedy 131)"
        return f"Rachunek nr {numer}: {stan}."

    return uruchom(
        request,
        EKRAN,
        operacja="rachunek_vat",
        tytul="Rachunek VAT",
        token=token_operacji,
        wykonaj=wykonaj,
        odmowa_zwalnia_token=True,
        odswiez=EKRAN.sciezka,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/dezaktywuj")
def dezaktywuj(
    request: Request, token_operacji: str = Form(""), rachunek_id: int = Form(...), powod: str = Form("")
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"powód dezaktywacji": powod})
        polecenia.dezaktywuj_rachunek(
            kon.cfg,
            kon.conn,
            rachunek_id,
            kontekst=kon.kontekst(f"strona: dezaktywacja rachunku nr {rachunek_id}"),
            powod=powod.strip(),
        )
        return f"Rachunek nr {rachunek_id} wycofany z użycia (nie usunięty)."

    return uruchom(
        request,
        EKRAN,
        operacja="rachunek_dezaktywuj",
        tytul="Dezaktywacja rachunku",
        token=token_operacji,
        wykonaj=wykonaj,
        odmowa_zwalnia_token=True,
        odswiez=EKRAN.sciezka,
    )
