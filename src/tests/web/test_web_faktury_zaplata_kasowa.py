"""Zapłata na metodzie kasowej ze strony: faktura sprzedaży i zakupu (art. 21 ust. 1 i art. 86 ust. 10e
ustawy o VAT).

Strona woła te same funkcje co okno i CLI (`klienci.polecenia`), więc każdy test sprawdza skutek w bazie:
wiersz zapłaty albo jej brak przy odmowie. Pola formularza nie mają wartości domyślnych.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tekst_widoczny
from tests.web.pomocnicze_miesiaca import wiersze

TOKEN_SPRZEDAZ = "token-zaplata-kasowa-sprzedaz-0123456789"
TOKEN_SPRZEDAZ_ODMOWA = "token-zaplata-kasowa-odmowa-0123456789"
TOKEN_ZAKUP = "token-zaplata-kasowa-zakup-0123456789"


def _profil_kasowy(conn) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=True,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _faktura_sprzedazy_kasowa(conn) -> int:
    """Faktura 10 000 zł netto + 2 300 zł VAT z 15.03.2027 z wierszem kasowym w rejestrze sprzedaży."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2027/1", data="2027-03-15", pozycje=(("23", "10000.00", "2300.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET netto = '10000.00', vat = '2300.00', brutto = '12300.00' WHERE id = ?",
        (faktura_id,),
    )
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_19, k_20, "
        "kasowa, nabywca_czynny) VALUES ('2027-03', ?, 'BRAK', 'Osoba prywatna', 'FV/2027/1', "
        "'2027-03-15', '2027-03-15', '10000.00', '2300.00', 1, 0)",
        (faktura_id,),
    )
    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()
    return faktura_id


@pokrywa_mutacje("zaplac_fakture_kasowo")
def test_zaplata_sprzedazy_kasowej_zapisuje_wiersz_i_dziennik(klient, csrf_sesji, baza_ksiegowa):
    _profil_kasowy(baza_ksiegowa)
    faktura_id = _faktura_sprzedazy_kasowa(baza_ksiegowa)

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/zaplata-kasowa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_SPRZEDAZ,
            "rok": "2027",
            "data_zaplaty": "2027-05-10",
            "kwota": "4000,00",
        },
    )
    assert odp.status_code == 200
    # Potwierdzenie podaje numer i nabywcę faktury, której dotyczy zapłata (z karty tej faktury).
    assert (
        "Zapisano zapłatę 4000,00 zł z dnia 2027-05-10 za fakturę FV/2027/1 (Gmina Testowa)."
        in tekst_widoczny(odp.text)
    )
    assert wiersze(
        baza_ksiegowa,
        "SELECT faktura_sprzedazy_id, data_zaplaty, kwota_brutto FROM vat_kasowy_zaplata",
    ) == [(faktura_id, "2027-05-10", "4000.00")]
    assert wiersze(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'vat_kasowy_zaplata'",
    ) == [(1,)]


@pokrywa_mutacje("zaplac_fakture_kasowo")
def test_formularz_zaplaty_kasowej_jest_na_karcie_faktury_a_nie_na_liscie(klient, csrf_sesji, baza_ksiegowa):
    """Zapłatę kasową wpisuje się z karty konkretnej faktury: karta ma formularz pod adresem tej faktury i bez pola
    id, a lista go nie ma. Przed poprawką lista wymagała ręcznego id, więc pomyłka numeru trafiała w inną fakturę."""
    _profil_kasowy(baza_ksiegowa)
    faktura_id = _faktura_sprzedazy_kasowa(baza_ksiegowa)

    karta = klient.get(f"/faktury-sprzedaz/{faktura_id}?rok=2027")
    assert karta.status_code == 200, karta.text
    assert f'action="/faktury-sprzedaz/{faktura_id}/zaplata-kasowa"' in karta.text
    assert 'name="rok" value="2027"' in karta.text
    assert 'name="faktura_id"' not in karta.text

    lista = klient.get("/faktury-sprzedaz?rok=2027")
    assert lista.status_code == 200, lista.text
    assert 'action="/faktury-sprzedaz/zaplata-kasowa"' not in lista.text
    assert 'id="zk_faktura"' not in lista.text


@pokrywa_mutacje("zaplac_fakture_kasowo")
def test_karta_bez_roku_bierze_rok_faktury_a_nie_biezacy(klient, csrf_sesji, baza_ksiegowa):
    """Karta otwarta bez ?rok pokazuje fakturę z 2025 r. przy zegarze 2026 r. i wpisuje do formularza zapłaty jej rok,
    więc zapłata trafi w tę fakturę. Przed poprawką formularz dostawał rok bieżący (2026), a zapis szukał faktury w 2026 r."""
    faktura_id = _dodaj_fakture_sprzedazy(conn=baza_ksiegowa, numer="FV/2025/1", data="2025-03-15")

    karta = klient.get(f"/faktury-sprzedaz/{faktura_id}")

    assert karta.status_code == 200, karta.text
    assert "FV/2025/1" in tekst_widoczny(karta.text)
    assert 'name="rok" value="2025"' in karta.text
    assert 'name="rok" value="2026"' not in karta.text


@pokrywa_mutacje("zaplac_fakture_kasowo")
def test_potwierdzenie_podaje_zapisana_kwote_a_nie_wpisany_tekst(klient, csrf_sesji, baza_ksiegowa):
    """Kwota „4000” bez groszy wychodzi w potwierdzeniu jako zapisana: „4000,00 zł”. Przed poprawką potwierdzenie
    powtarzało surowy tekst formularza („4000 zł”), więc różnica w zapisie nie była widoczna."""
    _profil_kasowy(baza_ksiegowa)
    faktura_id = _faktura_sprzedazy_kasowa(baza_ksiegowa)

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/zaplata-kasowa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_SPRZEDAZ,
            "rok": "2027",
            "data_zaplaty": "2027-05-10",
            "kwota": "4000",
        },
    )
    assert odp.status_code == 200, odp.text
    assert "Zapisano zapłatę 4000,00 zł z dnia 2027-05-10" in tekst_widoczny(odp.text)


@pokrywa_mutacje("zaplac_fakture_kasowo")
def test_zaplata_faktury_spoza_metody_kasowej_wraca_400_i_nic_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    _profil_kasowy(baza_ksiegowa)
    faktura_id = _dodaj_fakture_sprzedazy(conn=baza_ksiegowa, numer="FV/2027/2", data="2027-03-16")

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/zaplata-kasowa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_SPRZEDAZ_ODMOWA,
            "rok": "2027",
            "data_zaplaty": "2027-05-10",
            "kwota": "4000,00",
        },
    )
    assert odp.status_code == 400
    assert "nie jest na metodzie kasowej" in tekst_widoczny(odp.text)
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM vat_kasowy_zaplata") == [(0,)]


@pokrywa_mutacje("zaplac_zakup_kasowo")
def test_zaplata_zakupu_kasowego_zapisuje_wiersz_i_odlicza_w_miesiacu_zaplaty(klient, csrf_sesji, baza_ksiegowa):
    _profil_kasowy(baza_ksiegowa)
    faktura_id = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="10000.00", vat="2300.00", data="2027-03-15", przyjecie_ksef="2027-03-15"
    )
    rv.zasilanie_zakup(baza_ksiegowa, faktura_id)

    odp = klient.post(
        f"/faktury-zakup/{faktura_id}/zaplata-kasowa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_ZAKUP,
            "data_zaplaty": "2027-05-10",
            "kwota": "6150,00",
        },
    )
    assert odp.status_code == 200
    assert "Zapisano zapłatę" in tekst_widoczny(odp.text)
    assert wiersze(
        baza_ksiegowa,
        "SELECT faktura_zakupu_id, data_zaplaty, kwota_brutto FROM vat_kasowy_zaplata_zakup",
    ) == [(faktura_id, "2027-05-10", "6150.00")]


@pokrywa_mutacje("podziel_korekte_zakupu_kasowo")
def test_podzial_korekty_faktury_bez_ujemnego_brutto_wraca_400_i_nic_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    faktura_id = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="10000.00", vat="2300.00", data="2027-03-15", przyjecie_ksef="2027-03-15"
    )
    rv.zasilanie_zakup(baza_ksiegowa, faktura_id)

    odp = klient.post(
        f"/faktury-zakup/{faktura_id}/podzial-korekty",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "token-podzial-korekty-zla-kwota-0123456789",
            "czesci": f"{faktura_id}=615,00",
        },
    )
    assert odp.status_code == 400
    assert "nie jest korektą" in tekst_widoczny(odp.text)
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM podzial_korekty_zakupu") == [(0,)]


@pokrywa_mutacje("zaplac_zakup_kasowo")
def test_zaplata_zakupu_bez_dnia_wraca_400_i_nic_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    _profil_kasowy(baza_ksiegowa)
    faktura_id = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="10000.00", vat="2300.00", data="2027-03-15", przyjecie_ksef="2027-03-15"
    )
    rv.zasilanie_zakup(baza_ksiegowa, faktura_id)

    odp = klient.post(
        f"/faktury-zakup/{faktura_id}/zaplata-kasowa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "token-zaplata-kasowa-bez-dnia-0123456789",
            "data_zaplaty": "",
            "kwota": "6150,00",
        },
    )
    assert odp.status_code == 400
    assert "Dzień zapłaty" in tekst_widoczny(odp.text)
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM vat_kasowy_zaplata_zakup") == [(0,)]


TOKEN_COFNIJ = "token-cofnij-zaplate-sprzedaz-0123456789"


def _zapisz_zaplate_sprzedazy(klient, csrf_sesji, faktura_id: int, kwota: str) -> None:
    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/zaplata-kasowa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_SPRZEDAZ,
            "rok": "2027",
            "data_zaplaty": "2027-05-10",
            "kwota": kwota,
        },
    )
    assert odp.status_code == 200


@pokrywa_mutacje("cofnij_zaplate_kasowa")
def test_cofniecie_zaplaty_sprzedazy_usuwa_wiersz_i_zostawia_slad(klient, csrf_sesji, baza_ksiegowa):
    _profil_kasowy(baza_ksiegowa)
    faktura_id = _faktura_sprzedazy_kasowa(baza_ksiegowa)
    _zapisz_zaplate_sprzedazy(klient, csrf_sesji, faktura_id, "4000,00")
    zaplata_id = wiersze(baza_ksiegowa, "SELECT id FROM vat_kasowy_zaplata")[0][0]

    odp = klient.post(
        "/faktury-sprzedaz/zaplata-kasowa/cofnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_COFNIJ,
            "rodzaj": "sprzedaz",
            "zaplata_id": str(zaplata_id),
            "potwierdzenie": f"COFNIJ sprzedaz {zaplata_id}",
        },
    )
    assert odp.status_code == 200
    # Brutto faktury 12 300,00 zł; wpisana zapłata 4 000,00 zł znika, zapłacone wracają do zera.
    assert "4000.00 zł" in tekst_widoczny(odp.text)
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM vat_kasowy_zaplata") == [(0,)]
    assert wiersze(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'vat_kasowy_zaplata_cofnieta'",
    ) == [(1,)]


@pokrywa_mutacje("cofnij_zaplate_kasowa")
def test_odmowa_cofniecia_zwalnia_token_i_poprawione_id_wykonuje_sie_tym_samym_tokenem(
    klient, csrf_sesji, baza_ksiegowa
):
    _profil_kasowy(baza_ksiegowa)
    faktura_id = _faktura_sprzedazy_kasowa(baza_ksiegowa)
    _zapisz_zaplate_sprzedazy(klient, csrf_sesji, faktura_id, "4000,00")
    zaplata_id = wiersze(baza_ksiegowa, "SELECT id FROM vat_kasowy_zaplata")[0][0]

    # Pierwsza próba z nieistniejącym numerem: usługa odmawia przed zapisem.
    odp_zla = klient.post(
        "/faktury-sprzedaz/zaplata-kasowa/cofnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_COFNIJ,
            "rodzaj": "sprzedaz",
            "zaplata_id": "999",
            "potwierdzenie": "COFNIJ sprzedaz 999",
        },
    )
    assert odp_zla.status_code == 400
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM vat_kasowy_zaplata") == [(1,)]

    # Poprawiony formularz tym samym tokenem: odmowa zwolniła token, więc operacja się wykonuje.
    odp = klient.post(
        "/faktury-sprzedaz/zaplata-kasowa/cofnij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_COFNIJ,
            "rodzaj": "sprzedaz",
            "zaplata_id": str(zaplata_id),
            "potwierdzenie": f"COFNIJ sprzedaz {zaplata_id}",
        },
    )
    assert odp.status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM vat_kasowy_zaplata") == [(0,)]


@pokrywa_mutacje("cofnij_zaplate_kasowa")
def test_strona_pokazuje_zaplate_wpisana_recznie_z_frazami_cofniecia(klient, csrf_sesji, baza_ksiegowa):
    _profil_kasowy(baza_ksiegowa)
    faktura_id = _faktura_sprzedazy_kasowa(baza_ksiegowa)
    _zapisz_zaplate_sprzedazy(klient, csrf_sesji, faktura_id, "4000,00")
    zaplata_id = wiersze(baza_ksiegowa, "SELECT id FROM vat_kasowy_zaplata")[0][0]

    odp = klient.get("/faktury-sprzedaz?rok=2027")
    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert "Zapłaty wpisane ręcznie" in tekst
    assert "000,00 zł" in tekst
    assert f"COFNIJ sprzedaz {zaplata_id}" in tekst
