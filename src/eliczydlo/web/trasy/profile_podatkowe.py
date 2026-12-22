"""Profile podatkowe (kartoteka KPiR) — odpowiednik `gui/screens/profile_podatkowe.py`.

Odczyt: `polecenia.pobierz_dane_profili_podatkowych` (ta sama funkcja co
CLI `podatki profil pokaz`). Dwie OSOBNE czynności, jak w oknie:
„Dodaj profil” (`zapisz_profil_podatkowy`, zakłada profil otwarty) i
„Zaplanuj zmianę profilu” (`zaplanuj_zmiane_profilu_podatkowego`, domyka
bieżący dniem poprzedzającym i zakłada nowy) — nigdy jedna pod etykietą
drugiej. Walidację wartości i dat robi usługa; strona przekazuje napisy.
Tor KPiR (spółka dostaje 404).
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError, NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import urzedy as podatki_urzedy
from eliczydlo.podatki.profil import WYLACZENIA_ART113_UST13
from eliczydlo.uslugi import kolejka
from eliczydlo.uslugi.podatki import ProfilPodatkowy
from eliczydlo.web import operacje
from eliczydlo.web.akcje import Wynik, data_z_napisu, fragment_historii, uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie
from eliczydlo.uslugi.maly_podatnik import zdanie_kursu
from eliczydlo.uslugi.podatki import wylaczenia_art113_z_tekstu
from eliczydlo.uslugi.zaliczki_sposob import zdanie_podstawy
from eliczydlo.web.formaty import tekst
from eliczydlo.web.strony import SZABLONY
from eliczydlo.web.trasy.zadania import fragment_zadania

router = APIRouter()
EKRAN = Ekran(klucz="profile_podatkowe", sciezka="/profile-podatkowe")

FORMY = (("liniowy", "PIT liniowy"), ("skala", "Skala podatkowa"), ("ryczalt", "Ryczałt"))
STATUSY_VAT = (("czynny", "Czynny"), ("zwolniony", "Zwolniony"), ("niezarejestrowany", "Niezarejestrowany"))
CZESTOTLIWOSCI_JPK = (("miesieczna", "Miesięczna"), ("kwartalna", "Kwartalna"))
METODY_KASOWE = (("tak", "Tak — metoda kasowa"), ("nie", "Nie"))
#: Odpowiedź o powiązaniu kontrahenta (art. 23m ust. 1 pkt 4 PIT); puste pole to brak odpowiedzi.
POWIAZANIE_KONTRAHENTA = (("tak", "Tak, podmiot powiązany"), ("nie", "Nie"))
#: Sposób wpłat ryczałtu (art. 21 ust. 1 i 1a); domyślnie pierwsza pozycja, czyli reguła ustawy.
WPLATY_RYCZALTU = (("miesieczna", "Miesięcznie (art. 21 ust. 1)"), ("kwartalna", "Kwartalnie (art. 21 ust. 1a i 1b)"))
SPOSOBY_ZALICZEK = (
    ("miesieczne", "Miesięczne"),
    ("kwartalne", "Kwartalne (mały podatnik albo nowy przedsiębiorca)"),
    ("uproszczone", "Uproszczone (1/12 z dochodu z zeznania)"),
)
TAK_NIE = (("tak", "Tak"), ("nie", "Nie"))


def _metoda_z_formularza(wartosc: str) -> bool | None:
    """`tak`/`nie` z formularza; puste pole to brak odpowiedzi (`None`). Czy profil jej wymaga,
    rozstrzyga usługa, nie formularz."""
    return {"tak": True, "nie": False}.get(wartosc)


def _opcja_profilu_popraw(profil: ProfilPodatkowy) -> str:
    """Etykieta profilu w formularzu korekty: zapisane NIP, wyłączenia i metoda kasowa, żeby było widać,
    co zostaje, gdy pole zostanie puste."""
    nip = profil.nip_urzedu or "brak"
    wylaczenia = "nie podano" if profil.wylaczenia_art113 is None else ",".join(profil.wylaczenia_art113) or "brak"
    metoda = "nie podano" if profil.metoda_kasowa is None else ("tak" if profil.metoda_kasowa else "nie")
    wczesniejsza = (
        "nie podano"
        if profil.wczesniejsza_dzialalnosc is None
        else ("tak" if profil.wczesniejsza_dzialalnosc else "nie")
    )
    return (
        f"{profil.obowiazuje_od.isoformat()} — {profil.etykieta_formy}; NIP urzędu: {nip}; "
        f"wyłączenia art. 113: {wylaczenia}; metoda kasowa: {metoda}; wcześniejsza działalność: {wczesniejsza}"
    )

KOLUMNY_ZAWIESZEN = (
    Kolumna("id", "Nr"),
    Kolumna("od", "Od"),
    Kolumna("do", "Do"),
    Kolumna("podstawa", "Podstawa"),
    Kolumna("kasowe", "Metoda kasowa (art. 14c)"),
)

KOLUMNY_POSTEPOWAN = (
    Kolumna("id", "Nr"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("podatek", "Podatek"),
    Kolumna("organ", "Organ"),
    Kolumna("okresy", "Okresy"),
    Kolumna("wszczecie", "Wszczęcie"),
    Kolumna("zakonczenie", "Zakończenie"),
    Kolumna("decyzja", "Decyzja"),
)
RODZAJE_POSTEPOWAN = (
    ("kontrola", "Kontrola podatkowa"),
    ("postepowanie", "Postępowanie podatkowe"),
    ("postepowanie_119g", "Postępowanie z art. 119g (unikanie opodatkowania)"),
)
PODATKI_POSTEPOWAN = (("VAT", "VAT"), ("PIT", "PIT"), ("CIT", "CIT"))
DECYZJE_POSTEPOWAN = (("tak", "Tak, decyzja określa zobowiązanie"), ("nie", "Nie"))

KOLUMNY = (
    Kolumna("biezacy", "Bieżący"),
    Kolumna("od", "Obowiązuje od"),
    Kolumna("do", "Obowiązuje do"),
    Kolumna("forma", "Forma"),
    Kolumna("vat", "VAT"),
    Kolumna("jpk", "JPK"),
    Kolumna("kasowa", "Metoda kasowa"),
    Kolumna("urzad", "Urząd"),
)


@router.get(EKRAN.sciezka)
def profile_podatkowe(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dzisiaj = kon.teraz.date()
        na_dzien = data_z_napisu(request.query_params.get("na_dzien"), dzisiaj, "na dzień")
        dane = polecenia.pobierz_dane_profili_podatkowych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("profile podatkowe"), na_dzien=na_dzien
        )
        wiersze = [
            {
                "biezacy": "Bieżący" if p.id == dane.biezacy_id else "",
                "od": p.obowiazuje_od.isoformat(),
                "do": p.obowiazuje_do.isoformat() if p.obowiazuje_do else "nadal",
                "forma": p.etykieta_formy,
                "vat": p.status_vat,
                "jpk": p.czestotliwosc_jpk,
                "kasowa": podatki_profil.etykieta_metody_kasowej(p.metoda_kasowa),
                "urzad": f"{p.kod_urzedu_skarbowego} — {p.nazwa_urzedu}",
            }
            for p in dane.profile
        ]
        profile_do_historii = [(str(p.id), f"{p.obowiazuje_od.isoformat()} — {p.etykieta_formy}") for p in dane.profile]
        profile_do_popraw = [(str(p.id), _opcja_profilu_popraw(p)) for p in dane.profile]
        otwarte = sum(1 for p in dane.profile if p.obowiazuje_do is None)
        kafelki = (
            ("Profili", str(len(dane.profile))),
            ("Bieżący na ten dzień", "TAK" if dane.biezacy_id is not None else "BRAK"),
            ("Otwarte", str(otwarte)),
            ("Zamknięte", str(len(dane.profile) - otwarte)),
        )
        ostrzezenie = tekst(dane.ostrzezenie_silnika)
        zawieszenia = [
            {
                "id": str(z.id),
                "od": z.od.isoformat(),
                "do": z.do.isoformat() if z.do else "odwołania",
                "podstawa": z.podstawa,
                "kasowe": {True: "tak", False: "nie", None: "brak odpowiedzi"}[z.przychody_kasowe],
            }
            for z in dane.zawieszenia
        ]
        opcje_zawieszen = [
            (str(z.id), f"{z.id}: od {z.od.isoformat()} do {z.do.isoformat() if z.do else 'odwołania'}")
            for z in dane.zawieszenia
        ]
        wpisy_postepowan = polecenia.lista_postepowan_podatkowych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kontrole i postępowania podatkowe")
        )
        postepowania = [
            {
                "id": str(w.id),
                "rodzaj": dict(RODZAJE_POSTEPOWAN)[w.rodzaj],
                "podatek": w.podatek,
                "organ": w.organ,
                "okresy": f"{w.okres_od} do {w.okres_do}",
                "wszczecie": w.data_wszczecia.isoformat(),
                "zakonczenie": w.data_zakonczenia.isoformat() if w.data_zakonczenia else "trwa",
                "decyzja": "tak" if w.decyzja else "nie",
            }
            for w in wpisy_postepowan
        ]
        opcje_postepowan = [
            (str(w.id), f"{w.id}: {dict(PODATKI_POSTEPOWAN)[w.podatek]}, {w.okres_od} do {w.okres_do}")
            for w in wpisy_postepowan
            if w.data_zakonczenia is None
        ]
        opcje_doreczenia = [
            (str(w.id), f"{w.id}: {dict(PODATKI_POSTEPOWAN)[w.podatek]}, {w.okres_od} do {w.okres_do}")
            for w in wpisy_postepowan
            if w.rodzaj == "postepowanie_119g" and w.data_doreczenia is None
        ]
        opcje_urzedow = [
            (wpis.kod, f"{wpis.kod} — {wpis.nazwa}")
            for wpis in podatki_urzedy.wykaz_dla(kon.cfg)
        ]
    return strona_ekranu(
        request,
        kon,
        "profile_podatkowe/lista.html",
        {
            "kolumny": KOLUMNY,
            "wiersze": wiersze,
            "kafelki": kafelki,
            "ostrzezenie": ostrzezenie,
            "na_dzien": na_dzien.isoformat(),
            "rok_przychodu_domyslny": str(na_dzien.year - 1),
            "dzisiaj": dzisiaj.isoformat(),
            "profile_do_historii": profile_do_historii,
            "profile_do_popraw": profile_do_popraw,
            "formy": FORMY,
            "statusy_vat": STATUSY_VAT,
            "czestotliwosci_jpk": CZESTOTLIWOSCI_JPK,
            "metody_kasowe": METODY_KASOWE,
            "wplaty_ryczaltu": WPLATY_RYCZALTU,
            "token_metoda": operacje.nowy_token(),
            "urzedy": opcje_urzedow,
            "wylaczenia_kody": tuple(WYLACZENIA_ART113_UST13.items()),
            "token_dodaj": operacje.nowy_token(),
            "token_zaplanuj": operacje.nowy_token(),
            "token_popraw": operacje.nowy_token(),
            "zawieszenia": zawieszenia,
            "zawieszenie_minimalne_dni": uslugi_zawieszenie.minimalny_okres_dni(dzisiaj),
            "opcje_zawieszen": opcje_zawieszen,
            "kolumny_zawieszen": KOLUMNY_ZAWIESZEN,
            "token_zawieszenie": operacje.nowy_token(),
            "token_usun_zawieszenie": operacje.nowy_token(),
            "token_kurs": operacje.nowy_token(),
            "token_podstawa": operacje.nowy_token(),
            "token_przychod": operacje.nowy_token(),
            "sposoby_zaliczek": SPOSOBY_ZALICZEK,
            "tak_nie": TAK_NIE,
            "token_kasowe_zawieszenie": operacje.nowy_token(),
            "kolumny_postepowan": KOLUMNY_POSTEPOWAN,
            "postepowania": postepowania,
            "opcje_postepowan": opcje_postepowan,
            "opcje_doreczenia": opcje_doreczenia,
            "rodzaje_postepowan": RODZAJE_POSTEPOWAN,
            "podatki_postepowan": PODATKI_POSTEPOWAN,
            "decyzje_postepowan": DECYZJE_POSTEPOWAN,
            "token_postepowanie": operacje.nowy_token(),
            "token_zakoncz_postepowanie": operacje.nowy_token(),
            "token_doreczenie_postepowania": operacje.nowy_token(),
            "powiazanie_kontrahenta": POWIAZANIE_KONTRAHENTA,
            "token_kontrahent_powiazany": operacje.nowy_token(),
            "korekta_119g_dni": rejestr_regul.liczba_tekst(rejestr_regul.KOREKTA_119G_TERMIN_DNI, na_dzien),
        },
    )


@router.get(f"{EKRAN.sciezka}/historia")
def historia(request: Request, profil_id: int) -> Response:
    with otworz(request, EKRAN) as kon:
        wpisy = polecenia.pobierz_historie_profilu_podatkowego(
            kon.cfg, kon.conn, profil_id, kontekst=kon.kontekst("historia profilu podatkowego")
        )
    return fragment_historii(request, wpisy, "Brak wpisów historii dla tego profilu.")


@router.get(f"{EKRAN.sciezka}/kurs-odczyt")
def kurs_odczyt(request: Request, rok: str = "") -> Response:
    """Zapisany kurs euro za rok: czysty odczyt, ta sama funkcja co okno. Bez wpisu to zdanie, nie zero."""
    try:
        rok_podatkowy = _rok_z_napisu(rok)
    except NieprawidloweDaneError as blad:
        return fragment_zadania(request, None, blad=str(blad), status=400)
    with otworz(request, EKRAN) as kon:
        kurs_roku = polecenia.kurs_malego_podatnika(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: odczyt kursu euro za {rok_podatkowy}"),
            rok=rok_podatkowy,
        )
    return _fragment_odczytu(
        request, "Kurs euro dla małego podatnika", zdanie_kursu(kurs_roku, rok_podatkowy)
    )


@router.get(f"{EKRAN.sciezka}/przychod-odczyt")
def przychod_odczyt(request: Request, rok: str = "") -> Response:
    """Przychód roku do limitu, czyli kwota, jej źródło i obie wartości: czysty odczyt, ta sama funkcja co okno i CLI."""
    try:
        rok_podatkowy = _rok_z_napisu(rok)
    except NieprawidloweDaneError as blad:
        return fragment_zadania(request, None, blad=str(blad), status=400)
    with otworz(request, EKRAN) as kon:
        tekst = polecenia.przychod_malego_podatnika_zdaniem(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: odczyt przychodu malego podatnika za {rok_podatkowy}"),
            rok=rok_podatkowy,
        )
    return _fragment_odczytu(request, "Przychód małego podatnika", tekst)


@router.get(f"{EKRAN.sciezka}/podstawa-odczyt")
def podstawa_odczyt(request: Request, rok: str = "") -> Response:
    """Wpisana podstawa zaliczek uproszczonych za rok: czysty odczyt, ta sama funkcja co okno."""
    try:
        rok_podatkowy = _rok_z_napisu(rok)
    except NieprawidloweDaneError as blad:
        return fragment_zadania(request, None, blad=str(blad), status=400)
    with otworz(request, EKRAN) as kon:
        podstawa = polecenia.podstawa_zaliczek_uproszczonych(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: odczyt podstawy zaliczek uproszczonych za {rok_podatkowy}"),
            rok=rok_podatkowy,
        )
    return _fragment_odczytu(
        request, "Podstawa zaliczek uproszczonych", zdanie_podstawy(podstawa, rok_podatkowy)
    )


@router.post(f"{EKRAN.sciezka}/dodaj")
def dodaj(
    request: Request,
    token_operacji: str = Form(""),
    obowiazuje_od: str = Form(""),
    forma_opodatkowania: str = Form(""),
    status_vat: str = Form(""),
    czestotliwosc_jpk: str = Form(""),
    kod_urzedu_skarbowego: str = Form(""),
    nazwa_urzedu: str = Form(""),
    adres_urzedu: str = Form(""),
    nip_urzedu: str = Form(""),
    wylaczenia_art113: str = Form(""),
    metoda_kasowa: str = Form(""),
    wplaty_ryczaltu: str = Form("miesieczna"),
    zaliczki_sposob: str = Form(""),
    posrednik: str = Form(""),
    wczesniejsza_dzialalnosc: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        uzupelnij(
            {
                "kod urzędu skarbowego": kod_urzedu_skarbowego,
                "nazwa urzędu": nazwa_urzedu,
                "adres urzędu": adres_urzedu,
            }
        )
        wynik = polecenia.zapisz_profil_podatkowy(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: założenie profilu podatkowego od {obowiazuje_od.strip()}"),
            obowiazuje_od_tekst=obowiazuje_od,
            forma_opodatkowania=forma_opodatkowania,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego.strip(),
            nazwa_urzedu=nazwa_urzedu.strip(),
            adres_urzedu=adres_urzedu.strip(),
            nip_urzedu=nip_urzedu.strip() or None,
            wylaczenia_art113=wylaczenia_art113_z_tekstu(wylaczenia_art113),
            metoda_kasowa=_metoda_z_formularza(metoda_kasowa),
            wplaty_ryczaltu=wplaty_ryczaltu,
            zaliczki_sposob=zaliczki_sposob.strip() or None,
            posrednik_art2pkt25b=_metoda_z_formularza(posrednik),
            wczesniejsza_dzialalnosc=_metoda_z_formularza(wczesniejsza_dzialalnosc),
        )
        return Wynik(
            (f"Zapisano profil podatkowy nr {wynik.profil_id}.", *wynik.ostrzezenia),
            ostrzezenia=bool(wynik.ostrzezenia),
        )

    return uruchom(
        request,
        EKRAN,
        operacja="profil_podatkowy_dodaj",
        tytul="Dodanie profilu podatkowego",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
        odnow_token="tok-wynik-dodaj",
    )


def _fragment_odczytu(request: Request, tytul: str, zdanie: str) -> Response:
    """Zdanie odczytu w fragmencie, którym strona pokazuje wyniki kartotek."""
    return SZABLONY.TemplateResponse(
        request,
        "kartoteki/_wynik.html",
        {"tytul": tytul, "linie": [zdanie], "blok": "", "blad": "", "powtorka": False, "odswiez": ""},
    )


def _rok_z_napisu(tekst: str) -> int:
    """Rok podatkowy z formularza. Tekst, który nie jest liczbą, to odmowa, a nie domyślny rok."""
    try:
        return int(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            "Rok podatkowy musi być liczbą, np. 2027.", kod="web.rok_nieprawidlowy"
        ) from blad


@router.post(f"{EKRAN.sciezka}/kurs")
def kurs(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    """Kurs NBP małego podatnika idzie kolejką: strona nie ma sieci, a zapis robi worker tą samą
    funkcją co `maly-podatnik kurs zapisz`. Ten sam token drugi raz to to samo zadanie."""
    try:
        rok_podatkowy = _rok_z_napisu(rok)
    except NieprawidloweDaneError as blad:
        return fragment_zadania(request, None, blad=str(blad), status=400)
    token = operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "maly_podatnik_kurs",
                {"rok": rok_podatkowy},
                kontekst=kon.kontekst(f"strona: kurs euro dla małego podatnika na {rok_podatkowy}"),
            )
        except KolejkaError as blad:
            if blad.kod == "kolejka.konflikt_tokenu":
                # Ten sam token z innym rokiem nie zleca nic. Odpowiedź niesie nowy token (hx-swap-oob), więc
                # poprawione wysłanie zleca nowe zadanie, a formularz nie zostaje na tym konflikcie.
                return SZABLONY.TemplateResponse(
                    request,
                    "kartoteki/_wynik.html",
                    {
                        "tytul": "Kurs euro", "linie": [], "blok": "", "blad": str(blad), "powtorka": False,
                        "odswiez": "", "odnow": {"id": "tok-wynik-kurs", "token": operacje.nowy_token()},
                    },
                    status_code=409,
                )
            return fragment_zadania(request, None, blad=str(blad), status=400)
    return fragment_zadania(request, zadanie)


@router.post(f"{EKRAN.sciezka}/zaliczka-uproszczona")
def zaliczka_uproszczona(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    dochod_r1: str = Form(""),
    dochod_r2: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_podatkowy = _rok_z_napisu(rok)
        polecenia.zapisz_podstawe_zaliczek_uproszczonych(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: podstawa zaliczek uproszczonych za {rok_podatkowy}"),
            rok=rok_podatkowy,
            dochod_r1=dochod_r1,
            dochod_r2=dochod_r2,
        )
        return [f"Zapisano podstawę zaliczek uproszczonych za {rok_podatkowy} r."]

    return uruchom(
        request,
        EKRAN,
        operacja="zaliczka_uproszczona_podstawa",
        tytul="Podstawa zaliczek uproszczonych",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/przychod-malego")
def przychod_malego(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    """Przychód roku wpisany przez podatnika, gdy program nie zna go z ewidencji: ta sama funkcja co okno i CLI."""

    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_podatkowy = _rok_z_napisu(rok)
        polecenia.zapisz_przychod_roku_malego_podatnika(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: przychód malego podatnika za {rok_podatkowy}"),
            rok=rok_podatkowy,
            kwota=kwota,
        )
        return [f"Zapisano przychód za {rok_podatkowy} r. dla małego podatnika."]

    return uruchom(
        request,
        EKRAN,
        operacja="maly_podatnik_przychod",
        tytul="Przychód małego podatnika",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/metoda-kasowa")
def metoda_kasowa(
    request: Request,
    token_operacji: str = Form(""),
    profil_id: int = Form(0),
    metoda_kasowa: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        uzupelnij(
            {
                "profil": str(profil_id) if profil_id else "",
                "metoda kasowa (art. 21)": metoda_kasowa,
            }
        )
        polecenia.ustaw_metode_kasowa_profilu(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: metoda kasowa w profilu nr {profil_id}"),
            profil_id=profil_id,
            metoda_kasowa=metoda_kasowa == "tak",
        )
        return [f"Zapisano metodę kasową w profilu nr {profil_id}: {metoda_kasowa}."]

    return uruchom(
        request,
        EKRAN,
        operacja="profil_podatkowy_metoda_kasowa",
        tytul="Metoda kasowa w profilu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/zaplanuj")
def zaplanuj(
    request: Request,
    token_operacji: str = Form(""),
    obowiazuje_od: str = Form(""),
    forma_opodatkowania: str = Form(""),
    status_vat: str = Form(""),
    czestotliwosc_jpk: str = Form(""),
    kod_urzedu_skarbowego: str = Form(""),
    nazwa_urzedu: str = Form(""),
    adres_urzedu: str = Form(""),
    nip_urzedu: str = Form(""),
    wylaczenia_art113: str = Form(""),
    metoda_kasowa: str = Form(""),
    wplaty_ryczaltu: str = Form(""),
    zaliczki_sposob: str = Form(""),
    posrednik: str = Form(""),
    wczesniejsza_dzialalnosc: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        uzupelnij(
            {
                "kod urzędu skarbowego": kod_urzedu_skarbowego,
                "nazwa urzędu": nazwa_urzedu,
                "adres urzędu": adres_urzedu,
            }
        )
        wynik = polecenia.zaplanuj_zmiane_profilu_podatkowego(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zaplanowanie zmiany profilu podatkowego od {obowiazuje_od.strip()}"),
            obowiazuje_od_tekst=obowiazuje_od,
            forma_opodatkowania=forma_opodatkowania,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego.strip(),
            nazwa_urzedu=nazwa_urzedu.strip(),
            adres_urzedu=adres_urzedu.strip(),
            nip_urzedu=nip_urzedu.strip() or None,
            wylaczenia_art113=wylaczenia_art113_z_tekstu(wylaczenia_art113),
            metoda_kasowa=_metoda_z_formularza(metoda_kasowa),
            wplaty_ryczaltu=wplaty_ryczaltu.strip() or None,
            zaliczki_sposob=zaliczki_sposob.strip() or None,
            posrednik_art2pkt25b=_metoda_z_formularza(posrednik),
            wczesniejsza_dzialalnosc=_metoda_z_formularza(wczesniejsza_dzialalnosc),
        )
        return Wynik(
            (f"Zaplanowano zmianę profilu: nowy profil nr {wynik.profil_id}.", *wynik.ostrzezenia),
            ostrzezenia=bool(wynik.ostrzezenia),
        )

    return uruchom(
        request,
        EKRAN,
        operacja="profil_podatkowy_zaplanuj",
        tytul="Zmiana profilu podatkowego",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
        odnow_token="tok-wynik-zaplanuj",
    )


@router.post(f"{EKRAN.sciezka}/popraw")
def popraw(
    request: Request,
    token_operacji: str = Form(""),
    profil_id: int = Form(0),
    forma_opodatkowania: str = Form(""),
    status_vat: str = Form(""),
    czestotliwosc_jpk: str = Form(""),
    kod_urzedu_skarbowego: str = Form(""),
    nazwa_urzedu: str = Form(""),
    adres_urzedu: str = Form(""),
    nip_urzedu: str = Form(""),
    wylaczenia_art113: str = Form(""),
    wplaty_ryczaltu: str = Form(""),
    zaliczki_sposob: str = Form(""),
    posrednik: str = Form(""),
    metoda_kasowa: str = Form(""),
    wyczysc_nip: str = Form(""),
    wyczysc_wylaczenia_art113: str = Form(""),
    wczesniejsza_dzialalnosc: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        uzupelnij(
            {
                "profil": str(profil_id) if profil_id else "",
                "kod urzędu skarbowego": kod_urzedu_skarbowego,
                "nazwa urzędu": nazwa_urzedu,
                "adres urzędu": adres_urzedu,
            }
        )
        wynik = polecenia.popraw_profil_podatkowy(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: poprawienie profilu podatkowego nr {profil_id}"),
            profil_id=profil_id,
            forma_opodatkowania=forma_opodatkowania,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego.strip(),
            nazwa_urzedu=nazwa_urzedu.strip(),
            adres_urzedu=adres_urzedu.strip(),
            nip_urzedu=nip_urzedu.strip() or None,
            wyczysc_nip=wyczysc_nip == "tak",
            wylaczenia_art113=wylaczenia_art113_z_tekstu(wylaczenia_art113),
            wyczysc_wylaczenia_art113=wyczysc_wylaczenia_art113 == "tak",
            metoda_kasowa=_metoda_z_formularza(metoda_kasowa),
            wplaty_ryczaltu=wplaty_ryczaltu.strip() or None,
            zaliczki_sposob=zaliczki_sposob.strip() or None,
            posrednik_art2pkt25b=_metoda_z_formularza(posrednik),
            wczesniejsza_dzialalnosc=_metoda_z_formularza(wczesniejsza_dzialalnosc),
        )
        return Wynik(
            (f"Poprawiono profil nr {wynik.profil_id}. Okres bez zmian.", *wynik.ostrzezenia),
            ostrzezenia=bool(wynik.ostrzezenia),
        )

    return uruchom(
        request,
        EKRAN,
        operacja="profil_podatkowy_poprawiony",
        tytul="Popraw profil podatkowy",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
        odnow_token="tok-wynik-popraw",
    )


@router.post(f"{EKRAN.sciezka}/zawieszenie")
def dodaj_zawieszenie(
    request: Request,
    token_operacji: str = Form(""),
    od: str = Form(""),
    do: str = Form(""),
    podstawa: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        nowy_id = polecenia.zapisz_zawieszenie(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zawieszenie działalności od {od.strip()}"),
            od_tekst=od,
            do_tekst=do,
            podstawa=podstawa,
        )
        return f"Zapisano zawieszenie nr {nowy_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="zawieszenie_dodaj",
        tytul="Zawieszenie działalności",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/zawieszenie/kasowe")
def kasowe_zawieszenie(
    request: Request,
    token_operacji: str = Form(""),
    zawieszenie_id: int = Form(...),
    przychody_kasowe: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"okres zawieszenia": str(zawieszenie_id), "metoda kasowa (art. 14c)": przychody_kasowe})
        polecenia.ustaw_przychody_kasowe_zawieszenia(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: metoda kasowa w okresie zawieszenia nr {zawieszenie_id}"),
            zawieszenie_id=zawieszenie_id,
            kasowe=przychody_kasowe == "tak",
        )
        return f"Zapisano metodę kasową w okresie zawieszenia nr {zawieszenie_id}: {przychody_kasowe}."

    return uruchom(
        request,
        EKRAN,
        operacja="zawieszenie_kasowe",
        tytul="Metoda kasowa w okresie zawieszenia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/postepowanie")
def dodaj_postepowanie(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    organ: str = Form(""),
    podatek: str = Form(""),
    okres_od: str = Form(""),
    okres_do: str = Form(""),
    data_wszczecia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "rodzaj": rodzaj,
                "organ": organ,
                "podatek": podatek,
                "okres od": okres_od,
                "okres do": okres_do,
                "data wszczęcia": data_wszczecia,
            }
        )
        nowy_id = polecenia.zapisz_postepowanie_podatkowe(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: kontrola albo postępowanie {podatek} od {data_wszczecia.strip()}"),
            rodzaj=rodzaj,
            organ=organ,
            podatek=podatek,
            okres_od=okres_od,
            okres_do=okres_do,
            data_wszczecia=data_wszczecia,
        )
        return f"Zapisano kontrolę albo postępowanie nr {nowy_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="postepowanie_dodaj",
        tytul="Kontrola albo postępowanie podatkowe",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/postepowanie/zakoncz")
def zakoncz_postepowanie(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_zakonczenia: str = Form(""),
    decyzja: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"wpis": str(wpis_id), "data zakończenia": data_zakonczenia, "decyzja": decyzja})
        if decyzja not in ("tak", "nie"):
            raise ValueError(
                "Odpowiedz tak albo nie: czy postępowanie zakończyła decyzja określająca zobowiązanie."
            )
        polecenia.zakoncz_postepowanie_podatkowe(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zakończenie kontroli albo postępowania nr {wpis_id}"),
            wpis_id=wpis_id,
            data_zakonczenia=data_zakonczenia,
            decyzja=decyzja == "tak",
        )
        return f"Zakończono wpis nr {wpis_id} z dnia {data_zakonczenia.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="postepowanie_zakoncz",
        tytul="Zakończenie kontroli albo postępowania",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/postepowanie/doreczenie")
def doreczenie_postepowania(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_doreczenia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"wpis": str(wpis_id), "data doręczenia": data_doreczenia})
        polecenia.zapisz_doreczenie_postepowania(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: doręczenie zawiadomienia wpisu nr {wpis_id}"),
            wpis_id=wpis_id,
            data_doreczenia=data_doreczenia,
        )
        return f"Zapisano doręczenie zawiadomienia dla wpisu nr {wpis_id} z dnia {data_doreczenia.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="postepowanie_doreczenie",
        tytul="Doręczenie zawiadomienia z art. 200 § 3",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/kontrahent-powiazany")
def kontrahent_powiazany(
    request: Request,
    token_operacji: str = Form(""),
    identyfikator: str = Form(""),
    podmiot_powiazany: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"identyfikator kontrahenta": identyfikator, "podmiot powiązany": podmiot_powiazany})
        if podmiot_powiazany not in ("tak", "nie"):
            raise ValueError("Odpowiedz tak albo nie: czy kontrahent jest podmiotem powiązanym.")
        polecenia.ustaw_podmiot_powiazany_kontrahenta(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: podmiot powiązany kontrahenta {identyfikator.strip()}"),
            identyfikator=identyfikator,
            podmiot_powiazany=podmiot_powiazany == "tak",
        )
        return (
            f"Zapisano odpowiedź o powiązaniu kontrahenta {identyfikator.strip().upper()}: "
            f"{podmiot_powiazany}."
        )

    return uruchom(
        request,
        EKRAN,
        operacja="kontrahent_powiazany",
        tytul="Podmiot powiązany kontrahenta",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/zawieszenie/usun")
def usun_zawieszenie(
    request: Request,
    token_operacji: str = Form(""),
    zawieszenie_id: int = Form(...),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        polecenia.usun_zawieszenie(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie zawieszenia nr {zawieszenie_id}"),
            zawieszenie_id=zawieszenie_id,
        )
        return f"Usunięto zawieszenie nr {zawieszenie_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="zawieszenie_usun",
        tytul="Usunięcie zawieszenia działalności",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )
