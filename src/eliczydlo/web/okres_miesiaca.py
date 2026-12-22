"""Wspólne drobiazgi ekranów „Rozliczenie miesiąca” i podatków miesięcznych
: okres `RRRR-MM` z zapytania, widoki stanu rozliczenia jako
napisy i odpowiedź z wynikiem operacji.

Nic tu nie liczy i nie rozstrzyga o księgach (reguły 12, 13, 16): okres
jest tylko sprawdzany co do kształtu (miesiąc 01–12), a dane stanu
przychodzą z `klienci.polecenia` i są zamieniane na słowniki napisów.
Wartość domyślna okresu (poprzedni miesiąc kalendarzowy) służy wyłącznie
do wyświetlenia — do urzędu nic z niej nie idzie, bo operacje mutujące
dostają okres z formularza, który go jawnie niesie.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, TypeVar
from urllib.parse import urlencode

from fastapi import HTTPException, Request
from fastapi.responses import Response

from eliczydlo.core.config import Konfiguracja
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import sciezka_ekranu
from eliczydlo.web.formaty import ODMOWY_DOMENOWE, opis_odmowy
from eliczydlo.web.strony import SZABLONY

_OKRES = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")
_ROK_MIN = 2000
_ROK_MAX = 2100

_T = TypeVar("_T")


def okres_z_napisu(tekst: str | None, domyslny: str) -> str:
    """Okres `RRRR-MM` z zapytania albo pola formularza; brak = `domyslny`.
    Zły kształt albo rok spoza 2000–2100 to 400, nie zgadywanie."""
    if tekst is None or not tekst.strip():
        return domyslny
    tekst = tekst.strip()
    trafienie = _OKRES.fullmatch(tekst)
    if trafienie is None or not (_ROK_MIN <= int(trafienie.group(1)) <= _ROK_MAX):
        raise HTTPException(status_code=400, detail=f"Zły okres: {tekst!r} (oczekiwano RRRR-MM).")
    return tekst


def okres_id_z_napisu(tekst: str) -> int | None:
    """Numer okresu obrotowego z formularza albo z adresu. Pusty napis znaczy ostatni okres, jak w usłudze."""
    if not tekst.strip():
        return None
    if not tekst.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    return int(tekst)


def poprzedni_miesiac(teraz: datetime) -> str:
    """Poprzedni miesiąc kalendarzowy względem `teraz` jako `RRRR-MM`
    (domyślny okres do wyświetlenia na ekranach miesiąca)."""
    rok, miesiac = teraz.year, teraz.month - 1
    if miesiac == 0:
        rok, miesiac = rok - 1, 12
    return f"{rok:04d}-{miesiac:02d}"


def okres_ekranu(request: Request, teraz: datetime) -> str:
    return okres_z_napisu(request.query_params.get("okres"), poprzedni_miesiac(teraz))


def odczyt_lub_odmowa(odczyt: Callable[[], _T]) -> tuple[_T | None, str]:
    """Wynik odczytu albo treść odmowy domeny (`(None, komunikat)`)."""
    try:
        return odczyt(), ""
    except ODMOWY_DOMENOWE as blad:
        return None, opis_odmowy(blad)


def wykonaj_lub_409(operacja: Callable[[], _T]) -> _T:
    """Wynik operacji albo 409 z treścią odmowy domeny (np. brak stawek
    na rok) — dla tras, które oddają plik i nie mają gdzie pokazać
    komunikatu w stronie."""
    try:
        return operacja()
    except ODMOWY_DOMENOWE as blad:
        raise HTTPException(status_code=409, detail=opis_odmowy(blad)) from blad


#: Krok procesu miesiąca (1–7) → klucz ekranu, do którego odsyła pasek kroków.
_EKRANY_KROKOW = {
    1: "dokumenty",
    2: "bank",
    3: "kontrola_miesiaca",
    4: "wyliczenia_miesiaca",
    5: "wysylki_miesiaca",
    6: "platnosci_miesiaca",
    7: "zamkniecie_krok7",
}
#: `Problem.cel_nawigacji` (etykieta z usług) → klucz ekranu strony. Cel bez
#: wpisu albo bez ekranu w torze podmiotu zostaje zwykłym napisem, nie martwym
#: odsyłaczem.
_EKRANY_CELOW = {
    "Bank": "bank",
    "Centrum systemu": "centrum_diagnostyka",
    "Dokumenty": "dokumenty",
    "Dziennik": "ksiegi_dziennik",
    "Faktury sprzedaży": "faktury_sprzedaz",
    "Faktury zakupu": "faktury_zakup",
    "Historia": "historia",
    "Księgi": "ksiega",
    "Księgi rachunkowe": "ksiegi_plan_kont",
    "Podatki i deklaracje": "podatki",
    "Rozliczenie roczne": "rozliczenie_roczne",
    "Ustawienia firmy": "centrum_ustawienia_firmy",
    "Wysyłki": "wysylki_miesiaca",
    "Zamknięcia": "zamkniecia",
}
#: Ekrany, które biorą okres z `?okres=` — odsyłacz niesie wybrany miesiąc.
_EKRANY_Z_OKRESEM = frozenset(
    {"bank", "kontrola_miesiaca", "wyliczenia_miesiaca", "wysylki_miesiaca", "platnosci_miesiaca", "podsumowanie_miesiaca", "podatki", "zamkniecie_krok7"}
)

_RODZAJ_PRIORYTETU = {"Wysoki": "blad", "Średni": "uwaga", "Niski": "neutralny"}
_RODZAJ_KROKU = {
    "Zakończone": "ok",
    "Wymaga uwagi": "uwaga",
    "Zablokowane": "neutralny",
    "Oczekuje": "neutralny",
    "Nieznane": "info",
}


class Odsylacze:
    """Adresy odsyłaczy ekranu miesiąca: kroki procesu i cele problemów.
    Ekran, którego nie ma w torze podmiotu, i ekran bieżący nie dostają
    adresu (`""`), więc szablon pokazuje zwykły napis zamiast odsyłacza do
    samego siebie albo do 404."""

    def __init__(self, request: Request, cfg: Konfiguracja, okres: str, biezacy: str) -> None:
        self._request = request
        self._cfg = cfg
        self._okres = okres
        self._biezacy = biezacy

    def _adres(self, klucz: str) -> str:
        if klucz == self._biezacy:
            return ""
        sciezka = sciezka_ekranu(self._request, klucz, self._cfg)
        if not sciezka:
            return ""
        return f"{sciezka}?{urlencode({'okres': self._okres})}" if klucz in _EKRANY_Z_OKRESEM else sciezka

    def krok(self, numer: int) -> str:
        return self._adres(_EKRANY_KROKOW[numer])

    def cel(self, etykieta: str) -> str:
        klucz = _EKRANY_CELOW.get(etykieta)
        return self._adres(klucz) if klucz else ""

    def cel_tutaj(self, etykieta: str) -> bool:
        """Czy cel problemu to ekran, na którym jesteśmy (nie ma sensu go powtarzać)."""
        return _EKRANY_CELOW.get(etykieta) == self._biezacy


def problemy_jako_wiersze(problemy: Any, odsylacze: Odsylacze | None = None) -> list[dict[str, Any]]:
    """`uslugi.rozliczenie.Problem` → wiersze tabeli problemów. Odsyłacz
    „Przejdź do …” (`adres`) jest pusty, gdy cel to ekran bieżący, nie ma go
    w torze podmiotu albo go nie znamy."""
    return [
        {
            "priorytet": p.priorytet,
            "priorytet_rodzaj": _RODZAJ_PRIORYTETU.get(p.priorytet, "neutralny"),
            "numer": p.numer_dokumentu,
            "opis": p.opis,
            "akcja": p.etykieta_akcji,
            "cel": p.cel_nawigacji,
            "adres": odsylacze.cel(p.cel_nawigacji) if odsylacze and p.cel_nawigacji else "",
            "cel_tutaj": bool(odsylacze and odsylacze.cel_tutaj(p.cel_nawigacji)),
            "rozwiazanie": p.rozwiazanie,
        }
        for p in problemy
    ]


def cele_blokad(problemy: Any, odsylacze: Odsylacze) -> list[dict[str, str]]:
    """Różne cele nawigacji podanych problemów (alfabetycznie) z adresem
    odsyłacza — do akapitu „Przejdź do: …”."""
    return [{"nazwa": nazwa, "adres": odsylacze.cel(nazwa)} for nazwa in sorted({p.cel_nawigacji for p in problemy if p.cel_nawigacji})]


def kroki_jako_wiersze(stan: Any, odsylacze: Odsylacze | None = None) -> list[dict[str, str]]:
    """Siedem kroków procesu (`StanRozliczenia.kroki`) jako napisy; z
    `odsylacze` każdy krok (poza bieżącym ekranem) niesie adres ekranu."""
    return [
        {
            "numer": str(k.numer),
            "nazwa": k.nazwa,
            "status": k.status,
            "rodzaj": _RODZAJ_KROKU.get(k.status, "neutralny"),
            "powod": k.powod_blokady,
            "adres": odsylacze.krok(k.numer) if odsylacze else "",
        }
        for k in stan.kroki
    ]


_MIESIACE_KROTKO = ("sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru")
_MIESIACE_PELNE = (
    "styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec",
    "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień",
)


def etykieta_miesiaca(okres: str) -> str:
    """`2026-09` → `wrz` (skrót do zakładki miesiąca)."""
    return _MIESIACE_KROTKO[int(okres[5:7]) - 1]


def nazwa_miesiaca(okres: str) -> str:
    """`2026-09` → `wrzesień 2026`."""
    return f"{_MIESIACE_PELNE[int(okres[5:7]) - 1]} {okres[:4]}"


def nawigacja_okresu(
    okres: str, dodatkowe: Mapping[str, str] | None = None, *, zaznacz: bool = True, sciezka: str = ""
) -> dict[str, Any]:
    """Zakładki miesięcy roku wybranego okresu (`RRRR-MM`) i odsyłacze do
    poprzedniego i następnego roku — zamiast pola miesiąca z przyciskiem
    „Pokaż”. Każda zakładka to zwykły odsyłacz `?okres=…` (działa bez JS);
    `dodatkowe` to inne parametry zapytania, które mają zostać; `zaznacz=False`
    pokazuje miesiące roku `okres`, ale żadnego nie zaznacza (ekran bez wybranego
    okresu). `sciezka` to adres ekranu (`/bank`): strona wysłana POST-em (wgranie
    wyciągu) ma adres `/bank/mt940`, a odsyłacz względny szedłby pod nim i dał 405."""
    rok, miesiac = int(okres[:4]), okres[5:7]

    def adres(nowy: str) -> str:
        return sciezka + "?" + urlencode({"okres": nowy, **(dodatkowe or {})})

    def sasiedni(rok_sasiada: int) -> dict[str, str] | None:
        if not _ROK_MIN <= rok_sasiada <= _ROK_MAX:
            return None
        return {"rok": str(rok_sasiada), "adres": adres(f"{rok_sasiada}-{miesiac}")}

    miesiace = []
    for numer in range(1, 13):
        kod = f"{rok:04d}-{numer:02d}"
        miesiace.append(
            {
                "etykieta": etykieta_miesiaca(kod),
                "nazwa": nazwa_miesiaca(kod),
                "adres": adres(kod),
                "aktywny": zaznacz and kod == okres,
            }
        )
    return {"rok": str(rok), "poprzedni": sasiedni(rok - 1), "nastepny": sasiedni(rok + 1), "miesiace": miesiace}


# Szablony wołają `nawigacja_okresu(okres)` jak funkcję strony (makro `wybor_okresu`).
SZABLONY.env.globals["nawigacja_okresu"] = nawigacja_okresu


def okres_formularza(okres: str) -> str:
    """Okres z formularza operacji (RRRR-MM); pusty albo zły napis to 400, nie zgadywanie."""
    okres_ok = okres_z_napisu(okres or None, "")
    if not okres_ok:
        raise HTTPException(status_code=400, detail="Brak okresu (RRRR-MM).")
    return okres_ok


def odpowiedz_wyniku(
    request: Request,
    tytul: str,
    wynik: dict[str, Any],
    stan: str,
    *,
    odswiez_widok: bool = False,
    odswiez: str = "",
    odnow_token: str = "",
) -> Response:
    """Fragment `_wynik.html` dla operacji lokalnej z tokenem:
    odmowa (`blad` w wyniku) ma status 200 jak w pulpicie, a trwająca
    operacja (`w_toku`) 409. `odswiez_widok` (domyślnie wyłączone) po udanej
    zmianie przeładowuje widok przez `HX-Refresh`; włącza go tylko trasa, której wynik jest samym potwierdzeniem,
    bez kwoty, pliku, skrótu i ostrzeżenia. `odswiez` to adres widoku dla odsyłacza „Odśwież widok”, gdy wynik
    ma zostać na ekranie (przeładowanie zgubiłoby jego treść); bez tego adresu odsyłacza nie ma.
    `odnow_token` (id pola `token_operacji` formularza) dostaje nowy token po każdym wyniku, poza `w_toku`:
    token zużyty przez operację lokalną daje przy kolejnym wysłaniu powtórkę, a nie nowy zapis."""
    odpowiedz = SZABLONY.TemplateResponse(
        request,
        "_wynik.html",
        {
            "tytul": tytul,
            "tekst": str(wynik.get("tekst", wynik.get("blad", ""))),
            "blad": "blad" in wynik,
            "powtorka": stan == "powtorka",
            "odswiez": odswiez if "blad" not in wynik else "",
            "odnow": {"id": odnow_token, "token": operacje.nowy_token()}
            if odnow_token and stan != "w_toku"
            else None,
        },
        status_code=409 if stan == "w_toku" else 200,
    )
    if odswiez_widok and "blad" not in wynik and stan == "wykonano":
        odpowiedz.headers["HX-Refresh"] = "true"
    return odpowiedz
