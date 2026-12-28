"""Pulpit (ekran `pulpit`): stan roku, terminy, luki, blokady, kroki procesu.

Jedno wywołanie `klienci.polecenia.pobierz_dane_pulpitu` (ten sam adapter co
okno) daje wszystkie cztery sekcje; strona zamienia je na napisy i niczego
nie liczy. Zero na tym ekranie jest twierdzeniem, nie brakiem danych —
dlatego, jak w oknie, kroki procesu miesięcznego są NAWIGACJĄ (bez stanów,
których `DanePulpitu` nie zawiera), a „NIE WIADOMO” nie bywa zastępowane
zerem. Kafle kwot pokazują pola ostatniego miesiąca z wpisami (bez sum
rocznych — roczne liczy ekran Podatki).

Dwie operacje szkieletu 1c zostają: „Sprawdź integralność bazy”
i zlecenie
sprawdzenia kontrahenta na białej liście przez kolejkę (`trasy/zadania.py`).

Tor księgowy: karta „Stan księgi” (miesiące z kwotami, remanent) dotyczy
KPiR; podmiot na księgach handlowych jej nie dostaje, a luki nazywają się
„miesiące bez dekretów” — rozstrzyga `prowadzi_ksiegi_handlowe(cfg)`.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.backup import opis_integralnosci
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.pulpit import NAPIS_KOMPLETNOSCI_NIE_LICZONEJ, NAPIS_LUK_NIE_LICZONYCH
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import rok_domyslny_ekranu
from eliczydlo.web.ekrany import Ekran, lata_do_wyboru, otworz, rok_z_napisu, sciezka_ekranu, strona_ekranu
from eliczydlo.web.formaty import kwota
from eliczydlo.web.strony import SZABLONY

router = APIRouter()
EKRAN = Ekran(klucz="pulpit", sciezka="/", pokrywa=("wybor_roku", "ekran_awaryjny"))

#: Siedem kroków procesu miesięcznego: (etykieta, klucz ekranu). Lustro
#: `gui/screens/pulpit.py::KROKI` (zgodność etykiet i kolejności pilnuje
#: test AST).
KROKI = (
    ("Dokumenty", "dokumenty"),
    ("Bank", "bank"),
    ("Kontrola", "kontrola_miesiaca"),
    ("Wyliczenia", "wyliczenia_miesiaca"),
    ("Wysyłki", "wysylki_miesiaca"),
    ("Płatności", "platnosci_miesiaca"),
    ("Zamknięcie", "zamkniecie_krok7"),
)


def za_ile_dni(dni: int) -> str:
    """Odległość terminu od dziś jako napis (N z adaptera, szablon nie liczy)."""
    if dni == 0:
        return "dziś"
    if dni == 1:
        return "jutro"
    if dni > 1:
        return f"za {dni} dni"
    if dni == -1:
        return "wczoraj"
    return f"{-dni} dni temu"


def pilnosc_terminu(dni: int) -> str:
    """Kolor plakietki terminu: ≤3 dni czerwona, ≤7 pomarańczowa, dalej szara."""
    if dni <= 3:
        return "blad"
    if dni <= 7:
        return "uwaga"
    return "neutralny"


def widok_pulpitu(dane: Any, *, handlowe: bool, dzisiaj: date) -> dict[str, Any]:
    """Dane pulpitu jako gotowe napisy — te same zdania co okno. Słupek
    przychodu (`<meter>`) dostaje wartość i maksimum roku jako napisy
    z kropką dziesiętną; „za N dni” liczy się tu, nie w szablonie."""
    maks = max((m.przychod for m in dane.stan.miesiace), default=None)
    miesiace = [
        {
            "miesiac": m.miesiac,
            "status": "ZAMKNIĘTY" if m.zamkniety else "otwarty",
            "status_rodzaj": "ok" if m.zamkniety else "neutralny",
            "przychod": kwota(m.przychod),
            "koszty": kwota(m.koszty),
            "miernik": str(m.przychod) if m.przychod > 0 else "0",
            "miernik_max": str(maks) if maks is not None and maks > 0 else "1",
        }
        for m in dane.stan.miesiace
    ]
    bez_wpisow = len(dane.miesiace_bez_wpisow)
    if dane.ryczalt:
        # Ryczałt nie ma KPiR: kompletność liczy usługa z ewidencji przychodów.
        z_wpisami = dane.miesiace_z_dekretami
        wszystkie = dane.miesiace_w_zakresie
        napis_bez = (
            f"{bez_wpisow} mies. bez przychodu w ewidencji."
            if bez_wpisow
            else "Każdy miesiąc do dziś ma przychód w ewidencji."
        )
    else:
        z_wpisami = len(dane.stan.miesiace)
        wszystkie = z_wpisami + bez_wpisow
        napis_bez = f"{bez_wpisow} mies. bez ani jednego wpisu"
    ostatni = dane.stan.miesiace[-1] if dane.stan.miesiace else None
    do_sprawdzenia = dane.do_sprawdzenia
    terminy = []
    for t in dane.terminy:
        dni = (t.data - dzisiaj).days
        terminy.append(
            {"data": t.data.isoformat(), "opis": t.opis, "za_ile": za_ile_dni(dni), "pilnosc": pilnosc_terminu(dni), "dni": dni}
        )
    najblizszy = next((t for t in terminy if t["dni"] >= 0), None)
    return {
        "rok": str(dane.rok),
        "automat": dane.automat_pobierania or "",
        "pokaz_ksiege": not handlowe,
        "remanent": (
            "Remanent początkowy: TAK"
            if dane.stan.remanent_istnieje
            else "Remanent początkowy: BRAK — wymagany przed jakimkolwiek wpisem"
        ),
        "remanent_rodzaj": "ok" if dane.stan.remanent_istnieje else "blad",
        "miesiace": miesiace,
        "brak_miesiecy": "Brak wpisów KPIR w tym roku.",
        "terminy": terminy,
        "uwaga_terminow": dane.terminy_uwaga,
        "po_terminie": [
            {"opis": z.zdanie, "dni": z.dni_po_terminie, "termin": z.termin.isoformat()}
            for z in (dane.zaleglosci.pozycje if dane.zaleglosci is not None else ())
        ],
        "nie_ustalono": list(dane.zaleglosci_nie_ustalono),
        "naglowek_luk": (
            "Miesiące bez przychodu w ewidencji"
            if dane.ryczalt
            else "Miesiące bez dekretów" if handlowe else "Miesiące bez wpisów"
        ),
        "luki": list(dane.miesiace_bez_wpisow),
        "luki_napis": (
            "Brak luk do dziś." if dane.miesiace_liczone else (dane.powod_nieliczenia or NAPIS_LUK_NIE_LICZONYCH)
        ),
        "blokady": list(dane.blokady),
        "kafle": {
            "przychod": kwota(ostatni.przychod) if ostatni is not None else "",
            "koszty": kwota(ostatni.koszty) if ostatni is not None else "",
            "miesiac_kwot": ostatni.miesiac if ostatni is not None else "",
            "liczone": dane.miesiace_liczone,
            "napis_nieliczone": dane.powod_nieliczenia or NAPIS_KOMPLETNOSCI_NIE_LICZONEJ,
            "z_wpisami": str(z_wpisami),
            "wszystkie": str(wszystkie),
            "bez_wpisow": str(bez_wpisow),
            "napis_bez": napis_bez,
            "blokady": str(len(dane.blokady)),
            "sa_blokady": bool(dane.blokady),
            "termin": najblizszy,
        },
        "stopka_zrodlo": f"Źródło: lokalna baza programu, rok {dane.rok}. Bez odpytywania KSeF, e-US ani białej listy.",
        "stopka_stan": f"{do_sprawdzenia} do sprawdzenia" if do_sprawdzenia else "Nic nie wymaga uwagi",
        "stan_rodzaj": "uwaga" if do_sprawdzenia else "ok",
    }


@router.get(EKRAN.sciezka)
def pulpit(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(request.query_params.get("rok"), rok_domyslny_ekranu(request, kon))
        dane = polecenia.pobierz_dane_pulpitu(
            kon.cfg, kon.conn, rok, kontekst=kon.kontekst("pulpit"), dzisiaj=kon.teraz.date()
        )
        handlowe = prowadzi_ksiegi_handlowe(kon.cfg)
        kroki = [
            {"numer": str(numer), "etykieta": etykieta, "adres": sciezka_ekranu(request, klucz, kon.cfg) or ""}
            for numer, (etykieta, klucz) in enumerate(KROKI, start=1)
        ]
    return strona_ekranu(
        request,
        kon,
        "pulpit.html",
        {
            "lata": lata_do_wyboru(kon.rok_biezacy, rok),
            "dzisiaj": kon.teraz.date().isoformat(),
            "kroki": kroki,
            "token_integralnosci": operacje.nowy_token(),
            "token_bialej_listy": operacje.nowy_token(),
            **widok_pulpitu(dane, handlowe=handlowe, dzisiaj=kon.teraz.date()),
        },
    )


@router.post("/pulpit/integralnosc")
def sprawdz_integralnosc(request: Request, token_operacji: str = Form("")) -> Response:
    with otworz(request) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.sprawdz_integralnosc_bazy(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: sprawdź integralność bazy"),
            )
            return {"wynik": opis_integralnosci(wynik), "uszkodzona": wynik != "ok"}

        # Bez zwolnienia tokenu: formularz nie ma pól, więc poprawionych danych z tym tokenem nie ma. Odmowa zostaje
        # wynikiem tokenu, a ponowne sprawdzenie idzie z nowym tokenem strony.
        wynik, stan = operacje.jednorazowo(
            kon.ust, "integralnosc", token_operacji, wykonaj, skrot_danych=request.state.skrot_danych,
        )
    uszkodzona = bool(wynik.get("uszkodzona"))
    return SZABLONY.TemplateResponse(
        request,
        "_wynik.html",
        {
            "tytul": "Integralność bazy",
            "tekst": str(wynik.get("wynik", wynik.get("blad", ""))),
            "linie": str(wynik.get("wynik", "")).splitlines() if uszkodzona else [],
            "blad": "blad" in wynik or uszkodzona,
            "powtorka": stan == "powtorka",
        },
        status_code=409 if stan == "w_toku" else 200,
    )
