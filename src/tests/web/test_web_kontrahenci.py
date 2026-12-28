"""Ekran `kontrahenci` na stronie: odczyt równy adapterom okna, a dwie
operacje sieciowe (biała lista MF) wyłącznie przez kolejkę workera.

Strona nie wykonuje sieci (gniazda zablokowane w `conftest`), więc dowodem
 jest wiersz w `kolejka_zadan` z parametrami z DANYCH (NIP dostawcy i
kwota z faktury, nie z formularza) i wpis w `dziennik_zdarzen`; a dowodem
całej drogi — worker (`petla.obsluz_jedno`) wykonujący to zadanie z
podstawionym adapterem i strona pokazująca wynik, w tym zdanie domeny z
instrukcją ZAW-NR.

MUTACJA-DOWOD: w `trasy/kontrahenci.py::sprawdz_rachunek`
`"nip": faktura.sprzedawca_nip` zamienione na `"nip": nip` z formularza →
czerwony `test_rachunek_bierze_nip_i_kwote_z_faktury_nie_z_formularza`; po
cofnięciu zielono.
"""

from __future__ import annotations

import json
import re
from datetime import date

import pytest

from eliczydlo.kontrahenci import cache as cache_kontrahentow
from eliczydlo.kontrahenci.gus import WynikGus
from eliczydlo.kontrahenci.vies import WynikVies
from eliczydlo.kontrahenci.bialalista import WynikRachunku, WynikWeryfikacji
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.web import formaty
from eliczydlo.worker import petla
from tests.conftest import kontekst_testowy
from tests.test_uslugi_kontrahenci_koszt import _zasiej_wpis_kpir_zakupu
from tests.web.dane_faktur import TOKEN, liczba, wiersz, wiersze, wstaw_fakture_zakupu
from tests.web.mapa_pokrycia import pokrywa_mutacje

DWA_TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])


def _zasiej(baza) -> None:
    cache_kontrahentow.zapisz(
        baza, nip="1112223344", adres="ul. Dostawcza 1", nazwa="Dostawca Testowy", na_dzien=date(2026, 7, 1),
        status_vat="Czynny",
    )
    wstaw_fakture_zakupu(baza, faktura_id=7, numer="FV/ZAKUP/DUZA", netto="20000.00", vat="4600.00", brutto="24600.00")
    # Czynny odlicza VAT: do KPiR idzie netto, więc koszt w komunikacie to 20 000,00 zł, nie brutto.
    baza.execute(
        "INSERT INTO rejestr_vat_zakup (okres, faktura_zakupu_id, nazwa_dostawcy, dowod_zakupu, data_zakupu, "
        "prawo_do_odliczenia) VALUES ('2026-10', 7, 'Dostawca Testowy', 'FV/ZAKUP/DUZA', '2026-10-05', 'pelne')"
    )
    baza.execute(
        "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, przypisany, request_id) "
        "VALUES ('1112223344', '61 1090 1014 0000 0712 1981 2874', '61109010140000071219812874', '2026-09-20', 0, 'RID-HIST-1')"
    )
    baza.commit()


def _wpis_zaplaty(ustawienia) -> int:
    """Id jedynego wpisu `zaplata_bez_rachunku` w tym teście: to jego `wpis_id` pokazuje strona przy cofnięciu."""
    [(wpis,)] = wiersze(ustawienia, "SELECT id FROM zaplata_bez_rachunku")
    return wpis


@pokrywa_mutacje("zapisz_kontrahenta")
@DWA_TORY
def test_dodaj_kontrahenta_zapisuje_wiersz_i_dziennik(klient, csrf_sesji, ustawienia, forma_prawna):
    """Ręczna karta kontrahenta ze strony: wiersz w cache i wpis `kontrahent_zapisany_recznie`,
    ta sama usługa co okno i `kontrahenci dodaj`. Zły NIP to odmowa bez wiersza i bez zwolnienia tokenu."""
    odp = klient.post(
        "/kontrahenci/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "nip": "1112223344", "nazwa": "Ręczny", "adres": "ul. Ręczna 2"},
    )
    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert wiersz(ustawienia, "SELECT nip, nazwa, adres FROM kontrahenci_cache WHERE nip = '1112223344'") == (
        "1112223344",
        "Ręczny",
        "ul. Ręczna 2",
    )
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kontrahent_zapisany_recznie'") == 1

    zly = klient.post(
        "/kontrahenci/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "z", "nip": "12ab", "nazwa": "X", "adres": "Y"},
    )
    assert "komunikat-blad" in zly.text or zly.status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kontrahenci_cache WHERE nip = '12ab'") == 0


@DWA_TORY
@pytest.mark.parametrize(("nazwa", "zapisow"), [("Ręczny poprawiony", 2), ("Ręczny", 1)])
def test_dodaj_kontrahenta_ten_sam_token_nowe_dane_to_kolejny_zapis_a_te_same_powtorka(
    klient, csrf_sesji, ustawienia, forma_prawna, nazwa, zapisow
):
    """Skrót danych wiąże wynik z formularzem: ten sam token z inną nazwą to kolejny zapis karty, a te same dane to powtórka."""
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "nip": "1112223344",
        "nazwa": "Ręczny",
        "adres": "ul. Ręczna 2",
    }
    assert klient.post("/kontrahenci/dodaj", data=dane).status_code == 200
    drugi = klient.post("/kontrahenci/dodaj", data={**dane, "nazwa": nazwa})
    assert drugi.status_code == 200, drugi.text
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kontrahent_zapisany_recznie'") == zapisow
    assert wiersz(ustawienia, "SELECT nazwa FROM kontrahenci_cache WHERE nip = '1112223344'") == (nazwa,)


@DWA_TORY
def test_odczyt_zgodny_z_adapterami_okna(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    _zasiej(baza_ksiegowa)
    odp = klient.get("/kontrahenci")
    assert odp.status_code == 200, odp.text
    kontekst = kontekst_testowy("odczyt kontrahentów")

    for k in polecenia.pobierz_kontrahentow(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst):
        assert f'<td data-label="NIP">{k.nip}</td>' in odp.text
        assert k.nazwa in odp.text and (k.status_vat or "(nieznany)") in odp.text

    do_zaplaty = polecenia.pobierz_faktury_do_sprawdzenia_rachunku(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    assert [f.numer_faktury for f in do_zaplaty] == ["FV/ZAKUP/DUZA"]
    for f in do_zaplaty:
        assert f'<td data-label="Brutto" class="liczba">{formaty.kwota(f.brutto)}</td>' in odp.text
        assert f'name="faktura_zakupu_id" value="{f.faktura_zakupu_id}"' in odp.text

    audyt = polecenia.pobierz_wiersze_kontrahentow(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    rachunki = [r for w in audyt for r in w.rachunki]
    assert len(rachunki) == 1 and "Poza wykazem" in odp.text
    assert f'<td data-label="Data sprawdzenia">{rachunki[0].data_sprawdzenia}</td>' in odp.text

    sprawdzone, ostrzezenie, niesprawdzone = polecenia.pobierz_liczniki_bialej_listy(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst, okres="2026-10"
    )
    assert f'id="kafel-sprawdzone">{sprawdzone}<' in odp.text
    assert f'id="kafel-niesprawdzone">{niesprawdzone}<' in odp.text


def test_stary_zapis_kontrahenta_jest_oznaczony_jako_przestarzaly(klient, csrf_sesji, baza_ksiegowa):
    _zasiej(baza_ksiegowa)
    # Data z ekranu to dzień sprawdzenia w historii (`data_statusu`), więc test zapisuje to sprawdzenie.
    cache_kontrahentow.zapisz_status_na_dzien(
        baza_ksiegowa, nip="1112223344", dzien=date(2026, 7, 1), status_vat="Czynny", request_id="RID-DAWNY"
    )
    odp = klient.get("/kontrahenci")
    # zapis z 2026-07-01 przy zegarze strony 2026-10-01 = 92 dni, ponad progiem 30
    assert "2026-07-01 (92 dni temu)" in odp.text and "zweryfikowany dawno" in odp.text


def test_historia_weryfikacji_to_wynik_tego_samego_adaptera(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _zasiej(baza_ksiegowa)
    odp = klient.get("/kontrahenci/historia", params={"nip": "1112223344", "rachunek": "61 1090 1014 0000 0712 1981 2874"})
    assert odp.status_code == 200, odp.text
    historia = polecenia.pobierz_historie_weryfikacji_rachunku(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), nip="1112223344", rachunek="61 1090 1014 0000 0712 1981 2874"
    )
    assert len(historia) == 1
    assert historia[0].request_id in odp.text and "POZA wykazem" in odp.text
    assert klient.get("/kontrahenci/historia", params={"nip": "1"}).status_code == 400


@pokrywa_mutacje("sprawdz_kontrahenta")
@DWA_TORY
def test_sprawdz_nip_zleca_zadanie_jeden_raz_na_token(klient, csrf_sesji, ustawienia, forma_prawna):
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "nip": " 1122003046 "}
    przed = liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kolejka_zlecono'")

    pierwszy = klient.post("/kontrahenci/sprawdz-nip", data=dane)
    drugi = klient.post("/kontrahenci/sprawdz-nip", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert f'hx-get="/zadania/{TOKEN}"' in pierwszy.text
    zadania = wiersze(ustawienia, "SELECT token_operacji, rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(t, r, s) for t, r, s, _ in zadania] == [(TOKEN, "kontrahent_sprawdz", "oczekuje")]
    assert json.loads(zadania[0][3]) == {"nip": "1122003046", "na_dzien": "2026-10-01"}
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kolejka_zlecono'") == przed + 1


@pokrywa_mutacje("sprawdz_kontrahenta")
@DWA_TORY
def test_sprawdz_nip_z_kreatora_idzie_na_date_sprzedazy(klient, csrf_sesji, ustawienia, forma_prawna):
    """E068: kreator faktury wysyła datę sprzedaży, a status nabywcy liczy się na ten dzień (art. 21 ust. 1
    ustawy o VAT). Przed poprawką strona zawsze pytała o dziś (2026-10-01), więc wczorajszy status nie trafiał pod swój dzień."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "nip": "1122003046", "data_sprzedazy": "2026-09-30"}

    odp = klient.post("/kontrahenci/sprawdz-nip", data=dane)

    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")
    assert [json.loads(p) for (p,) in zadania] == [{"nip": "1122003046", "na_dzien": "2026-09-30"}]


def test_sprawdz_nip_z_kreatora_z_data_przyszla_odmawia_bez_zadania(klient, csrf_sesji, ustawienia):
    """E068: wykaz nie podaje stanu na dzień przyszły, więc strona nie zleca zadania i mówi, kiedy sprawdzić."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "nip": "1122003046", "data_sprzedazy": "2026-10-02"}

    odp = klient.post("/kontrahenci/sprawdz-nip", data=dane)

    assert odp.status_code == 400
    assert "w przyszłości" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_sprawdz_nip_bez_nip_to_400_i_nic_w_kolejce(klient, csrf_sesji, ustawienia):
    odp = klient.post("/kontrahenci/sprawdz-nip", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "nip": "  "})
    assert odp.status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@pokrywa_mutacje("sprawdz_rachunek_dostawcy")
@DWA_TORY
def test_rachunek_bierze_nip_i_kwote_z_faktury_nie_z_formularza(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej(baza_ksiegowa)
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "faktura_zakupu_id": "7",
        "rachunek": "61 1090 1014 0000 0712 1981 2874",
        # próba podrobienia danych: trasa ma je zignorować
        "nip": "9999999999",
        "kwota": "1,00",
    }
    pierwszy = klient.post("/kontrahenci/sprawdz-rachunek", data=dane)
    drugi = klient.post("/kontrahenci/sprawdz-rachunek", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("rachunek_dostawcy_sprawdz", "oczekuje")]
    assert json.loads(zadania[0][2]) == {
        "nip": "1112223344",
        "rachunek": "61 1090 1014 0000 0712 1981 2874",
        "faktura_zakupu_id": 7,
        "kwota": "24600.00",
    }


def test_rachunek_nieznana_faktura_pusty_numer_i_zly_identyfikator(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _zasiej(baza_ksiegowa)
    baza = {"csrf": csrf_sesji, "token_operacji": TOKEN}
    assert klient.post("/kontrahenci/sprawdz-rachunek", data={**baza, "faktura_zakupu_id": "999", "rachunek": "1"}).status_code == 404
    assert klient.post("/kontrahenci/sprawdz-rachunek", data={**baza, "faktura_zakupu_id": "7", "rachunek": " "}).status_code == 400
    assert klient.post("/kontrahenci/sprawdz-rachunek", data={**baza, "faktura_zakupu_id": "x", "rachunek": "1"}).status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_cala_droga_strona_kolejka_worker_i_wynik_ze_zdaniem_domeny(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, monkeypatch
):
    _zasiej(baza_ksiegowa)
    wynik = WynikRachunku(
        nip="1112223344",
        rachunek="61109010140000071219812874",
        data_sprawdzenia=date(2026, 10, 1),
        przypisany=False,
        request_id="RID-WORKER-1",
    )
    wywolania: list[dict] = []

    def adapter(cfg, conn, nip, rachunek, *, kontekst, **reszta):
        wywolania.append({"nip": nip, "rachunek": rachunek, **reszta})
        return wynik

    monkeypatch.setattr(polecenia, "sprawdz_rachunek_dostawcy", adapter)
    klient.post(
        "/kontrahenci/sprawdz-rachunek",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_zakupu_id": "7", "rachunek": "61109010140000071219812874"},
    )
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie

    # worker wywołał adapter z danymi z kolejki, a kwota dotarła jako kwota (nie napis)
    assert wywolania == [
        {
            "nip": "1112223344",
            "rachunek": "61109010140000071219812874",
            "faktura_zakupu_id": 7,
            "kwota": wywolania[0]["kwota"],
        }
    ]
    assert str(wywolania[0]["kwota"]) == "24600.00"

    odp = klient.get(f"/zadania/{TOKEN}")
    assert odp.status_code == 200
    assert "zakonczone" in odp.text and "ZAW-NR" in odp.text and "RID-WORKER-1" in odp.text


def test_cala_droga_sprawdzenia_nip_pokazuje_wynik_po_polsku(klient, csrf_sesji, baza_ksiegowa, ustawienia, monkeypatch):
    wynik = WynikWeryfikacji(
        nip="1122003046",
        data_sprawdzenia=date(2026, 10, 1),
        znaleziony=True,
        status_vat="Czynny",
        nazwa="Firma Testowa",
        adres="ul. Testowa 1",
        rachunki=("61109010140000071219812874",),
    )
    monkeypatch.setattr(polecenia, "sprawdz_kontrahenta", lambda *a, **k: wynik)
    klient.post("/kontrahenci/sprawdz-nip", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "nip": "1122003046"})
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone"
    odp = klient.get(f"/zadania/{TOKEN}")
    assert "NIP 1122003046: Firma Testowa — status VAT: Czynny (sprawdzono 2026-10-01)" in odp.text

    awaria = WynikWeryfikacji(
        nip="1122003046", data_sprawdzenia=date(2026, 10, 1), znaleziony=False, status_vat=None, nazwa=None,
        adres=None, rachunki=(), blad="MF nie odpowiada",
    )
    monkeypatch.setattr(polecenia, "sprawdz_kontrahenta", lambda *a, **k: awaria)
    token2 = TOKEN + "b"
    klient.post("/kontrahenci/sprawdz-nip", data={"csrf": csrf_sesji, "token_operacji": token2, "nip": "1122003046"})
    petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    tekst = klient.get(f"/zadania/{token2}").text
    assert "NIE SPRAWDZONO" in tekst and "NIEZNALEZIONY" not in tekst
    # stan awarii MF nie zasłania reszty ekranu (lokalna baza)
    assert klient.get("/kontrahenci").status_code == 200

@pokrywa_mutacje("sprawdz_kontrahenta_gus")
@DWA_TORY
def test_sprawdz_gus_zleca_zadanie_jeden_raz_na_token(klient, csrf_sesji, ustawienia, forma_prawna):
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "nip": " 1122003046 ", "srodowisko": " test "}
    przed = liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kolejka_zlecono'")

    pierwszy = klient.post("/kontrahenci/sprawdz-gus", data=dane)
    drugi = klient.post("/kontrahenci/sprawdz-gus", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert f'hx-get="/zadania/{TOKEN}"' in pierwszy.text
    zadania = wiersze(ustawienia, "SELECT token_operacji, rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(t, r, s) for t, r, s, _ in zadania] == [(TOKEN, "kontrahent_gus_sprawdz", "oczekuje")]
    # Środowisko idzie do kolejki jako dowód, co było pytane; bez pola w formularzu trasa daje "test".
    assert json.loads(zadania[0][3]) == {"nip": "1122003046", "srodowisko": "test"}
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kolejka_zlecono'") == przed + 1


def test_sprawdz_gus_domyslnie_testowe_i_odmowy(klient, csrf_sesji, ustawienia):
    bazowe = {"csrf": csrf_sesji, "token_operacji": TOKEN}
    # brak pola środowiska w żądaniu = test (domyślne), nie zgadywanie
    klient.post("/kontrahenci/sprawdz-gus", data={**bazowe, "nip": "1122003046"})
    assert json.loads(wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")[0][0]) == {
        "nip": "1122003046",
        "srodowisko": "test",
    }
    for dane in (
        {**bazowe, "nip": "  "},
        {**bazowe, "nip": "1122003046", "srodowisko": "demo"},
    ):
        assert klient.post("/kontrahenci/sprawdz-gus", data=dane).status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 1


@pokrywa_mutacje("sprawdz_vies_kontrahenta")
@DWA_TORY
def test_sprawdz_vies_zleca_zadanie_jeden_raz_na_token(klient, csrf_sesji, ustawienia, forma_prawna):
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "kod_vat": " de 123-456-789 "}

    pierwszy = klient.post("/kontrahenci/sprawdz-vies", data=dane)
    drugi = klient.post("/kontrahenci/sprawdz-vies", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert f'hx-get="/zadania/{TOKEN}"' in pierwszy.text
    zadania = wiersze(ustawienia, "SELECT token_operacji, rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(t, r, s) for t, r, s, _ in zadania] == [(TOKEN, "kontrahent_vies_sprawdz", "oczekuje")]
    # Kod idzie tak, jak go wpisano; rozkładanie na państwo i numer robi adapter VIES.
    assert json.loads(zadania[0][3]) == {"kod_vat": "de 123-456-789"}


def test_sprawdz_vies_bez_kodu_to_400_i_nic_w_kolejce(klient, csrf_sesji, ustawienia):
    odp = klient.post(
        "/kontrahenci/sprawdz-vies", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "kod_vat": "  "}
    )
    assert odp.status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_cala_droga_gus_i_vies_pokazuje_wynik_po_polsku(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, monkeypatch
):
    gus_wynik = WynikGus(
        nip="1122003046",
        srodowisko="test",
        znaleziony=True,
        nazwa="FIRMA TESTOWA SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
        adres="ul. Test-Krucza 12, 02-674 Warszawa",
        regon="011417295",
    )
    monkeypatch.setattr(polecenia, "sprawdz_kontrahenta_gus", lambda *a, **k: gus_wynik)
    klient.post(
        "/kontrahenci/sprawdz-gus", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "nip": "1122003046"}
    )
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone"
    tekst = klient.get(f"/zadania/{TOKEN}").text
    assert "FIRMA TESTOWA SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ" in tekst
    assert "011417295" in tekst and "ul. Test-Krucza 12, 02-674 Warszawa" in tekst
    assert "DANE TESTOWE GUS: nic nie zapisano do cache kontrahentów" in tekst

    vies_wynik = WynikVies(
        kod_panstwa="DE",
        vat="123456789",
        wazny=True,
        nazwa="TEST GMBH",
        numer_referencyjny="VIES-REF-9",
        data_sprawdzenia="2026-10-01",
    )
    monkeypatch.setattr(polecenia, "sprawdz_vies_kontrahenta", lambda *a, **k: vies_wynik)
    token2 = TOKEN + "b"
    klient.post(
        "/kontrahenci/sprawdz-vies", data={"csrf": csrf_sesji, "token_operacji": token2, "kod_vat": "DE123456789"}
    )
    petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    tekst = klient.get(f"/zadania/{token2}").text
    assert "DE123456789 jest zarejestrowany jako podatnik VAT UE" in tekst
    assert "VIES-REF-9" in tekst and "TEST GMBH" in tekst


def test_formularze_gus_i_vies_na_stronie(klient, csrf_sesji, baza_ksiegowa):
    _zasiej(baza_ksiegowa)
    odp = klient.get("/kontrahenci")
    assert odp.status_code == 200, odp.text
    assert 'action="/kontrahenci/sprawdz-gus"' in odp.text
    assert 'action="/kontrahenci/sprawdz-vies"' in odp.text
    assert 'id="srodowisko-gus"' in odp.text and 'value="test" selected' in odp.text


_RACHUNEK_FAKTURY = "61 1090 1014 0000 0712 1981 2874"
_KOMUNIKAT_ZAPLATY = "Zmniejsz koszty w miesiącu 10.2026 o 20000,00 zł"


def _tag_formularza(html: str, akcja: str) -> str:
    """Otwierający znacznik `<form>` z podaną akcją albo pusty napis, gdy go nie ma."""
    trafienie = re.search(r'<form[^>]*action="' + re.escape(akcja) + r'"[^>]*>', html)
    return trafienie.group(0) if trafienie else ""


@DWA_TORY
def test_formularze_sprawdzen_dostaja_nowy_token_a_zapisy_nie(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Sprawdzenia GUS, VIES i rachunku przy fakturze tylko czytają wykaz, więc ich formularz dostaje nowy token po
    każdej odpowiedzi (`data-nowy-token`, `ui.js`): drugie sprawdzenie z innymi danymi albo ponowne po awarii MF
    idzie jako nowe zadanie, a nie jako stare zadanie albo 409. Zapisy (zapłata, ZAW-NR, dodanie) takiego
    atrybutu nie mają: zostają przy tym samym tokenie, a inne dane to nowy zapis (skrót danych w kluczu operacji)."""
    _zasiej(baza_ksiegowa)
    odp = klient.get("/kontrahenci")
    assert odp.status_code == 200, odp.text
    for akcja in ("/kontrahenci/sprawdz-gus", "/kontrahenci/sprawdz-vies", "/kontrahenci/sprawdz-rachunek"):
        assert "data-nowy-token" in _tag_formularza(odp.text, akcja), akcja
    for akcja in ("/kontrahenci/zaw-nr", "/kontrahenci/zaplata-bez-rachunku", "/kontrahenci/dodaj"):
        assert "data-nowy-token" not in _tag_formularza(odp.text, akcja), akcja
    # Wysyłka do celu (kolejka) dostaje nowy token dopiero po odpowiedzi 409: tokenu po przyjętej wysyłce nie odnawia.
    tag_identyfikatora = _tag_formularza(odp.text, "/kontrahenci/identyfikator-zbiorczy")
    assert "data-nowy-token-po-konflikcie" in tag_identyfikatora
    assert not re.search(r"\sdata-nowy-token[\s>]", tag_identyfikatora)


@pokrywa_mutacje("zapisz_zawiadomienie_zaw_nr")
@DWA_TORY
def test_zaw_nr_z_listy_zapisuje_wiersz_a_powtorka_tym_samym_tokenem_nie_dubluje(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej(baza_ksiegowa)
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "faktura_zakupu_id": "7",
        "rachunek": _RACHUNEK_FAKTURY,
        "data_zlozenia": "2026-10-05",
    }

    pierwszy = klient.post("/kontrahenci/zaw-nr", data=dane)
    drugi = klient.post("/kontrahenci/zaw-nr", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert "HX-Refresh" not in pierwszy.headers
    assert "Zapisano złożenie ZAW-NR dla rachunku dostawcy faktury FV/ZAKUP/DUZA z dnia 2026-10-05" in pierwszy.text
    # Tokenu użyto dwa razy: drugi POST to powtórka, a nie drugi wpis w rejestrze.
    assert wiersze(ustawienia, "SELECT nip, rachunek_znormalizowany, data_zlozenia FROM zawiadomienie_zaw_nr") == [
        ("1112223344", "61109010140000071219812874", "2026-10-05")
    ]
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zawiadomienie_zaw_nr'") == 1


@pokrywa_mutacje("usun_zawiadomienie_zaw_nr")
@DWA_TORY
def test_usun_zaw_nr_z_listy_kasuje_wpis_z_powodem_i_zostawia_slad(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej(baza_ksiegowa)
    klient.post(
        "/kontrahenci/zaw-nr",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "7",
            "rachunek": _RACHUNEK_FAKTURY,
            "data_zlozenia": "2026-10-05",
        },
    )
    (numer,) = wiersze(ustawienia, "SELECT id FROM zawiadomienie_zaw_nr")[0]

    bez_powodu = klient.post(
        "/kontrahenci/zaw-nr/usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "-bez-powodu", "zawiadomienie_id": str(numer), "powod": "  "},
    )
    assert bez_powodu.status_code == 400, bez_powodu.text
    assert "Podaj powód usunięcia zawiadomienia ZAW-NR" in bez_powodu.text
    assert wiersze(ustawienia, "SELECT id FROM zawiadomienie_zaw_nr") == [(numer,)]

    odp = klient.post(
        "/kontrahenci/zaw-nr/usun",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "-usun",
            "zawiadomienie_id": str(numer),
            "powod": "zla data",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "Usunięto zawiadomienie ZAW-NR nr" in odp.text
    assert wiersze(ustawienia, "SELECT id FROM zawiadomienie_zaw_nr") == []
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zawiadomienie_zaw_nr_usuniete'") == 1


@pokrywa_mutacje("zapisz_zawiadomienie_zaw_nr")
@DWA_TORY
def test_zaw_nr_z_listy_odswieza_tabele_zapisanych_zawiadomien(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    # Po zapisie ZAW-NR odpowiedź podmienia blok zapisanych zawiadomień, więc nowy wpis widać bez odświeżania strony.
    _zasiej(baza_ksiegowa)
    odp = klient.post(
        "/kontrahenci/zaw-nr",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "7",
            "rachunek": _RACHUNEK_FAKTURY,
            "data_zlozenia": "2026-10-05",
        },
    )

    assert odp.status_code == 200, odp.text
    assert 'id="zawiadomienia-zaw-nr"' in odp.text
    assert 'hx-swap-oob="true"' in odp.text
    assert "1112223344" in odp.text
    assert "2026-10-05" in odp.text
    # Skutek w bazie: jeden zapisany wpis na tym dostawcy i dniu, który widać w bloku.
    assert wiersze(ustawienia, "SELECT nip, data_zlozenia FROM zawiadomienie_zaw_nr") == [("1112223344", "2026-10-05")]


@pokrywa_mutacje("zapisz_zaplate_bez_rachunku")
@DWA_TORY
def test_zaplata_bez_rachunku_zapisuje_wiersz_i_pokazuje_komunikat_kosztu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej(baza_ksiegowa)

    odp = klient.post(
        "/kontrahenci/zaplata-bez-rachunku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "7",
            "data_zaplaty": "2026-10-05",
            "kwota": "24600,00",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "Zapisano zapłatę bez rachunku" in odp.text
    # Komunikat to tekst z uslugi; strona nie liczy wyłączenia sama.
    assert _KOMUNIKAT_ZAPLATY in odp.text
    assert wiersze(ustawienia, "SELECT faktura_zakupu_id, data, kwota FROM zaplata_bez_rachunku") == [
        (7, "2026-10-05", "24600.00")
    ]


@DWA_TORY
def test_zaplata_bez_wyboru_faktury_odmawia_czytelnym_zdaniem_bez_zapisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Pusta opcja „wybierz fakturę” to pomyłka formularza. Odpowiedź mówi, co zrobić, a wiersz nie powstaje."""
    _zasiej(baza_ksiegowa)

    odp = klient.post(
        "/kontrahenci/zaplata-bez-rachunku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "",
            "data_zaplaty": "2026-10-05",
            "kwota": "24600,00",
        },
    )

    assert odp.status_code == 400, odp.text
    assert "Wybierz fakturę, za którą zapłacono." in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM zaplata_bez_rachunku") == 0


@DWA_TORY
def test_po_zaplacie_blok_formularzy_zaplat_podmienia_sie_w_calosci_z_pusta_opcja(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Po zapłacie `#blok-zaplat` wraca w całości przez `hx-swap-oob`, a wybór ma pustą opcję „wybierz fakturę”,
    więc nie wraca na pierwszą fakturę z listy. Drugie kliknięcie nie zapisze zapłaty innej faktury."""
    _zasiej(baza_ksiegowa)
    _zasiej_fakture_ponizej_progu(baza_ksiegowa)
    odp = klient.post(
        "/kontrahenci/zaplata-bez-rachunku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "7",
            "data_zaplaty": "2026-10-05",
            "kwota": "24600,00",
        },
    )

    assert odp.status_code == 200, odp.text
    assert 'id="blok-zaplat" hx-swap-oob="true"' in odp.text
    assert '<option value="">— wybierz fakturę —</option>' in odp.text


@pokrywa_mutacje("cofnij_zaplate_bez_rachunku")
@DWA_TORY
def test_cofnij_zaplate_bez_rachunku_usuwa_wpis_i_pokazuje_kwote(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej(baza_ksiegowa)
    zaplata = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "faktura_zakupu_id": "7",
        "data_zaplaty": "2026-10-05",
        "kwota": "24600,00",
    }
    assert klient.post("/kontrahenci/zaplata-bez-rachunku", data=zaplata).status_code == 200

    odp = klient.post(
        "/kontrahenci/zaplata-bez-rachunku/cofnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "tok-cofnij-zaplate-0001",
            "wpis_id": str(_wpis_zaplaty(ustawienia)),
            "powod": "pomyłka",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "Cofnięto zapłatę bez rachunku 24\u202f600,00 zł" in odp.text
    assert "HX-Refresh" not in odp.headers
    # Po cofnięciu jedynego wpisu blok cofnięcia jest podmieniony i pusty, bez formularza z dawnym tokenem.
    assert 'id="blok-do-cofniecia" hx-swap-oob="true"' in odp.text
    assert "Żadna faktura nie ma zapłaty bez rachunku do cofnięcia." in odp.text
    assert 'name="wpis_id"' not in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM zaplata_bez_rachunku") == 0


@pokrywa_mutacje("cofnij_zaplate_bez_rachunku")
@DWA_TORY
def test_cofnij_zaplate_z_wpisem_kpir_pokazuje_uwage_o_korekcie_kosztu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Strona pokazuje uwagę o korekcie kosztu (art. 22p ust. 2 PIT) w wyniku cofnięcia, gdy za zakup jest wpis w KPiR."""
    _zasiej(baza_ksiegowa)
    klient.post(
        "/kontrahenci/zaplata-bez-rachunku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "7",
            "data_zaplaty": "2026-10-05",
            "kwota": "24600,00",
        },
    )
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        _zasiej_wpis_kpir_zakupu(conn, 7)
    finally:
        conn.close()

    odp = klient.post(
        "/kontrahenci/zaplata-bez-rachunku/cofnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "tok-cofnij-uwaga-kpir-0005",
            "wpis_id": str(_wpis_zaplaty(ustawienia)),
            "powod": "pomyłka",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "Cofnięto zapłatę bez rachunku 24\u202f600,00 zł" in odp.text
    assert "art. 22p ust. 2" in odp.text


@pokrywa_mutacje("cofnij_zaplate_bez_rachunku")
@DWA_TORY
def test_po_zaplacie_odpowiedz_podmienia_liste_i_formularz_cofniecia_z_wpis_id(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Po zapłacie odpowiedź niesie wynik w miejscu formularza zapłaty oraz podmienione przez `hx-swap-oob` bloki:
    „Do zapłaty” i cofnięcie. Formularz cofnięcia ma `wpis_id` nowego wpisu, a nie samą fakturę."""
    _zasiej(baza_ksiegowa)
    odp = klient.post(
        "/kontrahenci/zaplata-bez-rachunku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "7",
            "data_zaplaty": "2026-10-05",
            "kwota": "24600,00",
        },
    )

    assert odp.status_code == 200, odp.text
    assert '<div class="wynik">' in odp.text
    assert "Zapisano zapłatę bez rachunku 24\u202f600,00 zł z dnia 2026-10-05" in odp.text
    assert 'id="blok-do-zaplaty" hx-swap-oob="true"' in odp.text
    assert 'id="blok-do-cofniecia" hx-swap-oob="true"' in odp.text
    wpis = _wpis_zaplaty(ustawienia)
    assert 'action="/kontrahenci/zaplata-bez-rachunku/cofnij"' in odp.text
    assert (
        f'<option value="{wpis}">FV/ZAKUP/DUZA, Dostawca Testowy, zapłata 2026-10-05 24\u202f600,00 zł</option>' in odp.text
    )


@pokrywa_mutacje("cofnij_zaplate_bez_rachunku")
@DWA_TORY
def test_powtorka_cofniecia_tym_samym_tokenem_oddaje_wynik_po_usunieciu_wpisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Po cofnięciu wpis znika z listy cofnięć. Powtórka z tym samym tokenem ma oddać zapisany wynik, a nie 404
    z listy, bo sprawdzenie listy stoi wewnątrz operacji."""
    _zasiej(baza_ksiegowa)
    klient.post(
        "/kontrahenci/zaplata-bez-rachunku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "7",
            "data_zaplaty": "2026-10-05",
            "kwota": "24600,00",
        },
    )
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": "tok-cofnij-powtorka-0003",
        "wpis_id": str(_wpis_zaplaty(ustawienia)),
        "powod": "pomyłka",
    }
    pierwsze = klient.post("/kontrahenci/zaplata-bez-rachunku/cofnij", data=dane)
    assert "Cofnięto zapłatę bez rachunku 24\u202f600,00 zł" in pierwsze.text

    powtorka = klient.post("/kontrahenci/zaplata-bez-rachunku/cofnij", data=dane)

    assert powtorka.status_code == 200, powtorka.text
    assert "Cofnięto zapłatę bez rachunku 24\u202f600,00 zł" in powtorka.text
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert liczba(ustawienia, "SELECT count(*) FROM zaplata_bez_rachunku") == 0


@pokrywa_mutacje("zapisz_zaplate_bez_rachunku")
@DWA_TORY
def test_powtorka_zaplaty_tym_samym_tokenem_oddaje_wynik_po_zniknieciu_z_listy(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Faktura 14 999,99 zł zapłacona w całości wypada z „Do zapłaty”. Powtórka zapłaty tym samym tokenem ma oddać
    zapisany wynik, a nie 404 z listy, bo sprawdzenie listy stoi wewnątrz operacji."""
    _zasiej(baza_ksiegowa)
    _zasiej_fakture_ponizej_progu(baza_ksiegowa)
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": "tok-zaplata-powtorka-0005",
        "faktura_zakupu_id": "8",
        "data_zaplaty": "2026-10-05",
        "kwota": "14999,99",
    }
    pierwsza = klient.post("/kontrahenci/zaplata-bez-rachunku", data=dane)
    assert "Zapisano zapłatę bez rachunku 14\u202f999,99 zł" in pierwsza.text

    powtorka = klient.post("/kontrahenci/zaplata-bez-rachunku", data=dane)

    assert powtorka.status_code == 200, powtorka.text
    assert "Zapisano zapłatę bez rachunku 14\u202f999,99 zł" in powtorka.text
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert liczba(ustawienia, "SELECT count(*) FROM zaplata_bez_rachunku") == 1


@DWA_TORY
def test_cofniecie_nieistniejacego_wpisu_odmawia_bez_zapisu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Wpis, którego nie ma na liście cofnięć (tu id 999), to odmowa 400 bez zapisu. Zapis złożony wcześniej zostaje w bazie."""
    _zasiej(baza_ksiegowa)
    klient.post(
        "/kontrahenci/zaplata-bez-rachunku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "7",
            "data_zaplaty": "2026-10-05",
            "kwota": "24600,00",
        },
    )
    odp = klient.post(
        "/kontrahenci/zaplata-bez-rachunku/cofnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "tok-cofnij-obcy-0004",
            "wpis_id": "999",
            "powod": "pomyłka",
        },
    )

    assert odp.status_code == 400, odp.text
    assert "Tego wpisu nie ma wśród zapłat bez rachunku do cofnięcia." in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM zaplata_bez_rachunku") == 1


@DWA_TORY
def test_zaplata_bez_rachunku_za_fakture_w_walucie_obcej_pokazuje_ostrzezenie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """C038#9: strona pokazuje po zapisie gotówki za fakturę w EUR ostrzeżenie, że program nie liczy różnicy kursowej."""
    _zasiej(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.0000' WHERE id = 7")
    baza_ksiegowa.commit()

    odp = klient.post(
        "/kontrahenci/zaplata-bez-rachunku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "7",
            "data_zaplaty": "2026-10-05",
            "kwota": "24600,00",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "Zapłata bez rachunku za fakturę w walucie EUR: program nie liczy różnicy kursowej" in odp.text
    podstawa = "art. 15a ust. 7 ustawy o CIT" if forma_prawna == "sp_zoo" else "art. 24c ust. 7 ustawy o PIT"
    assert podstawa in odp.text


def test_komunikat_kosztu_na_stronie_to_tekst_adaptera(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _zasiej(baza_ksiegowa)
    odp = klient.get("/kontrahenci/komunikat-kosztu", params={"faktura_zakupu_id": "7"})
    assert odp.status_code == 200, odp.text

    koszt = polecenia.komunikat_kosztu_faktury(
        ustawienia.cfg, baza_ksiegowa, 7, kontekst=kontekst_testowy("komunikat na stronie")
    )
    assert koszt.tekst.splitlines()[0] in odp.text
    assert klient.get("/kontrahenci/komunikat-kosztu", params={"faktura_zakupu_id": "999"}).status_code == 404


@pokrywa_mutacje("zapisz_zaplate_bez_rachunku")
@DWA_TORY
def test_zaplata_bez_rachunku_bez_przeladowania_daje_komunikat_a_powtorka_nie_zapisuje(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    # Komunikat kosztu jest tylko w tej odpowiedzi, więc widok się nie przeładuje. Odpowiedź wymienia blok formularzy
    # na pusty ze świeżym tokenem, a ta sama wysyłka ze starym tokenem to powtórka: jeden wiersz, ten sam komunikat.
    _zasiej(baza_ksiegowa)
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "faktura_zakupu_id": "7",
        "data_zaplaty": "2026-10-05",
        "kwota": "24600,00",
    }

    odp = klient.post("/kontrahenci/zaplata-bez-rachunku", data=dane)

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert _KOMUNIKAT_ZAPLATY in odp.text
    assert f'value="{TOKEN}"' not in odp.text

    powtorka = klient.post("/kontrahenci/zaplata-bez-rachunku", data=dane)

    assert powtorka.status_code == 200, powtorka.text
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert _KOMUNIKAT_ZAPLATY in powtorka.text
    assert liczba(ustawienia, "SELECT count(*) FROM zaplata_bez_rachunku") == 1


def test_komunikat_kosztu_bez_przeladowania_na_stronie(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _zasiej(baza_ksiegowa)

    odp = klient.get("/kontrahenci/komunikat-kosztu", params={"faktura_zakupu_id": "7"})

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    koszt = polecenia.komunikat_kosztu_faktury(
        ustawienia.cfg, baza_ksiegowa, 7, kontekst=kontekst_testowy("komunikat kosztu bez przeładowania")
    )
    assert koszt.tekst.splitlines()[0] in odp.text


def test_zapisy_zaplaty_poza_lista_albo_z_zlym_polem_to_odmowa_bez_wiersza(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _zasiej(baza_ksiegowa)
    bazowe = {"csrf": csrf_sesji, "token_operacji": TOKEN}
    zaw = {**bazowe, "rachunek": _RACHUNEK_FAKTURY, "data_zlozenia": "2026-10-05"}
    zaplata = {**bazowe, "data_zaplaty": "2026-10-05"}

    assert klient.post("/kontrahenci/zaw-nr", data={**zaw, "faktura_zakupu_id": "999"}).status_code == 404
    assert klient.post("/kontrahenci/zaw-nr", data={**zaw, "faktura_zakupu_id": "7", "rachunek": " "}).status_code == 400
    assert klient.post(
        "/kontrahenci/zaw-nr", data={**zaw, "faktura_zakupu_id": "7", "data_zlozenia": "2026-13-05"}
    ).status_code == 400
    # Zły rachunek (nie NRB z 26 cyfr) odrzuca usługa, więc odpowiedź to 400 z jej komunikatem.
    assert klient.post(
        "/kontrahenci/zaw-nr", data={**zaw, "faktura_zakupu_id": "7", "rachunek": "PL 12 3456"}
    ).status_code == 400
    assert klient.post(
        "/kontrahenci/zaplata-bez-rachunku", data={**zaplata, "faktura_zakupu_id": "x", "kwota": "1"}
    ).status_code == 400
    for kwota in ("12,345", "0", "-5", ""):
        odp = klient.post(
            "/kontrahenci/zaplata-bez-rachunku", data={**zaplata, "faktura_zakupu_id": "7", "kwota": kwota}
        )
        assert odp.status_code == 400, kwota
    assert liczba(ustawienia, "SELECT count(*) FROM zawiadomienie_zaw_nr") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM zaplata_bez_rachunku") == 0


def test_strona_ma_formularze_zapisu_zaplaty_z_lista_do_zaplaty(klient, csrf_sesji, baza_ksiegowa):
    _zasiej(baza_ksiegowa)
    odp = klient.get("/kontrahenci")
    assert odp.status_code == 200, odp.text
    assert 'action="/kontrahenci/zaw-nr"' in odp.text
    assert 'action="/kontrahenci/zaplata-bez-rachunku"' in odp.text
    assert 'action="/kontrahenci/komunikat-kosztu"' in odp.text
    assert 'name="kwota"' in odp.text
    assert 'value="7">FV/ZAKUP/DUZA, ' in odp.text


def _fraza_identyfikatora(ustawienia) -> str:
    cfg = ustawienia.cfg
    return f"WYSLIJ {cfg.ksef_srodowisko_domyslne.upper()} {cfg.firma_nip}"


def test_strona_ma_formularz_identyfikatora_zbiorczego_z_fraza(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _zasiej(baza_ksiegowa)
    odp = klient.get("/kontrahenci")
    assert odp.status_code == 200, odp.text
    assert 'action="/kontrahenci/identyfikator-zbiorczy"' in odp.text
    assert 'name="faktury" value="7"' in odp.text
    assert _fraza_identyfikatora(ustawienia) in odp.text


@pokrywa_mutacje("wykonaj_ksef_identyfikator_zbiorczy")
@DWA_TORY
def test_identyfikator_zbiorczy_zlecany_workerowi_dopiero_po_frazie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    _zasiej(baza_ksiegowa)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "faktury": ["7", "8"]}

    bez_frazy = klient.post("/kontrahenci/identyfikator-zbiorczy", data={**dane, "potwierdzenie": "tak"})
    assert bez_frazy.status_code >= 400, bez_frazy.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0

    dane = {**dane, "potwierdzenie": _fraza_identyfikatora(ustawienia)}
    odp = klient.post("/kontrahenci/identyfikator-zbiorczy", data=dane)
    powtorka = klient.post("/kontrahenci/identyfikator-zbiorczy", data=dane)

    assert odp.status_code == powtorka.status_code == 200, odp.text
    # Jedno zadanie na token: powtórka dostaje pierwsze zadanie, bez drugiego wiersza.
    zadania = wiersze(ustawienia, "SELECT rodzaj, parametry FROM kolejka_zadan")
    assert len(zadania) == 1
    rodzaj, parametry = zadania[0]
    assert rodzaj == "ksef_identyfikator_zbiorczy"
    # Cały słownik: środowisko w zadaniu to to, które potwierdzono frazyą (domyślnie test), a nie tylko ids.
    assert json.loads(parametry) == {"faktury_zakupu_ids": [7, 8], "srodowisko": "test"}


@DWA_TORY
def test_identyfikator_zbiorczy_z_fraza_innego_srodowiska_odmawia_bez_zadania(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Wysyłka idzie na środowisko domyślne (test). Fraza dla produkcji to nie potwierdzenie tej wysyłki:
    odmowa przed kolejką, więc żadne zadanie nie powstaje."""
    _zasiej(baza_ksiegowa)
    odp = klient.post(
        "/kontrahenci/identyfikator-zbiorczy",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktury": ["7", "8"],
            "potwierdzenie": f"WYSLIJ PROD {ustawienia.cfg.firma_nip}",
        },
    )
    assert odp.status_code >= 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@DWA_TORY
def test_zaplata_gotowka_druga_rata_z_tego_samego_formularza_to_nowy_zapis_a_powtorka_nie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Faktura 24 600,00 zł, raty 10 000,00 zł i 5 000,00 zł (razem 15 000,00 zł ≤ 24 600,00 zł). Strona się nie
    przeładowuje, a formularz zostaje przy tym samym tokenie: druga rata z inną kwotą to nowy wpis, a powtórka
    pierwszej raty oddaje jej wynik i nie tworzy trzeciego wpisu."""
    _zasiej(baza_ksiegowa)
    rata = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "faktura_zakupu_id": "7",
        "data_zaplaty": "2026-10-05",
        "kwota": "10000,00",
    }
    pierwsza = klient.post("/kontrahenci/zaplata-bez-rachunku", data=rata)
    assert pierwsza.status_code == 200, pierwsza.text
    assert "HX-Refresh" not in pierwsza.headers

    druga = klient.post("/kontrahenci/zaplata-bez-rachunku", data={**rata, "kwota": "5000,00"})
    assert druga.status_code == 200, druga.text
    powtorka = klient.post("/kontrahenci/zaplata-bez-rachunku", data=rata)
    assert powtorka.status_code == 200, powtorka.text
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert wiersze(ustawienia, "SELECT data, kwota FROM zaplata_bez_rachunku") == [
        ("2026-10-05", "10000.00"),
        ("2026-10-05", "5000.00"),
    ]


def test_kafle_bialej_listy_licza_faktury_z_okresu_w_trzech_stanach(klient, csrf_sesji, baza_ksiegowa):
    """Okres strony 2026-10 (zegar testu). Ręcznie: jedna faktura z rachunkiem w wykazie (sprawdzone), dwie z rachunkiem
    poza wykazem (ostrzeżenie), trzy bez sprawdzenia (niesprawdzone). Każda faktura 18 450,00 zł, ponad próg 15 000 zł."""
    stany = {21: 1, 22: 0, 23: 0, 24: None, 25: None, 26: None}
    for faktura_id, przypisany in stany.items():
        wstaw_fakture_zakupu(
            baza_ksiegowa,
            faktura_id=faktura_id,
            nr_ksef=f"KSEF-PAZ-{faktura_id}",
            numer=f"FV/PAZ/{faktura_id}",
            netto="15000.00",
            vat="3450.00",
            brutto="18450.00",
            data_wystawienia="2026-10-05",
        )
        if przypisany is not None:
            baza_ksiegowa.execute(
                "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, "
                "przypisany, faktura_zakupu_id) VALUES ('1112223344', '61 1090 1014 0000 0712 1981 2874', "
                "'61109010140000071219812874', '2026-10-05', ?, ?)",
                (przypisany, faktura_id),
            )
    baza_ksiegowa.commit()

    odp = klient.get("/kontrahenci")
    assert odp.status_code == 200, odp.text
    assert 'id="kafel-sprawdzone">1<' in odp.text
    assert 'id="kafel-ostrzezenie">2<' in odp.text
    assert 'id="kafel-niesprawdzone">3<' in odp.text


def _zasiej_fakture_ponizej_progu(baza) -> None:
    """Faktura 14 999,99 zł (id 8) poniżej progu 15 000 zł, z wpisem rejestru VAT jak w `_zasiej`."""
    wstaw_fakture_zakupu(
        baza,
        faktura_id=8,
        nr_ksef="KSEF-ZAKUP-8",
        numer="FV/ZAKUP/MALA",
        netto="14999.99",
        vat="0.00",
        brutto="14999.99",
        data_wystawienia="2026-10-05",
    )
    baza.execute(
        "INSERT INTO rejestr_vat_zakup (okres, faktura_zakupu_id, nazwa_dostawcy, dowod_zakupu, data_zakupu, "
        "prawo_do_odliczenia) VALUES ('2026-10', 8, 'Dostawca Testowy', 'FV/ZAKUP/MALA', '2026-10-05', 'pelne')"
    )
    baza.commit()


@DWA_TORY
def test_faktura_ponizej_progu_z_listy_strony_dostaje_zaplate_i_sprawdzenie_rachunku(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Faktura 14 999,99 zł jest poniżej progu 15 000 zł, ale strona ją pokazuje (`pobierz_do_zaplaty`), więc zapłata
    gotówką i sprawdzenie rachunku z tej strony muszą dać 200 i zostawić wpis: `zaplata_bez_rachunku` i zadanie
    `rachunek_dostawcy_sprawdz`. Trasy szukały faktury w liście progowej, więc przed poprawką dawały 404."""
    _zasiej(baza_ksiegowa)
    _zasiej_fakture_ponizej_progu(baza_ksiegowa)

    # Sprawdzenie najpierw: po pełnej gotówce faktura poniżej progu znika z listy, bo nie ma już czego sprawdzać.
    sprawdzenie = klient.post(
        "/kontrahenci/sprawdz-rachunek",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu_id": "8",
            "rachunek": _RACHUNEK_FAKTURY,
        },
    )
    assert sprawdzenie.status_code == 200, sprawdzenie.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, parametry FROM kolejka_zadan")
    assert [rodzaj for rodzaj, _ in zadania] == ["rachunek_dostawcy_sprawdz"]
    assert json.loads(zadania[0][1])["faktura_zakupu_id"] == 8

    zaplata = klient.post(
        "/kontrahenci/zaplata-bez-rachunku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "tok-zaplata-ponizej-0001",
            "faktura_zakupu_id": "8",
            "data_zaplaty": "2026-10-05",
            "kwota": "14999,99",
        },
    )
    assert zaplata.status_code == 200, zaplata.text
    assert "Zapisano zapłatę bez rachunku" in zaplata.text
    assert wiersze(ustawienia, "SELECT faktura_zakupu_id, data, kwota FROM zaplata_bez_rachunku") == [
        (8, "2026-10-05", "14999.99")
    ]


@DWA_TORY
def test_pomylkowa_zaplata_ponizej_progu_cofa_sie_ze_strony(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Faktura 14 999,99 zł poniżej progu, opłacona w całości przez pomyłkę: wypada z „Do zapłaty”, więc strona
    pokazuje ją na liście do cofnięcia (`pobierz_faktury_z_zaplata_bez_rachunku`) i cofnięcie zdejmuje wpis. Przed
    poprawką cofnięcie szukało faktury w „Do zapłaty”, więc dawało 404."""
    _zasiej(baza_ksiegowa)
    _zasiej_fakture_ponizej_progu(baza_ksiegowa)
    zaplata = klient.post(
        "/kontrahenci/zaplata-bez-rachunku",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "tok-zaplata-ponizej-0002",
            "faktura_zakupu_id": "8",
            "data_zaplaty": "2026-10-05",
            "kwota": "14999,99",
        },
    )
    assert zaplata.status_code == 200, zaplata.text

    strona = klient.get("/kontrahenci")
    assert strona.status_code == 200, strona.text
    wpis = _wpis_zaplaty(ustawienia)
    assert f'<option value="{wpis}">FV/ZAKUP/MALA, Dostawca Testowy, zapłata 2026-10-05 14\u202f999,99 zł</option>' in strona.text

    odp = klient.post(
        "/kontrahenci/zaplata-bez-rachunku/cofnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "tok-cofnij-ponizej-0002",
            "wpis_id": str(_wpis_zaplaty(ustawienia)),
            "powod": "pomyłka",
        },
    )
    assert odp.status_code == 200, odp.text
    assert "Cofnięto zapłatę bez rachunku 14\u202f999,99 zł" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM zaplata_bez_rachunku") == 0
    assert 'id="blok-do-cofniecia" hx-swap-oob="true"' in odp.text


@DWA_TORY
def test_pusta_lista_do_zaplaty_mowi_ze_zadna_faktura_nie_czeka(klient, csrf_sesji, ustawienia, forma_prawna):
    """Bez faktur zakupu strona mówi, że żadna nie czeka na zapłatę. Lista obejmuje każdą fakturę do zapłaty, więc
    zdanie nie mówi o samym sprawdzeniu rachunku."""
    odp = klient.get("/kontrahenci")
    assert odp.status_code == 200, odp.text
    assert "Żadna faktura zakupu nie czeka na zapłatę." in odp.text
    assert "Brak faktur czekających na sprawdzenie rachunku." not in odp.text


@DWA_TORY
def test_faktura_bez_nip_sprzedawcy_ma_pusta_komorke_i_bez_sprawdzenia_rachunku(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    """Faktura bez NIP sprzedawcy (import usług) zostaje na liście „Do zapłaty” z pustą komórką NIP, bez
    formularza sprawdzenia rachunku. Trasa też odmawia zlecenia dla takiej faktury, zanim pójdzie do kolejki."""
    wstaw_fakture_zakupu(
        baza_ksiegowa,
        faktura_id=9,
        nr_ksef="KSEF-ZAKUP-9",
        numer="FV/ZAKUP/BEZ-NIP",
        netto="500.00",
        vat="0.00",
        brutto="500.00",
        data_wystawienia="2026-10-05",
        sprzedawca_nip=None,
    )
    odp = klient.get("/kontrahenci")
    assert odp.status_code == 200, odp.text
    assert "FV/ZAKUP/BEZ-NIP" in odp.text
    assert '<td data-label="NIP"></td>' in odp.text
    assert 'action="/kontrahenci/sprawdz-rachunek"' not in odp.text

    zlecenie = klient.post(
        "/kontrahenci/sprawdz-rachunek",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_zakupu_id": "9", "rachunek": _RACHUNEK_FAKTURY},
    )
    assert zlecenie.status_code == 400, zlecenie.text
    assert "Faktura nie ma NIP sprzedawcy" in zlecenie.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@DWA_TORY
def test_faktura_vat_rr_nie_trafia_na_liste_do_zaplaty(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Faktura VAT RR idzie torem rolnika (`vat_rr`), więc nie ma jej na liście „Do zapłaty”. Zwykła faktura
    zakupu z tego samego dnia zostaje na liście, więc brak RR nie jest skutkiem pustej listy."""
    _zasiej(baza_ksiegowa)
    wstaw_fakture_zakupu(
        baza_ksiegowa,
        faktura_id=30,
        nr_ksef="KSEF-ZAKUP-30",
        numer="RR/2027/0001",
        netto="10000.00",
        vat="0.00",
        brutto="10700.00",
        data_wystawienia="2027-04-15",
    )
    # Rolnik i faktura RR z numerem zakupu wystawienia, jak zapisuje wystawienie RR (migracja 0244).
    baza_ksiegowa.execute(
        "INSERT INTO rolnik_ryczaltowy (nazwa, adres, pesel, nip, rachunek, data_oswiadczenia, wskazany_w_ksef) "
        "VALUES ('Jan Kowalski', 'Wieś 1', '44051401458', NULL, '10203040506070809010111213', '2027-01-02', 0)"
    )
    baza_ksiegowa.execute(
        "INSERT INTO faktura_rr (rolnik_id, rok, numer_kolejny, numer, data_nabycia, data_wystawienia, "
        "zwiazane_z_dostawa, produkt, jednostka, ilosc, cena_jednostkowa, wartosc_netto, stawka_zwrotu, "
        "kwota_zwrotu, wartosc_brutto, faktura_zakupu_wystawienia_id) VALUES (1, 2027, 1, 'RR/2027/0001', "
        "'2027-04-15', '2027-04-15', 1, 'Pszenica', 't', '10', '1000.00', '10000.00', '0.07', '700.00', "
        "'10700.00', 30)"
    )
    baza_ksiegowa.commit()

    strona = klient.get("/kontrahenci")

    assert strona.status_code == 200, strona.text
    assert 'value="7">FV/ZAKUP/DUZA, ' in strona.text
    assert "RR/2027/0001" not in strona.text


def test_karta_bez_historii_ze_statusem_jest_oznaczona_i_nie_pokazuje_daty(klient, csrf_sesji, baza_ksiegowa):
    """Karta ze statusem sprzed historii sprawdzeń: strona pokazuje „data nieznana” i plakietkę „zweryfikowany dawno”,
    a nie datę z karty udającą sprawdzenie.

    MUTACJA-DOWOD: `przestarzaly=False` dla przypadku bez `data_statusu` — plakietka znika.
    """
    _zasiej(baza_ksiegowa)
    baza_ksiegowa.execute("DELETE FROM status_vat_dostawcy_na_dzien WHERE nip = '1112223344'")
    baza_ksiegowa.commit()

    odp = klient.get("/kontrahenci")

    assert "data nieznana" in odp.text
    assert "zweryfikowany dawno" in odp.text
    assert "2026-07-01 (92 dni temu)" not in odp.text
