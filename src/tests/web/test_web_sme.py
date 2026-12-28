"""Zwolnienie SME (art. 113b ustawy o VAT) na stronie: ekran z profilem, kursem i limitem, zapis numeru
EX, kursu euro EBC i informacji kwartalnej do pliku, oraz pole zwolnienia na fakturze.

Dowody to skutki: wiersz w `zwolnienie_sme` i `kurs_euro_sme`, wpis w `dziennik_zdarzen`, plik w katalogu
eksportu i brak wiersza w `kolejka_zadan` przy odmowie. Limit 100 000 euro to art. 113a ust. 1 pkt 1 ustawy
o VAT, wartość z rejestru reguł dla roku 2026.
"""

from __future__ import annotations

import json
import re

import pytest

from eliczydlo.klienci import polecenia
from tests.conftest import kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, wiersze
from tests.web.test_web_faktury_sprzedaz_kreator import (
    _dane_z_ukrytych,
    _formularz,
    _srodowisko_na_stronie,
    _ukryte_pola,
)

ADRES = "/sme"
NUMER_EX = "PL123456EX"
# Nabywca z DE z numerem VAT UE: usługa i WDT są opodatkowane w DE, więc zwolnienie SME w DE dotyczy tej sprzedaży.
# Bez `vat_ue_posrednik`: pole dotyczy wyłącznie faktury WDT (stawka „0 WDT”), a ta faktura ma stawkę `zw`.
_NABYWCA_DE = {"nabywca_kod_kraju": "DE", "nabywca_rodzaj_id": "vat_ue", "nabywca_nip": "123456789"}


def _zasiej_zwolnienie(ustawienia, baza_ksiegowa) -> None:
    polecenia.zapisz_zwolnienie_sme(
        ustawienia.cfg,
        baza_ksiegowa,
        numer_ex=NUMER_EX,
        panstwa_tekst="DE,CZ",
        od_tekst="2026-01-01",
        kontekst=kontekst_testowy("zasiew SME na stronie", nip=ustawienia.cfg.firma_nip),
    )


def _zasiej_kurs(ustawienia, baza_ksiegowa) -> None:
    """Kurs EBC z pierwszego dnia roku 2026 (art. 113a ust. 8): potrzebny do przeliczenia faktur w PLN."""
    polecenia.zapisz_kurs_euro_sme(
        ustawienia.cfg,
        baza_ksiegowa,
        rok=2026,
        dzien_kursu_tekst="2026-01-02",
        kurs_tekst="4,2500",
        zrodlo="kurs EBC EUR/PLN z 2.01.2026",
        kontekst=kontekst_testowy("zasiew kursu SME na stronie", nip=ustawienia.cfg.firma_nip),
    )


def _post(klient, csrf: str, sciezka: str, token: str, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


def test_ekran_pokazuje_profil_brak_kursu_i_limit(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    strona = klient.get(ADRES)
    assert strona.status_code == 200
    assert NUMER_EX in strona.text
    assert "CZ: zwolnienie bez końca" in strona.text
    assert "DE: zwolnienie bez końca" in strona.text
    assert "Brak kursu euro EBC na ten rok" in strona.text
    # Limit obrotu UE z rejestru reguł: 100 000 euro (art. 113a ust. 1 pkt 1), z separatorem jak na stronie.
    assert "100\u202f000,00 euro" in strona.text


def test_ekran_roku_2025_renderuje_formularz_kursu_bez_bledu(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Rok 2025 ma limit w rejestrze reguł (od 1.01.2025). Strona pokazuje limit i formularz kursu EBC tego roku
    (faktury SME w 2026 r. potrzebują kursu 2025), a nie błąd serwera."""
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    strona = klient.get(f"{ADRES}?rok=2025")
    assert strona.status_code == 200
    assert "Wpisz kurs euro EBC roku 2025" in strona.text
    assert "100\u202f000,00 euro" in strona.text


def test_ekran_bez_numeru_ex_mowi_ze_faktura_nie_przejdzie(klient, konto, csrf_sesji):
    strona = klient.get(ADRES)
    assert strona.status_code == 200
    assert "Brak numeru EX" in strona.text


@pokrywa_mutacje("zapisz_zwolnienie_sme")
def test_zapis_numeru_ex_zapisuje_wiersz_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    przed = liczba_dziennika(ustawienia, "zwolnienie_sme_zapisane")
    odp = _post(
        klient, csrf_sesji, f"{ADRES}/zwolnienie", TOKEN,
        numer_ex="pl123456ex", panstwa="de, cz", od="2026-01-01",
    )
    assert odp.status_code == 200 and "Zapisano numer EX PL123456EX" in odp.text
    # Numer EX z początkiem i końcem (migracja 0367), państwa z własnymi datami w `zwolnienie_sme_panstwo`.
    assert wiersze(ustawienia, "SELECT numer_ex, numer_od, numer_do FROM zwolnienie_sme") == [
        (NUMER_EX, "2026-01-01", None),
    ]
    assert wiersze(ustawienia, "SELECT panstwo, od, do FROM zwolnienie_sme_panstwo ORDER BY panstwo") == [
        ("CZ", "2026-01-01", None),
        ("DE", "2026-01-01", None),
    ]
    assert liczba_dziennika(ustawienia, "zwolnienie_sme_zapisane") == przed + 1

    # Ten sam token z innymi danymi to nowa próba, a nie powtórka. Zwolnienie jest czynne, więc usługa odmawia zmiany
    # numeru i nic nie zapisuje.
    powtorka = _post(klient, csrf_sesji, f"{ADRES}/zwolnienie", TOKEN, numer_ex="PL999999EX", panstwa="DE", od="2026-01-01")
    assert powtorka.status_code == 200
    assert wiersze(ustawienia, "SELECT numer_ex FROM zwolnienie_sme") == [(NUMER_EX,)]


def test_zly_numer_ex_odmowa_bez_zapisu(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, f"{ADRES}/zwolnienie", TOKEN + "z", numer_ex="DE123EX", panstwa="DE", od="2026-01-01")
    assert odp.status_code == 200 and "komunikat-blad" in odp.text
    assert "Numer EX" in odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM zwolnienie_sme") == [(0,)]


@pokrywa_mutacje("zapisz_kurs_euro_sme")
def test_zapis_kursu_zapisuje_wiersz_i_nie_nadpisuje_roku(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient, csrf_sesji, f"{ADRES}/kurs", TOKEN,
        rok="2026", dzien_kursu="2026-01-02", kurs="4,2500", zrodlo="kurs EBC EUR/PLN z 2.01.2026",
    )
    assert odp.status_code == 200 and "Zapisano kurs euro EBC 4,2500 na rok 2026" in odp.text
    assert wiersze(ustawienia, "SELECT rok, kurs, dzien_kursu, zrodlo FROM kurs_euro_sme") == [
        (2026, "4.2500", "2026-01-02", "kurs EBC EUR/PLN z 2.01.2026"),
    ]

    drugi = _post(
        klient, csrf_sesji, f"{ADRES}/kurs", TOKEN + "b",
        rok="2026", dzien_kursu="2026-01-02", kurs="4,3000", zrodlo="inne źródło",
    )
    assert drugi.status_code == 200 and "już jest" in drugi.text
    assert wiersze(ustawienia, "SELECT kurs FROM kurs_euro_sme") == [("4.2500",)]


@pokrywa_mutacje("zapisz_kurs_waluty_sme")
def test_zapis_kursu_waluty_zapisuje_wiersz_i_nie_nadpisuje_roku(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient, csrf_sesji, f"{ADRES}/kurs-waluty", TOKEN,
        rok="2026", waluta="sek", dzien_kursu="2026-01-02", kurs="11,2345", zrodlo="kurs EBC SEK z 2.01.2026",
    )
    assert odp.status_code == 200 and "Zapisano kurs EBC SEK 11,2345 na rok 2026" in odp.text
    assert wiersze(ustawienia, "SELECT rok, waluta, kurs, dzien_kursu, zrodlo FROM kurs_ebc_waluty") == [
        (2026, "SEK", "11.2345", "2026-01-02", "kurs EBC SEK z 2.01.2026"),
    ]

    drugi = _post(
        klient, csrf_sesji, f"{ADRES}/kurs-waluty", TOKEN + "b",
        rok="2026", waluta="SEK", dzien_kursu="2026-01-02", kurs="12,0000", zrodlo="inne źródło",
    )
    assert drugi.status_code == 200 and "już jest" in drugi.text
    assert wiersze(ustawienia, "SELECT kurs FROM kurs_ebc_waluty") == [("11.2345",)]


@pokrywa_mutacje("wydruk_informacji_sme")
def test_informacja_kwartalna_pobiera_plik_z_eksportu(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    odp = _post(klient, csrf_sesji, f"{ADRES}/informacja", TOKEN, rok="2026", kwartal="1")
    assert odp.status_code == 200
    assert odp.headers["content-disposition"].startswith("attachment")
    assert "sme-informacja-2026-kw1.txt" in odp.headers["content-disposition"]

    # Pobrana treść to dokładnie plik zapisany w katalogu eksportu, a nie ścieżka na serwerze.
    plik = ustawienia.cfg.sciezka("eksport") / "sme-informacja-2026-kw1.txt"
    assert odp.content == plik.read_bytes()
    tekst = odp.content.decode("utf-8")
    assert f"Numer identyfikacyjny EX: {NUMER_EX}" in tekst
    # Koniec kwietnia 2026 (czwartek) to ostatni dzień terminu za I kwartał (art. 113b ust. 14 pkt 1).
    assert "Termin złożenia: 30.04.2026" in tekst
    assert "brak sprzedaży w kwartale" in tekst


def test_informacja_kwartalna_dwa_pobrania_tym_samym_tokenem_oddaja_wlasciwy_kwartal(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Klucz operacji niesie rok i kwartał: drugie pobranie innego kwartału tym samym tokenem oddaje plik tego
    kwartału, a nie zapisany wynik pierwszego. Nowy token po pobraniu dokłada `ui.js`."""
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    pierwsze = _post(klient, csrf_sesji, f"{ADRES}/informacja", TOKEN, rok="2026", kwartal="1")
    drugie = _post(klient, csrf_sesji, f"{ADRES}/informacja", TOKEN, rok="2026", kwartal="2")

    assert pierwsze.status_code == 200 and drugie.status_code == 200
    assert "sme-informacja-2026-kw2.txt" in drugie.headers["content-disposition"]
    plik = ustawienia.cfg.sciezka("eksport") / "sme-informacja-2026-kw2.txt"
    assert drugie.content == plik.read_bytes()
    assert drugie.content.decode("utf-8").startswith("Informacja kwartalna SME za 2. kwartał 2026 r.")
    assert drugie.content != pierwsze.content


@pokrywa_mutacje("wydruk_informacji_sme")
def test_informacja_po_odmowie_poprawiony_rok_z_tym_samym_tokenem_oddaje_plik(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Pusty rok to odmowa przed zapisem pliku, więc ten sam token wykonuje poprawione pobranie. Drugie wysłanie
    tych samych danych oddaje ten sam plik i nie zostawia drugiego w katalogu eksportu."""
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    token = TOKEN + "informacja-po-odmowie"
    plik = ustawienia.cfg.sciezka("eksport") / "sme-informacja-2026-kw1.txt"

    odmowa = _post(klient, csrf_sesji, f"{ADRES}/informacja", token, rok="", kwartal="1")
    assert odmowa.status_code == 400 and 'class="blad"' in odmowa.text and "Uzupełnij: rok" in odmowa.text, odmowa.text
    assert not plik.exists()

    poprawka = _post(klient, csrf_sesji, f"{ADRES}/informacja", token, rok="2026", kwartal="1")
    assert poprawka.status_code == 200, poprawka.text
    assert "sme-informacja-2026-kw1.txt" in poprawka.headers["content-disposition"]
    assert poprawka.content == plik.read_bytes()

    powtorka = _post(klient, csrf_sesji, f"{ADRES}/informacja", token, rok="2026", kwartal="1")
    assert powtorka.status_code == 200
    assert powtorka.content == plik.read_bytes()
    assert [p.name for p in plik.parent.glob("sme-informacja-2026-kw1*")] == ["sme-informacja-2026-kw1.txt"]


def test_strona_sme_oddaje_formularz_informacji_z_data_nowy_token(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # Formularz SME z `data-nowy-token` (wydruk oddaje plik) dostaje nowy token po wysłaniu w `ui.js`.
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    strona = klient.get(ADRES)
    assert strona.status_code == 200
    assert re.search(r'action="/sme/informacja(?:\?okres=[0-9]{4}-[0-9]{2})" data-nowy-token', strona.text)


def test_informacja_bez_numeru_ex_odmawia_bez_pliku(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, f"{ADRES}/informacja", TOKEN + "i", rok="2026", kwartal="1")
    assert odp.status_code == 400
    assert "Brak numeru EX" in odp.text
    assert "content-disposition" not in odp.headers
    assert "Brak numeru EX" in odp.text
    assert not (ustawienia.cfg.sciezka("eksport") / "sme-informacja-2026-kw1.txt").exists()


@pokrywa_mutacje("zapisz_zlozenie_informacji_sme")
def test_zlozenie_informacji_zapisuje_wiersz_i_dziennik(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    odp = _post(klient, csrf_sesji, f"{ADRES}/zlozenie", TOKEN, rok="2026", kwartal="1", data="2026-05-04")

    assert odp.status_code == 200
    assert "Odnotowano złożenie informacji za 1. kwartał 2026 r. z dnia 2026-05-04." in odp.text
    zapis = wiersze(ustawienia, "SELECT rok, kwartal, data_zlozenia FROM sme_informacja_zlozona")
    assert zapis == [(2026, 1, "2026-05-04")]
    assert liczba_dziennika(ustawienia, "sme_informacja_zlozona_zapisana") == 1


def test_zlozenie_drugi_raz_tym_samym_tokenem_nie_dopisuje_wiersza(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    _post(klient, csrf_sesji, f"{ADRES}/zlozenie", TOKEN, rok="2026", kwartal="1", data="2026-05-04")
    drugi = _post(klient, csrf_sesji, f"{ADRES}/zlozenie", TOKEN, rok="2026", kwartal="1", data="2026-05-04")

    assert drugi.status_code == 200
    # Odpowiedź to zapisany wynik pierwszego wysłania, a nie odmowa usługi „już odnotowane z dnia 04.05.2026”, którą
    # dostałoby drugie wysłanie, gdyby token nie działał.
    assert "Odnotowano złożenie informacji za 1. kwartał 2026 r. z dnia 2026-05-04." in drugi.text
    assert "nic nie zapisano drugi raz" in drugi.text
    assert "komunikat-blad" not in drugi.text
    assert "już odnotowane" not in drugi.text
    assert wiersze(ustawienia, "SELECT count(*) FROM sme_informacja_zlozona") == [(1,)]

    # Inna data z tym samym tokenem to nowe wysłanie, więc odmawia usługa, a wpis zostaje bez zmian.
    inna_data = _post(klient, csrf_sesji, f"{ADRES}/zlozenie", TOKEN, rok="2026", kwartal="1", data="2026-05-05")
    assert "już odnotowane z dnia 04.05.2026" in inna_data.text
    assert wiersze(ustawienia, "SELECT count(*), min(data_zlozenia) FROM sme_informacja_zlozona") == [(1, "2026-05-04")]


def test_zlozenie_przed_koncem_kwartalu_odmawia_bez_wiersza(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    odp = _post(klient, csrf_sesji, f"{ADRES}/zlozenie", TOKEN + "z", rok="2026", kwartal="2", data="2026-06-29")

    assert "składa się po jego końcu" in odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM sme_informacja_zlozona") == [(0,)]


def test_formularz_kwartalu_nie_zaznacza_zadnego_kwartalu(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Kwartał nie ma wartości startowej: bez wyboru zapis nie może cicho dotyczyć I kwartału. Obie listy
    (informacja i złożenie) to wybieralne pola z pustą pozycją „— wybierz —”, więc żadna opcja nie jest zaznaczona."""
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    strona = klient.get(ADRES)
    assert strona.status_code == 200
    assert 'value="1" required checked' not in strona.text
    assert 'value="1" selected' not in strona.text
    assert strona.text.count('<option value="" selected>— wybierz —</option>') == 2


def test_formularze_sme_maja_wlasne_identyfikatory_pol(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Każdy formularz SME ma własny prefiks pól. Dawniej trzy formularze kursów dzieliły id `kurs`, więc etykieta
    korekty kursu wskazywała pole kursu z innego formularza. Teraz etykieta wskazuje swoje pole i żadne id się nie powtarza."""
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    strona = klient.get(ADRES).text
    assert '<label for="pop-kurs">Poprawny kurs EBC waluty za 1 euro</label>' in strona
    assert 'id="pop-kurs"' in strona
    ids = re.findall(r' id="([^"]+)"', strona)
    assert sorted({i for i in ids if ids.count(i) > 1}) == []


@pokrywa_mutacje("rezygnuj_zwolnienie_sme")
def test_rezygnacja_z_jednego_panstwa_zapisuje_koniec_i_dziennik(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # Zgłoszone 10.05.2026 w DE: skuteczne od 1.07.2026, więc DE działa do 30.06.2026 włącznie. CZ zostaje.
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    przed = liczba_dziennika(ustawienia, "zwolnienie_sme_rezygnacja")
    odp = _post(klient, csrf_sesji, f"{ADRES}/rezygnacja", TOKEN, panstwa="DE", zlozono="2026-05-10")
    assert odp.status_code == 200 and "Rezygnacja zapisana dla państw DE" in odp.text
    assert wiersze(ustawienia, "SELECT panstwo, do FROM zwolnienie_sme_panstwo ORDER BY panstwo") == [
        ("CZ", None), ("DE", "2026-06-30")
    ]
    assert wiersze(ustawienia, "SELECT numer_do FROM zwolnienie_sme") == [(None,)]
    assert liczba_dziennika(ustawienia, "zwolnienie_sme_rezygnacja") == przed + 1


def test_rezygnacja_pokazuje_ostatni_dzien_zwolnienia_w_komunikacie_i_profilu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Zgłoszone 15.02.2026 w DE: skuteczne od 1.04.2026, więc DE działa do 31.03.2026 włącznie (ta sama reguła co
    `skutecznosc_rezygnacji`). Komunikat i profil podają ten dzień jak CLI; CZ zostaje bez końca."""
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    odp = _post(klient, csrf_sesji, f"{ADRES}/rezygnacja", TOKEN + "r", panstwa="DE", zlozono="2026-02-15")
    assert odp.status_code == 200
    assert "Państwo DE: zwolnienie do 31.03.2026 włącznie." in odp.text

    profil = klient.get(ADRES)

    assert profil.status_code == 200
    assert "DE: zwolnienie do 31.03.2026 włącznie" in profil.text
    assert "CZ: zwolnienie bez końca" in profil.text


@pokrywa_mutacje("popraw_kurs_waluty_sme")
def test_korekta_kursu_waluty_zmienia_wiersz_i_zapisuje_dziennik(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # Błąd wpisu: 112,3450 zamiast 11,3450 SEK. Korekta na 11,2345 zapisuje powod i stary oraz nowy kurs w dzienniku.
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    odp = _post(
        klient, csrf_sesji, f"{ADRES}/kurs-waluty", TOKEN,
        rok="2026", waluta="SEK", dzien_kursu="2026-01-02", kurs="112,3450", zrodlo="kurs EBC SEK z 2.01.2026",
    )
    assert odp.status_code == 200
    odp = _post(
        klient, csrf_sesji, f"{ADRES}/kurs-waluty-popraw", TOKEN + "p",
        rok="2026", waluta="SEK", dzien_kursu="2026-01-02", kurs="11,2345", zrodlo="kurs EBC SEK z 2.01.2026",
        powod="literowka w kursie",
    )
    assert odp.status_code == 200 and "Skorygowano kurs EBC SEK na rok 2026: 11,2345" in odp.text
    assert wiersze(ustawienia, "SELECT kurs FROM kurs_ebc_waluty WHERE waluta = 'SEK'") == [("11.2345",)]
    assert liczba_dziennika(ustawienia, "kurs_ebc_waluty_skorygowany") == 1


@pytest.mark.parametrize(
    ("zapis", "popraw", "pola", "tabela", "warunek", "kurs_bazowy", "kurs_a", "kurs_b", "kurs_koncowy"),
    [
        ("kurs", "kurs-popraw", {"zrodlo": "kurs EBC EUR/PLN z 2.01.2026"}, "kurs_euro_sme", "rok = 2026",
         "4,2500", "4,2600", "4,2700", "4.2600"),
        ("kurs-waluty", "kurs-waluty-popraw", {"waluta": "SEK", "zrodlo": "kurs EBC SEK z 2.01.2026"},
         "kurs_ebc_waluty", "waluta = 'SEK'", "11,2345", "11,2400", "11,2500", "11.2400"),
    ],
    ids=["euro", "sek"],
)
@pokrywa_mutacje("popraw_kurs_euro_sme")
@pokrywa_mutacje("popraw_kurs_waluty_sme")
def test_korekta_kursu_ponowny_zapis_po_innym_kursie_zostawia_pierwszy(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa,
    zapis, popraw, pola, tabela, warunek, kurs_bazowy, kurs_a, kurs_b, kurs_koncowy,
):
    """A, B, A z jednym tokenem. Trzecia korekta to nowy zapis, a nie powtórka wyniku B, więc w bazie zostaje kurs A.

    Bez `ustawia_stan` trzecia korekta dostaje zapamiętany wynik pierwszej, a w bazie zostaje kurs B."""
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    odp = _post(
        klient, csrf_sesji, f"{ADRES}/{zapis}", TOKEN,
        rok="2026", dzien_kursu="2026-01-02", kurs=kurs_bazowy, **pola,
    )
    assert odp.status_code == 200, odp.text
    for kurs in (kurs_a, kurs_b, kurs_a):
        odp = _post(
            klient, csrf_sesji, f"{ADRES}/{popraw}", TOKEN + "p",
            rok="2026", dzien_kursu="2026-01-02", kurs=kurs, powod="literowka w kursie", **pola,
        )
        assert odp.status_code == 200 and "Skorygowano kurs" in odp.text, odp.text
    assert wiersze(ustawienia, f"SELECT kurs FROM {tabela} WHERE {warunek}") == [(kurs_koncowy,)]


def test_formularz_faktury_ma_pole_sme_bez_wartosci_domyslnej(klient, konto, csrf_sesji):
    strona = klient.get("/faktury-sprzedaz/nowa")
    assert strona.status_code == 200
    assert 'id="zwolnienie_sme_kraj" name="zwolnienie_sme_kraj" value=""' in strona.text


def test_faktura_z_panstwem_spoza_listy_odmawia_przed_kolejka(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    _zasiej_kurs(ustawienia, baza_ksiegowa)
    dane = _formularz(csrf_sesji, zwolnienie_sme_kraj="FR")

    podsumowanie = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=dane)
    assert "nie jest na liście państw ze zwolnieniem SME" in podsumowanie.text

    wystawienie = klient.post(
        "/faktury-sprzedaz/nowa/wystaw",
        data={**dane, "token_operacji": TOKEN, "potwierdzenie": "WYSLIJ TEST 1"},
    )
    assert wystawienie.status_code == 400 and "nie jest na liście" in wystawienie.text
    assert wiersze(ustawienia, "SELECT count(*) FROM kolejka_zadan") == [(0,)]


def test_faktura_z_panstwem_z_listy_trafia_do_kolejki(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    _zasiej_kurs(ustawienia, baza_ksiegowa)

    podsumowanie = klient.post(
        "/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji, zwolnienie_sme_kraj="DE", **_NABYWCA_DE)
    )
    assert podsumowanie.status_code == 200 and "nie jest na liście" not in podsumowanie.text
    # Przeglądarka wysyła pola ukryte podsumowania, więc państwo zwolnienia musi tam być, inaczej zlecenie
    # wyjdzie jako zwykła faktura zw bez numeru EX.
    assert ("zwolnienie_sme_kraj", "DE") in _ukryte_pola(podsumowanie.text)

    wystawienie = klient.post(
        "/faktury-sprzedaz/nowa/wystaw",
        data=_dane_z_ukrytych(
            podsumowanie.text,
            f"WYSLIJ {_srodowisko_na_stronie(podsumowanie.text)} {_NABYWCA_DE['nabywca_nip']}",
        ),
    )
    assert wystawienie.status_code == 200, wystawienie.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["pola"]["zwolnienie_sme_kraj"] == "DE"
    assert wiersze(ustawienia, "SELECT count(*) FROM kolejka_zadan") == [(1,)]


@pokrywa_mutacje("zapisz_zwolnienie_sme")
def test_zapis_numeru_ex_po_odmowie_zapisuje_sie_z_innymi_danymi(klient, konto, csrf_sesji, ustawienia):
    """Odmowa (państwo PL) nie zużywa tokenu formularza: ten sam token z poprawnymi danymi zapisuje się. Data
    uprzedniego powiadomienia (art. 113b ust. 16) trafia do wiersza razem z numerem."""
    odp = _post(
        klient, csrf_sesji, f"{ADRES}/zwolnienie", TOKEN,
        numer_ex=NUMER_EX, panstwa="PL", od="2026-01-01", uprzednie="",
    )
    assert "PL to kraj podatnika" in odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM zwolnienie_sme") == [(0,)]

    odp = _post(
        klient, csrf_sesji, f"{ADRES}/zwolnienie", TOKEN,
        numer_ex=NUMER_EX, panstwa="DE,CZ", od="2026-01-01", uprzednie="2025-12-01",
    )
    assert odp.status_code == 200 and "Zapisano numer EX PL123456EX dla państw DE,CZ od 2026-01-01" in odp.text
    assert wiersze(ustawienia, "SELECT numer_ex, uprzednie_powiadomienie FROM zwolnienie_sme") == [
        (NUMER_EX, "2025-12-01")
    ]


@pokrywa_mutacje("popraw_kurs_euro_sme")
def test_korekta_kursu_euro_na_stronie_zmienia_wiersz_i_zapisuje_dziennik(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # Błąd wpisu: 42,5000 zamiast 4,2500. Korekta z powodem zapisuje stary i nowy kurs w dzienniku.
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    odp = _post(
        klient, csrf_sesji, f"{ADRES}/kurs", TOKEN,
        rok="2026", dzien_kursu="2026-01-02", kurs="42,5000", zrodlo="kurs EBC EUR/PLN z 2.01.2026",
    )
    assert odp.status_code == 200
    odp = _post(
        klient, csrf_sesji, f"{ADRES}/kurs-popraw", TOKEN + "p",
        rok="2026", dzien_kursu="2026-01-02", kurs="4,2500", zrodlo="kurs EBC EUR/PLN z 2.01.2026",
        powod="literówka w kursie",
    )
    assert odp.status_code == 200 and "Skorygowano kurs euro EBC na rok 2026: 4,2500" in odp.text
    assert wiersze(ustawienia, "SELECT kurs FROM kurs_euro_sme WHERE rok = 2026") == [("4.2500",)]
    assert liczba_dziennika(ustawienia, "kurs_euro_sme_skorygowany") == 1


@pokrywa_mutacje("ustaw_uprzednie_powiadomienie_sme")
@pokrywa_mutacje("dezaktywuj_numer_ex_sme")
def test_dezaktywacja_i_uprzednie_na_stronie_zapisuja_wiersz(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # Numer od 1.01.2026 bez daty uprzedniego (stary profil). Data 1.12.2025 wpisana na stronie, potem postanowienie
    # z 1.05.2026: okresy kończą się 30.04.2026 włącznie.
    _zasiej_zwolnienie(ustawienia, baza_ksiegowa)
    odp = _post(klient, csrf_sesji, f"{ADRES}/uprzednie", TOKEN, data="2025-12-01")
    assert odp.status_code == 200 and "Zapisano datę uprzedniego powiadomienia 2025-12-01" in odp.text

    odp = _post(
        klient, csrf_sesji, f"{ADRES}/dezaktywacja", TOKEN + "d",
        dzien="2026-05-01", podstawa="art. 113b ust. 12 pkt 1",
    )

    assert odp.status_code == 200
    assert "Numer EX PL123456EX dezaktywowany: ostatni dzień ważności 2026-04-30" in odp.text
    assert wiersze(ustawienia, "SELECT numer_do, uprzednie_powiadomienie FROM zwolnienie_sme") == [
        ("2026-04-30", "2025-12-01")
    ]
    assert wiersze(ustawienia, "SELECT panstwo, do FROM zwolnienie_sme_panstwo ORDER BY panstwo") == [
        ("CZ", "2026-04-30"), ("DE", "2026-04-30")
    ]
