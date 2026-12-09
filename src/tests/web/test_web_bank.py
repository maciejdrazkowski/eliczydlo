"""Ekran „Bank” na stronie: widok = te same funkcje adaptera co
okno, mutacje (dopasowanie, rozstrzygnięcie, domknięcie rozrachunków,
import MT940) zostawiają skutek w bazie i w `dane/eksport/`, drugi
POST z tym samym tokenem to jeden skutek, upload MT940 ma limit
1 MiB, odmawia plików obcych i uszkodzonych, a po błędzie nie zostawia
niczego na dysku.

MUTACJA-DOWOD: w `web/trasy/bank.py` limit w
`EKRAN.limity_wgrywania` podniesiony ponad `LIMIT_MT940` oraz usunięte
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

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.web.ekrany import LIMIT_MT940
from tests.conftest import REPO_ROOT
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje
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
    assert "nie została wykonana drugi raz" in drugi.text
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
    assert "nie została wykonana drugi raz" in drugi.text
    wiersze = baza_ksiegowa.execute(
        "SELECT rozrachunek_id, wyciag_pozycja_id FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ?",
        (pozycja_id,),
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [(zadekretowana.rozrachunek_id, pozycja_id)]
    assert baza_ksiegowa.execute("SELECT count(*) FROM rozliczenie_rozrachunku").fetchone()[0] == przed + 1


# --- upload MT940 ------------------------------------------------------------


@pokrywa_mutacje("importuj_mt940_i_eksportuj")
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
    tuz_ponad = b"A" * (LIMIT_MT940 + 1)
    assert _wgraj(klient, csrf_sesji, "duzy.sta", tuz_ponad).status_code == 413
    wyraznie_ponad = b"A" * (LIMIT_MT940 + 200 * 1024)
    assert _wgraj(klient, csrf_sesji, "duzy2.sta", wyraznie_ponad, token=TOKEN + "z").status_code == 413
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
