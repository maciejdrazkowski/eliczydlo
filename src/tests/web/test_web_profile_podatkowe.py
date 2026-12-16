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

import re

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.web import operacje
from tests.web.mapa_pokrycia import pokrywa_mutacje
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
    assert "nie została wykonana drugi raz" in powtorka.text
    assert len(wiersze(ustawienia, PROFILE)) == 1


@pokrywa_mutacje("zaplanuj_zmiane_profilu_podatkowego")
def test_zaplanuj_zamyka_biezacy_profil_dniem_poprzedzajacym(klient, konto, csrf_sesji, ustawienia):
    _post(klient, csrf_sesji, "/profile-podatkowe/dodaj")
    odp = _post(
        klient,
        csrf_sesji,
        "/profile-podatkowe/zaplanuj",
        token=TOKEN + "z",
        obowiazuje_od="2026-07-01",
        forma_opodatkowania="skala",
    )
    assert odp.status_code == 200 and "Zaplanowano zmianę profilu" in odp.text
    assert wiersze(ustawienia, PROFILE) == [("2026-01-01", "2026-06-30", "liniowy"), ("2026-07-01", None, "skala")]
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


def test_przelaczniki_wyboru_sa_wymagane_zeby_brak_wyboru_nie_wyslal_nic(klient, konto, csrf_sesji):
    """Radio bez `required` i bez zaznaczenia nie wysyła pola wcale; każdy
    przełącznik segmentowy formularza kartotek ma więc `required`."""
    radia = re.findall(r'<input type="radio"[^>]*>', klient.get("/profile-podatkowe").text)
    assert radia and all(" required" in r for r in radia)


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
    for prefiks in ("dodaj", "zaplanuj"):
        assert f'id="{prefiks}-wylaczenia_art113" name="wylaczenia_art113"' in strona.text
    assert strona.text.count('data-przy-statusie="zwolniony"') == 2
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


@pokrywa_mutacje("ustaw_podmiot_powiazany_kontrahenta")
def test_podmiot_powiazany_kontrahenta_ze_strony_zapisuje_odpowiedz_i_dziennik(
    klient, konto, csrf_sesji, ustawienia
):
    """Art. 23m ust. 1 pkt 4 PIT: odpowiedź o powiązaniu kontrahenta trafia do tabeli pod kodem
    kraju i NIP jak w KPiR i do dziennika. Powtórka tym samym tokenem nie dubluje zapisu."""
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": operacje.nowy_token(),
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
    odp = klient.post(
        "/profile-podatkowe/kontrahent-powiazany",
        data={
            "csrf": csrf_sesji,
            "token_operacji": operacje.nowy_token(),
            "identyfikator": "PL1234567890",
            "podmiot_powiazany": podmiot_powiazany,
        },
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert komunikat in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM kontrahent_powiazany") == [(0,)]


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
        "/profile-podatkowe/postepowanie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE},
    )
    assert odp.status_code == 200 and "Zapisano kontrolę albo postępowanie nr 1." in odp.text
    assert wiersze(
        ustawienia,
        "SELECT rodzaj, podatek, okres_od, okres_do, data_wszczecia FROM postepowanie_podatkowe",
    ) == [("kontrola", "VAT", "2026-09", "2026-09", "2027-03-01")]
    assert liczba_dziennika(ustawienia, "postepowanie_dodane") == 1
    assert "Urząd Skarbowy testowy" in klient.get("/profile-podatkowe").text


@pokrywa_mutacje("zapisz_postepowanie_podatkowe")
def test_postepowanie_z_zlym_formatem_daty_odmawia_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    dane = {**_POSTEPOWANIE, "data_wszczecia": "1.03.2027"}
    odp = klient.post(
        "/profile-podatkowe/postepowanie",
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token(), **dane},
    )
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM postepowanie_podatkowe") == [(0,)]


@pokrywa_mutacje("zakoncz_postepowanie_podatkowe")
def test_zakonczenie_ze_strony_zapisuje_date_i_slad(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        "/profile-podatkowe/postepowanie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE},
    )
    odp = klient.post(
        "/profile-podatkowe/postepowanie/zakoncz",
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


@pokrywa_mutacje("zakoncz_postepowanie_podatkowe")
def test_zakonczenie_bez_odpowiedzi_o_decyzji_odmawia_bez_zmiany(klient, konto, csrf_sesji, ustawienia):
    klient.post(
        "/profile-podatkowe/postepowanie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_POSTEPOWANIE},
    )
    odp = klient.post(
        "/profile-podatkowe/postepowanie/zakoncz",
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
