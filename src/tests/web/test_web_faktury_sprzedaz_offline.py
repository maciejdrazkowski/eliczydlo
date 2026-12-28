"""Dosyłka i przypadek trybu offline ze strony Faktur sprzedaży.

Faktura offline powstaje przez usługę `uslugi.faktury.wystaw_i_zaksieguj` z
trybem `offline`, tak jak w oknie i w CLI, więc KPiR ma kolumnę 3 pustą, a
dosyłka ją uzupełnia. KSeF jest podstawiony: uwierzytelnienie i wysyłka to
atrapy, a sieci w testach nie ma (blokada gniazd z `conftest.py`).
"""

from __future__ import annotations

import csv
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from eliczydlo.bledy import KsefError
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import dosylka as ksef_dosylka
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.worker import petla
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tekst_widoczny
from tests.web.pomocnicze_miesiaca import wiersze

TOKEN_DOSYLKA = "token-dosylka-0123456789abcdef"
TOKEN_PRZYPADEK = "token-przypadek-0123456789abcdef"
TOKEN_PRZYPADEK_ODMOWA = "token-przypadek-odmowa-0123456789abcdef"
TOKEN_SRODOWISKO = "token-srodowisko-0123456789abcdef"
TOKEN_SRODOWISKO_ODMOWA = "token-srodowisko-odmowa-0123456789abcdef"
_NABYWCA_NIP = "1111111111"
_NR_KSEF = "WEB-OFFLINE-KSEF-0001"


class _WynikPrzyjety:
    """Atrapa wyniku wysyłki z KSeF (`ksef.wyslij.WynikWysylki`), przyjęta bez UPO."""

    session_ref = "WEB-OFFLINE-SESJA"
    nr_ksef = _NR_KSEF
    upo_ref = None
    upo_xml = None
    status_kod = 200
    status_opis = "ok"
    przyjeta = True
    odrzucona = False
    powod_odrzucenia = None


def _biala_lista(request: httpx.Request) -> httpx.Response:
    if "/api/search/nip/" not in request.url.path:
        raise AssertionError(f"Nieoczekiwane zapytanie w mocku: {request.method} {request.url.path}")
    return httpx.Response(
        200,
        json={
            "result": {
                "requestId": "WEB-OFFLINE-BL-1",
                "requestDateTime": "2026-08-25T09:00:00",
                "subject": {
                    "name": "Gmina Testowa",
                    "statusVat": "Czynny",
                    "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                    "accountNumbers": [],
                },
            }
        },
    )


def _zbuduj_dane(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip="1122003017", nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip=_NABYWCA_NIP, nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(nazwa="Usługa offline", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),
        ),
    )


def _faktura_offline(conn, cfg) -> int:
    """Faktura wystawiona offline przez usługę (z wpisem KPiR bez numeru KSeF)."""
    wstaw_rachunek_wlasny_domyslny(conn)
    if not kpir_model.czy_remanent_istnieje(conn, 2026, "poczatkowy"):
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient_bl:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst_testowy(),
            rok=2026,
            nabywca_nip=_NABYWCA_NIP,
            tryb="offline",
            http=klient_bl,
        )
    return int(wynik.wystawienie.faktura_id)


def _podstaw_ksef(monkeypatch) -> None:
    """Prawdziwa `SesjaKSeF` z tokenem ważnym w przyszłości, bo dosyłka czyta z niej
    ostrzeżenia; wysyłka i uwierzytelnienie są atrapami, więc sieci nie ma."""
    wazny = datetime.now(timezone.utc) + timedelta(hours=1)
    sesja = ksef_auth.SesjaKSeF(
        access_token=ksef_auth.TokenSesyjny("ACCESS", wazny),
        refresh_token=ksef_auth.TokenSesyjny("REFRESH", wazny),
    )
    monkeypatch.setattr(ksef_dosylka.ksef_auth, "uwierzytelnij", lambda *a, **k: sesja)
    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikPrzyjety()))


def _fraza(ustawienia) -> str:
    cfg = ustawienia.cfg
    return f"WYSLIJ {cfg.ksef_srodowisko_domyslne.upper()} {cfg.firma_nip}"


def test_lista_pokazuje_dosylke_z_frazą_środowiska(klient, csrf_sesji, ustawienia):
    odp = klient.get("/faktury-sprzedaz")
    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert "Doślij do KSeF" in tekst
    assert _fraza(ustawienia) in tekst


def test_dosylka_bez_frazy_potwierdzenia_nic_nie_zleca(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    odp = klient.post(
        "/faktury-sprzedaz/dosylka",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_DOSYLKA, "potwierdzenie": "tak"},
    )
    assert odp.status_code == 400
    assert wiersze(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == [(0,)]


@pokrywa_mutacje("wykonaj_ksef_dosylke")
def test_dosylka_przez_kolejke_nadaje_numer_ksef_i_uzupelnia_kolumne_3(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _podstaw_ksef(monkeypatch)

    odp = klient.post(
        "/faktury-sprzedaz/dosylka",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_DOSYLKA, "potwierdzenie": _fraza(ustawienia)},
    )
    assert odp.status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT rodzaj, parametry, stan FROM kolejka_zadan") == [
        ("ksef_dosylka", '{"srodowisko": "test"}', "oczekuje")
    ]

    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert wiersze(baza_ksiegowa, "SELECT nr_ksef FROM faktura_sprzedazy WHERE id = ?", faktura_id) == [(_NR_KSEF,)]
    assert wiersze(
        baza_ksiegowa,
        "SELECT kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
        faktura_id,
    ) == [(_NR_KSEF,)]


def test_przyjeta_faktura_bez_kolumny_3_zostaje_nadrobiona_przy_dosylce(baza_ksiegowa, ustawienia):
    """C218#1, drugi człon. KSeF przyjął fakturę, ale proces przerwano między zapisem wyniku dosyłki
    a domknięciem księgi: faktura jest 'przyjeta' z numerem KSeF, a kolumna 3 KPiR pusta. Dosyłka bierze tylko
    'offline', więc bez nadrabiania taka faktura zostaje bez numeru w księdze. Bieg dosyłki z pustą partią ma ją
    domknąć. Dane fikcyjne, numer KSeF z zestawu testów."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', nr_ksef = ? WHERE id = ?", (_NR_KSEF, faktura_id)
    )
    baza_ksiegowa.commit()
    zapytanie = (
        "SELECT kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?"
    )
    assert wiersze(baza_ksiegowa, zapytanie, faktura_id) == [(None,)]

    uslugi_ksef.dosylka_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
    )

    assert wiersze(baza_ksiegowa, zapytanie, faktura_id) == [(_NR_KSEF,)]


def test_druga_dosylka_na_tej_samej_stronie_zleca_nowe_zadanie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """C231#6: zakończona dosyłka oddaje stronie nowy token (hx-swap-oob). Kolejna faktura offline wysłana
    tą stroną idzie jako NOWE zadanie. Stary token z tymi samymi parametrami oddałby zakończone zadanie,
    a użytkownik uznałby fakturę za dosłaną. Dane fikcyjne: dwie faktury offline, bez sieci."""
    _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _podstaw_ksef(monkeypatch)
    odp = klient.post(
        "/faktury-sprzedaz/dosylka",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_DOSYLKA, "potwierdzenie": _fraza(ustawienia)},
    )
    assert odp.status_code == 200
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa).stan == "zakonczone"

    odpytanie = klient.get(f"/zadania/{TOKEN_DOSYLKA}?odnow=tok-dosylka")
    assert odpytanie.status_code == 200
    nowy = re.search(r'id="tok-dosylka" name="token_operacji" value="([^"]+)" hx-swap-oob', odpytanie.text)
    assert nowy is not None and nowy.group(1) != TOKEN_DOSYLKA

    _kolejna_faktura_offline(baza_ksiegowa, ustawienia.cfg)
    odp_druga = klient.post(
        "/faktury-sprzedaz/dosylka",
        data={"csrf": csrf_sesji, "token_operacji": nowy.group(1), "potwierdzenie": _fraza(ustawienia)},
    )
    assert odp_druga.status_code == 200
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa).stan == "zakonczone"
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM kolejka_zadan WHERE rodzaj = 'ksef_dosylka'") == [(2,)]


def _kolejna_faktura_offline(conn, cfg) -> int:
    """Druga faktura offline w bazie, w ktorej rachunek i remanent juz sa (`_faktura_offline` ich zakłada)."""
    with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient_bl:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst_testowy(),
            rok=2026,
            nabywca_nip=_NABYWCA_NIP,
            tryb="offline",
            http=klient_bl,
        )
    return int(wynik.wystawienie.faktura_id)


def test_blad_domkniecia_nie_przerywa_partii_i_wraca_w_wyniku(baza_ksiegowa, ustawienia, monkeypatch):
    """C218#1. KSeF przyjmuje obie faktury po 1230,00 zl (netto 1000,00 + VAT 230,00). Zapis eksportu po pierwszej
    rzuca OSError: druga faktura musi zostac wyslana i domknieta, a pierwsza wraca w wyniku z bledem domkniecia,
    zamiast przerywac partie wyjatkiem. Dane fikcyjne."""
    pierwsza = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    druga = _kolejna_faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _podstaw_ksef(monkeypatch)
    wywolania: list[int] = []

    def eksport_z_bledem_przy_pierwszym(*args, **kwargs):
        wywolania.append(1)
        if len(wywolania) == 1:
            raise OSError("dysk pelny")
        return []

    monkeypatch.setattr(uslugi_ksef, "eksportuj_po_zmianie", eksport_z_bledem_przy_pierwszym)

    pozycje = uslugi_ksef.dosylka_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
    )

    assert [p.dosylka.faktura_id for p in pozycje] == [pierwsza, druga]
    assert pozycje[0].blad_domkniecia is None
    assert pozycje[0].blad_eksportu is not None and "OSError" in pozycje[0].blad_eksportu
    assert pozycje[1].blad_domkniecia is None and pozycje[1].uzupelniono_teraz
    assert wiersze(baza_ksiegowa, "SELECT status FROM faktura_sprzedazy WHERE id = ?", druga) == [("przyjeta",)]


def test_wyjatek_wysylki_w_srodku_partii_oddaje_zapisane_pozycje(baza_ksiegowa, ustawienia, monkeypatch):
    """C218#1. Druga wysylka rzuca blad sieci. Pierwsza faktura jest juz przyjeta i domknieta, wiec wyjatek musi
    niesc jej pozycje (z kpir_wpis_id), a nie zgubic ja. Dane fikcyjne."""
    pierwsza = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _kolejna_faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _podstaw_ksef(monkeypatch)
    wyslane: list[int] = []

    def wyslij_druga_pada(*args, **kwargs):
        wyslane.append(1)
        if len(wyslane) == 2:
            raise httpx.ConnectError("brak polaczenia")
        return _WynikPrzyjety()

    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(wyslij_druga_pada))

    with pytest.raises(uslugi_ksef.DosylkaPrzerwanaError) as blad:
        uslugi_ksef.dosylka_i_eksportuj(
            ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
        )

    assert [p.dosylka.faktura_id for p in blad.value.pozycje] == [pierwsza]
    assert blad.value.pozycje[0].kpir_wpis_id is not None
    assert wiersze(baza_ksiegowa, "SELECT kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_id = ?", pierwsza) == [(_NR_KSEF,)]


def test_odmowa_przed_wysylka_zostaje_pierwotnym_kodem(baza_ksiegowa, ustawienia, monkeypatch):
    """E088. Otwarta próba blokuje dosyłkę przed pierwszą wysyłką: nic nie poszło, więc wyjątek nie jest
    opakowany w `DosylkaPrzerwanaError` i zachowuje kod odmowy. Dane fikcyjne."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    numer = wiersze(baza_ksiegowa, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", faktura_id)[0][0]
    _podstaw_ksef(monkeypatch)
    with transakcja(baza_ksiegowa):
        ksef_proba.otworz_probe(baza_ksiegowa, faktura_id, numer, "test")

    with pytest.raises(KsefError) as blad:
        uslugi_ksef.dosylka_i_eksportuj(
            ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
        )

    assert not isinstance(blad.value, uslugi_ksef.DosylkaPrzerwanaError)
    assert blad.value.kod == "ksef.nierozstrzygnieta_wysylka"


def test_blad_na_drugiej_fakturze_podaje_pierwsza_z_numerem_ksef(baza_ksiegowa, ustawienia, monkeypatch):
    """E088. Pierwsza faktura jest już w KSeF z numerem, druga kończy się błędem sieci. Strona i okno widzą tylko
    komunikat wyjątku, więc musi on nieść numer pierwszej i wskazać otwartą próbę drugiej bez rady o ponowieniu."""
    pierwsza = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _kolejna_faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _podstaw_ksef(monkeypatch)
    wyslane: list[int] = []

    def wyslij_druga_pada(*args, **kwargs):
        wyslane.append(1)
        if len(wyslane) == 2:
            raise httpx.ConnectError("brak polaczenia")
        return _WynikPrzyjety()

    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(wyslij_druga_pada))
    with pytest.raises(uslugi_ksef.DosylkaPrzerwanaError) as blad:
        uslugi_ksef.dosylka_i_eksportuj(
            ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
        )

    numer_pierwszej = wiersze(baza_ksiegowa, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", pierwsza)[0][0]
    komunikat = str(blad.value)
    assert f"{numer_pierwszej} (numer KSeF {_NR_KSEF})" in komunikat
    assert "ksef rozstrzygnij --proba" in komunikat
    assert "Ponów" not in komunikat


def test_blad_pdf_nie_jest_bledem_kolumny_3(baza_ksiegowa, ustawienia, monkeypatch):
    """E088. Błąd zapisu PDF po przyjęciu numeru KSeF nie udaje błędu kolumny 3: kolumna jest zapisana, a odmowa
    PDF-u wraca w wizualizacji i idzie do dziennika, skąd `faktury dokoncz-ksiegowanie` odtworzy dokument."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _podstaw_ksef(monkeypatch)

    def pdf_z_bledem(*args, **kwargs):
        raise OSError("dysk pełny")

    monkeypatch.setattr(uslugi_faktury, "odswiez_wizualizacje", pdf_z_bledem)
    (pozycja,) = uslugi_ksef.dosylka_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
    )

    assert pozycja.blad_domkniecia is None and pozycja.blad_eksportu is None
    assert pozycja.wizualizacja.powod_odmowy is not None and "OSError" in pozycja.wizualizacja.powod_odmowy
    assert wiersze(baza_ksiegowa, "SELECT kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_id = ?", faktura_id) == [(_NR_KSEF,)]
    assert wiersze(
        baza_ksiegowa,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_dosylka_ksef.nie_dokonczono'",
    ) == [(1,)]


def test_blad_eksportu_zostawia_kolumne_3_i_nazywa_droge_naprawy(baza_ksiegowa, ustawienia, monkeypatch):
    """E088. Kolumna 3 jest zapisana, więc dosyłka jej nie ponowi. Eksport KPiR ma w komunikacie drogę, która
    naprawdę działa: `faktury dokoncz-ksiegowanie`, czyli odtworzenie z dziennika bez wysyłki."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _podstaw_ksef(monkeypatch)

    def eksport_pada(*args, **kwargs):
        raise OSError("eksport zablokowany")

    monkeypatch.setattr(uslugi_ksef, "eksportuj_po_zmianie", eksport_pada)
    (pozycja,) = uslugi_ksef.dosylka_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
    )

    assert pozycja.blad_domkniecia is None
    assert pozycja.blad_eksportu is not None and "eksport KPiR NIE wykonany" in pozycja.blad_eksportu
    assert f"faktury dokoncz-ksiegowanie --faktura {faktura_id}" in pozycja.blad_eksportu
    assert wiersze(baza_ksiegowa, "SELECT kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_id = ?", faktura_id) == [(_NR_KSEF,)]


def test_blad_kolumny_3_nadrabia_nastepna_dosylka(baza_ksiegowa, ustawienia, monkeypatch):
    """E088. Zapis kolumny 3 nie powiódł się: kolumna zostaje pusta, a następna dosyłka ją nadrabia, tak jak
    obiecuje komunikat."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _podstaw_ksef(monkeypatch)
    oryginalny = kpir_zamkniecie.uzupelnij_nr_ksef

    def kolumna_3_pada(*args, **kwargs):
        raise OSError("zapis kolumny 3")

    monkeypatch.setattr(kpir_zamkniecie, "uzupelnij_nr_ksef", kolumna_3_pada)
    (pierwsza,) = uslugi_ksef.dosylka_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
    )
    assert pierwsza.blad_domkniecia is not None and "zapis kolumny 3" in pierwsza.blad_domkniecia
    assert wiersze(baza_ksiegowa, "SELECT kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_id = ?", faktura_id) == [(None,)]

    monkeypatch.setattr(kpir_zamkniecie, "uzupelnij_nr_ksef", oryginalny)
    # Udane nadrobienie nie daje pozycji wyniku: wynik niesie tylko błędy nadrabiania, a CLI wypisuje
    # pozycję z `nadrobienie` jako BŁĄD. Dowodem nadrobienia jest kolumna 3 niżej.
    assert (
        uslugi_ksef.dosylka_i_eksportuj(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test")
        == []
    )
    assert wiersze(baza_ksiegowa, "SELECT kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_id = ?", faktura_id) == [(_NR_KSEF,)]


def test_domkniecie_po_numerze_z_sesji_uzupelnia_kolumne_3(baza_ksiegowa, ustawienia):
    """C218#3. Wysyłka dała status 'wyslana' bez numeru, a numer dojechał z sesji. Wpis KPiR już istnieje, więc
    kolumnę 3 uzupełnia dopiero `domknij_ksiegi_po_numerze`, bez ponownej wysyłki. Dane fikcyjne, numer z zestawu testów."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET status = 'wyslana', nr_ksef = ? WHERE id = ?", (_NR_KSEF, faktura_id)
    )
    baza_ksiegowa.commit()
    zapytanie = (
        "SELECT kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?"
    )
    assert wiersze(baza_ksiegowa, zapytanie, faktura_id) == [(None,)]

    wynik = uslugi_ksef.domknij_ksiegi_po_numerze(
        ustawienia.cfg, baza_ksiegowa, faktura_id, kontekst=kontekst_testowy()
    )

    assert wynik.blad is None and wynik.uzupelniono_teraz
    assert wiersze(baza_ksiegowa, zapytanie, faktura_id) == [(_NR_KSEF,)]


def test_domkniecie_eksportuje_rok_wpisu_kpir_a_nie_rok_z_numeru(baza_ksiegowa, ustawienia):
    """C218#4. Usługa wykonana 31.12.2026, faktura wystawiona 4.01.2027 nosi numer z 2027 roku, a wpis KPiR
    jest w 2026, bo dzień przychodu wynika z daty sprzedaży. Domknięcie po numerze KSeF ma eksportować rok
    wpisu, czyli `kpir-2026.csv`, a nie rok z numeru faktury (`kpir-2027.csv`)."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET status = 'wyslana', nr_ksef = ?, numer = 'FV/2027/1' WHERE id = ?",
        (_NR_KSEF, faktura_id),
    )
    baza_ksiegowa.commit()
    assert wiersze(
        baza_ksiegowa,
        "SELECT rok FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
        faktura_id,
    ) == [(2026,)]

    wynik = uslugi_ksef.domknij_ksiegi_po_numerze(
        ustawienia.cfg, baza_ksiegowa, faktura_id, kontekst=kontekst_testowy()
    )

    nazwy = {sciezka.name for sciezka in wynik.eksport}
    assert "kpir-2026.csv" in nazwy
    assert "kpir-2027.csv" not in nazwy


@pokrywa_mutacje("zadeklaruj_przypadek_offline")
def test_przypadek_ze_strony_zapisuje_kolumny_faktury_i_dziennik(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/przypadek",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_PRZYPADEK,
            "offline_przypadek": "awaria",
            "zakonczono": "2026-08-25",
        },
    )
    assert odp.status_code == 200
    assert "Termin dosyłki" in tekst_widoczny(odp.text)
    assert wiersze(
        baza_ksiegowa,
        "SELECT offline_przypadek, offline_przypadek_zakonczono FROM faktura_sprzedazy WHERE id = ?",
        faktura_id,
    ) == [("awaria", "2026-08-25")]
    assert wiersze(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_offline_przypadek' AND encja = 'faktura_sprzedazy'",
    ) == [(1,)]


@pokrywa_mutacje("zadeklaruj_przypadek_offline")
def test_odmowa_przypadku_wraca_409_i_nic_nie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/przypadek",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_PRZYPADEK_ODMOWA,
            "offline_przypadek": "",
            "zakonczono": "",
        },
    )
    assert odp.status_code == 409
    assert "niczego nie zmienia" in tekst_widoczny(odp.text)
    assert wiersze(
        baza_ksiegowa,
        "SELECT offline_przypadek, offline_przypadek_zakonczono FROM faktura_sprzedazy WHERE id = ?",
        faktura_id,
    ) == [(None, None)]
    assert wiersze(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_offline_przypadek'",
    ) == [(0,)]

    # Odmowa nic nie zablokowała: poprawiony przypadek tym samym tokenem zapisuje się, a nie wraca jako powtórka.
    poprawiony = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/przypadek",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_PRZYPADEK_ODMOWA,
            "offline_przypadek": "awaria",
            "zakonczono": "2026-08-25",
        },
    )
    assert "nic nie zapisano drugi raz" not in tekst_widoczny(poprawiony.text)
    assert wiersze(
        baza_ksiegowa,
        "SELECT offline_przypadek, offline_przypadek_zakonczono FROM faktura_sprzedazy WHERE id = ?",
        faktura_id,
    ) == [("awaria", "2026-08-25")]


@pokrywa_mutacje("ustaw_srodowisko_offline")
def test_srodowisko_offline_odmowa_zwalnia_token_do_poprawki(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Środowisko spoza test/prod to odmowa przed zapisem: poprawione środowisko tym samym tokenem zapisuje się."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    numer = wiersze(baza_ksiegowa, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", faktura_id)[0][0]
    adres = f"/faktury-sprzedaz/{faktura_id}/srodowisko-offline"
    token = "srodowisko-zwolnienie-0001"

    # Zmiana zapisanego środowiska 'test' wymaga napisu, więc strona podaje go także przy błędnym środowisku.
    klient.post(
        adres,
        data={
            "csrf": csrf_sesji, "token_operacji": token, "srodowisko": "staging",
            "potwierdzenie": f"ZMIEN ŚRODOWISKO {numer} Z test NA staging",
        },
    )

    poprawna = klient.post(
        adres,
        data={
            "csrf": csrf_sesji, "token_operacji": token, "srodowisko": "prod",
            "potwierdzenie": f"ZMIEN ŚRODOWISKO {numer} Z test NA prod",
        },
    )
    assert poprawna.status_code == 200, poprawna.text
    assert wiersze(baza_ksiegowa, "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", faktura_id) == [
        ("prod",)
    ]


@pokrywa_mutacje("ustaw_srodowisko_offline")
def test_srodowisko_offline_ze_strony_zapisuje_kolumne_i_dziennik(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Wiersz sprzed migracji 0277 nie ma środowiska: strona zapisuje je i dokłada wpis do dziennika."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    baza_ksiegowa.execute("UPDATE faktura_sprzedazy SET srodowisko_offline = NULL WHERE id = ?", (faktura_id,))
    baza_ksiegowa.commit()

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/srodowisko-offline",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_SRODOWISKO, "srodowisko": "prod"},
    )
    assert odp.status_code == 200
    assert "zapisano środowisko prod" in tekst_widoczny(odp.text)
    assert wiersze(
        baza_ksiegowa, "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", faktura_id
    ) == [("prod",)]
    assert wiersze(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_srodowisko_offline_ustawione'",
    ) == [(1,)]
    # Formularz idzie zwykłym POST-em. Z `hx-post` htmx wstawiłby całą stronę w środek strony.
    assert f'hx-post="/faktury-sprzedaz/{faktura_id}/srodowisko-offline"' not in odp.text
    assert f'action="/faktury-sprzedaz/{faktura_id}/srodowisko-offline"' in odp.text


def test_podsumowanie_dosylki_pokazuje_pominiete_faktury():
    """Partia dosyłki z fakturą bez środowiska: strona pokazuje `POMINIĘTO` z powodem i pozycję wysłaną,
    a nie samo „wykonane” z JSON-em. Przed poprawką rodzaj `ksef_dosylka` nie miał podsumowania.

    MUTACJA-DOWOD: bez wpisu `ksef_dosylka` w PODSUMOWANIA `podsumuj` zwraca pustą listę."""
    from eliczydlo.web.podsumowania_zadan import podsumuj

    wynik = {"wynik": [
        {"dosylka": {"faktura_id": 1, "numer": "FV/2026/1", "nr_ksef": None, "status": "pominieta",
                     "powod_odrzucenia": None, "powod_pominiecia": "nie ma zapisanego środowiska KSeF",
                     "ostrzezenia_bezpieczenstwa": []}},
        {"dosylka": {"faktura_id": 2, "numer": "FV/2026/2", "nr_ksef": "KSEF-2", "status": "przyjeta",
                     "powod_odrzucenia": None, "powod_pominiecia": None,
                     "ostrzezenia_bezpieczenstwa": []}},
    ]}

    assert podsumuj("ksef_dosylka", wynik) == [
        "POMINIĘTO fakturę FV/2026/1 (id=1): nie ma zapisanego środowiska KSeF",
        "Faktura FV/2026/2: status przyjeta, numer KSeF: KSEF-2.",
    ]


@pokrywa_mutacje("ustaw_srodowisko_offline")
def test_zapisanego_srodowiska_strona_poprawia_dopoki_offline(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Faktura offline ma już środowisko 'test' (zapisane przy wystawieniu). Zmiana na 'prod' wymaga potwierdzenia:
    bez napisu strona odmawia 400 i pokazuje stare i nowe środowisko, nic nie zapisuje. Z napisem zapis idzie
    i wpis idzie do dziennika."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    numer = wiersze(baza_ksiegowa, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", faktura_id)[0][0]

    bez_napisu = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/srodowisko-offline",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_SRODOWISKO, "srodowisko": "prod"},
    )
    assert bez_napisu.status_code == 400
    assert "stare test, nowe prod" in tekst_widoczny(bez_napisu.text)
    assert f"ZMIEN ŚRODOWISKO {numer} Z test NA prod" in tekst_widoczny(bez_napisu.text)
    assert wiersze(
        baza_ksiegowa, "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", faktura_id
    ) == [("test",)]

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/srodowisko-offline",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN_SRODOWISKO, "srodowisko": "prod",
            "potwierdzenie": f"ZMIEN ŚRODOWISKO {numer} Z test NA prod",
        },
    )
    assert odp.status_code == 200
    assert "zapisano środowisko prod" in tekst_widoczny(odp.text)
    assert wiersze(
        baza_ksiegowa, "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", faktura_id
    ) == [("prod",)]
    assert wiersze(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_srodowisko_offline_ustawione'",
    ) == [(1,)]


def test_karta_offline_pokazuje_zapisane_srodowisko_nad_wyborem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Faktura offline ma zapisane środowisko 'test'. Karta pokazuje je nad wyborem i nie mówi, że go brakuje.
    Bez tego użytkownik wybrałby 'prod', nadpisał zapis, a dosyłka wysłałaby fakturę do produkcyjnego KSeF."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)

    strona = klient.get(f"/faktury-sprzedaz/{faktura_id}")

    assert strona.status_code == 200
    assert "Zapisane środowisko tej faktury: test." in strona.text
    assert "Faktura sprzed migracji 0277" not in strona.text
    assert f'action="/faktury-sprzedaz/{faktura_id}/srodowisko-offline"' in strona.text


@pokrywa_mutacje("ustaw_srodowisko_offline")
def test_srodowisko_offline_strona_odmawia_po_wyslaniu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Po wysyłce (status 'przyjeta') środowiska nie zmienia się: odmowa wraca 409 z przyczyną i nic nie zapisuje."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    numer = wiersze(baza_ksiegowa, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", faktura_id)[0][0]
    baza_ksiegowa.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (faktura_id,))
    baza_ksiegowa.commit()

    # Zmiana z 'test' na 'prod' niesie napis potwierdzenia, więc trasa przepuszcza ją do usługi, która odmawia po stanie.
    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/srodowisko-offline",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN_SRODOWISKO_ODMOWA, "srodowisko": "prod",
            "potwierdzenie": f"ZMIEN ŚRODOWISKO {numer} Z test NA prod",
        },
    )
    assert odp.status_code == 409
    assert "czekających na dosyłkę" in tekst_widoczny(odp.text)
    assert wiersze(
        baza_ksiegowa, "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", faktura_id
    ) == [("test",)]


class _WynikOdrzucony(_WynikPrzyjety):
    """Atrapa wyniku, w którym KSeF odrzuca fakturę przy wysyłce (`WynikWysylki.odrzucona`), bez numeru KSeF."""

    nr_ksef = None
    przyjeta = False
    odrzucona = True
    powod_odrzucenia = "Nieprawidłowy NIP nabywcy"


_REJESTR_VAT = "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?"
#: Nagłówek kolumny 9 w `kpir-{rok}.csv` (nazwa z `kpir.kolumny`, nie nazwa pola w bazie).
_NAGLOWEK_KOL9 = "Wartość sprzedanych towarów i usług"


def _saldo_kpir(conn, faktura_id: int) -> Decimal:
    """Suma kolumn 9 i 10 wszystkich wpisów KPiR tej faktury, z ujemnymi storno."""
    saldo = Decimal("0")
    zapytanie = (
        "SELECT kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody "
        "FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?"
    )
    for kol9, kol10 in conn.execute(zapytanie, (faktura_id,)).fetchall():
        saldo += Decimal(str(kol9)) + Decimal(str(kol10))
    return saldo


def test_odrzucona_przy_dosylce_zdejmuje_ujecie_z_kpir_i_rejestru(baza_ksiegowa, ustawienia, monkeypatch):
    """C082#3. Faktura offline (500,00 zł netto, zwolniona) jest w KPiR i w rejestrze VAT od wystawienia.
    KSeF odrzuca ją przy dosyłce: w tej samej transakcji zdejmuje się ujęcie, czyli storno w KPiR i usunięcie
    wiersza rejestru. Ręcznie: przychód 500,00 zł plus storno -500,00 zł daje saldo 0,00 zł, a rejestr traci wiersz."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    assert _saldo_kpir(baza_ksiegowa, faktura_id) == Decimal("500.00")
    assert wiersze(baza_ksiegowa, _REJESTR_VAT, faktura_id) == [(1,)]
    _podstaw_ksef(monkeypatch)
    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikOdrzucony()))

    pozycje = uslugi_ksef.dosylka_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
    )

    assert [p.dosylka.status for p in pozycje] == ["odrzucona"]
    assert wiersze(baza_ksiegowa, "SELECT status FROM faktura_sprzedazy WHERE id = ?", faktura_id) == [("odrzucona",)]
    assert _saldo_kpir(baza_ksiegowa, faktura_id) == Decimal("0")
    assert wiersze(baza_ksiegowa, _REJESTR_VAT, faktura_id) == [(0,)]
    # Eksport idzie za storno: w pliku KPiR roku wpisu suma kolumny 9 wynosi zero, a 500,00 zl znika.
    (plik_kpir,) = [p for p in pozycje[0].eksport if p.name == "kpir-2026.csv"]
    with plik_kpir.open(newline="", encoding="utf-8") as plik:
        kol9 = [Decimal(w[_NAGLOWEK_KOL9]) for w in csv.DictReader(plik) if w[_NAGLOWEK_KOL9]]
    assert sum(kol9, Decimal("0")) == Decimal("0")


def test_zamkniety_miesiac_kpir_nie_zatrzymuje_wysylki(baza_ksiegowa, ustawienia, monkeypatch):
    """C082#3. Miesiąc KPiR faktury (08.2026) jest zamknięty. Wysyłka nie zależy od storna (art. 106nda ust. 2
    ustawy o VAT: najpóźny następnego dnia roboczego), więc faktura idzie do KSeF i zostaje przyjęta. Bez poprawki
    wynik był 'pominieta', a status 'offline', więc test jest czerwony."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    baza_ksiegowa.execute("INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir) VALUES ('2026-08', 'test')")
    baza_ksiegowa.commit()
    _podstaw_ksef(monkeypatch)
    wysylki: list[int] = []

    def wyslij_zliczajac(*args, **kwargs):
        wysylki.append(1)
        return _WynikPrzyjety()

    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(wyslij_zliczajac))

    pozycje = uslugi_ksef.dosylka_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
    )

    assert wysylki == [1]
    assert [p.dosylka.status for p in pozycje] == ["przyjeta"]
    assert wiersze(baza_ksiegowa, "SELECT status FROM faktura_sprzedazy WHERE id = ?", faktura_id) == [("przyjeta",)]
    assert _saldo_kpir(baza_ksiegowa, faktura_id) == Decimal("500.00")


def test_odrzucenie_przy_zamknietym_miesiacu_zostawia_ujecie_i_pozycje_w_skrzynce(
    baza_ksiegowa, ustawienia, monkeypatch
):
    """C082#3. Miesiąc KPiR faktury (08.2026) jest zamknięty, a KSeF odrzuca fakturę przy dosyłce. Odrzucenie
    zapisuje się (status 'odrzucona'), ale storno nie wchodzi do zamkniętego miesiąca: KPiR zostaje na 500,00 zł,
    wiersz rejestru na miejscu. Powód idzie do wyniku i dziennika, a Skrzynka pokazuje pozycję wysokiej wagi.
    Bez poprawki odmowa storna cofała odrzucenie, więc test jest czerwony."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    baza_ksiegowa.execute("INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir) VALUES ('2026-08', 'test')")
    baza_ksiegowa.commit()
    _podstaw_ksef(monkeypatch)
    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikOdrzucony()))

    pozycje = uslugi_ksef.dosylka_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
    )

    assert [p.dosylka.status for p in pozycje] == ["odrzucona"]
    assert wiersze(baza_ksiegowa, "SELECT status FROM faktura_sprzedazy WHERE id = ?", faktura_id) == [("odrzucona",)]
    assert _saldo_kpir(baza_ksiegowa, faktura_id) == Decimal("500.00")
    assert wiersze(baza_ksiegowa, _REJESTR_VAT, faktura_id) == [(1,)]
    powod = pozycje[0].dosylka.storno_nieudane
    assert powod is not None and "zamkniętym miesiącu" in powod
    assert wiersze(
        baza_ksiegowa,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?",
        "faktura_storno_odrzuconej_nieudane",
    ) == [(1,)]
    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_odrzuconych_w_ksiegach(baza_ksiegowa)] == [
        f"odrzucona-w-ksiegach:{faktura_id}"
    ]


def test_wyslany_jpk_przy_dosylce_zostawia_ujecie_w_kpir_i_rejestrze(baza_ksiegowa, ustawienia, monkeypatch):
    """A-1 JDG: faktura offline (500,00 zł netto, zwolniona) w okresie 08.2026, za który JPK_V7M jest już wysłany.
    KSeF odrzuca ją przy dosyłce: odrzucenie zostaje, storno odmawia z okresem i złożonym JPK, wpis KPiR na 500,00 zł
    i wiersz rejestru zostają, a Skrzynka pokazuje pozycję. Bez poprawki storno zdejmowało ujęcie, więc test jest czerwony."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    (okres,) = wiersze(baza_ksiegowa, "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", faktura_id)[0]
    # Wysyłka wskazuje deklarację okresu (FK `jpk_v7m_wysylka.okres`), więc okres JPK_V7M jest najpierw zapisany.
    baza_ksiegowa.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'v7m.xml', '0', '0', '0', '0', '0', '0')",
        (okres,),
    )
    baza_ksiegowa.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status) "
        "VALUES (?, 'dane_autoryzujace', 'prod', 'przetworzone')",
        (okres,),
    )
    baza_ksiegowa.commit()
    _podstaw_ksef(monkeypatch)
    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikOdrzucony()))

    pozycje = uslugi_ksef.dosylka_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
    )

    assert [p.dosylka.status for p in pozycje] == ["odrzucona"]
    assert wiersze(baza_ksiegowa, "SELECT status FROM faktura_sprzedazy WHERE id = ?", faktura_id) == [("odrzucona",)]
    powod = pozycje[0].dosylka.storno_nieudane
    # Wspólna reguła `okres_zamkniety_jpk` wymienia okres i złożenie JPK, a nie typ pliku ani status.
    assert powod is not None and f"JPK obejmujący {okres}" in powod and "jest złożony" in powod
    assert _saldo_kpir(baza_ksiegowa, faktura_id) == Decimal("500.00")
    assert wiersze(baza_ksiegowa, _REJESTR_VAT, faktura_id) == [(1,)]
    assert wiersze(
        baza_ksiegowa,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?",
        "faktura_storno_odrzuconej_nieudane",
    ) == [(1,)]
    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_odrzuconych_w_ksiegach(baza_ksiegowa)] == [
        f"odrzucona-w-ksiegach:{faktura_id}"
    ]


def test_odrzucona_z_bledem_eksportu_nie_udaje_bledu_kolumny_3(baza_ksiegowa, ustawienia, monkeypatch):
    """Y16-07. Faktura offline odrzucona przy dosyłce, a eksport KPiR po odrzuceniu pada (`OSError: zajęty`).
    Błąd idzie w `blad_eksportu` ze zdaniem, które polecenie uruchomić. `blad_domkniecia` zostaje pusty, bo odrzucona
    faktura nie ma numeru KSeF i następna dosyłka kolumny 3 nie nadrobi. Przed poprawką błąd szedł w `blad_domkniecia`."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _podstaw_ksef(monkeypatch)
    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikOdrzucony()))

    def eksport_zajety(*args, **kwargs):
        raise OSError("zajęty")

    monkeypatch.setattr(uslugi_ksef, "eksportuj_po_zmianie", eksport_zajety)

    pozycje = uslugi_ksef.dosylka_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test"
    )

    assert [p.dosylka.status for p in pozycje] == ["odrzucona"]
    assert wiersze(baza_ksiegowa, "SELECT status FROM faktura_sprzedazy WHERE id = ?", faktura_id) == [("odrzucona",)]
    assert pozycje[0].blad_domkniecia is None
    assert pozycje[0].blad_eksportu is not None
    assert "zajęty" in pozycje[0].blad_eksportu
    assert "`kpir eksportuj ksiega --rok 2026`" in pozycje[0].blad_eksportu
    assert "`rejestr-vat eksportuj-sprzedaz`" in pozycje[0].blad_eksportu
    assert "kolumna 3" not in pozycje[0].blad_eksportu


TOKEN_ZDEJMIJ_UJECIE = "token-zdejmij-ujecie-0123456789abcdef"


@pokrywa_mutacje("zdejmij_ujecie_odrzuconej")
def test_zdejmij_ujecie_ze_strony_zdejmuje_ujecie_odrzuconej_faktury(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Y13-25. Odrzucona przy dosyłce faktura offline, której storno padło: ujęcie stoi. Strona zdejmuje je jednym
    przyciskiem: saldo KPiR wraca do zera, wiersz rejestru VAT znika, a odpowiedź mówi, że sprzedaż się odbyła.
    Przed poprawką strona nie miała tej akcji, więc POST kończył się 404."""
    faktura_id = _faktura_offline(baza_ksiegowa, ustawienia.cfg)
    _podstaw_ksef(monkeypatch)
    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikOdrzucony()))
    oryginalny_storno = uslugi_ksef._storno_przy_odrzuceniu

    def storno_pada(*args, **kwargs):
        raise RuntimeError("zamknięty miesiąc KPiR")

    monkeypatch.setattr(uslugi_ksef, "_storno_przy_odrzuceniu", storno_pada)
    uslugi_ksef.dosylka_i_eksportuj(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy(), srodowisko="test")
    assert _saldo_kpir(baza_ksiegowa, faktura_id) == Decimal("500.00")

    monkeypatch.setattr(uslugi_ksef, "_storno_przy_odrzuceniu", oryginalny_storno)
    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/zdejmij-ujecie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_ZDEJMIJ_UJECIE},
    )

    assert odp.status_code == 200
    assert "zdjęte" in tekst_widoczny(odp.text)
    assert _saldo_kpir(baza_ksiegowa, faktura_id) == Decimal("0")
    assert wiersze(baza_ksiegowa, _REJESTR_VAT, faktura_id) == [(0,)]
