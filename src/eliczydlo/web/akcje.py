"""Wspólne dla ekranów kartotek, ksiąg handlowych i centrum:
operacja lokalna z jednorazowym tokenem i drobne reguły wejścia.

Trasa definiuje `wykonaj(kon)` WEWNĄTRZ swojego ciała (tak jak
`trasy/pulpit.py`), bo to ona woła `klienci.polecenia.*` — reguła 14 i
test liczą wywołania adaptera w kodzie trasy. Ten moduł nie woła
adaptera, tylko pilnuje drogi: tor księgowy (404), token operacji
(`operacje.jednorazowo`), odmowa jako wynik (nie wyjątek) i fragment HTMX.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.web import operacje
from eliczydlo.web.adres_okresu import dopisz_okres
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, sprawdz_potwierdzenie, strona_ekranu
from eliczydlo.web.formaty import BLAD_PROGRAMU, ODMOWY_DOMENOWE, opis_odmowy
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.web.strony import SZABLONY

log = logging.getLogger(__name__)


def data_z_napisu(tekst: str | None, domyslna: date, nazwa: str = "data") -> date:
    """Data z zapytania (`?na_dzien=`); brak = `domyslna`, zły napis to 400."""
    if tekst is None or not tekst.strip():
        return domyslna
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError as blad:
        raise HTTPException(status_code=400, detail=f"Zła data w polu „{nazwa}”: {tekst!r} (oczekiwano RRRR-MM-DD).") from blad


def wybor_z(wartosc: str, dozwolone: Iterable[str], nazwa: str) -> str:
    """Wartość pola wyboru musi być jedną z `dozwolone` (400 w innym razie)."""
    if wartosc not in tuple(dozwolone):
        raise HTTPException(status_code=400, detail=f"Pole „{nazwa}”: niedozwolona wartość {wartosc!r}.")
    return wartosc


def uzupelnij(pola: dict[str, str]) -> None:
    """Odmowa z listą pustych pól obowiązkowych (wzór okna: „Uzupełnij: …”).
    `pola`: etykieta → wpisany tekst."""
    brakujace = [etykieta for etykieta, tekst in pola.items() if not tekst.strip()]
    if brakujace:
        raise ValueError("Uzupełnij: " + ", ".join(brakujace) + ".")


def koniec_miesiaca_okna(miesiac_do: str, trwa: str) -> str | None:
    """Ostatni miesiąc okna podstawy z etatu; zaznaczone „okno trwa” to `None`.
    Pusty miesiąc bez zaznaczenia to odmowa, nie okno bez końca. Miesiąc wpisany przy zaznaczonym
    „okno trwa” to też odmowa: inaczej miesiąc byłby po cichu zgubiony."""
    if trwa:
        if miesiac_do.strip():
            raise ValueError(
                "Wpisano miesiąc końca, a zaznaczono „Okno trwa (bez końca)”. Odznacz jedno z dwóch."
            )
        return None
    if not miesiac_do.strip():
        raise ValueError("Podaj miesiąc końca albo zaznacz „Okno trwa (bez końca)”.")
    return miesiac_do.strip()


def potwierdz(wpisane: str, fraza: str) -> None:
    """Pisemne potwierdzenie wewnątrz operacji (`ekrany.sprawdz_potwierdzenie`),
    z odmową jako `ValueError`: wynik operacji trafia do fragmentu strony
    (klasa `blad`), a nie do odpowiedzi 400, której HTMX nie wyświetla."""
    try:
        sprawdz_potwierdzenie(wpisane, fraza)
    except HTTPException as blad:
        raise ValueError(f"{blad.detail} Wpisz dokładnie: {fraza}") from None


@dataclass(frozen=True)
class Wynik:
    """Wynik operacji z blokiem tekstu do skopiowania (np. tekst do ręcznego
    wklejenia do config.toml), pokazywanym w `<pre>`.

    `ostrzezenia` mówi, że wynik niesie ostrzeżenia z zapisu. Widok wtedy nie przeładowuje się sam,
    bo `HX-Refresh` zgubiłby ostrzeżenia, zanim ktoś je przeczyta."""

    linie: tuple[str, ...]
    blok: str = ""
    ostrzezenia: bool = False
    #: Nowy skrót pliku configu po zapisie (pusty, gdy operacja nic nie zmieniała w pliku).
    skrot: str = ""


def _na_slownik(wynik: str | Sequence[str] | Wynik) -> dict[str, object]:
    """Wynik operacji jako słownik, który `operacje` zapisuje pod tokenem albo zwraca z wykonania bez tokenu."""
    if isinstance(wynik, Wynik):
        return {"linie": list(wynik.linie), "blok": wynik.blok, "ostrzezenia": wynik.ostrzezenia, "skrot": wynik.skrot}
    return {"linie": [wynik] if isinstance(wynik, str) else list(wynik), "ostrzezenia": False}


def uruchom(
    request: Request,
    ekran: Ekran,
    *,
    operacja: str,
    tytul: str,
    token: str,
    wykonaj: Callable[[KontekstEkranu], str | Sequence[str] | Wynik],
    odswiez: str = "",
    odswiez_sam: bool = False,
    odmowa_zwalnia_token: bool = False,
    skrot_danych: bool = True,
    pobierz: str = "",
    id_tokenu: str = "",
    pole_skrotu: str = "",
    ustawia_stan: bool = False,
) -> Response:
    """Operacja lokalna najwyżej raz na `token` (powtórka dostaje wynik
    pierwszego wykonania). Odmowa operacji jest wynikiem (klasa `blad`),
    a nie 500. `odswiez` = adres widoku do przeładowania po zmianie.
    `odswiez_sam` (domyślnie wyłączone) przeładowuje widok sam, przez `HX-Refresh`, zamiast linku, ale tylko
    po udanej zmianie, gdy trasa podaje też `odswiez`, a wynik nie niesie ostrzeżeń z zapisu (`Wynik.ostrzezenia`).
    Trasa włącza je wtedy, gdy wynik jest samym potwierdzeniem: z kwotą, plikiem, skrótem albo ostrzeżeniem
    przeładowanie zgubiłoby wynik, który istnieje tylko w tej odpowiedzi. Bez przeładowania formularz zostaje z tym
    samym tokenem, a inne dane z tym tokenem to nowy zapis (`skrot_danych`).
    `skrot_danych` (domyślnie włączony) wiąże wynik z danymi formularza: ten sam formularz
    z tymi samymi danymi to powtórka, a inne dane z tym tokenem to nowy zapis (`operacje.jednorazowo`).
    `False` podaje tylko trasa ze skutkiem na zewnątrz albo nieodwracalnym: tam zmienione dane nie mogą
    uruchomić operacji drugi raz z tego samego formularza.
    `odmowa_zwalnia_token` tylko dla tras, których odmowy padają przed pierwszym zapisem (patrz
    `operacje.jednorazowo`): poprawiony formularz z tym samym tokenem wtedy wykonuje się bez przeładowania,
    a nie wraca stara odmowa. Przy `w_toku` (operacja jeszcze trwa albo się przerwała)
    formularz zostaje przy tokenie, więc ponowne kliknięcie trafia w tę samą rezerwację i nie wykonuje operacji
    drugi raz. `pobierz` (adres pliku, który operacja zapisała) daje pod wynikiem link „Pobierz plik”;
    pusty znaczy brak linku.
    `pole_skrotu` (id ukrytego pola `skrot_configu` formularza) dostaje nowy skrót configu z wyniku przez `hx-swap-oob`,
    tak samo jak token. Bez tego drugi zapis z tego formularza odmawiałby jako zmieniony plik.
    `id_tokenu` (id pola `token_operacji` formularza) dostaje nowy token przez `hx-swap-oob` dopiero po wykonaniu zapisu
    (`wykonano`, bez `blad`): kolejne wysłanie tego formularza to nowa operacja. Po odmowie, powtórce i błędzie,
    także niepewnym, token zostaje, bo zapis może już istnieć i nowy token oddałby drugi taki sam.
    `ustawia_stan` przekazuje się do `operacje.jednorazowo`: nowszy zapis z innymi danymi zastępuje wynik poprzedniego
    zapisu z tym tokenem. Tak działają operacje, które ustawiają stan (np. prawo do odliczenia), a nie tworzą wpisu."""
    with otworz(request, ekran) as kon:

        def zrob() -> dict[str, object]:
            return _na_slownik(wykonaj(kon))

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            operacja,
            token,
            zrob,
            odmowa_zwalnia_token=odmowa_zwalnia_token,
            skrot_danych=request.state.skrot_danych if skrot_danych else "",
            ustawia_stan=ustawia_stan,
        )
    odpowiedz = SZABLONY.TemplateResponse(
        request,
        "kartoteki/_wynik.html",
        {
            "tytul": tytul,
            "linie": wynik.get("linie", []),
            "blok": wynik.get("blok", ""),
            "blad": wynik.get("blad", ""),
            "ostrzezenie": bool(wynik.get("ostrzezenia")),
            "powtorka": stan == "powtorka",
            "odswiez": dopisz_okres(odswiez, kon.okres) if "blad" not in wynik else "",
            "pobierz": pobierz,
            "odnow": {"id": id_tokenu, "token": operacje.nowy_token()}
            if id_tokenu and stan == "wykonano" and "blad" not in wynik
            else None,
            "odnow_skrot": {"id": pole_skrotu, "wartosc": wynik.get("skrot", "")}
            if pole_skrotu and stan == "wykonano" and "blad" not in wynik and wynik.get("skrot")
            else None,
        },
        status_code=409 if stan == "w_toku" else 200,
    )
    if odswiez_sam and odswiez and "blad" not in wynik and stan == "wykonano" and not wynik.get("ostrzezenia"):
        odpowiedz.headers["HX-Refresh"] = "true"
    return odpowiedz


def odczyt(
    request: Request,
    ekran: Ekran,
    *,
    operacja: str,
    tytul: str,
    wykonaj: Callable[[KontekstEkranu], str | Sequence[str] | Wynik],
    odswiez: str = "",
) -> Response:
    """Zestawienie tylko do odczytu, bez tokenu operacji: każde wysłanie liczy wynik od nowa z bieżących pól.
    Token oddawałby wynik pierwszego wysłania także po zmianie pól, a zestawienie niczego nie zapisuje,
    więc nie ma skutku, przed którym chroni token. Fragment jak w `uruchom`, bez powtórki i bez odnowienia tokenu."""
    with otworz(request, ekran) as kon:

        def zrob() -> dict[str, object]:
            return _na_slownik(wykonaj(kon))

        wynik = operacje.wykonaj_bez_tokenu(operacja, zrob)
    return SZABLONY.TemplateResponse(
        request,
        "kartoteki/_wynik.html",
        {
            "tytul": tytul,
            "linie": wynik.get("linie", []),
            "blok": wynik.get("blok", ""),
            "blad": wynik.get("blad", ""),
            "powtorka": False,
            "odswiez": dopisz_okres(odswiez, kon.okres) if "blad" not in wynik else "",
            "odnow": None,
        },
    )


KOLUMNY_HISTORII = (
    Kolumna("ts", "Czas"),
    Kolumna("operacja", "Operacja"),
    Kolumna("dane", "Dane po zmianie"),
)


def fragment_historii(request: Request, wpisy: Iterable[object], pusty: str) -> Response:
    """Fragment HTMX z historią encji (`WpisHistorii`: `ts`, `operacja`,
    `dane_po` — napisy z dziennika zdarzeń, bez przetwarzania)."""
    wiersze = [
        {"ts": str(w.ts), "operacja": str(w.operacja), "dane": "" if w.dane_po is None else str(w.dane_po)}  # type: ignore[attr-defined]
        for w in wpisy
    ]
    return SZABLONY.TemplateResponse(
        request, "kartoteki/_historia.html", {"kolumny": KOLUMNY_HISTORII, "wiersze": wiersze, "pusty": pusty}
    )


def plik_po_operacji(
    request: Request,
    ekran: Ekran,
    *,
    tytul: str,
    token: str,
    wykonaj: Callable[[KontekstEkranu], Path],
    wroc: str,
) -> Response:
    """Pobranie pliku wytworzonego przez adapter: odpowiedź to załącznik.

    Plik budowany jest przy każdym żądaniu, bez zapamiętanej ścieżki pod tokenem.
    Usługi nazywają plik skrótem treści i zapisują go tylko, gdy go jeszcze nie ma,
    więc powtórka z tym samym tokenem nie oddaje starego pliku po zmianie danych.
    Token jest tu tylko sprawdzany pod kątem formatu. Ścieżka pochodzi z adaptera,
    nigdy z formularza; poza katalogami danych podmiotu strona go nie odda (403).
    Odmowa domeny albo błąd programu to strona z komunikatem (409), nie załącznik."""
    operacje.sprawdz_token(token)
    with otworz(request, ekran) as kon:
        try:
            sciezka = wykonaj(kon)
        except ODMOWY_DOMENOWE as blad:
            blad_strony = opis_odmowy(blad)
        except Exception:  # noqa: BLE001 — błąd programu nie idzie na ekran, tylko do logu
            log.exception("Pobranie %s: błąd programu", tytul)
            blad_strony = BLAD_PROGRAMU
        else:
            korzenie = dozwolone_korzenie(kon.cfg)
            return odpowiedz_plikiem(sciezka, korzenie=korzenie)
    return strona_ekranu(
        request, kon, "kartoteki/_blad_strony.html", {"tytul": tytul, "blad": blad_strony, "wroc": dopisz_okres(wroc, kon.okres)}, status=409
    )


def rok_podatkowy_z_napisu(tekst: str) -> int:
    """Rok podatkowy z formularza. Tekst, który nie jest liczbą, to odmowa, a nie domyślny rok."""
    try:
        return int(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            "Rok podatkowy musi być liczbą, np. 2027.", kod="web.rok_nieprawidlowy"
        ) from blad
