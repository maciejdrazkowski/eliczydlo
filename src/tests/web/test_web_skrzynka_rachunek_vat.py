"""Strona skrzynki: rachunek VAT (wnioski z art. 108b, zapłata z rachunku VAT z art. 108d).

Każdy POST woła tę samą funkcję co CLI `podatki rachunek-vat` i okno
(`klienci.polecenia.dodaj_wniosek_rachunek_vat`, `zapisz_postanowienie_rachunek_vat`,
`dodaj_obnizenie_zobowiazania_vat`). Testy sprawdzają wiersze w bazie, a nie tylko kod odpowiedzi.

Liczby policzono ręcznie: termin postanowienia dla 15.01.2027 to 60 dni, czyli 16.03.2027.
Termin zapłaty za 01.2027 to 25.02.2027 (czwartek). Zapłata 15.02.2027 to 10 dni, a obniżenie
10 000 x 0,0575 x 10 / 360 = 15,97 zł, zaokrąglone do pełnych złotych: 16 zł.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from eliczydlo.core import db
from eliczydlo.uslugi import rachunek_vat as uslugi_rachunek_vat
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import token_formularza, wiersze


@pytest.fixture(autouse=True)
def dzis_marzec_2027(monkeypatch):
    """Wnioski i postanowienia z 2027 roku nie mogą mieć daty z przyszłości: testy ustawiają dzień zamiast zegara."""
    monkeypatch.setattr(uslugi_rachunek_vat, "_dzis", lambda: date(2027, 3, 1))

_AKCJA_WNIOSEK = "/skrzynka/rachunek/wniosek/dodaj"
_AKCJA_POSTANOWIENIE = "/skrzynka/rachunek/wniosek/postanowienie"
_AKCJA_OBNIZENIE = "/skrzynka/rachunek/obnizenie/dodaj"
_AKCJA_USUN_OBNIZENIE = "/skrzynka/rachunek/obnizenie/usun"

_RACHUNEK_VAT = "PL61109010140000071219812874"
_RACHUNEK_ROZLICZENIOWY = "PL27114020040000300201355387"


def _token(klient, akcja: str) -> str:
    strona = klient.get("/skrzynka")
    assert strona.status_code == 200
    return token_formularza(strona.text, akcja)


def _dodaj_wniosek(klient, csrf: str, **zmiany: str) -> None:
    dane = {
        "csrf": csrf,
        "token_operacji": _token(klient, _AKCJA_WNIOSEK),
        "rachunek_vat": _RACHUNEK_VAT,
        "na_rachunek": _RACHUNEK_ROZLICZENIOWY,
        "kwota": "5000",
        "data_zlozenia": "2027-01-15",
    }
    dane.update(zmiany)
    odp = klient.post(_AKCJA_WNIOSEK, data=dane, follow_redirects=False)
    assert odp.status_code == 303


@pokrywa_mutacje("dodaj_wniosek_rachunek_vat")
def test_wniosek_zapisuje_sie_z_terminem_60_dni_i_pozycja_po_terminie(klient, csrf_sesji, ustawienia: Any) -> None:
    _dodaj_wniosek(klient, csrf_sesji)

    assert wiersze(
        ustawienia, "SELECT rachunek_vat, rachunek_docelowy, CAST(kwota AS REAL), data_zlozenia FROM wniosek_rachunek_vat"
    ) == [(_RACHUNEK_VAT, _RACHUNEK_ROZLICZENIOWY, 5000.0, "2027-01-15")]
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wniosek_rachunek_vat_dodany'"
    ) == [(1,)]
    # 15.01.2027 + 60 dni = 16.03.2027 (wtorek): wniosek bez postanowienia jest na stronie z tym terminem.
    strona = klient.get("/skrzynka")
    assert "2027-03-16" in strona.text
    assert 'id="wnioski-rachunek-vat"' in strona.text


@pokrywa_mutacje("zapisz_postanowienie_rachunek_vat")
def test_postanowienie_zgody_zapisuje_kwote_i_zamyka_wniosek(klient, csrf_sesji, ustawienia: Any) -> None:
    _dodaj_wniosek(klient, csrf_sesji)
    odp = klient.post(
        _AKCJA_POSTANOWIENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token(klient, _AKCJA_POSTANOWIENIE),
            "wniosek_id": "1",
            "data_postanowienia": "2027-03-01",
            "wynik_postanowienia": "zgoda",
            "kwota_przekazana": "4000",
        },
        follow_redirects=False,
    )
    assert odp.status_code == 303

    assert wiersze(
        ustawienia, "SELECT wynik, data_postanowienia, CAST(kwota_przekazana AS REAL) FROM wniosek_rachunek_vat"
    ) == [("zgoda", "2027-03-01", 4000.0)]
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wniosek_rachunek_vat_postanowienie'"
    ) == [(1,)]


@pokrywa_mutacje("zapisz_postanowienie_rachunek_vat")
def test_zgoda_wieksza_niz_wniosek_to_odmowa_bez_zapisu(klient, csrf_sesji, ustawienia: Any) -> None:
    _dodaj_wniosek(klient, csrf_sesji)
    zla = klient.post(
        _AKCJA_POSTANOWIENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token(klient, _AKCJA_POSTANOWIENIE),
            "wniosek_id": "1",
            "data_postanowienia": "2027-03-01",
            "wynik_postanowienia": "zgoda",
            "kwota_przekazana": "5001",
        },
        follow_redirects=False,
    )
    assert zla.status_code == 409
    assert "wniosek dotyczy" in zla.text
    assert wiersze(ustawienia, "SELECT wynik FROM wniosek_rachunek_vat") == [(None,)]


@pokrywa_mutacje("dodaj_obnizenie_zobowiazania_vat")
def test_zaplata_z_rachunku_vat_liczy_obnizenie_z_terminu_z_okresu(klient, csrf_sesji, ustawienia: Any) -> None:
    odp = klient.post(
        _AKCJA_OBNIZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token(klient, _AKCJA_OBNIZENIE),
            "okres_vat": "2027-01",
            "zobowiazanie": "10000",
            "w_calosci_z_rachunku_vat": "tak",
            "data_zaplaty": "2027-02-15",
            "stopa_procent": "5,75",
            "zrodlo_stopy": "komunikat NBP z 11.02.2027, test",
        },
        follow_redirects=False,
    )
    assert odp.status_code == 303

    assert wiersze(
        ustawienia, "SELECT okres, termin, dni, CAST(obnizenie AS REAL) FROM obnizenie_zobowiazania_vat"
    ) == [("2027-01", "2027-02-25", 10, 16.0)]


@pokrywa_mutacje("dodaj_obnizenie_zobowiazania_vat")
def test_zaplata_po_terminie_to_odmowa_bez_wpisu(klient, csrf_sesji, ustawienia: Any) -> None:
    zla = klient.post(
        _AKCJA_OBNIZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token(klient, _AKCJA_OBNIZENIE),
            "okres_vat": "2027-01",
            "zobowiazanie": "10000",
            "w_calosci_z_rachunku_vat": "tak",
            "data_zaplaty": "2027-02-26",
            "stopa_procent": "5,75",
            "zrodlo_stopy": "test",
        },
        follow_redirects=False,
    )
    assert zla.status_code == 409
    assert "przed terminem" in zla.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM obnizenie_zobowiazania_vat") == [(0,)]


@pokrywa_mutacje("usun_obnizenie_zobowiazania_vat")
def test_usuniecie_wpisu_obnizenia_pozwala_wpisac_poprawny_w_tym_samym_okresie(klient, csrf_sesji, ustawienia: Any) -> None:
    """Błędne Z 100000 zamiast 10000: strona usuwa wpis formularzem z tokenem, a potem wpis z poprawną kwotą
    w tym samym okresie przechodzi. Obniżenie dla 10000 x 5,75 % x 10 / 360 = 15,97 zł, czyli 16 zł."""

    def zapisz(zobowiazanie: str) -> Any:
        return klient.post(
            _AKCJA_OBNIZENIE,
            data={
                "csrf": csrf_sesji,
                "token_operacji": _token(klient, _AKCJA_OBNIZENIE),
                "okres_vat": "2027-01",
                "zobowiazanie": zobowiazanie,
                "w_calosci_z_rachunku_vat": "tak",
                "data_zaplaty": "2027-02-15",
                "stopa_procent": "5,75",
                "zrodlo_stopy": "komunikat NBP z 11.02.2027, test",
            },
            follow_redirects=False,
        )

    assert zapisz("100000").status_code == 303
    [(wpis_id,)] = wiersze(ustawienia, "SELECT id FROM obnizenie_zobowiazania_vat")

    zla_strona = klient.get("/skrzynka")
    assert f'name="obnizenie_id" value="{wpis_id}"' in zla_strona.text
    usun = klient.post(
        _AKCJA_USUN_OBNIZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": token_formularza(zla_strona.text, _AKCJA_USUN_OBNIZENIE),
            "obnizenie_id": str(wpis_id),
        },
        follow_redirects=False,
    )
    # Usunięcie zostaje na stronie wyniku (200), bo niesie przypomnienie o ponownym wygenerowaniu JPK z P_67; 303 je gubiło.
    assert usun.status_code == 200
    assert "trzeba wygenerować ponownie" in usun.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM obnizenie_zobowiazania_vat") == [(0,)]

    assert zapisz("10000").status_code == 303
    assert wiersze(
        ustawienia, "SELECT okres, termin, dni, CAST(obnizenie AS REAL) FROM obnizenie_zobowiazania_vat"
    ) == [("2027-01", "2027-02-25", 10, 16.0)]


@pokrywa_mutacje("usun_obnizenie_zobowiazania_vat")
def test_usuniecie_obnizenia_zlym_id_to_400(klient, csrf_sesji, ustawienia: Any) -> None:
    """Identyfikator spoza cyfr odmawia 400 przed usługą, więc wpis obniżenia i liczba wpisów dziennika zostają.
    Wpis zakłada się tą samą trasą co w teście wyżej, a token pobiera z formularza z prawdziwym wpisem."""
    zapis = klient.post(
        _AKCJA_OBNIZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token(klient, _AKCJA_OBNIZENIE),
            "okres_vat": "2027-01",
            "zobowiazanie": "10000",
            "w_calosci_z_rachunku_vat": "tak",
            "data_zaplaty": "2027-02-15",
            "stopa_procent": "5,75",
            "zrodlo_stopy": "komunikat NBP z dnia wpisu, test",
        },
        follow_redirects=False,
    )
    assert zapis.status_code == 303
    token = token_formularza(klient.get("/skrzynka").text, _AKCJA_USUN_OBNIZENIE)
    przed_obnizenia = wiersze(ustawienia, "SELECT * FROM obnizenie_zobowiazania_vat")
    przed_dziennik = wiersze(ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen")
    assert len(przed_obnizenia) == 1

    odp = klient.post(
        _AKCJA_USUN_OBNIZENIE,
        data={"csrf": csrf_sesji, "token_operacji": token, "obnizenie_id": "x"},
        follow_redirects=False,
    )
    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT * FROM obnizenie_zobowiazania_vat") == przed_obnizenia
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen") == przed_dziennik


_AKCJA_USUN_WNIOSEK = "/skrzynka/rachunek/wniosek/usun"


@pokrywa_mutacje("usun_wniosek_rachunek_vat")
def test_usuniecie_wniosku_formularzem_zdejmuje_wiersz(klient, csrf_sesji, ustawienia: Any) -> None:
    """Wniosek usuwa się formularzem z tokenem z listy skrzynki. Pole `potwierdzam_nie_rachunek_vat` zostaje
    niezaznaczone, a zgody na wniosku nie ma, więc wiersz znika. Przed zmianą trasy nie było, POST dostawał 404."""
    _dodaj_wniosek(klient, csrf_sesji)
    [(wniosek_id,)] = wiersze(ustawienia, "SELECT id FROM wniosek_rachunek_vat")

    strona = klient.get("/skrzynka")
    assert f'name="wniosek_id" value="{wniosek_id}"' in strona.text
    usun = klient.post(
        _AKCJA_USUN_WNIOSEK,
        data={
            "csrf": csrf_sesji,
            "token_operacji": token_formularza(strona.text, _AKCJA_USUN_WNIOSEK),
            "wniosek_id": str(wniosek_id),
        },
        follow_redirects=False,
    )

    assert usun.status_code == 303
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM wniosek_rachunek_vat") == [(0,)]


def _przyjety_jpk_2027_01(ustawienia: Any) -> None:
    """JPK za 01.2027 przyjęty przez urząd: wpis ręczny, kanał inny, jak w rejestrze zgłoszeń."""
    polaczenie = db.polacz(ustawienia.cfg.sciezka("baza_danych"))
    try:
        polaczenie.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('inny', 'JPK_V7M', '2027-01', '2027-02-20', 'przyjete', 'recznie')"
        )
        polaczenie.commit()
    finally:
        polaczenie.close()


_DANE_ZAPLATY = {
    "okres_vat": "2027-01",
    "zobowiazanie": "10000",
    "w_calosci_z_rachunku_vat": "tak",
    "data_zaplaty": "2027-02-15",
    "stopa_procent": "5,75",
    "zrodlo_stopy": "komunikat NBP z 11.02.2027, test",
}


@pokrywa_mutacje("dodaj_obnizenie_zobowiazania_vat")
def test_zaplata_po_przyjetym_jpk_pokazuje_strone_z_korekta_takze_przy_powtorce(klient, csrf_sesji, ustawienia: Any) -> None:
    """Po przyjętym JPK za 01.2027 zapis zapłaty nie wraca 303 na skrzynkę, bo wtedy zdanie o korekcie znika.
    Strona wyniku niesie je, a powtórka z tym samym tokenem też. Przed poprawką odpowiedź była 303 bez tekstu."""
    _przyjety_jpk_2027_01(ustawienia)
    token = _token(klient, _AKCJA_OBNIZENIE)
    dane = {"csrf": csrf_sesji, "token_operacji": token, **_DANE_ZAPLATY}

    pierwszy = klient.post(_AKCJA_OBNIZENIE, data=dane, follow_redirects=False)
    assert pierwszy.status_code == 200
    assert "w korekcie deklaracji (P_67)" in pierwszy.text
    # Zakładki miesięcy i kategorii idą pod /skrzynka. Względne `?okres=` na tej stronie szłoby pod trasę POST i dało 405.
    assert 'href="/skrzynka?okres=' in pierwszy.text
    assert 'href="?' not in pierwszy.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM obnizenie_zobowiazania_vat") == [(1,)]

    powtorka = klient.post(_AKCJA_OBNIZENIE, data=dane, follow_redirects=False)
    assert powtorka.status_code == 200
    assert "w korekcie deklaracji (P_67)" in powtorka.text
    assert "wcześniejszego zapisu" in powtorka.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM obnizenie_zobowiazania_vat") == [(1,)]


@pokrywa_mutacje("usun_obnizenie_zobowiazania_vat")
def test_usuniecie_po_przyjetym_jpk_pokazuje_korekte_i_ponowne_wygenerowanie(klient, csrf_sesji, ustawienia: Any) -> None:
    """Po przyjętym JPK usunięcie wpisu też zostaje na stronie wyniku: zdanie o korekcie i przypomnienie o ponownym
    wygenerowaniu JPK z P_67. Przypomnienie idzie zawsze, więc usunięcie nie wraca 303 nawet bez uwagi."""
    _przyjety_jpk_2027_01(ustawienia)
    zapis = klient.post(
        _AKCJA_OBNIZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token(klient, _AKCJA_OBNIZENIE), **_DANE_ZAPLATY},
        follow_redirects=False,
    )
    assert zapis.status_code == 200
    [(wpis_id,)] = wiersze(ustawienia, "SELECT id FROM obnizenie_zobowiazania_vat")

    zla_strona = klient.get("/skrzynka")
    usun = klient.post(
        _AKCJA_USUN_OBNIZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": token_formularza(zla_strona.text, _AKCJA_USUN_OBNIZENIE),
            "obnizenie_id": str(wpis_id),
        },
        follow_redirects=False,
    )
    assert usun.status_code == 200
    assert "w korekcie deklaracji (P_67)" in usun.text
    assert "trzeba wygenerować ponownie" in usun.text
    assert 'href="/skrzynka?okres=' in usun.text
    assert 'href="?' not in usun.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM obnizenie_zobowiazania_vat") == [(0,)]
