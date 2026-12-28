"""Strona Podatki: wspólnik jednoosobowej spółki z o.o. (kod 05 43 00).

Formularze wpisu i wykreślenia w KRS, składka zdrowotna za miesiąc i zgłoszenie ZUA/ZWUA z wyborem „wspolnik”.
Każdy POST woła tę samą usługę co CLI `podatki wspolnik-*` i `zus zgloszenie-wspolnika`. Składka za marzec 2027
przy fikstury 9 000,00 zł to 810,00 zł (9 % z 100 % przeciętnego wynagrodzenia, art. 81 ust. 2za).
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wplaty
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from tests.dane_zgloszenia import SQL_DANE_OSOBY
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import TOKEN, tekst_strony

PESEL_TESTOWY = "44051401458"
TOKEN_2 = "c" * 32


@pytest.fixture(autouse=True)
def _data_urodzenia_z_peselu(podmiot_web: Path) -> None:
    """Data urodzenia zgodna z PESEL-em testowym (generator sprawdza je razem)."""
    tekst = podmiot_web.read_bytes().decode("utf-8")
    tekst, ile = re.subn(r'(?m)^data_urodzenia = "[^"]*"', 'data_urodzenia = "1944-05-14"', tekst)
    assert ile == 1
    podmiot_web.write_bytes(tekst.encode("utf-8"))


def _wlasciciel_z_jdg(conn) -> None:
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Platnikowy", pesel=PESEL_TESTOWY, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=("zdrowotne",),
    )
    conn.commit()


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


def test_zla_data_wpisu_zwalnia_token_i_poprawiony_wpis_sie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    odmowa = _post(klient, csrf_sesji, "/podatki/wspolnik/okres", token=TOKEN_2, obowiazuje_od="2027-13-45", obowiazuje_do="")
    assert "Zapisano wpis" not in tekst_strony(odmowa)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM okres_wspolnika").fetchone()[0] == 0
    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/okres", token=TOKEN_2, obowiazuje_od="2027-03-01", obowiazuje_do="")
    assert "Zapisano wpis wspólnika do KRS" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM okres_wspolnika").fetchone()[0] == 1


def test_zly_tytul_skladek_zwalnia_token_i_poprawny_tytul_sie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    odmowa = _post(klient, csrf_sesji, "/podatki/wspolnik/tytul", token=TOKEN_2, tytul_skladek="oba")
    assert "nie istnieje" in tekst_strony(odmowa)
    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/tytul", token=TOKEN_2, tytul_skladek="wspolnik")
    assert "Zapisano tytuł składek w okresie wspólnika" in tekst_strony(odp)


def test_zla_odpowiedz_o_chorobowa_zwalnia_token_i_poprawna_sie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    odmowa = _post(klient, csrf_sesji, "/podatki/wspolnik/chorobowa", token=TOKEN_2, chorobowa="może")
    assert "Zapisano odpowiedź o chorobową" not in tekst_strony(odmowa)
    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/chorobowa", token=TOKEN_2, chorobowa="tak")
    assert "Zapisano odpowiedź o chorobową w okresie wspólnika" in tekst_strony(odp)


def test_zla_data_wykreslenia_zwalnia_token_i_poprawka_zapisuje_wykreslenie(klient, csrf_sesji, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    odmowa = _post(klient, csrf_sesji, "/podatki/wspolnik/zamknij", token=TOKEN_2, obowiazuje_do="2027-13-45")
    assert "Zapisano wykreślenie" not in tekst_strony(odmowa)
    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/zamknij", token=TOKEN_2, obowiazuje_do="2027-06-30")
    assert "Zapisano wykreślenie wspólnika z KRS" in tekst_strony(odp)


def test_zla_data_poprawy_okresu_zwalnia_token_i_poprawka_zapisuje_okres(klient, csrf_sesji, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    numer = baza_ksiegowa.execute("SELECT id FROM okres_wspolnika").fetchone()[0]
    odmowa = _post(
        klient, csrf_sesji, "/podatki/wspolnik/popraw", token=TOKEN_2,
        okres_id=str(numer), obowiazuje_od="2027-13-45", obowiazuje_do="", okres_trwa="1",
    )
    assert "Poprawiono okres wspólnika" not in tekst_strony(odmowa)
    odp = _post(
        klient, csrf_sesji, "/podatki/wspolnik/popraw", token=TOKEN_2,
        okres_id=str(numer), obowiazuje_od="2027-04-01", obowiazuje_do="", okres_trwa="1",
    )
    assert "Poprawiono okres wspólnika nr" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT obowiazuje_od FROM okres_wspolnika").fetchone()[0] == "2027-04-01"


def test_usuniecie_nieistniejacego_okresu_zwalnia_token_i_poprawka_usuwa_okres(klient, csrf_sesji, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    numer = baza_ksiegowa.execute("SELECT id FROM okres_wspolnika").fetchone()[0]
    odmowa = _post(klient, csrf_sesji, "/podatki/wspolnik/usun", token=TOKEN_2, okres_id="99999")
    assert "Usunięto okres wspólnika" not in tekst_strony(odmowa)
    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/usun", token=TOKEN_2, okres_id=str(numer))
    assert "Usunięto okres wspólnika nr" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM okres_wspolnika").fetchone()[0] == 0


def test_usuniecie_okresu_pyta_przed_wyslaniem(klient, csrf_sesji, baza_ksiegowa):
    """Usunięcie okresu wspólnika na stronie pyta jak w oknie: formularz ma `hx-confirm`, więc przeglądarka
    pokazuje pytanie przed POST-em. Bez atrybutu pomyłkowy okres znikał jednym kliknięciem."""
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    assert 'hx-confirm="Usunąć wybrany okres wspólnika?"' in klient.get("/podatki?karta=skladka").text


def test_skrot_danych_tytulu_inny_wybor_to_zmiana_a_ten_sam_to_powtorka(klient, csrf_sesji, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    pierwszy = _post(klient, csrf_sesji, "/podatki/wspolnik/tytul", token=TOKEN_2, tytul_skladek="wspolnik")
    assert "Zapisano tytuł składek" in tekst_strony(pierwszy)

    zmiana = _post(klient, csrf_sesji, "/podatki/wspolnik/tytul", token=TOKEN_2, tytul_skladek="jdg")
    assert "Zapisano tytuł składek" in tekst_strony(zmiana)
    najnowszy = (
        "SELECT tytul_skladek FROM wspolnik_tytul_skladek ORDER BY od_miesiaca DESC LIMIT 1"
    )
    assert baza_ksiegowa.execute(najnowszy).fetchone() == ("jdg",)

    powtorka = _post(klient, csrf_sesji, "/podatki/wspolnik/tytul", token=TOKEN_2, tytul_skladek="jdg")
    assert "nic nie zapisano drugi raz" in tekst_strony(powtorka)


def test_strona_podatkow_ma_formularze_wspolnika_i_wybor_w_zgloszeniach(klient, csrf_sesji):
    odp = klient.get("/podatki?karta=skladka")

    assert odp.status_code == 200
    assert re.search(r'action="/podatki/wspolnik/okres(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert re.search(r'action="/podatki/wspolnik/zamknij(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert re.search(r'action="/podatki/wspolnik/skladka(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert re.search(r'action="/podatki/wspolnik/tytul(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert '<option value="wspolnik">' in odp.text


@pokrywa_mutacje("zapisz_okres_wspolnika")
def test_wpis_wspolnika_na_stronie_zapisuje_okres_w_kartotece(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")

    assert odp.status_code == 200
    assert "Zapisano wpis wspólnika do KRS" in tekst_strony(odp)
    wiersze = baza_ksiegowa.execute("SELECT obowiazuje_od, obowiazuje_do FROM okres_wspolnika").fetchall()
    assert [tuple(w) for w in wiersze] == [("2027-03-01", None)]


@pokrywa_mutacje("ustaw_tytul_skladek_wspolnika")
def test_tytul_skladek_na_stronie_zapisuje_wybor_w_okresie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")

    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/tytul", token=TOKEN_2, tytul_skladek="wspolnik")

    assert odp.status_code == 200
    assert "Zapisano tytuł składek w okresie wspólnika" in tekst_strony(odp)
    # Po zapisie widok się przeładowuje: listy i nowy token formularza pokazują stan z bazy, a nie stary.
    assert odp.headers.get("HX-Refresh") == "true"
    assert baza_ksiegowa.execute("SELECT tytul_skladek FROM wspolnik_tytul_skladek").fetchone()[0] == "wspolnik"


def test_tytul_skladek_na_stronie_odrzuca_wartosc_spoza_listy(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")

    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/tytul", token=TOKEN_2, tytul_skladek="oba")

    assert "nie istnieje" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM wspolnik_tytul_skladek").fetchone()[0] == 0


@pokrywa_mutacje("ustaw_chorobowa_wspolnika")
def test_chorobowa_na_stronie_zapisuje_odpowiedz_w_okresie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")

    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/chorobowa", token=TOKEN_2, chorobowa="tak")

    assert odp.status_code == 200
    assert "Zapisano odpowiedź o chorobową w okresie wspólnika" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT chorobowa FROM okres_wspolnika").fetchone()[0] == 1
    assert baza_ksiegowa.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_chorobowa'"
    ).fetchone()[0] == 1


@pokrywa_mutacje("zamknij_okres_wspolnika")
def test_wykreslenie_na_stronie_zamyka_okres_i_bez_jdg_odmawia(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")

    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/zamknij", token=TOKEN_2, obowiazuje_do="2027-06-30")

    assert odp.status_code == 200
    assert "Zapisano wykreślenie wspólnika z KRS" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT obowiazuje_do FROM okres_wspolnika").fetchone()[0] == "2027-06-30"


def test_wspolnik_bez_jdg_na_stronie_to_odmowa_z_kodem_w_tekscie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        baza_ksiegowa, imie="Jan", nazwisko="Platnikowy", pesel=PESEL_TESTOWY, rola="wlasciciel"
    )
    baza_ksiegowa.commit()
    assert uid

    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")

    assert "okresu działalności" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM okres_wspolnika").fetchone()[0] == 0


def test_skladka_wspolnika_na_stronie_podaje_810_zl(klient, csrf_sesji, ustawienia, baza_ksiegowa, przecietne_iv_kw):
    przecietne_iv_kw(2027, Decimal("9000"))
    _wlasciciel_z_jdg(baza_ksiegowa)
    podatki_wspolnik.zapisz_okres(baza_ksiegowa, obowiazuje_od=date(2027, 3, 1), obowiazuje_do=None)
    baza_ksiegowa.commit()

    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/skladka", token=TOKEN_2, miesiac="2027-03")

    assert odp.status_code == 200
    assert "Składka zdrowotna wspólnika za 2027-03: 810,00 zł" in tekst_strony(odp)


def test_zua_wspolnika_na_stronie_pokazuje_plik_i_termin(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    baza_ksiegowa.execute(SQL_DANE_OSOBY)
    baza_ksiegowa.commit()
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    # Zbieg z JDG wymaga wybranego tytułu składek, a ZUA odpowiedzi o chorobową; ten test sprawdza tylko plik i termin.
    baza_ksiegowa.execute(
        "INSERT INTO wspolnik_tytul_skladek (okres_id, od_miesiaca, tytul_skladek) "
        "SELECT id, substr(obowiazuje_od, 1, 7) || '-01', 'wspolnik' FROM okres_wspolnika"
    )
    baza_ksiegowa.execute("UPDATE okres_wspolnika SET chorobowa = 0")
    baza_ksiegowa.commit()

    odp = _post(
        klient, csrf_sesji, "/kartoteka-placowa/zgloszenie-zus", token=TOKEN_2,
        rodzaj="ZUA", osoba="wspolnik", kod_przyczyny="", )

    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "kod tytułu 05 43 00" in tekst
    assert "termin zgłoszenia: 2027-03-08" in tekst
    assert (ustawienia.cfg.sciezka("eksport") / "ZUA-wspolnik-2027-03-01-054300.xml").is_file()
    assert PESEL_TESTOWY not in tekst


def test_zwua_wspolnika_przy_trwajacym_okresie_to_odmowa(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")

    odp = _post(
        klient, csrf_sesji, "/kartoteka-placowa/zgloszenie-zus", token=TOKEN_2,
        rodzaj="ZWUA", osoba="wspolnik", kod_przyczyny="100", )

    assert odp.status_code == 409
    assert "Okres wspólnika trwa" in tekst_strony(odp)
    assert not any(ustawienia.cfg.sciezka("eksport").glob("ZWUA-*"))


def test_formularze_wspolnika_ida_przez_htmx_do_wlasnego_pola_wyniku(klient, csrf_sesji):
    """Każdy formularz wspólnika wysyła się przez htmx do własnej trasy i wpisuje wynik w istniejące pole na tej
    stronie. Bez tego przeglądarka przechodzi na gołą odpowiedź (sam fragment `_wynik.html`), bez układu i nawigacji."""
    tekst = klient.get("/podatki?karta=skladka").text
    akcje = [
        "/podatki/wspolnik/okres",
        "/podatki/wspolnik/zamknij",
        "/podatki/wspolnik/tytul",
        "/podatki/wspolnik/chorobowa",
        "/podatki/wspolnik/popraw",
        "/podatki/wspolnik/usun",
        "/podatki/wspolnik/skladka",
    ]
    for akcja in akcje:
        formularz = re.search(rf'<form[^>]*action="{re.escape(akcja)}(?:\?[^"]*)?"[^>]*>', tekst)
        assert formularz is not None, akcja
        znacznik = formularz.group(0)
        assert re.search(rf'hx-post="{re.escape(akcja)}(?:\?okres=[0-9]{{4}}-[0-9]{{2}})"', znacznik), akcja
        cel = re.search(r'hx-target="#([^"]+)"', znacznik)
        assert cel is not None, akcja
        assert f'id="{cel.group(1)}"' in tekst, akcja


# --- C074#7 (r5): poprawka i usunięcie okresu wspólnika na stronie; numer okresu z listy na stronie ---


@pokrywa_mutacje("popraw_okres_wspolnika")
def test_poprawka_okresu_na_stronie_bierze_numer_z_listy_i_zmienia_date(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    numer = baza_ksiegowa.execute("SELECT id FROM okres_wspolnika").fetchone()[0]
    assert f'<option value="{numer}">nr {numer}: od 2027-03-01, do bez końca</option>' in klient.get("/podatki?karta=skladka").text

    odp = _post(
        klient, csrf_sesji, "/podatki/wspolnik/popraw", token="d" * 32,
        okres_id=str(numer), obowiazuje_od="2027-04-01", obowiazuje_do="", okres_trwa="1",
    )

    assert odp.status_code == 200
    assert "Poprawiono okres wspólnika" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT obowiazuje_od FROM okres_wspolnika").fetchone()[0] == "2027-04-01"
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_poprawiony'"
    ).fetchone()[0] == 1


@pokrywa_mutacje("popraw_okres_wspolnika")
def test_poprawka_okresu_po_zus_na_stronie_nie_zmienia_daty(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    baza_ksiegowa.execute(SQL_DANE_OSOBY)
    baza_ksiegowa.commit()
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    baza_ksiegowa.execute(
        "INSERT INTO wspolnik_tytul_skladek (okres_id, od_miesiaca, tytul_skladek) "
        "SELECT id, substr(obowiazuje_od, 1, 7) || '-01', 'wspolnik' FROM okres_wspolnika"
    )
    baza_ksiegowa.execute("UPDATE okres_wspolnika SET chorobowa = 0")
    baza_ksiegowa.commit()
    _post(
        klient, csrf_sesji, "/kartoteka-placowa/zgloszenie-zus", token="e" * 32,
        rodzaj="ZUA", osoba="wspolnik", kod_przyczyny="", data_wpisu="", organ="", data_skladek="",
    )
    numer = baza_ksiegowa.execute("SELECT id FROM okres_wspolnika").fetchone()[0]

    odp = _post(
        klient, csrf_sesji, "/podatki/wspolnik/popraw", token="f" * 32,
        okres_id=str(numer), obowiazuje_od="2027-04-01", obowiazuje_do="", okres_trwa="1",
    )

    assert odp.status_code == 200
    assert baza_ksiegowa.execute("SELECT obowiazuje_od FROM okres_wspolnika").fetchone()[0] == "2027-03-01"
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_poprawiony'"
    ).fetchone()[0] == 0


@pokrywa_mutacje("usun_okres_wspolnika")
def test_usuniecie_okresu_na_stronie_kasuje_wpis_bez_zgloszenia(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    numer = baza_ksiegowa.execute("SELECT id FROM okres_wspolnika").fetchone()[0]

    odp = _post(klient, csrf_sesji, "/podatki/wspolnik/usun", token="g" * 32, okres_id=str(numer))

    assert odp.status_code == 200
    assert "Usunięto okres wspólnika" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM okres_wspolnika").fetchone()[0] == 0
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_usuniety'"
    ).fetchone()[0] == 1


def test_popraw_bez_daty_i_bez_okres_trwa_odmawia_400_przed_zapisem(klient, csrf_sesji, baza_ksiegowa):
    """Puste wykreślenie bez zaznaczenia „okres trwa” to 400 przed zapisem: pusta data nie może po cichu otwierać
    okresu. Data razem z zaznaczeniem też odmawia, bo nie wiadomo, które z dwóch obowiązuje."""
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-03-01", obowiazuje_do="")
    numer = baza_ksiegowa.execute("SELECT id FROM okres_wspolnika").fetchone()[0]

    bez_zaznaczenia = _post(
        klient, csrf_sesji, "/podatki/wspolnik/popraw", token=TOKEN_2,
        okres_id=str(numer), obowiazuje_od="2027-04-01", obowiazuje_do="",
    )
    assert bez_zaznaczenia.status_code == 400
    oba = _post(
        klient, csrf_sesji, "/podatki/wspolnik/popraw", token=TOKEN_2,
        okres_id=str(numer), obowiazuje_od="2027-04-01", obowiazuje_do="2027-06-30", okres_trwa="1",
    )
    assert oba.status_code == 400
    wiersz = baza_ksiegowa.execute("SELECT obowiazuje_od, obowiazuje_do FROM okres_wspolnika").fetchone()
    assert (wiersz[0], wiersz[1]) == ("2027-03-01", None)

    odp = _post(
        klient, csrf_sesji, "/podatki/wspolnik/popraw", token=TOKEN_2,
        okres_id=str(numer), obowiazuje_od="2027-04-01", obowiazuje_do="", okres_trwa="1",
    )
    assert odp.status_code == 200
    assert "Poprawiono okres wspólnika nr" in tekst_strony(odp)
    wiersz = baza_ksiegowa.execute("SELECT obowiazuje_od, obowiazuje_do FROM okres_wspolnika").fetchone()
    assert (wiersz[0], wiersz[1]) == ("2027-04-01", None)


# --- R210#2 (r5): wybór wspólnika w formularzu zgłoszeń ZUS na kartotece, nie na stronie Podatki ---


def test_formularz_zgloszen_zus_na_kartotece_ma_wybor_wspolnika(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wlasciciel_z_jdg(baza_ksiegowa)

    odp = klient.get("/kartoteka-placowa")

    assert odp.status_code == 200
    assert (
        '<option value="wspolnik">Wspólnik jednoosobowej spółki z o.o. (ZUA przy tytule wspólnika, ZZA przy tytule jdg, '
        "ZWUA, kod 05 43 00)</option>" in odp.text
    )
    assert re.search(r'action="/kartoteka-placowa/zgloszenie-zus(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)


def test_zmiana_okresu_z_uwaga_o_korekcie_nie_przeladowuje_strony(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Okres wspólnika od 1.01.2027 bez końca, składka społeczna właściciela za marzec 2027 wpłacona, DRA nie złożona.
    Zamknięcie 28.02.2027 przelicza marzec. Z potwierdzeniem zmiana przechodzi, ale uwaga o korekcie DRA ma zostać na
    ekranie: odpowiedź bez HX-Refresh, z miesiącem 2027-03 w treści i odsyłaczem „Odśwież widok”.
    MUTACJA-DOWÓD: stałe `odswiez_widok=True` na trasie zamknięcia daje nagłówek HX-Refresh i asercja czerwieni się."""
    _wlasciciel_z_jdg(baza_ksiegowa)
    _post(klient, csrf_sesji, "/podatki/wspolnik/okres", obowiazuje_od="2027-01-01", obowiazuje_do="")
    wplaty.zapisz(
        baza_ksiegowa,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2027, 4, 10),
        okres="2027-03",
        kwota=Decimal("100.00"),
    )
    baza_ksiegowa.commit()

    odp = _post(
        klient, csrf_sesji, "/podatki/wspolnik/zamknij?okres=2027-03", token=TOKEN_2, obowiazuje_do="2027-02-28", potwierdzam_korekte_dra="1"
    )
    assert odp.status_code == 200
    assert "HX-Refresh" not in odp.headers
    assert "2027-03" in tekst_strony(odp)
    assert "Odśwież widok" in odp.text
    # Odsyłacz niesie miesiąc z nagłówka: bez tego „Odśwież widok” wracałby do miesiąca startowego.
    assert re.search(r'href="/podatki(?:\?[^"]*)?okres=2027-03[^"]*">Odśwież widok', odp.text)
