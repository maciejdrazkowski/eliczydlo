"""Ekran „VAT i JPK” + dialogi JPK (odpowiednik
`gui/screens/vat_jpk.py` i `gui/dialogi_jpk.py`).

Rejestry VAT i sumy P_37–P_62 za okres (`polecenia.pobierz_dane_okresu_jpk`:
to dokładnie to, co trafia do JPK_V7M), generowanie JPK_V7M, JPK_PKPiR i
JPK_ST (plik XML jako załącznik, ten sam co z CLI; gdy generator zwróci ostrzeżenie o odpisach,
strona pokazuje je razem ze ścieżką zapisu; walidacja XSD dzieje się w generatorze), uzgodnienie KPiR↔JPK i wysyłka JPK_V7M.

WYSYŁKA: gdy VAT w okresie nie dotyczy firmy (profil zwolniony albo
niezarejestrowany), wysyłka JPK jej nie dotyczy. Strona pokazuje to wprost,
jednym tekstem z `podatki.profil` (firma: `TEKST_VAT_NIE_DOTYCZY`, spółka: `TEKST_VAT_NIE_DOTYCZY_SPOLKI`;
ten sam co okno), bez formularza;
trasa wysyłki istnieje wyłącznie jako zlecenie do kolejki workera
(`jpk_wyslij_v7m`, sieć nie wychodzi z procesu strony) i odmawia (409), gdy za
wybrany okres metoda nie jest miesięczna albo VAT nie dotyczy okresu (dzisiejszy status
VAT nie decyduje). Wysyłka jest NIEODWRACALNA: pisemne
potwierdzenie `WYSLIJ JPK RRRR-MM` i jednorazowy token (`UNIQUE` w kolejce).
Dopóki nie ma decyzji VAT-R, żaden test nie wysyła niczego; test sprawdza
wyłącznie wiersz zlecenia w kolejce.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Callable

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError, NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import kolejka
from eliczydlo.uslugi.korekty_vat import OPCJE_ZWROTU, ZDANIE_BRAKU_TERMINOW_VAT26, zdanie_terminu_vat26
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe, tekst_vat_nie_dotyczy
from eliczydlo.uslugi.maly_podatnik import zdanie_kursu
from eliczydlo.web.wgrywanie import wczytaj_plik
from eliczydlo.web import ekrany, ekrany_gui, operacje
from eliczydlo.web.ekrany import (

    Ekran,
    Kolumna,
    KontekstEkranu,
    dostepny,
    otworz,
    rok_z_napisu,
    sprawdz_potwierdzenie,
    strona_ekranu,
)
from eliczydlo.web.formaty import kwota, opis_odmowy
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_wyniku_pliku
from eliczydlo.web.akcje import Wynik, rok_podatkowy_z_napisu, uruchom
from eliczydlo.web.okres import okres_z_napisu
from eliczydlo.web.okres_miesiaca import (
    nawigacja_okresu,
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    poprzedni_miesiac,
    wykonaj_lub_409,
)
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi.jpk import NAZWA_NALICZONEGO_MIESIACA, PodgladV7, srodowisko_wysylki_jpk
from eliczydlo.web.trasy.zadania import fragment_zadania
from eliczydlo.web.strony import SZABLONY

router = APIRouter()
EKRAN = Ekran(
    klucz="vat_jpk",
    sciezka="/vat-jpk",
    pokrywa=("dialogi_jpk", "dialogi_vat_spolki", "dialogi_korekty_vat"),
    limity_wgrywania={"/vat-jpk/podglad-plik": ekrany.LIMIT_PODGLAD_JPK},
)

_KOLUMNY_SPRZEDAZY = (
    Kolumna("lp", "Lp", liczba=True),
    Kolumna("kontrahent", "Kontrahent"),
    Kolumna("nip", "NIP"),
    Kolumna("dokument", "Dokument"),
    Kolumna("data", "Data"),
    Kolumna("ksef", "Nr KSeF"),
    Kolumna("kwoty", "Kwoty wg stawek"),
)
_KOLUMNY_ZAKUPU = (
    Kolumna("lp", "Lp", liczba=True),
    Kolumna("kontrahent", "Dostawca"),
    Kolumna("nip", "NIP"),
    Kolumna("dokument", "Dokument"),
    Kolumna("data", "Data zakupu"),
    Kolumna("ksef", "Nr KSeF"),
    Kolumna("kwoty", "Kwoty wg stawek"),
)

_BANER_VAT = {
    "czynny": "Firma jest zarejestrowana jako czynny podatnik VAT.",
    "zwolniony": (
        "Firma korzysta ze zwolnienia podmiotowego z VAT — VAT nie jest naliczany. Rejestry poniżej są puste "
        "dlatego, że VAT nie jest naliczany — nie dlatego, że nie było sprzedaży."
    ),
    "utrata": (
    "Zwolnienie z VAT straciło moc od dnia przekroczenia limitu, a VAT-R nie była zgłoszona "
    "przed tym dniem (art. 96 ust. 5 pkt 2). Od tego dnia obowiązuje VAT. Szczegóły są w Skrzynce pracy."
    ),
    "nieustalony": podatki_profil.TEKST_STATUS_NIEUSTALONY_FIRMY,
}
#: Statusy, przy których wysyłka JPK_V7M dotyczy firmy. `utrata` i `nieustalony`
#: nie blokują wysyłki: od dnia utraty VAT obowiązuje z mocy ustawy, a przy
#: nieustalonym statusie baner jest ostrzeżeniem, nie zakazem.
STATUSY_WYSYLKI = frozenset({"czynny", "utrata", "nieustalony"})
_BANER_VAT_INNY = (
    "Firma NIE jest zarejestrowana jako czynny podatnik VAT. Rejestry poniżej są puste dlatego, "
    "że VAT nie jest naliczany — nie dlatego, że nie było sprzedaży."
)


def _baner_vat(status: str, cfg: Konfiguracja) -> str:
    """Baner statusu VAT. Nieustalony status spółki ma radę o kartotece statusu VAT (jej status nie bierze się
    z profilu), firmy o profilu albo Skrzynce. Te same teksty co okno."""
    if status == "nieustalony" and prowadzi_ksiegi_handlowe(cfg):
        return podatki_profil.TEKST_STATUS_NIEUSTALONY_SPOLKI
    return _BANER_VAT.get(status, _BANER_VAT_INNY)


def _brak_metody_wysylki(kon: KontekstEkranu, okres: str, *, kwartalna: bool) -> str:
    """Tekst braku metody za `okres`. JDG dostaje wskazanie profilu podatkowego, a spółka radę z kartoteki statusu
    VAT za ten okres (`polecenia.rada_braku_metody_spolki`), bo sama odmowa nie mówi, który wpis poprawić."""
    if prowadzi_ksiegi_handlowe(kon.cfg):
        rada = polecenia.rada_braku_metody_spolki(kon.cfg, kon.conn, okres=okres, kwartalna=kwartalna)
        return (
            "Metoda rozliczenia VAT nieznana: kartoteka statusu VAT spółki nie rozstrzyga metody JPK za wybrany okres "
            "— wysyłka JPK jest wyłączona. " + rada + " " + podatki_profil.ZDANIE_O_ZMIANIE_METODY
        )
    return (
        "Metoda rozliczenia VAT nieznana (brak profilu obejmującego cały okres) — "
        "wysyłka JPK jest wyłączona. Uzupełnij profil na ekranie kartoteki "
        "„Profile podatkowe”. " + podatki_profil.ZDANIE_O_ZMIANIE_METODY
    )


def _blad_wysylki(stan: str, kon: KontekstEkranu, okres: str) -> str:
    """Zdanie odmowy wysyłki JPK_V7M, gdy stan metody z okresu nie jest `miesieczna`:
    tekst z profilu dla VAT nie dotyczy, ostrzeżenie o brakującym profilu, a dla
    kwartalnika wskazanie toru JPK_V7K."""
    if stan == "nie_dotyczy":
        return tekst_vat_nie_dotyczy(kon.cfg)
    if stan == "kwartalna":
        return "Za ten okres program składa JPK_V7K (metoda kwartalna): wyślij go z ekranu JPK_V7K."
    return _brak_metody_wysylki(kon, okres, kwartalna=False)


def _blad_wysylki_v7k(stan: str, kon: KontekstEkranu, okres: str) -> str:
    """Odmowa wysyłki JPK_V7K, gdy stan z okresu nie jest `kwartalna`: odwrotny tor
    wobec `_blad_wysylki`, ta sama treść o VAT nie dotyczy i o braku profilu."""
    if stan == "nie_dotyczy":
        return tekst_vat_nie_dotyczy(kon.cfg)
    if stan == "miesieczna":
        return "Za ten okres program składa JPK_V7M (metoda miesięczna): wyślij go z ekranu JPK_V7M."
    return _brak_metody_wysylki(kon, okres, kwartalna=True)


def _sumy_okresu(dane: Any, *, kwartalna: bool) -> list[tuple[str, str]]:
    """Sumy widoku okresu. Podatnik kwartalny ogląda ewidencję miesiąca: P_51, P_53 i P_62 to kwoty deklaracji
    kwartalnej, więc ich tu nie ma, a podatek naliczony miesiąca nie zależy od P_39. Pozostali: P_48 i dalsze z P_39."""
    sumy = [
        ("P_37 (podstawa)", kwota(dane.p_37_suma_podstaw)),
        ("P_38 (należny)", kwota(dane.p_38_podatek_nalezny)),
    ]
    if kwartalna:
        return [*sumy, (NAZWA_NALICZONEGO_MIESIACA, kwota(dane.podatek_naliczony_okresu))]
    return [*sumy, *_sumy_zalezne_od_p39(dane)]


def _sumy_zalezne_od_p39(dane: Any) -> list[tuple[str, str]]:
    """P_48, P_51, P_53 i P_62 zależą od P_39. Gdy P_39 nie jest znane, jeden wiersz z powodem zamiast kwot:
    zera w tym miejscu byłoby zgadywaniem."""
    if dane.p_39_powod:
        return [("P_48, P_51, P_53, P_62", f"nieznane: {dane.p_39_powod}")]
    return [
        ("P_48 (naliczony)", kwota(dane.p_48_podatek_naliczony)),
        ("P_51 (do zapłaty)", kwota(dane.p_51_do_zaplaty)),
        ("P_53 (nadwyżka naliczonego)", kwota(dane.p_53_nadwyzka_naliczonego)),
        ("P_62 (do przeniesienia)", kwota(dane.p_62_do_przeniesienia)),
    ]


def _kwoty_wg_stawek(kwoty: dict[str, Any]) -> str:
    if not kwoty:
        return "(brak)"
    return ", ".join(f"{kod.upper()}={kwota(wartosc)}" for kod, wartosc in sorted(kwoty.items()))


def _zakupy_przed_utrata(kon: KontekstEkranu, rok: int) -> list[dict[str, Any]]:
    """Zakupy sprzed utraty zwolnienia do decyzji właściciela (art. 91 ust. 7d). Ta sama
    lista co CLI `podatki zwiazek-zakupu lista`; strona pokazuje napisy, kwot nie liczy."""
    zakupy = polecenia.pobierz_zakupy_przed_utrata(
        kon.cfg, kon.conn, rok, kontekst=kon.kontekst("VAT i JPK: zakupy przed utratą")
    )
    return [
        {
            "faktura_zakupu_id": z.faktura_zakupu_id,
            "dowod": z.dowod,
            "okres": z.okres,
            "wplyw": z.dzien_tekst,
            "vat": kwota(z.vat),
            "data_decyzji": z.data_decyzji.isoformat() if z.data_decyzji is not None else "",
            "token": operacje.nowy_token(),
        }
        for z in zakupy
    ]


#: Pola P_ zapisanego pliku JPK_V7M, które formularz wysyłki pokazuje: kwoty, na których podatnik płaci.
_POLA_ZAPISANEGO_PLIKU = frozenset({"P_37", "P_38", "P_48", "P_51", "P_53", "P_62"})


def _widok(
    kon: KontekstEkranu,
    okres: str | None,
    rok: int,
    *,
    blad: str = "",
    uzgodnienie: bool = False,
    uwagi: tuple[str, ...] = (),
    uwaga_decyzji: str = "",
    sciezka_zapisu: str = "",
    ostrzezenie_pliku: str = "",
) -> dict[str, Any]:
    kontekst = kon.kontekst("VAT i JPK: odczyt")
    status = polecenia.pobierz_status_vat_biezacy(kon.cfg, kon.conn, kontekst=kontekst)
    # Zakupy idą za rok wybranego okresu, nie za rok z zegara ani z `?rok=`: korekta z art. 91 ust. 7d
    # wchodzi w deklarację za okres, w którym nastąpiła zmiana, także gdy strona jest otwarta rok później.
    rok_zakupow = int(okres[:4]) if okres else rok
    widok: dict[str, Any] = {
        "rok": str(rok),
        # Zerowa sprzedaż dotyczy roku, za który JPK jest składany, czyli poprzedniego (jak w oknie).
        "rok_zerowej": str(rok - 1),
        "okres": okres or "",
        "okres_nazwa": nazwa_miesiaca(okres) if okres else "",
        # Zakładki miesięcy: bez wybranego okresu pokazują rok poprzedniego miesiąca, bez zaznaczenia.
        "okres_nawigacji": okres or poprzedni_miesiac(kon.teraz),
        # Strona wraca też pod adresem POST-a, więc odsyłacze idą od adresu ekranu, nie względnego `?okres=`.
        "nawigacja_miesiaca": nawigacja_okresu(
            okres or poprzedni_miesiac(kon.teraz), zaznacz=bool(okres), sciezka=EKRAN.sciezka
        ),
        "blad": blad,
        "uwagi_pozycji": uwagi,
        "uwaga_decyzji": uwaga_decyzji,
        "sciezka_zapisu": sciezka_zapisu,
        "ostrzezenie_pliku": ostrzezenie_pliku,
        "status_vat": status,
        "baner": _baner_vat(status, kon.cfg),
        "wysylka_dotyczy": status in STATUSY_WYSYLKI,
        "nie_dotyczy_wysylki": tekst_vat_nie_dotyczy(kon.cfg),
        "brak_metody": "",
        "pkpir": dostepny(ekrany_gui.TOR_KPIR, kon.cfg),
        "kolumny_sprzedazy": _KOLUMNY_SPRZEDAZY,
        "kolumny_zakupu": _KOLUMNY_ZAKUPU,
        "sprzedaz": [],
        "zakup": [],
        "sumy": [],
        "raport": "",
        "raport_zgodne": True,
        "token_v7m": operacje.nowy_token(),
        "token_v7k": operacje.nowy_token(),
        "token_wysylki_v7k": operacje.nowy_token(),
        "token_pkpir": operacje.nowy_token(),
        "token_st": operacje.nowy_token(),
        "token_kurs": operacje.nowy_token(),
        "token_zerowa": operacje.nowy_token(),
        "token_zerowa_cofnij": operacje.nowy_token(),
        "zakupy_przed_utrata": _zakupy_przed_utrata(kon, rok_zakupow),
        "prog_uzasadnienia_korekty": kwota(
            polecenia.pobierz_prog_uzasadnienia_korekty(kon.cfg, kon.conn, kontekst=kontekst)
        ),
        "token_wysylki": operacje.nowy_token(),
        "token_zamknij_probe": operacje.nowy_token(),
        "token_dopytaj_status": operacje.nowy_token(),
        "token_nadwyzka": operacje.nowy_token(),
        "token_podgladu": operacje.nowy_token(),
    }
    if okres:
        dane, odmowa_okresu = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_dane_okresu_jpk(kon.cfg, kon.conn, okres, kontekst=kontekst)
        )
        # Odmowa danych (np. import usług sprzed migracji 0216 bez prawa do odliczenia) to komunikat dla
        # człowieka. Ta sama treść może przyjść już z nieudanej generacji, więc `dict.fromkeys` pokazuje ją raz.
        if odmowa_okresu:
            widok["blad"] = " ".join(dict.fromkeys(k for k in (blad, odmowa_okresu) if k))
        if dane is not None:
            widok["sprzedaz"] = [
                {
                    "lp": str(w.lp),
                    "kontrahent": w.nazwa_kontrahenta,
                    "nip": w.nr_kontrahenta or "",
                    "dokument": w.dowod_sprzedazy,
                    "data": w.data_wystawienia,
                    "ksef": w.nr_ksef or w.znacznik or "brak znacznika",
                    "kwoty": _kwoty_wg_stawek(w.kwoty),
                }
                for w in dane.sprzedaz
            ]
            widok["zakup"] = [
                {
                    "lp": str(w.lp),
                    "kontrahent": w.nazwa_dostawcy,
                    "nip": w.nr_dostawcy or "",
                    "dokument": w.dowod_zakupu,
                    "data": w.data_zakupu,
                    "ksef": w.nr_ksef or w.znacznik or "brak znacznika",
                    "kwoty": _kwoty_wg_stawek(w.kwoty),
                }
                for w in dane.zakup
            ]
        widok["fraza_wysylki"] = f"WYSLIJ JPK {okres}"
        # Metoda podatnika w tym okresie rozstrzyga, którego JPK dotyczy
        # miesiąca: miesięcznego V7M albo kwartalnego V7K (plik z ewidencją
        # miesiąca, deklaracja kwartalna w pliku za ostatni miesiąc kwartału).
        # Jedno miejsce wiedzy: `podatki.profil.jpk_kwartalny` (tri-stan:
        # True kwartalna, False miesięczna, None — profil nie rozstrzyga).
        stan = polecenia.stan_metody_jpk(
            kon.cfg, kon.conn, okres, kontekst=kon.kontekst(f"VAT i JPK: metoda za {okres}")
        )
        # Tri-stan z jednej funkcji: `stan` niesie „kwartalna”, „miesieczna”,
        # „nieznana” albo „nie_dotyczy”. Szablon rozgałęzia się po `stan`, a nie po
        # `kwartalna is none`, bo `None` znaczy „profil nie rozstrzyga” i tylko to.
        widok["stan_metody"] = stan
        widok["kwartalna"] = {"kwartalna": True, "miesieczna": False}.get(stan)
        widok["wysylka_dotyczy"] = stan not in ("nie_dotyczy", "nieznana")
        if stan == "nieznana":
            # Rada liczy się tylko dla okresu bez metody, a nie przy każdym otwarciu strony. Zakres to miesiąc,
            # bo domyślna sekcja strony to JPK_V7M, a metodę rozstrzyga najpierw dzień miesiąca.
            widok["brak_metody"] = _brak_metody_wysylki(kon, okres, kwartalna=False)
        if dane is not None:
            widok["sumy"] = _sumy_okresu(dane, kwartalna=widok["kwartalna"] is True)
        if widok["kwartalna"]:
            widok["ostrzezenie_v7k"] = polecenia.ostrzezenie_jpk_v7k(kon.cfg, kon.conn, okres)
            widok["wykluczenia_v7k"] = polecenia.wykluczenia_jpk_v7k()
            plik, widok["odmowa_v7k"] = odczyt_lub_odmowa(
                lambda: polecenia.pobierz_dane_kwartalu_v7k(kon.cfg, kon.conn, okres, kontekst=kontekst)
            )
            if plik is not None and plik.z_deklaracja:
                kwartal = plik.kwartal_dane
                widok["sumy_v7k"] = [("P_38 (należny)", kwota(kwartal.p_38_podatek_nalezny))] + (
                    [("P_48, P_51, P_53, P_54, P_62", f"nieznane: {kwartal.p_39_powod}")]
                    if kwartal.p_39_powod
                    else [
                        ("P_48 (naliczony)", kwota(kwartal.p_48_podatek_naliczony)),
                        ("P_51 (do zapłaty)", kwota(kwartal.p_51_do_zaplaty)),
                        ("P_54 (zwrot)", kwota(kwartal.p_54_zwrot)),
                        ("P_62 (do przeniesienia)", kwota(kwartal.p_62_do_przeniesienia)),
                    ]
                )
        widok["ostatni_miesiac_kwartalu"] = int(okres[5:7]) % 3 == 0
        widok["fraza_wysylki"] = f"WYSLIJ JPK {okres}"
        widok["fraza_wysylki_v7k"] = f"WYSLIJ JPK_V7K {okres}"
        if stan == "miesieczna":
            # Formularz V7M pokazuje plik, który pójdzie do urzędu: datę powstania i kwoty z zapisanego pliku.
            podglad, widok["odmowa_zapisu"] = odczyt_lub_odmowa(
                lambda: polecenia.podglad_jpk_wygenerowanego(kon.cfg, kon.conn, okres, kontekst=kontekst)
            )
            if podglad is not None:
                widok["zapisany_plik"] = {
                    "data_wytworzenia": dict(podglad.naglowek).get("Data wytworzenia JPK", ""),
                    "sumy": [
                        (pole.kod, pole.wartosc)
                        for pole in podglad.deklaracja
                        if pole.kod in _POLA_ZAPISANEGO_PLIKU
                    ],
                }
        if widok["wysylka_dotyczy"]:
            # Formularz wysyłki niesie skrót pliku, który właściciel zobaczy; wysyłka odmówi, gdy plik się zmieni.
            skrot, widok["odmowa_skrotu"] = odczyt_lub_odmowa(
                lambda: polecenia.skrot_jpk_wygenerowanego(
                    kon.cfg,
                    kon.conn,
                    okres,
                    rodzaj="JPK_V7K" if widok["kwartalna"] else "JPK_V7M",
                    kontekst=kontekst,
                )
            )
            widok["skrot_pliku"] = skrot or ""
            widok["skrot_pliku_krotki"] = (skrot or "")[:12]
            widok["srodowisko"] = srodowisko_wysylki_jpk(kon.cfg)
            # Dane autoryzujące są tylko dla osoby fizycznej (`jpk.bramka.sprawdz_tryb_autoryzacji`): dla spółki
            # formularz wysyłki nie pojawia się, bo zlecenie zawsze padłoby w kolejce (C256#9).
            widok["osoba_fizyczna"] = kon.cfg.forma_prawna == "jdg"
        if uzgodnienie:
            # Odmowa `zbierz` (np. import usług bez prawa do odliczenia) to treść dla człowieka, nie 500:
            # CLI i okno pokazują ją tak samo.
            raport, odmowa_uzgodnienia = odczyt_lub_odmowa(
                lambda: polecenia.uzgodnij_kpir_jpk(kon.cfg, kon.conn, okres, kontekst=kontekst)
            )
            if raport is not None:
                widok["raport"] = raport.tekst_raportu()
                widok["raport_zgodne"] = raport.zgodne
            else:
                widok["blad"] = " ".join(dict.fromkeys(k for k in (widok["blad"], odmowa_uzgodnienia) if k))
    return widok


_KOLUMNY_KARTOTEKI_SPOLKI = (
    Kolumna("od", "Obowiązuje od"),
    Kolumna("do", "Obowiązuje do"),
    Kolumna("status", "Status VAT"),
    Kolumna("jpk", "JPK"),
    Kolumna("metoda", "Metoda kasowa"),
)
_STATUSY_VAT_SPOLKI = (
    ("czynny", "Czynny"),
    ("zwolniony", "Zwolniony"),
    ("niezarejestrowany", "Niezarejestrowany"),
)
_CZESTOTLIWOSCI_VAT_SPOLKI = (
    ("miesieczna", "Miesięczna"),
    ("kwartalna", "Kwartalna"),
)
_METODY_KASOWE_VAT_SPOLKI = (
    ("tak", "Tak"),
    ("nie", "Nie"),
)


def _metoda_kasowa_z_formularza(tekst: str) -> bool | None:
    """„tak”/„nie” z formularza na odpowiedź; pusty napis to brak odpowiedzi (`None`), nie „nie”."""
    if tekst not in ("tak", "nie", ""):
        raise HTTPException(status_code=400, detail=f"metoda kasowa: podaj tak albo nie, jest {tekst!r}.")
    return None if not tekst else tekst == "tak"


def _kartoteka_spolki(kon: KontekstEkranu) -> dict[str, Any]:
    """Sekcja kartoteki statusu VAT spółki: wiersze i zdanie o źródle statusu z usługi
    `polecenia.pobierz_kartoteke_vat_spolki` (ta sama co CLI `vat-spolki lista`)."""
    dane = polecenia.pobierz_kartoteke_vat_spolki(
        kon.cfg, kon.conn, kontekst=kon.kontekst("VAT i JPK: kartoteka statusu VAT spółki")
    )
    return {
        "zrodlo": dane.zrodlo,
        "wiersze": [
            {"od": od, "do": do, "status": status, "jpk": jpk, "metoda": metoda}
            for od, do, status, jpk, metoda in dane.wiersze
        ],
        "kolumny": _KOLUMNY_KARTOTEKI_SPOLKI,
        "statusy": _STATUSY_VAT_SPOLKI,
        "czestotliwosci": _CZESTOTLIWOSCI_VAT_SPOLKI,
        "metody_kasowe": _METODY_KASOWE_VAT_SPOLKI,
        "dzisiaj": kon.teraz.date().isoformat(),
        "token": operacje.nowy_token(),
    }


#: Kody zwrotu nadwyżki dopuszczone w formularzu JPK_V7M (`""` to brak zwrotu, czyli przeniesienie).
_KODY_ZWROTU = frozenset(kod for kod, _ in OPCJE_ZWROTU if kod is not None)
_ZWROTY_WIDOK = [(kod or "", opis) for kod, opis in OPCJE_ZWROTU]


def _numer_formularza(tekst: str, pole: str) -> int:
    """Numer z formularza (faktura, udział): same cyfry, inaczej 400 z nazwą pola."""
    if not tekst.strip().isdigit():
        raise HTTPException(status_code=400, detail=f"{pole}: podaj numer, jest {tekst!r}.")
    return int(tekst.strip())


def _wskazanie_faktury(tekst: str, pole: str) -> str:
    """Numer z faktury albo numer w programie; który to jest, rozstrzyga usługa."""
    if not tekst.strip():
        raise HTTPException(status_code=400, detail=f"{pole}: podaj numer z faktury.")
    return tekst.strip()


def _przepisy_korekt(na_dzien: date) -> dict[str, str]:
    """Liczby z art. 91 i 89a ustawy o VAT na dzień wejścia na stronę, gotowe do zdań: szablon ich nie liczy."""
    return {
        "lata_srodka": rejestr_regul.liczba_tekst(rejestr_regul.VAT_LATA_KOREKTY_SRODKA, na_dzien),
        "lata_nieruchomosci": rejestr_regul.liczba_tekst(rejestr_regul.VAT_LATA_KOREKTY_NIERUCHOMOSCI, na_dzien),
        "miesiecy_do_15_tys": rejestr_regul.liczba_tekst(rejestr_regul.VAT_MIESIECY_KOREKTY_7C, na_dzien),
        "prog_korekty": rejestr_regul.liczba_tekst(rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, na_dzien),
        "dni_ulgi": rejestr_regul.liczba_tekst(rejestr_regul.VAT_DNI_ULGI_ZLE_DLUGI, na_dzien),
    }


def _strona(
    request: Request,
    kon: KontekstEkranu,
    okres: str | None,
    rok: int,
    *,
    blad: str = "",
    uzgodnienie: bool = False,
    status: int = 200,
    uwagi: tuple[str, ...] = (),
    uwaga_decyzji: str = "",
    sciezka_zapisu: str = "",
    zapisany_rodzaj: str = "",
    ostrzezenie_pliku: str = "",
) -> Response:
    widok = _widok(
        kon,
        okres,
        rok,
        blad=blad,
        uzgodnienie=uzgodnienie,
        uwagi=uwagi,
        uwaga_decyzji=uwaga_decyzji,
        sciezka_zapisu=sciezka_zapisu,
        ostrzezenie_pliku=ostrzezenie_pliku,
    )
    widok["zapisany_rodzaj"] = zapisany_rodzaj
    # Korekty odliczenia: formularze wpisów (pojazd, zmiana przeznaczenia, ulga) i wybór zwrotu.
    widok["przepisy_korekt"] = _przepisy_korekt(kon.teraz.date())
    widok["token_pojazd"] = operacje.nowy_token()
    widok["token_zmiana"] = operacje.nowy_token()
    widok["token_oddanie"] = operacje.nowy_token()
    widok["token_ulga"] = operacje.nowy_token()
    widok["token_vat26"] = operacje.nowy_token()
    widok["token_rejestru_sprzedaz"] = operacje.nowy_token()
    widok["token_rejestru_zakup"] = operacje.nowy_token()
    widok["token_zrodlo"] = operacje.nowy_token()
    widok["token_mk"] = operacje.nowy_token()
    widok["token_dane"] = operacje.nowy_token()
    widok["token_dane_nabycie"] = operacje.nowy_token()
    widok["zrodla_proporcji"] = list(polecenia.OPISY_ZRODEL_PROPORCJI.items())
    widok["zwroty"] = _ZWROTY_WIDOK
    # Tor ksiąg handlowych: jedyny predykat toru strony (`web.ekrany.dostepny`).
    if dostepny(ekrany_gui.TOR_KSIEGI_HANDLOWE, kon.cfg):
        widok["kartoteka_spolki"] = _kartoteka_spolki(kon)
    return strona_ekranu(
        request,
        kon,
        "vat_jpk/strona.html",
        widok,
        status=status,
    )


@router.get(EKRAN.sciezka)
def vat_jpk(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        napis = request.query_params.get("okres")
        okres = okres_z_napisu(napis) if napis and napis.strip() else None
        rok = rok_z_napisu(request.query_params.get("rok"), kon.rok_biezacy)
        return _strona(request, kon, okres, rok, uzgodnienie=request.query_params.get("uzgodnij") == "1")


def _wynik_albo_blad(
    request: Request,
    kon: KontekstEkranu,
    okres: str | None,
    rok: int,
    wygeneruj: Any,
    notatki_z: Callable[[Any], tuple[str, ...]],
    rodzaj: str,
    ostrzezenie_z: Callable[[Any], str] | None = None,
    *,
    z_podgladu: bool = False,
) -> Response:
    """Generuje JPK i oddaje plik jako załącznik. Gdy generator zostawił uwagi (`notatki_z`) albo zwrócił
    ostrzeżenie (`ostrzezenie_z`), plik jest już zapisany, więc strona pokazuje je razem z ścieżką zapisu zamiast
    pobrania. Zapis z podglądu (`z_podgladu`) zawsze idzie tą drogą: plik i wiersz są już w bazie, a człowiek ma
    zobaczyć ścieżkę i odnośnik do pobrania, nie załącznik, który przy ponowieniu dałby kolejny plik.
    Odmowa pozycji nie dochodzi tu: generator odmawia przed zapisem (`jpk.brak_stawki_krajowej`)."""
    try:
        wynik = wygeneruj()
    except HTTPException:
        raise
    except Exception as blad:  # noqa: BLE001, odmowa generatora jest wynikiem, nie awarią strony
        return _strona(request, kon, okres, rok, blad=opis_odmowy(blad), status=409)
    uwagi = notatki_z(wynik)
    ostrzezenie = ostrzezenie_z(wynik) if ostrzezenie_z is not None else ""
    if uwagi or ostrzezenie or z_podgladu:
        return _strona(
            request,
            kon,
            okres,
            rok,
            uwagi=uwagi,
            sciezka_zapisu=str(wynik.sciezka_xml),
            zapisany_rodzaj=rodzaj,
            ostrzezenie_pliku=ostrzezenie,
        )
    return odpowiedz_plikiem(wynik.sciezka_xml, korzenie=dozwolone_korzenie(kon.cfg))


def _plik_albo_blad(request: Request, kon: KontekstEkranu, okres: str | None, rok: int, wygeneruj: Any) -> Response:
    """Generuje plik adapterem i oddaje go jako załącznik; odmowa generatora
    (brak konfiguracji, walidacja XSD) to strona z komunikatem (409)."""
    try:
        sciezka = wygeneruj()
    except HTTPException:
        raise
    except Exception as blad:  # noqa: BLE001 — odmowa generatora jest wynikiem, nie awarią strony
        return _strona(request, kon, okres, rok, blad=opis_odmowy(blad), status=409)
    return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/vat-jpk/rejestr-eksport")
def eksport_rejestru_vat(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    rok: str = Form(""),
) -> Response:
    """Plik rejestru VAT sprzedaży albo zakupu za rok: ta sama usługa co `rejestr-vat eksportuj-*` i okno.

    Eksport nic nie zapisuje w bazie, więc nie idzie przez `operacje.jednorazowo`: token strony jest
    jeden na cały widok, a zapamiętany wynik dostałby każdy kolejny rok z tym samym tokenem."""
    operacje.sprawdz_token(token_operacji)
    if not rok.isdigit():
        raise HTTPException(status_code=400, detail="Podaj rok rejestru VAT.")
    rok_rejestru = int(rok)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            sciezka = polecenia.eksportuj_rejestr_vat(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: eksport rejestru VAT {rodzaj} za {rok_rejestru}"),
                rodzaj=rodzaj,
                rok=rok_rejestru,
            )
            if sciezka is None:
                return {"blad": f"Rejestr VAT {rodzaj} za {rok_rejestru} nie ma pozycji — nic do wyeksportowania."}
            return {"plik": str(sciezka)}

        wynik = operacje.wykonaj_bez_tokenu("vat_rejestr_eksport", wykonaj)
        return odpowiedz_wyniku_pliku(request, wynik, "wykonano", "Eksport rejestru VAT", dozwolone_korzenie(kon.cfg))


@router.post("/vat-jpk/generuj-v7m")
def generuj_v7m(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    zwrot_termin: str = Form(""),
    uzasadnienie: str = Form(""),
    data_wytworzenia: str = Form(""),
    oczekiwany_sha256: str = Form(""),
) -> Response:
    operacje.sprawdz_token(token_operacji)
    napis = okres_z_napisu(okres)
    zwrot = zwrot_termin.strip() or None
    if zwrot is not None and zwrot not in _KODY_ZWROTU:
        raise HTTPException(status_code=400, detail="Wybierz zwrot nadwyżki z listy.")
    with otworz(request, EKRAN) as kon:
        return _wynik_albo_blad(
            request,
            kon,
            napis,
            kon.rok_biezacy,
            lambda: polecenia.generuj_jpk_v7m(
                kon.cfg,
                kon.conn,
                napis,
                kontekst=kon.kontekst(f"strona: JPK_V7M za {napis}"),
                zwrot_termin=zwrot,
                uzasadnienie=uzasadnienie.strip() or None,
                data_wytworzenia=data_wytworzenia.strip() or None,
                oczekiwany_sha256=oczekiwany_sha256.strip() or None,
            ),
            lambda wynik: wynik.dane.uwagi_pozycji,
            "JPK_V7M",
            z_podgladu=bool(oczekiwany_sha256.strip()),
        )


def _fragment_odczytu(request: Request, tytul: str, zdania: tuple[str, ...]) -> Response:
    """Zdania z usługi w tym samym fragmencie, którym strona pokazuje wyniki kartotek."""
    return SZABLONY.TemplateResponse(
        request,
        "kartoteki/_wynik.html",
        {"tytul": tytul, "linie": list(zdania), "blok": "", "blad": "", "powtorka": False, "odswiez": ""},
    )


@router.get("/vat-jpk/korekty/proporcja")
def korekty_proporcja(request: Request, rok: str = "") -> Response:
    """Proporcja art. 90 za rok. Ta sama usługa co CLI `korekty-vat proporcja` i okno."""
    rok_liczba = _numer_formularza(rok, "Rok")
    with otworz(request, EKRAN) as kon:
        zdania = polecenia.zdania_proporcji_vat(
            kon.cfg,
            kon.conn,
            rok_liczba,
            kontekst=kon.kontekst(f"strona: proporcja art. 90 za {rok_liczba}"),
        )
    return _fragment_odczytu(request, f"Proporcja art. 90 za {rok_liczba}", zdania)


@router.get("/vat-jpk/korekty/harmonogram")
def korekty_harmonogram(request: Request, faktura_zakupu: str = "") -> Response:
    """Harmonogram K_44 zmiany przeznaczenia faktury. Ta sama usługa co okno i CLI."""
    faktura = _wskazanie_faktury(faktura_zakupu, "Numer faktury zakupu")
    with otworz(request, EKRAN) as kon:
        zdania, odmowa = odczyt_lub_odmowa(
            lambda: polecenia.zdania_harmonogramu_vat(
                kon.cfg,
                kon.conn,
                faktura,
                kontekst=kon.kontekst(f"strona: harmonogram K_44, faktura zakupu {faktura}"),
            )
        )
    # Nieznany albo niejednoznaczny numer to odmowa domeny: pokazujemy jej treść w tym samym fragmencie.
    return _fragment_odczytu(
        request, f"Harmonogram K_44, faktura zakupu {faktura}", zdania if zdania is not None else (odmowa,)
    )


@router.get("/vat-jpk/korekty/terminy-vat26")
def korekty_terminy_vat26(request: Request) -> Response:
    """Terminy VAT-26 wpisanych pojazdów (art. 86a ust. 12). Ta sama usługa co CLI `korekty-vat vat26` i okno."""
    with otworz(request, EKRAN) as kon:
        terminy = polecenia.terminy_vat26_pojazdow(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: terminy VAT-26 pojazdów"),
        )
    zdania = tuple(zdanie_terminu_vat26(termin) for termin in terminy)
    return _fragment_odczytu(
        request,
        "Terminy VAT-26 pojazdów",
        zdania or (ZDANIE_BRAKU_TERMINOW_VAT26,),
    )


@router.post("/vat-jpk/korekty/pojazd")
def korekty_pojazd(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu: str = Form(""),
    numer_pojazdu: str = Form(""),
    udzial: str = Form(""),
    rodzaj_wiersza: str = Form(""),
    przebieg: str = Form(""),
    przewoz: str = Form(""),
    srodek: str = Form(""),
    konstrukcja: str = Form(""),
    odprzedaz: str = Form(""),
    szacunek: str = Form(""),
) -> Response:
    """Pojazd z zakupu (art. 86a). Ta sama usługa co CLI `korekty-vat pojazd` i okno."""
    faktura = _wskazanie_faktury(faktura_zakupu, "Numer faktury zakupu")
    udzial_procent = _numer_formularza(udzial, "Udział VAT")

    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.wpisz_pojazd_vat(
            kon.cfg,
            kon.conn,
            faktura_zakupu_id=faktura,
            numer_pojazdu=numer_pojazdu,
            udzial_procent=udzial_procent,
            ewidencja_przebiegu=bool(przebieg),
            przewoz_10_osob=bool(przewoz),
            srodek_trwaly=bool(srodek),
            rodzaj_wiersza=rodzaj_wiersza.strip(),
            konstrukcja_wyklucza_prywatne=bool(konstrukcja),
            odprzedaz_najem_bez_ewidencji=bool(odprzedaz),
            proporcja_szacunkowa_tekst=szacunek,
            kontekst=kon.kontekst(f"strona: pojazd z faktury zakupu {faktura}"),
        )

    return uruchom(
        request,
        EKRAN,
        operacja="korekty_pojazd",
        tytul="Pojazd z korektą odliczenia VAT",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.get("/vat-jpk/korekty/zrodlo")
def korekty_zrodlo_lista(request: Request) -> Response:
    """Zakupy z częściowym odliczeniem bez źródła proporcji. Ta sama usługa co CLI `korekty-vat zrodlo lista` i okno."""
    with otworz(request, EKRAN) as kon:
        zdania = polecenia.zdania_zakupow_bez_zrodla_vat(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: zakupy bez źródła proporcji"),
        )
    return _fragment_odczytu(request, "Zakupy bez źródła proporcji", zdania)


@router.get("/vat-jpk/korekty/mk")
def korekty_mk_lista(request: Request) -> Response:
    """Zakupy od dostawców na metodzie kasowej bez DokumentZakupu MK. Ta sama usługa co CLI `korekty-vat mk uzupelnij`."""
    with otworz(request, EKRAN) as kon:
        zdania = polecenia.zdania_zakupow_bez_mk_vat(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: zakupy bez MK"),
        )
    return _fragment_odczytu(request, "Zakupy bez MK", zdania)


@router.post("/vat-jpk/korekty/mk")
def korekty_mk_uzupelnij(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu: str = Form(""),
) -> Response:
    """MK i metoda kasowa zakupu od dostawcy na metodzie kasowej. Ta sama usługa co CLI `korekty-vat mk uzupelnij`."""
    faktura = _numer_formularza(faktura_zakupu, "Numer faktury zakupu")

    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.uzupelnij_mk_zakupu_vat(
            kon.cfg,
            kon.conn,
            faktura_zakupu_id=faktura,
            kontekst=kon.kontekst(f"strona: MK zakupu {faktura}"),
        )

    return uruchom(
        request,
        EKRAN,
        operacja="korekty_mk",
        tytul="MK zakupu od dostawcy na metodzie kasowej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post("/vat-jpk/korekty/zrodlo")
def korekty_zrodlo_uzupelnij(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu: str = Form(""),
    podstawa: str = Form(""),
) -> Response:
    """Źródło proporcji zakupu częściowego sprzed migracji 0407. Ta sama usługa co CLI `korekty-vat zrodlo uzupelnij`."""
    faktura = _numer_formularza(faktura_zakupu, "Numer faktury zakupu")

    def wykonaj(kon: KontekstEkranu) -> str:
        return polecenia.uzupelnij_zrodlo_proporcji_vat(
            kon.cfg,
            kon.conn,
            faktura_zakupu_id=faktura,
            podstawa=podstawa.strip(),
            kontekst=kon.kontekst(f"strona: źródło proporcji zakupu {faktura}"),
        )

    return uruchom(
        request,
        EKRAN,
        operacja="korekty_zrodlo",
        tytul="Źródło proporcji zakupu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/vat-jpk/korekty/dane-srodka-nabycia")
def korekty_dane_srodka_nabycia(
    request: Request,
    token_operacji: str = Form(""),
    nabycie: str = Form(""),
    rok_oddania: str = Form(""),
    miesiac_oddania: str = Form(""),
    nieruchomosc: str = Form(""),
) -> Response:
    """Rok oddania, miesiąc i rodzaj środka z WNT albo importu towarów do korekty z proporcji (art. 91 ust. 1-3). Ta sama
    usługa co CLI i okno."""

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        zdanie_jpk = polecenia.zapisz_dane_srodka_nabycia_vat(
            kon.cfg,
            kon.conn,
            nabycie_id=nabycie,
            rok_oddania_tekst=rok_oddania,
            miesiac_oddania_tekst=miesiac_oddania,
            nieruchomosc_tekst=nieruchomosc,
            kontekst=kon.kontekst(f"strona: dane środka z nabycia, nabycie {nabycie}"),
        )
        return Wynik(linie=(f"Dane środka z nabycia zapisane. Korekta z proporcji wejdzie do K_44 w pierwszym okresie roku po roku, za który się liczy. {zdanie_jpk}".rstrip(),), ostrzezenia=bool(zdanie_jpk))

    return uruchom(
        request,
        EKRAN,
        operacja="korekty_dane_srodka_nabycia",
        tytul="Dane środka z nabycia do korekty z proporcji",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/vat-jpk/korekty/dane-srodka")
def korekty_dane_srodka(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu: str = Form(""),
    rok_oddania: str = Form(""),
    miesiac_oddania: str = Form(""),
    nieruchomosc: str = Form(""),
) -> Response:
    """Rok oddania, miesiąc i rodzaj środka do korekty z proporcji (art. 91 ust. 1-3). Ta sama usługa co CLI."""
    faktura = _wskazanie_faktury(faktura_zakupu, "Numer faktury zakupu")

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        zdanie_jpk = polecenia.zapisz_dane_srodka_vat(
            kon.cfg,
            kon.conn,
            faktura_zakupu_id=faktura,
            rok_oddania_tekst=rok_oddania,
            miesiac_oddania_tekst=miesiac_oddania,
            nieruchomosc_tekst=nieruchomosc,
            kontekst=kon.kontekst(f"strona: dane środka, faktura zakupu {faktura}"),
        )
        return Wynik(linie=(f"Dane środka zapisane. Korekta z proporcji wejdzie do K_44 w pierwszym okresie roku po roku, za który się liczy. {zdanie_jpk}".rstrip(),), ostrzezenia=bool(zdanie_jpk))

    return uruchom(
        request,
        EKRAN,
        operacja="korekty_dane_srodka",
        tytul="Dane środka do korekty z proporcji",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/vat-jpk/korekty/zmiana")
def korekty_zmiana(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu: str = Form(""),
    data_zmiany: str = Form(""),
    prawo: str = Form(""),
    proporcja: str = Form(""),
    rok_oddania: str = Form(""),
    miesiac_oddania: str = Form(""),
    nieruchomosc: str = Form(""),
    podstawa_pelnego: str = Form(""),
    data_vat26: str = Form(""),
) -> Response:
    """Zmiana prawa do odliczenia środka trwałego (art. 91 ust. 7a i 7b). Ta sama usługa co CLI."""
    faktura = _wskazanie_faktury(faktura_zakupu, "Numer faktury zakupu")

    def wykonaj(kon: KontekstEkranu) -> str:
        zmiana_id, zdanie_jpk = polecenia.zmiana_przeznaczenia_vat(
            kon.cfg,
            kon.conn,
            faktura_zakupu_id=faktura,
            data_zmiany_tekst=data_zmiany,
            prawo_do_odliczenia=prawo,
            proporcja_tekst=proporcja,
            rok_oddania_tekst=rok_oddania,
            miesiac_oddania_tekst=miesiac_oddania,
            nieruchomosc_tekst=nieruchomosc,
            podstawa_pelnego_tekst=podstawa_pelnego,
            data_vat26_tekst=data_vat26,
            kontekst=kon.kontekst(f"strona: zmiana przeznaczenia, faktura zakupu {faktura}"),
        )
        try:
            zdania = polecenia.zdania_harmonogramu_vat(
                kon.cfg,
                kon.conn,
                faktura,
                kontekst=kon.kontekst(f"strona: harmonogram zmiany, faktura zakupu {faktura}"),
            )
        except NieprawidloweDaneError as blad:
            # Zmiana jest już zapisana. Odmowa harmonogramu nie może zwolnić tokenu (`odmowa_zwalnia_token`),
            # bo poprawiony formularz zapisałby tę zmianę drugi raz, więc harmonogram idzie w komunikacie.
            zdania = (f"Harmonogramu nie da się policzyć: {blad}",)
        return f"Zmiana przeznaczenia zapisana (id {zmiana_id}) od {data_zmiany.strip()}. " + " ".join(
            zdanie for zdanie in (zdanie_jpk, *zdania) if zdanie
        )

    # Wynik niesie harmonogram z kwotami, więc przeładowanie strony by go zgubiło: zostaje odsyłacz. Skrót danych
    # odróżnia kolejną zmianę z tego formularza od powtórki, a odmowa przed zapisem zwalnia token.
    return uruchom(
        request,
        EKRAN,
        operacja="korekty_zmiana",
        tytul="Zmiana przeznaczenia środka trwałego",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post("/vat-jpk/korekty/vat26")
def korekty_odnotuj_vat26(
    request: Request,
    token_operacji: str = Form(""),
    numer_pojazdu: str = Form(""),
    data_zlozenia: str = Form(""),
) -> Response:
    """Odnotowanie daty złożenia VAT-26 o pojejeździe (art. 86a ust. 12 i 13). Ta sama usługa co CLI `korekty-vat odnotuj-vat26`."""

    def wykonaj(kon: KontekstEkranu) -> str:
        numer = "".join(numer_pojazdu.split()).upper()
        zdanie = polecenia.odnotuj_vat26_pojazdu(
            kon.cfg,
            kon.conn,
            numer_pojazdu=numer_pojazdu,
            data_zlozenia_tekst=data_zlozenia,
            kontekst=kon.kontekst(f"strona: odnotowanie VAT-26 pojazdu {numer}"),
        )
        return " ".join(
            tekst for tekst in (f"Odnotowano złożenie VAT-26 za pojazd {numer} z {data_zlozenia.strip()}.", zdanie) if tekst
        )

    return uruchom(
        request,
        EKRAN,
        operacja="korekty_odnotuj_vat26",
        tytul="Złożenie VAT-26 pojazdu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post("/vat-jpk/korekty/oddanie")
def korekty_oddanie(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu: str = Form(""),
    rok_oddania: str = Form(""),
    miesiac_oddania: str = Form(""),
) -> Response:
    """Wyrównanie oddania środka z korekty do ewidencji (art. 91 ust. 2). Ta sama usługa co CLI."""
    faktura = _wskazanie_faktury(faktura_zakupu, "Numer faktury zakupu")

    def wykonaj(kon: KontekstEkranu) -> str:
        polecenia.popraw_oddanie_korekty_vat(
            kon.cfg,
            kon.conn,
            faktura_zakupu_id=faktura,
            rok_oddania_tekst=rok_oddania,
            miesiac_oddania_tekst=miesiac_oddania,
            kontekst=kon.kontekst(f"strona: wyrównanie oddania korekty, faktura zakupu {faktura}"),
        )
        return f"Oddanie korekty faktury zakupu {faktura} wyrównane do ewidencji."

    return uruchom(
        request,
        EKRAN,
        operacja="korekty_oddanie",
        tytul="Wyrównanie oddania korekty",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/vat-jpk/korekty/ulga")
def korekty_ulga(
    request: Request,
    token_operacji: str = Form(""),
    faktura_sprzedazy: str = Form(""),
) -> Response:
    """Ulga na złe długi (art. 89a) dla faktury sprzedaży. Ta sama usługa co CLI."""
    faktura = _wskazanie_faktury(faktura_sprzedazy, "Numer faktury sprzedaży")

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        okres, zdanie_jpk = polecenia.zastosuj_ulge_zle_dlugi_vat(
            kon.cfg,
            kon.conn,
            faktura_sprzedazy_id=faktura,
            kontekst=kon.kontekst(f"strona: ulga na złe długi, faktura sprzedaży {faktura}"),
        )
        return Wynik(
            linie=(f"Ulga zastosowana. Korekta podatku należnego wejdzie do JPK za {okres}. {zdanie_jpk}".rstrip(),),
            ostrzezenia=bool(zdanie_jpk),
        )

    return uruchom(
        request,
        EKRAN,
        operacja="korekty_ulga",
        tytul="Ulga na złe długi (art. 89a)",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/vat-jpk/spolka/ustal")
def ustal_kartoteke_spolki(
    request: Request,
    token_operacji: str = Form(""),
    obowiazuje_od: str = Form(""),
    status_vat: str = Form(""),
    podstawa: str = Form(""),
    czestotliwosc_jpk: str = Form(""),
    metoda_kasowa: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        numer = polecenia.ustal_kartoteke_vat_spolki(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: kartoteka statusu VAT spółki od {obowiazuje_od.strip()}"),
            obowiazuje_od_tekst=obowiazuje_od,
            status_vat=status_vat,
            podstawa=podstawa,
            czestotliwosc_jpk=czestotliwosc_jpk or None,
            metoda_kasowa=_metoda_kasowa_z_formularza(metoda_kasowa),
        )
        return [f"Zapisano kartotekę statusu VAT spółki nr {numer}: {status_vat} od {obowiazuje_od.strip()}."]

    return uruchom(
        request,
        EKRAN,
        operacja="vat_spolki_ustal", odswiez_sam=True, odmowa_zwalnia_token=True,
        tytul="Kartoteka statusu VAT spółki",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post("/vat-jpk/spolka/popraw")
def popraw_kartoteke_spolki(
    request: Request,
    token_operacji: str = Form(""),
    obowiazuje_od: str = Form(""),
    status_vat: str = Form(""),
    podstawa: str = Form(""),
    czestotliwosc_jpk: str = Form(""),
    metoda_kasowa: str = Form(""),
    powod: str = Form(""),
    nowy_od: str = Form(""),
) -> Response:
    """Poprawa wpisu kartoteki statusu VAT spółki. Ta sama usługa co CLI `vat-spolki popraw`."""

    def wykonaj(kon: KontekstEkranu) -> list[str]:
        numer = polecenia.popraw_kartoteke_vat_spolki(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: poprawa wpisu kartoteki statusu VAT spółki od {obowiazuje_od.strip()}"),
            obowiazuje_od_tekst=obowiazuje_od,
            status_vat=status_vat,
            podstawa=podstawa,
            czestotliwosc_jpk=czestotliwosc_jpk or None,
            metoda_kasowa=_metoda_kasowa_z_formularza(metoda_kasowa),
            powod=powod,
            nowy_od_tekst=nowy_od,
        )
        return [
            f"Poprawiono wpis kartoteki statusu VAT spółki nr {numer} od {obowiazuje_od.strip()}: "
            f"{status_vat}. Zmiana jest w dzienniku."
        ]

    return uruchom(
        request,
        EKRAN,
        operacja="vat_spolki_popraw",
        tytul="Poprawa wpisu kartoteki statusu VAT spółki",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post("/vat-jpk/zwiazek-zakupu")
def zwiazek_zakupu(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu_id: str = Form(""),
    akcja: str = Form(""),
    okres: str = Form(""),
) -> Response:
    """Decyzja właściciela o zakupie sprzed utraty (art. 91 ust. 7d): ustaw albo cofnij.
    Ta sama usługa co CLI i okno; odmowa (np. zakup po dniu utraty) wraca jako 409."""
    operacje.sprawdz_token(token_operacji)
    napis = okres_z_napisu(okres) if okres.strip() else None
    with otworz(request, EKRAN) as kon:
        kontekst = kon.kontekst(f"strona: zakup sprzed utraty ({akcja})")
        zdanie: str | None = None
        try:
            if not faktura_zakupu_id.isdigit():
                raise ValueError("Brak numeru zakupu w formularzu.")
            if akcja == "ustaw":
                zdanie = polecenia.ustaw_zwiazek_zakupu(kon.cfg, kon.conn, int(faktura_zakupu_id), kontekst=kontekst)
            elif akcja == "cofnij":
                zdanie = polecenia.cofnij_zwiazek_zakupu(kon.cfg, kon.conn, int(faktura_zakupu_id), kontekst=kontekst)
            else:
                raise ValueError("Nieznana czynność wobec zakupu.")
        except Exception as blad:  # noqa: BLE001 — odmowa decyzji jest wynikiem strony, nie awarią
            return _strona(request, kon, napis, kon.rok_biezacy, blad=opis_odmowy(blad), status=409)
        return _strona(request, kon, napis, kon.rok_biezacy, uwaga_decyzji=zdanie or "")


@router.post("/vat-jpk/generuj-pkpir")
def generuj_pkpir(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        if not dostepny(ekrany_gui.TOR_KPIR, kon.cfg):
            raise HTTPException(status_code=404, detail="JPK_PKPiR dotyczy toru KPiR.")
        rok_i = rok_z_napisu(rok, kon.rok_biezacy)
        return _plik_albo_blad(
            request,
            kon,
            None,
            rok_i,
            lambda: polecenia.generuj_jpk_pkpir(
                kon.cfg, kon.conn, rok_i, kontekst=kon.kontekst(f"strona: JPK_PKPiR za rok {rok_i}")
            ).sciezka_xml,
        )


@router.post("/vat-jpk/generuj-st")
def generuj_st(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, kon.rok_biezacy)
        return _wynik_albo_blad(
            request,
            kon,
            None,
            rok_i,
            lambda: polecenia.generuj_jpk_st(
                kon.cfg, kon.conn, rok_i, kontekst=kon.kontekst(f"strona: JPK_ST za rok {rok_i}")
            ),
            lambda _wynik: (),
            "JPK_ST",
            ostrzezenie_z=lambda wynik: " ".join(wynik.ostrzezenia),
        )


@router.post("/vat-jpk/generuj-v7k")
def generuj_v7k(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    zwrot_termin: str = Form(""),
    uzasadnienie: str = Form(""),
    data_wytworzenia: str = Form(""),
    oczekiwany_sha256: str = Form(""),
) -> Response:
    operacje.sprawdz_token(token_operacji)
    napis = okres_z_napisu(okres)
    zwrot = zwrot_termin.strip() or None
    if zwrot is not None and zwrot not in _KODY_ZWROTU:
        raise HTTPException(status_code=400, detail="Wybierz zwrot nadwyżki z listy.")
    with otworz(request, EKRAN) as kon:
        return _wynik_albo_blad(
            request,
            kon,
            napis,
            kon.rok_biezacy,
            lambda: polecenia.generuj_jpk_v7k(
                kon.cfg,
                kon.conn,
                napis,
                kontekst=kon.kontekst(f"strona: JPK_V7K za {napis}"),
                zwrot_termin=zwrot,
                uzasadnienie=uzasadnienie.strip() or None,
                data_wytworzenia=data_wytworzenia.strip() or None,
                oczekiwany_sha256=oczekiwany_sha256.strip() or None,
            ),
            lambda wynik: wynik.dane.uwagi_pliku,
            "JPK_V7K",
            z_podgladu=bool(oczekiwany_sha256.strip()),
            ostrzezenie_z=lambda wynik: " ".join(
                uwaga for uwaga in (wynik.ostrzezenie_po_deklaracji, wynik.ostrzezenie_kasowe) if uwaga
            ),
        )


@router.post("/vat-jpk/podglad-v7m")
def podglad_v7m(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    zwrot_termin: str = Form(""),
    uzasadnienie: str = Form(""),
) -> Response:
    """Podgląd JPK_V7M przed zapisem: kwoty i formularz „Zapisz plik”, który zapisuje dokładnie ten podgląd.
    Kwoty liczy usługa, szablon ich nie liczy. Nic nie zapisuje."""
    return _podglad_przed_zapisem(
        request, token_operacji, okres, zwrot_termin, uzasadnienie, rodzaj="JPK_V7M"
    )


@router.post("/vat-jpk/podglad-v7k")
def podglad_v7k(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    zwrot_termin: str = Form(""),
    uzasadnienie: str = Form(""),
) -> Response:
    """Podgląd JPK_V7K przed zapisem, jak `podglad-v7m`: kwoty kwartału z pliku za ostatni miesiąc."""
    return _podglad_przed_zapisem(
        request, token_operacji, okres, zwrot_termin, uzasadnienie, rodzaj="JPK_V7K"
    )


def _kwoty_podgladu(podglad: PodgladV7) -> tuple[tuple[str, str], ...]:
    """Pozycje kwot z napisami gotowymi do pokazania. Brak kwoty (plik bez deklaracji) zostaje pusty, a nie zerem."""
    if podglad.p_38 is None:
        return ()
    return (
        ("P_38 (podatek należny)", kwota(podglad.p_38)),
        ("P_48 (podatek naliczony)", kwota(podglad.p_48)),
        ("P_51 (do zapłaty)", kwota(podglad.p_51)),
        ("P_53 (nadwyżka naliczonego)", kwota(podglad.p_53)),
    )


def _podglad_przed_zapisem(
    request: Request,
    token_operacji: str,
    okres: str,
    zwrot_termin: str,
    uzasadnienie: str,
    *,
    rodzaj: str,
) -> Response:
    operacje.sprawdz_token(token_operacji)
    napis = okres_z_napisu(okres)
    zwrot = zwrot_termin.strip() or None
    if zwrot is not None and zwrot not in _KODY_ZWROTU:
        raise HTTPException(status_code=400, detail="Wybierz zwrot nadwyżki z listy.")
    tekst_uzasadnienia = uzasadnienie.strip() or None
    with otworz(request, EKRAN) as kon:
        kontekst = kon.kontekst(f"strona: podgląd {rodzaj} za {napis}")
        try:
            if rodzaj == "JPK_V7M":
                podglad = polecenia.podglad_przed_jpk_v7m(
                    kon.cfg, kon.conn, napis, kontekst=kontekst, zwrot_termin=zwrot, uzasadnienie=tekst_uzasadnienia
                )
            else:
                podglad = polecenia.podglad_przed_jpk_v7k(
                    kon.cfg, kon.conn, napis, kontekst=kontekst, zwrot_termin=zwrot, uzasadnienie=tekst_uzasadnienia
                )
        except Exception as blad:  # noqa: BLE001, odmowa generatora jest wynikiem, nie awarią strony
            return _strona(request, kon, napis, kon.rok_biezacy, blad=opis_odmowy(blad), status=409)
        return strona_ekranu(
            request,
            kon,
            "vat_jpk/podglad_zapisu.html",
            {
                "tytul": f"Podgląd {rodzaj} za {napis}",
                "okres": napis,
                "akcja": "/vat-jpk/generuj-v7m" if rodzaj == "JPK_V7M" else "/vat-jpk/generuj-v7k",
                "zwrot_termin": zwrot or "",
                "uzasadnienie": tekst_uzasadnienia or "",
                "data_wytworzenia": podglad.data_wytworzenia,
                "sha256": podglad.sha256,
                "kwoty": _kwoty_podgladu(podglad),
                "cel": "korekta" if podglad.cel_zlozenia == 2 else "pierwsze złożenie",
                "zwrot_nazwa": dict(OPCJE_ZWROTU)[zwrot] if zwrot is not None else "",
                "uwagi": podglad.uwagi,
                "token": operacje.nowy_token(),
            },
        )


TRYBY_AUTORYZACJI = ("dane_autoryzujace",)


@router.post("/vat-jpk/wyslij")
def wyslij(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    potwierdzenie: str = Form(""),
    tryb: str = Form("dane_autoryzujace"),
    sha256: str = Form(""),
) -> Response:
    """Zlecenie wysyłki JPK_V7M do kolejki workera (sieć nie wychodzi ze strony).

    Odmowa (409), gdy za wybrany okres JPK_V7M nie jest właściwy (metoda inna niż miesięczna albo VAT
    nie dotyczy tego okresu). Dzisiejszy status VAT nie decyduje: liczy się okres. Wysyłka
    jest nieodwracalna: pisemne potwierdzenie i jednorazowy token (przez
    `UNIQUE(token_operacji)` w kolejce). Środowisko KSeF bierze trasa z sesji
    w chwili zlecenia i zapisuje je w zadaniu."""
    token = operacje.sprawdz_token(token_operacji)
    napis = okres_z_napisu(okres)
    if tryb not in TRYBY_AUTORYZACJI:
        raise HTTPException(status_code=400, detail="Nieznany tryb autoryzacji wysyłki.")
    with otworz(request, EKRAN) as kon:
        # Stan z OKRESU (tri-stan z `stan_metody_jpk`), nie z dzisiejszego statusu VAT:
        # tylko `miesieczna` idzie do kolejki. Ta sama brama stoi w usłudze wysyłki.
        stan = polecenia.stan_metody_jpk(
            kon.cfg, kon.conn, napis, kontekst=kon.kontekst(f"VAT i JPK: metoda za {napis}")
        )
        if stan != "miesieczna":
            return fragment_zadania(request, None, blad=_blad_wysylki(stan, kon, napis), status=409)
        if not sha256.strip():
            raise HTTPException(
                status_code=400, detail="Brak skrótu pliku. Odśwież ekran i potwierdź wysyłkę jeszcze raz."
            )
        sprawdz_potwierdzenie(potwierdzenie, f"WYSLIJ JPK {napis}")
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "jpk_wyslij_v7m",
                {
                    "okres": napis,
                    "srodowisko": srodowisko_wysylki_jpk(kon.cfg),
                    "tryb_autoryzacji": tryb,
                    "oczekiwany_sha256": sha256.strip(),
                },
                kontekst=kon.kontekst(f"strona: wysyłka JPK_V7M za {napis}"),
            )
        except KolejkaError as blad:
            if blad.kod == "kolejka.konflikt_tokenu":
                return fragment_zadania(request, None, blad=str(blad), status=409)
            return fragment_zadania(request, None, blad=str(blad), status=400)

    return fragment_zadania(request, zadanie)


@router.post("/vat-jpk/zamknij-probe")
def zamknij_probe(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    potwierdzenie: str = Form(""),
    numer_referencyjny: str = Form(""),
    rodzaj: str = Form(""),
) -> Response:
    """Zamknięcie nierozstrzygniętej próby wysyłki za okres: ta sama funkcja co CLI `jpk zamknij-probe`.
    Niepusty `numer_referencyjny` to urząd przyjął deklarację, pusty to deklaracji nie ma w urzędzie.
    `rodzaj` (JPK_V7M albo JPK_V7K) wskazuje próbę, gdy za okres są dwie otwarte. Odmowa bez pisemnego
    potwierdzenia frazy `ZAMKNIJ PROBE JPK RRRR-MM` i bez otwartej próby (409 z powodem)."""
    operacje.sprawdz_token(token_operacji)
    napis = okres_z_napisu(okres)
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, f"ZAMKNIJ PROBE JPK {napis}")
        try:
            polecenia.zamknij_probe_jpk(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zamknięcie próby JPK za {napis}"),
                okres=napis,
                srodowisko=srodowisko_wysylki_jpk(kon.cfg),
                numer_referencyjny=numer_referencyjny,
                rodzaj=rodzaj or None,
            )
        except Exception as blad:  # noqa: BLE001 — odmowa domeny wraca na stronę, nie jest awarią
            return _strona(request, kon, napis, kon.rok_biezacy, blad=opis_odmowy(blad), status=409)
        return _strona(request, kon, napis, kon.rok_biezacy)


@router.post("/vat-jpk/dopytaj-status")
def dopytaj_status(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
) -> Response:
    """Dopytanie bramki o status wysyłki JPK za okres, która przerwała się po otwarciu sesji.
    Zadanie idzie do kolejki workera (sieci nie ma w procesie strony), ta sama funkcja co CLI
    `jpk dopytaj-status`. Bez potwierdzenia: nic nie idzie do urzędu, bramka tylko odpowiada statusem."""
    token = operacje.sprawdz_token(token_operacji)
    napis = okres_z_napisu(okres)
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "jpk_dopytaj_status",
                {"okres": napis, "srodowisko": srodowisko_wysylki_jpk(kon.cfg)},
                kontekst=kon.kontekst(f"strona: dopytanie o status JPK za {napis}"),
            )
        except KolejkaError as blad:
            if blad.kod == "kolejka.konflikt_tokenu":
                return fragment_zadania(request, None, blad=str(blad), status=409)
            return fragment_zadania(request, None, blad=str(blad), status=400)

    return fragment_zadania(request, zadanie)


@router.post("/vat-jpk/nadwyzka-otwarcia")
def ustaw_nadwyzke_otwarcia(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    """Nadwyżka z poprzedniej deklaracji (P_39) za okres, wpisana z deklaracji złożonej poza programem (także 0):
    ta sama funkcja co CLI `jpk nadwyzka-otwarcia`. Zła kwota odmawia i wraca na stronę z komunikatem (409)."""
    operacje.sprawdz_token(token_operacji)
    napis = okres_z_napisu(okres)
    with otworz(request, EKRAN) as kon:
        try:
            polecenia.ustaw_nadwyzke_otwarcia_jpk(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: nadwyżka z poprzedniej deklaracji za {napis}"),
                okres=napis,
                kwota=kwota,
            )
        except Exception as blad:  # noqa: BLE001 — odmowa domeny wraca na stronę, nie jest awarią
            return _strona(request, kon, napis, kon.rok_biezacy, blad=opis_odmowy(blad), status=409)
        return _strona(request, kon, napis, kon.rok_biezacy)


@router.post("/vat-jpk/wyslij-v7k")
def wyslij_v7k(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    potwierdzenie: str = Form(""),
    tryb: str = Form("dane_autoryzujace"),
    sha256: str = Form(""),
) -> Response:
    """Zlecenie wysyłki JPK_V7K do kolejki workera — kwartalny odpowiednik
    `/vat-jpk/wyslij` (sieć nie wychodzi z procesu strony). Odmowa (409), gdy metoda rozliczenia za okres
    nie jest kwartalna (`stan_metody_jpk`)."""
    token = operacje.sprawdz_token(token_operacji)
    napis = okres_z_napisu(okres)
    if tryb not in TRYBY_AUTORYZACJI:
        raise HTTPException(status_code=400, detail="Nieznany tryb autoryzacji wysyłki.")
    with otworz(request, EKRAN) as kon:
        stan = polecenia.stan_metody_jpk(
            kon.cfg, kon.conn, napis, kontekst=kon.kontekst(f"VAT i JPK: metoda za {napis}")
        )
        if stan != "kwartalna":
            return fragment_zadania(request, None, blad=_blad_wysylki_v7k(stan, kon, napis), status=409)
        if not sha256.strip():
            raise HTTPException(
                status_code=400, detail="Brak skrótu pliku. Odśwież ekran i potwierdź wysyłkę jeszcze raz."
            )
        sprawdz_potwierdzenie(potwierdzenie, f"WYSLIJ JPK_V7K {napis}")
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "jpk_wyslij_v7k",
                {
                    "okres": napis,
                    "srodowisko": srodowisko_wysylki_jpk(kon.cfg),
                    "tryb_autoryzacji": tryb,
                    "oczekiwany_sha256": sha256.strip(),
                },
                kontekst=kon.kontekst(f"strona: wysyłka JPK_V7K za {napis}"),
            )
        except KolejkaError as blad:
            if blad.kod == "kolejka.konflikt_tokenu":
                return fragment_zadania(request, None, blad=str(blad), status=409)
            return fragment_zadania(request, None, blad=str(blad), status=400)
    return fragment_zadania(request, zadanie)



def _strona_podgladu(
    request: Request,
    kon: KontekstEkranu,
    *,
    tytul: str = "Podgląd",
    tekst: str = "",
    blad: str = "",
    zgodne: bool | None = None,
    poziom: str = "blad",
) -> Response:
    """Wynik podglądu JPK/UPO jako osobna strona z tym samym tekstem, który
    pokazuje okno i wypisuje CLI — jedna treść, trzy klienty. `poziom`
    „uwaga" (status 200) informuje: brak okresu, brak UPO; „blad"
    (status 409) ODRZUCA: plik nie-JPK, ponad limit, odmowa usługi."""
    return strona_ekranu(
        request,
        kon,
        "vat_jpk/podglad.html",
        {"tytul": tytul, "tekst": tekst, "blad": blad, "zgodne": zgodne, "poziom": poziom},
        status=200 if poziom == "uwaga" else (200 if not blad else 409),
    )


@router.get("/vat-jpk/pobierz")
def pobierz_zapisany(request: Request, okres: str = "", rodzaj: str = "") -> Response:
    """Zapisany przez program plik JPK za okres jako załącznik. Ścieżkę bierze usługa z wiersza deklaracji,
    nie od wołającego. Strona pokazuje ten link po odmowie generatora, bo jej wynik niesie tylko ścieżkę na serwerze."""
    napis = okres_z_napisu(okres)
    with otworz(request, EKRAN) as kon:
        sciezka = wykonaj_lub_409(
            lambda: polecenia.sciezka_zapisanego_jpk(
                kon.cfg,
                kon.conn,
                napis,
                rodzaj=rodzaj,
                kontekst=kon.kontekst(f"strona: pobranie zapisanego {rodzaj} za {napis}"),
            )
        )
    return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.get("/vat-jpk/pobierz-st")
def pobierz_zapisany_st(request: Request, rok: str = "") -> Response:
    """Zapisany przez program JPK_ST za rok jako załącznik. JPK_ST nie ma okresu, więc `/vat-jpk/pobierz` go nie
    obsługuje; strona pokazuje ten link przy ostrzeżeniu. Ścieżkę ustala usługa z roku, nie wołający."""
    with otworz(request, EKRAN) as kon:
        rok_i = rok_z_napisu(rok, kon.rok_biezacy)
        sciezka = wykonaj_lub_409(
            lambda: polecenia.sciezka_zapisanego_jpk_st(
                kon.cfg,
                kon.conn,
                rok_i,
                kontekst=kon.kontekst(f"strona: pobranie zapisanego JPK_ST za {rok_i}"),
            )
        )
    return odpowiedz_plikiem(sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.get("/vat-jpk/podglad")
def podglad(request: Request, okres: str = "", typ: str = "jpk") -> Response:
    """Podgląd JPK_V7M albo UPO ZAPISANEGO PRZEZ PROGRAM za okres: ścieżki
    plików pochodzą z wierszy `jpk_v7m_deklaracja`/`jpk_v7m_wysylka`, nie od
    wołającego. Ta sama funkcja usługi co okno i CLI (reguła twarda 4)."""
    with otworz(request, EKRAN) as kon:
        if not okres.strip():
            return _strona_podgladu(
                request, kon, blad="Wybierz okres (RRRR-MM).", poziom="uwaga"
            )
        napis = okres_z_napisu(okres)
        kontekst = kon.kontekst(f"strona: podgląd za {napis}")
        try:
            if typ == "upo":
                upo = polecenia.podglad_upo_wysylki(kon.cfg, kon.conn, napis, kontekst=kontekst)
                if upo is None:
                    return _strona_podgladu(
                        request,
                        kon,
                        blad=(
                            f"Za okres {napis} nie ma jeszcze UPO: wysyłka nie poszła "
                            "albo urząd nie potwierdził przyjęcia."
                        ),
                        poziom="uwaga",
                    )
                return _strona_podgladu(
                    request, kon, tytul=f"Podgląd UPO za {napis}", tekst=upo.tekst()
                )
            if typ == "jpk-v7k":
                jpk_wynik = polecenia.podglad_jpk_v7k_wygenerowanego(
                    kon.cfg, kon.conn, napis, kontekst=kontekst
                )
                return _strona_podgladu(
                    request,
                    kon,
                    tytul=f"Podgląd JPK_V7K za {napis}",
                    tekst=jpk_wynik.tekst(),
                    zgodne=jpk_wynik.zgodne,
                )
            jpk_wynik = polecenia.podglad_jpk_wygenerowanego(kon.cfg, kon.conn, napis, kontekst=kontekst)
        except Exception as blad:  # noqa: BLE001 — odmowa podglądu jest wynikiem, nie awarią strony
            return _strona_podgladu(request, kon, blad=opis_odmowy(blad))
        return _strona_podgladu(
            request,
            kon,
            tytul=f"Podgląd JPK_V7M za {napis}",
            tekst=jpk_wynik.tekst(),
            zgodne=jpk_wynik.zgodne,
        )


@router.post("/vat-jpk/podglad-plik")
async def podglad_plik(
    request: Request,
    plik: UploadFile,
    token_operacji: str = Form(""),
    typ: str = Form("jpk"),
) -> Response:
    """Podgląd pliku wskazanego przez użytkownika (upload, limit
    `LIMIT_PODGLAD_JPK`, tylko `.xml`). Treść czyta ta sama funkcja usługi
    co okno i CLI; nic się nie zapisuje."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            nazwa, tresc = await wczytaj_plik(
                plik, limit=ekrany.LIMIT_PODGLAD_JPK, rozszerzenia=(".xml",)
            )
        except HTTPException as odrzuta:
            return _strona_podgladu(request, kon, blad=str(odrzuta.detail))
        kontekst = kon.kontekst(f"strona: podgląd wgranego pliku {nazwa}")
        try:
            if typ == "upo":
                upo = polecenia.podglad_upo_z_bajtow(
                    kon.cfg, kon.conn, nazwa, tresc, kontekst=kontekst
                )
                return _strona_podgladu(
                    request, kon, tytul=f"Podgląd UPO ({nazwa})", tekst=upo.tekst()
                )
            jpk_wynik = polecenia.podglad_jpk_z_bajtow(
                kon.cfg, kon.conn, nazwa, tresc, kontekst=kontekst
            )
        except Exception as blad:  # noqa: BLE001 — plik obcego pochodzenia, odmowa to wynik
            return _strona_podgladu(request, kon, blad=opis_odmowy(blad))
        return _strona_podgladu(
            request,
            kon,
            tytul=f"Podgląd JPK_V7M ({nazwa})",
            tekst=jpk_wynik.tekst(),
            zgodne=jpk_wynik.zgodne,
        )


@router.get(f"{EKRAN.sciezka}/kurs-odczyt")
def kurs_odczyt(request: Request, rok: str = "") -> Response:
    """Zapisany kurs euro za rok: czysty odczyt, ta sama funkcja co okno. Bez wpisu to zdanie, nie zero."""
    try:
        rok_podatkowy = rok_podatkowy_z_napisu(rok)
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
        request, "Kurs euro dla małego podatnika", (zdanie_kursu(kurs_roku, rok_podatkowy),)
    )


@router.post(f"{EKRAN.sciezka}/kurs")
def kurs(request: Request, token_operacji: str = Form(""), rok: str = Form("")) -> Response:
    """Kurs NBP małego podatnika idzie kolejką: strona nie ma sieci, a zapis robi worker tą samą
    funkcją co `maly-podatnik kurs zapisz`. Ten sam token drugi raz to to samo zadanie."""
    try:
        rok_podatkowy = rok_podatkowy_z_napisu(rok)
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
        rok_podatkowy = rok_podatkowy_z_napisu(rok)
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
        rok_podatkowy = rok_podatkowy_z_napisu(rok)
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
