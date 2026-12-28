"""Sekcja planów faktur na stronie (`/faktury-sprzedaz/plany`): podgląd
treści, zatwierdzenie przez kolejkę workera (rodzaj
`faktura_wystaw_z_planu`) z pisemnym potwierdzeniem środowiska i NIP-u
oraz odrzucenie (`porzuc_plan`). Ta sama trójka akcji co w wierszu
poleceń i w oknie (`gui.dialogi_plany_faktur`).

Dowodem jest wiersz w `kolejka_zadan` (strona niczego nie wystawia:
numer rezerwuje dopiero worker), stan planu w bazie po odrzuceniu oraz
odmowy przed kolejką (zła fraza, data wsteczna bez jawnego nadpisania).

Każdy z testów wymaga swojej kontroli: potwierdzenia w `wystaw_plan`,
progu daty wstecznej w `wystaw_plan` albo zapisu stanu w `porzuc_plan`.
Usunięcie tej kontroli czerwieni odpowiedni test.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests.conftest import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.web.dane_faktur import TOKEN, liczba, wiersze
from tests.web.narzedzia_html import tekst_widoczny
from tests.web.mapa_pokrycia import pokrywa_mutacje

NIP_NABYWCY = "1111111111"
FRAZA = f"WYSLIJ TEST {NIP_NABYWCY}"
# Separator tysięcy w kwotach strony (U+202F), jak w `web.formaty.kwota`.
SEPARATOR = "\u202f"

_POLA = {
    "data_wystawienia": "2026-10-01",
    "data_sprzedazy": "2026-10-01",
    "miejsce_wystawienia": "Warszawa",
    "sprzedawca_adres_l1": "ul. Testowa 1",
    "sprzedawca_adres_l2": "00-001 Warszawa",
    "nabywca_nazwa": "Najemca Sp. z o.o.",
    "nabywca_adres_l1": "ul. Najemcy 2",
    "nabywca_adres_l2": "00-002 Warszawa",
    "tryb_vat": "vat",
    "usluga_budowlana": False,
    "waluta": "PLN",
    "nabywca_kod_kraju": "PL",
    "nabywca_rodzaj_id": "nip",
    "jst": False,
    "gv": False,
}


def _wstaw_plan(baza_ksiegowa: Any, **zmiany) -> int:
    from eliczydlo.faktury import kartoteka as fak_kartoteka

    pola = dict(_POLA)
    pola.update(zmiany.pop("pola", {}))
    return fak_kartoteka.wstaw_plan(
        baza_ksiegowa,
        zrodlo="podobna",
        szablon_id=None,
        numer_zrodlowy="FV/2026/1",
        termin=None,
        nabywca_nip=NIP_NABYWCY,
        pola=pola,
        pozycje=[
            {
                "nazwa": "Najem biura",
                "ilosc": "2",
                "jm": "mies",
                "cena_netto": "3000.00",
                "stawka_vat": "23",
                "zalacznik_15": False,
            }
        ],
        termin_platnosci_dni=14,
        gtu="",
        tp=False,
        usluga_budowlana=False,
    )


def _dane_zrodla(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=NIP_TESTOWY, nazwa="PIASKOWNICA STRONY", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip=NIP_NABYWCY, nazwa="Najemca Sp. z o.o.", adres_l1="ul. Najemcy 2", adres_l2="00-002 Warszawa"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Najem biura", ilosc=Decimal("1"), jm="mies", cena_netto=Decimal("3000.00"), stawka_vat="zw"
            ),
        ),
    )


def _biala_lista_nabywcy(request: httpx.Request) -> httpx.Response:
    if "/api/search/nip/" not in request.url.path:
        raise AssertionError(f"Nieoczekiwane zapytanie w mocku: {request.method} {request.url.path}")
    return httpx.Response(
        200,
        json={
            "result": {
                "requestId": "WEB-PLANY-BL-1",
                "requestDateTime": "2026-08-25T09:00:00",
                "subject": {
                    "name": "Najemca Sp. z o.o.",
                    "statusVat": "Czynny",
                    "workingAddress": "ul. Najemcy 2, 00-002 Warszawa",
                    "accountNumbers": [],
                },
            }
        },
    )


def _zasiej_fakture_zrodlowa(baza_ksiegowa: Any, cfg: Konfiguracja) -> None:
    """Prawdziwa faktura FV/2026/1 przez usługę, tak jak w oknie i w CLI (tryb offline, bez wysyłki).
    Plan „podobnej” czyta ją z XML, więc sam wiersz `plan_faktury` nie wystarcza."""
    wstaw_rachunek_wlasny_domyslny(baza_ksiegowa)
    if not kpir_model.czy_remanent_istnieje(baza_ksiegowa, 2026, "poczatkowy"):
        kpir_model.zapisz_remanent_poczatkowy(
            baza_ksiegowa, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
        )
    with httpx.Client(transport=httpx.MockTransport(_biala_lista_nabywcy)) as klient_bl:
        uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            baza_ksiegowa,
            _dane_zrodla,
            kontekst=kontekst_testowy(),
            rok=2026,
            nabywca_nip=NIP_NABYWCY,
            tryb="offline",
            http=klient_bl,
        )


@pokrywa_mutacje("zaplanuj_podobna")
def test_plan_podobnej_z_formularza_zapisuje_plan_z_datami_gtu_i_tp(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Sukces przycisku: 200, jeden wiersz planu w stanie `czeka` z datami, GTU i TP z formularza.
    Faktura źródłowa jest tylko odczytana, nie powstaje nowa."""
    _zasiej_fakture_zrodlowa(baza_ksiegowa, ustawienia.cfg)
    odp = klient.post(
        "/faktury-sprzedaz/plany/podobna",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "numer_zrodlowy": "FV/2026/1",
            "data_wystawienia": "2026-10-05",
            "data_sprzedazy": "2026-10-06",
            "gtu": "12",
            "tp": "true",
            "jst": "nie",
            "gv": "nie",
        },
    )
    assert odp.status_code == 200, odp.text
    assert "Plan nr 1 zapisany (stan: czeka)" in odp.text
    assert wiersze(ustawienia, "SELECT zrodlo, numer_zrodlowy, gtu, tp, status FROM plan_faktury") == [
        ("podobna", "FV/2026/1", "12", 1, "czeka")
    ]
    pola = json.loads(wiersze(ustawienia, "SELECT pola FROM plan_faktury")[0][0])
    assert (pola["data_wystawienia"], pola["data_sprzedazy"]) == ("2026-10-05", "2026-10-06")
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 1


@pokrywa_mutacje("zaplanuj_podobna")
def test_plan_podobnej_z_formularza_odmawia_zlej_daty_bez_zapisu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Zła data to odmowa z nazwanym powodem, a nie cicha data dzisiejsza. Faktura źródłowa jest,
    więc odmowę wywołuje tylko data."""
    _zasiej_fakture_zrodlowa(baza_ksiegowa, ustawienia.cfg)
    przed = liczba(ustawienia, "SELECT count(*) FROM plan_faktury")
    odp = klient.post(
        "/faktury-sprzedaz/plany/podobna",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "numer_zrodlowy": "FV/2026/1",
            "data_wystawienia": "2026-13-45",
        },
    )
    assert odp.status_code == 400, odp.text
    assert "2026-13-45" in odp.text and "nie ma postaci RRRR-MM-DD" in odp.text, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM plan_faktury") == przed


@pokrywa_mutacje("porzuc_plan")
def test_odrzucenie_nieistniejacego_planu_zwalnia_token(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Odmowa (nie ma takiego planu) nic nie zapisuje, więc ten sam token odrzuca poprawny plan."""
    _wstaw_plan(baza_ksiegowa)
    klient.post("/faktury-sprzedaz/plany/999/odrzuc", data={"csrf": csrf_sesji, "token_operacji": TOKEN})

    poprawna = klient.post("/faktury-sprzedaz/plany/1/odrzuc", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    assert poprawna.status_code == 200, poprawna.text
    assert wiersze(ustawienia, "SELECT status FROM plan_faktury WHERE id = 1") == [("porzucona",)]


@pokrywa_mutacje("dodaj_pozycje_kartoteki")
def test_dodanie_pozycji_ten_sam_formularz_tym_samym_tokenem_zapisuje_raz(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Ten sam formularz z tym samym tokenem: druga wysyłka to powtórka wyniku, bez drugiej pozycji w kartotece."""
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "pz",
        "nazwa": "Hosting",
        "jm": "mies",
        "cena_netto": "50.00",
        "stawka_vat": "23",
        "zalacznik_15": "",
    }
    pierwsza = klient.post("/faktury-sprzedaz/pozycje/dodaj", data=dane)
    druga = klient.post("/faktury-sprzedaz/pozycje/dodaj", data=dane)

    assert pierwsza.status_code == druga.status_code == 200, druga.text
    assert "nic nie zapisano drugi raz" in druga.text
    assert liczba(ustawienia, "SELECT count(*) FROM pozycja_kartoteki") == 1


@pokrywa_mutacje("przygotuj_plany_cykliczne")
def test_cykliczne_z_formularza_bez_szablonow_nie_dopisuje_planow(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _wstaw_plan(baza_ksiegowa)
    przed = liczba(ustawienia, "SELECT count(*) FROM plan_faktury")
    odp = klient.post(
        "/faktury-sprzedaz/plany/cykliczne",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "do_dnia": "2026-12-31"},
    )
    assert odp.status_code == 200, odp.text
    assert "Przygotowano 0" in odp.text, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM plan_faktury") == przed


@pokrywa_mutacje("przygotuj_plany_cykliczne")
def test_cykliczne_z_szablonem_na_prawdziwym_adapterze_zapisuje_terminy(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Szablon od 5.01.2026, co miesiąc, dnia 5: do 31.03.2026 są trzy terminy. Dwa sprzed 1.03 są
    zaległe, więc bez potwierdzenia zapis odmawia i nic nie dopisuje. Z potwierdzeniem wpisuje trzy plany."""
    szablon_id = _szablon_w_bazie(baza_ksiegowa)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "do_dnia": "2026-03-31"}
    odp = klient.post("/faktury-sprzedaz/plany/cykliczne", data=dane)
    assert odp.status_code == 400, odp.text
    assert "Zaległe terminy szablonów do 2026-03-31" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM plan_faktury") == 0

    odp = klient.post("/faktury-sprzedaz/plany/cykliczne", data={**dane, "potwierdzam_zalegle": "on"})
    assert odp.status_code == 200, odp.text
    assert "Przygotowano 3 planów" in odp.text
    assert wiersze(
        ustawienia,
        "SELECT termin, status FROM plan_faktury WHERE szablon_id = ? ORDER BY termin",
        (szablon_id,),
    ) == [("2026-01-05", "czeka"), ("2026-02-05", "czeka"), ("2026-03-05", "czeka")]


def test_strona_planow_pokazuje_podglad_i_frazy(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wstaw_plan(baza_ksiegowa)
    odp = klient.get("/faktury-sprzedaz/plany")
    assert odp.status_code == 200, odp.text
    html = odp.text
    assert "Plan nr 1" in html and "podobna z FV/2026/1" in html
    assert "Najemca Sp. z o.o." in html and FRAZA in html
    assert "14 dni od daty wystawienia" in html and "3000.00" in html
    # Dwie pozycje po 3000,00 zł, stawka 23 %: netto 6000,00, VAT 1380,00, brutto 7380,00 (ręcznie).
    assert f"netto 6{SEPARATOR}000,00 zł, VAT 1{SEPARATOR}380,00 zł, brutto 7{SEPARATOR}380,00 zł" in html
    # Wpis na liście faktur sprzedaży nadal pokazuje liczbę planów.
    glowna = klient.get("/faktury-sprzedaz")
    assert "Plany do zatwierdzenia (1)" in glowna.text


@pokrywa_mutacje("wystaw_fakture_z_planu")
def test_plan_na_liscie_pracodawcow_wymaga_potwierdzenia_9a(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Art. 9a: nabywca z listy pracodawców nie idzie do kolejki bez
    zaznaczonego potwierdzenia, a odmowa wychodzi przed kolejką."""
    monkeypatch.setattr(Konfiguracja, "nip_pracodawcow", property(lambda _self: [NIP_NABYWCY]))
    _wstaw_plan(baza_ksiegowa)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "potwierdzenie": FRAZA}
    odp = klient.post("/faktury-sprzedaz/plany/1/wystaw", data=dane)
    assert odp.status_code == 400, odp.text
    assert "Zaznacz potwierdzenie" in odp.text
    assert wiersze(ustawienia, "SELECT rodzaj FROM kolejka_zadan") == []
    odp = klient.post("/faktury-sprzedaz/plany/1/wystaw", data={**dane, "potwierdzam_9a": "on"})
    assert odp.status_code == 200, odp.text
    parametry = json.loads(wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")[0][0])
    assert parametry["potwierdzono_9a"] is True


@pokrywa_mutacje("wystaw_fakture_z_planu")
def test_zatwierdzenie_planu_przekazuje_date_sprzedazy(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wstaw_plan(baza_ksiegowa)
    odp = klient.post(
        "/faktury-sprzedaz/plany/1/wystaw",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "potwierdzenie": FRAZA,
            "data_sprzedazy": "2026-06-30",
        },
    )
    assert odp.status_code == 200, odp.text
    parametry = json.loads(wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")[0][0])
    assert parametry["data_sprzedazy_nadpisana"] == "2026-06-30"
    assert "potwierdzono_9a" not in parametry


@pokrywa_mutacje("wystaw_fakture_z_planu")
def test_okres_art19a_przy_zatwierdzeniu_idzie_do_kolejki_jako_daty(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Okres z art. 19a ust. 3 i 4 oraz potwierdzenie wywozu wpisane przy zatwierdzeniu planu idą do zlecenia tak jak
    w CLI i oknie. Bez zaznaczenia wywozu parametr nie istnieje, więc plan nie dziedziczy potwierdzenia."""
    _wstaw_plan(baza_ksiegowa)
    odp = klient.post(
        "/faktury-sprzedaz/plany/1/wystaw",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "potwierdzenie": FRAZA,
            "okres_od": "2026-06-01",
            "okres_do": "2026-06-30",
            "potwierdzenie_wywozu": "tak",
        },
    )
    assert odp.status_code == 200, odp.text
    parametry = json.loads(wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")[0][0])
    assert (parametry["okres_od"], parametry["okres_do"]) == ("2026-06-01", "2026-06-30")
    assert parametry["potwierdzenie_wywozu"] is True


@pokrywa_mutacje("wystaw_fakture_z_planu")
def test_zatwierdzenie_planu_wymaga_pisemnego_potwierdzenia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _wstaw_plan(baza_ksiegowa)
    for potwierdzenie in ("", "wyslij", "WYSLIJ PROD 1111111111", FRAZA + " 9"):
        odp = klient.post(
            "/faktury-sprzedaz/plany/1/wystaw",
            data={"csrf": csrf_sesji, "token_operacji": TOKEN, "potwierdzenie": potwierdzenie},
        )
        assert odp.status_code == 400, (potwierdzenie, odp.text)

    odp = klient.post(
        "/faktury-sprzedaz/plany/1/wystaw",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "potwierdzenie": FRAZA},
    )
    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("faktura_wystaw_z_planu", "oczekuje")]
    parametry = json.loads(zadania[0][2])
    assert parametry["plan_id"] == 1 and parametry["srodowisko"] == "test"
    # Strona niczego nie wystawia: plan nadal czeka i wiersza faktury nie ma.
    stan = wiersze(ustawienia, "SELECT status, numer FROM plan_faktury")
    assert [(s, n) for s, n in stan] == [("czeka", None)]
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("wystaw_fakture_z_planu")
def test_plan_z_data_wsteczna_idzie_do_adaptera_bez_jawnej_daty(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Odmowę daty wstecznej wydaje JEDEN adapter w workerze (reguła 4): strona
    nie liczy dziś po swojemu, więc bez jawnej daty zleca zadanie bez
    `data_wystawienia_nadpisana`, a z jawną datą przekazuje ją do parametrów."""
    _wstaw_plan(baza_ksiegowa, pola={"data_wystawienia": "2026-09-01"})
    odp = klient.post(
        "/faktury-sprzedaz/plany/1/wystaw",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "potwierdzenie": FRAZA},
    )
    assert odp.status_code == 200, odp.text
    (parametry_bez_daty,) = [
        json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")
    ]
    assert "data_wystawienia_nadpisana" not in parametry_bez_daty
    assert liczba(ustawienia, "SELECT count(*) FROM plan_faktury WHERE status = 'czeka'") == 1

    odp = klient.post(
        "/faktury-sprzedaz/plany/1/wystaw",
        data={
            "csrf": csrf_sesji,
            # Drugie zlecenie to inne dane, więc ma własny token (jak strona po odświeżeniu).
            "token_operacji": "token-drugi-0123456789abcdef",
            "potwierdzenie": FRAZA,
            "data_wystawienia": "2026-09-01",
        },
    )
    assert odp.status_code == 200, odp.text
    parametry = [
        json.loads(w[0])
        for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan ORDER BY id")
    ][-1]
    assert parametry["data_wystawienia_nadpisana"] == "2026-09-01"


@pokrywa_mutacje("porzuc_plan")
def test_odrzucenie_planu_zapisuje_stan_i_dziennik(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _wstaw_plan(baza_ksiegowa)
    odp = klient.post(
        "/faktury-sprzedaz/plany/1/odrzuc",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN},
    )
    assert odp.status_code == 200, odp.text
    stan = wiersze(ustawienia, "SELECT status, numer, faktura_id FROM plan_faktury")
    assert [(s, n, f) for s, n, f in stan] == [("porzucona", None, None)]
    assert (
        liczba(
            ustawienia,
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'plan_faktury_porzucony'",
        )
        == 1
    )
    # Plan porzucony znika z listy zatwierdzania, ale zostaje w historii.
    strona = klient.get("/faktury-sprzedaz/plany").text
    assert "Plan nr 1" not in strona


def _ustaw_wystawiana(baza_ksiegowa: Any) -> None:
    """Plan 1 w stanie `wystawiana`, jak po przerwanej wysyłce."""
    baza_ksiegowa.execute("UPDATE plan_faktury SET status = 'wystawiana' WHERE id = 1")
    baza_ksiegowa.commit()


def test_strona_planow_pokazuje_wystawiana_z_wznowieniem(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Plan w `wystawiana` jest na liście, bez przycisku wystawienia, z wznowieniem."""
    _wstaw_plan(baza_ksiegowa)
    _ustaw_wystawiana(baza_ksiegowa)
    odp = klient.get("/faktury-sprzedaz/plany")
    assert odp.status_code == 200, odp.text
    html = odp.text
    assert "Plan nr 1" in html and "(stan: wystawiana)" in html
    assert "Wznów przerwane wystawienie" in html
    assert 'action="/faktury-sprzedaz/plany/1/wystaw"' not in html


@pokrywa_mutacje("wznow_plan_faktury")
def test_wznow_planu_wystawiana_idzie_do_kolejki_bez_wysylki(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Wznowienie zlecone workerowi (rodzaj `faktura_wznow_planu`). Strona nie
    wysyła i nie zmienia stanu planu: rozstrzyga worker, a plan zostaje `wystawiana`."""
    _wstaw_plan(baza_ksiegowa)
    _ustaw_wystawiana(baza_ksiegowa)
    odp = klient.post(
        "/faktury-sprzedaz/plany/1/wznow",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "potwierdzam_wznow": "on"},
    )
    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, parametry FROM kolejka_zadan")
    assert [r for r, _ in zadania] == ["faktura_wznow_planu"]
    assert json.loads(zadania[0][1]) == {"plan_id": 1}
    assert wiersze(ustawienia, "SELECT status FROM plan_faktury") == [("wystawiana",)]
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


def test_wznow_odmawia_poza_wystawiana_i_bez_potwierdzenia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _wstaw_plan(baza_ksiegowa)
    odp = klient.post(
        "/faktury-sprzedaz/plany/1/wznow",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "potwierdzam_wznow": "on"},
    )
    assert odp.status_code == 400, odp.text
    assert "wystawiana" in odp.text

    _ustaw_wystawiana(baza_ksiegowa)
    odp = klient.post(
        "/faktury-sprzedaz/plany/1/wznow",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN},
    )
    assert odp.status_code == 400, odp.text
    assert wiersze(ustawienia, "SELECT rodzaj FROM kolejka_zadan") == []


@pokrywa_mutacje("przygotuj_plany_cykliczne")
def test_cykliczne_z_zaleglymi_terminami_wymaga_potwierdzenia_przed_zapisem(
    klient, csrf_sesji, ustawienia, monkeypatch
):
    """Zaległe terminy szablonów odmawiają PRZED zapisem, dopóki nie są potwierdzone."""
    from eliczydlo.klienci import polecenia

    zalegle = [
        SimpleNamespace(
            szablon_id=2,
            szablon_nazwa="Najem",
            liczba=3,
            pierwszy_dzien_miesiaca=date(2026, 5, 1),
            najstarszy=date(2026, 5, 10),
        )
    ]
    monkeypatch.setattr(polecenia, "pobierz_zalegle_terminy", lambda *_a, **_k: zalegle)
    przed = liczba(ustawienia, "SELECT count(*) FROM plan_faktury")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "do_dnia": "2026-07-31"}
    odp = klient.post("/faktury-sprzedaz/plany/cykliczne", data=dane)
    assert odp.status_code == 400, odp.text
    assert "Najem" in odp.text and "3 zaległych terminów" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM plan_faktury") == przed

    odp = klient.post("/faktury-sprzedaz/plany/cykliczne", data={**dane, "potwierdzam_zalegle": "on"})
    assert odp.status_code == 200, odp.text
    assert "Przygotowano 0" in odp.text


def _szablon_w_bazie(baza_ksiegowa: Any) -> int:
    """Szablon cykliczny zapisany przez usługę (ta sama, co `faktury cykliczne dodaj`)."""
    from eliczydlo.uslugi import kartoteka as uslugi_kartoteka
    from tests.conftest import kontekst_testowy

    return uslugi_kartoteka.dodaj_szablon(
        baza_ksiegowa,
        kontekst=kontekst_testowy("szablon"),
        nazwa="Najem biura",
        nabywca_nip=NIP_NABYWCY,
        nabywca_nazwa="Najemca Sp. z o.o.",
        nabywca_adres_l1="ul. Najemcy 2",
        nabywca_adres_l2="00-002 Warszawa",
        tryb_vat="zwolniony_113",
        miejsce_wystawienia="Warszawa",
        sprzedawca_adres_l1="ul. Własna 1",
        sprzedawca_adres_l2="00-001 Warszawa",
        termin_platnosci_dni=7,
        pozycje=(
            {
                "nazwa": "Najem biura",
                "ilosc": "1",
                "jm": "mies",
                "cena_netto": "3000.00",
                "stawka_vat": "zw",
                "zalacznik_15": False,
            },
        ),
        co_ile_miesiecy=1,
        dzien_wystawienia=5,
        od=date(2026, 1, 5),
        jst=False,
        jst_nip=None,
        jst_nazwa=None,
        gv=False,
        gv_nip=None,
        gv_nazwa=None,
        tp=False,
        usluga_budowlana=False,
        usluga_art19a_5pkt4=False,
        usluga_okresowa=False,
    )


@pokrywa_mutacje("zatrzymaj_szablon_cykliczny")
def test_zatrzymanie_szablonu_na_stronie_zapisuje_stan_i_dziennik(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    szablon_id = _szablon_w_bazie(baza_ksiegowa)
    odp = klient.post(
        f"/faktury-sprzedaz/szablony/{szablon_id}/zatrzymaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "z"},
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT aktywny FROM szablon_cykliczny WHERE id = ?", (szablon_id,)) == [(0,)]
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'szablon_cykliczny_zatrzymany'") == 1


@pokrywa_mutacje("wznow_szablon_cykliczny")
def test_wznowienie_zatrzymanego_szablonu_na_stronie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    szablon_id = _szablon_w_bazie(baza_ksiegowa)
    klient.post(
        f"/faktury-sprzedaz/szablony/{szablon_id}/zatrzymaj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "z"},
    )
    odp = klient.post(
        f"/faktury-sprzedaz/szablony/{szablon_id}/wznow",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "w"},
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT aktywny FROM szablon_cykliczny WHERE id = ?", (szablon_id,)) == [(1,)]


def test_wznowienie_aktywnego_szablonu_to_odmowa_bez_zmiany(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    szablon_id = _szablon_w_bazie(baza_ksiegowa)
    odp = klient.post(
        f"/faktury-sprzedaz/szablony/{szablon_id}/wznow",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "x"},
    )
    assert "komunikat-blad" in odp.text or "już aktywny" in odp.text
    assert wiersze(ustawienia, "SELECT aktywny FROM szablon_cykliczny WHERE id = ?", (szablon_id,)) == [(1,)]


@pokrywa_mutacje("dodaj_pozycje_kartoteki")
def test_dodanie_pozycji_kartoteki_na_stronie_zapisuje_definicje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Definicja pozycji ze strony: wiersz kartoteki z ceną i stawką, ta sama usługa co `pozycje dodaj`."""
    odp = klient.post(
        "/faktury-sprzedaz/pozycje/dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "p",
            "nazwa": "Hosting",
            "jm": "mies",
            "cena_netto": "50.00",
            "stawka_vat": "23",
            "zalacznik_15": "",
        },
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT nazwa, jm, cena_netto, stawka_vat FROM pozycja_kartoteki") == [
        ("Hosting", "mies", "50.00", "23")
    ]


def test_dodanie_pozycji_bez_ceny_to_odmowa_bez_wiersza(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = klient.post(
        "/faktury-sprzedaz/pozycje/dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "b",
            "nazwa": "Hosting",
            "jm": "mies",
            "cena_netto": "",
            "stawka_vat": "23",
            "zalacznik_15": "",
        },
    )
    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM pozycja_kartoteki") == 0


def _pozycja_na_stronie(klient, csrf_sesji, token: str) -> int:
    klient.post(
        "/faktury-sprzedaz/pozycje/dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": token,
            "nazwa": "Hosting",
            "jm": "mies",
            "cena_netto": "50.00",
            "stawka_vat": "23",
            "zalacznik_15": "",
        },
    )
    return 1


@pokrywa_mutacje("ustaw_cene_pozycji_kartoteki")
def test_zmiana_ceny_pozycji_na_stronie_zapisuje_definicje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    identyfikator = _pozycja_na_stronie(klient, csrf_sesji, TOKEN + "c1")
    odp = klient.post(
        f"/faktury-sprzedaz/pozycje/{identyfikator}/cena",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "c2", "cena_netto": "60.00"},
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT cena_netto FROM pozycja_kartoteki WHERE id = ?", (identyfikator,)) == [("60.00",)]
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'pozycja_kartoteki_cena'") == 1


@pokrywa_mutacje("zmien_stan_pozycji_kartoteki")
def test_dezaktywacja_pozycji_kartoteki_na_stronie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    identyfikator = _pozycja_na_stronie(klient, csrf_sesji, TOKEN + "s1")
    odp = klient.post(
        f"/faktury-sprzedaz/pozycje/{identyfikator}/stan",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "s2", "aktywna": "0"},
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT aktywna FROM pozycja_kartoteki WHERE id = ?", (identyfikator,)) == [(0,)]


def _dane_szablonu(csrf: str, token: str, **zmiany) -> dict:
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "nazwa": "Najem biura",
        "nabywca_nip": NIP_NABYWCY,
        "nabywca_nazwa": "Najemca Sp. z o.o.",
        "nabywca_adres_l1": "ul. Najemcy 2",
        "nabywca_adres_l2": "00-002 Warszawa",
        "tryb_vat": "zwolniony_113",
        "gtu": "",
        "tp": "nie",
        "usluga_budowlana": "nie",
        "usluga_art19a_5pkt4": "nie",
        "usluga_art19a_ust3_4": "nie",
        "usluga_okresowa": "nie",
        "jst": "nie",
        "jst_nip": "",
        "jst_nazwa": "",
        "gv": "nie",
        "gv_nip": "",
        "gv_nazwa": "",
        "miejsce_wystawienia": "Warszawa",
        "sprzedawca_adres_l1": "ul. Własna 1",
        "sprzedawca_adres_l2": "00-001 Warszawa",
        "termin_platnosci_dni": "7",
        "co_ile_miesiecy": "1",
        "dzien_wystawienia": "5",
        "od": "2026-01-05",
        "pozycja_nazwa": "Najem biura",
        "pozycja_ilosc": "1",
        "pozycja_jm": "mies",
        "pozycja_cena_netto": "3000.00",
        "pozycja_stawka_vat": "zw",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("dodaj_szablon_cykliczny")
def test_dodanie_szablonu_cyklicznego_na_stronie_zapisuje_szablon(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Szablon faktury cyklicznej ze strony: wiersz szablonu i wpis `szablon_cykliczny_dodany`."""
    odp = klient.post("/faktury-sprzedaz/szablony", data=_dane_szablonu(csrf_sesji, TOKEN + "sd"))
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT nazwa, co_ile_miesiecy, dzien_wystawienia FROM szablon_cykliczny") == [
        ("Najem biura", 1, 5)
    ]
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'szablon_cykliczny_dodany'") == 1


@pokrywa_mutacje("dodaj_szablon_cykliczny")
def test_szablon_na_stronie_bez_odpowiedzi_na_jst_odmawia_i_nie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Pytanie o JST jest wymagane przy zakładaniu, tak jak w formularzu faktury: pusty wybór to odmowa bez zapisu."""
    odp = klient.post("/faktury-sprzedaz/szablony", data=_dane_szablonu(csrf_sesji, TOKEN + "sj", jst=""))
    assert odp.status_code == 400, odp.text
    assert "czy faktura dotyczy jednostki podrzędnej JST" in tekst_widoczny(odp.text)
    assert liczba(ustawienia, "SELECT count(*) FROM szablon_cykliczny") == 0


@pokrywa_mutacje("ustaw_znaczniki_szablonu_cyklicznego")
def test_znaczniki_szablonu_na_stronie_zapisuja_jst_z_podmiotem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Stary szablon uzupełnia odpowiedź na JST na stronie: „tak” z NIP i nazwą jednostki, GV bez zmian na „nie”."""
    szablon_id = _szablon_w_bazie(baza_ksiegowa)
    odp = klient.post(
        f"/faktury-sprzedaz/szablony/{szablon_id}/znaczniki",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "zn",
            "jst": "tak",
            "jst_nip": "1234563218",
            "jst_nazwa": "Gmina Testowa",
            "gv": "nie",
            "gv_nip": "",
            "gv_nazwa": "",
        },
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(
        ustawienia, "SELECT jst, jst_nip, jst_nazwa, gv, gv_nip FROM szablon_cykliczny WHERE id = ?", (szablon_id,)
    ) == [(1, "1234563218", "Gmina Testowa", 0, None)]
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'szablon_cykliczny_znaczniki'") == 1


@pokrywa_mutacje("dodaj_szablon_cykliczny")
def test_szablon_na_stronie_zapisuje_gtu_tp_i_usluge_budowlana_z_formularza(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona pyta o GTU, TP i usługę budowlaną jak okno; wartości z formularza trafiają do szablonu."""
    odp = klient.post(
        "/faktury-sprzedaz/szablony",
        data=_dane_szablonu(csrf_sesji, TOKEN + "sg", gtu="12", tp="tak", usluga_budowlana="nie"),
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT gtu, tp, usluga_budowlana FROM szablon_cykliczny") == [("12", 1, 0)]


@pokrywa_mutacje("dodaj_szablon_cykliczny")
def test_szablon_na_stronie_zapisuje_ilosc_i_zalacznik_15_z_formularza(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = klient.post(
        "/faktury-sprzedaz/szablony",
        data=_dane_szablonu(csrf_sesji, TOKEN + "si", pozycja_ilosc="2", pozycja_zalacznik_15="1"),
    )
    assert odp.status_code == 200, odp.text
    pozycje = json.loads(wiersze(ustawienia, "SELECT pozycje FROM szablon_cykliczny")[0][0])
    assert [(p["ilosc"], p["zalacznik_15"]) for p in pozycje] == [("2", True)]


@pytest.mark.parametrize(("ilosc", "znacznik"), [("0", "z0"), ("-1", "zm")])
def test_szablon_na_stronie_odmawia_ilosci_zero_i_ujemnej_bez_wiersza(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, ilosc, znacznik
):
    """Ilość 0 albo ujemna ze strony to odmowa usługi (400), ta sama co w oknie i CLI; wiersza nie ma."""
    odp = klient.post(
        "/faktury-sprzedaz/szablony",
        data=_dane_szablonu(csrf_sesji, TOKEN + "si" + znacznik, pozycja_ilosc=ilosc),
    )
    assert odp.status_code == 400, odp.text
    assert "Ilość pozycji musi być dodatnia" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM szablon_cykliczny") == 0


@pytest.mark.parametrize("pole", ["tp", "usluga_budowlana", "usluga_art19a_5pkt4", "usluga_art19a_ust3_4", "usluga_okresowa"])
def test_szablon_na_stronie_bez_wyboru_tak_nie_to_odmowa_bez_wiersza(klient, csrf_sesji, ustawienia, baza_ksiegowa, pole):
    """Pusty wybór TP albo usługi budowlanej to odmowa, nie cicha wartość „nie”."""
    odp = klient.post(
        "/faktury-sprzedaz/szablony",
        data=_dane_szablonu(csrf_sesji, TOKEN + "st" + pole, **{pole: ""}),
    )
    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM szablon_cykliczny") == 0


def test_szablon_bez_nazwy_to_odmowa_bez_wiersza(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = klient.post(
        "/faktury-sprzedaz/szablony",
        data=_dane_szablonu(csrf_sesji, TOKEN + "sn", nazwa=" "),
    )
    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM szablon_cykliczny") == 0


@pokrywa_mutacje("dodaj_szablon_cykliczny")
def test_szablon_na_stronie_zapisuje_znaczniki_art19a_i_okresowej(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Znaczniki usługi z art. 19a ust. 5 pkt 4 i usługi okresowej idą z formularza do szablonu, tak jak
    z okna i z `faktury cykliczne dodaj`. Oba wybrane „tak”, więc w bazie po jednej jedynce. Usługa z art. 19a
    wymaga reguły okresu, więc formularz ją podaje."""
    odp = klient.post(
        "/faktury-sprzedaz/szablony",
        data=_dane_szablonu(
            csrf_sesji, TOKEN + "sa", usluga_art19a_5pkt4="tak", usluga_okresowa="tak", okres="miesiac-sprzedazy"
        ),
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(
        ustawienia, "SELECT usluga_art19a_5pkt4, usluga_okresowa, okres_regula FROM szablon_cykliczny"
    ) == [(1, 1, "miesiac_sprzedazy")]


@pokrywa_mutacje("dodaj_szablon_cykliczny")
def test_szablon_na_stronie_zapisuje_flage_art19a_ust3_4_z_regula_okresu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Flaga usługi z art. 19a ust. 3 i 4 idzie ze strony do szablonu razem z regułą okresu, bez ust. 5 pkt 4.
    Wiersz: flaga 1, ust. 5 pkt 4 0, reguła `miesiac_sprzedazy`. Okno i CLI wołają tę samą funkcję."""
    odp = klient.post(
        "/faktury-sprzedaz/szablony",
        data=_dane_szablonu(
            csrf_sesji, TOKEN + "s34",
            usluga_art19a_ust3_4="tak", okres="miesiac-sprzedazy", termin_platnosci_dni="",
        ),
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(
        ustawienia, "SELECT usluga_art19a_ust3_4, usluga_art19a_5pkt4, okres_regula FROM szablon_cykliczny"
    ) == [(1, 0, "miesiac_sprzedazy")]


@pokrywa_mutacje("dodaj_szablon_cykliczny")
def test_szablon_art19a_bez_terminu_platnosci_to_odmowa_bez_wiersza(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Usługa z art. 19a ust. 5 pkt 4 bez terminu płatności nie ma daty z ust. 7, więc program odmawia
    przed zapisem i nie zgaduje terminu."""
    odp = klient.post(
        "/faktury-sprzedaz/szablony",
        data=_dane_szablonu(csrf_sesji, TOKEN + "sb", usluga_art19a_5pkt4="tak", termin_platnosci_dni=""),
    )
    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM szablon_cykliczny") == 0


def test_karta_planu_pokazuje_ostrzezenie_9a_przed_potwierdzeniem(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    """C243#4: nabywca z listy pracodawców ma ostrzeżenie art. 9a na karcie planu, zanim człowiek wpisze frazę.
    Bez ostrzeżenia w HTML nie ma go wcale. Ręcznie: plan na 3000,00 zł netto, nabywca 1111111111 na liście."""
    monkeypatch.setattr(Konfiguracja, "nip_pracodawcow", property(lambda _self: [NIP_NABYWCY]))
    _wstaw_plan(baza_ksiegowa)

    html = klient.get("/faktury-sprzedaz/plany").text

    assert 'id="ostrzezenie-9a-1"' in html
    assert 'name="potwierdzam_9a"' in html


# --- ten sam formularz planu z innymi danymi to nowy zapis (skrót danych w kluczu operacji) -----


def test_dodanie_pozycji_druga_pozycja_z_innymi_danymi_tym_samym_tokenem_sie_zapisuje(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Ten sam formularz z tym samym tokenem: druga pozycja z innymi danymi to nowy zapis, a nie wynik pierwszej."""
    pierwsza = klient.post(
        "/faktury-sprzedaz/pozycje/dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "p1",
            "nazwa": "Hosting",
            "jm": "mies",
            "cena_netto": "50.00",
            "stawka_vat": "23",
            "zalacznik_15": "",
        },
    )
    assert pierwsza.status_code == 200, pierwsza.text

    druga = klient.post(
        "/faktury-sprzedaz/pozycje/dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "p1",
            "nazwa": "Domena",
            "jm": "rok",
            "cena_netto": "120.00",
            "stawka_vat": "23",
            "zalacznik_15": "",
        },
    )
    assert druga.status_code == 200, druga.text
    assert liczba(ustawienia, "SELECT count(*) FROM pozycja_kartoteki") == 2


def test_zmiana_ceny_druga_zmiana_z_innymi_danymi_tym_samym_tokenem_sie_zapisuje(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Ten sam formularz ceny z innymi danymi to nowy zapis. Ręcznie: cena 50,00 → 60,00 → 70,00 zł netto."""
    identyfikator = _pozycja_na_stronie(klient, csrf_sesji, TOKEN + "c1")
    pierwsza = klient.post(
        f"/faktury-sprzedaz/pozycje/{identyfikator}/cena",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "c2", "cena_netto": "60.00"},
    )
    assert pierwsza.status_code == 200, pierwsza.text

    druga = klient.post(
        f"/faktury-sprzedaz/pozycje/{identyfikator}/cena",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "c2", "cena_netto": "70.00"},
    )
    assert druga.status_code == 200, druga.text
    assert wiersze(ustawienia, "SELECT cena_netto FROM pozycja_kartoteki WHERE id = ?", (identyfikator,)) == [("70.00",)]


def test_dezaktywacja_i_aktywacja_pozycji_to_dwa_zapisy_tym_samym_tokenem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Aktywacja tym samym tokenem to inne dane niż dezaktywacja, więc jest nowym zapisem."""
    identyfikator = _pozycja_na_stronie(klient, csrf_sesji, TOKEN + "s1")
    pierwsza = klient.post(
        f"/faktury-sprzedaz/pozycje/{identyfikator}/stan",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "s2", "aktywna": "0"},
    )
    assert pierwsza.status_code == 200, pierwsza.text

    druga = klient.post(
        f"/faktury-sprzedaz/pozycje/{identyfikator}/stan",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "s2", "aktywna": "1"},
    )
    assert druga.status_code == 200, druga.text
    assert wiersze(ustawienia, "SELECT aktywna FROM pozycja_kartoteki WHERE id = ?", (identyfikator,)) == [(1,)]


def test_szablon_drugi_z_innymi_danymi_tym_samym_tokenem_sie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    pierwszy = klient.post("/faktury-sprzedaz/szablony", data=_dane_szablonu(csrf_sesji, TOKEN + "sd"))
    assert pierwszy.status_code == 200, pierwszy.text

    drugi = klient.post(
        "/faktury-sprzedaz/szablony", data=_dane_szablonu(csrf_sesji, TOKEN + "sd", nazwa="Najem magazynu")
    )
    assert drugi.status_code == 200, drugi.text
    assert liczba(ustawienia, "SELECT count(*) FROM szablon_cykliczny") == 2


def test_strona_planow_z_usluga_art19a_pokazuje_plan_bez_bledu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Plan usługi z art. 19a ust. 5 pkt 4 (najem) ma podgląd na stronie. Podgląd nie sprawdza progu OSS,
    bo plan nie niesie potwierdzenia OSS. Przed poprawką podgląd budował fakturę bez terminu i wywracał
    całą stronę planów: `DaneFaktury` odrzuca usługę z art. 19a bez terminu płatności (`faktury/model.py`)."""
    _wstaw_plan(baza_ksiegowa, pola={"usluga_art19a_5pkt4": True})

    odp = klient.get("/faktury-sprzedaz/plany")

    assert odp.status_code == 200, odp.text
    assert "Plan nr 1" in odp.text and "Najemca Sp. z o.o." in odp.text


def test_karta_planu_pokazuje_znaczniki_art19a_i_okresowej_jak_cli_i_okno(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Karta planu niesie oba znaczniki usług tak jak `plan podglad` i okno: ustawione pokazuje jako tak.
    Bez tych pól na karcie użytkownik widzi tylko usługę budowlaną i nie wie, że plan niesie art. 19a albo okres."""
    _wstaw_plan(baza_ksiegowa, pola={"usluga_art19a_5pkt4": True, "usluga_okresowa": True})
    odp = klient.get("/faktury-sprzedaz/plany")
    assert odp.status_code == 200, odp.text
    html = odp.text
    assert "usługa z art. 19a ust. 5 pkt 4: tak" in html
    assert "usługa okresowa: tak" in html
    assert "usługa budowlana: nie" in html


@pokrywa_mutacje("zaplanuj_podobna")
def test_plan_podobnej_na_stronie_bez_odpowiedzi_na_jst_odmawia_bez_planu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Pusty wybór JST to odmowa z komunikatem PRZED planem i numerem: stara faktura nie podpowiada „nie”."""
    _zasiej_fakture_zrodlowa(baza_ksiegowa, ustawienia.cfg)
    odp = klient.post(
        "/faktury-sprzedaz/plany/podobna",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "pj",
            "numer_zrodlowy": "FV/2026/1",
            "data_wystawienia": "2026-10-05",
            "data_sprzedazy": "2026-10-06",
            "gv": "nie",
        },
    )
    assert odp.status_code == 400, odp.text
    assert "czy faktura dotyczy jednostki podrzędnej JST" in tekst_widoczny(odp.text)
    assert liczba(ustawienia, "SELECT count(*) FROM plan_faktury") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 1


@pokrywa_mutacje("zaplanuj_podobna")
def test_plan_podobnej_na_stronie_jst_tak_zapisuje_podmiot_w_planie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """„tak” przy JST niesie NIP i nazwę jednostki do planu, a GV „nie” nie dopuszcza podmiotu."""
    _zasiej_fakture_zrodlowa(baza_ksiegowa, ustawienia.cfg)
    odp = klient.post(
        "/faktury-sprzedaz/plany/podobna",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "pt",
            "numer_zrodlowy": "FV/2026/1",
            "data_wystawienia": "2026-10-05",
            "data_sprzedazy": "2026-10-06",
            "jst": "tak",
            "jst_nip": "1234563218",
            "jst_nazwa": "Gmina Testowa",
            "gv": "nie",
        },
    )
    assert odp.status_code == 200, odp.text
    assert "Plan nr 1 zapisany (stan: czeka)" in odp.text
    pola = json.loads(wiersze(ustawienia, "SELECT pola FROM plan_faktury")[0][0])
    assert (pola["jst"], pola["jst_nip"], pola["jst_nazwa"]) == (True, "1234563218", "Gmina Testowa")
    assert (pola["gv"], pola["gv_nip"], pola["gv_nazwa"]) == (False, None, None)


def test_formularz_planu_podobnej_na_stronie_startuje_od_wybierz(klient, csrf_sesji, ustawienia):
    """Pola JST i GV w formularzu „wystaw podobną” nie mają domyślnej odpowiedzi: pusty wybór „(wybierz)”."""
    odp = klient.get("/faktury-sprzedaz/plany")
    assert odp.status_code == 200, odp.text
    html = odp.text
    assert 'id="podobna-jst"' in html and 'id="podobna-gv"' in html
    assert html.count('<option value="">(wybierz)</option>') >= 2


def test_karta_planu_i_lista_szablonow_niosa_nip_jednostki_jak_wystawienie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Karta planu i podsumowanie szablonu pokazują „tak” z NIP i nazwą jednostki: te same zdania co CLI i okno.
    Ręcznie: NIP 1234563218 i „Gmina Testowa”, GV bez zmian na „nie”."""
    _wstaw_plan(baza_ksiegowa, pola={"jst": True, "jst_nip": "1234563218", "jst_nazwa": "Gmina Testowa"})
    szablon_id = _szablon_w_bazie(baza_ksiegowa)
    klient.post(
        f"/faktury-sprzedaz/szablony/{szablon_id}/znaczniki",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "zl",
            "jst": "tak", "jst_nip": "1234563218", "jst_nazwa": "Gmina Testowa",
            "gv": "nie", "gv_nip": "", "gv_nazwa": "",
        },
    )

    odp = klient.get("/faktury-sprzedaz/plany")
    assert odp.status_code == 200, odp.text
    widoczny = tekst_widoczny(odp.text)
    assert "JST: tak (NIP 1234563218, nazwa Gmina Testowa). GV: nie." in widoczny
    assert "Znaczniki JST i GV: JST tak (NIP 1234563218, nazwa Gmina Testowa); GV nie" in widoczny


def test_zmiana_znacznikow_szablonu_na_stronie_wymienia_plany_czekajace(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Wynik zapisu znaczników na stronie wymienia plany, które dostały nowy NIP; plan z tego szablonu czeka."""
    from eliczydlo.uslugi import kartoteka as uslugi_kartoteka
    from tests.conftest import kontekst_testowy

    szablon_id = _szablon_w_bazie(baza_ksiegowa)
    uslugi_kartoteka.przygotuj_plany_cykliczne(
        baza_ksiegowa, do_dnia=date(2026, 1, 5), kontekst=kontekst_testowy("plan na stronie")
    )
    odp = klient.post(
        f"/faktury-sprzedaz/szablony/{szablon_id}/znaczniki",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "zm",
            "jst": "tak", "jst_nip": "1234563218", "jst_nazwa": "Gmina Testowa",
            "gv": "nie", "gv_nip": "", "gv_nazwa": "",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "Plany czekające z tego szablonu dostały te odpowiedzi: nr 1." in tekst_widoczny(odp.text)
    pola_planu = json.loads(baza_ksiegowa.execute("SELECT pola FROM plan_faktury WHERE id = 1").fetchone()[0])
    assert pola_planu["jst_nip"] == "1234563218"


def test_wznowienie_planu_pokazuje_opis_z_wyniku_bez_surowego_json():
    """Zadanie `faktura_wznow_planu` niesie `WynikWznowienia.opis` (zdanie dla właściciela). Podsumowanie
    podaje to zdanie dosłownie, a nie pustą listę, która zostawiała tylko zwinięty JSON.
    Oczekiwane ręcznie: opis z wyniku, bez przeróbek."""
    from eliczydlo.web.podsumowania_zadan import podsumuj

    wynik = {"wynik": {"plan_id": 3, "stan": "wystawiana", "opis": "CO ZROBIĆ: ponów wysyłkę, potem wznów."}}
    assert podsumuj("faktura_wznow_planu", wynik) == ["CO ZROBIĆ: ponów wysyłkę, potem wznów."]
