"""Osoby i umowy płacowe płatnika (kartoteka płacowa) — odpowiednik
`gui/screens/kartoteka_placowa.py`.

Odczyt: `polecenia.lista_umow_placowych` i `polecenia.lista_stop_wypadkowych`.
Trzy czynności jak w oknie: dodanie osoby z umową (`zapisz_umowe_placowa`),
zakończenie umowy otwartej (`zakoncz_umowe_placowa`) i dodanie stopy
wypadkowej (`zapisz_stope_wypadkowa`). Strona niczego nie liczy; odmowy usługi
wracają jako komunikat. PESEL przychodzi tylko w formularzu, nigdy nie wraca
w wyniku ani na stronę (tam wyłącznie zamaskowany).

Wybór kodu tytułu i rodzaju idzie z zamkniętej listy: „brak" przy kodzie
znaczy nieodpłatne powołanie (kod pusty), a zgodność kodu z rodzajem pilnuje
usługa.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="kartoteka_placowa", sciezka="/kartoteka-placowa")

_RODZAJE = (
    ("umowa_o_prace", "Umowa o pracę"),
    ("umowa_zlecenia", "Umowa zlecenia"),
    ("powolanie", "Powołanie (członek zarządu)"),
)
_ODPLATNOSC = (("tak", "Tak, wypłacana"), ("nie", "Nie, nieodpłatna"))
_KODY = (
    ("011000", "011000 — umowa o pracę"),
    ("041100", "041100 — umowa zlecenia"),
    ("225000", "225000 — powołanie z wynagrodzeniem"),
    ("brak", "brak — powołanie nieodpłatne"),
)
_KUP = (
    ("podstawowe", "Podstawowe"),
    ("podwyzszone", "Podwyższone"),
    ("procent20", "20% (zlecenie)"),
    ("brak", "Brak"),
)
_PIT2 = (("tak", "Tak"), ("nie", "Nie"))
_PPK = (("nie_uczestniczy", "Nie uczestniczy"), ("uczestniczy", "Uczestniczy"))

KOLUMNY_UMOW = (
    Kolumna("osoba", "Osoba"),
    Kolumna("pesel", "PESEL"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("od", "Od"),
    Kolumna("do", "Do"),
    Kolumna("kod", "Kod tytułu"),
    Kolumna("zakres", "Zakres składek"),
    Kolumna("kup", "KUP"),
    Kolumna("pit2", "PIT-2"),
    Kolumna("ppk", "PPK"),
)
KOLUMNY_STOP = (
    Kolumna("od", "Od"),
    Kolumna("do", "Do"),
    Kolumna("stopa", "Stopa"),
    Kolumna("zrodlo", "Źródło"),
)


def _etykieta(wartosci: tuple[tuple[str, str], ...], klucz: str) -> str:
    return dict(wartosci).get(klucz, klucz)


@router.get(EKRAN.sciezka)
def kartoteka_placowa(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        umowy = polecenia.lista_umow_placowych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kartoteka płacowa: umowy")
        )
        stopy = polecenia.lista_stop_wypadkowych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kartoteka płacowa: stopy")
        )
        wiersze_umow = [
            {
                "osoba": f"{u.imie} {u.nazwisko}",
                "pesel": u.pesel_zamaskowany,
                "rodzaj": _etykieta(_RODZAJE, u.rodzaj),
                "od": u.obowiazuje_od.isoformat(),
                "do": u.obowiazuje_do.isoformat() if u.obowiazuje_do else "trwa",
                "kod": u.kod_tytulu or "—",
                "zakres": ", ".join(u.zakres) or "—",
                "kup": _etykieta(_KUP, u.kup),
                "pit2": "tak" if u.pit2 else "nie",
                "ppk": _etykieta(_PPK, u.ppk),
            }
            for u in umowy
        ]
        wiersze_stop = [
            {
                "od": s.obowiazuje_od.isoformat(),
                "do": s.obowiazuje_do.isoformat() if s.obowiazuje_do else "trwa",
                "stopa": f"{s.stopa.replace('.', ',')} %",
                "zrodlo": s.podstawa,
            }
            for s in stopy
        ]
        otwarte = [
            (str(u.id), f"{u.imie} {u.nazwisko} — {u.pesel_zamaskowany} — od {u.obowiazuje_od.isoformat()}")
            for u in umowy
            if u.obowiazuje_do is None
        ]
        kafelki = (
            ("Umów w kartotece", str(len(umowy))),
            ("Umów otwartych", str(len(otwarte))),
            ("Stóp wypadkowych", str(len(stopy))),
        )
    return strona_ekranu(
        request,
        kon,
        "kartoteka_placowa/lista.html",
        {
            "kolumny_umow": KOLUMNY_UMOW,
            "wiersze_umow": wiersze_umow,
            "kolumny_stop": KOLUMNY_STOP,
            "wiersze_stop": wiersze_stop,
            "kafelki": kafelki,
            "do_zakonczenia": otwarte,
            "opcje_rodzaju": _RODZAJE,
            "opcje_odplatnosci": _ODPLATNOSC,
            "opcje_kodu": _KODY,
            "opcje_kup": _KUP,
            "opcje_pit2": _PIT2,
            "opcje_ppk": _PPK,
            "token_umowa": operacje.nowy_token(),
            "token_zakoncz": operacje.nowy_token(),
            "token_stopa": operacje.nowy_token(),
        },
    )


@router.post(f"{EKRAN.sciezka}/umowa")
def dodaj_umowe(
    request: Request,
    token_operacji: str = Form(""),
    imie: str = Form(""),
    nazwisko: str = Form(""),
    pesel: str = Form(""),
    rodzaj: str = Form(""),
    odplatnosc: str = Form(""),
    kod_tytulu: str = Form(""),
    kup: str = Form(""),
    pit2: str = Form(""),
    ppk: str = Form(""),
    obowiazuje_od: str = Form(""),
    obowiazuje_do: str = Form(""),
    dobrowolne_chorobowe: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        # PESEL w tej liście jest tylko sprawdzany na obecność; numer nie trafia
        # do komunikatu, do kontekstu ani do wyniku.
        uzupelnij(
            {
                "imię": imie,
                "nazwisko": nazwisko,
                "PESEL": pesel,
                "rodzaj umowy": rodzaj,
                "odpłatność": odplatnosc,
                "kod tytułu": kod_tytulu,
                "KUP": kup,
                "PIT-2": pit2,
                "PPK": ppk,
                "data początku": obowiazuje_od,
            }
        )
        umowa_id = polecenia.zapisz_umowe_placowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: dodanie umowy płacowej"),
            imie=imie.strip(),
            nazwisko=nazwisko.strip(),
            pesel=pesel,
            rodzaj=rodzaj,
            obowiazuje_od_tekst=obowiazuje_od.strip(),
            obowiazuje_do_tekst=obowiazuje_do.strip() or None,
            wynagradzany=odplatnosc == "tak",
            kod_tytulu=None if kod_tytulu == "brak" else kod_tytulu,
            kup=kup,
            pit2=pit2 == "tak",
            ppk=ppk,
            dobrowolne_chorobowe=bool(dobrowolne_chorobowe),
        )
        return f"Zapisano umowę nr {umowa_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="umowa_placowa_dodaj",
        tytul="Dodanie umowy płacowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/zakoncz")
def zakoncz_umowe(
    request: Request,
    token_operacji: str = Form(""),
    umowa_id: int = Form(...),
    obowiazuje_do: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data końca": obowiazuje_do})
        polecenia.zakoncz_umowe_placowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zakończenie umowy nr {umowa_id}"),
            umowa_id=umowa_id,
            obowiazuje_do_tekst=obowiazuje_do.strip(),
        )
        return f"Umowa nr {umowa_id} zakończona z dniem {obowiazuje_do.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="umowa_placowa_zakoncz",
        tytul="Zakończenie umowy płacowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/stopa")
def dodaj_stope(
    request: Request,
    token_operacji: str = Form(""),
    obowiazuje_od: str = Form(""),
    obowiazuje_do: str = Form(""),
    stopa: str = Form(""),
    podstawa: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {"data początku": obowiazuje_od, "stopa": stopa, "źródło stopy": podstawa}
        )
        stopa_id = polecenia.zapisz_stope_wypadkowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: dodanie stopy wypadkowej"),
            obowiazuje_od_tekst=obowiazuje_od.strip(),
            obowiazuje_do_tekst=obowiazuje_do.strip() or None,
            stopa_tekst=stopa.strip(),
            podstawa=podstawa,
        )
        return f"Zapisano stopę wypadkową nr {stopa_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="stopa_wypadkowa_dodaj",
        tytul="Dodanie stopy wypadkowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )
