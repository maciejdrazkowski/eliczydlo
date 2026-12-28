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
    SKROT_SHA256,
    WALUTA,
    kwota,
    kwota_do_przelewu,
    kwota_lub_tekst,
    odmowa_xml,
)
from eliczydlo.web.okres_miesiaca import (
    nawigacja_okresu,
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    odpowiedz_wyniku,
    okres_ekranu,
    okres_formularza,
    okres_z_napisu,
    wykonaj_lub_409,
)
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.web.podsumowania_zadan import NIE_JEST_ZLOZENIEM
from eliczydlo.web.trasy.dra_rca_platnika import stan_panelu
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
                "przeklasyfikowalna": w.przeklasyfikowalna,
                "uwagi": w.uwagi,
                "okres_obrotowy": w.okres_obrotowy,
                "token": operacje.nowy_token(),
            }
            for w in dane.pozycje
        ],
    }


def _widok_zwrotow(zwroty: Any) -> list[dict[str, Any]]:
    """Zwroty nadpłat VAT: kwotę i datę liczy usługa, strona tylko je pokazuje."""
    return [
        {
            "id": str(z.id),
            "rodzaj": z.rodzaj,
            "okres": z.okres,
            "data": z.data.isoformat(),
            "kwota": z.kwota_tekst,
            "sposob": z.sposob,
            "token": operacje.nowy_token(),
        }
        for z in zwroty
    ]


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
    pola_dane_pit36, _odm_pola_dane_pit36 = odczyt_lub_odmowa(
        lambda: polecenia.pola_danych_pit36(kon.cfg, kon.conn, rok, kontekst=kp)
    )
    dane_pit36, odm_dane_pit36 = odczyt_lub_odmowa(
        lambda: polecenia.opis_dane_pit36(kon.cfg, kon.conn, rok, kontekst=kp)
    )
    progi, odm_progi = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_os_podatkow(kon.cfg, kon.conn, rok, kontekst=kp)
    )
    pliki_zeznan, odm_plikow = odczyt_lub_odmowa(
        lambda: polecenia.pliki_zeznan_edeklaracji(kon.cfg, kon.conn, rok, kontekst=kp)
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
        "dane_pit36": dane_pit36,
        "odm_dane_pit36": odm_dane_pit36,
        "token_pit36_xml": operacje.nowy_token(),
        "pola_dane_pit36": pola_dane_pit36 or {},
        "token_pit36_dane": operacje.nowy_token(),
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
        "token_zwrotu": operacje.nowy_token(),
        "zwroty": _widok_zwrotow(polecenia.lista_zwrotow_nadplat(kon.cfg, kon.conn, kontekst=kp)),
        "token_pit36l_xml": operacje.nowy_token(),  # 
        "prog_uzasadnienia_korekty": kwota(
            polecenia.pobierz_prog_uzasadnienia_korekty(
                kon.cfg, kon.conn, kontekst=kon.kontekst("Podatki: próg uzasadnienia korekty")
            )
        ),
        "zdanie_wysylki_xml": polecenia.ZDANIE_WYSYLKA_XML_PIT36L,  # 
        "token_dra_kedu": operacje.nowy_token(),  # 
        "token_dra_kedu_korekta": operacje.nowy_token(),
        "token_wspolnik_okres": operacje.nowy_token(),
        "token_wspolnik_zamknij": operacje.nowy_token(),
        "token_wspolnik_tytul": operacje.nowy_token(),
        "token_wspolnik_chorobowa": operacje.nowy_token(),
        "token_wspolnik_popraw": operacje.nowy_token(),
        "token_wspolnik_usun": operacje.nowy_token(),
        "wspolnik_okresy": [
            {
                "id": o.id,
                "od": o.obowiazuje_od.isoformat(),
                "do": o.obowiazuje_do.isoformat() if o.obowiazuje_do is not None else "bez końca",
            }
            for o in polecenia.lista_okresow_wspolnika(
                kon.cfg, kon.conn, kontekst=kon.kontekst("Podatki: okresy wspólnika")
            )
        ],
        "zdanie_importu_dra": polecenia.ZDANIE_IMPORT_DRA_KEDU,  # 
        "dra_rca": stan_panelu(kon, miesiac),
        "tokeny_wydrukow": {
            "zaliczka": operacje.nowy_token(),
            "skladka": operacje.nowy_token(),
            "pit36l": operacje.nowy_token(),
            "pit36": operacje.nowy_token(),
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
    zlozone_bez_tej_wplaty: bool = Form(False),
) -> Response:
    """Zapis wpłaty podatku do ewidencji. Napisy idą PROSTO do usługi
    (parsowanie kwoty i daty siedzi po stronie domeny); odmowa usługi
    wraca jako komunikat, a ewidencja zostaje bez zmian."""
    if not rodzaj.strip():
        raise HTTPException(status_code=400, detail="Wybierz rodzaj wpłaty.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.zapisz_wplate(
                kon.cfg,
                kon.conn,
                rodzaj.strip(),
                data_wplaty,
                okres,
                kwota_wplaty,
                uwagi,
                kontekst=kon.kontekst(f"strona: zapis wpłaty {rodzaj.strip()} za okres {okres}"),
                zlozone_bez_tej_wplaty=zlozone_bez_tej_wplaty,
            )
            # `zdanie` niesie numer wpisu i rok, w którym wpis jest w ewidencji (te same słowa co okno i CLI).
            return {"tekst": f"{wynik.zdanie} Odśwież stronę, aby zobaczyć przeliczone kwoty."}

        # Odmowa zwalnia token: wszystkie padają przed zatwierdzeniem wpłaty. Tytuł przelewu czyta się po nim,
        # ale jego brak usługa podaje w zdaniu, a nie odmową.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "podatki_wplata",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return odpowiedz_wyniku(request, "Ewidencja wpłat", wynik, stan)


@router.post("/podatki/zwrot-nadplaty")
def zapisz_zwrot(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    okres: str = Form(""),
    data_zwrotu: str = Form(""),
    kwota_zwrotu: str = Form(""),
    sposob: str = Form(""),
) -> Response:
    """Odnotowanie zwrotu albo zaliczenia nadpłaty VAT. Ta sama usługa co okno i `podatki wplata zwrot`:
    odmowa (np. kwota ponad nadpłatę) wraca jako komunikat, a zapis zostaje bez zmian."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            zdanie = polecenia.zapisz_zwrot_nadplaty(
                kon.cfg,
                kon.conn,
                rodzaj=rodzaj.strip(),
                okres=okres.strip(),
                data_tekst=data_zwrotu,
                kwota_tekst=kwota_zwrotu,
                sposob=sposob.strip(),
                kontekst=kon.kontekst(f"strona: zwrot nadpłaty {rodzaj.strip()} za {okres.strip()}"),
            )
            return {"tekst": f"{zdanie} Odśwież stronę, aby zobaczyć przeliczone kwoty."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "podatki_zwrot_nadplaty",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return odpowiedz_wyniku(request, "Ewidencja wpłat", wynik, stan)


@router.post("/podatki/zwrot-nadplaty/usun")
def usun_zwrot(
    request: Request, id_zwrotu: str = Form(""), token_operacji: str = Form("")
) -> Response:
    """Usunięcie odnotowanego zwrotu nadpłaty. Ta sama usługa co okno i `podatki wplata zwrot-usun`."""
    if not id_zwrotu.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator zwrotu.")
    numer = int(id_zwrotu)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            zdanie = polecenia.usun_zwrot_nadplaty(
                kon.cfg, kon.conn, id_zwrotu=numer, kontekst=kon.kontekst(f"strona: usunięcie zwrotu nadpłaty (id {numer})")
            )
            return {"tekst": f"{zdanie} Odśwież stronę, aby zobaczyć przeliczone kwoty."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"podatki_zwrot_usun:{numer}",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return odpowiedz_wyniku(request, "Ewidencja wpłat", wynik, stan)


@router.post("/podatki/wplata/okres")
def ustal_okres_wplaty(
    request: Request,
    id_wplaty: str = Form(""),
    okres_obrotowy: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Wskazanie okresu obrotowego zaliczki CIT wpłaconej przed podziałem okresów. Ta sama funkcja
    co okno i `podatki wplata uzupelnij-okres`."""
    if not id_wplaty.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator wpłaty.")
    if not okres_obrotowy.strip().isdigit():
        raise HTTPException(status_code=400, detail="Wybierz numer okresu obrotowego.")
    numer = int(id_wplaty)
    okres = int(okres_obrotowy)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.ustal_okres_wplaty_cit(
                kon.cfg,
                kon.conn,
                numer,
                okres,
                kontekst=kon.kontekst(f"strona: okres zaliczki CIT wpłaty {numer} (okres {okres})"),
            )
            return {"tekst": f"Wskazano okres nr {okres} dla wpłaty #{numer}. Odśwież stronę, aby zobaczyć przeliczone kwoty."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"podatki_wplata_okres:{numer}",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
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
            zdanie = polecenia.usun_wplate(
                kon.cfg, kon.conn, numer, kontekst=kon.kontekst(f"strona: usunięcie wpłaty podatku (id {numer})")
            )
            tekst = f"Usunięto wpłatę #{numer}. Odśwież stronę, aby zobaczyć przeliczone kwoty."
            return {"tekst": tekst if zdanie is None else f"{tekst} {zdanie}"}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"podatki_wplata_usun:{numer}",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return odpowiedz_wyniku(request, "Ewidencja wpłat", wynik, stan)


@router.post("/podatki/wplata/przeklasyfikuj")
def przeklasyfikuj_na_ryczalt(
    request: Request,
    id_wplaty: str = Form(""),
    potwierdzam: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    if not id_wplaty.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator wpłaty.")
    numer = int(id_wplaty)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            zdanie = polecenia.przeklasyfikuj_zaliczke_na_ryczalt(
                kon.cfg,
                kon.conn,
                numer,
                kontekst=kon.kontekst(f"strona: zmiana rodzaju wpłaty na zaliczkę ryczałtu (id {numer})"),
                potwierdzono=potwierdzam == "on",
            )
            return {"tekst": f"{zdanie} Odśwież stronę, aby zobaczyć przeliczone kwoty."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"podatki_wplata_przeklasyfikuj:{numer}",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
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


@router.post("/podatki/wydruk-pit36")
def wydruk_pit36(request: Request, rok: str = Form(""), token_operacji: str = Form("")) -> Response:
    rok_wydruku = rok_z_napisu(rok or None, 0)
    if rok_wydruku == 0:
        raise HTTPException(status_code=400, detail="Brak roku.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        sciezka = wykonaj_lub_409(
            lambda: polecenia.zapisz_wydruk_pit36(
                kon.cfg, kon.conn, rok_wydruku, kontekst=kon.kontekst(f"strona: wydruk PIT-36 za {rok_wydruku}")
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

def _cel_z_formularza(korekta: str) -> int:
    """Pole „korekta” z formularza: puste to złożenie (CelZlozenia 1), `1` to
    korekta (CelZlozenia 2). Inna wartość nie jest z formularza programu."""
    if korekta == "":
        return 1
    if korekta == "1":
        return 2
    raise HTTPException(status_code=400, detail="Zły znacznik korekty.")


def _strona_xml(
    request: Request,
    kon: KontekstEkranu,
    rok: int,
    *,
    wynik: Any = None,
    blad: str = "",
    status: int = 200,
    korekta: str = "",
    uzasadnienie: str = "",
) -> Response:
    # `korekta` i `uzasadnienie` wracają do strony jako ukryte pola pobrania:
    # plik „Pobierz” musi być tym samym plikiem (ten sam cel i ten sam tekst).
    kontekst: dict[str, Any] = {
        "rok": str(rok),
        "blad": blad,
        "korekta": korekta,
        "uzasadnienie": uzasadnienie,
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
def plik_xml_pit36l(
    request: Request,
    rok: str = Form(""),
    token_operacji: str = Form(""),
    korekta: str = Form(""),
    uzasadnienie: str = Form(""),
) -> Response:
    rok_zeznania = _rok_formularza(rok)
    cel = _cel_z_formularza(korekta)
    tekst = uzasadnienie.strip()
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_xml_pit36l(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                kontekst=kon.kontekst(f"strona: plik XML PIT-36L za {rok_zeznania}"),
                cel_zlozenia=cel,
                uzasadnienie=tekst or None,
            )
        except ODMOWY_DOMENOWE as blad:
            return _strona_xml(request, kon, rok_zeznania, blad=odmowa_xml(blad), status=409)
        return _strona_xml(
            request, kon, rok_zeznania, wynik=wynik, korekta=korekta, uzasadnienie=tekst
        )


@router.post("/podatki/pit36l-xml/pobierz")
def pobierz_xml_pit36l(
    request: Request,
    rok: str = Form(""),
    sha256: str = Form(""),
    token_operacji: str = Form(""),
    korekta: str = Form(""),
    uzasadnienie: str = Form(""),
) -> Response:
    """Oddaje plik zapisany przez CLI/stronę. Plik powstaje na nowo z tych
    samych funkcji; gdy dane zmieniły się od wydruku, który widział
    właściciel (inny SHA-256), plik nie jest oddawany — strona pokazuje
    nowy wydruk do ponownego sprawdzenia. „Pobierz” zapisuje plik OD NOWA
    (jak CLI): przy odmowie poprzedni plik z tego roku dostaje nazwę
    `.nieaktualny` i strona pokazuje o tym notatkę usługi."""
    rok_zeznania = _rok_formularza(rok)
    if not SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    cel = _cel_z_formularza(korekta)
    tekst = uzasadnienie.strip()
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_xml_pit36l(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                kontekst=kon.kontekst(f"strona: pobranie pliku XML PIT-36L za {rok_zeznania}"),
                cel_zlozenia=cel,
                uzasadnienie=tekst or None,
            )
        except ODMOWY_DOMENOWE as blad:
            return _strona_xml(request, kon, rok_zeznania, blad=odmowa_xml(blad), status=409)
        if wynik.sha256 != sha256:
            return _strona_xml(
                request,
                kon,
                rok_zeznania,
                wynik=wynik,
                korekta=korekta,
                uzasadnienie=tekst,
                blad=(
                    "Dane zmieniły się od wygenerowania pliku (inny SHA-256) — plik zapisano na nowo (przycisk „Pobierz” zawsze zapisuje go od nowa). "
                    "Sprawdź wydruk kontrolny poniżej i pobierz plik jeszcze raz."
                ),
                status=409,
            )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))


# --- PIT-36 (skala podatkowa): dane zeznania i plik XML ---
#
# `POST /podatki/pit36-dane` zapisuje adres i małżonka (ta sama funkcja co okno
# i CLI `podatki pit36-dane ustaw`), `POST /podatki/pit36-xml` zapisuje plik
# zeznania (ta sama funkcja co CLI `podatki pit36-xml`). Obie trasy idą przez
# `operacje.jednorazowo`, więc powtórka z tym samym tokenem nie zapisuje drugi raz.
# Wynik to ścieżka i kwoty z pozycji wzoru albo tekst zapisu, bez danych osobowych,
# więc może trafić do `web.db`. Formę skali i JDG pilnuje usługa (odmowa domenowa).


def _wynik_pit36(wynik: dict[str, Any], stan: str) -> dict[str, Any]:
    return {
        "tekst": str(wynik.get("tekst", wynik.get("blad", ""))),
        "blad": "blad" in wynik,
        "powtorka": stan == "powtorka",
    }


def _pola_dane_pit36_strony(kon: KontekstEkranu, rok: int) -> dict[str, str]:
    """Zapisane dane PIT-36 do formularza strony; bez wiersza albo przy odmowie formularz pusty."""
    pola, _odmowa = odczyt_lub_odmowa(
        lambda: polecenia.pola_danych_pit36(
            kon.cfg, kon.conn, rok, kontekst=kon.kontekst(f"strona: dane zeznania PIT-36 za {rok}")
        )
    )
    return pola or {}


def _strona_pit36(
    request: Request,
    kon: KontekstEkranu,
    rok: int,
    *,
    dane: dict[str, Any] | None = None,
    status: int = 200,
) -> Response:
    kontekst: dict[str, Any] = {
        "rok": str(rok),
        "dane": dane,
        "token_pit36_xml": operacje.nowy_token(),
        "pola_dane_pit36": _pola_dane_pit36_strony(kon, rok),
        "token_pit36_dane": operacje.nowy_token(),
        "tokeny_wydrukow": {"pit36": operacje.nowy_token()},
        "powrot": "/podatki?" + urlencode({"karta": "roczne", "rok": str(rok)}),
    }
    return strona_ekranu(request, kon, "podatki/pit36.html", kontekst, status=status)


@router.post("/podatki/pit36-dane")
def dane_pit36(
    request: Request,
    rok: str = Form(""),
    token_operacji: str = Form(""),
    wojewodztwo: str = Form(""),
    powiat: str = Form(""),
    gmina: str = Form(""),
    miejscowosc: str = Form(""),
    kod_pocztowy: str = Form(""),
    nr_domu: str = Form(""),
    ulica: str = Form(""),
    nr_lokalu: str = Form(""),
    malzonek_nip: str = Form(""),
    malzonek_imie: str = Form(""),
    malzonek_nazwisko: str = Form(""),
    malzonek_data_urodzenia: str = Form(""),
    malzonek_przychod: str = Form(""),
    malzonek_koszty: str = Form(""),
    malzonek_zaliczka: str = Form(""),
    malzonek_skladki_spoleczne: str = Form(""),
    malzonek_sposob_zaliczek: str = Form(""),
    stan_cywilny: str = Form(""),
    malzonek_osobno_dochod: str = Form(""),
    malzonek_osobno_skladki_spoleczne: str = Form(""),
    usun_malzonka_osobno: str = Form(""),
) -> Response:
    rok_zeznania = _rok_formularza(rok)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.zapisz_dane_pit36(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                kontekst=kon.kontekst(f"strona: dane zeznania PIT-36 za {rok_zeznania}"),
                wojewodztwo=wojewodztwo,
                powiat=powiat,
                gmina=gmina,
                miejscowosc=miejscowosc,
                kod_pocztowy=kod_pocztowy,
                nr_domu=nr_domu,
                ulica=ulica,
                nr_lokalu=nr_lokalu,
                malzonek_nip=malzonek_nip,
                malzonek_imie=malzonek_imie,
                malzonek_nazwisko=malzonek_nazwisko,
                malzonek_data_urodzenia=malzonek_data_urodzenia,
                malzonek_przychod=malzonek_przychod,
                malzonek_koszty=malzonek_koszty,
                malzonek_zaliczka=malzonek_zaliczka,
                malzonek_skladki_spoleczne=malzonek_skladki_spoleczne,
                malzonek_sposob_zaliczek=malzonek_sposob_zaliczek,
                stan_cywilny=stan_cywilny,
                malzonek_osobno_dochod=malzonek_osobno_dochod,
                malzonek_osobno_skladki_spoleczne=malzonek_osobno_skladki_spoleczne,
                usun_malzonka_osobno=usun_malzonka_osobno,
            )
            return {"tekst": f"Dane zeznania PIT-36 za {rok_zeznania} zapisane."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "podatki_pit36_dane",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona_pit36(
            request, kon, rok_zeznania, dane=_wynik_pit36(wynik, stan), status=409 if stan == "w_toku" else 200
        )


@router.post("/podatki/pit36-xml")
def plik_xml_pit36(
    request: Request,
    rok: str = Form(""),
    token_operacji: str = Form(""),
    korekta: str = Form(""),
    uzasadnienie: str = Form(""),
) -> Response:
    """Zapisuje plik zeznania i pokazuje stronę z wydrukiem i przyciskiem pobrania. Zapis nie idzie
    przez `operacje.jednorazowo`: wynik niesie ścieżkę i SHA-256, a powtórny zapis daje te same bajty."""
    rok_zeznania = _rok_formularza(rok)
    cel = _cel_z_formularza(korekta)
    tekst = uzasadnienie.strip()
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_xml_pit36(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                kontekst=kon.kontekst(f"strona: plik XML PIT-36 za {rok_zeznania}"),
                cel_zlozenia=cel,
                uzasadnienie=tekst or None,
            )
        except ODMOWY_DOMENOWE as blad:
            return _strona_pit36_xml(
                request,
                kon,
                rok_zeznania,
                blad=odmowa_xml(blad, polecenie_cli="podatki pit36-xml"),
                korekta=korekta,
                uzasadnienie=tekst,
            )
        return _strona_pit36_xml(
            request, kon, rok_zeznania, wynik=wynik, korekta=korekta, uzasadnienie=tekst
        )


# --- DRA w KEDU 5.7 ---
#
# Plik KEDU z deklaracją ZUS DRA za miesiąc, ten sam kształt co plik XML
# PIT-36L wyżej: `POST /podatki/dra-kedu/podglad` pokazuje wydruk bez zapisu,
# `POST /podatki/dra-kedu` zapisuje plik (z SHA-256 podglądu, odmowa przy zmianie danych),
# `POST /podatki/dra-kedu/pobierz` oddaje plik (409 przy zmianie danych od podglądu, bez nadpisania).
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
    korekta: bool = False,
    zapisano: bool = True,
    stanowiska_fep: str = "",
) -> Response:
    kontekst: dict[str, Any] = {
        "okres": okres,
        "korekta": "1" if korekta else "",
        "blad": blad,
        "wydruk": polecenia.wydruk_kontrolny_dra_kedu(wynik, zapisano=zapisano) if wynik is not None else "",
        "zapisano": zapisano,
        # VIII.02 wraca do formularzy, bo zapis i pobranie muszą dać te same bajty co podgląd.
        "stanowiska_fep": stanowiska_fep,
        "sciezka": str(wynik.sciezka) if wynik is not None else "",
        "sha256": wynik.sha256 if wynik is not None else "",
        "zdanie_importu": polecenia.ZDANIE_IMPORT_DRA_KEDU,
        "token_pobrania": operacje.nowy_token(),
        "token_zapisu": operacje.nowy_token(),
        "token_odnotowania": operacje.nowy_token(),
        "dzis": kon.teraz.date().isoformat(),
        "powrot": "/podatki" + _adres(okres, "skladka"),
    }
    return strona_ekranu(request, kon, "podatki/dra_kedu.html", kontekst, status=status)


@router.post("/podatki/dra-kedu/podglad")
def podglad_dra_kedu(
    request: Request, okres: str = Form(""), korekta: str = Form(""), stanowiska_fep: str = Form("")
) -> Response:
    """Pokazuje DRA bez zapisu pliku (ta sama funkcja co CLI `zus dra-kedu --podglad`). Zapis idzie osobnym POST-em
    na `/podatki/dra-kedu` z SHA-256 tego podglądu, więc plik na dysku ma dokładnie to, co pokazano."""
    okres_dra = okres_formularza(okres)
    korekta_dra = korekta == "1"
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.podglad_dra_kedu(
                kon.cfg,
                kon.conn,
                okres_dra,
                kontekst=kon.kontekst(f"strona: podgląd DRA KEDU za {okres_dra}"),
                korekta=korekta_dra,
                stanowiska_fep_tekst=stanowiska_fep,
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = odmowa_xml(blad, wstep=_ODMOWA_DRA, polecenie_cli="zus dra-kedu --podglad")
            return _strona_dra(
                request, kon, okres_dra, blad=odmowa, status=409, korekta=korekta_dra, zapisano=False,
                stanowiska_fep=stanowiska_fep,
            )
        return _strona_dra(
            request, kon, okres_dra, wynik=wynik, korekta=korekta_dra, zapisano=False,
            stanowiska_fep=stanowiska_fep,
        )


@router.post("/podatki/dra-kedu")
def plik_dra_kedu(
    request: Request,
    okres: str = Form(""),
    token_operacji: str = Form(""),
    korekta: str = Form(""),
    sha256: str = Form(""),
    stanowiska_fep: str = Form(""),
) -> Response:
    """Zapis pliku DRA. Z `sha256` (skrót podglądu) zapis odmawia, gdy dane DRA się zmieniły od podglądu."""
    okres_dra = okres_formularza(okres)
    korekta_dra = korekta == "1"
    if sha256 and not SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 podglądu.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_dra_kedu(
                kon.cfg,
                kon.conn,
                okres_dra,
                kontekst=kon.kontekst(f"strona: plik DRA KEDU za {okres_dra}"),
                korekta=korekta_dra,
                stanowiska_fep_tekst=stanowiska_fep,
                oczekiwany_sha256=sha256 or None,
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = odmowa_xml(blad, wstep=_ODMOWA_DRA, polecenie_cli="zus dra-kedu")
            return _strona_dra(
                request, kon, okres_dra, blad=odmowa, status=409, korekta=korekta_dra, stanowiska_fep=stanowiska_fep
            )
        return _strona_dra(
            request, kon, okres_dra, wynik=wynik, korekta=korekta_dra, stanowiska_fep=stanowiska_fep
        )


@router.post("/podatki/dra-kedu/pobierz")
def pobierz_dra_kedu(
    request: Request,
    okres: str = Form(""),
    sha256: str = Form(""),
    token_operacji: str = Form(""),
    korekta: str = Form(""),
    stanowiska_fep: str = Form(""),
) -> Response:
    """Oddaje plik DRA, który właściciel widział na wydruku. Zmiana danych od podglądu daje 409 przed zapisem:
    plik na dysku zostaje nietknięty, a wydruk się nie zmienia."""
    okres_dra = okres_formularza(okres)
    korekta_dra = korekta == "1"
    if not SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_dra_kedu(
                kon.cfg,
                kon.conn,
                okres_dra,
                kontekst=kon.kontekst(f"strona: pobranie pliku DRA KEDU za {okres_dra}"),
                korekta=korekta_dra,
                stanowiska_fep_tekst=stanowiska_fep,
                oczekiwany_sha256=sha256,
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = odmowa_xml(blad, wstep=_ODMOWA_DRA, polecenie_cli="zus dra-kedu")
            return _strona_dra(
                request, kon, okres_dra, blad=odmowa, status=409, korekta=korekta_dra, stanowiska_fep=stanowiska_fep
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
    okres_dra = okres_formularza(okres)
    if not SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    if not zlozono.strip():
        raise HTTPException(status_code=400, detail="Podaj datę złożenia (RRRR-MM-DD).")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            zdanie = polecenia.odnotuj_zlozenie_dra_kedu(
                kon.cfg,
                kon.conn,
                okres_dra,
                kontekst=kon.kontekst(f"strona: odnotowanie złożenia DRA za {okres_dra}"),
                zlozono=zlozono.strip(),
                identyfikator=identyfikator.strip() or None,
                oczekiwany_sha256=sha256,
            )
            return {
                "tekst": f"{zdanie} SHA-256 pliku {sha256}."
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "dra_kedu_odnotuj",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return odpowiedz_wyniku(request, "Rejestr złożeń", wynik, stan)


# --- Wspólnik jednoosobowej spółki z o.o. (kod 05 43 00): wpis i wykreślenie w KRS, składka zdrowotna ---
#
# Każdy POST woła funkcję z `klienci/polecenia`, którą woła też CLI `podatki wspolnik-*`. Zapis to POST z tokenem
# operacji (powtórka nie zapisuje drugi raz); odczyt składki nie zapisuje niczego.


def _odpowiedz_okresu_wspolnika(request: Request, wynik: dict[str, str], stan: str) -> Response:
    """Odpowiedź karty okresów wspólnika. Zmiana z uwagą o korekcie DRA (`uwagi` w wyniku) zostaje na ekranie: bez
    przeładowania (`HX-Refresh`) i z odsyłaczem „Odśwież widok”, bo przeładowanie zgubiłoby uwagę do przepisania.
    Samo potwierdzenie zmiany przeładowuje widok."""
    ma_uwagi = bool(wynik.get("uwagi"))
    return odpowiedz_wyniku(
        request,
        "Wspólnik jednoosobowej spółki z o.o.",
        wynik,
        stan,
        odswiez_widok=not ma_uwagi,
        odswiez=EKRAN.sciezka if ma_uwagi else "",
    )


@router.post("/podatki/wspolnik/okres")
def zapisz_okres_wspolnika_strona(
    request: Request,
    obowiazuje_od: str = Form(""),
    obowiazuje_do: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
    token_operacji: str = Form(""),
) -> Response:
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_nowy, uwagi = polecenia.zapisz_okres_wspolnika(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: wpis wspólnika do KRS"),
                obowiazuje_od_tekst=obowiazuje_od.strip(),
                obowiazuje_do_tekst=obowiazuje_do.strip() or None,
                potwierdzam_korekte_dra=potwierdzam_korekte_dra,
            )
            return {"tekst": " ".join((f"Zapisano wpis wspólnika do KRS (okres nr {id_nowy}).", *uwagi)), "uwagi": " ".join(uwagi)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "wspolnik_okres",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return _odpowiedz_okresu_wspolnika(request, wynik, stan)


@router.post("/podatki/wspolnik/zamknij")
def zamknij_okres_wspolnika_strona(
    request: Request,
    obowiazuje_do: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
    token_operacji: str = Form(""),
) -> Response:
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_okresu, uwagi = polecenia.zamknij_okres_wspolnika(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: wykreślenie wspólnika z KRS"),
                obowiazuje_do_tekst=obowiazuje_do.strip(),
                potwierdzam_korekte_dra=potwierdzam_korekte_dra,
            )
            return {"tekst": " ".join((f"Zapisano wykreślenie wspólnika z KRS (okres nr {id_okresu}).", *uwagi)), "uwagi": " ".join(uwagi)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "wspolnik_zamknij",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return _odpowiedz_okresu_wspolnika(request, wynik, stan)


@router.post("/podatki/wspolnik/tytul")
def ustaw_tytul_skladek_wspolnika_strona(
    request: Request,
    tytul_skladek: str = Form(""),
    od_poczatku: bool = Form(False),
    potwierdzam_korekte_dra: bool = Form(False),
    token_operacji: str = Form(""),
) -> Response:
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            tekst = polecenia.ustaw_tytul_skladek_wspolnika(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: tytuł składek wspólnika"),
                tytul_skladek_tekst=tytul_skladek.strip(),
                od_poczatku=od_poczatku,
                potwierdzam_korekte_dra=potwierdzam_korekte_dra,
            )
            return {"tekst": tekst}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "wspolnik_tytul",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return odpowiedz_wyniku(request, "Wspólnik jednoosobowej spółki z o.o.", wynik, stan, odswiez_widok=True)


@router.post("/podatki/wspolnik/chorobowa")
def ustaw_chorobowa_wspolnika_strona(
    request: Request,
    chorobowa: str = Form(""),
    od_miesiaca: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
    potwierdzam_date_z_wniosku: bool = Form(False),
    token_operacji: str = Form(""),
) -> Response:
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            komunikat = polecenia.ustaw_chorobowa_wspolnika(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: dobrowolna chorobowa wspólnika"),
                chorobowa_tekst=chorobowa.strip(),
                od_miesiaca_tekst=od_miesiaca.strip() or None,
                potwierdzam_korekte_dra=potwierdzam_korekte_dra,
                potwierdzam_date_z_wniosku=potwierdzam_date_z_wniosku,
            )
            return {"tekst": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "wspolnik_chorobowa",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return odpowiedz_wyniku(request, "Wspólnik jednoosobowej spółki z o.o.", wynik, stan, odswiez_widok=True)


@router.post("/podatki/wspolnik/popraw")
def popraw_okres_wspolnika_strona(
    request: Request,
    okres_id: int = Form(...),
    obowiazuje_od: str = Form(""),
    obowiazuje_do: str = Form(""),
    okres_trwa: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
    zgloszenie_nieaktualne: bool = Form(False),
    token_operacji: str = Form(""),
) -> Response:
    # Pusta data nie znaczy okresu bez końca: okres trwa tylko przy zaznaczeniu, a data razem z zaznaczeniem to sprzeczność.
    wykreslenie = obowiazuje_do.strip()
    if okres_trwa and wykreslenie:
        raise HTTPException(status_code=400, detail="Okres trwa i wykreślenie z KRS: zaznacz jedno, nie oba.")
    if not okres_trwa and not wykreslenie:
        raise HTTPException(status_code=400, detail="Podaj wykreślenie z KRS albo zaznacz „okres trwa”.")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_okresu, uwagi = polecenia.popraw_okres_wspolnika(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: poprawa okresu wspólnika"),
                okres_id=okres_id,
                obowiazuje_od_tekst=obowiazuje_od.strip(),
                obowiazuje_do_tekst=wykreslenie,
                potwierdzam_korekte_dra=potwierdzam_korekte_dra,
                zgloszenie_niewyslane_albo_skorygowane=zgloszenie_nieaktualne,
            )
            return {"tekst": " ".join((f"Poprawiono okres wspólnika nr {id_okresu}.", *uwagi)), "uwagi": " ".join(uwagi)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "wspolnik_popraw",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return _odpowiedz_okresu_wspolnika(request, wynik, stan)


@router.post("/podatki/wspolnik/usun")
def usun_okres_wspolnika_strona(
    request: Request,
    okres_id: int = Form(...),
    potwierdzam_korekte_dra: bool = Form(False),
    token_operacji: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_okresu, uwagi = polecenia.usun_okres_wspolnika(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: usunięcie okresu wspólnika"),
                okres_id=okres_id,
                potwierdzam_korekte_dra=potwierdzam_korekte_dra,
            )
            return {"tekst": " ".join((f"Usunięto okres wspólnika nr {id_okresu}.", *uwagi)), "uwagi": " ".join(uwagi)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "wspolnik_usun",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return _odpowiedz_okresu_wspolnika(request, wynik, stan)


@router.post("/podatki/wspolnik/skladka")
def skladka_wspolnika_strona(request: Request, miesiac: str = Form("")) -> Response:
    """Składka zdrowotna wspólnika za miesiąc. Odczyt: bez tokenu, bez zapisu."""
    with otworz(request, EKRAN) as kon:
        try:
            tekst = polecenia.pobierz_skladke_zdrowotnej_wspolnika(
                kon.cfg,
                kon.conn,
                miesiac.strip(),
                kontekst=kon.kontekst("strona: składka zdrowotna wspólnika"),
            )
        except ODMOWY_DOMENOWE as blad:
            return odpowiedz_wyniku(request, "Składka zdrowotna wspólnika", {"blad": str(blad)}, "wykonano")
    return odpowiedz_wyniku(request, "Składka zdrowotna wspólnika", {"tekst": tekst}, "wykonano")


def _odpowiedz_zlecenia(request: Request, zlec: Callable[[], kolejka.Zadanie], *, odnow_token: str) -> Response:
    """Fragment stanu zadania albo odmowa kolejki (409 konflikt tokenu, 400 reszta). `odnow_token` (id pola
    `token_operacji` formularza) dostaje nowy token, gdy zadanie się zakończy: kolejne zlecenie z tym formularzem
    jest wtedy nowym zadaniem, a nie powtórką poprzedniego z innymi danymi (409)."""
    try:
        zadanie = zlec()
    except KolejkaError as blad:
        if blad.kod == "kolejka.konflikt_tokenu":
            return fragment_zadania(request, None, blad=str(blad), status=409)
        return fragment_zadania(request, None, blad=str(blad), status=400)
    return fragment_zadania(request, zadanie, odnow_token=odnow_token)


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
    (`ui.js` wstawia fragment odmowy do celu), nie surowy JSON."""
    try:
        rok_zeznania = _rok_formularza(rok)
        if sha256 and not SKROT_SHA256.fullmatch(sha256):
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
            odnow_token="tok-wysylka",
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
            # Kolejka oddaje to samo zadanie dla tego samego tokenu i numeru: po zakończonym sprawdzeniu token
            # formularza zmienia się, więc kolejne sprawdzenie tego numeru zleca nowe zadanie.
            odnow_token="tok-edeklaracje-status",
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

            # Odmowa pliku wraca jako wynik `blad`, nie wyjątek, a poprawiony plik ma inny skrót: zwolnienie
            # tokenu nie jest tu potrzebne.
            wynik, stan = operacje.jednorazowo(
                kon.ust, "edeklaracje_plik", token_operacji, wykonaj, skrot_danych=request.state.skrot_danych
            )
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


# --- XML PIT-36(32) za rok, z ulgami (migracja 0218) ---
#
# Strona zeznania PIT-36(32) w XML: `GET /podatki/pit36-xml` pokazuje ulgi za rok i
# formularze; `POST /podatki/pit36-xml` zapisuje plik (ta sama funkcja co CLI
# `podatki pit36-xml --rok`), `POST /podatki/pit36-xml/pobierz` oddaje zapisany plik
# po sprawdzeniu SHA-256, a `POST /podatki/pit36-xml/ulga` i `.../ulga/usun` wpisują
# i usuwają ulgi (ta sama funkcja co CLI `podatki pit36-ulgi`). Wszystkie POST z
# tokenem operacji; strona niczego nie wysyła do urzędu.

def _strona_pit36_xml(
    request: Request,
    kon: KontekstEkranu,
    rok: int,
    *,
    wynik: Any = None,
    blad: str = "",
    komunikat_ulgi: str = "",
    powtorka_ulgi: bool = False,
    status: int = 200,
    korekta: str = "",
    uzasadnienie: str = "",
) -> Response:
    ulgi = polecenia.pokaz_ulgi_pit36(
        kon.cfg, kon.conn, rok, kontekst=kon.kontekst(f"strona: ulgi PIT-36 za {rok}")
    )
    # `korekta` i `uzasadnienie` wracają do strony jako ukryte pola pobrania, jak w PIT-36L.
    kontekst: dict[str, Any] = {
        "rok": str(rok),
        "blad": blad,
        "komunikat_ulgi": komunikat_ulgi,
        "powtorka_ulgi": powtorka_ulgi,
        "korekta": korekta,
        "uzasadnienie": uzasadnienie,
        "prog_uzasadnienia_korekty": kwota(
            polecenia.pobierz_prog_uzasadnienia_korekty(
                kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: próg uzasadnienia za {rok}")
            )
        ),
        "wydruk": polecenia.wydruk_kontrolny_xml_pit36(wynik) if wynik is not None else "",
        "sciezka": str(wynik.sciezka) if wynik is not None else "",
        "sha256": wynik.sha256 if wynik is not None else "",
        "ulgi": ulgi,
        "token_pobrania": operacje.nowy_token(),
        "token_zeznania": operacje.nowy_token(),
        "token_ulgi": operacje.nowy_token(),
        "powrot": "/podatki?" + urlencode({"karta": "roczne", "rok": str(rok)}),
    }
    return strona_ekranu(request, kon, "podatki/pit36_xml.html", kontekst, status=status)


@router.get("/podatki/pit36-xml")
def strona_pit36_xml(request: Request, rok: str = "") -> Response:
    rok_zeznania = _rok_formularza(rok)
    with otworz(request, EKRAN) as kon:
        return _strona_pit36_xml(request, kon, rok_zeznania)


@router.post("/podatki/pit36-xml/pobierz")
def pobierz_xml_pit36(
    request: Request,
    rok: str = Form(""),
    sha256: str = Form(""),
    token_operacji: str = Form(""),
    korekta: str = Form(""),
    uzasadnienie: str = Form(""),
) -> Response:
    """Oddaje plik zapisany przez CLI/stronę. Plik powstaje na nowo z tych samych
    funkcji; gdy dane zmieniły się od wydruku (inny SHA-256), plik nie jest oddawany."""
    rok_zeznania = _rok_formularza(rok)
    if not SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    cel = _cel_z_formularza(korekta)
    tekst = uzasadnienie.strip()
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_xml_pit36(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                kontekst=kon.kontekst(f"strona: pobranie pliku XML PIT-36 za {rok_zeznania}"),
                cel_zlozenia=cel,
                uzasadnienie=tekst or None,
            )
        except ODMOWY_DOMENOWE as blad:
            return _strona_pit36_xml(
                request,
                kon,
                rok_zeznania,
                blad=odmowa_xml(blad, polecenie_cli="podatki pit36-xml"),
                status=409,
                korekta=korekta,
                uzasadnienie=tekst,
            )
        if wynik.sha256 != sha256:
            return _strona_pit36_xml(
                request,
                kon,
                rok_zeznania,
                wynik=wynik,
                korekta=korekta,
                uzasadnienie=tekst,
                blad=(
                    "Dane zmieniły się od wygenerowania pliku (inny SHA-256) — plik zapisano na nowo. "
                    "Sprawdź wydruk kontrolny i pobierz plik jeszcze raz."
                ),
                status=409,
            )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/podatki/pit36-xml/ulga")
def dodaj_ulge_pit36_strona(
    request: Request,
    rok: str = Form(""),
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    imie: str = Form(""),
    nazwisko: str = Form(""),
    data_urodzenia: str = Form(""),
    pesel: str = Form(""),
    miesiace: str = Form(""),
    odlicza: str = Form("podatnik"),
    samotnie_wychowuje: str = Form(""),
    ma_orzeczenie: str = Form(""),
    data_wplaty: str = Form(""),
    kwota: str = Form(""),
    rodzaj_darowizny: str = Form(""),
    nazwa: str = Form(""),
    identyfikator: str = Form(""),
    kraj: str = Form("PL"),
    wydatki: str = Form(""),
    rok_pierwszego: str = Form(""),
) -> Response:
    rok_zeznania = _rok_formularza(rok)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.dodaj_ulge_pit36(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                rodzaj,
                kontekst=kon.kontekst(f"strona: ulga PIT-36 ({rodzaj}) za {rok_zeznania}"),
                imie=imie,
                nazwisko=nazwisko,
                data_urodzenia=data_urodzenia,
                pesel=pesel,
                miesiace=miesiace,
                odlicza=odlicza,
                samotnie_wychowuje=samotnie_wychowuje,
                ma_orzeczenie=ma_orzeczenie,
                data_wplaty=data_wplaty,
                kwota=kwota,
                rodzaj_darowizny=rodzaj_darowizny,
                nazwa=nazwa,
                identyfikator=identyfikator,
                kraj=kraj,
                wydatki=wydatki,
                rok_pierwszego=rok_pierwszego,
            )
            return {"tekst": f"Zapisano ulgę ({rodzaj}) za {rok_zeznania}."}

        # Odświeżenie strony ponawia POST z tym samym tokenem: wtedy zwracany jest wynik pierwszego zapisu.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "podatki_pit36_ulga",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        if "blad" in wynik:
            return _strona_pit36_xml(request, kon, rok_zeznania, blad=wynik["blad"], status=409)
        return _strona_pit36_xml(
            request, kon, rok_zeznania, komunikat_ulgi=wynik["tekst"], powtorka_ulgi=stan == "powtorka"
        )


@router.post("/podatki/pit36-xml/ulga/usun")
def usun_ulge_pit36_strona(
    request: Request,
    rok: str = Form(""),
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    id_wpisu: str = Form(""),
) -> Response:
    rok_zeznania = _rok_formularza(rok)
    operacje.sprawdz_token(token_operacji)
    if id_wpisu.strip() and not id_wpisu.strip().isdigit():
        raise HTTPException(status_code=400, detail="Numer wpisu ulgi: liczba.")
    numer = int(id_wpisu) if id_wpisu.strip() else None
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.usun_ulge_pit36(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                rodzaj,
                numer,
                kontekst=kon.kontekst(f"strona: usunięcie ulgi PIT-36 ({rodzaj}) za {rok_zeznania}"),
            )
            return {"tekst": f"Usunięto wpis ({rodzaj}) za {rok_zeznania}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "podatki_pit36_ulga_usun",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        if "blad" in wynik:
            return _strona_pit36_xml(request, kon, rok_zeznania, blad=wynik["blad"], status=409)
        return _strona_pit36_xml(
            request, kon, rok_zeznania, komunikat_ulgi=wynik["tekst"], powtorka_ulgi=stan == "powtorka"
        )
