"""Adapter `wystaw_zaliczke_z_formularza` po rebase na main: pola nagłówka
`waluta`, `nabywca_kod_kraju`, `nabywca_rodzaj_id` są od main wymagane jawnie,
a tor zaliczek jest krajowy. Adapter podaje PLN/PL/nip sam (brak pola w
formularzu = faktura krajowa) i ODMAWIA wartości sprzecznych PRZED rezerwacją
numeru (reguła 5: program nie zgaduje).

Liczby oczekiwane liczone ręcznie ze wzoru z art. 106f ust. 1 pkt 3 ustawy o VAT
(Dz.U. 2026 poz. 1263 — tekst jednolity: „kwotę podatku wyliczoną według wzoru:
K_P = Z_B × S_P / (100 + S_P), gdzie: K_P – oznacza kwotę podatku, Z_B – oznacza
kwotę otrzymanej całości lub części zapłaty, S_P – oznacza stawkę podatku"):
K_P = 123,00 × 23 / 123 = 23,00; netto = 123,00 − 23,00 = 100,00; brutto =
Z_B = 123,00. Zaliczka nie jest przychodem (art. 14 ust. 3 pkt 1 ustawy o PIT,
Dz.U. 2026 poz. 592 — tekst jednolity: „Do przychodów, o których mowa w ust. 1
i 2, nie zalicza się: 1) pobranych wpłat lub zarachowanych należności na poczet
dostaw towarów i usług, które zostaną wykonane w następnych okresach
sprawozdawczych").
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import polecenia
from eliczydlo.klienci.formularze_faktury import BladFormularzaFakturyError
from eliczydlo.kpir import model as kpir_model
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

NIP_NABYWCY = "1111111111"

# Formularz strony i okna NIE ma pól z main (waluta, kod kraju, rodzaj
# identyfikatora) — adapter ma je podać sam dla toru krajowego.
POLA = {
    "data_wystawienia": "2026-09-01",
    "data_sprzedazy": "2026-09-01",
    "miejsce_wystawienia": "Warszawa",
    "sprzedawca_adres_l1": "ul. Testowa 1",
    "sprzedawca_adres_l2": "00-001 Warszawa",
    "nabywca_nazwa": "Hurtownia Testowa",
    "nabywca_adres_l1": "ul. Urzędowa 5",
    "nabywca_adres_l2": "00-002 Testowo",
    "tryb_vat": "vat",
    "usluga_budowlana": False,
}
POZYCJE = [
    # Pozycje to OPIS zamówienia (art. 106f ust. 1 pkt 4); sumy liczy się z zaliczki.
    {"nazwa": "Usługa testowa", "ilosc": "1", "jm": "szt", "cena_netto": "1000,00", "stawka_vat": "23", "zalacznik_15": False}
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
                        "requestDateTime": "2026-09-01T09:00:00",
                        "subject": {
                            "name": "Hurtownia Testowa",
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
    polaczenie = db.polacz(tmp_path / "zal-formularz.db")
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
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _wystaw_zal(cfg, conn, pola: dict, *, data_otrzymania: str | None = "2026-09-01", **oznaczenia):
    with _klient_bez_sesji_ksef() as klient:
        return polecenia.wystaw_zaliczke_z_formularza(
            cfg,
            conn,
            kontekst=kontekst_testowy("zaliczka z formularza"),
            rodzaj="ZAL",
            rok=2026,
            nabywca_nip=NIP_NABYWCY,
            srodowisko="test",
            pola=pola,
            pozycje=POZYCJE,
            kwota_zaplaty="123,00",
            stawka="23",
            data_otrzymania=data_otrzymania,
            tryb="offline",
            **oznaczenia,
            http=klient,
        )


def test_zaliczka_krajowa_z_formularza_bez_pol_main_wystawia_sie_z_jawnymi_polami(cfg, conn):
    """Formularz strony i okna nie ma pól z main: adapter podaje PLN/PL/nip
    sam i zaliczka krajowa wystawia się w serii ZAL z kwotami zaliczki
    (K_P = 123,00 × 23 / 123 = 23,00; netto 100,00; brutto 123,00)."""
    wynik = _wystaw_zal(cfg, conn, dict(POLA))

    assert wynik.wystawienie.status == "offline"
    wiersz = conn.execute(
        "SELECT numer, seria, netto, vat, brutto, waluta, nabywca_kod_kraju, nabywca_rodzaj_id"
        "  FROM faktura_sprzedazy WHERE id = ?",
        (wynik.wystawienie.faktura_id,),
    ).fetchone()
    # `uslugi.faktury` ustawia `row_factory = sqlite3.Row`: porównanie przez tuple.
    assert tuple(wiersz) == ("ZAL/2026/1", "ZAL", "100.00", "23.00", "123.00", "PLN", "PL", "nip")
    # Zaliczka nie jest przychodem (art. 14 ust. 3 pkt 1 ustawy o PIT): faktura
    # NIE dostaje wpisu KPiR — jedyny wiersz w księdze to remanent początkowy
    # z fixtury (Lp. 1), stąd asercja po zrodle, nie count(*).
    assert wynik.kpir_wpis_id is None
    assert conn.execute(
        "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
        (wynik.wystawienie.faktura_id,),
    ).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 1


@pytest.mark.parametrize(
    ("pole", "wartosc"),
    [("waluta", "EUR"), ("nabywca_kod_kraju", "DE"), ("nabywca_rodzaj_id", "vat_ue")],
)
def test_pole_sprzeczne_z_torem_krajowym_to_odmowa_przed_numeracja(cfg, conn, pole, wartosc):
    """Waluta obca albo nabywca zagraniczny nie przechodzą cicho jako PLN/PL/nip:
    odmowa z kodem pola PRZED rezerwacją numeru, więc w tabeli nie ma wiersza."""
    pola = {**POLA, pole: wartosc}
    with pytest.raises(BladFormularzaFakturyError, match="tylko krajowe"):
        _wystaw_zal(cfg, conn, pola)
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_gtu_i_tp_zaliczki_trafiaja_do_rejestru_vat(cfg, conn):
    """Oznaczenia idą do JPK z wiersza rejestru, więc zaliczka ma je tak samo jak zwykła faktura."""
    wynik = _wystaw_zal(cfg, conn, dict(POLA), gtu="12", tp=True)
    wiersz = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (wynik.wystawienie.faktura_id,)
    ).fetchone()
    assert wiersz["gtu_12"] == 1 and wiersz["gtu_01"] == 0
    assert wiersz["tp"] == 1


def test_zly_kod_gtu_i_napis_zamiast_wyboru_odmawiaja_przed_numeracja(cfg, conn):
    """Kod GTU spoza listy i „nie” jako napis (`bool("nie")` to prawda) nie wchodzą na fakturę."""
    with pytest.raises(BladFormularzaFakturyError):
        _wystaw_zal(cfg, conn, dict(POLA), gtu="99")
    with pytest.raises(BladFormularzaFakturyError, match="tak albo nie"):
        _wystaw_zal(cfg, conn, {**POLA, "usluga_budowlana": "nie"})
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_brak_trybu_vat_to_odmowa_przed_numeracja(cfg, conn):
    """Tryb VAT nie ma wartości z góry: pusty wybór odmawia przed rezerwacją numeru i przed KSeF."""
    with pytest.raises(BladFormularzaFakturyError, match="tryb VAT"):
        _wystaw_zal(cfg, conn, {**POLA, "tryb_vat": ""})
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_zal_bez_daty_otrzymania_odmawia_przed_numeracja(cfg, conn):
    """Pusta data otrzymania zapłaty nie dostaje daty wystawienia: odmowa przed rezerwacją numeru."""
    with pytest.raises(BladFormularzaFakturyError, match="daty otrzymania"):
        _wystaw_zal(cfg, conn, dict(POLA), data_otrzymania=None)
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_zal_bez_daty_sprzedazy_ma_p6_rowna_dacie_otrzymania(cfg, conn):
    """P_6 zaliczki to data otrzymania zapłaty (28.09), a data wystawienia (05.10) zostaje osobno."""
    wynik = _wystaw_zal(
        cfg,
        conn,
        {**POLA, "data_wystawienia": "2026-10-05", "data_sprzedazy": ""},
        data_otrzymania="2026-09-28",
    )
    wiersz = conn.execute(
        "SELECT data_wystawienia, data_sprzedazy FROM faktura_sprzedazy WHERE id = ?",
        (wynik.wystawienie.faktura_id,),
    ).fetchone()
    assert tuple(wiersz) == ("2026-10-05", "2026-09-28")


def test_termin_rozliczenia_idzie_do_xml_faktury(cfg, conn):
    """Termin wpisany w formularzu ROZ (2026-10-15) trafia do XML FA(3), a nie tylko do rozrachunku spółki.
    Bez tego KSeF dostaje fakturę bez terminu, a późniejsze wezwanie do zapłaty odmawia (C139#5).
    Termin podaje właściciel, program go nie wylicza. To data, nie kwota, więc kwot tu nie liczy się."""
    zal = _wystaw_zal(cfg, conn, dict(POLA))
    with _klient_bez_sesji_ksef() as klient:
        roz = polecenia.wystaw_zaliczke_z_formularza(
            cfg,
            conn,
            kontekst=kontekst_testowy("rozliczenie z formularza"),
            rodzaj="ROZ",
            rok=2026,
            nabywca_nip=NIP_NABYWCY,
            srodowisko="test",
            pola={**POLA, "data_sprzedazy": ""},
            pozycje=POZYCJE,
            zaliczki=zal.wystawienie.numer,
            termin="2026-10-15",
            tryb="offline",
            http=klient,
        )
    sciezka = conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE numer = ?", (roz.wystawienie.numer,)).fetchone()[0]
    assert "<Termin>2026-10-15</Termin>" in Path(sciezka).read_text(encoding="utf-8")


def test_zal_z_data_sprzedazy_innej_niz_otrzymania_to_odmowa(cfg, conn):
    """Sprzeczna data sprzedaży zaliczki to odmowa przed numerem, nie cicha zamiana na datę otrzymania."""
    with pytest.raises(BladFormularzaFakturyError, match="data sprzedaży"):
        _wystaw_zal(cfg, conn, {**POLA, "data_sprzedazy": "2026-10-05"}, data_otrzymania="2026-09-28")
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_podglad_zaliczki_w_zwolnieniu_odmawia_jak_zapis(cfg, conn):
    """Podgląd potwierdzenia nie pokazuje kwot VAT zaliczki w trybie zwolnienia (art. 113). Zapis tej
    faktury odmawia („Faktura zaliczkowa wymaga trybu VAT”), więc podgląd odmawia tak samo, przed zgodą.
    Bez poprawki podgląd zwracał VAT 23,00 od zaliczki 123,00 przy stawce 23 % (K_P = 123,00 × 23 / 123,
    policzone ręcznie) i dopiero zapis odmawiał po zgodzie."""
    with pytest.raises(ValueError, match="wymaga trybu VAT"):
        polecenia.podsumuj_zaliczkowa_z_formularza(
            cfg,
            conn,
            kontekst=kontekst_testowy("podgląd zaliczki w zwolnieniu"),
            rodzaj="ZAL",
            nabywca_nip=NIP_NABYWCY,
            pola=dict(POLA, tryb_vat="zwolniony_113"),
            pozycje=[dict(POZYCJE[0], stawka_vat="zw")],
            kwota_zaplaty="123,00",
            stawka="23",
            data_otrzymania="2026-09-01",
        )
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_zaliczka_dla_pracodawcy_bez_potwierdzenia_odmawia_a_z_potwierdzeniem_wystawia(tmp_path, conn):
    """Nabywca z listy pracodawców (art. 9a ust. 3 ustawy o PIT) nie dostaje ZAL bez świadomego
    potwierdzenia: odmowa `ryzyko_utraty_liniowego` wychodzi PRZED numerem, więc tabela jest pusta.
    Z `potwierdzono_9a=True` zaliczka wychodzi z kwotami jak w testach wyżej (K_P = 123,00 × 23 / 123 =
    23,00; netto 100,00; brutto 123,00) i nosi flagę potwierdzenia.

    Bez poprawki adapter nie przyjmuje `potwierdzono_9a` (TypeError), więc test jest czerwony."""
    cfg_pracodawca = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": [NIP_NABYWCY]},
        },
    )
    with pytest.raises(PodatkiError) as blad:
        _wystaw_zal(cfg_pracodawca, conn, dict(POLA))
    assert blad.value.kod == "podatki.ryzyko_utraty_liniowego"
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0

    wynik = _wystaw_zal(cfg_pracodawca, conn, dict(POLA), potwierdzono_9a=True)
    wiersz = conn.execute(
        "SELECT seria, netto, vat, brutto, potwierdzono_9a FROM faktura_sprzedazy WHERE id = ?",
        (wynik.wystawienie.faktura_id,),
    ).fetchone()
    assert tuple(wiersz) == ("ZAL", "100.00", "23.00", "123.00", 1)


def _zaliczka_na_kwote(cfg, conn, kwota_zaplaty: str) -> str:
    """ZAL z napisów formularza z inną kwotą niż `_wystaw_zal` (ta sama droga, stawka 23 %).
    Zwraca numer faktury, którym ROZ wskazuje zaliczkę."""
    with _klient_bez_sesji_ksef() as klient:
        wynik = polecenia.wystaw_zaliczke_z_formularza(
            cfg,
            conn,
            kontekst=kontekst_testowy("zaliczka z formularza"),
            rodzaj="ZAL",
            rok=2026,
            nabywca_nip=NIP_NABYWCY,
            srodowisko="test",
            pola=dict(POLA),
            pozycje=POZYCJE,
            kwota_zaplaty=kwota_zaplaty,
            stawka="23",
            data_otrzymania="2026-09-01",
            tryb="offline",
            http=klient,
        )
    return wynik.wystawienie.numer


def _rozliczenie_z_zaliczkami(cfg, conn, zaliczki: str):
    """ROZ z napisów formularza na zamówienie z `POZYCJE` (1000,00 netto, 23 %). Data sprzedaży pusta,
    więc ROZ dostaje datę wystawienia, jak w formularzu."""
    with _klient_bez_sesji_ksef() as klient:
        return polecenia.wystaw_zaliczke_z_formularza(
            cfg,
            conn,
            kontekst=kontekst_testowy("rozliczenie z formularza"),
            rodzaj="ROZ",
            rok=2026,
            nabywca_nip=NIP_NABYWCY,
            srodowisko="test",
            pola={**POLA, "data_sprzedazy": ""},
            pozycje=POZYCJE,
            zaliczki=zaliczki,
            termin="2026-10-15",
            tryb="offline",
            http=klient,
        )


def test_rozliczenie_z_dwiema_zaliczkami_odejmuje_obie_recznie_policzone(cfg, conn):
    """Lista „ZAL/…, ZAL/…“ zamienia się na dwa id i odejmują się oba. Ręcznie: zaliczka 1 = 123,00 zł
    (K_P = 123,00 × 23 / 123 = 23,00, netto 100,00); zaliczka 2 = 246,00 zł (K_P = 246,00 × 23 / 123 = 46,00,
    netto 200,00). Zamówienie 1000,00 netto i 230,00 VAT, brutto 1230,00. Do zapłaty: netto 1000,00 − 300,00
    = 700,00, VAT 230,00 − 69,00 = 161,00, brutto 1230,00 − 369,00 = 861,00. Pominięcie drugiego numeru
    dałoby 900,00 / 207,00 / 1107,00."""
    zal1 = _zaliczka_na_kwote(cfg, conn, "123,00")
    zal2 = _zaliczka_na_kwote(cfg, conn, "246,00")
    roz = _rozliczenie_z_zaliczkami(cfg, conn, f"{zal1}, {zal2}")
    wiersz = conn.execute(
        "SELECT netto, vat, brutto FROM faktura_sprzedazy WHERE id = ?",
        (roz.wystawienie.faktura_id,),
    ).fetchone()
    assert tuple(Decimal(str(kwota)) for kwota in wiersz) == (
        Decimal("700.00"),
        Decimal("161.00"),
        Decimal("861.00"),
    )


def test_podglad_rozliczenia_z_dwiema_zaliczkami_daje_te_same_sumy_i_nic_nie_zapisuje(cfg, conn):
    """Podgląd potwierdzenia liczy te same sumy co zapis (700,00 / 161,00 / 861,00, jak w teście wyżej)
    i nie zapisuje faktury ani nie zużywa numeru."""
    zal1 = _zaliczka_na_kwote(cfg, conn, "123,00")
    zal2 = _zaliczka_na_kwote(cfg, conn, "246,00")
    przed = conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0]
    podglad = polecenia.podsumuj_zaliczkowa_z_formularza(
        cfg,
        conn,
        kontekst=kontekst_testowy("podgląd rozliczenia"),
        rodzaj="ROZ",
        nabywca_nip=NIP_NABYWCY,
        pola={**POLA, "data_sprzedazy": ""},
        pozycje=POZYCJE,
        zaliczki=f"{zal1}, {zal2}",
    )
    assert (podglad.netto, podglad.vat, podglad.brutto) == (
        Decimal("700.00"),
        Decimal("161.00"),
        Decimal("861.00"),
    )
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == przed


def test_rozliczenie_z_nieznanym_numerem_zaliczki_odmawia_przed_numeracja(cfg, conn):
    """Numer spoza bazy to odmowa z nazwą tego numeru, zanim ROZ dostanie numer. Pierwsza zaliczka
    istnieje, więc odmowa musi przyjść z drugiej pozycji listy, a nie dopiero po pierwszej."""
    zal1 = _zaliczka_na_kwote(cfg, conn, "123,00")
    przed = conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0]
    with pytest.raises(BladFormularzaFakturyError, match="nie ma faktury zaliczkowej ZAL/2099/9"):
        _rozliczenie_z_zaliczkami(cfg, conn, f"{zal1}, ZAL/2099/9")
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == przed


def test_rozliczenie_z_ta_sama_zaliczka_dwa_razy_odmawia_w_podgladzie_i_w_zapisie(cfg, conn):
    """Ten sam numer dwa razy odjąłby 100,00 netto dwa razy. Ręcznie, gdyby przeszło: netto 1000,00 − 200,00
    = 800,00, VAT 230,00 − 46,00 = 184,00, brutto 1230,00 − 246,00 = 984,00. Podgląd nie może pokazać
    tej kwoty, a zapis nie może zarezerwować numeru: odmowa przychodzi przed numeracją w obu drogach."""
    zal1 = _zaliczka_na_kwote(cfg, conn, "123,00")
    przed = conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0]
    with pytest.raises(BladFormularzaFakturyError, match="dwa razy"):
        polecenia.podsumuj_zaliczkowa_z_formularza(
            cfg,
            conn,
            kontekst=kontekst_testowy("podgląd rozliczenia"),
            rodzaj="ROZ",
            nabywca_nip=NIP_NABYWCY,
            pola={**POLA, "data_sprzedazy": ""},
            pozycje=POZYCJE,
            zaliczki=f"{zal1}, {zal1}",
        )
    with pytest.raises(BladFormularzaFakturyError, match="dwa razy"):
        _rozliczenie_z_zaliczkami(cfg, conn, f"{zal1}, {zal1}")
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == przed
