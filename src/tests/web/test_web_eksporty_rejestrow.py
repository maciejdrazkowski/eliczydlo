"""Eksporty i wydruk na stronie: wydruk KPiR, zamknięcia i ewidencja środków trwałych,
rejestry VAT i wyciągi bankowe.

Każdy POST woła tę samą funkcję co CLI i okno. Dowód to bajty pliku na dysku
(`20_BIEZACE` dla wydruku PDF, `dane/eksport` dla CSV), a odmowa programu
(brak danych do wydruku albo eksportu) wraca bez pliku.
"""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal

from eliczydlo.core import db
from eliczydlo.core.kwoty import parsuj_kwote, parsuj_procent
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.kpir import zamkniecie
from eliczydlo.rejestr_vat import model as rv_model
from tests.conftest import NIP_TESTOWY
from tests.test_bank_dopasowanie import _dodaj_pozycje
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


@pokrywa_mutacje("eksportuj_zamkniecia")
def test_eksport_zamkniec_po_zamknieciu_miesiaca_oddaje_csv_z_dysku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Miesiąc 2026-08 zamknięty bez wpisów KPiR: suma kontrolna to zera (przychód 0, koszty 0), zaliczka
    # i składka puste. Odpowiedź strony to bajty pliku `dane/eksport/zamkniecia.csv`: nagłówek i jeden wiersz.
    zamkniecie.zamknij_miesiac(baza_ksiegowa, "2026-08")
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/ksiega/zamkniecia", data=_dane(csrf, token=TOKEN + "-zamkniecia-ok"))

    assert odp.status_code == 200, odp.text
    plik = ustawienia.cfg.sciezka("eksport") / "zamkniecia.csv"
    assert odp.content == plik.read_bytes()
    wiersze = list(csv.reader(plik.read_text(encoding="utf-8").splitlines()))
    assert wiersze[0] == ["okres", "zamknieto_ts", "suma_kontrolna_kpir", "zaliczka_pit", "skladka_zdrowotna"]
    assert len(wiersze) == 2
    okres, zamknieto_ts, suma_kontrolna, zaliczka, skladka = wiersze[1]
    assert okres == "2026-08"
    assert zamknieto_ts  # czas z bazy, nie z tego testu
    assert suma_kontrolna == "przychod=0;koszty=0"
    assert (zaliczka, skladka) == ("", "")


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


def _zasiej_sprzedaz(conn) -> None:
    # Ta sama faktura i pozycja co w eksporcie rejestru VAT z CLI: zasilanie idzie przez `rejestr_vat.model`.
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef
        ) VALUES ('FV/2026/1', 2026, 1, '2026-08-10', '2026-08-10', ?, '1112223344',
                  'Odbiorca Testowy', 'ul. Testowa 1', 'vat', '1000', '230', '1230',
                  'przyjeta', '1234567890-20260810-ABCDEF123456-A1')
        """,
        (NIP_TESTOWY,),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', '1000', '1000', '23', '230', '1230')
        """,
        (faktura_id,),
    )
    rv_model.zasilanie_sprzedaz(conn, faktura_id)
    conn.commit()


def test_eksport_rejestru_sprzedazy_oddaje_csv_z_dysku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    _zasiej_sprzedaz(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/vat-jpk/rejestr-eksport", data=_dane(csrf, token=TOKEN + "-vat-ok", rodzaj="sprzedaz", rok=str(ROK))
    )

    assert odp.status_code == 200, odp.text
    plik = ustawienia.cfg.sciezka("eksport") / f"rejestr-vat-sprzedaz-{ROK}.csv"
    assert odp.content == plik.read_bytes()
    assert "FV/2026/1" in plik.read_text(encoding="utf-8")


def test_eksport_rejestru_z_tym_samym_tokenem_liczy_kazdy_rok_osobno(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Jeden token strony na dwa lata: rok bez pozycji (odmowa), potem rok z pozycjami.
    Przed poprawką klucz operacji nie niosł roku, więc drugi POST dostawał zapamiętaną odmowę za
    pierwszy rok, a plik za rok z pozycjami nie szedł do pobrania. Za 2025 nie ma sprzedaży (odmowa), za 2026
    jest jedna faktura FV/2026/1 z `_zasiej_sprzedaz`: netto 1000,00 zł, VAT 230,00 zł."""
    _zasiej_sprzedaz(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    bez_pozycji = klient.post(
        "/vat-jpk/rejestr-eksport",
        data=_dane(csrf, token=TOKEN + "-rok", rodzaj="sprzedaz", rok=str(ROK - 1)),
    )
    assert bez_pozycji.status_code == 400
    assert f"za {ROK - 1} nie ma pozycji" in bez_pozycji.text

    z_pozycjami = klient.post(
        "/vat-jpk/rejestr-eksport",
        data=_dane(csrf, token=TOKEN + "-rok", rodzaj="sprzedaz", rok=str(ROK)),
    )
    assert z_pozycjami.status_code == 200, z_pozycjami.text
    plik = ustawienia.cfg.sciezka("eksport") / f"rejestr-vat-sprzedaz-{ROK}.csv"
    assert z_pozycjami.content == plik.read_bytes()
    assert "FV/2026/1" in plik.read_text(encoding="utf-8")


def test_eksport_wyciagow_oddaje_csv_z_dysku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Ten sam zasiew co pozycja wyciągu w `test_web_bank`: rachunek PL0 i pozycja z 2026-09.
    _dodaj_pozycje(baza_ksiegowa, kwota=Decimal("500.00"), opis="przelew za fakture eksport")
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/bank/eksport", data=_dane(csrf, token=TOKEN + "-bank-ok", rok=str(ROK)))

    assert odp.status_code == 200, odp.text
    plik = ustawienia.cfg.sciezka("eksport") / f"wyciagi-{ROK}.csv"
    assert odp.content == plik.read_bytes()
    assert "przelew za fakture eksport" in plik.read_text(encoding="utf-8")


def _cfg_eksportu_roku(tmp_path):
    from eliczydlo.core.config import Konfiguracja

    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "Testowa", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2025, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
        },
    )


def test_eksport_rejestru_sprzedazy_za_rok_pisze_tylko_ten_rok(tmp_path, monkeypatch):
    """Rejestr sprzedaży za 2027 zapisuje tylko 2027. Lata 2025 i 2026 się nie przepisują, więc otwarty plik z innego
    roku nie przerywa eksportu. Stub 2025 zachowuje się jak katalog pod nazwą pliku (`IsADirectoryError`).
    Przed poprawką usługa przepisywała wszystkie lata: stub zostaje wołany trzy razy i eksport pada na 2025."""
    from eliczydlo.rejestr_vat import eksport as rv_eksport
    from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
    from tests.conftest import kontekst_testowy

    cfg = _cfg_eksportu_roku(tmp_path)
    conn = db.polacz(tmp_path / "eksport.db")
    wywolania: list[int] = []

    def _sprzedaz(_conn, rok, sciezka):
        wywolania.append(rok)
        if rok == 2025:
            raise IsADirectoryError(sciezka)
        return sciezka

    monkeypatch.setattr(uslugi_rejestr_vat, "_lata_sprzedazy", lambda _conn: [2025, 2026, 2027])
    monkeypatch.setattr(rv_eksport, "eksportuj_sprzedaz", _sprzedaz)
    try:
        plik = polecenia.eksportuj_rejestr_vat(cfg, conn, kontekst=kontekst_testowy(), rodzaj="sprzedaz", rok=2027)
    finally:
        conn.close()

    assert wywolania == [2027]
    assert plik is not None and plik.name == "rejestr-vat-sprzedaz-2027.csv"


def test_eksport_wyciagow_za_rok_pisze_tylko_ten_rok(tmp_path, monkeypatch):
    """Wyciągi za 2027 zapisują tylko 2027. Stub 2025 pada jak przy otwartym pliku z innego roku.
    Przed poprawką adapter regenerował trzy lata i wybierał jeden plik, więc eksport padał na 2025."""
    from eliczydlo.bank import eksport as bank_eksport
    from eliczydlo.uslugi import bank as uslugi_bank
    from tests.conftest import kontekst_testowy

    cfg = _cfg_eksportu_roku(tmp_path)
    conn = db.polacz(tmp_path / "eksport.db")
    wywolania: list[int] = []

    def _wyciagi(_conn, rok, sciezka):
        wywolania.append(rok)
        if rok == 2025:
            raise IsADirectoryError(sciezka)
        return sciezka

    monkeypatch.setattr(uslugi_bank, "_lata_w_wyciagach", lambda _conn: [2025, 2026, 2027])
    monkeypatch.setattr(bank_eksport, "eksportuj_wyciagi", _wyciagi)
    try:
        plik = polecenia.eksportuj_wyciagi(cfg, conn, kontekst=kontekst_testowy(), rok=2027)
    finally:
        conn.close()

    assert wywolania == [2027]
    assert plik is not None and plik.name == "wyciagi-2027.csv"
