"""Ekran „Bank” na stronie: widok = te same funkcje adaptera co
okno, mutacje (dopasowanie, rozstrzygnięcie, domknięcie rozrachunków,
import MT940) zostawiają skutek w bazie i w `dane/eksport/`, drugi
POST z tym samym tokenem to jeden skutek, upload MT940 ma limit
1 MiB, odmawia plików obcych i uszkodzonych, a po błędzie nie zostawia
niczego na dysku.

MUTACJA-DOWOD: w `web/trasy/bank.py` limit w
`EKRAN.limity_wgrywania` podniesiony o ponad 136 KiB (200 KiB ponad limit minus narzut 64 KiB) oraz usunięte
`rozszerzenia=ROZSZERZENIA_MT940` → czerwone
`test_upload_za_duzego_pliku_to_413_i_nic_w_bazie` i
`test_upload_obcego_rozszerzenia_to_415`; po cofnięciu zielone. Trzecia
mutacja (jedna gałąź): usunięty warunek toru w `domknij_rozrachunki`
(`dostepny(TOR_KSIEGI_HANDLOWE, …)`) → czerwony
`test_widok_banku_zgodny_z_adapterem[jdg]` (trasa nie odpowiada 404).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.ksiegi import osoba
from eliczydlo.klienci import polecenia
from eliczydlo.kursy import nbp
from eliczydlo.podatki import mikrorachunek
from eliczydlo.uslugi import kolejka
from eliczydlo.worker import petla as worker_petla
from eliczydlo.web.ekrany import LIMIT_MT940
from tests.conftest import NIP_TESTOWY, REPO_ROOT, oznacz_profil_vat, wstaw_rachunek_wlasny_domyslny
from tests.test_bank_108g_status import NIP_A, _zakup
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje, _rachunek_wlasny
from tests.test_bank_roznice_kursowe import _faktura_sprzedazy_zagraniczna, _faktura_zakupu_zagraniczna, _srodek_przyjety
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import OKRES, TOKEN, kontekst, tekst_strony

FIXTURE_20 = REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta"


def _wyciagi(ustawienia) -> list:
    return sorted((ustawienia.cfg.sciezka("biezace") / "bank" / "wyciagi").glob("*"))


def _wgraj(klient, csrf, nazwa, tresc, token=TOKEN, okres=OKRES):
    return klient.post(
        "/bank/mt940",
        data={"csrf": csrf, "token_operacji": token, "okres": okres},
        files={"plik": (nazwa, tresc, "application/octet-stream")},
    )


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_widok_banku_zgodny_z_adapterem(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("500.00"), opis="przelew bez tytulu fala3")
    stan = polecenia.pobierz_stan_rozliczenia_miesiaca(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    pozycje = polecenia.pobierz_nierozliczone_pozycje_wyciagu(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    assert pozycje
    odp = klient.get(f"/bank?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    for krok in stan.kroki:
        assert f"{krok.nazwa}: {krok.status}" in tekst
    for p in pozycje:
        assert p.opis in tekst and p.data_waluty.isoformat() in tekst
    assert "500,00 zł" in tekst
    # Tor ksiąg handlowych: dodatkowy przycisk; dla KPiR go nie ma i trasa odmawia 404.
    assert ('action="/bank/domknij-rozrachunki"' in odp.text) == (forma_prawna == "sp_zoo")
    odmowa = klient.post("/bank/domknij-rozrachunki", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    assert (odmowa.status_code == 404) == (forma_prawna == "jdg")


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_formularz_zaliczki_z_wyciagu_tylko_dla_ksiag_handlowych(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Zwrot albo dopłata zaliczki na stronie ma pola jak w oknie. Tor ksiąg handlowych: formularz jest tylko dla
    spółki, a dla KPiR trasa odmawia 404, tak jak przycisk w oknie."""
    odp = klient.get(f"/bank?okres={OKRES}")
    assert odp.status_code == 200
    assert ('action="/bank/zaliczka-z-wyciagu"' in odp.text) == (forma_prawna == "sp_zoo")
    if forma_prawna == "sp_zoo":
        assert 'id="zal-pozycja_id"' in odp.text and 'id="zal-faktura_id"' in odp.text
        assert 'id="wynik-zaliczki"' in odp.text


@pokrywa_mutacje("dopasuj_wyciag_i_eksportuj")
def test_dopasowanie_automatyczne_zapisuje_dopasowanie_i_eksport(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Rachunek własny "PL0" w PLN: dopasowanie porownuje kwoty tylko w walucie rachunku.
    baza_ksiegowa.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL0', NULL, 'PLN', 'recznie', 1, 0)"
    )
    baza_ksiegowa.commit()
    faktura_id = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/1")
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1 dziekuje")
    niepewna_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("77.00"), opis="nikt nie wie za co fala3")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN}
    pierwszy = klient.post("/bank/dopasuj", data=dane)
    drugi = klient.post("/bank/dopasuj", data=dane)
    assert pierwszy.status_code == drugi.status_code == 200
    assert "Dopasowano automatycznie: 1" in tekst_strony(pierwszy)
    assert "nic nie zapisano drugi raz" in drugi.text
    wiersz = baza_ksiegowa.execute(
        "SELECT faktura_sprzedazy_id, pewnosc_dopasowania FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()
    assert tuple(wiersz) == (faktura_id, "pewne")
    assert baza_ksiegowa.execute(
        "SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (niepewna_id,)
    ).fetchone()[0] is None
    eksport = (ustawienia.cfg.sciezka("eksport") / "wyciagi-2026.csv").read_text(encoding="utf-8")
    assert "Zaplata za FV/2026/1 dziekuje" in eksport


@pokrywa_mutacje("zatwierdz_dopasowanie", "oznacz_bez_dopasowania")
def test_rozstrzygniecie_pozycji_zapisuje_dopasowanie_albo_brak(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Walutę wyciągu program bierze z kartoteki rachunku, więc rachunek PL0 w PLN musi istnieć.
    _rachunek_pl0(baza_ksiegowa)
    faktura_id = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/2")
    do_faktury = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1230.00"), opis="wplata bez tytulu fala3")
    bez_dopasowania = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("12.34"), opis="oplata bankowa fala3")

    odp = klient.post(
        "/bank/rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "pozycja_id": str(do_faktury),
            "wybor": "sprzedaz",
            "faktura_id": str(faktura_id),
        },
    )
    assert odp.status_code == 200 and "dopasowana do faktury sprzedaz" in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT faktura_sprzedazy_id, pewnosc_dopasowania FROM wyciag_pozycja WHERE id = ?", (do_faktury,)
    ).fetchone()
    assert tuple(wiersz) == (faktura_id, "pewne")
    assert "wplata bez tytulu fala3" in (ustawienia.cfg.sciezka("eksport") / "wyciagi-2026.csv").read_text(encoding="utf-8")

    odp = klient.post(
        "/bank/rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "b",
            "pozycja_id": str(bez_dopasowania),
            "wybor": "brak",
        },
    )
    assert odp.status_code == 200 and "brak dopasowania" in odp.text
    zapisane = baza_ksiegowa.execute(
        "SELECT pozycja_id FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (bez_dopasowania,)
    ).fetchall()
    assert len(zapisane) == 1
    # Ta sama pozycja z innym tokenem: odmowa domeny jako komunikat, bez drugiego wiersza.
    ponowna = klient.post(
        "/bank/rozstrzygnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "c", "pozycja_id": str(bez_dopasowania), "wybor": "brak"},
    )
    # Odmowa jako zdanie po polsku (bez nazwy wyjątku): pozycja ma już rozstrzygnięcie.
    assert ponowna.status_code == 200 and "ma już zapisane rozstrzygnięcie" in ponowna.text
    assert "Error" not in ponowna.text
    assert baza_ksiegowa.execute(
        "SELECT count(*) FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (bez_dopasowania,)
    ).fetchone()[0] == 1


@pokrywa_mutacje("zatwierdz_dopasowanie")
def test_rozstrzygniecie_z_rachunku_walutowego_zleca_kurs_workerowi(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Strona nie ma sieci: zapłata z rachunku w euro idzie do kolejki (`bank_rozstrzygnij`), a `nbp.pobierz` nie jest
    wołany w procesie strony. Worker z atrapą NBP zapisuje przypisanie raz."""
    _remanent_2026(baza_ksiegowa)
    _rachunek_wlasny(baza_ksiegowa, "PL1", "EUR")
    faktura_id = _faktura_sprzedazy_zagraniczna(baza_ksiegowa)
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa, rachunek_wlasny="PL1", kwota=Decimal("1000.00"), data_waluty="2026-09-20", opis="FV/2026/1"
    )

    def nie_w_procesie_strony(*_args, **_kwargs):
        raise AssertionError("proces strony nie pyta NBP")

    monkeypatch.setattr(nbp, "pobierz", nie_w_procesie_strony)
    odp = klient.post(
        "/bank/rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "pozycja_id": str(pozycja_id),
            "wybor": "sprzedaz",
            "faktura_id": str(faktura_id),
        },
    )
    assert odp.status_code == 200
    zadanie = kolejka.stan(baza_ksiegowa, TOKEN)
    assert zadanie is not None and zadanie.rodzaj == "bank_rozstrzygnij" and zadanie.stan == "oczekuje"
    assert baza_ksiegowa.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None

    def atrapa_nbp(waluta: str, dzien: date, client=None) -> nbp.WynikKursu:
        return nbp.WynikKursu(
            waluta=waluta,
            na_dzien=dzien,
            kurs=Decimal("4.2500"),
            tabela="200/A/NBP/2026",
            data_publikacji=date(2026, 9, 18),
        )

    monkeypatch.setattr(nbp, "pobierz", atrapa_nbp)
    worker_petla.wykonaj(ustawienia.cfg, baza_ksiegowa, zadanie)
    assert baza_ksiegowa.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == faktura_id
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)).fetchone()[0] == 1


@pokrywa_mutacje("uzupelnij_roznice_kursowa")
def test_roznica_za_srodek_zlotowa_bez_zgody_odmawia_a_po_zgodzie_koryguje_wartosc_srodka(
    klient, csrf_sesji, baza_ksiegowa
):
    """Zapłata z rachunku w złotych 783,00 zł za 180,00 EUR, środek przyjęty 12.10, zapłata też 12.10. Różnica
    783,00 - 775,80 = 7,20 zł koryguje cenę nabycia (art. 22g ust. 5), więc bez zgody strona odmawia, a po zgodzie
    wiersz powstaje bez wpisu KPiR, a ostrzeżenie z kwotą 7,20 zł zostaje na ekranie (bez przeładowania, które by je zgubiło).
    Rachunek PL0 jest w złotych, więc kurs NBP nie jest potrzebny i zlecenie idzie od razu, bez kolejki."""
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    faktura_id = _faktura_zakupu_zagraniczna(baza_ksiegowa)
    _srodek_przyjety(baza_ksiegowa, faktura_id, "2026-10-12")
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-783.00"), data_waluty="2026-10-12", opis="Zaplata DA-0001")
    baza_ksiegowa.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = ?, pewnosc_dopasowania = 'pewne' WHERE id = ?",
        (faktura_id, pozycja_id),
    )
    dane = {"csrf": csrf_sesji, "pozycja_id": str(pozycja_id), "kwota_waluty": "180,00"}

    bez_zgody = klient.post("/bank/roznica-uzupelnij", data={**dane, "token_operacji": TOKEN})
    assert bez_zgody.status_code == 200
    assert "--potwierdz-srodek" in bez_zgody.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)).fetchone()[0] == 0

    po_zgodzie = klient.post(
        "/bank/roznica-uzupelnij", data={**dane, "token_operacji": TOKEN + "b", "potwierdz_srodek": "tak"}
    )
    assert po_zgodzie.status_code == 200
    # Od korekty wartości środka (plan61, f675b44d1) różnica idzie w wartość początkową środka, a nie w ostrzeżenie.
    assert "OSTRZEŻENIE" not in po_zgodzie.text
    korekta = baza_ksiegowa.execute(
        "SELECT korekta_srodka, korekta_srodka_id FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()
    assert Decimal(str(korekta[0])) == Decimal("7.20") and korekta[1] is not None
    wiersz = baza_ksiegowa.execute(
        "SELECT wartosc_nbp_pln, wartosc_platnosci_pln, kpir_wpis_id FROM roznica_kursowa WHERE pozycja_id = ?",
        (pozycja_id,),
    ).fetchall()
    assert [tuple(w) for w in wiersz] == [("775.80", "783.00", None)]


@pokrywa_mutacje("zatwierdz_dopasowanie")
def test_rozstrzygniecie_z_nieistniejaca_faktura_odmawia_bez_zlecenia_i_bez_500(klient, csrf_sesji, baza_ksiegowa):
    """Id faktury, której nie ma, odmawia jak każda odmowa tej trasy: komunikat z tym id na ekranie, bez zadania w kolejce,
    bez zapisu i bez zużycia tokenu. Sprawdzenie kursu przed zapisem nie może rzucić wyjątku, który strona zamieniłaby w 500."""
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1230.00"), opis="wplata bez faktury")
    odp = klient.post(
        "/bank/rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "pozycja_id": str(pozycja_id),
            "wybor": "sprzedaz",
            "faktura_id": "999999",
        },
    )
    assert odp.status_code == 200
    assert "999999" in odp.text
    assert kolejka.stan(baza_ksiegowa, TOKEN) is None
    assert baza_ksiegowa.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None


_ADRES_BANKU = f"https://testserver/bank?okres={OKRES}"


def _remanent_2026(baza_ksiegowa) -> None:
    """Remanent początkowy 2026: bez niego KPiR nie przyjmuje wpisu różnicy kursowej."""
    from eliczydlo.kpir import model as kpir_model

    if not kpir_model.czy_remanent_istnieje(baza_ksiegowa, 2026):
        kpir_model.zapisz_remanent_poczatkowy(
            baza_ksiegowa, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
        )


def _rachunek_pl0(baza_ksiegowa) -> None:
    """Rachunek własny "PL0" w PLN: dopasowanie porównuje kwoty tylko w walucie rachunku."""
    baza_ksiegowa.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL0', NULL, 'PLN', 'recznie', 1, 0)"
    )
    baza_ksiegowa.commit()


@pokrywa_mutacje("dopasuj_wyciag_i_eksportuj")
def test_dopasowanie_z_pozycja_do_przejrzenia_zostaje_na_ekranie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Pozycja bez propozycji idzie do ręcznego rozstrzygnięcia. Jej wykaz jest w odpowiedzi, a widok się nie
    przeładowuje (`HX-Refresh` zgubiłby wykaz), tylko zostaje odsyłacz „Odśwież widok” do tego okresu."""
    _rachunek_pl0(baza_ksiegowa)
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("77.00"), opis="nikt nie wie za co fala4")
    odp = klient.post(
        "/bank/dopasuj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN},
        headers={"HX-Current-URL": _ADRES_BANKU},
    )
    assert odp.status_code == 200, odp.text
    assert "Do ręcznego rozstrzygnięcia: 1." in odp.text
    assert "nikt nie wie za co fala4" in odp.text
    assert "HX-Refresh" not in odp.headers
    assert f'href="/bank?okres={OKRES}"' in odp.text
    # Skutek w bazie: pozycja bez propozycji nie dostaje faktury, zostaje do rozstrzygnięcia.
    assert baza_ksiegowa.execute(
        "SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()[0] is None


@pokrywa_mutacje("dopasuj_wyciag_i_eksportuj")
def test_dopasowanie_bez_pozycji_do_przejrzenia_przeladowuje_widok(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _rachunek_pl0(baza_ksiegowa)
    faktura_id = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/4")
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/4 dziekuje")
    odp = klient.post("/bank/dopasuj", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    assert odp.status_code == 200, odp.text
    assert "Dopasowano automatycznie: 1. Do ręcznego rozstrzygnięcia: 0." in tekst_strony(odp)
    assert odp.headers.get("HX-Refresh") == "true"
    assert baza_ksiegowa.execute(
        "SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()[0] == faktura_id


@pokrywa_mutacje("zatwierdz_dopasowanie")
def test_rozstrzygniecie_z_ostrzezeniem_zostaje_na_ekranie_z_odsylaczem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Dopisek kontroli zakupu (art. 108g) jest w odpowiedzi i nie przeładowuje strony: bez `HX-Refresh`
    zostaje na ekranie, z odsyłaczem „Odśwież widok” do tego samego okresu. Usługa jest prawdziwa, więc test
    sprawdza też skutek w bazie: faktura zakupu jest przypisana do pozycji wyciągu."""
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    faktura_id = _zakup(baza_ksiegowa, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    kontrahenci_cache.zapisz_status_na_dzien(
        baza_ksiegowa, nip=NIP_A, dzien=date(2027, 1, 4), status_vat="Czynny", request_id="REQ-WEB-ROZSTRZYG"
    )
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa, kwota=Decimal("-24600.00"), opis="Przelew bez numeru", data_waluty="2027-01-04"
    )
    odp = klient.post(
        "/bank/rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "pozycja_id": str(pozycja_id),
            "wybor": "zakup",
            "faktura_id": str(faktura_id),
            # Faktura ponad progiem MPP bez czytelnego XML: program pyta o MPP, zamiast zgadywać (odpowiedź „nie”).
            "mpp": "nie",
        },
        headers={"HX-Current-URL": _ADRES_BANKU},
    )
    assert odp.status_code == 200, odp.text
    assert "art. 108g" in odp.text
    assert "HX-Refresh" not in odp.headers
    assert f'href="/bank?okres={OKRES}"' in odp.text
    assert baza_ksiegowa.execute(
        "SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()[0] == faktura_id


@pokrywa_mutacje("zatwierdz_dopasowanie")
def test_rozstrzygniecie_bez_uwag_przeladowuje_widok(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Samo potwierdzenie bez uwag przeładowuje widok (`HX-Refresh`), jak dotąd."""
    _rachunek_pl0(baza_ksiegowa)
    faktura_id = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/3")
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1230.00"), opis="wplata bez uwag fala3")
    odp = klient.post(
        "/bank/rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "pozycja_id": str(pozycja_id),
            "wybor": "sprzedaz",
            "faktura_id": str(faktura_id),
        },
    )
    assert odp.status_code == 200 and "dopasowana do faktury sprzedaz" in odp.text
    assert odp.headers.get("HX-Refresh") == "true"


@pokrywa_mutacje("ustaw_date_zlecenia")
def test_data_zlecenia_dla_pozycji_bez_faktury_zakupu_to_odmowa_bez_zapisu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona ma tę samą usługę co CLI: pozycja bez faktury zakupu nie dostaje daty zlecenia, a odmowa
    domeny wraca jako zdanie po polsku."""
    bez_faktury = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("12.34"), opis="oplata bankowa data-zlecenia")

    odp = klient.post(
        "/bank/data-zlecenia",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "pozycja_id": str(bez_faktury), "data_zlecenia": "2026-12-10"},
    )

    assert odp.status_code == 200 and "dotyczy tylko zapłaty za fakturę zakupu" in odp.text
    assert baza_ksiegowa.execute(
        "SELECT data_zlecenia FROM wyciag_pozycja WHERE id = ?", (bez_faktury,)
    ).fetchone()[0] is None


def test_rozstrzygniecie_ze_zlym_ksztaltem_pol_to_400_przed_zuzyciem_tokenu(klient, csrf_sesji):
    baza = {"csrf": csrf_sesji, "token_operacji": TOKEN, "pozycja_id": "1"}
    assert klient.post("/bank/rozstrzygnij", data={**baza, "wybor": "sprzedaz"}).status_code == 400
    assert klient.post("/bank/rozstrzygnij", data={**baza, "wybor": "zakup", "faktura_id": "x"}).status_code == 400
    assert klient.post("/bank/rozstrzygnij", data={**baza, "wybor": "cokolwiek"}).status_code == 400
    assert klient.post("/bank/rozstrzygnij", data={**baza, "pozycja_id": "abc", "wybor": "brak"}).status_code == 400


@pokrywa_mutacje("domknij_rozrachunki_z_wyciagu")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_domkniecie_rozrachunkow_zapisuje_dekret_wplaty(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
    from eliczydlo.uslugi import ksiegi_dokumenty
    from tests.test_uslugi_ksiegi_dokumenty import _TERMIN, _wstaw_fakture_sprzedazy, _wstaw_pozycje_wyciagu

    start, koniec = date(2027, 1, 1), date(2027, 12, 31)
    uslugi_ksiegi.otworz_okres_obrotowy(baza_ksiegowa, kontekst=kontekst(), nazwa="2027", data_od=start, data_do=koniec)
    osoba.ustal(baza_ksiegowa, nazwa="Anna Testowa", od=start)
    uslugi_ksiegi.zasiej_plan_kont(baza_ksiegowa, kontekst=kontekst(), obowiazuje_od=start)
    faktura_id = _wstaw_fakture_sprzedazy(baza_ksiegowa)
    zadekretowana = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst(), faktura_id=faktura_id, termin=_TERMIN
    )
    pozycja_id = _wstaw_pozycje_wyciagu(baza_ksiegowa, faktura_id=faktura_id)
    przed = baza_ksiegowa.execute("SELECT count(*) FROM rozliczenie_rozrachunku").fetchone()[0]

    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN}
    pierwszy = klient.post("/bank/domknij-rozrachunki", data=dane)
    drugi = klient.post("/bank/domknij-rozrachunki", data=dane)
    assert pierwszy.status_code == drugi.status_code == 200
    assert "Domknięto rozrachunków: 1" in pierwszy.text
    assert "nic nie zapisano drugi raz" in drugi.text
    wiersze = baza_ksiegowa.execute(
        "SELECT rozrachunek_id, wyciag_pozycja_id FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ?",
        (pozycja_id,),
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [(zadekretowana.rozrachunek_id, pozycja_id)]
    assert baza_ksiegowa.execute("SELECT count(*) FROM rozliczenie_rozrachunku").fetchone()[0] == przed + 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_domkniecie_z_pominieta_pozycja_zostaje_na_ekranie_z_powodem(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Pozycja pominięta z powodem jest w odpowiedzi i nie przeładowuje strony: bez `HX-Refresh` powód
    zostaje na ekranie, z odsyłaczem „Odśwież widok” do tego okresu."""
    pominieta = SimpleNamespace(pozycja_id=14, powod="brak rozrachunku do zamknięcia")
    monkeypatch.setattr(
        polecenia,
        "domknij_rozrachunki_z_wyciagu",
        lambda cfg, conn, **kwargs: SimpleNamespace(domkniete=(1, 2), pominiete=(pominieta,)),
    )
    odp = klient.post(
        "/bank/domknij-rozrachunki",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN},
        headers={"HX-Current-URL": _ADRES_BANKU},
    )
    assert odp.status_code == 200, odp.text
    assert "Domknięto rozrachunków: 2. Pozycja 14 pominięta: brak rozrachunku do zamknięcia" in odp.text
    assert "HX-Refresh" not in odp.headers
    assert f'href="/bank?okres={OKRES}"' in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_domkniecie_bez_pominietych_przeladowuje_widok(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    monkeypatch.setattr(
        polecenia,
        "domknij_rozrachunki_z_wyciagu",
        lambda cfg, conn, **kwargs: SimpleNamespace(domkniete=(1,), pominiete=()),
    )
    odp = klient.post("/bank/domknij-rozrachunki", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    assert odp.status_code == 200, odp.text
    assert "Domknięto rozrachunków: 1." in odp.text
    assert odp.headers.get("HX-Refresh") == "true"


@pokrywa_mutacje("ksieguj_ruch_zaliczki_z_wyciagu")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zaliczka_z_wyciagu_odmawia_bez_pozycji_i_zapisu_nie_ma(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona zwrotu zaliczki woła tę samą usługę co CLI. Brak pozycji wyciągu to odmowa domeny przed
    zapisem: komunikat na stronie, zero dekretów. Kształt pól (nie-liczba) to 400 przed tokenem."""
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    start, koniec = date(2027, 1, 1), date(2027, 12, 31)
    uslugi_ksiegi.otworz_okres_obrotowy(baza_ksiegowa, kontekst=kontekst(), nazwa="2027", data_od=start, data_do=koniec)
    uslugi_ksiegi.zasiej_plan_kont(baza_ksiegowa, kontekst=kontekst(), obowiazuje_od=start)
    dekrety_przed = baza_ksiegowa.execute("SELECT count(*) FROM dekret").fetchone()[0]
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "pozycja_id": "999", "faktura_id": "1"}

    odp = klient.post("/bank/zaliczka-z-wyciagu", data=dane)

    assert odp.status_code == 200
    assert "pozycji wyciągu #999" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert klient.post("/bank/zaliczka-z-wyciagu", data={**dane, "pozycja_id": "x"}).status_code == 400


# --- domknięcie zobowiązania w walucie obcej (art. 15a CIT) ------------------

_IBAN_WLASNY = "PL61109010140000071219812874"
_TERMIN_EUR = date(2027, 3, 24)
_ZAPLATA_EUR = date(2027, 3, 20)


def _zadekretowany_zakup_eur(cfg, conn) -> tuple[int, int]:
    """Zakup 1000,00 EUR netto i 230,00 EUR VAT po kursie 4,3100 z dnia powstania
    (zobowiązanie 1230 x 4,31 = 5301,30 zł), zadekretowany w spółce z rachunkiem w złotych."""
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
    from eliczydlo.uslugi import ksiegi_dokumenty
    from tests.test_ksiegi_roznica_kursowa_zaplaty import _faktura_zakupu_eur

    start, koniec = date(2027, 1, 1), date(2027, 12, 31)
    uslugi_ksiegi.otworz_okres_obrotowy(conn, kontekst=kontekst(), nazwa="2027", data_od=start, data_do=koniec)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst(), obowiazuje_od=start)
    wstaw_rachunek_wlasny_domyslny(conn, iban=_IBAN_WLASNY)
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN'")
    conn.commit()
    faktura_id = _faktura_zakupu_eur(conn)
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst(),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN_EUR,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )
    assert wynik.rozrachunek_id is not None
    return faktura_id, wynik.rozrachunek_id


def _wstaw_zaplate_eur(conn, *, faktura_id: int, kwota: str) -> None:
    """Pozycja z rachunku w złotych, którą bank już związał z fakturą zakupu."""
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
            hash_pozycji, faktura_zakupu_id, pewnosc_dopasowania
        ) VALUES (?, ?, ?, 'Zapłata FZ EUR/2027', 'wyciag.mt940', 'mt940', ?, ?, 'pewne')
        """,
        (_IBAN_WLASNY, _ZAPLATA_EUR.isoformat(), kwota, f"hash-zakup-{kwota}", faktura_id),
    )
    conn.commit()


@pokrywa_mutacje("domknij_rozrachunki_z_wyciagu")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_domkniecie_zobowiazania_eur_wyzsza_zaplata_ksieguje_roznice_na_755(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Zapłata 5350,00 zł: faktura zamknięta, różnica 5350,00 - 5301,30 = 48,70 zł na koncie 755 Wn."""
    from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
    from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki

    faktura_id, rozrachunek_id = _zadekretowany_zakup_eur(ustawienia.cfg, baza_ksiegowa)
    _wstaw_zaplate_eur(baza_ksiegowa, faktura_id=faktura_id, kwota="-5350.00")

    odp = klient.post("/bank/domknij-rozrachunki", data={"csrf": csrf_sesji, "token_operacji": TOKEN})

    assert odp.status_code == 200, odp.text
    assert "Domknięto rozrachunków: 1" in odp.text
    assert ksiegi_rozrachunki.rozrachunek(baza_ksiegowa, rozrachunek_id).rozliczony
    dekret_roznicy = int(baza_ksiegowa.execute("SELECT MAX(id) FROM dekret").fetchone()[0])
    pozycje = [(p.konto_numer, p.strona, p.kwota) for p in ksiegi_dziennik.pozycje_dekretu(baza_ksiegowa, dekret_roznicy)]
    assert pozycje == [("755", "Wn", Decimal("48.70")), ("130", "Ma", Decimal("48.70"))]


@pokrywa_mutacje("domknij_rozrachunki_z_wyciagu")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_domkniecie_zobowiazania_eur_nizsza_zaplata_zostaje_w_wyciagu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Zapłata 5250,00 zł poniżej zobowiązania: nic nie księguje, faktura zostaje otwarta,
    a strona mówi, dlaczego pozycja została pominięta."""
    faktura_id, rozrachunek_id = _zadekretowany_zakup_eur(ustawienia.cfg, baza_ksiegowa)
    _wstaw_zaplate_eur(baza_ksiegowa, faktura_id=faktura_id, kwota="-5250.00")
    przed = baza_ksiegowa.execute("SELECT count(*) FROM dekret").fetchone()[0]

    odp = klient.post("/bank/domknij-rozrachunki", data={"csrf": csrf_sesji, "token_operacji": TOKEN})

    from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki

    assert odp.status_code == 200, odp.text
    assert "Domknięto rozrachunków: 0" in odp.text
    assert "mniejsza niż zobowiązanie" in odp.text
    assert not ksiegi_rozrachunki.rozrachunek(baza_ksiegowa, rozrachunek_id).rozliczony
    assert baza_ksiegowa.execute("SELECT count(*) FROM dekret").fetchone()[0] == przed


# --- upload MT940 ------------------------------------------------------------


CSV_WYCIAG = (
    "Data operacji;Data księgowania;Opis operacji;Kwota;Saldo po operacji;"
    "Nazwa kontrahenta;Rachunek kontrahenta;Nr referencyjny\n"
    "2026-09-01;2026-09-01;Zaplata FV/2026/1;1230,00;11230,00;"
    "Kontrahent Sp. z o.o.;PL61109010140000071219812874;REF001\n"
).encode("utf-8")
RACHUNEK_WLASNY_CSV = "PL27114020040000300201355387"


def _wgraj_csv(klient, csrf, tresc, rachunek="", token=TOKEN):
    return klient.post(
        "/bank/csv",
        data={"csrf": csrf, "token_operacji": token, "okres": OKRES, "rachunek": rachunek},
        files={"plik": ("wyciag.csv", tresc, "text/csv")},
    )


@pokrywa_mutacje("importuj_csv_wyciagu_z_bajtow")
def test_upload_csv_importuje_pozycje_i_zapisuje_kopie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Wyciąg CSV ze strony: pozycja trafia do `wyciag_pozycja` z typem `csv`, a oryginał zostaje
    w `bank/wyciagi`. Numer rachunku własnego idzie z formularza, bo eksport go nie ma."""
    odp = _wgraj_csv(klient, csrf_sesji, CSV_WYCIAG, rachunek=RACHUNEK_WLASNY_CSV)
    assert odp.status_code == 200, odp.text
    assert "zaimportowane 1" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*), min(typ_zrodla) FROM wyciag_pozycja").fetchone() == (1, "csv")
    assert [p.name for p in _wyciagi(ustawienia)] == ["wyciag.csv"]


@pokrywa_mutacje("importuj_csv_wyciagu_z_bajtow")
def test_upload_csv_bez_rachunku_odmawia_i_nie_zostawia_kopii(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Eksport bez kolumny rachunku i bez numeru z formularza: odmowa, zero pozycji i zero kopii na dysku."""
    odp = _wgraj_csv(klient, csrf_sesji, CSV_WYCIAG, token=TOKEN + "b")
    assert "komunikat-blad" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 0
    assert _wyciagi(ustawienia) == []


CSV_WYCIAG_DRUGI = (
    "Data operacji;Data księgowania;Opis operacji;Kwota;Saldo po operacji;"
    "Nazwa kontrahenta;Rachunek kontrahenta;Nr referencyjny\n"
    "2026-09-02;2026-09-02;Zaplata FV/2026/2;1230,00;11230,00;"
    "Kontrahent Sp. z o.o.;PL61109010140000071219812874;REF002\n"
).encode("utf-8")


@pokrywa_mutacje("importuj_csv_wyciagu_z_bajtow")
def test_upload_csv_ten_sam_token_i_inny_wyciag_to_drugi_import(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Skrót danych wiąże wynik z plikiem: ten sam token z innym wyciągiem to kolejny import, a nie powtórka."""
    _wgraj_csv(klient, csrf_sesji, CSV_WYCIAG, rachunek=RACHUNEK_WLASNY_CSV)
    drugi = _wgraj_csv(klient, csrf_sesji, CSV_WYCIAG_DRUGI, rachunek=RACHUNEK_WLASNY_CSV)
    assert drugi.status_code == 200, drugi.text
    assert "zaimportowane 1" in drugi.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 2
    assert [k.name for k in _wyciagi(ustawienia)] == ["wyciag.csv", "wyciag_2.csv"]


@pokrywa_mutacje("importuj_csv_wyciagu_z_bajtow")
def test_upload_csv_ten_sam_token_i_ten_sam_plik_to_powtorka(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    pierwszy = _wgraj_csv(klient, csrf_sesji, CSV_WYCIAG, rachunek=RACHUNEK_WLASNY_CSV)
    assert "zaimportowane 1" in pierwszy.text
    powtorka = _wgraj_csv(klient, csrf_sesji, CSV_WYCIAG, rachunek=RACHUNEK_WLASNY_CSV)
    assert "nie został wykonany drugi raz" in powtorka.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 1
    assert [k.name for k in _wyciagi(ustawienia)] == ["wyciag.csv"]


@pokrywa_mutacje("importuj_mt940_z_bajtow")
def test_upload_mt940_importuje_pozycje_zapisuje_kopie_i_eksport(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    tresc = FIXTURE_20.read_bytes()
    odp = _wgraj(klient, csrf_sesji, "wyciag wrzesien.sta", tresc)
    assert odp.status_code == 200, odp.text
    assert "20 pozycji w pliku, zaimportowane 20, pominięte duplikaty 0" in tekst_strony(odp)
    zrodla = baza_ksiegowa.execute("SELECT DISTINCT zrodlo_pliku, typ_zrodla FROM wyciag_pozycja").fetchall()
    assert [tuple(z) for z in zrodla] == [("wyciag_wrzesien.sta", "mt940")]
    assert baza_ksiegowa.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 20
    kopie = _wyciagi(ustawienia)
    assert [k.name for k in kopie] == ["wyciag_wrzesien.sta"]
    assert kopie[0].read_bytes() == tresc
    eksporty = list(ustawienia.cfg.sciezka("eksport").glob("wyciagi-*.csv"))
    assert eksporty and any(e.read_bytes() for e in eksporty)
    # Ten sam token drugi raz: jeden import, jedna kopia.
    powtorka = _wgraj(klient, csrf_sesji, "wyciag wrzesien.sta", tresc)
    assert "nie został wykonany drugi raz" in powtorka.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 20
    assert len(_wyciagi(ustawienia)) == 1
    # Nowy token, ten sam plik: duplikaty pominięte, kopia dostaje sufiks (nic nie jest nadpisane).
    ponownie = _wgraj(klient, csrf_sesji, "wyciag wrzesien.sta", tresc, token=TOKEN + "n")
    assert "zaimportowane 0, pominięte duplikaty 20" in tekst_strony(ponownie)
    assert baza_ksiegowa.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 20
    assert [k.name for k in _wyciagi(ustawienia)] == ["wyciag_wrzesien.sta", "wyciag_wrzesien_2.sta"]


def test_upload_czysci_nazwe_pliku_z_katalogami(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = _wgraj(klient, csrf_sesji, "..\\..\\sekret/../../../etc/passwd.sta", FIXTURE_20.read_bytes())
    assert odp.status_code == 200
    assert [k.name for k in _wyciagi(ustawienia)] == ["passwd.sta"]
    assert baza_ksiegowa.execute("SELECT DISTINCT zrodlo_pliku FROM wyciag_pozycja").fetchall()[0][0] == "passwd.sta"


def test_upload_uszkodzonego_pliku_odmawia_z_numerem_linii_i_nic_nie_zostaje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zly = FIXTURE_20.read_bytes().replace(b":61:", b":61:TO NIE JEST POPRAWNA POZYCJA", 1)
    odp = _wgraj(klient, csrf_sesji, "zly.sta", zly)
    assert odp.status_code == 200
    assert "linii" in tekst_strony(odp) and "NieprawidloweDaneError" not in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 0
    assert _wyciagi(ustawienia) == []


def test_upload_zlosliwej_tresci_nie_jest_wykonywany_ani_importowany(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    skrypt = b"<script>alert(1)</script>\n:20:X\n' OR 1=1; DROP TABLE wyciag_pozycja; --\n"
    odp = _wgraj(klient, csrf_sesji, "<script>.sta", skrypt)
    assert odp.status_code == 200
    assert "<script>alert" not in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 0
    assert _wyciagi(ustawienia) == []


def test_upload_obcego_rozszerzenia_to_415(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    for nazwa in ("wyciag.exe", "wyciag.txt", "wyciag", "wyciag.sta.php"):
        odp = _wgraj(klient, csrf_sesji, nazwa, FIXTURE_20.read_bytes(), token=TOKEN + nazwa.replace(".", "x"))
        assert odp.status_code == 415, nazwa
    assert baza_ksiegowa.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 0
    assert _wyciagi(ustawienia) == []


def test_upload_pustego_pliku_to_400(klient, csrf_sesji):
    assert _wgraj(klient, csrf_sesji, "pusty.sta", b"").status_code == 400


def test_upload_za_duzego_pliku_to_413_i_nic_w_bazie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Tuż ponad limit aplikacji (narzut multipart mieści się jeszcze w limicie treści):
    # odmawia `wczytaj_plik`. Wyraźnie ponad (plik + narzut): odcina middleware, zanim formularz zostanie rozebrany.
    # Ten sam kod 413 wraca z dwóch miejsc, więc asercja sprawdza treść: middleware pisze „Treść żądania za duża.”,
    # `wczytaj_plik` pisze „Plik większy niż …”. Bez tego podniesienie limitu o ponad 136 KiB nie czerwieni testu.
    tuz_ponad = b"A" * (LIMIT_MT940 + 1)
    odp = _wgraj(klient, csrf_sesji, "duzy.sta", tuz_ponad)
    assert odp.status_code == 413
    assert "Plik większy niż" in odp.text
    wyraznie_ponad = b"A" * (LIMIT_MT940 + 200 * 1024)
    odp = _wgraj(klient, csrf_sesji, "duzy2.sta", wyraznie_ponad, token=TOKEN + "z")
    assert odp.status_code == 413
    assert "Treść żądania za duża." in odp.text
    # Limit nie rusza poprawnych plików: dokładnie na granicy dochodzi do parsera (odmowa domeny, nie 413).
    na_granicy = _wgraj(klient, csrf_sesji, "granica.sta", b"A" * LIMIT_MT940, token=TOKEN + "g")
    assert na_granicy.status_code == 200
    assert baza_ksiegowa.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 0
    assert _wyciagi(ustawienia) == []


def test_upload_bez_csrf_i_bez_tokenu_odmawia(klient, csrf_sesji):
    tresc = FIXTURE_20.read_bytes()
    bez_csrf = klient.post(
        "/bank/mt940", data={"token_operacji": TOKEN}, files={"plik": ("w.sta", tresc, "application/octet-stream")}
    )
    assert bez_csrf.status_code == 403
    zly_token = klient.post(
        "/bank/mt940",
        data={"csrf": csrf_sesji, "token_operacji": "krotki"},
        files={"plik": ("w.sta", tresc, "application/octet-stream")},
    )
    assert zly_token.status_code == 400


# --- Propozycje wpisów, reguły tytułów i salda wyciągów (migracja 0059) ---

MIKRO = mikrorachunek.numer(NIP_TESTOWY)


def test_widok_pokazuje_propozycje_rozjazdy_i_puste_reguly(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    from eliczydlo.bank import model as bank_model

    opis = "PPL 26M11 / NIP 1122003017"
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa,
        kwota=Decimal("-1073.00"),
        opis=opis,
        kontrahent_rachunek=MIKRO,
        data_waluty="2026-09-15",
    )
    # Rozjazd łańcucha: poprzedni wyciąg zamyka się na 995,00, a ten otwiera na 999,00,
    # różnica 4,00.
    bank_model.zapisz_wyciagi(
        baza_ksiegowa,
        [
            bank_model.WyciagBankowy(
                rachunek_wlasny="PL61109010140000071219812874",
                numer="STMT0",
                saldo_otwarcia=Decimal("500.00"),
                saldo_zamkniecia=Decimal("995.00"),
                data_otwarcia="2026-08-01",
                data_zamkniecia="2026-08-31",
                pozycje=(),
                zrodlo_pliku="test.sta",
            )
        ],
    )
    pozycja_wyciagu = bank_model.PozycjaWyciagu(
        rachunek_wlasny="PL0",
        data_waluty="2026-09-20",
        kwota=Decimal("-5.00"),
        opis="obca pozycja bez cech rozpoznania",
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    bank_model.importuj(baza_ksiegowa, [pozycja_wyciagu])
    bank_model.zapisz_wyciagi(
        baza_ksiegowa,
        [
            bank_model.WyciagBankowy(
                rachunek_wlasny="PL61109010140000071219812874",
                numer="STMT1",
                saldo_otwarcia=Decimal("999.00"),
                saldo_zamkniecia=Decimal("994.00"),
                data_otwarcia="2026-09-01",
                data_zamkniecia="2026-09-30",
                pozycje=(pozycja_wyciagu,),
                zrodlo_pliku="test.sta",
            )
        ],
    )

    odp = klient.get(f"/bank?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "Propozycje wpisów" in tekst
    assert opis in tekst and "podatek" in tekst
    assert "mikrorachunkiem podatkowym" in tekst
    assert "Reguły tytułów" in tekst
    assert "Salda wyciągów" in tekst and "1 rozjazdów" in tekst
    assert "4,00" in tekst
    # Pozycja z propozycją nadal jest pozycją bez dopasowania — obie sekcje ją pokazują.
    assert 'action="/bank/propozycja-zatwierdz"' in odp.text
    assert f'value="{pozycja_id}"' in odp.text


@pokrywa_mutacje("zatwierdz_propozycje_bankowa")
def test_zatwierdzenie_propozycji_tworzy_wplate_i_decyzje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    from eliczydlo.podatki import wplaty

    # Program nie przelicza kwot, więc zatwierdzenie odmawia przelewu z rachunku nie w PLN. Rachunek PL0 jest w PLN.
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa,
        kwota=Decimal("-1073.00"),
        opis="PPL 26M11 / NIP 1122003017",
        kontrahent_rachunek=MIKRO,
        data_waluty="2026-09-15",
    )
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "pozycja_id": str(pozycja_id),
        "rodzaj_wplaty": "",
        "okres": "",
        "data_wplaty": "",
    }
    pierwszy = klient.post("/bank/propozycja-zatwierdz", data=dane)
    assert pierwszy.status_code == 200 and "wpłata id=" in pierwszy.text
    assert "zaliczka_pit" in pierwszy.text and "2026-11" in pierwszy.text
    wiersz = wplaty.lista(baza_ksiegowa, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)
    assert len(wiersz) == 1 and wiersz[0].okres == "2026-11"
    assert tuple(
        baza_ksiegowa.execute(
            "SELECT decyzja, rodzaj, okres FROM bank_propozycja_decyzja WHERE pozycja_id = ?",
            (pozycja_id,),
        ).fetchone()
    ) == ("zatwierdzona", "podatek", "2026-11")
    assert [tuple(r) for r in baza_ksiegowa.execute(
        "SELECT wplata_id FROM bank_propozycja_wplata WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchall()] == [(wiersz[0].id,)]
    # Ten sam token drugi raz: jeden skutek.
    powtorka = klient.post("/bank/propozycja-zatwierdz", data=dane)
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert len(wplaty.lista(baza_ksiegowa, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)) == 1
    # Pozycja po decyzji nie wraca na listę propozycji (sama pozycja
    # zostaje w tabeli „do wyjaśnienia", dopóki nie ma dopasowania).
    tekst = tekst_strony(klient.get(f"/bank?okres={OKRES}"))
    assert "brak propozycji" in tekst


@pokrywa_mutacje("odrzuc_propozycje_bankowa")
def test_odrzucenie_propozycji_zdejmuje_pozycje_z_listy(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Propozycja z reguły tytułu (bez rachunku odbiorcy) po odrzuceniu
    znika z listy i nigdy nie wraca, dopóki decyzja leży w bazie."""
    opis = "DRA 26M09 bez rachunku"
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-15.00"), opis=opis)
    klient.post(
        "/bank/regula-dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "wzorzec": "DRA 26M09",
            "rodzaj": "prowizja",
            "etykieta": "",
        },
    )
    przed = tekst_strony(klient.get(f"/bank?okres={OKRES}"))
    assert opis in przed and "prowizja" in przed

    odp = klient.post(
        "/bank/propozycja-odrzuc",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "pozycja_id": str(pozycja_id)},
    )
    assert odp.status_code == 200 and "odrzucona" in odp.text
    assert tuple(
        baza_ksiegowa.execute(
            "SELECT decyzja FROM bank_propozycja_decyzja WHERE pozycja_id = ?", (pozycja_id,)
        ).fetchone()
    ) == ("odrzucona",)
    # Druga decyzja (nowy token): odmowa domeny jako komunikat.
    ponowna = klient.post(
        "/bank/propozycja-odrzuc",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "b",
            "pozycja_id": str(pozycja_id),
        },
    )
    assert "ma już rozstrzygniętą propozycję" in ponowna.text
    assert "Error" not in ponowna.text
    assert baza_ksiegowa.execute(
        "SELECT count(*) FROM bank_propozycja_decyzja WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 1
    tekst = tekst_strony(klient.get(f"/bank?okres={OKRES}"))
    assert "brak propozycji" in tekst


@pokrywa_mutacje("dodaj_regule_bankowa", "usun_regule_bankowa")
def test_regula_dodanie_i_usuniecie_zapisuje_w_bazie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = klient.post(
        "/bank/regula-dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "wzorzec": "Prowizja za prowadzenie",
            "rodzaj": "prowizja",
            "etykieta": "Prowizja bankowa",
        },
    )
    assert odp.status_code == 200 and "Reguła #1 dodana" in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT wzorzec, rodzaj, etykieta FROM bank_regula WHERE id = 1"
    ).fetchone()
    assert tuple(wiersz) == ("prowizja za prowadzenie", "prowizja", "prowizja bankowa")
    assert 'action="/bank/regula-usun"' in klient.get(f"/bank?okres={OKRES}").text

    usuniecie = klient.post(
        "/bank/regula-usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "u", "regula_id": "1"},
    )
    assert usuniecie.status_code == 200 and "Reguła #1 usunięta" in usuniecie.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_regula").fetchone()[0] == 0
    # Odmowa zamiast cichego nicnierobienia (nieznane id).
    ponowne = klient.post(
        "/bank/regula-usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "v", "regula_id": "1"},
    )
    assert "nie istnieje" in ponowne.text


@pokrywa_mutacje("odrzuc_propozycje_bankowa")
def test_odrzucenie_po_odmowie_wykonuje_sie_tym_samym_tokenem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Odmowa „brak propozycji” nic nie zapisuje, więc token zostaje otwarty: gdy pojawi się reguła
    tytułu, poprawione wysłanie tym samym tokenem odrzuca propozycję."""
    # Rachunek w kartotece z walutą: bez niego odmowa mówi o rachunku, a nie o braku propozycji.
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-15.00"), opis="DRA 26M10 bez rachunku")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "od", "pozycja_id": str(pozycja_id)}

    bez_propozycji = klient.post("/bank/propozycja-odrzuc", data=dane)
    assert "nie ma propozycji" in bez_propozycji.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_propozycja_decyzja").fetchone()[0] == 0

    klient.post(
        "/bank/regula-dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "wzorzec": "DRA 26M10",
            "rodzaj": "prowizja",
            "etykieta": "",
        },
    )
    odp = klient.post("/bank/propozycja-odrzuc", data=dane)
    assert odp.status_code == 200 and "odrzucona" in odp.text
    assert baza_ksiegowa.execute(
        "SELECT decyzja FROM bank_propozycja_decyzja WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == "odrzucona"


@pokrywa_mutacje("cofnij_decyzje_propozycji_bankowa")
def test_cofniecie_po_odmowie_wykonuje_sie_tym_samym_tokenem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Brak decyzji do cofnięcia to odmowa bez zapisu. Gdy decyzja już jest, ten sam token ją cofa."""
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-15.00"), opis="DRA 26M11 bez rachunku")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "cf", "pozycja_id": str(pozycja_id)}

    bez_decyzji = klient.post("/bank/propozycja-cofnij", data=dane)
    assert "nie ma decyzji" in bez_decyzji.text

    baza_ksiegowa.execute(
        "INSERT INTO bank_propozycja_decyzja (pozycja_id, decyzja) VALUES (?, 'odrzucona')", (pozycja_id,)
    )
    odp = klient.post("/bank/propozycja-cofnij", data=dane)
    assert odp.status_code == 200 and "decyzja cofnięta" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_propozycja_decyzja").fetchone()[0] == 0


def test_cofniecie_ze_zdaniem_o_nkup_zostaje_na_ekranie(klient, csrf_sesji, ustawienia, monkeypatch):
    """Zdanie z usunięcia wpłaty (nkup przywrócony albo korekta CIT-8) idzie w odpowiedzi i nie przeładowuje strony,
    bo `HX-Refresh` zgubiłby je. Cofnięcie bez zdania przeładowuje widok jak dotąd."""
    zdania = iter(["Za 2026 złożono CIT-8, więc potrzebna jest korekta CIT-8.", None])
    monkeypatch.setattr(polecenia, "cofnij_decyzje_propozycji_bankowa", lambda *_args, **_kwargs: next(zdania))
    dane = {"csrf": csrf_sesji, "pozycja_id": "1"}

    z_zdaniem = klient.post("/bank/propozycja-cofnij", data={**dane, "token_operacji": TOKEN + "nk"})
    assert "korekta CIT-8" in z_zdaniem.text
    assert "HX-Refresh" not in z_zdaniem.headers

    bez_zdania = klient.post("/bank/propozycja-cofnij", data={**dane, "token_operacji": TOKEN + "nb"})
    assert bez_zdania.headers.get("HX-Refresh") == "true"


@pokrywa_mutacje("dodaj_regule_bankowa")
def test_dodanie_reguly_po_odmowie_wykonuje_sie_tym_samym_tokenem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Pusty wzorzec odmawia bez zapisu, a poprawione pole wysyła się tym samym tokenem."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "rg", "rodzaj": "prowizja", "etykieta": "Prowizja bankowa"}

    pusty = klient.post("/bank/regula-dodaj", data={**dane, "wzorzec": ""})
    assert "nie może być pusta" in pusty.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_regula").fetchone()[0] == 0

    odp = klient.post("/bank/regula-dodaj", data={**dane, "wzorzec": "Prowizja za prowadzenie"})
    assert odp.status_code == 200 and "Reguła #1 dodana" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_regula").fetchone()[0] == 1


@pokrywa_mutacje("dodaj_regule_bankowa")
def test_udany_zapis_reguly_przeladowuje_widok(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Po udanym dodaniu reguły odpowiedź przeładowuje stronę (HX-Refresh). Formularz zostaje przy tym samym tokenie."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "rh", "rodzaj": "prowizja", "etykieta": "Prowizja bankowa"}
    pierwsza = klient.post("/bank/regula-dodaj", data={**dane, "wzorzec": "Prowizja za prowadzenie"})
    assert pierwsza.headers.get("HX-Refresh") == "true"
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_regula").fetchone()[0] == 1


@pokrywa_mutacje("usun_regule_bankowa")
def test_usuniecie_reguly_po_odmowie_wykonuje_sie_tym_samym_tokenem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Nieznane id reguły odmawia bez zapisu. Gdy reguła o tym id powstanie, ten sam token ją usuwa."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "ru", "regula_id": "1"}

    bez_reguly = klient.post("/bank/regula-usun", data=dane)
    assert "nie istnieje" in bez_reguly.text

    klient.post(
        "/bank/regula-dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "wzorzec": "Prowizja za prowadzenie",
            "rodzaj": "prowizja",
            "etykieta": "",
        },
    )
    odp = klient.post("/bank/regula-usun", data=dane)
    assert odp.status_code == 200 and "Reguła #1 usunięta" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_regula").fetchone()[0] == 0


def test_odmowa_dopasowania_zwalnia_token_do_ponowienia(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    """Odmowa domeny przed zapisem zwalnia token: ten sam formularz wysłany drugi raz wykonuje się,
    a nie wraca stara odmowa z „powtórki”. Pierwsze wywołanie odmawia, drugie daje pusty wynik."""
    from types import SimpleNamespace

    from eliczydlo.bledy import BankError

    wywolania: list[int] = []

    def raz_odmowa(*_args, **_kwargs):
        wywolania.append(1)
        if len(wywolania) == 1:
            raise BankError("Dopasowanie odmówione w teście.", kod="bank.test_dopasuj")
        return SimpleNamespace(dopasowane_automatycznie=[], do_przejrzenia=[], ostrzezenia=[], eksport=[])

    monkeypatch.setattr(polecenia, "dopasuj_wyciag_i_eksportuj", raz_odmowa)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "dp"}

    pierwsza = klient.post("/bank/dopasuj", data=dane)
    assert "Dopasowanie odmówione w teście." in tekst_strony(pierwsza)

    druga = klient.post("/bank/dopasuj", data=dane)
    assert len(wywolania) == 2
    assert "Do ręcznego rozstrzygnięcia: 0" in tekst_strony(druga)
    assert "nic nie zapisano drugi raz" not in druga.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odmowa_domkniecia_zwalnia_token_do_ponowienia(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    """Odmowa domknięcia przed zapisem zwalnia token: ponowione wysłanie tym samym tokenem wykonuje domknięcie."""
    from types import SimpleNamespace

    from eliczydlo.bledy import BankError

    wywolania: list[int] = []

    def raz_odmowa(*_args, **_kwargs):
        wywolania.append(1)
        if len(wywolania) == 1:
            raise BankError("Domknięcie odmówione w teście.", kod="bank.test_domknij")
        return SimpleNamespace(domkniete=[], pominiete=[])

    monkeypatch.setattr(polecenia, "domknij_rozrachunki_z_wyciagu", raz_odmowa)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "dk"}

    pierwsza = klient.post("/bank/domknij-rozrachunki", data=dane)
    assert "Domknięcie odmówione w teście." in tekst_strony(pierwsza)

    druga = klient.post("/bank/domknij-rozrachunki", data=dane)
    assert len(wywolania) == 2
    assert "Domknięto rozrachunków: 0." in tekst_strony(druga)
    assert "nic nie zapisano drugi raz" not in druga.text


def test_zatwierdzenie_propozycji_bez_okresu_to_komunikat_odmowy(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Tytuł bez okresu i bez korekty w formularzu: odmowa z komunikatem,
    wpłaty nie ma, propozycja zostaje na liście — program nie zapisuje
    wpłaty za pusty okres i nie zgaduje."""
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa,
        kwota=Decimal("-1073.00"),
        opis="PPL",
        kontrahent_rachunek=MIKRO,
        data_waluty="2026-09-15",
    )
    odp = klient.post(
        "/bank/propozycja-zatwierdz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "pozycja_id": str(pozycja_id),
            "rodzaj_wplaty": "",
            "okres": "",
            "data_wplaty": "",
        },
    )
    assert odp.status_code == 200 and "Okres wpłaty" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM wplata").fetchone()[0] == 0
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_propozycja_decyzja").fetchone()[0] == 0


@pokrywa_mutacje("zatwierdz_propozycje_bankowa")
def test_zatwierdzenie_skladek_platnika_pokazuje_zdanie_i_zostaje_na_ekranie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Zdanie z zapisu wpłaty składek płatnika (nkup, korekta CIT-8) jest na stronie i nie przeładowuje widoku, bo
    `HX-Refresh` zgubiłby je. Zapis wpłaty idzie prawdziwą usługą, zdanie podstawiam, bo nkup wymaga pełnej DRA."""
    from dataclasses import replace

    from eliczydlo.bank import reguly as bank_reguly
    from eliczydlo.uslugi import place as uslugi_place

    prawdziwa = uslugi_place.zaplac_skladki_platnika
    zdanie = "Nkup za DRA 2026-11 nie został ujęty: test."
    monkeypatch.setattr(
        uslugi_place, "zaplac_skladki_platnika", lambda *args, **kwargs: replace(prawdziwa(*args, **kwargs), komunikat=zdanie)
    )
    bank_reguly.wstaw_regule(baza_ksiegowa, wzorzec="dra 11.2026", rodzaj="zus", etykieta="")
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa, kwota=Decimal("-2000.00"), opis="dra 11.2026 składki płatnika", data_waluty="2026-12-07"
    )
    odp = klient.post(
        "/bank/propozycja-zatwierdz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "pozycja_id": str(pozycja_id),
            "okres": "2026-11",
            "data_wplaty": "",
            "kwota_skladki_zus_platnika": "2000,00",
        },
    )
    assert odp.status_code == 200 and zdanie in odp.text
    assert "HX-Refresh" not in odp.headers


@pokrywa_mutacje("zatwierdz_propozycje_bankowa")
def test_skladka_zus_na_stronie_wymaga_kwoty_zdrowotnej_i_zapisuje_tylko_ja(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Przelew 200,00 zł na ZUS bez podziału składek to odmowa bez zapisu; z podziałem, którego suma jest
    równa przelewowi, wpłata ma tę kwotę dla wskazanego rodzaju. Rodzaj ZUS daje reguła tytułu, bo konfiguracja testowa nie ma
    rachunku składkowego. Pola formularza `kwota_skladka_*` idą do usługi jako podział."""
    from eliczydlo.bank import reguly as bank_reguly
    from eliczydlo.podatki import wplaty

    bank_reguly.wstaw_regule(baza_ksiegowa, wzorzec="skladka zdrowotna", rodzaj="zus", etykieta="")
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa,
        kwota=Decimal("-200.00"),
        opis="skladka zdrowotna za 11.2026",
        data_waluty="2026-12-07",
    )
    dane = {
        "csrf": csrf_sesji,
        "pozycja_id": str(pozycja_id),
        "okres": "2026-11",
        "data_wplaty": "",
    }
    odmowa = klient.post("/bank/propozycja-zatwierdz", data={**dane, "token_operacji": TOKEN})
    assert odmowa.status_code == 200 and "Podaj, z jakich składek" in odmowa.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM wplata").fetchone()[0] == 0
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_propozycja_decyzja").fetchone()[0] == 0

    # Poprawione wysłanie idzie TYM SAMYM tokenem, bo odmowa domeny
    # zwalnia token. Trzecie wysłanie po sukcesie to powtórka, a nie druga wpłata.
    odp = klient.post(
        "/bank/propozycja-zatwierdz",
        data={**dane, "token_operacji": TOKEN, "kwota_skladka_zdrowotna": "200,00"},
    )
    assert odp.status_code == 200 and "wpłata id=" in odp.text
    wiersze = wplaty.lista(baza_ksiegowa, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)
    assert len(wiersze) == 1 and wiersze[0].kwota == Decimal("200.00")
    powtorka = klient.post(
        "/bank/propozycja-zatwierdz",
        data={**dane, "token_operacji": TOKEN, "kwota_skladka_zdrowotna": "200,00"},
    )
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM wplata").fetchone()[0] == 1


@pokrywa_mutacje("rozdziel_wplate")
def test_rozdzial_wplaty_na_strone_zapisuje_przydzialy_w_groszach_i_odmawia_zlej_sumy(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    """Strona: wpłata 1353,00 zł rozdzielona na faktury 1230,00 zł i 123,00 zł zapisuje dwa przydziały w groszach
    (123000 i 12300). Suma różna od wpłaty to odmowa, która nie zostawia żadnego przydziału."""
    from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje

    # Walutę wyciągu program bierze z kartoteki rachunku, więc rachunek PL0 musi istnieć.
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")

    fv1 = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    fv2 = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/2", pozycje=(("23", "100.00", "23.00"),))
    wplata = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1353.00"), opis="przelew za dwie faktury")

    zla_suma = klient.post(
        "/bank/rozdziel",
        data={
            "csrf": csrf_sesji,
            "pozycja_id": str(wplata),
            "przydzialy": f"{fv1}:1230,00;{fv2}:100,00",
            "token_operacji": TOKEN,
        },
    )
    assert zla_suma.status_code == 200, zla_suma.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie").fetchone()[0] == 0

    dobra = klient.post(
        "/bank/rozdziel",
        data={
            "csrf": csrf_sesji,
            "pozycja_id": str(wplata),
            "przydzialy": f"{fv1}:1230,00;{fv2}:123,00",
            "token_operacji": TOKEN,
        },
    )
    assert dobra.status_code == 200, dobra.text
    assert "wpłata rozdzielona na 2 faktur" in dobra.text
    assert [tuple(w) for w in baza_ksiegowa.execute(
        "SELECT faktura_sprzedazy_id, kwota_grosze FROM wyciag_pozycja_przypisanie "
        "WHERE pozycja_id = ? ORDER BY faktura_sprzedazy_id",
        (wplata,),
    ).fetchall()] == [(fv1, 123000), (fv2, 12300)]


@pokrywa_mutacje("cofnij_przypisanie")
def test_cofniecie_przypisania_na_stronie_zdejmuje_fk_i_przydzialy(klient, csrf_sesji, baza_ksiegowa):
    """Strona: cofnięcie przypisania rozdzielonej wpłaty zdejmuje przydziały i powiązanie pozycji z fakturą,
    a pozycja wraca do nierozliczonych."""
    from eliczydlo.bank import dopasowanie as dop
    from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje

    # Walutę wyciągu program bierze z kartoteki rachunku, więc rachunek PL0 musi istnieć.
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")

    fv1 = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    fv2 = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/2", pozycje=(("23", "100.00", "23.00"),))
    wplata = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1353.00"), opis="przelew za dwie faktury")
    dop.rozdziel_wplate(baza_ksiegowa, wplata, przydzialy=[(fv1, Decimal("1230.00")), (fv2, Decimal("123.00"))])

    odp = klient.post(
        "/bank/cofnij-przypisanie",
        data={"csrf": csrf_sesji, "pozycja_id": str(wplata), "token_operacji": TOKEN},
    )

    assert odp.status_code == 200, odp.text
    assert "przypisanie cofnięte" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie WHERE pozycja_id = ?", (wplata,)).fetchone()[0] == 0
    assert baza_ksiegowa.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (wplata,)).fetchone()[0] is None


@pokrywa_mutacje("cofnij_decyzje_propozycji_bankowa")
def test_cofniecie_zatwierdzenia_na_stronie_usuwa_wplate_i_wraca_pozycje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona: zatwierdzenie tworzy wpłatę, sekcja „Rozstrzygnięte propozycje wpisów” ja pokazuje,
    a cofnięcie usuwa wpłatę utworzoną przez zatwierdzenie i zwraca pozycję do propozycji."""
    from eliczydlo.podatki import wplaty

    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa,
        kwota=Decimal("-1073.00"),
        opis="PPL 26M11 / NIP 1122003017",
        kontrahent_rachunek=MIKRO,
        data_waluty="2026-09-15",
    )
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "pozycja_id": str(pozycja_id),
        "rodzaj_wplaty": "",
        "okres": "",
        "data_wplaty": "",
    }
    assert klient.post("/bank/propozycja-zatwierdz", data=dane).status_code == 200
    assert len(wplaty.lista(baza_ksiegowa, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)) == 1
    z_decyzja = tekst_strony(klient.get(f"/bank?okres={OKRES}"))
    assert "Rozstrzygnięte propozycje wpisów" in z_decyzja and "(utworzona)" in z_decyzja

    odp = klient.post(
        "/bank/propozycja-cofnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "cof", "pozycja_id": str(pozycja_id)},
    )
    assert odp.status_code == 200 and "decyzja cofnięta" in odp.text
    assert wplaty.lista(baza_ksiegowa, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT) == []
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM bank_propozycja_decyzja").fetchone()[0] == 0
    po_cofnieciu = tekst_strony(klient.get(f"/bank?okres={OKRES}"))
    assert "Brak rozstrzygniętych propozycji w tym miesiącu." in po_cofnieciu


@pokrywa_mutacje("rozstrzygnij_rozjazd_salda_bankowy")
def test_rozstrzygniecie_rozjazdu_sald_zapisuje_decyzje_bez_przepinania(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Skutek w bazie: decyzja dla pary (wyciąg, poprzednik) z uzasadnieniem, rozjazd znika
    z listy. Pusty powód odmawia bez zapisu."""
    from eliczydlo.bank import model as bank_model
    from eliczydlo.bank import salda as bank_salda

    rachunek = "PL61109010140000071219812874"
    bank_model.zapisz_wyciagi(
        baza_ksiegowa,
        [
            bank_model.WyciagBankowy(
                rachunek_wlasny=rachunek,
                numer="STMT0",
                saldo_otwarcia=Decimal("500.00"),
                saldo_zamkniecia=Decimal("995.00"),
                data_otwarcia="2026-08-01",
                data_zamkniecia="2026-08-31",
                pozycje=(),
                zrodlo_pliku="test.sta",
            )
        ],
    )
    wyciag_id = bank_model.zapisz_wyciagi(
        baza_ksiegowa,
        [
            bank_model.WyciagBankowy(
                rachunek_wlasny=rachunek,
                numer="STMT1",
                saldo_otwarcia=Decimal("999.00"),
                saldo_zamkniecia=Decimal("994.00"),
                data_otwarcia="2026-09-01",
                data_zamkniecia="2026-09-30",
                pozycje=(),
                zrodlo_pliku="test.sta",
            )
        ],
    )[0]
    assert len(bank_salda.rozjazdy(baza_ksiegowa)) == 1

    bez_powodu = klient.post(
        "/bank/salda-rozstrzygnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "a", "wyciag_id": str(wyciag_id), "uzasadnienie": "  "},
    )
    assert "uzasadnienia" in bez_powodu.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_rozjazd_decyzja").fetchone()[0] == 0

    odp = klient.post(
        "/bank/salda-rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "a",
            "wyciag_id": str(wyciag_id),
            "uzasadnienie": "bank poprawi wyciąg w kolejnym dniu",
        },
    )
    assert odp.status_code == 200 and "rozstrzygnięty" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM bank_rozjazd_decyzja WHERE wyciag_id = ?", (wyciag_id,)).fetchone()[0] == 1
    assert bank_salda.rozjazdy(baza_ksiegowa) == ()


def test_rozstrzygniecie_zagranicznej_zaplaty_bierze_kurs_z_nbp(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """C038#8: program nie przyjmuje kursu spoza tabeli NBP. Kurs 4,3500 różny od tabeli (stub NBP: 4,2500) odmawia
    bez przypisania; pole `kurs` puste bierze kurs NBP z dnia przed zapłatą i zapisuje wpis różnicy w KPiR.
    Kurs zna tylko worker, więc odmowa jest wynikiem zadania z kolejki. Ręcznie: 180 × (4,3100 - 4,2500) = 10,80 zł."""
    from types import SimpleNamespace

    from eliczydlo.bank import model as bank_model
    from eliczydlo.kpir import model as kpir_model

    monkeypatch.setattr(
        "eliczydlo.kursy.nbp.pobierz",
        lambda waluta, dzien, *a, **k: SimpleNamespace(
            kurs=Decimal("4.2500"), tabela="173/A/NBP/2026", data_publikacji=dzien, blad=None
        ),
    )
    from tests.test_bank_roznice_kursowe import _faktura_zakupu_zagraniczna

    baza_ksiegowa.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL9', NULL, 'EUR', 'recznie', 1, 0)"
    )
    if not kpir_model.czy_remanent_istnieje(baza_ksiegowa, 2026):
        kpir_model.zapisz_remanent_poczatkowy(
            baza_ksiegowa, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
        )
    faktura_id = _faktura_zakupu_zagraniczna(baza_ksiegowa)
    pozycja_id = bank_model.importuj(
        baza_ksiegowa,
        [
            bank_model.PozycjaWyciagu(
                rachunek_wlasny="PL9",
                data_waluty="2026-10-12",
                kwota=Decimal("-180.00"),
                opis="zaplata DA-0001",
                zrodlo_pliku="test.sta",
                typ_zrodla="mt940",
            )
        ],
    ).zaimportowane[0]
    dane = {"csrf": csrf_sesji, "pozycja_id": str(pozycja_id), "wybor": "zakup", "faktura_id": str(faktura_id)}

    spoza_tabeli = klient.post("/bank/rozstrzygnij", data={**dane, "kurs": "4,3500", "token_operacji": TOKEN + "k1"})

    assert spoza_tabeli.status_code == 200
    odmowa = worker_petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert odmowa is not None and odmowa.stan == "blad", odmowa
    assert "Program nie przyjmuje kursu spoza tabeli NBP" in klient.get(f"/zadania/{TOKEN}k1").text
    assert baza_ksiegowa.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None

    # Token zużyło zadanie z innymi danymi, więc poprawka w tym samym formularzu odmawia do odświeżenia strony.
    stary_token = klient.post("/bank/rozstrzygnij", data={**dane, "kurs": "", "token_operacji": TOKEN + "k1"})
    assert stary_token.status_code == 409

    # Odświeżona strona ma nowy token. Pole puste: program bierze kurs NBP z dnia przed zapłatą.
    z_kursem = klient.post("/bank/rozstrzygnij", data={**dane, "kurs": "", "token_operacji": TOKEN + "k2"})
    assert z_kursem.status_code == 200
    zapis = worker_petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zapis is not None and zapis.stan == "zakonczone", zapis
    assert baza_ksiegowa.execute("SELECT kurs_platnosci FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)).fetchone()[0] == "4.2500"
    assert baza_ksiegowa.execute("SELECT kol10_pozostale_przychody FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == "10.80"


def test_rozstrzygniecie_zakupu_z_mpp_bierze_odpowiedz_z_formularza(klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path):
    """Pole `mpp` formularza: faktura podlegająca MPP bez odpowiedzi to odmowa, „nie” zapisuje znacznik 0,
    a odpowiedź spoza tak/nie to 400 przed zużyciem tokenu."""
    from eliczydlo.bank import model as bank_model
    from tests.test_bank_zaplata_mpp import _zakup

    baza_ksiegowa.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL9', NULL, 'PLN', 'recznie', 1, 0)"
    )
    faktura_id = _zakup(baza_ksiegowa, tmp_path, numer="FZ-WEB", data="2027-01-04")
    pozycja_id = bank_model.importuj(
        baza_ksiegowa,
        [
            bank_model.PozycjaWyciagu(
                rachunek_wlasny="PL9",
                data_waluty="2027-01-05",
                kwota=Decimal("-24600.00"),
                opis="przelew za FZ-WEB",
                zrodlo_pliku="test.sta",
                typ_zrodla="mt940",
            )
        ],
    ).zaimportowane[0]
    dane = {"csrf": csrf_sesji, "pozycja_id": str(pozycja_id), "wybor": "zakup", "faktura_id": str(faktura_id), "kurs": ""}

    bez_odpowiedzi = klient.post("/bank/rozstrzygnij", data={**dane, "token_operacji": TOKEN + "m1"})

    assert "podlega MPP" in bez_odpowiedzi.text
    assert baza_ksiegowa.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None

    z_odpowiedzia = klient.post("/bank/rozstrzygnij", data={**dane, "mpp": "nie", "token_operacji": TOKEN + "m1"})

    assert z_odpowiedzia.status_code == 200 and "dopasowana" in z_odpowiedzia.text
    assert baza_ksiegowa.execute("SELECT zaplata_mpp FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == 0

    zla = klient.post("/bank/rozstrzygnij", data={**dane, "mpp": "moze", "token_operacji": TOKEN + "m3"})

    assert zla.status_code == 400


def test_dopasowanie_wyciagu_pokazuje_uwage_108g_zakupu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Art. 108g na stronie Bank: propozycja zakupu od 1.01.2027 niesie ten sam dopisek co CLI i okno.
    Firma czynna, dostawca czynny na 4.01.2027 w wykazie, a opis bez numeru KSeF: gotowy tytuł w odpowiedzi."""
    oznacz_profil_vat(baza_ksiegowa, status_vat="czynny")
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    _zakup(baza_ksiegowa, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    kontrahenci_cache.zapisz_status_na_dzien(
        baza_ksiegowa, nip=NIP_A, dzien=date(2027, 1, 4), status_vat="Czynny", request_id="REQ-WEB"
    )
    _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-24600.00"), opis="Przelew za FZ/1", data_waluty="2027-01-04")

    odp = klient.post("/bank/dopasuj", data={"csrf": csrf_sesji, "token_operacji": TOKEN})

    assert odp.status_code == 200
    assert "art. 108g" in odp.text
    assert "tytuł: Za fakturę FZ/1; nr KSeF KSEF-A" in odp.text


def test_rozstrzygniecie_zaplaty_z_rachunku_pln_bierze_kwote_waluty_z_formularza(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Pole `kwota_waluty` formularza idzie do usługi: zapłata z rachunku w złotych za fakturę w euro bez
    kwoty w walucie faktury to odmowa z komunikatem i bez przypisania; z 90,00 przypisanie i wpis różnicy
    z tej części, 391,50 - 387,90 = 3,60 zł kosztu."""
    from eliczydlo.bank import model as bank_model
    from eliczydlo.kpir import model as kpir_model
    from tests.test_bank_roznice_kursowe import _faktura_zakupu_zagraniczna

    baza_ksiegowa.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL9', NULL, 'PLN', 'recznie', 1, 0)"
    )
    if not kpir_model.czy_remanent_istnieje(baza_ksiegowa, 2026):
        kpir_model.zapisz_remanent_poczatkowy(
            baza_ksiegowa, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
        )
    faktura_id = _faktura_zakupu_zagraniczna(baza_ksiegowa)
    pozycja_id = bank_model.importuj(
        baza_ksiegowa,
        [
            bank_model.PozycjaWyciagu(
                rachunek_wlasny="PL9",
                data_waluty="2026-10-12",
                kwota=Decimal("-391.50"),
                opis="zaplata DA-0001",
                zrodlo_pliku="test.sta",
                typ_zrodla="mt940",
            )
        ],
    ).zaimportowane[0]
    dane = {"csrf": csrf_sesji, "pozycja_id": str(pozycja_id), "wybor": "zakup", "faktura_id": str(faktura_id)}

    bez_kwoty = klient.post("/bank/rozstrzygnij", data={**dane, "kwota_waluty": "", "token_operacji": TOKEN + "k1"})

    assert "wymaga kwoty" in bez_kwoty.text
    assert baza_ksiegowa.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None

    z_kwota = klient.post("/bank/rozstrzygnij", data={**dane, "kwota_waluty": "90,00", "token_operacji": TOKEN + "k2"})

    assert z_kwota.status_code == 200 and "dopasowana" in z_kwota.text
    assert baza_ksiegowa.execute("SELECT kwota_waluty FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)).fetchone()[0] == "90.00"
    kol15 = baza_ksiegowa.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0]
    assert Decimal(kol15) == Decimal("3.60")

@pokrywa_mutacje("cofnij_rozliczenie")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_cofnij_rozliczenie_zdejmuje_powiazanie_a_zapisy_zostaja(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Po domknięciu zapłaty 5350,00 zł cofnięcie rozliczenia otwiera rozrachunek z powrotem,
    a dekrety (wpłaty i różnicy 48,70 zł) zostają w księgach bez zmian."""
    from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki

    faktura_id, rozrachunek_id = _zadekretowany_zakup_eur(ustawienia.cfg, baza_ksiegowa)
    _wstaw_zaplate_eur(baza_ksiegowa, faktura_id=faktura_id, kwota="-5350.00")
    odp = klient.post("/bank/domknij-rozrachunki", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    assert odp.status_code == 200, odp.text
    rozliczenie_id = ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id)[0].id
    dekrety_przed = baza_ksiegowa.execute("SELECT count(*) FROM dekret").fetchone()[0]

    odp = klient.post(
        "/bank/cofnij-rozliczenie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rozliczenie_id": str(rozliczenie_id)},
    )

    assert odp.status_code == 200, odp.text
    assert not ksiegi_rozrachunki.rozrachunek(baza_ksiegowa, rozrachunek_id).rozliczony
    assert ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id) == []
    assert baza_ksiegowa.execute("SELECT count(*) FROM dekret").fetchone()[0] == dekrety_przed


@pokrywa_mutacje("rozlicz_rozrachunek")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_rozlicz_rozrachunek_zapisem_wplaty_po_cofnieciu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Po cofnięciu rozliczenia ta sama wpłata zdejmuje rozrachunek ręcznie, bez wyciągu:
    nowe rozliczenie wskazuje zapis wpłaty, a kwota rozrachunku jest w całości rozliczona."""
    from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki

    faktura_id, rozrachunek_id = _zadekretowany_zakup_eur(ustawienia.cfg, baza_ksiegowa)
    _wstaw_zaplate_eur(baza_ksiegowa, faktura_id=faktura_id, kwota="-5350.00")
    klient.post("/bank/domknij-rozrachunki", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    stare = ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id)[0]
    klient.post(
        "/bank/cofnij-rozliczenie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rozliczenie_id": str(stare.id)},
    )

    odp = klient.post(
        "/bank/rozlicz-rozrachunek",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek_id": str(rozrachunek_id),
            "zapis_id": str(stare.zapis_id),
            "kwota": "",
            "pozycja_id": "",
        },
    )

    assert odp.status_code == 200, odp.text
    nowe = ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id)
    assert [r.zapis_id for r in nowe] == [stare.zapis_id]
    assert nowe[0].wyciag_pozycja_id is None
    assert ksiegi_rozrachunki.rozrachunek(baza_ksiegowa, rozrachunek_id).rozliczony


@pokrywa_mutacje("rozlicz_rozrachunek")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_rozlicz_rozrachunek_na_stronie_zostaje_z_numerem_rozliczenia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Udane rozliczenie zostaje na ekranie z numerem rozliczenia, bo bez niego nie da się go cofnąć. Strona się nie
    przeładowuje (brak `HX-Refresh`, który zgubiłby ten tekst), a obok jest odsyłacz „Odśwież widok”."""
    from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki

    faktura_id, rozrachunek_id = _zadekretowany_zakup_eur(ustawienia.cfg, baza_ksiegowa)
    _wstaw_zaplate_eur(baza_ksiegowa, faktura_id=faktura_id, kwota="-5350.00")
    klient.post("/bank/domknij-rozrachunki", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    stare = ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id)[0]
    klient.post(
        "/bank/cofnij-rozliczenie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rozliczenie_id": str(stare.id)},
    )

    odp = klient.post(
        "/bank/rozlicz-rozrachunek",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek_id": str(rozrachunek_id),
            "zapis_id": str(stare.zapis_id),
            "kwota": "",
            "pozycja_id": "",
        },
    )

    nowe = ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id)
    assert odp.status_code == 200, odp.text
    assert f"Rozliczenie #{nowe[0].id} zapisane" in odp.text
    assert "Odśwież widok" in odp.text
    assert "HX-Refresh" not in odp.headers


@pokrywa_mutacje("popraw_kwote_roznicy")
def test_poprawka_roznicy_kursowej_na_stronie_zmienia_wiersz_i_kpir(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """POST `/bank/roznica/popraw` woła tę samą usługę co CLI. Zapłata 2100,00 zł z konta w złotych za fakturę
    1000,00 EUR zapisana z kwotą 1000,00 EUR (jak wiersz po migracji 0280). Poprawka na 500,00 EUR: storno
    2210,00 zł i nowy wpis 55,00 zł, suma kol. 10 to 55,00 zł. Kwota 1000,01 EUR to odmowa bez zmiany."""
    from eliczydlo.bank import dopasowanie as dop
    from eliczydlo.bank import model as bank_model
    from eliczydlo.kpir import model as kpir_model
    from tests.test_bank_roznice_kursowe import _faktura_zakupu_zagraniczna

    baza_ksiegowa.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL9', NULL, 'PLN', 'recznie', 1, 0)"
    )
    if not kpir_model.czy_remanent_istnieje(baza_ksiegowa, 2026):
        kpir_model.zapisz_remanent_poczatkowy(
            baza_ksiegowa, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
        )
    faktura_id = _faktura_zakupu_zagraniczna(baza_ksiegowa, netto="1000.00", netto_pln="4310.00")
    pozycja_id = bank_model.importuj(
        baza_ksiegowa,
        [
            bank_model.PozycjaWyciagu(
                rachunek_wlasny="PL9",
                data_waluty="2026-10-12",
                kwota=Decimal("-2100.00"),
                opis="zaplata DA-0001",
                zrodlo_pliku="test.sta",
                typ_zrodla="mt940",
            )
        ],
    ).zaimportowane[0]
    dop.zatwierdz_dopasowanie(
        baza_ksiegowa, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("1000.00")
    )
    roznica_id = baza_ksiegowa.execute(
        "SELECT id FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0]
    dane = {"csrf": csrf_sesji, "roznica_id": str(roznica_id)}

    odmowa = klient.post("/bank/roznica/popraw", data={**dane, "kwota_waluty": "1000,01", "token_operacji": TOKEN + "r1"})

    assert "nie mieści się" in odmowa.text
    assert baza_ksiegowa.execute("SELECT kwota_waluty FROM roznica_kursowa WHERE id = ?", (roznica_id,)).fetchone()[0] == "1000.00"

    ok = klient.post("/bank/roznica/popraw", data={**dane, "kwota_waluty": "500,00", "token_operacji": TOKEN + "r2"})

    assert ok.status_code == 200 and "ustawiona na 500,00" in ok.text
    assert baza_ksiegowa.execute("SELECT kwota_waluty FROM roznica_kursowa WHERE id = ?", (roznica_id,)).fetchone()[0] == "500.00"
    suma_kol10 = baza_ksiegowa.execute(
        "SELECT SUM(CAST(kol10_pozostale_przychody AS REAL)) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'"
    ).fetchone()[0]
    assert round(suma_kol10, 2) == 55.00
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'roznica_kursowa_popraw_kwote_waluty'"
    ).fetchone()[0] == 1


@pokrywa_mutacje("cofnij_przypisanie")
def test_cofniecie_przypisania_na_stronie_zdejmuje_fk_i_pisze_dziennik(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona: ręczne przypisanie płatności 1 230,00 zł do faktury sprzedaży, potem cofnięcie z sekcji
    „Cofnięcie przypisania”. Skutek w bazie: pozycja nie wskazuje faktury, a dziennik ma wpis cofnięcia."""
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    faktura_id = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    przypisanie = klient.post(
        "/bank/rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "pozycja_id": str(pozycja_id),
            "wybor": "sprzedaz",
            "faktura_id": str(faktura_id),
            "token_operacji": TOKEN + "p",
        },
    )
    assert przypisanie.status_code == 200
    assert baza_ksiegowa.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == faktura_id

    odp = klient.post(
        "/bank/cofnij-przypisanie",
        data={"csrf": csrf_sesji, "pozycja_id": str(pozycja_id), "token_operacji": TOKEN + "c"},
    )

    assert odp.status_code == 200 and "przypisanie cofnięte" in odp.text
    assert baza_ksiegowa.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None
    operacje = [
        w[0]
        for w in baza_ksiegowa.execute(
            "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'wyciag_pozycja' AND encja_id = ? ORDER BY id",
            (pozycja_id,),
        )
    ]
    assert operacje[-1] == "dopasowanie_platnosci_cofniete"


@pokrywa_mutacje("rozdziel_zaplate_zakupu")
def test_rozdzial_zakupu_na_stronie_dzieli_wydatek_na_dwie_faktury(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona: wydatek 1 230,00 zł z rachunku w PLN rozdzielony polem „Rozdział zapłaty zakupu” na FZ/K1 (1 000,00 zł)
    i FZ/K2 (230,00 zł). Skutek w bazie: dwa przydziały w groszach, suma równa wydatkowi."""
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    faktura_1 = _zakup(baza_ksiegowa, nr_ksef="KSEF-K1", numer="FZ/K1", nip=NIP_A, brutto="1000.00", vat="0.00")
    faktura_2 = _zakup(baza_ksiegowa, nr_ksef="KSEF-K2", numer="FZ/K2", nip=NIP_A, brutto="230.00", vat="0.00")
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-1230.00"), opis="Przelew za dwie faktury")

    odp = klient.post(
        "/bank/rozdziel-zakupu",
        data={
            "csrf": csrf_sesji,
            "pozycja_id": str(pozycja_id),
            "przydzialy": f"{faktura_1}:1000,00; {faktura_2}:230,00",
            "token_operacji": TOKEN + "r",
        },
    )

    assert odp.status_code == 200 and "wydatek rozdzielony na 2 faktur zakupu" in odp.text
    przydzialy = baza_ksiegowa.execute(
        "SELECT faktura_zakupu_id, kwota_grosze FROM wyciag_pozycja_przypisanie_zakup "
        "WHERE pozycja_id = ? ORDER BY faktura_zakupu_id",
        (pozycja_id,),
    ).fetchall()
    assert [tuple(w) for w in przydzialy] == [(faktura_1, 100000), (faktura_2, 23000)]


@pokrywa_mutacje("cofnij_rozdzial_zakupu")
def test_cofniecie_rozdzialu_zakupu_na_stronie_zdejmuje_przydzialy(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona: rozdział wydatku 1 230,00 zł (FZ/K1 1 000,00 zł, FZ/K2 230,00 zł), potem cofnięcie z sekcji
    „Cofnięcie rozdziału zakupu”. Skutek w bazie: brak przydziałów, więc faktury wracają do nieopłaconych."""
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    faktura_1 = _zakup(baza_ksiegowa, nr_ksef="KSEF-K1", numer="FZ/K1", nip=NIP_A, brutto="1000.00", vat="0.00")
    faktura_2 = _zakup(baza_ksiegowa, nr_ksef="KSEF-K2", numer="FZ/K2", nip=NIP_A, brutto="230.00", vat="0.00")
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-1230.00"), opis="Przelew za dwie faktury")
    rozdzial = klient.post(
        "/bank/rozdziel-zakupu",
        data={
            "csrf": csrf_sesji,
            "pozycja_id": str(pozycja_id),
            "przydzialy": f"{faktura_1}:1000,00; {faktura_2}:230,00",
            "token_operacji": TOKEN + "r",
        },
    )
    assert rozdzial.status_code == 200
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 2

    odp = klient.post(
        "/bank/cofnij-rozdzial-zakupu",
        data={"csrf": csrf_sesji, "pozycja_id": str(pozycja_id), "token_operacji": TOKEN + "c"},
    )

    assert odp.status_code == 200 and "rozdział zakupu cofnięty" in odp.text
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 0


@pokrywa_mutacje("zapisz_rozstrzygniecie_mpp")
def test_rozstrzygniecie_mpp_na_stronie_zapisuje_wpis_i_nie_rusza_znacznika(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona: zapłata 24 600,00 zł poza MPP za fakturę 24 600,00 zł brutto (znacznik 0), potem formularz
    „Rozstrzygnięcie zapłaty poza MPP” z rodzajem koszt skorygowany. Skutek w bazie: jeden wiersz rozstrzygnięcia
    z datą z formularza, a znacznik `zaplata_mpp` dalej 0."""
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    faktura = _zakup(baza_ksiegowa, nr_ksef="KSEF-MPP-S", numer="FZ/MPP-S", nip=NIP_A, brutto="24600.00", vat="4600.00")
    pozycja = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-24600.00"), opis="Przelew za fakturę")
    baza_ksiegowa.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = ?, pewnosc_dopasowania = 'pewne', zaplata_mpp = 0 WHERE id = ?",
        (faktura, pozycja),
    )
    baza_ksiegowa.commit()

    odp = klient.post(
        "/bank/mpp-rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "pozycja_id": str(pozycja),
            "faktura_id": str(faktura),
            "rodzaj": "koszt_skorygowany",
            "data": "2027-01-10",
            "token_operacji": TOKEN + "m",
        },
    )

    assert odp.status_code == 200 and "zapisano rozstrzygnięcie" in odp.text
    assert [tuple(w) for w in baza_ksiegowa.execute("SELECT rodzaj, data FROM mpp_rozstrzygniecie").fetchall()] == [
        ("koszt_skorygowany", "2027-01-10")
    ]
    assert baza_ksiegowa.execute("SELECT zaplata_mpp FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] == 0


@pokrywa_mutacje("cofnij_rozstrzygniecie_mpp")
def test_cofniecie_rozstrzygniecia_mpp_na_stronie_zdejmuje_wpis(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona: rozstrzygnięcie zapisane tak jak w teście wyżej, potem cofnięcie z tym samym rodzajem. Skutek: zero
    wierszy, a odpowiedź mówi, że cofnięto."""
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    faktura = _zakup(baza_ksiegowa, nr_ksef="KSEF-MPP-C", numer="FZ/MPP-C", nip=NIP_A, brutto="24600.00", vat="4600.00")
    pozycja = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-24600.00"), opis="Przelew za fakturę")
    baza_ksiegowa.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = ?, pewnosc_dopasowania = 'pewne', zaplata_mpp = 0 WHERE id = ?",
        (faktura, pozycja),
    )
    baza_ksiegowa.commit()
    klient.post(
        "/bank/mpp-rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "pozycja_id": str(pozycja),
            "faktura_id": str(faktura),
            "rodzaj": "koszt_skorygowany",
            "data": "2027-01-10",
            "token_operacji": TOKEN + "m",
        },
    )

    odp = klient.post(
        "/bank/mpp-cofnij",
        data={
            "csrf": csrf_sesji,
            "pozycja_id": str(pozycja),
            "faktura_id": str(faktura),
            "rodzaj": "koszt_skorygowany",
            "token_operacji": TOKEN + "u",
        },
    )

    assert odp.status_code == 200 and "cofnięto rozstrzygnięcie" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM mpp_rozstrzygniecie").fetchone()[0] == 0


def test_strona_bank_ma_formularz_cofniecia_rozstrzygniecia_mpp(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Formularz cofnięcia na stronie: po zapisanym rozstrzygnięciu GET `/bank` ma formularz z akcją `/bank/mpp-cofnij`,
    z tym samym rodzajem i id zapłaty oraz faktury, które zapisało rozstrzygnięcie. Bez formularza jedyną drogą jest
    CLI albo okno, a karta ukryta przez pomyłkowe rozstrzygnięcie nie wraca na stronie. Na starym kodzie formularza
    nie ma: asercja na `action="/bank/mpp-cofnij"` pada."""
    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    faktura = _zakup(baza_ksiegowa, nr_ksef="KSEF-MPP-F", numer="FZ/MPP-F", nip=NIP_A, brutto="24600.00", vat="4600.00")
    pozycja = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-24600.00"), opis="Przelew za fakturę")
    baza_ksiegowa.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = ?, pewnosc_dopasowania = 'pewne', zaplata_mpp = 0 WHERE id = ?",
        (faktura, pozycja),
    )
    baza_ksiegowa.commit()
    klient.post(
        "/bank/mpp-rozstrzygnij",
        data={
            "csrf": csrf_sesji,
            "pozycja_id": str(pozycja),
            "faktura_id": str(faktura),
            "rodzaj": "dostawca_rozliczyl_vat",
            "data": "2027-01-10",
            "token_operacji": TOKEN + "f",
        },
    )

    tekst = klient.get("/bank").text

    assert 'action="/bank/mpp-cofnij"' in tekst
    assert f'name="pozycja_id" value="{pozycja}"' in tekst
    assert f'name="faktura_id" value="{faktura}"' in tekst
    assert 'value="dostawca_rozliczyl_vat"' in tekst


@pokrywa_mutacje("cofnij_brak_dopasowania")
def test_cofniecie_brak_dopasowania_na_stronie_zdejmuje_wpis_i_pisze_dziennik(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona: wpłata 1 230,00 zł płacąca FV/2026/1 oznaczona „brak dopasowania” (omyłkowo), potem cofnięcie z sekcji
    „Cofnij „brak dopasowania””. Skutek w bazie: wiersz rozstrzygnięcia znika, a dziennik ma wpis cofnięcia."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    bank_dopasowanie.oznacz_bez_dopasowania(baza_ksiegowa, pozycja_id)

    odp = klient.post(
        "/bank/cofnij-brak",
        data={"csrf": csrf_sesji, "pozycja_id": str(pozycja_id), "token_operacji": TOKEN + "d"},
    )

    assert odp.status_code == 200 and "cofnięto" in odp.text
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 0
    operacje = [
        w[0]
        for w in baza_ksiegowa.execute(
            "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'wyciag_pozycja' AND encja_id = ? ORDER BY id",
            (pozycja_id,),
        )
    ]
    assert operacje[-1] == "dopasowanie_platnosci_brak_cofniete"


def _liczba_przydzialow_zakupu(baza, pozycja_id: int) -> int:
    return baza.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0]


@pokrywa_mutacje("cofnij_rozdzial_zakupu")
def test_cofniecie_rozdzialu_odmowa_zwalnia_token_i_ponowne_cofniecie_dziala(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Odmowa cofnięcia wydatku bez rozdziału nic nie zapisuje, więc zwalnia token. Gdy rozdział powstaje inną
    drogą, ten sam formularz z tym samym tokenem go cofa, a w bazie nie ma przydziałów. Zamknięty token oddałby
    zapamiętaną odmowę zamiast wykonania."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    faktura_1 = _zakup(baza_ksiegowa, nr_ksef="KSEF-K1", numer="FZ/K1", nip=NIP_A, brutto="1000.00", vat="0.00")
    faktura_2 = _zakup(baza_ksiegowa, nr_ksef="KSEF-K2", numer="FZ/K2", nip=NIP_A, brutto="230.00", vat="0.00")
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-1230.00"), opis="Przelew za dwie faktury")
    formularz = {"csrf": csrf_sesji, "pozycja_id": str(pozycja_id), "token_operacji": TOKEN + "h"}

    bez_rozdzialu = klient.post("/bank/cofnij-rozdzial-zakupu", data=formularz)

    assert bez_rozdzialu.status_code == 200 and "nie jest rozdzielona" in bez_rozdzialu.text
    bank_dopasowanie.rozdziel_zaplate_zakupu(
        baza_ksiegowa,
        pozycja_id,
        przydzialy=[(faktura_1, Decimal("1000.00")), (faktura_2, Decimal("230.00"))],
    )
    assert _liczba_przydzialow_zakupu(baza_ksiegowa, pozycja_id) == 2

    odp = klient.post("/bank/cofnij-rozdzial-zakupu", data=formularz)

    assert odp.status_code == 200 and "rozdział zakupu cofnięty" in odp.text
    assert _liczba_przydzialow_zakupu(baza_ksiegowa, pozycja_id) == 0


@pokrywa_mutacje("cofnij_brak_dopasowania")
def test_cofniecie_brak_odmowa_zwalnia_token_i_ponowne_cofniecie_dziala(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Ta sama zasada co przy cofnięciu rozdziału: odmowa bez rozstrzygnięcia zwalnia token, a rozstrzygnięcie
    zapisane inną drogą cofa się tym samym formularzem."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/2", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/2")
    formularz = {"csrf": csrf_sesji, "pozycja_id": str(pozycja_id), "token_operacji": TOKEN + "b"}

    bez_rozstrzygniecia = klient.post("/bank/cofnij-brak", data=formularz)

    assert bez_rozstrzygniecia.status_code == 200 and "nie ma rozstrzygnięcia" in bez_rozstrzygniecia.text
    bank_dopasowanie.oznacz_bez_dopasowania(baza_ksiegowa, pozycja_id)
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 1

    odp = klient.post("/bank/cofnij-brak", data=formularz)

    assert odp.status_code == 200 and "cofnięto" in odp.text
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 0


class _PolaFormularza(HTMLParser):
    """Pola `input` formularza o danym `action`, tak jak są wyrenderowane na stronie."""

    def __init__(self, akcja: str) -> None:
        super().__init__()
        self._akcja = akcja
        self._w_formularzu = False
        self.pola: list[dict[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        atrybuty = dict(attrs)
        if tag == "form":
            self._w_formularzu = atrybuty.get("action") == self._akcja
        elif tag == "input" and self._w_formularzu:
            self.pola.append(atrybuty)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._w_formularzu = False


def _pole_mpp_rozdzialu(klient) -> tuple[str, set[str]]:
    """Nazwa pola MPP i jego wartości z formularza „Rozdziel zapłatę” na stronie Bank."""
    parser = _PolaFormularza("/bank/rozdziel-zakupu")
    parser.feed(klient.get(f"/bank?okres={OKRES}").text)
    radia = [p for p in parser.pola if p.get("type") == "radio"]
    nazwy = {p.get("name") or "" for p in radia}
    assert len(nazwy) == 1
    return nazwy.pop(), {p.get("value") or "" for p in radia}


def _przydzialy_zakupu(baza, pozycja_id: int) -> list[tuple[int, int, int | None]]:
    return [
        tuple(w)
        for w in baza.execute(
            "SELECT faktura_zakupu_id, kwota_grosze, zaplata_mpp FROM wyciag_pozycja_przypisanie_zakup "
            "WHERE pozycja_id = ? ORDER BY faktura_zakupu_id",
            (pozycja_id,),
        ).fetchall()
    ]


@pokrywa_mutacje("rozdziel_zaplate_zakupu")
@pytest.mark.parametrize(("odpowiedz", "znacznik"), [("tak", 1), ("nie", 0)])
def test_rozdzial_zakupu_mpp_pyta_w_formularzu_i_zapisuje_odpowiedz(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path, odpowiedz, znacznik
):
    """Strona: faktura 24 600,00 zł z P_18A = 1 wymaga odpowiedzi o MPP. POST bez pola `mpp` to odmowa bez
    przydziałów. Ten sam token z odpowiedzią z formularza zapisuje przydział: „tak” daje znacznik 1, „nie” daje 0.
    Nazwę pola i wartości bierze test z wyrenderowanego formularza, więc zmiana w szablonie czerwieni test."""
    from tests.test_bank_zaplata_mpp import _zakup as zakup_mpp

    _rachunek_wlasny(baza_ksiegowa, "PL0", "PLN")
    faktura = zakup_mpp(baza_ksiegowa, tmp_path, numer="MPP-WEB", brutto="24600.00", vat="4600.00", p18a="1")
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa, kwota=Decimal("-24600.00"), opis="Przelew za FV MPP-WEB", data_waluty="2027-01-05"
    )
    pole, wartosci = _pole_mpp_rozdzialu(klient)
    assert wartosci == {"tak", "nie"}
    formularz = {
        "csrf": csrf_sesji,
        "pozycja_id": str(pozycja_id),
        "przydzialy": f"{faktura}:24600,00",
        "token_operacji": TOKEN + "m",
    }

    bez_odpowiedzi = klient.post("/bank/rozdziel-zakupu", data=formularz)

    assert "podlega MPP" in bez_odpowiedzi.text
    assert _przydzialy_zakupu(baza_ksiegowa, pozycja_id) == []

    z_odpowiedzia = klient.post("/bank/rozdziel-zakupu", data={**formularz, pole: odpowiedz})

    assert z_odpowiedzia.status_code == 200 and "rozdzielony" in z_odpowiedzia.text
    assert _przydzialy_zakupu(baza_ksiegowa, pozycja_id) == [(faktura, 2460000, znacznik)]


def test_odmowa_odczytu_pozycji_nie_pokazuje_stanu_rozliczonego(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    """Odmowa odczytu pozycji wyciągu: strona mówi „stan nieznany”, a nie „wszystko dopasowane” ani
    „Wszystkie pozycje są rozliczone”. Odmowa nie znaczy, że pozycji nie ma."""
    from eliczydlo.bledy import BankError

    def odmowa(*_args, **_kwargs):
        raise BankError("Odczyt pozycji odmówiony w teście.", kod="bank.test_odczyt")

    monkeypatch.setattr(polecenia, "pobierz_nierozliczone_pozycje_wyciagu", odmowa)
    odp = klient.get(f"/bank?okres={OKRES}")

    assert odp.status_code == 200
    assert "stan nieznany" in odp.text
    assert "wszystko dopasowane" not in odp.text
    # „nie wiadomo, czy są rozliczone” jest poprawnym przyznaniem, że stanu nie wiadomo, więc sprawdzam
    # zdanie twierdzące, a nie sam podciąg.
    assert "Wszystkie pozycje wyciągu" not in odp.text


def test_formularz_rozstrzygniecia_pokazuje_odmowy_i_wymaga_wyboru(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Cele HTMX to div z aria-live, do którego ui.js wstawia odmowę z odpowiedzi 400 albo 409 (test_ui_js_odmowy).
    Radio „wybor” ma required, więc pusty wybór nie wychodzi z przeglądarki."""
    pozycja_id = _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("-12.34"), opis="oplata c238 required")
    tekst = klient.get(f"/bank?okres={OKRES}").text

    assert f'id="wynik-pozycji-{pozycja_id}" aria-live="polite"></div>' in tekst
    assert 'name="wybor" value="sprzedaz" required>' in tekst
    assert 'name="wybor" value="zakup" required>' in tekst
    assert 'name="wybor" value="brak" required>' in tekst


def test_zakladki_okresu_po_imporcie_ida_na_ekran_bank_a_nie_pod_post(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona po wgraniu wyciągu jest odpowiedzią na POST /bank/mt940. Zakładki miesięcy muszą mieć
    adres ekranu (/bank?okres=…), bo odsyłacz względny poszedłby na /bank/mt940 i dał 405."""
    odp = _wgraj(klient, csrf_sesji, "wyciag wrzesien.sta", FIXTURE_20.read_bytes())

    assert odp.status_code == 200, odp.text
    assert 'href="?okres=' not in odp.text
    assert f'href="/bank?okres={OKRES}"' in odp.text
    assert klient.get(f"/bank?okres={OKRES}").status_code == 200


def test_dwie_odmowy_pokazuja_powod_w_kazdej_sekcji(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    """Dwa odczyty odmawiają naraz: każda sekcja pokazuje swój powód. Drugi powód nie znika za pierwszym,
    a sekcja nie wraca do pustego, spokojnego stanu."""
    from eliczydlo.bledy import BankError

    def odmowa(komunikat: str):
        def odczyt(*_args, **_kwargs):
            raise BankError(komunikat, kod="bank.test_odczyt")

        return odczyt

    monkeypatch.setattr(polecenia, "pobierz_propozycje_bankowe", odmowa("Propozycje odmowione w tescie."))
    monkeypatch.setattr(polecenia, "pobierz_reguly_bankowe", odmowa("Reguly odmowione w tescie."))
    tekst = klient.get(f"/bank?okres={OKRES}").text

    assert "Propozycje odmowione w tescie." in tekst
    assert "Reguly odmowione w tescie." in tekst
    assert "Nie udało się odczytać propozycji wpisów" in tekst
    assert "Nie udało się odczytać reguł tytułów" in tekst
    assert "Brak propozycji: pozycje bez faktury" not in tekst
    assert "Brak reguł tytułów" not in tekst


@pokrywa_mutacje("dopasuj_wyciag_i_eksportuj")
def test_kandydat_z_przejrzenia_podaje_id_faktury(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Wynik dopasowania podaje id faktury kandydata, bo formularz rozstrzygnięcia przyjmuje id, a nie numer.
    Przelew 1230,00 zł bez numeru w tytule i jedna faktura 1230,00 zł: kandydat jest niepewny."""
    baza_ksiegowa.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL0', NULL, 'PLN', 'recznie', 1, 0)"
    )
    baza_ksiegowa.commit()
    faktura_id = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/7")
    _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("1230.00"), opis="przelew bez numeru faktury")
    odp = klient.post("/bank/dopasuj", data={"csrf": csrf_sesji, "token_operacji": TOKEN + "id"})

    assert odp.status_code == 200
    assert f"faktura sprzedaz FV/2026/7 (id {faktura_id}, niepewne" in tekst_strony(odp)


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_banku_ma_formularze_rozdzialu_i_rozrachunkow(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Trasy rozdziału, cofnięcia przypisania, rozliczenia rozrachunku i cofnięcia rozliczenia
    mają formularze na stronie banku. Bez formularzy te adresy nie występują w HTML i asercje nie przechodzą.
    Rozliczenia są tylko w księgach handlowych, a spółka je prowadzi.
    """
    tekst = klient.get(f"/bank?okres={OKRES}").text

    assert 'action="/bank/rozdziel"' in tekst
    assert 'name="przydzialy"' in tekst
    assert 'action="/bank/cofnij-przypisanie"' in tekst
    assert 'action="/bank/rozlicz-rozrachunek"' in tekst
    assert 'action="/bank/cofnij-rozliczenie"' in tekst
    assert 'name="rozliczenie_id"' in tekst


@pokrywa_mutacje("rozlicz_rozrachunek")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odmowa_rozliczenia_zwalnia_token_i_poprawka_przechodzi(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Odmowa „rozlicz rozrachunek” (zapis, którego nie ma) nic nie zapisuje, więc poprawione
    wysłanie tym samym tokenem ma się wykonać. Przed poprawką token zostawał zamknięty i poprawka dostawała starą odmowę."""
    from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki

    faktura_id, rozrachunek_id = _zadekretowany_zakup_eur(ustawienia.cfg, baza_ksiegowa)
    _wstaw_zaplate_eur(baza_ksiegowa, faktura_id=faktura_id, kwota="-5350.00")
    klient.post("/bank/domknij-rozrachunki", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    stare = ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id)[0]
    klient.post(
        "/bank/cofnij-rozliczenie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rozliczenie_id": str(stare.id)},
    )
    token = TOKEN + "r"
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": token,
        "rozrachunek_id": str(rozrachunek_id),
        "kwota": "",
        "pozycja_id": "",
    }

    odmowa = klient.post("/bank/rozlicz-rozrachunek", data={**dane, "zapis_id": "999999"})

    assert odmowa.status_code == 200 and "Nie ma zapisu o identyfikatorze 999999" in odmowa.text
    assert ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id) == []

    poprawka = klient.post("/bank/rozlicz-rozrachunek", data={**dane, "zapis_id": str(stare.zapis_id)})

    assert poprawka.status_code == 200 and "zapisane" in poprawka.text
    assert [r.zapis_id for r in ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id)] == [stare.zapis_id]


@pokrywa_mutacje("cofnij_rozliczenie")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odmowa_cofniecia_rozliczenia_zwalnia_token_i_poprawka_przechodzi(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Odmowa „cofnij rozliczenie” (numer, którego nie ma) nic nie zdejmuje, więc poprawione
    wysłanie tym samym tokenem ma się wykonać i cofnąć rozliczenie."""
    from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki

    faktura_id, rozrachunek_id = _zadekretowany_zakup_eur(ustawienia.cfg, baza_ksiegowa)
    _wstaw_zaplate_eur(baza_ksiegowa, faktura_id=faktura_id, kwota="-5350.00")
    klient.post("/bank/domknij-rozrachunki", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    rozliczenie_id = ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id)[0].id
    token = TOKEN + "c"

    odmowa = klient.post(
        "/bank/cofnij-rozliczenie",
        data={"csrf": csrf_sesji, "token_operacji": token, "rozliczenie_id": "999999"},
    )

    assert odmowa.status_code == 200 and "Nie ma rozliczenia o identyfikatorze 999999" in odmowa.text
    assert len(ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id)) == 1

    poprawka = klient.post(
        "/bank/cofnij-rozliczenie",
        data={"csrf": csrf_sesji, "token_operacji": token, "rozliczenie_id": str(rozliczenie_id)},
    )

    assert poprawka.status_code == 200 and "cofnięte" in poprawka.text
    assert ksiegi_rozrachunki.rozliczenia(baza_ksiegowa, rozrachunek_id) == []


def test_strona_pokazuje_zaplate_bez_daty_zlecenia_i_zapisuje_date(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona: zapłata dopasowana do faktury zakupu bez daty zlecenia jest w sekcji z formularzem. Wysłanie daty
    zapisuje ją w pozycji (ta sama usługa co CLI i okno) i zdejmuje zapłatę z listy."""
    faktura_id = _zakup(baza_ksiegowa, nr_ksef="KSEF-WEB-ZL", numer="FZ/WEB-ZL", nip=NIP_A)
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa, kwota=Decimal("-24600.00"), data_waluty="2027-01-05", opis="przelew za FZ/WEB-ZL"
    )
    baza_ksiegowa.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = ? WHERE id = ?", (faktura_id, pozycja_id))
    baza_ksiegowa.commit()

    strona = klient.get("/bank")

    assert strona.status_code == 200
    assert 'id="zaplaty-bez-daty"' in strona.text
    assert "przelew za FZ/WEB-ZL" in strona.text
    assert f'name="pozycja_id" value="{pozycja_id}"' in strona.text

    odp = klient.post(
        "/bank/data-zlecenia",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "zl",
            "pozycja_id": str(pozycja_id),
            "data_zlecenia": "2027-01-04",
        },
    )

    assert odp.status_code == 200
    assert baza_ksiegowa.execute("SELECT data_zlecenia FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == "2027-01-04"
    assert 'id="zaplaty-bez-daty"' not in klient.get("/bank").text


@pokrywa_mutacje("ustaw_znacznik_mpp")
def test_strona_pokazuje_zaplate_bez_znacznika_mpp_i_ustawia_znacznik(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona: zapłata za fakturę zakupu bez znacznika MPP jest w sekcji z przyciskami tak/nie. Wybór „tak” zapisuje
    `zaplata_mpp = 1` w pozycji (ta sama usługa co CLI `bank mpp` i okno) i zdejmuje zapłatę z listy. Pusty znacznik
    po dopasowaniu automatycznym zostaje pusty, dopóki nikt go nie ustawi."""
    faktura_id = _zakup(baza_ksiegowa, nr_ksef="KSEF-WEB-MPP", numer="FZ/WEB-MPP", nip=NIP_A)
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa, kwota=Decimal("-24600.00"), data_waluty="2027-01-05", opis="przelew za FZ/WEB-MPP"
    )
    baza_ksiegowa.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = ? WHERE id = ?", (faktura_id, pozycja_id))
    baza_ksiegowa.commit()

    strona = klient.get("/bank")

    assert strona.status_code == 200
    assert 'id="zaplaty-bez-mpp"' in strona.text
    assert f'name="pozycja_id" value="{pozycja_id}"' in strona.text
    assert baza_ksiegowa.execute("SELECT zaplata_mpp FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None

    odp = klient.post(
        "/bank/znacznik-mpp",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "mpp",
            "pozycja_id": str(pozycja_id),
            "zaplata_mpp": "tak",
        },
    )

    # Skutek: znacznik w bazie i wpis dziennika, nie sam kod 200.
    assert odp.status_code == 200
    assert baza_ksiegowa.execute("SELECT zaplata_mpp FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == 1
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'znacznik_mpp_ustawiony' AND encja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 1
    assert 'id="zaplaty-bez-mpp"' not in klient.get("/bank").text


@pokrywa_mutacje("uzupelnij_roznice_kursowa")
def test_strona_uzupelnia_roznice_kursowa_dla_pary_bez_wpisu_raz(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Strona: para w walucie obcej zapisana bez wpisu różnicy (stan sprzed zmiany automatu) jest w sekcji. Kurs NBP na rachunku w walucie faktury
    księguje różnicę (jeden wiersz `roznica_kursowa`) i zdejmuje parę z listy. Drugie wysłanie tego samego formularza
    odmawia, bo różnica za tę zapłatę już jest."""
    from types import SimpleNamespace

    monkeypatch.setattr(
        "eliczydlo.kursy.nbp.pobierz",
        lambda waluta, dzien, *a, **k: SimpleNamespace(
            kurs=Decimal("4.2500"), tabela="173/A/NBP/2026", data_publikacji=dzien, blad=None
        ),
    )
    _remanent_2026(baza_ksiegowa)
    faktura_id = _faktura_sprzedazy_zagraniczna(baza_ksiegowa)
    # Rachunek w euro: kurs NBP przy zapłacie w walucie faktury (art. 24c), bez tego kartoteka nie zna waluty wyciągu.
    _rachunek_wlasny(baza_ksiegowa, "PL0", "EUR")
    pozycja_id = _dodaj_pozycje(
        baza_ksiegowa, kwota=Decimal("1000.00"), data_waluty="2026-10-15", rachunek_wlasny="PL0", opis="Zaplata FV/2026/1"
    )
    baza_ksiegowa.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ?, pewnosc_dopasowania = 'pewne' WHERE id = ?",
        (faktura_id, pozycja_id),
    )
    baza_ksiegowa.commit()

    strona = klient.get("/bank")
    assert 'id="pary-bez-roznicy"' in strona.text
    assert f'name="pozycja_id" value="{pozycja_id}"' in strona.text

    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "roz",
        "pozycja_id": str(pozycja_id),
        "kurs": "4,2500",
        "kwota_waluty": "",
    }
    odp = klient.post("/bank/roznica-uzupelnij", data=dane)

    # Rachunek w walucie faktury wymaga kursu NBP, więc strona tylko zleca zadanie `bank_roznica_uzupelnij`.
    # Wiersz różnicy powstaje dopiero, gdy worker je wykona (tu tym samym procesem, z podmienionym kursem).
    assert odp.status_code == 200
    assert [tuple(w) for w in baza_ksiegowa.execute("SELECT rodzaj, stan FROM kolejka_zadan").fetchall()] == [
        ("bank_roznica_uzupelnij", "oczekuje")
    ]
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 0
    zadanie = worker_petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie

    # Skutek: jeden wiersz różnicy w bazie.
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 1
    assert 'id="pary-bez-roznicy"' not in klient.get("/bank").text

    # Powtórka z nowym tokenem: usługa odmawia, a baza nie dostaje drugiego wiersza.
    klient.post("/bank/roznica-uzupelnij", data={**dane, "token_operacji": TOKEN + "roz2"})
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 1


_OSTRZEZENIE_ZAPISU = "Zapis jest w bazie, ale plik wyciągów nie powstał (test). Uruchom bank eksportuj."


@pytest.mark.parametrize(
    "trasa, funkcja, pola",
    [
        ("/bank/rozdziel", "rozdziel_wplate", {"pozycja_id": "1", "przydzialy": "1:1,00"}),
        ("/bank/cofnij-przypisanie", "cofnij_przypisanie", {"pozycja_id": "1"}),
        ("/bank/rozdziel-zakupu", "rozdziel_zaplate_zakupu", {"pozycja_id": "1", "przydzialy": "1:1,00"}),
        ("/bank/cofnij-rozdzial-zakupu", "cofnij_rozdzial_zakupu", {"pozycja_id": "1"}),
        ("/bank/data-zlecenia", "ustaw_date_zlecenia", {"pozycja_id": "1", "data_zlecenia": "2026-12-01"}),
        ("/bank/znacznik-mpp", "ustaw_znacznik_mpp", {"pozycja_id": "1", "zaplata_mpp": "tak"}),
    ],
)
def test_ostrzezenie_zapisu_wraca_w_odpowiedzi_bez_przeladowania_widoku(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, monkeypatch, trasa, funkcja, pola
):
    """Zapis w bazie jest, a plik eksportu nie powstał: trasa ma pokazać ostrzeżenie w tekście odpowiedzi i zostawić
    je na ekranie. Przeładowanie widoku (`HX-Refresh`) by je zgubiło, więc go nie ma."""
    from eliczydlo.klienci import polecenia
    from eliczydlo.uslugi.bank import WynikRozstrzygniecia

    monkeypatch.setattr(
        polecenia,
        funkcja,
        lambda *_args, **_kwargs: WynikRozstrzygniecia(eksport=[], uwagi="", ostrzezenia=[_OSTRZEZENIE_ZAPISU]),
    )

    odp = klient.post(trasa, data={"csrf": csrf_sesji, "token_operacji": TOKEN, **pola})

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "plik wyciągów nie powstał (test)" in odp.text
