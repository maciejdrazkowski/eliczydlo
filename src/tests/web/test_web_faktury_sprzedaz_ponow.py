"""Ponowienie wysyłki szkicu z zamkniętą próbą ze strony Faktur sprzedaży.

Szkic, którego próba wysyłki została zamknięta jako nie doszła, wysyła się ponownie DOKŁADNIE tym samym XML
(`faktury.wystaw.ponow_wysylke_zapisanej`). Strona zleca to przez kolejkę (rodzaj `ksef_ponow_wysylke`), jak
dosyłkę. KSeF jest atrapą: uwierzytelnienie i wysyłka są podstawione, sieci nie ma.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from eliczydlo.bledy import KsefError
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.uslugi import kolejka
from eliczydlo.web import podsumowania_zadan
from eliczydlo.worker import petla
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tekst_widoczny
from tests.web.pomocnicze_miesiaca import wiersze

TOKEN_PONOW = "token-ponow-0123456789abcdef"
_NABYWCA_NIP = "1111111111"
_NR_KSEF = "WEB-PONOW-KSEF-0001"


class _ProcesZabityWTrakcieZadania(RuntimeError):
    """Atrapa za zerwane połączenie po zapisie zamiaru wysyłki, przed poznaniem wyniku."""


def _biala_lista(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "result": {
                "requestId": "WEB-PONOW-BL-1",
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
    # JST i GV bez odpowiedzi to odmowa przed numerem (reguła 5), więc scena odpowiada „nie” jak pozostałe testy FA(3).
    return DaneFaktury(
        jst=False,
        gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip="1122003017", nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip=_NABYWCA_NIP, nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),
        ),
    )


@pytest.fixture
def wysylki(monkeypatch) -> list[bytes]:
    """Każde żądanie wysyłki (bajty XML). Pierwsze pada zerwaniem, kolejne przyjmuje KSeF."""
    zapisane: list[bytes] = []
    monkeypatch.setattr(
        ksef_auth, "uwierzytelnij", lambda *_a, **_k: SimpleNamespace(ostrzezenia_bezpieczenstwa=())
    )

    def _wyslij(_base_url, _sesja, xml_bytes, client=None, conn=None):
        zapisane.append(xml_bytes)
        if len(zapisane) == 1:
            raise _ProcesZabityWTrakcieZadania("połączenie z KSeF zerwane")
        return ksef_wyslij.WynikWysylki(
            session_ref="WEB-PONOW-SESJA",
            nr_ksef=_NR_KSEF,
            upo_ref=None,
            upo_xml=None,
            status_kod=200,
            status_opis="OK",
        )

    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij))
    return zapisane


def _szkic_bez_proby(conn, cfg, monkeypatch) -> int:
    """Szkic, którego logowanie padło przed zapisem zamiaru: nie ma żadnej próby."""
    wstaw_rachunek_wlasny_domyslny(conn)

    def _brak_sieci(*_a, **_k):
        raise httpx.ConnectError("brak połączenia")

    monkeypatch.setattr(ksef_auth, "uwierzytelnij", _brak_sieci)
    with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient_bl:
        with pytest.raises(KsefError):
            faktury_wystaw.wystaw(
                cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NABYWCA_NIP, tryb="online", srodowisko="test",
                http=klient_bl,
            )
    return int(conn.execute("SELECT id FROM faktura_sprzedazy").fetchone()[0])


def _szkic_z_zamknieta_proba(conn, cfg, wysylki, monkeypatch) -> int:
    """Pierwsza wysyłka pada bez wyniku, człowiek zamyka próbę jako nie doszła. Zwraca id faktury."""
    wstaw_rachunek_wlasny_domyslny(conn)
    # JDG: KPiR wymaga remanentu początkowego roku. Zwykłe wystawienie odmawia bez niego przed numerem, a ponowienie
    # sprawdza to samo przed wysyłką, więc scena ma remanent tak jak prawdziwy użytkownik.
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient_bl:
        with pytest.raises(_ProcesZabityWTrakcieZadania):
            faktury_wystaw.wystaw(
                cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NABYWCA_NIP, tryb="online", srodowisko="test",
                http=klient_bl,
            )
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn,
        proba_id,
        doszla=False,
        uzasadnienie="sprawdzono w aplikacji KSeF: faktury nie ma",
        potwierdzono=True,
    )
    return int(conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0])


def test_szkic_bez_proby_nie_ma_ponowienia_i_nie_zleca_wysylki(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    faktura_id = _szkic_bez_proby(baza_ksiegowa, ustawienia.cfg, monkeypatch)

    strona = klient.get(f"/faktury-sprzedaz/{faktura_id}")
    assert strona.status_code == 200
    assert "Ponów wysyłkę" not in tekst_widoczny(strona.text)

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/ponow-wysylke",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_PONOW, "potwierdzenie": "PONOW TEST FV/2026/1"},
    )
    assert odp.status_code == 400
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM kolejka_zadan") == [(0,)]


def test_szkic_bez_proby_pokazuje_zamkniecie_z_fraza_bez_srodowiska(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, wysylki, monkeypatch
):
    """Szkic bez próby ma formularz zamknięcia z frazą `ZAMKNIJ SZKIC NUMER`: nie ma środowiska, bo do KSeF nic nie
    wyszło. Zlecenie z tą frazą idzie do kolejki i nie wysyła faktury."""
    faktura_id = _szkic_bez_proby(baza_ksiegowa, ustawienia.cfg, monkeypatch)

    strona = klient.get(f"/faktury-sprzedaz/{faktura_id}")
    tekst = tekst_widoczny(strona.text)
    assert "Zamknij szkic" in tekst
    assert "ZAMKNIJ SZKIC FV/2026/1" in tekst
    assert "ZAMKNIJ SZKIC TEST" not in tekst
    assert "Środowisko próby" not in tekst

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/zamknij-szkic",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_ZAMKNIJ_BEZ_PROBY,
            "uzasadnienie": "nabywca się pomylił",
            "potwierdzenie": "ZAMKNIJ SZKIC FV/2026/1",
        },
    )

    assert odp.status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM kolejka_zadan WHERE rodzaj = 'ksef_zamknij_szkic'") == [(1,)]
    assert len(wysylki) == 0, "zamknięcie szkicu bez próby nie wysyła faktury"


TOKEN_ZAMKNIJ_BEZ_PROBY = "token-zamknij-bez-proby-0123456789abcdef"


def test_zamknieta_proba_pokazuje_akcje_i_bez_frazy_nic_nie_zleca(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, wysylki, monkeypatch
):
    faktura_id = _szkic_z_zamknieta_proba(baza_ksiegowa, ustawienia.cfg, wysylki, monkeypatch)

    strona = klient.get(f"/faktury-sprzedaz/{faktura_id}")
    assert "Ponów wysyłkę" in tekst_widoczny(strona.text)
    assert "PONOW TEST FV/2026/1" in tekst_widoczny(strona.text)

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/ponow-wysylke",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_PONOW, "potwierdzenie": "tak"},
    )
    assert odp.status_code == 400
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM kolejka_zadan") == [(0,)]
    assert len(wysylki) == 1, "bez potwierdzenia żadne żądanie nie wychodzi"


@pokrywa_mutacje("ponow_wysylke_zapisanej")
def test_ponowienie_przez_kolejke_wysyla_ten_sam_xml_bajt_w_bajt(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, wysylki, monkeypatch
):
    faktura_id = _szkic_z_zamknieta_proba(baza_ksiegowa, ustawienia.cfg, wysylki, monkeypatch)

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/ponow-wysylke",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_PONOW, "potwierdzenie": "PONOW TEST FV/2026/1"},
    )
    assert odp.status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT rodzaj, parametry, stan FROM kolejka_zadan") == [
        ("ksef_ponow_wysylke", f'{{"faktura_id": {faktura_id}}}', "oczekuje")
    ]

    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert len(wysylki) == 2
    assert wysylki[1] == wysylki[0], "ponowienie musi wysłać bajt w bajt ten sam XML"
    assert wiersze(
        baza_ksiegowa, "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", faktura_id
    ) == [("przyjeta", _NR_KSEF)]
    assert Path(wiersze(baza_ksiegowa, "SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", faktura_id)[0][0]).read_bytes() == wysylki[0]


@pokrywa_mutacje("ponow_wysylke_zapisanej")
def test_forma_zaplaty_idzie_do_zadania_a_faktura_bez_zal_w_spolce_jej_nie_zmienia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, wysylki, monkeypatch
):
    """Strona dokłada formę zapłaty do zadania, gdy jest podana. Pola formy nie pokazuje faktura, przy której usługa
    jej nie wymaga (tu JDG), a usługa ignoruje ją tak samo jak przy wystawieniu: wysyłka idzie jak dotąd."""
    faktura_id = _szkic_z_zamknieta_proba(baza_ksiegowa, ustawienia.cfg, wysylki, monkeypatch)

    strona = klient.get(f"/faktury-sprzedaz/{faktura_id}")
    assert "forma_zaplaty_ponow" not in strona.text

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/ponow-wysylke",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_PONOW,
            "potwierdzenie": "PONOW TEST FV/2026/1",
            "forma_zaplaty": "rachunek",
        },
    )
    assert odp.status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT rodzaj, parametry, stan FROM kolejka_zadan") == [
        ("ksef_ponow_wysylke", f'{{"faktura_id": {faktura_id}, "forma_zaplaty": "rachunek"}}', "oczekuje")
    ]

    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert len(wysylki) == 2 and wysylki[1] == wysylki[0]


def test_podsumowanie_zamkniecia_szkicu_nazywa_zastepstwo():
    """Wynik zamknięcia niesie zdanie o zastępstwie z usługi, a strona pokazuje je obok potwierdzenia zamknięcia."""
    wynik = {
        "rozstrzygniecie": {"numer": "FV/2026/1", "powod": "Szkic FV/2026/1 zamknięto bez wysyłki"},
        "zamiast": "Szkic nie był wysłany do KSeF: wystaw nową fakturę poleceniem `faktury wystaw ...`, nic nie zastępuje.",
    }
    linie = " ".join(podsumowania_zadan.podsumuj("ksef_zamknij_szkic", {"wynik": wynik}))

    assert "wystaw nową fakturę" in linie
    assert "Faktura nie jest w obrocie" in linie


def test_podsumowanie_zadania_pokazuje_plan_do_wznowienia_tylko_gdy_plan_zostal():
    """Strona pokazuje id planu w `wystawiana` z wyniku ponowienia, z poleceniem CLI, a bez planu nie pokazuje nic."""
    wynik = {
        "numer": "FV/2026/1",
        "status": "przyjeta",
        "nr_ksef": _NR_KSEF,
        "ostrzezenie_pliku_upo": None,
        "ostrzezenia_bezpieczenstwa": [],
        "plan_do_wznowienia": 7,
    }
    z_planem = " ".join(podsumowania_zadan.podsumuj("ksef_ponow_wysylke", {"wynik": wynik}))
    assert "Plan cykliczny nr 7" in z_planem
    assert "faktury plan wznow --id 7" in z_planem

    bez_planu = " ".join(
        podsumowania_zadan.podsumuj("ksef_ponow_wysylke", {"wynik": {**wynik, "plan_do_wznowienia": None}})
    )
    assert "Plan cykliczny" not in bez_planu


TOKEN_ZAMKNIJ = "token-zamknij-0123456789abcdef"


@pokrywa_mutacje("zamknij_szkic_nie_do_ponowienia")
def test_zamkniecie_szkicu_bez_frazy_nic_nie_zleca(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, wysylki, monkeypatch
):
    """Zamknięcie szkicu po próbie odrzuca fakturę, więc strona wymaga pisemnej frazy z numerem i środowiskiem próby.
    Bez frazy odmowa przed kolejką: nic nie zlecone, faktura w tym samym stanie."""
    faktura_id = _szkic_z_zamknieta_proba(baza_ksiegowa, ustawienia.cfg, wysylki, monkeypatch)
    stan_przed = wiersze(baza_ksiegowa, "SELECT status FROM faktura_sprzedazy WHERE id = ?", faktura_id)

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/zamknij-szkic",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_ZAMKNIJ,
            "uzasadnienie": "sprawdzono w aplikacji KSeF",
            "potwierdzenie": "tak",
        },
    )

    assert odp.status_code == 400
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM kolejka_zadan WHERE rodzaj = 'ksef_zamknij_szkic'") == [(0,)]
    assert wiersze(baza_ksiegowa, "SELECT status FROM faktura_sprzedazy WHERE id = ?", faktura_id) == stan_przed


@pokrywa_mutacje("zamknij_szkic_nie_do_ponowienia")
def test_zamkniecie_szkicu_z_fraza_zleca_zadanie_workerowi(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, wysylki, monkeypatch
):
    """Z pisemną frazą strona zleca zadanie `ksef_zamknij_szkic` z uzasadnieniem i potwierdzeniem. Odpytanie KSeF
    idzie w workerze, nie tutaj: w kolejce jest jedno zadanie, a faktura jeszcze nie jest odrzucona."""
    faktura_id = _szkic_z_zamknieta_proba(baza_ksiegowa, ustawienia.cfg, wysylki, monkeypatch)
    numer = wiersze(baza_ksiegowa, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", faktura_id)[0][0]
    fraza = f"ZAMKNIJ SZKIC TEST {numer}"

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/zamknij-szkic",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_ZAMKNIJ,
            "uzasadnienie": "sprawdzono w aplikacji KSeF",
            "potwierdzenie": fraza,
        },
    )

    assert odp.status_code == 200
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM kolejka_zadan WHERE rodzaj = 'ksef_zamknij_szkic'") == [(1,)]
    assert wiersze(baza_ksiegowa, "SELECT status FROM faktura_sprzedazy WHERE id = ?", faktura_id) == [("robocza",)]
    assert len(wysylki) == 1, "zlecenie zamknięcia nie wysyła faktury"


TOKEN_PONOW_DRUGI = "token-ponow-drugi-0123456789abcdef"


def test_dwa_zadania_ponowienia_tego_samego_szkicu_wysylaja_raz(baza_ksiegowa, ustawienia, wysylki, monkeypatch):
    """Dwa zlecenia ponowienia tej samej faktury z różnymi tokenami (np. dwa kliknięcia z dwóch okien). Kolejka
    deduplikuje tylko po tokenie, więc oba zadania trafiają do workera. Pierwsze wysyła i zamyka szkic jako przyjęty,
    drugie widzi status `przyjeta` i odmawia PRZED wysyłką: w KSeF jest jedna faktura, w bazie jeden wiersz."""
    faktura_id = _szkic_z_zamknieta_proba(baza_ksiegowa, ustawienia.cfg, wysylki, monkeypatch)
    for token in (TOKEN_PONOW, TOKEN_PONOW_DRUGI):
        kolejka.zlec(
            baza_ksiegowa,
            token,
            "ksef_ponow_wysylke",
            {"faktura_id": faktura_id},
            kontekst=kontekst_testowy("test: dwa zadania ponowienia"),
        )

    pierwsze = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    drugie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)

    assert pierwsze is not None and pierwsze.stan == "zakonczone", pierwsze
    assert drugie is not None and drugie.stan == "blad", drugie
    assert "faktury.ponow_zly_stan" in drugie.wynik["blad"], drugie.wynik
    assert len(wysylki) == 2, "jedna wysyłka ponowienia (plus pierwsza próba z fixture), drugie zadanie nic nie wysyła"
    numer = wiersze(baza_ksiegowa, "SELECT numer FROM faktura_sprzedazy WHERE id = ?", faktura_id)[0][0]
    assert wiersze(baza_ksiegowa, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE numer = ?", numer) == [(1,)], "drugie zadanie nie wstawia duplikatu"
    assert wiersze(
        baza_ksiegowa, "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", faktura_id
    ) == [("przyjeta", _NR_KSEF)]


TOKEN_NR_KSEF = "token-nr-ksef-0123456789abcdef"
_NR_RECZNY_WEB = "1122003017-20260826-0A1B2C3D4E5F-7B"


def _wyslana_bez_numeru_web(conn, cfg, wysylki, monkeypatch) -> int:
    """Faktura po przerwanej wysyłce, której KSeF nie potwierdził numerem: `wyslana` bez numeru KSeF, z przerwaną
    próbą otwartą (jak po realnym przerwaniu). Scena `_szkic_z_zamknieta_proba` zamyka próbę ręcznie, więc ją
    ponownie otwieramy, żeby test pokazał wpis na otwartej próbie."""
    faktura_id = _szkic_z_zamknieta_proba(conn, cfg, wysylki, monkeypatch)
    conn.execute("UPDATE faktura_sprzedazy SET status = 'wyslana', nr_ksef = NULL WHERE id = ?", (faktura_id,))
    conn.execute(
        "UPDATE proba_wysylki_ksef SET zakonczono_ts = NULL, wynik = NULL, nr_ksef = NULL, szczegoly = NULL "
        "WHERE faktura_id = ?",
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def test_formularz_numeru_ksef_widoczny_tylko_dla_wyslanej_bez_numeru(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, wysylki, monkeypatch
):
    """Formularz „Wpisz numer KSeF” jest na stronie faktury wyłącznie dla faktury `wyslana` bez numeru. Dla faktury
    z numerem formularza nie ma, bo wpis nie nadpisuje numeru."""
    faktura_id = _wyslana_bez_numeru_web(baza_ksiegowa, ustawienia.cfg, wysylki, monkeypatch)
    odp = klient.get(f"/faktury-sprzedaz/{faktura_id}")
    assert odp.status_code == 200
    assert f'action="/faktury-sprzedaz/{faktura_id}/nr-ksef"' in odp.text

    baza_ksiegowa.execute("UPDATE faktura_sprzedazy SET nr_ksef = ? WHERE id = ?", (_NR_RECZNY_WEB, faktura_id))
    baza_ksiegowa.commit()
    odp = klient.get(f"/faktury-sprzedaz/{faktura_id}")
    assert f'action="/faktury-sprzedaz/{faktura_id}/nr-ksef"' not in odp.text


@pokrywa_mutacje("wpisz_nr_ksef_reczny")
def test_wpis_numeru_z_tokenem_zapisuje_numer_i_zamyka_probe(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, wysylki, monkeypatch
):
    """Poprawny numer z formularzem i tokenem zapisuje się: faktura `przyjeta` z numerem, a przerwana próba zamknięta
    z zapisem, że numer wpisał człowiek."""
    faktura_id = _wyslana_bez_numeru_web(baza_ksiegowa, ustawienia.cfg, wysylki, monkeypatch)

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/nr-ksef",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_NR_KSEF, "nr_ksef": _NR_RECZNY_WEB},
    )

    assert odp.status_code == 200
    status, nr = wiersze(baza_ksiegowa, "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", faktura_id)[0]
    assert (status, nr) == ("przyjeta", _NR_RECZNY_WEB)
    szczegoly = wiersze(baza_ksiegowa, "SELECT szczegoly FROM proba_wysylki_ksef WHERE faktura_id = ?", faktura_id)[0][0]
    assert "wpisany ręcznie" in szczegoly


def test_wpis_zlego_numeru_nic_nie_zmienia(klient, csrf_sesji, ustawienia, baza_ksiegowa, wysylki, monkeypatch):
    """Przepisany znak (zła suma kontrolna) nie zmienia faktury ani próby: status `wyslana`, bez numeru, próba otwarta
    i nie zamknięta. Usługa odmawia przed zapisem."""
    faktura_id = _wyslana_bez_numeru_web(baza_ksiegowa, ustawienia.cfg, wysylki, monkeypatch)
    zly = _NR_RECZNY_WEB[:-1] + "C"

    odp = klient.post(
        f"/faktury-sprzedaz/{faktura_id}/nr-ksef",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_NR_KSEF, "nr_ksef": zly},
    )

    assert odp.status_code == 400, "odmowa domenowa wraca jako 400 (kontrakt odpowiedz_operacji)"
    status, nr = wiersze(baza_ksiegowa, "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", faktura_id)[0]
    assert (status, nr) == ("wyslana", None)
    assert wiersze(
        baza_ksiegowa, "SELECT COUNT(*) FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL", faktura_id
    )[0][0] == 1


def test_wpis_bez_tokenu_odmawia_i_nic_nie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa, wysylki, monkeypatch):
    """Zlecenie bez tokenu operacji nie idzie do usługi, więc nic się nie zmienia. Token chroni przed podwójnym
    zapisem przy ponownym wysłaniu formularza."""
    faktura_id = _wyslana_bez_numeru_web(baza_ksiegowa, ustawienia.cfg, wysylki, monkeypatch)

    klient.post(
        f"/faktury-sprzedaz/{faktura_id}/nr-ksef",
        data={"csrf": csrf_sesji, "token_operacji": "", "nr_ksef": _NR_RECZNY_WEB},
    )

    status, nr = wiersze(baza_ksiegowa, "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", faktura_id)[0]
    assert (status, nr) == ("wyslana", None)
