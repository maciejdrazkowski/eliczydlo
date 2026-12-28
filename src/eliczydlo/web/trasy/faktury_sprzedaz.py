"""Faktury sprzedaży (ekran `faktury_sprzedaz`): lista roku, szczegóły z
akcjami księgowymi, PDF i przerwane wysyłki do KSeF.

Lista pochodzi z `klienci.polecenia.pobierz_faktury_sprzedazy` —
ten sam adapter co okno; WYBÓR toru (KPiR albo księgi handlowe liczące braki
księgowania) robi adapter, strona go tylko woła. Kreator wystawienia
faktury (trzy kroki: formularz, podsumowanie, wysłanie) jest niżej w tym
samym pliku; pola żądania układa `web.formularz_faktury`.

- „Dokończ księgowanie” (`dokoncz_ksiegowanie`) jest lokalne. Tor ksiąg
  handlowych zakłada rozrachunek z odbiorcą, więc wymaga terminu płatności
  z formularza, bez wartości domyślnej (reguła 5); tor KPiR terminu nie ma
  gdzie zapisać i formularz go nie pokazuje.
- „Zadekretuj” (`zadekretuj_fakture_sprzedazy`) to tor ksiąg handlowych:
  konto przychodu i termin z formularza.
- „Przerwane wysyłki”: próba wysyłki bez zakończenia blokuje fakturę, bo
  program nie wie, czy dokument doszedł do KSeF. „Zapytaj KSeF”
  (`rozstrzygnij_probe_ksef`) wymaga sieci, więc idzie WYŁĄCZNIE przez
  kolejkę workera (rodzaj `ksef_rozstrzygnij_probe`; środowisko bierze
  usługa z wiersza próby, nie z sesji). „Zapisz stan z aplikacji KSeF”
  (`rozstrzygnij_probe_ksef_recznie`) jest lokalne i nieodwracalne: z
  pisemnym potwierdzeniem, obowiązkowym uzasadnieniem i numerem KSeF
  przy „doszła”.
- PDF to GET z `pobieranie.odpowiedz_plikiem`; ścieżka z listy adaptera.
- Kreator: (1) `GET /faktury-sprzedaz/nowa` — formularz, z jawnym
  wznowieniem przerwanego szkicu (`pobierz_szkic_do_wznowienia`);
  (2) `POST .../nowa/podsumowanie` — `podsumuj_fakture_z_formularza`
  (sumy z modelu faktury, P_18A, ostrzeżenie art. 9a), bez rezerwacji
  numeru i bez zapisu; (3) `POST .../nowa/wystaw` — pisemne potwierdzenie
  (`WYSLIJ <ŚRODOWISKO> <NIP>`), zaznaczone potwierdzenie art. 9a, gdy
  dotyczy, i ZLECENIE `faktura_wystaw` workerowi. Wysyłka do KSeF idzie
  wyłącznie przez kolejkę; środowisko bierze trasa z sesji, nie z
  formularza. Walidacja formularza (pola, daty, liczby) jest w
  `klienci.formularze_faktury` i wychodzi w kroku 2 i 3, PRZED kolejką.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from uuid import uuid4
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import Response
from markupsafe import Markup

from eliczydlo.bledy import (
    BladFormularzaFakturyError,
    FakturyError,
    KolejkaError,
)
from eliczydlo.faktury.model import (
    STAWKI_DOPUSZCZONE,
    dzien_powstania_kursu_pit,
    dzien_powstania_kursu_vat,
)
from eliczydlo.faktury.widok import pozycje_zal15
from eliczydlo.klienci import polecenia
from eliczydlo.klienci.formularze_faktury import data_sprzedazy_z_formularza
from eliczydlo.ksef.proba import dostala_duplikat
from eliczydlo.oss.sprzedaz import STATUSY_WYSTAWIONE
from eliczydlo.rejestr_vat.model import OPISY_GTU
from eliczydlo.uslugi import kolejka
from eliczydlo.uslugi.ksef import opis_ksiegi_po_doszlej
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom
from eliczydlo.web.ekrany import (

    Ekran,
    Kolumna,
    KontekstEkranu,
    dostepny,
    lata_do_wyboru,
    otworz,
    rok_z_napisu,
    sprawdz_potwierdzenie,
    strona_ekranu,
)
from eliczydlo.web.ekrany_gui import TOR_KSIEGI_HANDLOWE
from eliczydlo.web.komponenty import (

    dzien_z_formularza,
    miesiac_z_zapytania,
    nr_ksef_html,
    numer_z_formularza,
    plakietka_ksiegowania,
    plakietka_statusu_sprzedazy,
    w_miesiacu,
    zakladki_miesiecy,
)
from eliczydlo.web.formularz_faktury import (
    ETYKIETY_RODZAJOW_ID,
    zastepowane_do_wyboru,
    ETYKIETY_RODZAJOW_OSS,
    etykieta_stawki,
    stawki_raportu_kasy_do_wyboru,
    stawki_vat_do_wyboru,
    ETYKIETY_TRYBOW,
    TRYBY_VAT,
    FormularzFaktury,
    formularz_faktury,
)
from eliczydlo.web.formaty import ODMOWY_DOMENOWE, WALUTA, kwota, opis_odmowy, oznaczenie_waluty, tekst
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.web.srodowisko_ksef import srodowisko_ksef
from eliczydlo.web.strony import SZABLONY
from eliczydlo.web.trasy.zadania import fragment_zadania
from eliczydlo.web.wynik_operacji import data_iso, liczba_calkowita, odpowiedz_operacji, tak_nie
from eliczydlo.web.wynik_strony import widok_wyniku

router = APIRouter()
EKRAN = Ekran(
    klucz="faktury_sprzedaz",
    sciezka="/faktury-sprzedaz",
    pokrywa=(
        "kreator_faktury",
        "dialogi_faktury",
        "dialogi_plany_faktur",
        "dialogi_ksef",
        "dialogi_proby_ksef",
        "dialogi_wezwanie",
        "dialogi_vat_kasowy",
    ),
)

KOLUMNY = (
    Kolumna("numer", "Numer"),
    Kolumna("data", "Data wystawienia"),
    Kolumna("kontrahent", "Kontrahent"),
    Kolumna("nip", "NIP"),
    Kolumna("brutto", "Brutto", liczba=True),
    Kolumna("status", "Status"),
    Kolumna("nr_ksef", "Nr KSeF"),
    Kolumna("ksiegi", "Księgi"),
)


def widok_wiersza(w: Any, rok: str) -> dict[str, Any]:
    """Wiersz listy jak w modelu okna (`gui/model_faktur.py`); numer jest
    odnośnikiem do szczegółów (tekst komórki bez zmian)."""
    return {
        "numer": Markup('<a href="/faktury-sprzedaz/{}?rok={}">{}</a>').format(w.id, rok, w.numer),
        "data": tekst(w.data_wystawienia),
        "kontrahent": tekst(w.nabywca_nazwa),
        "nip": tekst(w.nabywca_nip),
        "brutto": kwota(w.brutto, oznaczenie_waluty(w.waluta)),
        "status": plakietka_statusu_sprzedazy(w.status, w.status_opis),
        "nr_ksef": nr_ksef_html(w.nr_ksef) if w.nr_ksef else tekst(w.nr_ksef),
        "ksiegi": plakietka_ksiegowania(w.braki_ksiegowania),
    }


def _wiersz_faktury(kon: Any, faktura_id: int, rok: int | None = None) -> Any:
    """Wiersz faktury z adaptera (lista roku); 404, gdy jej nie ma."""
    lata = [rok] if rok is not None else [kon.rok_biezacy - i for i in range(5)]
    for r in lata:
        for w in polecenia.pobierz_faktury_sprzedazy(
            kon.cfg, kon.conn, r, kontekst=kon.kontekst(f"faktura sprzedaży {faktura_id}")
        ):
            if w.id == faktura_id:
                return w
    raise HTTPException(status_code=404, detail="Nie ma takiej faktury sprzedaży.")


def _rok_z_zapytania(request: Request, domyslny: int) -> int | None:
    napis = request.query_params.get("rok")
    return rok_z_napisu(napis, domyslny) if napis else None


@router.get(EKRAN.sciezka)
def faktury_sprzedaz(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(request.query_params.get("rok"), kon.rok_biezacy)
        miesiac = miesiac_z_zapytania(request.query_params.get("miesiac"))
        wiersze = polecenia.pobierz_faktury_sprzedazy(
            kon.cfg, kon.conn, rok, kontekst=kon.kontekst("faktury sprzedaży")
        )
        proby = polecenia.pobierz_otwarte_proby_ksef(kon.cfg, kon.conn, kontekst=kon.kontekst("przerwane wysyłki KSeF"))
        plany = polecenia.pobierz_plany_faktur(kon.cfg, kon.conn, kontekst=kon.kontekst("plany faktur do zatwierdzenia"))
        zaplaty = polecenia.lista_zaplat_kasowych(kon.cfg, kon.conn, kontekst=kon.kontekst("zapłaty kasowe"))
        widok = [widok_wiersza(w, str(rok)) for w in wiersze if w_miesiacu(w.data_wystawienia, miesiac)]
        zakladki = zakladki_miesiecy([w.data_wystawienia for w in wiersze], EKRAN.sciezka, str(rok), miesiac)
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
    return strona_ekranu(
        request,
        kon,
        "faktury/sprzedaz.html",
        {
            "rok": str(rok),
            "lata": lata_do_wyboru(kon.rok_biezacy, rok),
            "kolumny": KOLUMNY,
            "wiersze": widok,
            "zakladki_miesiecy": zakladki,
            "pusty": "Brak faktur sprzedaży w tym miesiącu." if miesiac else "Brak faktur sprzedaży w tym roku.",
            "liczba": str(len(wiersze)),
            "liczba_prob": str(len(proby)),
            "liczba_planow": str(len(plany)),
            "stawki_vat": stawki_vat_do_wyboru(kon.teraz.date()),
            "stawki_raportu_kasy": stawki_raportu_kasy_do_wyboru(kon.teraz.date()),
            "token_raport_kasy": operacje.nowy_token(),
            "token_usun_raport_kasy": operacje.nowy_token(),
            "token_storno_raportu_kasy": operacje.nowy_token(),
            "token_zaplata_kasowa": operacje.nowy_token(),
            "zaplaty": [
                {
                    "rodzaj": z.rodzaj,
                    "rodzaj_opis": {"sprzedaz": "sprzedaż", "zakup": "zakup", "bez_rachunku": "zakup, gotówka"}[z.rodzaj],
                    "id": str(z.id),
                    "data": z.data_zaplaty,
                    "kwota": kwota(z.kwota_brutto),
                    "faktura": z.numer_faktury,
                    "fraza": f"COFNIJ {z.rodzaj} {z.id}",
                    "token": operacje.nowy_token(),
                }
                for z in zaplaty
            ],
            "token_dosylka": operacje.nowy_token(),
            "srodowisko": srodowisko.upper(),
            "fraza_dosylki": fraza_wysylki(srodowisko, kon.cfg.firma_nip),
        },
    )


@router.post("/faktury-sprzedaz/dosylka")
def dosylka_offline(
    request: Request,
    token_operacji: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Dosłanie do KSeF wszystkich faktur offline czekających na dosyłkę. To wysyłka
    sieciowa, więc idzie ZLECENIEM workerowi (rodzaj `ksef_dosylka`). Środowisko bierze
    trasa z sesji, a potwierdzenie sprawdza PRZED kolejką: odmowa nic nie zleca."""
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
        sprawdz_potwierdzenie(potwierdzenie, fraza_wysylki(srodowisko, kon.cfg.firma_nip))
        # Skutek w KSeF: bez skrótu danych. Token idzie do kolejki (UNIQUE token_operacji), więc ten sam token
        # z innymi danymi to konflikt, a nie drugie zlecenie wysyłki.
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "ksef_dosylka",
                {"srodowisko": srodowisko},
                kontekst=kon.kontekst(f"strona: dosłanie faktur offline do KSeF ({srodowisko})"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    # Zakończona dosyłka oddaje nowy token: kolejne kliknięcie na tej stronie zleca nową dosyłkę,
    # a nie pokazuje tę, która już się skończyła (parametry są te same, więc kolejka oddałaby ją).
    return fragment_zadania(request, zadanie, odnow_token="tok-dosylka")


@router.post("/faktury-sprzedaz/raport-kasy")
def dodaj_raport_kasy(
    request: Request,
    token_operacji: str = Form(""),
    data_raportu: str = Form(""),
    brutto: str = Form(""),
    stawka: str = Form(""),
    potwierdz_druga_kase: str = Form(""),
) -> Response:
    """Raport dobowy z kasy (RO): ta sama funkcja co `rejestr-vat raport-kasy` i okno (reguła 4).
    Pola idą jako napisy; pusty wybór zostaje pusty, a usługa odmawia zamiast zgadywać (reguła 5).
    `potwierdz_druga_kase` to zaznaczenie „to druga kasa z tą samą kwotą”; bez niego powtórka odmawia."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zapisz_raport_kasy(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: raport kasy (RO)"),
                data_raportu=data_raportu.strip(),
                brutto=brutto,
                stawka=stawka.strip(),
                potwierdz_druga_kase=potwierdz_druga_kase.strip() == "tak",
            )
            return {"wynik": wynik.opis}

        # Odmowa domeny przed zapisem zwalnia token: poprawiony formularz tym samym tokenem ma się wykonać.
        wynik, stan = operacje.jednorazowo(
            kon.ust, "raport_kasy", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Raport kasy (RO)", wynik, stan)


@router.post("/faktury-sprzedaz/raport-kasy/usun")
def usun_raport_kasy(
    request: Request,
    token_operacji: str = Form(""),
    numer: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Usunięcie błędnego raportu kasy (RO): ta sama funkcja co `rejestr-vat raport-kasy-usun` i okno.
    Numer trzeba wpisać ponownie jako potwierdzenie; zgodność sprawdza się PRZED usunięciem."""
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, numer.strip())

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.usun_raport_kasy(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: usunięcie raportu kasy (RO)"),
                dowod=numer.strip(),
            )
            return {"wynik": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "raport_kasy_usun", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(
        request, "Usunięcie raportu kasy (RO)", wynik, stan
    )


@router.post("/faktury-sprzedaz/raport-kasy/storno")
def storno_raportu_kasy(
    request: Request,
    token_operacji: str = Form(""),
    numer: str = Form(""),
    data_storna: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Storno błędnego raportu kasy (RO), także z zamkniętego miesiąca: ta sama funkcja co
    `rejestr-vat raport-kasy-storno` i okno. Numer trzeba wpisać ponownie jako potwierdzenie; zgodność
    sprawdza się PRZED zapisem. Data storna idzie jako napis, a usługa odmawia złej daty."""
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, numer.strip())

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.storno_raportu_kasy(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: storno raportu kasy (RO)"),
                dowod=numer.strip(),
                data_storna=data_storna.strip(),
            )
            return {"wynik": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "raport_kasy_storno", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(
        request, "Storno raportu kasy (RO)", wynik, stan
    )


@router.post("/faktury-sprzedaz/zaplata-kasowa")
def zaplata_kasowa(
    request: Request,
    token_operacji: str = Form(""),
    faktura_id: str = Form(""),
    data_zaplaty: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    """Zapłata spoza wyciągu za fakurę na metodzie kasowej (art. 21 ust. 1 ustawy o VAT): ta sama funkcja co
    `podatki vat-kasowy zaplata` i okno (reguła 4). Pola idą jako napisy; pusty albo zły wybór to odmowa usługi."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.zaplac_fakture_kasowo(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: zapłata na metodzie kasowej"),
                faktura_id=numer_z_formularza(faktura_id, "Faktura"),
                data_zaplaty=dzien_z_formularza(data_zaplaty, "Dzień zapłaty"),
                kwota=kwota,
            )
            return {"wynik": "Zapisano zapłatę spoza wyciągu. Dowód: wpis w dzienniku zdarzeń."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "sprzedaz_zaplata_kasowa", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(
        request, "Zapłata na metodzie kasowej", wynik, stan
    )


@router.post("/faktury-sprzedaz/zaplata-kasowa/cofnij")
def cofnij_zaplate_kasowa(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    zaplata_id: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Cofnięcie błędnie wpisanej zapłaty kasowej (sprzedaż albo zakup): ta sama funkcja co
    `podatki vat-kasowy cofnij` i okno. Fraza `COFNIJ <rodzaj> <nr>` budowana po stronie serwera. Odmowa
    przed zapisem zwalnia token, więc poprawione potwierdzenie wykonuje się tym samym tokenem."""
    operacje.sprawdz_token(token_operacji)
    if rodzaj not in ("sprzedaz", "zakup", "bez_rachunku"):
        raise HTTPException(status_code=400, detail="Rodzaj zapłaty: sprzedaż, zakup albo bez_rachunku.")
    nr = numer_z_formularza(zaplata_id, "Numer zapłaty")
    sprawdz_potwierdzenie(potwierdzenie, f"COFNIJ {rodzaj} {nr}")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            usunieta = polecenia.cofnij_zaplate_kasowa(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: cofnięcie zapłaty kasowej"),
                rodzaj=rodzaj,
                zaplata_id=nr,
            )
            return {
                "wynik": f"Usunięto zapłatę {usunieta.kwota_brutto} zł z {usunieta.data_zaplaty} za fakturę "
                f"{usunieta.numer_faktury}. Ślad zostaje w dzienniku zdarzeń."
                + (f" {usunieta.uwaga}" if usunieta.uwaga else "")
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust, "sprzedaz_zaplata_kasowa_cofnij", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(
        request, "Cofnięcie zapłaty kasowej", wynik, stan
    )


@router.get("/faktury-sprzedaz/proby")
def przerwane_wysylki(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        proby = polecenia.pobierz_otwarte_proby_ksef(kon.cfg, kon.conn, kontekst=kon.kontekst("przerwane wysyłki KSeF"))
        widok = [
            {
                "id": str(p["proba_id"]),
                "faktura": f"{p['numer']} (status: {p['status_faktury']})",
                "numer": p["numer"],
                "srodowisko": p["srodowisko"],
                "rozpoczeto": p["rozpoczeto_ts"],
                "szczegoly": p["szczegoly"] or "",
                "token_zapytaj": operacje.nowy_token(),
                "token_zapisz": operacje.nowy_token(),
                "fraza": fraza_stanu_recznego(p["numer"]),
                "duplikat": dostala_duplikat(p),
                "token_zajety": operacje.nowy_token(),
                "fraza_zajety": fraza_numeru_zajetego(p["numer"]),
            }
            for p in proby
        ]
    return strona_ekranu(request, kon, "faktury/proby.html", {"proby": widok})


def fraza_stanu_recznego(numer: str) -> str:
    """Pisemne potwierdzenie zapisu stanu z aplikacji KSeF (budowane z
    numeru faktury po stronie serwera, nie z formularza)."""
    return f"ZAPISZ STAN {numer}"


def fraza_numeru_zajetego(numer: str) -> str:
    """Pisemne potwierdzenie odrzucenia numeru zajętego przez inny dokument (z numeru faktury po stronie serwera)."""
    return f"ODRZUĆ NUMER {numer}"


def _proba(kon: Any, proba_id: int) -> Any | None:
    """Otwarta próba o tym id albo `None` (nie ma jej albo została już
    rozstrzygnięta). Powtórzony POST z tym samym tokenem trafia tu po
    rozstrzygnięciu próby i ma dostać wynik pierwszego, a nie 404."""
    for p in polecenia.pobierz_otwarte_proby_ksef(kon.cfg, kon.conn, kontekst=kon.kontekst("próba wysyłki KSeF")):
        if p["proba_id"] == proba_id:
            return p
    return None


_BRAK_PROBY = "Nie ma takiej otwartej próby wysyłki (może została już rozstrzygnięta)."


@router.post("/faktury-sprzedaz/proby/{proba_id}/zapytaj")
def zapytaj_ksef(request: Request, proba_id: int, token_operacji: str = Form("")) -> Response:
    """Pytanie do KSeF o stan przerwanej wysyłki — wyłącznie przez worker."""
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        proba = _proba(kon, proba_id)
        if proba is None:
            istniejace = kolejka.stan(kon.conn, token)
            if istniejace is None:
                raise HTTPException(status_code=404, detail=_BRAK_PROBY)
            return fragment_zadania(request, istniejace)
        # Skutek w KSeF (zapytanie o przerwaną wysyłkę): bez skrótu danych. Token w kolejce (UNIQUE token_operacji)
        # nie pozwala na drugie zlecenie z innymi danymi.
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "ksef_rozstrzygnij_probe",
                {"proba_id": proba_id},
                kontekst=kon.kontekst(f"strona: zapytanie KSeF o przerwaną wysyłkę faktury {proba['numer']}"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


@router.post("/faktury-sprzedaz/kurs-nbp")
async def pobierz_kurs_nbp(
    request: Request,
    token_kurs_nbp: str = Form(""),
    rodzaj: str = Form(""),
    waluta: str = Form(""),
    data_wystawienia: str = Form(""),
    data_sprzedazy: str = Form(""),
    usluga_budowlana: str = Form("nie"),
    usluga_art19a_5pkt4: str = Form("nie"),
    usluga_okresowa: str = Form("nie"),
    nabywca_rodzaj_id: str = Form(""),
    termin: str = Form(""),
    poz_id: list[str] = Form([]),
) -> Response:
    """Kurs NBP do kursu VAT albo KPiR: ZLECENIE workerowi (strona nie ma sieci).
    Dzień szukania wyznacza domena, tak samo jak w oknie: `dzien_powstania_kursu_vat`
    dla VAT (art. 31a ust. 1 i 2 ustawy o VAT) i `dzien_powstania_kursu_pit` dla KPiR
    (art. 11a ust. 1 ustawy o PIT). Usługa budowlana przesuwa obowiązek na datę
    wystawienia, a WDT (stawka 0 WDT na pozycji) ma własną regułę z art. 20 ust. 1.
    Wynik to propozycja do RĘCZNEGO przepisania w polach kursu: trasa nie dotyka pól
    formularza."""
    token = operacje.sprawdz_token(token_kurs_nbp)
    kod = waluta.strip().upper()
    if not kod or kod == "PLN":
        return fragment_zadania(
            request, None, blad="Faktura w PLN nie ma kursu NBP. Podaj walutę, np. EUR.", status=400
        )
    if rodzaj not in ("vat", "pit"):
        return fragment_zadania(request, None, blad="Nieznany rodzaj kursu.", status=400)
    try:
        wystawienie = date.fromisoformat(data_wystawienia.strip())
        sprzedaz = data_sprzedazy_z_formularza(
            data_sprzedazy, wystawienie, okresowa=usluga_okresowa == "tak"
        )
    except BladFormularzaFakturyError as blad:
        return fragment_zadania(request, None, blad=str(blad), status=400)
    except ValueError:
        return fragment_zadania(
            request,
            None,
            blad="Podaj datę wystawienia, żeby wyznaczyć dzień kursu.",
            status=400,
        )
    if usluga_budowlana not in ("tak", "nie"):
        return fragment_zadania(
            request, None, blad="Pole „usługa budowlana” ma wartość tak albo nie.", status=400
        )
    if usluga_art19a_5pkt4 not in ("tak", "nie") or usluga_okresowa not in ("tak", "nie"):
        return fragment_zadania(
            request, None, blad="Pola usług mają wartość tak albo nie.", status=400
        )
    termin_dnia: date | None = None
    if termin.strip():
        try:
            termin_dnia = date.fromisoformat(termin.strip())
        except ValueError:
            return fragment_zadania(
                request, None, blad="Termin płatności ma format RRRR-MM-DD.", status=400
            )
    if usluga_art19a_5pkt4 == "tak" and termin_dnia is None:
        return fragment_zadania(
            request,
            None,
            blad="Usługa z art. 19a ust. 5 pkt 4 wymaga terminu płatności: od niego zależy obowiązek VAT.",
            status=400,
        )
    # Przełączniki stawek są per wiersz (`stawka_<id>`, wiersz niesie `poz_id`), tak jak w zależności
    # formularza. Listy `poz_stawka_vat` formularz kreatora nie wysyła, więc czytanie jej dawało zawsze brak WDT.
    pola = await request.form()
    poz_stawka_vat = [str(pola.get(f"stawka_{i}", "")) for i in poz_id]
    if rodzaj == "vat":
        # Kurs VAT zależy od rodzaju nabywcy (art. 106b ust. 1 w zw. z art. 19a ust. 5 pkt 3 lit. a): bez wyboru
        # program nie wie, czy usługa budowlana dla tego nabywcy przesuwa dzień kursu.
        if nabywca_rodzaj_id.strip() not in ETYKIETY_RODZAJOW_ID:
            return fragment_zadania(
                request,
                None,
                blad="Wybierz rodzaj identyfikatora nabywcy, od niego zależy dzień kursu VAT.",
                status=400,
            )
        dzien = dzien_powstania_kursu_vat(
            sprzedaz,
            wystawienie,
            usluga_budowlana=usluga_budowlana == "tak",
            nabywca_rodzaj_id=nabywca_rodzaj_id.strip(),
            wdt="0 WDT" in poz_stawka_vat,
            usluga_art19a_5pkt4=usluga_art19a_5pkt4 == "tak",
            termin_platnosci=termin_dnia,
        )
    else:
        dzien = dzien_powstania_kursu_pit(sprzedaz, wystawienie, okresowa=usluga_okresowa == "tak")
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "kurs_nbp_pobierz",
                {"waluta": kod, "na_dzien": dzien.isoformat()},
                kontekst=kon.kontekst(
                    f"strona: pobranie kursu NBP ({rodzaj}) dla {kod} z dnia {dzien.isoformat()}"
                ),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


@router.post("/faktury-sprzedaz/proby/{proba_id}/zapisz")
def zapisz_stan_recznie(
    request: Request,
    proba_id: int,
    token_operacji: str = Form(""),
    stan: str = Form(""),
    nr_ksef: str = Form(""),
    uzasadnienie: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    if stan not in ("doszla", "nie_doszla"):
        raise HTTPException(status_code=400, detail="Wybierz, czy faktura doszła do KSeF, czy nie.")
    uzasadnienie = uzasadnienie.strip()
    if not uzasadnienie:
        raise HTTPException(
            status_code=400, detail="Uzasadnienie jest obowiązkowe — puste pole oznacza odmowę zapisu."
        )
    numer_ksef = nr_ksef.strip() or None
    if stan == "doszla" and numer_ksef is None:
        raise HTTPException(
            status_code=400,
            detail="Uznanie faktury za doszłą wymaga numeru KSeF widocznego w aplikacji KSeF.",
        )
    with otworz(request, EKRAN) as kon:
        proba = _proba(kon, proba_id)
        if proba is not None:
            sprawdz_potwierdzenie(potwierdzenie, fraza_stanu_recznego(proba["numer"]))

        def wykonaj() -> dict[str, Any]:
            if proba is None:
                raise LookupError(_BRAK_PROBY)
            wynik = polecenia.rozstrzygnij_probe_ksef_recznie(
                kon.cfg,
                kon.conn,
                proba_id,
                kontekst=kon.kontekst(f"strona: ręczne rozstrzygnięcie przerwanej wysyłki faktury {proba['numer']}"),
                doszla=stan == "doszla",
                uzasadnienie=uzasadnienie,
                nr_ksef=numer_ksef,
            )
            zdanie = (
                f"Zapisano: faktura {proba['numer']} "
                + ("DOSZŁA do KSeF" if stan == "doszla" else "NIE DOSZŁA do KSeF")
                + ". Próba zamknięta."
            )
            opis_ksiegi = opis_ksiegi_po_doszlej(wynik.kpir) if stan == "doszla" else ""
            if opis_ksiegi:
                zdanie += " " + opis_ksiegi
            ostrzezenia = list(wynik.rozstrzygniecie.ostrzezenia_bezpieczenstwa)
            if ostrzezenia:
                zdanie += " OSTRZEŻENIE o sekretach: " + "; ".join(ostrzezenia)
            if wynik.wizualizacja.powod_odmowy:
                zdanie += f" UWAGA — PDF NIE ZOSTAŁ ODŚWIEŻONY: {wynik.wizualizacja.powod_odmowy}"
            return {"wynik": zdanie}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, "ksef_zapisz_stan_recznie", token_operacji, wykonaj, skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Zapis stanu z aplikacji KSeF", wynik, stan_operacji)


@router.post("/faktury-sprzedaz/proby/{proba_id}/numer-zajety")
def odrzuc_numer_zajety(
    request: Request,
    proba_id: int,
    token_operacji: str = Form(""),
    uzasadnienie: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Próba odrzucona kodem 440: pod numerem faktury jest w KSeF inny dokument. Ta sama funkcja co
    `ksef odrzuc-numer-zajety`; faktura staje się odrzucona i zastępczą wystawia się zwykłą drogą."""
    uzasadnienie = uzasadnienie.strip()
    if not uzasadnienie:
        raise HTTPException(
            status_code=400, detail="Uzasadnienie jest obowiązkowe — puste pole oznacza odmowę zapisu."
        )
    with otworz(request, EKRAN) as kon:
        proba = _proba(kon, proba_id)
        if proba is not None:
            sprawdz_potwierdzenie(potwierdzenie, fraza_numeru_zajetego(proba["numer"]))

        def wykonaj() -> dict[str, Any]:
            if proba is None:
                raise LookupError(_BRAK_PROBY)
            wynik = polecenia.odrzuc_numer_zajety(
                kon.cfg,
                kon.conn,
                proba_id,
                kontekst=kon.kontekst(f"strona: numer zajęty przez inny dokument, faktura {proba['numer']}"),
                uzasadnienie=uzasadnienie,
            )
            return {
                "wynik": (
                    f"Zapisano: faktura {wynik.numer} odrzucona, bo numer jest zajęty przez inny dokument w KSeF. "
                    "Wystaw fakturę zastępczą z nowym numerem."
                )
            }

        # Zapis jest lokalny i idzie w jednej transakcji, a każda odmowa pada przed jej zatwierdzeniem. Odmowa zależy od
        # stanu próby, który może się zmienić (dosyłka dostaje 440), więc to samo wysłanie ma się wtedy wykonać.
        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, "ksef_odrzuc_numer_zajety", token_operacji, wykonaj, skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return odpowiedz_operacji(request, "Odrzucenie numeru zajętego", wynik, stan_operacji)


# --- plany faktur do zatwierdzenia ------------------------------------------


def _zrodlo_planu(plan: Any) -> str:
    if plan.zrodlo == "cykliczna":
        return f"cykliczna (szablon nr {plan.szablon_id}, termin {plan.termin})"
    return f"podobna z {plan.numer_zrodlowy}"


def _kurs_widoku(pola: dict[str, Any]) -> str:
    """Kurs VAT faktury w walucie obcej z tabelą i dniem publikacji; dla PLN kurs nie dotyczy."""
    if oznaczenie_waluty(pola.get("waluta")) == WALUTA:
        return "nie dotyczy (PLN)"
    return (
        f"{pola.get('kurs_vat') or 'brak'}, tabela {pola.get('tabela_vat') or 'brak'}, "
        f"publikacja {pola.get('data_publikacji_vat') or 'brak'}"
    )


def _widok_planu(kon: Any, podglad: Any) -> dict[str, Any]:
    """Wiersz sekcji planów: treść do podglądu i fraza potwierdzenia
    budowane po stronie serwera, nigdy z formularza."""
    plan = podglad.plan
    waluta = oznaczenie_waluty(plan.pola.get("waluta"))
    srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
    return {
        "id": str(plan.id),
        "zrodlo": _zrodlo_planu(plan),
        "nabywca": f"{plan.pola['nabywca_nazwa']} (NIP {plan.nabywca_nip})",
        "jst": podglad.jst.opis(),
        "gv": podglad.gv.opis(),
        "data_wystawienia": plan.pola["data_wystawienia"],
        "data_sprzedazy": plan.pola["data_sprzedazy"],
        "termin": (
            "faktura bez terminu płatności"
            if plan.termin_platnosci_dni is None
            else f"{plan.termin_platnosci_dni} dni od daty wystawienia"
        ),
        "gtu": plan.gtu or "brak",
        "tp": "tak" if plan.tp else "nie",
        "budowlana": "tak" if plan.usluga_budowlana else "nie",
        "art19a": "tak" if plan.pola.get("usluga_art19a_5pkt4") else "nie",
        "art19a34": "tak" if plan.pola.get("usluga_art19a_ust3_4") else "nie",
        "okresowa": "tak" if plan.pola.get("usluga_okresowa") else "nie",
        "suma": (
            f"netto {kwota(podglad.netto, waluta)}, VAT {kwota(podglad.vat, waluta)}, "
            f"brutto {kwota(podglad.brutto, waluta)}"
        ),
        "pozycje": [
            {
                "numer": str(numer),
                "nazwa": w["nazwa"],
                "ilosc": w["ilosc"],
                "jm": w["jm"],
                "cena": w["cena_netto"],
                "stawka": w["stawka_vat"],
                "zalacznik": "tak" if w["zalacznik_15"] else "nie",
            }
            for numer, w in enumerate(plan.pozycje, start=1)
        ],
        "srodowisko": srodowisko.upper(),
        "fraza": fraza_wysylki(srodowisko, plan.nabywca_nip),
        "ostrzezenie_9a": podglad.ostrzezenie_9a or "",
        "status": plan.status,
        "token_wystaw": operacje.nowy_token(),
        "token_wznow": operacje.nowy_token(),
        "token_odrzuc": operacje.nowy_token(),
    }


def _zalegle_na_stronie(kon: Any, do_dnia: date) -> tuple[list[dict[str, str]], str]:
    """Zaległe terminy szablonów do dnia: ostrzeżenie przed zapisem planów
    cyklicznych, ten sam adapter co okno. Odmowa adaptera (na spółce planów
    faktur nie ma) wraca jako tekst, nie jako błąd strony."""
    try:
        zalegle = polecenia.pobierz_zalegle_terminy(
            kon.cfg,
            kon.conn,
            do_dnia=do_dnia,
            kontekst=kon.kontekst("plany cykliczne: zaległe terminy"),
        )
    except FakturyError as blad:
        return [], str(blad)
    widok = [
        {
            "szablon": f"nr {z.szablon_id} ({z.szablon_nazwa})",
            "opis": (
                f"{z.liczba} zaległych terminów bez planu: od "
                f"{z.pierwszy_dzien_miesiaca.isoformat()}, najstarszy {z.najstarszy.isoformat()}"
            ),
        }
        for z in zalegle
    ]
    return widok, ""


@router.get("/faktury-sprzedaz/plany")
def plany_faktur(request: Request) -> Response:
    """Plany (`plan_faktury`) czekające na zatwierdzenie: podgląd treści,
    wystawienie przez worker (rodzaj `faktura_wystaw_z_planu`) i odrzucenie.
    Ta sama trójka co w wierszu poleceń (`faktury plan lista`, `podgląd`,
    `odrzuc`, `wystaw-z-planu`) i w oknie."""
    with otworz(request, EKRAN) as kon:
        plany = polecenia.pobierz_plany_faktur(kon.cfg, kon.conn, kontekst=kon.kontekst("plany faktur do zatwierdzenia"))
        widok = [
            _widok_planu(
                kon,
                polecenia.pobierz_plan_faktury(kon.cfg, kon.conn, plan.id, kontekst=kon.kontekst("podgląd planu")),
            )
            for plan in plany
        ]
        zalegle, blad_cykliczne = _zalegle_na_stronie(kon, kon.teraz.date())
        szablony = [
            {
                "id": str(s.id),
                "nazwa": s.nazwa,
                "stan": "aktywny" if s.aktywny else "zatrzymany",
                "token": operacje.nowy_token(),
                "token_znaczniki": operacje.nowy_token(),
                "jst": polecenia.opis_odpowiedzi(s.jst, s.jst_nip, s.jst_nazwa),
                "gv": polecenia.opis_odpowiedzi(s.gv, s.gv_nip, s.gv_nazwa),
            }
            for s in polecenia.lista_szablonow_cyklicznych(kon.cfg, kon.conn, kontekst=kon.kontekst("plany: szablony"))
        ]
        pozycje = polecenia.lista_pozycji_kartoteki(kon.cfg, kon.conn, kontekst=kon.kontekst("plany: kartoteka pozycji"))
    return strona_ekranu(
        request,
        kon,
        "faktury/plany.html",
        {
            "plany": widok,
            "zalegle": zalegle,
            "blad_cykliczne": blad_cykliczne,
            "szablony": szablony,
            "pozycje": [
                {
                    "id": str(p.id),
                    "nazwa": p.nazwa,
                    "jm": p.jm,
                    "cena": str(p.cena_netto),
                    "stawka": p.stawka_vat,
                    "stan": "aktywna" if p.aktywna else "nieaktywna",
                    "aktywna": p.aktywna,
                    "token": operacje.nowy_token(),
                }
                for p in pozycje
            ],
            "token_pozycja_dodaj": operacje.nowy_token(),
            "token_szablon_dodaj": operacje.nowy_token(),
            "token_podobna": operacje.nowy_token(),
            "token_cykliczne": operacje.nowy_token(),
        },
    )


@router.post("/faktury-sprzedaz/plany/{plan_id}/wystaw")
def wystaw_plan(
    request: Request,
    plan_id: int,
    token_operacji: str = Form(""),
    potwierdzenie: str = Form(""),
    data_wystawienia: str = Form(""),
    data_sprzedazy: str = Form(""),
    potwierdzam_9a: str = Form(""),
    potwierdzam_przesuniecie_oss: str = Form(""),
    okres_od: str = Form(""),
    okres_do: str = Form(""),
    potwierdzenie_wywozu: str = Form(""),
) -> Response:
    """Zatwierdzenie planu: zlecenie workerowi (rodzaj `faktura_wystaw_z_planu`),
    ta sama droga wystawienia co kreator. Odmowy (stan planu; potwierdzenie,
    potwierdzenie art. 9a) wychodzą PRZED kolejką, bo token jest jednorazowy;
    odmowy księgowe robą adapter przed numerem i przed oznaczeniem planu."""
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
        podglad = polecenia.pobierz_plan_faktury(kon.cfg, kon.conn, plan_id, kontekst=kon.kontekst("podgląd planu"))
        if podglad.plan.status != "czeka":
            raise HTTPException(
                status_code=400,
                detail=f"Plan nr {plan_id} jest w stanie {podglad.plan.status!r} — wystawić można tylko plan czekający.",
            )
        sprawdz_potwierdzenie(potwierdzenie, fraza_wysylki(srodowisko, podglad.plan.nabywca_nip))
        if podglad.ostrzezenie_9a and not potwierdzam_9a.strip():
            raise HTTPException(
                status_code=400,
                detail=f"{podglad.ostrzezenie_9a} Zaznacz potwierdzenie art. 9a, aby wystawić fakturę z tego planu.",
            )
        parametry: dict[str, Any] = {"plan_id": plan_id, "srodowisko": srodowisko}
        if podglad.ostrzezenie_9a:
            parametry["potwierdzono_9a"] = True
        # Pole pojawia się przy każdym planie, bo podgląd planu nie liczy progu OSS: bez zaznaczenia odmowa idzie z adaptera.
        if potwierdzam_przesuniecie_oss == "tak":
            parametry["potwierdzono_przesuniecie_progu_oss"] = True
        if data_wystawienia.strip():
            parametry["data_wystawienia_nadpisana"] = data_wystawienia.strip()
        if data_sprzedazy.strip():
            parametry["data_sprzedazy_nadpisana"] = data_sprzedazy.strip()
        # Okres z art. 19a ust. 3 i 4 albo ust. 5 pkt 4 podaje się przy zatwierdzeniu: plan „podobnej” go nie niesie.
        if okres_od.strip():
            parametry["okres_od"] = okres_od.strip()
        if okres_do.strip():
            parametry["okres_do"] = okres_do.strip()
        # Potwierdzenie wywozu idzie tylko z tego zatwierdzenia: plan go nie niesie (nowa dostawa, nowy wywóz).
        if potwierdzenie_wywozu == "tak":
            parametry["potwierdzenie_wywozu"] = True
        # Skutek w KSeF: bez skrótu danych. Token idzie do kolejki (UNIQUE token_operacji), więc ten sam token
        # z innymi danymi to konflikt, a nie drugie zlecenie wystawienia.
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "faktura_wystaw_z_planu",
                parametry,
                kontekst=kon.kontekst(f"strona: zatwierdzenie planu nr {plan_id} ({srodowisko})"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


@router.post("/faktury-sprzedaz/plany/{plan_id}/odrzuc")
def odrzuc_plan(request: Request, plan_id: int, token_operacji: str = Form("")) -> Response:
    """Odrzucenie planu (`porzuc_plan`): zapis lokalny, treść zostaje
    w bazie, plan nie wraca na listę zatwierdzania."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            plan = polecenia.porzuc_plan(kon.cfg, kon.conn, plan_id, kontekst=kon.kontekst(f"strona: odrzucenie planu nr {plan_id}"))
            return {"wynik": f"Plan nr {plan.id} porzucony (stan: {plan.status})."}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, "plany_odrzuc", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Odrzucenie planu faktury", wynik, stan_operacji)


@router.post("/faktury-sprzedaz/plany/{plan_id}/wznow")
def wznow_plan(
    request: Request,
    plan_id: int,
    token_operacji: str = Form(""),
    potwierdzam_wznow: str = Form(""),
) -> Response:
    """Wznowienie planu `wystawiana` po przerwanym wystawieniu: zlecenie workerowi
    (rodzaj `faktura_wznow_planu`). Worker pyta KSeF o numer, domyka księgi albo
    cofa plan do `czeka`; faktury nigdy nie wysyła ponownie. Odmowy (stan planu;
    potwierdzenie) wychodzą PRZED kolejką, bo token jest jednorazowy."""
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        podglad = polecenia.pobierz_plan_faktury(
            kon.cfg, kon.conn, plan_id, kontekst=kon.kontekst("podgląd planu")
        )
        if podglad.plan.status != "wystawiana":
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Plan nr {plan_id} jest w stanie {podglad.plan.status!r} — wznowić "
                    "można tylko plan `wystawiana`, czyli wystawianie przerwane bez wyniku."
                ),
            )
        if not potwierdzam_wznow.strip():
            raise HTTPException(
                status_code=400,
                detail=(
                    "Zaznacz potwierdzenie wznowienia. Program zapyta KSeF o numer faktury "
                    "i nie wyśle jej ponownie."
                ),
            )
        # Skutek w KSeF (pytanie o numer wysłanej faktury): bez skrótu danych. Token w kolejce (UNIQUE
        # token_operacji) nie pozwala na drugie zlecenie z innymi danymi.
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "faktura_wznow_planu",
                {"plan_id": plan_id},
                kontekst=kon.kontekst(f"strona: wznowienie planu nr {plan_id}"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


def _data_formularza(tekst: str, domyslna: date) -> date:
    """Pusta data znaczy domyślną; zła postać to odmowa przed zapisem, nie
    błąd programu (`jednorazowo` zamienia każdy wyjątek na ogólny komunikat)."""
    if not tekst.strip():
        return domyslna
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError:
        raise HTTPException(
            status_code=400, detail=f"Data {tekst.strip()!r} nie ma postaci RRRR-MM-DD."
        ) from None


@router.post("/faktury-sprzedaz/plany/podobna")
def zaplanuj_podobna_plan(
    request: Request,
    numer_zrodlowy: str = Form(""),
    data_wystawienia: str = Form(""),
    data_sprzedazy: str = Form(""),
    gtu: str = Form(""),
    tp: bool = Form(False),
    jst: str = Form(""),
    jst_nip: str = Form(""),
    jst_nazwa: str = Form(""),
    gv: str = Form(""),
    gv_nip: str = Form(""),
    gv_nazwa: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Plan „wystaw podobną” z faktury źródłowej: ta sama usługa co
    `faktury podobna`. Szkic w stanie czeka, bez numeru i bez wysyłki. Puste wybory JST i GV przechodzą
    do usługi jako brak odpowiedzi, a usługa odmawia z komunikatem."""
    with otworz(request, EKRAN) as kon:
        wystawienie = _data_formularza(data_wystawienia, kon.teraz.date())
        sprzedaz = _data_formularza(data_sprzedazy, wystawienie)

        def wykonaj() -> dict[str, Any]:
            plan_id = polecenia.zaplanuj_podobna(
                kon.cfg,
                kon.conn,
                numer_zrodlowy=numer_zrodlowy.strip(),
                data_wystawienia=wystawienie,
                data_sprzedazy=sprzedaz,
                gtu=gtu.strip(),
                tp=tp,
                jst=jst.strip(),
                jst_nip=jst_nip.strip(),
                jst_nazwa=jst_nazwa.strip(),
                gv=gv.strip(),
                gv_nip=gv_nip.strip(),
                gv_nazwa=gv_nazwa.strip(),
                kontekst=kon.kontekst(f"strona: plan podobnej do {numer_zrodlowy.strip()}"),
            )
            return {"wynik": f"Plan nr {plan_id} zapisany (stan: czeka). Nic nie wysłano, numer nie został zarezerwowany."}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, "plany_podobna", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Plan z faktury podobnej", wynik, stan_operacji)


@router.post("/faktury-sprzedaz/plany/cykliczne")
def uruchom_cykliczne(
    request: Request,
    do_dnia: str = Form(""),
    potwierdzam_zalegle: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Plany szablonów cyklicznych do dnia: ta sama usługa co
    `faktury cykliczne uruchom`. Szkice w stanie czeka, każdy do zatwierdzenia
    na liście planów; nic nie idzie do KSeF. Zaległe terminy (sprzed miesiąca
    `do`) bez planu odmawiają PRZED zapisem, dopóki nie są potwierdzone."""
    with otworz(request, EKRAN) as kon:
        do = _data_formularza(do_dnia, kon.teraz.date())
        zalegle, blad = _zalegle_na_stronie(kon, do)
        if blad:
            raise HTTPException(status_code=400, detail=blad)
        if zalegle and not potwierdzam_zalegle.strip():
            raise HTTPException(
                status_code=400,
                detail=(
                    "Zaległe terminy szablonów do "
                    + do.isoformat()
                    + ": "
                    + "; ".join(f"{z['szablon']}: {z['opis']}" for z in zalegle)
                    + ". Zaznacz potwierdzenie, aby przygotować plany także na nie."
                ),
            )

        def wykonaj() -> dict[str, Any]:
            wyniki = polecenia.przygotuj_plany_cykliczne(
                kon.cfg, kon.conn, do_dnia=do, kontekst=kon.kontekst("strona: plany cykliczne")
            )
            liczba = sum(len(w.plany) for w in wyniki)
            return {"wynik": f"Przygotowano {liczba} planów (stan: czeka). Nic nie wysłano, numery nie zostały zarezerwowane."}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, "plany_cykliczne", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Faktury cykliczne: plany", wynik, stan_operacji)


# --- kreator wystawienia faktury ------------------------------------------


def _wiersz_startowy() -> dict[str, str]:
    """Wartości startowe wiersza jak w oknie: ilość 1, j.m. „szt”. Stawki VAT nie ma wartości startowej:
    program nie zgaduje stawki, która trafia do KSeF. Nazwa, cena i stawka puste to wiersz „nietknięty”."""
    return {
        "nazwa": "",
        "ilosc": "1",
        "jm": "szt",
        "cena_netto": "",
        "stawka_vat": "",
        "zalacznik_15": "nie",
        "towar_zal15": "",
        "oss_rodzaj": "",
        "oss_stawka_panstwa": "",
        "oss_zrodlo_stawki": "",
    }


def _ctx_kreatora(
    kon: Any,
    *,
    rok: int,
    nip: str,
    termin: str,
    pola: dict[str, str],
    wiersze: list[dict[str, str]],
    kontrahenci: Any = (),
    znaczniki: dict[str, Any] | None = None,
    baner_wznowienia: str = "",
    odepnij_od: str = "",
    blad: str = "",
) -> dict[str, Any]:
    # Jeden pusty wiersz na start; kolejne dokłada „Dodaj pozycję” (fragment z serwera).
    # Wiersz całkiem nietknięty kreator pomija, tak jak okno (`pomijaj_puste`).
    uzupelnione = [
        {**w, "id": f"r{numer}", "numer": str(numer)} for numer, w in enumerate(wiersze or [_wiersz_startowy()], start=1)
    ]
    return {
        "rok": str(rok),
        "nip": nip,
        "termin": termin,
        "p": pola,
        # TP i GTU startowo „nie” i puste — jak „usługa budowlana”, jawny wybór w formularzu.
        "z": znaczniki or {"tp": "nie", "gtu": (), "tryb": "online"},
        "kody_gtu": [{"kod": kod, "opis": opis} for kod, opis in OPISY_GTU.items()],
        "wiersze": uzupelnione,
        "stawki": _stawki_widoku(kon.teraz.date()),
        "rodzaje_oss": _rodzaje_oss_widoku(),
        "tryby_vat": [{"wartosc": t, "etykieta": ETYKIETY_TRYBOW.get(t, t)} for t in TRYBY_VAT],
        "rodzaje_id": [{"wartosc": r, "etykieta": e} for r, e in ETYKIETY_RODZAJOW_ID.items()],
        "kontrahenci": [{"nip": k.nip, "nazwa": k.nazwa or ""} for k in kontrahenci],
        "tor_ksiegi": dostepny(TOR_KSIEGI_HANDLOWE, kon.cfg),
        "baner_wznowienia": baner_wznowienia,
        "odepnij_od": odepnij_od,
        "token_odepnij": operacje.nowy_token(),
        "blad": blad,
        "token_nip": operacje.nowy_token(),
        "token_kurs_nbp": operacje.nowy_token(),
        "zastepowane": zastepowane_do_wyboru(
            kon.cfg, kon.conn, "FV", kontekst=kon.kontekst("strona: kreator faktury, lista zastępowanych")
        ),
    }


def _stawki_widoku(dzien: date) -> list[dict[str, str]]:
    return [{"wartosc": s, "etykieta": etykieta_stawki(s, dzien)} for s in STAWKI_DOPUSZCZONE]


def _rodzaje_oss_widoku() -> list[dict[str, str]]:
    return [{"wartosc": r, "etykieta": e} for r, e in ETYKIETY_RODZAJOW_OSS.items()]


def _kontrahenci_do_podpowiedzi(kon: Any) -> Any:
    return polecenia.pobierz_kontrahentow(kon.cfg, kon.conn, kontekst=kon.kontekst("kreator faktury: podpowiedzi nabywcy"))


def _pola_startowe(kon: Any) -> dict[str, str]:
    dzis = kon.teraz.date().isoformat()
    return {
        "nabywca_nazwa": "",
        "nabywca_adres_l1": "",
        "nabywca_adres_l2": "",
        "miejsce_wystawienia": "",
        "data_wystawienia": dzis,
        # Pusta: data sprzedaży to świadoma decyzja (usługa okresowa jej wymaga), a bez wpisu
        # `data_sprzedazy_z_formularza` bierze datę wystawienia.
        "data_sprzedazy": "",
        # Pusto: tryb VAT wybiera człowiek. Domena odmawia pustego trybu („tryb VAT”), a szkic go przywraca.
        "tryb_vat": "",
        "usluga_budowlana": "nie",
        "usluga_art19a_5pkt4": "nie",
        "usluga_art19a_ust3_4": "nie",
        "usluga_okresowa": "nie",
        "potwierdzenie_wywozu": "nie",
        "okres_od": "",
        "okres_do": "",
        "sprzedawca_adres_l1": "",
        "sprzedawca_adres_l2": "",
        "waluta": "PLN",
        "nabywca_kod_kraju": "PL",
        "nabywca_rodzaj_id": "nip",
        # Pusto: wybór człowieka (np I, WDT), a nie domyślna wartość.
        "nabywca_rozlicza_podatek": "",
        "vat_ue_posrednik": "",
        "vat_ue_ostatni": "",
        # Pusto: znacznik JST i GV wybiera człowiek (bez domyślnej wartości), Podmiot3 wpisuje się przy „tak”.
        "jst": "",
        "jst_nip": "",
        "jst_nazwa": "",
        "gv": "",
        "gv_nip": "",
        "gv_nazwa": "",
        # Pusto: państwo zwolnienia SME wpisuje człowiek, a brak pola to zwykła faktura.
        "zwolnienie_sme_kraj": "",
        "kurs_vat": "",
        "tabela_vat": "",
        "data_publikacji_vat": "",
        "kurs_pit": "",
        "tabela_pit": "",
        "data_publikacji_pit": "",
    }


@router.get("/faktury-sprzedaz/nowa")
def kreator_formularz(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(request.query_params.get("rok"), kon.rok_biezacy)
        szkic = polecenia.pobierz_szkic_do_wznowienia(
            kon.cfg, kon.conn, rok, kontekst=kon.kontekst("kreator faktury: szkic do wznowienia")
        )
        pola = _pola_startowe(kon)
        wiersze: list[dict[str, str]] = []
        nip, baner, odepnij_od = "", "", ""
        if szkic is not None:
            nip = szkic.nabywca_nip or ""
            pola["nabywca_nazwa"] = szkic.nabywca_nazwa or ""
            pola["nabywca_adres_l1"] = szkic.nabywca_adres_l1
            pola["nabywca_adres_l2"] = szkic.nabywca_adres_l2
            if szkic.tryb_vat:
                pola["tryb_vat"] = szkic.tryb_vat
            pola["data_wystawienia"] = szkic.data_wystawienia or pola["data_wystawienia"]
            pola["data_sprzedazy"] = szkic.data_sprzedazy or pola["data_sprzedazy"]
            pola["waluta"] = szkic.waluta or pola["waluta"]
            pola["nabywca_kod_kraju"] = szkic.nabywca_kod_kraju or pola["nabywca_kod_kraju"]
            pola["nabywca_rodzaj_id"] = szkic.nabywca_rodzaj_id or pola["nabywca_rodzaj_id"]
            pola["usluga_budowlana"] = "tak" if szkic.usluga_budowlana else "nie"
            pola["usluga_art19a_5pkt4"] = "tak" if szkic.usluga_art19a_5pkt4 else "nie"
            pola["usluga_art19a_ust3_4"] = "tak" if szkic.usluga_art19a_ust3_4 else "nie"
            pola["usluga_okresowa"] = "tak" if szkic.usluga_okresowa else "nie"
            pola["dostawa_srodka_trwalego"] = (
                "" if szkic.dostawa_srodka_trwalego is None else "tak" if szkic.dostawa_srodka_trwalego else "nie"
            )
            pola["potwierdzenie_wywozu"] = "tak" if szkic.potwierdzenie_wywozu else "nie"
            pola["okres_od"] = szkic.okres_od or ""
            pola["okres_do"] = szkic.okres_do or ""
            pola["faktura_do_paragonu"] = "tak" if szkic.faktura_do_paragonu else ""
            if any(p.stawka_vat == "0 WDT" for p in szkic.pozycje):
                pola["vat_ue_posrednik"] = "tak" if szkic.vat_ue_posrednik else "nie"
            pola["miejsce_wystawienia"] = szkic.miejsce_wystawienia or ""
            pola["nabywca_rozlicza_podatek"] = szkic.nabywca_rozlicza_podatek or ""
            pola["vat_ue_ostatni"] = szkic.vat_ue_ostatni or ""
            pola["zwolnienie_sme_kraj"] = szkic.zwolnienie_sme_kraj or ""
            wiersze = [
                {
                    "nazwa": p.nazwa,
                    "ilosc": str(p.ilosc).replace(".", ","),
                    "jm": p.jm,
                    "cena_netto": str(p.cena_netto).replace(".", ","),
                    "stawka_vat": p.stawka_vat,
                    "zalacznik_15": "tak" if p.zalacznik_15 else "nie",
                    "towar_zal15": "" if p.towar_zal15 is None else ("towar" if p.towar_zal15 else "usluga"),
                    "oss_rodzaj": "" if p.oss is None else p.oss.rodzaj,
                    "oss_stawka_panstwa": ""
                    if p.oss is None or p.oss.stawka_panstwa is None
                    else str(p.oss.stawka_panstwa).replace(".", ","),
                    "oss_zrodlo_stawki": "" if p.oss is None or p.oss.zrodlo is None else p.oss.zrodlo,
                }
                for p in szkic.pozycje
            ]
            baner = (
                f"WZNOWIENIE: istnieje przerwana faktura {szkic.numer} — poprzednia próba wystawienia nie "
                "została dokończona. Numer zostanie zachowany, gdy wystawisz fakturę teraz. Dane poniżej "
                "wypełniono treścią przerwanego szkicu — sprawdź je przed wysyłką, w szczególności znaczniki "
                "„Zał. 15”, które nigdy nie są domyślne. GTU i TP nie są zapisane w szkicu: zaznacz je ponownie."
            )
            if szkic.zastepuje_numer is not None:
                baner += (
                    f" Szkic zastępuje fakturę {szkic.zastepuje_numer} "
                    f"(nabywca {szkic.zastepuje_nabywca_nazwa or 'bez nazwy'}). Wystaw dla tego samego nabywcy, "
                    "a dla innego odepnij szkic od tej faktury przyciskiem poniżej."
                )
                odepnij_od = szkic.zastepuje_numer
        termin = "" if dostepny(TOR_KSIEGI_HANDLOWE, kon.cfg) else kon.teraz.date().isoformat()
        if szkic is not None and szkic.termin_platnosci:
            termin = szkic.termin_platnosci
        # Tryb wystawienia to skutek, nie wybór do odtworzenia z pamięci: wysyłka offline24 idzie inną drogą,
        # więc wznowiony szkic offline wraca jako offline, a nie domyślne „online” (wysyłki nie da się cofnąć).
        tryb = "offline" if szkic is not None and szkic.tryb_wystawienia == "offline" else "online"
        kontekst = _ctx_kreatora(
            kon,
            rok=rok,
            nip=nip,
            termin=termin,
            pola=pola,
            wiersze=wiersze,
            kontrahenci=_kontrahenci_do_podpowiedzi(kon),
            znaczniki={"tp": "nie", "gtu": (), "tryb": tryb},
            baner_wznowienia=baner,
            odepnij_od=odepnij_od,
        )
    return strona_ekranu(request, kon, "faktury/kreator.html", kontekst)


#: Numer wiersza w jego identyfikatorze (`r3`, `n4x9f3a1b2`): nowy wiersz dostaje
#: największy numer z formularza + 1, więc po usunięciu wiersza etykiety się nie powtarzają.
_NUMER_W_ID = re.compile(r"[a-z](\d{1,6})")


def _numer_nowej_pozycji(poz_id: list[str]) -> int:
    numery = [int(m.group(1)) for m in map(_NUMER_W_ID.match, poz_id) if m is not None]
    return max(numery, default=0) + 1


@router.get("/faktury-sprzedaz/nowa/pozycja")
def kreator_nowa_pozycja(request: Request, poz_id: list[str] = Query([])) -> Response:
    """Fragment HTMX: jeden pusty wiersz pozycji („Dodaj pozycję”). Identyfikator
    wiersza jest losowy (wiersze można usuwać, więc numer by się powtarzał);
    numer do podpisów to największy numer w formularzu + 1."""
    with otworz(request, EKRAN) as kon:
        dzien = kon.teraz.date()
    numer = _numer_nowej_pozycji(poz_id)
    wiersz = {**_wiersz_startowy(), "id": f"n{numer}x{uuid4().hex[:8]}", "numer": str(numer)}
    return SZABLONY.TemplateResponse(
        request,
        "faktury/_pozycja.html",
        {"w": wiersz, "stawki": _stawki_widoku(dzien), "rodzaje_oss": _rodzaje_oss_widoku()},
    )


@router.get("/faktury-sprzedaz/nowa/pozycja/usun")
def kreator_usun_pozycje(request: Request) -> Response:
    """Fragment HTMX: pusta odpowiedź zastępuje (usuwa) wiersz pozycji."""
    with otworz(request, EKRAN):
        pass
    return Response(content="", media_type="text/html")


def _kontekst_po_zmianie_wierszy(
    kon: Any,
    f: FormularzFaktury,
    wiersze: list[dict[str, str]],
    kontrahenci: Any,
) -> dict[str, Any]:
    """Kontekst tego samego formularza z wpisanymi wartościami i zmienioną listą
    wierszy. To odpowiednik „Dodaj pozycję” i „Usuń” BEZ JavaScriptu: przycisk
    wysyła formularz (POST, bez walidacji przeglądarki) i dostaje stronę z nowym
    układem wierszy; nic nie jest zapisywane, nic nie jest wysyłane."""
    return _ctx_kreatora(
        kon,
        rok=rok_z_napisu(f.rok, kon.rok_biezacy),
        nip=f.nabywca_nip,
        termin=f.termin,
        pola=f.pola_widoku,
        wiersze=wiersze,
        kontrahenci=kontrahenci,
        znaczniki=f.znaczniki_widoku,
    )


@router.post("/faktury-sprzedaz/nowa/dodaj-pozycje")
def kreator_dodaj_pozycje_bez_js(request: Request, f: FormularzFaktury = Depends(formularz_faktury)) -> Response:
    with otworz(request, EKRAN) as kon:
        kontrahenci = polecenia.pobierz_kontrahentow(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kreator faktury: podpowiedzi nabywcy")
        )
        kontekst = _kontekst_po_zmianie_wierszy(kon, f, [*f.wiersze_widoku, _wiersz_startowy()], kontrahenci)
    return strona_ekranu(request, kon, "faktury/kreator.html", kontekst)


@router.post("/faktury-sprzedaz/nowa/usun-pozycje")
def kreator_usun_pozycje_bez_js(
    request: Request,
    f: FormularzFaktury = Depends(formularz_faktury),
    usun: str = Form(""),
    poz_id: list[str] = Form([]),
) -> Response:
    if usun not in poz_id:
        raise HTTPException(status_code=400, detail="Wskaż pozycję do usunięcia.")
    numer = poz_id.index(usun)
    pozostale = [w for i, w in enumerate(f.wiersze_widoku) if i != numer]
    with otworz(request, EKRAN) as kon:
        kontrahenci = polecenia.pobierz_kontrahentow(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kreator faktury: podpowiedzi nabywcy")
        )
        kontekst = _kontekst_po_zmianie_wierszy(kon, f, pozostale, kontrahenci)
    return strona_ekranu(request, kon, "faktury/kreator.html", kontekst)


def fraza_wysylki(srodowisko: str, nip: str) -> str:
    """Pisemne potwierdzenie wysyłki do KSeF: środowisko i NIP nabywcy, budowane
    po stronie serwera (wysyłka na produkcję jest nieodwracalna). Nabywca bez NIP (BrakID)
    daje frazę bez końcowego członu: pusty człon z końcową spacją nie dałby się wpisać dokładnie."""
    return f"WYSLIJ {srodowisko.upper()} {nip}".rstrip()


def fraza_ponowienia(srodowisko: str, numer: str) -> str:
    """Pisemne potwierdzenie ponowienia wysyłki szkicu: środowisko próby i numer faktury, budowane po stronie
    serwera. Ponowienie idzie w to samo środowisko, więc napis musi je nazywać (produkcja jest nieodwracalna)."""
    return f"PONOW {srodowisko.upper()} {numer}"


def _termin_formularza(f: FormularzFaktury, tor_ksiegi: bool) -> date | None:
    """Termin płatności z formularza. Tor ksiąg handlowych wymaga go (dekret
    zakłada rozrachunek z odbiorcą, a program go nie zgaduje); tor KPiR
    przyjmuje pusty. Zły zapis daty to odmowa z 400."""
    if not f.termin:
        if tor_ksiegi:
            raise BladFormularzaFakturyError(
                "termin płatności",
                "faktura sprzedaży w księgach rachunkowych wymaga terminu płatności — to on wyznacza "
                "wymagalność rozrachunku z odbiorcą, a program go nie zgaduje.",
            )
        return None
    return date.fromisoformat(data_iso(f.termin, "termin płatności"))


def _argumenty_podsumowania(kon: Any, f: FormularzFaktury) -> tuple[dict[str, Any], date | None]:
    """Argumenty adaptera `podsumuj_fakture_z_formularza` i termin płatności;
    odmowa terminu (tor ksiąg) wychodzi tu, zanim cokolwiek zostanie wołane."""
    termin = _termin_formularza(f, dostepny(TOR_KSIEGI_HANDLOWE, kon.cfg))
    return {
        "kontekst": kon.kontekst("kreator faktury: podsumowanie przed wysyłką"),
        "nabywca_nip": f.nabywca_nip,
        "pola": f.pola,
        "pozycje": f.pozycje,
        "termin": termin,
    }, termin


def _numer_zastepowanej(kon: Any, napis_id: str) -> str | None:
    """Numer odrzuconej faktury, którą wybrano w formularzu, do podsumowania i potwierdzenia. Brak wyboru to `None`."""
    if not napis_id:
        return None
    for o in polecenia.pobierz_odrzucone_faktury(kon.cfg, kon.conn, kontekst=kon.kontekst("strona: numer zastępowanej")):
        if str(o.faktura_id) == napis_id:
            return o.numer
    raise HTTPException(status_code=400, detail="Wybrana odrzucona faktura nie jest już do zastąpienia.")


@router.post("/faktury-sprzedaz/nowa/podsumowanie")
def kreator_podsumowanie(request: Request, f: FormularzFaktury = Depends(formularz_faktury)) -> Response:
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(f.rok, kon.rok_biezacy)
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
        try:
            argumenty, _ = _argumenty_podsumowania(kon, f)
            podsumowanie = polecenia.podsumuj_fakture_z_formularza(kon.cfg, kon.conn, **argumenty)
        except (ValueError, RuntimeError, HTTPException) as blad:
            # BladFormularzaFakturyError jest ValueError, odmowa SME (FakturyError) to RuntimeError; HTTPException to zły zapis daty terminu
            komunikat = str(blad.detail) if isinstance(blad, HTTPException) else str(blad)
            kontekst = _ctx_kreatora(
                kon,
                rok=rok,
                nip=f.nabywca_nip,
                termin=f.termin,
                pola=f.pola_widoku,
                wiersze=f.wiersze_widoku,
                kontrahenci=_kontrahenci_do_podpowiedzi(kon),
                znaczniki=f.znaczniki_widoku,
                blad=komunikat,
            )
            return strona_ekranu(request, kon, "faktury/kreator.html", kontekst, status=400)
        waluta = oznaczenie_waluty(f.pola.get("waluta"))
        widok = {
            "waluta": waluta,
            "kurs": _kurs_widoku(f.pola),
            "data_wystawienia": f.pola.get("data_wystawienia", ""),
            "data_sprzedazy": f.pola.get("data_sprzedazy") or f.pola.get("data_wystawienia", ""),
            "per_stawka": [
                {"stawka": stawka, "netto": kwota(n, waluta), "vat": kwota(v, waluta), "brutto": kwota(b, waluta)}
                for stawka, n, v, b in podsumowanie.per_stawka
            ],
            "netto": kwota(podsumowanie.netto, waluta),
            "vat": kwota(podsumowanie.vat, waluta),
            "vat_panstwa": kwota(podsumowanie.vat_panstwa, waluta) if podsumowanie.vat_panstwa else "",
            "brutto": kwota(podsumowanie.brutto, waluta),
            "rownowartosc_zl": (
                f"netto {kwota(podsumowanie.netto_pln)}, VAT {kwota(podsumowanie.vat_pln)}, "
                f"brutto {kwota(podsumowanie.brutto_pln)}"
                if podsumowanie.brutto_pln is not None
                else ""
            ),
            "status_vat": ETYKIETY_TRYBOW.get(f.pola.get("tryb_vat", ""), ""),
            "p18a": podsumowanie.mpp_obowiazkowy_opis,
            "ostrzezenie_9a": podsumowanie.ostrzezenie_9a or "",
            "ostrzezenie_oss": podsumowanie.ostrzezenie_oss or "",
            "tp": "tak" if f.tp else "nie",
            "gtu": ", ".join(f"GTU_{k}" for k in f.gtu) or "brak",
            "tryb": "offline24" if f.tryb == "offline" else "online",
        }
        # Pola ukryte kroku 3: dokładnie to, co przyszło (strona nie zmienia ani znaku).
        ukryte = [("rok", str(rok)), ("nabywca_nip", f.nabywca_nip), ("termin", f.termin), ("tryb", f.tryb)]
        ukryte += [(k, v) for k, v in f.pola_widoku.items()]
        ukryte += [("tp", "tak" if f.tp else "nie"), ("zbycie_srodka_trwalego", "tak" if f.zbycie_srodka_trwalego else "nie")]
        # Odpowiedź o dostawie środka idzie dalej jak była: pusta (brak odpowiedzi) zostaje pusta, a nie staje się „nie”.
        ukryte += [("dostawa_srodka_trwalego", str(f.pola.get("dostawa_srodka_trwalego", "")))]
        ukryte += [("gtu", k) for k in f.gtu]
        ukryte += [
            ("zastepuje_fakture_id", f.zastepuje_fakture_id),
            ("potwierdzono_zmiane_daty", "tak" if f.potwierdzono_zmiane_daty else "nie"),
        ]
        for w in f.wiersze_widoku:
            ukryte += [
                ("poz_nazwa", w["nazwa"]),
                ("poz_ilosc", w["ilosc"]),
                ("poz_jm", w["jm"]),
                ("poz_cena_netto", w["cena_netto"]),
                ("poz_stawka_vat", w["stawka_vat"]),
                ("poz_zalacznik_15", w["zalacznik_15"]),
                ("poz_towar_zal15", w["towar_zal15"]),
                ("poz_oss_rodzaj", w["oss_rodzaj"]),
                ("poz_oss_stawka_panstwa", w["oss_stawka_panstwa"]),
                ("poz_oss_zrodlo_stawki", w["oss_zrodlo_stawki"]),
            ]
        zastepowana = _numer_zastepowanej(kon, f.zastepuje_fakture_id)
        # Wiersze potwierdzenia składa trasa, a nie szablon: szablon nie liczy ani nie łączy list.
        # Brak klucza w widoku daje pusty tekst, tak jak `s.klucz` w Jinja.
        wiersze = [("Kontrahent", f"{f.pola['nabywca_nazwa'].strip()} (NIP {f.nabywca_nip})")]
        if zastepowana:
            wiersze.append(("Zastępuje odrzuconą fakturę", zastepowana))
        wiersze += [
            ("Status VAT sprzedawcy", widok.get("status_vat", "")),
            ("Waluta faktury", widok.get("waluta", "")),
            ("Kurs VAT", widok.get("kurs", "")),
            ("Data wystawienia", widok.get("data_wystawienia", "")),
            ("Data sprzedaży", widok.get("data_sprzedazy", "")),
            ("Kwota netto", widok.get("netto", "")),
            ("VAT", widok.get("vat", "")),
            ("Podatek państwa konsumenta (w kwocie brutto)", widok.get("vat_panstwa") or "brak"),
            ("Kwota brutto", widok.get("brutto", "")),
            ("P_18A", widok.get("p18a", "")),
            ("TP (podmiot powiązany)", widok.get("tp", "")),
            ("GTU", widok.get("gtu", "")),
            ("Tryb wysyłki", widok.get("tryb", "")),
            ("Środowisko", srodowisko.upper()),
        ]
        kontekst = {
            "s": widok,
            "wiersze": wiersze,
            "nabywca": f"{f.pola['nabywca_nazwa'].strip()} (NIP {f.nabywca_nip})",
            "zastepuje": zastepowana,
            "srodowisko": srodowisko.upper(),
            "ukryte": ukryte,
            "fraza": fraza_wysylki(srodowisko, f.nabywca_nip),
            "token_wystawienia": operacje.nowy_token(),
            "rok": str(rok),
        }
    return strona_ekranu(request, kon, "faktury/kreator_podsumowanie.html", kontekst)


@router.post("/faktury-sprzedaz/nowa/wystaw")
def kreator_wystaw(
    request: Request,
    f: FormularzFaktury = Depends(formularz_faktury),
    token_operacji: str = Form(""),
    potwierdzenie: str = Form(""),
    potwierdzam_9a: str = Form(""),
    potwierdzam_przesuniecie_oss: str = Form(""),
) -> Response:
    """Krok 3: zlecenie wystawienia faktury workerowi. Każda odmowa (formularz,
    potwierdzenie, art. 9a) wychodzi PRZED kolejką i nie zużywa tokenu."""
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(f.rok, kon.rok_biezacy)
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
        try:
            argumenty, termin = _argumenty_podsumowania(kon, f)
            podsumowanie = polecenia.podsumuj_fakture_z_formularza(kon.cfg, kon.conn, **argumenty)
        except ODMOWY_DOMENOWE as blad:
            raise HTTPException(status_code=400, detail=str(blad)) from blad
        sprawdz_potwierdzenie(potwierdzenie, fraza_wysylki(srodowisko, f.nabywca_nip))
        if podsumowanie.ostrzezenie_9a and potwierdzam_9a != "tak":
            raise HTTPException(
                status_code=400,
                detail="Nabywca jest na liście pracodawców (art. 9a ust. 3 ustawy o PIT, art. 8 ust. 2 ustawy o zryczałtowanym podatku dochodowym): zaznacz świadome "
                "potwierdzenie ryzyka utraty formy opodatkowania (liniowy albo ryczałt) albo nie wystawiaj faktury.",
            )
        if podsumowanie.ostrzezenie_oss and potwierdzam_przesuniecie_oss != "tak":
            raise HTTPException(
                status_code=400,
                detail=f"{podsumowanie.ostrzezenie_oss} Zaznacz potwierdzenie przesunięcia progu OSS albo nie "
                "wystawiaj faktury.",
            )
        parametry: dict[str, Any] = {
            "rok": rok,
            "srodowisko": srodowisko,
            "pola": f.pola,
            "pozycje": f.pozycje,
            "potwierdzono_9a": bool(podsumowanie.ostrzezenie_9a),
            "potwierdzono_przesuniecie_progu_oss": bool(podsumowanie.ostrzezenie_oss),
            "tp": f.tp,
            "zbycie_srodka_trwalego": f.zbycie_srodka_trwalego,
            "tryb": f.tryb,
        }
        # Nabywca bez NIP (BrakID): klucza nie ma wcale, bo kolejka odmawia pustego napisu.
        if f.nabywca_nip:
            parametry["nabywca_nip"] = f.nabywca_nip
        if termin is not None:
            parametry["termin"] = termin.isoformat()
        if f.gtu:
            parametry["gtu"] = ",".join(f.gtu)
        parametry["potwierdzono_zmiane_daty"] = f.potwierdzono_zmiane_daty
        if f.zastepuje_fakture_id:
            try:
                parametry["zastepuje_fakture_id"] = int(f.zastepuje_fakture_id)
            except ValueError as blad:
                raise HTTPException(
                    status_code=400, detail="Pole „zastępuje odrzuconą”: wybierz fakturę z listy."
                ) from blad
        # Skutek w KSeF: bez skrótu danych. Token idzie do kolejki (UNIQUE token_operacji), więc ten sam token
        # z innymi danymi to konflikt, a nie drugie zlecenie wystawienia.
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "faktura_wystaw",
                parametry,
                kontekst=kon.kontekst(f"strona: wystawienie faktury sprzedaży dla NIP {f.nabywca_nip} ({srodowisko})"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


#: Etykiety rodzaju pozycji z załącznika nr 15 na karcie faktury (`None` to pozycja bez oznaczenia).
_ETYKIETY_RODZAJU_ZAL15 = {True: "towar", False: "usługa", None: "nie podano"}


def _strona_szczegolow(
    request: Request, kon: Any, faktura_id: int, *, wynik: dict[str, str] | None = None, status: int = 200
) -> Response:
    """Karta faktury sprzedaży. `wynik` to odpowiedź na POST (przypadek trybu offline), a
    `status` jej kod HTTP, bo odmowa domeny wraca z 409 jak każda odmowa pełnej strony."""
    rok = _rok_z_zapytania(request, kon.rok_biezacy)
    w = _wiersz_faktury(kon, faktura_id, rok)
    widok = {
        "id": str(w.id),
        "numer": w.numer,
        "data": tekst(w.data_wystawienia),
        "kontrahent": tekst(w.nabywca_nazwa),
        "nip": tekst(w.nabywca_nip),
        "brutto": kwota(w.brutto, oznaczenie_waluty(w.waluta)),
        "status": w.status_opis,
        "nr_ksef": tekst(w.nr_ksef),
        "ksiegi": f"BRAK: {w.braki_ksiegowania}" if w.braki_ksiegowania else "komplet",
        "ma_pdf": bool(w.sciezka_pdf),
        "braki": bool(w.braki_ksiegowania),
        "oznaczenia_brak": w.oznaczenia_brak,
        "forma_zaplaty_wymagana": w.forma_zaplaty_wymagana,
        "offline": w.status == "offline",
        "bez_kursu": w.potrzebuje_kursu,
        "srodowisko_offline": w.srodowisko_offline,
        "ponowienie": w.ponowienie_mozliwe,
        "zamkniecie": w.zamkniecie_mozliwe,
        "srodowisko_proby": w.srodowisko_proby,
    }
    tor_ksiegi = dostepny(TOR_KSIEGI_HANDLOWE, kon.cfg)
    rok_widoku = str(rok) if rok is not None else str(kon.rok_biezacy)
    # Sekcja rodzaju zał. 15 dotyczy tylko faktury, która weszła do obrotu: szkic nie ma rodzaju do oznaczenia.
    zal15_pozycje = (
        [
            {"lp": p.lp, "nazwa": p.nazwa, "rodzaj": _ETYKIETY_RODZAJU_ZAL15[p.towar_zal15]}
            for p in pozycje_zal15(kon.conn, faktura_id)
        ]
        if w.status in STATUSY_WYSTAWIONE
        else []
    )
    return strona_ekranu(
        request,
        kon,
        "faktury/sprzedaz_szczegoly.html",
        {
            "f": widok,
            "rok": rok_widoku,
            "tor_ksiegi": tor_ksiegi,
            "zal15_pozycje": zal15_pozycje,
            "wynik": wynik,
            "token_dokoncz": operacje.nowy_token(),
            "token_kurs": operacje.nowy_token(),
            "token_zadekretuj": operacje.nowy_token(),
            "token_email": operacje.nowy_token(),
            "token_przypadek": operacje.nowy_token(),
            "token_srodowisko": operacje.nowy_token(),
            "token_rodzaj_zal15": operacje.nowy_token(),
            "token_ponow": operacje.nowy_token(),
            "fraza_ponowienia": fraza_ponowienia(w.srodowisko_proby or "", w.numer),
            "token_zamknij": operacje.nowy_token(),
            "fraza_zamkniecia": polecenia.fraza_zamkniecia_szkicu(w.srodowisko_proby, w.numer),
            "podsumowanie_ponow": (
                polecenia.podsumowanie_ponowienia(
                    kon.cfg, kon.conn, faktura_id, kontekst=kon.kontekst(f"strona: podsumowanie ponowienia {w.numer}")
                )
                if w.ponowienie_mozliwe
                else None
            ),
        },
        status=status,
    )


@router.get("/faktury-sprzedaz/{faktura_id}")
def szczegoly(request: Request, faktura_id: int) -> Response:
    with otworz(request, EKRAN) as kon:
        return _strona_szczegolow(request, kon, faktura_id)


def _opis_przypadku(wynik: Any) -> str:
    przypadek = wynik.offline_przypadek or "offline24 (bez przypadku)"
    czesci = [f"Faktura {wynik.numer}: przypadek {przypadek}."]
    if wynik.zakonczono is not None:
        czesci.append(f"Zakończenie przyczyny z komunikatu MF: {wynik.zakonczono.isoformat()}.")
    if wynik.offline_przypadek == "komunikat":
        czesci.append("Dosyłki nie ma (art. 106ng w zw. z art. 106nf ust. 7 ustawy o VAT).")
    elif wynik.termin_dosylki is not None:
        czesci.append(f"Termin dosyłki: {wynik.termin_dosylki.isoformat()}.")
    else:
        czesci.append("Termin dosyłki ruszy po wpisaniu daty zakończenia przyczyny z komunikatu MF.")
    czesci.append("Dowód: wpis faktura_offline_przypadek w dzienniku zdarzeń.")
    return " ".join(czesci)


@router.post("/faktury-sprzedaz/{faktura_id}/przypadek")
def przypadek_offline(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    offline_przypadek: str = Form(""),
    zakonczono: str = Form(""),
    poczatek: str = Form(""),
) -> Response:
    """Deklaracja przypadku trybu offline i daty zakończenia przyczyny (art. 106nha ustawy
    o VAT), ta sama funkcja co `ksef przypadek`. Pola wchodzą bez wartości domyślnych:
    brak przypadku i daty decyduje usługa, a odmowa wraca pełną stroną z kodem 409 i nic
    nie zapisuje."""
    with otworz(request, EKRAN) as kon:
        w = _wiersz_faktury(kon, faktura_id)
        przypadek = offline_przypadek.strip() or None
        data_zakonczenia = (
            date.fromisoformat(data_iso(zakonczono, "data zakończenia przyczyny")) if zakonczono.strip() else None
        )
        data_poczatku = (
            date.fromisoformat(data_iso(poczatek, "początek niedostępności")) if poczatek.strip() else None
        )

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zadeklaruj_przypadek_offline(
                kon.cfg,
                kon.conn,
                faktura_id=faktura_id,
                offline_przypadek=przypadek,
                zakonczono=data_zakonczenia,
                poczatek=data_poczatku,
                kontekst=kon.kontekst(f"strona: przypadek trybu offline faktury {w.numer}"),
            )
            return {"tekst": _opis_przypadku(wynik)}

        # Odmowa przypadku (status, przypadek, data) wychodzi przed zapisem, więc zwalnia token: poprawione pola
        # tym samym tokenem mają się wykonać.
        wynik, stan = operacje.jednorazowo(
            kon.ust, "sprzedaz_przypadek", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Przypadek trybu offline, faktura {w.numer}")
        return _strona_szczegolow(request, kon, faktura_id, wynik=opis, status=kod)


def fraza_zmiany_srodowiska(numer: str, stare: str, nowe: str) -> str:
    """Pisemne potwierdzenie zmiany już zapisanego środowiska offline (stare i nowe środowisko w napisie)."""
    return f"ZMIEN ŚRODOWISKO {numer} Z {stare} NA {nowe}"


@router.post("/faktury-sprzedaz/{faktura_id}/srodowisko-offline")
def srodowisko_offline(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    srodowisko: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Zapis środowiska KSeF faktury offline, której go brakuje (wiersz sprzed migracji 0277), ta sama
    funkcja co `ksef srodowisko-offline`. Pole bez wartości domyślnej: program nie zgaduje środowiska.
    Odmowa usługi (np. zapisane środowisko) wraca pełną stroną z kodem 409 i nic nie zapisuje."""
    nowe = srodowisko.strip()
    with otworz(request, EKRAN) as kon:
        w = _wiersz_faktury(kon, faktura_id)
        zmiana = w.srodowisko_offline is not None and w.srodowisko_offline != nowe
        if zmiana:
            # Zmiana zapisanego środowiska: napis potwierdzenia buduje serwer z numeru i obu środowisk, a odmowa
            # pokazuje stare i nowe środowisko, zanim cokolwiek zostanie zapisane.
            wymagane = fraza_zmiany_srodowiska(w.numer, w.srodowisko_offline, nowe)
            if potwierdzenie.strip() != wymagane:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Faktura {w.numer} ma już zapisane środowisko {w.srodowisko_offline}. Zmiana na {nowe} "
                        f"wymaga potwierdzenia: stare {w.srodowisko_offline}, nowe {nowe}. Wpisz dokładnie: "
                        f"{wymagane}. Nic nie zapisano."
                    ),
                )

        def wykonaj() -> dict[str, Any]:
            zapisane = polecenia.ustaw_srodowisko_offline(
                kon.cfg,
                kon.conn,
                faktura_id=faktura_id,
                srodowisko=nowe,
                kontekst=kon.kontekst(f"strona: środowisko offline faktury {w.numer}"),
                potwierdzono_zmiane=zmiana,
            )
            return {"tekst": f"Faktura {w.numer}: zapisano środowisko {zapisane}. Dosyłka wyśle ją tylko tam."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "sprzedaz_srodowisko_offline", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Środowisko offline, faktura {w.numer}")
        return _strona_szczegolow(request, kon, faktura_id, wynik=opis, status=kod)


@router.post("/faktury-sprzedaz/{faktura_id}/rodzaj-zal15")
def rodzaj_zal15(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    lp: str = Form(""),
    rodzaj: str = Form(""),
) -> Response:
    """Rodzaj (towar albo usługa) pozycji z załącznikiem nr 15 wystawionej faktury: ta sama funkcja co
    `faktury rodzaj-zal15`. Numer pozycji i rodzaj idzą z formularza bez wartości domyślnej; odmowa usługi
    wraca pełną stroną i nic nie zapisuje."""
    if not lp.strip().isdigit() or int(lp.strip()) < 1:
        raise HTTPException(status_code=400, detail="Numer pozycji (lp) to liczba od 1.")
    with otworz(request, EKRAN) as kon:
        w = _wiersz_faktury(kon, faktura_id)
        numer_lp = int(lp.strip())

        def wykonaj() -> dict[str, Any]:
            polecenia.ustaw_rodzaj_zal15_faktury(
                kon.cfg,
                kon.conn,
                faktura_id=faktura_id,
                lp=numer_lp,
                rodzaj=rodzaj.strip(),
                kontekst=kon.kontekst(f"strona: rodzaj zal. 15 pozycji {numer_lp}, faktura {w.numer}"),
            )
            return {"tekst": f"Faktura {w.numer}: pozycja {numer_lp} oznaczona jako {rodzaj.strip()} z załącznika nr 15."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "sprzedaz_rodzaj_zal15", token_operacji, wykonaj, skrot_danych=request.state.skrot_danych
        )
        opis, kod = widok_wyniku(wynik, stan, f"Rodzaj z załącznika nr 15, faktura {w.numer}")
        return _strona_szczegolow(request, kon, faktura_id, wynik=opis, status=kod)


@router.post("/faktury-sprzedaz/{faktura_id}/ponow-wysylke")
def ponow_wysylke(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    potwierdzenie: str = Form(""),
    forma_zaplaty: str = Form(""),
) -> Response:
    """Ponowienie wysyłki szkicu, którego próba została zamknięta jako nie doszła: ta sama treść XML, ta sama funkcja co
    `faktury ponow-wysylke` i okno. Wysyłka idzie ZLECENIEM workerowi (rodzaj `ksef_ponow_wysylke`), jak dosyłka.
    Dostępność, potwierdzenie i wymagana forma zapłaty (ZAL w spółce, o czym decyduje usługa) sprawdza PRZED kolejką:
    odmowa nic nie zleca."""
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        w = _wiersz_faktury(kon, faktura_id)
        if not w.ponowienie_mozliwe:
            raise HTTPException(
                status_code=400,
                detail=f"Faktura {w.numer} nie ma zamkniętej próby wysyłki do ponowienia. Akcja działa tylko dla "
                "szkicu, którego próba została zamknięta jako nie doszła.",
            )
        srodowisko_proby = w.srodowisko_proby or ""
        sprawdz_potwierdzenie(potwierdzenie, fraza_ponowienia(srodowisko_proby, w.numer))
        forma = forma_zaplaty.strip()
        podsumowanie = polecenia.podsumowanie_ponowienia(
            kon.cfg, kon.conn, faktura_id, kontekst=kon.kontekst(f"strona: ponowienie wysyłki faktury {w.numer}")
        )
        if podsumowanie.forma_zaplaty_wymagana and not forma:
            raise HTTPException(
                status_code=400,
                detail=f"Faktura {w.numer} to zaliczka ZAL w spółce: ponowienie wymaga formy zapłaty, na które konto "
                "wpłynęła zaliczka. Wybierz ją w polu „Forma zapłaty zaliczki” i potwierdź ponownie. Nic nie zlecono.",
            )
        # Forma idzie do zadania tylko wtedy, gdy jest podana: faktura bez formy zostaje przy dotychczasowym zadaniu.
        parametry: dict[str, Any] = {"faktura_id": faktura_id}
        if forma:
            parametry["forma_zaplaty"] = forma
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "ksef_ponow_wysylke",
                parametry,
                kontekst=kon.kontekst(f"strona: ponowienie wysyłki faktury {w.numer} ({srodowisko_proby})"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


@router.post("/faktury-sprzedaz/{faktura_id}/zamknij-szkic")
def zamknij_szkic(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    uzasadnienie: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Zamknięcie szkicu po próbie, której nie da się ponowić: ta sama usługa co `faktury zamknij-szkic` i okno.
    Strona nie ma sieci, więc odpytanie KSeF idzie ZLECENIEM workerowi (rodzaj `ksef_zamknij_szkic`). Dostępność,
    uzasadnienie i pisemne potwierdzenie sprawdza PRZED kolejką: odmowa nic nie zleca."""
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        w = _wiersz_faktury(kon, faktura_id)
        if not w.zamkniecie_mozliwe:
            raise HTTPException(status_code=400, detail=f"Faktury {w.numer} nie da się zamknąć jako szkicu.")
        if not uzasadnienie.strip():
            raise HTTPException(
                status_code=400,
                detail=(
                    "Wpisz uzasadnienie: dlaczego szkic nie będzie dokończony." if w.srodowisko_proby is None
                    else "Wpisz uzasadnienie: co sprawdzono w aplikacji KSeF i dlaczego szkicu nie da się ponowić."
                ),
            )
        srodowisko_proby = w.srodowisko_proby
        sprawdz_potwierdzenie(potwierdzenie, polecenia.fraza_zamkniecia_szkicu(srodowisko_proby, w.numer))
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "ksef_zamknij_szkic",
                {"faktura_id": faktura_id, "uzasadnienie": uzasadnienie.strip(), "potwierdzono": True},
                kontekst=kon.kontekst(
                    f"strona: zamknięcie szkicu {w.numer} ({srodowisko_proby or 'bez próby'})"
                ),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


@router.get("/faktury-sprzedaz/{faktura_id}/pdf")
def pobierz_pdf(request: Request, faktura_id: int) -> Response:
    with otworz(request, EKRAN) as kon:
        w = _wiersz_faktury(kon, faktura_id)
        if not w.sciezka_pdf:
            raise HTTPException(status_code=404, detail="Ta faktura nie ma pliku PDF.")
        return odpowiedz_plikiem(Path(w.sciezka_pdf), korzenie=dozwolone_korzenie(kon.cfg))


def _widok_okresow(propozycja: Any) -> list[dict[str, str]]:
    """Okresy odsetek do tabeli na stronie: jedna stawka w wierszu."""
    return [
        {
            "od": okres.od.isoformat(),
            "do": okres.do.isoformat(),
            "dni": str(okres.dni),
            "stopa": okres.stopa_procent,
            "kwota": kwota(okres.kwota),
        }
        for okres in propozycja.odsetki.okresy
    ]


@router.get("/faktury-sprzedaz/{faktura_id}/wezwanie")
def wezwanie_propozycja(request: Request, faktura_id: int, na_dzien: str = Query("")) -> Response:
    """Wyliczenie wezwania do zapłaty (odsetki ustawowe za opóźnienie
    w transakcjach handlowych, próg rekompensaty i dzień pobrania kursu
    NBP) — niczego nie zapisuje. Kurs NIE jest tu pobierany: sieć idzie
    tylko na polecenie (`kurs nbp`), a do wystawienia trafia kurs
    zatwierdzony przez człowieka."""
    with otworz(request, EKRAN) as kon:
        w = _wiersz_faktury(kon, faktura_id)
        dzien: date | None = None
        if na_dzien.strip():
            dzien = date.fromisoformat(data_iso(na_dzien, "dzień naliczenia"))
        blad = ""
        okresy: list[dict[str, str]] = []
        suma_odsetek = zaleglosc = ""
        prog = dzien_kursu = dzien_publikacji = ""
        ostrzezenia: list[str] = []
        zalozenia: list[str] = []
        try:
            propozycja = polecenia.przygotuj_wezwanie_do_zaplaty(
                kon.cfg,
                kon.conn,
                faktura_id,
                dzien,
                kontekst=kon.kontekst(f"strona: wyliczenie wezwania do zapłaty {w.numer}"),
            )
        except ODMOWY_DOMENOWE as e:
            # Odmowa domeny to wynik strony, nie 500: PodatkiError (brak stawki w
            # rejestrze) i ValueError z odtworzenia XML idą tą samą drogą co POST.
            blad = opis_odmowy(e)
        else:
            okresy = _widok_okresow(propozycja)
            suma_odsetek = kwota(propozycja.odsetki.suma)
            zaleglosc = kwota(propozycja.zaleglosc)
            prog = (
                f"{int(propozycja.rekompensata_euro)} euro "
                f"({propozycja.rekompensata_prog})"
            )
            dzien_kursu = propozycja.dzien_pobrania_kursu.isoformat()
            dzien_publikacji = propozycja.dzien_publikacji_kursu.isoformat()
            ostrzezenia = list(propozycja.ostrzezenia)
            zalozenia = list(propozycja.zalozenia)
    return strona_ekranu(
        request,
        kon,
        "faktury/wezwanie.html",
        {
            "f": {"id": str(w.id), "numer": w.numer},
            "blad": blad,
            "okresy": okresy,
            "zaleglosc": zaleglosc,
            "suma_odsetek": suma_odsetek,
            "prog": prog,
            "dzien_kursu": dzien_kursu,
            "dzien_publikacji": dzien_publikacji,
            "ostrzezenia": ostrzezenia,
            "zalozenia": zalozenia,
            "na_dzien": na_dzien.strip(),
            "token_wystaw": operacje.nowy_token(),
        },
    )


def _opis_wezwania(wynik: Any) -> str:
    opis = (
        f"Zapisano {wynik.sciezka} (zaległość {kwota(wynik.zaleglosc)}, "
        f"odsetki {kwota(wynik.odsetki)}, razem {kwota(wynik.razem)}, "
        f"termin zapłaty {wynik.termin_zaplaty.isoformat()}). Dowód: wpis "
        "wezwanie_wystawiono w dzienniku zdarzeń."
    )
    if wynik.zdanie_o_wczesniejszych is not None:
        opis = f"{opis} {wynik.zdanie_o_wczesniejszych}"
    return opis


@router.post("/faktury-sprzedaz/{faktura_id}/wezwanie/wystaw")
def wystaw_wezwanie(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    na_dzien: str = Form(""),
    rekompensata: str = Form(""),
    kurs: str = Form(""),
    tabela: str = Form(""),
    data_kursu: str = Form(""),
    termin_dni: str = Form(""),
    zalozenia: str = Form(""),
) -> Response:
    """Wystawienie wezwania do zapłaty (PDF + wpis w dzienniku). Kurs
    rekompensaty przychodzi z formularza jako ZATWIERDZONE trzy pola
    (wartość, tabela, dzień publikacji); trasa sam niczego z sieci nie
    pobiera. Założenia wezwania potwierdza się polem `zalozenia`."""
    with otworz(request, EKRAN) as kon:
        w = _wiersz_faktury(kon, faktura_id)
        dzien = date.fromisoformat(data_iso(na_dzien, "dzień naliczenia"))
        try:
            dni = int(termin_dni) if termin_dni.strip() else 7
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Termin zapłaty z wezwania to liczba pełnych dni, np. 7.",
            )
        if dni < 1:
            raise HTTPException(
                status_code=400,
                detail="Termin zapłaty z wezwania liczy się w pełnych dniach i nie może być mniejszy niż 1.",
            )
        z_rekompensata = bool(rekompensata)
        if z_rekompensata and not (kurs.strip() and tabela.strip() and data_kursu.strip()):
            raise HTTPException(
                status_code=400,
                detail=(
                    "Rekompensata wymaga trzech zatwierdzonych pól kursu: "
                    "wartości, numeru tabeli NBP i dnia publikacji."
                ),
            )

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.wystaw_wezwanie_do_zaplaty(
                kon.cfg,
                kon.conn,
                faktura_id,
                na_dzien=dzien,
                z_rekompensata=z_rekompensata,
                kurs_tekst=kurs.strip(),
                tabela=tabela.strip(),
                data_kursu_tekst=data_kursu.strip(),
                termin_dni=dni,
                zalozenia_potwierdzone=bool(zalozenia),
                kontekst=kon.kontekst(f"strona: wystawienie wezwania do zapłaty {w.numer}"),
            )
            return {"wynik": _opis_wezwania(wynik)}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "sprzedaz_wezwanie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Wystawienie wezwania do zapłaty", wynik, stan)


def _opis_dokonczenia(wynik: Any) -> str:
    czesci = []
    if getattr(wynik, "kpir_wpis_id", None) is not None:
        czesci.append(f"wpis KPiR id={wynik.kpir_wpis_id}")
    if getattr(wynik, "dekret_id", None) is not None:
        czesci.append(f"dekret {wynik.dekret_id}")
    if wynik.rejestr_vat_id is not None:
        czesci.append(f"rejestr VAT id={wynik.rejestr_vat_id}")
    niedokonczone = getattr(wynik, "nie_dokonczono", None)
    # Brak to to, czego nie było przed wywołaniem (`faktura` to stan sprzed niego) i czego wywołanie nie zapisało.
    # Wpis KPiR albo dekret liczą się osobno od rejestru VAT: JDG ma wpis, spółka dekret.
    brak_wpisu = wynik.faktura.brak_kpir and getattr(wynik, "kpir_wpis_id", None) is None and getattr(
        wynik, "dekret_id", None
    ) is None
    brak_rejestru = wynik.faktura.brak_rejestru_vat and wynik.rejestr_vat_id is None
    if niedokonczone and (brak_wpisu or brak_rejestru):
        # Zdanie mówi o niedomknięciu tylko wtedy, gdy czegoś brakuje. Ponowienie samego PDF-u albo eksportu ma
        # już wpis i rejestr, więc idzie ścieżką sukcesu z uwagą poniżej.
        tekst = "Księgowanie NIE jest domknięte." + (f" Zapisano: {', '.join(czesci)}." if czesci else "")
    else:
        tekst = "Dokończono księgowanie: " + (", ".join(czesci) if czesci else "nic nie wymagało dopisania") + "."
    odmowa = getattr(wynik, "odmowa_kpir", None)
    if odmowa:
        tekst = f"NIE domknięto: KPiR odmówił. {odmowa} " + tekst
    # Pełny zapis po zatwierdzeniu: błąd eksportu albo PDF-u musi być widoczny, bo inaczej wygląda jak sukces.
    if niedokonczone:
        tekst += f" UWAGA — NIE wszystko dokończone: {niedokonczone}"
    wizualizacja = getattr(wynik, "wizualizacja", None)
    if wizualizacja is not None and wizualizacja.powod_odmowy:
        tekst += f" UWAGA — PDF NIE ZOSTAŁ ODŚWIEŻONY: {wizualizacja.powod_odmowy}"
    return tekst


def _oznaczenia_dokonczenia(
    gtu: str, bez_gtu: str, tp: str | None
) -> tuple[frozenset[str] | None, bool | None]:
    """GTU i TP z formularza dokończenia. Formularz pokazuje te pola tylko przy fakturze bez zapisanych
    oznaczeń. Brak TP w żądaniu znaczy, że bloku nie było: usługa bierze zapisane, a pusty `gtu` jest wtedy bez
    znaczenia. Gdy TP jest, odpowiedź musi być jawna: pusty napis w kodach to nie „bez GTU”, trzeba zaznaczyć
    przycisk."""
    if tp is None:
        if gtu.strip() or bez_gtu.strip():
            raise HTTPException(status_code=400, detail="Formularz GTU i TP jest niekompletny: podaj TP.")
        return None, None
    if bez_gtu.strip():
        if gtu.strip():
            raise HTTPException(
                status_code=400, detail="Pole „GTU”: wpisz kody albo zaznacz brak GTU, nie jedno i drugie."
            )
        gtu_wynik: frozenset[str] = frozenset()
    else:
        if not gtu.strip():
            raise HTTPException(
                status_code=400, detail="Pole „GTU”: podaj kody albo zaznacz, że faktura jest bez GTU."
            )
        try:
            gtu_wynik = polecenia.kody_gtu_z_formularza(gtu)
        except BladFormularzaFakturyError as blad:
            raise HTTPException(status_code=400, detail=str(blad)) from blad
    return gtu_wynik, tak_nie(tp, "Nabywca jest podmiotem powiązanym (TP)")


@router.post("/faktury-sprzedaz/{faktura_id}/kurs")
def uzupelnij_kurs(request: Request, faktura_id: int, token_operacji: str = Form("")) -> Response:
    """Kurs KPiR faktury sprzedaży w walucie bez kursu. Kurs z NBP idzie przez kolejkę (strona nie ma sieci),
    a zapis robi worker tą samą funkcją co CLI `kurs uzupelnij --sprzedaz`."""
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "faktura_sprzedazy_kurs_uzupelnij",
                {"faktura_id": faktura_id, "z_nbp": True},
                kontekst=kon.kontekst(f"strona: kurs NBP faktury sprzedaży id {faktura_id}"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


@router.post("/faktury-sprzedaz/{faktura_id}/dokoncz")
def dokoncz_ksiegowanie(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    termin: str = Form(""),
    gtu: str = Form(""),
    bez_gtu: str = Form(""),
    tp: str | None = Form(None),
    forma_zaplaty: str = Form(""),
) -> Response:
    with otworz(request, EKRAN) as kon:
        termin_iso: str | None = None
        if dostepny(TOR_KSIEGI_HANDLOWE, kon.cfg):
            if not termin.strip():
                raise HTTPException(
                    status_code=400,
                    detail="Podaj termin płatności — dekret zakłada rozrachunek z odbiorcą.",
                )
            termin_iso = data_iso(termin, "termin płatności")
        gtu_wynik, tp_wynik = _oznaczenia_dokonczenia(gtu, bez_gtu, tp)
        # Brak formy przy ZAL w spółce odmawia usługa przed zapisem (`faktury.forma_zaplaty_brak`, liczone przed
        # transakcją dekretu); odmowa domeny zwalnia token. Trasa nie liczy, czy forma jest potrzebna.
        forma = forma_zaplaty.strip() or None

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.dokoncz_ksiegowanie(
                kon.cfg,
                kon.conn,
                faktura_id,
                kontekst=kon.kontekst(f"strona: dokończenie księgowania faktury sprzedaży id {faktura_id}"),
                termin=date.fromisoformat(termin_iso) if termin_iso else None,
                gtu=gtu_wynik,
                tp=tp_wynik,
                forma_zaplaty=forma,
            )
            return {"wynik": _opis_dokonczenia(wynik)}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "sprzedaz_dokoncz", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Dokończenie księgowania", wynik, stan)


@router.post("/faktury-sprzedaz/{faktura_id}/zadekretuj")
def zadekretuj(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    konto_przychodu: str = Form(""),
    termin: str = Form(""),
    forma_zaplaty: str = Form(""),
) -> Response:
    konto = konto_przychodu.strip()
    if not konto:
        raise HTTPException(status_code=400, detail="Podaj konto przychodu.")
    if not termin.strip():
        raise HTTPException(
            status_code=400, detail="Podaj termin płatności — dekret zakłada rozrachunek z odbiorcą."
        )
    termin_iso = data_iso(termin, "termin płatności")
    with otworz(request, EKRAN) as kon:
        if not dostepny(TOR_KSIEGI_HANDLOWE, kon.cfg):
            raise HTTPException(status_code=404, detail="Dekretacja nie istnieje dla księgi tego podmiotu.")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zadekretuj_fakture_sprzedazy(
                kon.cfg,
                kon.conn,
                faktura_id,
                kontekst=kon.kontekst(f"strona: zadekretowanie faktury sprzedaży id {faktura_id}"),
                konto_przychodu=konto,
                termin=date.fromisoformat(termin_iso),
                forma_zaplaty=forma_zaplaty,
            )
            return {"wynik": f"Zadekretowano: dekret {wynik.dekret_id}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "sprzedaz_zadekretuj", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Zadekretowanie faktury sprzedaży", wynik, stan)


#: Rozdzielacze listy odbiorców w polu formularza. Tak samo tolerancyjne
#: jak CLI (`--do` powtórzone), bo pole tekstowe strony jest jedno.
_ROZDZIELACZE_ODBIORCOW = re.compile(r"[,;\s]+")


@router.post("/faktury-sprzedaz/{faktura_id}/email")
def wyslij_email(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    odbiorcy: str = Form(""),
    tresc: str = Form(""),
) -> Response:
    """Zlecenie wysyłki faktury (PDF+XML) e-mailem — WYŁĄCZNIE przez worker
    (rodzaj `faktura_email`), bo strona nie ma sieci. Odmowy usługi (zły
    adres, szkic, odrzucona przez KSeF, brak plików, brak konfiguracji czy
    hasła SMTP) nie da się rzucić przed zleceniem bez wołania usługi, więc
    lecą jako wynik zadania w kolejce; `fragment_zadania` pokaże je tam."""
    token = operacje.sprawdz_token(token_operacji)
    adresy = [a for a in _ROZDZIELACZE_ODBIORCOW.split(odbiorcy) if a]
    if not adresy:
        return fragment_zadania(request, None, blad="Podaj co najmniej jednego odbiorcę.", status=400)
    with otworz(request, EKRAN) as kon:
        _wiersz_faktury(kon, faktura_id)
        # Wysyłka e-mailem: bez skrótu danych. Token idzie do kolejki (UNIQUE token_operacji), więc ten sam token
        # z innymi danymi to konflikt, a nie drugie zlecenie wysyłki.
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "faktura_email",
                {"faktura_id": faktura_id, "odbiorcy": adresy, "tresc": tresc or None},
                kontekst=kon.kontekst("strona: wysyłka faktury e-mailem"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)



@router.post("/faktury-sprzedaz/szablony/{szablon_id}/zatrzymaj")
def zatrzymaj_szablon_cykliczny(
    request: Request, szablon_id: str, token_operacji: str = Form("")
) -> Response:
    """Zatrzymanie szablonu faktury cyklicznej: zapis zostaje, nowe plany z niego przestaja powstawac.
    Ta sama usluga co `faktury cykliczne zatrzymaj` i okno. Odmowa uslugi zwalnia token."""
    identyfikator = liczba_calkowita(szablon_id, "szablon")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            szablon = polecenia.zatrzymaj_szablon_cykliczny(
                kon.cfg,
                kon.conn,
                identyfikator,
                kontekst=kon.kontekst(f"strona: zatrzymanie szablonu cyklicznego nr {identyfikator}"),
            )
            return {"wynik": f"Szablon nr {szablon.id} ({szablon.nazwa}) zatrzymany."}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, f"szablon_zatrzymaj:{identyfikator}", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Zatrzymanie szablonu", wynik, stan_operacji)


@router.post("/faktury-sprzedaz/szablony/{szablon_id}/wznow")
def wznow_szablon_cykliczny(
    request: Request, szablon_id: str, token_operacji: str = Form("")
) -> Response:
    """Powrot zatrzymanego szablonu do uzycia. Ta sama usluga co `faktury cykliczne wznow` i okno."""
    identyfikator = liczba_calkowita(szablon_id, "szablon")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            szablon = polecenia.wznow_szablon_cykliczny(
                kon.cfg,
                kon.conn,
                identyfikator,
                kontekst=kon.kontekst(f"strona: wznowienie szablonu cyklicznego nr {identyfikator}"),
            )
            return {"wynik": f"Szablon nr {szablon.id} ({szablon.nazwa}) aktywny."}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, f"szablon_wznow:{identyfikator}", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Wznowienie szablonu", wynik, stan_operacji)


@router.post("/faktury-sprzedaz/szablony/{szablon_id}/znaczniki")
def ustaw_znaczniki_szablonu_cyklicznego(
    request: Request,
    szablon_id: str,
    token_operacji: str = Form(""),
    jst: str = Form(""),
    jst_nip: str = Form(""),
    jst_nazwa: str = Form(""),
    gv: str = Form(""),
    gv_nip: str = Form(""),
    gv_nazwa: str = Form(""),
) -> Response:
    """Odpowiedzi JST i GV szablonu cyklicznego (Podmiot3): ta sama usluga co `faktury cykliczne znaczniki` i okno.
    Puste wybory tak/nie przechodza do uslugi jako brak odpowiedzi, a usluga odmawia z komunikatem."""
    identyfikator = liczba_calkowita(szablon_id, "szablon")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik_zapisu = polecenia.ustaw_znaczniki_szablonu_cyklicznego(
                kon.cfg,
                kon.conn,
                identyfikator,
                kontekst=kon.kontekst(f"strona: znaczniki szablonu cyklicznego nr {identyfikator}"),
                jst=jst.strip(),
                jst_nip=jst_nip.strip(),
                jst_nazwa=jst_nazwa.strip(),
                gv=gv.strip(),
                gv_nip=gv_nip.strip(),
                gv_nazwa=gv_nazwa.strip(),
            )
            return {"wynik": polecenia.opis_zapisu_znacznikow(wynik_zapisu)}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, f"szablon_znaczniki:{identyfikator}", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych, ustawia_stan=True,
        )
    return odpowiedz_operacji(request, "Znaczniki szablonu", wynik, stan_operacji)


@router.post("/faktury-sprzedaz/nowa/odepnij-zastepowana")
def odepnij_zastepowana_od_szkicu(
    request: Request, token_operacji: str = Form(""), rok: str = Form("")
) -> Response:
    """Zdjęcie ze szkicu wskazania zastępowanej faktury. Ta sama usługa co `faktury odepnij-zastepowana` i okno."""

    def wykonaj(kon: KontekstEkranu) -> str:
        rok_szkicu = rok_z_napisu(rok, kon.rok_biezacy)
        wynik = polecenia.odepnij_zastepowana_od_szkicu(
            kon.cfg,
            kon.conn,
            rok=rok_szkicu,
            seria="FV",
            kontekst=kon.kontekst(f"strona: odpięcie szkicu od zastępowanej faktury, rok {rok_szkicu}"),
        )
        return (
            f"Szkic {wynik.szkic_numer} nie zastępuje już faktury {wynik.odpieta_od_numeru}. "
            "Numer szkicu zostaje; wystaw fakturę ponownie."
        )

    return uruchom(
        request,
        EKRAN,
        operacja="kreator_odepnij_zastepowana",
        tytul="Odpięcie szkicu od zastępowanej faktury",
        token=token_operacji,
        wykonaj=wykonaj,
        # Szkic może być z poprzedniego roku, więc kreator otwiera się z powrotem na jego roku.
        odswiez="/faktury-sprzedaz/nowa" + (f"?rok={int(rok)}" if rok.strip().isdecimal() else ""),
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/faktury-sprzedaz/pozycje/dodaj")
def dodaj_pozycje_kartoteki(
    request: Request,
    token_operacji: str = Form(""),
    nazwa: str = Form(""),
    jm: str = Form(""),
    cena_netto: str = Form(""),
    stawka_vat: str = Form(""),
    zalacznik_15: str = Form(""),
    towar_zal15: str = Form(""),
) -> Response:
    """Definicja pozycji kartoteki: ta sama usluga co `pozycje dodaj` i okno. Pola bez wartosci
    domyslnych; odmowe z nazwa pola daje usluga, a odmowa zwalnia token."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            numer = polecenia.dodaj_pozycje_kartoteki(
                kon.cfg,
                kon.conn,
                nazwa=nazwa.strip(),
                jm=jm.strip(),
                cena_netto=cena_netto.strip(),
                stawka_vat=stawka_vat.strip(),
                zalacznik_15=zalacznik_15 == "1",
                towar_zal15=towar_zal15.strip() or None,
                kontekst=kon.kontekst(f"strona: pozycja kartoteki {nazwa.strip()}"),
            )
            return {"wynik": f"Zapisano pozycję kartoteki nr {numer}: {nazwa.strip()}."}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, "pozycje_dodaj", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Pozycja kartoteki", wynik, stan_operacji)


@router.post("/faktury-sprzedaz/pozycje/{pozycja_id}/cena")
def ustaw_cene_pozycji_kartoteki(
    request: Request, pozycja_id: str, token_operacji: str = Form(""), cena_netto: str = Form("")
) -> Response:
    """Zmiana ceny definicji (wpis przed/po robi usluga). Ta sama co `pozycje cena`."""
    identyfikator = liczba_calkowita(pozycja_id, "pozycja")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            pozycja = polecenia.ustaw_cene_pozycji_kartoteki(
                kon.cfg,
                kon.conn,
                identyfikator,
                cena_netto.strip(),
                kontekst=kon.kontekst(f"strona: cena pozycji kartoteki nr {identyfikator}"),
            )
            return {"wynik": f"Cena pozycji nr {pozycja.id} ({pozycja.nazwa}): {pozycja.cena_netto} netto."}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, f"pozycja_cena:{identyfikator}", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych, ustawia_stan=True,
        )
    return odpowiedz_operacji(
        request, "Cena pozycji kartoteki", wynik, stan_operacji
    )


@router.post("/faktury-sprzedaz/pozycje/{pozycja_id}/stan")
def zmien_stan_pozycji_kartoteki(
    request: Request, pozycja_id: str, token_operacji: str = Form(""), aktywna: str = Form("")
) -> Response:
    """Wycofanie definicji z uzycia albo powrot do uzycia. Ta sama co `pozycje aktywuj|dezaktywuj`."""
    identyfikator = liczba_calkowita(pozycja_id, "pozycja")
    ma_byc_aktywna = aktywna == "1"
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            pozycja = polecenia.zmien_stan_pozycji_kartoteki(
                kon.cfg,
                kon.conn,
                identyfikator,
                aktywna=ma_byc_aktywna,
                kontekst=kon.kontekst(f"strona: stan pozycji kartoteki nr {identyfikator}"),
            )
            stan = "aktywna" if pozycja.aktywna else "nieaktywna"
            return {"wynik": f"Pozycja nr {pozycja.id} ({pozycja.nazwa}) {stan}."}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, f"pozycja_stan:{identyfikator}", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(
        request, "Stan pozycji kartoteki", wynik, stan_operacji
    )


@router.post("/faktury-sprzedaz/szablony")
def dodaj_szablon_cykliczny(
    request: Request,
    token_operacji: str = Form(""),
    nazwa: str = Form(""),
    nabywca_nip: str = Form(""),
    nabywca_nazwa: str = Form(""),
    nabywca_adres_l1: str = Form(""),
    nabywca_adres_l2: str = Form(""),
    tryb_vat: str = Form(""),
    miejsce_wystawienia: str = Form(""),
    sprzedawca_adres_l1: str = Form(""),
    sprzedawca_adres_l2: str = Form(""),
    termin_platnosci_dni: str = Form(""),
    co_ile_miesiecy: str = Form(""),
    dzien_wystawienia: str = Form(""),
    od: str = Form(""),
    gtu: str = Form(""),
    tp: str = Form(""),
    usluga_budowlana: str = Form(""),
    usluga_art19a_5pkt4: str = Form(""),
    usluga_okresowa: str = Form(""),
    usluga_art19a_ust3_4: str = Form(""),
    okres: str = Form(""),
    jst: str = Form(""),
    jst_nip: str = Form(""),
    jst_nazwa: str = Form(""),
    gv: str = Form(""),
    gv_nip: str = Form(""),
    gv_nazwa: str = Form(""),
    pozycja_nazwa: str = Form(""),
    pozycja_ilosc: str = Form(""),
    pozycja_jm: str = Form(""),
    pozycja_cena_netto: str = Form(""),
    pozycja_stawka_vat: str = Form(""),
    pozycja_zalacznik_15: str = Form(""),
    pozycja_towar_zal15: str = Form(""),
) -> Response:
    """Nowy szablon faktury cyklicznej: ta sama usluga co `faktury cykliczne dodaj` i okno. Trasa
    zamienia tylko liczby, daty i wybory tak/nie z formularza; kazde pole bez wartosci domyslnej
    waliduje usluga albo ta trasa. GTU jest opcjonalne (puste = bez GTU), TP i znaczniki uslugi
    (budowlana, art. 19a ust. 5 pkt 4, okresowa) nie maja wartosci domyslnej. Odmowa zwalnia token, bo nic nie zostalo zapisane."""
    liczba_terminu = None if not termin_platnosci_dni.strip() else liczba_calkowita(termin_platnosci_dni, "termin")
    miesiace = liczba_calkowita(co_ile_miesiecy, "co ile miesięcy")
    dzien = liczba_calkowita(dzien_wystawienia, "dzień wystawienia")
    data_od = data_iso(od, "początek")
    tp_wybor = tak_nie(tp, "Nabywca jest podmiotem powiązanym (TP)")
    usluga_wybor = tak_nie(usluga_budowlana, "Usługa budowlana lub budowlano-montażowa")
    art19a_wybor = tak_nie(usluga_art19a_5pkt4, "Usługa z art. 19a ust. 5 pkt 4")
    okresowa_wybor = tak_nie(usluga_okresowa, "Usługa rozliczana w okresach (art. 14 ust. 1e PIT)")
    art19a34_wybor = tak_nie(usluga_art19a_ust3_4, "Usługa z art. 19a ust. 3 i 4")
    pozycje = [
        {
            "nazwa": pozycja_nazwa.strip(),
            "ilosc": pozycja_ilosc.strip(),
            "jm": pozycja_jm.strip(),
            "cena_netto": pozycja_cena_netto.strip(),
            "stawka_vat": pozycja_stawka_vat.strip(),
            "zalacznik_15": pozycja_zalacznik_15 == "1",
            "towar_zal15": pozycja_towar_zal15.strip() or None,
        }
    ]
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            szablon_id = polecenia.dodaj_szablon_cykliczny(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: szablon cykliczny {nazwa.strip()}"),
                nazwa=nazwa.strip(),
                nabywca_nip=nabywca_nip.strip(),
                nabywca_nazwa=nabywca_nazwa.strip(),
                nabywca_adres_l1=nabywca_adres_l1.strip(),
                nabywca_adres_l2=nabywca_adres_l2.strip(),
                tryb_vat=tryb_vat.strip(),
                miejsce_wystawienia=miejsce_wystawienia.strip(),
                sprzedawca_adres_l1=sprzedawca_adres_l1.strip(),
                sprzedawca_adres_l2=sprzedawca_adres_l2.strip(),
                termin_platnosci_dni=liczba_terminu,
                pozycje=pozycje,
                co_ile_miesiecy=miesiace,
                dzien_wystawienia=dzien,
                od=date.fromisoformat(data_od),
                gtu=gtu.strip(),
                tp=tp_wybor,
                usluga_budowlana=usluga_wybor,
                usluga_art19a_5pkt4=art19a_wybor,
                usluga_okresowa=okresowa_wybor,
                usluga_art19a_ust3_4=art19a34_wybor,
                okres_regula=okres.strip().replace("-", "_") or None,
                jst=jst.strip(),
                jst_nip=jst_nip.strip(),
                jst_nazwa=jst_nazwa.strip(),
                gv=gv.strip(),
                gv_nip=gv_nip.strip(),
                gv_nazwa=gv_nazwa.strip(),
            )
            return {"wynik": f"Zapisano szablon cykliczny nr {szablon_id}: {nazwa.strip()}."}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust, "szablon_dodaj", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Szablon cykliczny", wynik, stan_operacji)
