"""Ekran „Czynności cywilnoprawne (PCC)” na stronie: wpis czynności i odmowa.

Test mutacji sprawdza SKUTEK: wiersz w `czynnosc_cywilnoprawna` i wpis w `dziennik_zdarzen`,
a nie sam kod odpowiedzi. Odmowa nie zostawia wiersza.
"""

from __future__ import annotations

import re
from datetime import date

import pytest

from eliczydlo.konta import magazyn
from tests.web.dane_ekranow import liczba
from tests.web.pomocnicze_ekranow import bez_nowego_tokenu
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN = "tokenTestowyCzynnosciPcc01"
OPERACJA = "czynnosc_cywilnoprawna.zapisz"


def _zapisz(klient, csrf: str, *, rodzaj: str, wartosc: str, pozyczkodawca: str = "", data: str = "2027-03-10"):
    return klient.post(
        "/czynnosci-cywilnoprawne/zapisz",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "rodzaj": rodzaj,
            "data": data,
            "wartosc": wartosc,
            "pozyczkodawca": pozyczkodawca,
        },
    )


def test_ekran_pokazuje_formularz(klient, csrf_sesji):
    odp = klient.get("/czynnosci-cywilnoprawne")

    assert odp.status_code == 200
    assert "Wpisz czynność" in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_spolka_cywilna_zakup_ma_pcc_jak_jdg(klient, csrf_sesji, baza_ksiegowa, forma_prawna):
    """Spółka cywilna płaci PCC od czynności jak JDG (art. 1 ust. 1 pkt 1 ustawy o PCC): ten sam wynik na stronie
    i ten sam wiersz w bazie co u JDG."""
    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")

    assert odp.status_code == 200
    assert "PCC 70 zł, zapłata do 24.03.2027." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == 1


@pokrywa_mutacje("zapisz_czynnosc_cywilnoprawna")
def test_zakup_3500_zostawia_wiersz_i_wpis_w_dzienniku(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA)

    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")

    assert odp.status_code == 200
    assert "PCC 70 zł, zapłata do 24.03.2027." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA) == przed + 1


def test_pozyczka_od_osoby_z_i_grupy_nie_zostawia_wiersza(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna")

    odp = _zapisz(
        klient,
        csrf_sesji,
        rodzaj="pozyczka_zaciagnieta",
        wartosc="20000",
        pozyczkodawca="i_grupa",
    )

    assert "I grupy podatkowej" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == przed


def test_zla_data_to_400_bez_wiersza(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna")

    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500", data="10.03.2027")

    assert "RRRR-MM-DD" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == przed


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_cywilna"])
def test_wspolnik_w_liscie_kto_pozycza_tylko_przy_spolce_cywilnej(klient, csrf_sesji, forma_prawna):
    odp = klient.get("/czynnosci-cywilnoprawne")

    assert odp.status_code == 200
    assert ('value="wspolnik"' in odp.text) == (forma_prawna == "sp_cywilna")


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_pozyczka_wspolnika_spolki_cywilnej_ma_pcc_0_5_procent_i_wiersz(klient, csrf_sesji, baza_ksiegowa, forma_prawna):
    # 0,5 % z 1000 zł = 5 zł, termin 14 dni od 10.03.2027 (art. 7 ust. 1 pkt 9, art. 6 ust. 1 pkt 8 lit. d ustawy o PCC).
    odp = _zapisz(klient, csrf_sesji, rodzaj="pozyczka_zaciagnieta", wartosc="1000", pozyczkodawca="wspolnik")

    assert odp.status_code == 200
    assert "PCC 5 zł, zapłata do 24.03.2027." in odp.text
    assert "Zapisano: pożyczka od wspólnika (zmiana umowy spółki), PCC 5 zł, zapłata do 24.03.2027." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna WHERE pozyczkodawca = 'wspolnik'") == 1


def test_po_zapisie_formularz_zostaje_przy_tokenie_a_druga_czynnosc_z_innymi_danymi_sie_zapisuje(
    klient, csrf_sesji, baza_ksiegowa
):
    # Odpowiedź nie oddaje nowego tokenu. Ten sam formularz z innymi danymi to nowy zapis (skrót danych), a nie
    # wynik pierwszej czynności.
    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")

    assert odp.status_code == 200
    bez_nowego_tokenu(odp.text)
    drugi = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="4000")
    assert drugi.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == 2


def test_odmowa_zwalnia_token_i_poprawka_idzie_tym_samym_tokenem(klient, csrf_sesji, baza_ksiegowa):
    # Zla data to odmowa przed zapisem: token wraca i poprawione dane z tym samym tokenem przechodzą (2 % z 3500 zł
    # = 70 zł; 10.03.2027 + 14 dni = 24.03.2027).
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna")
    odmowa = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500", data="10.03.2027")
    assert "RRRR-MM-DD" in odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == przed

    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")
    assert "PCC 70 zł, zapłata do 24.03.2027." in odp.text
    assert "nic nie zapisano drugi raz" not in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == przed + 1


def test_pozyczka_wspolnika_w_jdg_nie_zostawia_wiersza(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna")

    odp = _zapisz(klient, csrf_sesji, rodzaj="pozyczka_zaciagnieta", wartosc="1000", pozyczkodawca="wspolnik")

    assert "JDG nie ma wspólników" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == przed


def test_w_toku_nie_daje_nowego_tokenu_i_powtorka_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa, web_db):
    """Operacja z tym tokenem jeszcze trwa (rezerwacja bez zakończenia). Odpowiedź 409 „w_toku” nie niesie nowego
    tokenu: formularz zostaje przy starym, więc ponowne wysłanie też trafia w rezerwację i nie zapisuje drugiego
    wiersza. Ręcznie: rezerwacja nie ma wyniku, więc liczba czynności przed i po jest taka sama."""
    klucz = f"czynnosc_cywilnoprawna_zapisz:{TOKEN}"
    magazyn.zarezerwuj_token(web_db, klucz, klucz)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna")

    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")

    assert odp.status_code == 409
    assert 'id="tok-wynik-czynnosci-cywilnoprawne"' not in odp.text
    assert TOKEN not in odp.text
    ponowne = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")
    assert ponowne.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == przed


def _wycofaj(klient, csrf: str, *, czynnosc_id: str, potwierdzenie: str):
    return klient.post(
        "/czynnosci-cywilnoprawne/wycofaj",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "czynnosc_id": czynnosc_id,
            "potwierdzenie": potwierdzenie,
        },
    )


@pokrywa_mutacje("wycofaj_czynnosc_cywilnoprawna")
def test_wycofanie_usuwa_wiersz_i_zostawia_slad_w_dzienniku(klient, csrf_sesji, baza_ksiegowa):
    _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")
    numer = liczba(baza_ksiegowa, "SELECT id FROM czynnosc_cywilnoprawna")
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'czynnosc_cywilnoprawna.wycofaj'")

    odp = _wycofaj(klient, csrf_sesji, czynnosc_id=str(numer), potwierdzenie=f"WYCOFAJ CZYNNOSC {numer}")

    assert odp.status_code == 200
    assert "Wycofano" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'czynnosc_cywilnoprawna.wycofaj'") == przed + 1


def test_wycofanie_bez_wymaganej_frazy_odmawia_i_nie_rusza_wiersza(klient, csrf_sesji, baza_ksiegowa):
    _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")
    numer = liczba(baza_ksiegowa, "SELECT id FROM czynnosc_cywilnoprawna")

    odp = _wycofaj(klient, csrf_sesji, czynnosc_id=str(numer), potwierdzenie="tak")

    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == 1


def test_wycofanie_nieistniejacego_numeru_odmawia_bez_wpisu(klient, csrf_sesji, baza_ksiegowa):
    odp = _wycofaj(klient, csrf_sesji, czynnosc_id="999", potwierdzenie="WYCOFAJ CZYNNOSC 999")

    assert "Nie ma czynności o numerze 999" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'czynnosc_cywilnoprawna.wycofaj'") == 0


def test_zapis_z_data_z_przyszlosci_odmawia_bez_wiersza(klient, csrf_sesji, baza_ksiegowa, monkeypatch):
    """Dziś 22.12.2026: zakup z 23.12.2026 jest odmawiany przed zapisem, bez wiersza i bez wpisu."""
    from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci

    monkeypatch.setattr(uslugi_czynnosci, "dzisiaj", lambda: date(2026, 12, 22))
    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500", data="2026-12-23")

    assert "jest po dniu dzisiejszym" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == 0


def _zaplacone(klient, csrf: str, *, czynnosc_id: str, data: str):
    return klient.post(
        "/czynnosci-cywilnoprawne/zaplacone",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "czynnosc_id": czynnosc_id,
            "data": data,
        },
    )


@pokrywa_mutacje("oznacz_zaplacone_czynnosc_cywilnoprawna")
def test_zaplacenie_czynnosci_zapisuje_dzien_zaplaty_i_wpis_w_dzienniku(klient, csrf_sesji, baza_ksiegowa):
    _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")
    numer = liczba(baza_ksiegowa, "SELECT id FROM czynnosc_cywilnoprawna")
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'czynnosc_cywilnoprawna.zaplacono'")

    odp = _zaplacone(klient, csrf_sesji, czynnosc_id=str(numer), data="2027-03-20")

    assert odp.status_code == 200
    assert "Zapisano zapłatę PCC 20.03.2027" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna WHERE zaplacono = '2027-03-20'") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'czynnosc_cywilnoprawna.zaplacono'") == przed + 1


def test_zaplacenie_przed_czynnoscia_odmawia_i_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")
    numer = liczba(baza_ksiegowa, "SELECT id FROM czynnosc_cywilnoprawna")

    odp = _zaplacone(klient, csrf_sesji, czynnosc_id=str(numer), data="2026-01-01")

    assert "jest przed czynnością" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna WHERE zaplacono IS NOT NULL") == 0


def test_zapis_po_terminie_pokazuje_ostrzezenie(klient, csrf_sesji):
    """Zakup z 10.03.2027 ma termin 24.03.2027; zegar testów stoi na 31.12.2027, więc termin minął."""
    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")

    assert odp.status_code == 200
    assert "Termin zapłaty minął 24.03.2027" in odp.text


def test_tabela_pokazuje_dzien_zaplaty_po_zapisie(klient, csrf_sesji, baza_ksiegowa):
    _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")
    numer = liczba(baza_ksiegowa, "SELECT id FROM czynnosc_cywilnoprawna")
    _zaplacone(klient, csrf_sesji, czynnosc_id=str(numer), data="2027-03-20")

    strona = klient.get("/czynnosci-cywilnoprawne")

    assert strona.status_code == 200
    assert "<th>Zapłacono</th>" in strona.text
    assert "20.03.2027" in strona.text


def test_pola_formularzy_maja_unikalne_id(klient, csrf_sesji):
    """Makro `pole` daje id = nazwa, więc sekcja zapłaty i sekcja wycofania nie mogą mieć tych samych id."""
    strona = klient.get("/czynnosci-cywilnoprawne")

    identyfikatory = re.findall(r'id="(data|czynnosc_id|potwierdzenie)"', strona.text)
    assert len(identyfikatory) == len(set(identyfikatory)), identyfikatory
