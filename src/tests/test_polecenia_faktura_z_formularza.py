"""Adaptery formularza faktury: `wystaw_fakture_z_formularza` (rodzaj kolejki
`faktura_wystaw`) i `podsumuj_fakture_z_formularza` (ekran potwierdzenia).

Dowód wymagany przez fazę 2: napisy formularza przechodzą przez
`klienci.formularze_faktury`, a potem tą samą drogą co okno
(`wystaw_fakture` → `uslugi.faktury.wystaw_i_zaksieguj`) kończą jako wiersz
w `faktura_sprzedazy`, plik XML zgodny z XSD FA(3), wpis w
`dziennik_zdarzen` i wpis KPiR. Tryb offline nie dotyka KSeF (mock odpowiada
tylko na białą listę, każde inne żądanie wywala test); wysyłka online na
KSeF-test to osobny test `ksef_test` (`tests/web/test_web_ksef_test.py`).

MUTACJA-DOWOD: w `formularze_faktury.przygotuj_dane_z_formularza` zamiana
`pomijaj_puste=True` na `False` → czerwony
`test_pusty_wiersz_formularza_jest_pomijany_a_wiersz_z_cena_bez_nazwy_to_odmowa`;
usunięcie sprawdzenia `nieznane` → czerwony
`test_nieznane_pole_naglowka_to_odmowa_a_numer_nie_jest_rezerwowany`.
Po cofnięciu zielono.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import httpx
import pytest

from eliczydlo.core import db
from eliczydlo.bledy import FakturyError, PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst

from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury.model import podsumuj_pozycje
from eliczydlo.klienci import formularze_faktury, polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.rejestr_vat import model as rv
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

NIP_NABYWCY = "1111111111"

POLA = {
    "data_wystawienia": "2026-08-25",
    "data_sprzedazy": "2026-08-25",
    "miejsce_wystawienia": "Warszawa",
    "sprzedawca_adres_l1": "ul. Testowa 1",
    "sprzedawca_adres_l2": "00-001 Warszawa",
    "nabywca_nazwa": "Gmina Testowa",
    "nabywca_adres_l1": "ul. Urzędowa 5",
    "nabywca_adres_l2": "00-002 Testowo",
    "tryb_vat": "zwolniony_113",
    "usluga_budowlana": False,
    "waluta": "PLN",
    "nabywca_kod_kraju": "PL",
    "nabywca_rodzaj_id": "nip",
    "jst": "nie",
    "gv": "nie",
}
POZYCJE = [
    {"nazwa": "Usługa testowa", "ilosc": "2", "jm": "szt", "cena_netto": "500,00", "stawka_vat": "zw", "zalacznik_15": False}
]

def _klient_bez_sesji_ksef() -> httpx.Client:
    """Mock odpowiadający WYŁĄCZNIE na białą listę VAT; każde inne żądanie
    (sesja KSeF) wywala test — dowód, że tryb offline niczego nie wysyła."""

    def handler(request: httpx.Request) -> httpx.Response:
        if "/api/search/nip/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "result": {
                        "requestId": "MOCK-BL-1",
                        "requestDateTime": "2026-08-25T09:00:00",
                        "subject": {
                            "name": "Gmina Testowa",
                            "statusVat": "Czynny",
                            "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                            "accountNumbers": [],
                        },
                    }
                },
            )
        raise AssertionError(f"Tryb offline nie miał prawa dotknąć KSeF: {request.method} {request.url.path}")

    return httpx.Client(transport=httpx.MockTransport(handler))

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            # Start 1 stycznia = pełny limit roku 240 000 zł (art. 113 ust. 9
            # pomniejsza go dopiero dla startu w trakcie roku); przy 14 lipca
            # zasiew 239 000,00 zł sam przekracza limit proporcjonalny.
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )

def _liczba(conn: sqlite3.Connection, sql: str, *parametry: object) -> int:
    return int(conn.execute(sql, parametry).fetchone()[0])

def _wystaw(cfg, conn, kontekst: Kontekst, **zmiany):
    parametry = {
        "rok": 2026,
        "nabywca_nip": NIP_NABYWCY,
        "srodowisko": "test",
        "pola": POLA,
        "pozycje": POZYCJE,
        "tryb": "offline",
    }
    parametry.update(zmiany)
    with _klient_bez_sesji_ksef() as klient:
        return polecenia.wystaw_fakture_z_formularza(
            cfg, conn, kontekst=kontekst, http=klient, **parametry
        )

def test_wystawienie_z_napisow_zostawia_wiersz_xml_zgodny_z_xsd_dziennik_i_wpis_kpir(cfg, conn):
    wynik = _wystaw(cfg, conn, kontekst_testowy("faktura z formularza"), termin=date(2026, 9, 8))

    wystawienie = wynik.wystawienie
    assert wystawienie.status == "offline" and wystawienie.nr_ksef is None
    wiersz = conn.execute(
        "SELECT numer, status, nabywca_nip, nabywca_nazwa, brutto FROM faktura_sprzedazy WHERE id = ?",
        (wystawienie.faktura_id,),
    ).fetchone()
    assert tuple(wiersz) == (wystawienie.numer, "offline", NIP_NABYWCY, "Gmina Testowa", "1000.00")

    # plik XML na dysku i niezależna walidacja wobec XSD FA(3)
    assert wystawienie.sciezka_xml.is_file()
    walidacja = WalidatorXSD(cfg.sciezka("xsd") / "schemat_FA(3)_v1-0E.xsd").waliduj(wystawienie.sciezka_xml)
    assert walidacja.ok, walidacja.bledy

    # ślad w dzienniku i wpis KPiR (tor KPiR księguje od razu przy wystawieniu)
    assert _liczba(
        conn,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja IN ('faktura_zbudowana', 'faktura_offline')",
    ) == 2
    assert _liczba(conn, "SELECT count(*) FROM kpir_wpis WHERE id = ?", wynik.kpir_wpis_id) == 1

def test_tp_i_gtu_z_kolejki_trafiaja_do_rejestru_vat(cfg, conn):
    wynik = _wystaw(cfg, conn, kontekst_testowy(), gtu="12", tp=True)

    wiersz = conn.execute(
        "SELECT tp, gtu_12, gtu_10 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (wynik.wystawienie.faktura_id,),
    ).fetchone()
    assert tuple(wiersz) == (1, 1, 0)

def test_nieznany_kod_gtu_to_odmowa_zanim_numer_zostanie_zarezerwowany(cfg, conn):
    """Rejestr VAT zasila się dopiero po wysyłce do KSeF — zły kod GTU
    musi odmówić PRZED rezerwacją numeru, nie po przyjęciu faktury."""
    with pytest.raises(formularze_faktury.BladFormularzaFakturyError, match="GTU"):
        _wystaw(cfg, conn, kontekst_testowy(), gtu="12,14")
    assert _liczba(conn, "SELECT count(*) FROM faktura_sprzedazy") == 0

def test_brakujace_pole_naglowka_to_odmowa_a_numer_nie_jest_rezerwowany(cfg, conn):
    pola = {k: v for k, v in POLA.items() if k != "miejsce_wystawienia"}
    with pytest.raises(formularze_faktury.BladFormularzaFakturyError, match="miejsce_wystawienia"):
        _wystaw(cfg, conn, kontekst_testowy(), pola=pola)
    assert _liczba(conn, "SELECT count(*) FROM faktura_sprzedazy") == 0

def test_nieznane_pole_naglowka_to_odmowa_a_numer_nie_jest_rezerwowany(cfg, conn):
    with pytest.raises(formularze_faktury.BladFormularzaFakturyError, match="nieznane"):
        _wystaw(cfg, conn, kontekst_testowy(), pola={**POLA, "sprzedawca_nip": "0000000000"})
    assert _liczba(conn, "SELECT count(*) FROM faktura_sprzedazy") == 0

def test_pusty_wiersz_formularza_jest_pomijany_a_wiersz_z_cena_bez_nazwy_to_odmowa(cfg, conn):
    pusty = {"nazwa": "", "ilosc": "1", "jm": "szt", "cena_netto": "", "stawka_vat": "zw"}
    wynik = _wystaw(cfg, conn, kontekst_testowy(), pozycje=[*POZYCJE, pusty])
    assert _liczba(conn, "SELECT count(*) FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?", wynik.wystawienie.faktura_id) == 1

    z_cena = {"nazwa": "", "ilosc": "1", "jm": "szt", "cena_netto": "10", "stawka_vat": "zw"}
    with pytest.raises(formularze_faktury.BladFormularzaFakturyError, match="nazwa"):
        _wystaw(cfg, conn, kontekst_testowy(), pozycje=[*POZYCJE, z_cena])

def test_stop_9a_przez_adapter_formularza_blokuje_przed_rezerwacja_numeru(cfg, conn):
    cfg.dane_surowe["podatki"]["nip_pracodawcow"] = [NIP_NABYWCY]
    with pytest.raises(PodatkiError):
        _wystaw(cfg, conn, kontekst_testowy())
    assert _liczba(conn, "SELECT count(*) FROM faktura_sprzedazy") == 0
    wynik = _wystaw(cfg, conn, kontekst_testowy(), potwierdzono_9a=True)
    assert wynik.wystawienie.status == "offline"


def test_odmowa_limitu_vat_przed_numerem_w_adapterze_formularza(cfg, conn):
    """Kanał okna i strony: rejestr ma już 239 000,00 zł netto (FV/2026/1 z 5 sierpnia),
    a wystawiana faktura 2 000,00 zł (239 000 + 2 000 = 241 000 > 240 000) to sprzedaż
    zwolniona ponad limit (art. 113 ust. 5): adapter odmawia przed rezerwacją numeru."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/1",
        data="2026-08-05",
        pozycje=(("23", "239000.00", "0.00"),),
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    pozycja_2000 = [{**POZYCJE[0], "ilosc": "1", "cena_netto": "2000,00"}]

    with pytest.raises(FakturyError, match="241000,00 z 240000,00 zł"):
        _wystaw(cfg, conn, kontekst_testowy(), pozycje=pozycja_2000)
    assert _liczba(conn, "SELECT count(*) FROM faktura_sprzedazy") == 1

def test_podsumowanie_to_sumy_z_modelu_a_9a_to_ten_sam_predykat(cfg, conn):
    podsumowanie = polecenia.podsumuj_fakture_z_formularza(
        cfg, conn, kontekst=kontekst_testowy(), nabywca_nip=NIP_NABYWCY, pola=POLA, pozycje=POZYCJE
    )
    oczekiwane = podsumuj_pozycje(
        formularze_faktury.pozycje_z_wierszy(
            [formularze_faktury.WierszPozycji("Usługa testowa", "2", "szt", "500,00", "zw", False)]
        ),
        date.fromisoformat(POLA["data_sprzedazy"]),
        nabywca_podatnik=True,
    )
    assert podsumowanie.brutto == oczekiwane.brutto == Decimal("1000.00")
    assert podsumowanie.mpp_obowiazkowy_opis == oczekiwane.mpp_obowiazkowy_opis
    assert podsumowanie.per_stawka == (("zw", Decimal("1000.00"), Decimal("0.00"), Decimal("1000.00")),)
    assert podsumowanie.ostrzezenie_9a is None
    # bez rezerwacji numeru i bez śladu w bazie
    assert _liczba(conn, "SELECT count(*) FROM faktura_sprzedazy") == 0

    cfg.dane_surowe["podatki"]["nip_pracodawcow"] = [NIP_NABYWCY]
    z_ostrzezeniem = polecenia.podsumuj_fakture_z_formularza(
        cfg, conn, kontekst=kontekst_testowy(), nabywca_nip=NIP_NABYWCY, pola=POLA, pozycje=POZYCJE
    )
    assert z_ostrzezeniem.ostrzezenie_9a and "9a" in z_ostrzezeniem.ostrzezenie_9a

def test_podsumowanie_odmawia_zlego_formularza_zanim_cokolwiek_pojdzie_do_kolejki(cfg, conn):
    with pytest.raises(formularze_faktury.BladFormularzaFakturyError, match="ilość"):
        polecenia.podsumuj_fakture_z_formularza(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            nabywca_nip=NIP_NABYWCY,
            pola=POLA,
            pozycje=[{**POZYCJE[0], "ilosc": "abc"}],
        )


_KURSY_WDT = {
    "kurs_vat": "4,2500",
    "tabela_vat": "164/A/NBP/2026",
    "data_publikacji_vat": "2026-08-24",
    "kurs_pit": "4,2600",
    "tabela_pit": "164/A/NBP/2026",
    "data_publikacji_pit": "2026-08-24",
}
POLA_WDT = {
    **POLA,
    "waluta": "EUR",
    "nabywca_kod_kraju": "DE",
    "nabywca_rodzaj_id": "vat_ue",
    "tryb_vat": "vat",
    "vat_ue_posrednik": "nie",
    **_KURSY_WDT,
}
POZYCJE_WDT = [
    {"nazwa": "Usługa testowa", "ilosc": "2", "jm": "szt", "cena_netto": "500,00", "stawka_vat": "0 WDT", "zalacznik_15": False}
]


def test_wdt_w_eur_z_napisow_zostawia_wiersz_z_dwoma_kursami_i_xsd(cfg, conn):
    wynik = _wystaw(cfg, conn, kontekst_testowy("WDT z formularza"), pola=POLA_WDT, pozycje=POZYCJE_WDT)

    wystawienie = wynik.wystawienie
    assert wystawienie.status == "offline"
    waluta, kraj, rodzaj, tabela, data_kursu, kurs, kurs_pit, netto_pln, brutto = conn.execute(
        "SELECT waluta, nabywca_kod_kraju, nabywca_rodzaj_id, tabela_nbp, data_publikacji_kursu, "
        "kurs_nbp, kurs_pit_nbp, netto_pln_kpir, brutto FROM faktura_sprzedazy WHERE id = ?",
        (wystawienie.faktura_id,),
    ).fetchone()
    assert (waluta, kraj, rodzaj, tabela, data_kursu) == ("EUR", "DE", "vat_ue", "164/A/NBP/2026", "2026-08-24")
    assert Decimal(kurs) == Decimal("4.2500") and Decimal(kurs_pit) == Decimal("4.2600")
    # kwota faktury w walucie; do KPiR idzie przeliczenie kursem z art. 11a PIT: 1000 EUR x 4,2600
    assert Decimal(brutto) == Decimal("1000.00")
    assert Decimal(netto_pln) == Decimal("4260.00")

    # wpis KPiR: kol. 11 to przeliczenie kursem PIT, 1000,00 EUR x 4,2600 = 4260,00 PLN;
    # kurs VAT dałby 4250,00, a kwota w EUR 1000,00
    wpis = conn.execute(
        "SELECT kol11_razem_przychod FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)
    ).fetchone()
    assert wpis is not None, "faktura walutowa nie zostawiła wpisu KPiR"
    assert Decimal(wpis[0]) == Decimal("4260.00")

    walidacja = WalidatorXSD(cfg.sciezka("xsd") / "schemat_FA(3)_v1-0E.xsd").waliduj(wystawienie.sciezka_xml)
    assert walidacja.ok, walidacja.bledy


def test_faktura_w_walucie_bez_kursow_to_odmowa_a_numer_nie_jest_rezerwowany(cfg, conn):
    bez_kursow = {k: v for k, v in POLA_WDT.items() if k not in _KURSY_WDT}
    with pytest.raises(formularze_faktury.BladFormularzaFakturyError, match="dwóch kursów NBP"):
        _wystaw(cfg, conn, kontekst_testowy(), pola=bez_kursow, pozycje=POZYCJE_WDT)
    assert _liczba(conn, "SELECT count(*) FROM faktura_sprzedazy") == 0


def test_nabywca_vat_ue_z_prefiksem_kraju_to_odmowa_a_numer_nie_jest_rezerwowany(cfg, conn):
    with pytest.raises(formularze_faktury.BladFormularzaFakturyError, match="bez prefiksu"):
        _wystaw(cfg, conn, kontekst_testowy(), pola=POLA_WDT, pozycje=POZYCJE_WDT, nabywca_nip="DE123456789")
    assert _liczba(conn, "SELECT count(*) FROM faktura_sprzedazy") == 0


def test_zastepcza_z_formularza_niesie_id_odrzuconej_a_brama_jpk_przepuszcza_okres(cfg, conn):
    """Faktura offline wystawiona z napisów, potem odrzucona przez KSeF (status ustawiony tak, jak robi to dosyłka).
    Zastępcza z formularza zapisuje id odrzuconej w `zastepuje_fakture_id`. Po jej przyjęciu brama JPK za sierpień
    przepuszcza: ręcznie 2 x 500,00 zł netto, stawka zw, brutto 1000,00 zł, data wystawienia 2026-08-25, więc okres
    VAT to 2026-08 i odrzucona nie blokuje."""
    pierwsza = _wystaw(cfg, conn, kontekst_testowy("odrzucona offline"), termin=date(2026, 9, 8))
    odrzucona_id = pierwsza.wystawienie.faktura_id
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = 'test' WHERE id = ?", (odrzucona_id,)
    )
    conn.commit()

    zastepcza = _wystaw(
        cfg,
        conn,
        kontekst_testowy("zastepcza z formularza"),
        termin=date(2026, 9, 8),
        zastepuje_fakture_id=odrzucona_id,
    )

    zastepcza_id = zastepcza.wystawienie.faktura_id
    assert conn.execute(
        "SELECT zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (zastepcza_id,)
    ).fetchone()[0] == odrzucona_id
    conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (zastepcza_id,))
    conn.commit()
    uslugi_jpk._wymagaj_zastapienia_odrzuconych(conn, "2026-08", "2026-08")


def test_lista_odrzuconych_przyjmuje_kontekst_jak_watki_okna(cfg, conn):
    """Oba wątki okna wołają każdą funkcję z `kontekst=`. Adapter bez tego parametru pada TypeError przy każdym
    otwarciu kreatora i ekranu zaliczek. Pusta baza: lista pusta, bez błędu."""
    assert polecenia.pobierz_odrzucone_faktury(cfg, conn, kontekst=kontekst_testowy("lista odrzuconych")) == []
def test_podsumowanie_ostrzega_o_walucie_rachunku_inna_niz_faktura(cfg, conn):
    """Rachunek domyślny w EUR przy fakturze w PLN: podsumowanie niesie ostrzeżenie o walucie. Zdanie zapowiada odmowę
    wystawienia i wskazuje poprawkę, nie wydruk w EUR, bo wystawienie takiego rachunku odmawia."""
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'EUR' WHERE domyslny = 1")
    conn.commit()

    podsumowanie = polecenia.podsumuj_fakture_z_formularza(
        cfg, conn, kontekst=kontekst_testowy(), nabywca_nip=NIP_NABYWCY, pola=POLA, pozycje=POZYCJE
    )

    assert podsumowanie.ostrzezenie_rachunku == (
        "Domyślny rachunek firmy jest w walucie EUR, a faktura w walucie PLN. "
        "Wystawienie odmówi, dopóki rachunek domyślny nie będzie w walucie faktury albo w PLN. "
        "CO ZROBIĆ: ustaw inny rachunek domyślny poleceniem `bank rachunek ustaw-domyslny --id N`."
    )


def test_podsumowanie_bez_ostrzezenia_gdy_waluty_rachunku_i_faktury_sie_zgadzaja(cfg, conn):
    """Rachunek w PLN przy fakturze w PLN: pole ostrzeżenia zostaje puste."""
    podsumowanie = polecenia.podsumuj_fakture_z_formularza(
        cfg, conn, kontekst=kontekst_testowy(), nabywca_nip=NIP_NABYWCY, pola=POLA, pozycje=POZYCJE
    )

    assert podsumowanie.ostrzezenie_rachunku is None
