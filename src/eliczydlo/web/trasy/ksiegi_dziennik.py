"""Dziennik księgowań (księgi handlowe) — odpowiednik
`gui/screens/ksiegi_dziennik.py`.

Odczyt: `polecenia.pobierz_dziennik` — dziennik ostatniego okresu obrotowego.
Pusty `okres_nazwa` znaczy „nie ma żadnego okresu obrotowego” (normalny stan
świeżej spółki, nie awaria). Akcje wołają te same polecenia co CLI i okno:
osoba odpowiedzialna, wydruk, nowy dekret, storno czerwone, bilans otwarcia
i stawka amortyzacji bilansowej. Każda to operacja z jednorazowym tokenem.
Tor: księgi handlowe (KPiR: 404).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import plik_po_operacji, uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.okres_miesiaca import okres_id_z_napisu
from eliczydlo.web.strony import SZABLONY

router = APIRouter()
EKRAN = Ekran(klucz="ksiegi_dziennik", sciezka="/ksiegi/dziennik")

#: Liczba wierszy pozycji w formularzu dekretu i bilansu (puste wiersze są pomijane).
LICZBA_POZYCJI = 6

KOLUMNY = (
    Kolumna("id", "ID"),
    Kolumna("numer", "Numer"),
    Kolumna("data_operacji", "Data operacji"),
    Kolumna("data_zaksiegowania", "Data zaksięgowania"),
    Kolumna("opis", "Opis"),
    Kolumna("status", "Status"),
    Kolumna("dokument", "Dokument"),
)

KOLUMNY_ROZRACHUNKOW = (
    Kolumna("id", "ID"),
    Kolumna("zapis", "Zapis"),
    Kolumna("konto", "Konto"),
    Kolumna("nip", "NIP"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("termin", "Termin"),
    Kolumna("kwota", "Kwota"),
    Kolumna("pozostalo", "Pozostało"),
    Kolumna("rozliczenia", "Rozliczenia (ID: kwota)"),
)

KOLUMNY_ZAPISOW = (
    Kolumna("id", "ID zapisu"),
    Kolumna("konto", "Konto"),
    Kolumna("strona", "Strona"),
    Kolumna("data", "Data operacji"),
    Kolumna("kwota", "Kwota"),
    Kolumna("wolne", "Zostało"),
    Kolumna("opis", "Opis"),
)


def _rozliczenia_tekst(rozliczenia: tuple[polecenia.RozliczenieRozrachunku, ...]) -> str:
    """Rozliczenia rozrachunku w jednej komórce tabeli: `id: kwota zł (pozycja wyciągu N)`."""
    if not rozliczenia:
        return "—"
    return "; ".join(
        f"{z.id}: {z.kwota} zł" + (f" (pozycja wyciągu {z.wyciag_pozycja_id})" if z.wyciag_pozycja_id else "")
        for z in rozliczenia
    )


def _pozycje_z_formularza(
    konto: list[str], strona: list[str], kwota: list[str], opis: list[str]
) -> list[dict[str, str]]:
    """Wiersze formularza pozycji na pozycje dla usługi. Wiersz z samymi pustymi polami
    to pusty wiersz formularza, nie pozycja; resztę sprawdza usługa."""
    pozycje = [
        {"konto": k, "strona": s, "kwota": q, "opis": o}
        for k, s, q, o in zip(konto, strona, kwota, opis, strict=True)
    ]
    return [p for p in pozycje if any(p.values())]


@router.get(EKRAN.sciezka)
def dziennik(request: Request, okres_id: str = "") -> Response:
    with otworz(request, EKRAN) as kon:
        dane = polecenia.pobierz_dziennik(
            kon.cfg, kon.conn, kontekst=kon.kontekst("dziennik księgowań"), okres_id=okres_id_z_napisu(okres_id)
        )
        okresy = polecenia.pobierz_okresy_obrotowe(kon.cfg, kon.conn, kontekst=kon.kontekst("dziennik: lista okresów"))
        wiersze = [
            {
                "id": w.id,
                "numer": w.numer,
                "data_operacji": w.data_operacji,
                "data_zaksiegowania": w.data_zaksiegowania,
                "opis": w.opis,
                "status": w.status,
                "dokument": w.dokument,
            }
            for w in dane.wiersze
        ]
        okres = f"{dane.okres_nazwa} ({dane.okres_zakres}), status: {dane.okres_status}" if dane.okres_nazwa else ""
        rozrachunki = [
            {
                "id": r.id,
                "zapis": r.zapis_id,
                "konto": r.konto,
                "nip": r.nip,
                "rodzaj": r.rodzaj,
                "termin": r.termin,
                "kwota": r.kwota,
                "pozostalo": r.pozostalo,
                "rozliczenia": _rozliczenia_tekst(r.rozliczenia),
            }
            for r in polecenia.lista_rozrachunkow(kon.cfg, kon.conn, kontekst=kon.kontekst("dziennik: rozrachunki"))
        ]
        zapisy = [
            {
                "id": z.id,
                "konto": z.konto,
                "strona": z.strona,
                "data": z.data_operacji,
                "kwota": z.kwota,
                "wolne": z.wolne,
                "opis": z.opis,
            }
            for z in polecenia.lista_zapisow_do_rozliczenia(
                kon.cfg, kon.conn, kontekst=kon.kontekst("dziennik: zapisy do rozliczenia")
            )
        ]
    return strona_ekranu(
        request,
        kon,
        "ksiegi/dziennik.html",
        {
            "kolumny": KOLUMNY,
            "wiersze": wiersze,
            "okres": okres,
            "okres_id": "" if dane.okres_id is None else str(dane.okres_id),
            "bilans_dostepny": dane.okres_pierwszy,
            "okresy": [{"id": str(o.okres_id), "etykieta": o.etykieta} for o in okresy],
            "token": operacje.nowy_token(),
            "token_zaksieguj": operacje.nowy_token(),
            "token_storno": operacje.nowy_token(),
            "token_wycofaj_vat": operacje.nowy_token(),
            "token_bilans": operacje.nowy_token(),
            "token_stawka": operacje.nowy_token(),
            "token_dowod": operacje.nowy_token(),
            "wybory_dowodu": tuple((typ, typ) for typ in polecenia.TYPY_DOWODU_DEKRETU),
            "numery_pozycji": range(1, LICZBA_POZYCJI + 1),
            "kolumny_rozrachunkow": KOLUMNY_ROZRACHUNKOW,
            "rozrachunki": rozrachunki,
            "kolumny_zapisow": KOLUMNY_ZAPISOW,
            "zapisy": zapisy,
            "token_rozrachunek_otworz": operacje.nowy_token(),
            "token_rozrachunek_rozlicz": operacje.nowy_token(),
            "token_rozrachunek_cofnij": operacje.nowy_token(),
        },
    )


@router.post(f"{EKRAN.sciezka}/osoba")
def osoba(
    request: Request, token_operacji: str = Form(""), nazwa: str = Form(""), okres_id: str = Form("")
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.ustal_osobe_odpowiedzialna(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: osoba odpowiedzialna za zapisy"),
            nazwa=nazwa,
            okres_id=okres_id_z_napisu(okres_id),
        )

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_osoba_ustal",
        tytul="Osoba odpowiedzialna",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/zaksieguj")
def zaksieguj(
    request: Request,
    token_operacji: str = Form(""),
    data_operacji_tekst: str = Form(""),
    data_zaksiegowania_tekst: str = Form(""),
    opis_dekretu: str = Form(""),
    dokument_id_tekst: str = Form(""),
    typ_dowodu: str = Form(""),
    uzasadnienie_dowodu: str = Form(""),
    wykaz_dowodow: str = Form(""),
    numer_dowodu: str = Form(""),
    data_dowodu_tekst: str = Form(""),
    konto: list[str] = Form([]),
    strona: list[str] = Form([]),
    kwota: list[str] = Form([]),
    opis: list[str] = Form([]),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "data operacji": data_operacji_tekst,
                "data zaksięgowania": data_zaksiegowania_tekst,
                "opis dekretu": opis_dekretu,
            }
        )
        dekret_id = polecenia.zaksieguj_dekret(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zaksięgowanie dekretu {opis_dekretu.strip()}"),
            data_operacji_tekst=data_operacji_tekst,
            data_zaksiegowania_tekst=data_zaksiegowania_tekst,
            opis_dekretu=opis_dekretu,
            pozycje=_pozycje_z_formularza(konto, strona, kwota, opis),
            dokument_id_tekst=dokument_id_tekst,
            typ_dowodu=typ_dowodu,
            uzasadnienie_dowodu=uzasadnienie_dowodu,
            wykaz_dowodow=wykaz_dowodow,
            numer_dowodu=numer_dowodu,
            data_dowodu_tekst=data_dowodu_tekst,
        )
        return f"Dekret {dekret_id} zaksięgowany."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_dziennik_zaksieguj",
        tytul="Nowy dekret",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/storno")
def storno(
    request: Request,
    token_operacji: str = Form(""),
    dekret: str = Form(""),
    data_zaksiegowania_tekst: str = Form(""),
    opis_storna: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "ID dekretu": dekret,
                "data zaksięgowania": data_zaksiegowania_tekst,
                "opis storna": opis_storna,
            }
        )
        storno_id = polecenia.stornuj_dekret(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: storno dekretu {dekret.strip()}"),
            dekret_id_tekst=dekret,
            data_zaksiegowania_tekst=data_zaksiegowania_tekst,
            opis_storna=opis_storna,
        )
        zdanie = polecenia.zdanie_o_wplacie_po_stornie(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: zdanie o wpłacie po stornie"),
            dekret_id_tekst=dekret,
        )
        komunikat = f"Storno zapisane jako dekret {storno_id}; kwoty dekretu zostały zdjęte z kont."
        return komunikat if zdanie is None else f"{komunikat} {zdanie}"

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_dziennik_storno",
        tytul="Storno dekretu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/wycofaj-vat")
def wycofaj_vat(
    request: Request,
    token_operacji: str = Form(""),
    dekret: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"ID dekretu": dekret})
        wiersz_id = polecenia.wycofaj_wiersz_vat_zakupu(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: wycofanie wiersza VAT po stornie dekretu {dekret.strip()}"),
            dekret_id_tekst=dekret,
        )
        return f"Wiersz rejestru VAT zakupu {wiersz_id} wycofany; jego treść zapisana w dzienniku."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_dziennik_wycofaj_vat",
        tytul="Wycofanie wiersza VAT",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/dowod")
def uzupelnij_dowod(
    request: Request,
    token_operacji: str = Form(""),
    dekret: str = Form(""),
    numer_dowodu: str = Form(""),
    data_dowodu_tekst: str = Form(""),
    typ_dowodu: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "ID dekretu": dekret,
                "numer dowodu": numer_dowodu,
                "data dowodu": data_dowodu_tekst,
                "typ dowodu": typ_dowodu,
            }
        )
        polecenia.uzupelnij_dowod_dekretu(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: uzupelnienie dowodu dekretu {dekret.strip()}"),
            dekret_id_tekst=dekret,
            numer_dowodu=numer_dowodu,
            data_dowodu_tekst=data_dowodu_tekst,
            typ_dowodu=typ_dowodu,
        )
        return f"Dowód dekretu {dekret.strip()} uzupełniony. Kwoty i konta bez zmian."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_dziennik_dowod",
        tytul="Uzupełnij dowód dekretu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/bilans-otwarcia")
def bilans_otwarcia(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    opis_bilansu: str = Form(""),
    konto: list[str] = Form([]),
    strona: list[str] = Form([]),
    kwota: list[str] = Form([]),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"okres": okres})
        dekret_id = polecenia.wprowadz_bilans_otwarcia(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: bilans otwarcia okresu {okres.strip()}"),
            okres_id_tekst=okres,
            pozycje=_pozycje_z_formularza(konto, strona, kwota, [""] * len(konto)),
            opis_bilansu=opis_bilansu,
        )
        return f"Bilans otwarcia zaksięgowany dekretem {dekret_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_dziennik_bilans",
        tytul="Bilans otwarcia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/stawka")
def stawka(
    request: Request,
    token_operacji: str = Form(""),
    srodek: str = Form(""),
    stawka: str = Form(""),
    umorzenie_poczatkowe_tekst: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        # Umorzenie sprzed ksiąg jest opcjonalne przy zmianie stawki: puste pole zostawia wpisaną wartość.
        uzupelnij({"ID składnika": srodek, "stawka roczna": stawka})
        polecenia.ustal_stawke_amortyzacji_bilansowej(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: stawka amortyzacji bilansowej składnika {srodek.strip()}"),
            srodek_trwaly_id_tekst=srodek,
            stawka_tekst=stawka,
            umorzenie_poczatkowe_tekst=umorzenie_poczatkowe_tekst,
        )
        return f"Stawka amortyzacji bilansowej składnika {srodek.strip()} zapisana."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_dziennik_stawka",
        tytul="Stawka amortyzacji bilansowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/wydruk")
def wydruk(request: Request, token_operacji: str = Form(""), okres_id: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Path:
        return polecenia.wydruk_dziennika(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: wydruk dziennika"),
            okres_id=okres_id_z_napisu(okres_id),
        )

    return plik_po_operacji(
        request,
        EKRAN,
        tytul="Wydruk dziennika",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )


@router.get(f"{EKRAN.sciezka}/pozycja")
def nowa_pozycja(
    request: Request, numer_pozycji: list[str] = Query([]), z_opisem: str = Query("")
) -> Response:
    """Fragment HTMX: jedna pusta pozycja dekretu albo bilansu („Dodaj pozycję”). Numer to największy
    numer już w formularzu + 1, tak jak wiersze kreatora faktury; bez JS przycisk nie robi nic."""
    with otworz(request, EKRAN):
        pass
    numery = [int(n) for n in numer_pozycji if n.isdigit()]
    return SZABLONY.TemplateResponse(
        request,
        "ksiegi/_pozycja.html",
        {"numer": max(numery, default=0) + 1, "z_opisem": z_opisem == "1"},
    )


@router.post(f"{EKRAN.sciezka}/rozrachunki/otworz")
def rozrachunek_otworz(
    request: Request,
    token_operacji: str = Form(""),
    zapis: str = Form(""),
    termin: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"ID zapisu": zapis, "termin": termin})
        rozrachunek_id = polecenia.otworz_rozrachunek(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: otwarcie rozrachunku zapisu {zapis.strip()}"),
            zapis_id_tekst=zapis,
            termin_tekst=termin,
        )
        return f"Zapis {zapis.strip()} jest rozrachunkiem nr {rozrachunek_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_dziennik_rozrachunek_otworz",
        tytul="Otwarcie rozrachunku",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/rozrachunki/rozlicz")
def rozrachunek_rozlicz(
    request: Request,
    token_operacji: str = Form(""),
    rozrachunek: str = Form(""),
    zapis: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"ID rozrachunku": rozrachunek, "ID zapisu": zapis})
        rozliczenie_id = polecenia.rozlicz_rozrachunek(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: rozliczenie rozrachunku {rozrachunek.strip()}"),
            rozrachunek_id=rozrachunek,
            zapis_id=zapis,
            kwota=kwota,
        )
        return f"Rozrachunek {rozrachunek.strip()} rozliczony zapisem {zapis.strip()}: rozliczenie nr {rozliczenie_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_dziennik_rozrachunek_rozlicz",
        tytul="Rozliczenie rozrachunku",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/rozrachunki/cofnij")
def rozrachunek_cofnij(
    request: Request,
    token_operacji: str = Form(""),
    rozliczenie: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"ID rozliczenia": rozliczenie})
        polecenia.cofnij_rozliczenie(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: cofnięcie rozliczenia {rozliczenie.strip()}"),
            rozliczenie_id=rozliczenie,
        )
        return f"Rozliczenie {rozliczenie.strip()} cofnięte; zapisy w księgach zostają."

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_dziennik_rozrachunek_cofnij",
        tytul="Cofnięcie rozliczenia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )
