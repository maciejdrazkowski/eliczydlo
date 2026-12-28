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
from eliczydlo.podatki import urzedy as podatki_urzedy
from eliczydlo.podatki.profil import WYLACZENIA_ART113_UST13
from eliczydlo.uslugi import kolejka
from eliczydlo.uslugi.podatki import ProfilPodatkowy
from eliczydlo.web import operacje
from eliczydlo.web.akcje import Wynik, data_z_napisu, fragment_historii, uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.place.zasilki import WARUNEK_ART_22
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
#: Podstawa powrotu z kwartalnych na miesięczne (art. 99 ust. 3c–5 ustawy o VAT); kody jak w `podatki.profil`.
PODSTAWY_PRZEJSCIA = (
    ("dobrowolny", "Dobrowolnie po 4 kwartałach (art. 99 ust. 4)"),
    ("prog_zal15", "Próg załącznika nr 15 (art. 99 ust. 3c)"),
    ("import_33a", "Import z art. 33a (art. 99 ust. 3d)"),
    ("brak_terminala", "Brak terminala płatniczego (art. 99 ust. 3e)"),
    ("limit_sprzedazy", "Przekroczenie progu sprzedaży (art. 99 ust. 5 i 6 pkt 2)"),
)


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
                "vat": dict(STATUSY_VAT).get(p.status_vat, p.status_vat),
                "jpk": dict(CZESTOTLIWOSCI_JPK).get(p.czestotliwosc_jpk, p.czestotliwosc_jpk),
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
            "warunek_art_22": WARUNEK_ART_22,
            "token_usun_zawieszenie": operacje.nowy_token(),
            "token_wznow_zawieszenie": operacje.nowy_token(),
            "token_kurs": operacje.nowy_token(),
            "token_zerowa": operacje.nowy_token(),
            "token_zerowa_cofnij": operacje.nowy_token(),
            "token_podstawa": operacje.nowy_token(),
            "token_przychod": operacje.nowy_token(),
            "sposoby_zaliczek": SPOSOBY_ZALICZEK,
            "tak_nie": TAK_NIE,
            "podstawy_przejscia": PODSTAWY_PRZEJSCIA,
            "token_kasowe_zawieszenie": operacje.nowy_token(),
            "powiazanie_kontrahenta": POWIAZANIE_KONTRAHENTA,
            "token_kontrahent_powiazany": operacje.nowy_token(),
            "token_wpis_kasowy": operacje.nowy_token(),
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
        skrot_danych=True,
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


@router.post(f"{EKRAN.sciezka}/zerowa-sprzedaz")
def zerowa_sprzedaz(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    """Trwałe potwierdzenie zerowej sprzedaży VAT za rok, bez sieci: ta sama funkcja co
    `maly-podatnik zerowa-sprzedaz potwierdz`. Odmawia, gdy za rok są wpisy sprzedaży."""

    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_podatkowy = _rok_z_napisu(rok)
        polecenia.potwierdz_zerowa_sprzedaz_vat(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zerowa sprzedaż VAT za {rok_podatkowy}"),
            rok=rok_podatkowy,
        )
        return [f"Zerowa sprzedaż VAT za {rok_podatkowy} r. zapisana."]

    return uruchom(
        request,
        EKRAN,
        operacja="zerowa_sprzedaz_vat_potwierdz",
        tytul="Zerowa sprzedaż VAT",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/zerowa-sprzedaz/cofnij")
def zerowa_sprzedaz_cofnij(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    """Cofnięcie potwierdzenia zerowej sprzedaży za rok: ta sama funkcja co `maly-podatnik zerowa-sprzedaz cofnij`."""

    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_podatkowy = _rok_z_napisu(rok)
        polecenia.cofnij_zerowa_sprzedaz_vat(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: cofnięcie zerowej sprzedaży VAT za {rok_podatkowy}"),
            rok=rok_podatkowy,
        )
        return [f"Potwierdzenie zerowej sprzedaży VAT za {rok_podatkowy} r. cofnięte."]

    return uruchom(
        request,
        EKRAN,
        operacja="zerowa_sprzedaz_vat_cofnij",
        tytul="Cofnięcie zerowej sprzedaży VAT",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
    )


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
    podstawa_przejscia: str = Form(""),
    wyczysc_nip: str = Form(""),
    wyczysc_wylaczenia_art113: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wynik = polecenia.zaplanuj_zmiane_profilu_podatkowego(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zaplanowanie zmiany profilu podatkowego od {obowiazuje_od.strip()}"),
            obowiazuje_od_tekst=obowiazuje_od,
            forma_opodatkowania=forma_opodatkowania.strip() or None,
            status_vat=status_vat.strip() or None,
            czestotliwosc_jpk=czestotliwosc_jpk.strip() or None,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego.strip() or None,
            nazwa_urzedu=nazwa_urzedu.strip() or None,
            adres_urzedu=adres_urzedu.strip() or None,
            nip_urzedu=nip_urzedu.strip() or None,
            wyczysc_nip=wyczysc_nip == "tak",
            wylaczenia_art113=wylaczenia_art113_z_tekstu(wylaczenia_art113),
            wyczysc_wylaczenia_art113=wyczysc_wylaczenia_art113 == "tak",
            metoda_kasowa=_metoda_z_formularza(metoda_kasowa),
            wplaty_ryczaltu=wplaty_ryczaltu.strip() or None,
            zaliczki_sposob=zaliczki_sposob.strip() or None,
            posrednik_art2pkt25b=_metoda_z_formularza(posrednik),
            wczesniejsza_dzialalnosc=_metoda_z_formularza(wczesniejsza_dzialalnosc),
            podstawa_przejscia=podstawa_przejscia.strip() or None,
        )
        return Wynik(
            ("Zaplanowano zmianę profilu.", *wynik.zmiany, *wynik.ostrzezenia),
            # Zmiany wymieniają profile, które zostały przestawione; bez tego HX-Refresh skasowałby je przed odczytem.
            ostrzezenia=bool(wynik.ostrzezenia or wynik.zmiany),
        )

    return uruchom(
        request,
        EKRAN,
        operacja="profil_podatkowy_zaplanuj",
        tytul="Zmiana profilu podatkowego",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
        skrot_danych=True,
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
    podstawa_przejscia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        uzupelnij({"profil": str(profil_id) if profil_id else ""})
        wynik = polecenia.popraw_profil_podatkowy(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: poprawienie profilu podatkowego nr {profil_id}"),
            profil_id=profil_id,
            forma_opodatkowania=forma_opodatkowania.strip() or None,
            status_vat=status_vat.strip() or None,
            czestotliwosc_jpk=czestotliwosc_jpk.strip() or None,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego.strip() or None,
            nazwa_urzedu=nazwa_urzedu.strip() or None,
            adres_urzedu=adres_urzedu.strip() or None,
            nip_urzedu=nip_urzedu.strip() or None,
            wyczysc_nip=wyczysc_nip == "tak",
            wylaczenia_art113=wylaczenia_art113_z_tekstu(wylaczenia_art113),
            wyczysc_wylaczenia_art113=wyczysc_wylaczenia_art113 == "tak",
            metoda_kasowa=_metoda_z_formularza(metoda_kasowa),
            wplaty_ryczaltu=wplaty_ryczaltu.strip() or None,
            zaliczki_sposob=zaliczki_sposob.strip() or None,
            posrednik_art2pkt25b=_metoda_z_formularza(posrednik),
            wczesniejsza_dzialalnosc=_metoda_z_formularza(wczesniejsza_dzialalnosc),
            podstawa_przejscia=podstawa_przejscia.strip() or None,
        )
        return Wynik(
            (f"Poprawiono profil nr {wynik.profil_id}. Okres bez zmian.", *wynik.zmiany, *wynik.ostrzezenia),
            ostrzezenia=bool(wynik.ostrzezenia or wynik.zmiany),
        )

    return uruchom(
        request,
        EKRAN,
        operacja="profil_podatkowy_poprawiony",
        tytul="Popraw profil podatkowy",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odswiez_sam=True, odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/zawieszenie")
def dodaj_zawieszenie(
    request: Request,
    token_operacji: str = Form(""),
    od: str = Form(""),
    do: str = Form(""),
    podstawa: str = Form(""),
    urlopy: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        nowy_id = polecenia.zapisz_zawieszenie(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zawieszenie działalności od {od.strip()}"),
            od_tekst=od,
            do_tekst=do,
            podstawa=podstawa,
            urlopy_tekst=urlopy,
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


@router.post(f"{EKRAN.sciezka}/wpis-kasowy")
def wpis_kasowy(
    request: Request,
    token_operacji: str = Form(""),
    kpir_wpis_id: str = Form(""),
    kasowy: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"wpis KPiR": kpir_wpis_id, "metoda kasowa (art. 14c)": kasowy})
        if not kpir_wpis_id.strip().isdigit():
            raise ValueError("Podaj numer wpisu KPiR z komunikatu o odmowie.")
        if kasowy not in ("tak", "nie"):
            raise ValueError("Odpowiedz tak albo nie: czy przychód z tego wpisu jest z metody kasowej.")
        return polecenia.ustaw_wpis_kasowy_zawieszenia(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: metoda kasowa wpisu KPiR nr {kpir_wpis_id.strip()}"),
            kpir_wpis_id=int(kpir_wpis_id),
            kasowy=kasowy == "tak",
        )

    return uruchom(
        request,
        EKRAN,
        operacja="wpis_kasowy_zawieszenia",
        tytul="Metoda kasowa wpisu KPiR",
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


@router.post(f"{EKRAN.sciezka}/zawieszenie/wznow")
def wznow_zawieszenie(
    request: Request,
    token_operacji: str = Form(""),
    zawieszenie_id: int = Form(...),
    data_wznowienia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        polecenia.wznow_zawieszenie(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: wznowienie zawieszenia nr {zawieszenie_id}"),
            zawieszenie_id=zawieszenie_id,
            data_wznowienia_tekst=data_wznowienia,
        )
        return f"Wznowiono działalność w zawieszeniu nr {zawieszenie_id} od {data_wznowienia.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="zawieszenie_wznow",
        tytul="Wznowienie działalności",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka, odmowa_zwalnia_token=True,
    )
