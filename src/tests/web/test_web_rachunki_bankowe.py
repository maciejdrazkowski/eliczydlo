"""Rachunki bankowe na stronie: dodanie rachunku własnego, ustawienie
domyślnego, dezaktywacja z powodem; skutek w bazie i dzienniku, jeden
skutek na token, oba tory księgowe.

MUTACJA-DOWOD: w `trasy/rachunki_bankowe.py::dodaj`
`domyslny=bool(domyslny)` zamienione na `domyslny=False` → czerwone
`test_dodaj_rachunek_od_razu_domyslny` i
`test_domyslnego_nie_da_sie_dezaktywowac`. Po cofnięciu zielono."""

from __future__ import annotations

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tabele, tekst_widoczny
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, wiersze

URL = "/rachunki-bankowe"
IBAN_1 = "PL61109010140000071219812874"
IBAN_2 = "PL27114020040000300201355387"
RACHUNKI = "SELECT iban, wlasciciel_typ, aktywny, domyslny, waluta FROM rachunek_bankowy ORDER BY id"


def _dodaj(klient, csrf, iban=IBAN_1, token=TOKEN, **zmiany):
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "wlasciciel_nazwa": "Firma Testowa",
        "iban": iban,
        "nazwa_banku": "Bank Testowy",
        "waluta": "PLN",
    }
    return klient.post(f"{URL}/dodaj", data={**dane, **zmiany})


def _zapisz_weryfikacje(ustawienia, *, nip: str, rachunek: str, data_sprawdzenia: str) -> None:
    """Wiersz weryfikacji po awarii zapytania do białej listy: `przypisany` puste, jak zapisuje usługa."""
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        conn.execute(
            "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, przypisany) "
            "VALUES (?, ?, ?, ?, NULL)",
            (nip, rachunek, "".join(z for z in rachunek if z.isdigit()), data_sprawdzenia),
        )
        conn.commit()
    finally:
        conn.close()


def test_niesprawdzony_z_data_na_stronie_mowi_o_bledzie_zapytania(klient, konto, csrf_sesji, ustawienia):
    """Awaria zapytania zostawia wiersz weryfikacji bez przypisania z datą 20.08.2026. Strona pokazuje
    „Niesprawdzony (błąd zapytania, 2026-08-20)”, tak jak okno i CLI. Nic tu nie liczymy, to tylko tekst stanu."""
    _dodaj(klient, csrf_sesji)
    _zapisz_weryfikacje(ustawienia, nip=ustawienia.cfg.firma_nip, rachunek=IBAN_1, data_sprawdzenia="2026-08-20")

    odp = klient.get(URL)

    assert odp.status_code == 200, odp.text
    assert "Niesprawdzony (błąd zapytania, 2026-08-20)" in odp.text


@pokrywa_mutacje("dodaj_rachunek")
@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_dodaj_rachunek_zapisuje_wiersz_i_wpis_dziennika(klient, konto, csrf_sesji, ustawienia, forma_prawna):
    odp = _dodaj(klient, csrf_sesji)
    assert odp.status_code == 200 and "Dodano rachunek" in odp.text
    assert wiersze(ustawienia, RACHUNKI) == [(IBAN_1, "wlasny", 1, 0, "PLN")]
    assert liczba_dziennika(ustawienia, "rachunek_bankowy_dodaj") == 1
    powtorka = _dodaj(klient, csrf_sesji)
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert len(wiersze(ustawienia, RACHUNKI)) == 1


def test_dodaj_rachunek_od_razu_domyslny(klient, konto, csrf_sesji, ustawienia):
    _dodaj(klient, csrf_sesji, domyslny="1")
    assert wiersze(ustawienia, RACHUNKI) == [(IBAN_1, "wlasny", 1, 1, "PLN")]


def test_zly_iban_odrzucony_przez_usluge_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _dodaj(klient, csrf_sesji, iban="PL00000000000000000000000000")
    assert "komunikat-blad" in odp.text
    assert wiersze(ustawienia, RACHUNKI) == []


@pytest.mark.parametrize("pole", ["wlasciciel_nazwa", "iban", "waluta"])
def test_puste_pole_obowiazkowe_to_odmowa(klient, konto, csrf_sesji, ustawienia, pole):
    odp = _dodaj(klient, csrf_sesji, **{pole: ""})
    assert "Uzupełnij" in odp.text
    assert wiersze(ustawienia, RACHUNKI) == []


@pokrywa_mutacje("ustaw_rachunek_domyslny")
def test_ustaw_domyslny_przenosi_flage(klient, konto, csrf_sesji, ustawienia):
    _dodaj(klient, csrf_sesji, domyslny="1")
    _dodaj(klient, csrf_sesji, iban=IBAN_2, token=TOKEN + "2")
    drugi = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy WHERE iban = ?", (IBAN_2,))[0][0]
    odp = klient.post(f"{URL}/domyslny", data={"csrf": csrf_sesji, "token_operacji": TOKEN + "d", "rachunek_id": str(drugi)})
    assert "KOLEJNEJ" in odp.text
    assert wiersze(ustawienia, RACHUNKI) == [(IBAN_1, "wlasny", 1, 0, "PLN"), (IBAN_2, "wlasny", 1, 1, "PLN")]
    assert liczba_dziennika(ustawienia, "rachunek_bankowy_ustaw_domyslny") == 1


@pokrywa_mutacje("dezaktywuj_rachunek")
def test_dezaktywuj_rachunek_z_powodem(klient, konto, csrf_sesji, ustawienia):
    _dodaj(klient, csrf_sesji, domyslny="1")
    _dodaj(klient, csrf_sesji, iban=IBAN_2, token=TOKEN + "2")
    drugi = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy WHERE iban = ?", (IBAN_2,))[0][0]
    bez_powodu = klient.post(
        f"{URL}/dezaktywuj", data={"csrf": csrf_sesji, "token_operacji": TOKEN + "x", "rachunek_id": str(drugi), "powod": " "}
    )
    assert "Uzupełnij" in bez_powodu.text
    assert wiersze(ustawienia, "SELECT aktywny FROM rachunek_bankowy WHERE id = ?", (drugi,)) == [(1,)]
    odp = klient.post(
        f"{URL}/dezaktywuj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "y", "rachunek_id": str(drugi), "powod": "zamknięty w banku"},
    )
    assert "wycofany z użycia" in odp.text
    assert wiersze(ustawienia, "SELECT aktywny, domyslny FROM rachunek_bankowy WHERE id = ?", (drugi,)) == [(0, 0)]
    assert wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rachunek_bankowy_dezaktywuj'") == [(1,)]


def test_domyslnego_nie_da_sie_dezaktywowac(klient, konto, csrf_sesji, ustawienia):
    _dodaj(klient, csrf_sesji, domyslny="1")
    pierwszy = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy")[0][0]
    odp = klient.post(
        f"{URL}/dezaktywuj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "z", "rachunek_id": str(pierwszy), "powod": "test"},
    )
    assert "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT aktywny, domyslny FROM rachunek_bankowy") == [(1, 1)]


@pokrywa_mutacje("ustaw_walute_rachunku")
def test_ustaw_walute_bez_waluty_zapisuje_wiersz_i_dziennik(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Rachunek bez waluty dostaje walutę z formularza: wiersz i wpis dziennika. Znaną walutę usługa zmienia
    tylko przy rachunku bez pozycji i wyciągu, więc drugie POST (inna waluta, bez pozycji) zmienia wiersz, a trzecie,
    z tą samą walutą, to odmowa bez zmiany wiersza."""
    _dodaj(klient, csrf_sesji)
    baza_ksiegowa.execute("UPDATE rachunek_bankowy SET waluta = NULL")
    baza_ksiegowa.commit()
    rachunek_id = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy")[0][0]
    odp = klient.post(
        f"{URL}/waluta",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "w", "rachunek_id": str(rachunek_id), "waluta": "EUR"},
    )
    assert odp.status_code == 200 and "waluta EUR" in odp.text
    assert wiersze(ustawienia, "SELECT waluta FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [("EUR",)]
    assert liczba_dziennika(ustawienia, "rachunek_bankowy_ustaw_walute") == 1

    zmiana = klient.post(
        f"{URL}/waluta",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "v", "rachunek_id": str(rachunek_id), "waluta": "PLN"},
    )
    assert zmiana.status_code == 200 and "waluta PLN" in zmiana.text
    assert wiersze(ustawienia, "SELECT waluta FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [("PLN",)]
    assert liczba_dziennika(ustawienia, "rachunek_bankowy_ustaw_walute") == 2

    ta_sama = klient.post(
        f"{URL}/waluta",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "u", "rachunek_id": str(rachunek_id), "waluta": "PLN"},
    )
    assert "komunikat-blad" in ta_sama.text
    assert wiersze(ustawienia, "SELECT waluta FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [("PLN",)]
    assert liczba_dziennika(ustawienia, "rachunek_bankowy_ustaw_walute") == 2


@pokrywa_mutacje("ustaw_rachunek_domyslny")
def test_domyslny_ponowny_wybor_po_innym_rachunku_zostawia_pierwszy(klient, konto, csrf_sesji, ustawienia):
    """A, B, A z jednym tokenem. Trzeci wybór to nowy zapis, a nie powtórka wyniku B, więc domyślny zostaje A.

    Bez `ustawia_stan` trzeci wybór dostaje zapamiętany wynik pierwszego, a w bazie zostaje B."""
    _dodaj(klient, csrf_sesji, domyslny="1")
    _dodaj(klient, csrf_sesji, iban=IBAN_2, token=TOKEN + "2")
    pierwszy = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy WHERE iban = ?", (IBAN_1,))[0][0]
    drugi = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy WHERE iban = ?", (IBAN_2,))[0][0]
    for rachunek in (drugi, pierwszy, drugi):
        odp = klient.post(
            f"{URL}/domyslny",
            data={"csrf": csrf_sesji, "token_operacji": TOKEN + "d", "rachunek_id": str(rachunek)},
        )
        assert odp.status_code == 200 and "KOLEJNEJ" in odp.text, odp.text
    assert wiersze(ustawienia, RACHUNKI) == [(IBAN_1, "wlasny", 1, 0, "PLN"), (IBAN_2, "wlasny", 1, 1, "PLN")]


@pokrywa_mutacje("ustaw_walute_rachunku")
def test_waluta_ponowny_zapis_po_innej_walucie_zostawia_pierwsza(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """A, B, A z jednym tokenem. Rachunek bez pozycji i wyciągu przyjmuje każdą walutę, więc trzeci zapis zostawia A.

    Bez `ustawia_stan` trzeci zapis dostaje zapamiętany wynik pierwszego, a w bazie zostaje B."""
    _dodaj(klient, csrf_sesji)
    baza_ksiegowa.execute("UPDATE rachunek_bankowy SET waluta = NULL")
    baza_ksiegowa.commit()
    rachunek_id = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy")[0][0]
    for waluta in ("EUR", "PLN", "EUR"):
        odp = klient.post(
            f"{URL}/waluta",
            data={"csrf": csrf_sesji, "token_operacji": TOKEN + "w", "rachunek_id": str(rachunek_id), "waluta": waluta},
        )
        assert odp.status_code == 200 and f"waluta {waluta}" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT waluta FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [("EUR",)]


def test_domyslny_rachunek_bez_waluty_pokazuje_ustaw_walute(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Jedyny rachunek, z zasiania z wyciągów bez waluty, jest domyślny. Formularz waluty ma być na stronie, bo
    rachunek nadal nie ma waluty, a dopasowanie przelewów odmawia bez niej. Ukryty warunek `do_domyslnego` (lista
    niedomyślnych rachunków) go chował."""
    _dodaj(klient, csrf_sesji, domyslny="1")
    baza_ksiegowa.execute("UPDATE rachunek_bankowy SET waluta = NULL")
    baza_ksiegowa.commit()
    strona = klient.get(URL)
    assert strona.status_code == 200
    assert "Ustaw walutę rachunku" in strona.text


def test_pusta_waluta_to_komunikat_bez_zapisu(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _dodaj(klient, csrf_sesji)
    baza_ksiegowa.execute("UPDATE rachunek_bankowy SET waluta = NULL")
    baza_ksiegowa.commit()
    rachunek_id = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy")[0][0]
    odp = klient.post(
        f"{URL}/waluta",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "p", "rachunek_id": str(rachunek_id), "waluta": " "},
    )
    assert "Uzupełnij" in odp.text
    assert wiersze(ustawienia, "SELECT waluta FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [(None,)]


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_widok_zgodny_z_adapterem(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _dodaj(klient, csrf_sesji, domyslny="1")
    strona = klient.get(URL)
    assert strona.status_code == 200
    rachunki = polecenia.pobierz_wiersze_rachunkow(
        ustawienia.cfg, baza_ksiegowa, kontekst=sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="t")
    )
    assert [r.iban for r in rachunki] == [IBAN_1]
    # „Domyślny” jest na stronie zawsze (nagłówek kolumny i kafel), więc sprawdzamy komórkę wiersza IBAN_1
    # pod nagłówkiem i wartość kafla, a nie obecność słowa.
    tabela = next(t for t in tabele(strona.text) if "Domyślny" in t[0])
    wiersz = next(w for w in tabela[1:] if IBAN_1 in w)
    assert wiersz[tabela[0].index("Domyślny")] == "Domyślny"
    assert "Domyślny rachunek własny TAK" in tekst_widoczny(strona.text)
    assert 'aria-current="page"' in strona.text


@pytest.mark.parametrize(("iban", "rachunkow", "komunikat"), [(IBAN_2, 2, "Dodano rachunek"), (IBAN_1, 1, "nic nie zapisano drugi raz")])
def test_dodaj_ten_sam_token_nowe_dane_to_kolejny_rachunek_a_te_same_powtorka(
    klient, konto, csrf_sesji, ustawienia, iban, rachunkow, komunikat
):
    """Skrót danych wiąże wynik z formularzem: ten sam token z innym IBAN-em to kolejny rachunek, a te same dane to powtórka."""
    _dodaj(klient, csrf_sesji)
    drugi = _dodaj(klient, csrf_sesji, iban=iban)
    assert komunikat in drugi.text
    assert len(wiersze(ustawienia, RACHUNKI)) == rachunkow


def test_dodaj_po_odmowie_zapisuje_poprawione_dane_tym_samym_tokenem(klient, konto, csrf_sesji, ustawienia):
    zly = _dodaj(klient, csrf_sesji, iban="PL00000000000000000000000000")
    assert "komunikat-blad" in zly.text
    poprawny = _dodaj(klient, csrf_sesji)
    assert "Dodano rachunek" in poprawny.text
    assert wiersze(ustawienia, RACHUNKI) == [(IBAN_1, "wlasny", 1, 0, "PLN")]


def test_domyslny_po_odmowie_ustawia_rachunek_tym_samym_tokenem(klient, konto, csrf_sesji, ustawienia):
    _dodaj(klient, csrf_sesji)
    rachunek_id = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy")[0][0]
    token = TOKEN + "d"
    zly = klient.post(f"{URL}/domyslny", data={"csrf": csrf_sesji, "token_operacji": token, "rachunek_id": "999999"})
    assert "komunikat-blad" in zly.text
    poprawny = klient.post(
        f"{URL}/domyslny", data={"csrf": csrf_sesji, "token_operacji": token, "rachunek_id": str(rachunek_id)}
    )
    assert "KOLEJNEJ" in poprawny.text
    assert wiersze(ustawienia, "SELECT domyslny FROM rachunek_bankowy") == [(1,)]


def test_waluta_po_odmowie_zapisuje_poprawiona_tym_samym_tokenem(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _dodaj(klient, csrf_sesji)
    baza_ksiegowa.execute("UPDATE rachunek_bankowy SET waluta = NULL")
    baza_ksiegowa.commit()
    rachunek_id = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy")[0][0]
    token = TOKEN + "w"
    pusta = klient.post(
        f"{URL}/waluta", data={"csrf": csrf_sesji, "token_operacji": token, "rachunek_id": str(rachunek_id), "waluta": " "}
    )
    assert "Uzupełnij" in pusta.text
    poprawna = klient.post(
        f"{URL}/waluta", data={"csrf": csrf_sesji, "token_operacji": token, "rachunek_id": str(rachunek_id), "waluta": "EUR"}
    )
    assert "waluta EUR" in poprawna.text
    assert wiersze(ustawienia, "SELECT waluta FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [("EUR",)]


def test_dezaktywuj_po_odmowie_zapisuje_powod_tym_samym_tokenem(klient, konto, csrf_sesji, ustawienia):
    _dodaj(klient, csrf_sesji, domyslny="1")
    _dodaj(klient, csrf_sesji, iban=IBAN_2, token=TOKEN + "2")
    drugi = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy WHERE iban = ?", (IBAN_2,))[0][0]
    token = TOKEN + "y"
    bez_powodu = klient.post(
        f"{URL}/dezaktywuj", data={"csrf": csrf_sesji, "token_operacji": token, "rachunek_id": str(drugi), "powod": " "}
    )
    assert "Uzupełnij" in bez_powodu.text
    z_powodem = klient.post(
        f"{URL}/dezaktywuj",
        data={"csrf": csrf_sesji, "token_operacji": token, "rachunek_id": str(drugi), "powod": "zamknięty w banku"},
    )
    assert "wycofany z użycia" in z_powodem.text
    assert wiersze(ustawienia, "SELECT aktywny, domyslny FROM rachunek_bankowy WHERE id = ?", (drugi,)) == [(0, 0)]


@pokrywa_mutacje("ustaw_rachunek_vat")
def test_rachunek_vat_zapisuje_flage_i_dziennik(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Oznaczenie rachunku jako rachunku VAT (art. 108b) z formularza: wiersz z flagą i wpis dziennika. Odznaczenie
    tej samej flagi to odmowa bez zmiany wiersza, jak w CLI i w oknie."""
    _dodaj(klient, csrf_sesji)
    rachunek_id = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy")[0][0]
    odp = klient.post(
        f"{URL}/vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "r", "rachunek_id": str(rachunek_id), "rachunek_vat": "tak"},
    )
    assert odp.status_code == 200 and "rachunek VAT" in odp.text
    assert wiersze(ustawienia, "SELECT rachunek_vat FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [(1,)]
    assert liczba_dziennika(ustawienia, "rachunek_bankowy_ustaw_vat") == 1

    ta_sama = klient.post(
        f"{URL}/vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "q", "rachunek_id": str(rachunek_id), "rachunek_vat": "tak"},
    )
    assert "komunikat-blad" in ta_sama.text
    assert wiersze(ustawienia, "SELECT rachunek_vat FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [(1,)]
    assert liczba_dziennika(ustawienia, "rachunek_bankowy_ustaw_vat") == 1


def test_rachunek_vat_bez_wyboru_odmawia_bez_zmiany(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Brak odpowiedzi tak/nie albo brak rachunku to odmowa przed usługą: flaga i dziennik zostają jak były.
    Pusta odpowiedź nie jest cichym „nie”, bo pole nie ma wartości domyślnej."""
    _dodaj(klient, csrf_sesji)
    rachunek_id = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy")[0][0]
    bez_odpowiedzi = klient.post(
        f"{URL}/vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "s", "rachunek_id": str(rachunek_id)},
    )
    assert "komunikat-blad" in bez_odpowiedzi.text
    assert "Uzupełnij" in bez_odpowiedzi.text
    bez_rachunku = klient.post(
        f"{URL}/vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "t", "rachunek_id": "", "rachunek_vat": "tak"},
    )
    assert "komunikat-blad" in bez_rachunku.text
    assert wiersze(ustawienia, "SELECT rachunek_vat FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [(0,)]
    assert liczba_dziennika(ustawienia, "rachunek_bankowy_ustaw_vat") == 0


def test_rachunek_vat_nie_zdejmuje_flagi_i_zapisuje_dziennik(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Odpowiedź „nie” na oznaczonym rachunku zdejmuje flagę. Dziennik dostaje drugi wpis, a odpowiedź mówi, że to
    zwykły rachunek bieżący, bo rachunek nie jest wskazany we wniosku o przekazanie środków z rachunku VAT."""
    _dodaj(klient, csrf_sesji)
    rachunek_id = wiersze(ustawienia, "SELECT id FROM rachunek_bankowy")[0][0]
    klient.post(
        f"{URL}/vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "u", "rachunek_id": str(rachunek_id), "rachunek_vat": "tak"},
    )
    assert wiersze(ustawienia, "SELECT rachunek_vat FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [(1,)]

    zdjecie = klient.post(
        f"{URL}/vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "v", "rachunek_id": str(rachunek_id), "rachunek_vat": "nie"},
    )
    assert zdjecie.status_code == 200 and "zwykły rachunek bieżący" in zdjecie.text
    assert wiersze(ustawienia, "SELECT rachunek_vat FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)) == [(0,)]
    assert liczba_dziennika(ustawienia, "rachunek_bankowy_ustaw_vat") == 2
