"""Faktury VAT RR na stronie zakupów (art. 116 ustawy o VAT): rolnik, wystawienie i zapłata.

Trasy wołają te same adaptery co CLI i okno (`klienci/polecenia.py`, `uslugi/vat_rr.py`),
więc tu sprawdzam tylko granicę HTTP: odmowę bez tokena, zły numer, zapis rolnika i pokrycie."""

from __future__ import annotations

import re

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from reportlab.platypus import Paragraph, SimpleDocTemplate

from eliczydlo.core import db
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import model as kpir_model
from tests.web.dane_faktur import TOKEN, liczba, wiersz
from tests.conftest import oznacz_profil_vat
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import bez_nowego_tokenu


@pytest.fixture(autouse=True)
def _zegar_po_zaplatach_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zapłaty RR z 2027 r. są z przyszłości dla zegara CI (2026 r.), więc zegar programu stoi po nich."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))


def _podstawa(csrf: str, token: str = TOKEN) -> dict[str, str]:
    return {"csrf": csrf, "token_operacji": token}


@pokrywa_mutacje("dodaj_rolnika_rr")
def test_rolnik_rr_zapisuje_rolnika_i_nie_wystawia_faktury(klient, csrf_sesji, ustawienia):
    odpowiedz = klient.post(
        "/faktury-zakup/rr/rolnik",
        data={
            **_podstawa(csrf_sesji),
            "nazwa": "Jan Kowalski",
            "adres": "Wieś 1, 00-001 Wieś",
            "pesel": "44051401458",
            "nip": "",
            "rachunek": "10203040506070809010111213",
                "data_oswiadczenia": "2027-01-02",
                "wskazany_w_ksef": "nie",
            },
        )
    assert odpowiedz.status_code == 200
    assert liczba(ustawienia, "SELECT count(*) FROM rolnik_ryczaltowy") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_rr") == 0


def test_rolnik_rr_z_zla_data_oswiadczenia_to_400_i_nic_nie_zapisuje(klient, csrf_sesji, ustawienia):
    odpowiedz = klient.post(
        "/faktury-zakup/rr/rolnik",
        data={
            **_podstawa(csrf_sesji),
            "nazwa": "Jan Kowalski",
            "adres": "Wieś 1",
            "pesel": "44051401458",
            "data_oswiadczenia": "2027-13-45",
            "wskazany_w_ksef": "nie",
        },
    )
    assert odpowiedz.status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM rolnik_ryczaltowy") == 0


@pokrywa_mutacje("wystaw_fakture_rr")
def test_wystawienie_rr_zapisuje_fakture_w_serii_rr(klient, csrf_sesji, ustawienia):
    """Skutek w bazie: wiersz `faktura_rr` z numerem RR/2027/0001 i zwrotem 7 % od 10 000 zł netto, koszt netto
    w KPiR z dnia wystawienia, bez rejestru VAT (ten powstaje przy zapłacie)."""
    polaczenie = db.polacz(ustawienia.cfg.sciezka("baza_danych"))
    try:
        # KPiR wymaga remanentu początkowego roku przy każdym wpisie (kpir.model).
        kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2027, data_spisu=date(2027, 1, 4), wartosc=Decimal("0"))
        # Wystawienie i zapłata RR wymagają VAT czynnego (art. 116 ust. 1 ustawy o VAT).
        oznacz_profil_vat(polaczenie)
        polaczenie.execute(
            "INSERT INTO rolnik_ryczaltowy (nazwa, adres, pesel, nip, rachunek, data_oswiadczenia, wskazany_w_ksef) "
            "VALUES ('Jan Kowalski', 'Wieś 1', '44051401458', NULL, '10203040506070809010111213', '2027-01-02', 0)"
        )
        polaczenie.commit()
    finally:
        polaczenie.close()
    odpowiedz = klient.post(
        "/faktury-zakup/rr/wystaw",
        data={
            **_podstawa(csrf_sesji),
            "rolnik_id": "1",
            "data_nabycia": "2027-04-15",
            "data_wystawienia": "2027-04-15",
            "produkt": "Pszenica konsumpcyjna",
            "klasa_jakosc": "klasa I",
            "jednostka": "t",
            "ilosc": "10",
            "cena": "1000,00",
            "zwiazane_z_dostawa": "tak",
            "dostawa_ciagla": "nie",
        },
    )
    assert odpowiedz.status_code == 200
    # Strona się nie przeładowuje i formularz zostaje przy tym samym tokenie. Drugie wystawienie z innymi danymi to nowa
    # faktura, nie powtórka (skrót danych w kluczu operacji).
    assert odpowiedz.headers.get("HX-Refresh") is None
    bez_nowego_tokenu(odpowiedz.text)
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_rr WHERE numer = 'RR/2027/0001'") == 1
    assert liczba(
        ustawienia,
        "SELECT count(*) FROM kpir_wpis WHERE miesiac = '2027-04' AND kol12_zakup_towarow = '10000.00'",
    ) == 1
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup") == 0


@pokrywa_mutacje("zaplac_fakture_rr")
def test_zaplata_rr_ksieguje_zakup_i_rejestr_vat(klient, csrf_sesji, ustawienia):
    """Skutek w bazie: zapłata przelewem na rachunek rolnika daje wiersz `faktura_zakupu`,
    wpis rejestru zakupu z `VAT_RR` i prawo `pelne` (art. 116 ust. 6 pkt 2)."""
    polaczenie = db.polacz(ustawienia.cfg.sciezka("baza_danych"))
    try:
        # KPiR wymaga remanentu początkowego roku przy każdym zaksięgowaniu (art. 22 ust. 4 PIT, kpir.model).
        kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2027, data_spisu=date(2027, 1, 4), wartosc=Decimal("0"))
        # Wystawienie i zapłata RR wymagają VAT czynnego (art. 116 ust. 1 ustawy o VAT).
        oznacz_profil_vat(polaczenie)
        polaczenie.execute(
            "INSERT INTO rolnik_ryczaltowy (nazwa, adres, pesel, nip, rachunek, data_oswiadczenia, wskazany_w_ksef) "
            "VALUES ('Jan Kowalski', 'Wieś 1', '44051401458', NULL, '10203040506070809010111213', '2027-01-02', 0)"
        )
        polaczenie.execute(
            "INSERT INTO faktura_rr (rolnik_id, rok, numer_kolejny, numer, data_nabycia, data_wystawienia, "
            "zwiazane_z_dostawa, produkt, jednostka, ilosc, cena_jednostkowa, wartosc_netto, stawka_zwrotu, "
            "kwota_zwrotu, wartosc_brutto) VALUES (1, 2027, 1, 'RR/2027/0001', '2027-04-15', '2027-04-15', 1, "
            "'Pszenica', 't', '10', '1000.00', '10000.00', '0.07', '700.00', '10700.00')"
        )
        polaczenie.commit()
    finally:
        polaczenie.close()
    odpowiedz = klient.post(
        "/faktury-zakup/rr/zaplac",
        data={
            **_podstawa(csrf_sesji),
            "faktura_rr_id": "1",
            "data_zaplaty": "2027-04-20",
            "forma": "przelew",
            "rachunek": "10203040506070809010111213",
            "tytul_przelewu": "Zapłata faktury VAT RR/2027/0001 z 15.04.2027",
        },
    )
    assert odpowiedz.status_code == 200
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu WHERE numer_faktury = 'RR/2027/0001'") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup WHERE dokument_zakupu = 'VAT_RR' AND prawo_do_odliczenia = 'pelne'") == 1


def test_zaplata_rr_bez_tokena_csrf_jest_odrzucona(klient, ustawienia):
    odpowiedz = klient.post(
        "/faktury-zakup/rr/zaplac",
        data={
            "faktura_rr_id": "1",
            "data_zaplaty": "2027-04-20",
            "forma": "przelew",
            "rachunek": "10203040506070809010111213",
        },
    )
    # Bez sesji i CSRF trasa nie wykonuje zapisu: przekierowanie do logowania (303), nie 200.
    assert odpowiedz.status_code == 303
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu") == 0


def test_zaplata_rr_z_niepoprawnym_numerem_to_400(klient, csrf_sesji, ustawienia):
    odpowiedz = klient.post(
        "/faktury-zakup/rr/zaplac",
        data={**_podstawa(csrf_sesji), "faktura_rr_id": "nie-liczba", "data_zaplaty": "2027-04-20", "forma": "gotowka"},
    )
    assert odpowiedz.status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_zakupu") == 0


def _wystaw_rr_2027(klient, csrf_sesji, ustawienia) -> None:
    """Rolnik i faktura RR/2027/0001 przez trasę wystawienia, tak jak w teście wyżej."""
    polaczenie = db.polacz(ustawienia.cfg.sciezka("baza_danych"))
    try:
        kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2027, data_spisu=date(2027, 1, 4), wartosc=Decimal("0"))
        # Wystawienie i zapłata RR wymagają VAT czynnego (art. 116 ust. 1 ustawy o VAT).
        oznacz_profil_vat(polaczenie)
        polaczenie.execute(
            "INSERT INTO rolnik_ryczaltowy (nazwa, adres, pesel, nip, rachunek, data_oswiadczenia, wskazany_w_ksef) "
            "VALUES ('Jan Kowalski', 'Wieś 1', '44051401458', NULL, '10203040506070809010111213', '2027-01-02', 0)"
        )
        polaczenie.commit()
    finally:
        polaczenie.close()
    odpowiedz = klient.post(
        "/faktury-zakup/rr/wystaw",
        data={
            **_podstawa(csrf_sesji),
            "rolnik_id": "1",
            "data_nabycia": "2027-04-15",
            "data_wystawienia": "2027-04-15",
            "produkt": "Pszenica konsumpcyjna",
            "klasa_jakosc": "klasa I",
            "jednostka": "t",
            "ilosc": "10",
            "cena": "1000,00",
            "zwiazane_z_dostawa": "tak",
            "dostawa_ciagla": "nie",
        },
    )
    assert odpowiedz.status_code == 200


@pokrywa_mutacje("pdf_faktury_rr")
def test_pdf_faktury_rr_z_tabeli_zapisuje_plik_i_oddaje_go(klient, csrf_sesji, ustawienia):
    _wystaw_rr_2027(klient, csrf_sesji, ustawienia)

    odpowiedz = klient.post("/faktury-zakup/rr/pdf", data={"csrf": csrf_sesji, "faktura_rr_id": "1"})

    assert odpowiedz.status_code == 200
    assert odpowiedz.headers["content-type"].startswith("application/pdf")
    wydruk = (ustawienia.cfg.sciezka("biezace") / "2027" / "vat-rr" / "RR_2027_0001.pdf").read_bytes()
    assert wydruk.startswith(b"%PDF")


def test_drugi_wydruk_po_zaplacie_ma_zaplate_w_tresci(klient, csrf_sesji, ustawienia, monkeypatch):
    """Wydruk przed zapłatą i po niej: pierwszy mówi, że zapłaty nie ma, drugi niesie przelew z rachunkiem.
    Porównanie bajtów nie wystarcza, bo dwa rendery różnią się znacznikiem czasu, a plik z tym samym
    treścią mógłby przejść i bez zapłaty. Test czyta akapity, które reportlab dostaje do złożenia
    (przechwycone przed budowaniem PDF-u)."""
    akapity: list[str] = []
    oryginal = SimpleDocTemplate.build

    def przechwyc(self, story, *args, **kwargs):
        akapity.extend(p.getPlainText() for p in story if isinstance(p, Paragraph))
        return oryginal(self, story, *args, **kwargs)

    monkeypatch.setattr(SimpleDocTemplate, "build", przechwyc)
    _wystaw_rr_2027(klient, csrf_sesji, ustawienia)
    przed = klient.post("/faktury-zakup/rr/pdf", data={"csrf": csrf_sesji, "faktura_rr_id": "1"})
    assert przed.status_code == 200
    assert any("Zapłata: jeszcze nie dokonano" in t for t in akapity)

    zaplata = klient.post(
        "/faktury-zakup/rr/zaplac",
        data={
            **_podstawa(csrf_sesji, TOKEN + "z"),
            "faktura_rr_id": "1",
            "data_zaplaty": "2027-04-20",
            "forma": "przelew",
            "rachunek": "10203040506070809010111213",
            "tytul_przelewu": "Zapłata faktury VAT RR/2027/0001 z 15.04.2027",
        },
    )
    assert zaplata.status_code == 200

    od_po = len(akapity)
    po = klient.post("/faktury-zakup/rr/pdf", data={"csrf": csrf_sesji, "faktura_rr_id": "1"})

    assert po.status_code == 200
    po_akapity = akapity[od_po:]
    assert not any("jeszcze nie dokonano" in t for t in po_akapity)
    assert any("Zapłata: przelewem dnia" in t and "10203040506070809010111213" in t for t in po_akapity)


def test_zaplata_rr_gotowka_bez_tytulu_idzie_bez_odliczenia(klient, csrf_sesji, ustawienia):
    """Gotówka nie wymaga tytułu: formularz bez tytułu i rachunku daje zapłatę bez odliczenia (art. 116 ust. 6 pkt 2)."""
    _wystaw_rr_2027(klient, csrf_sesji, ustawienia)

    odpowiedz = klient.post(
        "/faktury-zakup/rr/zaplac",
        data={
            **_podstawa(csrf_sesji, TOKEN + "g"),
            "faktura_rr_id": "1",
            "data_zaplaty": "2027-04-20",
            "forma": "gotowka",
            "rachunek": "",
            "tytul_przelewu": "",
        },
    )

    assert odpowiedz.status_code == 200
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup WHERE dokument_zakupu = 'VAT_RR' AND prawo_do_odliczenia = 'brak'") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup WHERE dokument_zakupu = 'VAT_RR' AND prawo_do_odliczenia = 'pelne'") == 0


def test_pdf_faktury_rr_z_zlym_numerem_to_400(klient, csrf_sesji, ustawienia):
    odpowiedz = klient.post(
        "/faktury-zakup/rr/pdf",
        data={**_podstawa(csrf_sesji, TOKEN + "q"), "faktura_rr_id": "nie-liczba"},
    )

    assert odpowiedz.status_code == 400


def test_strona_zakupu_pokazuje_fakture_rr_i_rolnika_z_listy(klient, csrf_sesji, ustawienia):
    _wystaw_rr_2027(klient, csrf_sesji, ustawienia)

    tekst = klient.get("/faktury-zakup?rok=2027").text

    assert "RR/2027/0001" in tekst
    assert 'name="faktura_rr_id" value="1"' in tekst
    assert '<option value="1">1: Jan Kowalski</option>' in tekst


def _rolnik_2027(ustawienia) -> None:
    """Remanent 2027 i rolnik ryczałtowy, bez faktury, żeby testy odmów zaczynały od czystego stanu."""
    polaczenie = db.polacz(ustawienia.cfg.sciezka("baza_danych"))
    try:
        kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2027, data_spisu=date(2027, 1, 4), wartosc=Decimal("0"))
        # Wystawienie i zapłata RR wymagają VAT czynnego (art. 116 ust. 1 ustawy o VAT).
        oznacz_profil_vat(polaczenie)
        polaczenie.execute(
            "INSERT INTO rolnik_ryczaltowy (nazwa, adres, pesel, nip, rachunek, data_oswiadczenia, wskazany_w_ksef) "
            "VALUES ('Jan Kowalski', 'Wieś 1', '44051401458', NULL, '10203040506070809010111213', '2027-01-02', 0)"
        )
        polaczenie.commit()
    finally:
        polaczenie.close()


def test_wystawienie_rr_po_odmowie_terminu_zwalnia_token_i_poprawka_sie_uda(klient, csrf_sesji, ustawienia):
    """Nabycie 2027-04-01, wystawienie 2027-04-15: 7. dzień to 2027-04-08, więc to odmowa domeny. Odmowa
    wraca fragmentem z powodem, a token zostaje wolny: poprawka z tej samej strony wystawia fakturę."""
    _rolnik_2027(ustawienia)
    dane = {
        **_podstawa(csrf_sesji, TOKEN + "w"),
        "rolnik_id": "1",
        "data_nabycia": "2027-04-01",
        "produkt": "Pszenica konsumpcyjna",
        "klasa_jakosc": "klasa I",
        "jednostka": "t",
        "ilosc": "10",
        "cena": "1000,00",
        "zwiazane_z_dostawa": "tak",
        "dostawa_ciagla": "nie",
    }

    zle = klient.post("/faktury-zakup/rr/wystaw", data={**dane, "data_wystawienia": "2027-04-15"})

    assert zle.status_code == 400
    assert "najpóźniej 7. dnia" in zle.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_rr") == 0
    dobre = klient.post("/faktury-zakup/rr/wystaw", data={**dane, "data_wystawienia": "2027-04-08"})
    assert dobre.status_code == 200
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_rr WHERE numer = 'RR/2027/0001'") == 1


def test_rolnik_rr_z_zlym_peselem_zwalnia_token_i_poprawka_sie_uda(klient, csrf_sesji, ustawienia):
    """PESEL z 10 cyframi to odmowa domeny przed zapisem. Poprawka z tym samym tokenem zapisuje rolnika."""
    dane = {
        **_podstawa(csrf_sesji, TOKEN + "r"),
        "nazwa": "Jan Kowalski",
        "adres": "Wieś 1, 00-001 Wieś",
        "nip": "",
        "rachunek": "10203040506070809010111213",
        "data_oswiadczenia": "2027-01-02",
        "wskazany_w_ksef": "nie",
    }

    zle = klient.post("/faktury-zakup/rr/rolnik", data={**dane, "pesel": "4405140145"})

    assert zle.status_code == 400
    assert "PESEL ma 11 cyfr" in zle.text
    assert liczba(ustawienia, "SELECT count(*) FROM rolnik_ryczaltowy") == 0
    dobre = klient.post("/faktury-zakup/rr/rolnik", data={**dane, "pesel": "44051401458"})
    assert dobre.status_code == 200
    assert liczba(ustawienia, "SELECT count(*) FROM rolnik_ryczaltowy") == 1


def test_strona_pokazuje_zaplate_nieoplaconej_faktury_z_tytulem_z_podpowiedzia(klient, csrf_sesji, ustawienia):
    """Nieopłacona faktura ma formularz zapłaty przy swoim wierszu, a tytuł przelewu jest podpowiedziany z numeru faktury."""
    _wystaw_rr_2027(klient, csrf_sesji, ustawienia)

    tekst = klient.get("/faktury-zakup?rok=2027").text

    assert re.search(r'action="/faktury-zakup/rr/zaplac(?:\?okres=[0-9]{4}-[0-9]{2})"', tekst)
    assert 'id="zap-1-dzien" name="data_zaplaty"' in tekst
    assert 'id="zap-1-forma" name="forma"' in tekst
    assert 'id="zap-1-rachunek" name="rachunek"' in tekst
    # Tytuł przelewu zostaje pusty (bez value), a numer i data faktury są podpowiedzią obok do przepisania.
    assert 'id="zap-1-tytul" name="tytul_przelewu">' in tekst
    assert "Do przepisania z wyciągu: Zapłata faktury VAT RR/2027/0001 z 15.04.2027" in tekst
    assert "chyba że podasz identyfikator dokumentu zapłaty (drukowany na fakturze)" in tekst
    assert "Zapłać fakturę RR/2027/0001" in tekst
    assert 'id="wynik-rr-zaplac" aria-live="polite"' in tekst


@pokrywa_mutacje("skoryguj_fakture_rr")
def test_strona_wystawia_korekte_i_pokazuje_ja_przy_fakturze_pierwotnej(klient, csrf_sesji, ustawienia):
    """Korekta idzie przez `polecenia.skoryguj_fakture_rr` (ta sama usluga co CLI `rr korekta`). Lista pokazuje wiersz
    KOREKTA z numerem faktury korygowanej, a oznaczenie omyłki jest wymagane."""
    _wystaw_rr_2027(klient, csrf_sesji, ustawienia)
    tekst_przed = klient.get("/faktury-zakup?rok=2027").text
    assert re.search(r'action="/faktury-zakup/rr/korekta(?:\?okres=[0-9]{4}-[0-9]{2})"', tekst_przed)
    assert 'name="oczywista_omylka" required' in tekst_przed
    # Korekta przed zapłatą nie ma zwrotu do rozliczenia, więc formularz nie pyta o dzień przepływu.
    assert 'name="data_przeplywu"' not in tekst_przed
    assert 'id="tok-rr-korekta-1"' not in tekst_przed

    odpowiedz = klient.post(
        "/faktury-zakup/rr/korekta",
        data={
            **_podstawa(csrf_sesji, TOKEN + "k"),
            "faktura_rr_id": "1",
            "data_korekty": "2027-04-16",
            "ilosc": "10",
            "cena": "100",
            "oczywista_omylka": "tak",
        },
    )
    assert odpowiedz.status_code == 200
    # Formularz zostaje przy tym samym tokenie: kolejna korekta z innymi danymi to nowy zapis (skrót danych).
    bez_nowego_tokenu(odpowiedz.text)
    assert wiersz(ustawienia, "SELECT numer, rodzaj, korygowana_id FROM faktura_rr WHERE numer = 'RR/2027/0002'") == (
        "RR/2027/0002",
        "korekta",
        1,
    )
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup") == 0

    tekst = klient.get("/faktury-zakup?rok=2027").text
    assert "<td>RR/2027/0002</td>" in tekst
    assert "korekta faktury RR/2027/0001" in tekst


def test_rozliczenie_korekty_w_okresie_ze_zlozonym_jpk_pokazuje_zdanie_o_korekcie(klient, csrf_sesji, ustawienia):
    # Wiersz rejestru wpada w paździenik 2026, za który JPK jest złożony: strona musi powiedzieć o korekcie ewidencji
    # (art. 109 ust. 3e ustawy o VAT), a nie tylko podać numer wiersza.
    _zaplacona_korekta_2026(klient, csrf_sesji, ustawienia)
    polaczenie = db.polacz(ustawienia.cfg.sciezka("baza_danych"))
    try:
        polaczenie.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('inny', 'JPK_V7M', '2026-10', '2026-11-20', 'przyjete', 'recznie')"
        )
        polaczenie.commit()
    finally:
        polaczenie.close()

    dobre = klient.post(
        "/faktury-zakup/rr/rozlicz-korekte",
        data={
            **_podstawa(csrf_sesji, TOKEN + "q"),
            "korekta_rr_id": "2",
            "rachunek": "",
            "tytul_przelewu": "",
            "dokument_zaplaty": "",
            "data_przeplywu": "2026-10-15",
        },
    )
    assert dobre.status_code == 200
    assert "art. 109 ust. 3e" in dobre.text


@pokrywa_mutacje("cofnij_zaplate_rr")
def test_strona_cofa_zaplate_i_wraca_formularz_zaplaty(klient, csrf_sesji, ustawienia):
    _wystaw_rr_2027(klient, csrf_sesji, ustawienia)
    klient.post(
        "/faktury-zakup/rr/zaplac",
        data={
            **_podstawa(csrf_sesji, TOKEN + "z"),
            "faktura_rr_id": "1",
            "data_zaplaty": "2027-04-20",
            "forma": "przelew",
            "rachunek": "10203040506070809010111213",
            "tytul_przelewu": "Zapłata faktury VAT RR/2027/0001 z 15.04.2027",
        },
    )
    assert re.search(r'action="/faktury-zakup/rr/cofnij-zaplate(?:\?okres=[0-9]{4}-[0-9]{2})"', klient.get("/faktury-zakup?rok=2027").text)

    odpowiedz = klient.post(
        "/faktury-zakup/rr/cofnij-zaplate",
        data={**_podstawa(csrf_sesji, TOKEN + "c"), "faktura_rr_id": "1"},
    )
    assert odpowiedz.status_code == 200
    assert wiersz(
        ustawienia, "SELECT data_zaplaty, faktura_zakupu_id, ma_prawo_odliczenia FROM faktura_rr WHERE numer = 'RR/2027/0001'"
    ) == (None, None, None)
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup WHERE dokument_zakupu = 'VAT_RR'") == 0

    tekst = klient.get("/faktury-zakup?rok=2027").text
    assert not re.search(r'action="/faktury-zakup/rr/cofnij-zaplate(?:\?[^"]*)?"', tekst)
    assert re.search(r'action="/faktury-zakup/rr/zaplac(?:\?okres=[0-9]{4}-[0-9]{2})"', tekst)


def test_strona_po_zaplacie_nie_ma_formularza_i_pokazuje_odliczenie(klient, csrf_sesji, ustawienia):
    _wystaw_rr_2027(klient, csrf_sesji, ustawienia)
    odpowiedz = klient.post(
        "/faktury-zakup/rr/zaplac",
        data={
            **_podstawa(csrf_sesji, TOKEN + "z"),
            "faktura_rr_id": "1",
            "data_zaplaty": "2027-04-20",
            "forma": "przelew",
            "rachunek": "10203040506070809010111213",
            "tytul_przelewu": "Zapłata faktury VAT RR/2027/0001 z 15.04.2027",
        },
    )
    assert odpowiedz.status_code == 200

    tekst = klient.get("/faktury-zakup?rok=2027").text

    assert not re.search(r'action="/faktury-zakup/rr/zaplac(?:\?[^"]*)?"', tekst)
    assert "<td>tak</td>" in tekst


def test_strona_zakupu_ma_cele_z_odmowa_dla_formularzy_rr(klient, csrf_sesji, ustawienia):
    """Formularze RR mają cel z `aria-live`, do którego `ui.js` wstawia też odmowy 400."""
    _rolnik_2027(ustawienia)

    tekst = klient.get("/faktury-zakup?rok=2027").text

    assert 'id="wynik-rr-wystaw" aria-live="polite"' in tekst
    assert 'id="wynik-rr-rolnik" aria-live="polite"' in tekst


def test_strona_zakupu_ma_formularze_wystawienia_i_rolnika_rr(klient, csrf_sesji, ustawienia):
    """Strona ma formularze trzech tras VAT RR z tokenem operacji i CSRF: bez nich trasy są nieosiągalne z interfejsu."""
    _rolnik_2027(ustawienia)

    tekst = klient.get("/faktury-zakup?rok=2027").text

    assert re.search(r'action="/faktury-zakup/rr/wystaw(?:\?okres=[0-9]{4}-[0-9]{2})"', tekst)
    assert re.search(r'action="/faktury-zakup/rr/rolnik(?:\?okres=[0-9]{4}-[0-9]{2})"', tekst)
    assert 'name="token_operacji" value="' in tekst
    assert 'name="csrf" value="' in tekst


def test_zle_tak_nie_przy_wystawieniu_rr_zwalnia_token(klient, csrf_sesji, ustawienia):
    """Odpowiedź tak/nie sprawdza się przed rezerwacją tokenu: zły zapis wraca odmową jako fragment,
    a ta sama strona z poprawnym polem i tym samym tokenem wystawia fakturę."""
    _rolnik_2027(ustawienia)
    dane = {
        **_podstawa(csrf_sesji, TOKEN + "t"),
        "rolnik_id": "1",
        "data_nabycia": "2027-04-01",
        "data_wystawienia": "2027-04-08",
        "produkt": "Pszenica konsumpcyjna",
        "klasa_jakosc": "klasa I",
        "jednostka": "t",
        "ilosc": "10",
        "cena": "1000,00",
        "dostawa_ciagla": "nie",
    }

    zle = klient.post("/faktury-zakup/rr/wystaw", data={**dane, "zwiazane_z_dostawa": ""})

    assert "wybierz tak albo nie" in zle.text
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_rr") == 0
    dobre = klient.post("/faktury-zakup/rr/wystaw", data={**dane, "zwiazane_z_dostawa": "tak"})
    assert dobre.status_code == 200
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_rr WHERE numer = 'RR/2027/0001'") == 1


def test_zle_tak_nie_przy_rolniku_rr_zwalnia_token(klient, csrf_sesji, ustawienia):
    """Pole „rolnik wskazał nabywcę w KSeF” bez odpowiedzi to odmowa przed zapisem; ten sam token zapisuje rolnika."""
    dane = {
        **_podstawa(csrf_sesji, TOKEN + "u"),
        "nazwa": "Jan Kowalski",
        "adres": "Wieś 1, 00-001 Wieś",
        "pesel": "44051401458",
        "nip": "",
        "rachunek": "10203040506070809010111213",
        "data_oswiadczenia": "2027-01-02",
    }

    zle = klient.post("/faktury-zakup/rr/rolnik", data={**dane, "wskazany_w_ksef": ""})

    assert "wybierz tak albo nie" in zle.text
    assert liczba(ustawienia, "SELECT count(*) FROM rolnik_ryczaltowy") == 0
    dobre = klient.post("/faktury-zakup/rr/rolnik", data={**dane, "wskazany_w_ksef": "nie"})
    assert dobre.status_code == 200
    assert liczba(ustawienia, "SELECT count(*) FROM rolnik_ryczaltowy") == 1


def test_strona_zakupu_ma_pole_klasy_lub_jakosci_produktu_rr(klient, csrf_sesji, ustawienia):
    # Art. 116 ust. 2 pkt 6 ustawy o VAT: klasa albo jakość produktu jest elementem faktury RR. Trasa wymaga pola,
    # więc formularz strony musi je zbierać, inaczej każde wystawienie z przeglądarki odmawia jako puste.
    _rolnik_2027(ustawienia)
    tekst = klient.get("/faktury-zakup?rok=2027").text
    assert 'name="klasa_jakosc"' in tekst


def _rolnik_2026(ustawienia) -> None:
    """Remanent 2026 i rolnik ryczałtowy dla faktur z datami 2026. Rozliczenie przepływu bierze dziś z zegara,
    więc zdarzenia z 2027 byłyby w przyszłości i odmówiłyby przed zapisem."""
    polaczenie = db.polacz(ustawienia.cfg.sciezka("baza_danych"))
    try:
        kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2026, data_spisu=date(2026, 1, 4), wartosc=Decimal("0"))
        oznacz_profil_vat(polaczenie)
        polaczenie.execute(
            "INSERT INTO rolnik_ryczaltowy (nazwa, adres, pesel, nip, rachunek, data_oswiadczenia, wskazany_w_ksef) "
            "VALUES ('Jan Kowalski', 'Wieś 1', '44051401458', NULL, '10203040506070809010111213', '2026-01-02', 0)"
        )
        polaczenie.commit()
    finally:
        polaczenie.close()


def _zaplacona_korekta_2026(klient, csrf_sesji, ustawienia) -> None:
    """Faktura RR/2026/0001: 10 t po 1000 zł netto, zwrot 7 % = 700 zł, zapłacona przelewem z tytułem (odliczenie).
    Korekta RR/2026/0002 z 05.05.2026 do 700 zł za tonę: 7000 zł netto, zwrot 490 zł."""
    _rolnik_2026(ustawienia)
    wystawienie = klient.post(
        "/faktury-zakup/rr/wystaw",
        data={
            **_podstawa(csrf_sesji, TOKEN + "a"),
            "rolnik_id": "1",
            "data_nabycia": "2026-04-15",
            "data_wystawienia": "2026-04-15",
            "produkt": "Pszenica konsumpcyjna",
            "klasa_jakosc": "klasa I",
            "jednostka": "t",
            "ilosc": "10",
            "cena": "1000,00",
            "zwiazane_z_dostawa": "tak",
            "dostawa_ciagla": "nie",
        },
    )
    assert wystawienie.status_code == 200
    zaplata = klient.post(
        "/faktury-zakup/rr/zaplac",
        data={
            **_podstawa(csrf_sesji, TOKEN + "b"),
            "faktura_rr_id": "1",
            "data_zaplaty": "2026-04-20",
            "forma": "przelew",
            "rachunek": "10203040506070809010111213",
            "tytul_przelewu": "Zapłata faktury VAT RR/2026/0001 z 15.04.2026",
        },
    )
    assert zaplata.status_code == 200
    korekta = klient.post(
        "/faktury-zakup/rr/korekta",
        data={
            **_podstawa(csrf_sesji, TOKEN + "c"),
            "faktura_rr_id": "1",
            "data_korekty": "2026-05-05",
            "ilosc": "10",
            "cena": "700",
            "oczywista_omylka": "nie",
        },
    )
    assert korekta.status_code == 200


@pokrywa_mutacje("rozlicz_korekte_rr")
def test_rozliczenie_korekty_zapisuje_wiersz_rejestru_w_okresie_przeplywu(klient, csrf_sesji, ustawienia):
    """Zwrot zmniejsza odliczenie: w maju 2026 wiersz rejestru ma zmianę netto 7000 - 10000 = -3000 zł i zmianę
    zwrotu 490 - 700 = -210 zł (art. 116 ust. 6a pkt 1). Odmowa przed dniem korekty zwalnia token, więc poprawka
    z tym samym tokenem się udaje."""
    _zaplacona_korekta_2026(klient, csrf_sesji, ustawienia)
    assert "Rozlicz korektę RR/2026/0002" in klient.get("/faktury-zakup?rok=2026").text

    dane = {
        **_podstawa(csrf_sesji, TOKEN + "p"),
        "korekta_rr_id": "2",
        "rachunek": "",
        "tytul_przelewu": "",
        "dokument_zaplaty": "",
    }
    zle = klient.post("/faktury-zakup/rr/rozlicz-korekte", data={**dane, "data_przeplywu": "2026-05-01"})
    assert zle.status_code == 400
    assert "przed korektą" in zle.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup WHERE dowod_zakupu = 'RR/2026/0002'") == 0

    dobre = klient.post("/faktury-zakup/rr/rozlicz-korekte", data={**dane, "data_przeplywu": "2026-05-10"})
    assert dobre.status_code == 200
    assert wiersz(
        ustawienia,
        "SELECT okres, dokument_zakupu, prawo_do_odliczenia, k_42, k_43, bfk, dowod_zakupu "
        "FROM rejestr_vat_zakup WHERE dowod_zakupu = 'RR/2026/0002'",
    ) == ("2026-05", "VAT_RR", "pelne", "-3000.00", "-210.00", 1, "RR/2026/0002")
    assert wiersz(ustawienia, "SELECT data_przeplywu, rozliczenie_prawo FROM faktura_rr WHERE numer = 'RR/2026/0002'") == (
        "2026-05-10",
        1,
    )
    assert not re.search(r'action="/faktury-zakup/rr/rozlicz-korekte(?:\?[^"]*)?"', klient.get("/faktury-zakup?rok=2026").text)


def test_rozliczenie_korekt_znoszacych_sie_nie_obiecuje_odliczenia(klient, csrf_sesji, ustawienia):
    """Korekta RR/2026/0003 przywraca cenę 1000 zł, więc razem z RR/2026/0002 daje zmianę zero. Rozliczenie nie
    tworzy wiersza rejestru i strona to mówi, zamiast wskazywać okres odliczenia."""
    _zaplacona_korekta_2026(klient, csrf_sesji, ustawienia)
    powrot = klient.post(
        "/faktury-zakup/rr/korekta",
        data={
            **_podstawa(csrf_sesji, TOKEN + "d"),
            "faktura_rr_id": "1",
            "data_korekty": "2026-05-06",
            "ilosc": "10",
            "cena": "1000",
            "oczywista_omylka": "nie",
        },
    )
    assert powrot.status_code == 200

    odpowiedz = klient.post(
        "/faktury-zakup/rr/rozlicz-korekte",
        data={
            **_podstawa(csrf_sesji, TOKEN + "p"),
            "korekta_rr_id": "3",
            "data_przeplywu": "2026-05-10",
            "rachunek": "",
            "tytul_przelewu": "",
            "dokument_zaplaty": "",
        },
    )

    assert odpowiedz.status_code == 200
    assert "bez wiersza rejestru" in odpowiedz.text
    assert "odliczenie w okresie" not in odpowiedz.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_zakup WHERE dowod_zakupu LIKE 'RR/2026/000%'") == 1


def test_strona_przekazuje_potwierdzenie_numeru_korekty_do_uslugi(klient, csrf_sesji, ustawienia, monkeypatch):
    """Pole „dokument zapłaty zawiera numer i datę korekty” idzie do `rozlicz_korekte_rr` jako bool. Domyślnie
    puste, więc bez zaznaczenia przychodzi False. Pierwsza próba z dniem przed korektą odmawia i zwalnia token,
    druga z tym samym tokenem i zaznaczonym polem przechodzi."""
    _zaplacona_korekta_2026(klient, csrf_sesji, ustawienia)
    assert 'name="dokument_ma_numer_korekty" value="tak">' in klient.get("/faktury-zakup?rok=2026").text

    przekazane: list[bool] = []
    oryginal = polecenia.rozlicz_korekte_rr

    def przechwyc(*args, **kwargs):
        przekazane.append(kwargs["dokument_ma_numer_korekty"])
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(polecenia, "rozlicz_korekte_rr", przechwyc)
    dane = {
        **_podstawa(csrf_sesji, TOKEN + "p"),
        "korekta_rr_id": "2",
        "rachunek": "",
        "tytul_przelewu": "",
        "dokument_zaplaty": "",
    }
    zle = klient.post("/faktury-zakup/rr/rozlicz-korekte", data={**dane, "data_przeplywu": "2026-05-01"})
    assert zle.status_code == 400
    dobre = klient.post(
        "/faktury-zakup/rr/rozlicz-korekte",
        data={**dane, "data_przeplywu": "2026-05-10", "dokument_ma_numer_korekty": "tak"},
    )
    assert dobre.status_code == 200
    assert przekazane == [False, True]


_ZAPISANY_NRB = "10203040506070809010111213"
_SELECT_ROLNIKA = "SELECT nazwa, adres, pesel, rachunek, wskazany_w_ksef FROM rolnik_ryczaltowy WHERE id = 1"


@pokrywa_mutacje("zmien_rolnika_rr")
def test_zmien_rolnika_pusty_rachunek_zostawia_zapisany_nrb(klient, csrf_sesji, ustawienia):
    """Pusty rachunek nie kasuje zapisanego NRB: zmienia się adres i wskazanie, rachunek zostaje. Nazwa i PESEL zostają."""
    _rolnik_2027(ustawienia)

    odpowiedz = klient.post(
        "/faktury-zakup/rr/rolnik/zmien",
        data={
            **_podstawa(csrf_sesji, TOKEN + "m"),
            "rolnik_id": "1",
            "adres": "Wieś 7, 00-007 Wieś",
            "rachunek": "",
            "wskazany_w_ksef": "tak",
        },
    )

    assert odpowiedz.status_code == 200
    # Wejście: pusty rachunek, zapisany NRB z fixture `_rolnik_2027` = 10203040506070809010111213.
    assert wiersz(ustawienia, _SELECT_ROLNIKA) == ("Jan Kowalski", "Wieś 7, 00-007 Wieś", "44051401458", _ZAPISANY_NRB, 1)


def test_zmien_rolnika_z_zaznaczonym_usunieciem_kasuje_rachunek(klient, csrf_sesji, ustawienia):
    _rolnik_2027(ustawienia)

    odpowiedz = klient.post(
        "/faktury-zakup/rr/rolnik/zmien",
        data={
            **_podstawa(csrf_sesji, TOKEN + "u"),
            "rolnik_id": "1",
            "adres": "Wieś 7, 00-007 Wieś",
            "rachunek": "",
            "usun_rachunek": "tak",
            "wskazany_w_ksef": "nie",
        },
    )

    assert odpowiedz.status_code == 200
    assert wiersz(ustawienia, _SELECT_ROLNIKA) == ("Jan Kowalski", "Wieś 7, 00-007 Wieś", "44051401458", None, 0)


def test_zmien_rolnika_z_nowym_nrb_zapisuje_nowy_rachunek(klient, csrf_sesji, ustawienia):
    _rolnik_2027(ustawienia)
    nowy = "99000011112222333344445566"

    odpowiedz = klient.post(
        "/faktury-zakup/rr/rolnik/zmien",
        data={
            **_podstawa(csrf_sesji, TOKEN + "w"),
            "rolnik_id": "1",
            "adres": "Wieś 1",
            "rachunek": nowy,
            "wskazany_w_ksef": "tak",
        },
    )

    assert odpowiedz.status_code == 200
    assert wiersz(ustawienia, _SELECT_ROLNIKA) == ("Jan Kowalski", "Wieś 1", "44051401458", nowy, 1)


def test_zmien_rolnika_z_niepoprawnym_znacznikiem_usuniecia_to_400(klient, csrf_sesji, ustawienia):
    _rolnik_2027(ustawienia)

    odpowiedz = klient.post(
        "/faktury-zakup/rr/rolnik/zmien",
        data={
            **_podstawa(csrf_sesji, TOKEN + "x"),
            "rolnik_id": "1",
            "adres": "Wieś 7",
            "rachunek": "",
            "usun_rachunek": "nie",
            "wskazany_w_ksef": "tak",
        },
    )

    assert odpowiedz.status_code == 400
    assert wiersz(ustawienia, _SELECT_ROLNIKA) == ("Jan Kowalski", "Wieś 1", "44051401458", _ZAPISANY_NRB, 0)


def test_zmien_rolnika_z_zlym_numerem_to_400_i_nic_nie_zmienia(klient, csrf_sesji, ustawienia):
    _rolnik_2027(ustawienia)

    odpowiedz = klient.post(
        "/faktury-zakup/rr/rolnik/zmien",
        data={
            **_podstawa(csrf_sesji, TOKEN + "n"),
            "rolnik_id": "nie-liczba",
            "adres": "Wieś 7, 00-007 Wieś",
            "rachunek": "",
            "wskazany_w_ksef": "nie",
        },
    )

    assert odpowiedz.status_code == 400
    assert wiersz(ustawienia, "SELECT adres, wskazany_w_ksef FROM rolnik_ryczaltowy WHERE id = 1") == ("Wieś 1", 0)
