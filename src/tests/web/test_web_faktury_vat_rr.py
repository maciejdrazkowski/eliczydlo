"""Faktury VAT RR na stronie zakupów (art. 116 ustawy o VAT): rolnik, wystawienie i zapłata.

Trasy wołają te same adaptery co CLI i okno (`klienci/polecenia.py`, `uslugi/vat_rr.py`),
więc tu sprawdzam tylko granicę HTTP: odmowę bez tokena, zły numer, zapis rolnika i pokrycie."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from reportlab.platypus import Paragraph, SimpleDocTemplate

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from tests.web.dane_faktur import TOKEN, liczba
from tests.conftest import oznacz_profil_vat
from tests.web.mapa_pokrycia import pokrywa_mutacje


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

    assert 'action="/faktury-zakup/rr/zaplac"' in tekst
    assert 'id="zap-1-dzien" name="data_zaplaty"' in tekst
    assert 'id="zap-1-forma" name="forma"' in tekst
    assert 'id="zap-1-rachunek" name="rachunek"' in tekst
    # Tytuł przelewu zostaje pusty (bez value), a numer i data faktury są podpowiedzią obok do przepisania.
    assert 'id="zap-1-tytul" name="tytul_przelewu">' in tekst
    assert "Do przepisania z wyciągu: Zapłata faktury VAT RR/2027/0001 z 15.04.2027" in tekst
    assert "Zapłać fakturę RR/2027/0001" in tekst
    assert 'id="wynik-rr-zaplac" aria-live="polite"' in tekst


def test_strona_wystawia_korekte_i_pokazuje_ja_przy_fakturze_pierwotnej(klient, csrf_sesji, ustawienia):
    """Korekta idzie przez `polecenia.skoryguj_fakture_rr` (ta sama usluga co CLI `rr korekta`). Lista pokazuje wiersz
    KOREKTA z numerem faktury korygowanej, a oznaczenie omyłki jest wymagane."""
    _wystaw_rr_2027(klient, csrf_sesji, ustawienia)
    tekst_przed = klient.get("/faktury-zakup?rok=2027").text
    assert 'action="/faktury-zakup/rr/korekta"' in tekst_przed
    assert 'name="oczywista_omylka" required' in tekst_przed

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

    tekst = klient.get("/faktury-zakup?rok=2027").text
    assert "RR/2027/0002 (KOREKTA do RR/2027/0001)" in tekst
    assert "korekta faktury RR/2027/0001" in tekst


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
    assert 'action="/faktury-zakup/rr/cofnij-zaplate"' in klient.get("/faktury-zakup?rok=2027").text

    odpowiedz = klient.post(
        "/faktury-zakup/rr/cofnij-zaplate",
        data={**_podstawa(csrf_sesji, TOKEN + "c"), "faktura_rr_id": "1"},
    )
    assert odpowiedz.status_code == 200

    tekst = klient.get("/faktury-zakup?rok=2027").text
    assert 'action="/faktury-zakup/rr/cofnij-zaplate"' not in tekst
    assert 'action="/faktury-zakup/rr/zaplac"' in tekst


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

    assert 'action="/faktury-zakup/rr/zaplac"' not in tekst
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

    assert 'action="/faktury-zakup/rr/wystaw"' in tekst
    assert 'action="/faktury-zakup/rr/rolnik"' in tekst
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
