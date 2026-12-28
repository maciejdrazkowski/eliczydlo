"""Ekran „Podatek CIT” —
widoczny wyłącznie dla podmiotu prowadzącego księgi handlowe (tor
rozstrzyga rejestr ekranów przez `ekrany.dostepny`; dla JDG 404).

Ekran w większości do odczytu: kartoteka podatkowa i jej historia, ewidencja
różnic, zaliczka CIT narastająco do wskazanego miesiąca i zestawienie
roczne (dane do CIT-8). Wszystkie kwoty i stawki przychodzą z adaptera
jako gotowe napisy; strona niczego nie liczy. Miesiąc zaliczki i okres
zestawienia rocznego nie mają wartości domyślnej (reguła 5): bez wyboru
strona nie liczy, tylko pokazuje formularz. Zeznanie CIT-8 (plik XML, odpowiedzi,
straty) to osobna strona `/cit/cit8` poniżej.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError, KsiegiError
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import wplaty
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import kolejka
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, sprawdz_potwierdzenie, strona_ekranu
from eliczydlo.web.akcje import uruchom
from eliczydlo.web.formaty import opis_odmowy
from eliczydlo.web.okres import okres_z_napisu
from eliczydlo.web.okres_miesiaca import odpowiedz_wyniku, wykonaj_lub_409
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.web.trasy.zadania import fragment_zadania
from eliczydlo.web.wynik_strony import widok_wyniku

router = APIRouter()
EKRAN = Ekran(klucz="cit", sciezka="/cit", pokrywa=("dialogi_cit8",))
_SKROT_SHA256 = re.compile(r"[0-9a-f]{64}")

_KOLUMNY_HISTORII = (
    Kolumna("od", "Obowiązuje od"),
    Kolumna("do", "Obowiązuje do"),
    Kolumna("status", "Status podatnika"),
    Kolumna("czestotliwosc", "Częstotliwość zaliczek"),
    Kolumna("podstawa", "Podstawa"),
)
_KOLUMNY_ROZNIC = (
    Kolumna("data", "Ujęto"),
    Kolumna("kwota", "Kwota", liczba=True),
    Kolumna("kierunek", "Kierunek"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("opis", "Opis"),
    Kolumna("podstawa", "Podstawa prawna"),
)
_KOLUMNY_ROCZNE = (Kolumna("pozycja", "Pozycja"), Kolumna("tytul", "Tytuł"), Kolumna("kwota", "Kwota", liczba=True))

def _brak_profilu(dzien: date) -> str:
    """Komunikat o braku kartoteki z obiema stawkami CIT z rejestru reguł na dzień."""
    obnizona = rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_OBNIZONA, dzien)
    podstawowa = rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_PODSTAWOWA, dzien)
    return (
        "Spółka nie ma jeszcze zapisanej kartoteki podatkowej. Bez niej program nie wie, czy dochód liczyć stawką "
        f"{obnizona}% czy {podstawowa}% — zakłada ją polecenie `cit profil ustal`."
    )
_BRAK_OKRESU_ROZNICE = (
    "Nie ma żadnego okresu obrotowego, więc nie ma ewidencji różnic do pokazania. "
    "Okres zakłada polecenie `ksiegi okres otworz`."
)
#: Okresy są, ale żaden nie jest wybrany w adresie strony: program nie wybiera go sam.
_WYBIERZ_OKRES_ROZNICE = (
    "Wybierz okres obrotowy, żeby zobaczyć jego ewidencję różnic. "
    "Korekta zapisze się w wybranym okresie."
)
_ROZNICE_PUSTE = (
    "Ewidencja różnic tego okresu jest pusta — dochód podatkowy równa się wynikowi rachunkowemu "
    "(poza różnicą amortyzacyjną, liczoną z kartotek środków trwałych)."
)


def _widok(kon: KontekstEkranu, miesiac: str | None, okres_id: int | None) -> tuple[dict[str, Any], int]:
    kontekst = kon.kontekst("CIT: odczyt")
    profil = polecenia.pobierz_profil_cit(kon.cfg, kon.conn, kontekst=kontekst)
    historia = polecenia.pobierz_historie_cit(kon.cfg, kon.conn, kontekst=kontekst)
    okresy = polecenia.pobierz_okresy_obrotowe(kon.cfg, kon.conn, kontekst=kontekst)
    odmowa_okresu = ""
    try:
        roznice = polecenia.pobierz_roznice_cit(
            kon.cfg, kon.conn, kontekst=kontekst, okres_obrotowy_id=okres_id
        )
    except KsiegiError as blad:
        # Okres, którego nie ma, to odmowa usługi: strona pokazuje ją ze statusem 409, a nie wyjątkiem.
        roznice = polecenia.DaneRoznicCit("", (), None)
        odmowa_okresu = opis_odmowy(blad)
    widok: dict[str, Any] = {
        "brak_profilu": _brak_profilu(kon.teraz.date()),
        "stawka_obnizona": rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_OBNIZONA, kon.teraz.date()),
        "udzial_samochod_wylaczony": rejestr_regul.procent_tekst(rejestr_regul.CIT_SAMOCHOD_UDZIAL_WYLACZONY_51, kon.teraz.date()),
        "zle_dlugi_dni": rejestr_regul.liczba_tekst(rejestr_regul.CIT_ZLE_DLUGI_DNI, kon.teraz.date()),
        "profil": None
        if profil is None
        else [
            ("Obowiązuje od", profil.obowiazuje_od),
            ("Status podatnika", profil.status_podatnika),
            ("Częstotliwość zaliczek", profil.czestotliwosc_zaliczek),
            ("Podstawa", profil.podstawa),
            (
                "Działalność z art. 38ae ust. 4 pkt 1",
                "brak odpowiedzi" if profil.dzialalnosc_38ae is None else profil.dzialalnosc_38ae,
            ),
        ],
        "kolumny_historii": _KOLUMNY_HISTORII,
        "historia": [
            {
                "od": h.obowiazuje_od,
                "do": h.obowiazuje_do,
                "status": h.status_podatnika,
                "czestotliwosc": h.czestotliwosc_zaliczek,
                "podstawa": h.podstawa,
            }
            for h in historia
        ],
        "stawka": None,
        "okres_roznic": roznice.okres_nazwa,
        "brak_okresu": _WYBIERZ_OKRES_ROZNICE if okresy else _BRAK_OKRESU_ROZNICE,
        "roznice_puste": _ROZNICE_PUSTE,
        "kolumny_roznic": _KOLUMNY_ROZNIC,
        "roznice": [
            {
                "data": r.data_ujecia,
                "kwota": r.kwota,
                "kierunek": r.kierunek,
                "rodzaj": r.rodzaj,
                "opis": r.opis,
                "podstawa": r.podstawa_prawna,
            }
            for r in roznice.wiersze
        ],
        "okresy": [{"id": str(o.okres_id), "etykieta": o.etykieta} for o in okresy],
        "miesiac": miesiac or "",
        "okres_id": "" if okres_id is None else str(okres_id),
        "token_profil_ustal": operacje.nowy_token(),
        "token_roznica": operacje.nowy_token(),
        "token_roznica_usun": operacje.nowy_token(),
        "zaliczki_bez_okresu": [
            {
                "id": str(z.id),
                "data": z.data_wplaty,
                "okres": z.okres,
                "kwota": z.kwota,
                "okresy": [{"id": str(numer), "etykieta": opis} for numer, opis in z.okresy],
                "token": operacje.nowy_token(),
            }
            for z in polecenia.zaliczki_cit_bez_okresu(kon.cfg, kon.conn, kontekst=kontekst)
        ],
        "wybory_statusu": list(polecenia.WYBORY_STATUSU_CIT.items()),
        "wybory_zaliczek": list(polecenia.WYBORY_ZALICZEK_CIT.items()),
        "wybory_rodzaju": list(polecenia.WYBORY_RODZAJU_ROZNICY_CIT.items()),
        "korekty_do_usuniecia": [
            {"id": str(r.id), "etykieta": f"nr {r.id}: {r.rodzaj}, {r.kwota} zł, ujmowano {r.data_ujecia}"}
            for r in roznice.wiersze
        ],
        "token_roznica_uzupelnij": operacje.nowy_token(),
        "korekty_do_uzupelnienia": [
            {
                "id": str(r.id),
                "etykieta": f"nr {r.id}: {r.rodzaj}, {r.kwota} zł, brakuje: "
                + ("charakter przychodu" if r.czego_brakuje == "charakter" else "rok ujęcia w księgach"),
            }
            for r in roznice.wiersze
            if r.czego_brakuje
        ],
        "token_nkup_samochodu": operacje.nowy_token(),
        "token_zle_dlugi": operacje.nowy_token(),
        "zle_dlugi": [
            {
                "id": str(k.rozrachunek_id),
                "opis": f"rozrachunek {k.rozrachunek_id}, NIP {k.kontrahent_nip}, {k.opis or 'bez opisu'}",
                "kwota": polecenia.kwota_zlego_dlugu_tekst(k),
                "etap": k.etap,
            }
            for k in polecenia.pobierz_kandydatow_zlych_dlugow(
                kon.cfg, kon.conn, kontekst=kon.kontekst("strona: kandydaci do ulgi na złe długi")
            )
        ],
        "token_wplata_cit": operacje.nowy_token(),
        "token_stawka": operacje.nowy_token(),
        "token_38ae": operacje.nowy_token(),
        "token_kurs_38ae": operacje.nowy_token(),
        "profil_id": "" if profil is None else str(profil.id),
        "kurs_38ae": None,
        "zaliczka": None,
        "okresy_zaliczki": [],
        "roczne": None,
        "kolumny_rocznych": _KOLUMNY_ROCZNE,
        "wiersze_roczne": [],
        "tokeny_wydrukow": {"roczne": operacje.nowy_token()},
        "blad": "",
    }
    status = 200
    if profil is None and (miesiac or okres_id is not None):
        widok["blad"] = _brak_profilu(kon.teraz.date())
        return widok, 409
    if odmowa_okresu:
        widok["blad"] = odmowa_okresu
        return widok, 409
    try:
        if okres_id is not None:
            kurs = polecenia.pobierz_kurs_roku_art38ae_cit(
                kon.cfg, kon.conn, kontekst=kontekst, okres_id=okres_id
            )
            widok["kurs_38ae"] = (
                None
                if kurs is None
                else [
                    ("Dzień kursu", kurs.dzien_kursu),
                    ("Kurs EUR", kurs.kurs),
                    ("Tabela NBP", kurs.tabela),
                    ("Data publikacji", kurs.data_publikacji),
                ]
            )
        if okres_id is not None:
            potwierdzenie = polecenia.pobierz_potwierdzenie_stawki_cit(
                kon.cfg, kon.conn, kontekst=kontekst, okres_id=okres_id
            )
            widok["stawka"] = (
                None
                if potwierdzenie is None
                else [
                    ("Wyłączenie z ust. 1a", "tak" if potwierdzenie.ust_1a else "nie"),
                    ("Wyłączenie z ust. 1c", "tak" if potwierdzenie.ust_1c else "nie"),
                    ("Zyski kapitałowe", "tak" if potwierdzenie.zyski_kapitalowe else "nie"),
                    ("Kurs EUR z dnia", potwierdzenie.dzien_kursu),
                    ("Kurs EUR (NBP)", potwierdzenie.kurs),
                    ("Tabela NBP", potwierdzenie.tabela),
                ]
            )
        if miesiac:
            # Okresy do wyboru tylko dla miesiąca dzielącego granicę okresów spółki (pusta lista = pole się nie pokazuje).
            widok["okresy_zaliczki"] = [
                {"id": o.okres_id, "etykieta": o.etykieta}
                for o in polecenia.okresy_zaliczki_cit_miesiaca(kon.cfg, kon.conn, miesiac, kontekst=kontekst)
            ]
            z = polecenia.policz_zaliczke_cit(kon.cfg, kon.conn, kontekst=kontekst, miesiac=miesiac)
            widok["zaliczka"] = [
                ("Miesiąc", z.miesiac),
                ("Status podatnika", z.status_podatnika),
                ("Stawka", z.stawka),
                ("Wynik rachunkowy", z.wynik_rachunkowy),
                ("Suma korekt", z.suma_korekt),
                ("Dochód podatkowy", z.dochod),
                ("Odliczona strata z lat ubiegłych", z.odliczona_strata),
                ("Podstawa opodatkowania", z.podstawa),
                ("Podatek narastająco", z.podatek_narastajaco),
                ("Zaliczki zapłacone", z.zaplacono),
                ("DO ZAPŁATY", z.do_zaplaty),
                ("Miesiące bez odpisu w księgach", z.miesiace_do_zaksiegowania),
                ("Wersja reguł CIT", z.wersja_regul),
            ]
        if okres_id is not None:
            e = polecenia.pobierz_ewidencje_roczna_cit(kon.cfg, kon.conn, kontekst=kontekst, okres_id=okres_id)
            widok["roczne"] = [
                ("Okres obrotowy", e.okres_nazwa),
                ("Status podatnika", e.status_podatnika),
                ("Częstotliwość zaliczek", e.czestotliwosc_zaliczek),
                ("Podstawa statusu", e.podstawa_statusu),
                ("Stawka", e.stawka),
                ("Dochód podatkowy", e.dochod),
                ("Podstawa opodatkowania", e.podstawa_opodatkowania),
                ("Podatek należny", e.podatek_nalezny),
                ("Zaliczki zapłacone", e.zaliczki_zaplacone),
                ("Dopłata", e.do_zaplaty),
                ("Nadpłata", e.nadplata),
                ("Strata podatkowa", e.strata_podatkowa),
                ("Wersja reguł CIT", e.wersja_regul),
            ]
            widok["wiersze_roczne"] = [{"pozycja": w.pozycja, "tytul": w.tytul, "kwota": w.kwota} for w in e.wiersze]
    except Exception as blad:  # noqa: BLE001 — odmowa usługi (np. miesiąc spoza okresu) to komunikat, nie awaria strony
        widok["blad"] = opis_odmowy(blad)
        status = 409
    return widok, status


def _odpowiedz_zapisu(
    request: Request, tytul: str, wynik: dict[str, Any], stan: str, *, okres_id: int | None = None
) -> Response:
    """Wynik zapisu z formularza tej strony. Odmowa usługi to 409 bez zapisu: fragment `_wynik.html`
    pokazuje ją pod formularzem, a `htmx:beforeSwap` w `ui.js` podmienia takie odpowiedzi. Sukces
    odświeża widok, żeby lista pokazała nowy stan bez klikania.

    `okres_id` to okres, do którego zapisano wiersz. Gdy formularz wskazał inny okres niż adres
    strony, sukces przenosi na `/cit?okres_id=` tego okresu, bo odświeżenie zostawiłoby stary okres
    i nowy wiersz nie byłby widoczny."""
    sukces = "blad" not in wynik and stan == "wykonano"
    odpowiedz = odpowiedz_wyniku(request, tytul, wynik, stan, odswiez_widok=okres_id is None)
    if "blad" in wynik and stan == "wykonano":
        odpowiedz.status_code = 409
    if okres_id is not None and sukces:
        odpowiedz.headers["HX-Redirect"] = f"/cit?okres_id={okres_id}"
    return odpowiedz


@router.post("/cit/profil/ustal")
def ustal_profil(
    request: Request,
    token_operacji: str = Form(""),
    obowiazuje_od: str = Form(""),
    status_podatnika: str = Form(""),
    czestotliwosc_zaliczek: str = Form(""),
    podstawa: str = Form(""),
) -> Response:
    """Kartoteka podatkowa spółki od wskazanego dnia. Ta sama funkcja co CLI `cit profil ustal` i okno.
    Brak daty, wyboru albo podstawy odmawia usługa; strona nie wpisuje wartości domyślnej."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_profilu = polecenia.ustal_profil_cit(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: kartoteka CIT od {obowiazuje_od or 'brak daty'}"),
                obowiazuje_od_tekst=obowiazuje_od,
                status_podatnika=status_podatnika,
                czestotliwosc_zaliczek=czestotliwosc_zaliczek,
                podstawa=podstawa,
            )
            return {
                "tekst": f"Kartoteka podatkowa zapisana (nr {id_profilu}). Poprzednia, jeśli była, "
                "została zamknięta dniem poprzedzającym."
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit_profil_ustal", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_zapisu(request, "Kartoteka podatkowa", wynik, stan)


@router.post("/cit/roznica/dodaj")
def dodaj_roznice(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
    rodzaj: str = Form(""),
    data_ujecia: str = Form(""),
    kwota: str = Form(""),
    opis: str = Form(""),
    podstawa_prawna: str = Form(""),
    dra: str = Form(""),
    charakter: str = Form(""),
    rok_ujecia: str = Form(""),
    dekret: str = Form(""),
    inny_koszt_niz_limit_samochodu: str = Form(""),
) -> Response:
    """Korekta dochodu podatkowego, ta sama funkcja co CLI `cit roznica dodaj` i okno. Napisy idą wprost
    do adaptera. DRA przyjmuje tylko rodzaj `nkup` (składki płatnika); bez DRA nkup jest zwykłą
    korektą, a pozostałe rodzaje DRA odrzucają. Odmowa usługi wraca pod formularzem i nie zostawia wiersza.
    `dekret` to numer dekretu odpisu, z którego wynika nkup (puste: nie dotyczy). `inny_koszt_niz_limit_samochodu`
    to pole wyboru "To inny koszt niż limit odpisu samochodu": zaznaczone ("1") potwierdza nkup bez dekretu jako inny koszt."""
    if not okres_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    tekst_roku = rok_ujecia.strip()
    if tekst_roku and not tekst_roku.isdigit():
        raise HTTPException(status_code=400, detail="Rok ujęcia w księgach ma postać RRRR.")
    tekst_dekretu = dekret.strip()
    if tekst_dekretu and not (tekst_dekretu.isascii() and tekst_dekretu.isdigit() and int(tekst_dekretu) > 0):
        raise HTTPException(status_code=400, detail="Numer dekretu odpisu ma być liczbą dodatnią albo pusty.")
    if inny_koszt_niz_limit_samochodu not in ("", "1"):
        raise HTTPException(status_code=400, detail="Pole potwierdzenia innego kosztu ma być zaznaczone albo puste.")
    operacje.sprawdz_token(token_operacji)
    numer_dra = dra.strip()
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_roznicy = polecenia.dodaj_roznice_cit(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: korekta dochodu CIT, rodzaj {rodzaj or 'brak'}"),
                okres_obrotowy_id=int(okres_id),
                data_tekst=data_ujecia,
                rodzaj=rodzaj,
                kwota_tekst=kwota,
                opis=opis,
                podstawa_prawna=podstawa_prawna,
                dra=numer_dra,
                dzisiaj=date.today(),
                charakter=charakter.strip() or None,
                rok_ujecia_w_ksiegach=int(tekst_roku) if tekst_roku else None,
                dekret_id=int(tekst_dekretu) if tekst_dekretu else None,
                inny_koszt_niz_limit_samochodu=inny_koszt_niz_limit_samochodu == "1",
            )
            if rodzaj == "nkup" and numer_dra:
                return {"tekst": f"Ujęto nkup (różnica nr {id_roznicy}) i związano go z DRA {numer_dra}."}
            if rodzaj == "nkup":
                return {"tekst": f"Ujęto nkup (różnica nr {id_roznicy})."}
            return {"tekst": f"Ujęto korektę (różnica nr {id_roznicy})."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit_roznica_dodaj", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_zapisu(request, "Ewidencja różnic", wynik, stan, okres_id=int(okres_id))


@router.post("/cit/roznica/uzupelnij")
def uzupelnij_roznice(
    request: Request,
    token_operacji: str = Form(""),
    roznica: str = Form(""),
    charakter: str = Form(""),
    rok_ujecia: str = Form(""),
    nieujety_w_ksiegach: str = Form(""),
) -> Response:
    """Odpowiedź na wpis sprzed migracji 0336: ta sama funkcja co CLI `cit roznica uzupelnij` i okno. Pola
    przychodzą napisami, a parsuje je adapter. Odmowa wraca pod formularzem bez zapisu; sukces przeładowuje widok."""
    if not roznica.strip().isdigit():
        raise HTTPException(status_code=400, detail="Wskaż numer korekty, którą uzupełniasz.")

    def wykonaj(kon: KontekstEkranu) -> str:
        polecenia.uzupelnij_roznice_cit(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: odpowiedź na korektę nr {roznica}"),
            roznica_id=int(roznica),
            charakter_tekst=charakter,
            rok_tekst=rok_ujecia,
            nieujety_w_ksiegach=nieujety_w_ksiegach == "tak",
        )
        return f"Odpowiedź zapisana w korekcie nr {roznica}."

    return uruchom(
        request,
        EKRAN,
        operacja="cit_roznica_uzupelnij",
        tytul="Ewidencja różnic",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/cit/roznica/usun")
def usun_roznice(
    request: Request,
    token_operacji: str = Form(""),
    roznica: str = Form(""),
) -> Response:
    """Usunięcie wpisu ewidencji różnic: ta sama funkcja co CLI `cit roznica usun` i okno. Numer bez
    wiersza to odmowa usługi, nie ciche powodzenie."""
    if not roznica.strip().isdigit():
        raise HTTPException(status_code=400, detail="Wskaż numer korekty do usunięcia.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.usun_roznice_cit(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: usunięcie korekty nr {roznica}"),
                roznica_id=int(roznica),
            )
            return {"tekst": f"Korekta nr {roznica} usunięta z ewidencji różnic."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit_roznica_usun", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_zapisu(request, "Ewidencja różnic", wynik, stan)


def _data_zlozenia(napis: str) -> date | None:
    """Dzień złożenia zeznania z formularza; pusty napis to brak, a zła data to błąd żądania."""
    if not napis.strip():
        return None
    try:
        return date.fromisoformat(napis.strip())
    except ValueError as blad:
        raise HTTPException(status_code=400, detail="Zła data złożenia zeznania (RRRR-MM-DD).") from blad


@router.post("/cit/zle-dlugi/ujmij")
def ujmij_zly_dlug(
    request: Request,
    token_operacji: str = Form(""),
    rozrachunek: str = Form(""),
    potwierdzam: str = Form(""),
    koszt: str = Form(""),
    zlozenie: str = Form(""),
) -> Response:
    """Wpis korekty z art. 18f CIT dla rozrachunku. Ta sama funkcja co `cit zle-dlugi ujmij`;
    odmowa usługi wraca komunikatem i nic nie zapisuje, a token zostaje do poprawki. Kwota kosztowa idzie
    napisem; liczy ją usługa."""
    if not rozrachunek.strip().isdigit():
        raise HTTPException(status_code=400, detail="Wskaż numer rozrachunku.")
    # Zła data to odmowa przed rezerwacją tokenu. Wyjątek wewnątrz `wykonaj` byłby błędem programu
    # i zamykałby token.
    zlozenie_zeznania = _data_zlozenia(zlozenie)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_roznicy = polecenia.ujmij_zly_dlug(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: ulga na złe długi rozrachunku {rozrachunek}"),
                rozrachunek_id=int(rozrachunek),
                potwierdzam_warunki=potwierdzam == "tak",
                koszt_tekst=koszt,
                zlozenie_zeznania=zlozenie_zeznania,
            )
            return {"tekst": f"Ujęto korektę z art. 18f CIT (różnica nr {id_roznicy})."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit_zly_dlug", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_zapisu(request, "Ewidencja różnic", wynik, stan)


@router.post("/cit/samochod/nkup")
def dodaj_nkup_samochodu(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
    data_ujecia: str = Form(""),
    rodzaj: str = Form(""),
    kwota: str = Form(""),
    opis: str = Form(""),
    naped: str = Form(""),
    emisja_co2: str = Form(""),
    wartosc: str = Form(""),
    czesc: str = Form(""),
) -> Response:
    """Nkup z limitu kosztu samochodu osobowego (leasing pkt 49a, używanie pkt 51). Napisy idą
    wprost do adaptera, ta sama funkcja co CLI i okno; odmowa usługi wraca komunikatem i nic
    nie zapisuje."""
    if not okres_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            id_roznicy = polecenia.ujmij_koszt_samochodu(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: nkup z limitu samochodu ({rodzaj})"),
                okres_obrotowy_id=int(okres_id),
                data_tekst=data_ujecia,
                rodzaj=rodzaj,
                kwota_tekst=kwota,
                opis=opis,
                naped=naped or None,
                emisja_co2_tekst=emisja_co2,
                wartosc_tekst=wartosc,
                czesc_tekst=czesc,
            )
            return {"tekst": f"Ujęto nkup z limitu samochodu (różnica nr {id_roznicy})."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit_nkup_samochodu", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_zapisu(request, "Ewidencja różnic", wynik, stan, okres_id=int(okres_id))


_ODPOWIEDZI_TAK_NIE = ("tak", "nie")


@router.post("/cit/wplata")
def zapisz_wplate_cit(
    request: Request,
    token_operacji: str = Form(""),
    data_wplaty: str = Form(""),
    okres: str = Form(""),
    kwota_wplaty: str = Form(""),
    uwagi: str = Form(""),
    okres_obrotowy: str = Form(""),
    zlozone_bez_tej_wplaty: bool = Form(False),
) -> Response:
    """Zapis zaliczki CIT z ekranu CIT. Przy miesiącu dzielącym granicę okresów wybrany okres obrotowy idzie do
    tej samej usługi co `podatki wplata dodaj --okres-obrotowy`. Pusty wybór zostaje odmową usługi, nie zgadywaniem."""
    if okres_obrotowy.strip() and not okres_obrotowy.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    okres_id = int(okres_obrotowy) if okres_obrotowy.strip() else None
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.zapisz_wplate(
                kon.cfg,
                kon.conn,
                wplaty.RODZAJ_ZALICZKA_CIT,
                data_wplaty,
                okres,
                kwota_wplaty,
                uwagi,
                kontekst=kon.kontekst(f"strona CIT: zapis zaliczki CIT za okres {okres}"),
                okres_obrotowy_id=okres_id,
                zlozone_bez_tej_wplaty=zlozone_bez_tej_wplaty,
            )
            return {"tekst": f"{wynik.zdanie} Odśwież stronę, aby zobaczyć przeliczone kwoty."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, f"cit_wplata:{okres}", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        return _odpowiedz_zapisu(request, "Zapis zaliczki CIT", wynik, stan)


@router.post("/cit/zaliczka/okres")
def ustal_okres_zaliczki(
    request: Request,
    id_wplaty: str = Form(""),
    okres_obrotowy: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Wskazanie okresu obrotowego zaliczki CIT zapisanej przed podziałem okresów. Ta sama funkcja co
    CLI `podatki wplata uzupelnij-okres`, a wpłaty tej spółki widać tylko na tym ekranie."""
    if not id_wplaty.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator wpłaty.")
    if not okres_obrotowy.strip().isdigit():
        raise HTTPException(status_code=400, detail="Wybierz numer okresu obrotowego.")
    numer = int(id_wplaty)
    okres = int(okres_obrotowy)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.ustal_okres_wplaty_cit(
                kon.cfg,
                kon.conn,
                numer,
                okres,
                kontekst=kon.kontekst(f"strona CIT: okres zaliczki CIT wpłaty {numer} (okres {okres})"),
            )
            return {"tekst": f"Wskazano okres nr {okres} dla wpłaty #{numer}. Odśwież stronę, aby zobaczyć przeliczone kwoty."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, f"cit_zaliczka_okres:{numer}", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_zapisu(request, "Podatek CIT", wynik, stan)


@router.post("/cit/stawka/potwierdz")
def potwierdz_stawke(
    request: Request,
    token_operacji: str = Form(""),
    okres_id: str = Form(""),
    wylaczenie_1a: str = Form(""),
    wylaczenie_1c: str = Form(""),
    zyski_kapitalowe: str = Form(""),
) -> Response:
    """Potwierdzenie warunków stawki 9% i kursu NBP. Kurs idzie z sieci, więc zlecenie
    trafia do kolejki workera (strona nie ma sieci), a wynik pokazuje fragment zadania.
    Ta sama funkcja co CLI `cit stawka potwierdz`. Brak którejkolwiek odpowiedzi to
    błąd żądania, bo program nie zgaduje wyłączeń ani zysków kapitałowych."""
    if not okres_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    if any(odpowiedz not in _ODPOWIEDZI_TAK_NIE for odpowiedz in (wylaczenie_1a, wylaczenie_1c, zyski_kapitalowe)):
        raise HTTPException(status_code=400, detail="Trzeba odpowiedzieć tak albo nie na każde pytanie.")
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "cit_stawka_potwierdz",
                {
                    "okres_id": int(okres_id),
                    "ust_1a": wylaczenie_1a == "tak",
                    "ust_1c": wylaczenie_1c == "tak",
                    "zyski_kapitalowe": zyski_kapitalowe == "tak",
                },
                kontekst=kon.kontekst(f"strona: warunki stawki CIT okresu {okres_id}"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie, odnow_token="tok-stawka")


@router.post("/cit/art38ae/odpowiedz")
def odpowiedz_art38ae(
    request: Request,
    token_operacji: str = Form(""),
    profil_id: str = Form(""),
    odpowiedz: str = Form(""),
) -> Response:
    """Odpowiedź „tak” albo „nie” o działalności z art. 38ae ust. 4 pkt 1 w kartotece CIT. Bez
    sieci, więc idzie wprost. Ta sama funkcja co CLI `cit art38ae odpowiedz`."""
    if not profil_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer kartoteki CIT.")
    if odpowiedz not in _ODPOWIEDZI_TAK_NIE:
        raise HTTPException(status_code=400, detail="Trzeba odpowiedzieć tak albo nie.")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            polecenia.ustaw_dzialalnosc_art38ae_cit(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: działalność z art. 38ae, kartoteka {profil_id}"),
                profil_id=int(profil_id),
                odpowiedz=odpowiedz,
            )
            return {"tekst": f"Zapisano: działalność z art. 38ae ust. 4 pkt 1 to {odpowiedz}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit_art38ae_odpowiedz", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return _odpowiedz_zapisu(request, "Art. 38ae", wynik, stan)


@router.post("/cit/art38ae/kurs")
def kurs_art38ae(request: Request, token_operacji: str = Form(""), okres_id: str = Form("")) -> Response:
    """Kurs NBP z ostatniego dnia roboczego roku okresu. Kurs idzie z sieci, więc zlecenie trafia
    do kolejki workera, jak potwierdzenie stawki 9%. Ta sama funkcja co CLI `cit art38ae kurs`."""
    if not okres_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "cit_kurs_art38ae",
                {"okres_id": int(okres_id)},
                kontekst=kon.kontekst(f"strona: kurs NBP do progu art. 38ae okresu {okres_id}"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie, odnow_token="tok-kurs-progu")


@router.get(EKRAN.sciezka)
def cit(request: Request) -> Response:
    napis_okresu = request.query_params.get("okres_id")
    if napis_okresu is not None and napis_okresu.strip() and not napis_okresu.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    miesiac_napis = request.query_params.get("miesiac")
    miesiac = okres_z_napisu(miesiac_napis) if miesiac_napis and miesiac_napis.strip() else None
    okres_id = int(napis_okresu) if napis_okresu is not None and napis_okresu.strip() else None
    with otworz(request, EKRAN) as kon:
        widok, status = _widok(kon, miesiac, okres_id)
        return strona_ekranu(request, kon, "cit/strona.html", widok, status=status)


# --- CIT-8: zeznanie spółki (odpowiedzi człowieka, straty, plik XML) ---
#
# Każda trasa zapisu woła tę samą funkcję co CLI i okno (`klienci.polecenia`) przez
# `operacje.jednorazowo`: powtórka formularza (ten sam token) pokazuje wynik pierwszego
# wysłania, a nie drugi zapis. Zapisy są lokalne (bez sieci), więc idą wprost, bez kolejki,
# jak PIT-36L XML. Strona niczego nie liczy: pokazuje to, co zwróciła usługa, albo odmowę.

_STRONA_CIT8 = "cit/cit8.html"


def _rok_cit8(napis: str) -> int:
    if not napis.strip().isdigit():
        raise HTTPException(status_code=400, detail="Rok zeznania CIT-8 musi być liczbą, np. 2026.")
    return int(napis)


def _strona_cit8(
    request: Request,
    kon: KontekstEkranu,
    rok: int | None,
    *,
    operacja: dict[str, str] | None = None,
    eksport: dict[str, Any] | None = None,
    status: int = 200,
) -> Response:
    odpowiedzi = (
        polecenia.odpowiedzi_cit8(kon.cfg, kon.conn, kontekst=kon.kontekst("strona: odpowiedzi CIT-8"), rok=rok)
        if rok is not None
        else {}
    )
    # Każde pytanie ma własny token: stara strona z innym pytaniem nie trafia w wynik poprzedniego zapisu.
    pytania = [
        {"pole": pole, "etykieta": etykieta, "wartosc": odpowiedzi.get(pole, ""), "token": operacje.nowy_token()}
        for pole, etykieta in polecenia.ETYKIETY_ODPOWIEDZI_CIT8.items()
    ]
    plik = eksport or {}
    kontekst: dict[str, Any] = {
        "rok": rok,
        "pytania": pytania,
        "straty": polecenia.wiersze_strat_cit8(kon.cfg, kon.conn, kontekst=kon.kontekst("strona: straty CIT")),
        "wynik": operacja,
        "wydruk": plik.get("wydruk", ""),
        "sciezka": plik.get("sciezka", ""),
        "sha256": plik.get("sha256", ""),
        "limit_jednorazowy_straty": rejestr_regul.liczba_tekst(rejestr_regul.CIT_STRATA_LIMIT_JEDNORAZOWY, kon.teraz.date()),
        "udzial_straty_rocznie": rejestr_regul.procent_tekst(rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY, kon.teraz.date()),
        "token_operacji": operacje.nowy_token(),
    }
    return strona_ekranu(request, kon, _STRONA_CIT8, kontekst, status=status)


@router.get("/cit/cit8")
def strona_cit8(request: Request, rok: str = "") -> Response:
    """Strona zeznania CIT-8. Bez roku nie pokazuje odpowiedzi (reguła 5: brak domyślnego roku)."""
    with otworz(request, EKRAN) as kon:
        return _strona_cit8(request, kon, _rok_cit8(rok) if rok.strip() else None)


@router.post("/cit/cit8/odpowiedz")
def odpowiedz_cit8(
    request: Request,
    rok: str = Form(""),
    pole: str = Form(""),
    wartosc: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    rok_zeznania = _rok_cit8(rok)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.odpowiedz_cit8(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: odpowiedź CIT-8 {rok_zeznania} {pole}"),
                rok=rok_zeznania,
                pole=pole,
                wartosc=wartosc,
            )
            return {"tekst": f"Zapisano odpowiedź na pole {pole} za {rok_zeznania}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit8_odpowiedz", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Zeznanie CIT-8 {rok_zeznania}")
        return _strona_cit8(request, kon, rok_zeznania, operacja=opis, status=kod)


@router.post("/cit/cit8/strata")
def zapisz_strate_cit8_strona(
    request: Request,
    rok_powstania: str = Form(""),
    kwota: str = Form(""),
    rok: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    rok_zeznania = _rok_cit8(rok) if rok.strip() else None
    rok_straty = _rok_cit8(rok_powstania)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.zapisz_strate_cit8(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: strata CIT z {rok_straty}"),
                rok_powstania=rok_straty,
                kwota_tekst=kwota,
            )
            return {"tekst": f"Zapisano stratę z {rok_straty} roku."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit8_strata", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Strata CIT z {rok_straty}")
        return _strona_cit8(request, kon, rok_zeznania, operacja=opis, status=kod)


@router.post("/cit/cit8/odlicz")
def odlicz_strate_cit8_strona(
    request: Request,
    rok_powstania: str = Form(""),
    rok: str = Form(""),
    kwota: str = Form(""),
    jednorazowe: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    rok_zeznania = _rok_cit8(rok)
    rok_straty = _rok_cit8(rok_powstania)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.odlicz_strate_cit8(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: odliczenie straty CIT z {rok_straty} za {rok_zeznania}"),
                rok_powstania=rok_straty,
                rok=rok_zeznania,
                kwota_tekst=kwota,
                jednorazowe=jednorazowe == "tak",
            )
            return {"tekst": f"Zapisano odliczenie straty z {rok_straty} za {rok_zeznania} rok."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit8_odlicz", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Odliczenie straty CIT za {rok_zeznania}")
        return _strona_cit8(request, kon, rok_zeznania, operacja=opis, status=kod)


@router.post("/cit/cit8/usun-odliczenie")
def usun_odliczenie_straty_cit8_strona(
    request: Request,
    rok_powstania: str = Form(""),
    rok: str = Form(""),
    potwierdzenie: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Usuwa odliczenie straty CIT za rok zeznania. Ta sama funkcja co `cit cit8 strata usun-odliczenie`."""
    rok_zeznania = _rok_cit8(rok)
    rok_straty = _rok_cit8(rok_powstania)
    sprawdz_potwierdzenie(potwierdzenie, f"USUŃ ODLICZENIE CIT ZA {rok_zeznania}")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.usun_odliczenie_straty_cit8(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: usunięcie odliczenia straty CIT z {rok_straty} za {rok_zeznania}"),
                rok_powstania=rok_straty,
                rok=rok_zeznania,
            )
            return {"tekst": f"Usunięto odliczenie straty z {rok_straty} za {rok_zeznania} rok."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit8_usun_odliczenie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Odliczenie straty CIT za {rok_zeznania}")
        return _strona_cit8(request, kon, rok_zeznania, operacja=opis, status=kod)


@router.post("/cit/cit8/usun")
def usun_strate_cit8_strona(
    request: Request,
    rok_powstania: str = Form(""),
    rok: str = Form(""),
    potwierdzenie: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Usuwa stratę CIT z lat ubiegłych. Ta sama funkcja co `cit cit8 strata usun`."""
    rok_zeznania = _rok_cit8(rok)
    rok_straty = _rok_cit8(rok_powstania)
    sprawdz_potwierdzenie(potwierdzenie, f"USUŃ STRATĘ CIT Z {rok_straty}")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.usun_strate_cit8(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: usunięcie straty CIT z {rok_straty}"),
                rok_powstania=rok_straty,
            )
            return {"tekst": f"Usunięto stratę z {rok_straty} roku."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit8_usun_strate", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Strata CIT z {rok_straty}")
        return _strona_cit8(request, kon, rok_zeznania, operacja=opis, status=kod)


@router.post("/cit/roczne/wydruk")
def wydruk_roczne(request: Request, okres_id: str = Form(""), token_operacji: str = Form("")) -> Response:
    """Wydruk zestawienia rocznego (dane do CIT-8) do pobrania. Ta sama funkcja co CLI `cit roczne --wydruk`."""
    if not okres_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły numer okresu obrotowego.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        sciezka = wykonaj_lub_409(
            lambda: polecenia.zapisz_wydruk_ewidencji_rocznej_cit(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: wydruk zestawienia rocznego CIT (okres {okres_id})"),
                okres_id=int(okres_id),
            )
        )
        return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/cit/cit8/eksport")
def eksport_cit8(
    request: Request,
    rok: str = Form(""),
    nadpisz: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    rok_zeznania = _rok_cit8(rok)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            zeznanie = polecenia.zapisz_xml_cit8(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                kontekst=kon.kontekst(f"strona: plik XML CIT-8 za {rok_zeznania}"),
                nadpisz=nadpisz == "1",
            )
            # Wydruk i ścieżka wracają w wyniku tokenu, żeby powtórka pokazała ten sam plik, nie drugi zapis.
            return {
                "tekst": "Plik zapisany i zwalidowany schematem XSD. Program pliku do urzędu nie wysyła.",
                "wydruk": polecenia.wydruk_kontrolny_cit8(zeznanie),
                "sciezka": str(zeznanie.sciezka),
                "sha256": zeznanie.sha256,
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust, "cit8_eksport", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Plik XML CIT-8 za {rok_zeznania}")
        return _strona_cit8(request, kon, rok_zeznania, operacja=opis, eksport=wynik, status=kod)


@router.post("/cit/cit8/pobierz")
def pobierz_xml_cit8(
    request: Request,
    rok: str = Form(""),
    sha256: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Oddaje plik XML CIT-8 z tym SHA-256, który właściciel widział na wydruku. Plik odtwarza ta sama
    funkcja co zapis; `oczekiwany_sha256` każe jej odmówić przed zapisem, gdy dane zmieniły się od wydruku,
    więc plik zastępowany jest tylko ta samą treścią."""
    rok_zeznania = _rok_cit8(rok)
    if not _SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        zeznanie = wykonaj_lub_409(
            lambda: polecenia.zapisz_xml_cit8(
                kon.cfg,
                kon.conn,
                rok_zeznania,
                kontekst=kon.kontekst(f"strona: pobranie pliku XML CIT-8 za {rok_zeznania}"),
                nadpisz=True,
                oczekiwany_sha256=sha256,
            )
        )
        return odpowiedz_plikiem(zeznanie.sciezka, korzenie=dozwolone_korzenie(kon.cfg))
