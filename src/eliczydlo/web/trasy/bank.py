"""Ekran „Bank” (krok 2 z 7) na stronie.

Odpowiednik `gui/screens/bank.py` plus import wyciągu MT940, którego okno
nie ma (CLI `bank import-mt940`): kontrola kroku 2, nierozliczone pozycje
wyciągu okresu, dopasowanie automatyczne, ręczne rozstrzygnięcie jednej
pozycji (do faktury sprzedaży, do faktury zakupu albo „brak dopasowania”)
i — wyłącznie dla ksiąg handlowych — domknięcie rozrachunków z wyciągu.

Widok to wynik tych samych funkcji adaptera co okno; ekran niczego nie
liczy. Tor ksiąg handlowych rozstrzyga `ekrany.dostepny` (jedyny predykat
toru strony), a nie porównanie `rodzaj_ksiegi`.

Upload MT940: limit 1 MiB po stronie aplikacji (`EKRAN.limity_wgrywania`,
middleware `limity.LimitTresci` odcina za duże żądanie przed rozebraniem
formularza, `wgrywanie.wczytaj_plik` pilnuje go drugi raz), Caddy 2 MiB
na tej trasie. Plik nie jest wykonywany ani czytany ze ścieżki od
użytkownika: bajty idą do adaptera `importuj_mt940_z_bajtow`, który
sam decyduje, gdzie leży kopia oryginału.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from eliczydlo.bledy import BankError, KolejkaError
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import kolejka
from eliczydlo.uslugi.bank import zdanie_o_mozliwych_duplikatach
from eliczydlo.web import ekrany_gui, operacje
from eliczydlo.web.akcje import Wynik, uruchom
from eliczydlo.web.ekrany import (
    LIMIT_MT940,
    Ekran,
    KontekstEkranu,
    dostepny,
    otworz,
    strona_ekranu,
)
from eliczydlo.web.formaty import kwota, opis_odmowy
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_wyniku_pliku
from eliczydlo.web.okres_miesiaca import (
    Odsylacze,
    kroki_jako_wiersze,
    nawigacja_okresu,
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    odpowiedz_wyniku,
    okres_ekranu,
    okres_z_napisu,
    problemy_jako_wiersze,
)
from eliczydlo.web.trasy.zadania import fragment_zadania
from eliczydlo.web.wgrywanie import wczytaj_plik

router = APIRouter()
EKRAN = Ekran(
    klucz="bank",
    sciezka="/bank",
    pokrywa=("dialogi",),
    limity_wgrywania={"/bank/mt940": LIMIT_MT940, "/bank/csv": LIMIT_MT940},
)

ROZSZERZENIA_MT940 = frozenset({".mt940", ".sta"})
ROZSZERZENIA_CSV = frozenset({".csv"})
_TYPY_FAKTUR = {"sprzedaz", "zakup"}
_KROK = 2
_RODZAJE_WPLAT_FORMULARZ = (
    "",
    "zaliczka_pit",
    "vat",
    "zaliczka_cit",
    "zaliczka_ryczaltu",
    "zaliczka_pit4",
    "zaliczka_pit8ar",
    "doplata_z_zeznania",
    "odsetki_zaliczek_pit",
    "skladka_zdrowotna",
    "skladki_spoleczne_wlasciciela",
    "skladki_zus_platnika",
)


def _wiersz_propozycji(p: Any) -> dict[str, str]:
    """Wiersz propozycji do szablonu: id, data, kwota, rodzaj, okres
    (może być nieznany), rodzaj wpłaty (może być „do wyboru") i pełne
    uzasadnienie — twarda cecha plus odczyt tytułu."""
    return {
        "id": str(p.pozycja_id),
        "data": p.data_wplaty,
        "kwota": kwota(p.kwota),
        "opis": p.opis,
        "rodzaj": p.rodzaj,
        "okres": p.okres if p.okres is not None else "nieznany",
        "rodzaj_wplaty": p.rodzaj_wplaty if p.rodzaj_wplaty is not None else "do wyboru",
        "uzasadnienie": p.uzasadnienie,
        "token": operacje.nowy_token(),
    }


def _wiersz_decyzji(d: Any) -> dict[str, str]:
    """Wiersz rozstrzygniętej propozycji do szablonu: co zdecydowano i jakie wpłaty
    z tego wynikają (utworzone albo dowiązane), z przyciskiem cofnięcia."""
    if not d.wplaty:
        wplata = "—"
        skutek = "Pozycja wróci do nierozliczonych."
    else:
        wplata = "; ".join(
            f"id={w.wplata_id} {w.rodzaj} ({'utworzona' if w.utworzona else 'dowiązana'})" for w in d.wplaty
        )
        czesci = []
        if any(w.utworzona for w in d.wplaty):
            czesci.append("wpłaty utworzone przez zatwierdzenie zostaną usunięte")
        if any(not w.utworzona for w in d.wplaty):
            czesci.append("wpłaty dowiązane zostaną odpięte od pozycji i zostaną w ewidencji")
        opis_skutku = "; ".join(czesci)
        skutek = opis_skutku[:1].upper() + opis_skutku[1:] + "; pozycja wróci do nierozliczonych."
    return {
        "id": str(d.pozycja_id),
        "data": d.data,
        "kwota": kwota(d.kwota),
        "opis": d.opis,
        "decyzja": d.decyzja,
        "rodzaje": ", ".join(w.rodzaj for w in d.wplaty) or "—",
        "okres": d.okres or "—",
        "wplata": wplata,
        "skutek": skutek,
        "token": operacje.nowy_token(),
    }


def _opis_kandydata(kandydat: Any) -> str:
    if kandydat is None:
        return "brak propozycji"
    # Id faktury idzie do opisu, bo formularz rozstrzygnięcia przyjmuje id, a nie numer.
    return f"faktura {kandydat.typ} {kandydat.numer} (id {kandydat.faktura_id}, {kandydat.pewnosc}, {kandydat.powod})"


def _adres_widoku(request: Request) -> str:
    """Adres ekranu banku z okresem, z którego przyszła wysyłka, dla odsyłacza „Odśwież widok”. Przeglądarka
    podaje go w `HX-Current-URL`; obcy albo brakujący adres to sam ekran."""
    adres = urlsplit(request.headers.get("HX-Current-URL", ""))
    if adres.path != EKRAN.sciezka or not adres.query:
        return EKRAN.sciezka
    return f"{EKRAN.sciezka}?{adres.query}"


def _tekst_ostrzezen(ostrzezenia: list[str] | tuple[str, ...]) -> str:
    """Ostrzeżenia rozstrzygnięcia dopisane do tekstu odpowiedzi (np. zapłata RR, plik eksportu, który się nie zapisał)."""
    return "".join(f" OSTRZEŻENIE: {ostrzezenie}" for ostrzezenie in ostrzezenia)


def _linie_ostrzezen(ostrzezenia: list[str] | tuple[str, ...]) -> list[str]:
    return [f"OSTRZEŻENIE: {ostrzezenie}" for ostrzezenie in ostrzezenia]


def _wynik_zapisu(tekst: str, ostrzezenia: list[str] | tuple[str, ...]) -> dict[str, Any]:
    """Odpowiedź zapisu, który już się udał, ale niesie ostrzeżenie (plik eksportu, zapłata RR): ostrzeżenie idzie w tekście
    i zostaje na ekranie, bo przeładowanie widoku by je zgubiło."""
    return {"tekst": tekst + _tekst_ostrzezen(ostrzezenia), "zostaje_na_ekranie": bool(ostrzezenia)}


def _odpowiedz_akcji(request: Request, tytul: str, wynik: dict[str, Any], stan: str) -> Response:
    """Wynik akcji na ekranie banku. Przeładowanie (`HX-Refresh`) gubi tekst odpowiedzi, więc gdy wynik ma
    `zostaje_na_ekranie` (ostrzeżenie z zapisu, kandydat do przejrzenia, powód pominięcia), zostaje na ekranie
    z odsyłaczem „Odśwież widok”. Samo potwierdzenie przeładowuje widok."""
    zostaje = bool(wynik.get("zostaje_na_ekranie"))
    return odpowiedz_wyniku(
        request,
        tytul,
        wynik,
        stan,
        odswiez_widok=not zostaje,
        odswiez=_adres_widoku(request) if zostaje else "",
    )


def _strona(
    request: Request,
    kon: KontekstEkranu,
    okres: str,
    wynik_importu: dict[str, Any] | None = None,
    status: int = 200,
) -> Response:
    kontekst_polecenia = kon.kontekst("bank: widok kroku 2")
    stan, odmowa = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_stan_rozliczenia_miesiaca(kon.cfg, kon.conn, okres, kontekst=kontekst_polecenia)
    )
    pozycje, odmowa_pozycji = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_nierozliczone_pozycje_wyciagu(kon.cfg, kon.conn, okres, kontekst=kontekst_polecenia)
    )
    propozycje, odmowa_propozycji = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_propozycje_bankowe(
            kon.cfg, kon.conn, okres, kontekst=kon.kontekst("bank: propozycje wpisów")
        )
    )
    pominiete, odmowa_pominietych = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_pominiete_propozycje_bankowe(
            kon.cfg, kon.conn, okres, kontekst=kon.kontekst("bank: pominięte propozycje wpisów")
        )
    )
    decyzje, odmowa_decyzji = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_decyzje_propozycji_bankowe(
            kon.cfg, kon.conn, okres, kontekst=kon.kontekst("bank: rozstrzygnięte propozycje wpisów")
        )
    )
    rozjazdy, odmowa_sald = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_rozjazdy_sald(
            kon.cfg, kon.conn, kontekst=kon.kontekst("bank: rozjazdy sald wyciągów")
        )
    )
    zaplaty, odmowa_zaplat = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_zaplaty_bez_daty_zlecenia(
            kon.cfg, kon.conn, kontekst=kon.kontekst("bank: zapłaty bez daty zlecenia")
        )
    )
    zaplaty_mpp, odmowa_zaplat_mpp = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_zaplaty_bez_znacznika_mpp(
            kon.cfg, kon.conn, kontekst=kon.kontekst("bank: zapłaty bez znacznika MPP")
        )
    )
    pary_roznicy, odmowa_par_roznicy = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_pary_bez_roznicy_kursowej(
            kon.cfg, kon.conn, kontekst=kon.kontekst("bank: pary bez różnicy kursowej")
        )
    )
    reguly, odmowa_regul = odczyt_lub_odmowa(
        lambda: polecenia.pobierz_reguly_bankowe(
            kon.cfg, kon.conn, kontekst=kon.kontekst("bank: reguły tytułów")
        )
    )
    roznice, odmowa_roznic = odczyt_lub_odmowa(
        lambda: polecenia.wiersze_roznic_do_poprawy(
            kon.cfg, kon.conn, kontekst=kon.kontekst("bank: różnice kursowe")
        )
    )
    kontekst: dict[str, Any] = {
        "okres": okres,
        "okres_nazwa": nazwa_miesiaca(okres),
        "odmowa": odmowa,
        # Każdy odczyt ma własną odmowę: sekcja pokazuje swój powód, a nie tylko pierwszy z kilku.
        "odmowy": {
            "pozycje": odmowa_pozycji,
            "propozycje": odmowa_propozycji,
            "pominiete": odmowa_pominietych,
            "decyzje": odmowa_decyzji,
            "rozjazdy": odmowa_sald,
            "reguly": odmowa_regul,
            "bez_daty": odmowa_zaplat,
            "bez_mpp": odmowa_zaplat_mpp,
            "pary_bez_roznicy": odmowa_par_roznicy,
            "roznice": odmowa_roznic,
        },
        "stan": None,
        "nawigacja_miesiaca": nawigacja_okresu(okres, sciezka=EKRAN.sciezka),
        # None = odczyt odmówiony: szablon pokazuje „stan nieznany”, a nie pusty, pozytywny stan.
        "pozycje": None,
        "liczba_pozycji": "0",
        "propozycje": None,
        "pominiete": None,
        "decyzje": None,
        "rozjazdy": None,
        "reguly": None,
        "zaplaty_bez_daty": None,
        "zaplaty_bez_mpp": None,
        "pary_bez_roznicy": None,
        "roznice": None,
        "rodzaje_wplat": _RODZAJE_WPLAT_FORMULARZ,
        "ksiegi_handlowe": dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg),
        "token_dopasuj": operacje.nowy_token(),
        "token_domknij": operacje.nowy_token(),
        "token_cofnij_brak": operacje.nowy_token(),
        "token_rozdziel_zakupu": operacje.nowy_token(),
        "token_cofnij_rozdzial_zakupu": operacje.nowy_token(),
        "token_mpp_rozstrzygnij": operacje.nowy_token(),
        "token_mpp_cofnij": operacje.nowy_token(),
        "token_rozdziel": operacje.nowy_token(),
        "token_cofnij_przypisanie": operacje.nowy_token(),
        "token_rozlicz": operacje.nowy_token(),
        "token_cofnij_rozliczenie": operacje.nowy_token(),
        "token_zaliczka": operacje.nowy_token(),
        "token_mt940": operacje.nowy_token(),
        "token_csv": operacje.nowy_token(),
        "token_regula": operacje.nowy_token(),
        "limit_mt940": "1 MiB",
        "wynik_importu": wynik_importu,
    }
    if stan is not None:
        problemy = stan.kroki[_KROK - 1].problemy
        odsylacze = Odsylacze(request, kon.cfg, okres, EKRAN.klucz)
        kontekst["stan"] = {
            "kroki": kroki_jako_wiersze(stan, odsylacze),
            "problemy": problemy_jako_wiersze(problemy, odsylacze),
            "liczba_problemow": str(len(problemy)),
        }
    if pozycje is not None:
        kontekst["pozycje"] = [
            {
                "id": str(p.pozycja_id),
                "data": p.data_waluty.isoformat(),
                "kwota": kwota(p.kwota),
                "opis": p.opis,
                "token": operacje.nowy_token(),
            }
            for p in pozycje
        ]
        kontekst["liczba_pozycji"] = str(len(pozycje))
    if propozycje is not None:
        kontekst["propozycje"] = [_wiersz_propozycji(p) for p in propozycje]
    if pominiete is not None:
        kontekst["pominiete"] = [
            {
                "id": str(m.pozycja_id),
                "data": m.data_waluty,
                "kwota": kwota(m.kwota),
                "opis": m.opis,
                "powod": m.powod,
            }
            for m in pominiete
        ]
    if decyzje is not None:
        kontekst["decyzje"] = [_wiersz_decyzji(d) for d in decyzje]
    if rozjazdy is not None:
        kontekst["rozjazdy"] = [
            {
                "wyciag_id": str(r.wyciag_id),
                "rachunek": r.rachunek_wlasny,
                "roznica": r.roznica_tekst,
                "opis": r.opis,
                "token": operacje.nowy_token(),
            }
            for r in rozjazdy
        ]
    if reguly is not None:
        kontekst["reguly"] = [
            {
                "id": str(r.regula_id),
                "wzorzec": r.wzorzec,
                "rodzaj": r.rodzaj,
                "etykieta": r.etykieta,
                "token": operacje.nowy_token(),
            }
            for r in reguly
        ]
    if zaplaty is not None:
        kontekst["zaplaty_bez_daty"] = [
            {
                "id": str(z.pozycja_id),
                "data": z.data_waluty.isoformat(),
                "kwota": kwota(z.kwota),
                "opis": z.opis,
                "faktura": str(z.faktura_zakupu_id),
                "token": operacje.nowy_token(),
            }
            for z in zaplaty
        ]
    if zaplaty_mpp is not None:
        kontekst["zaplaty_bez_mpp"] = [
            {
                "id": str(z.pozycja_id),
                "data": z.data_waluty.isoformat(),
                "kwota": kwota(z.kwota),
                "opis": z.opis,
                "faktura": str(z.faktura_zakupu_id),
                "token": operacje.nowy_token(),
            }
            for z in zaplaty_mpp
        ]
    if pary_roznicy is not None:
        kontekst["pary_bez_roznicy"] = [
            {
                "id": str(p.pozycja_id),
                "data": p.data_waluty.isoformat(),
                "kwota": kwota(p.kwota),
                "waluta": p.waluta_kwoty,
                "faktura": f"{p.typ} {p.numer} ({p.waluta})",
                "token": operacje.nowy_token(),
            }
            for p in pary_roznicy
        ]
    if roznice is not None:
        kontekst["roznice"] = [
            {
                "id": str(w.roznica_id),
                "faktura": w.numer_faktury,
                "typ": "zakupu" if w.typ == "zakup" else "sprzedaży",
                "data": w.data_platnosci.isoformat(),
                "kwota_waluty": f"{w.kwota_waluty} {w.waluta}",
                "brutto": f"{w.brutto} {w.waluta}",
                "poprawialny": w.poprawialny,
                "token": operacje.nowy_token(),
            }
            for w in roznice
        ]
    kontekst["token_eksportu"] = operacje.nowy_token()
    return strona_ekranu(request, kon, "bank/bank.html", kontekst, status=status)


@router.get(EKRAN.sciezka)
def bank(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        return _strona(request, kon, okres_ekranu(request, kon.teraz))


@router.post("/bank/eksport")
def eksport_wyciagow(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    """Plik `wyciagi-{rok}.csv` (`bank eksportuj`): ta sama usługa co CLI i okno."""
    if not rok.isdigit():
        raise HTTPException(status_code=400, detail="Podaj rok eksportu wyciągów.")
    rok_eksportu = int(rok)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            sciezka = polecenia.eksportuj_wyciagi(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: eksport wyciągów za rok {rok_eksportu}"),
                rok=rok_eksportu,
            )
            if sciezka is None:
                return {"blad": f"Wyciągi za rok {rok_eksportu} nie mają pozycji — nic do wyeksportowania."}
            return {"plik": str(sciezka)}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "bank_eksport", token_operacji, wykonaj, skrot_danych=request.state.skrot_danych
        )
        return odpowiedz_wyniku_pliku(request, wynik, stan, "Eksport wyciągów", dozwolone_korzenie(kon.cfg))


@router.post("/bank/dopasuj")
def dopasuj(request: Request, token_operacji: str = Form("")) -> Response:
    """Dopasowanie automatyczne CAŁEGO wyciągu (jak CLI `bank dopasuj`,
    bez okresu); wynik wraca z listą pozycji do ręcznego rozstrzygnięcia."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.dopasuj_wyciag_i_eksportuj(
                kon.cfg, kon.conn, kontekst=kon.kontekst("strona: dopasowanie automatyczne wyciągu")
            )
            przejrzenie = "; ".join(
                f"pozycja #{w.pozycja_id}, {kwota(w.kwota)}, {w.opis} — "
                + (_opis_kandydata(w.kandydat) if w.kandydat is not None else w.powod_braku or "brak propozycji")
                for w in wynik.do_przejrzenia
            )
            tekst = (
                f"Dopasowano automatycznie: {len(wynik.dopasowane_automatycznie)}. "
                f"Do ręcznego rozstrzygnięcia: {len(wynik.do_przejrzenia)}."
            )
            ostrzezenia = " ".join(f"Ostrzeżenie: {o}" for o in wynik.ostrzezenia)
            return {
                "tekst": f"{tekst} {przejrzenie} {ostrzezenia}".strip(),
                "zostaje_na_ekranie": bool(wynik.do_przejrzenia or wynik.ostrzezenia),
            }

        # Przebieg dopasowania idzie w jednej transakcji: odmowa cofa wszystko, więc ponowienie nie dubluje zapisu.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "bank_dopasuj",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Dopasowanie wyciągu", wynik, stan)


@router.post("/bank/rozstrzygnij")
def rozstrzygnij(
    request: Request,
    pozycja_id: str = Form(""),
    wybor: str = Form(""),
    faktura_id: str = Form(""),
    kurs: str = Form(""),
    kwota_waluty: str = Form(""),
    mpp: str = Form(""),
    data_zlecenia: str = Form(""),
    zgoda_na_nadplate: str = Form(""),
    potwierdz_srodek: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Ręczne rozstrzygnięcie JEDNEJ pozycji: `sprzedaz`/`zakup` (z id
    faktury) albo `brak`. Zły kształt pól to 400 przed zużyciem tokenu. Pole `kurs`
    (kurs NBP przed zapłatą) idzie do usługi tylko przy rachunku w walucie faktury.
    Taka zapłata idzie do kolejki: strona nie ma sieci, a kurs pobiera worker tym samym adapterem co okno.
    Pole `potwierdz_srodek` (`tak`) to zgoda na zapłatę za środek trwały przed jego przyjęciem.
    Pole `zgoda_na_nadplate` (`tak`) to zgoda na nadpłatę faktury; idzie tak samo w kolejce i bez niej."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    if wybor not in _TYPY_FAKTUR | {"brak"}:
        raise HTTPException(
            status_code=400, detail="Wybierz: faktura sprzedaży, faktura zakupu albo brak dopasowania."
        )
    if wybor != "brak" and not faktura_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Podaj dodatnią liczbę całkowitą — id faktury.")
    if mpp.strip() not in ("", "tak", "nie"):
        raise HTTPException(status_code=400, detail="Odpowiedz na pytanie o MPP: tak albo nie.")
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:
        try:
            kurs_z_kolejki = wybor != "brak" and polecenia.rozstrzygniecie_wymaga_kursu_nbp(
                kon.cfg,
                kon.conn,
                pozycja,
                typ=wybor,
                faktura_id=int(faktura_id),
                kontekst=kon.kontekst(f"strona: kurs NBP pozycji wyciągu #{pozycja}"),
            )
        except BankError as blad:
            # Odmowa sprawdzenia (np. nieznana faktura) jest zwykłą odmową tej trasy: bez zlecenia i bez zużycia tokenu.
            return _odpowiedz_akcji(request, "Rozstrzygnięcie pozycji", {"blad": opis_odmowy(blad)}, "wykonano")
        if kurs_z_kolejki:
            parametry: dict[str, Any] = {"pozycja_id": pozycja, "faktura_id": int(faktura_id), "typ": wybor}
            for nazwa, wartosc in (
                ("kurs_platnosci", kurs.strip()),
                ("kwota_waluty", kwota_waluty.strip()),
                ("data_zlecenia", data_zlecenia.strip()),
            ):
                if wartosc:
                    parametry[nazwa] = wartosc
            if mpp.strip():
                parametry["zaplata_mpp"] = mpp.strip() == "tak"
            if zgoda_na_nadplate.strip() == "tak":
                parametry["zgoda_na_nadplate"] = True
            if potwierdz_srodek.strip() == "tak":
                parametry["potwierdz_srodek_trwaly"] = True
            try:
                zadanie = kolejka.zlec(
                    kon.conn,
                    operacje.sprawdz_token(token_operacji),
                    "bank_rozstrzygnij",
                    parametry,
                    kontekst=kon.kontekst(
                        f"strona: pozycja wyciągu #{pozycja} — dopasowanie do faktury {wybor} id={int(faktura_id)}"
                    ),
                )
            except KolejkaError as blad:
                status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
                return fragment_zadania(request, None, blad=str(blad), status=status)
            return fragment_zadania(request, zadanie)

    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            if wybor == "brak":
                polecenia.oznacz_bez_dopasowania(
                    kon.cfg,
                    kon.conn,
                    pozycja,
                    kontekst=kon.kontekst(f"strona: pozycja wyciągu #{pozycja} — brak dopasowania"),
                )
                return {"tekst": f"Pozycja #{pozycja}: zapisano „brak dopasowania”."}
            rozstrzygniecie = polecenia.zatwierdz_dopasowanie(
                kon.cfg,
                kon.conn,
                pozycja,
                faktura_id=int(faktura_id),
                typ=wybor,
                kontekst=kon.kontekst(
                    f"strona: pozycja wyciągu #{pozycja} — dopasowanie do faktury {wybor} id={int(faktura_id)}"
                ),
                kurs_platnosci=kurs.strip() or None,
                zaplata_mpp=None if mpp.strip() == "" else mpp.strip() == "tak",
                kwota_waluty=kwota_waluty.strip() or None,
                data_zlecenia=data_zlecenia.strip() or None,
                zgoda_na_nadplate=zgoda_na_nadplate.strip() == "tak",
                potwierdz_srodek_trwaly=potwierdz_srodek.strip() == "tak",
            )
            tekst = f"Pozycja #{pozycja}: dopasowana do faktury {wybor} id={int(faktura_id)}."
            if rozstrzygniecie.uwagi:
                tekst += f" {rozstrzygniecie.uwagi}"
            for ostrzezenie in rozstrzygniecie.ostrzezenia:
                tekst += f" OSTRZEŻENIE: {ostrzezenie}"
            return {
                "tekst": tekst,
                "zostaje_na_ekranie": bool(rozstrzygniecie.uwagi or rozstrzygniecie.ostrzezenia),
            }

        # Odmowa domeny nic nie zapisuje (usługa jest w jednej transakcji), więc token zostaje otwarty:
        # poprawione pole wysyła się tym samym tokenem, bo formularz HTMX nie dostaje nowego.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_rozstrzygnij:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Rozstrzygnięcie pozycji", wynik, stan)


@router.post("/bank/data-zlecenia")
def data_zlecenia_zaplaty(
    request: Request,
    pozycja_id: str = Form(""),
    data_zlecenia: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Uzupełnienie daty zlecenia przelewu przy zapłacie już dopasowanej do faktury zakupu. Ta sama usługa co
    `bank zlecenie`; pusta albo zła data to odmowa przed zapisem."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    if not data_zlecenia.strip():
        raise HTTPException(status_code=400, detail="Podaj datę zlecenia przelewu (RRRR-MM-DD).")
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik_zlecenia = polecenia.ustaw_date_zlecenia(
                kon.cfg,
                kon.conn,
                pozycja,
                data_zlecenia=data_zlecenia.strip(),
                kontekst=kon.kontekst(f"strona: pozycja wyciągu #{pozycja} — data zlecenia"),
            )
            return _wynik_zapisu(
                f"Pozycja #{pozycja}: data zlecenia {data_zlecenia.strip()}.", wynik_zlecenia.ostrzezenia
            )

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_data_zlecenia:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Data zlecenia przelewu", wynik, stan)


@router.post("/bank/znacznik-mpp")
def znacznik_mpp(
    request: Request,
    pozycja_id: str = Form(""),
    zaplata_mpp: str = Form(""),
    faktura_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Znacznik MPP zapłaty już dopasowanej do faktury zakupu (jak CLI `bank mpp`): ta sama usługa co okno.
    Przy zapłacie rozdzielonej
    na faktury `faktura_id` wskazuje przydział. Odmowa domeny (np. zapłata bez faktury zakupu) nic nie zapisuje,
    więc token zostaje otwarty."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    if zaplata_mpp.strip() not in ("tak", "nie"):
        raise HTTPException(status_code=400, detail="Odpowiedz na pytanie o MPP: tak albo nie.")
    if faktura_id.strip() and not faktura_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator faktury zakupu.")
    pozycja = int(pozycja_id)
    faktura = int(faktura_id) if faktura_id.strip() else None
    odpowiedz = zaplata_mpp.strip() == "tak"

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wynik_mpp = polecenia.ustaw_znacznik_mpp(
            kon.cfg,
            kon.conn,
            pozycja,
            zaplata_mpp=odpowiedz,
            faktura_id=faktura,
            kontekst=kon.kontekst(f"strona: znacznik MPP pozycji wyciągu #{pozycja}"),
        )
        linie = [f"Pozycja #{pozycja}: znacznik MPP {'tak' if odpowiedz else 'nie'}.", *_linie_ostrzezen(wynik_mpp.ostrzezenia)]
        return Wynik(linie=tuple(linie), ostrzezenia=bool(wynik_mpp.ostrzezenia))

    return uruchom(
        request,
        EKRAN,
        operacja=f"bank_znacznik_mpp:{pozycja}",
        tytul="Znacznik MPP",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post("/bank/roznica-uzupelnij")
def roznica_uzupelnij(
    request: Request,
    pozycja_id: str = Form(""),
    kurs: str = Form(""),
    kwota_waluty: str = Form(""),
    potwierdz_srodek: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Uzupełnienie różnicy kursowej dla pary z automatu (jak CLI `bank roznica-kursowa uzupelnij`): ta sama
    usługa co okno. Podaje się kurs (rachunek w walucie faktury) albo kwotę w walucie faktury (rachunek w złotych),
    nigdy oba. Odmowa domeny nic nie zapisuje, więc token zostaje otwarty; druga próba po zapisie odmawia.
    Kurs NBP pobiera worker: zapis z kursem z tabeli idzie do kolejki (rodzaj `bank_roznica_uzupelnij`)."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    if kurs.strip() and kwota_waluty.strip():
        raise HTTPException(status_code=400, detail="Podaj albo kurs, albo kwotę w walucie faktury, nie oba.")
    if not kurs.strip() and not kwota_waluty.strip():
        raise HTTPException(status_code=400, detail="Podaj kurs NBP albo kwotę w walucie faktury.")
    pozycja = int(pozycja_id)
    potwierdz = potwierdz_srodek.strip() == "tak"
    with otworz(request, EKRAN) as kon:
        try:
            kurs_z_kolejki = polecenia.uzupelnienie_wymaga_kursu_nbp(
                kon.cfg, kon.conn, pozycja, kontekst=kon.kontekst(f"strona: kurs NBP pary pozycji wyciągu #{pozycja}")
            )
        except BankError as blad:
            return odpowiedz_wyniku(request, "Różnica kursowa", {"blad": opis_odmowy(blad)}, "wykonano")
        if kurs_z_kolejki:
            parametry: dict[str, Any] = {"pozycja_id": pozycja}
            if kurs.strip():
                parametry["kurs_platnosci"] = kurs.strip()
            if kwota_waluty.strip():
                parametry["kwota_waluty"] = kwota_waluty.strip()
            if potwierdz:
                parametry["potwierdz_srodek_trwaly"] = True
            try:
                zadanie = kolejka.zlec(
                    kon.conn,
                    operacje.sprawdz_token(token_operacji),
                    "bank_roznica_uzupelnij",
                    parametry,
                    kontekst=kon.kontekst(f"strona: różnica kursowa pozycji wyciągu #{pozycja}"),
                )
            except KolejkaError as blad:
                status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
                return fragment_zadania(request, None, blad=str(blad), status=status)
            return fragment_zadania(request, zadanie)

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wynik = polecenia.uzupelnij_roznice_kursowa(
            kon.cfg,
            kon.conn,
            pozycja,
            kurs_platnosci=kurs.strip() or None,
            kwota_waluty=kwota_waluty.strip() or None,
            kontekst=kon.kontekst(f"strona: różnica kursowa pozycji wyciągu #{pozycja}"),
            potwierdz_srodek_trwaly=potwierdz,
        )
        linie = [f"Pozycja #{pozycja}: różnica kursowa zaksięgowana, KPiR przeliczony."]
        # Ostrzeżenie (kwota do doliczenia do ceny nabycia) idzie w tej odpowiedzi; `ostrzezenia` nie pozwala
        # przeładować widoku, który by je zgubił.
        linie.extend(f"OSTRZEŻENIE: {ostrzezenie}" for ostrzezenie in wynik.ostrzezenia)
        return Wynik(linie=tuple(linie), ostrzezenia=bool(wynik.ostrzezenia))

    return uruchom(
        request,
        EKRAN,
        operacja=f"bank_roznica_uzupelnij:{pozycja}",
        tytul="Różnica kursowa",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post("/bank/roznica/popraw")
def popraw_roznice(
    request: Request,
    roznica_id: str = Form(""),
    kwota_waluty: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Poprawia kwotę w walucie faktury wiersza różnicy kursowej (jak CLI `bank roznica-kursowa popraw`):
    ta sama usługa co okno. Odmowa domeny nic nie zapisuje, więc token zostaje otwarty."""
    if not roznica_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator wiersza różnicy.")
    wiersz = int(roznica_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            poprawa = polecenia.popraw_kwote_roznicy(
                kon.cfg,
                kon.conn,
                wiersz,
                kwota_waluty=kwota_waluty.strip(),
                kontekst=kon.kontekst(f"strona: różnica kursowa wiersz #{wiersz}, kwota w walucie"),
            )
            if not poprawa.zmieniono:
                return {
                    "tekst": f"Wiersz różnicy #{wiersz}: nie ma zmiany. Kwota w walucie faktury, część NBP i wartość płatności są już takie; nic nie zapisano."
                }
            tekst = f"Wiersz różnicy #{wiersz}: kwota w walucie faktury ustawiona na {kwota_waluty.strip()}; KPiR przeliczony."
            # Ostrzeżenie z nową kwotą idzie w tekście odpowiedzi, a nie tylko w logu.
            for ostrzezenie in poprawa.ostrzezenia:
                tekst += f" OSTRZEŻENIE: {ostrzezenie}"
            return {"tekst": tekst, "ostrzezenia": bool(poprawa.ostrzezenia)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_roznica:{wiersz}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    # Z ostrzeżeniem nie przeładowujemy widoku: HX-Refresh zgubiłby treść, którą właściciel ma przeczytać.
    return odpowiedz_wyniku(
        request,
        "Poprawka różnicy kursowej",
        wynik,
        stan,
        odswiez_widok=not wynik.get("ostrzezenia"),
        odswiez=_adres_widoku(request) if wynik.get("ostrzezenia") else "",
    )


@router.post("/bank/rozdziel")
def rozdziel(
    request: Request,
    pozycja_id: str = Form(""),
    przydzialy: str = Form(""),
    zgoda_na_nadplate: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Rozdział JEDNEJ wpłaty z wyciągu na kilka faktur sprzedaży w złotych (jak CLI `bank rozdziel`). Pole
    `przydzialy` to pary `ID:KWOTA` rozdzielone średnikiem. Pole `zgoda_na_nadplate` (`tak`) zgadza się na przydział
    większy niż reszta faktury. Zły kształt to 400 przed zużyciem tokenu."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    pary = [czesc.strip() for czesc in przydzialy.split(";") if czesc.strip()]
    try:
        podzial = [(int(id_faktury.strip()), kwota.strip()) for id_faktury, _, kwota in (p.partition(":") for p in pary)]
    except ValueError:
        raise HTTPException(status_code=400, detail="Podaj przydziały jako ID:KWOTA, np. 12:1230,00; 13:100,00.")
    if not podzial:
        raise HTTPException(status_code=400, detail="Podaj przynajmniej jeden przydział ID:KWOTA.")
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik_rozdzialu = polecenia.rozdziel_wplate(
                kon.cfg,
                kon.conn,
                pozycja,
                przydzialy=podzial,
                kontekst=kon.kontekst(f"strona: rozdział wpłaty #{pozycja} na faktury sprzedaży"),
                zgoda_na_nadplate=zgoda_na_nadplate.strip() == "tak",
            )
            return _wynik_zapisu(f"Pozycja #{pozycja}: wpłata rozdzielona na {len(podzial)} faktur.", wynik_rozdzialu.ostrzezenia)

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_rozdziel:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Rozdział wpłaty", wynik, stan)


@router.post("/bank/cofnij-przypisanie")
def cofnij_przypisanie(
    request: Request,
    pozycja_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Cofnięcie przypisania pozycji wyciągu do faktury (jak CLI `bank cofnij-przypisanie`): zdejmuje FK, przydziały
    i różnicę kursową (storno w KPiR). Zamknięty miesiąc to odmowa z komunikatem."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik_cofniecia = polecenia.cofnij_przypisanie(
                kon.cfg,
                kon.conn,
                pozycja,
                kontekst=kon.kontekst(f"strona: cofnięcie przypisania pozycji wyciągu #{pozycja}"),
            )
            return _wynik_zapisu(f"Pozycja #{pozycja}: przypisanie cofnięte, pozycja wróciła do nierozliczonych.", wynik_cofniecia.ostrzezenia)

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_cofnij_przypisanie:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Cofnięcie przypisania", wynik, stan)


@router.post("/bank/domknij-rozrachunki")
def domknij_rozrachunki(request: Request, token_operacji: str = Form("")) -> Response:
    """Tor ksiąg handlowych: dekrety wpłat i rozliczenia rozrachunków z
    dopasowań bankowych. Dla KPiR 404 (ekran nie ma tej akcji)."""
    with otworz(request, EKRAN) as kon:
        if not dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg):
            raise HTTPException(status_code=404, detail="Domknięcie rozrachunków dotyczy ksiąg handlowych.")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.domknij_rozrachunki_z_wyciagu(
                kon.cfg, kon.conn, kontekst=kon.kontekst("strona: domknięcie rozrachunków z wyciągu")
            )
            tekst = f"Domknięto rozrachunków: {len(wynik.domkniete)}."
            for pominieta in wynik.pominiete:
                tekst += f" Pozycja {pominieta.pozycja_id} pominięta: {pominieta.powod}"
            return {"tekst": tekst, "zostaje_na_ekranie": bool(wynik.pominiete)}

        # Pozycje domykane są jedna po drugiej, a domknięta nie wraca do wyboru: ponowienie nie dubluje dekretu.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "bank_domknij_rozrachunki",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Domknięcie rozrachunków", wynik, stan)


@router.post("/bank/rozlicz-rozrachunek")
def rozlicz_rozrachunek(
    request: Request,
    rozrachunek_id: str = Form(""),
    zapis_id: str = Form(""),
    kwota: str = Form(""),
    pozycja_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Ręczne rozliczenie rozrachunku zapisem wpłaty, bez domknięcia z wyciągu (jak CLI
    `ksiegi rozrachunki rozlicz`). Tor ksiąg handlowych: dla KPiR 404."""
    if not rozrachunek_id.strip().isdigit() or not zapis_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator rozrachunku albo zapisu.")
    if pozycja_id.strip() and not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    rozrachunek = int(rozrachunek_id)
    with otworz(request, EKRAN) as kon:
        if not dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg):
            raise HTTPException(status_code=404, detail="Rozliczenie rozrachunku dotyczy ksiąg handlowych.")

        def wykonaj() -> dict[str, str | bool]:
            rozliczenie = polecenia.rozlicz_rozrachunek(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: ręczne rozliczenie rozrachunku #{rozrachunek}"),
                rozrachunek_id=rozrachunek,
                zapis_id=int(zapis_id),
                kwota=kwota.strip() or None,
                wyciag_pozycja_id=int(pozycja_id) if pozycja_id.strip() else None,
            )
            return {
                "tekst": f"Rozliczenie #{rozliczenie} zapisane: rozrachunek {rozrachunek}, zapis {zapis_id}.",
                "zostaje_na_ekranie": True,
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "bank_rozlicz_rozrachunek",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    # Numer rozliczenia jest potrzebny do cofnięcia pomyłki, więc wynik zostaje na ekranie, a przeładowania nie ma.
    return _odpowiedz_akcji(request, "Rozliczenie rozrachunku", wynik, stan)


@router.post("/bank/cofnij-rozliczenie")
def cofnij_rozliczenie(
    request: Request,
    rozliczenie_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Cofnięcie powiązania rozliczenia; zapisy zostają (jak CLI `ksiegi rozrachunki cofnij`).
    Tor ksiąg handlowych: dla KPiR 404."""
    if not rozliczenie_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator rozliczenia.")
    rozliczenie = int(rozliczenie_id)
    with otworz(request, EKRAN) as kon:
        if not dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg):
            raise HTTPException(status_code=404, detail="Cofnięcie rozliczenia dotyczy ksiąg handlowych.")

        def wykonaj() -> dict[str, str]:
            polecenia.cofnij_rozliczenie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: cofnięcie rozliczenia #{rozliczenie}"),
                rozliczenie_id=rozliczenie,
            )
            return {"tekst": f"Rozliczenie #{rozliczenie} cofnięte; zapisy bez zmian."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "bank_cofnij_rozliczenie",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Cofnięcie rozliczenia", wynik, stan, odswiez_widok=True)


@router.post("/bank/zaliczka-z-wyciagu")
def zaliczka_z_wyciagu(
    request: Request,
    pozycja_id: str = Form(""),
    faktura_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Zwrot nadpłaty zaliczki albo dopłata do niej z pozycji wyciągu (jak CLI
    `ksiegi rozrachunki zaliczka-z-wyciagu`). Tor ksiąg handlowych: dla KPiR 404."""
    if not pozycja_id.strip().isdigit() or not faktura_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu albo faktury.")
    pozycja = int(pozycja_id)
    faktura = int(faktura_id)
    with otworz(request, EKRAN) as kon:
        if not dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg):
            raise HTTPException(status_code=404, detail="Zwrot i dopłata zaliczki dotyczą ksiąg handlowych.")

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.ksieguj_ruch_zaliczki_z_wyciagu(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zwrot albo dopłata zaliczki, pozycja wyciągu #{pozycja}"),
                pozycja_id=pozycja,
                faktura_id=faktura,
            )
            rodzaj = "zwrot nadpłaty" if wynik.rodzaj == "zwrot" else "dopłata"
            return {
                "tekst": (
                    f"Pozycja #{pozycja}: {rodzaj} {wynik.kwota} zł na zaliczkę #{wynik.faktura_id}, "
                    f"dekret {wynik.dekret_id}."
                )
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_zaliczka_z_wyciagu:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Zwrot albo dopłata zaliczki", wynik, stan, odswiez_widok=True)


@router.post("/bank/mt940")
async def wgraj_mt940(
    request: Request,
    plik: UploadFile,
    token_operacji: str = Form(""),
    okres: str = Form(""),
) -> Response:
    """Import wyciągu MT940 z uploadu (limit `LIMIT_MT940`, rozszerzenia
    `.mt940`/`.sta`). Parser odmawia z numerem linii, nigdy nie pomija
    po cichu; ponowny import tego samego pliku nie dubluje pozycji."""
    operacje.sprawdz_token(token_operacji)
    nazwa, tresc = await wczytaj_plik(plik, limit=LIMIT_MT940, rozszerzenia=ROZSZERZENIA_MT940)
    with otworz(request, EKRAN) as kon:
        okres_widoku = okres_z_napisu(okres or None, okres_ekranu(request, kon.teraz))

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.importuj_mt940_z_bajtow(
                kon.cfg,
                kon.conn,
                nazwa,
                tresc,
                kontekst=kon.kontekst(f"strona: import wyciągu MT940 {nazwa}"),
            )
            tekst = (
                f"Wyciąg {nazwa}: {wynik.liczba_pozycji} pozycji w pliku, "
                f"zaimportowane {len(wynik.zaimportowane)}, pominięte duplikaty {wynik.pominiete_duplikaty}."
            )
            if wynik.mozliwe_duplikaty:
                tekst += f" UWAGA: {zdanie_o_mozliwych_duplikatach(wynik.mozliwe_duplikaty)}"
            if wynik.ostrzezenie_eksportu:
                tekst += f" OSTRZEŻENIE: {wynik.ostrzezenie_eksportu}"
            return {"tekst": tekst}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "bank_mt940", token_operacji, wykonaj, skrot_danych=request.state.skrot_danych
        )
        wynik_importu = {
            "tekst": str(wynik.get("tekst", wynik.get("blad", ""))),
            "blad": "blad" in wynik,
            "powtorka": stan == "powtorka",
            "zrodlo": "mt940",
        }
        return _strona(request, kon, okres_widoku, wynik_importu, status=409 if stan == "w_toku" else 200)


@router.post("/bank/csv")
async def wgraj_csv(
    request: Request,
    plik: UploadFile,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    rachunek: str = Form(""),
) -> Response:
    """Import wyciągu CSV z uploadu (limit `LIMIT_MT940`, rozszerzenie `.csv`). Ta sama usługa
    co CLI `bank import-csv`: bajty idzą do `importuj_csv_wyciagu_z_bajtow`, który zapisuje kopię
    oryginału. Numer rachunku podaje formularz, gdy eksport z banku nie ma kolumny z numerem."""
    operacje.sprawdz_token(token_operacji)
    nazwa, tresc = await wczytaj_plik(plik, limit=LIMIT_MT940, rozszerzenia=ROZSZERZENIA_CSV)
    with otworz(request, EKRAN) as kon:
        okres_widoku = okres_z_napisu(okres or None, okres_ekranu(request, kon.teraz))

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.importuj_csv_wyciagu_z_bajtow(
                kon.cfg,
                kon.conn,
                nazwa,
                tresc,
                kontekst=kon.kontekst(f"strona: import wyciągu CSV {nazwa}"),
                rachunek_wlasny=rachunek.strip() or None,
            )
            tekst = (
                f"Wyciąg {nazwa}: {wynik.liczba_pozycji} pozycji w pliku, "
                f"zaimportowane {len(wynik.zaimportowane)}, pominięte duplikaty {wynik.pominiete_duplikaty}."
            )
            if wynik.mozliwe_duplikaty:
                tekst += f" UWAGA: {zdanie_o_mozliwych_duplikatach(wynik.mozliwe_duplikaty)}"
            if wynik.ostrzezenie_eksportu:
                tekst += f" OSTRZEŻENIE: {wynik.ostrzezenie_eksportu}"
            return {"tekst": tekst}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "bank_csv", token_operacji, wykonaj, skrot_danych=request.state.skrot_danych
        )
        wynik_importu = {
            "tekst": str(wynik.get("tekst", wynik.get("blad", ""))),
            "blad": "blad" in wynik,
            "powtorka": stan == "powtorka",
            "zrodlo": "csv",
        }
        return _strona(request, kon, okres_widoku, wynik_importu, status=409 if stan == "w_toku" else 200)


@router.post("/bank/propozycja-zatwierdz")
def zatwierdz_propozycje(
    request: Request,
    pozycja_id: str = Form(""),
    rodzaj_wplaty: str = Form(""),
    okres: str = Form(""),
    data_wplaty: str = Form(""),
    kwota_skladki_spoleczne: str = Form(""),
    kwota_skladka_zdrowotna: str = Form(""),
    kwota_skladki_zus_platnika: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Zatwierdzenie JEDNEJ propozycji wpisu (jak CLI `bank propozycje
    zatwierdz`): dla podatku tworzy wpłatę w ewidencji `wplata`, dla przelewu ZUS
    tworzy po wpłacie na każdy rodzaj składki z podziału, dla prowizji zapisuje
    klasyfikację. Puste pola korekt znaczą „weź z propozycji"; okres/rodzaj
    wpłaty nieznane z tytułu są odmawiane z komunikatem, nigdy nie zgadywane."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    if rodzaj_wplaty not in _RODZAJE_WPLAT_FORMULARZ:
        raise HTTPException(
            status_code=400,
            detail="Rodzaj wpłaty: zaliczka_pit, vat, zaliczka_cit, zaliczka_ryczaltu, zaliczka_pit4, zaliczka_pit8ar, doplata_z_zeznania, skladka_zdrowotna, skladki_spoleczne_wlasciciela, skladki_zus_platnika albo odsetki_zaliczek_pit.",
        )
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zatwierdz_propozycje_bankowa(
                kon.cfg,
                kon.conn,
                pozycja,
                kontekst=kon.kontekst(f"strona: zatwierdzenie propozycji wpisu, pozycja wyciągu #{pozycja}"),
                okres=okres or None,
                rodzaj_wplaty=rodzaj_wplaty or None,
                data_wplaty=data_wplaty or None,
                podzial={
                    "skladki_spoleczne_wlasciciela": kwota_skladki_spoleczne,
                    "skladka_zdrowotna": kwota_skladka_zdrowotna,
                    "skladki_zus_platnika": kwota_skladki_zus_platnika,
                },
            )
            if wynik.wplaty:
                # Zdanie z zapisu wpłaty (nkup, korekta CIT-8) idzie w tekście i zostaje na ekranie: przeładowanie by je zgubiło.
                linie = [
                    f"pozycja #{wynik.pozycja_id}: zatwierdzona — "
                    f"{'dowiązano istniejącą wpłatę' if w.dowiazana else 'wpłata'} id={w.wplata_id} "
                    f"({w.rodzaj}, okres {wynik.okres})." + ("" if w.zdanie is None else f" {w.zdanie}")
                    for w in wynik.wplaty
                ]
                return {"tekst": "; ".join(linie), "zostaje_na_ekranie": any(w.zdanie for w in wynik.wplaty)}
            return {"tekst": f"pozycja #{wynik.pozycja_id}: zapisano klasyfikację „{wynik.rodzaj}”."}

        # Odmowa domeny zwalnia token: serwis odmawia przed zapisem (transakcja się
        # wycofuje), a idempotencja decyzji (`bank.propozycja_rozstrzygnieta`) chroni
        # przed podwójną wpłatą. Dzięki temu poprawione pole wysyła się tym samym tokenem.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_propozycja_zatwierdz:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Zatwierdzenie propozycji wpisu", wynik, stan)


@router.post("/bank/propozycja-odrzuc")
def odrzuc_propozycje(
    request: Request,
    pozycja_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Odrzucenie JEDNEJ propozycji (jak CLI `bank propozycje odrzuc`):
    pozycja nie wraca na listę propozycji, dopóki decyzja zostaje w bazie."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.odrzuc_propozycje_bankowa(
                kon.cfg,
                kon.conn,
                pozycja,
                kontekst=kon.kontekst(f"strona: odrzucenie propozycji wpisu, pozycja wyciągu #{pozycja}"),
            )
            return {"tekst": f"pozycja #{pozycja}: propozycja odrzucona — nie wróci na listę."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_propozycja_odrzuc:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Odrzucenie propozycji wpisu", wynik, stan, odswiez_widok=True)


@router.post("/bank/propozycja-cofnij")
def cofnij_decyzje_propozycji(
    request: Request,
    pozycja_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Cofnięcie rozstrzygniętej propozycji (jak CLI `bank propozycje cofnij`):
    pozycja wraca do nierozliczonych. Wpłata utworzona przez zatwierdzenie znika,
    wpłata tylko dowiązana zostaje w ewidencji, odpięta od pozycji."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            zdanie = polecenia.cofnij_decyzje_propozycji_bankowa(
                kon.cfg,
                kon.conn,
                pozycja,
                kontekst=kon.kontekst(f"strona: cofnięcie decyzji o propozycji, pozycja wyciągu #{pozycja}"),
            )
            tekst = f"pozycja #{pozycja}: decyzja cofnięta — pozycja wróciła do nierozliczonych."
            # Zdanie o nkup albo korekcie CIT-8 zostaje na ekranie: przeładowanie widoku zgubiłoby je.
            return {
                "tekst": tekst if zdanie is None else f"{tekst} {zdanie}",
                "zostaje_na_ekranie": zdanie is not None,
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_propozycja_cofnij:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Cofnięcie decyzji o propozycji", wynik, stan)


@router.post("/bank/rozdziel-zakupu")
def rozdziel_zakupu(
    request: Request,
    pozycja_id: str = Form(""),
    przydzialy: str = Form(""),
    mpp: str = Form(""),
    zgoda_na_nadplate: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Rozdział JEDNEGO wydatku z wyciągu na kilka faktur zakupu w złotych (jak CLI `bank rozdziel-zakupu`). Pole
    `przydzialy` to pary `ID:KWOTA` rozdzielone średników. Pole `mpp` to odpowiedź na przelew (`tak`, `nie`, pusta
    znaczy brak odpowiedzi, bez wartości domyślnej). Pole `zgoda_na_nadplate` (`tak`) zgadza się na przydział większy
    niż reszta faktury. Zły kształt to 400 przed zużyciem tokenu."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    podzial: list[tuple[int, str]] = []
    for para in (czesc.strip() for czesc in przydzialy.split(";") if czesc.strip()):
        id_txt, dwukropek, kwota = para.partition(":")
        if not dwukropek or not id_txt.strip().isdigit() or not kwota.strip():
            raise HTTPException(status_code=400, detail="Podaj przydziały jako ID:KWOTA, np. 12:1000,00; 13:230,00.")
        podzial.append((int(id_txt), kwota.strip()))
    if not podzial:
        raise HTTPException(status_code=400, detail="Podaj przynajmniej jeden przydział ID:KWOTA.")
    if mpp.strip() not in ("", "tak", "nie"):
        raise HTTPException(status_code=400, detail="Odpowiedz na pytanie o MPP: tak albo nie.")
    zaplata_mpp = None if mpp.strip() == "" else mpp.strip() == "tak"
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik_rozdzialu = polecenia.rozdziel_zaplate_zakupu(
                kon.cfg,
                kon.conn,
                pozycja,
                przydzialy=podzial,
                kontekst=kon.kontekst(f"strona: rozdział zapłaty zakupu #{pozycja} na faktury zakupu"),
                zaplata_mpp=zaplata_mpp,
                zgoda_na_nadplate=zgoda_na_nadplate.strip() == "tak",
            )
            return _wynik_zapisu(f"Pozycja #{pozycja}: wydatek rozdzielony na {len(podzial)} faktur zakupu.", wynik_rozdzialu.ostrzezenia)

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_rozdziel_zakupu:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Rozdział zapłaty zakupu", wynik, stan)


@router.post("/bank/cofnij-rozdzial-zakupu")
def cofnij_rozdzial_zakupu(
    request: Request,
    pozycja_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Cofnięcie rozdziału wydatku na faktury zakupu (jak CLI `bank cofnij-rozdzial-zakupu`): przydziały znikają, a
    wydatek wraca do przejrzenia. Odmowa (wydatek bez rozdziału) wraca jako wynik operacji, bez zmiany danych."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik_cofniecia = polecenia.cofnij_rozdzial_zakupu(
                kon.cfg,
                kon.conn,
                pozycja,
                kontekst=kon.kontekst(f"strona: cofnięcie rozdziału zakupu, pozycja wyciągu #{pozycja}"),
            )
            return _wynik_zapisu(f"Pozycja #{pozycja}: rozdział zakupu cofnięty, wydatek wraca do przejrzenia.", wynik_cofniecia.ostrzezenia)

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_cofnij_rozdzial_zakupu:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Cofnięcie rozdziału zakupu", wynik, stan)


@router.post("/bank/mpp-rozstrzygnij")
def mpp_rozstrzygnij(
    request: Request,
    pozycja_id: str = Form(""),
    faktura_id: str = Form(""),
    rodzaj: str = Form(""),
    data: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Zapis rozstrzygnięcia zapłaty poza MPP (jak CLI `bank mpp-rozstrzygnij`): koszt skorygowany albo dostawca
    rozliczył VAT. Odmowa wraca jako wynik operacji, bez zmiany danych."""
    from datetime import date

    if not pozycja_id.strip().isdigit() or not faktura_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator zapłaty albo faktury.")
    try:
        dzien = date.fromisoformat(data.strip())
    except ValueError as blad:
        raise HTTPException(status_code=400, detail="Data w formacie RRRR-MM-DD.") from blad
    pozycja = int(pozycja_id)
    faktura = int(faktura_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.zapisz_rozstrzygniecie_mpp(
                kon.cfg,
                kon.conn,
                pozycja,
                faktura,
                rodzaj=rodzaj,
                data=dzien,
                kontekst=kon.kontekst(f"strona: rozstrzygnięcie zapłaty poza MPP, pozycja #{pozycja}, faktura #{faktura}"),
            )
            return _wynik_zapisu(
                f"Zapłata #{pozycja} za fakturę #{faktura}: zapisano rozstrzygnięcie „{rodzaj}”.", []
            )

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_mpp_rozstrzygnij:{pozycja}:{faktura}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Rozstrzygnięcie zapłaty poza MPP", wynik, stan)


@router.post("/bank/mpp-cofnij")
def mpp_cofnij(
    request: Request,
    pozycja_id: str = Form(""),
    faktura_id: str = Form(""),
    rodzaj: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Cofnięcie rozstrzygnięcia zapłaty poza MPP (jak CLI `bank mpp-cofnij`): karta wraca. Odmowa (brak takiego
    rozstrzygnięcia) wraca jako wynik operacji."""
    if not pozycja_id.strip().isdigit() or not faktura_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator zapłaty albo faktury.")
    pozycja = int(pozycja_id)
    faktura = int(faktura_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.cofnij_rozstrzygniecie_mpp(
                kon.cfg,
                kon.conn,
                pozycja,
                faktura,
                rodzaj=rodzaj,
                kontekst=kon.kontekst(f"strona: cofnięcie rozstrzygnięcia zapłaty poza MPP, pozycja #{pozycja}"),
            )
            return _wynik_zapisu(f"Zapłata #{pozycja} za fakturę #{faktura}: cofnięto rozstrzygnięcie „{rodzaj}”.", [])

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_mpp_cofnij:{pozycja}:{faktura}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_akcji(request, "Cofnięcie rozstrzygnięcia zapłaty poza MPP", wynik, stan)


@router.post("/bank/cofnij-brak")
def cofnij_brak(
    request: Request,
    pozycja_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Cofnięcie rozstrzygnięcia „brak dopasowania” (jak CLI `bank cofnij-brak`): pozycja wraca do przejrzenia.
    Odmowa (pozycja bez takiego rozstrzygnięcia) wraca jako wynik operacji, bez zmiany danych."""
    if not pozycja_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator pozycji wyciągu.")
    pozycja = int(pozycja_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.cofnij_brak_dopasowania(
                kon.cfg,
                kon.conn,
                pozycja,
                kontekst=kon.kontekst(f"strona: cofnięcie rozstrzygnięcia „brak dopasowania”, pozycja wyciągu #{pozycja}"),
            )
            return {"tekst": f"Pozycja #{pozycja}: cofnięto „brak dopasowania”, pozycja wraca do przejrzenia."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_cofnij_brak:{pozycja}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Cofnięcie „brak dopasowania”", wynik, stan)


@router.post("/bank/salda-rozstrzygnij")
def rozstrzygnij_salde(
    request: Request,
    wyciag_id: str = Form(""),
    uzasadnienie: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Rozstrzygnięcie AKTUALNEGO rozjazdu łańcucha sald (jak CLI `bank salda
    rozstrzygnij`): decyzja dla pary (wyciąg, poprzednik) z uzasadnieniem. Pozycje
    nie są przepinane; pusty powód odmawia."""
    if not wyciag_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator wyciągu.")
    wyciag = int(wyciag_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.rozstrzygnij_rozjazd_salda_bankowy(
                kon.cfg,
                kon.conn,
                wyciag,
                uzasadnienie=uzasadnienie,
                kontekst=kon.kontekst(f"strona: rozstrzygnięcie rozjazdu sald, wyciąg #{wyciag}"),
            )
            return {"tekst": f"wyciąg #{wyciag}: rozjazd rozstrzygnięty — pozycje nie zostały przepięte."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_salda_rozstrzygnij:{wyciag}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Rozstrzygnięcie rozjazdu sald", wynik, stan, odswiez_widok=True)


@router.post("/bank/regula-dodaj")
def dodaj_regule(
    request: Request,
    wzorzec: str = Form(""),
    rodzaj: str = Form(""),
    etykieta: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Dodanie reguły tytułu (jak CLI `bank regula dodaj`); walidacja
    wzorca/rodzaju i odmowy powtórzonego wzorca idą z `bank.reguly`."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            regula_id = polecenia.dodaj_regule_bankowa(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: dodanie reguły tytułu „{wzorzec}”"),
                wzorzec=wzorzec,
                rodzaj=rodzaj,
                etykieta=etykieta,
            )
            return {"tekst": f"Reguła #{regula_id} dodana."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "bank_regula_dodaj",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Dodanie reguły tytułu", wynik, stan, odswiez_widok=True)


@router.post("/bank/regula-usun")
def usun_regule(
    request: Request,
    regula_id: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Usunięcie reguły tytułu (jak CLI `bank regula usun`); nieznane id
    to odmowa `bank.regula_nieznana`."""
    if not regula_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator reguły.")
    identyfikator = int(regula_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.usun_regule_bankowa(
                kon.cfg,
                kon.conn,
                identyfikator,
                kontekst=kon.kontekst(f"strona: usunięcie reguły tytułu #{identyfikator}"),
            )
            return {"tekst": f"Reguła #{identyfikator} usunięta."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"bank_regula_usun:{identyfikator}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Usunięcie reguły tytułu", wynik, stan, odswiez_widok=True)
