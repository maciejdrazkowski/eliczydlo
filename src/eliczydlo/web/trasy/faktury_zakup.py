"""Faktury zakupu (ekran `faktury_zakup`): lista roku, pobranie z KSeF
przez kolejkę workera, księgowanie, dekretacja, pominięcie i XML.

Lista pochodzi z `klienci.polecenia.pobierz_faktury_zakupu`, ten
sam adapter co okno. Akcje na fakturze są na stronie szczegółów
(`/faktury-zakup/{id}`), z formularzami odpowiednimi dla toru księgowego
podmiotu: tor KPiR widzi „Zaksięguj do KPIR”, tor ksiąg handlowych
„Zadekretuj” (jak w oknie, reguła 4). Strona tych dwóch torów nie
rozróżnia po `rodzaj_ksiegi`, tylko przez `ekrany.dostepny`.

- „Pobierz z KSeF” NIE wykonuje się w procesie strony: trasa zleca zadanie
  `ksef_pull` z jednorazowym tokenem i środowiskiem z sesji
  (`srodowisko_ksef`); stan odpytuje `GET /zadania/{token}`.
- Księgowanie, dekretacja i pominięcie są lokalne (`operacje.jednorazowo`).
  Pola, które idą do ksiąg (prawo do odliczenia, środek trwały, konto
  kosztu, termin płatności dekretu), trasa przyjmuje WYŁĄCZNIE z formularza;
  brak pola to odmowa, nigdy wartość domyślna (reguła 5). Okno w torze KPiR
  podpowiada miesiąc i wartości reguły zakupu; bez reguły żadne pole kolumny,
  odliczenia ani środka trwałego nie jest zaznaczone, a serwer niczego nie dopisuje.
- Odmowy usług (faktura zaksięgowana, miesiąc zamknięty) wracają jako
  zdanie z adaptera, strona ich nie powtarza własną kontrolą.
- Pobranie XML to GET z `pobieranie.odpowiedz_plikiem`; ścieżka pochodzi
  z listy adaptera, nigdy od użytkownika.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response
from markupsafe import Markup, escape

from eliczydlo.bledy import KolejkaError, KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import parsuj_kwote, parsuj_liste_id, parsuj_proporcje_ulamek
from eliczydlo.klienci import polecenia
from eliczydlo.kpir.reguly import (
    POWOD_BRAK_PROGU,
    jednakowe_decyzje,
    opis_decyzji,
    zdanie_propozycji,
    zdanie_wylaczenia_propozycji,
)
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat.przemieszczenia import OPISY_PUNKTOW_WYLACZEN
from eliczydlo.uslugi import kolejka
from eliczydlo.uslugi.vat_rr import etykieta_rolnika, rachunek_do_zapisu
from eliczydlo.web import operacje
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
from eliczydlo.web.ekrany_gui import TOR_KPIR, TOR_KSIEGI_HANDLOWE
from eliczydlo.web.formularz_faktury import limity_samochodu_wybor, stawki_vat_do_wyboru
from eliczydlo.web.formaty import kwota, tekst
from eliczydlo.web.komponenty import (
    dzien_z_formularza,

    miesiac_z_zapytania,
    nr_ksef_html,
    plakietka_statusu_zakupu,
    w_miesiacu,
    zakladki_miesiecy,
)
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem, odpowiedz_wyniku_pliku
from eliczydlo.web.srodowisko_ksef import srodowisko_ksef
from eliczydlo.web.trasy.zadania import fragment_zadania
from eliczydlo.web.okres_miesiaca import odpowiedz_wyniku
from eliczydlo.web.wynik_operacji import data_iso, odpowiedz_operacji, okres_z_napisu

router = APIRouter()
EKRAN = Ekran(klucz="faktury_zakup", sciezka="/faktury-zakup", pokrywa=("dialogi_ksef", "dialogi_vat_kasowy", "dialogi_vat_rr"))

KOLUMNY = (
    Kolumna("nr_ksef", "Nr KSeF"),
    Kolumna("numer", "Nr faktury dostawcy"),
    Kolumna("sprzedawca", "Sprzedawca"),
    Kolumna("nip", "NIP sprzedawcy"),
    Kolumna("data", "Data wystawienia"),
    Kolumna("netto", "Netto", liczba=True),
    Kolumna("vat", "VAT", liczba=True),
    Kolumna("brutto", "Brutto", liczba=True),
    Kolumna("status", "Status"),
)

#: Te same cztery kolumny kosztu i trzy odpowiedzi o prawie do odliczenia
#: co `gui.dialogi_ksef` (kod zapisywany, etykieta).
KOLUMNY_KOSZTU = (
    ("12", "12 — towary/materiały"),
    ("13", "13 — koszty uboczne zakupu"),
    ("14", "14 — wynagrodzenia"),
    ("15", "15 — pozostałe wydatki"),
)
ODLICZENIA = (
    ("pelne", "pełne"),
    ("czesciowe", "częściowe (proporcja)"),
    ("brak", "brak prawa do odliczenia"),
)
_KODY_ODLICZEN = frozenset(k for k, _ in ODLICZENIA)
#: Przyczyna korekty zakupu z KSeF (art. 22 ust. 7c ustawy o PIT). Pusty wybór to zwykła faktura; przyczyny
#: nie zgaduje program, a przy korekcie bez wyboru odmawia.
PRZYCZYNY_KOREKTY = (
    ("", "nie dotyczy (zwykła faktura)"),
    ("blad_rachunkowy", "błąd rachunkowy albo oczywista omyłka: koszt w miesiącu faktury pierwotnej (gdy ten miesiąc jest zamknięty: wpis w miesiącu otrzymania, poprawa w PIT)"),
    ("pozostale", "pozostałe: koszt w miesiącu otrzymania korekty (art. 22 ust. 7c)"),
)
_KODY_PRZYCZYN_KOREKTY = frozenset(k for k, _ in PRZYCZYNY_KOREKTY if k)
_KODY_KOLUMN = frozenset(k for k, _ in KOLUMNY_KOSZTU)
#: Prawo do odliczenia z importu usług: te same kody co w usłudze (`uslugi.prawo_odliczenia`).
ODLICZENIA_IMPORTU = ("pelne", "pojazd-50", "proporcja-art90", "brak")

#: Zapisy środek trwały w formularzu reguły — jak przy księgowaniu.
_TAK_NIE = (("nie", "Nie"), ("tak", "Tak"))



def _wiersz_reguly(r: Any) -> dict[str, str]:
    """Wiersz reguły do szablonu: NIP, opis decyzji, token jednorazowy."""
    return {
        "id": str(r.regula_id),
        "nip": r.sprzedawca_nip,
        "opis": opis_decyzji(
            r.kolumna_kosztu, r.prawo_do_odliczenia, r.proporcja, r.srodek_trwaly, r.podstawa_czesciowego
        ),
        "token": operacje.nowy_token(),
    }


def _wiersz_propozycji_reguly(p: Any) -> dict[str, str]:
    """Wiersz propozycji reguły do szablonu: sprzedawca, treść decyzji,
    licznik jednakowych decyzji i pola do formularza zapisu reguły."""
    opis = opis_decyzji(
        p.kolumna_kosztu, p.prawo_do_odliczenia, p.proporcja, p.srodek_trwaly, p.podstawa_czesciowego
    )
    return {
        "nip": p.sprzedawca_nip,
        "nazwa": tekst(p.sprzedawca_nazwa),
        "opis": opis,
        "liczba": str(p.liczba_decyzji),
        "kolumna": p.kolumna_kosztu,
        "odliczenie": p.prawo_do_odliczenia,
        "proporcja": str(p.proporcja) if p.proporcja is not None else "",
        "podstawa": p.podstawa_czesciowego or "",
        "srodek_trwaly": "tak" if p.srodek_trwaly else "nie",
        "token_zapisz": operacje.nowy_token(),
        "token_odrzuc": operacje.nowy_token(),
    }


def widok_wiersza(w: Any, rok: str) -> dict[str, Any]:
    """Wiersz listy jak w modelu okna (`gui/model_faktur_zakupu.py`); numer
    faktury jest odnośnikiem do szczegółów (tekst komórki bez zmian)."""
    return {
        "nr_ksef": nr_ksef_html(w.nr_ksef),
        "numer": Markup('<a href="/faktury-zakup/{}?rok={}">{}</a>').format(w.id, rok, w.numer_faktury),
        "sprzedawca": tekst(w.sprzedawca_nazwa),
        "nip": tekst(w.sprzedawca_nip),
        "data": w.data_wystawienia,
        "netto": kwota(w.netto),
        "vat": kwota(w.vat),
        "brutto": kwota(w.brutto),
        "status": plakietka_statusu_zakupu(w),
    }


def _wiersz_faktury(kon: Any, faktura_id: int, rok: int | None = None) -> Any:
    """Wiersz faktury z adaptera (lista roku jej daty wystawienia); 404, gdy
    jej nie ma. Rok wynika z daty wystawienia, więc szukamy w roku z
    zapytania, a bez niego w czterech ostatnich latach i w roku faktury."""
    lata = [rok] if rok is not None else [kon.rok_biezacy - i for i in range(5)]
    for r in lata:
        for w in polecenia.pobierz_faktury_zakupu(
            kon.cfg, kon.conn, r, kontekst=kon.kontekst(f"faktura zakupu {faktura_id}")
        ):
            if w.id == faktura_id:
                return w
    raise HTTPException(status_code=404, detail="Nie ma takiej faktury zakupu.")


def _widok_otwartej_wysylki(w: Any) -> dict[str, str]:
    """Wiersz listy otwartych wysyłek call-off: numer do przejęcia, powrotu albo ustania."""
    return {
        "id": str(w.id),
        "nazwa_nabywcy": tekst(w.nazwa_nabywcy),
        "nr_vat_nabywcy": tekst(w.nr_vat_nabywcy),
        "pozostalo": kwota(w.pozostalo),
        "termin": w.termin.isoformat(),
        "konwersja": w.konwersja.isoformat(),
    }


def _zdanie_progu_regul(cfg: Konfiguracja) -> str:
    """Zdanie pod nagłówkiem reguł zakupu. Próg z configu w odmianie, bez progu informacja o wyłączeniu,
    błędny próg to treść odmowy. Strona ma się wyświetlić, a nie wywrócić."""
    try:
        prog = cfg.prog_reguly_zakupu
    except KonfiguracjaError as e:
        return zdanie_wylaczenia_propozycji(str(e))
    if prog is None:
        return f"{zdanie_wylaczenia_propozycji(POWOD_BRAK_PROGU)} Regułę można dodać ręcznie."
    return f"Próg propozycji: {jednakowe_decyzje(prog)} dla tego samego NIP sprzedawcy."


@router.get(EKRAN.sciezka)
def faktury_zakup(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(request.query_params.get("rok"), kon.rok_biezacy)
        miesiac = miesiac_z_zapytania(request.query_params.get("miesiac"))
        wiersze = polecenia.pobierz_faktury_zakupu(
            kon.cfg, kon.conn, rok, kontekst=kon.kontekst("faktury zakupu")
        )
        widok = [widok_wiersza(w, str(rok)) for w in wiersze if w_miesiacu(w.data_wystawienia, miesiac)]
        zakladki = zakladki_miesiecy([w.data_wystawienia for w in wiersze], EKRAN.sciezka, str(rok), miesiac)
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
        # Reguły i propozycje to odczyty toru KPiR (reguła kluczem jest NIP
        # sprzedawcy i kolumna KPiR) — spółka ich nie ma.
        kpir = dostepny(TOR_KPIR, kon.cfg)
        reguly_zakupow = (
            polecenia.pobierz_reguly_zakupu(
                kon.cfg, kon.conn, kontekst=kon.kontekst("faktury zakupu: reguły księgowania")
            )
            if kpir
            else ()
        )
        # Błędny próg nie zamyka listy: lista zostaje pusta, a treść odmowy jest w zdaniu pod nagłówkiem.
        propozycje_regul = (
            polecenia.pobierz_propozycje_regul_zakupu(
                kon.cfg, kon.conn, kontekst=kon.kontekst("faktury zakupu: propozycje reguł")
            )
            if kpir
            else ()
        )
        # Odczyty RR idą przed wyjściem z `with`: `otworz` zamyka połączenie na jego końcu.
        rr_faktury = _rr_faktury(kon, rok) if kpir else []
        rr_rolnicy = _rr_rolnicy(kon) if kpir else []
        otwarte_call_off = polecenia.otwarte_call_off(
            kon.cfg, kon.conn, kontekst=kon.kontekst("faktury zakupu: otwarte wysyłki call-off")
        )
        zdarzenia_call_off = polecenia.zdarzenia_call_off(
            kon.cfg, kon.conn, kontekst=kon.kontekst("faktury zakupu: zdarzenia wysyłek call-off")
        )
    return strona_ekranu(
        request,
        kon,
        "faktury/zakup.html",
        {
            "rok": str(rok),
            "punkty_wylaczen": OPISY_PUNKTOW_WYLACZEN,
            "otwarte_call_off": [_widok_otwartej_wysylki(w) for w in otwarte_call_off],
            "zdarzenia_call_off": zdarzenia_call_off,
            "lata": lata_do_wyboru(kon.rok_biezacy, rok),
            "kolumny": KOLUMNY,
            "wiersze": widok,
            "zakladki_miesiecy": zakladki,
            "pusty": "Brak faktur zakupu w tym miesiącu." if miesiac else "Brak faktur zakupu w tym roku.",
            "liczba": str(len(wiersze)),
            "srodowisko": srodowisko.upper(),
            "token_pull": operacje.nowy_token(),
            "token_zagraniczna": operacje.nowy_token(),
            "token_odliczenie_importu": operacje.nowy_token(),
            "token_korekta_importu": operacje.nowy_token(),
            "token_adres_dostawcy": operacje.nowy_token(),
            "token_kurs_nbp": operacje.nowy_token(),
            "token_wewnetrzny": operacje.nowy_token(),
            "token_anulowania_wewnetrznego": operacje.nowy_token(),
            "token_przemieszczenie": operacje.nowy_token(),
            "token_call_off": operacje.nowy_token(),
            "token_call_off_przejecie": operacje.nowy_token(),
            "token_call_off_rozlicz": operacje.nowy_token(),
            "token_call_off_powrot": operacje.nowy_token(),
            "token_call_off_ustanie": operacje.nowy_token(),
            "token_anulowania_przemieszczenia": operacje.nowy_token(),
            "token_dowod_przemieszczenia": operacje.nowy_token(),
            "token_stawka_przemieszczenia": operacje.nowy_token(),
            "token_wycofaj_dostawe_art17": operacje.nowy_token(),
            "token_wycofaj_import_uslug": operacje.nowy_token(),
            "token_anulowania_call_off": operacje.nowy_token(),
            "token_anulowania_zdarzenia": operacje.nowy_token(),
            "token_powrot_wylaczenia": operacje.nowy_token(),
            "token_ustanie_wylaczenia": operacje.nowy_token(),
            "stawki_vat": stawki_vat_do_wyboru(kon.teraz.date()),
            "pojazd_udzial": rejestr_regul.procent_tekst(rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO, kon.teraz.date()),
            "tor_kpir": dostepny(TOR_KPIR, kon.cfg),
            "kolumny_kosztu": KOLUMNY_KOSZTU,
            "reguly_zakupow": [_wiersz_reguly(r) for r in reguly_zakupow],
            "propozycje_regul": [_wiersz_propozycji_reguly(p) for p in propozycje_regul],
            "zdanie_progu_regul": _zdanie_progu_regul(kon.cfg) if kpir else "",
            "token_regula": operacje.nowy_token(),
            "rr_faktury": rr_faktury,
            "rr_rolnicy": rr_rolnicy,
            "token_rr_rolnik": operacje.nowy_token(),
            "token_rr_zmien_rolnika": operacje.nowy_token(),
            "token_rr_wystaw": operacje.nowy_token(),
            "tak_nie": _TAK_NIE,
            "odliczenia": ODLICZENIA,
        },
    )


@router.post("/faktury-zakup/pobierz")
def pobierz_z_ksef(
    request: Request, token_operacji: str = Form(""), od_daty: str = Form("")
) -> Response:
    """Zleca pobranie faktur zakupu z KSeF workerowi. Pusta data = punkt
    ciągłości zapisany przez poprzednie pobranie (jak w oknie)."""
    token = operacje.sprawdz_token(token_operacji)
    od = data_iso(od_daty, "data początkowa") if od_daty.strip() else None
    with otworz(request, EKRAN) as kon:
        parametry: dict[str, Any] = {"srodowisko": srodowisko_ksef(kon.sesja, kon.cfg)}
        if od is not None:
            parametry["od_daty"] = od
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "ksef_pull",
                parametry,
                kontekst=kon.kontekst("strona: pobranie faktur zakupu z KSeF"),
            )
            # Sprawdzenie identyfikatorów zbiorczych idzie po pobraniu, z własnym tokenem: worker bierze zadania
            # po kolei, a wspólny token dawałby konflikt tokenu.
            zadanie_zbiorcze = kolejka.zlec(
                kon.conn,
                _token_zlecenia(token, {"zadanie": "ksef_zbiorcze"}),
                "ksef_zbiorcze",
                {"srodowisko": parametry["srodowisko"]},
                kontekst=kon.kontekst("strona: sprawdzenie identyfikatorów zbiorczych po pobraniu"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    # Dwa fragmenty w jednej odpowiedzi: przeglądarka odpytuje oba zadania, a ostrzeżenie zbiorczego trafia na stronę.
    pobranie = fragment_zadania(request, zadanie, odnow_token="tok-pull")
    zbiorcze = fragment_zadania(request, zadanie_zbiorcze)
    return Response(content=bytes(pobranie.body) + bytes(zbiorcze.body), media_type=pobranie.media_type)


@router.post("/faktury-zakup/kurs-nbp")
def pobierz_kurs_nbp(
    request: Request,
    token_kurs_nbp: str = Form(""),
    waluta: str = Form(""),
    data_wystawienia: str = Form(""),
    data_wykonania: str = Form(""),
    data_zaplaty: str = Form(""),
    niezaplacona: str = Form(""),
    cel: str = Form("pit"),
) -> Response:
    """Kurs NBP do formularza faktury zagranicznej: ZLECENIE workerowi
    (strona nie ma sieci), wynik to propozycja do RĘCZNEGO przepisania —
    trasa nie dotyka pól formularza. Przycisk idzie z
    `hx-include="closest form"`, więc przychodzi tu cały formularz.
    `cel` = `pit`: kurs kosztu z dnia przed wystawieniem (art. 11a ustawy
    o PIT); `cel` = `vat`: kurs VAT z dnia przed dniem obowiązku podatkowego
    (art. 31a ust. 1 ustawy o VAT), liczony przez usługę z dat wykonania
    i zapłaty. Trasa nie liczy dnia sama.
    Osobny token `token_kurs_nbp` — taki sam jak `token_operacji`
    księgowania utknąłby w konflikcie przy zapisie faktury."""
    token = operacje.sprawdz_token(token_kurs_nbp)
    kod = waluta.strip().upper()
    if not kod:
        return fragment_zadania(
            request, None, blad="Podaj walutę faktury przed pobraniem kursu.", status=400
        )
    if cel not in ("pit", "vat"):
        raise HTTPException(status_code=400, detail="Kurs: wybierz cel pit albo vat.")
    try:
        if cel == "vat":
            # Ta sama kontrola daty zapłaty co przy zapisie: pusta data bez znacznika to odmowa, a nie niezapłacona.
            zaplata = polecenia.zaplata_zakupu_zagranicznego(data_zaplaty, niezaplacona=niezaplacona.strip() != "")
            dzien = polecenia.dzien_obowiazku_importu(data_wykonania, data_wystawienia, zaplata).isoformat()
        else:
            dzien = data_wystawienia.strip()
            if not dzien:
                raise ValueError
            dzien = date.fromisoformat(dzien).isoformat()
    except NieprawidloweDaneError as blad:
        return fragment_zadania(request, None, blad=str(blad), status=400)
    except ValueError:
        return fragment_zadania(
            request,
            None,
            blad="Podaj datę wystawienia — kurs szukamy z ostatniego dnia roboczego przed tą datą.",
            status=400,
        )
    parametry = {"waluta": kod, "na_dzien": dzien}
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                _token_zlecenia(token, parametry),
                "kurs_nbp_pobierz",
                parametry,
                kontekst=kon.kontekst(f"strona: pobranie kursu NBP dla {kod} z dnia {dzien}"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


def _token_zlecenia(token: str, parametry: dict[str, str]) -> str:
    """Token kolejki dla jednego zlecenia. Przyciski PIT i VAT dzielą token formularza, a `kolejka.zlec`
    odmawia tego samego tokenu z innymi parametrami (`kolejka.konflikt_tokenu`). Token wyliczony z
    parametrów daje każdemu zleceniu własny klucz, a to samo kliknięcie z tymi samymi danymi trafia w to
    samo zadanie, bo `UNIQUE(token_operacji)` nadal chroni przed podwójnym skutkiem."""
    zapis = json.dumps(parametry, sort_keys=True, ensure_ascii=False)
    return operacje.sprawdz_token(hashlib.sha256(f"{token}\n{zapis}".encode("utf-8")).hexdigest())


@router.post("/faktury-zakup/{faktura_id}/kurs")
def uzupelnij_kurs(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    tryb: str = Form(""),
    kurs: str = Form(""),
    tabela: str = Form(""),
    kurs_vat: str = Form(""),
    tabela_vat: str = Form(""),
) -> Response:
    """Uzupełnienie kursu NBP faktury zakupu w walucie (K2.3). `tryb` = `reczny`: kurs PIT i tabela oraz
    kurs VAT i tabela z formularza, zapis od razu jak w CLI. `tryb` = `nbp`: kurs z NBP idzie przez kolejkę
    (strona nie ma sieci), a zapis robi worker tą samą funkcją. Puste pole kursu nie jest zgadywane."""
    if tryb == "nbp":
        token = operacje.sprawdz_token(token_operacji)
        with otworz(request, EKRAN) as kon:
            try:
                zadanie = kolejka.zlec(
                    kon.conn,
                    token,
                    "faktura_kurs_uzupelnij",
                    {"faktura_zakupu_id": faktura_id, "z_nbp": True},
                    kontekst=kon.kontekst(f"strona: kurs NBP faktury zakupu id {faktura_id}"),
                )
            except KolejkaError as blad:
                status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
                return fragment_zadania(request, None, blad=str(blad), status=status)
        return fragment_zadania(request, zadanie)
    if tryb != "reczny":
        raise HTTPException(status_code=400, detail="Kurs: wybierz tryb nbp albo reczny.")
    kurs_napis = kurs.strip() or None
    tabela_napis = tabela.strip() or None
    kurs_vat_napis = kurs_vat.strip() or None
    tabela_vat_napis = tabela_vat.strip() or None
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.uzupelnij_kurs_zakupu(
                kon.cfg,
                kon.conn,
                faktura_id,
                kontekst=kon.kontekst(f"strona: ręczny kurs faktury zakupu id {faktura_id}"),
                kurs=kurs_napis,
                tabela=tabela_napis,
                kurs_vat=kurs_vat_napis,
                tabela_vat=tabela_vat_napis,
            )
            if wynik.zrodlo == "zapisany":
                tekst = f"Kurs PIT był już zapisany ({wynik.kurs}, tabela {wynik.tabela})."
            else:
                slowo = "Poprawiono" if wynik.poprawiono_pit else "Uzupełniono"
                tekst = f"{slowo} kurs faktury {wynik.numer_faktury}: {wynik.kurs} (tabela {wynik.tabela})."
            tekst += f" Netto w złotych dla KPiR: {wynik.netto_pln} zł."
            if wynik.kurs_vat is not None:
                tekst += f" {'Poprawiono kurs' if wynik.poprawiono_vat else 'Kurs'} VAT (art. 31a ustawy o VAT): {wynik.kurs_vat} (tabela {wynik.tabela_vat})."
            return {"wynik": tekst}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"zakup_kurs:{faktura_id}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Uzupełnienie kursu", wynik, stan)


@router.post("/faktury-zakup/zagraniczna")
def dodaj_zagraniczna(
    request: Request,
    token_operacji: str = Form(""),
    numer_faktury: str = Form(""),
    nazwa_dostawcy: str = Form(""),
    kraj_dostawcy: str = Form(""),
    nr_vat_dostawcy: str = Form(""),
    data_wystawienia: str = Form(""),
    data_wykonania: str = Form(""),
    data_zaplaty: str = Form(""),
    niezaplacona: str = Form(""),
    waluta: str = Form(""),
    kwota_netto: str = Form(""),
    kwota_vat: str = Form(""),
    kurs_nbp: str = Form(""),
    tabela_nbp: str = Form(""),
    kurs_vat: str = Form(""),
    tabela_vat: str = Form(""),
    usluga_zwolniona: str = Form(""),
    vat_do_kosztow: str = Form(""),
    kolumna_kosztu: str = Form(""),
    srodek_trwaly: str = Form(""),
    odliczenie: str = Form(""),
    opis: str = Form(""),
    towar_art17: str = Form(""),
    stawka_vat: str = Form(""),
    oswiadczenie_art17: str = Form(""),
    zaplata_calosc: str = Form(""),
    adres_dostawcy: str = Form(""),
    potwierdzam_art_28b: str = Form(""),
    proporcja_szacunkowa: str = Form(""),
    samochod_rodzaj: str = Form(""),
    samochod_wartosc_ubezpieczenia: str = Form(""),
) -> Response:
    """Faktura zagranicznego usługodawcy spoza KSeF: ta sama funkcja usługowa
    co `kpir zaksieguj zakup-zagraniczny` i okno. Pola idą z formularza jako
    napisy (kwoty i kurs parsuje usługa); brak odpowiedzi „wliczyć obcy VAT
    do kosztów" to `None`, nie „nie" (reguła 5)."""
    # Pusty wybór to brak kolumny: import usług przyjmie 15, a dostawa towaru art. 17 odmowi (`uslugi.zakupy_zagraniczne`).
    kolumna = kolumna_kosztu.strip()
    if kolumna and kolumna not in _KODY_KOLUMN:
        raise HTTPException(status_code=400, detail="Wybierz kolumnę kosztu księgi (12–15).")
    odliczenie_napis = _odliczenie_importu(odliczenie)
    vat_koszty = vat_do_kosztow.strip()
    if vat_koszty not in ("", "tak", "nie"):
        raise HTTPException(status_code=400, detail="Pole „obcy VAT do kosztów”: wybierz tak albo nie.")
    wystawiona = data_iso(data_wystawienia, "data wystawienia")
    wykonana = data_iso(data_wykonania, "data wykonania usługi")
    try:
        zaplata = polecenia.zaplata_zakupu_zagranicznego(data_zaplaty, niezaplacona=niezaplacona.strip() != "")
    except NieprawidloweDaneError as blad:
        raise HTTPException(status_code=400, detail=str(blad)) from None
    zaplacona = data_iso(zaplata, "data zapłaty") if zaplata else ""
    zwolniona_napis = usluga_zwolniona.strip()
    if zwolniona_napis not in ("", "tak", "nie"):
        raise HTTPException(status_code=400, detail="Pole „usługa zwolniona u dostawcy”: wybierz tak albo nie.")
    samochod = _samochod_zakupu(samochod_rodzaj, samochod_wartosc_ubezpieczenia)
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Import usług")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.dodaj_zakup_zagraniczny(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: faktura zagraniczna {numer_faktury.strip()}"),
                numer_faktury=numer_faktury,
                nazwa_dostawcy=nazwa_dostawcy,
                kraj_dostawcy=kraj_dostawcy,
                nr_vat_dostawcy=nr_vat_dostawcy,
                data_wystawienia=wystawiona,
                data_wykonania=wykonana,
                data_zaplaty=zaplacona,
                waluta=waluta,
                kwota_netto=kwota_netto,
                kwota_vat=kwota_vat.strip() or None,
                kurs_nbp=kurs_nbp.strip() or None,
                tabela_nbp=tabela_nbp.strip() or None,
                kurs_vat=kurs_vat.strip() or None,
                tabela_vat=tabela_vat.strip() or None,
                proporcja_szacunkowa=proporcja_szacunkowa.strip() or None,
                usluga_zwolniona=None if not zwolniona_napis else zwolniona_napis == "tak",
                vat_do_kosztow=None if not vat_koszty else vat_koszty == "tak",
                opis=opis.strip() or None,
                kolumna_kosztu=kolumna or None,
                # Pusty wybór = zwykły zakup: formularz zagraniczny nie miał tego pola.
                srodek_trwaly=srodek_trwaly.strip() == "tak",
                odliczenie=odliczenie_napis,
                # Pusta odpowiedź na dostawę towaru to brak oświadczenia, nie „nie” (reguła 5).
                towar_art17=towar_art17.strip() == "tak",
                stawka_vat=stawka_vat.strip() or None,
                oswiadczenie_art17=oswiadczenie_art17.strip() == "tak" if towar_art17.strip() == "tak" else None,
                zaplata_calosc=zaplata_calosc.strip() == "tak" if towar_art17.strip() == "tak" else None,
                adres_dostawcy=adres_dostawcy.strip() or None,
                potwierdzam_art_28b=potwierdzam_art_28b.strip() == "tak",
                samochod_rodzaj=samochod[0],
                samochod_wartosc_ubezpieczenia=samochod[1],
            )
            return {
                "wynik": (
                    f"Zaksięgowano jako kpir_wpis id={wynik.kpir_wpis_id}, koszt {wynik.koszt_pln} zł. "
                    f"{wynik.opis_vat} "
                    f"{wynik.opis_kosztu}"
                )
            }

        # Odmowa przed zatwierdzeniem zapisu zwalnia token, więc poprawka idzie tym samym formularzem. Odmowa
        # eksportu po zatwierdzeniu wychodzi jako `BazaError`, a ten nie zwalnia tokenu: faktura nie zostaje zapisana
        # drugi raz.
        wynik, stan = operacje.jednorazowo(
            kon.ust, "zakup_zagraniczny", token_operacji, wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(
        request, "Faktura zagraniczna (poza KSeF)", wynik, stan
    )


@router.post("/faktury-zakup/zagraniczna-korekta")
def korekta_importu(
    request: Request,
    token_operacji: str = Form(""),
    faktura_id: str = Form(""),
    numer: str = Form(""),
    data_wystawienia: str = Form(""),
    data_otrzymania: str = Form(""),
    data_przyczyny: str = Form(""),
    przyczyna_korekty: str = Form(""),
    kwota_netto_roznicy: str = Form(""),
) -> Response:
    """Nota korygująca import usług spoza KSeF: ujemna różnica netto w walucie faktury. Ta sama funkcja co CLI
    `rejestr-vat import-uslug-korekta` i okno (`klienci.polecenia.korekta_importu_uslug_zagranicznego`). Daty i przyczynę
    podaje człowiek w formularzu, bez wartości domyślnych."""
    if not faktura_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Podaj id faktury importu usług spoza KSeF.")
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Import usług")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.korekta_importu_uslug_zagranicznego(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: nota korygująca import usług {faktura_id.strip()}"),
                faktura_zakupu_id=int(faktura_id),
                numer=numer.strip(),
                data_wystawienia=data_wystawienia.strip(),
                data_otrzymania=data_otrzymania.strip(),
                data_przyczyny=data_przyczyny.strip(),
                przyczyna_korekty=przyczyna_korekty.strip().replace("-", "_"),
                kwota_netto_roznicy=kwota_netto_roznicy.strip(),
            )
            return {
                "wynik": (
                    f"Nota korygująca zapisana: faktura zakupu id={wynik.faktura_zakupu_id} do id="
                    f"{wynik.pierwotna_faktura_zakupu_id}, KPiR {wynik.miesiac_kpir}, VAT za {wynik.okres_vat}."
                    f"{wynik.uwaga_jpk} {wynik.koszt_opis}".rstrip()
                )
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust, "zakup_zagraniczny_korekta", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych, ustawia_stan=True,
        )
    return odpowiedz_operacji(request, "Nota korygująca import usług", wynik, stan)


@router.post("/faktury-zakup/zagraniczna-odliczenie")
def odliczenie_importu(
    request: Request,
    token_operacji: str = Form(""),
    faktura_id: str = Form(""),
    odliczenie: str = Form(""),
    rodzaj: str = Form(""),
    vat_zaksiegowany: str = Form(""),
    proporcja_szacunkowa: str = Form(""),
    data_zaplaty: str = Form(""),
    koszt_poza_programem: str = Form(""),
) -> Response:
    """Prawo do odliczenia importu usług dla faktury spoza KSeF zapisanej bez niego (sprzed migracji 0216).
    Ta sama funkcja co `rejestr-vat import-uslug-odliczenie` i okno. `rodzaj` idzie tylko przy zmianie
    w innym miesiącu niż import (poprawa błędu albo zmiana przeznaczenia), a nie przy dopisaniu daty zapłaty do prawa „brak” na metodzie kasowej. `vat_zaksiegowany` idzie,
    gdy usługa o nią poprosiła (wpis KPiR sprzed zapisu tej kwoty). `data_zaplaty` idzie, gdy zapłata nie była
    znana przy zapisie."""
    if not faktura_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Podaj id faktury zakupu z komunikatu odmowy JPK.")
    odliczenie_napis = _odliczenie_importu(odliczenie)
    rodzaj_napis = rodzaj.strip()
    if rodzaj_napis and rodzaj_napis not in ("poprawa-bledu", "zmiana-przeznaczenia"):
        raise HTTPException(status_code=400, detail="Wybierz rodzaj zmiany z listy.")
    rodzaj_zmiany = rodzaj_napis.replace("-", "_") or None
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Import usług")

        def wykonaj() -> dict[str, Any]:
            uwaga = polecenia.ustaw_odliczenie_zakupu_zagranicznego(
                kon.cfg,
                kon.conn,
                int(faktura_id),
                odliczenie_napis,
                kontekst=kon.kontekst(f"strona: prawo do odliczenia importu {faktura_id.strip()}"),
                rodzaj_zmiany=rodzaj_zmiany,
                vat_zaksiegowany=vat_zaksiegowany.strip() or None,
                proporcja_szacunkowa=proporcja_szacunkowa.strip() or None,
                data_zaplaty=data_zaplaty.strip() or None,
                koszt_poza_programem=koszt_poza_programem.strip() == "tak",
            )
            return {
                "wynik": f"Prawo do odliczenia importu zapisane dla faktury zakupu id={faktura_id.strip()}.{uwaga}"
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust, "zakup_zagraniczny_odliczenie", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych, ustawia_stan=True,
        )
    return odpowiedz_operacji(
        request, "Prawo do odliczenia importu", wynik, stan
    )


@router.post("/faktury-zakup/zagraniczna-adres")
def adres_dostawcy_zakupu(
    request: Request,
    token_operacji: str = Form(""),
    faktura_id: str = Form(""),
    adres: str = Form(""),
) -> Response:
    """Adres dostawcy (K_5B) faktury spoza KSeF, która go nie ma: ta sama funkcja co
    `kpir zaksieguj adres-dostawcy` i adapter. Bez adresu JPK_PKPiR odmawia wiersza."""
    if not faktura_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Podaj id faktury zakupu z komunikatu odmowy JPK.")
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Import usług")

        def wykonaj() -> dict[str, Any]:
            polecenia.uzupelnij_adres_dostawcy_zakupu(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: adres dostawcy faktury {faktura_id.strip()}"),
                faktura_id=int(faktura_id),
                adres=adres,
            )
            return {"wynik": f"Adres dostawcy zapisany dla faktury zakupu id={faktura_id.strip()}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "zakup_zagraniczny_adres", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Adres dostawcy (K_5B)", wynik, stan)


def _odliczenie_importu(tekst: str) -> str | None:
    """Pusty wybór to brak odpowiedzi (usługa odmówi tam, gdzie VAT jest), nie wartość domyślna."""
    napis = tekst.strip()
    if napis and napis not in ODLICZENIA_IMPORTU:
        raise HTTPException(status_code=400, detail="Wybierz prawo do odliczenia VAT z listy.")
    return napis or None


@router.post("/faktury-zakup/dokument-wewnetrzny")
def dodaj_dokument_wewnetrzny(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    data_zdarzenia: str = Form(""),
    nazwa_odbiorcy: str = Form(""),
    wartosc: str = Form(""),
    stawka: str = Form(""),
    ilosc: str = Form(""),
    odliczenie: str = Form(""),
    ewidencja: str = Form(""),
) -> Response:
    """Dokument wewnętrzny VAT bez faktury: ta sama funkcja co `rejestr-vat
    dokument-wewnetrzny` i okno (reguła 4). Pola idą jako napisy; pusty wybór zostaje
    pusty, a usługa odmawia zamiast zgadywać (reguła 5)."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zapisz_dokument_wewnetrzny(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: dokument wewnętrzny {rodzaj.strip()}"),
                rodzaj=rodzaj.strip(),
                data_zdarzenia=data_zdarzenia.strip(),
                nazwa_odbiorcy=nazwa_odbiorcy,
                wartosc=wartosc,
                stawka=stawka.strip(),
                ilosc=ilosc,
                odliczenie=odliczenie.strip(),
                ewidencja=ewidencja.strip(),
            )
            return {"wynik": wynik.opis}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "dokument_wewnetrzny", token_operacji, wykonaj, odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(
        request, "Dokument wewnętrzny (VAT bez faktury)", wynik, stan
    )


@router.post("/faktury-zakup/dokument-wewnetrzny/anuluj")
def anuluj_dokument_wewnetrzny(
    request: Request,
    token_operacji: str = Form(""),
    dowod: str = Form(""),
    powod: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Anulowanie dokumentu wewnętrznego po numerze `WEW/RRRR/NNNN`: ta sama funkcja co
    `rejestr-vat dokument-wewnetrzny-anuluj` i okno. Anulowanie nie ma cofnięcia, więc
    wymaga pisemnego potwierdzenia `ANULUJ <numer>`, które trasa sprawdza przed zapisem."""
    with otworz(request, EKRAN) as kon:
        numer = dowod.strip()
        sprawdz_potwierdzenie(potwierdzenie, f"ANULUJ {numer}")

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.anuluj_dokument_wewnetrzny(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: anulowanie dokumentu wewnętrznego {numer}"),
                dowod=numer,
                powod=powod,
            )
            return {"wynik": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "anuluj_dokument_wewnetrzny", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Anulowanie dokumentu wewnętrznego", wynik, stan)


@router.post("/faktury-zakup/przemieszczenie/anuluj")
def anuluj_przemieszczenie(
    request: Request,
    token_operacji: str = Form(""),
    dowod: str = Form(""),
    powod: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Anulowanie przemieszczenia WDT, WNT albo wyłączenia po numerze WEW: ta sama funkcja co
    `rejestr-vat przemieszczenie-anuluj` i okno. Wymaga potwierdzenia `ANULUJ <numer>`."""
    with otworz(request, EKRAN) as kon:
        numer = dowod.strip()
        sprawdz_potwierdzenie(potwierdzenie, f"ANULUJ {numer}")

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.anuluj_przemieszczenie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: anulowanie przemieszczenia {numer}"),
                dowod=numer,
                powod=powod,
            )
            return {"wynik": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "anuluj_przemieszczenie", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Anulowanie przemieszczenia", wynik, stan)


@router.post("/faktury-zakup/przemieszczenie/dowod")
def dowod_przemieszczenia(
    request: Request,
    token_operacji: str = Form(""),
    numer: str = Form(""),
    data_otrzymania: str = Form(""),
    dokument: str = Form(""),
) -> Response:
    """Dowód wywozu WDT z przemieszczenia: ta sama funkcja co `rejestr-vat przemieszczenie-dowod` i okno."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.zapisz_dowod_przemieszczenia(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: dowód wywozu przemieszczenia {numer.strip()}"),
                numer=numer,
                data_otrzymania=data_otrzymania,
                dokument=dokument,
            )
            return {"wynik": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "dowod_przemieszczenia", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Dowód wywozu przemieszczenia", wynik, stan)


@router.post("/faktury-zakup/przemieszczenie/stawka")
def stawka_przemieszczenia(
    request: Request,
    token_operacji: str = Form(""),
    numer: str = Form(""),
    stawka_vat: str = Form(""),
) -> Response:
    """Stawka krajowa dla WDT z przemieszczenia bez dowodu: ta sama funkcja co `rejestr-vat przemieszczenie-stawka`."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.zapisz_stawke_przemieszczenia(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: stawka krajowa przemieszczenia {numer.strip()}"),
                numer=numer,
                stawka_vat=stawka_vat,
            )
            return {"wynik": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "stawka_przemieszczenia", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych,
            ustawia_stan=True,
        )
    return odpowiedz_operacji(request, "Stawka krajowa przemieszczenia", wynik, stan)


@router.post("/faktury-zakup/dostawa-art17/wycofaj")
def wycofaj_dostawe_art17(
    request: Request,
    token_operacji: str = Form(""),
    faktura_id: str = Form(""),
    data_storna: str = Form(""),
    powod: str = Form(""),
    potwierdzenie: str = Form(""),
    potwierdzam_inny_rok: str = Form(""),
) -> Response:
    """Wycofanie dostawy z art. 17 po id faktury zakupu: ta sama funkcja co `rejestr-vat dostawa-art17-anuluj`
    i okno. Potwierdzenie `ANULUJ DOSTAWĘ ART17 <id>` sprawdza trasa przed zapisem."""
    return _wycofaj_zakup_poza_ksef_strona(
        request,
        token_operacji=token_operacji,
        faktura_id=faktura_id,
        data_storna=data_storna,
        powod=powod,
        potwierdzenie=potwierdzenie,
        potwierdzam_inny_rok=potwierdzam_inny_rok,
        slowo_potwierdzenia="ANULUJ DOSTAWĘ ART17",
        tytul="Wycofanie dostawy z art. 17",
        kontekst_opis="wycofanie dostawy art. 17",
        rodzaj=polecenia.RODZAJ_DOSTAWA_ART17,
    )


@router.post("/faktury-zakup/import-uslug/wycofaj")
def wycofaj_import_uslug(
    request: Request,
    token_operacji: str = Form(""),
    faktura_id: str = Form(""),
    data_storna: str = Form(""),
    powod: str = Form(""),
    potwierdzenie: str = Form(""),
    potwierdzam_inny_rok: str = Form(""),
) -> Response:
    """Wycofanie importu usług spoza KSeF po id faktury zakupu: ta sama funkcja co `rejestr-vat import-uslug-anuluj`
    i okno. Potwierdzenie `ANULUJ IMPORT USŁUG <id>` sprawdza trasa przed zapisem."""
    return _wycofaj_zakup_poza_ksef_strona(
        request,
        token_operacji=token_operacji,
        faktura_id=faktura_id,
        data_storna=data_storna,
        powod=powod,
        potwierdzenie=potwierdzenie,
        potwierdzam_inny_rok=potwierdzam_inny_rok,
        slowo_potwierdzenia="ANULUJ IMPORT USŁUG",
        tytul="Wycofanie importu usług",
        kontekst_opis="wycofanie importu usług",
        rodzaj=polecenia.RODZAJ_IMPORT_USLUG,
    )


def _wycofaj_zakup_poza_ksef_strona(
    request: Request,
    *,
    token_operacji: str,
    faktura_id: str,
    data_storna: str,
    powod: str,
    potwierdzenie: str,
    potwierdzam_inny_rok: str,
    slowo_potwierdzenia: str,
    tytul: str,
    kontekst_opis: str,
    rodzaj: str,
) -> Response:
    """Wspólna trasa wycofania zakupu spoza KSeF: ta sama usługa co CLI i okno. Cofnięcia nie ma, więc trasa wymaga
    potwierdzenia `<slowo> <id>` przed zapisem. `potwierdzam_inny_rok` to zaznaczenie "storno wpada w inny rok niż
    zakup"; bez niego usługa odmawia."""
    id_faktury = _id_faktury_zakupu(faktura_id)
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, f"{slowo_potwierdzenia} {id_faktury}")

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.wycofaj_zakup_poza_ksef(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: {kontekst_opis} faktury {id_faktury}"),
                faktura_zakupu_id=id_faktury,
                data_storna=data_storna,
                powod=powod,
                rodzaj=rodzaj,
                potwierdzam_inny_rok=potwierdzam_inny_rok.strip() == "tak",
            )
            return {"wynik": komunikat}

        # Odmowy wycofania padają przed pierwszym zapisem (jedna transakcja), więc zwalniają token.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "wycofaj_zakup_poza_ksef",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, tytul, wynik, stan)


@router.get("/faktury-zakup/wylaczenia-otwarte")
def lista_wylaczen_otwartych(request: Request) -> Response:
    """Wyłączenia z art. 13 ust. 4 bez powrotu i bez ustania: ta sama funkcja co `rejestr-vat wylaczenie otwarte`
    i okno. Tekst idzie przez `escape`, bo opis towaru wpisuje człowiek."""
    with otworz(request, EKRAN) as kon:
        tekst = polecenia.otwarte_wylaczenia(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: otwarte wyłączenia")
        )
    return Response(content=f"<pre>{escape(tekst)}</pre>", media_type="text/html")


@router.post("/faktury-zakup/wylaczenie/powrot")
def powrot_wylaczenia(
    request: Request,
    token_operacji: str = Form(""),
    dowod: str = Form(""),
    data: str = Form(""),
) -> Response:
    """Dzień powrotu towaru z wyłączenia z art. 13 ust. 4: ta sama funkcja co `rejestr-vat wylaczenie powrot`
    i okno (`klienci.polecenia.zamknij_wylaczenie`)."""
    with otworz(request, EKRAN) as kon:
        numer = dowod.strip()

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.zamknij_wylaczenie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: powrót z wyłączenia {numer}"),
                dowod=numer,
                na_dzien=data.strip(),
            )
            return {"wynik": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "zamknij_wylaczenie", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Powrót towaru z wyłączenia", wynik, stan)


@router.post("/faktury-zakup/wylaczenie/ustanie")
def ustanie_wylaczenia(
    request: Request,
    token_operacji: str = Form(""),
    dowod: str = Form(""),
    data: str = Form(""),
    nr_vat_ue: str = Form(""),
) -> Response:
    """Ustanie warunków wyłączenia z art. 13 ust. 4 (WDT z obowiązkiem w dniu ustania): ta sama funkcja co
    `rejestr-vat wylaczenie ustanie` i okno (`klienci.polecenia.ustanie_wylaczenia`)."""
    with otworz(request, EKRAN) as kon:
        numer = dowod.strip()

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.ustanie_wylaczenia(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: ustanie wyłączenia {numer}"),
                dowod=numer,
                na_dzien=data.strip(),
                nr_vat_ue=nr_vat_ue.strip(),
            )
            return {"wynik": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "ustanie_wylaczenia", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Ustanie wyłączenia (WDT)", wynik, stan)


@router.post("/faktury-zakup/call-off/anuluj")
def anuluj_call_off(
    request: Request,
    token_operacji: str = Form(""),
    call_off_id: str = Form(""),
    powod: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Anulowanie wysyłki call-off bez żywych przejęć, powrotów i WDT: ta sama funkcja co
    `rejestr-vat call-off anuluj`. Wymaga potwierdzenia `ANULUJ WYSYŁKA <numer>`."""
    numer = _id_call_off(call_off_id)
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, f"ANULUJ WYSYŁKA {numer}")

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.anuluj_call_off(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: anulowanie call-off {numer}"),
                call_off_id=numer,
                powod=powod,
            )
            return {"wynik": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "anuluj_call_off", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Anulowanie wysyłki call-off", wynik, stan)


@router.post("/faktury-zakup/call-off/anuluj-zdarzenie")
def anuluj_zdarzenie_call_off(
    request: Request,
    token_operacji: str = Form(""),
    zdarzenie_id: str = Form(""),
    powod: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Anulowanie przejęcia albo powrotu z wysyłki call-off: ta sama funkcja co
    `rejestr-vat call-off anuluj-zdarzenie`. Wymaga potwierdzenia `ANULUJ ZDARZENIE <numer>`."""
    numer = _id_zdarzenia_call_off(zdarzenie_id)
    with otworz(request, EKRAN) as kon:
        sprawdz_potwierdzenie(potwierdzenie, f"ANULUJ ZDARZENIE {numer}")

        def wykonaj() -> dict[str, Any]:
            komunikat = polecenia.anuluj_zdarzenie_call_off(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: anulowanie zdarzenia call-off {numer}"),
                zdarzenie_id=numer,
                powod=powod,
            )
            return {"wynik": komunikat}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "anuluj_zdarzenie_call_off", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Anulowanie zdarzenia call-off", wynik, stan)


@router.post("/faktury-zakup/przemieszczenie")
def dodaj_przemieszczenie(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    data: str = Form(""),
    kraj: str = Form(""),
    wartosc: str = Form(""),
    nr_vat_ue: str = Form(""),
    stawka: str = Form(""),
    odliczenie: str = Form(""),
    proporcja: str = Form(""),
    punkt: str = Form(""),
    data_powrotu: str = Form(""),
    opis: str = Form(""),
    ilosc: str = Form(""),
) -> Response:
    """Przemieszczenie własnego towaru bez faktury (art. 11 ust. 1, art. 13 ust. 3 i 4): ta sama
    funkcja co `rejestr-vat przemieszczenie` i okno (reguła 4). Pusty wybór zostaje pusty, a usługa
    odmawia zamiast zgadywać (reguła 5)."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zapisz_przemieszczenie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: przemieszczenie {rodzaj.strip()}"),
                rodzaj=rodzaj.strip(),
                data=data.strip(),
                kraj=kraj.strip(),
                wartosc=wartosc,
                nr_vat_ue=nr_vat_ue.strip(),
                stawka=stawka.strip(),
                odliczenie=odliczenie.strip(),
                proporcja=proporcja.strip(),
                punkt=punkt.strip(),
                data_powrotu=data_powrotu.strip(),
                opis=opis.strip(),
                ilosc=ilosc.strip(),
            )
            return {"wynik": wynik.opis}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "przemieszczenie", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Przemieszczenie towaru (VAT bez faktury)", wynik, stan)


@router.post("/faktury-zakup/call-off")
def dodaj_call_off(
    request: Request,
    token_operacji: str = Form(""),
    nazwa_nabywcy: str = Form(""),
    nr_vat_nabywcy: str = Form(""),
    nr_vat_wlasny: str = Form(""),
    data_wysylki: str = Form(""),
    data_wprowadzenia: str = Form(""),
    wartosc: str = Form(""),
    adres_magazynu: str = Form(""),
    opis: str = Form(""),
    ilosc: str = Form(""),
) -> Response:
    """Wysyłka do magazynu call-off z Polski (art. 13h): ta sama funkcja co `rejestr-vat call-off dodaj`."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            id_wysylki, uwaga = polecenia.zapisz_call_off(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: call-off dodaj"),
                nazwa_nabywcy=nazwa_nabywcy,
                nr_vat_nabywcy=nr_vat_nabywcy.strip(),
                nr_vat_wlasny=nr_vat_wlasny.strip(),
                data_wysylki=data_wysylki.strip(),
                data_wprowadzenia=data_wprowadzenia.strip(),
                wartosc=wartosc,
                adres_magazynu=adres_magazynu.strip(),
                opis=opis.strip(),
                ilosc=ilosc.strip(),
            )
            tekst = f"Zapisano wysyłkę call-off id={id_wysylki}."
            return {"wynik": tekst if uwaga is None else f"{tekst} {uwaga}"}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "call_off_dodaj", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Magazyn call-off (wysyłka)", wynik, stan)


@router.post("/faktury-zakup/call-off/przejecie")
def przejecie_call_off(
    request: Request,
    token_operacji: str = Form(""),
    call_off_id: str = Form(""),
    data: str = Form(""),
    wartosc: str = Form(""),
) -> Response:
    """Nabywca przejął towar z magazynu call-off, całość albo część: ta sama funkcja co `rejestr-vat call-off przejecie`."""
    numer = _id_call_off(call_off_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            zdarzenie = polecenia.przejecie_call_off(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: call-off przejecie"),
                call_off_id=numer,
                data=data.strip(),
                wartosc=wartosc.strip(),
            )
            return {
                "wynik": f"Zapisano przejęcie wysyłki call-off id={numer}, numer zdarzenia {zdarzenie} (do anulowania)."
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust, "call_off_przejecie", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Magazyn call-off (przejęcie)", wynik, stan)


@router.post("/faktury-zakup/call-off/powrot")
def powrot_call_off(
    request: Request,
    token_operacji: str = Form(""),
    call_off_id: str = Form(""),
    data: str = Form(""),
    wartosc: str = Form(""),
) -> Response:
    """Towar (cały albo częściowo) wrócił do Polski i jest w ewidencji (art. 13l ust. 2): ta sama funkcja co
    `rejestr-vat call-off powrot`."""
    numer = _id_call_off(call_off_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            zdarzenie, uwaga = polecenia.powrot_call_off(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: call-off powrot"),
                call_off_id=numer,
                data=data.strip(),
                wartosc=wartosc.strip(),
            )
            tekst = (
                f"Zapisano powrót towaru z wysyłki call-off id={numer}: bez WDT, numer zdarzenia {zdarzenie} "
                "(do anulowania)."
            )
            return {"wynik": tekst if uwaga is None else f"{tekst} {uwaga}"}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "call_off_powrot", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Magazyn call-off (powrót)", wynik, stan)


@router.post("/faktury-zakup/call-off/ustanie")
def ustanie_call_off(
    request: Request,
    token_operacji: str = Form(""),
    call_off_id: str = Form(""),
    data: str = Form(""),
    powod: str = Form(""),
    wartosc: str = Form(""),
    nr_vat_wlasny: str = Form(""),
) -> Response:
    """Warunki call-off przestały być spełnione przed terminem dla całego albo części towaru (art. 13k):
    ta sama funkcja co `rejestr-vat call-off ustanie`."""
    numer = _id_call_off(call_off_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            _id_przem, dowod, uwaga = polecenia.ustanie_call_off(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: call-off ustanie"),
                call_off_id=numer,
                data=data.strip(),
                powod=powod.strip(),
                wartosc=wartosc.strip(),
                nr_vat_wlasny=nr_vat_wlasny.strip(),
            )
            tekst = f"Ustanie warunków wysyłki call-off id={numer}: WDT z art. 13 ust. 3 jako {dowod}."
            return {"wynik": tekst if uwaga is None else f"{tekst} {uwaga}"}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "call_off_ustanie", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Magazyn call-off (ustanie warunków)", wynik, stan)


@router.post("/faktury-zakup/call-off/rozlicz")
def rozlicz_call_off(
    request: Request,
    token_operacji: str = Form(""),
    call_off_id: str = Form(""),
    na_dzien: str = Form(""),
    nr_vat_wlasny: str = Form(""),
) -> Response:
    """Rozliczenie wysyłki po terminie: WDT z art. 13 ust. 3 (art. 13l). Ta sama funkcja co
    `rejestr-vat call-off rozlicz`."""
    numer = _id_call_off(call_off_id)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            _id_przem, dowod, uwaga = polecenia.rozlicz_call_off(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: call-off rozlicz"),
                call_off_id=numer,
                na_dzien=na_dzien.strip(),
                nr_vat_wlasny=nr_vat_wlasny.strip(),
            )
            tekst = f"Rozliczono wysyłkę call-off id={numer}: WDT z art. 13 ust. 3 jako {dowod}."
            return {"wynik": tekst if uwaga is None else f"{tekst} {uwaga}"}

        wynik, stan = operacje.jednorazowo(
            kon.ust, "call_off_rozlicz", token_operacji, wykonaj, odmowa_zwalnia_token=True, skrot_danych=request.state.skrot_danych
        )
    return odpowiedz_operacji(request, "Magazyn call-off (rozliczenie)", wynik, stan)


def _id_faktury_zakupu(tekst: str) -> int:
    napis = tekst.strip()
    if not napis.isdigit():
        raise HTTPException(status_code=400, detail="Podaj id faktury zakupu z zapisu dostawy (liczba).")
    return int(napis)


def _id_call_off(tekst: str) -> int:
    napis = tekst.strip()
    if not napis.isdigit():
        raise HTTPException(status_code=400, detail="Podaj numer wysyłki call-off (liczbę).")
    return int(napis)


def _id_zdarzenia_call_off(tekst: str) -> int:
    napis = tekst.strip()
    if not napis.isdigit():
        raise HTTPException(status_code=400, detail="Podaj numer zdarzenia call-off (liczbę).")
    return int(napis)


@router.get("/faktury-zakup/{faktura_id}")
def szczegoly(request: Request, faktura_id: int) -> Response:
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(request.query_params.get("rok"), kon.rok_biezacy) if request.query_params.get("rok") else None
        w = _wiersz_faktury(kon, faktura_id, rok)
        widok = {
            "id": str(w.id),
            "numer": w.numer_faktury,
            "nr_ksef": w.nr_ksef,
            "sprzedawca": tekst(w.sprzedawca_nazwa),
            "nip": tekst(w.sprzedawca_nip),
            "data": w.data_wystawienia,
            "netto": kwota(w.netto),
            "vat": kwota(w.vat),
            "brutto": kwota(w.brutto),
            "status": w.status_opis,
            "mozna_zaksiegowac": w.mozna_zaksiegowac,
            "pominieta": w.pominieta,
            "ma_xml": w.zrodlo != "poza_ksef",
            # Pominąć wolno tylko fakturę niezaksięgowaną (reguła z okna);
            # cofnąć zawsze, gdy pominięcie istnieje. Usługa i tak odmówi.
            "mozna_pominac": w.mozna_pominac,
            "mozna_reprezentacja": (not w.pominieta) and w.status_ksiegowania == "niezaksiegowana",
            "reprezentacja": any(
                z.faktura_zakupu_id == faktura_id and z.reprezentacja
                for z in polecenia.zakupy_do_ksiegowania(kon.cfg, kon.conn)
            ),
            "miesiac": w.data_wystawienia[:7],
            "waluta": w.waluta,
            # Kurs potrzebny w walucie obcej, gdy brakuje kursu PIT albo kursu VAT (ta sama reguła co okno).
            "bez_kursu": w.potrzebuje_kursu,
            # Zapisany kurs w walucie, który wolno jeszcze poprawić ręcznie (ta sama reguła co usługa).
            "kurs_do_poprawy": w.kurs_do_poprawy,
            # Ręczny wpis zapisuje kurs PIT; gdy ten jest, zostaje tylko pobranie z NBP.
            "tylko_nbp": w.kurs_nbp is not None,
            "kurs_nbp": w.kurs_nbp or "",
        }
        ksiegi_handlowe = dostepny(TOR_KSIEGI_HANDLOWE, kon.cfg)
        kpir = dostepny(TOR_KPIR, kon.cfg)
        # Podpowiedź reguły to czysty odczyt: formularz księgowania startuje
        # z wartościami reguły, decyzja i tak należy do użytkownika (reguła
        # nigdy nie księguje sama).
        regula = (
            polecenia.pobierz_podpowiedz_reguly_zakupu(
                kon.cfg, kon.conn, w.sprzedawca_nip, kontekst=kon.kontekst("faktury zakupu: podpowiedź reguły")
            )
            if kpir and w.mozna_zaksiegowac
            else None
        )
    return strona_ekranu(
        request,
        kon,
        "faktury/zakup_szczegoly.html",
        {
            "f": widok,
            "rok": str(rok or w.data_wystawienia[:4]),
            "tor_kpir": kpir,
            "tor_ksiegi": ksiegi_handlowe,
            "limity_samochodu": limity_samochodu_wybor(kon.teraz.date(), ksiegi_handlowe, dopisek_przed_2026=False),
            "kolumny_kosztu": KOLUMNY_KOSZTU,
            "odliczenia": ODLICZENIA,
            "przyczyny_korekty": PRZYCZYNY_KOREKTY,
            "regula": None
            if regula is None
            else {
                "kolumna": regula.kolumna_kosztu,
                "odliczenie": regula.prawo_do_odliczenia,
                "proporcja": str(regula.proporcja) if regula.proporcja is not None else "",
                "srodek_trwaly": "tak" if regula.srodek_trwaly else "nie",
                "podstawa": regula.podstawa_czesciowego or "",
                "nip": regula.sprzedawca_nip,
            },
            "token_zaksieguj": operacje.nowy_token(),
            "token_zadekretuj": operacje.nowy_token(),
            "token_pomin": operacje.nowy_token(),
            "token_reprezentacja": operacje.nowy_token(),
            "token_cofnij": operacje.nowy_token(),
            "token_zaplata_kasowa": operacje.nowy_token(),
            "token_podziel_korekte": operacje.nowy_token(),
            "token_kurs": operacje.nowy_token(),
            "token_kurs_nbp": operacje.nowy_token(),
        },
    )


@router.get("/faktury-zakup/{faktura_id}/xml")
def pobierz_xml(request: Request, faktura_id: int) -> Response:
    with otworz(request, EKRAN) as kon:
        w = _wiersz_faktury(kon, faktura_id)
        if w.zrodlo == "poza_ksef":
            raise HTTPException(status_code=404, detail="Faktura spoza KSeF nie ma pliku XML.")
        return odpowiedz_plikiem(Path(w.sciezka_xml), korzenie=dozwolone_korzenie(kon.cfg))


def _proporcja(odliczenie: str | None, napis: str) -> Any:
    """`None` poza odliczeniem częściowym, inaczej `Decimal` z
    `core.kwoty.parsuj_proporcje_ulamek` (ułamek 0-1); zły napis to 400 zanim token
    zostanie zużyty, żeby dało się poprawić pole."""
    if odliczenie != "czesciowe":
        return None
    try:
        return parsuj_proporcje_ulamek(napis)
    except NieprawidloweDaneError as blad:
        raise HTTPException(status_code=400, detail=f"Proporcja odliczenia: {blad}") from blad


def _zaliczki(napis: str) -> tuple[int, ...]:
    """Id zaliczek do rozliczenia z pola formularza; zły zapis to 400, zanim token zostanie zużyty."""
    try:
        return parsuj_liste_id(napis)
    except NieprawidloweDaneError as blad:
        raise HTTPException(status_code=400, detail=f"Zaliczki do rozliczenia: {blad}") from blad


def _odliczenie(napis: str) -> str:
    wartosc = napis.strip()
    if wartosc not in _KODY_ODLICZEN:
        raise HTTPException(status_code=400, detail="Wybierz prawo do odliczenia VAT (pełne, częściowe albo brak).")
    return wartosc


def _odmowa_formularza(request: Request, tytul: str, powod: str) -> Response:
    """Zły zapis pola RR odrzuca się przed `operacje.jednorazowo`, więc token zostaje wolny i poprawka
    z tej samej strony się uda. Powód idzie fragmentem ze statusem 400, bo cel formularza pokazuje
    odmowy (wstawia go `ui.js`), a surowy JSON z `detail` by tam nie był czytelny."""
    return odpowiedz_operacji(request, tytul, {"blad": powod}, "wykonano")


def _tak_nie(napis: str, pole: str) -> bool:
    wartosc = napis.strip()
    if wartosc not in ("tak", "nie"):
        raise HTTPException(status_code=400, detail=f"Pole „{pole}”: wybierz tak albo nie.")
    return wartosc == "tak"


def _wymagaj_toru(kon: Any, tor: str, co: str) -> None:
    if not dostepny(tor, kon.cfg):
        raise HTTPException(status_code=404, detail=f"{co} nie istnieje dla księgi tego podmiotu.")


def _leasing_samochodu(wartosc: str, kategoria: str, czesc: str) -> tuple[Any, str | None, Any]:
    """Pola limitu z art. 23 ust. 1 pkt 47a. Wszystkie trzy albo żadne, jak w CLI i oknie."""
    pola = (wartosc.strip(), kategoria.strip(), czesc.strip())
    if not any(pola):
        return None, None, None
    if not all(pola):
        raise HTTPException(
            status_code=400,
            detail="Limit leasingu samochodu wymaga wartości samochodu, kategorii i części objętej limitem.",
        )
    try:
        return parsuj_kwote(pola[0]), pola[1], parsuj_kwote(pola[2])
    except NieprawidloweDaneError as blad:
        raise HTTPException(status_code=400, detail=f"Limit leasingu samochodu: {blad}") from blad


def _samochod_zakupu(rodzaj: str, wartosc_ubezpieczenia: str) -> tuple[str | None, Any]:
    """Rodzaj zakupu samochodu z art. 23 ust. 1 pkt 46, 46a i 47 oraz wartość do ubezpieczenia, jak w CLI i oknie.
    Pusty rodzaj i pusta wartość to brak limitu; resztę odrzuca usługa."""
    rodzaj_tekst = rodzaj.strip() or None
    wartosc = wartosc_ubezpieczenia.strip()
    if rodzaj_tekst is None and not wartosc:
        return None, None
    try:
        return rodzaj_tekst, parsuj_kwote(wartosc) if wartosc else None
    except NieprawidloweDaneError as blad:
        raise HTTPException(status_code=400, detail=f"Wartość samochodu do ubezpieczenia: {blad}") from blad


def _data_formularza(napis: str, pole: str) -> date:
    """Data wymagana z formularza RRRR-MM-DD. Brak albo zły zapis to 400, bez domyślnej daty:
    program nie zgaduje dnia nabycia ani zapłaty."""
    try:
        return date.fromisoformat(napis.strip())
    except ValueError as blad:
        raise HTTPException(status_code=400, detail=f"{pole}: podaj datę w zapisie RRRR-MM-DD.") from blad


def _opis_zaksiegowania(wynik: Any) -> str:
    if wynik.wpis_id is None and wynik.rejestr_vat_id is None and wynik.opis_kosztu is None:
        return "Sprzedawca testowy (api-test) — faktura NIE została zaksięgowana."
    if wynik.wpis_id is None and wynik.rejestr_vat_id is None:
        return f"Zaksięgowano korektę bez wpisu KPiR i bez wiersza rejestru VAT. {wynik.opis_kosztu}"
    if wynik.wpis_id is None:
        # Korekta tylko VAT zmienia okres odliczenia, więc zdanie o złożonym JPK idzie na stronę tak samo jak przy wpisie.
        zdanie = f"Zaksięgowano korektę tylko w VAT: rejestr VAT id={wynik.rejestr_vat_id}, bez wpisu KPiR. {wynik.opis_kosztu}"
        if wynik.informacja is not None:
            zdanie += f" {wynik.informacja}"
        return zdanie
    zdanie = f"Zaksięgowano jako kpir_wpis id={wynik.wpis_id}."
    if wynik.rejestr_vat_id is not None:
        zdanie += f" Zasilono rejestr VAT (zakup): id={wynik.rejestr_vat_id}."
    if wynik.informacja is not None:
        zdanie += f" {wynik.informacja}"
    if wynik.propozycja_reguly is not None:
        zdanie += f" {zdanie_propozycji(wynik.propozycja_reguly)}"
    return f"{zdanie} {wynik.opis_kosztu}"



def _podstawa(prawo: str, napis: str) -> str | None:
    """Źródło proporcji tylko przy `czesciowe`. Brak albo obca wartość to odmowa przed zapisem: program nie zgaduje."""
    if prawo != "czesciowe":
        return None
    kod = napis.strip()
    if kod not in polecenia.OPISY_ZRODEL_PROPORCJI:
        raise HTTPException(
            status_code=400,
            detail="Wybierz źródło proporcji: " + ", ".join(polecenia.OPISY_ZRODEL_PROPORCJI) + ".",
        )
    return kod


@router.post("/faktury-zakup/{faktura_id}/zaksieguj")
def zaksieguj(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    miesiac: str = Form(""),
    kolumna_kosztu: str = Form(""),
    odliczenie: str = Form(""),
    proporcja: str = Form(""),
    podstawa_czesciowego: str = Form(""),
    srodek_trwaly: str = Form(""),
    oryginal_spoza_programu: str = Form(""),
    leasing_wartosc_samochodu: str = Form(""),
    leasing_kategoria: str = Form(""),
    leasing_czesc_objeta_limitem: str = Form(""),
    samochod_rodzaj: str = Form(""),
    samochod_wartosc_ubezpieczenia: str = Form(""),
    przyczyna_korekty: str = Form(""),
) -> Response:
    okres = okres_z_napisu(miesiac, "")
    if not okres:
        raise HTTPException(status_code=400, detail="Podaj miesiąc księgi (RRRR-MM).")
    kolumna = kolumna_kosztu.strip()
    if kolumna not in _KODY_KOLUMN:
        raise HTTPException(status_code=400, detail="Wybierz kolumnę kosztu księgi (12–15).")
    prawo = _odliczenie(odliczenie)
    ulamek = _proporcja(prawo, proporcja)
    zrodlo = _podstawa(prawo, podstawa_czesciowego)
    trwaly = _tak_nie(srodek_trwaly, "środek trwały")
    spoza = oryginal_spoza_programu.strip()
    if spoza not in ("", "tak", "nie"):
        raise HTTPException(status_code=400, detail="Pole „oryginał spoza programu”: wybierz tak albo nie.")
    leasing = _leasing_samochodu(leasing_wartosc_samochodu, leasing_kategoria, leasing_czesc_objeta_limitem)
    samochod = _samochod_zakupu(samochod_rodzaj, samochod_wartosc_ubezpieczenia)
    przyczyna = przyczyna_korekty.strip() or None
    if przyczyna is not None and przyczyna not in _KODY_PRZYCZYN_KOREKTY:
        raise HTTPException(status_code=400, detail="Wybierz przyczynę korekty z listy albo „nie dotyczy”.")
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Księgowanie do KPiR")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zaksieguj_fakture_zakupu(
                kon.cfg,
                kon.conn,
                faktura_id,
                kontekst=kon.kontekst(f"strona: zaksięgowanie faktury zakupu id {faktura_id} w {okres}"),
                miesiac=okres,
                kolumna_kosztu=kolumna,
                odliczenie=prawo,  # type: ignore[arg-type]
                proporcja=ulamek,
                podstawa_czesciowego=zrodlo,  # type: ignore[arg-type]
                srodek_trwaly=trwaly,
                oryginal_spoza_programu=spoza == "tak",
                leasing_wartosc_samochodu=leasing[0],
                leasing_kategoria=leasing[1],
                leasing_czesc_objeta_limitem=leasing[2],
                samochod_rodzaj=samochod[0],
                samochod_wartosc_ubezpieczenia=samochod[1],
                przyczyna_korekty=przyczyna,
            )
            return {"wynik": _opis_zaksiegowania(wynik)}

        # Odmowa przed zatwierdzeniem księgowania zwalnia token, więc poprawka idzie tym samym formularzem. Odmowa
        # eksportu po zatwierdzeniu wychodzi jako `BazaError`, a ten nie zwalnia tokenu: wpis w KPiR nie zostaje
        # zaksięgowany drugi raz.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "zakup_zaksieguj",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Zaksięgowanie faktury zakupu", wynik, stan)


def _rr_faktury(kon: KontekstEkranu, rok: int) -> list[dict[str, Any]]:
    """Faktury VAT RR roku do tabeli. Każdy wiersz ma token zapłaty, a wydruk PDF tokenu nie ma: liczy się z bieżącego
    stanu, więc po zapłacie pokazuje zapłatę. Tytuł przelewu i odliczenie idą z usługi, jak w CLI `rr lista`."""
    faktury = polecenia.lista_faktur_rr(
        kon.cfg, kon.conn, kontekst=kon.kontekst("strona: faktury VAT RR"), rok=rok
    )
    return [
        {
            "id": faktura.id,
            "numer": faktura.numer,
            "data_wystawienia": faktura.data_wystawienia,
            "rolnik_nazwa": faktura.rolnik_nazwa,
            "wartosc_netto": faktura.wartosc_netto,
            "kwota_zwrotu": faktura.kwota_zwrotu,
            "wartosc_brutto": faktura.wartosc_brutto,
            "data_zaplaty": faktura.data_zaplaty,
            "ma_prawo_odliczenia": faktura.ma_prawo_odliczenia,
            "powod_odliczenia": faktura.powod_odliczenia,
            "tytul_przelewu_podpowiedz": faktura.tytul_przelewu_podpowiedz,
            "rodzaj": faktura.rodzaj,
            "numer_korygowanej": faktura.numer_korygowanej,
            "do_rozliczenia": faktura.do_rozliczenia,
            "data_przeplywu": faktura.data_przeplywu,
            "token_zaplac": operacje.nowy_token(),
            "token_korekta": operacje.nowy_token(),
            "token_cofnij": operacje.nowy_token(),
            "token_rozlicz": operacje.nowy_token(),
        }
        for faktura in faktury
    ]


def _rr_rolnicy(kon: KontekstEkranu) -> list[dict[str, Any]]:
    """Rolnicy do wyboru w formularzu wystawienia: ta sama lista co okno."""
    rolnicy = polecenia.lista_rolnikow_rr(kon.cfg, kon.conn, kontekst=kon.kontekst("strona: rolnicy VAT RR"))
    return [{"id": rolnik.id, "etykieta": etykieta_rolnika(rolnik)} for rolnik in rolnicy]


@router.post("/faktury-zakup/rr/pdf")
def rr_pdf(request: Request, faktura_rr_id: str = Form("")) -> Response:
    """Wydruk faktury VAT RR do `20_BIEZACE/<rok>/vat-rr/` i pobranie pliku. Ta sama usluga co CLI `rr pdf`.
    Bez tokenu operacji: powtórka z zapisanym wynikiem oddawałaby plik sprzed zapłaty. Wydruk jest odczytem,
    który nadpisuje ten sam plik, więc ponowne wygenerowanie nie zmienia skutku w bazie."""
    try:
        numer_rr = int(faktura_rr_id)
    except ValueError as blad:
        raise HTTPException(status_code=400, detail="Podaj numer faktury VAT RR.") from blad
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Faktury VAT RR")

        def wykonaj() -> dict[str, str]:
            sciezka = polecenia.pdf_faktury_rr(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: wydruk faktury VAT RR id {numer_rr}"),
                faktura_rr_id=numer_rr,
            )
            return {"plik": str(sciezka)}

        wynik = operacje.wykonaj_bez_tokenu("rr_pdf", wykonaj)
    return odpowiedz_wyniku_pliku(request, wynik, "wykonano", "Wydruk faktury VAT RR", dozwolone_korzenie(kon.cfg))


@router.post("/faktury-zakup/rr/rolnik")
def rr_dodaj_rolnika(
    request: Request,
    token_operacji: str = Form(""),
    nazwa: str = Form(""),
    adres: str = Form(""),
    pesel: str = Form(""),
    nip: str = Form(""),
    rachunek: str = Form(""),
    data_oswiadczenia: str = Form(""),
    wskazany_w_ksef: str = Form(""),
) -> Response:
    """Rolnik ryczałtowy do faktur VAT RR (art. 116 ustawy o VAT). Ta sama usługa co CLI `rr rolnik dodaj`."""
    try:
        data = _data_formularza(data_oswiadczenia, "Data oświadczenia rolnika")
        wskazany = _tak_nie(wskazany_w_ksef, "rolnik wskazał nabywcę w KSeF")
    except HTTPException as blad:
        return _odmowa_formularza(request, "Rolnik VAT RR", str(blad.detail))
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Faktury VAT RR")

        def wykonaj() -> dict[str, Any]:
            rolnik_id = polecenia.dodaj_rolnika_rr(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("strona: rolnik ryczałtowy do faktur VAT RR"),
                nazwa=nazwa,
                adres=adres,
                pesel=pesel or None,
                nip=nip or None,
                rachunek=rachunek or None,
                data_oswiadczenia=data,
                wskazany_w_ksef=wskazany,
            )
            return {"wynik": f"Zapisano rolnika {rolnik_id}: {nazwa}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "rr_rolnik",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Rolnik VAT RR", wynik, stan)


@router.post("/faktury-zakup/rr/rolnik/zmien")
def rr_zmien_rolnika(
    request: Request,
    token_operacji: str = Form(""),
    rolnik_id: str = Form(""),
    adres: str = Form(""),
    rachunek: str = Form(""),
    usun_rachunek: str = Form(""),
    wskazany_w_ksef: str = Form(""),
) -> Response:
    """Zmiana adresu, rachunku i wskazania KSeF rolnika (art. 116 ust. 3i). Ta sama usługa i ta sama reguła rachunku co okno.

    Pusty rachunek zostawia zapisany numer; usunięcie wymaga zaznaczenia `usun_rachunek`."""
    try:
        id_rolnika = int(rolnik_id)
    except ValueError:
        return _odmowa_formularza(request, "Zmiana rolnika VAT RR", "Wybierz rolnika z listy.")
    if usun_rachunek not in ("", "tak"):
        return _odmowa_formularza(request, "Zmiana rolnika VAT RR", "Pole usunięcia rachunku: zaznacz albo zostaw puste.")
    try:
        wskazany = _tak_nie(wskazany_w_ksef, "rolnik wskazał nabywcę w KSeF")
    except HTTPException as blad:
        return _odmowa_formularza(request, "Zmiana rolnika VAT RR", str(blad.detail))
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Faktury VAT RR")

        def wykonaj() -> dict[str, Any]:
            kontekst = kon.kontekst(f"strona: zmiana rolnika VAT RR {id_rolnika}")
            zapisany = next(
                (
                    r.rachunek
                    for r in polecenia.lista_rolnikow_rr(kon.cfg, kon.conn, kontekst=kontekst)
                    if r.id == id_rolnika
                ),
                None,
            )
            polecenia.zmien_rolnika_rr(
                kon.cfg,
                kon.conn,
                kontekst=kontekst,
                rolnik_id=id_rolnika,
                adres=adres,
                rachunek=rachunek_do_zapisu(zapisany, rachunek, usun_rachunek == "tak"),
                wskazany_w_ksef=wskazany,
            )
            return {"wynik": f"Zmieniono rolnika {id_rolnika}: adres, rachunek i wskazanie w KSeF."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "rr_zmien_rolnika",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Zmiana rolnika VAT RR", wynik, stan)


@router.post("/faktury-zakup/rr/wystaw")
def rr_wystaw(
    request: Request,
    token_operacji: str = Form(""),
    rolnik_id: str = Form(""),
    data_nabycia: str = Form(""),
    data_wystawienia: str = Form(""),
    produkt: str = Form(""),
    klasa_jakosc: str = Form(""),
    jednostka: str = Form(""),
    ilosc: str = Form(""),
    cena: str = Form(""),
    zwiazane_z_dostawa: str = Form(""),
    dostawa_ciagla: str = Form(""),
) -> Response:
    """Wystawienie faktury VAT RR poza KSeF; koszt netto księguje się w KPiR w miesiącu wystawienia. Ta sama usługa co CLI `rr wystaw`."""
    try:
        nabycie = _data_formularza(data_nabycia, "Dzień nabycia")
        wystawienie = _data_formularza(data_wystawienia, "Data wystawienia")
        zwiazane = _tak_nie(zwiazane_z_dostawa, "nabycie związane z dostawą")
        ciagla = _tak_nie(dostawa_ciagla, "dostawa ciągła dłuższa niż miesiąc")
    except HTTPException as blad:
        return _odmowa_formularza(request, "Wystawienie faktury VAT RR", str(blad.detail))
    try:
        rolnik = int(rolnik_id)
    except ValueError:
        return _odmowa_formularza(request, "Wystawienie faktury VAT RR", "Podaj numer rolnika z listy.")
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Faktury VAT RR")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.wystaw_fakture_rr(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: wystawienie faktury VAT RR, rolnik {rolnik}"),
                rolnik_id=rolnik,
                data_nabycia=nabycie,
                data_wystawienia=wystawienie,
                produkt=produkt,
                klasa_jakosc=klasa_jakosc,
                jednostka=jednostka,
                ilosc=ilosc,
                cena=cena,
                zwiazane_z_dostawa=zwiazane,
                dostawa_ciagla=ciagla,
            )
            return {"wynik": f"Wystawiono fakturę VAT RR {wynik.numer} (id {wynik.id})."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "rr_wystaw",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Wystawienie faktury VAT RR", wynik, stan)


@router.post("/faktury-zakup/rr/zaplac")
def rr_zaplac(
    request: Request,
    token_operacji: str = Form(""),
    faktura_rr_id: str = Form(""),
    data_zaplaty: str = Form(""),
    forma: str = Form(""),
    rachunek: str = Form(""),
    tytul_przelewu: str = Form(""),
    dokument_zaplaty: str = Form(""),
) -> Response:
    """Zapłata faktury VAT RR: rejestr VAT zakupu i, gdy zwrot nie wchodzi do odliczenia, zwrot w KPiR.
    Ta sama usługa co CLI `rr zaplac`."""
    try:
        dzien = _data_formularza(data_zaplaty, "Dzień zapłaty")
    except HTTPException as blad:
        return _odmowa_formularza(request, "Zapłata faktury VAT RR", str(blad.detail))
    try:
        numer_rr = int(faktura_rr_id)
    except ValueError:
        return _odmowa_formularza(request, "Zapłata faktury VAT RR", "Podaj numer faktury VAT RR.")
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Zapłata faktury VAT RR")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zaplac_fakture_rr(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zapłata faktury VAT RR id {numer_rr}"),
                faktura_rr_id=numer_rr,
                data_zaplaty=dzien,
                forma=forma,
                rachunek=rachunek or None,
                tytul_przelewu=tytul_przelewu or None,
                dokument_zaplaty=dokument_zaplaty or None,
            )
            prawo = (
                f"Prawo do odliczenia: tak, w okresie {wynik.okres_vat}."
                if wynik.ma_prawo_odliczenia
                else "Prawo do odliczenia: nie."
            )
            zwrot_w_kpir = (
                f"Zwrot {wynik.zwrot_w_kpir} zł w KPiR." if wynik.zwrot_w_kpir is not None else "Bez wpisu zwrotu w KPiR."
            )
            return {"wynik": f"Zapłacono fakturę VAT RR {wynik.numer}. {prawo} Powód: {wynik.powod}. {zwrot_w_kpir}"}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "rr_zaplac",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Zapłata faktury VAT RR", wynik, stan)


@router.post("/faktury-zakup/rr/korekta")
def rr_korekta(
    request: Request,
    token_operacji: str = Form(""),
    faktura_rr_id: str = Form(""),
    data_korekty: str = Form(""),
    ilosc: str = Form(""),
    cena: str = Form(""),
    oczywista_omylka: str = Form(""),
    przyczyna: str = Form(""),
) -> Response:
    """Faktura VAT RR KOREKTA do faktury pierwotnej. Wybór oczywistej omyłki jest wymagany, bo od niego zależy miesiąc
    w KPiR. Ta sama usługa co CLI `rr korekta`."""
    try:
        dzien = _data_formularza(data_korekty, "Dzień wystawienia korekty")
    except HTTPException as blad:
        return _odmowa_formularza(request, "Korekta faktury VAT RR", str(blad.detail))
    try:
        numer_rr = int(faktura_rr_id)
    except ValueError:
        return _odmowa_formularza(request, "Korekta faktury VAT RR", "Podaj numer faktury VAT RR.")
    omylka = {"tak": True, "nie": False}.get(oczywista_omylka)
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Korekta faktury VAT RR")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.skoryguj_fakture_rr(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: korekta faktury VAT RR id {numer_rr}"),
                faktura_rr_id=numer_rr,
                data_wystawienia_korekty=dzien,
                ilosc=ilosc,
                cena=cena,
                oczywista_omylka=omylka,
                przyczyna=przyczyna or None,
            )
            rozliczenie = (
                " Faktura zapłacona z odliczeniem: różnica zwrotu czeka na rozliczenie." if wynik.do_rozliczenia else ""
            )
            return {
                "wynik": (
                    f"Wystawiono fakturę VAT RR KOREKTA {wynik.numer}: netto {wynik.netto_przed} zł → {wynik.netto_po} zł, "
                    f"zwrot {wynik.zwrot_przed} zł → {wynik.zwrot_po} zł.{rozliczenie}"
                )
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "rr_korekta",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Korekta faktury VAT RR", wynik, stan)


@router.post("/faktury-zakup/rr/cofnij-zaplate")
def rr_cofnij_zaplate(request: Request, token_operacji: str = Form(""), faktura_rr_id: str = Form("")) -> Response:
    """Cofnięcie błędnie zapisanej zapłaty faktury VAT RR. Ta sama usługa co CLI `rr cofnij-zaplate`."""
    try:
        numer_rr = int(faktura_rr_id)
    except ValueError:
        return _odmowa_formularza(request, "Cofnięcie zapłaty faktury VAT RR", "Podaj numer faktury VAT RR.")
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Cofnięcie zapłaty faktury VAT RR")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.cofnij_zaplate_rr(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: cofnięcie zapłaty faktury VAT RR id {numer_rr}"),
                faktura_rr_id=numer_rr,
            )
            storno = (
                f"storno zwrotu w KPiR, wpis {wynik.storno_kpir_wpis_id}."
                if wynik.storno_kpir_wpis_id is not None
                else "zwrot nie był w koszcie KPiR."
            )
            return {"wynik": f"Cofnięto zapłatę faktury VAT RR {wynik.numer}: {storno}"}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "rr_cofnij_zaplate",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Cofnięcie zapłaty faktury VAT RR", wynik, stan)


@router.post("/faktury-zakup/rr/rozlicz-korekte")
def rr_rozlicz_korekte(
    request: Request,
    token_operacji: str = Form(""),
    korekta_rr_id: str = Form(""),
    data_przeplywu: str = Form(""),
    rachunek: str = Form(""),
    tytul_przelewu: str = Form(""),
    dokument_zaplaty: str = Form(""),
    dokument_ma_numer_korekty: str = Form(""),
) -> Response:
    """Zwrot albo dopłata różnicy zryczałtowanego zwrotu z korekty po zapłacie. Ta sama usługa co CLI `rr rozlicz-korekte`."""
    try:
        dzien = _data_formularza(data_przeplywu, "Dzień zwrotu albo dopłaty")
    except HTTPException as blad:
        return _odmowa_formularza(request, "Rozliczenie korekty VAT RR", str(blad.detail))
    try:
        numer_korekty = int(korekta_rr_id)
    except ValueError:
        return _odmowa_formularza(request, "Rozliczenie korekty VAT RR", "Podaj numer korekty VAT RR.")
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Rozliczenie korekty VAT RR")

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.rozlicz_korekte_rr(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: rozliczenie korekty VAT RR id {numer_korekty}"),
                korekta_id=numer_korekty,
                data_przeplywu=dzien,
                rachunek=rachunek or None,
                tytul_przelewu=tytul_przelewu or None,
                dokument_zaplaty=dokument_zaplaty or None,
                dokument_ma_numer_korekty=dokument_ma_numer_korekty == "tak",
            )
            if not wynik.ma_prawo_odliczenia:
                skutek = "bez odliczenia, koszt w KPiR."
            elif wynik.rejestr_zakup_id is None:
                skutek = "korekty po zapłacie znoszą się nawzajem, bez wiersza rejestru."
            else:
                skutek = f"odliczenie w okresie {wynik.okres_vat}."
            tekst = f"Rozliczono korektę VAT RR {wynik.numer} ({wynik.rodzaj}): {skutek}"
            if wynik.korekta_jpk is not None:
                tekst += f" {wynik.korekta_jpk}"
            return {"wynik": tekst}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "rr_rozlicz_korekte",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Rozliczenie korekty VAT RR", wynik, stan)


@router.post("/faktury-zakup/{faktura_id}/zadekretuj")
def zadekretuj(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    konto_kosztu: str = Form(""),
    konto_zaliczek: str = Form(""),
    zaliczki: str = Form(""),
    nie_rozlicza_zaliczek: str = Form(""),
    w_biezacym_okresie: str = Form(""),
    termin: str = Form(""),
    odliczenie: str = Form(""),
    proporcja: str = Form(""),
    podstawa_czesciowego: str = Form(""),
    srodek_trwaly: str = Form(""),
) -> Response:
    """Dekretacja zlecana workerowi (rodzaj `faktura_zakup_zadekretuj`): kurs NBP dnia operacji idzie przez
    sieć, a proces web jej nie ma. Trasa sprawdza pola formularza, reszta (kurs, dekret, rejestr VAT)
    dzieje się w zadaniu, a fragment pokazuje jego stan.

    Konto kosztu i konto zaliczek są wzajemnie zależne od rodzaju faktury (ZAL bierze konto zaliczek,
    zwykła faktura konto kosztu, końcowa z zaliczkami oba), więc trasa zostawia wybór usłudze: wysyła tylko
    pola niepuste, a brak konta odmawia usługa przed dekretem."""
    konto = konto_kosztu.strip()
    konto_zal = konto_zaliczek.strip()
    if not konto and not konto_zal and not zaliczki.strip():
        raise HTTPException(
            status_code=400,
            detail="Podaj konto kosztu (zwykła faktura) albo konto zaliczek (faktura zaliczkowa ZAL).",
        )
    if not termin.strip():
        raise HTTPException(status_code=400, detail="Podaj termin płatności — dekret zakłada rozrachunek z dostawcą.")
    termin_iso = data_iso(termin, "termin płatności")
    prawo = _odliczenie(odliczenie)
    _proporcja(prawo, proporcja)  # zły zapis odmawia tutaj, zanim token zostanie zużyty
    zrodlo = _podstawa(prawo, podstawa_czesciowego)
    trwaly = _tak_nie(srodek_trwaly, "środek trwały")
    zaliczki_ids = _zaliczki(zaliczki)
    token = operacje.sprawdz_token(token_operacji)
    parametry: dict[str, Any] = {
        "faktura_zakupu_id": faktura_id,
        "termin": termin_iso,
        "odliczenie": prawo,
        "srodek_trwaly": trwaly,
    }
    if konto:
        parametry["konto_kosztu"] = konto
    if konto_zal:
        parametry["konto_zaliczek"] = konto_zal
    if zaliczki_ids:
        parametry["zaliczki"] = list(zaliczki_ids)
    if nie_rozlicza_zaliczek.strip() == "tak":
        parametry["nie_rozlicza_zaliczek"] = True
    if w_biezacym_okresie.strip() == "tak":
        parametry["w_biezacym_okresie"] = True
    if prawo == "czesciowe":
        parametry["proporcja"] = proporcja.strip()
        parametry["podstawa_czesciowego"] = zrodlo
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KSIEGI_HANDLOWE, "Dekretacja")
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "faktura_zakup_zadekretuj",
                parametry,
                kontekst=kon.kontekst(f"strona: zadekretowanie faktury zakupu id {faktura_id}"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)


@router.post("/faktury-zakup/{faktura_id}/pomin")
def pomin(
    request: Request, faktura_id: int, token_operacji: str = Form(""), powod: str = Form("")
) -> Response:
    powod = powod.strip()
    if not powod:
        raise HTTPException(status_code=400, detail="Podaj powód — pusty powód nie pozwala zapisać decyzji.")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.pomin_fakture_zakupu(
                kon.cfg,
                kon.conn,
                faktura_id,
                kontekst=kon.kontekst(f"strona: pominięcie faktury zakupu id {faktura_id}"),
                powod=powod,
            )
            return {"wynik": f"Faktura zakupu id {faktura_id} pominięta. Powód zapisany w dzienniku zdarzeń."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "zakup_pomin",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Pominięcie faktury zakupu", wynik, stan)


@router.post("/faktury-zakup/{faktura_id}/cofnij-pominiecie")
def cofnij_pominiecie(request: Request, faktura_id: int, token_operacji: str = Form("")) -> Response:
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.cofnij_pominiecie_faktury_zakupu(
                kon.cfg,
                kon.conn,
                faktura_id,
                kontekst=kon.kontekst(f"strona: cofnięcie pominięcia faktury zakupu id {faktura_id}"),
            )
            return {"wynik": f"Pominięcie faktury zakupu id {faktura_id} cofnięte — faktura wraca do księgowania."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "zakup_cofnij_pominiecie",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Cofnięcie pominięcia", wynik, stan)


@router.post("/faktury-zakup/{faktura_id}/reprezentacja")
def reprezentacja(
    request: Request, faktura_id: int, token_operacji: str = Form(""), cofnij: str = Form("")
) -> Response:
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.oznacz_zakup_jako_reprezentacje(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: reprezentacja, faktura zakupu id {faktura_id}"),
                faktura_zakupu_id=faktura_id,
                reprezentacja=cofnij != "1",
            )
            if cofnij == "1":
                return {"wynik": f"Faktura zakupu id {faktura_id}: cofnięto oznaczenie reprezentacji."}
            return {"wynik": f"Faktura zakupu id {faktura_id} oznaczona jako reprezentacja. Koszt w KPiR wyniesie zero."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "zakup_reprezentacja",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Oznaczenie reprezentacji", wynik, stan)


@router.post("/faktury-zakup/{faktura_id}/zaplata-kasowa")
def zaplata_kasowa(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    data_zaplaty: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    """Zapłata spoza wyciągu za zakup na metodzie kasowej nabywcy (art. 86 ust. 10e ustawy o VAT): ta sama
    funkcja co `podatki vat-kasowy zaplata-zakup` i okno (reguła 4). Pusty albo zły dzień to odmowa usługi."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.zaplac_zakup_kasowo(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zapłata za zakup na metodzie kasowej, id {faktura_id}"),
                faktura_zakupu_id=faktura_id,
                data_zaplaty=dzien_z_formularza(data_zaplaty, "Dzień zapłaty"),
                kwota=kwota,
            )
            return {"wynik": f"Zapisano zapłatę spoza wyciągu za zakup id {faktura_id}. Dowód: wpis w dzienniku zdarzeń."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "zakup_zaplata_kasowa",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Zapłata na metodzie kasowej", wynik, stan)


@router.post("/faktury-zakup/{faktura_id}/podzial-korekty")
def podzial_korekty(
    request: Request,
    faktura_id: int,
    token_operacji: str = Form(""),
    czesci: str = Form(""),
) -> Response:
    """Podział zbiorczej korekty zakupu między faktury pierwotne: ta sama funkcja co `podatki vat-kasowy
    podziel-korekte` i okno (reguła 4). Strona nie liczy kwot; części idą tekstem do usługi, która je sprawdza."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.podziel_korekte_zakupu_kasowo(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: podział korekty zakupu id {faktura_id}"),
                korekta_id=faktura_id,
                czesci=czesci,
            )
            return {"wynik": f"Zapisano podział korekty id {faktura_id}. Dowód: wpis w dzienniku zdarzeń."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "zakup_podzial_korekty",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_operacji(request, "Podział korekty zakupu", wynik, stan)


# --- Reguły księgowania zakupu według NIP sprzedawcy (migracja 0061) ---
#
# Reguła podpowiada przy księgowaniu i nigdy nie księguje sama: zapis
# reguły, usunięcie i odrzucenie propozycji to decyzje użytkownika,
# wpisy trafiają do dziennika zdarzeń. Propozycje powstają dopiero, gdy
# config ma `[kpir] prog_reguly_zakupu`; bez progu lista jest pusta.


def _proporcja_reguly(odliczenie: str, napis: str) -> Any:
    """`None` poza odliczeniem częściowym, inaczej `Decimal` z
    `core.kwoty.parsuj_proporcje_ulamek` — ta sama droga co przy księgowaniu."""
    if odliczenie != "czesciowe":
        return None
    try:
        return parsuj_proporcje_ulamek(napis)
    except NieprawidloweDaneError as blad:
        raise HTTPException(status_code=400, detail=f"Proporcja odliczenia: {blad}") from blad


@router.post("/faktury-zakup/regula-dodaj")
def dodaj_regule(
    request: Request,
    token_operacji: str = Form(""),
    nip: str = Form(""),
    kolumna_kosztu: str = Form(""),
    odliczenie: str = Form(""),
    proporcja: str = Form(""),
    podstawa_czesciowego: str = Form(""),
    srodek_trwaly: str = Form(""),
) -> Response:
    """Zapis reguły księgowania (ręcznie albo z propozycji — formularz z
    propozycji przesyła te same pola wypełnione treścią propozycji).
    Walidacja NIP, kolumny, odliczenia i proporcji idzie z
    `kpir.reguly.wstaw_regule`."""
    nip_cyfry = nip.strip()
    kolumna = kolumna_kosztu.strip()
    if kolumna not in _KODY_KOLUMN:
        raise HTTPException(status_code=400, detail="Wybierz kolumnę kosztu księgi (12–15).")
    prawo = _odliczenie(odliczenie)
    ulamek = _proporcja_reguly(prawo, proporcja)
    zrodlo = _podstawa(prawo, podstawa_czesciowego)
    trwaly = _tak_nie(srodek_trwaly, "środek trwały")
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Reguły księgowania zakupu")

        def wykonaj() -> dict[str, str]:
            regula_id = polecenia.dodaj_regule_zakupu(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zapis reguły księgowania zakupu dla NIP {nip_cyfry}"),
                sprzedawca_nip=nip_cyfry,
                kolumna_kosztu=kolumna,
                prawo_do_odliczenia=prawo,
                proporcja=ulamek,
                podstawa_czesciowego=zrodlo,
                srodek_trwaly=trwaly,
            )
            return {"tekst": f"Reguła #{regula_id} zapisana — podpowie przy księgowaniu faktur NIP {nip_cyfry}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"zakup_regula_dodaj:{nip_cyfry}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Zapis reguły księgowania zakupu", wynik, stan)


@router.post("/faktury-zakup/regula-usun")
def usun_regule(
    request: Request,
    token_operacji: str = Form(""),
    regula_id: str = Form(""),
) -> Response:
    """Usunięcie reguły księgowania (jak CLI `kpir reguly-zakupu usun`);
    nieznane id to odmowa `kpir.regula_nieznana`."""
    if not regula_id.strip().isdigit():
        raise HTTPException(status_code=400, detail="Zły identyfikator reguły.")
    identyfikator = int(regula_id)
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Reguły księgowania zakupu")

        def wykonaj() -> dict[str, str]:
            polecenia.usun_regule_zakupu(
                kon.cfg,
                kon.conn,
                identyfikator,
                kontekst=kon.kontekst(f"strona: usunięcie reguły księgowania zakupu #{identyfikator}"),
            )
            return {"tekst": f"Reguła #{identyfikator} usunięta — księgowanie tego sprzedawcy wraca bez podpowiedzi."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"zakup_regula_usun:{identyfikator}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Usunięcie reguły księgowania zakupu", wynik, stan)


@router.post("/faktury-zakup/propozycja-odrzuc")
def odrzuc_propozycje(
    request: Request,
    token_operacji: str = Form(""),
    nip: str = Form(""),
) -> Response:
    """Odrzucenie propozycji reguły (jak CLI `kpir reguly-zakupu odrzuc`):
    ta sama propozycja nie wróci, dopóki decyzje księgowania wyglądają
    tak samo."""
    nip_cyfry = nip.strip()
    with otworz(request, EKRAN) as kon:
        _wymagaj_toru(kon, TOR_KPIR, "Reguły księgowania zakupu")

        def wykonaj() -> dict[str, str]:
            polecenia.odrzuc_propozycje_reguly(
                kon.cfg,
                kon.conn,
                nip_cyfry,
                kontekst=kon.kontekst(f"strona: odrzucenie propozycji reguły dla NIP {nip_cyfry}"),
            )
            return {"tekst": f"Propozycja reguły dla NIP {nip_cyfry} odrzucona — nie wróci, dopóki decyzje wyglądają tak samo."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"zakup_propozycja_odrzuc:{nip_cyfry}",
            token_operacji,
            wykonaj,
            odmowa_zwalnia_token=True,
            skrot_danych=request.state.skrot_danych,
        )
    return odpowiedz_wyniku(request, "Odrzucenie propozycji reguły", wynik, stan)
