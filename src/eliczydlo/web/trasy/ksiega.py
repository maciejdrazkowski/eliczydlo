"""KPiR (ekran `ksiega`, tor KPiR): odczyt księgi i eksport do CSV.

Odczyt idzie przez `klienci.polecenia.pobierz_wiersze_ksiegi`, ten sam
adapter co okno (`okno_glowne` → `EkranKsiega`); strona zamienia wynik na
napisy tymi samymi funkcjami (`web.formaty` → `core.kwoty.formatuj_kwote`)
i niczego nie liczy: kafle „narastająco” to pola OSTATNIEGO wiersza księgi,
tak jak w oknie. Księga jest tylko do odczytu — wpisy powstają z
zaksięgowanych dokumentów.

Akcja „Eksportuj do CSV” (`okno_glowne._eksportuj_ksiege`,
`polecenia.eksportuj_ksiege`) zapisuje `dane/eksport/kpir-<rok>.csv` i
oddaje plik jako załącznik; ścieżka pochodzi z adaptera i przechodzi przez
sprawdzenie korzeni danych (`pobieranie.odpowiedz_plikiem`). Jednorazowy
token operacji daje jeden eksport na formularz, a powtórzenie
oddaje ten sam plik.

Podmiot na księgach handlowych dostaje 404 (ekran istnieje tylko dla KPiR).
"""

from __future__ import annotations

import logging
import re
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import rok_domyslny_ekranu
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, lata_do_wyboru, otworz, rok_z_napisu, strona_ekranu
from eliczydlo.web.formaty import kwota, tekst
from eliczydlo.web.okres_miesiaca import etykieta_miesiaca, nazwa_miesiaca
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem, odpowiedz_wyniku_pliku
from eliczydlo.web.strony import SZABLONY

log = logging.getLogger(__name__)

router = APIRouter()
EKRAN = Ekran(klucz="ksiega", sciezka="/ksiega", pokrywa=("eksport_ksiegi",))

BRAK = "—"
WSZYSTKIE_MIESIACE = ""
_MIESIAC = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


def szczegoly_wiersza(wiersz: Any) -> list[tuple[str, str]]:
    """Wszystkie 19 kolumn wzoru księgi i sumy narastająco — te same
    etykiety i kolejność co panel szczegółów okna."""
    return [
        ("Lp.", str(wiersz.lp)),
        ("Miesiąc", wiersz.miesiac),
        ("Zamknięty", "Tak" if wiersz.zamkniety else "Nie"),
        ("Data zdarzenia", wiersz.data_zdarzenia),
        ("Nr KSeF", wiersz.kol3_nr_ksef or BRAK),
        ("Nr dowodu", wiersz.kol4_nr_dowodu or BRAK),
        ("Kraj/NIP kontrahenta", wiersz.kol5_id_podatkowy_kraj or BRAK),
        ("Kontrahent", wiersz.kol6_nazwa or BRAK),
        ("Adres kontrahenta", wiersz.kol7_adres or BRAK),
        ("Opis zdarzenia", wiersz.kol8_opis),
        ("Wartość sprzedanych towarów", kwota(wiersz.kol9_wartosc_sprzedanych_towarow)),
        ("Pozostałe przychody", kwota(wiersz.kol10_pozostale_przychody)),
        ("Razem przychód", kwota(wiersz.kol11_razem_przychod)),
        ("Zakup towarów", kwota(wiersz.kol12_zakup_towarow)),
        ("Koszty uboczne zakupu", kwota(wiersz.kol13_koszty_uboczne_zakupu)),
        ("Wynagrodzenia", kwota(wiersz.kol14_wynagrodzenia)),
        ("w tym w naturze", kwota(wiersz.wynagrodzenie_natura)),
        ("Pozostałe wydatki", kwota(wiersz.kol15_pozostale_wydatki)),
        ("Razem wydatki", kwota(wiersz.kol16_razem_wydatki)),
        ("Koszty B+R", kwota(wiersz.kol18_koszty_br)),
        ("Uwagi", wiersz.kol19_uwagi or BRAK),
        ("Przychód narastająco", kwota(wiersz.przychod_narastajaco)),
        ("Koszty narastająco", kwota(wiersz.koszty_narastajaco)),
    ]


def widok_wiersza(wiersz: Any) -> dict[str, Any]:
    return {
        "lp": str(wiersz.lp),
        "data": wiersz.data_zdarzenia,
        "opis": wiersz.kol8_opis,
        "przychod": kwota(wiersz.kol11_razem_przychod),
        "wydatki": kwota(wiersz.kol16_razem_wydatki),
        "przychod_narastajaco": kwota(wiersz.przychod_narastajaco),
        "koszty_narastajaco": kwota(wiersz.koszty_narastajaco),
        "zamkniety": "zamknięty" if wiersz.zamkniety else "",
        "id": wiersz.id,
        "ma_wynagrodzenie": bool(wiersz.kol14_wynagrodzenia),
        "token": operacje.nowy_token(),
        "szczegoly": szczegoly_wiersza(wiersz),
    }


def kafle(wiersze: tuple[Any, ...]) -> dict[str, str]:
    """Trzy kafle roku: liczba zapisów oraz sumy narastająco z OSTATNIEGO
    wiersza (pola gotowe w danych, bez dodawania)."""
    if not wiersze:
        return {"zapisy": "0", "przychod": BRAK, "koszty": BRAK}
    ostatni = max(wiersze, key=lambda w: w.lp)
    return {
        "zapisy": str(len(wiersze)),
        "przychod": kwota(ostatni.przychod_narastajaco),
        "koszty": kwota(ostatni.koszty_narastajaco),
    }


def zakladki_miesiecy(rok: int, miesiace: list[str], wybrany: str, okres: str) -> list[dict[str, Any]]:
    """„Wszystkie” i miesiące roku z wpisami jako odsyłacze `?rok=&miesiac=`
    (zamiast listy rozwijanej z przyciskiem „Filtruj”)."""
    zakladki: list[dict[str, Any]] = [
        {"etykieta": "Wszystkie", "nazwa": "", "adres": f"?rok={rok}&okres={okres}", "aktywna": not wybrany}
    ]
    zakladki.extend(
        {
            "etykieta": etykieta_miesiaca(m),
            "nazwa": nazwa_miesiaca(m),
            "adres": f"?rok={rok}&miesiac={m}&okres={okres}",
            "aktywna": m == wybrany,
        }
        for m in miesiace
    )
    return zakladki


def suma_miesiaca(kon: KontekstEkranu, rok: int, miesiac: str) -> dict[str, str] | None:
    """Przychód i koszty wybranego miesiąca ze stanu księgi (`kpir status`,
    sam stan księgi, bez reszty pulpitu). Stopka jest dodatkiem do listy
    wpisów: gdy jej policzenie się nie uda z jakiegokolwiek powodu, znika
    tylko stopka (błąd idzie do logu), a strona z wpisami się otwiera."""
    try:
        stan = polecenia.pobierz_stan_ksiegi(kon.cfg, kon.conn, rok, kontekst=kon.kontekst("ksiega: suma miesiąca"))
        for m in stan.miesiace:
            if m.miesiac == miesiac:
                return {
                    "etykieta": f"Razem — {nazwa_miesiaca(miesiac)}",
                    "przychod": kwota(m.przychod),
                    "koszty": kwota(m.koszty),
                }
    except Exception:  # noqa: BLE001 — stopka jest dodatkiem, strona z wpisami ma się otworzyć
        log.exception("Księga %s: nie udało się policzyć sumy miesiąca %s", rok, miesiac)
    return None


@router.get("/ksiega")
def ksiega(request: Request) -> Response:
    miesiac = request.query_params.get("miesiac", WSZYSTKIE_MIESIACE).strip()
    if miesiac and not _MIESIAC.fullmatch(miesiac):
        raise HTTPException(status_code=400, detail=f"Zły miesiąc: {miesiac!r}.")
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(request.query_params.get("rok"), rok_domyslny_ekranu(request, kon))
        wiersze = polecenia.pobierz_wiersze_ksiegi(kon.cfg, kon.conn, rok, kontekst=kon.kontekst("ksiega"))
        suma = suma_miesiaca(kon, rok, miesiac) if miesiac and wiersze else None
    miesiace = sorted({w.miesiac for w in wiersze})
    widoczne = [w for w in wiersze if not miesiac or w.miesiac == miesiac]
    return strona_ekranu(
        request,
        kon,
        "ksiega/lista.html",
        {
            "rok": str(rok),
            "lata": lata_do_wyboru(kon.rok_biezacy, rok),
            "zakladki_miesiecy": zakladki_miesiecy(rok, miesiace, miesiac, kon.okres),
            "suma_miesiaca": suma,
            "kafle": kafle(wiersze),
            "wiersze": [widok_wiersza(w) for w in widoczne],
            "pusty": not wiersze,
            "token_eksportu": operacje.nowy_token(),
            "token_korekta_vat": operacje.nowy_token(),
            "token_przychod": operacje.nowy_token(),
            "token_wydruku": operacje.nowy_token(),
            "token_zamknieci": operacje.nowy_token(),
        },
    )


@router.post("/ksiega/eksport")
def eksportuj(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    with otworz(request, EKRAN) as kon:
        rok_eksportu = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))

        def wykonaj() -> dict[str, Any]:
            sciezka = polecenia.eksportuj_ksiege(
                kon.cfg, kon.conn, rok_eksportu, kontekst=kon.kontekst(f"strona: eksport księgi za rok {rok_eksportu}")
            )
            if sciezka is None:
                return {"blad": f"Brak wpisów w księdze za rok {rok_eksportu}, plik nie powstał"}
            return {"plik": str(sciezka)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "eksport_ksiegi",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        if "blad" in wynik:
            return SZABLONY.TemplateResponse(
                request,
                "_wynik.html",
                {"tytul": "Eksport księgi", "tekst": tekst(wynik["blad"]), "blad": True, "powtorka": stan == "powtorka"},
                status_code=409 if stan == "w_toku" else 400,
            )
        return odpowiedz_plikiem(Path(wynik["plik"]), korzenie=dozwolone_korzenie(kon.cfg))


def _data_zdarzenia(napis: str) -> date:
    try:
        return date.fromisoformat(napis)
    except ValueError:
        raise HTTPException(status_code=400, detail="Zła data zdarzenia.") from None


@router.post("/ksiega/przychod")
def zaksieguj_przychod(
    request: Request,
    token_operacji: str = Form(""),
    data: str = Form(""),
    nip: str = Form(""),
    opis: str = Form(""),
    kwota: str = Form(""),
    dowod: str = Form(""),
    potwierdz_9a: str = Form(""),
) -> Response:
    """Ręczny przychód KPiR bez faktury: ta sama usługa co `kpir zaksieguj przychod` i okno."""
    data_zdarzenia = _data_zdarzenia(data)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zaksieguj_przychod(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: przychód KPiR bez faktury"),
                data_zdarzenia=data_zdarzenia,
                nip_kontrahenta=nip,
                opis_wpisu=opis,
                kwota=kwota,
                nr_dowodu=dowod,
                potwierdzono_9a=potwierdz_9a == "on",
            )
            zdanie = f"Zaksięgowano przychód jako wpis KPiR id={wynik.wpis_id}."
            if wynik.ostrzezenie is not None:
                zdanie = f"{zdanie} {wynik.ostrzezenie}"
            return {"tekst": zdanie}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ksiega_przychod",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        if "blad" in wynik:
            return SZABLONY.TemplateResponse(
                request,
                "_wynik.html",
                {"tytul": "Przychód KPiR", "tekst": tekst(wynik["blad"]), "blad": True, "powtorka": stan == "powtorka"},
                status_code=409 if stan == "w_toku" else 400,
            )
        return SZABLONY.TemplateResponse(
            request,
            "_wynik.html",
            {"tytul": "Przychód KPiR", "tekst": tekst(wynik["tekst"]), "blad": False, "powtorka": False},
        )


@router.post("/ksiega/wydruk")
def wydruk(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    with otworz(request, EKRAN) as kon:
        rok_wydruku = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))

        def wykonaj() -> dict[str, Any]:
            sciezka = polecenia.drukuj_ksiege(
                kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: wydruk księgi za rok {rok_wydruku}"), rok=rok_wydruku
            )
            if sciezka is None:
                return {"blad": f"Księga za rok {rok_wydruku} nie ma wpisów — nie ma czego drukować."}
            return {"plik": str(sciezka)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ksiega_wydruk",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return odpowiedz_wyniku_pliku(request, wynik, stan, "Wydruk KPiR", dozwolone_korzenie(kon.cfg))


@router.post("/ksiega/zamkniecia")
def eksport_zamknieci(request: Request, token_operacji: str = Form("")) -> Response:
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            sciezka = polecenia.eksportuj_zamkniecia(
                kon.cfg, kon.conn, kontekst=kon.kontekst("strona: eksport zamknięć KPiR")
            )
            if sciezka is None:
                return {"blad": "Brak zamknięć miesięcy w bazie — nic do wyeksportowania."}
            return {"plik": str(sciezka)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ksiega_zamkniecia",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return odpowiedz_wyniku_pliku(request, wynik, stan, "Eksport zamknięć", dozwolone_korzenie(kon.cfg))


@router.post("/ksiega/natura")
def ustaw_natura(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    if not wpis_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Wskaż wpis księgi.")
    wpis = int(wpis_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.ustaw_wynagrodzenie_natura(
                kon.cfg,
                kon.conn,
                wpis_id=wpis,
                kwota=kwota,
                kontekst=kon.kontekst(f"strona: wynagrodzenie w naturze wpisu {wpis}"),
            )
            return {"tekst": f"Wynagrodzenie w naturze zapisane dla wpisu {wpis}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ksiega_natura",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        if "blad" in wynik:
            return SZABLONY.TemplateResponse(
                request,
                "_wynik.html",
                {"tytul": "Wynagrodzenie w naturze", "tekst": tekst(wynik["blad"]), "blad": True, "powtorka": stan == "powtorka"},
                status_code=409 if stan == "w_toku" else 400,
            )
        return SZABLONY.TemplateResponse(
            request,
            "_wynik.html",
            {"tytul": "Wynagrodzenie w naturze", "tekst": tekst(wynik["tekst"]), "blad": False, "powtorka": False},
        )


@router.post("/ksiega/korekta-vat")
def korekta_vat(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    potwierdz_korekte: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        rok_korekty = rok_z_napisu(rok, rok_domyslny_ekranu(request, kon))
        if potwierdz_korekte != "on":
            # Przed tokenem: odmowa bez potwierdzenia nie zużywa tokenu, poprawione wysłanie idzie tym samym.
            return SZABLONY.TemplateResponse(
                request,
                "_wynik.html",
                {
                    "tytul": "Korekta VAT po utracie zwolnienia",
                    "tekst": tekst(
                        "Korekta nie ma przeksięgowania: wpis trafi do KPiR w miesiącu po utracie zwolnienia "
                        "i zmniejszy koszty roku, do którego należy ten miesiąc. "
                        "Zaznacz potwierdzenie, zanim zapiszesz."
                    ),
                    "blad": True,
                    "powtorka": False,
                },
                status_code=400,
            )

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.korekta_vat_po_utracie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: korekta VAT po utracie zwolnienia, rok {rok_korekty}"),
                rok=rok_korekty,
            )
            return {
                "tekst": (
                    f"Korekta kosztu o VAT zapisana za {wynik.miesiac}: VAT {kwota(wynik.kwota_vat)}, "
                    f"koszty zmniejszone o {kwota(wynik.redukcja)}, przychód {kwota(wynik.przychod)}."
                )
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ksiega_korekta_vat",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        if "blad" in wynik:
            return SZABLONY.TemplateResponse(
                request,
                "_wynik.html",
                {"tytul": "Korekta VAT po utracie zwolnienia", "tekst": tekst(wynik["blad"]), "blad": True, "powtorka": stan == "powtorka"},
                status_code=409 if stan == "w_toku" else 400,
            )
        return SZABLONY.TemplateResponse(
            request,
            "_wynik.html",
            {"tytul": "Korekta VAT po utracie zwolnienia", "tekst": tekst(wynik["tekst"]), "blad": False, "powtorka": False},
        )
