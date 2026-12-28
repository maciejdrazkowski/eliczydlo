"""Wpis przekształcenia JDG w spółkę na stronie remanentów.

Strona woła te same funkcje co CLI i okno (`klienci.polecenia`). Zapis daty zostawia ślad w dzienniku
zdarzeń i w tabeli `przeksztalcenie`; test sprawdza ten skutek, a nie tylko kod odpowiedzi."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.kpir import model as kpir_model
from eliczydlo.web.formaty import kwota
from eliczydlo.web.ustawienia import UstawieniaWeb, ustawienia_kont
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import KLUCZ_SESJI, KLUCZ_TOTP, zaloguj

TOKEN = "token-przeksztalcenia-0123456789abcdef"
FRAZA = "ZAPISZ WPIS PRZEKSZTAŁCENIA"


@pytest.fixture
def ustawienia(podmiot_web: Path, zegar) -> UstawieniaWeb:
    cfg = core_config.wczytaj(sciezka_config=podmiot_web)
    return UstawieniaWeb(
        cfg=cfg,
        konta=ustawienia_kont(cfg),
        klucz_totp=KLUCZ_TOTP,
        klucz_sesji=KLUCZ_SESJI,
        zegar=zegar,
    )


def _liczba_dziennika(baza, operacja: str) -> int:
    return baza.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]


def test_strona_pokazuje_sekcje_przeksztalcenia_bez_wpisu(klient, konto, zegar, ustawienia):
    zaloguj(klient, zegar)

    odp = klient.get("/remanenty")

    assert odp.status_code == 200
    assert "Przekształcenie w spółkę" in odp.text
    assert "Brak wpisu przekształcenia" in odp.text


@pokrywa_mutacje("zapisz_przeksztalcenia")
def test_zapis_wpisu_zostawia_wiersz_slad_i_skutki(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    przed = _liczba_dziennika(baza_ksiegowa, "przeksztalcenie")

    odp = klient.post(
        "/remanenty/przeksztalcenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2027-07-01", "potwierdzenie": FRAZA},
    )

    assert odp.status_code == 200, odp.text
    assert "Wpis przekształcenia 2027-07-01 zapisany" in odp.text
    assert baza_ksiegowa.execute("SELECT data_wpisu_krs FROM przeksztalcenie WHERE id = 1").fetchone()[0] == "2027-07-01"
    assert _liczba_dziennika(baza_ksiegowa, "przeksztalcenie") == przed + 1


def test_zapis_wpisu_bez_pisemnego_potwierdzenia_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/przeksztalcenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2027-07-01", "potwierdzenie": "tak"},
    )

    assert odp.status_code == 400
    assert baza_ksiegowa.execute("SELECT count(*) FROM przeksztalcenie").fetchone()[0] == 0


def test_zla_data_wpisu_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/przeksztalcenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "1.07.2027", "potwierdzenie": FRAZA},
    )

    assert odp.status_code == 400
    assert baza_ksiegowa.execute("SELECT count(*) FROM przeksztalcenie").fetchone()[0] == 0


FRAZA_KOREKTY = "KORYGUJ WPIS PRZEKSZTAŁCENIA"


@pokrywa_mutacje("korekta_przeksztalcenia")
def test_korekta_wpisu_zmienia_date_i_zostawia_slad(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/remanenty/przeksztalcenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2027-07-01", "potwierdzenie": FRAZA},
    )
    assert odp.status_code == 200, odp.text
    przed = _liczba_dziennika(baza_ksiegowa, "przeksztalcenie.korekta")

    odp = klient.post(
        "/remanenty/przeksztalcenie/korekta",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "k",
            "data": "2027-06-15",
            "potwierdzenie": FRAZA_KOREKTY,
        },
    )

    assert odp.status_code == 200, odp.text
    assert "poprawiony z 2027-07-01 na 2027-06-15" in odp.text
    assert baza_ksiegowa.execute("SELECT data_wpisu_krs FROM przeksztalcenie WHERE id = 1").fetchone()[0] == "2027-06-15"
    assert _liczba_dziennika(baza_ksiegowa, "przeksztalcenie.korekta") == przed + 1


def test_korekta_bez_frazy_to_400_i_data_zostaje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/remanenty/przeksztalcenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2027-07-01", "potwierdzenie": FRAZA},
    )
    assert odp.status_code == 200, odp.text

    odp = klient.post(
        "/remanenty/przeksztalcenie/korekta",
        data={"csrf": csrf, "token_operacji": TOKEN + "k", "data": "2027-06-15", "potwierdzenie": "tak"},
    )

    assert odp.status_code == 400
    assert baza_ksiegowa.execute("SELECT data_wpisu_krs FROM przeksztalcenie WHERE id = 1").fetchone()[0] == "2027-07-01"


def test_podglad_spisu_przeksztalcenia_pokazuje_sumy_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Krok 1 spisu przekształcenia: pozycje i obie sumy z usługi, formularz zapisu dopiero na podglądzie.
    Ręcznie: towar 4000 zł przy VAT 23 % daje 4000 zł wartości i 920 zł podatku należnego. Remanent nie powstaje.
    MUTACJA: usuń `sumy_spisu_zakonczenia` z `_podglad_spisu` — test czerwienieje."""
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/przeksztalcenie/spis/podglad",
        data={"csrf": csrf, "pozycje": "Towar:1:szt:4000:23:oba"},
    )

    assert odp.status_code == 200, odp.text
    assert kwota(Decimal("4000")) in odp.text
    assert kwota(Decimal("920")) in odp.text
    assert 'action="/remanenty/przeksztalcenie/spis"' in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM remanent WHERE typ = 'koncowy'").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_spis_przeksztalcenia")
def test_spis_bez_wpisu_nie_zapisuje_remanentu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/przeksztalcenie/spis",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "s",
            "pozycje": "Towar:1:szt:4000:23:oba",
            "potwierdzenie": "ZAPISZ SPIS PRZEKSZTAŁCENIA",
        },
    )

    assert odp.status_code == 409, odp.text
    assert "Brak wpisu przekształcenia" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM remanent WHERE typ = 'koncowy'").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_spis_przeksztalcenia")
def test_spis_po_wpisie_zapisuje_remanent_koncowy_na_dzien_wpisu(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Ręcznie: towar 4 000 zł przy VAT 23 % daje podatek należny 920 zł (4 000 × 23 %). Remanent końcowy
    ma datę wpisu 1.07.2027 i wartość 4 000 zł; 920 zł wraca w odpowiedzi strony."""
    kpir_model.zapisz_remanent_poczatkowy(
        baza_ksiegowa, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"), pozycje=[]
    )
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/remanenty/przeksztalcenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2027-07-01", "potwierdzenie": FRAZA},
    )
    assert odp.status_code == 200, odp.text

    odp = klient.post(
        "/remanenty/przeksztalcenie/spis",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "s",
            "pozycje": "Towar:1:szt:4000:23:oba",
            "potwierdzenie": "ZAPISZ SPIS PRZEKSZTAŁCENIA",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "Spis z natury na 2027-07-01 zapisany" in odp.text
    assert kwota(Decimal("920")) in odp.text
    data, wartosc = baza_ksiegowa.execute("SELECT data, wartosc FROM remanent WHERE typ = 'koncowy'").fetchone()
    assert data == "2027-07-01"
    assert Decimal(wartosc) == Decimal("4000")
    stawki = [
        r[0]
        for r in baza_ksiegowa.execute(
            "SELECT p.stawka_vat FROM pozycja_remanentu p JOIN remanent r ON r.id = p.remanent_id "
            "WHERE r.typ = 'koncowy' ORDER BY p.id"
        )
    ]
    assert stawki == ["23"]


def test_korekta_tym_samym_tokenem_z_inna_data_to_kolejna_poprawka(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Skrót danych wiąże wynik z formularzem: inna data pod tym samym tokenem to nowa poprawka, a nie powtórka.
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/remanenty/przeksztalcenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2027-07-01", "potwierdzenie": FRAZA},
    )
    assert odp.status_code == 200, odp.text

    pierwsza = klient.post(
        "/remanenty/przeksztalcenie/korekta",
        data={"csrf": csrf, "token_operacji": TOKEN + "k", "data": "2027-06-15", "potwierdzenie": FRAZA_KOREKTY},
    )
    assert pierwsza.status_code == 200, pierwsza.text

    druga = klient.post(
        "/remanenty/przeksztalcenie/korekta",
        data={"csrf": csrf, "token_operacji": TOKEN + "k", "data": "2027-06-10", "potwierdzenie": FRAZA_KOREKTY},
    )

    assert druga.status_code == 200, druga.text
    assert "poprawiony z 2027-06-15 na 2027-06-10" in druga.text
    assert baza_ksiegowa.execute("SELECT data_wpisu_krs FROM przeksztalcenie WHERE id = 1").fetchone()[0] == "2027-06-10"
    assert _liczba_dziennika(baza_ksiegowa, "przeksztalcenie.korekta") == 2


def test_odmowa_daty_z_przyszlosci_zwalnia_token_i_poprawiona_data_zapisuje_wpis(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    # Odmowa daty z przyszłości pada przed zapisem, więc poprawiona data pod tym samym tokenem ma się zapisać.
    csrf = zaloguj(klient, zegar)

    odmowa = klient.post(
        "/remanenty/przeksztalcenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2099-01-01", "potwierdzenie": FRAZA},
    )

    assert odmowa.status_code == 409
    assert "późniejsza niż dziś" in odmowa.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM przeksztalcenie").fetchone()[0] == 0

    poprawiona = klient.post(
        "/remanenty/przeksztalcenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2027-07-01", "potwierdzenie": FRAZA},
    )

    assert poprawiona.status_code == 200, poprawiona.text
    assert baza_ksiegowa.execute("SELECT data_wpisu_krs FROM przeksztalcenie WHERE id = 1").fetchone()[0] == "2027-07-01"


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_spolka_cywilna_z_wpisem_przeksztalcenia_otwiera_remanenty(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Spółka cywilna prowadzi KPiR, więc `rodzaj_ksiegi` to `kpir`, ale wykaz składników majątku z art. 24
    ust. 3f PIT dotyczy tylko JDG. Wpis wstawiony wprost (migracja 0199) daje stronę 200 bez wykazu i bez spisu
    przekształcenia. Stary kod: wykaz woła `wymagaj_kpir`, więc cała strona daje 503."""
    zaloguj(klient, zegar)
    baza_ksiegowa.execute("INSERT INTO przeksztalcenie (id, data_wpisu_krs) VALUES (1, '2027-07-01')")
    baza_ksiegowa.commit()

    odp = klient.get("/remanenty")

    assert odp.status_code == 200, odp.text
    assert "Wpis do KRS: 2027-07-01" in odp.text
    # Zdanie o skutkach („Wykaz składników majątku na dzień …”) zostaje, bo wybiera je rodzaj ksiąg.
    # Tu sprawdzamy nagłówek sekcji wykazu, który jest tylko dla JDG.
    assert "<h3>Wykaz składników majątku (art. 24 ust. 3f" not in odp.text
    assert "przeksztalcenie-spis" not in odp.text
