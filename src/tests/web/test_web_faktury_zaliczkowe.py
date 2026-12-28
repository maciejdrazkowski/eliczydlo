"""Ekran „Faktura zaliczkowa i rozliczeniowa” (ZAL i ROZ) na stronie: zlecenie przez kolejkę.

Skutek mierzony w bazie po POST: wiersz `kolejka_zadan` z rodzajem `faktura_zaliczkowa` i stanem
`oczekuje` (numer rezerwuje dopiero worker), zero wierszy `faktura_sprzedazy`. Ta sama droga dla
KPiR (`jdg`) i spółki (`sp_zoo`): ekran jest `TOR_OBA`, jak faktury sprzedaży.

MUTACJA-DOWOD: zamiana `"faktura_zaliczkowa"` na inny rodzaj w `trasy/faktury_zaliczkowe.py`
→ czerwony `test_zal_zleca_zadanie_jeden_raz_na_token`.
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest

from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.worker import petla
from tests.conftest import kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.web.dane_faktur import TOKEN, liczba, wiersze
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.test_web_faktury_sprzedaz_offline import _biala_lista

DWA_TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
JDG = pytest.mark.parametrize("forma_prawna", ["jdg"])
NIP = "1111111111"


def _srodowisko_na_stronie(html: str) -> str:
    """Środowisko KSeF z paska/podpowiedzi strony (TEST albo PROD), tak jak kreator FV."""
    dopasowanie = re.search(r"WYSLIJ (TEST|PROD) NIP-NABYWCY", html)
    assert dopasowanie, "strona zaliczki nie pokazuje frazy potwierdzenia wysyłki"
    return dopasowanie.group(1)


def _formularz_zal(csrf: str, **zmiany: str) -> dict[str, str]:
    dane = {
        "csrf": csrf,
        "token_operacji": TOKEN,
        "rodzaj": "ZAL",
        "rok": "2026",
        "nabywca_nip": "1111111111",
        "nabywca_nazwa": "Nabywca Testowy",
        "nabywca_adres_l1": "ul. Nabywcy 5",
        "nabywca_adres_l2": "00-002 Testowo",
        "sprzedawca_adres_l1": "ul. Testowa 1",
        "sprzedawca_adres_l2": "00-001 Testowo",
        "miejsce": "Warszawa",
        "data_wystawienia": "2026-08-25",
        "tryb_vat": "vat",
        "jst": "nie",
        "gv": "nie",
        "pozycja_nazwa": "Projekt",
        "pozycja_ilosc": "1",
        "pozycja_jm": "szt",
        "pozycja_cena_netto": "3000,00",
        "pozycja_stawka_vat": "23",
        "kwota_zaplaty": "1230,00",
        "stawka_zaliczki": "23",
        "data_otrzymania": "2026-08-25",
        "forma_zaplaty": "rachunek",
        "zaliczki": "",
        "potwierdzenie": f"WYSLIJ TEST {NIP}",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zal_zleca_zadanie_jeden_raz_na_token(klient, csrf_sesji, ustawienia, forma_prawna):
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", gtu="12", tp="tak")

    pierwszy = klient.post("/faktury-zaliczkowe/wystaw", data=dane)
    drugi = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("faktura_zaliczkowa", "oczekuje")]
    parametry = json.loads(zadania[0][2])
    assert parametry["rodzaj"] == "ZAL" and parametry["rok"] == 2026
    assert parametry["kwota_zaplaty"] == "1230,00" and parametry["stawka"] == "23"
    assert parametry["nabywca_nip"] == "1111111111"
    assert (parametry["gtu"], parametry["tp"]) == ("12", True)
    # Niezaznaczone pole idzie jako fałsz, a nie jako napis „nie”.
    assert parametry["pola"]["usluga_budowlana"] is False
    # strona niczego nie wystawiła: numer rezerwuje dopiero worker
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zal_z_zalacznikiem_15_niesie_znacznik_do_zadania(klient, csrf_sesji, ustawienia, forma_prawna):
    """Zaliczka z pozycją z załącznika nr 15 jest wystawiana (art. 108a ust. 1c ustawy o VAT), a P_18A liczy worker z
    kwoty zaliczki. Strona ma więc przekazać znacznik pozycji: bez niego faktura wyszłaby bez podzielonej płatności."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", zalacznik_15="tak")

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 200, odp.text
    ((rodzaj, stan, parametry),) = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert (rodzaj, stan) == ("faktura_zaliczkowa", "oczekuje")
    assert [p["zalacznik_15"] for p in json.loads(parametry)["pozycje"]] == [True]
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zal_data_wystawienia_w_innym_roku_niz_rok_serii_odmawia_przed_kolejka(
    klient, csrf_sesji, ustawienia, forma_prawna
):
    """Data wystawienia 2027-01-02 przy roku serii 2026 odmawia 400 PRZED kolejką. Kontrola roku stoi przed rezerwacją
    numeru w `wystaw`; bez niej odmowa padała dopiero w workerze, już po zleceniu zadania."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", data_wystawienia="2027-01-02")

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 400, odp.text
    assert "innym roku" in odp.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zle_potwierdzenie_nie_zleca_zadania(klient, csrf_sesji, ustawienia, forma_prawna):
    """Bez wpisanej frazy `WYSLIJ <ŚRODOWISKO> <NIP>` odmowa PRZED kolejką i bez zużycia tokenu."""
    odp = klient.post("/faktury-zaliczkowe/wystaw", data=_formularz_zal(csrf_sesji, potwierdzenie="zle"))

    assert odp.status_code >= 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zal_bez_daty_otrzymania_odmawia_przed_kolejka(klient, csrf_sesji, ustawienia, forma_prawna):
    """Pusta data otrzymania zapłaty odmawia PRZED kolejką (400), zanim powstanie zadanie. Pusta data sprzedaży
    nie dostaje daty wystawienia: zapłata bez daty nie ma wtedy czego zastąpić."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji,
        potwierdzenie=f"WYSLIJ {srodowisko} {NIP}",
        data_otrzymania="",
        data_sprzedazy="",
    )

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 400, odp.text
    assert "daty otrzymania" in odp.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zal_z_data_sprzedazy_innej_niz_otrzymania_odmawia_przed_kolejka(
    klient, csrf_sesji, ustawienia, forma_prawna
):
    """P_6 zaliczki to data otrzymania zapłaty. Zapłata 2026-08-20, wystawienie 2026-08-25 i wpisana sprzedaż
    2026-08-25 to sprzeczność: odmowa idzie przed kolejką, więc zadań i faktur nie ma."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji,
        potwierdzenie=f"WYSLIJ {srodowisko} {NIP}",
        data_otrzymania="2026-08-20",
        data_sprzedazy="2026-08-25",
    )

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 400, odp.text
    assert "data sprzedaży to data otrzymania zapłaty (2026-08-20)" in odp.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zal_z_pusta_data_sprzedazy_i_inna_data_otrzymania_przechodzi(klient, csrf_sesji, ustawienia, forma_prawna):
    """C257#6: pusta data sprzedaży ZAL nie odmawia i nie dostaje daty wystawienia. Zapłata 2026-08-20, wystawienie
    2026-08-25: adapter wyprowadzi P_6 z daty otrzymania, więc zlecenie przechodzi. Bez tego testu odmowa
    przy pustym polu wróciłaby niezauważona."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji,
        potwierdzenie=f"WYSLIJ {srodowisko} {NIP}",
        data_otrzymania="2026-08-20",
        data_sprzedazy="",
    )

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 200, odp.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["pola"]["data_sprzedazy"] == ""
    assert parametry["data_otrzymania"] == "2026-08-20"


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_odmowa_formularza_nie_zuzywa_tokenu(klient, csrf_sesji, ustawienia, forma_prawna):
    """Odmowa danych wraca 400 bez zużycia tokenu: poprawiony formularz wysyła się tym samym tokenem i powstaje
    jedno zadanie. Kwota 1 230,00 zł brutto przy 23 % to 1 000,00 zł netto i 230,00 zł VAT."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    zla = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", data_otrzymania="")
    assert klient.post("/faktury-zaliczkowe/wystaw", data=zla).status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0

    poprawiona = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", data_otrzymania="2026-08-25")
    odp = klient.post("/faktury-zaliczkowe/wystaw", data=poprawiona)

    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(rodzaj, stan) for rodzaj, stan, _ in zadania] == [("faktura_zaliczkowa", "oczekuje")]
    assert json.loads(zadania[0][2])["kwota_zaplaty"] == "1230,00"
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_blad_po_sprawdzeniu_zostaje_pod_tokenem_i_mowi_skutek(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Błąd, który wychodzi dopiero w workerze (tu atrapa po sprawdzeniu), zostaje pod swoim tokenem. Poprawiony
    formularz tym tokenem dostaje 409 z treścią zadania (stan i powód), a nie gołą informacją o użytym tokenie.
    Program nie wie wtedy, czy numer padł, więc nowego tokenu nie wydaje."""
    from eliczydlo.bledy import FakturyError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    def atrapa(cfg, conn, **kwargs):
        raise FakturyError("atrapa: odmowa po sprawdzeniu, przed numerem")

    monkeypatch.setattr(klienci_polecenia, "wystaw_zaliczke_z_formularza", atrapa)
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}")
    assert klient.post("/faktury-zaliczkowe/wystaw", data=dane).status_code == 200
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "blad", zadanie
    assert "atrapa" in str(zadanie.wynik)

    poprawiona = _formularz_zal(
        csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", pozycja_nazwa="Projekt poprawiony"
    )
    odp = klient.post("/faktury-zaliczkowe/wystaw", data=poprawiona)

    assert odp.status_code == 409, odp.text
    assert "zakończyło się błędem" in odp.text
    assert "atrapa" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@DWA_TORY
def test_formularz_nie_zaznacza_trybu_vat_ani_stawki(klient, csrf_sesji, ustawienia, forma_prawna):
    """Przeglądarka wysyła to, co zaznaczone w HTML: bez wyboru nie ma ani trybu VAT, ani stawki 23 %."""
    html = klient.get("/faktury-zaliczkowe").text

    tryb = re.search(r'<select id="tryb_vat"[^>]*>(.*?)</select>', html, re.S)
    assert tryb is not None, "strona nie pokazuje listy Tryb VAT"
    assert re.search(r'<select id="tryb_vat"[^>]* required', html), "Tryb VAT nie jest wymagany"
    assert re.match(r'\s*<option value="" selected>', tryb.group(1)), "pierwsza opcja Trybu VAT nie jest pusta"

    stawka = re.search(r'<input[^>]*name="pozycja_stawka_vat"[^>]*>', html)
    assert stawka is not None, "strona nie pokazuje pola Stawka VAT"
    assert 'value=""' in stawka.group(0), "pole Stawka VAT ma wpisaną wartość"


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_brak_pola_trybu_vat_nie_dostaje_wartosci_z_gory(klient, csrf_sesji, ustawienia, forma_prawna):
    """Strona nie wpisuje „vat” za użytkownika: pusty wybór przychodzi jako pusty tryb i odmawia przed kolejką
    (400, bez zadania), więc nie ma czego zgadywać."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", tryb_vat="")

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 400, odp.text
    assert "tryb VAT" in odp.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_rozliczenie_w_spolce_wymaga_terminu_przed_kolejka(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """ROZ w spółce otwiera rozrachunek z odbiorcą, więc pusty termin odmawia 400 przed kolejką i nie zużywa tokenu.
    Ten sam formularz z terminem i tym samym tokenem zleca jedno zadanie."""
    kontekst = kontekst_testowy("księgi spółki")
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31)
    )
    uslugi_ksiegi.zasiej_plan_kont(baza_ksiegowa, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1))
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00")
    numer = wiersze(ustawienia, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zaliczka,))[0][0]
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji, rodzaj="ROZ", potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", zaliczki=numer, termin=""
    )

    bez_terminu = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert bez_terminu.status_code == 400, bez_terminu.text
    assert "terminu płatności nie podano" in bez_terminu.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0

    odp = klient.post("/faktury-zaliczkowe/wystaw", data={**dane, "termin": "2026-09-08"})

    assert odp.status_code == 200, odp.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert (parametry["rodzaj"], parametry["zaliczki"], parametry["termin"]) == ("ROZ", numer, "2026-09-08")


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@JDG
def test_rozliczenie_z_pustym_terminem_dochodzi_do_kolejki(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """ROZ z pustym polem terminu (opcjonalnym poza spółką) zleca zadanie, a nie odmawia napisem
    „ma mieć typ str, a ma ''”. Pusty termin nie trafia do zadania, więc adapter czyta go jako brak.
    Zaliczka jest prawdziwa: numer nieistniejącej odmawia przed kolejką (`844e04dbf`)."""
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00")
    numer = wiersze(ustawienia, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zaliczka,))[0][0]
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji,
        rodzaj="ROZ",
        potwierdzenie=f"WYSLIJ {srodowisko} {NIP}",
        zaliczki=numer,
        termin="",
    )

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("faktura_zaliczkowa", "oczekuje")]
    parametry = json.loads(zadania[0][2])
    assert parametry["rodzaj"] == "ROZ" and parametry["zaliczki"] == numer
    assert "termin" not in parametry


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_brak_odpowiedzi_na_jst_nie_dostaje_wartosci_z_gory(klient, csrf_sesji, ustawienia, forma_prawna):
    """Pusty wybór JST nie dostaje wartości z góry: odmowa 400 przed kolejką, bez zadania i bez faktury."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", jst="")

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 400, odp.text
    assert "czy faktura dotyczy jednostki podrzędnej JST" in odp.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_brak_stawki_pozycji_nie_dostaje_wartosci_z_gory(klient, csrf_sesji, ustawienia, forma_prawna):
    """Serwer nie dokłada stawki 23 %, gdy pola brakuje: odmowa idzie przed kolejką (400), bez zadania."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}")
    del dane["pozycja_stawka_vat"]

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 400, odp.text
    assert odp.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_nip_z_myslnikami_w_polu_jest_zgodny_z_fraza_bez_myslnikow(klient, csrf_sesji, ustawienia, forma_prawna):
    """C249#4: etykieta każe pisać NIP bez myślników. Fraza budowana z pola z myślnikami nie zgadzała się z
    tym, co człowiek wpisze, więc zlecenie było odrzucane. Po normalizacji frazy wpisany NIP bez myślników wystarcza."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji, nabywca_nip="111-111-11-11", potwierdzenie=f"WYSLIJ {srodowisko} 1111111111"
    )

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 200, odp.text
    assert len(wiersze(ustawienia, "SELECT id FROM kolejka_zadan")) == 1


def _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, *, zaplata: str, nabywca_nip: str = NIP) -> int:
    """ZAL offline na zamówienie 1 000,00 zł netto, czyli 1 230,00 zł brutto. Tor jak w programie: u JDG wpis KPiR,
    w spółce dekret (okres i plan kont zakłada test)."""
    spolka = ksiegi_dokumenty.prowadzi_ksiegi_handlowe(ustawienia.cfg)
    # Domyślny rachunek jest tylko jeden (unikalny indeks `uq_rachunek_bankowy_domyslny`), więc drugie wywołanie
    # w tej samej bazie go nie wstawia.
    if baza_ksiegowa.execute("SELECT 1 FROM rachunek_bankowy WHERE domyslny = 1").fetchone() is None:
        wstaw_rachunek_wlasny_domyslny(baza_ksiegowa)
    if not spolka and not kpir_model.czy_remanent_istnieje(baza_ksiegowa, 2026, "poczatkowy"):
        kpir_model.zapisz_remanent_poczatkowy(
            baza_ksiegowa, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
        )

    def dane(numer: str) -> DaneFaktury:
        return DaneFaktury(
            jst=False, gv=False,
            numer=numer,
            data_wystawienia=date(2026, 8, 25),
            data_sprzedazy=date(2026, 8, 25),
            miejsce_wystawienia="Warszawa",
            sprzedawca=Podmiot(
                nip="1122003017", nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"
            ),
            nabywca=Podmiot(nip=nabywca_nip, nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
            tryb_vat="vat",
            pozycje=(
                PozycjaFaktury(
                    nazwa="Projekt", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"
                ),
            ),
            zaliczka=DaneZaliczki(kwota_zaplaty=Decimal(zaplata), stawka="23", data_otrzymania=date(2026, 8, 25)),
        )

    with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient_bl:
        if spolka:
            zadekretowana = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
                ustawienia.cfg,
                baza_ksiegowa,
                dane,
                kontekst=kontekst_testowy(),
                rok=2026,
                nabywca_nip=nabywca_nip,
                termin=None,
                tryb="offline",
                offline_przypadek="niedostepnosc",
                http=klient_bl,
                seria="ZAL",
                konta={"srodki_pieniezne": "130"},
            )
            return int(zadekretowana.wystawienie.faktura_id)
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            ustawienia.cfg,
            baza_ksiegowa,
            dane,
            kontekst=kontekst_testowy(),
            rok=2026,
            nabywca_nip=nabywca_nip,
            tryb="offline",
            http=klient_bl,
            seria="ZAL",
        )
    return int(wynik.wystawienie.faktura_id)


@pokrywa_mutacje("zaksieguj_wykonanie_zaliczki")
@JDG
def test_roz_bez_terminu_u_jdg_zleca_zadanie_bez_pola_termin(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """C249#2: termin płatności dotyczy tylko spółki. Pusty termin u JDG nie trafia do zadania. Zaliczka jest
    prawdziwa (ZAL offline 1 230,00 zł brutto), bo numer nieistniejącej odmawia już przed kolejką."""
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00")
    numer = wiersze(ustawienia, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zaliczka,))[0][0]
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", rodzaj="ROZ", zaliczki=numer, termin=""
    )

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(rodzaj, stan) for rodzaj, stan, _ in zadania] == [("faktura_zaliczkowa", "oczekuje")]
    assert "termin" not in json.loads(zadania[0][2])


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zal_stawka_8_przy_pozycji_23_odmawia_przed_kolejka(klient, csrf_sesji, ustawienia, forma_prawna):
    """Zaliczka 8 % przy pozycji 23 % to odmowa danych: 400 przed kolejką, bez zadania. Ta sama zaliczka w stawce
    23 % z tym samym tokenem wystawia jedno zadanie. Przy 23 % 1 230,00 zł brutto to 1 000,00 zł netto i 230,00 zł
    VAT (1 230,00 × 23 / 123 = 230,00)."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    zla = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", stawka_zaliczki="8")

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=zla)

    assert odp.status_code == 400, odp.text
    assert odp.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0

    poprawiona = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}")
    assert klient.post("/faktury-zaliczkowe/wystaw", data=poprawiona).status_code == 200
    assert [rodzaj for (rodzaj,) in wiersze(ustawienia, "SELECT rodzaj FROM kolejka_zadan")] == ["faktura_zaliczkowa"]


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zal_nabywca_z_listy_pracodawcow_bez_potwierdzenia_9a_odmawia_przed_kolejka(
    klient, csrf_sesji, ustawienia, forma_prawna, monkeypatch
):
    """Art. 9a: nabywca z listy pracodawców nie idzie do kolejki bez potwierdzenia na formularzu, u JDG i w spółce."""
    from eliczydlo.core.config import Konfiguracja

    monkeypatch.setattr(Konfiguracja, "nip_pracodawcow", property(lambda _self: [NIP]))
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}")

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@JDG
def test_zal_nabywca_z_listy_pracodawcow_z_potwierdzeniem_9a_idzie_do_kolejki(
    klient, csrf_sesji, ustawienia, forma_prawna, monkeypatch
):
    from eliczydlo.core.config import Konfiguracja

    monkeypatch.setattr(Konfiguracja, "nip_pracodawcow", property(lambda _self: [NIP]))
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", potwierdzam_9a="tak")

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 200, odp.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["potwierdzono_9a"] is True


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@JDG
def test_roz_zaliczka_innego_nabywcy_odmawia_przed_kolejka(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Zaliczka wystawiona innemu nabywcy (NIP 2222222222) nie pomniejsza faktury rozliczeniowej dla NIP 1111111111:
    400 przed kolejką i zero zadań. ZAL 1 230,00 zł brutto."""
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00", nabywca_nip="2222222222")
    numer = wiersze(ustawienia, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zaliczka,))[0][0]
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", rodzaj="ROZ", zaliczki=numer, termin=""
    )

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 400, odp.text
    assert "innemu nabywcy" in odp.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@JDG
def test_roz_zly_numer_zaliczki_odmawia_przed_kolejka(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Numer zaliczki, której nie ma, odmawia 400 przed kolejką i nie zużywa tokenu. Poprawiony numer tym samym
    tokenem wystawia jedno zadanie. Zaliczka 1 230,00 zł brutto to 1 000,00 zł netto i 230,00 zł VAT."""
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00")
    numer = wiersze(ustawienia, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zaliczka,))[0][0]
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    zla = _formularz_zal(
        csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", rodzaj="ROZ", zaliczki="ZAL/2099/999", termin=""
    )

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=zla)

    assert odp.status_code == 400, odp.text
    assert "nie ma faktury zaliczkowej ZAL/2099/999" in odp.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0

    poprawiona = _formularz_zal(
        csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", rodzaj="ROZ", zaliczki=numer, termin=""
    )
    assert klient.post("/faktury-zaliczkowe/wystaw", data=poprawiona).status_code == 200
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan FROM kolejka_zadan")
    assert zadania == [("faktura_zaliczkowa", "oczekuje")]


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@JDG
def test_roz_z_numerem_zaliczki_i_terminem_zleca_oba_pola(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """R192#3: rozliczenie (ROZ) niesie do zadania listę zaliczek i termin płatności. Zaliczka 1 230,00 zł brutto
    (1 000,00 zł netto i 230,00 zł VAT). Strona, która gubi któreś z tych pól, przechodziła dotąd bez czerwieni."""
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00")
    numer = wiersze(ustawienia, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zaliczka,))[0][0]
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", rodzaj="ROZ", zaliczki=numer, termin="2026-09-04"
    )

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 200, odp.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["rodzaj"] == "ROZ"
    assert parametry["zaliczki"] == numer
    assert parametry["termin"] == "2026-09-04"


@pokrywa_mutacje("wystaw_zaliczke_z_formularza")
@JDG
def test_roz_z_terminem_dociera_do_adaptera_przez_workera(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """R192#3, C249#11: zadanie ROZ wykonuje worker i niesie numer zaliczki oraz termin do adaptera. Adapter jest
    atrapą, która zapisuje argumenty i odmawia, więc bez KSeF; prawdziwe wykonanie kończy się w tym samym miejscu."""
    from eliczydlo.bledy import FakturyError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00")
    numer = wiersze(ustawienia, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zaliczka,))[0][0]
    wywolania: list[dict[str, Any]] = []

    def atrapa(cfg, conn, **kwargs):
        wywolania.append(kwargs)
        raise FakturyError("atrapa: adapter dostał argumenty")

    monkeypatch.setattr(klienci_polecenia, "wystaw_zaliczke_z_formularza", atrapa)
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", rodzaj="ROZ", zaliczki=numer, termin="2026-09-04"
    )
    assert klient.post("/faktury-zaliczkowe/wystaw", data=dane).status_code == 200

    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "blad", zadanie
    assert [(w["rodzaj"], w["zaliczki"], w["termin"]) for w in wywolania] == [("ROZ", numer, "2026-09-04")]


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_usluga_budowlana_zaznaczona_idzie_do_zadania_jako_prawda(klient, csrf_sesji, ustawienia, forma_prawna):
    """C139#11: pole wyboru „tak” dochodzi do zadania jako prawda, a nie jako napis. Bez zaznaczenia jest fałsz
    (`test_zal_zleca_zadanie_jeden_raz_na_token`)."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}", usluga_budowlana="tak")

    assert klient.post("/faktury-zaliczkowe/wystaw", data=dane).status_code == 200
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["pola"]["usluga_budowlana"] is True


@JDG
def test_wykonanie_zamowienia_oplaconego_w_calosci_daje_przychod_w_dniu_wykonania(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00")
    assert f'<option value="{zaliczka}">ZAL/2026/' in klient.get("/faktury-zaliczkowe").text

    odp = klient.post(
        "/faktury-zaliczkowe/wykonanie",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "zaliczka": str(zaliczka), "data_wykonania": "2026-09-10",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "1000.00 zł netto" in odp.text, odp.text
    wpisy = "SELECT miesiac, data_zdarzenia, kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    assert wiersze(ustawienia, wpisy) == [("2026-09", "2026-09-10", "1000.00")]
    assert "Żadna wystawiona zaliczka nie czeka na przychód." in klient.get("/faktury-zaliczkowe").text


@pokrywa_mutacje("cofnij_wykonanie_zaliczki")
@JDG
def test_cofniecie_bez_potwierdzenia_odmawia_przed_zapisem(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Wykonanie zapisane, cofnięcie bez zaznaczonego potwierdzenia: 400 przed tokenem i zapisem, więc w KPiR zostaje
    jeden wpis. Przed poprawką trasa nie istnieje i odpowiedź to 404, nie 400."""
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00")
    klient.post(
        "/faktury-zaliczkowe/wykonanie",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "zaliczka": str(zaliczka), "data_wykonania": "2026-09-10",
        },
    )

    odp = klient.post(
        "/faktury-zaliczkowe/cofnij-wykonanie",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "zaliczka": str(zaliczka), "powod": "pomyłka",
        },
    )

    assert odp.status_code == 400, odp.text
    assert "Potwierdź" in odp.text, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 1


@pokrywa_mutacje("cofnij_wykonanie_zaliczki")
@JDG
def test_cofniecie_z_potwierdzeniem_storniuje_przychod_i_wraca_na_liste(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Wykonanie 10.09.2026, potem cofnięcie z potwierdzeniem: storno 1000,00 zł netto idzie w tym samym miesiącu,
    a zaliczka widnieje na liście z przychodem. Przed poprawką trasy nie ma, więc asercja o statusie pada."""
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00")
    klient.post(
        "/faktury-zaliczkowe/wykonanie",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "zaliczka": str(zaliczka), "data_wykonania": "2026-09-10",
        },
    )
    assert f'value="{zaliczka}"' in klient.get("/faktury-zaliczkowe").text

    odp = klient.post(
        "/faktury-zaliczkowe/cofnij-wykonanie",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "zaliczka": str(zaliczka), "powod": "pomyłka",
            "potwierdzam": "tak",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "Cofnięto wykonanie zaliczki" in odp.text, odp.text
    wpisy = "SELECT miesiac, kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' ORDER BY id"
    assert wiersze(ustawienia, wpisy) == [("2026-09", "1000.00"), ("2026-09", "-1000.00")]


@pokrywa_mutacje("zaksieguj_wykonanie_zaliczki")
@JDG
def test_zaliczka_na_czesc_zamowienia_nie_daje_przychodu_z_wykonania(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="123.00")

    odp = klient.post(
        "/faktury-zaliczkowe/wykonanie",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "zaliczka": str(zaliczka), "data_wykonania": "2026-09-10",
        },
    )

    assert "nie pokryła całości" in odp.text, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0


@pokrywa_mutacje("zaksieguj_wykonanie_zaliczki")
@JDG
def test_odmowa_zestawu_zwalnia_token_i_ten_sam_zestaw_pod_tym_samym_tokenem_sie_zapisuje(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Zaliczka w statusie roboczym odmawia przed zapisem, więc token zostaje zwolniony. Przyczynę usuwa się w bazie
    # między wysyłkami (status wraca do pierwotnego), a ten sam zestaw pod tym samym tokenem ma zapisać przychód
    # dwa razy po 500,00 zł netto, a nie oddać zapamiętaną odmowę.
    pierwsza = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="615.00")
    druga = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="615.00")
    status_drugiej = baza_ksiegowa.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (druga,)).fetchone()[0]
    baza_ksiegowa.execute("UPDATE faktura_sprzedazy SET status = 'robocza' WHERE id = ?", (druga,))
    baza_ksiegowa.commit()
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "zaliczka": [str(pierwsza), str(druga)],
        "data_wykonania": "2026-09-10",
    }

    odmowa = klient.post("/faktury-zaliczkowe/wykonanie", data=dane)

    assert "tylko dla zaliczki wysłanej do KSeF" in odmowa.text, odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0

    baza_ksiegowa.execute("UPDATE faktura_sprzedazy SET status = ? WHERE id = ?", (status_drugiej, druga))
    baza_ksiegowa.commit()

    poprawiona = klient.post("/faktury-zaliczkowe/wykonanie", data=dane)

    assert poprawiona.status_code == 200, poprawiona.text
    assert "1000.00 zł netto" in poprawiona.text, poprawiona.text
    wpisy = (
        "SELECT zrodlo_id, miesiac, kol11_razem_przychod FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_sprzedazy' ORDER BY zrodlo_id"
    )
    assert wiersze(ustawienia, wpisy) == [(pierwsza, "2026-09", "500.00"), (druga, "2026-09", "500.00")]


@pokrywa_mutacje("zaksieguj_wykonanie_zaliczki")
@JDG
def test_zestaw_dwoch_zaliczek_jednego_zamowienia_daje_przychod_razem(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Dwie zaliczki po 615,00 zł brutto na zamówienie 1 230,00 zł brutto, zaznaczone razem na stronie. Każda niesie
    pełne zamówienie, więc jedno polecenie księguje netto każdej (500,00 zł) w dniu wykonania: dwa wpisy KPiR, razem 1000,00 zł."""
    pierwsza = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="615.00")
    druga = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="615.00")
    strona = klient.get("/faktury-zaliczkowe").text
    assert '<select id="wykonanie_zaliczka" name="zaliczka" multiple' in strona
    assert f'<option value="{pierwsza}">' in strona and f'<option value="{druga}">' in strona

    odp = klient.post(
        "/faktury-zaliczkowe/wykonanie",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "zaliczka": [str(pierwsza), str(druga)],
            "data_wykonania": "2026-09-10",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "1000.00 zł netto" in odp.text, odp.text
    wpisy = (
        "SELECT zrodlo_id, miesiac, kol11_razem_przychod FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_sprzedazy' ORDER BY zrodlo_id"
    )
    assert wiersze(ustawienia, wpisy) == [(pierwsza, "2026-09", "500.00"), (druga, "2026-09", "500.00")]


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@JDG
def test_roz_okresowa_na_stronie_niesie_flage_do_zadania(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Znacznik usługi okresowej z formularza strony idzie w `pola` zadania (art. 14 ust. 1e PIT). Pusta data
    sprzedaży odmawia przed kolejką, więc strona nie podstawia daty wystawienia; poprawiony formularz idzie tym
    samym tokenem."""
    zaliczka = _wystaw_zaliczke_offline(baza_ksiegowa, ustawienia, zaplata="1230.00")
    numer = wiersze(ustawienia, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zaliczka,))[0][0]
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji,
        potwierdzenie=f"WYSLIJ {srodowisko} {NIP}",
        rodzaj="ROZ",
        zaliczki=numer,
        usluga_okresowa="tak",
        usluga_art19a_ust3_4="tak",
        okres_od="2026-09-01",
        okres_do="2026-09-30",
    )

    bez_daty = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert bez_daty.status_code == 400, bez_daty.text
    assert "jawnej daty sprzedaży" in bez_daty.json()["detail"]
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0

    odp = klient.post("/faktury-zaliczkowe/wystaw", data={**dane, "data_sprzedazy": "2026-09-30"})

    assert odp.status_code == 200, odp.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["pola"]["usluga_okresowa"] is True
    assert parametry["pola"]["usluga_art19a_ust3_4"] is True
    assert parametry["pola"]["data_sprzedazy"] == "2026-09-30"
