"""Profile podatkowe na stronie: odczyt zgodny z adapterem, dwie OSOBNE
czynności, skutek w bazie i w dzienniku,
jeden skutek na token, tor KPiR (spółka: 404).

MUTACJA-DOWOD: w `trasy/profile_podatkowe.py::zaplanuj`
wywołanie `zaplanuj_zmiane_profilu_podatkowego` zamienione na
`zapisz_profil_podatkowy` → czerwony
`test_zaplanuj_zamyka_biezacy_profil_dniem_poprzedzajacym` (drugi profil
bez domknięcia poprzedniego, a baza odmawia nałożenia okresów). Po
cofnięciu zielono."""

from __future__ import annotations

import json
import re
from decimal import Decimal

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.web import operacje
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tabele as tabele_html
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, token_formularza, wiersze

DANE = {
    "obowiazuje_od": "2026-01-01",
    "forma_opodatkowania": "liniowy",
    "status_vat": "niezarejestrowany",
    "czestotliwosc_jpk": "miesieczna",
    "kod_urzedu_skarbowego": "0202",
    "nazwa_urzedu": "Urząd Skarbowy testowy",
    "adres_urzedu": "ul. Urzędowa 1, 00-001 Testowo",
    "nip_urzedu": "",
    "metoda_kasowa": "nie",
}

PROFILE = "SELECT obowiazuje_od, obowiazuje_do, forma_opodatkowania FROM profil_podatkowy ORDER BY obowiazuje_od"


def _post(klient, csrf, akcja, token=TOKEN, **zmiany):
    return klient.post(akcja, data={"csrf": csrf, "token_operacji": token, **DANE, **zmiany})


@pokrywa_mutacje("zapisz_profil_podatkowy")
def test_dodaj_profil_zapisuje_wiersz_i_wpis_dziennika(klient, konto, csrf_sesji, ustawienia):
    przed = liczba_dziennika(ustawienia, "profil_podatkowy_zapisany")
    odp = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj")
    assert odp.status_code == 200 and "Zapisano profil podatkowy" in odp.text
    assert wiersze(ustawienia, PROFILE) == [("2026-01-01", None, "liniowy")]
    assert liczba_dziennika(ustawienia, "profil_podatkowy_zapisany") == przed + 1
    #: ten sam token = ten sam wynik, jeden wiersz.
    powtorka = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj")
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert len(wiersze(ustawienia, PROFILE)) == 1


@pokrywa_mutacje("zaplanuj_zmiane_profilu_podatkowego")
def test_zaplanuj_zamyka_biezacy_profil_dniem_poprzedzajacym(klient, konto, csrf_sesji, ustawienia):
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj")
    odp = _post(
        klient,
        csrf_sesji,
        "/profile-podatkowe/zaplanuj",
        token=TOKEN + "z",
        obowiazuje_od="2027-01-01",
        forma_opodatkowania="skala",
    )
    assert odp.status_code == 200 and "Zaplanowano zmianę profilu" in odp.text
    assert wiersze(ustawienia, PROFILE) == [("2026-01-01", "2026-12-31", "liniowy"), ("2027-01-01", None, "skala")]
    assert liczba_dziennika(ustawienia, "profil_podatkowy_zmiana_zaplanowana") == 1


@pokrywa_mutacje("ustaw_metode_kasowa_profilu")
def test_ustaw_metode_kasowa_zapisuje_odpowiedz_w_profilu(klient, konto, csrf_sesji, ustawienia):
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", status_vat="czynny", czestotliwosc_jpk="kwartalna", metoda_kasowa="nie")
    odp = _post(
        klient,
        csrf_sesji,
        "/profile-podatkowe/metoda-kasowa",
        token=TOKEN + "m",
        profil_id="1",
        metoda_kasowa="tak",
    )
    assert odp.status_code == 200 and "Zapisano metodę kasową w profilu nr 1" in odp.text
    assert wiersze(ustawienia, "SELECT metoda_kasowa FROM profil_podatkowy") == [(1,)]


def test_dodanie_drugiego_otwartego_profilu_jest_odmowa_bez_skutku(klient, konto, csrf_sesji, ustawienia):
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj")
    odp = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", token=TOKEN + "b", obowiazuje_od="2026-03-01")
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert len(wiersze(ustawienia, PROFILE)) == 1


@pytest.mark.parametrize("pole", ["kod_urzedu_skarbowego", "nazwa_urzedu", "adres_urzedu"])
def test_brak_pola_urzedu_to_odmowa_z_lista_pol_bez_zapisu(klient, konto, csrf_sesji, ustawienia, pole):
    odp = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", **{pole: " "})
    assert "Uzupełnij" in odp.text and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, PROFILE) == []


def test_zla_forma_opodatkowania_odrzucona_przez_usluge(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", forma_opodatkowania="inna")
    assert "komunikat-blad" in odp.text
    assert wiersze(ustawienia, PROFILE) == []


def test_formularz_profilu_nie_zaznacza_formy_statusu_ani_jpk(klient, konto, csrf_sesji):
    """Pola, od których zależy zaliczka PIT i składka zdrowotna, nie mają zaznaczenia z góry (program nie zgaduje).
    Dotyczy obu formularzy, dodania profilu i zaplanowania zmiany.

    MUTACJA-DOWOD: warunek `or (not wybrana and loop.first)` w makrze `wybor` zaznacza pierwszy przełącznik i test czerwieni."""
    strona = klient.get("/profile-podatkowe").text
    for nazwa in ("forma_opodatkowania", "status_vat", "czestotliwosc_jpk"):
        radia = re.findall(rf'<input type="radio" name="{nazwa}"[^>]*>', strona)
        assert radia, nazwa
        assert not any(" checked" in r for r in radia), nazwa


def test_bez_formy_opodatkowania_odmowa_bez_zapisu(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", forma_opodatkowania="")
    assert "komunikat-blad" in odp.text
    assert wiersze(ustawienia, PROFILE) == []


def test_przelaczniki_wyboru_sa_wymagane_zeby_brak_wyboru_nie_wyslal_nic(klient, konto, csrf_sesji):
    """Radio bez `required` i bez zaznaczenia nie wysyła pola wcale; każdy
    przełącznik segmentowy formularza kartotek ma więc `required`. Pusta kartoteka nie ma zapisanej
    odpowiedzi, więc żaden przycisk nie jest zaznaczony: pierwsza pozycja nie jest wyborem. Wyjątek to wpłaty
    ryczałtu w nowym profilu: miesięczne są regułą (art. 21 ust. 1), a kwartalne wyborem podatnika (ust. 1a)."""
    radia = re.findall(r'<input type="radio"[^>]*>', klient.get("/profile-podatkowe").text)
    assert radia and all(" required" in r for r in radia)
    zaznaczone = [r for r in radia if " checked" in r]
    assert all('name="wplaty_ryczaltu" value="miesieczna"' in r for r in zaznaczone), zaznaczone


def test_widok_zgodny_z_adapterem_i_historia(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj")
    strona = klient.get("/profile-podatkowe")
    assert strona.status_code == 200
    dane = polecenia.pobierz_dane_profili_podatkowych(
        ustawienia.cfg, baza_ksiegowa, kontekst=sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="t")
    )
    assert len(dane.profile) == 1
    profil = dane.profile[0]
    assert profil.etykieta_formy in strona.text
    assert f"{profil.kod_urzedu_skarbowego} — {profil.nazwa_urzedu}" in strona.text
    assert dane.ostrzezenie_silnika in strona.text
    assert token_formularza(strona.text, "/profile-podatkowe/dodaj") != token_formularza(
        strona.text, "/profile-podatkowe/zaplanuj"
    )
    historia = klient.get("/profile-podatkowe/historia", params={"profil_id": profil.id})
    assert historia.status_code == 200 and "profil_podatkowy_zapisany" in historia.text


def test_zwolniony_bez_odpowiedzi_o_wylaczenia_to_odmowa_bez_zapisu(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", status_vat="zwolniony")
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert "„brak”" in odp.text
    assert wiersze(ustawienia, PROFILE) == []


def test_zwolniony_z_odpowiedzia_brak_zapisuje_pusta_liste(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", status_vat="zwolniony", wylaczenia_art113="brak")
    assert odp.status_code == 200 and "Zapisano profil podatkowy" in odp.text
    # Pusta lista zapisuje się jako "", brak odpowiedzi jako NULL: ta różnica jest w bazie.
    assert wiersze(ustawienia, "SELECT status_vat, wylaczenia_art113 FROM profil_podatkowy") == [("zwolniony", "")]


def test_zwolniony_z_wylaczeniem_odmowa_z_komunikatem(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/dodaj",
        status_vat="zwolniony", wylaczenia_art113="uslugi_prawnicze",
    )
    assert "komunikat-blad" in odp.text and "nie przysługuje" in odp.text
    assert wiersze(ustawienia, PROFILE) == []


def test_pole_wylaczen_jest_przy_zwolnieniu_i_listuje_kody(klient, konto, csrf_sesji):
    strona = klient.get("/profile-podatkowe")
    for prefiks in ("dodaj", "zaplanuj", "popraw"):
        assert f'id="{prefiks}-wylaczenia_art113" name="wylaczenia_art113"' in strona.text
    # Trzy formularze z polem wyłączeń (dodaj, zaplanuj, popraw) i każdy wiąże je ze zwolnieniem.
    assert strona.text.count('data-przy-statusie="zwolniony"') == 3
    assert "<code>uslugi_prawnicze</code>" in strona.text


def test_zla_data_widoku_to_400(klient, konto, csrf_sesji):
    assert klient.get("/profile-podatkowe", params={"na_dzien": "jutro"}).status_code == 400

def test_kod_urzedu_jest_lista_z_wykazu_na_obu_formularzach(klient, konto, csrf_sesji):
    """Kod urzędu wybiera się z listy (wykaz XSD), nie wpisuje: oba
    formularze („+ Dodaj profil" i „Zaplanuj zmianę") mają select z opcją
    pustą wymuszoną `required` — odmowa braku wyboru leży po stronie usługi
    („Uzupełnij"), a przeglądarka łapie ją wcześniej."""
    strona = klient.get("/profile-podatkowe")
    assert strona.status_code == 200
    for prefiks in ("dodaj", "zaplanuj"):
        assert f'<select id="{prefiks}-kod_urzedu_skarbowego"' in strona.text
    assert 'value="" required' in strona.text
    assert ">— wybierz urząd —</option>" in strona.text
    assert ">0202 — URZĄD SKARBOWY W BOLESŁAWCU</option>" in strona.text


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_ekran_tylko_na_torze_kpir(klient, konto, csrf_sesji, forma_prawna):
    strona = klient.get("/profile-podatkowe")
    if forma_prawna == "jdg":
        assert strona.status_code == 200
        assert 'href="/profile-podatkowe" aria-current="page"' in strona.text
    else:
        assert strona.status_code == 404
        assert klient.post("/profile-podatkowe/dodaj", data={"csrf": csrf_sesji, "token_operacji": TOKEN, **DANE}).status_code == 404


@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_zapisuje_okres_i_odmawia_krotkiego(klient, konto, csrf_sesji, ustawienia):
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2027-02-01", "do": "2027-03-31", "podstawa": "wniosek testowy"}
    odp = klient.post("/profile-podatkowe/zawieszenie", data=dane)
    assert odp.status_code == 200 and "Zapisano zawieszenie" in odp.text
    assert wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia") == [("2027-02-01", "2027-03-31")]
    krotki = {**dane, "token_operacji": operacje.nowy_token(), "od": "2027-04-01", "do": "2027-04-10"}
    odp = klient.post("/profile-podatkowe/zawieszenie", data=krotki)
    assert "30 dni" in odp.text
    assert len(wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia")) == 1


@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_bez_daty_konca_zapisuje_sie_jako_bezterminowe(klient, konto, csrf_sesji, ustawienia):
    """Art. 23 ust. 1 ustawy Prawo przedsiębiorców: zawieszenie na czas nieokreślony. Puste pole `do`
    to wiersz bez końca, a nie odmowa."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2027-02-01", "do": "", "podstawa": "wniosek testowy"}
    odp = klient.post("/profile-podatkowe/zawieszenie", data=dane)
    assert odp.status_code == 200 and "Zapisano zawieszenie" in odp.text
    assert wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia") == [("2027-02-01", None)]


@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_pelnego_lutego_przechodzi_a_krotszy_luty_odmawia(klient, konto, csrf_sesji, ustawienia):
    """Art. 23 ust. 3 ustawy Prawo przedsiębiorców: pełny luty (1.02 do 28.02, a w 2028 do 29.02)
    przechodzi, a 2.02 do 28.02 to 27 dni i odmawia z cytatem z art. 23 ust. 1."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2027-02-01", "do": "2027-02-28", "podstawa": "wniosek testowy"}
    odp = klient.post("/profile-podatkowe/zawieszenie", data=dane)
    assert odp.status_code == 200 and "Zapisano zawieszenie" in odp.text
    krotki = {**dane, "token_operacji": operacje.nowy_token(), "od": "2027-02-02"}
    odp = klient.post("/profile-podatkowe/zawieszenie", data=krotki)
    assert "trwa 27 dni" in odp.text and "niekrótszy jednak niż 30 dni" in odp.text
    assert wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia") == [("2027-02-01", "2027-02-28")]
    rok_przestepny = {**dane, "token_operacji": operacje.nowy_token(), "od": "2028-02-01", "do": "2028-02-29"}
    odp = klient.post("/profile-podatkowe/zawieszenie", data=rok_przestepny)
    assert odp.status_code == 200 and "Zapisano zawieszenie" in odp.text
    assert len(wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia")) == 2


@pokrywa_mutacje("usun_zawieszenie")
def test_usuniecie_zawieszenia_ze_strony_usuwa_okres_i_zostawia_wpis(klient, konto, csrf_sesji, ustawienia):
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2027-02-01", "do": "2027-03-31", "podstawa": "wniosek testowy"}
    assert klient.post("/profile-podatkowe/zawieszenie", data=dane).status_code == 200
    numer = wiersze(ustawienia, "SELECT id FROM okres_zawieszenia")[0][0]

    strona = klient.get("/profile-podatkowe")
    assert f"{numer}: od 2027-02-01 do 2027-03-31" in strona.text
    odp = klient.post(
        "/profile-podatkowe/zawieszenie/usun",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "zawieszenie_id": numer},
    )
    assert odp.status_code == 200 and f"Usunięto zawieszenie nr {numer}." in odp.text
    assert wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia") == []
    assert liczba_dziennika(ustawienia, "zawieszenie_usuniete") == 1


@pokrywa_mutacje("usun_zawieszenie")
def test_usuniecie_nieistniejacego_zawieszenia_ze_strony_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        "/profile-podatkowe/zawieszenie/usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "zawieszenie_id": 999},
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert "Nie ma okresu zawieszenia nr 999" in odp.text
    assert liczba_dziennika(ustawienia, "zawieszenie_usuniete") == 0
@pokrywa_mutacje("potwierdz_kurs_malego_podatnika")
def test_kurs_malego_podatnika_zleca_kolejke_a_worker_zapisuje_kurs(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Strona nie ma sieci: POST zleca zadanie `maly_podatnik_kurs`, a kurs zapisuje worker tą samą
    funkcją co CLI. Dowodem jest wiersz kursu i wpis dziennika po obsłudze kolejki, nie odpowiedź HTTP."""
    from decimal import Decimal

    from eliczydlo.kursy import nbp
    from eliczydlo.kursy.nbp import WynikKursu
    from eliczydlo.podatki.maly_podatnik import OPERACJA_KURS_MALEGO
    from eliczydlo.worker import petla

    def kurs_dnia(waluta, dzien, client=None):
        return WynikKursu(
            waluta="EUR",
            na_dzien=dzien,
            kurs=Decimal("4.3770"),
            tabela="193/A/NBP/2026",
            data_publikacji=dzien,
        )

    monkeypatch.setattr(nbp, "kurs_dnia", kurs_dnia)
    przed = liczba_dziennika(ustawienia, OPERACJA_KURS_MALEGO)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN + "k", "rok": "2027"}

    odp = klient.post("/profile-podatkowe/kurs", data=dane)

    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, parametry FROM kolejka_zadan")
    assert [(rodzaj, json.loads(parametry)) for rodzaj, parametry in zadania] == [
        ("maly_podatnik_kurs", {"rok": 2027})
    ]
    assert wiersze(ustawienia, "SELECT rok FROM maly_podatnik_kurs") == []

    # Ten sam token drugi raz to to samo zadanie, bez drugiego wiersza.
    assert klient.post("/profile-podatkowe/kurs", data=dane).status_code == 200
    assert len(wiersze(ustawienia, "SELECT id FROM kolejka_zadan")) == 1

    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa) is not None
    assert wiersze(ustawienia, "SELECT stan FROM kolejka_zadan") == [("zakonczone",)]
    assert wiersze(ustawienia, "SELECT kurs, tabela FROM maly_podatnik_kurs WHERE rok = 2027") == [
        ("4.3770", "193/A/NBP/2026")
    ]
    assert liczba_dziennika(ustawienia, OPERACJA_KURS_MALEGO) == przed + 1


@pokrywa_mutacje("potwierdz_zerowa_sprzedaz_vat")
def test_zerowa_sprzedaz_ze_strony_zapisuje_potwierdzenie_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    """Przycisk na stronie zapisuje zerową sprzedaż za rok bez sieci. Dowodem są wiersz i wpis dziennika."""
    przed = liczba_dziennika(ustawienia, "zerowa_sprzedaz_vat_potwierdzona")
    odp = klient.post(
        "/profile-podatkowe/zerowa-sprzedaz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "z", "rok": "2026"},
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT rok FROM zerowa_sprzedaz_vat") == [(2026,)]
    assert liczba_dziennika(ustawienia, "zerowa_sprzedaz_vat_potwierdzona") == przed + 1


@pokrywa_mutacje("potwierdz_zerowa_sprzedaz_vat")
def test_zerowa_sprzedaz_z_wpisem_sprzedazy_odmawia_bez_zapisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Raport kasy za 2026 r. (brutto 1230,00 zł) to wpis sprzedaży, więc zero za ten rok nie zostaje potwierdzone."""
    baza_ksiegowa.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2026-05', 'RO/2026/0001', '2026-05-31', '23', '1230.00', '1000.00', "
        "'230.00', '1000.00', '230.00')"
    )
    baza_ksiegowa.commit()
    odp = klient.post(
        "/profile-podatkowe/zerowa-sprzedaz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "o", "rok": "2026"},
    )
    assert "komunikat-blad" in odp.text
    assert "wpisy sprzedaży" in odp.text
    assert wiersze(ustawienia, "SELECT rok FROM zerowa_sprzedaz_vat") == []


@pokrywa_mutacje("cofnij_zerowa_sprzedaz_vat")
def test_cofnij_zerowa_sprzedaz_ze_strony_usuwa_wiersz_i_zostawia_wpis(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        "/profile-podatkowe/zerowa-sprzedaz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "z", "rok": "2026"},
    )
    przed = liczba_dziennika(ustawienia, "zerowa_sprzedaz_vat_cofnieta")
    odp = klient.post(
        "/profile-podatkowe/zerowa-sprzedaz/cofnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "c", "rok": "2026"},
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT rok FROM zerowa_sprzedaz_vat") == []
    assert liczba_dziennika(ustawienia, "zerowa_sprzedaz_vat_cofnieta") == przed + 1


def test_kurs_z_nieczytelnym_rokiem_to_400_i_nic_nie_jest_zlecane(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        "/profile-podatkowe/kurs",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "x", "rok": "dwa tysiące"},
    )
    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT id FROM kolejka_zadan") == []


def test_odczyt_podstawy_i_kursu_na_stronie(klient, konto, csrf_sesji, ustawienia):
    # Odczyty tych samych funkcji co CLI `maly-podatnik kurs pokaz` i `podatki zaliczka-uproszczona pokaz`.
    zapis = klient.post(
        "/profile-podatkowe/zaliczka-uproszczona",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "r",
            "rok": "2027",
            "dochod_r1": "120000,00",
            "dochod_r2": "",
        },
    )
    assert zapis.status_code == 200

    podstawa = klient.get("/profile-podatkowe/podstawa-odczyt", params={"rok": "2027"})
    assert podstawa.status_code == 200
    # Ręcznie: wpisane 120000,00 to zeznanie złożone w 2026 (za 2025), a zeznania złożonego w 2025 (za 2024) brak.
    assert (
        "Podstawa za 2027 r.: dochód z zeznania złożonego w 2026 r. (za 2025 r.) 120000.00 zł; dochód z zeznania złożonego w 2025 r. (za 2024 r.) brak wpisu." in podstawa.text
    )

    kurs = klient.get("/profile-podatkowe/kurs-odczyt", params={"rok": "2027"})
    assert kurs.status_code == 200
    assert "Nie ma potwierdzonego kursu euro za 2027 r." in kurs.text


def test_odczyt_kursu_i_podstawy_z_nieczytelnym_rokiem_to_400(klient, konto, csrf_sesji):
    assert klient.get("/profile-podatkowe/kurs-odczyt", params={"rok": "dwa"}).status_code == 400
    assert klient.get("/profile-podatkowe/podstawa-odczyt", params={"rok": "dwa"}).status_code == 400


def test_strona_profili_ma_cele_odmowy_dla_odczytow_kursu_i_podstawy(klient, konto, csrf_sesji):
    """Pusty albo zły rok daje 400 z fragmentem powodu. Fragment wstawia do celu `ui.js`,
    bo htmx domyślnie nie podmienia odpowiedzi 4xx."""
    tekst = klient.get("/profile-podatkowe").text

    assert 'id="wynik-kurs-odczyt" aria-live="polite"' in tekst
    assert 'id="wynik-podstawa-odczyt" aria-live="polite"' in tekst


@pokrywa_mutacje("zapisz_podstawe_zaliczek_uproszczonych")
def test_podstawa_uproszczona_zapisuje_dochod_i_odmawia_nieczytelnej_kwoty(
    klient, konto, csrf_sesji, ustawienia
):
    odp = klient.post(
        "/profile-podatkowe/zaliczka-uproszczona",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "u",
            "rok": "2027",
            "dochod_r1": "120000,00",
            "dochod_r2": "",
        },
    )
    assert odp.status_code == 200
    assert "Zapisano podstawę zaliczek uproszczonych za 2027" in odp.text

    odp_zla = klient.post(
        "/profile-podatkowe/zaliczka-uproszczona",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "v",
            "rok": "2027",
            "dochod_r1": "sto tysięcy",
            "dochod_r2": "",
        },
    )
    assert odp_zla.status_code == 200
    assert "Zapisano podstawę" not in odp_zla.text
    # Skutek w bazie: wiersz za 2027 ma dochód z pierwszej kwoty, a nieczytelna kwota go nie nadpisuje.
    wiersz = wiersze(
        ustawienia,
        "SELECT dochod_r1, dochod_r2 FROM zaliczka_uproszczona_podstawa WHERE rok_podatkowy = 2027",
    )
    assert [(Decimal(str(r1)), r2) for r1, r2 in wiersz] == [(Decimal("120000.00"), None)]


@pokrywa_mutacje("zapisz_przychod_roku_malego_podatnika")
def test_przychod_malego_ze_strony_zapisuje_kwote_i_odmawia_pustej(klient, konto, csrf_sesji, ustawienia):
    # Strona ma formularz z polem przychodu za rok poprzedni; ta sama funkcja co okno i CLI.
    assert 'id="wynik-przychod" aria-live="polite"' in klient.get("/profile-podatkowe").text

    odp = klient.post(
        "/profile-podatkowe/przychod-malego",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "p", "rok": "2025", "kwota": "5000000,00"},
    )
    assert odp.status_code == 200
    assert "Zapisano przychód za 2025 r. dla małego podatnika" in odp.text

    odp_pusta = klient.post(
        "/profile-podatkowe/przychod-malego",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "q", "rok": "2025", "kwota": ""},
    )
    assert "Zapisano przychód" not in odp_pusta.text
    # Skutek w bazie: jeden wiersz za 2025 z kwotą pierwszego zapisu; pusta kwota niczego nie nadpisuje.
    assert wiersze(ustawienia, "SELECT rok, kwota FROM maly_podatnik_przychod") == [(2025, "5000000.00")]


def test_przychod_odczyt_ze_strony_pokazuje_kwote_i_zrodlo(klient, konto, csrf_sesji, ustawienia):
    # Odczyt przychodu do limitu: ta sama funkcja co okno i CLI, czyli kwota, jej źródło i obie wartości.
    assert 'id="wynik-przychod-odczyt" aria-live="polite"' in klient.get("/profile-podatkowe").text
    assert "Nie ma przychodu za 2025 r." in klient.get("/profile-podatkowe/przychod-odczyt", params={"rok": "2025"}).text

    klient.post(
        "/profile-podatkowe/przychod-malego",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "r", "rok": "2025", "kwota": "5000000,00"},
    )
    odp = klient.get("/profile-podatkowe/przychod-odczyt", params={"rok": "2025"})
    assert odp.status_code == 200
    assert "5000000,00 zł, pochodzi z wpisu ręcznego" in odp.text
    assert klient.get("/profile-podatkowe/przychod-odczyt", params={"rok": "dwa"}).status_code == 400


@pokrywa_mutacje("ustaw_przychody_kasowe_zawieszenia")
def test_metoda_kasowa_okresu_ze_strony_zapisuje_odpowiedz_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    """Art. 81 ust. 2zd pkt 1 ustawy o świadczeniach: odpowiedź o metodzie kasowej (art. 14c PIT) zapisuje się
    w okresie zawieszenia i trafia do dziennika z poprzednią wartością (brak odpowiedzi)."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2027-02-01", "do": "2027-03-31", "podstawa": "wniosek testowy"}
    assert klient.post("/profile-podatkowe/zawieszenie", data=dane).status_code == 200
    numer = wiersze(ustawienia, "SELECT id FROM okres_zawieszenia")[0][0]
    assert wiersze(ustawienia, "SELECT przychody_kasowe FROM okres_zawieszenia") == [(None,)]

    odp = klient.post(
        "/profile-podatkowe/zawieszenie/kasowe",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "zawieszenie_id": numer,
            "przychody_kasowe": "tak",
        },
    )
    assert odp.status_code == 200 and f"nr {numer}: tak." in odp.text
    assert wiersze(ustawienia, "SELECT przychody_kasowe FROM okres_zawieszenia") == [(1,)]
    assert liczba_dziennika(ustawienia, "zawieszenie_przychody_kasowe") == 1


@pokrywa_mutacje("ustaw_przychody_kasowe_zawieszenia")
def test_metoda_kasowa_nieistniejacego_okresu_ze_strony_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        "/profile-podatkowe/zawieszenie/kasowe",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "zawieszenie_id": 999,
            "przychody_kasowe": "nie",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert "Nie ma okresu zawieszenia nr 999" in odp.text
    assert liczba_dziennika(ustawienia, "zawieszenie_przychody_kasowe") == 0


def _formularz_powiazania_kontrahenta(klient):
    """Token i opcje podmiotu powiązanego z HTML strony, nie z listy zapisanej w teście: wartości
    wybierane przez użytkownika muszą być tymi, które strona faktycznie oferuje."""
    strona = klient.get("/profile-podatkowe").text
    akcja = "/profile-podatkowe/kontrahent-powiazany"
    poczatek = strona.index(f'action="{akcja}"')
    forma = strona[poczatek : strona.index("</form>", poczatek)]
    opcje = [wartosc for wartosc in re.findall(r'<option value="([^"]*)"', forma) if wartosc]
    return token_formularza(strona, akcja), opcje


@pokrywa_mutacje("ustaw_podmiot_powiazany_kontrahenta")
def test_podmiot_powiazany_kontrahenta_ze_strony_zapisuje_odpowiedz_i_dziennik(
    klient, konto, csrf_sesji, ustawienia
):
    """Art. 23m ust. 1 pkt 4 PIT: odpowiedź o powiązaniu kontrahenta trafia do tabeli pod kodem
    kraju i NIP jak w KPiR i do dziennika. Powtórka tym samym tokenem nie dubluje zapisu."""
    token, opcje = _formularz_powiazania_kontrahenta(klient)
    assert "tak" in opcje and "nie" in opcje
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": token,
        "identyfikator": "pl1234567890",
        "podmiot_powiazany": "tak",
    }
    odp = klient.post("/profile-podatkowe/kontrahent-powiazany", data=dane)
    assert odp.status_code == 200 and "Zapisano odpowiedź o powiązaniu kontrahenta PL1234567890: tak." in odp.text
    assert odp.text.count("Zapisano odpowiedź o powiązaniu") == 1
    assert wiersze(ustawienia, "SELECT identyfikator, podmiot_powiazany FROM kontrahent_powiazany") == [
        ("PL1234567890", 1)
    ]
    assert liczba_dziennika(ustawienia, "kontrahent_podmiot_powiazany") == 1


@pytest.mark.parametrize(
    ("podmiot_powiazany", "komunikat"),
    [("", "Uzupełnij: podmiot powiązany."), ("moze", "Odpowiedz tak albo nie")],
)
def test_podmiot_powiazany_bez_tak_albo_nie_to_odmowa(
    klient, konto, csrf_sesji, ustawienia, podmiot_powiazany, komunikat
):
    token, _ = _formularz_powiazania_kontrahenta(klient)
    odp = klient.post(
        "/profile-podatkowe/kontrahent-powiazany",
        data={
            "csrf": csrf_sesji,
            "token_operacji": token,
            "identyfikator": "PL1234567890",
            "podmiot_powiazany": podmiot_powiazany,
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert komunikat in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM kontrahent_powiazany") == [(0,)]


def _wpis_kpir_w_bazie(ustawienia, data: str, kwota: str) -> int:
    """Wpis KPiR wpisany wprost w bazie strony, bo strona profili nie księguje KPiR."""
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        kursor = conn.execute(
            "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ,"
            " kol11_razem_przychod, kol16_razem_wydatki)"
            " VALUES (?, 1, ?, ?, 'Wpis testowy', 'faktura_zakupu', ?, '0')",
            (int(data[:4]), data[:7], data, kwota),
        )
        conn.commit()
        return kursor.lastrowid
    finally:
        conn.close()


@pokrywa_mutacje("ustaw_wpis_kasowy_zawieszenia")
def test_wpis_kasowy_ze_strony_zapisuje_odpowiedz_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    """Korekta albo faktura zaliczkowa w okresie zawieszenia: odpowiedź o metodzie kasowej wpisu trafia do bazy i do
    dziennika, a strona pokazuje zdanie z usługi, to samo co CLI. Ręcznie: wpis z 10.02.2027 w zawieszeniu 1.02–31.03.2027."""
    dane_zawieszenia = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "od": "2027-02-01",
        "do": "2027-03-31",
        "podstawa": "wniosek testowy",
    }
    assert klient.post("/profile-podatkowe/zawieszenie", data=dane_zawieszenia).status_code == 200
    wpis = _wpis_kpir_w_bazie(ustawienia, "2027-02-10", "-500")
    token = token_formularza(klient.get("/profile-podatkowe").text, "/profile-podatkowe/wpis-kasowy")

    odp = klient.post(
        "/profile-podatkowe/wpis-kasowy",
        data={"csrf": csrf_sesji, "token_operacji": token, "kpir_wpis_id": str(wpis), "kasowy": "tak"},
    )
    assert odp.status_code == 200 and f"Zapisano metodę kasową wpisu KPiR nr {wpis}: tak." in odp.text
    assert wiersze(ustawienia, "SELECT kpir_wpis_id, kasowy FROM zawieszenie_wpis_kasowy") == [(wpis, 1)]
    assert liczba_dziennika(ustawienia, "zawieszenie_wpis_kasowy") == 1


@pokrywa_mutacje("ustaw_wpis_kasowy_zawieszenia")
def test_wpis_kasowy_bez_wpisu_ze_strony_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    token = token_formularza(klient.get("/profile-podatkowe").text, "/profile-podatkowe/wpis-kasowy")
    odp = klient.post(
        "/profile-podatkowe/wpis-kasowy",
        data={"csrf": csrf_sesji, "token_operacji": token, "kpir_wpis_id": "999", "kasowy": "nie"},
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert "Nie ma wpisu KPiR nr 999." in odp.text
    assert liczba_dziennika(ustawienia, "zawieszenie_wpis_kasowy") == 0


_POSTEPOWANIE = {
    "rodzaj": "kontrola",
    "organ": "Urząd Skarbowy testowy",
    "podatek": "VAT",
    "okres_od": "2026-09",
    "okres_do": "2026-09",
    "data_wszczecia": "2027-03-01",
}


@pokrywa_mutacje("zapisz_postepowanie_podatkowe")
def test_kontrola_ze_strony_zapisuje_wiersz_slad_i_pokazuje_ja_na_stronie(klient, konto, csrf_sesji, ustawienia):
    """Art. 81b § 1 pkt 1 Ordynacji: wpis kontroli zostaje w tabeli i w dzienniku, a strona go pokazuje."""
    odp = klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE},
    )
    assert odp.status_code == 200 and "Zapisano kontrolę albo postępowanie nr 1." in odp.text
    assert wiersze(
        ustawienia,
        "SELECT rodzaj, podatek, okres_od, okres_do, data_wszczecia FROM postepowanie_podatkowe",
    ) == [("kontrola", "VAT", "2026-09", "2026-09", "2027-03-01")]
    assert liczba_dziennika(ustawienia, "postepowanie_dodane") == 1
    assert "Urząd Skarbowy testowy" in klient.get("/postepowania-podatkowe").text


@pokrywa_mutacje("zapisz_postepowanie_podatkowe")
def test_postepowanie_z_zlym_formatem_daty_odmawia_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    dane = {**_POSTEPOWANIE, "data_wszczecia": "1.03.2027"}
    odp = klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), **dane},
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM postepowanie_podatkowe") == [(0,)]


@pokrywa_mutacje("zakoncz_postepowanie_podatkowe")
def test_zakonczenie_ze_strony_zapisuje_date_i_slad(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE},
    )
    odp = klient.post(
        "/postepowania-podatkowe/zakoncz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "wpis_id": "1",
            "data_zakonczenia": "2027-04-30",
            "decyzja": "nie",
        },
    )
    assert odp.status_code == 200 and "Zakończono wpis nr 1 z dnia 2027-04-30." in odp.text
    assert wiersze(ustawienia, "SELECT data_zakonczenia, decyzja FROM postepowanie_podatkowe") == [("2027-04-30", 0)]
    assert liczba_dziennika(ustawienia, "postepowanie_zakonczone") == 1


@pokrywa_mutacje("anuluj_zakonczenie_postepowania")
def test_anulowanie_zakonczenia_ze_strony_cofa_date_i_zapisuje_slad(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE, "rodzaj": "postepowanie"},
    )
    klient.post(
        "/postepowania-podatkowe/zakoncz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "wpis_id": "1",
            "data_zakonczenia": "2027-04-30",
            "decyzja": "tak",
        },
    )
    odp = klient.post(
        "/postepowania-podatkowe/anuluj-zakonczenie",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "wpis_id": "1",
            "powod": "zaznaczona decyzja, a postępowanie umorzono",
        },
    )
    assert odp.status_code == 200 and "Anulowano zakończenie wpisu nr 1. Wpis znów trwa." in odp.text
    assert wiersze(ustawienia, "SELECT data_zakonczenia, decyzja FROM postepowanie_podatkowe") == [(None, 0)]
    assert liczba_dziennika(ustawienia, "postepowanie_zakonczenie_anulowane") == 1


@pokrywa_mutacje("zakoncz_postepowanie_podatkowe")
def test_zakonczenie_bez_odpowiedzi_o_decyzji_odmawia_bez_zmiany(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE},
    )
    odp = klient.post(
        "/postepowania-podatkowe/zakoncz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "wpis_id": "1",
            "data_zakonczenia": "2027-04-30",
            "decyzja": "",
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert "Uzupełnij: decyzja." in odp.text
    assert wiersze(ustawienia, "SELECT data_zakonczenia FROM postepowanie_podatkowe") == [(None,)]


def test_zawieszenie_najkrotsze_dni_na_stronie_z_rejestru(klient, konto, csrf_sesji, monkeypatch):
    from dataclasses import replace
    from decimal import Decimal

    from eliczydlo.podatki import rejestr_regul

    nowe = tuple(
        replace(r, wartosc=Decimal("45")) if r.klucz == rejestr_regul.ZAWIESZENIE_MINIMALNY_OKRES_DNI else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)

    strona = klient.get("/profile-podatkowe")

    assert "najkrótsze 45 dni (albo cały luty" in strona.text


@pokrywa_mutacje("zapisz_doreczenie_postepowania")
def test_doreczenie_119g_ze_strony_zapisuje_date_i_slad(klient, konto, csrf_sesji, ustawienia):
    """Art. 81b § 1a: data doręczenia zawiadomienia z art. 200 § 3 zapisuje się na stronie i w dzienniku."""
    klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE, "rodzaj": "postepowanie_119g"},
    )
    odp = klient.post(
        "/postepowania-podatkowe/doreczenie",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "wpis_id": "1",
            "data_doreczenia": "2027-03-10",
        },
    )
    assert odp.status_code == 200
    assert "Zapisano doręczenie zawiadomienia dla wpisu nr 1 z dnia 2027-03-10." in odp.text
    assert wiersze(ustawienia, "SELECT data_doreczenia_zawiadomienia FROM postepowanie_podatkowe") == [("2027-03-10",)]
    assert liczba_dziennika(ustawienia, "postepowanie_doreczenie") == 1


def test_formularz_doreczenia_pokazuje_sie_tylko_dla_119g_bez_daty(klient, konto, csrf_sesji, ustawienia):
    etykieta = "Wpis z art. 119g bez daty doręczenia"
    klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE},
    )
    assert etykieta not in klient.get("/postepowania-podatkowe").text
    klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), **_POSTEPOWANIE, "rodzaj": "postepowanie_119g"},
    )
    strona = klient.get("/postepowania-podatkowe").text
    assert etykieta in strona


@pokrywa_mutacje("zapisz_doreczenie_postepowania")
def test_doreczenie_z_zlym_formatem_daty_odmawia_bez_zapisu(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE, "rodzaj": "postepowanie_119g"},
    )
    odp = klient.post(
        "/postepowania-podatkowe/doreczenie",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "wpis_id": "1", "data_doreczenia": "10.03.2027"},
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT data_doreczenia_zawiadomienia FROM postepowanie_podatkowe") == [(None,)]


@pokrywa_mutacje("zapisz_zawieszenie")
def test_strona_profili_przyjmuje_urlop_pracownika_w_zawieszeniu(klient, csrf_sesji, ustawienia, monkeypatch):
    """Drugi formularz zawieszenia na stronie profili ma pole „Urlopy pracowników”, jak okno Skrzynki i CLI.
    Pracownica na urlopie wychowawczym (art. 22 ust. 2 Prawa przedsiębiorców) nie blokuje zawieszenia JDG.
    Bez pola ta sama wartość kończyła się odmową z numerem umowy. Umowa z kartoteki to fikcyjna."""
    from datetime import date
    from types import SimpleNamespace

    from eliczydlo.place import kartoteka as place_kartoteka

    umowa = SimpleNamespace(
        id=1,
        imie="Anna",
        nazwisko="Testowa",
        rodzaj="umowa_o_prace",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
    )
    monkeypatch.setattr(place_kartoteka, "lista_umow", lambda _conn: [umowa])
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "od": "2027-02-01",
        "do": "2027-03-31",
        "podstawa": "wniosek testowy",
        "urlopy": "1=wychowawczy",
    }
    odp = klient.post("/profile-podatkowe/zawieszenie", data=dane)
    assert odp.status_code == 200 and "Zapisano zawieszenie" in odp.text
    assert wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia") == [("2027-02-01", "2027-03-31")]


@pokrywa_mutacje("zapisz_zawieszenie")
def test_strona_profili_bez_urlopu_pracownika_odmawia_z_numerem_umowy(klient, csrf_sesji, ustawienia, monkeypatch):
    from datetime import date
    from types import SimpleNamespace

    from eliczydlo.place import kartoteka as place_kartoteka

    umowa = SimpleNamespace(
        id=1,
        imie="Anna",
        nazwisko="Testowa",
        rodzaj="umowa_o_prace",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
    )
    monkeypatch.setattr(place_kartoteka, "lista_umow", lambda _conn: [umowa])
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "od": "2027-02-01",
        "do": "2027-03-31",
        "podstawa": "wniosek testowy",
    }
    odp = klient.post("/profile-podatkowe/zawieszenie", data=dane)
    assert "nr 1 Anna Testowa" in odp.text
    assert wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia") == []


@pokrywa_mutacje("wznow_zawieszenie")
def test_strona_profili_wznawia_zawieszenie_dniem_przed_wznowieniem(klient, csrf_sesji, ustawienia):
    """„Wznów wybrany okres” na stronie profili woła tę samą usługę co CLI `podatki zawieszenie wznow`. Okres
    1.02-30.06.2027 wznowiony 1.04.2027 kończy się 31.03.2027 (59 dni, ponad minimum 30). Odpowiedź o odmowie
    z tej samej usługi zostaje w komunikacie, a tu jej nie ma, więc wiersz ma nowy koniec."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2027-02-01", "do": "2027-06-30", "podstawa": "wniosek testowy"}
    assert klient.post("/profile-podatkowe/zawieszenie", data=dane).status_code == 200
    numer = wiersze(ustawienia, "SELECT id FROM okres_zawieszenia")[0][0]
    odp = klient.post(
        "/profile-podatkowe/zawieszenie/wznow",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "zawieszenie_id": str(numer),
            "data_wznowienia": "2027-04-01",
        },
    )
    assert odp.status_code == 200 and "Wznowiono działalność" in odp.text
    assert wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia") == [("2027-02-01", "2027-03-31")]


@pokrywa_mutacje("wznow_zawieszenie")
def test_odmowa_wznowienia_zwalnia_token_do_poprawionej_daty(klient, csrf_sesji, ustawienia):
    """Wznowienie 10.02.2027 skróciłoby zawieszenie od 1.02.2027 do 9 dni (minimum 30), więc jest odmową bez zmiany.
    Poprawiona data z tym samym tokenem zapisuje koniec, a nie oddaje starej odmowy."""
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2027-02-01", "do": "2027-06-30", "podstawa": "wniosek testowy"}
    assert klient.post("/profile-podatkowe/zawieszenie", data=dane).status_code == 200
    numer = wiersze(ustawienia, "SELECT id FROM okres_zawieszenia")[0][0]
    dane = {"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), "zawieszenie_id": str(numer)}

    odp = klient.post("/profile-podatkowe/zawieszenie/wznow", data={**dane, "data_wznowienia": "2027-02-10"})
    assert "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia") == [("2027-02-01", "2027-06-30")]

    odp = klient.post("/profile-podatkowe/zawieszenie/wznow", data={**dane, "data_wznowienia": "2027-04-01"})
    assert "Wznowiono działalność" in odp.text
    assert wiersze(ustawienia, "SELECT od, do FROM okres_zawieszenia") == [("2027-02-01", "2027-03-31")]


@pokrywa_mutacje("zapisz_profil_podatkowy")
def test_odmowa_dodania_zwalnia_token_do_poprawionego_zapisu(klient, konto, csrf_sesji, ustawienia):
    """Zwolniony bez odpowiedzi o art. 113 ust. 13 jest odmową bez zapisu, więc token wraca do użycia:
    poprawiony formularz z tym samym tokenem zapisuje profil. Przed poprawką ten sam token dawał tę
    samą odmowę ("nic nie zapisano drugi raz"), a dane się nie zapisywały."""
    odp = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", status_vat="zwolniony")
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, PROFILE) == []

    odp = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", status_vat="niezarejestrowany")
    assert "Zapisano profil podatkowy" in odp.text
    assert wiersze(ustawienia, PROFILE) == [("2026-01-01", None, "liniowy")]


@pokrywa_mutacje("zapisz_profil_podatkowy")
def test_sukces_dodania_przeladowuje_strone(klient, konto, csrf_sesji, ustawienia):
    """Po udanym zapisie strona się przeładowuje (HX-Refresh). Kolejne wysłanie z innymi danymi tym samym
    tokenem jest nowym zapisem (skrót danych w kluczu operacji)."""
    # Nazwa z wykazu dla kodu 0202. Inna nazwa daje ostrzeżenie z zapisu, a ostrzeżenie wyłącza HX-Refresh.
    odp = _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", nazwa_urzedu="URZĄD SKARBOWY W BOLESŁAWCU")
    assert odp.status_code == 200 and odp.headers.get("HX-Refresh") == "true"
    assert wiersze(ustawienia, PROFILE) == [("2026-01-01", None, "liniowy")]


def test_wybor_profilu_do_metody_kasowej_nie_zaznacza_najnowszego(klient, konto, csrf_sesji, ustawienia):
    """Siedem profili to lista na select, nie na przełączniki. Bez pustej opcji przeglądarka
    wybierze pierwszy wiersz, czyli najnowszy (może przyszły) profil. Pusta opcja zostaje zaznaczona
    w formularzu metody kasowej, w formularzu historii i w formularzu korekty."""
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj")
    for dzien in ("2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01", "2026-07-01"):
        odp = _post(
            klient, csrf_sesji, "/profile-podatkowe/zaplanuj", token=operacje.nowy_token(),
            obowiazuje_od=dzien,
        )
        assert "Zaplanowano zmianę profilu" in odp.text
    strona = klient.get("/profile-podatkowe").text
    # Każdy z trzech formularzy z listą profili ma własną pustą opcję. Sprawdzamy je osobno, bo liczba
    # na całej stronie rośnie wraz z każdym nowym formularzem z listą profili.
    for akcja in ("/profile-podatkowe/historia", "/profile-podatkowe/popraw", "/profile-podatkowe/metoda-kasowa"):
        formularz = re.search(rf'<form[^>]*action="{re.escape(akcja)}"[^>]*>(.*?)</form>', strona, re.S)
        assert formularz is not None, akcja
        assert formularz.group(1).count('value="" selected>— wybierz profil —</option>') == 1, akcja


@pokrywa_mutacje("popraw_profil_podatkowy")
def test_popraw_zmienia_profil_w_miejscu_i_zapisuje_dziennik(klient, konto, csrf_sesji, ustawienia):
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj")
    (pid,) = wiersze(ustawienia, "SELECT id FROM profil_podatkowy")[0]
    odp = _post(
        klient,
        csrf_sesji,
        "/profile-podatkowe/popraw",
        token=TOKEN + "p",
        profil_id=str(pid),
        forma_opodatkowania="skala",
    )
    assert odp.status_code == 200 and "Poprawiono profil nr" in odp.text
    # Jeden wiersz, ten sam okres (od 2026-01-01, otwarty), zmieniona tylko forma.
    assert wiersze(ustawienia, PROFILE) == [("2026-01-01", None, "skala")]
    assert liczba_dziennika(ustawienia, "profil_podatkowy_poprawiony") == 1


@pokrywa_mutacje("popraw_profil_podatkowy")
def test_popraw_ze_strony_zapisuje_wczesniejsza_dzialalnosc_i_pokazuje_ja(klient, konto, csrf_sesji, ustawienia):
    """Korekta ze strony wpisuje odpowiedź o wcześniejszej działalności, a wybór profilu ją pokazuje.
    Zapisany profil ma NULL, więc etykieta mówi „nie podano”; puste pole w korekcie zostawia już zapisaną odpowiedź."""
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", czestotliwosc_jpk="kwartalna", metoda_kasowa="nie")
    (pid,) = wiersze(ustawienia, "SELECT id FROM profil_podatkowy")[0]
    assert "wcześniejsza działalność: nie podano" in klient.get("/profile-podatkowe").text

    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/popraw", token=operacje.nowy_token(),
        profil_id=str(pid), status_vat="czynny", czestotliwosc_jpk="kwartalna", wczesniejsza_dzialalnosc="nie",
    )
    assert "Poprawiono profil nr" in odp.text
    assert wiersze(ustawienia, "SELECT wczesniejsza_dzialalnosc FROM profil_podatkowy") == [(0,)]
    strona = klient.get("/profile-podatkowe").text
    assert "wcześniejsza działalność: nie" in strona
    assert "wcześniejsza działalność: nie podano" not in strona

    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/popraw", token=operacje.nowy_token(),
        profil_id=str(pid), status_vat="czynny", czestotliwosc_jpk="kwartalna", wczesniejsza_dzialalnosc="",
    )
    assert "Poprawiono profil nr" in odp.text
    assert wiersze(ustawienia, "SELECT wczesniejsza_dzialalnosc FROM profil_podatkowy") == [(0,)]
    strona = klient.get("/profile-podatkowe").text
    assert "wcześniejsza działalność: nie podano" not in strona


def test_strona_pyta_o_wczesniejsza_dzialalnosc_w_jednym_brzmieniu(klient, konto, csrf_sesji):
    strona = klient.get("/profile-podatkowe").text
    assert (
        "Czy w roku rozpoczęcia działalności albo w dwóch latach przed nim podatnik prowadził inną, "
        "wcześniejszą niż rozpoczynana, działalność gospodarczą samodzielnie albo jako wspólnik spółki "
        "niebędącej osobą prawną, także małżonek, jeżeli istniała wspólność majątkowa (art. 22k ust. 11 ustawy o PIT)"
    ) in strona


def test_daty_o_skutku_prawnym_sa_puste_i_wymagane(klient, konto, csrf_sesji, ustawienia):
    """Data doręczenia, wszczęcia i zakończenia, początek zawieszenia i początek profilu startują puste.
    Wstępnie wpisany dzisiejszy dzień liczyłby 14-dniowy termin korekty od dziś, a nie od doręczenia."""
    klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE, "rodzaj": "postepowanie_119g"},
    )
    strony = klient.get("/profile-podatkowe").text + klient.get("/postepowania-podatkowe").text
    # Tylko formularze POST: pole „Widok na dzień” jest w filtrze GET i ma wpisaną dzisiejszą datę z zapytania.
    formularze = re.findall(r'<form method="post".*?</form>', strony, re.S)
    daty = [
        tag
        for formularz in formularze
        for tag in re.findall(r'<input type="date"[^>]*>', formularz)
        if 'name="do"' not in tag
    ]
    assert {re.search(r'name="(\w+)"', tag).group(1) for tag in daty} == {
        "obowiazuje_od", "od", "data_wszczecia", "data_zakonczenia", "data_doreczenia",
    }
    assert all('value=""' in tag and " required" in tag for tag in daty)


def test_konflikt_tokenu_kursu_daje_nowy_token_i_poprawione_wyslanie_zleca(klient, konto, csrf_sesji, ustawienia):
    """Ten sam token z innym rokiem to konflikt kolejki (409). Odpowiedź niesie nowy token (hx-swap-oob), więc
    poprawione wysłanie zleca drugie zadanie. Przed poprawką formularz został z tym samym tokenem i każde
    kolejne wysłanie wracało ten sam konflikt."""
    token = TOKEN + "k"
    odp = klient.post("/profile-podatkowe/kurs", data={"csrf": csrf_sesji, "token_operacji": token, "rok": "2027"})
    assert odp.status_code == 200
    odp = klient.post("/profile-podatkowe/kurs", data={"csrf": csrf_sesji, "token_operacji": token, "rok": "2026"})
    assert odp.status_code == 409
    nowy = re.search(r'id="tok-wynik-kurs" name="token_operacji" value="([^"]+)" hx-swap-oob', odp.text)
    assert nowy is not None and nowy.group(1) != token

    odp = klient.post(
        "/profile-podatkowe/kurs", data={"csrf": csrf_sesji, "token_operacji": nowy.group(1), "rok": "2026"}
    )
    assert odp.status_code == 200
    assert [json.loads(p) for (p,) in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan ORDER BY id")] == [
        {"rok": 2027}, {"rok": 2026},
    ]


def test_ostrzezenie_z_dodania_nie_przeladowuje_strony_i_zostaje_na_ekranie(klient, konto, csrf_sesji, ustawienia):
    """Ostrzeżenie z zapisu (nazwa urzędu niezgodna z wykazem) idzie w odpowiedzi i zostaje na ekranie.
    `HX-Refresh` przprzeładowałby stronę, zanim ktokolwiek je przeczyta, więc go nie ma. Formularz zostaje przy
    tym samym tokenie, a link „Odśwież widok” zostaje."""
    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/dodaj", obowiazuje_od="2026-09-01", nazwa_urzedu="Nie ten urząd"
    )
    assert odp.status_code == 200 and "Zapisano profil podatkowy" in odp.text
    assert "jest w wykazie jako" in odp.text
    assert odp.headers.get("HX-Refresh") is None
    assert 'name="token_operacji"' not in odp.text
    assert "Odśwież widok" in odp.text


def test_ostrzezenie_z_zaplanowania_nie_przeladowuje_strony(klient, konto, csrf_sesji, ustawienia):
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj")
    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/zaplanuj", token=operacje.nowy_token(),
        obowiazuje_od="2026-09-01", nazwa_urzedu="Nie ten urząd",
    )
    assert "Zaplanowano zmianę profilu" in odp.text and "jest w wykazie jako" in odp.text
    assert odp.headers.get("HX-Refresh") is None


@pokrywa_mutacje("popraw_profil_podatkowy")
def test_ostrzezenie_z_poprawienia_nie_przeladowuje_strony(klient, konto, csrf_sesji, ustawienia):
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", obowiazuje_od="2026-09-01")
    (pid,) = wiersze(ustawienia, "SELECT id FROM profil_podatkowy")[0]
    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/popraw", token=operacje.nowy_token(),
        profil_id=str(pid), forma_opodatkowania="skala", nazwa_urzedu="Nie ten urząd",
    )
    assert "Poprawiono profil nr" in odp.text and "jest w wykazie jako" in odp.text
    assert odp.headers.get("HX-Refresh") is None


@pokrywa_mutacje("popraw_profil_podatkowy")
def test_popraw_na_inny_sposob_niz_sasiad_pokazuje_ostrzezenie_i_znika_po_poprawieniu_drugiego(klient, konto, csrf_sesji, ustawienia):
    """Dwa profile roku 2026 na „uproszczone”: korekta drugiego na miesięczne przechodzi z ostrzeżeniem, które nazywa
    pierwszy profil, a korekta pierwszego już nie ma ostrzeżenia. Przed poprawką korekta drugiego była odmową."""
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", zaliczki_sposob="uproszczone")
    _post(
        klient, csrf_sesji, "/profile-podatkowe/zaplanuj", token=operacje.nowy_token(),
        obowiazuje_od="2026-07-01", zaliczki_sposob="uproszczone",
    )
    pierwszy, drugi = [r[0] for r in wiersze(ustawienia, "SELECT id FROM profil_podatkowy ORDER BY obowiazuje_od")]

    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/popraw", token=operacje.nowy_token(),
        profil_id=str(drugi), zaliczki_sposob="miesieczne",
    )
    assert "Poprawiono profil nr" in odp.text
    assert "profil nr 1 od 2026-01-01 do 2026-06-30" in odp.text
    assert "program odmówi zaliczek i PIT-36L za ten rok" in odp.text

    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/popraw", token=operacje.nowy_token(),
        profil_id=str(pierwszy), zaliczki_sposob="miesieczne",
    )
    assert "Poprawiono profil nr" in odp.text
    assert "program odmówi" not in odp.text


@pokrywa_mutacje("popraw_profil_podatkowy")
def test_popraw_ze_strony_pokazuje_zapisane_wartosci_i_czysci_nip_tylko_jawnie(klient, konto, csrf_sesji, ustawienia):
    """Na stronie wybór profilu pokazuje zapisane NIP i metodę kasową, pusta metoda w korekcie
    zostawia zapisaną odpowiedź, a NIP znika dopiero po zaznaczeniu „Wyczyść NIP urzędu”."""
    _post(
        klient, csrf_sesji, "/profile-podatkowe/dodaj", czestotliwosc_jpk="kwartalna",
        status_vat="niezarejestrowany", metoda_kasowa="", nip_urzedu="1234567890",
    )
    (pid,) = wiersze(ustawienia, "SELECT id FROM profil_podatkowy")[0]
    assert "NIP urzędu: 1234567890" in klient.get("/profile-podatkowe").text

    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/popraw", token=operacje.nowy_token(),
        profil_id=str(pid), status_vat="czynny", czestotliwosc_jpk="kwartalna", metoda_kasowa="tak",
    )
    assert "Poprawiono profil nr" in odp.text
    assert wiersze(ustawienia, "SELECT nip_urzedu, metoda_kasowa FROM profil_podatkowy") == [("1234567890", 1)]

    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/popraw", token=operacje.nowy_token(),
        profil_id=str(pid), status_vat="czynny", czestotliwosc_jpk="kwartalna", metoda_kasowa="", wyczysc_nip="tak",
    )
    assert "Poprawiono profil nr" in odp.text
    assert wiersze(ustawienia, "SELECT nip_urzedu, metoda_kasowa FROM profil_podatkowy") == [(None, 1)]


def test_strona_ma_wyczyszczenie_i_podstawe_w_zmianie_i_korekcie(klient, konto, csrf_sesji):
    """Wyczyszczenie NIP i odpowiedzi o wyłączeniach to jawne zaznaczenia w formularzu zmiany i w korekcie, a podstawa
    przejścia jest w obu. Formularz dodania ich nie ma, bo nie zmienia zapisanego profilu."""
    tekst = klient.get("/profile-podatkowe").text
    # Zmiana nie ma „brak odpowiedzi”: pusty wybór metody kasowej znaczy „bez zmian”, a nie miesięczny JPK.
    zmiana = tekst.split("Zaplanuj zmianę profilu</summary>")[1].split("</details>")[0]
    assert "brak odpowiedzi (miesięczny JPK)" not in zmiana
    assert tekst.count('name="wyczysc_nip"') == 2
    assert tekst.count('name="wyczysc_wylaczenia_art113"') == 2
    assert tekst.count("Podstawa przejścia (powrót z kwartalnych na miesięczne") == 2


@pokrywa_mutacje("zaplanuj_zmiane_profilu_podatkowego")
def test_zaplanuj_ze_strony_dziedziczy_nip_a_wyczyszczenie_idzie_flaga(klient, konto, csrf_sesji, ustawienia):
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj", nip_urzedu="1234567890")
    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/zaplanuj", token=operacje.nowy_token(), obowiazuje_od="2026-07-01",
    )
    assert "Zaplanowano zmianę profilu" in odp.text
    # Zdania o domkniętym profilu niesie wynik bez ostrzeżeń: strona ma je pokazać, a nie odświeżać widoku.
    assert "HX-Refresh" not in odp.headers
    assert "wcześniej okres od 2026-01-01 bez końca" in odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_od, nip_urzedu FROM profil_podatkowy ORDER BY obowiazuje_od") == [
        ("2026-01-01", "1234567890"), ("2026-07-01", "1234567890"),
    ]

    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/zaplanuj", token=operacje.nowy_token(),
        obowiazuje_od="2026-10-01", wyczysc_nip="tak",
    )
    assert "Zaplanowano zmianę profilu" in odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_od, nip_urzedu FROM profil_podatkowy ORDER BY obowiazuje_od") == [
        ("2026-01-01", "1234567890"), ("2026-07-01", "1234567890"), ("2026-10-01", None),
    ]


@pokrywa_mutacje("popraw_profil_podatkowy")
def test_popraw_powrotu_ze_strony_wymaga_podstawy_i_ja_przyjmuje(klient, konto, csrf_sesji, ustawienia):
    """Seria kwartalna od 1.07.2025 i profil od 1.01.2026: korekta na miesięczne bez podstawy odmawia (4 kwartały od
    1.07.2025), a z podstawą progu załącznika nr 15 zapisuje zmianę w miejscu."""
    _post(
        klient, csrf_sesji, "/profile-podatkowe/dodaj", obowiazuje_od="2025-07-01", status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa="nie",
    )
    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/zaplanuj", token=operacje.nowy_token(),
        obowiazuje_od="2026-01-01", status_vat="czynny", czestotliwosc_jpk="kwartalna", metoda_kasowa="nie",
    )
    assert "Zaplanowano zmianę profilu" in odp.text
    _, drugi = [r[0] for r in wiersze(ustawienia, "SELECT id FROM profil_podatkowy ORDER BY obowiazuje_od")]
    korekta = dict(profil_id=str(drugi), czestotliwosc_jpk="miesieczna", status_vat="czynny", metoda_kasowa="")
    zapytanie = "SELECT obowiazuje_od, czestotliwosc_jpk FROM profil_podatkowy ORDER BY obowiazuje_od"

    odp = _post(klient, csrf_sesji, "/profile-podatkowe/popraw", token=operacje.nowy_token(), **korekta)
    assert "komunikat-blad" in odp.text and "najwcześniej od 2026-07-01" in odp.text
    assert wiersze(ustawienia, zapytanie) == [("2025-07-01", "kwartalna"), ("2026-01-01", "kwartalna")]

    odp = _post(
        klient, csrf_sesji, "/profile-podatkowe/popraw", token=operacje.nowy_token(),
        podstawa_przejscia="prog_zal15", **korekta,
    )
    assert "Poprawiono profil nr" in odp.text
    assert wiersze(ustawienia, zapytanie) == [("2025-07-01", "kwartalna"), ("2026-01-01", "miesieczna")]


def test_formularz_dodania_profilu_ma_wplaty_ryczaltu_miesieczne_zaznaczone(klient, konto, csrf_sesji, ustawienia):
    """Wpłaty ryczałtu w formularzu dodania profilu mają zaznaczone „miesięcznie” (art. 21 ust. 1 ustawy o PIT),
    tak jak okno i CLI. To jedyne zaznaczenie tego pola na stronie: formularze zmiany i korekty mają pustą
    opcję „bez zmian”, a pozostałe wybory dodania nie mają domyślnej odpowiedzi."""
    strona = klient.get("/profile-podatkowe").text
    zaznaczone = re.findall(r'name="wplaty_ryczaltu" value="(\w+)"[^>]* checked', strona)
    assert zaznaczone == ["miesieczna"]


def _formularz_bez_zmian(csrf, token, **odpowiedz):
    """Dane, jakie przeglądarka wysyła z formularza korekty albo zmiany, gdy podatnik wpisuje tylko jedno pole: reszta
    to pusta opcja „bez zmian” albo pusty tekst (niezaznaczonego przełącznika przeglądarka nie wysyła wcale)."""
    pola = {
        "csrf": csrf, "token_operacji": token, "forma_opodatkowania": "", "status_vat": "", "czestotliwosc_jpk": "",
        "kod_urzedu_skarbowego": "", "nazwa_urzedu": "", "adres_urzedu": "", "nip_urzedu": "",
        "wylaczenia_art113": "", "wplaty_ryczaltu": "", "zaliczki_sposob": "", "posrednik": "",
        "metoda_kasowa": "", "podstawa_przejscia": "",
    }
    return {**pola, **odpowiedz}


def test_korekta_samej_odpowiedzi_nie_zmienia_formy_ani_statusu(klient, konto, csrf_sesji, ustawienia):
    """Na stronie: profil na skali i zwolniony. Podatnik wpisuje tylko odpowiedź o wcześniejszej działalności,
    reszta formularza zostaje na „bez zmian”. Forma i status zostają, bo usługa bierze je z profilu.
    Liczby: przed korektą jeden wiersz (skala, zwolniony, wcześniejsza NULL), po korekcie ten sam wiersz z wcześniejsza 1.

    MUTACJA-DOWOD: przywrócenie wymaganych przełączników albo `forma_opodatkowania` bez `or None` w trasie daje
    odmowę albo zmianę na liniowy i czynny: test czerwieni się."""
    _post(
        klient, csrf_sesji, "/profile-podatkowe/dodaj",
        forma_opodatkowania="skala", status_vat="zwolniony", wylaczenia_art113="brak",
    )
    (pid,) = wiersze(ustawienia, "SELECT id FROM profil_podatkowy")[0]
    zapytanie = "SELECT forma_opodatkowania, status_vat, wczesniejsza_dzialalnosc FROM profil_podatkowy"
    assert wiersze(ustawienia, zapytanie) == [("skala", "zwolniony", None)]

    odp = klient.post(
        "/profile-podatkowe/popraw",
        data=_formularz_bez_zmian(
            csrf_sesji, operacje.nowy_token(), profil_id=str(pid), wczesniejsza_dzialalnosc="tak",
        ),
    )

    assert odp.status_code == 200 and "Poprawiono profil nr" in odp.text
    assert wiersze(ustawienia, zapytanie) == [("skala", "zwolniony", 1)]


def test_zmiana_samego_sposobu_zaliczek_nie_zmienia_formy_ani_statusu(klient, konto, csrf_sesji, ustawienia):
    """Przy zaplanowaniu: zmiana od 1.01.2027 tylko sposobu zaliczek. Forma i status przechodzą z zastępowanego
    profilu. Liczby: stary wiersz do 31.12.2026 na skali i zwolniony, nowy od 1.01.2027 z tym samym i zaliczkami kwartalnymi."""
    _post(
        klient, csrf_sesji, "/profile-podatkowe/dodaj",
        forma_opodatkowania="skala", status_vat="zwolniony", wylaczenia_art113="brak",
    )

    odp = klient.post(
        "/profile-podatkowe/zaplanuj",
        data=_formularz_bez_zmian(
            csrf_sesji, operacje.nowy_token(), obowiazuje_od="2027-01-01", zaliczki_sposob="kwartalne",
        ),
    )

    assert odp.status_code == 200 and "Zaplanowano zmianę profilu" in odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_od, obowiazuje_do, forma_opodatkowania, status_vat, zaliczki_sposob "
                   "FROM profil_podatkowy ORDER BY obowiazuje_od") == [
        ("2026-01-01", "2026-12-31", "skala", "zwolniony", None),
        ("2027-01-01", None, "skala", "zwolniony", "kwartalne"),
    ]


def test_profil_na_stronie_ma_etykiety_jak_w_listach_wyboru(klient, konto, csrf_sesji, ustawienia):
    """Tabela profili pokazuje status VAT i częstotliwość JPK tymi napisami, które są na liście wyboru,
    a nie kodem z bazy (`zwolniony`, `miesieczna`)."""
    _post(
        klient, csrf_sesji, "/profile-podatkowe/dodaj",
        forma_opodatkowania="skala", status_vat="zwolniony", czestotliwosc_jpk="miesieczna", wylaczenia_art113="brak",
    )

    (tabela,) = tabele_html(klient.get("/profile-podatkowe").text)
    naglowek, wiersz = tabela[0], tabela[1]
    assert wiersz[naglowek.index("VAT")] == "Zwolniony"
    assert wiersz[naglowek.index("JPK")] == "Miesięczna"


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_postepowanie_na_obu_torach_zapisuje_wiersz_i_pokazuje_go(klient, konto, csrf_sesji, ustawienia, forma_prawna):
    """Art. 81b Ordynacji dotyczy każdej formy: spółka z o.o. wpisuje kontrolę VAT na ekranie postępowań.
    Przed poprawką ekran był tylko na torze KPiR, więc spółka dostawała 404 i nie miała skąd wpisać kontroli."""
    assert klient.get("/postepowania-podatkowe").status_code == 200
    odp = klient.post(
        "/postepowania-podatkowe/dodaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE},
    )
    assert odp.status_code == 200 and "Zapisano kontrolę albo postępowanie nr 1." in odp.text
    assert wiersze(ustawienia, "SELECT podatek, organ FROM postepowanie_podatkowe") == [
        ("VAT", "Urząd Skarbowy testowy")
    ]
    assert "Urząd Skarbowy testowy" in klient.get("/postepowania-podatkowe").text
