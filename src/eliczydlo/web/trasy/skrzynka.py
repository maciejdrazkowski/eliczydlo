"""Skrzynka pracy (ekran `skrzynka`): wszystko, co czeka na decyzję.

Jedno wywołanie `klienci.polecenia.pobierz_skrzynke_pracy` (ten sam adapter
co okno) daje pozycje, liczniki kategorii i błędy źródeł; strona filtruje
po kategorii i opisuje stan zdaniami z okna. Pozycje odsyłają do ekranu
naprawy (`CELE_SKRZYNKI`) — tylko wtedy, gdy ekran jest już na stronie i
istnieje dla toru podmiotu; w przeciwnym razie zostaje „czym to zdjąć”
(polecenie wiersza poleceń, `deploy/CLI-NA-SERWERZE.md`).

Pusta skrzynka z błędem źródła NIE jest „spokojem” — strona mówi to wprost
(jak okno), bo to ten sam błąd odczytu zamieniony w „nic nie czeka”.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import decyzje_organu as uslugi_decyzje
from eliczydlo.uslugi import rachunek_vat as uslugi_rachunek_vat
from eliczydlo.uslugi import monitoring as uslugi_monitoring
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.place.zasilki import WARUNEK_ART_22
from eliczydlo.uslugi.skrzynka import KATEGORIE
from eliczydlo.web import operacje
from eliczydlo.web.akcje import plik_po_operacji
from eliczydlo.web.ekrany import (
    Ekran,
    Kolumna,
    KontekstEkranu,
    otworz,
    sciezka_ekranu,
    sprawdz_potwierdzenie,
    strona_ekranu,
)
from eliczydlo.web.okres_miesiaca import nawigacja_okresu
from eliczydlo.web.wynik_strony import widok_wyniku

router = APIRouter()
EKRAN = Ekran(klucz="skrzynka", sciezka="/skrzynka")

#: Rodzaj plakietki wagi pozycji (`PozycjaSkrzynki.waga`).
RODZAJE_WAGI = {"Wysoki": "blad", "Średni": "uwaga", "Niski": "neutralny"}

WSZYSTKIE = "Wszystkie"
BRAK = "—"
_OKRES = re.compile(r"\d{4}-(0[1-9]|1[0-2])")

#: Pisemne potwierdzenia zapisu wpisu przekształcenia i usunięcia zawieszenia. Frazy podaje trasa.
FRAZA_PRZEKSZTALCENIA = "ZAPISZ WPIS PRZEKSZTAŁCENIA"
FRAZA_KOREKTY_PRZEKSZTALCENIA = "KORYGUJ WPIS PRZEKSZTAŁCENIA"
FRAZA_USUNIECIA_ZAWIESZENIA = "USUŃ ZAWIESZENIE"
FRAZA_LIKWIDACJI = "OTWORZ LIKWIDACJE"
KOLUMNY_ZAWIESZEN = (
    Kolumna("nr", "Nr"),
    Kolumna("od", "Od"),
    Kolumna("do", "Do"),
    Kolumna("podstawa", "Podstawa"),
)

#: `PozycjaSkrzynki.cel_nawigacji` (etykieta z warstwy usług) → klucz
#: ekranu z `ekrany_gui`. Lustro `okno_glowne._CELE_SKRZYNKI` (zgodność
#: pilnuje test AST), bo klucze ekranów zna tylko klient.
CELE_SKRZYNKI: dict[str, str] = {
    "Bank": "bank",
    "Centrum systemu": "centrum_diagnostyka",
    "Dokumenty": "dokumenty",
    "DRA i RCA płatnika": "podatki",
    "Korespondencja z urzędem": "korespondencja_urzedu",
    "Rachunki bankowe": "rachunki_bankowe",
    "Faktury sprzedaży": "faktury_sprzedaz",
    "Faktury zakupu": "faktury_zakup",
    "Faktura zaliczkowa i rozliczeniowa": "faktury_zaliczkowe",
    "Historia": "historia",
    "Kartoteka płacowa": "kartoteka_placowa",
    "Osoby i umowy": "kartoteka_placowa",
    "Podatki i deklaracje": "podatki",
    "Podatki lokalne": "podatki_lokalne",
    "Profile podatkowe": "profile_podatkowe",
    "Rozliczenie miesiąca": "zamkniecie_krok7",
    "VAT i JPK": "vat_jpk",
    "Rozliczenie roczne": "rozliczenie_roczne",
    "Księgi rachunkowe": "zamkniecia",
    "Środki trwałe": "srodki_trwale",
    "Ustawienia firmy": "centrum_ustawienia_firmy",
    "Wysyłki": "wysylki_miesiaca",
    "Wypłaty wspólników i z umów": "deklaracje_place",
    "Zamknięcia": "zamkniecia",
}
#: Nadpisania dla ksiąg handlowych (lustro `_CELE_SKRZYNKI_KSIEGI_HANDLOWE`);
#: `None` = cel nie prowadzi nigdzie.
CELE_SKRZYNKI_KSIEGI_HANDLOWE: dict[str, str | None] = {
    "Podatki i deklaracje": "vat_jpk",
    "Rozliczenie roczne": None,
    "Faktura zaliczkowa i rozliczeniowa": "faktury_zaliczkowe",
    "Dziennik": "ksiegi_dziennik",
    "Księgi": "ksiegi_obroty_salda",
    "Podatek CIT": "cit",
    "DRA i RCA płatnika": "dra_rca_platnika",
    "Podatki lokalne": None,
    "Profile podatkowe": None,
}


#: Nadpisania dla spółki cywilnej (lustro `_CELE_SKRZYNKI_SPOLKA_CYWILNA`): prowadzi KPiR,
#: ale PIT-owe ekrany (`Podatki`, `Rozliczenie roczne`) są tylko dla JDG.
CELE_SKRZYNKI_SPOLKA_CYWILNA: dict[str, str | None] = {
    "Podatki i deklaracje": "vat_jpk",
    "Rozliczenie roczne": None,
    "DRA i RCA płatnika": "dra_rca_platnika",
    "Profile podatkowe": None,
}


def klucz_celu(etykieta: str, handlowe: bool, spolka_cywilna: bool) -> str | None:
    if spolka_cywilna and etykieta in CELE_SKRZYNKI_SPOLKA_CYWILNA:
        return CELE_SKRZYNKI_SPOLKA_CYWILNA[etykieta]
    if handlowe and etykieta in CELE_SKRZYNKI_KSIEGI_HANDLOWE:
        return CELE_SKRZYNKI_KSIEGI_HANDLOWE[etykieta]
    return CELE_SKRZYNKI.get(etykieta)


def zdanie_stanu(skrzynka: Any, wybrana: str, widoczne: int) -> str:
    """Zdanie nad listą — te same cztery przypadki co okno."""
    if widoczne:
        if wybrana != WSZYSTKIE:
            return f"{widoczne} z {len(skrzynka.pozycje)} pozycji w kategorii „{wybrana}”."
        return f"{uslugi_skrzynka.liczba_pozycji_czeka(len(skrzynka.pozycje))} na decyzję."
    if skrzynka.pozycje:
        return (
            f"W kategorii „{wybrana}” nie ma dziś nic. W pozostałych kategoriach "
            f"{uslugi_skrzynka.liczba_pozycji_czeka(len(skrzynka.pozycje))} — „{WSZYSTKIE}” pokazuje wszystkie."
        )
    if skrzynka.bledy_zrodel:
        return (
            "Skrzynka jest pusta, ale NIE jest to potwierdzenie spokoju: część źródeł nie policzyła się "
            "(patrz ostrzeżenie wyżej), więc program nie wie, czy coś czeka."
        )
    return f"Nic nie czeka na decyzję w okresie {skrzynka.okres}. Sprawdzono wszystkie źródła i żadne nic nie zgłasza."


def ostrzezenie_zrodel(skrzynka: Any) -> str:
    if not skrzynka.bledy_zrodel:
        return ""
    powody = "; ".join(f"{nazwa}: {powod}" for nazwa, powod in skrzynka.bledy_zrodel)
    ile = len(skrzynka.bledy_zrodel)
    nazwa_ile = "źródło się nie policzyło" if ile == 1 else "źródeł się nie policzyło"
    return (
        f"Lista jest NIEPEŁNA — {ile} {nazwa_ile} ({powody}). To, co widać niżej, jest prawdziwe; "
        "nie widać natomiast tego, co miały wnieść wymienione źródła."
    )


def _widoki_decyzji(decyzje: tuple[uslugi_decyzje.DecyzjaOrganu, ...]) -> list[dict[str, Any]]:
    """Wiersze tabeli rat: jeden wiersz na ratę z własnym tokenem wpłaty. Usunięcie decyzji idzie z jej
    pierwszego wiersza, z tokenem jednorazowym; bez tego powtórne wysłanie formularza po wpłacie
    dostałoby wynik poprzedniej operacji."""
    wiersze: list[dict[str, Any]] = []
    for decyzja in decyzje:
        token_usun = operacje.nowy_token()
        for indeks, rata in enumerate(decyzja.raty):
            wiersze.append(
                {
                    "decyzja_id": decyzja.id,
                    "zobowiazanie": uslugi_decyzje.NAZWY_ZOBOWIAZAN[decyzja.zobowiazanie],
                    "okres": decyzja.okres,
                    "podstawa": decyzja.podstawa,
                    "rata_nr": rata.nr,
                    "termin": rata.termin.isoformat(),
                    "kwota": str(rata.kwota),
                    "zaplacono": str(rata.zaplacono),
                    "pozostalo": str(rata.pozostalo),
                    "oplacona": rata.oplacona,
                    "token_zaplac": operacje.nowy_token(),
                    "token_usun": token_usun if indeks == 0 else None,
                }
            )
    return wiersze


_RODZAJE_WYNIKU_POSTANOWIENIA = {"zgoda": "zgoda", "odmowa": "odmowa"}


def _widoki_wnioskow(wnioski: tuple[uslugi_rachunek_vat.WniosekRachunekVat, ...]) -> list[dict[str, Any]]:
    """Rejestr wniosków z art. 108b: wniosek bez postanowienia ma termin i formularz postanowienia
    z własnym tokenem jednorazowym."""
    return [
        {
            "id": w.id,
            "rachunek_vat": w.rachunek_vat,
            "rachunek_docelowy": w.rachunek_docelowy,
            "kwota": str(w.kwota),
            "data_zlozenia": w.data_zlozenia.isoformat(),
            "termin": w.termin.isoformat(),
            "wynik": _RODZAJE_WYNIKU_POSTANOWIENIA.get(w.wynik or "", "bez postanowienia"),
            "data_postanowienia": "" if w.data_postanowienia is None else w.data_postanowienia.isoformat(),
            "przekazano": "" if w.kwota_przekazana is None else str(w.kwota_przekazana),
            "token_postanowienie": operacje.nowy_token() if w.wynik is None else None,
            "token_usun": operacje.nowy_token(),
        }
        for w in wnioski
    ]


def _widoki_obnizen(obnizenia: tuple[uslugi_rachunek_vat.ObnizenieVat, ...]) -> list[dict[str, Any]]:
    return [
        {
            "okres": o.okres,
            "zobowiazanie": str(o.zobowiazanie),
            "data_zaplaty": o.data_zaplaty.isoformat(),
            "termin": o.termin.isoformat(),
            "dni": o.dni,
            "stopa": str(o.stopa_procent),
            "zrodlo": o.zrodlo_stopy,
            "obnizenie": str(o.obnizenie),
            "nieaktualne": o.nieaktualne,
            "p_51": str(o.p_51_niezgodny),
            "id": o.id,
            "token_usun": operacje.nowy_token(),
        }
        for o in obnizenia
    ]


def _liczba_formularza(tekst: str, nazwa: str) -> int:
    if not tekst.strip().isdigit():
        raise HTTPException(status_code=400, detail=f"{nazwa}: liczba całkowita.")
    return int(tekst)


def _widok_przeksztalcenia(kon: KontekstEkranu) -> dict[str, Any]:
    """Wpis przekształcenia w bazie spółki: data z bazy i skutki. Czysty odczyt; zapis idzie trasa POST."""
    stan = polecenia.pobierz_stan_przeksztalcenia(
        kon.cfg, kon.conn, kontekst=kon.kontekst("skrzynka: stan przekształcenia")
    )
    return {
        "data": stan.data_wpisu.isoformat() if stan.data_wpisu is not None else "",
        "konsekwencje": list(stan.konsekwencje),
        "token": operacje.nowy_token(),
        "token_korekty": operacje.nowy_token(),
        "fraza_korekty": FRAZA_KOREKTY_PRZEKSZTALCENIA,
    }


@router.get(EKRAN.sciezka)
def skrzynka(request: Request) -> Response:
    okres = request.query_params.get("okres", "").strip()
    kategoria = request.query_params.get("kategoria", WSZYSTKIE).strip() or WSZYSTKIE
    if okres and not _OKRES.fullmatch(okres):
        raise HTTPException(status_code=400, detail=f"Zły okres: {okres!r} (oczekiwano RRRR-MM).")
    if kategoria not in (WSZYSTKIE, *KATEGORIE):
        raise HTTPException(status_code=400, detail=f"Nieznana kategoria: {kategoria!r}.")
    with otworz(request, EKRAN) as kon:
        return _strona_skrzynki(request, kon, okres, kategoria)


def _strona_skrzynki(
    request: Request,
    kon: KontekstEkranu,
    okres: str,
    kategoria: str,
    *,
    wynik: dict[str, str] | None = None,
    status: int = 200,
) -> Response:
    """Strona skrzynki dla okresu i kategorii. `wynik` to wynik operacji z POST (`web.wynik_strony`), który zostaje
    na stronie zamiast przekierowania."""
    try:
        dane = polecenia.pobierz_skrzynke_pracy(kon.cfg, kon.conn, okres, kontekst=kon.kontekst("skrzynka"))
    except ValueError as blad:
        raise HTTPException(status_code=400, detail=str(blad)) from blad
    decyzje = polecenia.lista_decyzji_organu(
        kon.cfg, kon.conn, kontekst=kon.kontekst("skrzynka: decyzje organu o ratach")
    )
    wnioski = polecenia.lista_wnioskow_rachunek_vat(
        kon.cfg, kon.conn, kontekst=kon.kontekst("skrzynka: wnioski o środki z rachunku VAT")
    )
    obnizenia = polecenia.lista_obnizen_zobowiazania_vat(
        kon.cfg, kon.conn, kontekst=kon.kontekst("skrzynka: zapłaty z rachunku VAT")
    )
    handlowe = prowadzi_ksiegi_handlowe(kon.cfg)
    spolka_cywilna = uslugi_spolka.jest_spolka_cywilna(kon.cfg)
    przeksztalcenie = _widok_przeksztalcenia(kon) if handlowe else None
    zawieszenia = [
        {
            "nr": str(z.id),
            "od": z.od.isoformat(),
            "do": z.do.isoformat() if z.do else "odwołania",
            "podstawa": z.podstawa,
        }
        for z in polecenia.lista_zawieszen(kon.cfg, kon.conn, kontekst=kon.kontekst("skrzynka: zawieszenia"))
    ]
    pozycje = [p for p in dane.pozycje if kategoria == WSZYSTKIE or p.kategoria == kategoria]
    widoki = []
    for p in pozycje:
        klucz = klucz_celu(p.cel_nawigacji, handlowe, spolka_cywilna) if p.cel_nawigacji else None
        widoki.append(
            {
                "termin": p.termin_tekst or BRAK,
                "tytul": p.tytul,
                "zdanie": p.zdanie,
                "zrodlo": p.zrodlo,
                "kategoria": p.kategoria,
                "waga_napis": p.waga_napis,
                "waga_rodzaj": RODZAJE_WAGI.get(p.waga, "neutralny"),
                "naprawa": p.naprawa,
                "cel": p.cel_nawigacji,
                "cel_adres": sciezka_ekranu(request, klucz, kon.cfg) if klucz else None,
                "potwierdz_id": (
                    p.identyfikator if p.identyfikator.startswith(uslugi_monitoring.PREFIKS_POZYCJI) else None
                ),
                "potwierdz_pkd": p.identyfikator == uslugi_skrzynka.IDENTYFIKATOR_PKD,
            }
        )
    zdarzenia_do_wycofania = [
        {"id": str(wpis_id), "tekst": f"{zdarzenie.rodzaj} z {zdarzenie.data.isoformat()}"}
        for wpis_id, zdarzenie in polecenia.zdarzenia_podmiotu_z_id(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: skrzynka, daty zdarzeń do wycofania")
        )
    ]
    return strona_ekranu(
        request,
        kon,
        "skrzynka/lista.html",
        {
            "wynik": wynik,
            "okres": dane.okres,
            "okres_pole": okres,
            "nawigacja_miesiaca": nawigacja_okresu(dane.okres, {"kategoria": kategoria}, sciezka=EKRAN.sciezka),
            "kategoria": kategoria,
            "liczniki": [{"nazwa": nazwa, "ile": str(ile), "wybrana": nazwa == kategoria} for nazwa, ile in dane.liczniki],
            "ostrzezenie": ostrzezenie_zrodel(dane),
            "zdanie": zdanie_stanu(dane, kategoria, len(pozycje)),
            "pozycje": widoki,
            "decyzje": _widoki_decyzji(decyzje),
            "wnioski_rachunek": _widoki_wnioskow(wnioski),
            "obnizenia_vat": _widoki_obnizen(obnizenia),
            "token_wniosek_dodaj": operacje.nowy_token(),
            "token_obnizenie_dodaj": operacje.nowy_token(),
            "zobowiazania": list(uslugi_decyzje.NAZWY_ZOBOWIAZAN.items()),
            "rodzaje_ulgi": list(uslugi_decyzje.PODSTAWY.items()),
            "token_decyzja_dodaj": operacje.nowy_token(),
            "token_kalendarz": operacje.nowy_token(),
            "token_pkd": operacje.nowy_token(),
            "token_zdarzenie": operacje.nowy_token(),
            "token_wycofanie": operacje.nowy_token(),
            "zdarzenia_do_wycofania": zdarzenia_do_wycofania,
            "token_likwidacja": operacje.nowy_token(),
            "token_zawieszenie": operacje.nowy_token(),
            "token_ogloszenie": operacje.nowy_token(),
            "przeksztalcenie": przeksztalcenie,
            "fraza_przeksztalcenia": FRAZA_PRZEKSZTALCENIA,
            "zawieszenia": zawieszenia,
            "kolumny_zawieszen": KOLUMNY_ZAWIESZEN,
            "opcje_zawieszen": [
                (z["nr"], f"{z['nr']}: od {z['od']} do {z['do']}") for z in zawieszenia
            ],
            "token_usun_zawieszenia": operacje.nowy_token(),
            "token_wznow_zawieszenia": operacje.nowy_token(),
            "fraza_usun_zawieszenia": FRAZA_USUNIECIA_ZAWIESZENIA,
            "kalendarz_od": date(kon.teraz.year, 1, 1).isoformat(),
            "kalendarz_do": date(kon.teraz.year, 12, 31).isoformat(),
            "warunek_art_22": WARUNEK_ART_22,
            "zawieszenie_min_dni": rejestr_regul.liczba_tekst(
                rejestr_regul.ZAWIESZENIE_MINIMALNY_OKRES_DNI, kon.teraz.date()
            ),
            "zawieszenie_maks_miesiecy": rejestr_regul.liczba_tekst(
                rejestr_regul.ZAWIESZENIE_KRS_MAKS_MIESIECY, kon.teraz.date()
            ),
        },
        status=status,
    )


@router.post(f"{EKRAN.sciezka}/kalendarz")
def kalendarz(
    request: Request,
    token_operacji: str = Form(""),
    od: str = Form(""),
    do: str = Form(""),
) -> Response:
    """Zapisuje i pobiera plik .ics z terminami podmiotu za okres — TA
    SAMA funkcja co CLI `rozliczenie kalendarz` i okno (`klienci.polecenia
    .zapisz_kalendarz`). Plik powstaje w dokumentach bieżącego roku, kolejny
    eksport tego samego okresu go nadpisuje; program niczego nie wysyła.
    Odmowa (zły napis daty, `od` po `do`) to strona z komunikatem i kod 409,
    nie pobranie."""

    def wykonaj(kon: KontekstEkranu) -> Path:
        wynik = polecenia.zapisz_kalendarz(
            kon.cfg, kon.conn, od, do, kontekst=kon.kontekst("strona: eksport kalendarza terminów")
        )
        return wynik.sciezka

    return plik_po_operacji(
        request,
        EKRAN,
        tytul="Eksport kalendarza",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )


def _odpowiedz_obnizenia(
    request: Request, kon: KontekstEkranu, wynik: dict[str, Any], stan: operacje.StanOperacji, *, tytul: str, zawsze: bool
) -> Response:
    """Wynik zapisu albo usunięcia obniżenia z art. 108d. 303 na skrzynkę gubi tekst, więc program zostawia go na stronie,
    gdy ma coś do powiedzenia ponad potwierdzenie: zdanie o korekcie deklaracji po przyjętym JPK (`uwaga`) albo, przy
    `zawsze`, przypomnienie o ponownym wygenerowaniu JPK z P_67, które idzie przy każdym usunięciu. Bez tego 303."""
    if "blad" in wynik:
        raise HTTPException(status_code=409, detail=str(wynik["blad"]))
    uwaga = str(wynik.get("uwaga", ""))
    if not uwaga and not zawsze:
        return RedirectResponse(EKRAN.sciezka, status_code=303)
    tekst = " ".join(czesc for czesc in (str(wynik["tekst"]), uwaga) if czesc)
    opis, kod = widok_wyniku({"tekst": tekst}, stan, tytul)
    return _strona_skrzynki(request, kon, "", WSZYSTKIE, wynik=opis, status=kod)


def _przekierowanie_albo_409(wynik: dict[str, Any]) -> Response:
    """Sukces wraca na skrzynkę (303). Odmowa, także ta zapisana pod tokenem
    z poprzedniej próby, to 409 z komunikatem."""
    if "blad" in wynik:
        raise HTTPException(status_code=409, detail=str(wynik["blad"]))
    return RedirectResponse(EKRAN.sciezka, status_code=303)


@router.post(f"{EKRAN.sciezka}/pkd")
def pkd_potwierdz(request: Request, token_operacji: str = Form("")) -> Response:
    """Potwierdza kod PKD 2025 z konfiguracji: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.potwierdz_pkd`). Bez kodu w konfiguracji to 409, a token
    zostaje do ponowienia, bo odmowa nic nie zapisała."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            potwierdzenie = polecenia.potwierdz_pkd(
                kon.cfg, kon.conn, kontekst=kon.kontekst("strona: potwierdzenie kodu PKD 2025")
            )
            return {"tekst": f"Kod PKD {potwierdzenie.pkd} potwierdzony."}

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_potwierdz_pkd", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/rachunek/wniosek/dodaj")
def rachunek_wniosek_dodaj(
    request: Request,
    token_operacji: str = Form(""),
    rachunek_vat: str = Form(""),
    na_rachunek: str = Form(""),
    kwota: str = Form(""),
    data_zlozenia: str = Form(""),
) -> Response:
    """Zapisuje wniosek o przekazanie środków z rachunku VAT (art. 108b): TA SAMA usługa co okno i CLI
    (`klienci.polecenia.dodaj_wniosek_rachunek_vat`). Odmowa usługi to 409 bez zapisu i zwolnienie tokenu."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            nowy = polecenia.dodaj_wniosek_rachunek_vat(
                kon.cfg,
                kon.conn,
                rachunek_vat=rachunek_vat,
                rachunek_docelowy=na_rachunek,
                kwota=kwota,
                data_zlozenia=data_zlozenia,
                kontekst=kon.kontekst("strona: wniosek o przekazanie środków z rachunku VAT"),
            )
            return {"tekst": f"Zapisano wniosek nr {nowy}."}

        odpowiedz, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_rachunek_wniosek_dodaj", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(odpowiedz)


@router.post(f"{EKRAN.sciezka}/rachunek/wniosek/postanowienie")
def rachunek_wniosek_postanowienie(
    request: Request,
    token_operacji: str = Form(""),
    wniosek_id: str = Form(""),
    data_postanowienia: str = Form(""),
    wynik_postanowienia: str = Form(""),
    kwota_przekazana: str = Form(""),
) -> Response:
    """Zapisuje postanowienie naczelnika (zgoda) albo decyzję odmowną z dokumentu: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.zapisz_postanowienie_rachunek_vat`). Ponowne postanowienie to 409 bez zapisu."""
    operacje.sprawdz_token(token_operacji)
    numer = _liczba_formularza(wniosek_id, "Numer wniosku")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.zapisz_postanowienie_rachunek_vat(
                kon.cfg,
                kon.conn,
                numer,
                data_postanowienia=data_postanowienia,
                wynik=wynik_postanowienia,
                kwota_przekazana=kwota_przekazana.strip() or None,
                kontekst=kon.kontekst("strona: postanowienie o przekazaniu środków z rachunku VAT"),
            )
            return {"tekst": f"Zapisano postanowienie do wniosku nr {numer}."}

        odpowiedz, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_rachunek_postanowienie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(odpowiedz)


@router.post(f"{EKRAN.sciezka}/rachunek/obnizenie/dodaj")
def rachunek_obnizenie_dodaj(
    request: Request,
    token_operacji: str = Form(""),
    okres_vat: str = Form(""),
    zobowiazanie: str = Form(""),
    data_zaplaty: str = Form(""),
    stopa_procent: str = Form(""),
    zrodlo_stopy: str = Form(""),
    w_calosci_z_rachunku_vat: str = Form(""),
) -> Response:
    """Zapisuje zapłatę podatku z rachunku VAT przed terminem i liczy obniżenie (art. 108d): TA SAMA usługa co
    okno i CLI (`klienci.polecenia.dodaj_obnizenie_zobowiazania_vat`). Termin liczy program z okresu."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            nowy = polecenia.dodaj_obnizenie_zobowiazania_vat(
                kon.cfg,
                kon.conn,
                okres=okres_vat,
                zobowiazanie=zobowiazanie,
                data_zaplaty=data_zaplaty,
                stopa_procent=stopa_procent,
                zrodlo_stopy=zrodlo_stopy,
                w_calosci_z_rachunku_vat=w_calosci_z_rachunku_vat == "tak",
                kontekst=kon.kontekst("strona: zapłata z rachunku VAT przed terminem"),
            )
            return {"tekst": f"Zapisano zapłatę z rachunku VAT nr {nowy.id} (okres {okres_vat}).", "uwaga": nowy.uwaga}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "skrzynka_rachunek_obnizenie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        return _odpowiedz_obnizenia(
            request, kon, wynik, stan, tytul="Zapłata z rachunku VAT", zawsze=False
        )


@router.post(f"{EKRAN.sciezka}/rachunek/obnizenie/usun")
def rachunek_obnizenie_usun(
    request: Request,
    token_operacji: str = Form(""),
    obnizenie_id: str = Form(""),
) -> Response:
    """Usuwa błędny wpis obniżenia (art. 108d): TA SAMA usługa co okno i CLI
    (`klienci.polecenia.usun_obnizenie_zobowiazania_vat`)."""
    if not obnizenie_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator wpisu obniżenia.")
    identyfikator = int(obnizenie_id)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            uwaga = polecenia.usun_obnizenie_zobowiazania_vat(
                kon.cfg,
                kon.conn,
                obnizenie_id=identyfikator,
                kontekst=kon.kontekst("strona: usunięcie wpisu obniżenia z rachunku VAT"),
            )
            return {
                "tekst": f"Usunięto wpis obniżenia nr {identyfikator}. Plik JPK z P_67 za ten okres trzeba wygenerować ponownie.",
                "uwaga": uwaga,
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust, "skrzynka_rachunek_obnizenie_usun", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        return _odpowiedz_obnizenia(request, kon, wynik, stan, tytul="Usunięcie wpisu obniżenia", zawsze=True)


@router.post(f"{EKRAN.sciezka}/rachunek/wniosek/usun")
def rachunek_wniosek_usun(
    request: Request,
    token_operacji: str = Form(""),
    wniosek_id: str = Form(""),
    potwierdzam_nie_rachunek_vat: str = Form(""),
) -> Response:
    """Usuwa wniosek o przekazanie środków z rachunku VAT: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.usun_wniosek_rachunek_vat`). Odmowa usługi to 409 bez zapisu i zwolnienie tokenu."""
    if not wniosek_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator wniosku.")
    identyfikator = int(wniosek_id)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.usun_wniosek_rachunek_vat(
                kon.cfg,
                kon.conn,
                wniosek_id=identyfikator,
                potwierdzam_nie_rachunek_vat=potwierdzam_nie_rachunek_vat == "tak",
                kontekst=kon.kontekst("strona: usunięcie wniosku o rachunek VAT"),
            )
            return {"tekst": f"Usunięto wniosek o rachunek VAT nr {identyfikator}."}

        odpowiedz, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_rachunek_wniosek_usun", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(odpowiedz)


@router.post(f"{EKRAN.sciezka}/zdarzenie")
def zdarzenie_dodaj(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    data: str = Form(""),
    forma: str = Form(""),
    kapital: str = Form(""),
    udzial: str = Form(""),
    oplaty: str = Form(""),
    bilans: str = Form(""),
) -> Response:
    """Wpisuje datę zdarzenia podmiotu: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.zapisz_zdarzenie_podmiotu`). Zły napis daty to 400,
    odmowa przepisu (kapitał, brak danej, zły dzień bilansowy) to 409 bez wpisu."""
    operacje.sprawdz_token(token_operacji)
    try:
        data_zdarzenia = date.fromisoformat(data)
    except ValueError as blad:
        raise HTTPException(status_code=400, detail="Data musi mieć postać RRRR-MM-DD.") from blad
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            zdarzenie = polecenia.zapisz_zdarzenie_podmiotu(
                kon.cfg,
                kon.conn,
                rodzaj=rodzaj,
                data=data_zdarzenia,
                kontekst=kon.kontekst("strona: zdarzenie podmiotu"),
                forma=forma,
                kapital=kapital,
                udzial=udzial,
                oplaty=oplaty,
                bilans_tekst=bilans,
            )
            return {"tekst": f"Zapisano zdarzenie {zdarzenie.rodzaj} z dnia {zdarzenie.data.isoformat()}."}

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_zdarzenie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/zdarzenie/wycofanie")
def zdarzenie_wycofaj(
    request: Request,
    token_operacji: str = Form(""),
    wpis: str = Form(""),
) -> Response:
    """Wycofuje zapisaną datę zdarzenia podmiotu: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.wycofaj_zdarzenie`). Numer, który nie jest liczbą, to 400; odmowa
    (nie ma takiego zdarzenia, już wycofane) to 409 bez wpisu."""
    operacje.sprawdz_token(token_operacji)
    if not wpis.strip().isdigit():
        raise HTTPException(status_code=400, detail="Numer zdarzenia musi być liczbą.")
    wpis_id = int(wpis)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.wycofaj_zdarzenie(
                kon.cfg,
                kon.conn,
                wpis_id=wpis_id,
                kontekst=kon.kontekst("strona: wycofanie zdarzenia podmiotu"),
            )
            return {"tekst": f"Zdarzenie nr {wpis_id} wycofane."}

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_zdarzenie_wycofanie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/likwidacja")
def likwidacja_otworz(
    request: Request,
    token_operacji: str = Form(""),
    data: str = Form(""),
    podstawa: str = Form(""),
    koniec_roku: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Otwiera likwidację spółki: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.otworz_likwidacje`). Pole `koniec_roku` (koniec przyjętego roku) idzie tylko wtedy,
    gdy program o niego poprosi. Zły napis daty to 400, odmowa przepisu
    (okres, zapisy po dniu przed otwarciem, druga likwidacja, brak końca roku) to 409 bez zapisu i zwalnia
    token, żeby poprawiony formularz mógł wykonać się ponownie. Otwarcie zamyka okres obrotowy
    nieodwracalnie, więc wymaga pisemnego potwierdzenia z datą: brak albo zły napis to 400 bez zapisu."""
    operacje.sprawdz_token(token_operacji)
    try:
        date.fromisoformat(data)
    except ValueError as blad:
        raise HTTPException(status_code=400, detail="Data musi mieć postać RRRR-MM-DD.") from blad
    sprawdz_potwierdzenie(potwierdzenie, f"{FRAZA_LIKWIDACJI} {data}")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.otworz_likwidacje(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: otwarcie likwidacji"),
                data_tekst=data,
                podstawa=podstawa,
                koniec_roku_tekst=koniec_roku.strip() or None,
            )
            return {"tekst": f"Otwarto likwidację od dnia {data}."}

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_likwidacja", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/likwidacja/ogloszenie")
def likwidacja_ogloszenie(
    request: Request,
    token_operacji: str = Form(""),
    data: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Wpisuje datę ogłoszenia o otwarciu likwidacji: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.wpisz_ogloszenie_likwidacji`). Zły napis daty to 400, brak potwierdzenia
    (pole wyboru na formularzu) to 400 bez zapisu, odmowa przepisu (brak otwarcia, druga data, data
    przed otwarciem, z przyszłości) to 409 bez zapisu.
    Token jednorazowy: powtórka tego samego POST nie zapisuje drugi raz."""
    operacje.sprawdz_token(token_operacji)
    try:
        date.fromisoformat(data)
    except ValueError as blad:
        raise HTTPException(status_code=400, detail="Data musi mieć postać RRRR-MM-DD.") from blad
    if potwierdzenie != "tak":
        raise HTTPException(
            status_code=400,
            detail="Potwierdź datę ogłoszenia polem wyboru. Bez potwierdzenia nic nie zapisano.",
        )
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.wpisz_ogloszenie_likwidacji(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: ogłoszenie o otwarciu likwidacji"),
                data_tekst=data,
            )
            return {
                "tekst": (
                    f"Zapisano ogłoszenie z dnia {wynik.data_ogloszenia.isoformat()}. "
                    f"Podział majątku najwcześniej {wynik.podzial_najwczesniej.isoformat()}."
                )
            }

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_ogloszenie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/zawieszenie")
def zawieszenie_dodaj(
    request: Request,
    token_operacji: str = Form(""),
    od: str = Form(""),
    do: str = Form(""),
    podstawa: str = Form(""),
    urlopy: str = Form(""),
) -> Response:
    """Wpisuje zawieszenie działalności: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.zapisz_zawieszenie`). Spółka wpisuje je do KRS z datą końca,
    jednoosobowa działalność do CEIDG. Zły napis daty to 400, odmowa przepisu (brak końca
    w KRS, 30 dni, 24 miesiące, nakładanie, pracownik) to 409 bez wpisu i zwalnia token."""
    operacje.sprawdz_token(token_operacji)
    for nazwa, tekst in (("Od", od), ("Do", do)):
        if tekst.strip():
            try:
                date.fromisoformat(tekst.strip())
            except ValueError as blad:
                raise HTTPException(
                    status_code=400, detail=f"Zła data w polu „{nazwa}”: {tekst!r} (oczekiwano RRRR-MM-DD)."
                ) from blad
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.zapisz_zawieszenie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zawieszenie działalności od {od.strip()}"),
                od_tekst=od,
                do_tekst=do,
                podstawa=podstawa,
                urlopy_tekst=urlopy,
            )
            return {"tekst": f"Zapisano zawieszenie od dnia {od.strip()}."}

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_zawieszenie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/przeksztalcenie/data")
def przeksztalcenie_data(
    request: Request,
    token_operacji: str = Form(""),
    data: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Wpisuje datę wpisu spółki do KRS: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.zapisz_przeksztalcenia`). Brak potwierdzenia albo zła data to 400 przed
    zapisem; druga data to 409 bez wpisu i zwalnia token."""
    operacje.sprawdz_token(token_operacji)
    sprawdz_potwierdzenie(potwierdzenie, FRAZA_PRZEKSZTALCENIA)
    try:
        wpis = date.fromisoformat(data.strip())
    except ValueError as blad:
        raise HTTPException(status_code=400, detail="Data wpisu do KRS w zapisie RRRR-MM-DD.") from blad
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.zapisz_przeksztalcenia(
                kon.cfg,
                kon.conn,
                wpis,
                kontekst=kon.kontekst(f"strona: wpis przekształcenia {wpis.isoformat()}"),
            )
            return {
                "tekst": f"Zapisano wpis przekształcenia {wynik.data_wpisu.isoformat()}. "
                + " ".join(wynik.konsekwencje)
            }

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_przeksztalcenie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/przeksztalcenie/korekta")
def przeksztalcenie_korekta(
    request: Request,
    token_operacji: str = Form(""),
    data: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Poprawia datę wpisu spółki do KRS: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.korekta_przeksztalcenia`). Brak frazy albo zła data to 400 przed zmianą; odmowa
    usługi zwalnia token, jak przy zapisie."""
    operacje.sprawdz_token(token_operacji)
    sprawdz_potwierdzenie(potwierdzenie, FRAZA_KOREKTY_PRZEKSZTALCENIA)
    try:
        nowa = date.fromisoformat(data.strip())
    except ValueError as blad:
        raise HTTPException(status_code=400, detail="Data wpisu do KRS w zapisie RRRR-MM-DD.") from blad
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.korekta_przeksztalcenia(
                kon.cfg,
                kon.conn,
                nowa,
                kontekst=kon.kontekst(f"strona: korekta wpisu przekształcenia na {nowa.isoformat()}"),
            )
            return {
                "tekst": f"Poprawiono wpis przekształcenia z {wynik.data_poprzednia.isoformat()} "
                f"na {wynik.data_wpisu.isoformat()}. " + " ".join(wynik.konsekwencje)
            }

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_przeksztalcenie_korekta", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/zawieszenie/usun")
def zawieszenie_usun(
    request: Request,
    token_operacji: str = Form(""),
    zawieszenie_id: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Usuwa błędnie wpisany okres zawieszenia: TA SAMA usługa co okno i CLI
    (`klienci.polecenia.usun_zawieszenie`). Brak potwierdzenia albo zły numer to 400 przed zapisem;
    okres, którego już nie ma, to 409 bez zmiany i zwalnia token."""
    operacje.sprawdz_token(token_operacji)
    sprawdz_potwierdzenie(potwierdzenie, FRAZA_USUNIECIA_ZAWIESZENIA)
    numer = _liczba_formularza(zawieszenie_id, "Numer okresu zawieszenia")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.usun_zawieszenie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: usunięcie zawieszenia nr {numer}"),
                zawieszenie_id=numer,
            )
            return {"tekst": f"Usunięto zawieszenie nr {numer}."}

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_usun_zawieszenie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/zawieszenie/wznow")
def zawieszenie_wznow(
    request: Request,
    token_operacji: str = Form(""),
    zawieszenie_id: str = Form(""),
    data_wznowienia: str = Form(""),
) -> Response:
    """Wznawia działalność w zawieszeniu: TA SAMĄ usługą co okno i CLI (`klienci.polecenia.wznow_zawieszenie`).
    Zły numer to 400 przed zapisem; odmowa usługi (wznowienie poza okresem, za krótki okres, zła data) to
    409 bez zmiany i zwalnia token."""
    operacje.sprawdz_token(token_operacji)
    numer = _liczba_formularza(zawieszenie_id, "Numer okresu zawieszenia")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.wznow_zawieszenie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: wznowienie zawieszenia nr {numer}"),
                zawieszenie_id=numer,
                data_wznowienia_tekst=data_wznowienia,
            )
            return {"tekst": f"Wznowiono działalność w zawieszeniu nr {numer} od {data_wznowienia.strip()}."}

        wynik, _stan = operacje.jednorazowo(
            kon.ust,
            "skrzynka_wznow_zawieszenie",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/monitoring")
def monitoring_potwierdz(request: Request, identyfikator: str = Form("")) -> Response:
    """Potwierdza przegląd pozycji kalendarza publikacji — TA SAMA usługa co
    okno i CLI (`klienci.polecenia.potwierdz_monitoring`). Pozycja, której już nie
    ma w skrzynce (potwierdzona albo rok bez okna), to 409 z komunikatem, nie zapis."""
    with otworz(request, EKRAN) as kon:
        try:
            polecenia.potwierdz_monitoring(
                kon.cfg,
                kon.conn,
                identyfikator,
                kontekst=kon.kontekst("strona: potwierdzenie przeglądu kalendarza"),
            )
        except NieprawidloweDaneError as blad:
            raise HTTPException(status_code=409, detail=str(blad)) from blad
    return RedirectResponse(EKRAN.sciezka, status_code=303)


@router.post(f"{EKRAN.sciezka}/decyzje/dodaj")
def decyzja_dodaj(
    request: Request,
    token_operacji: str = Form(""),
    zobowiazanie: str = Form(""),
    okres_decyzji: str = Form(""),
    rodzaj: str = Form(""),
    data_decyzji: str = Form(""),
    doreczono: str = Form(""),
    kwota: str = Form(""),
    raty: str = Form(""),
    oplata_prolongacyjna: str = Form(""),
    uwagi: str = Form(""),
) -> Response:
    """Zapisuje decyzję organu z ratami: TA SAMA usługa co okno i CLI (`klienci.polecenia.dodaj_decyzje_organu`).
    Każda rata to wiersz `RRRR-MM-DD:kwota`. Odmowa usługi (zły termin, suma rat różna od kwoty, brak
    zobowiązania) to 409 bez zapisu i zwolnienie tokenu, żeby poprawiony formularz wysłał się ponownie."""
    operacje.sprawdz_token(token_operacji)
    lista_rat = [wiersz.strip() for wiersz in raty.splitlines() if wiersz.strip()]
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            nowa = polecenia.dodaj_decyzje_organu(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: decyzja organu o ratach"),
                zobowiazanie=zobowiazanie,
                okres=okres_decyzji,
                rodzaj=rodzaj,
                data_decyzji=data_decyzji,
                doreczono=doreczono.strip() or None,
                kwota=kwota,
                raty=lista_rat,
                oplata_prolongacyjna=oplata_prolongacyjna.strip() or None,
                uwagi=uwagi.strip() or None,
            )
            return {"tekst": f"Zapisano decyzję nr {nowa}."}

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_decyzja_dodaj", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/decyzje/zaplac")
def decyzja_zaplac(
    request: Request,
    token_operacji: str = Form(""),
    decyzja_id: str = Form(""),
    rata_nr: str = Form(""),
    data_wplaty: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    """Wpłata jednej raty: TA SAMA usługa co okno i CLI (`klienci.polecenia.zaplac_rate_decyzji`).
    Nadpłata raty to odmowa 409 bez wpisu."""
    operacje.sprawdz_token(token_operacji)
    numer_decyzji = _liczba_formularza(decyzja_id, "Numer decyzji")
    numer_raty = _liczba_formularza(rata_nr, "Numer raty")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.zaplac_rate_decyzji(
                kon.cfg,
                kon.conn,
                numer_decyzji,
                numer_raty,
                data_wplaty=data_wplaty,
                kwota=kwota,
                kontekst=kon.kontekst("strona: wpłata raty decyzji organu"),
            )
            return {"tekst": f"Zapisano wpłatę raty nr {numer_raty} decyzji nr {numer_decyzji}."}

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_decyzja_zaplac", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)


@router.post(f"{EKRAN.sciezka}/decyzje/usun")
def decyzja_usun(request: Request, token_operacji: str = Form(""), decyzja_id: str = Form("")) -> Response:
    """Usuwa decyzję wpisaną błędnie: TA SAMA usługa co okno i CLI (`klienci.polecenia.usun_decyzje_organu`)."""
    operacje.sprawdz_token(token_operacji)
    numer = _liczba_formularza(decyzja_id, "Numer decyzji")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.usun_decyzje_organu(
                kon.cfg,
                kon.conn,
                numer,
                kontekst=kon.kontekst("strona: usunięcie decyzji organu"),
            )
            return {"tekst": f"Usunięto decyzję nr {numer}."}

        wynik, _stan = operacje.jednorazowo(
            kon.ust, "skrzynka_decyzja_usun", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _przekierowanie_albo_409(wynik)
