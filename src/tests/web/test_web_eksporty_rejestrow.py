"""Eksporty i wydruk na stronie: wydruk KPiR, zamknięcia i ewidencja środków trwałych,
rejestry VAT i wyciągi bankowe.

Każdy POST woła tę samą funkcję co CLI i okno. Dowód to bajty pliku na dysku
(`20_BIEZACE` dla wydruku PDF, `dane/eksport` dla CSV), a odmowa programu
(brak danych do wydruku albo eksportu) wraca bez pliku.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.core.kwoty import parsuj_kwote, parsuj_procent
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from tests.web import dane_testowe
from tests.web.dane_ekranow import ROK
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj

TOKEN = "token-eksport-rejestrow-0123456789"


def _dane(csrf, token=TOKEN, **reszta):
    return {"csrf": csrf, "token_operacji": token, **reszta}


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="test")


@pokrywa_mutacje("drukuj_ksiege")
def test_wydruk_ksiegi_oddaje_pdf_i_zapisuje_go_w_biezacych(klient, konto, zegar, ustawienia, baza_ksiegowa):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/ksiega/wydruk", data=_dane(csrf, rok=str(ROK)))

    assert odp.status_code == 200, odp.text
    assert odp.content.startswith(b"%PDF")
    na_dysku = ustawienia.cfg.sciezka("biezace") / str(ROK) / "kpir" / f"kpir-{ROK}.pdf"
    assert na_dysku.read_bytes() == odp.content


def test_wydruk_roku_bez_wpisow_odmawia_bez_pliku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/ksiega/wydruk", data=_dane(csrf, token=TOKEN + "-pusty", rok="2024"))

    assert odp.status_code == 400
    assert "nie ma wpisów" in odp.text
    assert not list(ustawienia.cfg.sciezka("biezace").rglob("*.pdf"))


@pokrywa_mutacje("eksportuj_zamkniecia")
def test_eksport_zamkniec_bez_zamkniec_odmawia_bez_pliku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/ksiega/zamkniecia", data=_dane(csrf, token=TOKEN + "-zamkniecia"))

    assert odp.status_code == 400
    assert "Brak zamknięć" in odp.text
    assert not (ustawienia.cfg.sciezka("eksport") / "zamkniecia.csv").exists()


@pokrywa_mutacje("eksportuj_srodki_trwale")
def test_eksport_ewidencji_srodkow_oddaje_csv_z_dysku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    polecenia.przyjmij_srodek_trwaly(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=_kontekst(ustawienia),
        nazwa="Laptop",
        kst="491",
        data_przyjecia=date(ROK, 1, 10),
        wartosc_poczatkowa=parsuj_kwote("6000,00"),
        stawka_amortyzacji_roczna=parsuj_procent("20"),
    )
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/srodki-trwale/eksport", data=_dane(csrf, token=TOKEN + "-srodki"))

    assert odp.status_code == 200, odp.text
    plik = ustawienia.cfg.sciezka("eksport") / "srodki-trwale.csv"
    assert odp.content == plik.read_bytes()
    assert "Laptop" in plik.read_text(encoding="utf-8")


@pokrywa_mutacje("eksportuj_rejestr_vat")
def test_eksport_rejestru_bez_pozycji_odmawia_bez_pliku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/vat-jpk/rejestr-eksport", data=_dane(csrf, token=TOKEN + "-vat", rodzaj="sprzedaz", rok=str(ROK))
    )

    assert odp.status_code == 400
    assert "nic do wyeksportowania" in odp.text
    assert not (ustawienia.cfg.sciezka("eksport") / f"rejestr-vat-sprzedaz-{ROK}.csv").exists()


@pokrywa_mutacje("eksportuj_wyciagi")
def test_eksport_wyciagow_bez_pozycji_odmawia_bez_pliku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/bank/eksport", data=_dane(csrf, token=TOKEN + "-bank", rok=str(ROK)))

    assert odp.status_code == 400
    assert "nic do wyeksportowania" in odp.text
    assert not list(ustawienia.cfg.sciezka("eksport").glob("wyciagi-*.csv"))
