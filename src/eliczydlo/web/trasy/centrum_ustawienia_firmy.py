"""Centrum systemu — Ustawienia firmy — odpowiednik
`gui/screens/centrum_ustawienia_firmy.py`.

STRONA NIE ZAPISUJE config.toml (ani żadnego pliku konfiguracji). Tak jak
w oknie: `polecenia.zapisz_ustawienia_firmy` waliduje datę obowiązywania
(zamknięty miesiąc to odmowa), zostawia wpis w dzienniku zdarzeń i zwraca
GOTOWY TEKST do ręcznego wklejenia; plik zostaje nietknięty.

Wejście jest ścisłą listą dozwolonych pól (`POLA`: osiem kluczy
`sekcja.pole`, te same co w oknie). Trasa czyta WYŁĄCZNIE te pola formularza
po nazwie — każde inne pole (np. `rclone_exe`, `*_exe`, ścieżki) w ogóle
nie jest odczytywane, więc nie ma jak dotrzeć do adaptera. Wartości z
cudzysłowem, ukośnikiem odwrotnym i znakami sterującymi odrzuca także
usługa (tekst do wklejenia nie może dopisać obcego klucza). Puste pole nie
zastępuje wartości (program nie wklei pustego `nip = ""`).
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import urzedy as podatki_urzedy
from eliczydlo.uslugi.ustawienia import ZmianaUstawienia, klucz_emaila
from eliczydlo.web import ekrany_gui, operacje
from eliczydlo.web.akcje import Wynik, uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, dostepny, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="centrum_ustawienia_firmy", sciezka="/centrum/ustawienia-firmy")

#: (nazwa pola formularza, etykieta, klucz `sekcja.pole` w config.toml, pole `DaneFirmy`)
#: Klucz e-maila (`podatnik.email` albo `spolka.email`) zależy od formy: przy zapisie wybiera go `klucz_emaila`.
#: — jedyna lista kluczy, które ta strona w ogóle przyjmuje.
POLA: tuple[tuple[str, str, str, str], ...] = (
    ("firma_nazwa", "Nazwa firmy", "firma.nazwa", "nazwa"),
    ("firma_nip", "NIP", "firma.nip", "nip"),
    ("firma_regon", "REGON", "firma.regon", "regon"),
    ("firma_adres", "Adres siedziby", "firma.adres", "adres"),
    ("dzialalnosc_status_vat", "Status podatnika VAT", "dzialalnosc.status_vat", "status_vat"),
    ("jpk_kod_urzedu_skarbowego", "Kod urzędu skarbowego", "jpk.kod_urzedu_skarbowego", "kod_urzedu_skarbowego"),
    ("podatnik_email", "E-mail kontaktowy", "podatnik.email", "email"),
    ("firma_pkd", "PKD", "firma.pkd", "pkd"),
)

#: Zdanie pod nagłówkiem: które pola są pokazane i dlaczego innych nie ma.
#: Ten sam tekst co w oknie (`gui/screens/centrum_ustawienia_firmy.py`).
ZAKRES_KPIR = (
    "Pokazane są pola z config.toml, które trafiają do faktur i deklaracji: dane rejestrowe, status VAT, "
    "kod urzędu skarbowego, e-mail i PKD. Jednoosobowa działalność nie ma KRS ani kapitału zakładowego, "
    "a formy prawnej nie zmienia się na tym ekranie."
)
ZAKRES_HANDLOWE = (
    "Pokazane są pola z config.toml, które ten ekran umie zapisać: dane rejestrowe, status VAT, "
    "kod urzędu skarbowego, e-mail i PKD. KRS, kapitał zakładowy i organ zatwierdzający spółki są w sekcji "
    "[spolka] w config.toml i zmienia się je tam ręcznie."
)


@router.get(EKRAN.sciezka)
def ustawienia_firmy(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dane = polecenia.pobierz_dane_firmy(kon.cfg, kon.conn, kontekst=kon.kontekst("ustawienia firmy"))
        pola = [(nazwa, etykieta, getattr(dane, atrybut)) for nazwa, etykieta, _klucz, atrybut in POLA]
        zakres = ZAKRES_HANDLOWE if dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg) else ZAKRES_KPIR
        dzisiaj = kon.teraz.date().isoformat()
        opcje_urzedow = [
            (wpis.kod, f"{wpis.kod} — {wpis.nazwa}")
            for wpis in podatki_urzedy.wykaz_dla(kon.cfg)
        ]
    return strona_ekranu(
        request,
        kon,
        "centrum/ustawienia_firmy.html",
        {
            "pola": pola,
            "zakres": zakres,
            "dzisiaj": dzisiaj,
            "token_zapisu": operacje.nowy_token(),
            "urzedy": opcje_urzedow,
            "jdg": dostepny(ekrany_gui.TOR_KPIR, kon.cfg),
            "token_zmiany": operacje.nowy_token(),
            "termin_dni": rejestr_regul.liczba_tekst(rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI, kon.teraz.date()),
        },
    )


@router.post(f"{EKRAN.sciezka}/zapisz")
def zapisz(
    request: Request,
    token_operacji: str = Form(""),
    obowiazuje_od: str = Form(""),
    potwierdzam: str = Form(""),
    firma_nazwa: str = Form(""),
    firma_nip: str = Form(""),
    firma_regon: str = Form(""),
    firma_adres: str = Form(""),
    dzialalnosc_status_vat: str = Form(""),
    jpk_kod_urzedu_skarbowego: str = Form(""),
    podatnik_email: str = Form(""),
    firma_pkd: str = Form(""),
) -> Response:
    nowe = {
        "firma_nazwa": firma_nazwa,
        "firma_nip": firma_nip,
        "firma_regon": firma_regon,
        "firma_adres": firma_adres,
        "dzialalnosc_status_vat": dzialalnosc_status_vat,
        "jpk_kod_urzedu_skarbowego": jpk_kod_urzedu_skarbowego,
        "podatnik_email": podatnik_email,
        "firma_pkd": firma_pkd,
    }

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        if not potwierdzam:
            raise ValueError(
                "Zaznacz potwierdzenie: zmiana wpływa na treść PRZYSZŁYCH faktur i deklaracji, a program nie zapisze config.toml sam."
            )
        data = obowiazuje_od.strip()
        if not data:
            raise ValueError("Uzupełnij: obowiązuje od.")
        biezace = polecenia.pobierz_dane_firmy(kon.cfg, kon.conn, kontekst=kon.kontekst("ustawienia firmy: stan przed zapisem"))
        zmiany: list[ZmianaUstawienia] = []
        for nazwa, etykieta, klucz, atrybut in POLA:
            if atrybut == "email":
                klucz = klucz_emaila(kon.cfg)
            obecna = getattr(biezace, atrybut)
            nowa = nowe[nazwa].strip()
            if nowa == obecna:
                continue
            if not nowa:
                raise ValueError(f"Pole „{etykieta}” nie może zostać puste — program nie wkleja pustych wartości.")
            zmiany.append(ZmianaUstawienia(klucz=klucz, z_wartosci=obecna, na_wartosc=nowa, obowiazuje_od=data))
        if not zmiany:
            return Wynik(("Nie wprowadzono żadnych zmian.",))
        wynik = polecenia.zapisz_ustawienia_firmy(
            kon.cfg,
            kon.conn,
            tuple(zmiany),
            kontekst=kon.kontekst(f"strona: zmiana danych firmy obowiązująca od {data}"),
            obowiazuje_od_tekst=data,
        )
        opis = [f"{z.klucz}: „{z.z_wartosci or 'nie ustawiono'}” → „{z.na_wartosc}”" for z in wynik.zastosowane]
        return Wynik(
            (
                f"Program NIE zapisał pliku {wynik.sciezka_pliku}. Skopiuj poniższy tekst i wklej go ręcznie "
                "do właściwych sekcji config.toml. Zmiana została odnotowana w dzienniku zdarzeń.",
                *opis,
            ),
            blok=wynik.do_recznego_wklejenia,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="ustawienia_firmy_zapisz",
        tytul="Zmiana danych firmy",
        odmowa_zwalnia_token=True,
        odnow_token="tok-wynik-ustawienia-firmy",
        token=token_operacji,
        wykonaj=wykonaj,
    )


@router.post(f"{EKRAN.sciezka}/zmiana-danych")
def zmiana_danych(
    request: Request,
    token_operacji: str = Form(""),
    data_zmiany: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        napis = data_zmiany.strip()
        if not napis:
            raise ValueError("Uzupełnij: dzień zmiany danych.")
        data = date.fromisoformat(napis)
        polecenia.zapisz_zmiane_danych_podmiotu(
            kon.cfg,
            kon.conn,
            data,
            kontekst=kon.kontekst(f"strona: zmiana danych w CEIDG i NIP-8 z {data.isoformat()}"),
        )
        dni = rejestr_regul.liczba_tekst(rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI, data)
        return Wynik(
            (
                f"Wpisano zmianę danych z dnia {data:%d.%m.%Y}. Terminy zgłoszeń ({dni} dni od zmiany) "
                "są w skrzynce pracy.",
            )
        )

    return uruchom(
        request,
        EKRAN,
        operacja="zmiana_danych_podmiotu_zapisz",
        tytul="Zmiana danych w CEIDG i NIP-8",
        odmowa_zwalnia_token=True,
        odnow_token="tok-wynik-zmiana-danych",
        token=token_operacji,
        wykonaj=wykonaj,
    )
