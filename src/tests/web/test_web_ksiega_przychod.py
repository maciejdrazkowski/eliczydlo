"""Przychód KPiR bez faktury na stronie: POST `/ksiega/przychod`.

Ta sama usługa co CLI `kpir zaksieguj przychod` i okno. Dowody skutkiem: wiersz
w `kpir_wpis` (kolumna 4 z numerem dowodu, kwota netto w kolumnie 11), wpis
`ksiegowanie_przychodu` w `dziennik_zdarzen` i zaktualizowany `kpir-{rok}.csv`
w katalogu eksportu. Odmowa (brak dowodu, zła data) nie zostawia wiersza.
"""

from __future__ import annotations

import json
from decimal import Decimal

from eliczydlo.core.config import Konfiguracja
from tests.web.dane_ekranow import ROK, liczba
from tests.web.dane_testowe import zasiej_kpir
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj

TOKEN = "token-przychod-ksiegi-0123456789abcdef"
MIESIAC = f"{ROK}-10"


def _dane(csrf, token=TOKEN, **reszta):
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "data": f"{ROK}-10-14",
        "nip": "1111111111",
        "nazwa": "Gmina Testowa",
        "opis": "Sprzedaż bez faktury",
        "kwota": "1234,56",
        "dowod": "PAR/2026/7",
    }
    dane.update(reszta)
    return dane


def _wiersze_przychodu(conn):
    return conn.execute(
        "SELECT kol4_nr_dowodu, kol8_opis, kol11_razem_przychod, zrodlo_typ FROM kpir_wpis "
        "WHERE miesiac = ? AND kol8_opis = 'Sprzedaż bez faktury'",
        (MIESIAC,),
    ).fetchall()


@pokrywa_mutacje("zaksieguj_przychod")
def test_przychod_bez_faktury_zapisuje_wiersz_dziennik_i_eksport(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    przed_dziennik = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ksiegowanie_przychodu'")

    odp = klient.post("/ksiega/przychod", data=_dane(csrf))

    assert odp.status_code == 200, odp.text
    assert "Zaksięgowano przychód" in odp.text
    wiersze = _wiersze_przychodu(baza_ksiegowa)
    assert len(wiersze) == 1
    dowod, _opis, razem, _zrodlo = wiersze[0]
    assert dowod == "PAR/2026/7"
    # 1234,56 zł netto: kolumna 9 + 10 = kolumna 11, bez VAT
    assert Decimal(str(razem)) == Decimal("1234.56")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ksiegowanie_przychodu'") == przed_dziennik + 1
    plik = ustawienia.cfg.sciezka("eksport") / f"kpir-{ROK}.csv"
    assert "PAR/2026/7" in plik.read_text(encoding="utf-8")


def test_ten_sam_token_nie_zaksiega_przychodu_drugi_raz(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    assert klient.post("/ksiega/przychod", data=_dane(csrf)).status_code == 200

    powtorka = klient.post("/ksiega/przychod", data=_dane(csrf))

    assert powtorka.status_code in (200, 409)
    assert len(_wiersze_przychodu(baza_ksiegowa)) == 1


def test_przychod_bez_numeru_dowodu_odmawia_bez_wiersza(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/ksiega/przychod", data=_dane(csrf, dowod="   ", token="token-przychod-bez-dowodu-0123456789"))

    assert odp.status_code == 400
    assert _wiersze_przychodu(baza_ksiegowa) == []


def test_przychod_zla_data_odmawia_bez_wiersza(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/ksiega/przychod", data=_dane(csrf, data="14.10.2026", token="token-przychod-zla-data-0123456789"))

    assert odp.status_code == 400
    assert _wiersze_przychodu(baza_ksiegowa) == []


def test_ten_sam_token_z_innymi_danymi_zaksiega_drugi_wpis(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Skrót danych wiąże wynik z formularzem: zmieniona kwota to nowy zapis, a nie powtórka pierwszego.
    zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    assert klient.post("/ksiega/przychod", data=_dane(csrf)).status_code == 200

    drugi = klient.post("/ksiega/przychod", data=_dane(csrf, kwota="100,00", dowod="PAR/2026/8"))

    assert drugi.status_code == 200, drugi.text
    assert len(_wiersze_przychodu(baza_ksiegowa)) == 2


def test_odmowa_9a_zwalnia_token_i_poprawiony_formularz_zapisuje_przychod(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    # Art. 9a: odmowa pada przed zapisem wiersza, więc poprawiony formularz z tym samym tokenem ma się wykonać.
    from eliczydlo.core.config import Konfiguracja

    monkeypatch.setattr(Konfiguracja, "nip_pracodawcow", property(lambda _self: ["1111111111"]))
    zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    token = "token-przychod-9a-odmowa-0123456789"

    odmowa = klient.post("/ksiega/przychod", data=_dane(csrf, token=token))

    assert odmowa.status_code == 400
    assert "9a" in odmowa.text
    assert _wiersze_przychodu(baza_ksiegowa) == []

    poprawiony = klient.post("/ksiega/przychod", data=_dane(csrf, token=token, potwierdz_9a="on"))

    assert poprawiony.status_code == 200, poprawiony.text
    assert len(_wiersze_przychodu(baza_ksiegowa)) == 1


def test_przychod_od_pracodawcy_wymaga_potwierdzenia_9a(klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch):
    """Art. 9a ust. 3 ustawy o PIT: nabywca z listy pracodawców nie daje wiersza bez zaznaczonego potwierdzenia
    (odmowa 400 przed zapisem). Z potwierdzeniem wiersz powstaje, a dziennik niesie ślad `potwierdzono_9a`."""
    monkeypatch.setattr(Konfiguracja, "nip_pracodawcow", property(lambda _self: ["1111111111"]))
    zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/ksiega/przychod", data=_dane(csrf, token="token-przychod-9a-bez-potwierdzenia"))

    assert odp.status_code == 400, odp.text
    assert _wiersze_przychodu(baza_ksiegowa) == []

    odp = klient.post(
        "/ksiega/przychod",
        data=_dane(csrf, token="token-przychod-9a-z-potwierdzeniem", potwierdz_9a="on"),
    )

    assert odp.status_code == 200, odp.text
    assert len(_wiersze_przychodu(baza_ksiegowa)) == 1
    (dane_po,) = baza_ksiegowa.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ksiegowanie_przychodu' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert json.loads(dane_po)["potwierdzono_9a"] is True
