"""PIT-4R, PIT-8AR i PIT-11 płatnika — odpowiednik `gui/screens/deklaracje_place.py`.

Odczyt: `polecenia.lista_pit11` (stan informacji na osobę) i `polecenia.przychody_pit8ar`
(wpisane kwoty). Czynności jak w oknie i w CLI: zapis XML PIT-4R z wydrukiem kontrolnym, pobranie
XML, odnotowanie złożenia z wgranego pliku, wpis przychodu i zapis oraz pobranie XML PIT-8AR,
adres do PIT-11 i wystawienie informacji PIT-11. Strona niczego nie
liczy: pliki i wydruki pochodzą z usług, odmowy wracają jako komunikat. PIT-4R i PIT-11
składa płatnik sam (podpis kwalifikowany), więc strona nie wysyła niczego do urzędu.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from starlette.datastructures import FormData

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kwoty import formatuj_kwote, kwota_groszy, parsuj_kwote, parsuj_udzial_procent
from eliczydlo.klienci import polecenia
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.rezydencja import opis_certyfikatu
from eliczydlo.web import operacje
from eliczydlo.web.akcje import Wynik, plik_po_operacji, uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.wgrywanie import wczytaj_plik

router = APIRouter()
EKRAN = Ekran(klucz="deklaracje_place", sciezka="/deklaracje-place")

_ROZSZERZENIA_PIT4R = {".xml"}

KOLUMNY_PIT8AR = (
    Kolumna("wiersz", "Wiersz"),
    Kolumna("miesiac", "Miesiąc wypłaty"),
    Kolumna("kwota", "Kwota przychodu (zł)"),
)

KOLUMNY_PIT11 = (
    Kolumna("osoba", "Osoba"),
    Kolumna("pesel", "PESEL"),
    Kolumna("adres", "Adres zamieszkania"),
    Kolumna("urzad", "Urząd skarbowy"),
    Kolumna("wydana", "Informacja wydana"),
)


def _data_albo_brak(tekst: str, nazwa: str) -> date | None:
    """Data RRRR-MM-DD albo brak (pusty tekst); zły napis to odmowa z nazwą pola."""
    if not tekst.strip():
        return None
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError as e:
        raise ValueError(f"Pole „{nazwa}”: podaj datę RRRR-MM-DD, np. 2027-07-15.") from e


def _tak_albo_nie(tekst: str, nazwa: str) -> bool:
    """Pole „tak” wykonuje czynność, pusty tekst jej nie wykonuje; inny tekst to odmowa, a nie domyślne „nie”."""
    wartosc = tekst.strip().lower()
    if not wartosc:
        return False
    if wartosc == "tak":
        return True
    raise ValueError(f"Pole „{nazwa}”: wpisz tak albo zostaw pole puste.")


def _numer_albo_brak(tekst: str, nazwa: str) -> int | None:
    """Numer osoby z kartoteki albo brak (pusty tekst); tekst, który nie jest liczbą, to odmowa z nazwą pola."""
    if not tekst.strip():
        return None
    if not tekst.strip().isdigit():
        raise ValueError(f"Pole „{nazwa}”: podaj numer osoby z kartoteki, np. 3.")
    return int(tekst.strip())


def _data_wymagana(tekst: str, nazwa: str) -> date:
    data = _data_albo_brak(tekst, nazwa)
    if data is None:
        raise ValueError(f"Uzupełnij: {nazwa}.")
    return data


def _tak_albo_pusto(tekst: str, nazwa: str) -> bool:
    """Pole tak/nie: „tak” potwierdza, „nie” albo pusto to nie. Inny napis to odmowa, nie zgadywanie."""
    wartosc = tekst.strip().lower()
    if wartosc not in ("", "tak", "nie"):
        raise ValueError(f"Pole „{nazwa}”: wpisz tak albo zostaw puste.")
    return wartosc == "tak"


def _liczba_albo_brak(tekst: str, nazwa: str) -> int | None:
    """Liczba całkowita albo brak (pusty tekst); zły napis to odmowa z nazwą pola."""
    if not tekst.strip():
        return None
    if not tekst.strip().isdigit():
        raise ValueError(f"Pole „{nazwa}”: podaj numer, np. 3.")
    return int(tekst.strip())


def _rok(tekst: str) -> int:
    """Rok z formularza; pusty albo cudzy napis to odmowa, nie zgadywanie."""
    if not tekst.strip().isdigit():
        raise ValueError("Pole „rok”: podaj rok, np. 2026.")
    return int(tekst)


def _liczba(tekst: str, nazwa: str) -> int:
    """Liczba całkowita z formularza (wiersz, miesiąc); cudzy napis to odmowa."""
    if not tekst.strip().isdigit():
        raise ValueError(f"Pole „{nazwa}”: podaj liczbę całkowitą.")
    return int(tekst)


@router.get(EKRAN.sciezka)
def deklaracje_place(request: Request, rok: str = Query("")) -> Response:
    return _strona_deklaracji(request, rok=rok)


def _strona_deklaracji(request: Request, *, rok: str, adres_pesel: str = "") -> Response:
    with otworz(request, EKRAN) as kon:
        rok_ok = rok.strip().isdigit()
        # Zapisany adres osoby do formularza PIT-11. Pusty PESEL niczego nie czyta; odmowa wraca komunikatem.
        adres_stan: dict[str, str] = {}
        adres_blad = ""
        if adres_pesel.strip():
            try:
                adres_stan = polecenia.adres_podatnika_stan(
                    kon.cfg,
                    kon.conn,
                    kontekst=kon.kontekst("strona: odczyt adresu do PIT-11"),
                    pesel_tekst=adres_pesel.strip(),
                )
            except NieprawidloweDaneError as blad:
                adres_blad = str(blad)
        stan = (
            polecenia.lista_pit11(
                kon.cfg, kon.conn, kontekst=kon.kontekst("PIT-11: stan roku"), rok=int(rok)
            )
            if rok_ok
            else ()
        )
        spolka = prowadzi_ksiegi_handlowe(kon.cfg)
        ift_linie = (
            polecenia.zestawienie_ift1r(
                kon.cfg, kon.conn, rok=int(rok), kontekst=kon.kontekst("strona: zestawienie IFT")
            )
            if rok_ok
            else ()
        )
        rezydencje_linie = polecenia.lista_rezydencji_odbiorcow(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: lista rezydencji")
        )
        pozyczki_linie = (
            [
                f"nr {w.id}: {w.kierunek}, wspólnik {w.wspolnik}, z {w.data.strftime('%d.%m.%Y')}, {w.kwota:.2f} zł"
                for w in polecenia.lista_pozyczek_wspolnika(
                    kon.cfg, kon.conn, kontekst=kon.kontekst("strona: lista pożyczek z wspólnikiem")
                )
            ]
            if spolka
            else []
        )
        wiersze_pit11 = [
            {
                "osoba": f"{w.imie} {w.nazwisko}",
                "pesel": w.pesel_zamaskowany,
                "adres": "wpisany" if w.adres_wpisany else "brak",
                "urzad": w.kod_urzedu or "brak",
                "wydana": "tak" if w.wydana else "nie",
            }
            for w in stan
        ]
        # Podziały zysku z ryczałtu za rok strony: numer podziału wpisuje się w formularzu dywidendy.
        opisy_podzialow = (
            [
                f"nr {p.id}, uchwała {p.data.isoformat()}, zysk {formatuj_kwote(kwota_groszy(p.kwota_grosze))} zł"
                for p in polecenia.podzialy_zysku_ryczaltu(kon.cfg, kon.conn, rok=int(rok))
            ]
            if rok_ok and prowadzi_ksiegi_handlowe(kon.cfg)
            else []
        )
        # Lista wypłat wspólnikom za rok strony: numer wpisu wpisuje się w formularzu usunięcia.
        opisy_wplat_wspolnikow = (
            [
                f"{w.tabela} nr {w.id}: wypłata {w.data_wyplaty.isoformat()}, {w.rodzaj}, {w.wspolnik}, "
                f"kwota {formatuj_kwote(w.kwota)} zł, podatek {formatuj_kwote(w.pit)} zł, "
                f"wpłata do {w.termin_wplaty.isoformat()}"
                for w in polecenia.wpisy_wspolnikow(
                    kon.cfg, kon.conn, kontekst=kon.kontekst("deklaracje: wypłaty wspólników"), rok=int(rok)
                )
            ]
            if rok_ok and prowadzi_ksiegi_handlowe(kon.cfg)
            else []
        )
        przychody_pit8ar = (
            polecenia.przychody_pit8ar(
                kon.cfg, kon.conn, kontekst=kon.kontekst("PIT-8AR: wpisane kwoty"), rok=int(rok)
            )
            if rok_ok
            else {}
        )
        wiersze_pit8ar = [
            {"wiersz": w, "miesiac": m, "kwota": f"{kwota:.2f}".replace(".", ",")}
            for (w, m), kwota in przychody_pit8ar.items()
        ]
    return strona_ekranu(
        request,
        kon,
        "deklaracje_place/ekran.html",
        {
            "rok": rok.strip(),
            "rok_ok": rok_ok,
            "stawka_dywidendy": rejestr_regul.procent_tekst(rejestr_regul.DYWIDENDA_PIT_STAWKA, kon.teraz.date()),
            "dzien_zaliczki_pit4": rejestr_regul.liczba_tekst(rejestr_regul.PIT4_DZIEN_ZALICZKI, kon.teraz.date()),
            "stawka_odsetek": rejestr_regul.procent_tekst(rejestr_regul.ODSETKI_POZYCZKA_PIT_STAWKA, kon.teraz.date()),
            "stawka_pcc_pozyczki": rejestr_regul.procent_tekst(rejestr_regul.PCC_POZYCZKA_STAWKA, kon.teraz.date()),
            "kolumny_pit8ar": KOLUMNY_PIT8AR,
            "wiersze_pit8ar": wiersze_pit8ar,
            "kolumny_pit11": KOLUMNY_PIT11,
            "wiersze_pit11": wiersze_pit11,
            "pit11_do_pobrania": [
                (str(w.ubezpieczony_id), f"{w.imie} {w.nazwisko}, PESEL {w.pesel_zamaskowany}") for w in stan if w.wydana
            ],
            "token_zapisz": operacje.nowy_token(),
            "token_wpisz_pit8ar": operacje.nowy_token(),
            "token_usun_pit8ar": operacje.nowy_token(),
            "token_zapisz_pit8ar": operacje.nowy_token(),
            "token_pobierz_pit8ar": operacje.nowy_token(),
            "token_pobierz": operacje.nowy_token(),
            "token_odnotuj": operacje.nowy_token(),
            "token_adres": operacje.nowy_token(),
            "adres_pesel": adres_pesel.strip(),
            # Ukryte pole formularza zapisu: PESEL, dla którego adres został wczytany; pusty, gdy nic nie wczytano.
            "adres_wczytany": adres_pesel.strip() if adres_stan else "",
            "adres_stan": adres_stan,
            "adres_blad": adres_blad,
            "token_wystaw": operacje.nowy_token(),
            "token_pobierz_pit11": operacje.nowy_token(),
            "token_wniosek": operacje.nowy_token(),
            "token_dywidenda": operacje.nowy_token(),
            "token_cofnij_dywidende": operacje.nowy_token(),
            "token_odsetki": operacje.nowy_token(),
            "token_usun_wyplate": operacje.nowy_token(),
            "token_rezydencja": operacje.nowy_token(),
            "token_pozyczka": operacje.nowy_token(),
            "token_pozyczka_usun": operacje.nowy_token(),
            "pozyczki_linie": pozyczki_linie,
            "spolka": spolka,
            "ift_linie": ift_linie,
            "rezydencje_linie": rezydencje_linie,
            "opisy_podzialow": opisy_podzialow,
            "opisy_wplat_wspolnikow": opisy_wplat_wspolnikow,
            "limit_pliku": f"{polecenia.LIMIT_PLIKU_ZEZNANIA // 1024} KiB",
        },
    )


@router.post(f"{EKRAN.sciezka}/pit4r/zapisz")
def zapisz_pit4r(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        rok_i = _rok(rok)
        plik = polecenia.zapisz_pit4r(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: PIT-4R za {rok_i}"), rok=rok_i
        )
        return Wynik(
            linie=(
                f"Zapisano PIT-4R za {rok_i} r.: {plik.sciezka.name}",
                f"SHA-256: {plik.sha256}",
            ),
            blok=plik.wydruk,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_pit4r_zapisz",
        odmowa_zwalnia_token=True,
        tytul="PIT-4R",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/pit4r/pobierz")
def pobierz_pit4r(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Path:
        rok_i = _rok(rok)
        return polecenia.zapisz_pit4r(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: pobranie PIT-4R za {rok_i}"), rok=rok_i
        ).sciezka

    return plik_po_operacji(
        request,
        EKRAN,
        tytul="PIT-4R (XML)",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/pit8ar/wpisz")
def wpisz_pit8ar(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    wiersz: str = Form(""),
    miesiac: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        rok_i = _rok(rok)
        wiersz_i = _liczba(wiersz, "wiersz")
        miesiac_i = _liczba(miesiac, "miesiąc")
        polecenia.wpisz_przychod_pit8ar(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: PIT-8AR za {rok_i}, wiersz {wiersz_i}"),
            rok=rok_i,
            wiersz=wiersz_i,
            miesiac=miesiac_i,
            kwota=parsuj_kwote(kwota),
        )
        return Wynik(linie=(f"Wpisano przychód PIT-8AR za {rok_i} r.: wiersz {wiersz_i}, miesiąc {miesiac_i}.",))

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_pit8ar_wpisz",
        odmowa_zwalnia_token=True,
        tytul="PIT-8AR",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/dywidenda/cofnij")
def cofnij_dywidende(
    request: Request,
    token_operacji: str = Form(""),
    nr: str = Form(""),
) -> Response:
    """Cofnięcie błędnie wpisanej dywidendy nr z zapisu: ta sama usługa co `place cofnij-dywidende` i okno."""

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        nr_i = _liczba(nr, "numer wpisu dywidendy")
        polecenia.cofnij_dywidende(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: cofnięcie dywidendy nr {nr_i}"),
            dywidenda_id=nr_i,
        )
        return Wynik(linie=(f"Cofnięto dywidendę nr {nr_i}: wpis usunięty, zapis w dzienniku.",))

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_dywidenda_cofnij",
        tytul="Dywidenda",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/pit8ar/usun")
def usun_pit8ar(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    wiersz: str = Form(""),
    miesiac: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        rok_i = _rok(rok)
        wiersz_i = _liczba(wiersz, "wiersz")
        miesiac_i = _liczba(miesiac, "miesiąc")
        polecenia.usun_przychod_pit8ar(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie PIT-8AR za {rok_i}, wiersz {wiersz_i}"),
            rok=rok_i,
            wiersz=wiersz_i,
            miesiac=miesiac_i,
        )
        return Wynik(
            linie=(f"Usunięto ręczny wpis PIT-8AR za {rok_i} r.: wiersz {wiersz_i}, miesiąc {miesiac_i}.",)
        )

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_pit8ar_usun",
        tytul="PIT-8AR",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        skrot_danych=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/pit8ar/zapisz")
def zapisz_pit8ar(
    request: Request, token_operacji: str = Form(""), rok: str = Form(""), terminowo: str = Form("")
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        rok_i = _rok(rok)
        plik = polecenia.zapisz_pit8ar(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: PIT-8AR za {rok_i}"),
            rok=rok_i,
            terminowosc=terminowo,
        )
        return Wynik(
            linie=(
                f"Zapisano PIT-8AR za {rok_i} r.: {plik.sciezka.name}",
                f"SHA-256: {plik.sha256}",
            ),
            blok=plik.wydruk,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_pit8ar_zapisz",
        tytul="PIT-8AR",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/pit8ar/pobierz")
def pobierz_pit8ar(
    request: Request, token_operacji: str = Form(""), rok: str = Form(""), terminowo: str = Form("")
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Path:
        rok_i = _rok(rok)
        return polecenia.zapisz_pit8ar(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: pobranie PIT-8AR za {rok_i}"),
            rok=rok_i,
            terminowosc=terminowo,
        ).sciezka

    return plik_po_operacji(
        request,
        EKRAN,
        tytul="PIT-8AR (XML)",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/pit4r/odnotuj")
async def odnotuj_pit4r(
    request: Request,
    plik: UploadFile = File(...),
    token_operacji: str = Form(""),
    rok: str = Form(""),
    zlozono: str = Form(""),
) -> Response:
    """Plik XML PIT-4R złożony przez płatnika w e-Deklaracjach. Program liczy SHA-256
    z wgranych bajtów, nie z tego, co napisał formularz."""
    nazwa, bajty = await wczytaj_plik(
        plik, limit=polecenia.LIMIT_PLIKU_ZEZNANIA, rozszerzenia=_ROZSZERZENIA_PIT4R
    )

    def wykonaj(kon: KontekstEkranu) -> str:
        rok_i = _rok(rok)
        uzupelnij({"kiedy złożono": zlozono})
        id_wpisu = polecenia.odnotuj_pit4r_z_bajtow(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: odnotowanie PIT-4R za {rok_i}"),
            rok=rok_i,
            nazwa=nazwa,
            zawartosc=bajty,
            zlozono=zlozono.strip(),
        )
        return f"Odnotowano złożenie PIT-4R za {rok_i} r. (wpis rejestru nr {id_wpisu})."

    return await run_in_threadpool(
        uruchom,
        request,
        EKRAN,
        operacja="deklaracje_pit4r_odnotuj",
        odmowa_zwalnia_token=True,
        tytul="Odnotowanie PIT-4R",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/pit11/adres/wczytaj")
def wczytaj_adres_pit11(request: Request, rok: str = Form(""), dane_pesel: str = Form("")) -> Response:
    """Zapisany adres osoby do formularza PIT-11. PESEL idzie w treści żądania, nie w adresie strony,
    bo adres trafia do historii przeglądarki i do logów (jak przy wczytaniu danych do zgłoszenia w kartotece)."""
    return _strona_deklaracji(request, rok=rok, adres_pesel=dane_pesel)


async def _surowy_formularz(request: Request) -> FormData:
    """Surowe pola formularza. `Form` w FastAPI zamienia pusty tekst na wartość domyślną, więc pole wyczyszczone
    na pusto wyglądałoby jak pominięte. Tutaj brak klucza to pominięcie, a pusty tekst to czyszczenie."""
    return await request.form()


def _tekst_pola(formularz: FormData, nazwa: str) -> str | None:
    wartosc = formularz.get(nazwa)
    return wartosc if isinstance(wartosc, str) else None


def _wczytany_pesel(tekst: str) -> str | None:
    """PESEL z ukrytego pola `pesel_wczytany`; pusty tekst to adres niewczytany."""
    return place_kartoteka.sprawdz_pesel(tekst) if tekst.strip() else None


@router.post(f"{EKRAN.sciezka}/pit11/adres")
def ustaw_adres_pit11(
    request: Request,
    formularz: FormData = Depends(_surowy_formularz),
    token_operacji: str = Form(""),
    pesel: str = Form(""),
    pesel_wczytany: str = Form(""),
    miejscowosc: str = Form(""),
    kod_pocztowy: str = Form(""),
    kod_urzedu: str = Form(""),
) -> Response:
    # Pole nieobecne w żądaniu (None) zostaje z kartoteki; pole obecne i puste czyści zapisaną wartość.
    # Osoba z zapisanym adresem zapisuje tylko po wczytaniu tego adresu (ukryte `pesel_wczytany` musi być jej PESEL-em).
    wojewodztwo = _tekst_pola(formularz, "wojewodztwo")
    powiat = _tekst_pola(formularz, "powiat")
    gmina = _tekst_pola(formularz, "gmina")
    ulica = _tekst_pola(formularz, "ulica")
    nr_domu = _tekst_pola(formularz, "nr_domu")
    nr_lokalu = _tekst_pola(formularz, "nr_lokalu")

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "PESEL": pesel,
                "miejscowość": miejscowosc,
                "kod pocztowy": kod_pocztowy,
                "kod urzędu": kod_urzedu,
            }
        )
        zapisany = polecenia.adres_podatnika_stan(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: adres do PIT-11, stan przed zapisem"),
            pesel_tekst=pesel,
        )
        if zapisany["miejscowosc"] and _wczytany_pesel(pesel_wczytany) != place_kartoteka.sprawdz_pesel(pesel):
            raise NieprawidloweDaneError(
                "Ta osoba ma już zapisany adres. Najpierw wczytaj go przyciskiem „Wczytaj”, potem popraw i zapisz.",
                kod="place.adres",
            )
        polecenia.ustaw_adres_pit11(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: adres do PIT-11"),
            pesel=pesel.strip(),
            miejscowosc=miejscowosc,
            kod_pocztowy=kod_pocztowy,
            kod_urzedu=kod_urzedu,
            wojewodztwo=wojewodztwo,
            powiat=powiat,
            gmina=gmina,
            ulica=ulica,
            nr_domu=nr_domu,
            nr_lokalu=nr_lokalu,
        )
        return "Zapisano adres zamieszkania i kod urzędu skarbowego do PIT-11."

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_pit11_adres",
        odmowa_zwalnia_token=True,
        tytul="Adres do PIT-11",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        skrot_danych=True,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/pit11/wniosek")
def zapisz_wniosek_pit11(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    pesel: str = Form(""),
    data_wniosku: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        rok_i = _rok(rok)
        uzupelnij({"PESEL": pesel, "data wniosku": data_wniosku})
        try:
            data_i = date.fromisoformat(data_wniosku.strip())
        except ValueError as e:
            raise ValueError("Pole „data wniosku”: podaj datę RRRR-MM-DD, np. 2027-03-03.") from e
        termin = polecenia.zapisz_wniosek_pit11(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: wniosek o PIT-11 za {rok_i}"),
            rok=rok_i,
            pesel=pesel.strip(),
            data_wniosku=data_i,
        )
        return (
            f"Wniosek o PIT-11 za {rok_i} r. zapisany. Informacja do "
            f"{termin.strftime('%d.%m.%Y')} (urząd i podatnik)."
        )

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_pit11_wniosek",
        odmowa_zwalnia_token=True,
        tytul="Wniosek o PIT-11",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/pit11/wystaw")
def wystaw_pit11(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    pesel: str = Form(""),
    korekta: str = Form(""),
) -> Response:
    """Pusty PESEL = wszystkie osoby z zatwierdzonymi wypłatami w roku (jak CLI bez `--osoba`). Zaznaczona
    korekta dotyczy jednej osoby z już wystawioną informacją (jak CLI `--korekta`)."""

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        rok_i = _rok(rok)
        wystawienie = polecenia.wystaw_pit11(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: PIT-11 za {rok_i}"),
            rok=rok_i,
            pesel=pesel.strip() or None,
            korekta=bool(korekta),
        )
        return Wynik(
            linie=(
                f"Wystawiono {'korektę PIT-11' if korekta else 'PIT-11'} za {rok_i} r.: {len(wystawienie.wyniki)} plik(ów).",
                *(f"{w.sciezka.name}, SHA-256 {w.sha256}" for w in wystawienie.wyniki),
                *(
                    f"Pominięto {w.imie} {w.nazwisko} (PESEL {w.pesel_zamaskowany}): informacja już wydana."
                    for w in wystawienie.pominiete
                ),
                *(
                    f"Nie wystawiono PIT-11 dla {z.imie} {z.nazwisko} (PESEL {z.pesel_zamaskowany}): {z.powod}"
                    for z in wystawienie.zablokowane
                ),
                "Informację wysyła płatnik do urzędu i podatnika; wysyłkę odnotuj ręcznie.",
            ),
        )

    # Bez zwolnienia tokenu: rejestr informacji zatwierdza się po zapisie plików, a odczyt pominiętych osób po
    # zatwierdzeniu może jeszcze odmówić. Wtedy pliki i wpisy zostają, więc poprawione wysłanie z tym tokenem
    # nie może ponownie uruchomić tej partii.
    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_pit11_wystaw",
        tytul="PIT-11",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/pit11/pobierz")
def pobierz_pit11(
    request: Request, token_operacji: str = Form(""), rok: str = Form(""), osoba: str = Form("")
) -> Response:
    """Ostatni wystawiony plik osoby. `osoba` to numer z listy osób z wydaną informacją, nie PESEL."""

    def wykonaj(kon: KontekstEkranu) -> Path:
        rok_i = _rok(rok)
        return polecenia.plik_pit11(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: pobranie PIT-11 za {rok_i}"),
            rok=rok_i,
            ubezpieczony_id=_liczba(osoba, "osoba"),
        )

    return plik_po_operacji(
        request,
        EKRAN,
        tytul="PIT-11 (XML)",
        token=token_operacji,
        wykonaj=wykonaj,
        wroc=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/dywidenda/zapisz")
def zapisz_dywidende(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    wspolnik: str = Form(""),
    rok_obrotowy: str = Form(""),
    uchwala: str = Form(""),
    dzien_dywidendy: str = Form(""),
    kwota: str = Form(""),
    wyplata: str = Form(""),
    podstawa_zaliczki: str = Form(""),
    podzial: str = Form(""),
    udzial: str = Form(""),
    zysk_spoza_ryczaltu: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "rodzaj": rodzaj,
                "wspólnik": wspolnik,
                "rok obrotowy": rok_obrotowy,
                "dzień uchwały": uchwala,
                "kwota": kwota,
            }
        )
        rok_i = _rok(rok_obrotowy)
        wynik = polecenia.zapisz_dywidende(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: dywidenda {rodzaj.strip()} za {rok_i}"),
            rodzaj=rodzaj.strip(),
            wspolnik=wspolnik,
            rok_obrotowy=rok_i,
            uchwala=_data_wymagana(uchwala, "dzień uchwały"),
            dzien_dywidendy=_data_albo_brak(dzien_dywidendy, "dzień dywidendy"),
            kwota=parsuj_kwote(kwota),
            data_wyplaty=_data_albo_brak(wyplata, "wypłata"),
            podstawa_zaliczki=None if not podstawa_zaliczki.strip() else parsuj_kwote(podstawa_zaliczki),
            podzial_id=_liczba_albo_brak(podzial, "podział zysku z ryczałtu"),
            udzial=None if not udzial.strip() else parsuj_udzial_procent(udzial),
            zysk_spoza_ryczaltu=_tak_albo_pusto(zysk_spoza_ryczaltu, "Zysk spoza ryczałtu"),
        )
        # Stawka na dzień wypłaty; bez daty wypłaty to dzisiaj.
        stawka = rejestr_regul.procent_tekst(rejestr_regul.DYWIDENDA_PIT_STAWKA, _data_albo_brak(wyplata, "wypłata") or kon.teraz.date())
        return (
            f"Zapisano wypłatę ({wynik.rodzaj}) za {rok_i} r., wpis nr {wynik.id}: podatek {stawka} % {wynik.pit} zł, "
            f"wpłata do {wynik.termin_wplaty.strftime('%d.%m.%Y')}, PIT-8AR do "
            f"{wynik.termin_pit8ar.strftime('%d.%m.%Y')}."
            + (f" {wynik.okres_opis}" if wynik.okres_opis else "")
            + "".join(f" UWAGA: {tekst}" for tekst in wynik.ostrzezenia)
        )

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_dywidenda_zapisz",
        odmowa_zwalnia_token=True,
        tytul="Dywidenda",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
    )


def _tak_nie(tekst: str) -> bool | None:
    """Odpowiedź „oprocentowana” z formularza: pusta to brak odpowiedzi (program odmówi przy spółce
    pożyczającej wspólnikowi), tak albo nie; cudzy napis to odmowa."""
    odpowiedz = tekst.strip().lower()
    if not odpowiedz:
        return None
    if odpowiedz not in ("tak", "nie"):
        raise ValueError("Pole „oprocentowana”: odpowiedz tak albo nie.")
    return odpowiedz == "tak"


@router.post(f"{EKRAN.sciezka}/wyplata/usun")
def usun_wyplate_wspolnika(
    request: Request,
    token_operacji: str = Form(""),
    tabela: str = Form(""),
    wpis: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"rejestr": tabela, "numer wpisu": wpis})
        usuniety = polecenia.usun_wpis_wspolnika(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie wypłaty wspólnika {tabela.strip()} nr {wpis.strip()}"),
            tabela=tabela.strip(),
            wpis_id=_liczba(wpis, "numer wpisu"),
        )
        return (
            f"Usunięto wpis {usuniety.id} ({usuniety.tabela}): {usuniety.wspolnik}, wypłata "
            f"{usuniety.data_wyplaty.strftime('%d.%m.%Y')}. Ślad usunięcia jest w dzienniku."
        )

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_wyplata_usun",
        tytul="Wypłata wspólnikowi",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        skrot_danych=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/pozyczka/zapisz")
def zapisz_pozyczke_wspolnika(
    request: Request,
    token_operacji: str = Form(""),
    kierunek: str = Form(""),
    wspolnik: str = Form(""),
    data: str = Form(""),
    kwota: str = Form(""),
    oprocentowana: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"wspólnik": wspolnik, "data": data, "kwota": kwota})
        wynik = polecenia.zapisz_pozyczke_wspolnika(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: pożyczka z wspólnikiem {kierunek.strip()}"),
            kierunek=kierunek.strip(),
            wspolnik=wspolnik,
            data=_data_wymagana(data, "data umowy"),
            kwota=parsuj_kwote(kwota),
            oprocentowana=_tak_nie(oprocentowana),
        )
        return (
            f"Zapisano pożyczkę z {wynik.data.strftime('%d.%m.%Y')}, {wynik.kwota:.2f} zł. "
            f"{wynik.komunikat}"
        )

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_pozyczka_wspolnika",
        odmowa_zwalnia_token=True,
        tytul="Pożyczka z wspólnikiem",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/pozyczka/usun")
def usun_pozyczke_wspolnika(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"numer pożyczki": wpis_id})
        numer = _liczba(wpis_id, "numer pożyczki")
        polecenia.usun_pozyczke_wspolnika(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie pożyczki nr {numer}"),
            wpis_id=numer,
        )
        return f"Usunięto pożyczkę nr {numer}. Stan sprzed usunięcia zostaje w dzienniku zdarzeń."

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_pozyczka_usun",
        odmowa_zwalnia_token=True,
        tytul="Usunięcie pożyczki z wspólnikiem",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/rezydencja/zapisz")
def zapisz_rezydencje_odbiorcy(
    request: Request,
    token_operacji: str = Form(""),
    odbiorca: str = Form(""),
    osoba: str = Form(""),
    kraj: str = Form(""),
    cert_data: str = Form(""),
    cert_wazny_do: str = Form(""),
    ubezpieczony: str = Form(""),
    odlacz: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"odbiorca": odbiorca, "kraj": kraj})
        wynik = polecenia.zapisz_rezydencje_odbiorcy(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: rezydencja odbiorcy"),
            odbiorca=odbiorca,
            osoba=osoba,
            kraj=kraj,
            cert_data=_data_albo_brak(cert_data, "certyfikat: data wystawienia"),
            cert_wazny_do=_data_albo_brak(cert_wazny_do, "certyfikat: ważny do"),
            ubezpieczony_id=_numer_albo_brak(ubezpieczony, "osoba z kartoteki"),
            odlacz=_tak_albo_nie(odlacz, "zdjęcie powiązania z kartoteką"),
        )
        return f"Zapisano rezydencję odbiorcy {wynik.odbiorca}: osoba {wynik.osoba}, kraj {wynik.kraj}, {opis_certyfikatu(wynik)}."

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_rezydencja_odbiorcy",
        odmowa_zwalnia_token=True,
        tytul="Rezydencja odbiorcy",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/odsetki/zapisz")
def zapisz_odsetki_wspolnika(
    request: Request,
    token_operacji: str = Form(""),
    wspolnik: str = Form(""),
    kwota: str = Form(""),
    wyplata: str = Form(""),
    druga_wyplata: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"wspólnik": wspolnik, "kwota": kwota})
        wynik = polecenia.zapisz_odsetki_wspolnika(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: odsetki od pożyczki wspólnika"),
            wspolnik=wspolnik,
            kwota=parsuj_kwote(kwota),
            data_wyplaty=_data_albo_brak(wyplata, "wypłata"),
            druga_wyplata=_tak_albo_pusto(druga_wyplata, "Druga wypłata tego samego dnia i kwoty"),
        )
        stawka = rejestr_regul.procent_tekst(rejestr_regul.ODSETKI_POZYCZKA_PIT_STAWKA, _data_albo_brak(wyplata, "wypłata") or kon.teraz.date())
        return (
            f"Zapisano odsetki od pożyczki wspólnika: podatek {stawka} % {wynik.pit} zł, wpłata do "
            f"{wynik.termin_wplaty.strftime('%d.%m.%Y')}, PIT-8AR do {wynik.termin_pit8ar.strftime('%d.%m.%Y')}."
            + "".join(f" UWAGA: {tekst}" for tekst in wynik.ostrzezenia)
        )

    return uruchom(
        request,
        EKRAN,
        operacja="deklaracje_odsetki_wspolnika",
        odmowa_zwalnia_token=True,
        tytul="Odsetki od pożyczki wspólnika",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
    )
