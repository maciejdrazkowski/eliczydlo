"""Ekran „Podatki” (tor KPiR) na stronie.

Odpowiednik `gui/screens/podatki.py`: zaliczka PIT-36L narastająco,
płatności (kwota do przelewu, mikrorachunek), składka zdrowotna z
wyliczeniem i źródłami reguł, ewidencja wpłat (zapis i usunięcie wpłaty),
PIT-36L roczny i trzy wydruki do pobrania. Liczby to wynik tych samych
funkcji adaptera co okno i CLI `podatki …`; strona niczego nie liczy.

Wydruki (`zapisz_wydruk_zaliczki`, `zapisz_wydruk_pit36l`,
`zapisz_wydruk_skladki`) zapisują plik tam, gdzie zapisuje go CLI
, i oddają go jako załącznik: bajty
odpowiedzi to bajty pliku z CLI. Nie dotykają bazy ani urzędu; do
urzędu/ZUS dokument zanosi właściciel, więc operacja nie jest
nieodwracalna i wystarcza jej token operacji (powtórny POST przepisuje
ten sam plik tą samą treścią).

Ekran dotyczy wyłącznie toru KPiR (`ekrany_gui`: `TOR_KPIR`); dla ksiąg
handlowych `otworz` odpowiada 404 i pozycji nie ma w menu.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from functools import partial
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import kolejka
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, lata_do_wyboru, otworz, rok_z_napisu, strona_ekranu
from eliczydlo.web.formaty import (

    ODMOWY_DOMENOWE,
    WALUTA,
    kwota,
    kwota_do_przelewu,
    kwota_lub_tekst,
    opis_odmowy,
)
from eliczydlo.web.okres_miesiaca import (

    nawigacja_okresu,
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    odpowiedz_wyniku,
    okres_ekranu,
    okres_z_napisu,
    wykonaj_lub_409,
)
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.web.podsumowania_zadan import NIE_JEST_ZLOZENIEM
from eliczydlo.web.trasy.zadania import fragment_zadania
from eliczydlo.web.wgrywanie import wczytaj_plik

router = APIRouter()
EKRAN = Ekran(klucz="podatki", sciezka="/podatki", pokrywa=("dialogi_dra_rca",))

# Skąd strona bierze kwotę autoryzującą:
#: proces strony nie ma sieci, więc wysyłkę wykonuje worker z
#: kolejki, a kolejka zapisuje parametry w bazie i w dzienniku zdarzeń. Kwota
#: nie może tam trafić, więc formularz jej nie ma: worker czyta ją z
#: konfiguracji serwera (`polecenia.wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji`).
KWOTA_Z_KONFIGURACJI = (
    "Kwotę autoryzującą (przychód z zeznania za rok {rok_kwoty}) wysyłka ze strony bierze z "
    "config.toml [jpk] kwota_przychodu_{rok_kwoty}, tej samej co przy JPK. Strona jej nie przyjmuje "
    "i nie pokazuje. Brak klucza zatrzyma zadanie z nazwą klucza, zanim cokolwiek zostanie wysłane."
)

#: Rozszerzenie pliku zeznania przyjmowanego z przeglądarki.
_ROZSZERZENIA_ZEZNANIA = {".xml"}

#: Zakładki ekranu: (klucz w `?karta=`, etykieta). Wszystkie sekcje są na stronie,
#: nieaktywne mają atrybut `hidden`; zakładka to zwykły odsyłacz (działa bez JS).
KARTY = (("zaliczki", "Zaliczki"), ("skladka", "Składka zdrowotna"), ("progi", "Progi i terminy"), ("roczne", "Roczne"))
KARTA_DOMYSLNA = "zaliczki"
KOLUMNY_PLATNOSCI = (
    Kolumna("nazwa", "Zobowiązanie"),
    Kolumna("kwota", "Kwota", liczba=True),
    Kolumna("wplacono", "Wpłacono", liczba=True),
    Kolumna("do_zaplaty", "Do zapłaty", liczba=True),
    Kolumna("termin", "Termin płatności"),
    Kolumna("status", "Status"),
    Kolumna("odbiorca", "Odbiorca"),
    Kolumna("rachunek", "Rachunek"),
)
KOLUMNY_MIESIECY_SKLADKI = (
    Kolumna("miesiac", "Miesiąc"),
    Kolumna("podstawa", "Podstawa wymiaru", liczba=True),
    Kolumna("stopa", "Stopa"),
    Kolumna("nalezna", "Składka należna", liczba=True),
    Kolumna("wplacono", "Wpłacono", liczba=True),
    Kolumna("do_zaplaty", "Do zapłaty", liczba=True),
    Kolumna("termin", "Termin płatności"),
    Kolumna("status", "Status"),
)


def _widok_zaliczki(dane: Any) -> dict[str, Any]:
    w = dane.wynik
    return {
        "pary": [
            ("Przychód narastająco", kwota(w.przychod_narastajaco)),
            ("Koszty narastająco", kwota(w.koszty_narastajaco)),
            ("Dochód narastająco", kwota(w.dochod_narastajaco)),
            ("Składka zdrowotna za miesiąc", kwota(w.skladka_zdrowotna)),
            ("Składka zdrowotna narastająco", kwota(w.skladka_zdrowotna_narastajaco)),
            ("Odliczenie składki zdrowotnej", kwota(dane.odliczenie_skladki_zdrowotnej)),
            ("Zaliczka narastająco", kwota(w.zaliczka_narastajaco)),
            ("Zaliczka należna za poprzednie miesiące", kwota(w.zaliczki_nalezne_wczesniej)),
        ],
        "do_zaplaty": f"{kwota_do_przelewu(w.zaliczka_biezaca)} {WALUTA}",
        "skladki_spoleczne": dane.skladki_spoleczne_wyjasnienie,
        "zastrzezenie_skladka": dane.zastrzezenie_skladka_zdrowotna,
        "zastrzezenie_zaliczki": dane.zastrzezenie_zaliczki,
        "mikrorachunek": (
            "Wpłata: przelew na mikrorachunek podatkowy (generowany na podatki.gov.pl "
            f"z NIP {dane.mikrorachunek_nip}) — bez żadnej deklaracji (PIT-5/PIT-5L "
            "zniesione w 2007 r.). Jeśli kwota do zapłaty wynosi 0 zł — nie wpłacasz i "
            "nie informujesz urzędu."
        ),
        "dra": (
            f"Dane do DRA (ePłatnik PUE ZUS): składka zdrowotna za {w.miesiac} to "
            f"{kwota_do_przelewu(w.skladka_zdrowotna)} {WALUTA}, liczona od dochodu miesiąca "
            f"poprzedzającego — {w.miesiac_podstawy_skladki}: "
            f"{kwota_do_przelewu(w.dochod_podstawy_skladki)} {WALUTA} (art. 81 ust. 2c ustawy o "
            f"świadczeniach opieki zdrowotnej). Kod tytułu ubezpieczenia: "
            f"{dane.kod_tytulu_ubezpieczenia_dra}."
        ),
    }


def _widok_platnosci(dane: Any) -> dict[str, Any]:
    return {
        "do_zaplaty_razem": kwota_lub_tekst(dane.do_zaplaty_razem_dec, dane.do_zaplaty_razem),
        "po_terminie_razem": kwota_lub_tekst(dane.po_terminie_razem_dec, dane.po_terminie_razem),
        "uzgodnione": dane.liczba_uzgodnionych_w_banku,
        "wiersze": [
            {
                "nazwa": z.nazwa,
                "kwota": kwota_lub_tekst(z.kwota_dec, z.kwota),
                "wplacono": kwota_lub_tekst(z.wplacono_dec, z.wplacono),
                "do_zaplaty": kwota_lub_tekst(z.do_zaplaty_dec, z.do_zaplaty),
                "termin": z.termin_platnosci,
                "status": z.status,
                "odbiorca": z.odbiorca,
                "rachunek": z.instrukcja_rachunku,
            }
            for z in dane.zobowiazania
        ],
    }


def _reguly(kon: KontekstEkranu, klucz: str, miesiac: str) -> Any:
    return polecenia.pobierz_regule_obowiazujaca(
        kon.cfg, kon.conn, klucz, miesiac, kontekst=kon.kontekst("podatki: źródła reguły")
    )


def _widok_skladki(kon: KontekstEkranu, dane: Any, miesiac: str) -> dict[str, Any]:
    rubryki = []
    for r in dane.wyliczenie:
        zrodla: list[dict[str, str]] = []
        if r.klucz:
            reguly, _ = odczyt_lub_odmowa(partial(_reguly, kon, r.klucz, miesiac))
            zrodla = [{"zrodlo": g.zrodlo, "okres": g.opis_okresu} for g in (reguly or ())]
        rubryki.append({"etykieta": r.etykieta, "wartosc": kwota_lub_tekst(r.wartosc_dec, r.wartosc), "zrodlo": r.zrodlo, "reguly": zrodla})
    return {
        "do_zaplaty": (
            dane.skladka_do_zaplaty
            if dane.skladka_do_zaplaty_dec is None
            else f"{kwota_do_przelewu(dane.skladka_do_zaplaty_dec)} {WALUTA}"
        ),
        "termin": dane.termin_platnosci,
        "status": dane.status_z_flaga,
        "rubryki": rubryki,
        "dra": (
            f"Dane do DRA (ePłatnik PUE ZUS): okres {dane.dra_okres}, termin złożenia "
            f"{dane.dra_termin_zlozenia}, kod tytułu ubezpieczenia {dane.kod_tytulu_ubezpieczenia_dra}."
        ),
        "miesiace": [
            {
                "miesiac": m.miesiac,
                "podstawa": kwota_lub_tekst(m.podstawa_wymiaru_dec, m.podstawa_wymiaru),
                "stopa": m.stopa,
                "nalezna": kwota_lub_tekst(m.skladka_nalezna_dec, m.skladka_nalezna),
                "wplacono": kwota_lub_tekst(m.wplacono_dec, m.wplacono),
                "do_zaplaty": kwota_lub_tekst(m.do_zaplaty_dec, m.do_zaplaty),
                "termin": m.termin_platnosci,
                "status": m.status_z_flaga,
            }
            for m in dane.miesiace
        ],
    }


def _widok_pit36l(dane: Any) -> dict[str, Any]:
    return {
        "pary": [
            ("Przychód roczny", kwota(dane.przychod_roczny)),
            ("Koszty roczne", kwota(dane.koszty_roczne)),
            ("Remanent początkowy", kwota(dane.remanent_poczatkowy)),
            ("Remanent końcowy", kwota(dane.remanent_koncowy)),
            ("Korekta remanentowa", kwota(dane.korekta_remanentowa)),
            ("Dochód roczny", kwota(dane.dochod_roczny)),
            ("Składka zdrowotna roczna", kwota(dane.skladka_zdrowotna_roczna)),
            ("Podstawa przed odliczeniem straty", kwota(dane.podstawa_przed_strata)),
            ("Strata z lat ubiegłych odliczona", kwota(dane.strata_odliczona)),
            ("Podstawa opodatkowania", kwota(dane.podstawa_opodatkowania)),
            ("Podatek należny roczny", kwota(dane.podatek_nalezny_roczny)),
            ("Zaliczki należne rocznie", kwota(dane.zaliczki_nalezne_rocznie)),
            ("Zaliczki zapłacone rocznie", kwota(dane.zaliczki_zaplacone_rocznie)),
            ("Składka zdrowotna zapłacona w roku", kwota(dane.skladka_zdrowotna_zaplacona_w_roku)),
        ],
        "rozliczenie": f"{dane.kierunek_rozliczenia}: {kwota(dane.kwota_rozliczenia)}",
    }


def _widok_wplat(dane: Any) -> dict[str, Any]:
    return {
        "rodzaje": [(kod, nazwa) for kod, nazwa in dane.rodzaje],
        "podsumowanie": dane.podsumowanie,
        "wiersze": [
            {
                "id": str(w.id),
                "data": w.data_wplaty,
                "okres": w.okres,
                "kwota": kwota_lub_tekst(w.kwota_dec, w.kwota),
                "rodzaj": w.rodzaj_nazwa,
                "uwagi": w.uwagi,
                "token": operacje.nowy_token(),
            }
            for w in dane.pozycje
        ],
    }


def _widok_progi(dane: Any) -> dict[str, Any]:
    """Oś podatków i progów roku — te same `DaneOsiPodatkow` co okno i CLI
    `podatki os-progi`. Pozycje bez liczb („nieznany", „nie dotyczy", „prawo
    utracone") mają `powod` zamiast kwot; strona nie rozróżnia innych stanów."""
    wiersze = []
    for p in dane.pozycje:
        if p.uzycie is not None and p.prog is not None:
            czesci = []
            if p.tempo is not None:
                czesci.append(
                    f"tempo {kwota(p.tempo)} na zamknięty miesiąc; "
                    f"prognoza końca roku {kwota(p.prognoza_konca_roku)}"
                )
            # Miesiąc przekroczenia już jest w opisie — bez powtarzania.
            if p.prognoza_opis is not None:
                czesci.append(p.prognoza_opis)
            wiersze.append(
                {
                    "nazwa": p.nazwa,
                    "status": p.status,
                    "uzycie": (
                        f"{kwota(p.uzycie)} z {kwota(p.prog)}"
                    ),
                    "zapas": kwota_lub_tekst(p.zapas_do_progu, "—"),
                    "prognoza": "; ".join(czesci),
                    "powod": p.zastrzezenie or "",
                    "opis": p.uzycie_opis,
                }
            )
        else:
            wiersze.append(
                {
                    "nazwa": p.nazwa,
                    "status": p.status,
                    "uzycie": "—",
                    "zapas": "—",
                    "prognoza": "—",
                    "powod": p.powod or "",
                    "opis": p.uzycie_opis,
                }
            )
    terminy = [
        {
            "data": str(t.data),
            "opis": t.opis,
            "ustawowa": "" if t.data_ustawowa == t.data else f"(ustawowo {t.data_ustawowa})",
        }
        for t in dane.terminy
    ]
    return {
        "naglowek": (
            f"Rok {dane.rok} na dzień {dane.na_dzien}: forma {dane.forma_opodatkowania}, "
            f"zamknięte miesiące księgi: {dane.miesiace_zamkniete}"
        ),
        "wiersze": wiersze,
        "zalozenie": dane.zalozenie_tempa,
        "terminy": terminy,
        "terminy_brak": (
            f"Terminy z terminarza programu do 31.12.{dane.rok}: brak pozycji w terminarzu."
            if not terminy
            else ""
        ),
    }


def _adres(miesiac: str, karta: str, rok: int | None = None) -> str:
    parametry = {"okres": miesiac, "karta": karta}
    if rok is not None:
        parametry["rok"] = str(rok)
    return "?" + urlencode(parametry)


def _strona(
    request: Request, kon: KontekstEkranu, miesiac: str, rok: int, karta: str, status: int = 200
) -> Response:
    kp = kon.kontekst("podatki: widok")
    zaliczka, odm_zaliczki = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_dane_zaliczki(kon.cfg, kon.conn, miesiac, kontekst=kp)
    )
    platnosci, odm_platnosci = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_dane_platnosci(kon.cfg, kon.conn, miesiac, kontekst=kp)
    )
    skladka, odm_skladki = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_dane_skladki_zdrowotnej(kon.cfg, kon.conn, miesiac, kontekst=kp)
    )
    wplaty, odm_wplat = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_ewidencje_wplat(kon.cfg, kon.conn, rok, kontekst=kp)
    )
    pit36l, odm_pit36l = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_dane_pit36l_roczny(kon.cfg, kon.conn, rok, kontekst=kp)
    )
    progi, odm_progi = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_os_podatkow(kon.cfg, kon.conn, rok, kontekst=kp)
    )
    pliki_zeznan, odm_plikow = odczyt_lub_odmowa(
        lambda: polecenia.pliki_zeznan_edeklaracji(kon.cfg, kon.conn, rok, kontekst=kp)
    )
    wymog_rca, odm_wymogu_rca = odczyt_lub_odmowa(
        lambda: polecenia.wymog_dra_rca_platnika(kon.cfg, kon.conn, miesiac, kontekst=kp)
    )
    kontekst: dict[str, Any] = {
        "miesiac": miesiac,
        "miesiac_nazwa": nazwa_miesiaca(miesiac),
        "rok": str(rok),
        "karta": karta,
        "zakladki": [
            {"etykieta": etykieta, "adres": _adres(miesiac, klucz, rok), "aktywna": klucz == karta}
            for klucz, etykieta in KARTY
        ],
        "nawigacja_miesiaca": nawigacja_okresu(miesiac, {"karta": karta}),
        "lata": [
            {"rok": rok_wyboru, "adres": _adres(miesiac, "roczne", int(rok_wyboru)), "aktywna": rok_wyboru == str(rok)}
            for rok_wyboru in lata_do_wyboru(kon.rok_biezacy, rok)
        ],
        "zaliczka": _widok_zaliczki(zaliczka) if zaliczka is not None else None,
        "odm_zaliczki": odm_zaliczki,
        "platnosci": _widok_platnosci(platnosci) if platnosci is not None else None,
        "odm_platnosci": odm_platnosci,
        "skladka": _widok_skladki(kon, skladka, miesiac) if skladka is not None else None,
        "odm_skladki": odm_skladki,
        "wplaty": _widok_wplat(wplaty) if wplaty is not None else None,
        "odm_wplat": odm_wplat,
        "pit36l": _widok_pit36l(pit36l) if pit36l is not None else None,
        "odm_pit36l": odm_pit36l,
        "progi": _widok_progi(progi) if progi is not None else None,
        "odm_progi": odm_progi,
        "edeklaracje": {
            "nie_jest_zlozeniem": NIE_JEST_ZLOZENIEM,
            "kwota_z_konfiguracji": KWOTA_Z_KONFIGURACJI.format(
                rok_kwoty=polecenia.rok_kwoty_autoryzujacej_edeklaracji(kon.rok_biezacy)
            ),
            "katalog": f"{rok}/deklaracje",
            "odmowa": odm_plikow,
            "pliki": [
                {"nazwa": p.nazwa, "upo": p.sciezka_upo is not None, "token": operacje.nowy_token()}
                for p in pliki_zeznan or ()
            ],
            "token_statusu": operacje.nowy_token(),
            "token_wysylki": operacje.nowy_token(),
            "token_wgrania": operacje.nowy_token(),
            "limit_pliku": f"{polecenia.LIMIT_PLIKU_ZEZNANIA // 1024} KiB",
        },
        "kolumny_platnosci": KOLUMNY_PLATNOSCI,
        "kolumny_miesiecy": KOLUMNY_MIESIECY_SKLADKI,
        "token_wplaty": operacje.nowy_token(),
        "token_pit36l_xml": operacje.nowy_token(),  # 
        "zdanie_wysylki_xml": polecenia.ZDANIE_WYSYLKA_XML_PIT36L,  # 
        "token_dra_kedu": operacje.nowy_token(),  # 
        "zdanie_importu_dra": polecenia.ZDANIE_IMPORT_DRA_KEDU,  # 
        "dra_rca": {
            "zdanie": wymog_rca.zdanie if wymog_rca is not None else "",
            "wymagana": wymog_rca.wymagana if wymog_rca is not None else False,
            "odmowa": odm_wymogu_rca,
            "token_pliku": operacje.nowy_token(),
            "token_wplaty": operacje.nowy_token(),
            "token_nkupu": operacje.nowy_token(),
            "token_qr": operacje.nowy_token(),
        },
        "tokeny_wydrukow": {
            "zaliczka": operacje.nowy_token(),
            "skladka": operacje.nowy_token(),
            "pit36l": operacje.nowy_token(),
        },
    }
    return strona_ekranu(request, kon, "podatki/podatki.html", kontekst, status=status)


def _parametry(request: Request, kon: KontekstEkranu) -> tuple[str, int]:
    miesiac = okres_ekranu(request, kon.teraz)
    # `miesiac` ma kształt RRRR-MM (sprawdzony wyżej), więc rok to pierwsze cztery znaki.
    rok = rok_z_napisu(request.query_params.get("rok"), int(miesiac[:4]))
    return miesiac, rok


def _karta(request: Request) -> str:
    klucz = request.query_params.get("karta", KARTA_DOMYSLNA)
    if klucz not in dict(KARTY):
        raise HTTPException(status_code=400, detail="Zła karta ekranu Podatki.")
    return klucz


@router.get(EKRAN.sciezka)
def podatki(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        miesiac, rok = _parametry(request, kon)
        return _strona(request, kon, miesiac, rok, _karta(request))


@router.post("/podatki/wplata")
def zapisz_wplate(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    data_wplaty: str = Form(""),
    okres: str = Form(""),
    kwota_wplaty: str = Form(""),
    uwagi: str = Form(""),
) -> Response:
    """Zapis wpłaty podatku do ewidencji. Napisy idą PROSTO do usługi
    (parsowanie kwoty i daty siedzi po stronie domeny); odmowa usługi
    wraca jako komunikat, a ewidencja zostaje bez zmian."""
    if not rodzaj.strip():
        raise HTTPException(status_code=400, detail="Wybierz rodzaj wpłaty.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_wplaty = polecenia.zapisz_wplate(
                kon.cfg,
                kon.conn,
                rodzaj.strip(),
                data_wplaty,
                okres,
                kwota_wplaty,
                uwagi,
                kontekst=kon.kontekst(f"strona: zapis wpłaty {rodzaj.strip()} za okres {okres}"),
            )
            return {"tekst": f"Zapisano wpłatę (wpis #{id_wplaty}). Odśwież stronę, aby zobaczyć przeliczone kwoty."}

        wynik, stan = operacje.jednorazowo(kon.ust, "podatki_wplata", token_operacji, wykonaj)
    return odpowiedz_wyniku(request, "Ewidencja wpłat", wynik, stan)


@router.post("/podatki/wplata/usun")
def usun_wplate(
    request: Request, id_wplaty: str = Form(""), token_operacji: str = Form("")
) -> Response:
    if not id_wplaty.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator wpłaty.")
    numer = int(id_wplaty)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.usun_wplate(
                kon.cfg, kon.conn, numer, kontekst=kon.kontekst(f"strona: usunięcie wpłaty podatku (id {numer})")
            )
            return {"tekst": f"Usunięto wpłatę #{numer}. Odśwież stronę, aby zobaczyć przeliczone kwoty."}

        wynik, stan = operacje.jednorazowo(kon.ust, f"podatki_wplata_usun:{numer}", token_operacji, wykonaj)
    return odpowiedz_wyniku(request, "Ewidencja wpłat", wynik, stan)


@router.post("/podatki/wydruk-zaliczki")
def wydruk_zaliczki(request: Request, miesiac: str = Form(""), token_operacji: str = Form("")) -> Response:
    miesiac = okres_z_napisu(miesiac or None, "")
    if not miesiac:
        raise HTTPException(status_code=400, detail="Brak miesiąca.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        sciezka = wykonaj_lub_409(
            lambda: polecenia.zapisz_wydruk_zaliczki(
                kon.cfg, kon.conn, miesiac, kontekst=kon.kontekst(f"strona: wydruk zaliczki {miesiac}")
            )
        )
        return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/podatki/wydruk-skladki")
def wydruk_skladki(request: Request, miesiac: str = Form(""), token_operacji: str = Form("")) -> Response:
    miesiac = okres_z_napisu(miesiac or None, "")
    if not miesiac:
        raise HTTPException(status_code=400, detail="Brak miesiąca.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        sciezka = wykonaj_lub_409(
            lambda: polecenia.zapisz_wydruk_skladki(
                kon.cfg, kon.conn, miesiac, kontekst=kon.kontekst(f"strona: wydruk składki zdrowotnej {miesiac}")
            )
        )
        return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/podatki/wydruk-pit36l")
def wydruk_pit36l(request: Request, rok: str = Form(""), token_operacji: str = Form("")) -> Response:
    rok_wydruku = rok_z_napisu(rok or None, 0)
    if rok_wydruku == 0:
        raise HTTPException(status_code=400, detail="Brak roku.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        sciezka = wykonaj_lub_409(
            lambda: polecenia.zapisz_wydruk_pit36l(
                kon.cfg, kon.conn, rok_wydruku, kontekst=kon.kontekst(f"strona: wydruk PIT-36L za {rok_wydruku}")
            )
        )
        return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))


# --- XML PIT-36L ---
#
# Plik XML zeznania PIT-36L za rok: `POST /podatki/pit36l-xml` zapisuje plik
# (ta sama funkcja co CLI `podatki pit36l-xml`) i pokazuje wydruk kontrolny z
# SHA-256, `POST /podatki/pit36l-xml/pobierz` oddaje zapisany plik. Obie
# trasy tylko przez POST (zapis pliku), z tokenem operacji; plik powstaje
# lokalnie, strona niczego nie wysyła. Wynik nie idzie do `operacje
# .jednorazowo`, bo wydruk niesie dane osobowe (nazwisko, NIP, adres), a
# `web.db` ich nie przechowuje; powtórny POST zapisuje te same bajty.

_SHA256 = re.compile(r"[0-9a-f]{64}")


def _odmowa_xml(
    blad: BaseException, *, wstep: str = "Plik XML nie powstał. ", polecenie_cli: str = "podatki pit36l-xml"
) -> str:
    """Odmowa domeny dla strony: tylko pierwszy wiersz komunikatu. Dalsze
    wiersze błędu schematu XSD mogą cytować wartości z pliku (NIP, nazwisko,
    datę urodzenia, PESEL w DRA), więc zostają w wierszu poleceń."""
    tresc = opis_odmowy(blad)
    pierwszy, reszta = tresc.partition("\n")[::2]
    if reszta:
        pierwszy = pierwszy.rstrip(":. ") + f". Szczegóły podaje wiersz poleceń (`{polecenie_cli}`)."
    # Notatki usługi (`add_note`), np. że poprzedni plik dostał nazwę „.nieaktualny”.
    notatki = "".join(f" {n}" for n in getattr(blad, "__notes__", ()))
    return wstep + pierwszy + notatki


def _strona_xml(
    request: Request,
    kon: KontekstEkranu,
    rok: int,
    *,
    wynik: Any = None,
    blad: str = "",
    status: int = 200,
) -> Response:
    kontekst: dict[str, Any] = {
        "rok": str(rok),
        "blad": blad,
        "wydruk": polecenia.wydruk_kontrolny_xml_pit36l(wynik) if wynik is not None else "",
        "sciezka": str(wynik.sciezka) if wynik is not None else "",
        "sha256": wynik.sha256 if wynik is not None else "",
        "zdanie_wysylki": polecenia.ZDANIE_WYSYLKA_XML_PIT36L,
        "token_pobrania": operacje.nowy_token(),
        # Wysyłka testowa tego pliku (`POST /podatki/edeklaracje/wyslij`).
        "token_wysylki": operacje.nowy_token(),
        "nazwa_pliku": wynik.sciezka.name if wynik is not None else "",
        "nie_jest_zlozeniem": NIE_JEST_ZLOZENIEM,
        "kwota_z_konfiguracji": KWOTA_Z_KONFIGURACJI.format(
            rok_kwoty=polecenia.rok_kwoty_autoryzujacej_edeklaracji(kon.rok_biezacy)
        ),
        "powrot": "/podatki?" + urlencode({"karta": "roczne", "rok": str(rok)}),
    }
    return strona_ekranu(request, kon, "podatki/pit36l_xml.html", kontekst, status=status)


def _plik_zeznania(pliki: list[polecenia.PlikZeznaniaEDeklaracji], nazwa: str) -> polecenia.PlikZeznaniaEDeklaracji:
    """Plik z listy adaptera wybrany po nazwie. Przeglądarka nie podaje
    ścieżki z dysku serwera: nazwa spoza listy to 404, więc formularz nie
    wskaże pliku poza katalogiem deklaracji roku."""
    for plik in pliki:
        if plik.nazwa == nazwa:
            return plik
    raise HTTPException(status_code=404, detail=_BRAK_PLIKU_ZEZNANIA)


_BRAK_PLIKU_ZEZNANIA = "Nie ma takiego pliku zeznania w katalogu deklaracji roku."


def _rok_formularza(rok: str) -> int:
    rok_zeznania = rok_z_napisu(rok or None, 0)
    if rok_zeznania == 0:
        raise HTTPException(status_code=400, detail="Brak roku.")
    return rok_zeznania


@router.post("/podatki/pit36l-xml")
def plik_xml_pit36l(request: Request, rok: str = Form(""), token_operacji: str = Form("")) -> Response:
    rok_zeznania = _rok_formularza(rok)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_xml_pit36l(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                kontekst=kon.kontekst(f"strona: plik XML PIT-36L za {rok_zeznania}"),
            )
        except ODMOWY_DOMENOWE as blad:
            return _strona_xml(request, kon, rok_zeznania, blad=_odmowa_xml(blad), status=409)
        return _strona_xml(request, kon, rok_zeznania, wynik=wynik)


@router.post("/podatki/pit36l-xml/pobierz")
def pobierz_xml_pit36l(
    request: Request,
    rok: str = Form(""),
    sha256: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Oddaje plik zapisany przez CLI/stronę. Plik powstaje na nowo z tych
    samych funkcji; gdy dane zmieniły się od wydruku, który widział
    właściciel (inny SHA-256), plik nie jest oddawany — strona pokazuje
    nowy wydruk do ponownego sprawdzenia. „Pobierz” zapisuje plik OD NOWA
    (jak CLI): przy odmowie poprzedni plik z tego roku dostaje nazwę
    `.nieaktualny` i strona pokazuje o tym notatkę usługi."""
    rok_zeznania = _rok_formularza(rok)
    if not _SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_xml_pit36l(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                kontekst=kon.kontekst(f"strona: pobranie pliku XML PIT-36L za {rok_zeznania}"),
            )
        except ODMOWY_DOMENOWE as blad:
            return _strona_xml(request, kon, rok_zeznania, blad=_odmowa_xml(blad), status=409)
        if wynik.sha256 != sha256:
            return _strona_xml(
                request,
                kon,
                rok_zeznania,
                wynik=wynik,
                blad=(
                    "Dane zmieniły się od wygenerowania pliku (inny SHA-256) — plik zapisano na nowo (przycisk „Pobierz” zawsze zapisuje go od nowa). "
                    "Sprawdź wydruk kontrolny poniżej i pobierz plik jeszcze raz."
                ),
                status=409,
            )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))


# --- DRA w KEDU 5.7 ---
#
# Plik KEDU z deklaracją ZUS DRA za miesiąc, ten sam kształt co plik XML
# PIT-36L wyżej: `POST /podatki/dra-kedu` zapisuje plik (ta sama funkcja co
# CLI `zus dra-kedu`) i pokazuje wydruk kontrolny z SHA-256,
# `POST /podatki/dra-kedu/pobierz` oddaje plik (409 przy innym SHA-256).
# Plik niesie PESEL, nazwisko i datę urodzenia płatnika, ale wydruk ich nie
# pokazuje, a wynik nie idzie do `web.db`. Trzeci POST,
# `/podatki/dra-kedu/odnotuj`, zapisuje w rejestrze złożeń import pliku do
# ePłatnika z SHA-256 liczonym przez program z pliku na dysku (odpowiednik
# `zlozenia dodaj --plik-zlozony`); idzie przez `operacje.jednorazowo`, bo
# powtórny POST dopisałby drugi wiersz, a jego wynik (numer wpisu, okres,
# skrót) nie ma danych osobowych.

_ODMOWA_DRA = "Plik DRA nie powstał. "


def _strona_dra(
    request: Request,
    kon: KontekstEkranu,
    okres: str,
    *,
    wynik: Any = None,
    blad: str = "",
    status: int = 200,
) -> Response:
    kontekst: dict[str, Any] = {
        "okres": okres,
        "blad": blad,
        "wydruk": polecenia.wydruk_kontrolny_dra_kedu(wynik) if wynik is not None else "",
        "sciezka": str(wynik.sciezka) if wynik is not None else "",
        "sha256": wynik.sha256 if wynik is not None else "",
        "zdanie_importu": polecenia.ZDANIE_IMPORT_DRA_KEDU,
        "token_pobrania": operacje.nowy_token(),
        "token_odnotowania": operacje.nowy_token(),
        "dzis": kon.teraz.date().isoformat(),
        "powrot": "/podatki" + _adres(okres, "skladka"),
    }
    return strona_ekranu(request, kon, "podatki/dra_kedu.html", kontekst, status=status)


def _okres_formularza(okres: str) -> str:
    okres_dra = okres_z_napisu(okres or None, "")
    if not okres_dra:
        raise HTTPException(status_code=400, detail="Brak okresu (RRRR-MM).")
    return okres_dra


@router.post("/podatki/dra-kedu")
def plik_dra_kedu(request: Request, okres: str = Form(""), token_operacji: str = Form("")) -> Response:
    okres_dra = _okres_formularza(okres)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_dra_kedu(
                kon.cfg, kon.conn, okres_dra, kontekst=kon.kontekst(f"strona: plik DRA KEDU za {okres_dra}")
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = _odmowa_xml(blad, wstep=_ODMOWA_DRA, polecenie_cli="zus dra-kedu")
            return _strona_dra(request, kon, okres_dra, blad=odmowa, status=409)
        return _strona_dra(request, kon, okres_dra, wynik=wynik)


@router.post("/podatki/dra-kedu/pobierz")
def pobierz_dra_kedu(
    request: Request,
    okres: str = Form(""),
    sha256: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Oddaje plik DRA zapisany na nowo tą samą funkcją; inny SHA-256 niż na
    wydruku, który widział właściciel, to 409 z nowym wydrukiem zamiast
    pliku (jak przy pliku XML PIT-36L)."""
    okres_dra = _okres_formularza(okres)
    if not _SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_dra_kedu(
                kon.cfg, kon.conn, okres_dra, kontekst=kon.kontekst(f"strona: pobranie pliku DRA KEDU za {okres_dra}")
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = _odmowa_xml(blad, wstep=_ODMOWA_DRA, polecenie_cli="zus dra-kedu")
            return _strona_dra(request, kon, okres_dra, blad=odmowa, status=409)
        if wynik.sha256 != sha256:
            return _strona_dra(
                request,
                kon,
                okres_dra,
                wynik=wynik,
                blad=(
                    "Dane zmieniły się od wygenerowania pliku (inny SHA-256) — plik zapisano na nowo. "
                    "Sprawdź wydruk kontrolny poniżej i pobierz plik jeszcze raz."
                ),
                status=409,
            )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/podatki/dra-kedu/odnotuj")
def odnotuj_dra_kedu(
    request: Request,
    okres: str = Form(""),
    sha256: str = Form(""),
    zlozono: str = Form(""),
    identyfikator: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Wpis w rejestrze złożeń dla pliku DRA zaimportowanego do ePłatnika.
    Plik na dysku o innym SHA-256 niż na wydruku to odmowa bez wpisu."""
    okres_dra = _okres_formularza(okres)
    if not _SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    if not zlozono.strip():
        raise HTTPException(status_code=400, detail="Podaj datę złożenia (RRRR-MM-DD).")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_wpisu = polecenia.odnotuj_zlozenie_dra_kedu(
                kon.cfg,
                kon.conn,
                okres_dra,
                kontekst=kon.kontekst(f"strona: odnotowanie złożenia DRA za {okres_dra}"),
                zlozono=zlozono.strip(),
                identyfikator=identyfikator.strip() or None,
                oczekiwany_sha256=sha256,
            )
            return {
                "tekst": f"Odnotowano złożenie ZUS DRA za {okres_dra} (wpis #{id_wpisu} w rejestrze "
                f"złożeń, SHA-256 pliku {sha256})."
            }

        wynik, stan = operacje.jednorazowo(kon.ust, "dra_kedu_odnotuj", token_operacji, wykonaj)
    return odpowiedz_wyniku(request, "Rejestr złożeń", wynik, stan)


# --- DRA i RCA płatnika (osoby zgłoszone) w KEDU 5.7 ---
#
# Ta sama para co DRA właściciela: `POST /podatki/dra-rca` zapisuje plik i
# pokazuje wydruk, `…/pobierz` oddaje go (409 przy innym SHA-256), `…/odnotuj`
# wpisuje złożenie. Dalej wpłata składek płatnika (`place wplata`), nkup spółki
# (`place nkup`) i kod QR składek na rachunek ZUS. Wymóg i odmowa pochodzą z usługi;
# strona nie rozstrzyga, czy DRA za miesiąc wchodzi.

_ODMOWA_DRA_RCA = "Plik DRA i RCA płatnika nie powstał. "


def _strona_dra_rca(
    request: Request,
    kon: KontekstEkranu,
    okres: str,
    *,
    wynik: Any = None,
    blad: str = "",
    status: int = 200,
) -> Response:
    kontekst: dict[str, Any] = {
        "okres": okres,
        "blad": blad,
        "wydruk": polecenia.wydruk_kontrolny_dra_rca_kedu(wynik) if wynik is not None else "",
        "sciezka": str(wynik.sciezka) if wynik is not None else "",
        "sha256": wynik.sha256 if wynik is not None else "",
        "token_pobrania": operacje.nowy_token(),
        "token_odnotowania": operacje.nowy_token(),
        "dzis": kon.teraz.date().isoformat(),
        "powrot": "/podatki" + _adres(okres, "skladka"),
    }
    return strona_ekranu(request, kon, "podatki/dra_rca.html", kontekst, status=status)


@router.post("/podatki/dra-rca")
def plik_dra_rca(request: Request, okres: str = Form(""), token_operacji: str = Form("")) -> Response:
    okres_rca = _okres_formularza(okres)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_dra_rca_kedu(
                kon.cfg, kon.conn, okres_rca, kontekst=kon.kontekst(f"strona: plik DRA i RCA płatnika za {okres_rca}")
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = _odmowa_xml(blad, wstep=_ODMOWA_DRA_RCA, polecenie_cli="zus dra-rca-kedu")
            return _strona_dra_rca(request, kon, okres_rca, blad=odmowa, status=409)
        return _strona_dra_rca(request, kon, okres_rca, wynik=wynik)


@router.post("/podatki/dra-rca/pobierz")
def pobierz_dra_rca(
    request: Request,
    okres: str = Form(""),
    sha256: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Oddaje plik DRA i RCA zapisany na nowo tą samą funkcją; inny SHA-256 niż
    na wydruku to 409 z nowym wydrukiem zamiast pliku."""
    okres_rca = _okres_formularza(okres)
    if not _SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_dra_rca_kedu(
                kon.cfg, kon.conn, okres_rca, kontekst=kon.kontekst(f"strona: pobranie pliku DRA i RCA za {okres_rca}")
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = _odmowa_xml(blad, wstep=_ODMOWA_DRA_RCA, polecenie_cli="zus dra-rca-kedu")
            return _strona_dra_rca(request, kon, okres_rca, blad=odmowa, status=409)
        if wynik.sha256 != sha256:
            return _strona_dra_rca(
                request,
                kon,
                okres_rca,
                wynik=wynik,
                blad=(
                    "Dane zmieniły się od wygenerowania pliku (inny SHA-256) — plik zapisano na nowo. "
                    "Sprawdź wydruk kontrolny poniżej i pobierz plik jeszcze raz."
                ),
                status=409,
            )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/podatki/dra-rca/odnotuj")
def odnotuj_dra_rca(
    request: Request,
    okres: str = Form(""),
    sha256: str = Form(""),
    zlozono: str = Form(""),
    identyfikator: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Wpis w rejestrze złożeń dla pliku DRA i RCA zaimportowanego do ePłatnika.
    Plik na dysku o innym SHA-256 niż na wydruku to odmowa bez wpisu."""
    okres_rca = _okres_formularza(okres)
    if not _SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    if not zlozono.strip():
        raise HTTPException(status_code=400, detail="Podaj datę złożenia (RRRR-MM-DD).")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_wpisu = polecenia.odnotuj_zlozenie_dra_rca_kedu(
                kon.cfg,
                kon.conn,
                okres_rca,
                kontekst=kon.kontekst(f"strona: odnotowanie złożenia DRA i RCA za {okres_rca}"),
                zlozono=zlozono.strip(),
                identyfikator=identyfikator.strip() or None,
                oczekiwany_sha256=sha256,
            )
            return {
                "tekst": f"Odnotowano złożenie ZUS DRA płatnika za {okres_rca} (wpis #{id_wpisu} w rejestrze "
                f"złożeń, SHA-256 pliku {sha256})."
            }

        wynik, stan = operacje.jednorazowo(kon.ust, "dra_rca_odnotuj", token_operacji, wykonaj)
    return odpowiedz_wyniku(request, "Rejestr złożeń", wynik, stan)


@router.post("/podatki/platnika/wplata")
def zaplac_skladki_platnika_strona(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    data_wplaty: str = Form(""),
    kwota_wplaty: str = Form(""),
) -> Response:
    """Wpłata składek płatnika: ta sama usługa co `place wplata` i okno. Napisy
    idą prosto do usługi; odmowa wraca jako komunikat."""
    okres_napis = _okres_formularza(okres)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wplata = polecenia.zaplac_skladki_platnika(
                kon.cfg,
                kon.conn,
                okres=okres_napis,
                data_tekst=data_wplaty,
                kwota_tekst=kwota_wplaty,
                kontekst=kon.kontekst(f"strona: wpłata składek płatnika za {okres_napis}"),
            )
            return {"tekst": wplata.komunikat}

        wynik, stan = operacje.jednorazowo(kon.ust, "platnik_wplata", token_operacji, wykonaj)
    return odpowiedz_wyniku(request, "Wpłata składek płatnika", wynik, stan)


@router.post("/podatki/platnika/nkup")
def ujmij_nkup_platnika(request: Request, token_operacji: str = Form(""), okres: str = Form("")) -> Response:
    """Nkup składek spółki za miesiąc (`place nkup`): ta sama usługa co okno."""
    okres_napis = _okres_formularza(okres)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_roznicy = polecenia.ujmij_nkup_skladek_spolki(
                kon.cfg,
                kon.conn,
                okres=okres_napis,
                dzisiaj=kon.teraz.date(),
                kontekst=kon.kontekst(f"strona: nkup składek płatnika za {okres_napis}"),
            )
            return {"tekst": f"Nkup składek płatnika ujęty (różnica podatkowa #{id_roznicy})."}

        wynik, stan = operacje.jednorazowo(kon.ust, "platnik_nkup", token_operacji, wykonaj)
    return odpowiedz_wyniku(request, "Nkup składek spółki", wynik, stan)


@router.post("/podatki/platnika/qr")
def kod_qr_platnika(request: Request, okres: str = Form(""), token_operacji: str = Form("")) -> Response:
    """Kod QR przelewu składek płatnika na rachunek ZUS (PNG jako załącznik). Rodzaj
    stały: strona nie wybiera pozycji, bo składki płatnika to jedna pozycja."""
    okres_napis = _okres_formularza(okres)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        wynik = wykonaj_lub_409(
            lambda: polecenia.zapisz_kod_qr_przelewu(
                kon.cfg,
                kon.conn,
                okres_napis,
                polecenia.RODZAJ_QR_SKLADEK_PLATNIKA,
                kontekst=kon.kontekst(f"strona: kod QR składek płatnika za {okres_napis}"),
            )
        )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))


def _odpowiedz_zlecenia(request: Request, zlec: Callable[[], kolejka.Zadanie]) -> Response:
    """Fragment stanu zadania albo odmowa kolejki (409 konflikt tokenu, 400 reszta)."""
    try:
        zadanie = zlec()
    except KolejkaError as blad:
        if blad.kod == "kolejka.konflikt_tokenu":
            return fragment_zadania(request, None, blad=str(blad), status=409)
        return fragment_zadania(request, None, blad=str(blad), status=400)
    return fragment_zadania(request, zadanie)


@router.post("/podatki/edeklaracje/wyslij")
def wyslij_edeklaracje(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    plik: str = Form(""),
    sha256: str = Form(""),
) -> Response:
    """Wysyłka pliku do bramki TESTOWEJ. Formularz nie ma pola kwoty: worker
    bierze ją z `[jpk] kwota_przychodu_{rok}`,
    więc kwota nie trafia do żądania, kolejki ani dziennika.
    Parametry zadania to tylko ścieżka pliku i rok. Test nie jest
    złożeniem, dlatego wystarcza token operacji. Sieć ma tylko worker.
    Opcjonalny `sha256` to skrót
    pliku, który właściciel widział na wydruku: gdy plik na dysku jest
    inny — 409 i nic nie trafia do kolejki. Skrót idzie też do parametrów
    zadania: worker wysyła tylko bajty o tym skrócie, więc plik nadpisany
    po zleceniu nie wyjdzie. Pusty = jak dotąd (lista plików na ekranie
    Podatki nie zna skrótów). Odmowy 400/404 to ten sam fragment co 409
    (cel `data-pokaz-odmowe` pokazuje powód), nie surowy JSON."""
    try:
        rok_zeznania = _rok_formularza(rok)
        if sha256 and not _SHA256.fullmatch(sha256):
            raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
        token = operacje.sprawdz_token(token_operacji)
    except HTTPException as blad:
        return fragment_zadania(request, None, blad=str(blad.detail), status=blad.status_code)
    with otworz(request, EKRAN) as kon:
        pliki = polecenia.pliki_zeznan_edeklaracji(
            kon.cfg, kon.conn, rok_zeznania, kontekst=kon.kontekst(f"podatki: pliki zeznań {rok_zeznania}")
        )
        try:
            zeznanie = _plik_zeznania(pliki, plik)
            # Plik mógł dostać nazwę `.nieaktualny` między listą a odczytem.
            bajty = zeznanie.sciezka.read_bytes() if sha256 else b""
        except HTTPException as blad:
            return fragment_zadania(request, None, blad=str(blad.detail), status=blad.status_code)
        except OSError:
            return fragment_zadania(request, None, blad=_BRAK_PLIKU_ZEZNANIA, status=404)
        if sha256 and hashlib.sha256(bajty).hexdigest() != sha256:
            return fragment_zadania(request, None, blad=polecenia.PLIK_ZEZNANIA_ZMIENIONY, status=409)
        parametry = {"sciezka_xml": str(zeznanie.sciezka), "okres": str(rok_zeznania)}
        if sha256:
            parametry["sha256"] = sha256
        return _odpowiedz_zlecenia(
            request,
            lambda: kolejka.zlec(
                kon.conn,
                token,
                "edeklaracje_wyslij_test_z_konfiguracji",
                parametry,
                kontekst=kon.kontekst(f"strona: wysyłka zeznania {zeznanie.nazwa} do bramki testowej"),
            ),
        )


@router.post("/podatki/edeklaracje/status")
def status_edeklaracji(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    plik: str = Form(""),
    numer: str = Form(""),
) -> Response:
    """Sprawdzenie statusu dokumentu w bramce testowej po numerze
    referencyjnym (`requestUPO`); UPO testowe zapisuje worker obok pliku."""
    numer = numer.strip()
    # ASCII, nie `isalnum`: ta przepuszcza litery Unicode, a numer trafia do
    # nazwy pliku UPO i do SOAP.
    if not re.fullmatch(r"[A-Za-z0-9]{1,64}", numer):
        raise HTTPException(status_code=400, detail="Numer referencyjny to litery i cyfry z wysyłki.")
    rok_zeznania = _rok_formularza(rok)
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        pliki = polecenia.pliki_zeznan_edeklaracji(
            kon.cfg, kon.conn, rok_zeznania, kontekst=kon.kontekst(f"podatki: pliki zeznań {rok_zeznania}")
        )
        zeznanie = _plik_zeznania(pliki, plik)
        return _odpowiedz_zlecenia(
            request,
            lambda: kolejka.zlec(
                kon.conn,
                token,
                "edeklaracje_status_test",
                {"ref_id": numer, "sciezka_xml": str(zeznanie.sciezka), "okres": str(rok_zeznania)},
                kontekst=kon.kontekst(f"strona: status zeznania {zeznanie.nazwa} w bramce testowej"),
            ),
        )


@router.post("/podatki/edeklaracje/plik")
async def wgraj_zeznanie(
    request: Request,
    plik: UploadFile = File(...),
    token_operacji: str = Form(""),
    rok: str = Form(""),
) -> Response:
    """Plik XML zeznania z przeglądarki trafia do `<biezace>/<rok>/deklaracje`
    (tam, gdzie program trzyma deklaracje, więc UPO testowe powstaje obok).
    Zawartość pliku nie jest pokazywana ani logowana."""
    # Rok jak przy wysyłce, statusie i UPO: bez roku 400, nie po cichu bieżący
    # (plik trafiłby do katalogu, którego wysyłka z tym formularzem nie widzi).
    rok_i = _rok_formularza(rok)
    nazwa, bajty = await wczytaj_plik(plik, limit=polecenia.LIMIT_PLIKU_ZEZNANIA, rozszerzenia=_ROZSZERZENIA_ZEZNANIA)

    def zapisz() -> Response:
        with otworz(request, EKRAN) as kon:

            def wykonaj() -> dict[str, str]:
                try:
                    polecenia.zapisz_plik_zeznania_z_bajtow(
                        kon.cfg, kon.conn, rok_i, nazwa, bajty, kontekst=kon.kontekst(f"strona: plik zeznania {rok_i}")
                    )
                except ValueError as blad:
                    return {"blad": str(blad)}
                return {"tekst": f"Plik „{nazwa}” zapisany w katalogu deklaracji {rok_i}. Odśwież stronę, aby wybrać go z listy."}

            wynik, stan = operacje.jednorazowo(kon.ust, "edeklaracje_plik", token_operacji, wykonaj)
            return odpowiedz_wyniku(request, "Plik zeznania", wynik, stan)

    return await run_in_threadpool(zapisz)


@router.post("/podatki/edeklaracje/upo")
def upo_edeklaracji(
    request: Request, token_operacji: str = Form(""), rok: str = Form(""), plik: str = Form("")
) -> Response:
    """UPO testowe leżące obok pliku zeznania, jako załącznik."""
    rok_zeznania = _rok_formularza(rok)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        pliki = polecenia.pliki_zeznan_edeklaracji(
            kon.cfg, kon.conn, rok_zeznania, kontekst=kon.kontekst(f"podatki: pliki zeznań {rok_zeznania}")
        )
        zeznanie = _plik_zeznania(pliki, plik)
        if zeznanie.sciezka_upo is None:
            raise HTTPException(status_code=404, detail="Bramka testowa nie wydała jeszcze UPO dla tego pliku.")
        return odpowiedz_plikiem(zeznanie.sciezka_upo, korzenie=dozwolone_korzenie(kon.cfg))
