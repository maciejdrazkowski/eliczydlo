"""Osoby i umowy płacowe płatnika (kartoteka płacowa) — odpowiednik
`gui/screens/kartoteka_placowa.py`.

Odczyt: `polecenia.lista_umow_placowych`, `polecenia.stan_stop_wypadkowych` i `polecenia.lista_podstaw_etatu`.
Czynności jak w oknie: dodanie osoby z umową, korekta umowy, zakończenie umowy
otwartej, dodanie stopy, zakończenie stopy i korekta stopy, podstawa z etatu (zapis i zamknięcie) i zgłoszenia ZUS w KEDU
5.7 (ZUA, ZZA, ZWUA). Strona niczego nie liczy; odmowy usługi (w tym odmowa zmiany okresu
rozliczonego w DRA) wracają jako komunikat. PESEL przychodzi w formularzach w treści żądania, nigdy w adresie
strony. Na stronie wraca zamaskowany, a pełny tylko w polu danych zgłoszenia po wczytaniu tej osoby.

Wybór kodu tytułu i rodzaju idzie z zamkniętej listy: „brak" przy kodzie
znaczy nieodpłatne powołanie (kod pusty), a zgodność kodu z rodzajem pilnuje
usługa.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any, TypeVar

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.place import (
    PODPOWIEDZ_ZRODLA_STOPY,
    StopaWypadkowa,
    UmowaPlacowa,
    WplataPfron,
    ZestawienieZfss,
    ZnacznikNiepelnosprawnosci,
    inne_zrodla_umowy,
    opcje_kup,
    opis_wymiaru,
)
from eliczydlo.web import operacje
from eliczydlo.web.akcje import koniec_miesiaca_okna, odczyt, uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.formaty import ODMOWY_DOMENOWE, SKROT_SHA256, odmowa_xml
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem

router = APIRouter()
EKRAN = Ekran(
    klucz="kartoteka_placowa",
    sciezka="/kartoteka-placowa",
    pokrywa=("dialogi_ubezpieczenie", "dialogi_zgloszenia_zus"),
)

_RODZAJE = (
    ("umowa_o_prace", "Umowa o pracę"),
    ("umowa_zlecenia", "Umowa zlecenia"),
    ("powolanie", "Powołanie (członek zarządu)"),
    ("umowa_o_dzielo", "Umowa o dzieło"),
)
_ODPLATNOSC = (("tak", "Tak, wypłacana"), ("nie", "Nie, nieodpłatna"))
_TAK_NIE = (("tak", "Tak"), ("nie", "Nie"))
_KODY = (
    ("011000", "011000 — umowa o pracę"),
    ("041100", "041100 — umowa zlecenia"),
    ("225000", "225000 — powołanie z wynagrodzeniem"),
    ("brak", "brak — bez kodu (powołanie nieodpłatne, umowa o dzieło)"),
)
def _kup(na_dzien: date) -> tuple[tuple[str, str], ...]:
    """Opcje KUP z rejestru reguł na dzień: procenty kosztów z ustawy o PIT, nie stałe w stronie."""
    return (
        ("podstawowe", "Podstawowe"),
        ("podwyzszone", "Podwyższone"),
        ("procent20", f"{rejestr_regul.procent_tekst(rejestr_regul.KUP_PROCENT_ZLECENIA, na_dzien)}% (zlecenie, dzieło)"),
        ("tworca", f"{rejestr_regul.procent_tekst(rejestr_regul.KUP_PROCENT_TWORCA, na_dzien)}% z praw autorskich (twórca)"),
        ("brak", "Brak"),
    )
_PIT2 = (("tak", "Tak"), ("nie", "Nie"))
_PRAWO_EMERYTURY_RENTY = (("nie", "Nie"), ("emerytura", "Emerytura"), ("renta", "Renta"))
_ZWOLNIENIE_ART21 = (
    ("brak", "brak (kasuje zwolnienie)"),
    ("powrot_152", "pkt 152: powrót z zagranicy"),
    ("rodzina_153", "pkt 153: rodzina 4+"),
    ("emeryt_154", "pkt 154: praca po wieku emerytalnym"),
)
_STOPIEN_ZNACZNIKA = (("lekki", "lekki"), ("umiarkowany", "umiarkowany"), ("znaczny", "znaczny"))
_TAK_NIE = (("tak", "tak"), ("nie", "nie"))
_STOPIEN_NIEPELNOSPRAWNOSCI = (
    ("0", "0 — bez orzeczenia"),
    ("1", "1 — lekki"),
    ("2", "2 — umiarkowany"),
    ("3", "3 — znaczny"),
    ("4", "4 — orzeczenie do 16. roku życia"),
)
_PIT2_PLATNIKOW = (("1", "Jeden płatnik (1/12)"), ("2", "Dwóch płatników (1/24)"), ("3", "Trzech płatników (1/36)"))
_WNIOSEK_31C = (("nie", "Nie"), ("tak", "Tak"))
_PPK = (("nie_uczestniczy", "Nie uczestniczy"), ("uczestniczy", "Uczestniczy"))
def _oswiadczenia(na_dzien: date) -> tuple[tuple[str, str], ...]:
    """Oświadczenia o podstawie składek; wiek studenta z rejestru reguł na dzień."""
    wiek = rejestr_regul.liczba_tekst(rejestr_regul.ZUS_STUDENT_WIEK_DO_LAT, na_dzien)
    return (
        ("student_do_26", f"Student do {wiek} lat (bez składek ZUS i zdrowotnej)"),
        ("zbieg_z_etatem", "Zbieg z etatem (podstawa z etatu z kartoteki podstaw osoby)"),
    )

KOLUMNY_UMOW = (
    Kolumna("osoba", "Osoba"),
    Kolumna("pesel", "PESEL"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("wymiar", "Wymiar etatu"),
    Kolumna("od", "Od"),
    Kolumna("do", "Do"),
    Kolumna("kod", "Kod tytułu"),
    Kolumna("zakres", "Zakres składek"),
    Kolumna("kup", "KUP"),
    Kolumna("pit2", "PIT-2"),
    Kolumna("ppk", "PPK"),
    Kolumna("inne_zrodla", "Inne źródła"),
)
KOLUMNY_STOP = (
    Kolumna("od", "Od"),
    Kolumna("do", "Do"),
    Kolumna("stopa", "Stopa"),
    Kolumna("zrodlo", "Źródło"),
)
KOLUMNY_PODSTAW = (
    Kolumna("osoba", "Osoba"),
    Kolumna("od", "Miesiąc od"),
    Kolumna("do", "Miesiąc do"),
    Kolumna("kwota", "Kwota za miesiąc (zł)"),
)


def _etykieta(wartosci: tuple[tuple[str, str], ...], klucz: str) -> str:
    return dict(wartosci).get(klucz, klucz)


def _kod_z_formularza(kod_tytulu: str) -> str | None:
    """`brak` w formularzu to nieodpłatne powołanie, czyli brak kodu."""
    return None if kod_tytulu == "brak" else kod_tytulu


def _opcje_kup_z_uslugi(na_dzien: date) -> tuple[tuple[str, str, str], ...]:
    """KUP z usługi dla formularza: każda opcja niesie zestaw „rodzaj/odpłatność”, w którym
    usługa ją dopuszcza. Strona tylko to odczytuje; odmowę przy zapisie daje usługa."""
    dla: dict[str, list[str]] = {kup: [] for kup, _ in _kup(na_dzien)}
    for rodzaj, _ in _RODZAJE:
        for odplatnosc, _ in _ODPLATNOSC:
            for kup in opcje_kup(rodzaj, wynagradzany=odplatnosc == "tak"):
                dla[kup].append(f"{rodzaj}/{odplatnosc}")
    return tuple((kup, etykieta, " ".join(dla[kup])) for kup, etykieta in _kup(na_dzien))


def _wybor_wymagany(wartosc: str, nazwa: str) -> str:
    """Pole wyboru, którego brak w formularzu to odmowa, a nie wartość domyślna: pusty „— wybierz —”
    nie staje się ani jednym płatnikiem PIT-2, ani „nie” przy wniosku z art. 31c."""
    if not wartosc.strip():
        raise ValueError(f"Wybierz: {nazwa}. Program nie zgaduje tej wartości.")
    return wartosc.strip()


_ZWOLNIENIE_FP: tuple[tuple[str, str], ...] = (
    ("powrot_z_urlopu", "Powrót z urlopu macierzyńskiego, rodzicielskiego lub wychowawczego (36 mies.)"),
    ("bezrobotny_50", "Bezrobotny 50+ z ewidencji PUP (12 mies.)"),
    ("bezrobotny_do_30", "Skierowany bezrobotny do 30 lat z PUP (12 mies.)"),
)


def _tak_nie_z_formularza(wartosc: str) -> bool | None:
    """Pole tak/nie formularza: brak wyboru to `None`. Usługa decyduje, czy go brak jest odmową."""
    return {"tak": True, "nie": False}.get(wartosc)


T = TypeVar("T", UmowaPlacowa, StopaWypadkowa)


def _wybrana(pozycje: Sequence[T], wybor: str, nazwa: str) -> T | None:
    """Pozycja z wyboru po id. Pusty wybór to brak korekty; nieznane id to 404, nie zgadywanie."""
    if not wybor:
        return None
    for poz in pozycje:
        if str(poz.id) == wybor:
            return poz
    raise HTTPException(status_code=404, detail=f"Nie ma takiej pozycji ({nazwa} nr {wybor}).")


def _formularz_korekty_umowy(u: UmowaPlacowa) -> dict[str, str]:
    """Obecne wartości umowy w polach korekty. Te same reguły co okno (`_SkorygujUmoweDialog`),
    żeby korekta bez zmian zapisała to samo, co jest w kartotece."""

    def tak_nie(wartosc: bool | None) -> str:
        return "" if wartosc is None else "tak" if wartosc else "nie"

    return {
        "id": str(u.id),
        "osoba": f"{u.imie} {u.nazwisko}, PESEL {u.pesel_zamaskowany}",
        "obowiazuje_od": u.obowiazuje_od.isoformat(),
        "obowiazuje_do": u.obowiazuje_do.isoformat() if u.obowiazuje_do else "",
        "rodzaj": u.rodzaj,
        "odplatnosc": "tak" if u.wynagradzany else "nie",
        # Umowa bez kodu (dzieło, nieodpłatne powołanie) ma w formularzu „brak”, jak przy dodaniu.
        "kod_tytulu": u.kod_tytulu or "brak",
        "kup": u.kup,
        "zarzad_inny_platnik": tak_nie(u.zarzad_inny_platnik),
        "dzielo_na_rzecz_pracodawcy": tak_nie(u.dzielo_na_rzecz_pracodawcy),
        "pit2": "tak" if u.pit2 else "nie",
        "pit2_platnikow": str(u.pit2_platnikow),
        "wniosek_31c": "tak" if u.wniosek_31c else "nie",
        "ppk": u.ppk,
        "ppk_rezygnacja": u.ppk_rezygnacja.isoformat() if u.ppk_rezygnacja else "",
        "wymiar_etatu": u.wymiar_etatu or "",
        "naleznosc_umowy": "" if u.naleznosc_umowy is None else str(u.naleznosc_umowy),
        "naleznosc_nieokreslona": "tak" if u.naleznosc_nieokreslona else "",
        "zwolnienie_fp": u.zwolnienie_fp or "",
        "zwolnienie_fp_data": u.zwolnienie_fp_data.isoformat() if u.zwolnienie_fp_data else "",
        "chorobowe": "tak" if "chorobowe" in u.zakres and u.rodzaj == "umowa_zlecenia" else "",
        "oswiadczenie": u.oswiadczenie or "",
        "oswiadczenie_data": u.oswiadczenie_data.isoformat() if u.oswiadczenie_data else "",
    }


def _formularz_korekty_stopy(s: StopaWypadkowa) -> dict[str, str]:
    """Obecne wartości stopy w polach korekty (jak `_DodajStopeDialog` w oknie: przecinek w stopie)."""
    return {
        "id": str(s.id),
        "obowiazuje_od": s.obowiazuje_od.isoformat(),
        "obowiazuje_do": s.obowiazuje_do.isoformat() if s.obowiazuje_do else "",
        "stopa": s.stopa.replace(".", ","),
        "podstawa": s.podstawa,
    }


KOLUMNY_ZNACZNIKOW = (
    Kolumna("id", "Nr"),
    Kolumna("osoba", "Osoba"),
    Kolumna("stopien", "Stopień"),
    Kolumna("od", "Od"),
    Kolumna("do", "Do"),
    Kolumna("podstawa", "Podstawa"),
)


def _wiersze_znacznikow(znaczniki: list[ZnacznikNiepelnosprawnosci]) -> list[dict[str, str]]:
    """Znaczniki do tabeli z numerem, którym zamyka się albo usuwa wpis. PESEL na stronie nie występuje."""
    return [
        {
            "id": str(z.id),
            "osoba": f"{z.imie} {z.nazwisko}",
            "stopien": z.stopien,
            "od": z.od.isoformat(),
            "do": z.do.isoformat() if z.do else "bez końca",
            "podstawa": z.podstawa,
        }
        for z in znaczniki
    ]


@router.get(EKRAN.sciezka)
def kartoteka_placowa(request: Request, skoryguj: str = "", skoryguj_stope: str = "") -> Response:
    """Strona z kartoteką. `skoryguj` i `skoryguj_stope` (id z listy) wypełniają formularze korekty
    obecnymi wartościami z serwera, tak jak okno po wyborze pozycji."""
    return _strona_kartoteki(request, skoryguj=skoryguj, skoryguj_stope=skoryguj_stope)


@router.post(f"{EKRAN.sciezka}/wczytaj-dane")
def wczytaj_dane_osoby_strona(request: Request, dane_pesel: str = Form("")) -> Response:
    """Zapisane dane osoby do formularza zgłoszenia. PESEL idzie w treści żądania, nie w adresie strony,
    bo adres trafia do historii przeglądarki i do logów. Formularz wypełnia się tymi danymi, więc pusty
    nie kasuje adresów zapisanych w kartotece."""
    return _strona_kartoteki(request, dane_pesel=dane_pesel)


def _strona_kartoteki(
    request: Request, *, skoryguj: str = "", skoryguj_stope: str = "", dane_pesel: str = ""
) -> Response:
    with otworz(request, EKRAN) as kon:
        umowy = polecenia.lista_umow_placowych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kartoteka płacowa: umowy")
        )
        stan = polecenia.stan_stop_wypadkowych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("kartoteka płacowa: stopy")
        )
        stopy = stan.stopy
        dane_osoby: dict[str, str] = {}
        if dane_pesel.strip():
            dane_osoby = polecenia.dane_zgloszenia_osoby_stan(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("kartoteka płacowa: dane osoby do zgłoszenia"),
                pesel_tekst=dane_pesel.strip(),
            )
        wiersze_umow = [
            {
                "osoba": f"{u.imie} {u.nazwisko}",
                "pesel": u.pesel_zamaskowany,
                "rodzaj": _etykieta(_RODZAJE, u.rodzaj),
                "wymiar": opis_wymiaru(u),
                "od": u.obowiazuje_od.isoformat(),
                "do": u.obowiazuje_do.isoformat() if u.obowiazuje_do else "trwa",
                "kod": u.kod_tytulu or "—",
                "zakres": ", ".join(u.zakres) or "—",
                "kup": _etykieta(_kup(kon.teraz.date()), u.kup),
                "pit2": "tak" if u.pit2 else "nie",
                "ppk": _etykieta(_PPK, u.ppk),
                "inne_zrodla": inne_zrodla_umowy(u),
            }
            for u in umowy
        ]
        wiersze_stop = [
            {
                "od": s.obowiazuje_od.isoformat(),
                "do": s.obowiazuje_do.isoformat() if s.obowiazuje_do else "trwa",
                "stopa": f"{s.stopa.replace('.', ',')} %",
                "zrodlo": s.podstawa,
            }
            for s in stopy
        ]
        # Podstawa z etatu należy do osoby, nie do umowy: jedna pozycja na osobę, nawet przy kilku umowach.
        osoby_podstawy = list(
            {
                str(u.ubezpieczony_id): f"{u.imie} {u.nazwisko}, PESEL {u.pesel_zamaskowany}"
                for u in umowy
            }.items()
        )
        # Tabela pokazuje okna podstaw wszystkich osób z kartoteki, każda osoba z osobnym odczytem usługi.
        kontekst_podstaw = kon.kontekst("kartoteka płacowa: podstawy z etatu")
        wiersze_podstaw = [
            {"osoba": etykieta, "od": p.miesiac_od, "do": p.miesiac_do or "nadal", "kwota": p.kwota_tekst}
            for ubezpieczony_id, etykieta in osoby_podstawy
            for p in polecenia.lista_podstaw_etatu(
                kon.cfg, kon.conn, kontekst=kontekst_podstaw, ubezpieczony_id=int(ubezpieczony_id)
            )
        ]
        zgloszenia_zus = _formularz_zgloszen(kon)
        wiersze_znacznikow = _wiersze_znacznikow(
            polecenia.lista_znacznikow_niepelnosprawnosci(
                kon.cfg, kon.conn, kontekst=kon.kontekst("kartoteka płacowa: znaczniki")
            )
        )
        otwarte = [
            (str(u.id), f"{u.imie} {u.nazwisko} — {u.pesel_zamaskowany} — od {u.obowiazuje_od.isoformat()}")
            for u in umowy
            if u.obowiazuje_do is None
        ]
        wszystkie_umowy = [
            (str(u.id), f"{u.imie} {u.nazwisko} — {u.pesel_zamaskowany} — od {u.obowiazuje_od.isoformat()}")
            for u in umowy
        ]
        stopy_otwarte = [
            (str(s.id), f"{s.stopa.replace('.', ',')} % — od {s.obowiazuje_od.isoformat()}")
            for s in stopy
            if s.obowiazuje_do is None
        ]
        stopy_wszystkie = [
            (str(s.id), f"{s.stopa.replace('.', ',')} % — od {s.obowiazuje_od.isoformat()}")
            for s in stopy
        ]
        kafelki = (
            ("Umów w kartotece", str(len(umowy))),
            ("Umów otwartych", str(len(otwarte))),
            ("Stóp wypadkowych", str(len(stopy))),
        )
    umowa_do_korekty = _wybrana(umowy, skoryguj, "umowa")
    stopa_do_korekty = _wybrana(stopy, skoryguj_stope, "stopa")
    # KUP do korekty to te same dopuszczone wartości, których pilnuje zapis (`place.py`, odmowa „KUP nie pasuje”).
    kup_korekty = (
        () if umowa_do_korekty is None else opcje_kup(umowa_do_korekty.rodzaj, wynagradzany=umowa_do_korekty.wynagradzany)
    )
    return strona_ekranu(
        request,
        kon,
        "kartoteka_placowa/lista.html",
        {
            "wartosci_umowy": None if umowa_do_korekty is None else _formularz_korekty_umowy(umowa_do_korekty),
            "wartosci_stopy": None if stopa_do_korekty is None else _formularz_korekty_stopy(stopa_do_korekty),
            "kup_korekty_umowy": kup_korekty,
            "kolumny_umow": KOLUMNY_UMOW,
            "wiersze_umow": wiersze_umow,
            "kolumny_stop": KOLUMNY_STOP,
            "wiersze_stop": wiersze_stop,
            "kafelki": kafelki,
            "do_zakonczenia": otwarte,
            "do_skorygowania": wszystkie_umowy,
            "osoby_podstawy": osoby_podstawy,
            "kolumny_podstaw": KOLUMNY_PODSTAW,
            "wiersze_podstaw": wiersze_podstaw,
            "zgloszenia_zus": zgloszenia_zus,
            "token_zgloszenia": operacje.nowy_token(),
            "stopy_do_zakonczenia": stopy_otwarte,
            "stopy_do_skorygowania": stopy_wszystkie,
            "opcje_rodzaju": _RODZAJE,
            "opcje_odplatnosci": _ODPLATNOSC,
            "opcje_kodu": _KODY,
            "opcje_kup": _opcje_kup_z_uslugi(kon.teraz.date()),
            "limit_mlodych": rejestr_regul.liczba_tekst(rejestr_regul.ZWOLNIENIE_MLODYCH_LIMIT, kon.teraz.date()),
            "powrot_lat": rejestr_regul.liczba_tekst(rejestr_regul.ZWOLNIENIE_POWROT_LAT, kon.teraz.date()),
            "rodzina_dzieci": rejestr_regul.liczba_tekst(rejestr_regul.ZWOLNIENIE_RODZINA_DZIECI, kon.teraz.date()),
            "opcje_zarzadu_inny": _TAK_NIE,
            "opcje_dzielo_na_rzecz": _TAK_NIE,
            "opcje_zwolnienie_fp": _ZWOLNIENIE_FP,
            "opcje_pit2": _PIT2,
            "opcje_prawo_emerytury_renty": _PRAWO_EMERYTURY_RENTY,
            "opcje_zwolnienia_art21": _ZWOLNIENIE_ART21,
            "opcje_stopien_niepelnosprawnosci": _STOPIEN_NIEPELNOSPRAWNOSCI,
            "opcje_pit2_platnikow": _PIT2_PLATNIKOW,
            "opcje_wniosek_31c": _WNIOSEK_31C,
            "opcje_ppk": _PPK,
            "opcje_oswiadczenia": _oswiadczenia(kon.teraz.date()),
            "podpowiedz_zrodla_stopy": PODPOWIEDZ_ZRODLA_STOPY,
            "komunikat_stopy": stan.komunikat,
            "zakres_stopy": stan.zakres,
            "token_umowa": operacje.nowy_token(),
            "token_skoryguj": operacje.nowy_token(),
            "token_zakoncz": operacje.nowy_token(),
            "token_stopa": operacje.nowy_token(),
            "token_status_osoby": operacje.nowy_token(),
            "token_dane_osoby": operacje.nowy_token(),
            "dane_osoby": dane_osoby,
            "dane_pesel": dane_pesel.strip(),
            "token_znacznik": operacje.nowy_token(),
            "token_znacznik_zamknij": operacje.nowy_token(),
            "token_znacznik_usun": operacje.nowy_token(),
            "kolumny_znacznikow": KOLUMNY_ZNACZNIKOW,
            "wiersze_znacznikow": wiersze_znacznikow,
            "token_zfss": operacje.nowy_token(),
            "opcje_stopien_znacznika": _STOPIEN_ZNACZNIKA,
            "opcje_tak_nie": _TAK_NIE,
            "token_zwolnienie": operacje.nowy_token(),
            "token_fep": operacje.nowy_token(),
            "token_fep_zakoncz": operacje.nowy_token(),
            "token_iwa": operacje.nowy_token(),
            "token_stopa_zakoncz": operacje.nowy_token(),
            "token_stopa_skoryguj": operacje.nowy_token(),
            "token_podstawa_etatu": operacje.nowy_token(),
            "token_podstawa_etatu_zamknij": operacje.nowy_token(),
        },
    )


@router.post(f"{EKRAN.sciezka}/umowa")
def dodaj_umowe(
    request: Request,
    token_operacji: str = Form(""),
    imie: str = Form(""),
    nazwisko: str = Form(""),
    pesel: str = Form(""),
    rodzaj: str = Form(""),
    odplatnosc: str = Form(""),
    kod_tytulu: str = Form(""),
    kup: str = Form(""),
    pit2: str = Form(""),
    pit2_platnikow: str = Form(""),
    wniosek_31c: str = Form(""),
    zarzad_inny_platnik: str = Form(""),
    dzielo_na_rzecz_pracodawcy: str = Form(""),
    zwolnienie_fp: str = Form(""),
    zwolnienie_fp_data: str = Form(""),
    ppk: str = Form(""),
    obowiazuje_od: str = Form(""),
    obowiazuje_do: str = Form(""),
    dobrowolne_chorobowe: str = Form(""),
    oswiadczenie: str = Form(""),
    oswiadczenie_data: str = Form(""),
    ppk_rezygnacja: str = Form(""),
    wymiar_etatu: str = Form(""),
    naleznosc_umowy: str = Form(""),
    naleznosc_nieokreslona: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        # PESEL w tej liście jest tylko sprawdzany na obecność; numer nie trafia
        # do komunikatu, do kontekstu ani do wyniku.
        uzupelnij(
            {
                "imię": imie,
                "nazwisko": nazwisko,
                "PESEL": pesel,
                "rodzaj umowy": rodzaj,
                "odpłatność": odplatnosc,
                "kod tytułu": kod_tytulu,
                "KUP": kup,
                "PIT-2": pit2,
                "PPK": ppk,
                "data początku": obowiazuje_od,
            }
        )
        umowa_id = polecenia.zapisz_umowe_placowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: dodanie umowy płacowej"),
            imie=imie.strip(),
            nazwisko=nazwisko.strip(),
            pesel=pesel,
            rodzaj=rodzaj,
            obowiazuje_od_tekst=obowiazuje_od.strip(),
            obowiazuje_do_tekst=obowiazuje_do.strip() or None,
            wynagradzany=odplatnosc == "tak",
            kod_tytulu=_kod_z_formularza(kod_tytulu),
            kup=kup,
            pit2=pit2 == "tak",
            pit2_platnikow=int(_wybor_wymagany(pit2_platnikow, "liczba płatników PIT-2")),
            wniosek_31c=_wybor_wymagany(wniosek_31c, "wniosek o niepobieranie zaliczek (art. 31c)") == "tak",
            zarzad_inny_platnik=_tak_nie_z_formularza(zarzad_inny_platnik),
            dzielo_na_rzecz_pracodawcy=_tak_nie_z_formularza(dzielo_na_rzecz_pracodawcy),
            zwolnienie_fp=zwolnienie_fp.strip() or None,
            zwolnienie_fp_data=zwolnienie_fp_data.strip() or None,
            ppk=ppk,
            dobrowolne_chorobowe=bool(dobrowolne_chorobowe),
            oswiadczenie=oswiadczenie or None,
            oswiadczenie_data_tekst=oswiadczenie_data.strip() or None,
            ppk_rezygnacja_tekst=ppk_rezygnacja.strip() or None,
            wymiar_etatu=wymiar_etatu.strip() or None,
            naleznosc_umowy_tekst=naleznosc_umowy.strip() or None,
            naleznosc_nieokreslona=bool(naleznosc_nieokreslona),
        )
        return f"Zapisano umowę nr {umowa_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="umowa_placowa_dodaj",
        odmowa_zwalnia_token=True,
        tytul="Dodanie umowy płacowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/skoryguj")
def skoryguj_umowe(
    request: Request,
    token_operacji: str = Form(""),
    umowa_id: int = Form(...),
    rodzaj: str = Form(""),
    odplatnosc: str = Form(""),
    kod_tytulu: str = Form(""),
    kup: str = Form(""),
    pit2: str = Form(""),
    pit2_platnikow: str = Form(""),
    wniosek_31c: str = Form(""),
    zarzad_inny_platnik: str = Form(""),
    dzielo_na_rzecz_pracodawcy: str = Form(""),
    zwolnienie_fp: str = Form(""),
    zwolnienie_fp_data: str = Form(""),
    ppk: str = Form(""),
    obowiazuje_od: str = Form(""),
    obowiazuje_do: str = Form(""),
    dobrowolne_chorobowe: str = Form(""),
    oswiadczenie: str = Form(""),
    oswiadczenie_data: str = Form(""),
    ppk_rezygnacja: str = Form(""),
    wymiar_etatu: str = Form(""),
    naleznosc_umowy: str = Form(""),
    naleznosc_nieokreslona: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "rodzaj umowy": rodzaj,
                "odpłatność": odplatnosc,
                "kod tytułu": kod_tytulu,
                "KUP": kup,
                "PIT-2": pit2,
                "liczba płatników PIT-2": pit2_platnikow,
                "wniosek o niepobieranie zaliczek": wniosek_31c,
                "PPK": ppk,
                "data początku": obowiazuje_od,
            }
        )
        wynik = polecenia.skoryguj_umowe_placowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: korekta umowy nr {umowa_id}"),
            umowa_id=umowa_id,
            rodzaj=rodzaj,
            obowiazuje_od_tekst=obowiazuje_od.strip(),
            obowiazuje_do_tekst=obowiazuje_do.strip() or None,
            wynagradzany=odplatnosc == "tak",
            kod_tytulu=_kod_z_formularza(kod_tytulu),
            kup=kup,
            pit2=pit2 == "tak",
            pit2_platnikow=int(pit2_platnikow),
            wniosek_31c=wniosek_31c == "tak",
            zarzad_inny_platnik=_tak_nie_z_formularza(zarzad_inny_platnik),
            dzielo_na_rzecz_pracodawcy=_tak_nie_z_formularza(dzielo_na_rzecz_pracodawcy),
            zwolnienie_fp=zwolnienie_fp.strip() or None,
            zwolnienie_fp_data=zwolnienie_fp_data.strip() or None,
            ppk=ppk,
            dobrowolne_chorobowe=bool(dobrowolne_chorobowe),
            oswiadczenie=oswiadczenie or None,
            oswiadczenie_data_tekst=oswiadczenie_data.strip() or None,
            ppk_rezygnacja_tekst=ppk_rezygnacja.strip() or None,
            wymiar_etatu=wymiar_etatu.strip() or None,
            naleznosc_umowy_tekst=naleznosc_umowy.strip() or None,
            naleznosc_nieokreslona=bool(naleznosc_nieokreslona),
        )
        return " ".join([f"Skorygowano umowę nr {umowa_id}.", *wynik.uwagi])

    return uruchom(
        request,
        EKRAN,
        operacja="umowa_placowa_skoryguj",
        id_tokenu="tok-umowa-skoryguj",
        odmowa_zwalnia_token=True,
        tytul="Korekta umowy płacowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/zakoncz")
def zakoncz_umowe(
    request: Request,
    token_operacji: str = Form(""),
    umowa_id: int = Form(...),
    obowiazuje_do: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data końca": obowiazuje_do})
        polecenia.zakoncz_umowe_placowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zakończenie umowy nr {umowa_id}"),
            umowa_id=umowa_id,
            obowiazuje_do_tekst=obowiazuje_do.strip(),
        )
        return f"Umowa nr {umowa_id} zakończona z dniem {obowiazuje_do.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="umowa_placowa_zakoncz",
        odmowa_zwalnia_token=True,
        tytul="Zakończenie umowy płacowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/stopa")
def dodaj_stope(
    request: Request,
    token_operacji: str = Form(""),
    obowiazuje_od: str = Form(""),
    obowiazuje_do: str = Form(""),
    stopa: str = Form(""),
    podstawa: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {"data początku": obowiazuje_od, "stopa": stopa, "źródło stopy": podstawa}
        )
        stopa_id = polecenia.zapisz_stope_wypadkowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: dodanie stopy wypadkowej"),
            obowiazuje_od_tekst=obowiazuje_od.strip(),
            obowiazuje_do_tekst=obowiazuje_do.strip() or None,
            stopa_tekst=stopa.strip(),
            podstawa=podstawa,
        )
        return f"Zapisano stopę wypadkową nr {stopa_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="stopa_wypadkowa_dodaj",
        odmowa_zwalnia_token=True,
        tytul="Dodanie stopy wypadkowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/fep")
def znacznik_fep_strona(
    request: Request,
    token_operacji: str = Form(""),
    umowa_id: int = Form(...),
    od_dnia: str = Form(""),
    podstawa: str = Form(""),
) -> Response:
    """Znacznik FEP w kartotece osoby: ta sama funkcja co CLI `place fep ustaw`. Brak podstawy albo daty to odmowa
    z komunikatem, bez zgadywania."""

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"od dnia FEP": od_dnia, "podstawa FEP": podstawa})
        polecenia.ustaw_znacznik_fep(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: znacznik FEP umowy nr {umowa_id}"),
            umowa_id=umowa_id,
            od_dnia_tekst=od_dnia.strip(),
            podstawa=podstawa,
        )
        return f"Zapisano znacznik FEP w umowie nr {umowa_id} od {od_dnia.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="umowa_placowa_znacznik_fep",
        odmowa_zwalnia_token=True,
        tytul="Znacznik FEP w kartotece osoby",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/fep-zakoncz")
def zakoncz_fep_strona(
    request: Request,
    token_operacji: str = Form(""),
    umowa_id: int = Form(...),
    do_dnia: str = Form(""),
) -> Response:
    """Zakończenie znacznika FEP: ta sama funkcja co CLI `place fep zakoncz`. Pusta data to odmowa z komunikatem."""

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"do dnia FEP": do_dnia})
        polecenia.zakoncz_znacznik_fep(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zakończenie FEP umowy nr {umowa_id}"),
            umowa_id=umowa_id,
            do_dnia_tekst=do_dnia.strip(),
        )
        return f"Zakończono znacznik FEP w umowie nr {umowa_id} do {do_dnia.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="umowa_placowa_zakoncz_fep",
        odmowa_zwalnia_token=True,
        tytul="Zakończenie znacznika FEP w kartotece osoby",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/zwolnienie-art21")
def zwolnienie_art21_strona(
    request: Request,
    token_operacji: str = Form(""),
    umowa_id: int = Form(...),
    rodzaj: str = Form(""),
    data_oswiadczenia: str = Form(""),
    rok_od: str = Form(""),
    dzieci: str = Form(""),
) -> Response:
    """Zwolnienie z art. 21 ust. 1 pkt 152–154: ta sama funkcja co CLI `place umowa zwolnienie`.
    Rodzaj „brak” kasuje zwolnienie; warunki i odmowy liczy usługa."""

    def wykonaj(kon: KontekstEkranu) -> str:
        zwolnienie = None if rodzaj == "brak" else rodzaj
        if zwolnienie is not None:
            uzupelnij({"rodzaj zwolnienia": rodzaj, "data oświadczenia": data_oswiadczenia})
        wynik = polecenia.ustaw_zwolnienie_art21_umowy(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zwolnienie z art. 21 umowy nr {umowa_id}"),
            umowa_id=umowa_id,
            rodzaj=zwolnienie,
            data_tekst=data_oswiadczenia.strip(),
            rok_od_tekst=rok_od.strip(),
            dzieci_tekst=dzieci.strip(),
        )
        if zwolnienie is None:
            return f"Skasowano zwolnienie z art. 21 ust. 1 pkt 152–154 w umowie nr {umowa_id}."
        return " ".join([f"Zapisano zwolnienie z art. 21 ust. 1 pkt 152–154 w umowie nr {umowa_id}.", *wynik.uwagi])

    return uruchom(
        request,
        EKRAN,
        operacja="umowa_placowa_zwolnienie_art21",
        odmowa_zwalnia_token=True,
        tytul="Zwolnienie z art. 21 ust. 1 pkt 152–154",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        id_tokenu="tok-zwolnienie-art21",
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/podstawa-etatu")
def podstawa_etatu_strona(
    request: Request,
    token_operacji: str = Form(""),
    ubezpieczony_id: int = Form(...),
    miesiac_od: str = Form(""),
    miesiac_do: str = Form(""),
    bez_konca: str = Form(""),
    kwota: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"miesiąc od": miesiac_od, "kwota": kwota})
        koniec = koniec_miesiaca_okna(miesiac_do, bez_konca)
        # Komunikat z usługi podaje miesiące do korekty DRA; zapisany koniec okna widać na liście podstaw.
        return polecenia.zapisz_podstawe_etatu(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: podstawa z etatu osoby nr {ubezpieczony_id} od {miesiac_od.strip()}"),
            ubezpieczony_id=ubezpieczony_id,
            miesiac_od=miesiac_od.strip(),
            miesiac_do=koniec,
            kwota_tekst=kwota.strip(),
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="podstawa_etatu_dodaj",
        odmowa_zwalnia_token=True,
        tytul="Dodanie podstawy z etatu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/podstawa-etatu-zamknij")
def zamknij_podstawe_etatu_strona(
    request: Request,
    token_operacji: str = Form(""),
    ubezpieczony_id: int = Form(...),
    miesiac_do: str = Form(""),
    potwierdzam_korekte_dra: bool = Form(False),
) -> Response:
    """Zamknięcie podstawy z etatu osoby z kartoteki: ta sama usługa co okno profilu i CLI `podatki podstawa-etatu-zamknij`."""

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"ostatni miesiąc okna": miesiac_do})
        return polecenia.zamknij_podstawe_etatu(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zamknięcie podstawy z etatu osoby nr {ubezpieczony_id}"),
            ubezpieczony_id=ubezpieczony_id,
            miesiac_do=miesiac_do.strip(),
            potwierdzam_korekte_dra=potwierdzam_korekte_dra,
        )

    return uruchom(
        request,
        EKRAN,
        operacja="podstawa_etatu_zamknij",
        odmowa_zwalnia_token=True,
        tytul="Zamknięcie podstawy z etatu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/status-osoby")
def zapisz_status_osoby_strona(
    request: Request,
    token_operacji: str = Form(""),
    pesel: str = Form(""),
    prawo_emerytury_renty: str = Form(""),
    stopien: str = Form(""),
    od_dnia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "PESEL": pesel,
                "emerytura lub renta": prawo_emerytury_renty,
                "niepełnosprawność": stopien,
                "obowiązuje od": od_dnia,
            }
        )
        polecenia.zapisz_status_osoby(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: status osoby"),
            pesel_tekst=pesel.strip(),
            prawo_emerytury_renty=prawo_emerytury_renty.strip(),
            stopien_tekst=stopien.strip(),
            od_dnia_tekst=od_dnia.strip(),
        )
        return "Zapisano status osoby."

    return uruchom(
        request,
        EKRAN,
        operacja="status_osoby_zapisz",
        id_tokenu="tok-status-osoby",
        odmowa_zwalnia_token=True,
        tytul="Status osoby",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/dane-osoby")
def zapisz_dane_osoby_strona(
    request: Request,
    token_operacji: str = Form(""),
    pesel: str = Form(""),
    nazwisko_rodowe: str = Form(""),
    obywatelstwo: str = Form(""),
    kod_zawodu: str = Form(""),
    kod_oddzialu_nfz: str = Form(""),
    zameldowanie_kod: str = Form(""),
    zameldowanie_miejscowosc: str = Form(""),
    zameldowanie_gmina: str = Form(""),
    zameldowanie_ulica: str = Form(""),
    zameldowanie_dom: str = Form(""),
    zameldowanie_lokal: str = Form(""),
    zameldowanie_telefon: str = Form(""),
    zamieszkanie_kod: str = Form(""),
    zamieszkanie_miejscowosc: str = Form(""),
    zamieszkanie_gmina: str = Form(""),
    zamieszkanie_ulica: str = Form(""),
    zamieszkanie_dom: str = Form(""),
    zamieszkanie_lokal: str = Form(""),
    zamieszkanie_telefon: str = Form(""),
    korespondencja_kod: str = Form(""),
    korespondencja_miejscowosc: str = Form(""),
    korespondencja_ulica: str = Form(""),
    korespondencja_dom: str = Form(""),
    korespondencja_lokal: str = Form(""),
    korespondencja_telefon: str = Form(""),
    wczytano: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        # Dane wczytane dla innej osoby nie zapisują się pod ten PESEL: pusta pola wysłane z cudzym `wczytano`
        # skasowałyby adresy tej osoby.
        if wczytano.strip() and wczytano.strip() != pesel.strip():
            raise NieprawidloweDaneError(
                "Dane wczytano dla innego PESEL, wczytaj je ponownie", kod="place.dane_osoby"
            )

        def pole(wartosc: str) -> str | None:
            # Formularz bez wczytanych danych wysyła puste pola: wtedy pustość zostawia zapis, a jawne czyszczenie
            # jest możliwe tylko po wczytaniu danych z kartoteki (pole `wczytano`).
            if not wczytano and not wartosc.strip():
                return None
            return wartosc.strip()

        uzupelnij(
            {
                "PESEL": pesel,
                "nazwisko rodowe": nazwisko_rodowe,
                "obywatelstwo": obywatelstwo,
                "kod wykonywanego zawodu": kod_zawodu,
                "kod oddziału NFZ": kod_oddzialu_nfz,
                "kod pocztowy zameldowania": zameldowanie_kod,
                "miejscowość zameldowania": zameldowanie_miejscowosc,
                "numer domu zameldowania": zameldowanie_dom,
            }
        )
        polecenia.zapisz_dane_zgloszenia_osoby(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: dane osoby do zgłoszenia"),
            pesel_tekst=pesel.strip(),
            nazwisko_rodowe=pole(nazwisko_rodowe),
            obywatelstwo=pole(obywatelstwo),
            kod_zawodu=pole(kod_zawodu),
            kod_oddzialu_nfz=pole(kod_oddzialu_nfz),
            zameldowanie_kod=pole(zameldowanie_kod),
            zameldowanie_miejscowosc=pole(zameldowanie_miejscowosc),
            zameldowanie_gmina=pole(zameldowanie_gmina),
            zameldowanie_ulica=pole(zameldowanie_ulica),
            zameldowanie_dom=pole(zameldowanie_dom),
            zameldowanie_lokal=pole(zameldowanie_lokal),
            zameldowanie_telefon=pole(zameldowanie_telefon),
            zamieszkanie_kod=pole(zamieszkanie_kod),
            zamieszkanie_miejscowosc=pole(zamieszkanie_miejscowosc),
            zamieszkanie_gmina=pole(zamieszkanie_gmina),
            zamieszkanie_ulica=pole(zamieszkanie_ulica),
            zamieszkanie_dom=pole(zamieszkanie_dom),
            zamieszkanie_lokal=pole(zamieszkanie_lokal),
            zamieszkanie_telefon=pole(zamieszkanie_telefon),
            korespondencja_kod=pole(korespondencja_kod),
            korespondencja_miejscowosc=pole(korespondencja_miejscowosc),
            korespondencja_ulica=pole(korespondencja_ulica),
            korespondencja_dom=pole(korespondencja_dom),
            korespondencja_lokal=pole(korespondencja_lokal),
            korespondencja_telefon=pole(korespondencja_telefon),
        )
        return "Zapisano dane osoby do zgłoszenia ZUA i ZZA."

    return uruchom(
        request,
        EKRAN,
        operacja="dane_osoby_zgloszenia_zapisz",
        id_tokenu="tok-dane-osoby",
        odmowa_zwalnia_token=True,
        tytul="Dane osoby do zgłoszenia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


def _opis_pfron_strona(wplata: WplataPfron) -> str:
    """Zestawienie wpłaty PFRON jako tekst na stronie: liczy usługa, tu tylko podpisy liczb."""
    if not wplata.obowiazek:
        return f"Brak obowiązku wpłaty: {wplata.powod_braku}."
    return (
        f"Wpłata za {wplata.okres}: {wplata.kwota} zł. "
        f"Etaty zatrudnienia {wplata.etaty_zatrudnienia}, wyłączone {wplata.wylaczone_etaty} "
        f"(z nich z orzeczeniem {wplata.wylaczone_z_orzeczeniem}), osób niepełnosprawnych "
        f"{wplata.etaty_niepelnosprawnych}, brakujące do 6 % {wplata.brakujace_etaty}."
        + (f" Zastrzeżenie: {wplata.zastrzezenie}." if wplata.zastrzezenie else "")
    )


def _opis_zfss_strona(zestawienie: ZestawienieZfss) -> str:
    odpis = zestawienie.odpis
    if odpis.kwota == 0:
        return f"Brak odpisu: {odpis.powod_braku}."
    wynik = f"Odpis za {zestawienie.rok}: {odpis.kwota} zł."
    if odpis.terminy_ustawowe:
        wynik += f" Do 31 maja {odpis.pierwsza_rata} zł, do 30 września {odpis.druga_rata} zł."
    else:
        wynik += " Raty bez terminów ustawowych (fundusz na wniosek pracodawcy, art. 6 ust. 2a)."
    if odpis.zastrzezenie:
        wynik += f" Zastrzeżenie: {odpis.zastrzezenie}"
    if zestawienie.planowana:
        wynik += (
            " Kwota planowana: miesiące, które jeszcze nie minęły, liczą się ze stanu etatów na dziś. "
            "Po końcu roku skoryguj do faktycznej przeciętnej."
        )
    return wynik


@router.post(f"{EKRAN.sciezka}/znacznik")
def zapisz_znacznik_strona(
    request: Request,
    token_operacji: str = Form(""),
    pesel: str = Form(""),
    stopien: str = Form(""),
    od: str = Form(""),
    do_dnia: str = Form("", alias="do"),
    podstawa: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"PESEL": pesel, "stopień": stopien, "od kiedy": od, "podstawa": podstawa})
        polecenia.zapisz_znacznik_niepelnosprawnosci(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: znacznik niepełnosprawności"),
            pesel_tekst=pesel.strip(),
            stopien_tekst=stopien.strip(),
            od_tekst=od.strip(),
            do_tekst=do_dnia.strip() or None,
            podstawa=podstawa,
        )
        return "Zapisano znacznik niepełnosprawności."

    return uruchom(
        request,
        EKRAN,
        operacja="znacznik_zapisz",
        odmowa_zwalnia_token=True,
        tytul="Znacznik niepełnosprawności",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/znacznik/zamknij")
def zamknij_znacznik_strona(
    request: Request,
    token_operacji: str = Form(""),
    znacznik_id: int = Form(...),
    do_dnia: str = Form("", alias="do"),
) -> Response:
    """Zamknięcie znacznika bez końca: ta sama funkcja co CLI `place znacznik zamknij`. Pusta data albo
    data wcześniejsza niż początek to odmowa z komunikatem, bez zapisu."""

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"do kiedy": do_dnia})
        polecenia.zamknij_znacznik_niepelnosprawnosci(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zamknięcie znacznika nr {znacznik_id}"),
            znacznik_id=znacznik_id,
            do_tekst=do_dnia.strip(),
        )
        return f"Zamknięto znacznik nr {znacznik_id} ostatnim dniem {do_dnia.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="znacznik_zamknij",
        odmowa_zwalnia_token=True,
        tytul="Zamknięcie znacznika niepełnosprawności",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/znacznik/usun")
def usun_znacznik_strona(
    request: Request,
    token_operacji: str = Form(""),
    znacznik_id: int = Form(...),
    powod: str = Form(""),
) -> Response:
    """Usunięcie błędnego znacznika: ta sama funkcja co CLI `place znacznik usun`, ślad w dzienniku."""

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"powód usunięcia": powod})
        polecenia.usun_znacznik_niepelnosprawnosci(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie znacznika nr {znacznik_id}"),
            znacznik_id=znacznik_id,
            powod=powod,
        )
        return f"Usunięto znacznik nr {znacznik_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="znacznik_usun",
        odmowa_zwalnia_token=True,
        tytul="Usunięcie błędnego znacznika niepełnosprawności",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/zfss-dobrowolny")
def zfss_dobrowolny_strona(
    request: Request,
    token_operacji: str = Form(""),
    wlaczony: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"fundusz na wniosek": wlaczony})
        tak = wlaczony.strip() == "tak"
        polecenia.ustaw_zfss_dobrowolny(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: ZFŚS na wniosek"),
            wlaczony=tak,
        )
        return "Fundusz na wniosek pracodawcy: włączony." if tak else "Fundusz na wniosek pracodawcy: wyłączony."

    return uruchom(
        request,
        EKRAN,
        operacja="zfss_dobrowolny_ustaw",
        id_tokenu="tok-zfss-dobrowolny",
        odmowa_zwalnia_token=True,
        tytul="Fundusz socjalny na wniosek",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/zestawienie-pfron")
def zestawienie_pfron_strona(
    request: Request,
    okres: str = Form(""),
    wylaczone_etaty: str = Form(""),
    wylaczone_z_orzeczeniem: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        # Pole wyłączeń nie jest wymagane: poniżej progu brak liczby nie zmienia wyniku, a od progu
        # usługa sama odmawia z pytaniem, więc strona nie ma tu własnego warunku.
        uzupelnij({"miesiąc": okres})
        wplata = polecenia.zestawienie_pfron(
            kon.cfg,
            kon.conn,
            okres.strip(),
            kontekst=kon.kontekst("strona: zestawienie PFRON"),
            etaty_wylaczone=wylaczone_etaty,
            etaty_wylaczone_z_orzeczeniem=wylaczone_z_orzeczeniem,
        )
        return _opis_pfron_strona(wplata)

    return odczyt(
        request,
        EKRAN,
        operacja="zestawienie_pfron",
        tytul="Wpłata na PFRON",
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/zestawienie-zfss")
def zestawienie_zfss_strona(
    request: Request,
    rok: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"rok": rok})
        if not rok.strip().isdigit():
            raise ValueError("Rok to cztery cyfry.")
        zestawienie = polecenia.zestawienie_zfss(
            kon.cfg,
            kon.conn,
            int(rok.strip()),
            dzisiaj=date.today(),
            kontekst=kon.kontekst("strona: zestawienie ZFŚS"),
        )
        return _opis_zfss_strona(zestawienie)

    return odczyt(
        request,
        EKRAN,
        operacja="zestawienie_zfss",
        tytul="Odpis na ZFŚS",
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/iwa-ciaglosc")
def potwierdz_iwa_strona(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"rok": rok})
        polecenia.potwierdz_ciaglosc_zgloszenia_iwa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: potwierdzenie ciągłości ZUS-IWA"),
            rok_tekst=rok,
        )
        return f"Potwierdzono ciągłość zgłoszenia w ZUS za {rok.strip()} r."

    return uruchom(
        request,
        EKRAN,
        operacja="ciaglosc_zgloszenia_iwa_potwierdz",
        odmowa_zwalnia_token=True,
        tytul="Potwierdzenie ciągłości ZUS-IWA",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/stopa/zakoncz")
def zakoncz_stope(
    request: Request,
    token_operacji: str = Form(""),
    stopa_id: int = Form(...),
    obowiazuje_do: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data końca": obowiazuje_do})
        polecenia.zakoncz_stope_wypadkowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zakończenie stopy nr {stopa_id}"),
            stopa_id=stopa_id,
            obowiazuje_do_tekst=obowiazuje_do.strip(),
        )
        return f"Stopa nr {stopa_id} zakończona z dniem {obowiazuje_do.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="stopa_wypadkowa_zakoncz",
        odmowa_zwalnia_token=True,
        tytul="Zakończenie stopy wypadkowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/stopa/skoryguj")
def skoryguj_stope(
    request: Request,
    token_operacji: str = Form(""),
    stopa_id: int = Form(...),
    obowiazuje_od: str = Form(""),
    obowiazuje_do: str = Form(""),
    stopa: str = Form(""),
    podstawa: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {"data początku": obowiazuje_od, "stopa": stopa, "źródło stopy": podstawa}
        )
        polecenia.skoryguj_stope_wypadkowa(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: korekta stopy nr {stopa_id}"),
            stopa_id=stopa_id,
            obowiazuje_od_tekst=obowiazuje_od.strip(),
            obowiazuje_do_tekst=obowiazuje_do.strip() or None,
            stopa_tekst=stopa.strip(),
            podstawa=podstawa,
        )
        return f"Skorygowano stopę nr {stopa_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="stopa_wypadkowa_skoryguj",
        id_tokenu="tok-stopa-skoryguj",
        odmowa_zwalnia_token=True,
        tytul="Korekta stopy wypadkowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


# --- Zgłoszenia ZUS w KEDU 5.7: ZUA, ZZA, ZWUA (tor OBA: JDG i spółka) ---
#
# `POST /kartoteka-placowa/zgloszenie-zus` zapisuje plik tą samą usługą co CLI (`zus zgloszenie`, `zus wyrejestrowanie`)
# i pokazuje wydruk kontrolny z SHA-256. `POST /kartoteka-placowa/zgloszenie-zus/pobierz` oddaje
# plik zapisany na nowo; inny SHA-256 niż na wydruku to 409, jak przy DRA. Wysyłkę i wpis w rejestrze robi człowiek.

_ODMOWA_ZGLOSZENIA = "Zgłoszenie nie powstało. "
_POLECENIE_CLI_ZGLOSZENIA = {
    "ZUA": "zus zgloszenie",
    "ZZA": "zus zgloszenie",
    "ZWUA": "zus wyrejestrowanie",
}


def _umowa_z_formularza(osoba: str) -> int | None:
    """Pusty wybór albo „wlasciciel” to właściciel; liczba to id umowy z kartoteki płacowej."""
    if osoba in ("", "wlasciciel"):
        return None
    if not osoba.isdigit():
        raise HTTPException(status_code=400, detail="Zła osoba zgłoszenia.")
    return int(osoba)


def _pola_zgloszenia(
    rodzaj: str, osoba: str, kod_przyczyny: str, okres: str
) -> dict[str, str]:
    """Pola formularza w postaci, w jakiej wracają do przycisku „Pobierz” (ukryte pola)."""
    return {
        "rodzaj": rodzaj.strip(),
        "osoba": osoba.strip(),
        "kod_przyczyny": kod_przyczyny.strip(),
        "okres": okres.strip(),
    }


def _okres_z_formularza(tekst: str) -> int | None:
    """Numer okresu właściciela z pola formularza: puste albo 0 to najnowszy zakończony tytuł, reszta to liczba."""
    czysty = tekst.strip()
    if czysty in ("", "0"):
        return None
    if not czysty.isdigit():
        raise HTTPException(status_code=400, detail="Numer okresu właściciela to liczba całkowita.")
    return int(czysty)


def _argumenty_zgloszenia(pola: dict[str, str]) -> dict[str, Any]:
    """Argumenty `polecenia.zapisz_zgloszenie_zus` z pól formularza; zła osoba to 400 przed zapisem.
    Wybór „wspolnik” to wspólnik jednoosobowej spółki z o.o., bez umowy."""
    wspolnik = pola["osoba"] == "wspolnik"
    return {
        "rodzaj": pola["rodzaj"],
        "umowa_id": None if wspolnik else _umowa_z_formularza(pola["osoba"]),
        "kod_przyczyny": pola["kod_przyczyny"],
        "okres_id": _okres_z_formularza(pola["okres"]),
        "wspolnik": wspolnik,
    }


def _strona_zgloszenia(
    request: Request,
    kon: KontekstEkranu,
    pola: dict[str, str],
    *,
    wynik: Any = None,
    blad: str = "",
    status: int = 200,
) -> Response:
    kontekst: dict[str, Any] = {
        "blad": blad,
        "wydruk": polecenia.wydruk_kontrolny_zgloszenia_zus(wynik) if wynik is not None else "",
        "sciezka": str(wynik.sciezka) if wynik is not None else "",
        "sha256": wynik.sha256 if wynik is not None else "",
        "pola_pobrania": [*pola.items(), ("sha256", wynik.sha256 if wynik is not None else "")],
        "token_pobrania": operacje.nowy_token(),
        "powrot": "/kartoteka-placowa",
    }
    return strona_ekranu(request, kon, "kartoteka_placowa/zgloszenie_zus.html", kontekst, status=status)


@router.post("/kartoteka-placowa/zgloszenie-zus")
def plik_zgloszenia_zus(
    request: Request,
    rodzaj: str = Form(""),
    osoba: str = Form(""),
    kod_przyczyny: str = Form(""),
    okres: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    pola = _pola_zgloszenia(rodzaj, osoba, kod_przyczyny, okres)
    argumenty = _argumenty_zgloszenia(pola)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_zgloszenie_zus(
                kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: zgłoszenie ZUS {pola['rodzaj']}"), **argumenty
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = odmowa_xml(
                blad,
                wstep=_ODMOWA_ZGLOSZENIA,
                polecenie_cli=_POLECENIE_CLI_ZGLOSZENIA.get(pola["rodzaj"], "zus zgloszenie"),
            )
            return _strona_zgloszenia(request, kon, pola, blad=odmowa, status=409)
        return _strona_zgloszenia(request, kon, pola, wynik=wynik)


@router.post("/kartoteka-placowa/zgloszenie-zus/pobierz")
def pobierz_zgloszenie_zus(
    request: Request,
    rodzaj: str = Form(""),
    osoba: str = Form(""),
    kod_przyczyny: str = Form(""),
    okres: str = Form(""),
    sha256: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Oddaje plik zgłoszenia zapisany na nowo tą samą usługą; inny SHA-256 niż na wydruku to 409 z nowym wydrukiem."""
    pola = _pola_zgloszenia(rodzaj, osoba, kod_przyczyny, okres)
    argumenty = _argumenty_zgloszenia(pola)
    if not SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.zapisz_zgloszenie_zus(
                kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: pobranie zgłoszenia ZUS {pola['rodzaj']}"), **argumenty
            )
        except ODMOWY_DOMENOWE as blad:
            odmowa = odmowa_xml(
                blad,
                wstep=_ODMOWA_ZGLOSZENIA,
                polecenie_cli=_POLECENIE_CLI_ZGLOSZENIA.get(pola["rodzaj"], "zus zgloszenie"),
            )
            return _strona_zgloszenia(request, kon, pola, blad=odmowa, status=409)
        if wynik.sha256 != sha256:
            return _strona_zgloszenia(
                request,
                kon,
                pola,
                wynik=wynik,
                blad=(
                    "Dane zmieniły się od wygenerowania pliku (inny SHA-256). Plik zapisano na nowo. "
                    "Sprawdź wydruk kontrolny poniżej i pobierz plik jeszcze raz."
                ),
                status=409,
            )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))


def _formularz_zgloszen(kon: KontekstEkranu) -> dict[str, Any]:
    """Wybory w sekcji „Zgłoszenia ZUS”: rodzaje, osoby z kartoteki płacowej (z kodem tytułu), kody przyczyny."""
    umowy = polecenia.lista_umow_placowych(kon.cfg, kon.conn, kontekst=kon.kontekst("Osoby i umowy: zgłoszenia ZUS"))
    return {
        "rodzaje": [
            ("ZUA", "ZUA (ubezpieczenia społeczne i zdrowotne)"),
            ("ZZA", "ZZA (tylko ubezpieczenie zdrowotne)"),
            ("ZWUA", "ZWUA (wyrejestrowanie)"),
        ],
        "umowy": [
            {"id": umowa.id, "opis": f"{umowa.imie} {umowa.nazwisko}, umowa nr {umowa.id}, kod {umowa.kod_tytulu}"}
            for umowa in umowy
            if umowa.kod_tytulu is not None
        ],
        "przyczyny": polecenia.KODY_PRZYCZYN_WYREJESTROWANIA,
    }
