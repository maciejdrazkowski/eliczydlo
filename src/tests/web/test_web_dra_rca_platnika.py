"""DRA i RCA płatnika na stronie (KEDU 5.7 z osobami zgłoszonymi): ekran „Płace” i panel na Podatkach (JDG).

Trasy wołają te same adaptery co okno i CLI: plik (`zapisz_dra_rca_kedu`, CLI
`zus dra-rca-kedu`), odnotowanie (`odnotuj_zlozenie_dra_rca_kedu`), wpłata
(`zaplac_skladki_platnika`), nkup (`ujmij_nkup_skladek_spolki`) i kod QR składek.
Sumy i kol. 15 liczone ręcznie w `test_zus_kedu_platnika.py` i `test_place_wplaty.py`.
PESEL właściciela JDG jest zmyślony (dane testowe ZUS) i nie może trafić do odpowiedzi,
wydruku ani `web.db`.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import kontekst_testowy, oznacz_profil_vat
from tests.test_place_lista import wpis_choroby_na_liscie
from tests.test_zus_kedu_platnika import (
    _anna_zatwierdzona,
    _pesel_nr,
    _platnik_21_osob_z_dwunastoma_listami,
    _stopa,
    _umowa,
    _wlasciciel_jdg,
    _zasilek,
    przygotuj_mzp_styczen_2027,
)
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import TOKEN, liczba_dziennika, tekst_strony, uruchom_cli, wiersze

PESEL_WLASCICIEL = "75031500005"
OKRES = "2026-12"
TOKEN_2 = "b" * 32
PLIK = f"{OKRES}-dra-platnika-kedu.xml"
_RACHUNEK_ZUS = "74101000712222111111111100"


@pytest.fixture(autouse=True)
def _dane_platnika_jdg(podmiot_web: Path) -> None:
    """DRA bierze imię, nazwisko i datę urodzenia płatnika JDG z `[podatnik]`, a kod QR
    rachunek składkowy z `[zus]`. Dane zmyślone; data urodzenia zgodna z PESEL-em testowym."""
    tekst = podmiot_web.read_bytes().decode("utf-8")
    for pole, wartosc in (("imie", "Jan"), ("nazwisko", "Testowy"), ("data_urodzenia", "1975-03-15")):
        tekst, ile = re.subn(rf'(?m)^{pole} = "[^"]*"', f'{pole} = "{wartosc}"', tekst)
        assert ile == 1, pole
    assert "[zus]" not in tekst
    # II.p6 RCA płatnika JDG z `[zus]` (poradnik ZUS DRA): bez nazwy skróconej program odmawia.
    tekst += f'\n[zus]\nnazwa_skrocona_platnika = "Testowa JDG"\nrachunek_skladkowy = "{_RACHUNEK_ZUS}"\n'
    podmiot_web.write_bytes(tekst.encode("utf-8"))


def _przygotuj(ustawienia, conn, *, z_osobami: bool = True) -> None:
    """JDG z właścicielem na pełnym ZUS i (opcjonalnie) pracownicą z zatwierdzoną listą
    za listopad, wypłata 10.12.2026. Remanent 2026 jak w `test_place_wplaty.py`: wpłata
    JDG wpada do KPiR."""
    if not kpir_model.czy_remanent_istnieje(conn, 2026, "poczatkowy"):
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    oznacz_profil_vat(conn)
    _wlasciciel_jdg(conn)
    if z_osobami:
        _anna_zatwierdzona(ustawienia.cfg, conn, kontekst_testowy("DRA płatnika: lista płac"))
    conn.commit()


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


def _plik(cfg) -> Path:
    return cfg.sciezka("biezace") / "2026" / "zus" / PLIK


def _liczba_wplat_platnika(conn) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM wplata WHERE rodzaj = ?", (podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,)
    ).fetchone()[0]


def test_strona_pokazuje_wymog_i_przyciski_gdy_sa_osoby(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa)

    odp = klient.get(f"/podatki?okres={OKRES}&rok=2026&karta=skladka")

    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "DRA i RCA płatnika za 2026-12 jest wymagana" in tekst
    assert f"Pokaż DRA i RCA płatnika za {OKRES}" in tekst
    assert 'action="/dra-rca-platnika/podglad"' in odp.text
    assert 'action="/dra-rca-platnika/wplata"' in odp.text
    assert PESEL_WLASCICIEL not in odp.text


def test_etykieta_dziecka_do_wieku_czyta_wiek_z_rejestru(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    """Wiek w etykiecie „Dziecko do N lat” idzie z rejestru: zmieniony wpis zmienia tekst strony."""
    from dataclasses import replace
    from decimal import Decimal

    from eliczydlo.podatki import rejestr_regul

    zmienione = tuple(
        replace(r, wartosc=Decimal("3")) if r.klucz == rejestr_regul.ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)
    _przygotuj(ustawienia, baza_ksiegowa)
    # Formularz zasiłku pokazuje się przy zgłoszonej osobie, na którą można wystawić zasiłek.
    _umowa(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst_testowy("etykieta wieku dziecka"),
        imie="Jan",
        nazwisko="Opiekun",
        pesel=_pesel_nr(1),
    )
    baza_ksiegowa.commit()

    odp = klient.get(f"/podatki?okres={OKRES}&rok=2026&karta=skladka")

    assert odp.status_code == 200
    assert "Dziecko do 3 lat" in odp.text


def test_bez_osob_strona_mowi_ze_dra_nie_jest_wymagana_a_plik_odmawia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _przygotuj(ustawienia, baza_ksiegowa, z_osobami=False)

    odp = klient.get(f"/podatki?okres={OKRES}&rok=2026&karta=skladka")

    tekst = tekst_strony(odp)
    assert "DRA i RCA płatnika za 2026-12 nie jest wymagana" in tekst
    assert "brak osób zgłoszonych" in tekst
    assert 'action="/dra-rca-platnika/plik"' not in odp.text

    odmowa = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES)
    assert odmowa.status_code == 409
    assert "Plik DRA i RCA płatnika nie powstał" in tekst_strony(odmowa)
    assert "nie jest wymagana" in tekst_strony(odmowa)
    assert not _plik(ustawienia.cfg).exists()


@pokrywa_mutacje("zapisz_dra_rca_kedu")
def test_plik_jak_z_cli_i_wydruk_z_sumami_bez_peselu(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    _przygotuj(ustawienia, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES)

    assert odp.status_code == 200, odp.text
    plik = _plik(ustawienia.cfg)
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    tekst = tekst_strony(odp)
    assert sha in tekst and str(plik) in tekst
    assert "Składki społeczne (IV.37): 3686.69 zł" in tekst
    assert "IX.02 w pliku KEDU: 4876.67 zł" in tekst
    assert PESEL_WLASCICIEL not in odp.text

    # Ten sam plik bajt w bajt co w wierszu poleceń.
    plik.unlink()
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "dra-rca-kedu", "--okres", OKRES)
    assert kod == 0, wyjscie
    assert hashlib.sha256(plik.read_bytes()).hexdigest() == sha


def test_pobranie_oddaje_plik_i_odmawia_przy_innym_sha256(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa)
    assert _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES).status_code == 200
    plik = _plik(ustawienia.cfg)
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/pobierz", okres=OKRES, sha256=sha)
    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"]
    assert PLIK in odp.headers["content-disposition"]
    assert odp.content == plik.read_bytes()

    inny = _post(klient, csrf_sesji, "/dra-rca-platnika/pobierz", okres=OKRES, sha256="0" * 64)
    assert inny.status_code == 409
    assert "zmieniły się od podglądu" in tekst_strony(inny)
    assert plik.read_bytes() == odp.content


@pokrywa_mutacje("odnotuj_zlozenie_dra_rca_kedu")
def test_odnotowanie_zapisuje_wpis_zus_dra_z_sha256_pliku_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _przygotuj(ustawienia, baza_ksiegowa)
    assert _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES).status_code == 200
    sha = hashlib.sha256(_plik(ustawienia.cfg).read_bytes()).hexdigest()
    pola = {"okres": OKRES, "sha256": sha, "zlozono": "2027-01-15", "identyfikator": "ePlatnik-2"}

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/odnotuj", token=TOKEN_2, **pola)
    powtorka = _post(klient, csrf_sesji, "/dra-rca-platnika/odnotuj", token=TOKEN_2, **pola)

    assert odp.status_code == 200, odp.text
    assert "Odnotowano złożenie ZUS DRA płatnika za 2026-12" in tekst_strony(odp)
    assert powtorka.status_code == 200
    wiersze = baza_ksiegowa.execute(
        "SELECT kanal, rodzaj, okres, zrodlo, sha256_pliku, identyfikator FROM zlozenie"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [("zus_dra", "ZUS DRA", OKRES, "recznie", sha, "ePlatnik-2")]


@pokrywa_mutacje("zaplac_skladki_platnika")
def test_wplata_w_terminie_daje_kol15_w_miesiacu_naleznosci_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """JDG, termin 20.01.2027: wpłata 4876,67 w terminie daje kol. 15 = 1228,80 (składki
    płatnika pracownicy) w miesiącu należności 2026-11, jak w `test_place_wplaty.py`."""
    _przygotuj(ustawienia, baza_ksiegowa)
    pola = {"okres": OKRES, "data_wplaty": "2027-01-20", "kwota_wplaty": "4876,67"}

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/wplata", token=TOKEN_2, **pola)
    powtorka = _post(klient, csrf_sesji, "/dra-rca-platnika/wplata", token=TOKEN_2, **pola)

    assert odp.status_code == 200, odp.text
    assert powtorka.status_code == 200
    assert _liczba_wplat_platnika(baza_ksiegowa) == 1
    assert liczba_dziennika(baza_ksiegowa, "wplata_zapisana") == 1
    kol15 = baza_ksiegowa.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE miesiac = '2026-11'"
    ).fetchall()
    assert [Decimal(k[0]) for k in kol15] == [Decimal("1228.80")]


@pokrywa_mutacje("zaplac_skladki_platnika")
def test_wplata_tym_samym_tokenem_z_inna_kwota_to_druga_wplata_a_nie_wynik_pierwszej(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Ta sama wpłata (ten sam token i dane) to powtórka. Tym samym tokenem z INNĄ kwotą to nowa wpłata, bo klucz
    operacji obejmuje dane formularza. Po udanej wpłacie nie ma przeładowania strony."""
    _przygotuj(ustawienia, baza_ksiegowa)
    pola = {"okres": OKRES, "data_wplaty": "2027-01-20", "kwota_wplaty": "4876,67"}

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/wplata", token=TOKEN_2, **pola)
    inna = _post(
        klient, csrf_sesji, "/dra-rca-platnika/wplata", token=TOKEN_2, **{**pola, "kwota_wplaty": "1000,00"}
    )

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert inna.status_code == 200, inna.text
    assert "nic nie zapisano drugi raz" not in inna.text
    assert _liczba_wplat_platnika(baza_ksiegowa) == 2


@pokrywa_mutacje("zaplac_skladki_platnika_z_bajtow")
def test_wplata_z_potwierdzeniem_z_przegladarki_to_wiersz_z_dokumentem_i_uwagami(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Potwierdzenie przelewu z przeglądarki idzie jak `place wplata --plik --uwagi`: kopia w rejestrze
    dokumentów, wiersz wpłaty z `dokument_id` i uwagami. Kwota jak w teście wpłaty w terminie."""
    _przygotuj(ustawienia, baza_ksiegowa)
    bajty = b"%PDF-1.4\nprzelew 20.01\n"

    odp = klient.post(
        "/dra-rca-platnika/wplata",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN_2, "okres": OKRES,
            "data_wplaty": "2027-01-20", "kwota_wplaty": "4876,67", "uwagi": "przelew 20.01",
        },
        files={"plik": ("przelew.pdf", bajty, "application/pdf")},
    )

    assert odp.status_code == 200, odp.text
    assert _liczba_wplat_platnika(baza_ksiegowa) == 1
    uwagi, sciezka = baza_ksiegowa.execute(
        "SELECT w.uwagi, d.sciezka FROM wplata AS w JOIN dokument AS d ON d.id = w.dokument_id "
        "WHERE w.rodzaj = ?",
        (podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,),
    ).fetchone()
    assert uwagi == "przelew 20.01"
    assert Path(sciezka).read_bytes() == bajty
    assert liczba_dziennika(baza_ksiegowa, "wplata_zapisana") == 1
    dane_po = baza_ksiegowa.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'wplata_zapisana'"
    ).fetchone()[0]
    assert '"rodzaj": "skladki_zus_platnika"' in dane_po
    assert '"uwagi": "przelew 20.01"' in dane_po


@pokrywa_mutacje("ujmij_nkup_skladek_spolki")
def test_nkup_w_jdg_to_odmowa_bez_wpisu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/nkup", okres=OKRES)

    assert odp.status_code == 200
    assert "dotyczy spółki" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'").fetchone()[0] == 0


def test_kod_qr_skladek_platnika_to_png_i_wpis_dziennika(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Kwota, rachunek i rodzaj z wpisu dziennika, nie tylko sygnatura PNG. IX.02 DRA 2026-12 dla JDG
    to 4876,67 zł (2359,30 właściciel + 2517,37 pracownica, `test_zus_kedu_platnika.py`), ale należność z DRA
    to 4444,13 zł: miesięczna zdrowotna właściciela (432,54 zł) płacona jest osobną pozycją (735c3eadc). Rachunek
    składkowy z `[zus]`. PNG, który dostał użytkownik, ma sha256 zapisany w tym samym wpisie."""
    _przygotuj(ustawienia, baza_ksiegowa)
    przed = liczba_dziennika(baza_ksiegowa, "qr_przelew_zapisany")

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/qr", okres=OKRES)

    assert odp.status_code == 200, odp.text
    assert "attachment" in odp.headers["content-disposition"]
    assert odp.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert liczba_dziennika(baza_ksiegowa, "qr_przelew_zapisany") == przed + 1
    dane_po = json.loads(
        baza_ksiegowa.execute("SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'qr_przelew_zapisany'").fetchone()[0]
    )
    assert dane_po["rodzaj"] == "skladki_zus_platnika"
    assert Decimal(dane_po["kwota"]) == Decimal("4444.13")
    assert dane_po["rachunek"] == _RACHUNEK_ZUS
    assert "DRA 26M12" in dane_po["tytul"]
    assert dane_po["sha256"] == hashlib.sha256(odp.content).hexdigest()


@pokrywa_mutacje("dodaj_nieobecnosc_zus_rsa")
def test_zasilek_zus_z_strony_i_z_cli_to_ten_sam_wiersz_i_ta_sama_odmowa(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    """Parytet strony i CLI: ten sam wiersz `nieobecnosc_zus_rsa` i ten sam wpis dziennika (poza id
    pracownika), ta sama odmowa bez wiersza. Art. 61 ust. 2 na 30.11.2025 nikogo nie ma, więc liczy
    się pierwszy miesiąc zgłoszenia 2026-01 z dwiema osobami (Anna i Jan), 2 ≤ 20: ZUS wypłaca."""
    kontekst = kontekst_testowy("parytet zasiłku ZUS")
    anna = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst)
    jan = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst, imie="Jan", nazwisko="Zasilkowy", pesel=_pesel_nr(1))
    baza_ksiegowa.commit()

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "place", "zasilek-zus", "dodaj", "--umowa", str(anna), "--miesiac", "2026-11",
        "--kod", "313", "--od", "2026-11-02", "--do", "2026-11-04", "--przyczyna-100", "brak",
    )
    assert kod == 0, wyjscie

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", token=TOKEN, okres=OKRES, umowa_id=str(jan),
        miesiac_naleznosci="2026-11", okres_od="2026-11-02", okres_do="2026-11-04", przyczyna_100="brak",
    )
    assert odp.status_code == 200, odp.text
    assert "Dopisano zasiłek ZUS nr 2 za 2026-11." in tekst_strony(odp)
    # Lista zasiłków na stronie odnawia się sama po zapisie.
    assert odp.headers.get("HX-Refresh") == "true"

    assert wiersze(
        baza_ksiegowa,
        "SELECT umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do "
        "FROM nieobecnosc_zus_rsa ORDER BY id",
    ) == [(anna, "2026-11", "313", "2026-11-02", "2026-11-04"), (jan, "2026-11", "313", "2026-11-02", "2026-11-04")]
    dzienniki = [
        json.loads(dane)
        for (dane,) in baza_ksiegowa.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'nieobecnosc_zus_rsa_dodana' ORDER BY rowid"
        ).fetchall()
    ]
    assert [d["umowa_placowa_id"] for d in dzienniki] == [anna, jan]
    bez_umowy = [{k: v for k, v in d.items() if k != "umowa_placowa_id"} for d in dzienniki]
    assert bez_umowy[0] == bez_umowy[1] == {
        "miesiac_naleznosci": "2026-11",
        "kod_swiadczenia": "313",
        "okres_od": "2026-11-02",
        "okres_do": "2026-11-04",
        "zgloszonych_do_chorobowego": 2,
        "podstawa_liczby": "pierwszy miesiąc zgłoszenia 2026-01",
        "platnik_wyplaca": False,
        "liczba_dni": None,
        "kwota": None,
        "pobiera_wynagrodzenie": False,
        "rodzaj_opieki": None,
        "wariant_wniosku": None,
        "przyczyna_100": "brak",
        "czas_pracy_podstawy": None,
        "dni_czesci_drugiego_rodzica": None,
        "wymiar_pracy": None,
        "nie_wykorzystano_urlopu_rodzicielskiego": None,
        "wyrownanie_do_100": None,
        "dziecko_do_2_lat": None,
        "wniosek_30a_data": None,
        "data_porodu": None,
        "pobiera_zasilek_dla_bezrobotnych": None,
        "kwota_zasilku_bezrobotnego": None,
        "podwyzszenie_art_31_3a": None,
    }

    # Ta sama odmowa: zasiłek wychodzący poza listopad. CLI i strona mówią to samo i nic nie zapisują.
    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "place", "zasilek-zus", "dodaj", "--umowa", str(anna), "--miesiac", "2026-11",
        "--kod", "313", "--od", "2026-11-02", "--do", "2026-12-01",
    )
    assert kod == 1
    assert "wychodzi poza miesiąc 2026-11" in wyjscie
    odp_odmowy = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", token=TOKEN_2, okres=OKRES, umowa_id=str(anna),
        miesiac_naleznosci="2026-11", okres_od="2026-11-02", okres_do="2026-12-01",
    )
    assert odp_odmowy.status_code == 200
    assert "wychodzi poza miesiąc 2026-11" in tekst_strony(odp_odmowy)
    assert "HX-Refresh" not in odp_odmowy.headers
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 2


def _dra_za_listopad_zlozona_bez_zasilku(ustawienia, conn) -> int:
    """JDG z Anną od 1.11.2026 bez wypłaty w listopadzie: DRA za listopad z jej zerowym blokiem jest złożona, a jej plik
    leży na dysku. Zwraca id umowy Anny."""
    kontekst = kontekst_testowy("DRA za listopad złożona bez zasiłku")
    _przygotuj(ustawienia, conn, z_osobami=False)
    _stopa(ustawienia.cfg, conn, kontekst)
    anna = _umowa(ustawienia.cfg, conn, kontekst, obowiazuje_od_tekst="2026-11-01")
    uslugi_zus.potwierdz_brak_wyplat(ustawienia.cfg, conn, "2026-11", kontekst=kontekst)
    listopad = uslugi_zus.dra_rca_kedu_platnika(ustawienia.cfg, conn, "2026-11", dzis=date(2026, 12, 10))
    polecenia.odnotuj_zlozenie_dra_rca_kedu(
        ustawienia.cfg, conn, "2026-11", kontekst=kontekst, zlozono="2026-12-10", identyfikator=None,
        oczekiwany_sha256=listopad.sha256,
    )
    conn.commit()
    return anna


def test_cli_zasilek_zus_po_zlozeniu_dra_wypisuje_korekte(ustawienia, podmiot_web, baza_ksiegowa, capsys):
    anna = _dra_za_listopad_zlozona_bez_zasilku(ustawienia, baza_ksiegowa)

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "place", "zasilek-zus", "dodaj", "--umowa", str(anna), "--miesiac", "2026-11",
        "--kod", "313", "--od", "2026-11-02", "--do", "2026-11-04", "--przyczyna-100", "brak",
    )

    assert kod == 0, wyjscie
    assert "UWAGA, KOREKTA: Anna Testowa" in wyjscie
    assert "Skoryguj w ePłatniku DRA i RSA za 2026-11" in wyjscie
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 1


@pokrywa_mutacje("dodaj_nieobecnosc_zus_rsa")
def test_strona_zasilek_zus_po_zlozeniu_dra_pokazuje_korekte(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    anna = _dra_za_listopad_zlozona_bez_zasilku(ustawienia, baza_ksiegowa)

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", okres="2026-11", umowa_id=str(anna),
        miesiac_naleznosci="2026-11", okres_od="2026-11-02", okres_do="2026-11-04", przyczyna_100="brak",
    )

    assert odp.status_code == 200, odp.text
    tekst = tekst_strony(odp)
    assert "KOREKTA: Anna Testowa" in tekst
    assert "Skoryguj w ePłatniku DRA i RSA za 2026-11" in tekst
    # KOREKTA to ostrzeżenie: strona nie przeładowuje się sama, bo przeładowanie zgubiłoby ją przed przeczytaniem.
    assert odp.headers.get("HX-Refresh") is None
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 1


def _zasilek_po_zlozeniu_dra_bez_pliku(ustawienia, conn) -> int:
    """Zasiłek Anny dopisany po złożeniu DRA za listopad, której pliku już nie ma. Zwraca id zasiłku."""
    anna = _dra_za_listopad_zlozona_bez_zasilku(ustawienia, conn)
    uslugi_zus.sciezka_pliku_platnika(ustawienia.cfg, "2026-11").unlink()
    zasilek_id = uslugi_place.dodaj_nieobecnosc_zus_rsa(
        ustawienia.cfg, conn, kontekst=kontekst_testowy("zasiłek po złożeniu DRA"), **_zasilek(anna)
    ).id
    conn.commit()
    return zasilek_id


def test_cli_usuniecie_zasilku_przy_zlozonej_dra_bez_pliku_kaze_sprawdzic(
    ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    zasilek_id = _zasilek_po_zlozeniu_dra_bez_pliku(ustawienia, baza_ksiegowa)

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "place", "zasilek-zus", "usun", "--id", str(zasilek_id))

    assert kod == 0, wyjscie
    assert "UWAGA: Złożona DRA za 2026-11 nie ma pliku na dysku: sprawdź w ePłatniku" in wyjscie
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0


@pokrywa_mutacje("usun_nieobecnosc_zus_rsa")
def test_strona_usuniecie_zasilku_przy_zlozonej_dra_bez_pliku_kaze_sprawdzic(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    zasilek_id = _zasilek_po_zlozeniu_dra_bez_pliku(ustawienia, baza_ksiegowa)

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/nieobecnosc-zus/usun", okres="2026-11", nieobecnosc_id=str(zasilek_id)
    )

    assert odp.status_code == 200, odp.text
    assert "Złożona DRA za 2026-11 nie ma pliku na dysku: sprawdź w ePłatniku" in tekst_strony(odp)
    # Sprawdzenie po usunięciu to ostrzeżenie: `HX-Refresh` zgubiłby je przed przeczytaniem, zostaje odsyłacz.
    assert odp.headers.get("HX-Refresh") is None
    assert "Odśwież widok" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0


def test_zasilek_zus_bez_pracownika_i_zle_okresy_nie_zapisuja_wiersza(klient, csrf_sesji, baza_ksiegowa):
    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/zasilek", okres=OKRES, umowa_id="", miesiac_naleznosci="2026-11")
    assert odp.status_code == 400
    assert _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", token=TOKEN_2, okres=OKRES, umowa_id="nie-liczba",
        miesiac_naleznosci="2026-11",
    ).status_code == 400
    assert klient.get("/dra-rca-platnika/zasilek").status_code == 405
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0


@pokrywa_mutacje("dodaj_nieobecnosc_zus_rsa")
def test_zasilek_zus_odmowa_zwalnia_token_do_poprawki(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Zasiłek wychodzący poza listopad to odmowa bez wiersza, więc ten sam token wraca do poprawionego
    wysyłania (okres do 4.11), a nie dostaje starej odmowy. Jan jest sam w 2026-01, więc ZUS wypłaca."""
    kontekst = kontekst_testowy("odmowa zasiłku i poprawka")
    jan = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst, imie="Jan", nazwisko="Poprawny", pesel=_pesel_nr(1))
    baza_ksiegowa.commit()
    pola = dict(
        okres=OKRES, umowa_id=str(jan), miesiac_naleznosci="2026-11", okres_od="2026-11-02",
        przyczyna_100="brak",
    )

    odmowa = _post(klient, csrf_sesji, "/dra-rca-platnika/zasilek", token=TOKEN_2, okres_do="2026-12-01", **pola)
    assert "wychodzi poza miesiąc 2026-11" in tekst_strony(odmowa)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0

    poprawka = _post(klient, csrf_sesji, "/dra-rca-platnika/zasilek", token=TOKEN_2, okres_do="2026-11-04", **pola)
    assert poprawka.status_code == 200, poprawka.text
    assert "Dopisano zasiłek ZUS nr 1 za 2026-11." in tekst_strony(poprawka)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 1


def test_zasilek_zus_312_z_formularza_zapisuje_rodzaj_i_odmawia_bez_oswiadczenia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Pola zasiłku opiekuńczego (312) z formularza idą do usługi: rodzaj opieki i oświadczenie z art. 34.
    Bez oświadczenia odmowa z komunikatem, bez wiersza. Jan jest sam w 2026-01, więc ZUS wypłaca."""
    kontekst = kontekst_testowy("formularz zasiłku 312")
    jan = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst, imie="Jan", nazwisko="Opiekun", pesel=_pesel_nr(1))
    baza_ksiegowa.commit()

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", okres=OKRES, umowa_id=str(jan),
        miesiac_naleznosci="2026-11", okres_od="2026-11-02", okres_do="2026-11-04",
        kod_swiadczenia="312", rodzaj_opieki="dziecko_do_8", inni_czlonkowie="nie",
    )
    assert odp.status_code == 200, odp.text
    assert "Dopisano zasiłek ZUS nr 1 za 2026-11." in tekst_strony(odp)
    assert wiersze(
        baza_ksiegowa, "SELECT kod_swiadczenia, rodzaj_opieki, wariant_wniosku FROM nieobecnosc_zus_rsa"
    ) == [("312", "dziecko_do_8", None)]

    odp_bez = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", token=TOKEN_2, okres=OKRES, umowa_id=str(jan),
        miesiac_naleznosci="2026-11", okres_od="2026-11-10", okres_do="2026-11-11",
        kod_swiadczenia="312", rodzaj_opieki="dziecko_do_8", inni_czlonkowie="",
    )
    assert odp_bez.status_code == 200
    assert "wymaga oświadczenia" in tekst_strony(odp_bez)
    assert "HX-Refresh" not in odp_bez.headers
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 1


def test_zasilek_zus_312_pole_wieku_i_przypadek_art_31_z_formularza(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Pole „dziecko do 2 lat” (art. 34 zdanie drugie) i przypadek art. 31 idą z formularza do tej samej usługi co
    okno i CLI. Bez odpowiedzi o wieku odmowa bez wiersza; z odpowiedzią wiersz 312; przypadek art. 31 to odmowa
    z przepisem."""
    kontekst = kontekst_testowy("formularz zasiłku 312 wiek dziecka")
    jan = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst, imie="Jan", nazwisko="Opiekun", pesel=_pesel_nr(1))
    baza_ksiegowa.commit()

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", okres=OKRES, umowa_id=str(jan),
        miesiac_naleznosci="2026-11", okres_od="2026-11-02", okres_do="2026-11-04",
        kod_swiadczenia="312", rodzaj_opieki="chore_dziecko_do_14", inni_czlonkowie="tak",
    )
    assert odp.status_code == 200, odp.text
    assert "wymaga pola" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", token=TOKEN_2, okres=OKRES, umowa_id=str(jan),
        miesiac_naleznosci="2026-11", okres_od="2026-11-02", okres_do="2026-11-04",
        kod_swiadczenia="312", rodzaj_opieki="chore_dziecko_do_14", inni_czlonkowie="tak",
        dziecko_do_2_lat="tak",
    )
    assert "Dopisano zasiłek ZUS nr 1 za 2026-11." in tekst_strony(odp)
    assert wiersze(
        baza_ksiegowa, "SELECT kod_swiadczenia, rodzaj_opieki, dziecko_do_2_lat FROM nieobecnosc_zus_rsa"
    ) == [("312", "chore_dziecko_do_14", 1)]

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", token="c" * 32, okres=OKRES, umowa_id=str(jan),
        miesiac_naleznosci="2026-11", okres_od="2026-11-10", okres_do="2026-11-11",
        kod_swiadczenia="311", wariant_wniosku="standard", przypadek_art_31="3h",
    )
    assert odp.status_code == 200, odp.text
    assert "Program nie liczy tego przypadku: art. 31 ust. 3h:" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 1


def test_zasilek_319_pola_art_31_z_formularza_bez_domyslnych(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Pola art. 31 ust. 3f-4a (dni w części drugiego rodzica, wymiar pracy, brak wykorzystania urlopu) idą z formularza
    do tej samej usługi co CLI i okno. Bez nich zasiłek 319 jest odmową, bez wiersza; z nimi wiersz z tymi wartościami."""
    kontekst = kontekst_testowy("formularz zasiłku 319 pola art. 31")
    jan = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst, imie="Jan", nazwisko="Opiekun", pesel=_pesel_nr(2))
    baza_ksiegowa.commit()

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", okres=OKRES, umowa_id=str(jan),
        miesiac_naleznosci="2026-11", okres_od="2026-11-01", okres_do="2026-11-30",
        kod_swiadczenia="319", wariant_wniosku="standard",
    )
    assert odp.status_code == 200, odp.text
    assert "liczby dni przypadających na część drugiego rodzica" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", token="d" * 32, okres=OKRES, umowa_id=str(jan),
        miesiac_naleznosci="2026-11", okres_od="2026-11-01", okres_do="2026-11-30",
        kod_swiadczenia="319", wariant_wniosku="standard",
        dni_czesci_drugiego_rodzica="30", wymiar_pracy="0",
        nie_wykorzystano_urlopu_rodzicielskiego="nie",
    )
    assert "Dopisano zasiłek ZUS nr 1 za 2026-11." in tekst_strony(odp)
    assert wiersze(
        baza_ksiegowa,
        "SELECT kod_swiadczenia, dni_czesci_drugiego_rodzica, wymiar_pracy, nie_wykorzystano_urlopu_rodzicielskiego "
        "FROM nieobecnosc_zus_rsa",
    ) == [("319", 30, "0", 0)]


@pokrywa_mutacje("ustaw_znacznik_fep")
def test_znacznik_fep_z_cli_zapisuje_wiersz_i_odmawia_bez_podstawy(podmiot_web, baza_ksiegowa, ustawienia, capsys):
    """CLI `place fep ustaw` zapisuje znacznik w kartotece osoby z umowy i odmawia bez podstawy (kod wyjścia 1).
    Okno i strona wołają tę samą usługę; ich test jest w `test_web_kartoteka_placowa.py`."""
    kontekst = kontekst_testowy("znacznik FEP z CLI")
    anna = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst)
    baza_ksiegowa.commit()

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "place", "fep", "ustaw", "--umowa", str(anna), "--od-dnia", "2026-11-15",
        "--podstawa", "praca pod ziemią, wpis kadrowy",
    )
    assert kod == 0, wyjscie
    assert wiersze(baza_ksiegowa, "SELECT od_dnia, podstawa FROM ubezpieczony_fep") == [
        ("2026-11-15", "praca pod ziemią, wpis kadrowy")
    ]

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "place", "fep", "ustaw", "--umowa", str(anna), "--od-dnia", "2026-12-01",
        "--podstawa", "   ",
    )
    assert kod == 1 and "ODMOWA" in wyjscie
    assert wiersze(baza_ksiegowa, "SELECT od_dnia FROM ubezpieczony_fep") == [("2026-11-15",)]


@pokrywa_mutacje("zloz_wniosek_wyrownania_macierzynskiego")
def test_wniosek_wyrownania_z_strony_i_z_cli_ta_sama_odmowa_bez_wiersza(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    """Parytet strony i CLI: wniosek o wyrównanie do 100 % za miesiąc bez zasiłku 311 idzie przez tę samą usługę.
    Przy 2 ubezpieczonych ZUS wypłaca zasiłki (art. 61 ust. 1 pkt 2 lit. a), więc wniosek nie ma gdzie wejść: ta sama
    odmowa w CLI i na stronie, a w bazie zero wierszy wniosku."""
    kontekst = kontekst_testowy("parytet wniosku o wyrównanie")
    anna = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst)
    baza_ksiegowa.commit()

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "place", "zasilek-zus", "wniosek-wyrownania", "--umowa", str(anna),
        "--miesiac", "2026-12", "--data-porodu", "2025-11-20",
    )
    assert kod == 1
    assert "ODMOWA" in wyjscie and "wypłaca ZUS" in wyjscie

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/wniosek-wyrownania", okres=OKRES, umowa_id=str(anna),
        miesiac_naleznosci="2026-12", data_porodu="2025-11-20",
    )
    assert odp.status_code == 200, odp.text
    assert "wypłaca ZUS" in tekst_strony(odp)
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego") == [(0,)]


@pokrywa_mutacje("usun_wniosek_wyrownania")
def test_cofniecie_wniosku_po_odmowie_poprawione_wskazanie_z_tym_samym_tokenem_cofa_wniosek(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Wskazanie wniosku, którego nie ma, to odmowa przed zapisem: ten sam token wykonuje poprawione cofnięcie.
    Ponowne wysłanie tych samych danych nie cofa wniosku drugi raz."""
    kontekst = kontekst_testowy("cofnięcie wniosku po odmowie")
    umowy = _platnik_21_osob_z_dwunastoma_listami(ustawienia.cfg, baza_ksiegowa, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-10",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
            pobiera_wynagrodzenie=True,
        ),
    )
    baza_ksiegowa.commit()
    _post(
        klient, csrf_sesji, "/dra-rca-platnika/wniosek-wyrownania", okres="2027-01", umowa_id=str(umowy[0]),
        miesiac_naleznosci="2026-12", data_porodu="2025-11-20",
    )
    assert wiersze(baza_ksiegowa, "SELECT id FROM wniosek_wyrownania_macierzynskiego") == [(1,)]

    token = "token-dra-wniosek-po-odmowie-0123"
    odmowa = _post(
        klient, csrf_sesji, "/dra-rca-platnika/wniosek-wyrownania/usun", token=token, okres="2027-01",
        nieobecnosc_id="999",
    )
    assert "Nie ma wniosku o wyrównanie nr 999." in tekst_strony(odmowa), odmowa.text
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego") == [(1,)]

    poprawka = _post(
        klient, csrf_sesji, "/dra-rca-platnika/wniosek-wyrownania/usun", token=token, okres="2027-01",
        nieobecnosc_id="1",
    )
    assert "Cofnięto wniosek o wyrównanie nr 1." in tekst_strony(poprawka), poprawka.text
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego") == [(0,)]

    _post(
        klient, csrf_sesji, "/dra-rca-platnika/wniosek-wyrownania/usun", token=token, okres="2027-01",
        nieobecnosc_id="1",
    )
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego") == [(0,)]
    assert liczba_dziennika(baza_ksiegowa, "wniosek_wyrownania_macierzynskiego_cofniety") == 1


@pokrywa_mutacje("usun_wniosek_wyrownania")
def test_wniosek_bez_wpisu_cofa_sie_z_strony_zerujac_wyrownanie_na_311(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Wniosek o wyrównanie złożony bez wpisu 311 cofa się z tabeli nieobecności DRA: strona woła tę samą usługę co CLI.
    Po złożeniu komunikat mówi, że pliku DRA program nie zbuduje. Po cofnięciu wiersz wniosku znika, a wyrównanie schodzi z zasiłku 311."""
    kontekst = kontekst_testowy("cofnięcie wniosku o wyrównanie na stronie")
    umowy = _platnik_21_osob_z_dwunastoma_listami(ustawienia.cfg, baza_ksiegowa, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-10",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
            # Przy 21 osobach zasiłek 311 wypłaca płatnik, a V.02 wymaga decyzji o wynagrodzeniu. Konfiguracja tej
            # sceny jej nie ma, więc decyzja idzie z zasiłku (program nie zgaduje).
            pobiera_wynagrodzenie=True,
        ),
    )
    baza_ksiegowa.commit()

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/wniosek-wyrownania", okres="2027-01", umowa_id=str(umowy[0]),
        miesiac_naleznosci="2026-12", data_porodu="2025-11-20",
    )
    assert odp.status_code == 200, odp.text
    assert "nie zbuduje" in tekst_strony(odp)
    wniosek_id = wiersze(baza_ksiegowa, "SELECT id FROM wniosek_wyrownania_macierzynskiego")
    assert wniosek_id == [(1,)]

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/wniosek-wyrownania/usun", token=TOKEN_2, okres="2027-01",
        nieobecnosc_id="1",
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego") == [(0,)]
    assert wiersze(
        baza_ksiegowa, "SELECT wyrownanie_macierzynskiego, wyrownanie_miesiac_naleznosci FROM nieobecnosc_zus_rsa"
    ) == [(None, None)]


@pokrywa_mutacje("dodaj_nieobecnosc_zus_rsa")
def test_zasilek_319_cli_bez_pol_art_31_odmawia_a_z_nimi_zapisuje(podmiot_web, baza_ksiegowa, ustawienia, capsys):
    """Pola art. 31 ust. 3f-4a idą z wiersza poleceń. Bez nich zasiłek 319 to odmowa bez wiersza, z nimi wiersz z tymi
    wartościami i wpis dziennika z kwotą zasiłku."""
    kontekst = kontekst_testowy("CLI zasiłku 319 pola art. 31")
    anna = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst)
    baza_ksiegowa.commit()
    bazowe = (
        "place", "zasilek-zus", "dodaj", "--umowa", str(anna), "--miesiac", "2026-11", "--kod", "319",
        "--od", "2026-11-01", "--do", "2026-11-30", "--wariant", "standard",
    )

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, *bazowe)
    assert kod == 1 and "liczby dni przypadających na część drugiego rodzica" in wyjscie
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM nieobecnosc_zus_rsa") == [(0,)]

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, *bazowe, "--dni-czesci-drugiego-rodzica", "30", "--wymiar-pracy", "0",
        "--nie-wykorzystano-urlopu-rodzicielskiego", "nie",
    )
    assert kod == 0, wyjscie
    assert wiersze(
        baza_ksiegowa,
        "SELECT dni_czesci_drugiego_rodzica, wymiar_pracy, nie_wykorzystano_urlopu_rodzicielskiego "
        "FROM nieobecnosc_zus_rsa",
    ) == [(30, "0", 0)]


def test_zasilek_zus_pytanie_o_zasilek_dla_bezrobotnych_idzie_do_uslugi(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Odpowiedź o zasiłku dla bezrobotnych (art. 17c ust. 6) z formularza trafia do tej samej usługi co CLI.
    Przy kodzie 312 pytanie nie ma zastosowania: usługa odmawia przed zapisem i wiersza nie ma."""
    kontekst = kontekst_testowy("formularz zasiłku bezrobotnego")
    jan = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst, imie="Jan", nazwisko="Opiekun", pesel=_pesel_nr(1))
    baza_ksiegowa.commit()

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", okres=OKRES, umowa_id=str(jan),
        miesiac_naleznosci="2026-11", okres_od="2026-11-02", okres_do="2026-11-04",
        kod_swiadczenia="312", rodzaj_opieki="dziecko_do_8", inni_czlonkowie="nie",
        pobiera_zasilek_bezrobotnych="tak",
    )
    assert odp.status_code == 200, odp.text
    assert "dotyczy tylko zasiłku macierzyńskiego" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0


def test_zasilek_zus_kwota_zasilku_bezrobotnego_z_formularza(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """„Tak” i kwota zasiłku dla bezrobotnych z formularza idą do tej samej usługi co CLI. Bez kwoty przy „tak”
    odmowa bez wiersza; z kwotą wiersz z odpowiedzią i kwotą po zaliczce. Jan jest sam w 2026-01, więc ZUS wypłaca
    i zasiłek nie wchodzi w kwotę DRA."""
    kontekst = kontekst_testowy("formularz zasiłku bezrobotnego kwota")
    jan = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst, imie="Jan", nazwisko="Opiekun", pesel=_pesel_nr(1))
    baza_ksiegowa.commit()
    wspolne = dict(
        okres=OKRES, umowa_id=str(jan), miesiac_naleznosci="2026-11", okres_od="2026-11-02", okres_do="2026-11-04",
        kod_swiadczenia="311", wariant_wniosku="standard", pobiera_zasilek_bezrobotnych="tak",
    )

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/zasilek", **wspolne)
    assert odp.status_code == 200, odp.text
    assert "bez kwoty zasiłku dla bezrobotnych" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0

    # Poprawka idzie tym samym tokenem: odmowa przed zapisem go zwolniła, więc wykonuje się od razu.
    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/zasilek", kwota_zasilku_bezrobotnego="350,00", **wspolne)
    assert odp.status_code == 200, odp.text
    assert "Dopisano zasiłek ZUS nr 1 za 2026-11." in tekst_strony(odp)
    assert wiersze(
        baza_ksiegowa,
        "SELECT kod_swiadczenia, pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego FROM nieobecnosc_zus_rsa",
    ) == [("311", 1, "350.00")]


@pokrywa_mutacje("usun_nieobecnosc_listy_plac")
def test_nieobecnosc_listy_widna_na_dra_i_usuwa_sie_przed_pozycja(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Panel DRA pokazuje 331 z listy o wypłacie w miesiącu DRA. Usunięcie idzie tą samą usługą co
    `place lista nieobecnosc-usun`: przed pozycją tej umowy wiersz znika, a skutek jest w bazie."""
    _przygotuj(ustawienia, baza_ksiegowa, z_osobami=False)
    kontekst = kontekst_testowy("DRA: nieobecność listy")
    anna = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst, obowiazuje_od_tekst="2025-01-01")
    nieobecnosc_id = wpis_choroby_na_liscie(ustawienia.cfg, baza_ksiegowa, kontekst, anna)
    baza_ksiegowa.commit()

    odp = klient.get(f"/dra-rca-platnika?okres={OKRES}")
    assert odp.status_code == 200
    assert "Anna Testowa, kod 331" in tekst_strony(odp)
    assert 'action="/dra-rca-platnika/nieobecnosc-listy/usun"' in odp.text

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/nieobecnosc-listy/usun", token=TOKEN_2, okres=OKRES,
        nieobecnosc_id=str(nieobecnosc_id),
    )
    assert odp.status_code == 200, odp.text
    assert f"Usunięto nieobecność nr {nieobecnosc_id} z listy płac." in tekst_strony(odp)
    # Lista nieobecności w panelu przeładowuje się sama, bez „Odśwież widok” i bez „Sprawdź wymóg”.
    assert odp.headers.get("HX-Refresh") == "true"
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_listy_plac").fetchone()[0] == 0


@pokrywa_mutacje("usun_nieobecnosc_zus_rsa")
def test_zasilek_zus_widny_na_dra_i_usuwa_sie_przed_zlozeniem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa, z_osobami=False)
    kontekst = kontekst_testowy("DRA: zasiłek do usunięcia")
    anna = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst)
    zasilek_id = uslugi_place.dodaj_nieobecnosc_zus_rsa(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst, umowa_id=anna, miesiac_naleznosci="2026-12",
        kod_swiadczenia="313", okres_od_tekst="2026-12-02", okres_do_tekst="2026-12-04", przyczyna_100="brak",
    ).id
    baza_ksiegowa.commit()

    # Zasiłek z ZUS idzie do RSA za miesiąc choroby, więc strona DRA za grudzień pokazuje grudniowy i ten miesiąc podpowiada.
    odp = klient.get(f"/dra-rca-platnika?okres={OKRES}")
    assert "zasiłek ZUS za 2026-12" in tekst_strony(odp)
    assert 'id="zasilek-miesiac-platnika" name="miesiac_naleznosci" value="2026-12"' in odp.text
    # Wyrównanie do 100 % idzie z listą płac, więc wniosek podpowiada miesiąc należności listy z wypłatą w grudniu.
    assert 'id="wniosek-miesiac-platnika" name="miesiac_naleznosci" value="2026-11"' in odp.text

    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/nieobecnosc-zus/usun", token=TOKEN_2, okres=OKRES,
        nieobecnosc_id=str(zasilek_id),
    )
    assert odp.status_code == 200, odp.text
    assert f"Usunięto zasiłek ZUS nr {zasilek_id} z ZUSRSA." in tekst_strony(odp)
    assert odp.headers.get("HX-Refresh") == "true"
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0


def test_zasilek_zus_z_plikiem_bez_zmiany_nazwy_to_zapis_z_ostrzezeniem_na_stronie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    # Plik DRA za grudzień jest na dysku, nie złożony, a jego nazwy nie da się zmienić (blokada innego programu). Zasiłek
    # zapisuje się w bazie, strona mówi o zapisie i o pliku do zmiany ręcznie, lista się przeładowuje. To nie odmowa.
    _przygotuj(ustawienia, baza_ksiegowa, z_osobami=False)
    kontekst = kontekst_testowy("DRA: nazwa pliku nie do zmiany")
    anna = _umowa(ustawienia.cfg, baza_ksiegowa, kontekst)
    sciezka = uslugi_zus.sciezka_pliku_platnika(ustawienia.cfg, OKRES)
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_bytes(b"<KEDU/>")

    def zablokowany(_sciezka, *, nadpisz_poprzedni):
        raise OSError("plik jest otwarty w innym programie")

    monkeypatch.setattr(uslugi_zus, "oznacz_plik_nieaktualny", zablokowany)
    odp = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", token=TOKEN_2, okres=OKRES, umowa_id=str(anna),
        miesiac_naleznosci="2026-12", okres_od="2026-12-02", okres_do="2026-12-04", przyczyna_100="brak",
    )

    assert odp.status_code == 200, odp.text
    tekst = tekst_strony(odp)
    assert "Dopisano zasiłek ZUS nr 1 za 2026-12." in tekst
    assert "Zmiana jest zapisana w bazie, ale nie udało się zmienić nazwy pliku DRA" in tekst
    assert sciezka.name in tekst
    assert "plik jest otwarty w innym programie" in tekst
    # Ostrzeżenie zostaje na ekranie: `HX-Refresh` zgubiłby je przed przeczytaniem, więc jest odsyłacz do widoku.
    assert odp.headers.get("HX-Refresh") is None
    assert "Odśwież widok" in tekst
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 1
    assert sciezka.exists()

    # To samo wysłanie tym samym tokenem to powtórka: ten sam wynik z ostrzeżeniem, bez drugiego zapisu i bez przeładowania.
    powtorka = _post(
        klient, csrf_sesji, "/dra-rca-platnika/zasilek", token=TOKEN_2, okres=OKRES, umowa_id=str(anna),
        miesiac_naleznosci="2026-12", okres_od="2026-12-02", okres_do="2026-12-04", przyczyna_100="brak",
    )
    assert powtorka.status_code == 200, powtorka.text
    assert "nic nie zapisano drugi raz" in tekst_strony(powtorka)
    assert "plik jest otwarty w innym programie" in tekst_strony(powtorka)
    assert powtorka.headers.get("HX-Refresh") is None
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 1


@pokrywa_mutacje("potwierdz_brak_wyplat_zus")
def test_brak_wyplat_potwierdzony_na_stronie_odblokowuje_dra_z_blokiem_wlasciciela(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    # JDG, Anna od 1.12.2026 bez listy: strona pokazuje potwierdzenie, a po nim zapis w dzienniku (ta sama usługa co CLI).
    _przygotuj(ustawienia, baza_ksiegowa, z_osobami=False)
    _umowa(
        ustawienia.cfg, baza_ksiegowa, kontekst_testowy("DRA: umowa od 1.12 bez wypłaty"),
        imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2026-12-01",
    )
    baza_ksiegowa.commit()

    odp = klient.get(f"/dra-rca-platnika?okres={OKRES}")
    assert "Potwierdź: w tym miesiącu nie było wypłat" in tekst_strony(odp)

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/brak-wyplat", token=TOKEN_2, okres=OKRES)
    assert odp.status_code == 200, odp.text
    assert "Za 2026-12 zapisano w dzienniku, że nie było wypłat." in tekst_strony(odp)
    assert odp.headers.get("HX-Refresh") == "true"
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE encja = 'zus_brak_wyplat'"
    ).fetchone()[0] == 1


def test_zle_wejscie_i_tylko_post(klient, csrf_sesji):
    assert _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres="").status_code == 400
    assert _post(klient, csrf_sesji, "/dra-rca-platnika/plik", token="krotki", okres=OKRES).status_code == 400
    assert klient.get("/dra-rca-platnika/plik").status_code == 405
    assert klient.get("/dra-rca-platnika/wplata").status_code == 405


# --- JDG na Małym ZUS Plus, styczeń 2027: RCA cz. II (ZUSRCA2) z danymi za 2026 ---

OKRES_MZP = "2027-01"
WIERSZ_CZ2 = (
    "RCA cz. II (ZUSRCA2, art. 18c ust. 9 pkt 1): przychód za 2026 60000.00 zł, dochód za 2026 60000.00 zł, "
    "forma liniowy, podstawa na 2027 2465.76 zł"
)


def _przygotuj_mzp(ustawienia, conn, *, rok_zamkniety: bool = True) -> None:
    przygotuj_mzp_styczen_2027(
        ustawienia.cfg, conn, kontekst_testowy("DRA i RCA płatnika: JDG na MZP"), rok_zamkniety=rok_zamkniety
    )
    conn.commit()


def test_cli_i_strona_jdg_mzp_styczen_2027_niosa_wiersz_rca_cz2(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    _przygotuj_mzp(ustawienia, baza_ksiegowa)

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "dra-rca-kedu", "--okres", OKRES_MZP)
    assert kod == 0, wyjscie
    assert WIERSZ_CZ2 in wyjscie
    plik = uslugi_zus.sciezka_pliku_platnika(ustawienia.cfg, OKRES_MZP)
    assert b"<ZUSRCA2" in plik.read_bytes()

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES_MZP)
    assert odp.status_code == 200, odp.text
    assert WIERSZ_CZ2 in tekst_strony(odp)
    assert PESEL_WLASCICIEL not in odp.text


def test_jdg_mzp_rok_2026_otwarty_odmawia_w_cli_i_na_stronie(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    _przygotuj_mzp(ustawienia, baza_ksiegowa, rok_zamkniety=False)

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "dra-rca-kedu", "--okres", OKRES_MZP)
    assert kod == 1
    assert "kpir zamknij-rok" in wyjscie
    assert "Plik DRA płatnika NIE powstał" in wyjscie

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES_MZP)
    assert odp.status_code == 409
    assert "Plik DRA i RCA płatnika nie powstał" in tekst_strony(odp)
    assert "kpir zamknij-rok" in tekst_strony(odp)
    assert not uslugi_zus.sciezka_pliku_platnika(ustawienia.cfg, OKRES_MZP).exists()


@pokrywa_mutacje("zaplac_skladki_platnika")
def test_wplata_przy_zamknietym_miesiacu_komunikat_w_odpowiedzi_bez_przeladowania(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Miesiąc należności 2026-11 zamknięty: wpłata wchodzi do rejestru, a kol. 15 trzeba ująć ręcznie. Komunikat
    wraca w odpowiedzi bez HX-Refresh (przeładowanie zgubiłoby go)."""
    _przygotuj(ustawienia, baza_ksiegowa)
    kpir_zamkniecie.zamknij_miesiac(baza_ksiegowa, "2026-11")
    baza_ksiegowa.commit()
    kpir_przed = baza_ksiegowa.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]

    odp = _post(
        klient,
        csrf_sesji,
        "/dra-rca-platnika/wplata",
        token=TOKEN_2,
        okres=OKRES,
        data_wplaty="2027-01-20",
        kwota_wplaty="4876,67",
    )

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "miesiąc 2026-11 jest zamknięty, wpis trzeba ująć ręcznie" in tekst_strony(odp)
    assert _liczba_wplat_platnika(baza_ksiegowa) == 1
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == kpir_przed


@pokrywa_mutacje("zaplac_skladki_platnika")
def test_odmowa_wplaty_zwalnia_token_a_poprawiony_formularz_zapisuje_sie_tym_samym_tokenem(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Kwota 0,00 to odmowa przed zapisem: token wraca do puli, więc poprawiony formularz wysłany tym samym tokenem
    się zapisuje. Bez zwolnienia poprawka dostałaby blokadę zmienionych danych (409)."""
    _przygotuj(ustawienia, baza_ksiegowa)
    pola = {"okres": OKRES, "data_wplaty": "2027-01-20"}

    odmowa = _post(klient, csrf_sesji, "/dra-rca-platnika/wplata", token=TOKEN_2, kwota_wplaty="0,00", **pola)
    assert odmowa.status_code == 200, odmowa.text
    assert 'class="blad"' in odmowa.text
    assert _liczba_wplat_platnika(baza_ksiegowa) == 0

    poprawka = _post(klient, csrf_sesji, "/dra-rca-platnika/wplata", token=TOKEN_2, kwota_wplaty="4876,67", **pola)
    assert poprawka.status_code == 200, poprawka.text
    assert "zapisana" in tekst_strony(poprawka)
    assert _liczba_wplat_platnika(baza_ksiegowa) == 1


# --- C225#4 (r5): oznaczenie ręczne wynagrodzenia płatnika na stronie DRA i RCA ---


@pokrywa_mutacje("oznacz_wynagrodzenie_ujete_recznie")
def test_ujecie_reczne_na_stronie_bez_odnotowanej_dra_odmawia_bez_zapisu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = klient.post(
        "/dra-rca-platnika/ujeto-recznie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "u", "okres": "2026-12"},
    )

    assert "DRA nie została odnotowana" in tekst_strony(odp)
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wynagrodzenie_platnika_ujeto_recznie'"
    ).fetchone()[0] == 0


def test_data_zlozenia_na_wydruku_dra_rca_jest_pusta_i_wymagana(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Pole „Data złożenia” na wydruku DRA i RCA nie ma podstawionej dzisiejszej daty: wpisuje ją człowiek.
    Ręcznie: w tagu pola `zlozono` nie ma atrybutu `value`, a pole jest `required`."""
    _przygotuj(ustawienia, baza_ksiegowa)
    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES)
    assert odp.status_code == 200, odp.text
    tag = odp.text[odp.text.index('<input type="date" name="zlozono"'):]
    tag = tag[: tag.index(">") + 1]
    assert "value=" not in tag and "required" in tag, tag
