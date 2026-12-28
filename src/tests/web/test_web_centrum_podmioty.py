"""Centrum / Podmioty: lista podmiotów strony i przełączenie sesji.

Dwa podmioty z procedury produkcyjnej (JDG i spółka z o.o.), jedna baza kont,
dwie bazy księgowe. Sesja widzi wyłącznie dane podmiotu, na którym jest;
zapis pod jednym podmiotem nie dotyka bazy drugiego; przełączenie dotyczy
tylko jednej sesji i tylko podmiotów z listy.

MUTACJA-DOWOD: w `trasy/centrum_podmioty.py::przelacz` usunięcie
sprawdzenia `entity_id not in znane` → czerwony
`test_przelaczenie_na_podmiot_spoza_listy_jest_odmowione`; zamiana
`kon.sesja.skrot_tokenu` na pusty skrót → czerwone
`test_przelaczenie_zmienia_podmiot_sesji_a_dane_drugiego_zostaja_nietkniete`.
Przełączenie wymienia token CSRF sesji: formularz z poprzedniego podmiotu dostaje 403
(`test_formularz_otwarty_przed_przelaczeniem_...`); bez wymiany zapis trafia do bazy spółki.
Po cofnięciu zielono."""

from __future__ import annotations

import re

import pytest

from eliczydlo.klienci import sesja as sesja_bazy
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA
from tests.web.pomocnicze import SEKCJA_WEB, csrf_z_strony
from tests.web.pomocnicze_ekranow import TOKEN, tekst_widoczny

URL = "/centrum/podmioty"
IBAN = "PL61109010140000071219812874"


@pytest.fixture
def podmiot_web(dwa_podmioty_jdg_i_spolka):
    """Główny config strony = JDG; spółka jest tylko w rejestrze."""
    plik = dwa_podmioty_jdg_i_spolka.jdg.plik_config
    with plik.open("ab") as f:
        f.write(SEKCJA_WEB)
    return plik


def _cfg(dwa, nazwa):
    from eliczydlo.core import config as core_config

    return core_config.wczytaj(sciezka_config=getattr(dwa, nazwa).plik_config)


def _rachunki(dwa, nazwa) -> list[str]:
    cfg = _cfg(dwa, nazwa)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        return [w[0] for w in conn.execute("SELECT iban FROM rachunek_bankowy ORDER BY id").fetchall()]
    finally:
        conn.close()


def _dodaj_rachunek(klient, csrf, token):
    return klient.post(
        "/rachunki-bankowe/dodaj",
        data={
            "csrf": csrf,
            "token_operacji": token,
            "wlasciciel_nazwa": "Firma",
            "iban": IBAN,
            "nazwa_banku": "Bank",
            "waluta": "PLN",
        },
    )


def _przelacz(klient, csrf, entity_id):
    return klient.post(f"{URL}/przelacz", data={"csrf": csrf, "entity_id": entity_id})


def test_widok_pokazuje_biezacy_podmiot_i_liste_z_rejestru(klient, konto, csrf_sesji, dwa_podmioty_jdg_i_spolka):
    strona = klient.get(URL)
    assert strona.status_code == 200
    tekst = tekst_widoczny(strona.text)
    assert "Firma JDG" in tekst and NIP_TESTOWY in tekst and "KPiR" in tekst
    assert "Firma Spolka" in tekst and NIP_TESTOWY_SPOLKA in tekst
    assert tekst.count("bieżący") == 1 and not re.search(r'href="/ksiegi/dziennik[?"]', strona.text)
    assert f'name="entity_id" value="{NIP_TESTOWY_SPOLKA}"' in strona.text
    assert f'name="entity_id" value="{NIP_TESTOWY}"' not in strona.text


def test_przelaczenie_zmienia_podmiot_sesji_a_dane_drugiego_zostaja_nietkniete(klient, konto, csrf_sesji, dwa_podmioty_jdg_i_spolka):
    dwa = dwa_podmioty_jdg_i_spolka
    # Zapis pod JDG.
    assert "Dodano rachunek" in _dodaj_rachunek(klient, csrf_sesji, TOKEN).text
    assert _rachunki(dwa, "jdg") == [IBAN] and _rachunki(dwa, "spolka") == []
    assert IBAN in klient.get("/rachunki-bankowe").text

    odp = _przelacz(klient, csrf_sesji, NIP_TESTOWY_SPOLKA)
    assert odp.status_code == 303 and odp.headers["location"] == URL
    po = klient.get(URL)
    assert "księgi rachunkowe" in tekst_widoczny(po.text).lower() and "Firma Spolka" in po.text
    # Pod spółką nie widać rachunku JDG, a menu ma tor ksiąg handlowych.
    assert IBAN not in klient.get("/rachunki-bankowe").text
    assert re.search(r'href="/ksiegi/dziennik\?okres=[0-9]{4}-[0-9]{2}"', po.text)
    # Zapis pod spółką trafia do bazy spółki; baza JDG zostaje bez zmian.
    csrf = csrf_z_strony(po.text)
    assert "Dodano rachunek" in _dodaj_rachunek(klient, csrf, TOKEN + "2").text
    assert _rachunki(dwa, "spolka") == [IBAN] and _rachunki(dwa, "jdg") == [IBAN]
    jdg_przed = _rachunki(dwa, "jdg")
    # Powrót na JDG: znów widzi tylko swoje.
    _przelacz(klient, csrf, NIP_TESTOWY)
    assert "Firma JDG" in klient.get(URL).text and _rachunki(dwa, "jdg") == jdg_przed


def test_przelaczenie_na_podmiot_spoza_listy_jest_odmowione(klient, konto, csrf_sesji, dwa_podmioty_jdg_i_spolka):
    for obcy in ("1234567890", "../x", "", NIP_TESTOWY_SPOLKA + " "):
        odp = _przelacz(klient, csrf_sesji, obcy)
        assert odp.status_code == 400
    assert "Firma JDG" in klient.get(URL).text


def test_formularz_otwarty_przed_przelaczeniem_nie_zapisuje_pod_nowym_podmiotem(klient, konto, csrf_sesji, dwa_podmioty_jdg_i_spolka):
    """Formularz z poprzedniego podmiotu nie trafia do bazy podmiotu, na który przełączono sesję.

    Pola formularza są związane z podmiotem, z którego otwarto stronę, a token CSRF sesji nie
    zmieniał się przy przełączeniu. Bez wymiany tokenu rachunek wpisany w starym formularzu
    trafiał do bazy spółki: 1 zamiast 0."""
    dwa = dwa_podmioty_jdg_i_spolka
    assert _przelacz(klient, csrf_sesji, NIP_TESTOWY_SPOLKA).status_code == 303
    assert _dodaj_rachunek(klient, csrf_sesji, TOKEN).status_code == 403
    assert _rachunki(dwa, "spolka") == [] and _rachunki(dwa, "jdg") == []
    nowy = csrf_z_strony(klient.get(URL).text)
    assert "Dodano rachunek" in _dodaj_rachunek(klient, nowy, TOKEN + "3").text
    assert _rachunki(dwa, "spolka") == [IBAN] and _rachunki(dwa, "jdg") == []


def test_przelaczenie_dotyczy_tylko_jednej_sesji(klient, konto, csrf_sesji, dwa_podmioty_jdg_i_spolka, web_db):
    # Obca sesja na JDG jest wstawiona PRZED przełączeniem bieżącej na spółkę. Zbyt szeroki UPDATE
    # przepisałby ją na spółkę i asercja by to wykryła; poprzednia wersja wstawiała obcą sesję już po
    # przełączeniu na spółkę i wracała na JDG, więc wynik był taki sam przy poprawnym i złym UPDATE.
    web_db.execute(
        "INSERT INTO sesja (skrot_tokenu, konto_id, stan, entity_id, csrf, utworzono_ts, ostatnia_aktywnosc_ts, wygasa_ts) "
        "VALUES ('inna-sesja-0123456789', 1, 'zalogowana', ?, 'c' || hex(randomblob(10)), 't', 't', 't')",
        (NIP_TESTOWY,),
    )
    web_db.commit()
    assert _przelacz(klient, csrf_sesji, NIP_TESTOWY_SPOLKA).status_code == 303
    wynik = dict(web_db.execute("SELECT skrot_tokenu, entity_id FROM sesja WHERE stan = 'zalogowana'").fetchall())
    # Obca sesja zostaje na JDG, a bieżąca (jedyna pozostała) przechodzi na spółkę.
    assert wynik["inna-sesja-0123456789"] == NIP_TESTOWY
    assert sorted(wynik.values()) == sorted([NIP_TESTOWY, NIP_TESTOWY_SPOLKA])


def test_formularz_z_przed_przelaczenia_nie_zapisuje_w_nowym_podmiocie(klient, konto, csrf_sesji, dwa_podmioty_jdg_i_spolka):
    """Formularz narysowany pod JDG (np. w drugiej karcie) niesie jego podmiot. Po przełączeniu
    sesji na spółkę ten formularz jest odrzucany przed trasą, więc nic nie trafia do ksiąg spółki."""
    import re

    dwa = dwa_podmioty_jdg_i_spolka
    token_jdg = re.search(r'name="csrf" value="([^"]+)"', klient.get(URL).text).group(1)
    spolka_przed = _rachunki(dwa, "spolka")
    _przelacz(klient, csrf_sesji, NIP_TESTOWY_SPOLKA)
    odp = _dodaj_rachunek(klient, token_jdg, TOKEN)
    assert odp.status_code == 403
    assert _rachunki(dwa, "spolka") == spolka_przed


def test_srodowisko_ksef_jest_osobne_dla_kazdego_podmiotu(klient, konto, csrf_sesji, dwa_podmioty_jdg_i_spolka, ustawienia):
    domyslne = ustawienia.cfg.ksef_srodowisko_domyslne
    inne = "prod" if domyslne == "test" else "test"
    klient.post(
        "/ustawienia/srodowisko-ksef",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "nowe": inne, "potwierdzenie": f"ZMIEN NA {inne.upper()}"},
    )
    assert f"<strong>{inne.upper()}</strong>" in klient.get("/ustawienia").text
    _przelacz(klient, csrf_sesji, NIP_TESTOWY_SPOLKA)
    assert f"<strong>{domyslne.upper()}</strong>" in klient.get("/ustawienia").text


def test_przelaczenie_nie_niesie_miesiaca_poprzedniej_firmy(klient, konto, csrf_sesji, dwa_podmioty_jdg_i_spolka):
    """Miesiąc z poprzedniej firmy może w nowej nie istnieć, więc formularz przełączenia go nie niesie,
    a po przełączeniu strona otwiera miesiąc domyślny. Bez poprawki formularz miał `?okres=` z nagłówka."""
    strona = klient.get(f"{URL}?okres=2026-10")
    assert strona.status_code == 200
    assert 'action="/centrum/podmioty/przelacz"' in strona.text
    assert "przelacz?okres=" not in strona.text
    odp = _przelacz(klient, csrf_sesji, NIP_TESTOWY_SPOLKA)
    assert odp.status_code == 303
    assert "okres=" not in odp.headers["location"]
