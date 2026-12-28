"""Dokumenty miesiąca (ekran `dokumenty`, krok 1 rozliczenia): bramka kroku 1,
dokumenty leżące bez księgowania i możliwe duplikaty.

Odczyt idzie przez te same adaptery co okno (`pobierz_stan_rozliczenia_
miesiaca`, `pobierz_dokumenty_lezace`, `pobierz_nierozstrzygniete_
duplikaty_okresu`). Cztery akcje są lokalne (bez sieci), każda z
jednorazowym tokenem operacji:

- „Ustaw datę” (`ustaw_date_dokumentu`) i „Powiąż” (`powiaz_dokument_z_
  encja`) — dwa różne stany dokumentu leżącego, jak w oknie (kolumna
  „Stan”): jeden przycisk na dwa stany byłby tym sklejonym komunikatem,
  który rozdzielił;
- „Oznacz jako duplikat” (`oznacz_dokument_duplikatem`) — rozstrzygnięcie
  TRWAŁE, więc z pisemnym potwierdzeniem; „Oznacz jako różne” (`oznacz_
  dokumenty_rozne`) — druga strona tej samej decyzji, bez potwierdzenia
  (jak w oknie).

Strona niczego nie liczy: etykiety stanów i liczby sztuk z adaptera
składa trasa z gotowych pól, szablon dostaje napisy.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response

from pathlib import Path

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import Wynik, uruchom
from eliczydlo.web.ekrany import LIMIT_MT940, Ekran, KontekstEkranu, otworz, sprawdz_potwierdzenie, strona_ekranu
from eliczydlo.web.formaty import ODMOWY_DOMENOWE, kwota_encji, opis_odmowy
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.web.strony import SZABLONY
from eliczydlo.web.wgrywanie import wczytaj_plik
from eliczydlo.web.wynik_operacji import data_iso, liczba_calkowita, odpowiedz_operacji, okres_z_napisu

router = APIRouter()
EKRAN = Ekran(klucz="dokumenty", sciezka="/dokumenty", limity_wgrywania={"/dokumenty/umowa": LIMIT_MT940})

ROZSZERZENIA_UMOWA = frozenset({".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff"})

#: Cztery wartości `encja_typ` dopuszczone przez CHECK migracji 0026
#: (wartość zapisywana, etykieta) — ten sam zestaw i kolejność co okno.
TYPY_ENCJI: tuple[tuple[str, str], ...] = (
    ("faktura_sprzedazy", "Faktura sprzedaży"),
    ("faktura_zakupu", "Faktura zakupu"),
    ("wyciag_bankowy", "Wyciąg bankowy"),
    ("srodek_trwaly", "Środek trwały"),
)
_WARTOSCI_ENCJI = frozenset(w for w, _ in TYPY_ENCJI)

BRAK = "—"


def opis_dokumentu(dokument: Any) -> str:
    """„#id, rodzaj, numer” — ta sama etykieta co `_opis_dokumentu` okna."""
    czesci = [f"#{dokument.id}", dokument.rodzaj]
    if dokument.numer_dokumentu:
        czesci.append(dokument.numer_dokumentu)
    return ", ".join(czesci)


def stan_dokumentu_lezacego(dokument: Any) -> str:
    """Dwa stany jak w oknie: lista jest już przefiltrowana do
    `encja_typ IS NULL`, więc dokument bez daty to „Brak daty”, a z datą
    — „Brak powiązania”."""
    return "Brak daty" if not dokument.data_dokumentu else "Brak powiązania"


def widok_lezacego(dokument: Any) -> dict[str, Any]:
    brak_daty = not dokument.data_dokumentu
    return {
        "id": str(dokument.id),
        "opis": opis_dokumentu(dokument),
        "stan": stan_dokumentu_lezacego(dokument),
        "brak_daty": brak_daty,
        "brak_numeru": not dokument.numer_dokumentu,
        "rodzaj": dokument.rodzaj,
        "numer": dokument.numer_dokumentu or "",
        "nip": dokument.kontrahent_nip or "",
        "data": dokument.data_dokumentu or "brak daty",
        "token_daty": operacje.nowy_token(),
        "token_numeru": operacje.nowy_token(),
        "token_powiazania": operacje.nowy_token(),
    }


def widok_pary(a: Any, b: Any) -> dict[str, Any]:
    return {
        "a_id": str(a.id),
        "b_id": str(b.id),
        "a": opis_dokumentu(a),
        "b": opis_dokumentu(b),
        "kontrahent_numer": f"{a.kontrahent_nip or ''} / {a.numer_dokumentu or ''}",
        "powod": "ten sam numer u tego kontrahenta",
        "fraza": fraza_duplikatu(a.id, b.id),
        "token_duplikatu": operacje.nowy_token(),
        "token_roznych": operacje.nowy_token(),
    }


def fraza_duplikatu(a_id: int, b_id: int) -> str:
    """Fraza pisemnego potwierdzenia budowana z danych pary, nie z formularza."""
    return f"DUPLIKAT {a_id} {b_id}"


@router.get("/dokumenty")
def dokumenty(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        okres = okres_z_napisu(request.query_params.get("okres"), kon.teraz.strftime("%Y-%m"))
        kontekst = kon.kontekst("dokumenty")
        stan = polecenia.pobierz_stan_rozliczenia_miesiaca(kon.cfg, kon.conn, okres, kontekst=kontekst)
        lezace = polecenia.pobierz_dokumenty_lezace(kon.cfg, kon.conn, kontekst=kontekst)
        duplikaty = polecenia.pobierz_nierozstrzygniete_duplikaty_okresu(
            kon.cfg, kon.conn, okres, kontekst=kontekst
        )
        problemy = [
            {
                "priorytet": p.priorytet,
                "numer": p.numer_dokumentu or BRAK,
                "opis": p.opis,
                "dzialanie": f"{p.etykieta_akcji} ({p.cel_nawigacji})",
            }
            for p in stan.kroki[0].problemy
        ]
        widok_stanu = {
            "okres": stan.okres,
            "problemy": problemy,
            "liczba_problemow": str(len(problemy)),
        }
        wiersze_lezace = [widok_lezacego(d) for d in lezace]
        pary = [widok_pary(a, b) for a, b in duplikaty]
        umowy = polecenia.lista_umow(kon.cfg, kon.conn, kontekst=kontekst)
    return strona_ekranu(
        request,
        kon,
        "dokumenty/lista.html",
        {
            "okres": okres,
            "stan": widok_stanu,
            "lezace": wiersze_lezace,
            "pary": pary,
            "typy_encji": TYPY_ENCJI,
            "token_teka": operacje.nowy_token(),
            "token_odwiazania": operacje.nowy_token(),
            "token_umowa": operacje.nowy_token(),
            "umowy": [
                {
                    "id": str(u.id),
                    "rodzaj": u.rodzaj,
                    "nazwa": u.nazwa,
                    "wygasa": u.data_wygasniecia.isoformat() if u.data_wygasniecia else "bezterminowa",
                    "zamknieta": "tak" if u.zamknieta_dnia else "nie",
                }
                for u in umowy
            ],
        },
    )


@router.get("/dokumenty/porownanie")
def porownanie(request: Request, a: str = "", b: str = "") -> Response:
    a_id = liczba_calkowita(a, "a")
    b_id = liczba_calkowita(b, "b")
    with otworz(request, EKRAN) as kon:
        wynik = polecenia.porownaj_duplikat_dokumentow(
            kon.cfg, kon.conn, a_id, b_id, kontekst=kon.kontekst("dokumenty: porównanie duplikatu")
        )
        widok = {
            "a": opis_dokumentu(wynik.dokument_a),
            "b": opis_dokumentu(wynik.dokument_b),
            "zgodne": ", ".join(wynik.zgodne_pola) or "brak",
            "roznice": ", ".join(wynik.roznice) or "brak",
        }
    return strona_ekranu(request, kon, "dokumenty/porownanie.html", {"p": widok, "okres": request.query_params.get("okres", "")})


@router.get("/dokumenty/encje")
def encje_do_powiazania(request: Request, dokument_id: str = Query(""), encja_typ: str = Query("")) -> Response:
    """Lista encji do wyboru w formularzu „Powiąż”, jako fragment wstawiany po wyborze rodzaju. Ta sama usługa co
    CLI `dokumenty encje` i okno. Tylko czyta, więc to GET; zapis robi `POST /dokumenty/powiaz` z wybranym id."""
    identyfikator = liczba_calkowita(dokument_id, "dokument")
    typ = encja_typ.strip()
    if typ not in _WARTOSCI_ENCJI:
        raise HTTPException(status_code=400, detail=f"Nieznany rodzaj encji: {typ!r}.")
    with otworz(request, EKRAN) as kon:
        try:
            lista = polecenia.pobierz_encje_dla_dokumentu(
                kon.cfg,
                kon.conn,
                identyfikator,
                encja_typ=typ,
                kontekst=kon.kontekst(f"strona: lista encji typu {typ} dla dokumentu #{identyfikator}"),
            )
        except ODMOWY_DOMENOWE as blad:
            # Brak dokumentu to odmowa usługi (ValueError), a nie błąd programu: strona pokazuje ją jako 404.
            raise HTTPException(status_code=404, detail=opis_odmowy(blad)) from blad
    return SZABLONY.TemplateResponse(
        request,
        "dokumenty/_encje.html",
        {
            "dokument_id": str(identyfikator),
            "encja_typ": typ,
            "pozycje": [
                {
                    "id": str(encja.encja_id),
                    "opis": ", ".join(
                        czesc
                        for czesc in (
                            f"nr {encja.encja_id}", encja.numer, encja.kontrahent, encja.data,
                            kwota_encji(encja.kwota, encja.waluta),
                        )
                        if czesc
                    ),
                }
                for encja in lista.pozycje
            ],
            "pokazano": str(len(lista.pozycje)),
            "razem": str(lista.razem),
            "ucieta": lista.ucieta,
        },
    )


@router.post("/dokumenty/ustaw-date")
def ustaw_date(
    request: Request,
    token_operacji: str = Form(""),
    dokument_id: str = Form(""),
    data_dokumentu: str = Form(""),
) -> Response:
    identyfikator = liczba_calkowita(dokument_id, "dokument")
    data = data_iso(data_dokumentu, "data dokumentu")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.ustaw_date_dokumentu(
                kon.cfg,
                kon.conn,
                identyfikator,
                data,
                kontekst=kon.kontekst(f"strona: ustawienie daty dokumentu #{identyfikator} na {data}"),
            )
            return {"wynik": f"Data dokumentu #{identyfikator}: {data}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "dokumenty_ustaw_date", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych, ustawia_stan=True,
        )
    return odpowiedz_operacji(request, "Ustawienie daty", wynik, stan)


@router.post("/dokumenty/uzupelnij-numer")
def uzupelnij_numer(
    request: Request,
    token_operacji: str = Form(""),
    dokument_id: str = Form(""),
    numer_dokumentu: str = Form(""),
) -> Response:
    identyfikator = liczba_calkowita(dokument_id, "dokument")
    numer = numer_dokumentu.strip()
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.uzupelnij_numer_dokumentu(
                kon.cfg,
                kon.conn,
                identyfikator,
                numer,
                kontekst=kon.kontekst(f"strona: uzupełnienie numeru dokumentu #{identyfikator}"),
            )
            return {"wynik": f"Numer dokumentu #{identyfikator}: {numer}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "dokumenty_uzupelnij_numer", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych, ustawia_stan=True,
        )
    return odpowiedz_operacji(request, "Uzupełnienie numeru", wynik, stan)


@router.post("/dokumenty/powiaz")
def powiaz(
    request: Request,
    token_operacji: str = Form(""),
    dokument_id: str = Form(""),
    encja_typ: str = Form(""),
    encja_id: str = Form(""),
) -> Response:
    identyfikator = liczba_calkowita(dokument_id, "dokument")
    encja = liczba_calkowita(encja_id, "id encji")
    typ = encja_typ.strip()
    if typ not in _WARTOSCI_ENCJI:
        raise HTTPException(status_code=400, detail=f"Nieznany rodzaj encji: {typ!r}.")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.powiaz_dokument_z_encja(
                kon.cfg,
                kon.conn,
                identyfikator,
                encja_typ=typ,
                encja_id=encja,
                kontekst=kon.kontekst(f"strona: powiązanie dokumentu #{identyfikator} z {typ} id={encja}"),
            )
            return {"wynik": f"Dokument #{identyfikator} powiązany z: {typ}, id {encja}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "dokumenty_powiaz", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Powiązanie dokumentu", wynik, stan)


@router.post("/dokumenty/odwiaz")
def odwiaz(
    request: Request,
    token_operacji: str = Form(""),
    dokument_id: str = Form(""),
) -> Response:
    identyfikator = liczba_calkowita(dokument_id, "dokument")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.odwiaz_dokument_z_encja(
                kon.cfg,
                kon.conn,
                identyfikator,
                kontekst=kon.kontekst(f"strona: odwiązanie dokumentu #{identyfikator}"),
            )
            return {"wynik": f"Dokument #{identyfikator} odwiązany od encji."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "dokumenty_odwiaz", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Odwiązanie dokumentu", wynik, stan)


@router.post("/dokumenty/umowa")
async def dodaj_umowe(
    request: Request,
    plik: UploadFile | None = None,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    nazwa: str = Form(""),
    wygasa: str = Form(""),
    bezterminowa: str = Form(""),
    kontrahent: str = Form(""),
    numer: str = Form(""),
    uwagi: str = Form(""),
) -> Response:
    """Umowa albo polisa z opcjonalnym skanem (limit `LIMIT_MT940`). Ta sama usługa co CLI
    `umowy dodaj` i okno. Skan idzie bajtami przez `dodaj_umowe_z_bajtow`; bez skanu (pole puste, przeglądarka
    wysyła wtedy część z pustą nazwą pliku) idzie `dodaj_umowe` bez pliku. Odmowa usługi zwalnia token, bo nic
    nie zostało zapisane."""
    skan = plik if plik is not None and plik.filename else None
    nazwa_pliku, tresc = (
        await wczytaj_plik(skan, limit=LIMIT_MT940, rozszerzenia=ROZSZERZENIA_UMOWA) if skan is not None else (None, None)
    )
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            kontekst = kon.kontekst(f"strona: umowa {nazwa.strip()}")
            if nazwa_pliku is None or tresc is None:
                wynik = polecenia.dodaj_umowe(
                    kon.cfg,
                    kon.conn,
                    kontekst=kontekst,
                    rodzaj=rodzaj.strip(),
                    nazwa=nazwa.strip(),
                    data_wygasniecia_tekst=wygasa.strip() or None,
                    bezterminowa=bezterminowa == "1",
                    kontrahent=kontrahent.strip() or None,
                    numer=numer.strip() or None,
                    plik=None,
                    uwagi=uwagi.strip() or None,
                )
            else:
                wynik = polecenia.dodaj_umowe_z_bajtow(
                    kon.cfg,
                    kon.conn,
                    kontekst=kontekst,
                    rodzaj=rodzaj.strip(),
                    nazwa=nazwa.strip(),
                    data_wygasniecia_tekst=wygasa.strip() or None,
                    bezterminowa=bezterminowa == "1",
                    nazwa_pliku=nazwa_pliku,
                    zawartosc=tresc,
                    kontrahent=kontrahent.strip() or None,
                    numer=numer.strip() or None,
                    uwagi=uwagi.strip() or None,
                )
            return {"wynik": f"Zapisano umowę nr {wynik.umowa_id}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "dokumenty_umowa", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Umowa", wynik, stan)


@router.post("/dokumenty/umowa/zamknij")
def zamknij_umowe(
    request: Request,
    token_operacji: str = Form(""),
    umowa_id: str = Form(""),
) -> Response:
    """Zamknięcie umowy (odnowiona, wypowiedziana, wygasła): ta sama usługa co `umowy zamknij`."""
    identyfikator = liczba_calkowita(umowa_id, "umowa")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            umowa = polecenia.zamknij_umowe(
                kon.cfg,
                kon.conn,
                identyfikator,
                dzisiaj=kon.teraz.date(),
                kontekst=kon.kontekst(f"strona: zamknięcie umowy nr {identyfikator}"),
            )
            return {"wynik": f"Zamknięto umowę nr {umowa.id} ({umowa.nazwa})."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, f"dokumenty_umowa_zamknij:{identyfikator}", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Zamknięcie umowy", wynik, stan)


@router.post("/dokumenty/oznacz-duplikat")
def oznacz_duplikat(
    request: Request,
    token_operacji: str = Form(""),
    dokument_a: str = Form(""),
    dokument_b: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    a_id = liczba_calkowita(dokument_a, "dokument A")
    b_id = liczba_calkowita(dokument_b, "dokument B")
    sprawdz_potwierdzenie(potwierdzenie, fraza_duplikatu(a_id, b_id))
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.oznacz_dokument_duplikatem(
                kon.cfg,
                kon.conn,
                a_id,
                b_id,
                kontekst=kon.kontekst(f"strona: oznaczenie dokumentów #{a_id}/#{b_id} jako duplikatu"),
            )
            return {"wynik": f"Dokumenty #{a_id} i #{b_id} oznaczone jako duplikat."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "dokumenty_oznacz_duplikat", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Oznaczenie duplikatu", wynik, stan)


@router.post("/dokumenty/oznacz-rozne")
def oznacz_rozne(
    request: Request,
    token_operacji: str = Form(""),
    dokument_a: str = Form(""),
    dokument_b: str = Form(""),
) -> Response:
    a_id = liczba_calkowita(dokument_a, "dokument A")
    b_id = liczba_calkowita(dokument_b, "dokument B")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.oznacz_dokumenty_rozne(
                kon.cfg,
                kon.conn,
                a_id,
                b_id,
                kontekst=kon.kontekst(f"strona: oznaczenie dokumentów #{a_id}/#{b_id} jako różnych"),
            )
            return {"wynik": f"Dokumenty #{a_id} i #{b_id} oznaczone jako różne."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "dokumenty_oznacz_rozne", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Oznaczenie jako różne", wynik, stan)


@router.post("/dokumenty/teka")
def teka(
    request: Request, token_operacji: str = Form(""), okres: str = Query("")
) -> Response:
    """ZIP miesiąca dla księgowej — TA SAMA funkcja co `faktury teka` w
    wierszu poleceń i przycisk okna (`klienci.polecenia.zbuduj_teke_ksiegowa`).
    Okres przychodzi z adresu strony (zakładki miesiąca), nie z pola — ekran
    „Dokumenty miesiąca" nie ma pola okresu. Wynik to lista braków (to, czego
    teka nie zebrała, widać przed pobraniem) i link do ZIP-a z GET `/dokumenty/teka/pobierz`.
    Zbieranie dowodów na dysku, zero decyzji i zero sieci, więc bez kolejki. Zły miesiąc to 400."""
    if not okres.strip():
        raise HTTPException(status_code=400, detail="Podaj okres (RRRR-MM).")
    okres_czysty = okres_z_napisu(okres, "")
    rok, miesiac = int(okres_czysty[:4]), int(okres_czysty[5:7])

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wynik = polecenia.zbuduj_teke_ksiegowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: teka dla księgowej za {okres_czysty}"),
            rok=rok,
            miesiac=miesiac,
        )
        linie = [f"Teka za {okres_czysty}: w ZIP-ie {len(wynik.pliki)} plików."]
        if wynik.braki:
            linie.extend(f"Brak: {brak}" for brak in wynik.braki)
        else:
            linie.append("Lista braków jest pusta.")
        return Wynik(linie=tuple(linie))

    return uruchom(
        request,
        EKRAN,
        operacja="teka_ksiegowa",
        tytul="Teka dla księgowej",
        token=token_operacji,
        wykonaj=wykonaj,
        pobierz=f"/dokumenty/teka/pobierz?okres={okres_czysty}",
        skrot_danych=True,
    )


@router.get("/dokumenty/teka/pobierz")
def teka_pobierz(request: Request, okres: str = Query("")) -> Response:
    """ZIP teki za `okres`, zapisany przez POST `/dokumenty/teka`. Tylko oddaje ten plik: niczego nie buduje
    i nic nie zapisuje, więc nie wymaga tokenu. Brak pliku to 404, nie pusty załącznik."""
    okres_czysty = okres_z_napisu(okres, "")
    with otworz(request, EKRAN) as kon:
        sciezka = kon.cfg.sciezka("eksport") / f"teka-ksiegowa-{okres_czysty}.zip"
        if not sciezka.is_file():
            raise HTTPException(
                status_code=404, detail="Tekę za ten miesiąc trzeba najpierw zbudować przyciskiem „Zbuduj tekę”."
            )
        return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))
