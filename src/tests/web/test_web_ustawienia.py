"""Ustawienia firmy (zapis wyłącznie przez dozwoloną listę pól, config.toml
nietknięty) i Ustawienia (środowisko KSeF sesji z pisemnym potwierdzeniem).

MUTACJA-DOWOD: (1) w `trasy/ustawienia.py::zmien_srodowisko`
usunięcie wywołania `potwierdz` → czerwony
`test_zla_fraza_nie_zmienia_srodowiska_ani_dziennika`; (2) w
`trasy/centrum_ustawienia_firmy.py::zapisz` dopisany parametr `rclone_exe`
z dodaniem `ZmianaUstawienia("backup.rclone_exe", ...)` → czerwone
`test_obce_pola_formularza_nie_zmieniaja_niczego` i
`test_sam_obcy_klucz_bez_zmiany_dozwolonego_pola_to_brak_zmian`. Po
cofnięciu zielono."""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import date
from decimal import Decimal

import pytest
from reportlab.platypus import Paragraph, SimpleDocTemplate

from eliczydlo.core import db
from eliczydlo.konta import magazyn
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.web.srodowisko_ksef import srodowisko_ksef
from tests.conftest import oznacz_profil_vat
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, bez_nowego_tokenu, liczba_dziennika, tekst_widoczny, wiersze

FIRMA = "/centrum/ustawienia-firmy"
ZAPISZ = f"{FIRMA}/zapisz"
FIRMA_DANE = {
    "firma_nazwa": "PIASKOWNICA STRONY",
    "firma_nip": "",
    "firma_regon": "",
    "firma_adres": "",
    "dzialalnosc_status_vat": "",
    "jpk_kod_urzedu_skarbowego": "",
    "podatnik_email": "",
    "firma_pkd": "",
}


def _aktualne(ustawienia, baza_ksiegowa) -> dict[str, str]:
    d = polecenia.pobierz_dane_firmy(
        ustawienia.cfg, baza_ksiegowa, kontekst=sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="t")
    )
    return {
        "firma_nazwa": d.nazwa,
        "firma_regon": d.regon,
        "firma_adres": d.adres,
        "dzialalnosc_status_vat": d.status_vat,
        "jpk_kod_urzedu_skarbowego": d.kod_urzedu_skarbowego,
        "podatnik_email": d.email,
        "firma_pkd": d.pkd,
        "skrot_configu": d.skrot_configu,
    }


def _zapisz(klient, csrf, ustawienia, baza_ksiegowa, zmiany=None, token=TOKEN, **dodatkowe):
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "obowiazuje_od": "2026-10-01",
        **_aktualne(ustawienia, baza_ksiegowa),
        **(zmiany or {}),
        **dodatkowe,
    }
    return klient.post(ZAPISZ, data=dane)


# --- Ustawienia firmy ---------------------------------------------------------


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_widok_firmy_zgodny_z_adapterem_i_zakres_zalezy_od_toru(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    strona = klient.get(FIRMA)
    assert strona.status_code == 200
    aktualne = _aktualne(ustawienia, baza_ksiegowa)
    assert aktualne["firma_nazwa"] in strona.text and 'value="PIASKOWNICA STRONY"' in strona.text
    tekst = tekst_widoczny(strona.text)
    assert ("organ zatwierdzający spółki są w sekcji [spolka]" in tekst) is (forma_prawna == "sp_zoo")
    assert ("Jednoosobowa działalność nie ma KRS" in tekst) is (forma_prawna == "jdg")


@pokrywa_mutacje("zapisz_ustawienia_firmy")
def test_zmiana_firmy_zapisuje_plik_zostawia_poprzednia_wersje_i_slad(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    plik = ustawienia.cfg.plik_config
    przed = plik.read_bytes()
    skrot_przed = _aktualne(ustawienia, baza_ksiegowa)["skrot_configu"]
    odp = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": "Nowa Nazwa Sp. z o.o."})
    assert odp.status_code == 200 and "Zapisano: nazwa firmy." in html.unescape(odp.text)
    assert 'nazwa = "Nowa Nazwa Sp. z o.o."' in plik.read_text(encoding="utf-8")
    assert (plik.parent / "config.toml.poprzedni").read_bytes() == przed
    assert liczba_dziennika(ustawienia, "ustawienia_zapisz_dane_firmy") == 1
    dane_po = wiersze(ustawienia, "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ustawienia_zapisz_dane_firmy'")[0][0]
    assert "firma.nazwa" in dane_po and "Nowa Nazwa" in dane_po
    # Powtórka to ten sam formularz (ze skrótem sprzed zapisu), więc ten sam klucz operacji.
    powtorka = _zapisz(
        klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": "Nowa Nazwa Sp. z o.o."}, skrot_configu=skrot_przed
    )
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert liczba_dziennika(ustawienia, "ustawienia_zapisz_dane_firmy") == 1


@pokrywa_mutacje("zapisz_ustawienia_firmy")
def test_zapis_adresu_i_emaila_widoczny_w_danych_i_w_dokumencie(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Po zapisie z formularza GET danych firmy pokazuje nowy e-mail, a adres z configu, z którego
    czyta dokument (`firma_adres`), jest nowy. Bez przeładowania programu."""
    odp = _zapisz(
        klient, csrf_sesji, ustawienia, baza_ksiegowa,
        {"firma_adres": "ul. Nowa 2, 00-002 Warszawa", "podatnik_email": "test@example.com"},
    )
    assert odp.status_code == 200, odp.text
    strona = klient.get(FIRMA)
    assert 'value="test@example.com"' in strona.text
    # Adres czytamy przez stronę, tą samą drogą co ekran: plik wprost nie sprawdziłby, czy aplikacja go widzi.
    assert 'value="ul. Nowa 2, 00-002 Warszawa"' in strona.text


def _wystaw_rr_2027(klient, csrf_sesji, ustawienia) -> None:
    """Rolnik i faktura RR/2027/0001, tak jak w `test_web_faktury_vat_rr.py`. Na wydruku firma jest nabywcą."""
    polaczenie = db.polacz(ustawienia.cfg.sciezka("baza_danych"))
    try:
        kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2027, data_spisu=date(2027, 1, 4), wartosc=Decimal("0"))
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
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "rr",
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


def test_wydruk_faktury_vat_rr_po_zmianie_adresu_ma_nowy_adres(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Podgląd faktury (wydruk VAT RR): firma jest nabywcą, a jej adres idzie z configu, który strona bierze
    przez `zaleznosci.cfg_podmiotu` (plik przy każdym żądaniu). Po zapisie adresu wydruk ma nowy adres."""
    akapity: list[str] = []
    oryginal = SimpleDocTemplate.build

    def przechwyc(self, story, *args, **kwargs):
        akapity.extend(p.getPlainText() for p in story if isinstance(p, Paragraph))
        return oryginal(self, story, *args, **kwargs)

    monkeypatch.setattr(SimpleDocTemplate, "build", przechwyc)
    odp = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_adres": "ul. Nowa 2, 00-002 Warszawa"})
    assert odp.status_code == 200 and "Zapisano: adres siedziby." in html.unescape(odp.text)

    _wystaw_rr_2027(klient, csrf_sesji, ustawienia)
    wydruk = klient.post("/faktury-zakup/rr/pdf", data={"csrf": csrf_sesji, "faktura_rr_id": "1"})
    assert wydruk.status_code == 200
    assert any("ul. Nowa 2, 00-002 Warszawa, NIP" in t for t in akapity)


@pokrywa_mutacje("zapisz_ustawienia_firmy")
def test_zapis_firmy_pokazuje_zapisano_i_nie_przeladowuje_bez_nowego_skrotu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    odp = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": "Nowa Nazwa Sp. z o.o."}, token=TOKEN + "f")

    assert odp.status_code == 200, odp.text
    assert "Zapisano: nazwa firmy." in html.unescape(odp.text)
    assert "NIE zapisał" not in odp.text
    bez_nowego_tokenu(odp.text)


@pokrywa_mutacje("zapisz_ustawienia_firmy")
def test_zapis_firmy_nie_przeladowuje_widoku_i_nie_wystawia_nowego_tokenu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    # Potwierdzenie „Zapisano: …” ma zostać na ekranie, więc odpowiedź nie niesie HX-Refresh.
    odp = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": "Nowa Nazwa Sp. z o.o."}, token=TOKEN + "f")

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "Zapisano: nazwa firmy." in html.unescape(odp.text)
    assert "do wklejenia" not in odp.text
    bez_nowego_tokenu(odp.text)


@pokrywa_mutacje("zapisz_ustawienia_firmy")
def test_po_zapisie_formularz_dostaje_nowy_skrot_i_kolejny_zapis_przechodzi(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    plik = ustawienia.cfg.plik_config
    skrot_przed = _aktualne(ustawienia, baza_ksiegowa)["skrot_configu"]
    odp = _zapisz(
        klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": "Pierwsza zmiana"}, skrot_configu=skrot_przed
    )
    assert "Zapisano: nazwa firmy." in html.unescape(odp.text)
    # Odpowiedź odnawia ukryte pole skrótu (jak token), więc formularz nie zostaje z pustym, starym skrótem.
    nowy = re.search(
        r'<input type="hidden" id="skrot_configu" name="skrot_configu" value="([0-9a-f]{64})" hx-swap-oob="true">',
        odp.text,
    )
    assert nowy and nowy.group(1) == hashlib.sha256(plik.read_bytes()).hexdigest()

    odp2 = _zapisz(
        klient,
        csrf_sesji,
        ustawienia,
        baza_ksiegowa,
        {"firma_nazwa": "Druga zmiana"},
        token=TOKEN + "2",
        skrot_configu=nowy.group(1),
    )
    assert "Zapisano: nazwa firmy." in html.unescape(odp2.text)
    assert "zmienił się" not in odp2.text
    assert 'nazwa = "Druga zmiana"' in plik.read_text(encoding="utf-8")


def test_obce_pola_formularza_nie_zmieniaja_niczego(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Wyłącznie dozwolona lista pól: `rclone_exe`, dowolne `*_exe`, ścieżki
    i klucze innych sekcji w POST nie są odczytywane, więc nie trafiają do
    adaptera, dziennika ani tekstu do wklejenia."""
    plik = ustawienia.cfg.plik_config
    obce = {
        "rclone_exe": "/tmp/zly",
        "backup_rclone_exe": "/tmp/zly",
        "backup.rclone_exe": "/tmp/zly",
        "powershell_exe": "x",
        "sciezki_baza_danych": "/etc/passwd",
        "sekrety_katalog": "/tmp/sekrety",
        "xsd": "/tmp/xsd",
    }
    przed = plik.read_text(encoding="utf-8").splitlines()
    odp = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": "Zmieniona"}, **obce)
    assert odp.status_code == 200 and 'nazwa = "Zmieniona"' in plik.read_text(encoding="utf-8")
    # Plik ma własne sekcje (`[backup]`, `[sciezki]`), więc liczy się różnica: tylko wiersz nazwy się zmienia.
    po = plik.read_text(encoding="utf-8").splitlines()
    assert [w for w in po if w not in przed] == ['nazwa = "Zmieniona"']
    for obca in ("/tmp/zly", "/etc/passwd", "/tmp/sekrety", "/tmp/xsd", "powershell_exe"):
        assert obca not in plik.read_text(encoding="utf-8")
        assert obca not in odp.text
    dane_po = wiersze(ustawienia, "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ustawienia_zapisz_dane_firmy'")[0][0]
    assert "rclone" not in dane_po and "/tmp" not in dane_po and "firma.nazwa" in dane_po


def test_sam_obcy_klucz_bez_zmiany_dozwolonego_pola_to_brak_zmian(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, None, rclone_exe="/tmp/zly", backup_rclone_exe="/tmp/zly")
    assert "Nie wprowadzono żadnych zmian" in odp.text
    assert liczba_dziennika(ustawienia, "ustawienia_zapisz_dane_firmy") == 0


@pytest.mark.parametrize(
    "wartosc",
    ['x"' + chr(10) + '[backup]' + chr(10) + 'rclone_exe = "/tmp/zly"', 'x"y', "a" + chr(92) + "b", "a" + chr(10) + "b"],
)
def test_wartosc_wstrzykujaca_toml_jest_odrzucona_bez_wpisu(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, wartosc):
    odp = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": wartosc})
    assert "komunikat-blad" in odp.text and "firma.nazwa" in odp.text
    assert "rclone" not in odp.text.replace("firma.nazwa", "")
    assert liczba_dziennika(ustawienia, "ustawienia_zapisz_dane_firmy") == 0


def test_puste_pole_i_zla_data_to_odmowy(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    puste = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": " "}, token=TOKEN + "1")
    assert "nie może zostać puste" in puste.text
    zla_data = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": "Inna"}, token=TOKEN + "2", obowiazuje_od="jutro")
    assert "komunikat-blad" in zla_data.text
    bez_daty = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": "Inna"}, token=TOKEN + "3", obowiazuje_od="")
    assert "obowiązuje od" in bez_daty.text
    assert liczba_dziennika(ustawienia, "ustawienia_zapisz_dane_firmy") == 0


def test_zmiana_w_zamknietym_miesiacu_jest_odmowiona_z_miesiacem(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    from eliczydlo.kpir import zamkniecie as kpir_zamkniecie

    kpir_zamkniecie.zamknij_miesiac(baza_ksiegowa, "2026-07")
    odp = _zapisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, {"firma_nazwa": "Inna"}, obowiazuje_od="2026-07-15")
    assert "2026-07" in odp.text and "komunikat-blad" in odp.text
    assert liczba_dziennika(ustawienia, "ustawienia_zapisz_dane_firmy") == 0


# --- kod urzędu skarbowego: lista wyboru zamiast wpisywania -------------------


def test_kod_urzedu_na_widoku_to_lista_z_wykazu(klient, konto, csrf_sesji):
    """Pole kodu urzędu to <select> z pełnego wykazu XSD: opcja pusta na
    początku (pusty config to stan „nie ustawiono", nie wybór pierwszego
    kodu) i wpis urzędu z pliku MF na liście."""
    strona = klient.get(FIRMA)
    assert strona.status_code == 200
    assert '<select id="jpk_kod_urzedu_skarbowego"' in strona.text
    assert ">(nie ustawiono w config.toml)</option>" in strona.text
    # kod z configu piaskownicy (0202) jest ZAZNACZONY na liście
    assert 'value="0202" selected' in strona.text
    assert ">0202 — URZĄD SKARBOWY W BOLESŁAWCU</option>" in strona.text


def test_zapis_kodu_urzedu_spoza_wykazu_odmawia_bez_wpisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Kod podstawiony do formularza, którego wykaz nie zna: odmowa z
    komunikatem i nazwą pliku wykazu, dziennik bez wpisu (MUTACJA-DOWOD:
    wycięcie `_sprawdz_kody_urzedow` z `zapisz_dane_firmy` przepuszcza
    zapis)."""
    odp = _zapisz(
        klient,
        csrf_sesji,
        ustawienia,
        baza_ksiegowa,
        {"jpk_kod_urzedu_skarbowego": "9999"},
    )
    assert "9999" in odp.text and "nie jest w wykazie urzędów" in odp.text
    assert liczba_dziennika(ustawienia, "ustawienia_zapisz_dane_firmy") == 0


def test_zapis_kodu_urzedu_z_wykazu_przechodzi(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Kod z pliku MF przechodzi tę samą drogą co inne pola: plik nosi nową wartość, dziennik ma wpis.
    1435 jest w wykazie, a różni się od kodu piaskownicy (0202), więc to jest PRAWDZIWA zmiana."""
    odp = _zapisz(
        klient,
        csrf_sesji,
        ustawienia,
        baza_ksiegowa,
        {"jpk_kod_urzedu_skarbowego": "1435"},
    )
    assert odp.status_code == 200
    assert 'kod_urzedu_skarbowego = "1435"' in ustawienia.cfg.plik_config.read_text(encoding="utf-8")
    assert liczba_dziennika(ustawienia, "ustawienia_zapisz_dane_firmy") == 1


# --- Ustawienia: środowisko KSeF ---------------------------------------------


def _env_sesji(web_db, ustawienia) -> str:
    skrot = web_db.execute("SELECT skrot_tokenu FROM sesja WHERE stan = 'zalogowana'").fetchone()[0]
    sesja = magazyn.sesja_po_skrocie(web_db, skrot)
    assert sesja is not None
    return srodowisko_ksef(sesja, ustawienia.cfg)


def _zmien(klient, csrf, nowe, potwierdzenie, token=TOKEN):
    return klient.post(
        "/ustawienia/srodowisko-ksef",
        data={"csrf": csrf, "token_operacji": token, "nowe": nowe, "potwierdzenie": potwierdzenie},
    )


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_ustawienia_pokazuja_srodowisko_z_configu_i_formularz_przelaczenia(klient, konto, csrf_sesji, ustawienia, forma_prawna):
    strona = klient.get("/ustawienia")
    assert strona.status_code == 200
    domyslne = ustawienia.cfg.ksef_srodowisko_domyslne
    inne = "prod" if domyslne == "test" else "test"
    assert f"<strong>{domyslne.upper()}</strong>" in strona.text
    assert f"ZMIEN NA {inne.upper()}" in strona.text
    assert 'name="nowe" value="' + inne + '"' in strona.text
    assert "O programie" in strona.text and "Wersja" in strona.text
    assert 'href="/ustawienia" aria-current="page"' in strona.text


@pokrywa_mutacje("zmien_srodowisko_ksef")
def test_zmiana_srodowiska_z_potwierdzeniem_zapisuje_slad_i_wybor_sesji(klient, konto, csrf_sesji, ustawienia, web_db):
    domyslne = ustawienia.cfg.ksef_srodowisko_domyslne
    inne = "prod" if domyslne == "test" else "test"
    odp = _zmien(klient, csrf_sesji, inne, f"ZMIEN NA {inne.upper()}")
    assert odp.status_code == 200 and f"{domyslne.upper()} → {inne.upper()}" in odp.text
    wpisy = wiersze(ustawienia, "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'ksef_zmiana_srodowiska'")
    assert len(wpisy) == 1 and domyslne in wpisy[0][0] and inne in wpisy[0][1]
    assert _env_sesji(web_db, ustawienia) == inne
    assert f"<strong>{inne.upper()}</strong>" in klient.get("/ustawienia").text
    #: ten sam token = jeden skutek.
    powtorka = _zmien(klient, csrf_sesji, inne, f"ZMIEN NA {inne.upper()}")
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert liczba_dziennika(ustawienia, "ksef_zmiana_srodowiska") == 1


@pokrywa_mutacje("zmien_srodowisko_ksef")
def test_literowka_we_frazie_nie_zamyka_tokenu_zmiany_srodowiska(klient, konto, csrf_sesji, ustawienia, web_db):
    """Literówka we frazie to odmowa przed zmianą środowiska: ten sam token wraca do poprawnej frazy
    i zmiana przechodzi. Bez flagi odmowy token zostaje zamknięty i poprawka dostaje tę samą odmowę.
    Po udanej zmianie odpowiedź niesie HX-Refresh, a formularz zostaje przy tym samym tokenie."""
    domyslne = ustawienia.cfg.ksef_srodowisko_domyslne
    inne = "prod" if domyslne == "test" else "test"
    zla = _zmien(klient, csrf_sesji, inne, f"ZMIEN NA {inne.upper()}X")
    assert "komunikat-blad" in zla.text and "Wpisz dokładnie" in zla.text
    dobra = _zmien(klient, csrf_sesji, inne, f"ZMIEN NA {inne.upper()}")
    assert dobra.status_code == 200 and f"{domyslne.upper()} → {inne.upper()}" in dobra.text
    assert dobra.headers.get("HX-Refresh") == "true"
    assert _env_sesji(web_db, ustawienia) == inne


def test_zla_fraza_nie_zmienia_srodowiska_ani_dziennika(klient, konto, csrf_sesji, ustawienia, web_db):
    domyslne = ustawienia.cfg.ksef_srodowisko_domyslne
    inne = "prod" if domyslne == "test" else "test"
    for fraza in ("", "tak", f"zmien na {inne}", f"ZMIEN NA {domyslne.upper()}"):
        odp = _zmien(klient, csrf_sesji, inne, fraza, token=TOKEN + str(len(fraza)) + fraza[:3].replace(" ", "x"))
        assert "komunikat-blad" in odp.text and "Wpisz dokładnie" in odp.text
    assert liczba_dziennika(ustawienia, "ksef_zmiana_srodowiska") == 0
    assert _env_sesji(web_db, ustawienia) == domyslne


def test_poprawiona_fraza_w_tym_samym_formularzu_zmienia_srodowisko(klient, konto, csrf_sesji, ustawienia, web_db):
    # Zła fraza odmawia i zwalnia token, więc poprawna fraza wysłana tym samym formularzem ma się wykonać.
    domyslne = ustawienia.cfg.ksef_srodowisko_domyslne
    inne = "prod" if domyslne == "test" else "test"
    odmowa = _zmien(klient, csrf_sesji, inne, f"zmien na {inne}", token=TOKEN)
    assert "Wpisz dokładnie" in odmowa.text
    assert liczba_dziennika(ustawienia, "ksef_zmiana_srodowiska") == 0
    odp = _zmien(klient, csrf_sesji, inne, f"ZMIEN NA {inne.upper()}", token=TOKEN)
    assert "komunikat-blad" not in odp.text
    assert liczba_dziennika(ustawienia, "ksef_zmiana_srodowiska") == 1
    assert _env_sesji(web_db, ustawienia) == inne


def test_poprawiona_fraza_z_tym_samym_tokenem_zmienia_srodowisko(klient, konto, csrf_sesji, ustawienia, web_db):
    """Zła fraza to odmowa przed zapisem, więc nic nie zostaje zapisane. Poprawka z TYM SAMYM
    tokenem ma się wykonać. Przed poprawką token był zamknięty i wracała stara odmowa (C253#3).
    Liczby: 1 zapis w dzienniku (`ksef_zmiana_srodowiska`), sesja przełączona na drugie środowisko."""
    domyslne = ustawienia.cfg.ksef_srodowisko_domyslne
    inne = "prod" if domyslne == "test" else "test"
    zla = _zmien(klient, csrf_sesji, inne, "ZMIEN NA ZLE", token=TOKEN + "p")
    assert "Wpisz dokładnie" in zla.text
    assert liczba_dziennika(ustawienia, "ksef_zmiana_srodowiska") == 0

    dobra = _zmien(klient, csrf_sesji, inne, f"ZMIEN NA {inne.upper()}", token=TOKEN + "p")
    assert f"{domyslne.upper()} → {inne.upper()}" in dobra.text
    assert "nic nie zapisano drugi raz" not in dobra.text
    assert liczba_dziennika(ustawienia, "ksef_zmiana_srodowiska") == 1
    assert _env_sesji(web_db, ustawienia) == inne


def test_nieznane_srodowisko_i_to_samo_srodowisko_nic_nie_zmieniaja(klient, konto, csrf_sesji, ustawienia, web_db):
    domyslne = ustawienia.cfg.ksef_srodowisko_domyslne
    nieznane = _zmien(klient, csrf_sesji, "staging", "ZMIEN NA STAGING", token=TOKEN + "n")
    assert "dozwolone" in nieznane.text
    to_samo = _zmien(klient, csrf_sesji, domyslne, f"ZMIEN NA {domyslne.upper()}", token=TOKEN + "s")
    assert "nic się nie zmieniło" in to_samo.text
    assert liczba_dziennika(ustawienia, "ksef_zmiana_srodowiska") == 0
    assert _env_sesji(web_db, ustawienia) == domyslne


def test_pasek_srodowiska_na_kazdym_ekranie_pokazuje_nip_i_srodowisko_sesji(klient, konto, csrf_sesji, ustawienia):
    domyslne = ustawienia.cfg.ksef_srodowisko_domyslne
    inne = "prod" if domyslne == "test" else "test"
    for adres in ("/ustawienia", "/rachunki-bankowe", "/centrum/backup"):
        tekst = tekst_widoczny(klient.get(adres).text)
        # wyglądu: pasek „Podmiot NIP … · KSeF: …” z podkreślonymi
        # linkami zastąpiły dwa przełączniki w nagłówku treści (podmiot,
        # środowisko KSeF) — te same informacje, bez kropki między nimi.
        assert f"Podmiot NIP {ustawienia.cfg.firma_nip}" in tekst
        assert f"KSeF: {domyslne.upper()}" in tekst
    _zmien(klient, csrf_sesji, inne, f"ZMIEN NA {inne.upper()}")
    strona = klient.get("/rachunki-bankowe").text
    assert f'<strong class="srodowisko-{inne}">{inne.upper()}</strong>' in strona

# --- Ustawienia: wniosek o certyfikat KSeF ------------------------------------


FRAZA_WNIOSKU = "ZLOZ WNIOSEK"


def _wniosek(
    klient,
    csrf,
    *,
    typ="authentication",
    srodowisko="test",
    nazwa="licencja-test-1",
    referencja="",
    potwierdzenie=FRAZA_WNIOSKU,
    token=TOKEN,
):
    return klient.post(
        "/ustawienia/certyfikat-wniosek",
        data={
            "csrf": csrf,
            "token_operacji": token,
            "typ": typ,
            "srodowisko": srodowisko,
            "nazwa": nazwa,
            "referencja": referencja,
            "potwierdzenie": potwierdzenie,
        },
    )


def test_formularz_wniosku_jest_na_stronie_z_fraza_i_wyborami(klient, konto, csrf_sesji):
    strona = klient.get("/ustawienia")
    assert strona.status_code == 200
    assert "Certyfikat KSeF" in strona.text
    assert 'action="/ustawienia/certyfikat-wniosek"' in strona.text
    assert 'value="authentication"' in strona.text and 'value="offline"' in strona.text
    assert 'value="test"' in strona.text and 'value="demo"' in strona.text
    assert FRAZA_WNIOSKU in strona.text


@pokrywa_mutacje("wniosek_certyfikat_ksef")
def test_wniosek_zleca_zadanie_do_kolejki_z_parametrami(klient, konto, csrf_sesji, ustawienia):
    odp = _wniosek(klient, csrf_sesji)
    assert odp.status_code == 200
    assert "ksef_wniosek_certyfikat" in odp.text and "oczekuje" in odp.text
    wiersze_zadania = wiersze(
        ustawienia,
        "SELECT rodzaj, parametry, stan FROM kolejka_zadan WHERE token_operacji = ?",
        (TOKEN,),
    )
    assert len(wiersze_zadania) == 1
    rodzaj, parametry, stan = wiersze_zadania[0]
    assert rodzaj == "ksef_wniosek_certyfikat"
    assert '"typ"' in parametry and "authentication" in parametry and "licencja-test-1" in parametry
    assert stan == "oczekuje"
    # Sieć nie wychodzi ze strony: żaden adapter nie był wołany, dowodem jest
    # sam wiersz kolejki; worker (nieobecny w teście) niczego nie wykonał.
    assert "PRIVATE KEY" not in odp.text


def test_wniosek_z_tym_samym_tokenem_nie_zleca_drugi_raz(klient, konto, csrf_sesji, ustawienia):
    assert _wniosek(klient, csrf_sesji).status_code == 200
    konflikt = _wniosek(klient, csrf_sesji, nazwa="licencja-test-2")
    assert konflikt.status_code == 409
    (ile,) = wiersze(ustawienia, "SELECT count(*) FROM kolejka_zadan")[0]
    assert ile == 1


@pytest.mark.parametrize(
    "zle",
    [
        {"potwierdzenie": ""},
        {"potwierdzenie": "zloz wniosek"},
        {"typ": "kwalifikowany"},
        {"srodowisko": "prod"},
        {"nazwa": "abc"},
    ],
)
def test_wniosek_zle_dane_to_400_bez_zadania(klient, konto, csrf_sesji, ustawienia, zle):
    odp = _wniosek(klient, csrf_sesji, **zle, token=TOKEN + "zle")
    assert odp.status_code == 400
    (ile,) = wiersze(ustawienia, "SELECT count(*) FROM kolejka_zadan WHERE token_operacji = ?", (TOKEN + "zle",))[0]
    assert ile == 0


def test_wniosek_bez_referencji_nie_niesie_klucza_referencja(klient, konto, csrf_sesji, ustawienia):
    """Nowy wniosek idzie z nazwą i bez klucza `referencja`: parametry są dokładnie {srodowisko, typ, nazwa}."""
    assert _wniosek(klient, csrf_sesji).status_code == 200
    (parametry,) = wiersze(
        ustawienia, "SELECT parametry FROM kolejka_zadan WHERE token_operacji = ?", (TOKEN,)
    )[0]
    assert json.loads(parametry) == {"srodowisko": "test", "typ": "authentication", "nazwa": "licencja-test-1"}


@pokrywa_mutacje("wniosek_certyfikat_ksef")
def test_wniosek_z_referencja_dokancza_bez_nazwy(klient, konto, csrf_sesji, ustawienia):
    """Przerwany wniosek: pusta nazwa nie odmawia, a zadanie niesie numer referencyjny zamiast nazwy.

    Oczekiwane: parametry dokładnie {srodowisko, typ, referencja}, bez klucza `nazwa` (kolejka odrzuca pusty napis).
    MUTACJA-DOWOD: powrót do walidacji nazwy przy pustym polu nazwy daje 400 i brak zadania.
    """
    odp = _wniosek(klient, csrf_sesji, nazwa="", referencja="20261231-CR-1")
    assert odp.status_code == 200
    assert "ksef_wniosek_certyfikat" in odp.text and "oczekuje" in odp.text
    (parametry,) = wiersze(
        ustawienia, "SELECT parametry FROM kolejka_zadan WHERE token_operacji = ?", (TOKEN,)
    )[0]
    assert json.loads(parametry) == {"srodowisko": "test", "typ": "authentication", "referencja": "20261231-CR-1"}
