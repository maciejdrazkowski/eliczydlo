"""DRA i RCA płatnika (osoby zgłoszone, KEDU 5.7) — odpowiednik `gui/screens/dra_rca_platnika.py`.

Ekran „Płace > DRA i RCA płatnika” jest w torze obu ksiąg, więc spółka dostaje go tu, a nie na
Podatkach (tor KPiR). Panel tej samej treści zostaje na Podatkach dla JDG; `stan_panelu` daje
mu ten sam wymóg i te same tokeny.

Trasy wołają te same adaptery co okno i CLI: plik (`zapisz_dra_rca_kedu`, CLI `zus dra-rca-kedu`),
odnotowanie (`odnotuj_zlozenie_dra_rca_kedu`), wpłata (`zaplac_skladki_platnika`), nkup
(`ujmij_nkup_skladek_spolki`), zasiłek ZUS do RSA (`dodaj_nieobecnosc_zus_rsa`) i kod QR składek.
Wymóg i odmowa pochodzą z usługi; strona nie
rozstrzyga, czy DRA za miesiąc wchodzi.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.web import operacje
from eliczydlo.web.akcje import Wynik, uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.formaty import ODMOWY_DOMENOWE, SKROT_SHA256, odmowa_xml
from eliczydlo.web.okres_miesiaca import (
    nawigacja_okresu,
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    odpowiedz_wyniku,
    okres_ekranu,
    okres_formularza,
    wykonaj_lub_409,
)
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.web.wgrywanie import wczytaj_plik

router = APIRouter()
#: Potwierdzenie przelewu składek z przeglądarki: PDF albo skan, jak `place wplata --plik`.
LIMIT_POTWIERDZENIA = 10 * 1024 * 1024
EKRAN = Ekran(
    klucz="dra_rca_platnika",
    sciezka="/dra-rca-platnika",
    pokrywa=("dialogi_dra_rca",),
    limity_wgrywania={"/dra-rca-platnika/wplata": LIMIT_POTWIERDZENIA},
)

_ODMOWA = "Plik DRA i RCA płatnika nie powstał. "

ROZSZERZENIA_POTWIERDZENIA = frozenset({".pdf", ".jpg", ".jpeg", ".png"})

#: Akcja usunięcia wpisu nieobecności DRA według źródła: wpis listy, zasiłek ZUS albo wniosek bez wpisu 311.
_AKCJE_NIEOBECNOSCI = {
    "lista": "/dra-rca-platnika/nieobecnosc-listy/usun",
    "zus": "/dra-rca-platnika/nieobecnosc-zus/usun",
    "wniosek": "/dra-rca-platnika/wniosek-wyrownania/usun",
}


def stan_panelu(kon: KontekstEkranu, miesiac: str) -> dict[str, Any]:
    """Wymóg za miesiąc (zdanie z usługi albo odmowa) i tokeny czterech akcji panelu.
    Ten sam słownik dostają Podatki (JDG) i ekran DRA i RCA płatnika."""
    wymog, odmowa = odczyt_lub_odmowa(
        lambda: polecenia.wymog_dra_rca_platnika(
            kon.cfg, kon.conn, miesiac, kontekst=kon.kontekst("DRA i RCA płatnika: wymóg")
        )
    )
    umowy = polecenia.lista_umow_placowych(kon.cfg, kon.conn, kontekst=kon.kontekst("DRA i RCA płatnika: umowy"))
    wpisy, odmowa_wpisow = odczyt_lub_odmowa(
        lambda: polecenia.nieobecnosci_miesiaca_dra(
            kon.cfg, kon.conn, miesiac, kontekst=kon.kontekst("DRA i RCA płatnika: nieobecności")
        )
    )
    return {
        "nieobecnosci": [
            {
                "zrodlo": wpis.zrodlo,
                "id": wpis.id,
                "osoba": wpis.osoba,
                "kod": wpis.kod,
                "okres": f"{wpis.okres_od.isoformat()} – {wpis.okres_do.isoformat()}",
                "opis": wpis.opis,
                "usuwalny": wpis.usuwalny,
                "powod": wpis.powod,
                "akcja": _AKCJE_NIEOBECNOSCI[wpis.zrodlo],
                "przycisk": "Cofnij" if wpis.zrodlo == "wniosek" else "Usuń",
                "token": operacje.nowy_token(),
            }
            for wpis in wpisy or ()
        ],
        "odmowa_nieobecnosci": odmowa_wpisow,
        "zdanie": wymog.zdanie if wymog is not None else "",
        "wymagana": wymog.wymagana if wymog is not None else False,
        "odmowa": odmowa,
        "token_pliku": operacje.nowy_token(),
        "token_wplaty": operacje.nowy_token(),
        "token_zasilku": operacje.nowy_token(),
        "token_wniosku": operacje.nowy_token(),
        "token_nkupu": operacje.nowy_token(),
        "token_ujeto_recznie": operacje.nowy_token(),
        "token_brak_wyplat": operacje.nowy_token(),
        "platnik_jdg": kon.cfg.forma_prawna == "jdg",
        "token_qr": operacje.nowy_token(),
        "zasilek_umowy": [
            {"id": umowa.id, "etykieta": f"{umowa.imie} {umowa.nazwisko} — {umowa.pesel_zamaskowany}"}
            for umowa in umowy
        ],
        "zasilek_miesiac": polecenia.miesiac_naleznosci_dla_dra(miesiac),
        "wniosek_miesiac": polecenia.miesiac_listy_dla_dra(miesiac),
        "kod_zasilku": polecenia.KOD_ZASILKU_ZUS,
        "przypadki_art_31": polecenia.OPISY_PRZYPADKOW_ART_31,
        "stopa_art_30a": rejestr_regul.procent_tekst(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_ART_30A, kon.teraz.date()),
        "wiek_chore_dziecko": rejestr_regul.liczba_tekst(
            rejestr_regul.ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT, kon.teraz.date()
        ),
        "termin_30a_dni": rejestr_regul.liczba_tekst(rejestr_regul.ZASILEK_TERMIN_WNIOSKU_30A_DNI, kon.teraz.date()),
        "stopa_chorobowa": rejestr_regul.procent_tekst(rejestr_regul.ZASILEK_CHOROBOWY_STOPA, kon.teraz.date()),
        "stopa_wypadkowa": rejestr_regul.procent_tekst(rejestr_regul.ZASILEK_WYPADKOWY_STOPA, kon.teraz.date()),
        "stopa_100_chorobowa": rejestr_regul.procent_tekst(
            rejestr_regul.ZASILEK_CHOROBOWY_STOPA_100, kon.teraz.date()
        ),
        "stopa_100_macierzynska": rejestr_regul.procent_tekst(
            rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_100, kon.teraz.date()
        ),
        "miesiecy_podstawy": rejestr_regul.liczba_tekst(rejestr_regul.ZASILEK_MIESIECY_PODSTAWY, kon.teraz.date()),
    }


@router.get(EKRAN.sciezka)
def dra_rca_platnika(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        miesiac = okres_ekranu(request, kon.teraz)
        dra_rca = stan_panelu(kon, miesiac)
    return strona_ekranu(
        request,
        kon,
        "dra_rca_platnika/ekran.html",
        {
            "miesiac": miesiac,
            "miesiac_nazwa": nazwa_miesiaca(miesiac),
            "nawigacja_miesiaca": nawigacja_okresu(miesiac),
            "dra_rca": dra_rca,
        },
    )


def _strona_pliku(
    request: Request,
    kon: KontekstEkranu,
    okres: str,
    *,
    wynik: Any = None,
    blad: str = "",
    status: int = 200,
    stanowiska_fep: str = "",
    zapisano: bool = True,
) -> Response:
    kontekst: dict[str, Any] = {
        "okres": okres,
        "blad": blad,
        # VIII.02 wraca do formularza pobrania, bo ponowne zbudowanie pliku musi dać te same bajty.
        "stanowiska_fep": stanowiska_fep,
        "wydruk": polecenia.wydruk_kontrolny_dra_kedu(wynik, zapisano=zapisano) if wynik is not None else "",
        "zapisano": zapisano,
        "sciezka": str(wynik.sciezka) if wynik is not None else "",
        "sha256": wynik.sha256 if wynik is not None else "",
        "token_zapisu": operacje.nowy_token(),
        "token_pobrania": operacje.nowy_token(),
        "token_odnotowania": operacje.nowy_token(),
        "dzis": kon.teraz.date().isoformat(),
        "powrot": f"{EKRAN.sciezka}?okres={okres}",
    }
    return strona_ekranu(request, kon, "dra_rca_platnika/plik.html", kontekst, status=status)


@router.post(f"{EKRAN.sciezka}/podglad")
def podglad_dra_rca(request: Request, okres: str = Form(""), stanowiska_fep: str = Form("")) -> Response:
    """Pokazuje DRA płatnika bez zapisu pliku, ta sama usługa co `podglad_dra_kedu`. Zapis idzie osobnym POST-em
    na `/dra-rca-platnika/plik` z SHA-256 podglądu."""
    okres_rca = okres_formularza(okres)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.podglad_dra_kedu(
                kon.cfg,
                kon.conn,
                okres_rca,
                kontekst=kon.kontekst(f"strona: podgląd DRA i RCA płatnika za {okres_rca}"),
                stanowiska_fep_tekst=stanowiska_fep,
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = odmowa_xml(blad, wstep=_ODMOWA, polecenie_cli="zus dra-rca-kedu --podglad")
            return _strona_pliku(
                request, kon, okres_rca, blad=odmowa, status=409, stanowiska_fep=stanowiska_fep, zapisano=False
            )
        return _strona_pliku(
            request, kon, okres_rca, wynik=wynik, stanowiska_fep=stanowiska_fep, zapisano=False
        )


@router.post(f"{EKRAN.sciezka}/plik")
def plik_dra_rca(
    request: Request,
    okres: str = Form(""),
    stanowiska_fep: str = Form(""),
    token_operacji: str = Form(""),
    sha256: str = Form(""),
) -> Response:
    """Zapis pliku DRA płatnika. Z `sha256` (skrót podglądu) zapis odmawia, gdy dane się zmieniły od podglądu."""
    okres_rca = okres_formularza(okres)
    if sha256 and not SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 podglądu.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_dra_rca_kedu(
                kon.cfg,
                kon.conn,
                okres_rca,
                kontekst=kon.kontekst(f"strona: plik DRA i RCA płatnika za {okres_rca}"),
                stanowiska_fep_tekst=stanowiska_fep,
                oczekiwany_sha256=sha256 or None,
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = odmowa_xml(blad, wstep=_ODMOWA, polecenie_cli="zus dra-rca-kedu")
            return _strona_pliku(request, kon, okres_rca, blad=odmowa, status=409, stanowiska_fep=stanowiska_fep)
        return _strona_pliku(request, kon, okres_rca, wynik=wynik, stanowiska_fep=stanowiska_fep)


@router.post(f"{EKRAN.sciezka}/pobierz")
def pobierz_dra_rca(
    request: Request,
    okres: str = Form(""),
    sha256: str = Form(""),
    stanowiska_fep: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Oddaje plik DRA i RCA zapisany na nowo tą samą funkcją; inny SHA-256 niż
    na wydruku to 409 z nowym wydrukiem zamiast pliku."""
    okres_rca = okres_formularza(okres)
    if not SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_dra_rca_kedu(
                kon.cfg,
                kon.conn,
                okres_rca,
                kontekst=kon.kontekst(f"strona: pobranie pliku DRA i RCA za {okres_rca}"),
                stanowiska_fep_tekst=stanowiska_fep,
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = odmowa_xml(blad, wstep=_ODMOWA, polecenie_cli="zus dra-rca-kedu")
            return _strona_pliku(request, kon, okres_rca, blad=odmowa, status=409, stanowiska_fep=stanowiska_fep)
        if wynik.sha256 != sha256:
            return _strona_pliku(
                request,
                kon,
                okres_rca,
                wynik=wynik,
                blad=(
                    "Dane zmieniły się od wygenerowania pliku (inny SHA-256) — plik zapisano na nowo. "
                    "Sprawdź wydruk kontrolny poniżej i pobierz plik jeszcze raz."
                ),
                status=409,
                stanowiska_fep=stanowiska_fep,
            )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post(f"{EKRAN.sciezka}/odnotuj")
def odnotuj_dra_rca(
    request: Request,
    okres: str = Form(""),
    sha256: str = Form(""),
    zlozono: str = Form(""),
    identyfikator: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Wpis w rejestrze złożeń dla pliku DRA i RCA zaimportowanego do ePłatnika.
    Plik na dysku o innym SHA-256 niż na wydruku to odmowa bez wpisu."""
    okres_rca = okres_formularza(okres)
    if not SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    if not zlozono.strip():
        raise HTTPException(status_code=400, detail="Podaj datę złożenia (RRRR-MM-DD).")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            odnotowanie = polecenia.odnotuj_zlozenie_dra_rca_kedu(
                kon.cfg,
                kon.conn,
                okres_rca,
                kontekst=kon.kontekst(f"strona: odnotowanie złożenia DRA i RCA za {okres_rca}"),
                zlozono=zlozono.strip(),
                identyfikator=identyfikator.strip() or None,
                oczekiwany_sha256=sha256,
            )
            return {"tekst": f"{odnotowanie.zdanie} SHA-256 pliku: {sha256}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "dra_rca_odnotuj",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Rejestr złożeń", wynik, stan)


@router.post(f"{EKRAN.sciezka}/wplata")
async def zaplac_skladki_platnika_strona(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    data_wplaty: str = Form(""),
    kwota_wplaty: str = Form(""),
    uwagi: str = Form(""),
    plik: UploadFile | None = File(None),
) -> Response:
    """Wpłata składek płatnika: ta sama usługa co `place wplata` i okno. Napisy idą
    prosto do usługi. Potwierdzenie przelewu (nieobowiązkowe) przychodzi z uploadu i idzie
    jak w CLI; odmowa wraca jako komunikat."""
    okres_napis = okres_formularza(okres)
    operacje.sprawdz_token(token_operacji)
    potwierdzenie: tuple[str, bytes] | None = None
    if plik is not None and plik.filename:
        potwierdzenie = await wczytaj_plik(plik, limit=LIMIT_POTWIERDZENIA, rozszerzenia=ROZSZERZENIA_POTWIERDZENIA)

    def zapisz() -> Response:
        with otworz(request, EKRAN) as kon:

            def wykonaj() -> dict[str, str]:
                kontekst = kon.kontekst(f"strona: wpłata składek płatnika za {okres_napis}")
                if potwierdzenie is None:
                    wplata = polecenia.zaplac_skladki_platnika(
                        kon.cfg,
                        kon.conn,
                        okres=okres_napis,
                        data_tekst=data_wplaty,
                        kwota_tekst=kwota_wplaty,
                        uwagi=uwagi or None,
                        kontekst=kontekst,
                    )
                else:
                    nazwa, bajty = potwierdzenie
                    wplata = polecenia.zaplac_skladki_platnika_z_bajtow(
                        kon.cfg,
                        kon.conn,
                        okres=okres_napis,
                        data_tekst=data_wplaty,
                        kwota_tekst=kwota_wplaty,
                        nazwa=nazwa,
                        zawartosc=bajty,
                        uwagi=uwagi or None,
                        kontekst=kontekst,
                    )
                return {"tekst": wplata.komunikat}

            # Skrót: ta sama wpłata (okres, dane, plik) to powtórka; inne dane tym samym tokenem to nowa wpłata.
            # Odmowa przed zapisem zwalnia token, więc poprawiony formularz tym samym tokenem się wykonuje.
            wynik, stan = operacje.jednorazowo(
                kon.ust,
                "platnik_wplata",
                token_operacji,
                wykonaj,
                odmowa_zwalnia_token=True,
                skrot_danych=request.state.skrot_danych,
            )
        # Bez przeładowania strony: komunikat o wpisie do ujęcia ręcznie (zamknięty miesiąc) zostaje w tej odpowiedzi.
        return odpowiedz_wyniku(request, "Wpłata składek płatnika", wynik, stan)

    return await run_in_threadpool(zapisz)


def _tak_nie_albo_brak(tekst: str) -> bool | None:
    """Pole tak/nie z formularza: pusty napis to brak odpowiedzi, inny napis to 400, nie zgadywanie."""
    wartosc = tekst.strip()
    if wartosc == "":
        return None
    if wartosc not in ("tak", "nie"):
        raise HTTPException(status_code=400, detail="Odpowiedz tak albo nie.")
    return wartosc == "tak"


def _id_umowy(tekst: str) -> int:
    if not tekst.strip().isdigit():
        raise HTTPException(status_code=400, detail="Wybierz pracownika z listy.")
    return int(tekst)


@router.post(f"{EKRAN.sciezka}/zasilek")
def zasilek_zus_platnika(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    umowa_id: str = Form(""),
    miesiac_naleznosci: str = Form(""),
    okres_od: str = Form(""),
    okres_do: str = Form(""),
    kod_swiadczenia: str = Form(""),
    rodzaj_opieki: str = Form(""),
    inni_czlonkowie: str = Form(""),
    wariant_wniosku: str = Form(""),
    dziecko_do_2_lat: str = Form(""),
    wniosek_30a_data: str = Form(""),
    data_porodu: str = Form(""),
    przypadek_art_31: str = Form(""),
    pobiera_zasilek_bezrobotnych: str = Form(""),
    kwota_zasilku_bezrobotnego: str = Form(""),
    przyczyna_100: str = Form(""),
    czas_pracy: str = Form(""),
    podstawa_przejeta: str = Form(""),
    dni_czesci_drugiego_rodzica: str = Form(""),
    wymiar_pracy: str = Form(""),
    nie_wykorzystano_urlopu_rodzicielskiego: str = Form(""),
    wyrownanie_do_100: str = Form(""),
) -> Response:
    """Zasiłek do ZUSRSA za miesiąc choroby (zasiłek płatnika: za miesiąc należności): ta sama usługa co `place zasilek-zus dodaj`
    i okno. Kod domyślnie 313; pola 312, wariant 311/319 i przypadek art. 31 idą z formularza. Napisy idą
    prosto do usługi; odmowa wraca jako komunikat."""
    okres_napis = okres_formularza(okres)
    id_umowy = _id_umowy(umowa_id)
    operacje.sprawdz_token(token_operacji)
    kod = kod_swiadczenia.strip() or polecenia.KOD_ZASILKU_ZUS
    dziecko = _tak_nie_albo_brak(dziecko_do_2_lat)
    bezrobotny = _tak_nie_albo_brak(pobiera_zasilek_bezrobotnych)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            zapis = polecenia.dodaj_nieobecnosc_zus_rsa(
                kon.cfg,
                kon.conn,
                umowa_id=id_umowy,
                miesiac_naleznosci=miesiac_naleznosci.strip(),
                kod_swiadczenia=kod,
                okres_od_tekst=okres_od.strip(),
                okres_do_tekst=okres_do.strip(),
                rodzaj_opieki=rodzaj_opieki.strip() or None,
                inni_czlonkowie_moga_opiekowac=None if not inni_czlonkowie.strip() else inni_czlonkowie.strip() == "tak",
                wariant_wniosku=wariant_wniosku.strip() or None,
                dziecko_do_2_lat=dziecko,
                wniosek_30a_data_tekst=wniosek_30a_data.strip() or None,
                data_porodu_tekst=data_porodu.strip() or None,
                przypadek_art_31=przypadek_art_31.strip() or None,
                pobiera_zasilek_dla_bezrobotnych=bezrobotny,
                kwota_zasilku_bezrobotnego_tekst=kwota_zasilku_bezrobotnego.strip() or None,
                przyczyna_100=przyczyna_100.strip() or None,
                czas_pracy_tekst=czas_pracy.strip() or None,
                podstawa_przejeta_tekst=podstawa_przejeta.strip() or None,
                dni_czesci_drugiego_rodzica_tekst=dni_czesci_drugiego_rodzica.strip() or None,
                wymiar_pracy_tekst=wymiar_pracy.strip() or None,
                nie_wykorzystano_urlopu_rodzicielskiego=_tak_nie_albo_brak(nie_wykorzystano_urlopu_rodzicielskiego),
                wyrownanie_do_100=_tak_nie_albo_brak(wyrownanie_do_100),
                kontekst=kon.kontekst(f"strona: zasiłek ZUS {kod} za {miesiac_naleznosci.strip()}"),
            )
            id_zasilku = zapis.id
            # DRA za ten miesiąc może być już złożona: wtedy wpis mówi, co skorygować.
            miesiac = miesiac_naleznosci.strip()
            korekty = [
                wpis.korekta
                for wpis in polecenia.nieobecnosci_miesiaca_dra(
                    kon.cfg, kon.conn, miesiac, kontekst=kon.kontekst("DRA i RCA płatnika: nieobecności")
                )
                if wpis.zrodlo == "zus" and wpis.id == id_zasilku and wpis.korekta
            ]
            tekst = f"Dopisano zasiłek ZUS nr {id_zasilku} za {miesiac}." + "".join(f" KOREKTA: {k}" for k in korekty)
            return {"tekst": " ".join([tekst, *zapis.uwagi]), "ostrzezenia": bool(korekty or zapis.uwagi)}

        # Odmowa przed zapisem zwalnia token, więc poprawione pole wysłane tym samym tokenem się wykonuje.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "dra_rca_zasilek",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_zapisu(request, "Zasiłek ZUS płatnika", okres_napis, wynik, stan)


@router.post(f"{EKRAN.sciezka}/wniosek-wyrownania")
def wniosek_wyrownania_platnika(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    umowa_id: str = Form(""),
    miesiac_naleznosci: str = Form(""),
    data_porodu: str = Form(""),
) -> Response:
    """Wniosek o wyrównanie do 100 % za miesiąc bez nowego zasiłku 311: ta sama usługa co `place zasilek-zus
    wniosek-wyrownania` i okno. Napisy idą prosto do usługi; odmowa wraca jako komunikat."""
    okres_napis = okres_formularza(okres)
    id_umowy = _id_umowy(umowa_id)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zloz_wniosek_wyrownania_macierzynskiego(
                kon.cfg,
                kon.conn,
                umowa_id=id_umowy,
                miesiac_naleznosci=miesiac_naleznosci.strip(),
                data_porodu_tekst=data_porodu.strip(),
                kontekst=kon.kontekst(f"strona: wniosek o wyrównanie za {miesiac_naleznosci.strip()}"),
            )
            return {"tekst": " ".join([wynik.komunikat, *wynik.uwagi]), "ostrzezenia": bool(wynik.uwagi)}

        # Odmowa przed zapisem zwalnia token, jak przy zasiłku: poprawione pole wysłane tym tokenem się wykonuje.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "dra_rca_wniosek_wyrownania",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_zapisu(request, "Wniosek o wyrównanie do 100 %", okres_napis, wynik, stan)


@router.post(f"{EKRAN.sciezka}/wniosek-wyrownania/usun")
def usun_wniosek_wyrownania_platnika(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    nieobecnosc_id: str = Form(""),
) -> Response:
    """Cofnięcie wniosku o wyrównanie złożonego bez wpisu 311: ta sama funkcja co CLI `place zasilek-zus
    wniosek-wyrownania-usun`. Odmowa usługi wraca jako komunikat, wniosek zostaje."""
    okres_napis = okres_formularza(okres)
    id_wniosku = _id_wpisu(nieobecnosc_id)

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        zapis = polecenia.usun_wniosek_wyrownania(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: cofnięcie wniosku o wyrównanie nr {id_wniosku}"),
            wniosek_id=id_wniosku,
        )
        linia = " ".join([f"Cofnięto wniosek o wyrównanie nr {id_wniosku}.", *zapis.uwagi])
        return Wynik(linie=(linia,), ostrzezenia=bool(zapis.uwagi))

    return uruchom(
        request,
        EKRAN,
        operacja="dra_rca_usun_wniosek_wyrownania",
        tytul="Cofnięcie wniosku o wyrównanie",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=f"{EKRAN.sciezka}?okres={okres_napis}",
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


def _odpowiedz_zapisu(request: Request, tytul: str, okres: str, wynik: dict[str, Any], stan: str) -> Response:
    """Wynik zapisu na tym ekranie. Ostrzeżenie (plik DRA, którego nazwy nie udało się zmienić, albo KOREKTA)
    zostaje na ekranie z odsyłaczem „Odśwież widok”, bo `HX-Refresh` zgubiłby je przed przeczytaniem.
    Czyste potwierdzenie przeładowuje widok, jak dotąd."""
    ostrzezenia = bool(wynik.get("ostrzezenia"))
    return odpowiedz_wyniku(
        request,
        tytul,
        wynik,
        stan,
        odswiez_widok=not ostrzezenia,
        odswiez=f"{EKRAN.sciezka}?okres={okres}" if ostrzezenia else "",
    )


def _id_wpisu(tekst: str) -> int:
    """Numer wpisu z formularza; pusty albo zły napis to 400, nie zgadywanie."""
    if not tekst.strip().isdigit():
        raise HTTPException(status_code=400, detail="Wskaż wpis z listy nieobecności.")
    return int(tekst)


@router.post(f"{EKRAN.sciezka}/nieobecnosc-listy/usun")
def usun_nieobecnosc_listy(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    nieobecnosc_id: str = Form(""),
) -> Response:
    """Usunięcie nieobecności listy (331) przed zatwierdzeniem listy: ta sama funkcja co CLI
    `place lista nieobecnosc-usun`. Odmowa usługi wraca jako komunikat, wpis zostaje."""
    okres_napis = okres_formularza(okres)
    id_wpisu = _id_wpisu(nieobecnosc_id)

    def wykonaj(kon: KontekstEkranu) -> str:
        polecenia.usun_nieobecnosc_listy_plac(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie nieobecności listy nr {id_wpisu}"),
            nieobecnosc_id=id_wpisu,
        )
        return f"Usunięto nieobecność nr {id_wpisu} z listy płac."

    return uruchom(
        request,
        EKRAN,
        operacja="dra_rca_usun_nieobecnosc_listy",
        tytul="Usunięcie nieobecności z listy płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=f"{EKRAN.sciezka}?okres={okres_napis}",
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/nieobecnosc-zus/usun")
def usun_nieobecnosc_zus(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    nieobecnosc_id: str = Form(""),
) -> Response:
    """Usunięcie zasiłku ZUS z ZUSRSA przed złożeniem DRA za jego miesiąc: ta sama funkcja co CLI
    `place zasilek-zus usun`. Złożona DRA odmawia z powodem, wpis zostaje."""
    okres_napis = okres_formularza(okres)
    id_wpisu = _id_wpisu(nieobecnosc_id)

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        sprawdzenia = [
            wpis.po_usunieciu
            for wpis in polecenia.nieobecnosci_miesiaca_dra(
                kon.cfg, kon.conn, okres_napis, kontekst=kon.kontekst("DRA i RCA płatnika: nieobecności")
            )
            if wpis.zrodlo == "zus" and wpis.id == id_wpisu and wpis.po_usunieciu
        ]
        zapis = polecenia.usun_nieobecnosc_zus_rsa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie zasiłku ZUS nr {id_wpisu}"),
            nieobecnosc_id=id_wpisu,
        )
        linia = " ".join([f"Usunięto zasiłek ZUS nr {id_wpisu} z ZUSRSA.", *sprawdzenia, *zapis.uwagi])
        # Sprawdzenie po usunięciu (np. DRA złożona poza programem) i uwagi o plikach to ostrzeżenia z zapisu.
        return Wynik(linie=(linia,), ostrzezenia=bool(sprawdzenia or zapis.uwagi))

    return uruchom(
        request,
        EKRAN,
        operacja="dra_rca_usun_nieobecnosc_zus",
        tytul="Usunięcie zasiłku ZUS",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=f"{EKRAN.sciezka}?okres={okres_napis}",
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/nkup")
def ujmij_nkup_platnika(request: Request, token_operacji: str = Form(""), okres: str = Form("")) -> Response:
    """Nkup składek spółki za miesiąc (`place nkup`): ta sama usługa co okno."""
    okres_napis = okres_formularza(okres)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_roznicy = polecenia.ujmij_nkup_skladek_spolki(
                kon.cfg,
                kon.conn,
                okres=okres_napis,
                dzisiaj=kon.teraz.date(),
                kontekst=kon.kontekst(f"strona: nkup składek płatnika za {okres_napis}"),
            )
            return {"tekst": f"Nkup składek płatnika ujęty (różnica podatkowa #{id_roznicy})."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "platnik_nkup",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Nkup składek spółki", wynik, stan)


@router.post(f"{EKRAN.sciezka}/ujeto-recznie")
def oznacz_ujete_recznie_strona(request: Request, okres: str = Form(""), token_operacji: str = Form("")) -> Response:
    """Wynagrodzenie płatnika bez ujęcia w księgach oznaczone jako ujęte ręcznie: ta sama usługa co CLI
    `zus dra-rca-kedu-ujeto-recznie`. Program niczego nie dopisuje do księgi, a odmowę zwraca wynikiem."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            zdanie = polecenia.oznacz_wynagrodzenie_ujete_recznie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: ujęcie ręczne wynagrodzenia za {okres.strip()}"),
                okres=okres.strip(),
            )
            return {"tekst": zdanie}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "dra_rca_ujeto_recznie",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Wynagrodzenie płatnika", wynik, stan)


@router.post(f"{EKRAN.sciezka}/brak-wyplat")
def potwierdz_brak_wyplat_platnika(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
) -> Response:
    """Potwierdzenie płatnika, że za miesiąc nie było wypłat: ta sama usługa co CLI
    `zus potwierdz-brak-wyplat`. Zapis trafia do dziennika zdarzeń; odmowa nie zostawia wpisu."""
    okres_napis = okres_formularza(okres)

    def wykonaj(kon: KontekstEkranu) -> str:
        polecenia.potwierdz_brak_wyplat_zus(
            kon.cfg,
            kon.conn,
            okres_napis,
            kontekst=kon.kontekst(f"strona: brak wypłat za {okres_napis}"),
        )
        return f"Za {okres_napis} zapisano w dzienniku, że nie było wypłat. DRA płatnika można złożyć."

    return uruchom(
        request,
        EKRAN,
        operacja="dra_rca_brak_wyplat",
        tytul="Potwierdzenie braku wypłat",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=f"{EKRAN.sciezka}?okres={okres_napis}",
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/qr")
def kod_qr_platnika(request: Request, okres: str = Form(""), token_operacji: str = Form("")) -> Response:
    """Kod QR przelewu składek płatnika na rachunek ZUS (PNG jako załącznik). Rodzaj
    stały: strona nie wybiera pozycji, bo składki płatnika to jedna pozycja."""
    okres_napis = okres_formularza(okres)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        wynik = wykonaj_lub_409(
            lambda: polecenia.zapisz_kod_qr_przelewu(
                kon.cfg,
                kon.conn,
                okres_napis,
                polecenia.RODZAJ_QR_SKLADEK_PLATNIKA,
                kontekst=kon.kontekst(f"strona: kod QR składek płatnika za {okres_napis}"),
            )
        )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))
