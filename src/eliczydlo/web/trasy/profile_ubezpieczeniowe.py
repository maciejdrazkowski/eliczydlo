"""Profile ubezpieczeniowe (kartoteka KPiR) — odpowiednik
`gui/screens/profile_ubezpieczeniowe.py`.

Trzy OSOBNE czynności, jak w oknie: osoba (`zapisz_profil_ubezpieczonego`)
→ okres (`zapisz_okres_ubezpieczenia`) → ulga (`zapisz_ulge_skladkowa`).
Podstawę z etatu (`zapisz_podstawe_etatu`) zapisuje osobna czynność: jest kartoteką
osoby w miesiącach, nie okresu.
PESEL wchodzi tylko w formularzu osoby i nigdy nie wraca na stronę
(widok ma `pesel_zamaskowany`); komunikat odmowy nie może go powtórzyć,
bo wynik operacji trafia do `web.db`. Data końca okresu/ulgi wymaga
świadomej decyzji: albo data, albo zaznaczone „bez daty końca" (puste pole
nie oznacza po cichu okresu bezterminowego). Tor KPiR (spółka: 404).
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import data_z_napisu, fragment_historii, koniec_miesiaca_okna, uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="profile_ubezpieczeniowe", sciezka="/profile-ubezpieczeniowe")

# Rola „pracownik" kryje każdą osobę zgłaszaną przez płatnika (pracownik,
# zleceniobiorca, członek zarządu z powołania) — rodzaj stosunku niesie
# `umowa_placowa.rodzaj`, nie rola (migracja 0073); etykieta „Pracownik"
# kłamałaby o zleceniobiorcy i nieodpłatnym zarządzie.
ROLE = (("wlasciciel", "Właściciel"), ("osoba_wspolpracujaca", "Osoba współpracująca"), ("pracownik", "Osoba zgłaszana przez płatnika"))
PODSTAWY_ZDROWOTNEJ = (("dochod", "Dochód"), ("przychod", "Przychód"), ("ryczalt", "Ryczałt"))
SKLADKI = (
    ("emerytalne", "Emerytalne"),
    ("rentowe", "Rentowe"),
    ("wypadkowe", "Wypadkowe"),
    ("chorobowe", "Chorobowe"),
    ("zdrowotne", "Zdrowotne"),
)
RODZAJE_ULG = (
    ("ulga_na_start", "Ulga na start"),
    ("preferencyjne_skladki", "Preferencyjne składki"),
    ("maly_zus_plus", "Mały ZUS Plus"),
    ("wakacje_skladkowe", "Wakacje składkowe (art. 17a)"),
)
#: Pierwsza opcja to brak odpowiedzi i jest zaznaczona domyślnie: bez tego formularz wysłałby „nie”
#: bez świadomego wyboru właściciela.
ODPOWIEDZI_PRACODAWCA = (
    ("", "Nie wybrano"),
    ("nie", "Nie"),
    ("tak", "Tak"),
)
_ETYKIETY_ROLI = dict(ROLE)
_ETYKIETY_SKLADEK = dict(SKLADKI)

KOLUMNY_OKRESOW = (
    Kolumna("kod", "Kod tytułu"),
    Kolumna("opis", "Opis"),
    Kolumna("zakres", "Zakres składek"),
    Kolumna("podstawa", "Podstawa zdrowotnej"),
    Kolumna("podstawa_deklarowana", "Podstawa deklarowana"),
    Kolumna("od", "Obowiązuje od"),
    Kolumna("do", "Obowiązuje do"),
    Kolumna("biezacy", "Bieżący"),
)
KOLUMNY_ULG = (
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("od", "Obowiązuje od"),
    Kolumna("do", "Obowiązuje do"),
    Kolumna("podstawa", "Podstawa prawna"),
)
KOLUMNY_PODSTAW = (
    Kolumna("od", "Miesiąc od"),
    Kolumna("do", "Miesiąc do"),
    Kolumna("kwota", "Kwota za miesiąc (zł)"),
)


def _koniec(obowiazuje_do: str, bez_konca: str) -> str | None:
    """Data końca albo świadome „bez daty końca”; puste pole bez zaznaczenia
    to odmowa, nie okres bezterminowy. Data wpisana przy zaznaczonym „bez daty końca” to też odmowa."""
    if bez_konca:
        if obowiazuje_do.strip():
            raise ValueError(
                "Wpisano datę końca, a zaznaczono „Bez daty końca (okres otwarty)”. Odznacz jedno z dwóch."
            )
        return None
    if not obowiazuje_do.strip():
        raise ValueError("Podaj datę końca albo zaznacz „Bez daty końca (okres otwarty)”.")
    return obowiazuje_do.strip()


@router.get(EKRAN.sciezka)
def profile_ubezpieczeniowe(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dzisiaj = kon.teraz.date()
        na_dzien = data_z_napisu(request.query_params.get("na_dzien"), dzisiaj, "na dzień")
        profile = polecenia.pobierz_dane_profili_ubezpieczeniowych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("profile ubezpieczeniowe"), na_dzien=na_dzien
        )
        osoby = []
        okresy_do_ulg: list[tuple[str, str]] = []
        ulgi_do_usuniecia: list[tuple[str, str]] = []
        for osoba in profile:
            okresy = []
            for okres in osoba.okresy:
                okresy.append(
                    {
                        "kod": okres.kod_tytulu,
                        "opis": okres.kod_tytulu_opis,
                        "zakres": ", ".join(_ETYKIETY_SKLADEK.get(s, s) for s in okres.zakres_skladek),
                        "podstawa": okres.podstawa_zdrowotnej,
                        "podstawa_deklarowana": okres.podstawa_deklarowana_tekst,
                        "od": okres.obowiazuje_od.isoformat(),
                        "do": okres.obowiazuje_do.isoformat() if okres.obowiazuje_do else "nadal",
                        "biezacy": "Bieżący" if okres.biezacy else "",
                        "ulgi": [
                            {
                                "rodzaj": u.rodzaj,
                                "od": u.obowiazuje_od.isoformat(),
                                "do": u.obowiazuje_do.isoformat() if u.obowiazuje_do else "nadal",
                                "podstawa": u.podstawa_prawna,
                            }
                            for u in okres.ulgi
                        ],
                    }
                )
                ulgi_do_usuniecia.extend(
                    (
                        str(u.id),
                        f"nr {u.id}: {u.rodzaj}, od {u.obowiazuje_od.isoformat()}, "
                        f"do {u.obowiazuje_do.isoformat() if u.obowiazuje_do else 'bez końca'}",
                    )
                    for u in okres.ulgi
                )
                okresy_do_ulg.append(
                    (str(okres.id), f"{osoba.imie} {osoba.nazwisko} — {okres.kod_tytulu}, od {okres.obowiazuje_od.isoformat()}")
                )
            osoby.append(
                {
                    "naglowek": f"{osoba.imie} {osoba.nazwisko} · {osoba.pesel_zamaskowany} · "
                    f"{_ETYKIETY_ROLI.get(osoba.rola, osoba.rola)} · {'aktywny' if osoba.aktywny else 'nieaktywny'}",
                    "okresy": okresy,
                    "podstawy": [
                        {
                            "od": p.miesiac_od,
                            "do": p.miesiac_do or "nadal",
                            "kwota": p.kwota_tekst,
                        }
                        for p in osoba.podstawy_etatu
                    ],
                }
            )
        osoby_do_wyboru = [(str(o.id), f"{o.imie} {o.nazwisko}") for o in profile]
        podstawy_do_zmiany = [
            (
                str(p.id),
                f"{o.imie} {o.nazwisko}: od {p.miesiac_od} do {p.miesiac_do or 'nadal'}, {p.kwota_tekst} zł",
            )
            for o in profile
            for p in o.podstawy_etatu
        ]
        osoby_nieaktywne = [(str(o.id), f"{o.imie} {o.nazwisko}") for o in profile if not o.aktywny]
        kafelki = (
            ("Ubezpieczonych", str(len(profile))),
            ("Aktywnych", str(sum(1 for o in profile if o.aktywny))),
            ("Bez okresu ubezpieczenia", str(sum(1 for o in profile if not o.okresy))),
            ("Okresów otwartych (wszyscy)", str(sum(1 for o in profile for ok in o.okresy if ok.obowiazuje_do is None))),
        )
    return strona_ekranu(
        request,
        kon,
        "profile_ubezpieczeniowe/lista.html",
        {
            "osoby": osoby,
            "osoby_do_wyboru": osoby_do_wyboru,
            "podstawy_do_zmiany": podstawy_do_zmiany,
            "osoby_nieaktywne": osoby_nieaktywne,
            "okresy_do_ulg": okresy_do_ulg,
            "ulgi_do_usuniecia": ulgi_do_usuniecia,
            "kafelki": kafelki,
            "na_dzien": na_dzien.isoformat(),
            "dzisiaj": dzisiaj.isoformat(),
            "kolumny_okresow": KOLUMNY_OKRESOW,
            "kolumny_ulg": KOLUMNY_ULG,
            "kolumny_podstaw": KOLUMNY_PODSTAW,
            "role": ROLE,
            "podstawy": PODSTAWY_ZDROWOTNEJ,
            "skladki": SKLADKI,
            "rodzaje_ulg": RODZAJE_ULG,
            "odpowiedzi_pracodawca": ODPOWIEDZI_PRACODAWCA,
            "token_osoba": operacje.nowy_token(),
            "token_osoba_dezaktywuj": operacje.nowy_token(),
            "token_osoba_przywroc": operacje.nowy_token(),
            "token_osoba_popraw": operacje.nowy_token(),
            "token_okres": operacje.nowy_token(),
            "token_ulga": operacje.nowy_token(),
            "token_ulga_usun": operacje.nowy_token(),
            "token_okres_usun": operacje.nowy_token(),
            "token_podstawa_etatu_popraw": operacje.nowy_token(),
            "token_podstawa_etatu_usun": operacje.nowy_token(),
            "token_skladka_reczna": operacje.nowy_token(),
            "token_podstawa_etatu": operacje.nowy_token(),
            "token_podstawa_etatu_zamknij": operacje.nowy_token(),
            "token_zamknij": operacje.nowy_token(),
            "token_okres_podstawa": operacje.nowy_token(),
            "token_mzp": operacje.nowy_token(),
        },
    )


@router.get(f"{EKRAN.sciezka}/historia")
def historia(request: Request, ubezpieczony_id: int) -> Response:
    with otworz(request, EKRAN) as kon:
        wpisy = polecenia.pobierz_historie_ubezpieczenia(
            kon.cfg, kon.conn, ubezpieczony_id, kontekst=kon.kontekst("historia ubezpieczonego")
        )
    return fragment_historii(request, wpisy, "Brak wpisów historii dla tej osoby.")


@router.post(f"{EKRAN.sciezka}/osoba")
def dodaj_osobe(
    request: Request,
    token_operacji: str = Form(""),
    imie: str = Form(""),
    nazwisko: str = Form(""),
    pesel: str = Form(""),
    rola: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"imię": imie, "nazwisko": nazwisko, "PESEL": pesel})
        try:
            nowy_id = polecenia.zapisz_profil_ubezpieczonego(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: założenie profilu ubezpieczonego {imie.strip()} {nazwisko.strip()}"),
                imie=imie,
                nazwisko=nazwisko,
                pesel=pesel,
                rola=rola,
            )
        except Exception as blad:
            # Komunikat odmowy może powtórzyć wpisany PESEL, a wynik trafia do web.db.
            surowy = pesel.strip()
            tekst_bledu = str(blad).replace(surowy, "[PESEL]") if surowy else str(blad)
            raise ValueError(tekst_bledu) from None
        return f"Zapisano profil ubezpieczonego nr {nowy_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="ubezpieczony_dodaj",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Dodanie profilu ubezpieczonego",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/osoba-dezaktywuj")
def dezaktywuj_osobe(
    request: Request,
    token_operacji: str = Form(""),
    ubezpieczony_id: int = Form(...),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.dezaktywuj_osobe_ubezpieczenia(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: dezaktywacja osoby ubezpieczonej nr {ubezpieczony_id}"),
            ubezpieczony_id=ubezpieczony_id,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="ubezpieczony_dezaktywuj",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Dezaktywacja osoby ubezpieczonej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/osoba-popraw")
def popraw_osobe(
    request: Request,
    token_operacji: str = Form(""),
    ubezpieczony_id: int = Form(...),
    imie: str = Form(""),
    nazwisko: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"imię": imie, "nazwisko": nazwisko})
        return polecenia.popraw_osobe_ubezpieczenia(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: poprawka danych osoby ubezpieczonej nr {ubezpieczony_id}"),
            ubezpieczony_id=ubezpieczony_id,
            imie=imie,
            nazwisko=nazwisko,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="ubezpieczony_popraw",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Poprawka danych osoby ubezpieczonej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/osoba-przywroc")
def przywroc_osobe(
    request: Request,
    token_operacji: str = Form(""),
    ubezpieczony_id: int = Form(...),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.przywroc_osobe_ubezpieczenia(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: przywrócenie osoby ubezpieczonej nr {ubezpieczony_id}"),
            ubezpieczony_id=ubezpieczony_id,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="ubezpieczony_przywroc",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Przywrócenie osoby ubezpieczonej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/okres")
def dodaj_okres(
    request: Request,
    token_operacji: str = Form(""),
    ubezpieczony_id: int = Form(...),
    kod_tytulu: str = Form(""),
    zakres_skladek: list[str] = Form(default_factory=list),
    podstawa_zdrowotnej: str = Form(""),
    podstawa_deklarowana: str = Form(""),
    obowiazuje_od: str = Form(""),
    obowiazuje_do: str = Form(""),
    bez_konca: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"kod tytułu ubezpieczenia": kod_tytulu})
        if not zakres_skladek:
            raise ValueError("Zaznacz przynajmniej jeden rodzaj składki.")
        okres_id = polecenia.zapisz_okres_ubezpieczenia(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: dodanie okresu ubezpieczenia osoby nr {ubezpieczony_id}"),
            ubezpieczony_id=ubezpieczony_id,
            kod_tytulu=kod_tytulu.strip(),
            obowiazuje_od_tekst=obowiazuje_od,
            obowiazuje_do_tekst=_koniec(obowiazuje_do, bez_konca),
            zakres_skladek=tuple(zakres_skladek),
            podstawa_zdrowotnej=podstawa_zdrowotnej,
            podstawa_deklarowana=podstawa_deklarowana.strip() or None,
        )
        return f"Zapisano okres ubezpieczenia nr {okres_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="okres_ubezpieczenia_dodaj",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Dodanie okresu ubezpieczenia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/podstawa-etatu")
def dodaj_podstawe_etatu(
    request: Request,
    token_operacji: str = Form(""),
    ubezpieczony_id: int = Form(...),
    miesiac_od: str = Form(""),
    miesiac_do: str = Form(""),
    bez_konca: str = Form(""),
    kwota: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"miesiąc od": miesiac_od, "kwota": kwota})
        return polecenia.zapisz_podstawe_etatu(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: podstawa z etatu osoby nr {ubezpieczony_id} od {miesiac_od.strip()}"),
            ubezpieczony_id=ubezpieczony_id,
            miesiac_od=miesiac_od.strip(),
            miesiac_do=koniec_miesiaca_okna(miesiac_do, bez_konca),
            kwota_tekst=kwota.strip(),
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="podstawa_etatu_dodaj",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Dodanie podstawy z etatu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/ulga")
def dodaj_ulge(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: int = Form(...),
    rodzaj: str = Form(""),
    obowiazuje_od: str = Form(""),
    obowiazuje_do: str = Form(""),
    bez_konca: str = Form(""),
    podstawa_prawna: str = Form(""),
    byly_pracodawca: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"podstawa prawna": podstawa_prawna})
        return polecenia.zapisz_ulge_skladkowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: dodanie ulgi składkowej do okresu nr {okres_id}"),
            okres_ubezpieczenia_id=okres_id,
            rodzaj=rodzaj,
            obowiazuje_od_tekst=obowiazuje_od,
            obowiazuje_do_tekst=_koniec(obowiazuje_do, bez_konca),
            podstawa_prawna=podstawa_prawna.strip(),
            byly_pracodawca=None if not byly_pracodawca else byly_pracodawca == "tak",
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="ulga_skladkowa_dodaj",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Dodanie ulgi składkowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/ulga-usun")
def usun_ulge_skladkowa(
    request: Request,
    token_operacji: str = Form(""),
    ulga_id: int = Form(...),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.usun_ulge_skladkowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie ulgi składkowej nr {ulga_id}"),
            ulga_id=ulga_id,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="ulga_skladkowa_usun",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Usunięcie ulgi składkowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/okres-usun")
def usun_okres_ubezpieczenia(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: int = Form(...),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.usun_okres_ubezpieczenia(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie okresu ubezpieczenia nr {okres_id}"),
            okres_id=okres_id,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="okres_ubezpieczenia_usun",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Usunięcie okresu ubezpieczenia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/podstawa-etatu-popraw")
def popraw_podstawe_etatu(
    request: Request,
    token_operacji: str = Form(""),
    okno_id: int = Form(...),
    kwota: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"kwota": kwota})
        return polecenia.popraw_podstawe_etatu(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: poprawka podstawy z etatu nr {okno_id}"),
            okno_id=okno_id,
            kwota_tekst=kwota.strip(),
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="podstawa_etatu_popraw",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Poprawka podstawy z etatu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/podstawa-etatu-usun")
def usun_podstawe_etatu(
    request: Request,
    token_operacji: str = Form(""),
    okno_id: int = Form(...),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.usun_podstawe_etatu(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie podstawy z etatu nr {okno_id}"),
            okno_id=okno_id,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="podstawa_etatu_usun",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Usunięcie podstawy z etatu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/podstawa-etatu-zamknij")
def zamknij_podstawe_etatu(
    request: Request,
    token_operacji: str = Form(""),
    ubezpieczony_id: int = Form(...),
    miesiac_do: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"ostatni miesiąc okna": miesiac_do})
        return polecenia.zamknij_podstawe_etatu(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zamknięcie podstawy z etatu osoby nr {ubezpieczony_id}"),
            ubezpieczony_id=ubezpieczony_id,
            miesiac_do=miesiac_do.strip(),
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="podstawa_etatu_zamknij",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Zamknięcie podstawy z etatu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/okres-zamknij")
def zamknij_okres(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: int = Form(...),
    obowiazuje_do: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"obowiązuje do": obowiazuje_do})
        if not obowiazuje_do.strip():
            raise ValueError("Podaj ostatni dzień okresu.")
        return polecenia.zamknij_okres_ubezpieczenia(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zamknięcie okresu ubezpieczenia nr {okres_id}"),
            okres_id=okres_id,
            obowiazuje_do_tekst=obowiazuje_do.strip(),
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="okres_ubezpieczenia_zamknij",
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        tytul="Zamknięcie okresu ubezpieczenia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/okres-podstawa")
def popraw_podstawe_okresu(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: int = Form(...),
    podstawa_deklarowana: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.popraw_podstawe_okresu(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: poprawa podstawy okresu nr {okres_id}"),
            okres_id=okres_id,
            podstawa_tekst=podstawa_deklarowana,
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="okres_ubezpieczenia_podstawa",
        skrot_danych=True,
        ustawia_stan=True,
        odmowa_zwalnia_token=True,
        tytul="Poprawa podstawy okresu ubezpieczenia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/mzp")
def zapisz_podstawe_mzp(
    request: Request,
    token_operacji: str = Form(""),
    ubezpieczony_id: int = Form(...),
    rok: str = Form(""),
    kwota: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"rok": rok, "podstawa na rok": kwota})
        try:
            rok_liczba = int(rok.strip())
        except ValueError:
            raise ValueError("Rok podstawy ma być liczbą, np. 2027.") from None
        return polecenia.zapisz_podstawe_mzp(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: podstawa Małego ZUS Plus osoby nr {ubezpieczony_id} na {rok_liczba}"),
            ubezpieczony_id=ubezpieczony_id,
            rok=rok_liczba,
            kwota_tekst=kwota.strip(),
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="podstawa_mzp_zapisz",
        skrot_danych=True,
        ustawia_stan=True,
        odmowa_zwalnia_token=True,
        tytul="Podstawa Małego ZUS Plus na rok",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/skladka-reczna")
def dodaj_skladke_reczna(
    request: Request,
    token_operacji: str = Form(""),
    miesiac: str = Form(""),
    kwota: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"miesiąc": miesiac, "suma składek": kwota})
        wpis_id = polecenia.zapisz_skladke_reczna(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: składki za miesiąc {miesiac.strip()}"),
            miesiac=miesiac.strip(),
            kwota_tekst=kwota.strip(),
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )
        return f"Zapisano składki za {miesiac.strip()} (wpis nr {wpis_id})."

    return uruchom(
        request,
        EKRAN,
        operacja="skladka_reczna_zapisz",
        skrot_danych=True,
        ustawia_stan=True,
        odmowa_zwalnia_token=True,
        tytul="Składki za miesiąc wpisane ręcznie",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )
