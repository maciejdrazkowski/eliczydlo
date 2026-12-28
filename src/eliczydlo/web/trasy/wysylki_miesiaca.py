"""Ekran „Rozliczenie miesiąca — Wysyłki” (krok 5 z 7) na stronie.

Odpowiednik `gui/screens/wysylki_miesiaca.py` bez przycisku „Zatwierdź i
wyślij (JPK_V7M)”: wysyłka JPK jest operacją sieciową przez kolejkę
zadań i należy do tras `vat_jpk` i `dialogi_jpk`. Tu: blokady
wysyłki z `stan_miesiaca` (z pełnym poleceniem rozwiązania), stan dwóch
wysyłek (JPK_V7M, KSeF), rejestr dokumentów złożonych POZA programem
(ZUS, e-Deklaracje, CEIDG) i odnotowanie takiego złożenia.

`odnotuj_zlozenie` zostawia wiersz w rejestrze złożeń i wpis w dzienniku;
nie da się go cofnąć, więc wymaga pisemnego potwierdzenia
(`ekrany.sprawdz_potwierdzenie`) i tokenu operacji. Źródło wpisu to
zawsze „ręcznie” (ustala je adapter).

`zmien_status_zlozenia` (`POST /wysylki/status`) zmienia tylko stan wpisu, który
zostaje w rejestrze. Idzie tą samą funkcją co `zlozenia status` i przycisk w oknie,
z własną frazą potwierdzenia i tokenem.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.zlozenia import KANALY, STATUSY
from eliczydlo.web import formaty, operacje
from eliczydlo.web.ekrany import Ekran, otworz, sprawdz_potwierdzenie, strona_ekranu
from eliczydlo.web.formaty import tekst
from eliczydlo.web.okres_miesiaca import (
    Odsylacze,
    cele_blokad,
    kroki_jako_wiersze,
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    odpowiedz_wyniku,
    okres_ekranu,
    okres_z_napisu,
    problemy_jako_wiersze,
)

router = APIRouter()
EKRAN = Ekran(klucz="wysylki_miesiaca", sciezka="/wysylki")

#: Napisy dla kluczy z usług: na ekranie nie ma surowych kodów (`zus_dra`, `zakonczony`).
ETYKIETY_KANALOW = {
    "zus_dra": "ZUS (DRA)",
    "edeklaracje": "e-Deklaracje",
    "ceidg": "CEIDG",
    "jpk_v7k": "JPK_V7K (kwartalny)",
    "inny": "Inny",
}
ETYKIETY_STATUSOW_ZLOZEN = {"wyslane": "Wysłane", "przyjete": "Przyjęte", "odrzucone": "Odrzucone"}
RODZAJE_STATUSOW_ZLOZEN = {"wyslane": "info", "przyjete": "ok", "odrzucone": "blad"}
ETYKIETY_ETAPOW = {"oczekuje": "Oczekuje", "w_toku": "W toku", "zakonczony": "Zakończony", "blad": "Błąd"}
RODZAJE_ETAPOW = {"oczekuje": "neutralny", "w_toku": "info", "zakonczony": "ok", "blad": "blad"}
PODPOWIEDZI_RODZAJU = ("ZUS DRA", "ZUS RCA", "PIT-36L", "PIT-11", "VAT-R", "CEIDG-1")


def fraza_odnotowania(okres: str) -> str:
    """Fraza pisemnego potwierdzenia — budowana z okresu widocznego na
    stronie, nie z pól dokumentu."""
    return f"ODNOTUJ ZŁOŻENIE {okres}"


def _kwota_zlozenia(zapisana: str | None) -> str:
    """Kwota złożenia z rejestru (zapis z kropką, `432.54`) jak w reszcie programu: `432,54 zł`.
    Strona nie importuje `decimal`, więc napis czyta `parsuj_kwote`, a formatuje `formaty.kwota`.
    Stary zapis, którego nie da się odczytać (sprzed poprawki kwot), idzie na ekran jako zapisany tekst: widok się nie przerywa."""
    if zapisana is None:
        return ""
    try:
        return formaty.kwota(parsuj_kwote(zapisana))
    except NieprawidloweDaneError:
        return zapisana


def fraza_zmiany_statusu(okres: str) -> str:
    """Fraza pisemnego potwierdzenia zmiany stanu złożenia, z okresu widocznego na stronie."""
    return f"ZMIEŃ STATUS ZŁOŻENIA {okres}"


def _albo_nic(wartosc: str) -> str | None:
    oczyszczona = wartosc.strip()
    return oczyszczona or None


@router.get(EKRAN.sciezka)
def wysylki(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        okres = okres_ekranu(request, kon.teraz)
        kontekst_polecenia = kon.kontekst("wysyłki miesiąca")
        stan, odmowa = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_stan_rozliczenia_miesiaca(
                kon.cfg, kon.conn, okres, kontekst=kontekst_polecenia
            )
        )
        dane, odmowa_wysylek = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_wysylki_miesiaca(kon.cfg, kon.conn, okres, kontekst=kontekst_polecenia)
        )
        zlozenia, odmowa_zlozen = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_zlozenia_miesiaca(kon.cfg, kon.conn, okres, kontekst=kontekst_polecenia)
        )
        kontekst: dict[str, object] = {
            "okres": okres,
            "okres_nazwa": nazwa_miesiaca(okres),
            "odmowa": odmowa,
            "odmowa_wysylek": odmowa_wysylek,
            "odmowa_zlozen": odmowa_zlozen,
            "baner": "",
            "baner_rodzaj": "ok",
            "kroki": [],
            "blokady": [],
            "rozwiazania": [],
            "pozycje": [],
            "zlozenia": [],
            "kanaly": [{"kod": k, "etykieta": ETYKIETY_KANALOW.get(k, k)} for k in KANALY],
            "statusy": [{"kod": st, "etykieta": ETYKIETY_STATUSOW_ZLOZEN.get(st, st)} for st in STATUSY],
            "cele_blokad": [],
            "podpowiedzi_rodzaju": PODPOWIEDZI_RODZAJU,
            "fraza": fraza_odnotowania(okres),
            "fraza_statusu": fraza_zmiany_statusu(okres),
            "token": operacje.nowy_token(),
        }
        if stan is not None:
            blokujace = tuple(p for p in stan.problemy if p.blokuje_wysylke)
            odsylacze = Odsylacze(request, kon.cfg, okres, EKRAN.klucz)
            kontekst["kroki"] = kroki_jako_wiersze(stan, odsylacze)
            kontekst["blokady"] = problemy_jako_wiersze(blokujace, odsylacze)
            kontekst["cele_blokad"] = cele_blokad(blokujace, odsylacze)
            kontekst["rozwiazania"] = [
                {"numer": p.numer_dokumentu, "tekst": p.rozwiazanie} for p in blokujace if p.rozwiazanie
            ]
            if stan.braki_konfiguracji:
                kontekst["baner"] = "Brak konfiguracji wymaganej do wysyłki: " + "; ".join(stan.braki_konfiguracji)
                kontekst["baner_rodzaj"] = "uwaga"
            elif blokujace:
                kontekst["baner"] = f"Wysyłki zablokowane przez {len(blokujace)} problemów wcześniejszych kroków."
                kontekst["baner_rodzaj"] = "uwaga"
            else:
                kontekst["baner"] = f"Brak blokad wysyłki dla {stan.okres}."
        if dane is not None:
            kontekst["pozycje"] = [
                {
                    "nazwa": p.nazwa,
                    "podpis": p.podpis,
                    "etapy": [
                        {
                            "nazwa": e.nazwa,
                            "status": ETYKIETY_ETAPOW.get(e.status, e.status),
                            "rodzaj": RODZAJE_ETAPOW.get(e.status, "neutralny"),
                            "opis": e.opis,
                        }
                        for e in p.etapy
                    ],
                    "powod": p.powod_odmowy,
                }
                for p in dane.pozycje
            ]
        if zlozenia is not None:
            kontekst["zlozenia"] = [
                {
                    "id": z.id,
                    "zlozono": z.zlozono,
                    "rodzaj": z.rodzaj,
                    "okres": z.okres or "bez okresu",
                    "status": ETYKIETY_STATUSOW_ZLOZEN.get(z.status, z.status),
                    "status_rodzaj": RODZAJE_STATUSOW_ZLOZEN.get(z.status, "neutralny"),
                    "identyfikator": tekst(z.identyfikator),
                    "kwota": _kwota_zlozenia(z.kwota),
                    "potwierdzenie": z.sciezka_potwierdzenia or "brak pliku poświadczenia",
                }
                for z in zlozenia
            ]
    return strona_ekranu(request, kon, "wysylki_miesiaca/wysylki.html", kontekst)


@router.post("/wysylki/odnotuj")
def odnotuj_zlozenie(
    request: Request,
    token_operacji: str = Form(""),
    okres_ekranu_pole: str = Form("", alias="okres_ekranu"),
    potwierdzenie: str = Form(""),
    kanal: str = Form(""),
    rodzaj: str = Form(""),
    zlozono: str = Form(""),
    status: str = Form(""),
    okres: str = Form(""),
    identyfikator: str = Form(""),
    kwota: str = Form(""),
    uwagi: str = Form(""),
) -> Response:
    """Odnotowanie złożenia dokumentu poza programem. Kształt pól i
    potwierdzenie sprawdzane PRZED zużyciem tokenu (400); wartości
    merytoryczne (data, okres, kwota) waliduje usługa i odmawia z treścią."""
    okres_widoku = okres_z_napisu(okres_ekranu_pole or None, "")
    if not okres_widoku:
        raise HTTPException(status_code=400, detail="Brak okresu widoku.")
    if kanal not in KANALY:
        raise HTTPException(status_code=400, detail=f"Zły kanał: wybierz jeden z {', '.join(KANALY)}.")
    if status not in STATUSY:
        raise HTTPException(status_code=400, detail=f"Zły status: wybierz jeden z {', '.join(STATUSY)}.")
    if not rodzaj.strip() or not zlozono.strip():
        raise HTTPException(
            status_code=400, detail="Podaj nazwę dokumentu i datę złożenia z potwierdzenia urzędu."
        )
    sprawdz_potwierdzenie(potwierdzenie, fraza_odnotowania(okres_widoku))
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wpis = polecenia.odnotuj_zlozenie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: odnotowanie złożenia {rodzaj.strip()} ({kanal}) z {zlozono.strip()}"),
                kanal=kanal,
                rodzaj=rodzaj.strip(),
                zlozono=zlozono.strip(),
                status=status,
                okres=_albo_nic(okres),
                identyfikator=_albo_nic(identyfikator),
                kwota=_albo_nic(kwota),
                sciezka_potwierdzenia=None,
                uwagi=_albo_nic(uwagi),
            )
            tekst = f"Odnotowano złożenie {rodzaj.strip()} (wpis #{wpis.id} w rejestrze złożeń)."
            return {"tekst": f"{tekst} {wpis.uwaga}" if wpis.uwaga else tekst}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "wysylki_odnotuj",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    # Formularz zostaje przy tym samym tokenie: ten sam wpis to powtórka wyniku, a inne dane to nowe złożenie (skrót danych).
    # Strona przeładowuje się po sukcesie (`odswiez_widok`).
    # Odmowa `BazaError` i błąd programu zostawiają wynik z `niepewny`: formularz czeka na odświeżenie strony.
    return odpowiedz_wyniku(
        request, "Rejestr złożeń", wynik, stan, odswiez_widok=True,
    )


@router.post("/wysylki/status")
def zmien_status_zlozenia(
    request: Request,
    token_operacji: str = Form(""),
    okres_ekranu_pole: str = Form("", alias="okres_ekranu"),
    potwierdzenie: str = Form(""),
    id_wpisu: str = Form(""),
    status: str = Form(""),
) -> Response:
    """Zmiana stanu odnotowanego złożenia. Kształt pól i potwierdzenie sprawdzane PRZED
    zużyciem tokenu (400); numer wpisu i status odmawia usługa, z treścią odmowy."""
    okres_widoku = okres_z_napisu(okres_ekranu_pole or None, "")
    if not okres_widoku:
        raise HTTPException(status_code=400, detail="Brak okresu widoku.")
    oczyszczony = id_wpisu.strip()
    if not oczyszczony.isdigit():
        raise HTTPException(status_code=400, detail="Wskaż złożenie z listy.")
    if status not in STATUSY:
        raise HTTPException(status_code=400, detail=f"Zły status: wybierz jeden z {', '.join(STATUSY)}.")
    sprawdz_potwierdzenie(potwierdzenie, fraza_zmiany_statusu(okres_widoku))
    operacje.sprawdz_token(token_operacji)
    numer = int(oczyszczony)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.zmien_status_zlozenia(
                kon.cfg,
                kon.conn,
                id_wpisu=numer,
                status=status,
                kontekst=kon.kontekst(f"strona: zmiana statusu złożenia #{numer} na {status}"),
            )
            return {"tekst": f"Zmieniono status złożenia #{numer} na {status}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "wysylki_zmien_status",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    # Ta sama reguła co przy odnotowaniu: ten sam wybór to powtórka wyniku, a inna zmiana to nowy wpis (skrót danych).
    # Strona przeładowuje się (`odswiez_widok`).
    # Odmowa `BazaError` i błąd programu zostawiają wynik z `niepewny`.
    return odpowiedz_wyniku(
        request, "Rejestr złożeń", wynik, stan, odswiez_widok=True,
    )
