"""Kontrahenci (ekran `kontrahenci`,): lista z cache, sprawdzenie NIP na
białej liście VAT, „Do zapłaty — rachunki do sprawdzenia”, audyt rachunków
oraz sprawdzenie kontrahenta w REGON (GUS BIR1) i w VIES.

Odczyt idzie przez te same adaptery co okno. Cztery operacje wymagają
sieci (wykazpodatnikowvat.mf.gov.pl, GUS BIR1, VIES), więc strona ich nie wykonuje:
trasa tylko ZLECA zadanie kolejki (`kontrahent_sprawdz`,
`rachunek_dostawcy_sprawdz`, `kontrahent_gus_sprawdz`,
`kontrahent_vies_sprawdz`) z jednorazowym tokenem, a stan zadania odpytuje
`GET /zadania/{token}`. Dane do zlecenia „rachunek” (NIP dostawcy, kwota
brutto) trasa bierze z listy „Do zapłaty”, nigdy z formularza:
formularz podaje tylko numer faktury i numer rachunku z dokumentu.

Brak łączności z MF, GUS albo VIES nie zasłania reszty ekranu: lista
kontrahentów, „Do zapłaty”, audyt rachunków i historia pochodzą z lokalnej
bazy.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError, NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.kontrahenci.gus import SRODOWISKA
from eliczydlo.uslugi import kolejka
from eliczydlo.web import operacje
from eliczydlo.podatki import rejestr_regul
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, sprawdz_potwierdzenie, strona_ekranu
from eliczydlo.web.srodowisko_ksef import srodowisko_ksef
from eliczydlo.web.trasy.faktury_sprzedaz import fraza_wysylki
from eliczydlo.web.formaty import kwota, tekst
from eliczydlo.web.operacje import sprawdz_token
from eliczydlo.web.trasy.zadania import fragment_zadania
from eliczydlo.web.wynik_operacji import data_iso, liczba_calkowita, odpowiedz_operacji

if TYPE_CHECKING:
    from eliczydlo.uslugi.kontrahenci import FakturaDoSprawdzenia, FakturaZZaplataBezRachunku

router = APIRouter()
EKRAN = Ekran(klucz="kontrahenci", sciezka="/kontrahenci")

#: Próg „zweryfikowany dawno” z okna (`gui.model_kontrahenci`): biała lista
#: jest wiążąca na dzień TRANSAKCJI, nie na dzień zapisu, więc stary zapis
#: trzeba sprawdzić ponownie przed kolejną fakturą.
PROG_PRZESTARZALY_DNI = 30

#: Etykiety stanu rachunku — te same trzy wartości co
#: `uslugi.bank.WierszRachunku.biala_lista_status` i okno.
ETYKIETY_STANU_RACHUNKU = {
    "zweryfikowany": "Zweryfikowany",
    "poza_weryfikacja": "Poza wykazem",
    "niesprawdzony": "Niesprawdzony (błąd zapytania)",
}

#: Rodzaj plakietki stanu rachunku na stronie (zielona / czerwona / pomarańczowa).
RODZAJE_STANU_RACHUNKU = {"zweryfikowany": "ok", "poza_weryfikacja": "blad", "niesprawdzony": "uwaga"}

#: Rodzaj plakietki statusu VAT kontrahenta; inny napis (np. „(nieznany)”) zostaje neutralny.
RODZAJE_STATUSU_VAT = {"Czynny": "ok", "Zwolniony": "info", "Niezarejestrowany": "blad"}


def tekst_daty(data_zapisu: str, dzisiaj: date) -> tuple[str, bool]:
    """`("2026-03-01 (30 dni temu)", przestarzaly)` jak w oknie; zapis,
    którego nie da się odczytać jako daty, zostaje bez dopisku."""
    try:
        dni = (dzisiaj - date.fromisoformat(data_zapisu)).days
    except ValueError:
        return data_zapisu, False
    if dni <= 0:
        return f"{data_zapisu} (dziś)", False
    return f"{data_zapisu} ({dni} dni temu)", dni > PROG_PRZESTARZALY_DNI


def _listy_zaplat(kon: KontekstEkranu, dzisiaj: date) -> dict[str, Any]:
    """Bloki „Do zapłaty” i cofnięcia z tych samych usług co okno. Strona i odpowiedź po zapłacie albo cofnięciu
    składają je tym samym kodem, więc po zmianie zapisu dostają tę samą listę."""
    do_zaplaty = polecenia.pobierz_do_zaplaty(
        kon.cfg, kon.conn, data_platnosci=dzisiaj, kontekst=kon.kontekst("kontrahenci")
    )
    widok_do_zaplaty = [
        {
            "id": str(p.faktura.faktura_zakupu_id),
            "faktura": p.faktura.numer_faktury,
            "dostawca": p.faktura.sprzedawca_nazwa,
            # Faktura bez NIP sprzedawcy zostaje na liście, ale bez pola NIP i bez sprawdzenia rachunku.
            "nip": p.faktura.sprzedawca_nip or "",
            "brutto": kwota(p.faktura.brutto) if p.faktura.waluta == "PLN" else p.faktura.opis_brutto,
            "brutto_opis": p.faktura.opis_brutto,
            "oznaczenie": p.oznaczenie_sprawdzenia,
            "wystawiona": p.faktura.data_wystawienia,
            "tytul": p.tekst_tytulu,
            "mpp": p.komunikat_mpp or "",
            "ostrzezenia": p.ostrzezenia,
            "art108g": p.obowiazek_108g.zdanie,
            "token": operacje.nowy_token(),
        }
        for p in do_zaplaty
    ]
    # Cofnięcie idzie z osobnej listy: pełnej pomyłkowej zapłaty nie ma już w „Do zapłaty”. Każdy wiersz niesie
    # id wpisu, bo cofnięcie dotyczy konkretnego zapisu, a nie samej faktury.
    widok_do_cofniecia = [
        {
            "wpis_id": str(f.wpis_id),
            "faktura": f.numer_faktury,
            "dostawca": f.sprzedawca_nazwa,
            "data": f.data_ostatniej.isoformat(),
            "kwota": kwota(f.kwota_ostatniej),
        }
        for f in polecenia.pobierz_faktury_z_zaplata_bez_rachunku(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kontrahenci: zapłaty bez rachunku do cofnięcia")
        )
    ]
    widok_zawiadomien = [
        {
            "id": str(z.id),
            "nip": z.nip,
            "rachunek": z.rachunek,
            "data": z.data_zlozenia.isoformat(),
            "token": operacje.nowy_token(),
        }
        for z in polecenia.pobierz_zawiadomienia_zaw_nr(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kontrahenci: zapisane zawiadomienia ZAW-NR")
        )
    ]
    widok_zbiorcze: list[dict[str, str]] = []
    for p in do_zaplaty:
        zbiorczy = p.przelew_zbiorczy
        if zbiorczy is not None and p.faktura.sprzedawca_nip not in {w["nip"] for w in widok_zbiorcze}:
            widok_zbiorcze.append({"nip": p.faktura.sprzedawca_nip, "tytul": zbiorczy.tytul, "zdanie": zbiorczy.zdanie})
    return {
        "do_zaplaty": widok_do_zaplaty,
        "zbiorcze_do_zaplaty": widok_zbiorcze,
        "do_cofniecia": widok_do_cofniecia,
        "zawiadomienia_zaw_nr": widok_zawiadomien,
    }


def _kontekst_listy(kon: KontekstEkranu) -> dict[str, Any]:
    """Kontekst bloków listy w odpowiedzi po udanym zapisie: świeże dane, nowy token cofnięcia i `csrf` formularzy."""
    return {
        **_listy_zaplat(kon, kon.teraz.date()),
        "csrf": kon.csrf,
        "token_cofnij_zaplate": operacje.nowy_token(),
        # Formularze zapłat są w `#blok-zaplat`, który odpowiedź podmienia w całości, więc dostają świeże tokeny.
        "token_zaw_nr": operacje.nowy_token(),
        "token_zaplata": operacje.nowy_token(),
        "token_identyfikator": operacje.nowy_token(),
        "fraza_identyfikator": fraza_wysylki(srodowisko_ksef(kon.sesja, kon.cfg), kon.cfg.firma_nip),
        "odswiez_listy": True,
    }


@router.get("/kontrahenci")
def kontrahenci(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dzisiaj = kon.teraz.date()
        okres = dzisiaj.strftime("%Y-%m")
        kontekst = kon.kontekst("kontrahenci")
        lista = polecenia.pobierz_kontrahentow(kon.cfg, kon.conn, kontekst=kontekst)
        listy = _listy_zaplat(kon, dzisiaj)
        wiersze = polecenia.pobierz_wiersze_kontrahentow(kon.cfg, kon.conn, kontekst=kontekst)
        sprawdzone, ostrzezenie, niesprawdzone = polecenia.pobierz_liczniki_bialej_listy(
            kon.cfg, kon.conn, kontekst=kontekst, okres=okres
        )
        widok_listy = []
        for k in lista:
            # Data to dzień sprawdzenia statusu w wykazie, nie data ręcznej edycji karty.
            data, przestarzaly = (
                tekst_daty(k.data_statusu, dzisiaj)
                if k.data_statusu is not None
                else (("nie sprawdzano" if k.status_vat is None else "data nieznana"), k.status_vat is not None)
            )
            widok_listy.append(
                {
                    "nip": k.nip,
                    "nazwa": k.nazwa or "",
                    "adres": k.adres or "",
                    "status_vat": k.status_vat or "(nieznany)",
                    "status_rodzaj": RODZAJE_STATUSU_VAT.get(k.status_vat or "", "neutralny"),
                    "data": data,
                    "przestarzaly": przestarzaly,
                }
            )
        rachunki = [
            {
                "nip": w.nip,
                "nazwa": w.nazwa or "",
                "rachunek": r.rachunek,
                "stan": ETYKIETY_STANU_RACHUNKU.get(r.stan, r.stan),
                "stan_rodzaj": RODZAJE_STANU_RACHUNKU.get(r.stan, "neutralny"),
                "data": r.data_sprawdzenia,
            }
            for w in wiersze
            for r in w.rachunki
        ]
    return strona_ekranu(
        request,
        kon,
        "kontrahenci/lista.html",
        {
            "okres": okres,
            "dzisiaj": dzisiaj.isoformat(),
            # Nagłówek listy podaje próg z tego samego rejestru co ocena faktur na liście (art. 19 pkt 2 Prawa przedsiębiorców).
            "prog_transakcji": rejestr_regul.liczba_tekst(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, dzisiaj),
            "liczniki": {
                "sprawdzone": str(sprawdzone),
                "ostrzezenie": str(ostrzezenie),
                "niesprawdzone": str(niesprawdzone),
            },
            "kontrahenci": widok_listy,
            "sa_przestarzale": any(k["przestarzaly"] for k in widok_listy),
            **listy,
            "rachunki": rachunki,
            "token_nip": operacje.nowy_token(),
            "token_gus": operacje.nowy_token(),
            "token_vies": operacje.nowy_token(),
            "token_zaw_nr": operacje.nowy_token(),
            "token_zaplata": operacje.nowy_token(),
            "token_cofnij_zaplate": operacje.nowy_token(),
            "token_dodaj": operacje.nowy_token(),
            "token_identyfikator": operacje.nowy_token(),
            "fraza_identyfikator": fraza_wysylki(srodowisko_ksef(kon.sesja, kon.cfg), kon.cfg.firma_nip),
        },
    )


@router.get("/kontrahenci/historia")
def historia(request: Request, nip: str = "", rachunek: str = "") -> Response:
    nip = nip.strip()
    rachunek = rachunek.strip()
    if not nip or not rachunek:
        raise HTTPException(status_code=400, detail="Podaj NIP i numer rachunku.")
    with otworz(request, EKRAN) as kon:
        wpisy = polecenia.pobierz_historie_weryfikacji_rachunku(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kontrahenci: historia weryfikacji"), nip=nip, rachunek=rachunek
        )
        widok = []
        for w in wpisy:
            if w.przypisany is None:
                stan, rodzaj = f"BŁĄD zapytania: {w.blad or 'nieznany'}", "uwaga"
            elif w.przypisany:
                stan, rodzaj = "w wykazie (zweryfikowany)", "ok"
            else:
                stan, rodzaj = "POZA wykazem", "blad"
            widok.append(
                {"data": w.data_sprawdzenia, "stan": stan, "stan_rodzaj": rodzaj, "request_id": tekst(w.request_id)}
            )
    return strona_ekranu(
        request,
        kon,
        "kontrahenci/historia.html",
        {"nip": nip, "rachunek": rachunek, "wpisy": widok},
    )


def _blad_zlecenia(request: Request, blad: KolejkaError) -> Response:
    status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
    return fragment_zadania(request, None, blad=str(blad), status=status)


@router.post("/kontrahenci/sprawdz-nip")
def sprawdz_nip(
    request: Request,
    token_operacji: str = Form(""),
    nip: str = Form(""),
    data_sprzedazy: str = Form(""),
) -> Response:
    """Sprawdza NIP na dzień sprzedaży z kreatora faktury (art. 21 ust. 1 ustawy o VAT) albo, bez daty, na dziś
    jak lista kontrahentów. Wykaz nie podaje stanu na dzień przyszły, więc dla takiej daty nic nie zleca."""
    token = sprawdz_token(token_operacji)
    nip = nip.strip()
    if not nip:
        return fragment_zadania(request, None, blad="Podaj NIP przed sprawdzeniem.", status=400)
    with otworz(request, EKRAN) as kon:
        dzis = kon.teraz.date()
        na_dzien = dzis
        if data_sprzedazy.strip():
            try:
                na_dzien = date.fromisoformat(data_sprzedazy.strip())
            except ValueError:
                return fragment_zadania(request, None, blad="Data sprzedaży ma format RRRR-MM-DD.", status=400)
            if na_dzien > dzis:
                return fragment_zadania(
                    request,
                    None,
                    blad=(
                        f"Data sprzedaży {na_dzien.isoformat()} jest w przyszłości: wykaz nie podaje stanu na ten dzień, "
                        "więc NIP sprawdź w dniu dostawy."
                    ),
                    status=400,
                )
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "kontrahent_sprawdz",
                {"nip": nip, "na_dzien": na_dzien.isoformat()},
                kontekst=kon.kontekst(f"strona: sprawdzenie kontrahenta {nip} na białej liście na {na_dzien.isoformat()}"),
            )
        except KolejkaError as blad:
            return _blad_zlecenia(request, blad)
    return fragment_zadania(request, zadanie)


@router.post("/kontrahenci/sprawdz-rachunek")
def sprawdz_rachunek(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu_id: str = Form(""),
    rachunek: str = Form(""),
) -> Response:
    token = sprawdz_token(token_operacji)
    faktura_id = liczba_calkowita(faktura_zakupu_id, "faktura")
    rachunek = rachunek.strip()
    if not rachunek:
        # Wykaz odpowiada o KONKRETNY numer, na który ma iść przelew.
        return fragment_zadania(request, None, blad="Wpisz numer rachunku z faktury.", status=400)
    with otworz(request, EKRAN) as kon:
        faktura = _faktura_z_listy(kon, faktura_id)
        if faktura is None:
            return fragment_zadania(request, None, blad="Tej faktury nie ma na liście do zapłaty.", status=404)
        # Faktura bez NIP sprzedawcy nie ma rachunku, z którym wykaz może odpowiedzieć, więc nie ma czego zlecać.
        if not faktura.sprzedawca_nip:
            return fragment_zadania(
                request, None, blad="Faktura nie ma NIP sprzedawcy, więc jej rachunku nie sprawdza się w wykazie.", status=400
            )
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "rachunek_dostawcy_sprawdz",
                {
                    "nip": faktura.sprzedawca_nip,
                    "rachunek": rachunek,
                    "faktura_zakupu_id": faktura.faktura_zakupu_id,
                    # Bez kursu NBP program nie zna kwoty w złotych: kwota zostaje pusta, a sprawdzenie idzie dalej.
                    **({} if faktura.brutto_pln is None else {"kwota": str(faktura.brutto_pln)}),
                },
                kontekst=kon.kontekst(
                    f"strona: sprawdzenie rachunku dostawcy przed zapłatą faktury {faktura.numer_faktury}"
                ),
            )
        except KolejkaError as blad:
            return _blad_zlecenia(request, blad)
    return fragment_zadania(request, zadanie)


def _faktura_z_listy(kon: KontekstEkranu, faktura_id: int) -> FakturaDoSprawdzenia | None:
    """Faktura z listy „Do zapłaty” albo `None`. ZAW-NR, zapłata gotówką, cofnięcie i komunikat
    kosztu idą tylko z tej listy, tak samo jak w oknie: numer i NIP sprzedawcy biorą się
    z danych faktury, nie z formularza."""
    pozycja = polecenia.pobierz_faktura_do_zaplaty(
        kon.cfg,
        kon.conn,
        faktura_id,
        data_platnosci=kon.teraz.date(),
        kontekst=kon.kontekst("kontrahenci: faktura do zapłaty"),
    )
    return None if pozycja is None else pozycja.faktura


def _zaplata_z_listy(kon: KontekstEkranu, wpis_id: int) -> FakturaZZaplataBezRachunku | None:
    """Pozycja listy cofnięć o tym wpisie zapłaty albo `None`: ta sama lista co okno."""
    for f in polecenia.pobierz_faktury_z_zaplata_bez_rachunku(
        kon.cfg, kon.conn, kontekst=kon.kontekst("kontrahenci: zapłaty bez rachunku do cofnięcia")
    ):
        if f.wpis_id == wpis_id:
            return f
    return None


@router.post("/kontrahenci/dodaj")
def dodaj_kontrahenta(
    request: Request,
    token_operacji: str = Form(""),
    nip: str = Form(""),
    nazwa: str = Form(""),
    adres: str = Form(""),
) -> Response:
    """Ręczna karta kontrahenta: ta sama usługa co okno i `kontrahenci dodaj`. Walidację NIP, nazwy
    i adresu robi usługa, a odmowa zwalnia token, bo nic nie zostało zapisane."""
    token = sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.zapisz_kontrahenta(
                kon.cfg,
                kon.conn,
                nip=nip.strip(),
                nazwa=nazwa.strip(),
                adres=adres.strip(),
                kontekst=kon.kontekst("strona: dodanie kontrahenta"),
            )
            return {"wynik": f"Zapisano kontrahenta NIP {nip.strip()}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"kontrahenci_dodaj:{nip.strip()}",
            token,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Dodanie kontrahenta", wynik, stan)


@router.post("/kontrahenci/zaw-nr")
def zapisz_zaw_nr(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu_id: str = Form(""),
    rachunek: str = Form(""),
    data_zlozenia: str = Form(""),
) -> Response:
    token = sprawdz_token(token_operacji)
    faktura_id = liczba_calkowita(faktura_zakupu_id, "faktura")
    rachunek = rachunek.strip()
    if not rachunek:
        raise HTTPException(status_code=400, detail="Wpisz numer rachunku, na który zapłacono.")
    dzien = data_iso(data_zlozenia, "data złożenia ZAW-NR")
    with otworz(request, EKRAN) as kon:
        faktura = _faktura_z_listy(kon, faktura_id)
        if faktura is None:
            raise HTTPException(status_code=404, detail="Tej faktury nie ma na liście do zapłaty.")

        def wykonaj() -> dict[str, str]:
            polecenia.zapisz_zawiadomienie_zaw_nr(
                kon.cfg,
                kon.conn,
                faktura.sprzedawca_nip,
                rachunek,
                date.fromisoformat(dzien),
                kontekst=kon.kontekst(f"strona: ZAW-NR dla rachunku dostawcy faktury {faktura.numer_faktury}"),
            )
            return {
                "wynik": "Zapisano złożenie ZAW-NR dla rachunku dostawcy faktury "
                f"{faktura.numer_faktury} z dnia {dzien}."
            }

        # Odmowa usługi przed zapisem (zły rachunek) zwalnia token, bo nic nie zostało zapisane.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"kontrahenci_zaw_nr:{faktura_id}",
            token,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        # Po zapisie odpowiedź podmienia blok zapisanych ZAW-NR, żeby nowy wpis był widoczny bez odświeżania strony.
        kontekst = None if "blad" in wynik else _kontekst_listy(kon)
    return odpowiedz_operacji(
        request,
        "Zawiadomienie ZAW-NR",
        wynik,
        stan,
        szablon="kontrahenci/_wynik_zaplat.html",
        kontekst=kontekst,
    )


@router.post("/kontrahenci/zaw-nr/usun")
def usun_zaw_nr(
    request: Request,
    token_operacji: str = Form(""),
    zawiadomienie_id: str = Form(""),
    powod: str = Form(""),
) -> Response:
    """Usuwa błędnie wpisane ZAW-NR: ta sama usługa co okno i `kontrahenci zaw-nr-usun`. Powód jest obowiązkowy."""
    token = sprawdz_token(token_operacji)
    numer = liczba_calkowita(zawiadomienie_id, "zawiadomienie ZAW-NR")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.usun_zawiadomienie_zaw_nr(
                kon.cfg,
                kon.conn,
                numer,
                powod,
                kontekst=kon.kontekst(f"strona: usunięcie zawiadomienia ZAW-NR nr {numer}"),
            )
            return {"wynik": f"Usunięto zawiadomienie ZAW-NR nr {numer}. Koszt wraca do oceny bez niego."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"kontrahenci_zaw_nr_usun:{numer}",
            token,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        kontekst = None if "blad" in wynik else _kontekst_listy(kon)
    return odpowiedz_operacji(
        request,
        "Usunięcie ZAW-NR",
        wynik,
        stan,
        szablon="kontrahenci/_wynik_zaplat.html",
        kontekst=kontekst,
    )


@router.post("/kontrahenci/zaplata-bez-rachunku")
def zapisz_zaplate_bez_rachunku(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu_id: str = Form(""),
    data_zaplaty: str = Form(""),
    kwota_zl: str = Form("", alias="kwota"),
) -> Response:
    token = sprawdz_token(token_operacji)
    # Pusty wybór to pomyłka formularza (opcja „wybierz fakturę”), więc zdanie dla człowieka, a nie błąd liczby.
    if not faktura_zakupu_id.strip():
        return fragment_zadania(request, None, blad="Wybierz fakturę, za którą zapłacono.", status=400)
    faktura_id = liczba_calkowita(faktura_zakupu_id, "faktura")
    dzien = data_iso(data_zaplaty, "data zapłaty")
    with otworz(request, EKRAN) as kon:
        def wykonaj() -> dict[str, str]:
            # Lista jest w `wykonaj`, nie przed nim: po udanym zapisie faktura może z niej wypaść, a powtórka
            # tym samym tokenem ma oddać zapisany wynik, a nie odmowę z listy.
            faktura = _faktura_z_listy(kon, faktura_id)
            if faktura is None:
                raise NieprawidloweDaneError(
                    "Tej faktury nie ma na liście do zapłaty.", kod="kontrahenci.poza_lista"
                )
            # Kwota idzie napisem: parsuje ją usługa, strona nie zna `decimal`.
            zapisana = polecenia.zapisz_zaplate_bez_rachunku(
                kon.cfg,
                kon.conn,
                faktura_id,
                date.fromisoformat(dzien),
                kwota_zl.strip(),
                kontekst=kon.kontekst(f"strona: zapłata bez rachunku za fakturę {faktura.numer_faktury}"),
            )
            koszt = polecenia.komunikat_kosztu_faktury(
                kon.cfg,
                kon.conn,
                faktura_id,
                kontekst=kon.kontekst(f"strona: komunikat kosztu faktury {faktura.numer_faktury}"),
            )
            return {
                "wynik": f"Zapisano zapłatę bez rachunku {kwota(zapisana)} z dnia {dzien} "
                f"za fakturę {faktura.numer_faktury}.\n{koszt.tekst}"
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"kontrahenci_zaplata:{faktura_id}",
            token,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        # Po udanym zapisie odpowiedź podmienia bloki listy, więc „Do zapłaty” i wybór faktury są aktualne.
        kontekst = None if "blad" in wynik else _kontekst_listy(kon)
    return odpowiedz_operacji(
        request,
        "Zapłata bez rachunku",
        wynik,
        stan,
        szablon="kontrahenci/_wynik_zaplat.html",
        kontekst=kontekst,
    )


@router.post("/kontrahenci/zaplata-bez-rachunku/cofnij")
def cofnij_zaplate_bez_rachunku(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: str = Form(""),
    powod: str = Form(""),
) -> Response:
    """Cofnięcie zapłaty gotówką wybranego wpisu, tego, który strona pokazała: ta sama usługa co
    `kontrahenci zaplata-bez-rachunku-cofnij`. Fakturę bierze trasa z tej samej listy, z której pochodzi wpis."""
    token = sprawdz_token(token_operacji)
    wpis = liczba_calkowita(wpis_id, "wpis")
    with otworz(request, EKRAN) as kon:
        def wykonaj() -> dict[str, str]:
            # Lista w `wykonaj` z tego samego powodu co przy zapłacie: powtórka tym tokenem ma oddać zapisany wynik.
            pozycja = _zaplata_z_listy(kon, wpis)
            if pozycja is None:
                raise NieprawidloweDaneError(
                    "Tego wpisu nie ma wśród zapłat bez rachunku do cofnięcia.", kod="kontrahenci.poza_lista"
                )
            cofnieta = polecenia.cofnij_zaplate_bez_rachunku(
                kon.cfg,
                kon.conn,
                pozycja.faktura_zakupu_id,
                wpis,
                powod,
                kontekst=kon.kontekst(
                    f"strona: cofnięcie zapłaty bez rachunku za fakturę {pozycja.numer_faktury}"
                ),
            )
            # Uwaga o korekcie kosztu w KPiR idzie w tym samym wyniku, bo cofnięcie samo jej nie wycofuje.
            uwaga = f"\n{cofnieta.uwaga}" if cofnieta.uwaga else ""
            return {
                "wynik": f"Cofnięto zapłatę bez rachunku {kwota(cofnieta.kwota)} za fakturę {pozycja.numer_faktury}.{uwaga}"
            }

        # Odmowa usługi (brak zapisu, pusty powód) zwalnia token, bo nic nie zostało zmienione. Po udanym cofnięciu
        # blok cofnięcia dostaje nowy formularz i nowy token.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"kontrahenci_zaplata_cofnij:{wpis}",
            token,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        kontekst = None if "blad" in wynik else _kontekst_listy(kon)
    return odpowiedz_operacji(
        request,
        "Cofnięcie zapłaty bez rachunku",
        wynik,
        stan,
        szablon="kontrahenci/_wynik_zaplat.html",
        kontekst=kontekst,
    )


@router.post("/kontrahenci/identyfikator-zbiorczy")
def identyfikator_zbiorczy(
    request: Request,
    token_operacji: str = Form(""),
    faktury: list[str] = Form([]),
    potwierdzenie: str = Form(""),
) -> Response:
    """Identyfikator zbiorczy KSeF dla zaznaczonych faktur zakupu jednego dostawcy. To wysyłka
    do KSeF, więc idzie ZLECENIEM workerowi (rodzaj `ksef_identyfikator_zbiorczy`). Środowisko
    bierze trasa z sesji, a potwierdzenie sprawdza PRZED kolejką. Faktury od różnych dostawców
    worker odrzuca przed wywołaniem API."""
    token = sprawdz_token(token_operacji)
    ids = [liczba_calkowita(f, "faktura") for f in faktury]
    with otworz(request, EKRAN) as kon:
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
        sprawdz_potwierdzenie(potwierdzenie, fraza_wysylki(srodowisko, kon.cfg.firma_nip))
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "ksef_identyfikator_zbiorczy",
                {"faktury_zakupu_ids": ids, "srodowisko": srodowisko},
                kontekst=kon.kontekst(f"strona: identyfikator zbiorczy KSeF dla {len(ids)} faktur ({srodowisko})"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


@router.get("/kontrahenci/komunikat-kosztu")
def komunikat_kosztu(request: Request, faktura_zakupu_id: str = "") -> Response:
    faktura_id = liczba_calkowita(faktura_zakupu_id, "faktura")
    with otworz(request, EKRAN) as kon:
        faktura = _faktura_z_listy(kon, faktura_id)
        if faktura is None:
            raise HTTPException(status_code=404, detail="Tej faktury nie ma na liście do zapłaty.")
        koszt = polecenia.komunikat_kosztu_faktury(
            kon.cfg,
            kon.conn,
            faktura_id,
            kontekst=kon.kontekst(f"strona: komunikat kosztu faktury {faktura.numer_faktury}"),
        )
    return odpowiedz_operacji(request, "Komunikat kosztu", {"wynik": koszt.tekst}, "wykonano")


@router.post("/kontrahenci/sprawdz-gus")
def sprawdz_gus(
    request: Request, token_operacji: str = Form(""), nip: str = Form(""), srodowisko: str = Form("")
) -> Response:
    token = sprawdz_token(token_operacji)
    nip = nip.strip()
    if not nip:
        return fragment_zadania(request, None, blad="Podaj NIP przed sprawdzeniem w GUS.", status=400)
    # Domyślnie środowisko testowe: prod wymaga sekretu `klucz-gus.txt`, więc
    # wybór musi być świadomy, a każdy inny napis to odmowa, nie zgadywanie.
    srodowisko = srodowisko.strip() or "test"
    if srodowisko not in SRODOWISKA:
        return fragment_zadania(request, None, blad=f"Środowisko GUS: {' albo '.join(SRODOWISKA)}.", status=400)
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "kontrahent_gus_sprawdz",
                {"nip": nip, "srodowisko": srodowisko},
                kontekst=kon.kontekst(f"strona: sprawdzenie kontrahenta {nip} w REGON (GUS, {srodowisko})"),
            )
        except KolejkaError as blad:
            return _blad_zlecenia(request, blad)
    return fragment_zadania(request, zadanie)


@router.post("/kontrahenci/sprawdz-vies")
def sprawdz_vies(request: Request, token_operacji: str = Form(""), kod_vat: str = Form("")) -> Response:
    token = sprawdz_token(token_operacji)
    kod_vat = kod_vat.strip()
    if not kod_vat:
        return fragment_zadania(request, None, blad="Podaj kod VAT UE przed sprawdzeniem w VIES.", status=400)
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "kontrahent_vies_sprawdz",
                {"kod_vat": kod_vat},
                kontekst=kon.kontekst(f"strona: sprawdzenie numeru {kod_vat} w VIES"),
            )
        except KolejkaError as blad:
            return _blad_zlecenia(request, blad)
    return fragment_zadania(request, zadanie)
