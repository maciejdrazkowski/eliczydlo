"""Ekran „Zamknięcia” — zamknięcie miesiąca i roku (odpowiednik
`gui/screens/zamkniecia.py`).

Strona tylko pokazuje bramki (`polecenia.pobierz_stan_rozliczenia_miesiaca`,
`pobierz_gotowosc_roku`) i woła TE SAME funkcje co okno i CLI
(`zamknij_miesiac`, `zamknij_rok`); niczego nie liczy i nie rozstrzyga
gotowości sama. Obie operacje są NIEODWRACALNE, więc idą przez
pisemne potwierdzenie (`ZAMKNIJ RRRR-MM`, `ZAMKNIJ ROK RRRR`) i
jednorazowy token operacji. Frazę buduje trasa, nie formularz.

Tor: pieczęć miesiąca i roku to operacja toru KPiR. Dla podmiotu
prowadzącego księgi handlowe ekran pokazuje okres obrotowy: otwarcie,
zamknięcie z pieczęcią i rozliczenie wyniku finansowego, wszystko przez
te same funkcje co okno i CLI (`klienci/polecenia.py`). Miękkie domknięcie
miesiąca spółki to krok 7 „Rozliczenie miesiąca”, etap. Akcje pieczęci
miesiąca i roku dla spółki odpowiadają 404. Rozstrzyga `ekrany.dostepny`
(jeden predykat, reguła 6/13).

Remanenty wpisuje się na ekranie „Remanenty” (`/remanenty`) — okno miało
ten sam formularz w dwóch miejscach, strona ma jedno.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError, KsiegiError
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import kolejka
from eliczydlo.web import ekrany_gui, operacje
from eliczydlo.web.ekrany import (
    Ekran,
    Kolumna,
    KontekstEkranu,
    dostepny,
    otworz,
    rok_z_napisu,
    sprawdz_potwierdzenie,
    strona_ekranu,
)
from eliczydlo.web.formaty import tekst
from eliczydlo.web.okres import okres_z_napisu
from eliczydlo.web.okres_miesiaca import etykieta_miesiaca, nazwa_miesiaca
from eliczydlo.web.trasy.zadania import fragment_zadania
from eliczydlo.web.wynik_strony import widok_wyniku

router = APIRouter()
EKRAN = Ekran(klucz="zamkniecia", sciezka="/zamkniecia")

_KOLUMNY_KROKOW = (Kolumna("krok", "Krok"), Kolumna("stan", "Stan"), Kolumna("powod", "Powód blokady"))
_KOLUMNY_ROKU = (Kolumna("warunek", "Warunek"), Kolumna("stan", "Stan"))
_KOLUMNY_OKRESOW = (Kolumna("okres", "Okres obrotowy"),)
#: Konta podziału wyniku z napisami dla formularza; tę samą listę zna `ksiegi.zamkniecie`.
_KONTA_PODZIALU = (
    {"konto": "820", "nazwa": "820 Rozliczenie wyniku finansowego"},
    {"konto": "801", "nazwa": "801 Kapitał zapasowy"},
)


def _nazwy(sciezki: Any) -> str:
    return ", ".join(p.name for p in sciezki)


def _data(napis: str, pole: str) -> date:
    try:
        return date.fromisoformat(napis.strip())
    except ValueError as blad:
        raise HTTPException(status_code=400, detail=f"{pole}: oczekiwano RRRR-MM-DD, jest {napis!r}.") from blad


def _okres_wycen(napis: str | None) -> int | None:
    """Okres obrotowy z parametru `okres_wycen` albo `None`, gdy go nie ma. Liczbę bierze tylko z cyfr."""
    if napis is None or not napis.strip().isdigit():
        return None
    return int(napis)


def _wiersz_wyceny(w: Any) -> dict[str, str]:
    """Jeden wiersz listy wycen z obiektu domeny. Kwoty już sformatowane, bo szablon nie liczy."""
    return {
        "id": str(w.id),
        "etykieta": (
            f"wycena {w.id}, rozrachunek {w.rozrachunek_id}, {w.waluta} {w.kwota_waluty}: "
            f"{w.kierunek_roznicy} {formatuj_kwote(w.kwota_roznicy)} zł"
        ),
        "rozrachunek": str(w.rozrachunek_id),
        "waluta": str(w.waluta),
        "kwota_waluty": str(w.kwota_waluty),
        "kurs": str(w.kurs).replace(".", ","),
        "tabela": str(w.tabela_nbp),
        "data_kursu": w.data_kursu.isoformat(),
        "wartosc_ksiegi": formatuj_kwote(w.wartosc_ksiegi),
        "wartosc_bilansowa": formatuj_kwote(w.wartosc_bilansowa),
        "kierunek": str(w.kierunek_roznicy),
        "roznica": formatuj_kwote(w.kwota_roznicy),
        "odwrocenie": w.odwrocenie_dzien.isoformat(),
    }


def _dodaj_wyceny(kon: KontekstEkranu, widok: dict[str, Any], okres_id: int) -> None:
    """Lista wycen wybranego okresu przez TĘ SAMĄ funkcję co okno i CLI (`wyceny_zobowiazan`)."""
    widok["okres_wycen"] = str(okres_id)
    try:
        wyceny = polecenia.wyceny_zobowiazan(
            kon.cfg, kon.conn, okres_id, kontekst=kon.kontekst("zamknięcia: odczyt wycen")
        )
    except KsiegiError as blad:
        widok["blad_wycen"] = str(blad)
        return
    widok["wyceny"] = [_wiersz_wyceny(w) for w in wyceny]


def _widok(
    kon: KontekstEkranu,
    rok: int,
    okres_zapytania: str | None,
    *,
    wynik: dict[str, str] | None = None,
    okres_wycen: int | None = None,
) -> dict[str, Any]:
    kpir = dostepny(ekrany_gui.TOR_KPIR, kon.cfg)
    ksiegi = dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg)
    widok: dict[str, Any] = {
        "rok": str(rok),
        "lata": [str(r) for r in range(kon.rok_biezacy - 5, kon.rok_biezacy + 1)],
        "kpir": kpir,
        "wynik": wynik,
        "kolumny_krokow": _KOLUMNY_KROKOW,
        "kolumny_roku": _KOLUMNY_ROKU,
        "miesiace": [],
        "miesiace_wybor": [],
        "okres": "",
        "kroki": [],
        "werdykt": "",
        "mozna_zamknac_miesiac": False,
        "furtka": False,
        "problemy_obchodzalne": [],
        "fraza_miesiac": "",
        "token_miesiac": operacje.nowy_token(),
        "token_mimo": operacje.nowy_token(),
        "token_otworz_miesiac": operacje.nowy_token(),
        "fraza_otworz_miesiac": "",
        "zamkniety_miesiac": False,
        "token_rok": operacje.nowy_token(),
        "warunki_roku": [],
        "werdykt_roku": "",
        "mozna_zamknac_rok": False,
        "fraza_rok": "",
        "ksiegi": ksiegi,
        "kolumny_okresow": _KOLUMNY_OKRESOW,
        "okresy": [],
        "konta_podzialu": _KONTA_PODZIALU,
        "podstawy_zamkniecia": [{"kod": kod, "opis": opis} for kod, opis in polecenia.PODSTAWY_ZAMKNIECIA_OKRESU.items()],
        "token_otworz": operacje.nowy_token(),
        "token_zamknij_okres": operacje.nowy_token(),
        "token_wycena": operacje.nowy_token(),
        "token_cofnij_wycene": operacje.nowy_token(),
        "wyceny": [],
        "okres_wycen": "",
        "blad_wycen": "",
        "token_rozlicz": operacje.nowy_token(),
        "token_popraw_okres": operacje.nowy_token(),
        "token_usun_okres": operacje.nowy_token(),
    }
    if not kpir:
        if ksiegi:
            # Numer okresu jest frazą potwierdzenia („ZAMKNIJ OKRES <numer>”), więc musi stać na ekranie.
            widok["okresy"] = [
                {
                    "id": wiersz.okres_id,
                    "etykieta": f"{wiersz.etykieta}, numer {wiersz.okres_id}",
                    "okres": f"{wiersz.etykieta}, numer {wiersz.okres_id}",
                }
                for wiersz in polecenia.pobierz_okresy_obrotowe(
                    kon.cfg, kon.conn, kontekst=kon.kontekst("zamknięcia: odczyt okresów")
                )
            ]
            if okres_wycen is not None:
                _dodaj_wyceny(kon, widok, okres_wycen)
        return widok
    kontekst = kon.kontekst("zamknięcia: odczyt")
    miesiace = polecenia.pobierz_miesiace_roku(kon.cfg, kon.conn, rok, kontekst=kontekst)
    widok["miesiace"] = miesiace
    okres = okres_zapytania or (miesiace[-1] if miesiace else "")
    if okres:
        okres = okres_z_napisu(okres)
        stan = polecenia.pobierz_stan_rozliczenia_miesiaca(kon.cfg, kon.conn, okres, kontekst=kontekst)
        blokujace = [p for p in stan.problemy if p.blokuje_zamkniecie]
        widok["okres"] = okres
        widok["miesiace_wybor"] = [
            {
                "adres": "?" + urlencode({"rok": rok, "okres": m}),
                "etykieta": etykieta_miesiaca(m),
                "nazwa": nazwa_miesiaca(m),
                "aktywna": m == okres,
            }
            for m in miesiace
        ]
        widok["kroki"] = [
            {"krok": f"{k.numer}. {k.nazwa}", "stan": tekst(k.status), "powod": tekst(k.powod_blokady)}
            for k in stan.kroki
        ]
        if stan.zamkniety:
            widok["werdykt"] = f"Miesiąc {stan.okres} jest już zamknięty."
        elif stan.poza_zakresem_ksiegi:
            widok["werdykt"] = "Miesiąc poza zakresem prowadzonej księgi — zamknięcie nie dotyczy tego okresu."
        elif stan.mozna_zamknac:
            widok["werdykt"] = "Wszystkie warunki spełnione."
        else:
            widok["werdykt"] = stan.powod_odmowy_zamkniecia
        widok["mozna_zamknac_miesiac"] = (
            stan.mozna_zamknac and not stan.zamkniety and not stan.poza_zakresem_ksiegi
        )
        widok["furtka"] = (
            not stan.zamkniety
            and not stan.poza_zakresem_ksiegi
            and not stan.mozna_zamknac
            and bool(blokujace)
            and all(p.obchodzalna for p in blokujace)
        )
        widok["problemy_obchodzalne"] = [p.opis for p in blokujace] if widok["furtka"] else []
        widok["fraza_miesiac"] = f"ZAMKNIJ {stan.okres}"
        widok["zamkniety_miesiac"] = stan.zamkniety
        widok["fraza_otworz_miesiac"] = f"OTWORZ {stan.okres}"
    gotowosc = polecenia.pobierz_gotowosc_roku(kon.cfg, kon.conn, rok, kontekst=kontekst)
    widok["warunki_roku"] = [
        {
            "warunek": "Remanent początkowy",
            "stan": f"{gotowosc.remanent_poczatkowy_tekst} zł" if gotowosc.remanent_poczatkowy_obecny else "Brak",
        },
        {
            "warunek": "Remanent końcowy",
            "stan": f"{gotowosc.remanent_koncowy_tekst} zł" if gotowosc.remanent_koncowy_obecny else "Brak",
        },
        *(
            {"warunek": f"Miesiąc {o}", "stan": "Zamknięty" if z else "Otwarty"}
            for o, z in gotowosc.miesiace
        ),
    ]
    if gotowosc.zamkniety:
        widok["werdykt_roku"] = f"Rok {gotowosc.rok} jest już zamknięty."
    else:
        widok["werdykt_roku"] = (
            gotowosc.powod_niekompletnosci
            or gotowosc.powod_niegotowosci
            or ("Wszystkie warunki spełnione." if gotowosc.mozna_zamknac else "")
        )
    widok["mozna_zamknac_rok"] = gotowosc.mozna_zamknac
    widok["fraza_rok"] = f"ZAMKNIJ ROK {gotowosc.rok}"
    return widok


def _strona(
    request: Request,
    kon: KontekstEkranu,
    rok: int,
    okres: str | None,
    *,
    wynik: dict[str, str] | None = None,
    status: int = 200,
    okres_wycen: int | None = None,
) -> Response:
    return strona_ekranu(
        request,
        kon,
        "zamkniecia/strona.html",
        _widok(kon, rok, okres, wynik=wynik, okres_wycen=okres_wycen),
        status=status,
    )


def _tylko_kpir(kon: KontekstEkranu) -> None:
    if not dostepny(ekrany_gui.TOR_KPIR, kon.cfg):
        raise HTTPException(status_code=404, detail="Pieczęć miesiąca i roku dotyczy toru KPiR.")


def _tylko_ksiegi_handlowe(kon: KontekstEkranu) -> None:
    if not dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg):
        raise HTTPException(status_code=404, detail="Okres obrotowy dotyczy ksiąg handlowych.")


@router.get(EKRAN.sciezka)
def zamkniecia(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(request.query_params.get("rok"), kon.rok_biezacy)
        return _strona(
            request,
            kon,
            rok,
            request.query_params.get("okres"),
            okres_wycen=_okres_wycen(request.query_params.get("okres_wycen")),
        )


# Zamknięcia miesiąca, roku i okresu są nieodwracalne, a skrót danych zostaje w kluczu operacji: cel jest już we
# frazie potwierdzenia, a ponowne zamknięcie tego samego celu odmawia usługa. Skrót oddziela inny cel pod tym samym
# tokenem od powtórki poprzedniego wyniku, więc każdy z tych celów to osobna operacja.
@router.post("/zamkniecia/miesiac")
def zamknij_miesiac(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    rok: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        _tylko_kpir(kon)
        okres = okres_z_napisu(okres)
        rok_i = rok_z_napisu(rok, kon.rok_biezacy)
        sprawdz_potwierdzenie(potwierdzenie, f"ZAMKNIJ {okres}")

        def wykonaj() -> dict[str, Any]:
            pliki = polecenia.zamknij_miesiac(
                kon.cfg, kon.conn, okres, kontekst=kon.kontekst(f"strona: zamknięcie miesiąca {okres}")
            )
            return {"tekst": f"Miesiąc {okres} zamknięty. Eksporty: {_nazwy(pliki)}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "zamknij_miesiac",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Zamknięcie miesiąca {okres}")
        return _strona(request, kon, rok_i, okres, wynik=opis, status=kod)


@router.post("/zamkniecia/miesiac-mimo-ostrzezen")
def zamknij_miesiac_mimo(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    rok: str = Form(""),
    potwierdzenie: str = Form(""),
    uzasadnienie: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        _tylko_kpir(kon)
        okres = okres_z_napisu(okres)
        rok_i = rok_z_napisu(rok, kon.rok_biezacy)
        sprawdz_potwierdzenie(potwierdzenie, f"ZAMKNIJ {okres}")
        powod = uzasadnienie.strip()
        if not powod:
            raise HTTPException(status_code=400, detail="Uzasadnienie jest obowiązkowe przy zamknięciu mimo ostrzeżeń.")

        def wykonaj() -> dict[str, Any]:
            pliki = polecenia.zamknij_miesiac(
                kon.cfg,
                kon.conn,
                okres,
                kontekst=kon.kontekst(f"strona: zamknięcie miesiąca {okres} mimo ostrzeżeń"),
                mimo_ostrzezen=True,
                uzasadnienie=powod,
            )
            return {"tekst": f"Miesiąc {okres} zamknięty mimo ostrzeżeń. Eksporty: {_nazwy(pliki)}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "zamknij_miesiac_mimo",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Zamknięcie miesiąca {okres} mimo ostrzeżeń")
        return _strona(request, kon, rok_i, okres, wynik=opis, status=kod)


@router.post("/zamkniecia/miesiac/otworz")
def otworz_miesiac(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    rok: str = Form(""),
    potwierdzenie: str = Form(""),
    powod: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        _tylko_kpir(kon)
        okres = okres_z_napisu(okres)
        rok_i = rok_z_napisu(rok, kon.rok_biezacy)
        sprawdz_potwierdzenie(potwierdzenie, f"OTWORZ {okres}")
        powod_otwarcia = powod.strip()
        if not powod_otwarcia:
            raise HTTPException(status_code=400, detail="Powód otwarcia miesiąca jest obowiązkowy.")

        def wykonaj() -> dict[str, Any]:
            wynik_otwarcia = polecenia.otworz_miesiac(
                kon.cfg,
                kon.conn,
                okres,
                powod=powod_otwarcia,
                kontekst=kon.kontekst(f"strona: otwarcie miesiąca {okres}"),
            )
            tekst = f"Miesiąc {okres} otwarty. Eksporty: {_nazwy(wynik_otwarcia.pliki)}."
            return {"tekst": " ".join([tekst, *wynik_otwarcia.ostrzezenia])}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "otworz_miesiac",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Otwarcie miesiąca {okres}")
        return _strona(request, kon, rok_i, okres, wynik=opis, status=kod)


@router.post("/zamkniecia/rok")
def zamknij_rok(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        _tylko_kpir(kon)
        rok_i = rok_z_napisu(rok, kon.rok_biezacy)
        sprawdz_potwierdzenie(potwierdzenie, f"ZAMKNIJ ROK {rok_i}")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zamknij_rok(
                kon.cfg, kon.conn, rok_i, kontekst=kon.kontekst(f"strona: zamknięcie roku {rok_i}")
            )
            return {"tekst": f"Rok {wynik.rok} zamknięty, suma kontrolna {wynik.suma_kontrolna}. Eksporty: {_nazwy(wynik.eksport)}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "zamknij_rok",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Zamknięcie roku {rok_i}")
        return _strona(request, kon, rok_i, None, wynik=opis, status=kod)


@router.post("/zamkniecia/okres-otworz")
def otworz_okres(
    request: Request,
    token_operacji: str = Form(""),
    nazwa: str = Form(""),
    od: str = Form(""),
    do: str = Form(""),
    podstawa: str = Form(""),
    pierwszy_po_zmianie_roku: str = Form(""),
    poczatek_roku_obrotowego: str = Form(""),
    podstawa_zamkniecia: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        _tylko_ksiegi_handlowe(kon)
        nazwa_okresu = nazwa.strip()
        if not nazwa_okresu:
            raise HTTPException(status_code=400, detail="Nazwa okresu jest wymagana.")
        data_od = _data(od, "Początek okresu")
        data_do = _data(do, "Koniec okresu")
        poczatek_roku = (
            _data(poczatek_roku_obrotowego, "Początek przyjętego roku obrotowego")
            if poczatek_roku_obrotowego.strip()
            else None
        )

        def wykonaj() -> dict[str, Any]:
            okres_id = polecenia.otworz_okres_obrotowy(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: otwarcie okresu {nazwa_okresu}"),
                nazwa=nazwa_okresu,
                data_od=data_od,
                data_do=data_do,
                podstawa=podstawa.strip() or None,
                pierwszy_po_zmianie_roku=pierwszy_po_zmianie_roku == "1",
                poczatek_roku_obrotowego=poczatek_roku,
                podstawa_zamkniecia=podstawa_zamkniecia.strip() or None,
            )
            return {"tekst": f"Okres „{nazwa_okresu}” (id {okres_id}) otwarty od {data_od.isoformat()} do {data_do.isoformat()}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "otworz_okres_obrotowy",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Otwarcie okresu „{nazwa_okresu}”")
        return _strona(request, kon, data_od.year, None, wynik=opis, status=kod)


@router.post("/zamkniecia/okres-popraw")
def popraw_okres(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
    nazwa: str = Form(""),
    od: str = Form(""),
    do: str = Form(""),
    podstawa: str = Form(""),
    pierwszy_po_zmianie_roku: str = Form(""),
    poczatek_roku_obrotowego: str = Form(""),
    bez_poczatku_roku_obrotowego: str = Form(""),
    podstawa_zamkniecia: str = Form(""),
    bez_podstawy_zamkniecia: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        _tylko_ksiegi_handlowe(kon)
        if not okres_id.strip().isdigit():
            raise HTTPException(status_code=400, detail="Wybierz okres z listy.")
        id_okresu = int(okres_id)
        nazwa_okresu = nazwa.strip()
        if not nazwa_okresu:
            raise HTTPException(status_code=400, detail="Nazwa okresu jest wymagana.")
        data_od = _data(od, "Początek okresu")
        data_do = _data(do, "Koniec okresu")
        if pierwszy_po_zmianie_roku not in ("", "0", "1"):
            raise HTTPException(status_code=400, detail="Pole pierwszego okresu po zmianie roku: bez zmiany, tak albo nie.")
        # Pusty wybór to „bez zmiany”: zapisana wartość zostaje (reguła z usługi).
        flaga = None if pierwszy_po_zmianie_roku == "" else pierwszy_po_zmianie_roku == "1"
        poczatek_roku = (
            _data(poczatek_roku_obrotowego, "Nowy początek przyjętego roku obrotowego")
            if poczatek_roku_obrotowego.strip()
            else None
        )

        def wykonaj() -> dict[str, Any]:
            polecenia.popraw_okres_obrotowy(
                kon.cfg,
                kon.conn,
                id_okresu,
                nazwa_okresu,
                data_od,
                data_do,
                kontekst=kon.kontekst(f"strona: poprawa okresu {id_okresu}"),
                podstawa=podstawa.strip() or None,
                pierwszy_po_zmianie_roku=flaga,
                poczatek_roku_obrotowego=poczatek_roku,
                bez_poczatku_roku_obrotowego=bez_poczatku_roku_obrotowego == "1",
                podstawa_zamkniecia=podstawa_zamkniecia.strip() or None,
                bez_podstawy_zamkniecia=bez_podstawy_zamkniecia == "1",
            )
            return {"tekst": f"Okres {id_okresu} poprawiony: „{nazwa_okresu}”, od {data_od.isoformat()} do {data_do.isoformat()}."}

        # Usługa odmawia przed zapisem i pisze w jednej transakcji, więc odmowa zwalnia token.
        wynik, stan = operacje.jednorazowo(
            kon.ust, "popraw_okres_obrotowy", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Poprawa okresu {id_okresu}")
        return _strona(request, kon, data_od.year, None, wynik=opis, status=kod)


@router.post("/zamkniecia/okres-usun")
def usun_okres(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        _tylko_ksiegi_handlowe(kon)
        if not okres_id.strip().isdigit():
            raise HTTPException(status_code=400, detail="Wybierz okres z listy.")
        id_okresu = int(okres_id)
        sprawdz_potwierdzenie(potwierdzenie, f"USUN OKRES {id_okresu}")

        def wykonaj() -> dict[str, Any]:
            polecenia.usun_okres_obrotowy(
                kon.cfg, kon.conn, id_okresu, kontekst=kon.kontekst(f"strona: usunięcie okresu {id_okresu}")
            )
            return {"tekst": f"Okres {id_okresu} usunięty. Stan przed usunięciem jest w dzienniku zdarzeń."}

        # Usługa odmawia przed zapisem i pisze w jednej transakcji, więc odmowa zwalnia token.
        wynik, stan = operacje.jednorazowo(
            kon.ust, "usun_okres_obrotowy", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Usunięcie okresu {id_okresu}")
        return _strona(request, kon, kon.rok_biezacy, None, wynik=opis, status=kod)


@router.post("/zamkniecia/okres-zamknij")
def zamknij_okres(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
    potwierdzenie: str = Form(""),
    zatwierdzono: str = Form(""),
    bez_zatwierdzenia: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        _tylko_ksiegi_handlowe(kon)
        if not okres_id.strip().isdigit():
            raise HTTPException(status_code=400, detail="Wybierz okres z listy.")
        id_okresu = int(okres_id)
        sprawdz_potwierdzenie(potwierdzenie, f"ZAMKNIJ OKRES {id_okresu}")
        # Dokładnie jedno z dwóch: data zatwierdzenia albo zgoda na zamknięcie bez niej. Odmowa idzie przed zapisem.
        bez_daty = bez_zatwierdzenia.strip() != ""
        data_zatwierdzenia: date | None = None
        if not bez_daty:
            try:
                data_zatwierdzenia = date.fromisoformat(zatwierdzono.strip())
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail="Podaj dzień zatwierdzenia sprawozdania w formacie RRRR-MM-DD.",
                ) from None
        elif zatwierdzono.strip():
            raise HTTPException(
                status_code=400,
                detail="Podaj albo dzień zatwierdzenia, albo zgodę na zamknięcie bez niego, nie obie.",
            )

        def wykonaj() -> dict[str, Any]:
            wynik_zamkniecia = polecenia.zamknij_okres(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zamknięcie okresu {id_okresu}"),
                okres_id=id_okresu,
                data_zatwierdzenia=data_zatwierdzenia,
                bez_zatwierdzenia=bez_daty,
            )
            return {
                "tekst": (
                    f"Okres „{wynik_zamkniecia.okres.nazwa}” zamknięty. Wynik finansowy: "
                    f"{formatuj_kwote(wynik_zamkniecia.wynik_finansowy)}, przeksięgowany na konto 860. "
                    f"Pieczęć: {wynik_zamkniecia.suma_kontrolna}. "
                    + (
                        f"Data {data_zatwierdzenia.isoformat()} jest w dzienniku zdarzeń jako uchwała zatwierdzająca "
                        "sprawozdanie; od niej liczy się 15 dni na złożenie sprawozdania w KRS."
                        if data_zatwierdzenia is not None
                        else "Zamknięto bez daty zatwierdzenia: program nie zapisał uchwały i nie liczy od niej terminu KRS."
                    )
                )
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "zamknij_okres",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Zamknięcie okresu {id_okresu}")
        return _strona(request, kon, kon.rok_biezacy, None, wynik=opis, status=kod)


@router.post("/zamkniecia/wycena")
def wycen_zobowiazania(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
) -> Response:
    """Wycena zobowiązań w walucie: ZLECENIE workerowi, bo kursy NBP idą przez sieć, a strona sieci nie ma.

    Ta sama funkcja co CLI i okno (`wycen_zobowiazania_walutowe`) działa w zadaniu kolejki. Odmowa domeny
    (np. brak kursu NBP) i wynik wracają jako stan zadania w fragmencie HTMX. Trasa niczego nie liczy.
    """
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        _tylko_ksiegi_handlowe(kon)
        if not okres_id.strip().isdigit():
            return fragment_zadania(request, None, blad="Wybierz okres z listy.", status=400)
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "wycena_zobowiazan_walutowych",
                {"okres_id": int(okres_id)},
                kontekst=kon.kontekst(f"strona: wycena zobowiązań okres {okres_id}"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie, odnow_token="token-wycena")


@router.post("/zamkniecia/wycena-cofnij")
def cofnij_wycene(
    request: Request,
    token_operacji: str = Form(""),
    wycena_id: str = Form(""),
) -> Response:
    """Cofnięcie wyceny: lokalne (bez sieci), ta sama funkcja co CLI `ksiegi wycena cofnij` i okno.

    Numer wyceny wybiera się z listy wycen okresu, a nie wpisuje. Odmowa domeny zwalnia token, bo nic
    nie zostało zapisane i poprawione wysłanie ma się wykonać.
    """
    with otworz(request, EKRAN) as kon:
        _tylko_ksiegi_handlowe(kon)
        if not wycena_id.strip().isdigit():
            raise HTTPException(status_code=400, detail="Wybierz wycenę z listy.")
        id_wyceny = int(wycena_id)

        def wykonaj() -> dict[str, Any]:
            cofnieta = polecenia.cofnij_wycene_zobowiazania(
                kon.cfg,
                kon.conn,
                id_wyceny,
                kontekst=kon.kontekst(f"strona: cofnięcie wyceny {id_wyceny}"),
            )
            return {
                "tekst": (
                    f"Wycena {cofnieta.id} (rozrachunek {cofnieta.rozrachunek_id}) cofnięta stornem; "
                    "pozycja jest znowu niewyceniona."
                )
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "cofnij_wycene",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Cofnięcie wyceny {id_wyceny}")
        return _strona(request, kon, kon.rok_biezacy, None, wynik=opis, status=kod)


@router.post("/zamkniecia/wynik-rozlicz")
def rozlicz_wynik(
    request: Request,
    token_operacji: str = Form(""),
    data: str = Form(""),
    konto: str = Form(""),
    opis: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        _tylko_ksiegi_handlowe(kon)
        data_uchwaly = _data(data, "Data uchwały")
        if not konto.strip():
            raise HTTPException(
                status_code=400,
                detail="Wybierz konto podziału wyniku: 820 albo 801. Program nie ustala podziału sam.",
            )
        opis_dekretu = opis.strip()
        if not opis_dekretu:
            raise HTTPException(status_code=400, detail="Opis dekretu jest wymagany.")
        konto_docelowe = konto.strip()

        def wykonaj() -> dict[str, Any]:
            dekret_id = polecenia.rozlicz_wynik_finansowy(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: rozliczenie wyniku na {konto_docelowe}"),
                data_operacji=data_uchwaly,
                konto_docelowe=konto_docelowe,
                opis=opis_dekretu,
            )
            return {
                "tekst": (
                    f"Wynik przeniesiony z konta 860 na {konto_docelowe} dekretem {dekret_id} "
                    f"pod datą {data_uchwaly.isoformat()}."
                )
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "rozlicz_wynik",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis_wyniku, kod = widok_wyniku(wynik, stan, "Rozliczenie wyniku finansowego")
        return _strona(request, kon, data_uchwaly.year, None, wynik=opis_wyniku, status=kod)
