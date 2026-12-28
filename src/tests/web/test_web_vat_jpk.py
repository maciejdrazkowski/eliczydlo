"""Ekran „VAT i JPK” i dialogi JPK na stronie.

Dowody: rejestry, sumy P_37..P_62 i uzgodnienie = wynik tych samych funkcji
`polecenia.*`; pliki JPK_V7M / JPK_V7K / JPK_PKPiR / JPK_ST oddawane przez
stronę są bajt w bajt tym, co robi ten sam adapter (zegar wytworzenia
zamrożony, bo `DataWytworzeniaJPK` jest w pliku), a walidację XSD robi
generator — odmowa (brak remanentów) to 409, nie plik. Firma nie jest dziś
czynnym podatnikiem
VAT: strona mówi to wprost, nie ma formularza wysyłki i żaden test nie
wysyła niczego.

MUTACJA-DOWOD: w `web/trasy/vat_jpk.py::generuj_v7m` zamiana
`napis` na stały okres → czerwony `test_v7m_z_strony_to_bajty_adaptera`; w
`_plik_albo_blad` pominięty `except` → czerwony
`test_pkpir_bez_remanentow_to_409_a_nie_plik`; `dostepny(TOR_KPIR)` zdjęte z
`generuj_pkpir` → czerwony test spółki. Po cofnięciu zielono.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from decimal import Decimal

from eliczydlo.core import db
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.kpir import model as kpir_model
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rejestr_vat
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.web.srodowisko_ksef import srodowisko_domyslne
from eliczydlo.web.strony import SZABLONY
from tests.conftest import NIP_TESTOWY
from tests.pomocnicze_ile_odlozyc import faktura_z_vatem
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu
from tests.test_jpk_st import _dopisz_odpisy, _przyjmij_laptop
from tests.test_vat_utrata_cd import _scenariusz_utraty
from tests.web.dane_ekranow import ROK, liczba, rok_gotowy_do_zamkniecia
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj
from tests.web.pomocnicze_ekranow import TOKEN as TOKEN_EKRANU, liczba_dziennika, wiersze
from tests.test_jpk_podglad import (
    _jpk as _jpk_reczny,
    _pola_rekeczne,
    _SPRZEDAZ_23,
    _SPRZEDAZ_ZW,
    _ZAKUP,
)

TOKEN = "token-jpk-0123456789abcdef"
OKRES = "2026-09"
#: Skrót pliku, który potwierdzenie pokazało. Formularz wysyłki go niesie, a usługa porównuje z plikiem na dysku.
SKROT_PLIKU = "a" * 64
WYTWORZENIE = datetime(2026, 10, 1, 12, 0, 0)


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="test")


MIESIACE_2026 = tuple(f"2026-{miesiac:02d}" for miesiac in range(1, 13))


def _nadwyzka_zero(baza_ksiegowa, ustawienia, okresy=MIESIACE_2026) -> None:
    """Firma czynna od początku roku bez deklaracji JPK w programie: P_39 okresu to nadwyżka wpisana jawnie przez
    usługę jako zero, a nie domyślne zero. Bez wpisu odczyt P_39 odmawia (`jpk.brak_nadwyzki_otwarcia`)."""
    for okres in okresy:
        uslugi_jpk.ustaw_nadwyzke_otwarcia(ustawienia.cfg, baza_ksiegowa, okres, "0", kontekst=_kontekst(ustawienia))


@pytest.fixture(autouse=True)
def kurs_limitu_vat_2026(request):
    """Limit VAT roku 2026 wymaga potwierdzonego kursu (art. 2 pkt 25 ustawy o VAT): 2 000 000 euro × 4,2000 = 8 400 000 zł.
    Bez kursu generacja JPK_V7K z obrotem roku odmawia, więc testy z bazą przez fixture `baza_ksiegowa` mają kurs."""
    if "baza_ksiegowa" not in request.fixturenames:
        return
    conn = request.getfixturevalue("baza_ksiegowa")
    conn.execute(
        "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
        "VALUES (2026, '2025-10-01', '4.2000', '193/A/NBP/2025', '2025-10-01')"
    )
    conn.commit()


@pytest.fixture
def zamrozone_wytworzenie(monkeypatch):
    """`DataWytworzeniaJPK` z zegara programu (`core.zegar`) — zamrożona, żeby dwa pliki dały się porównać bajtami."""

    class _Zegar(datetime):
        @classmethod
        def now(cls, tz=None):
            return WYTWORZENIE

    for modul in ("v7k", "v7m", "pkpir", "st"):
        monkeypatch.setattr(f"eliczydlo.jpk.{modul}.datetime", _Zegar)
    monkeypatch.setattr("eliczydlo.core.zegar.datetime", _Zegar)


def _dane(csrf, **reszta):
    return {"csrf": csrf, "token_operacji": TOKEN, **reszta}


@pokrywa_mutacje("ustaw_zwiazek_zakupu", "cofnij_zwiazek_zakupu")
def test_decyzja_o_zakupie_przed_utrata_na_stronie_przenosi_vat_do_p48_i_cofa_sie(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Scenariusz z `test_vat_utrata_cd` (D = 05.08.2026, zakup Z1 z wpływem 03.08, VAT 920).
    Bez decyzji P_48 sierpnia = 460 + 230 = 690. POST „ustaw” zapisuje decyzję w tabeli,
    wpis w dzienniku i daje P_48 = 1 610. POST „cofnij” wraca do 690 i zostawia drugi wpis."""
    okres_sierpien = "2026-08"
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
        adres_urzedu="ul. Testowa 1",
    )
    z1 = _scenariusz_utraty(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    def p48() -> Decimal:
        dane = polecenia.pobierz_dane_okresu_jpk(
            ustawienia.cfg, baza_ksiegowa, okres_sierpien, kontekst=_kontekst(ustawienia)
        )
        return dane.p_48_podatek_naliczony

    assert p48() == Decimal("690")
    strona = klient.get(f"/vat-jpk?okres={OKRES}")
    assert "F/Z1" in strona.text

    odp = klient.post(
        "/vat-jpk/zwiazek-zakupu",
        data=_dane(csrf, okres=OKRES, faktura_zakupu_id=str(z1), akcja="ustaw"),
    )
    assert odp.status_code == 200, odp.text[:300]
    assert "Cofnij decyzję" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zakup_zwiazany_ze_sprzedaza") == 1
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_zwiazany_ze_sprzedaza_ustawiony'",
    ) == 1
    assert p48() == Decimal("1610")

    odp = klient.post(
        "/vat-jpk/zwiazek-zakupu",
        data=_dane(csrf, okres=OKRES, faktura_zakupu_id=str(z1), akcja="cofnij"),
    )
    assert odp.status_code == 200, odp.text[:300]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zakup_zwiazany_ze_sprzedaza") == 0
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_zwiazany_ze_sprzedaza_cofniety'",
    ) == 1
    assert p48() == Decimal("690")


def test_widok_okresu_zgadza_sie_z_adapterem_a_wysylka_nie_dotyczy(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    # Wiersz profilu rozstrzyga okres (`jpk_dotyczy_okresu`): bez niego metoda
    # i wysyłka byłyby nieznane, a nie „nie dotyczy”. Test sprawdza zgodność
    # widoku z adapterem dla firmy niezarejestrowanej w profilu.
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        status_vat="niezarejestrowany",
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    status = polecenia.pobierz_status_vat_biezacy(ustawienia.cfg, baza_ksiegowa, kontekst=_kontekst(ustawienia))
    assert status == "niezarejestrowany"
    odp = klient.get(f"/vat-jpk?okres={OKRES}")
    assert odp.status_code == 200
    assert "NIE jest zarejestrowana jako czynny podatnik VAT" in odp.text
    dane = polecenia.pobierz_dane_okresu_jpk(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=_kontekst(ustawienia))
    assert (len(dane.sprzedaz), len(dane.zakup)) == (0, 0)
    assert "Brak wpisów w rejestrze sprzedaży." in odp.text and "Brak wpisów w rejestrze zakupów." in odp.text
    assert "P_51 (do zapłaty)" in odp.text
    # Wprost „nie dotyczy”, bez formularza i bez przycisku wysyłki.
    assert podatki_profil.TEKST_VAT_NIE_DOTYCZY in odp.text
    assert "/vat-jpk/wyslij" not in odp.text
    assert "WYSLIJ JPK" not in odp.text


def test_strona_statusu_nieustalonego_prosi_o_profil_i_nie_zgaduje_limitu(
    klient, konto, zegar, ustawienia, monkeypatch
):
    """Status `nieustalony` na stronie: baner mówi, że program nie wie, czy firma jest czynnym podatnikiem,
    i prosi o profil. Zdanie o przekroczeniu limitu jest tylko warunkowe, bo sam status go nie stwierdza.
    Status podmieniony, bo test pilnuje tekstu banera, a nie odczytu profilu (ten jest w testach okna i w `uslugi`)."""
    zaloguj(klient, zegar)
    monkeypatch.setattr(polecenia, "pobierz_status_vat_biezacy", lambda *a, **k: "nieustalony")
    odp = klient.get(f"/vat-jpk?okres={OKRES}")
    assert odp.status_code == 200
    assert "Status VAT firmy na dziś jest nieustalony" in odp.text
    assert "Jeśli brakuje profilu podatkowego, uzupełnij go." in odp.text
    assert "Jeśli Skrzynka pracy pokazuje pozycję „Do decyzji” ze źródłem VAT" in odp.text
    assert "w dniu przekroczenia" not in odp.text


@pytest.mark.parametrize("status_vat", ["zwolniony", "niezarejestrowany"])
def test_strona_zwolnionego_i_niezarejestrowanego_obie_karty_mowia_vat_nie_dotyczy(
    klient, konto, zegar, ustawienia, baza_ksiegowa, status_vat
):
    """Okres z profilem `zwolniony` albo `niezarejestrowany`: lewa karta (JPK za okres) i
    prawa (wysyłka) mówią to samo zdaniem z `TEKST_VAT_NIE_DOTYCZY`, czyli tym, które
    pokazuje okno. Żadna nie twierdzi, że metoda jest nieznana ani że profilu brak."""
    zaloguj(klient, zegar)
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        status_vat=status_vat,
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    odp = klient.get(f"/vat-jpk?okres={OKRES}")
    assert odp.status_code == 200
    tekst = odp.text
    assert "JPK za " in tekst and "(VAT nie dotyczy)" in tekst
    assert tekst.count(podatki_profil.TEKST_VAT_NIE_DOTYCZY) == 2, "obie karty z jednym zdaniem"
    assert "Brak profilu podatkowego obejmującego" not in tekst
    assert "metoda rozliczenia VAT nieznana" not in tekst
    assert "CO UZUPEŁNIĆ" not in tekst
    assert "brak VAT-R" not in tekst


def test_uzgodnienie_to_raport_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    raport = polecenia.uzgodnij_kpir_jpk(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=_kontekst(ustawienia))
    odp = klient.get(f"/vat-jpk?okres={OKRES}&uzgodnij=1")
    assert odp.status_code == 200
    assert "Uzgodnienie KPIR" in odp.text
    pierwsza_linia = raport.tekst_raportu().splitlines()[0]
    assert html.escape(pierwsza_linia.strip()) in odp.text


def test_uzgodnienie_z_odmowa_zbierz_pokazuje_tresc_zamiast_500(klient, konto, zegar, ustawienia, monkeypatch):
    """Import usług bez wybranego prawa do odliczenia: `uzgodnij_kpir_jpk` odmawia (`NieprawidloweDaneError`).
    Strona ma pokazać treść odmowy w komunikacie, a nie odpowiedzieć 500. Przed poprawką wyjątek przechodził do serwera."""
    from eliczydlo.bledy import NieprawidloweDaneError

    zaloguj(klient, zegar)

    def odmowa(*_a, **_k):
        raise NieprawidloweDaneError(
            "Import usługi bez wybranego prawa do odliczenia: wybierz prawo do odliczenia.", kod="test.bez_prawa"
        )

    monkeypatch.setattr(polecenia, "uzgodnij_kpir_jpk", odmowa)
    odp = klient.get(f"/vat-jpk?okres={OKRES}&uzgodnij=1")
    assert odp.status_code == 200
    assert "wybierz prawo do odliczenia" in odp.text


@pytest.mark.parametrize("zly", ["2026-13", "2026", "wrzesien", "2026-9", "1999-01"])
def test_zly_okres_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa, zly):
    csrf = zaloguj(klient, zegar)
    assert klient.get(f"/vat-jpk?okres={zly}").status_code == 400
    assert klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=zly)).status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja") == 0


@pokrywa_mutacje("generuj_jpk_v7m")
def test_v7m_z_strony_to_bajty_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie, firma_czynna):
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja")
    odp = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))
    assert odp.status_code == 200, odp.text[:300]
    assert odp.headers["content-disposition"].startswith("attachment")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja") == przed + 1
    bezposrednio = polecenia.generuj_jpk_v7m(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=_kontekst(ustawienia))
    assert odp.content == Path(bezposrednio.sciezka_xml).read_bytes()
    assert b"2026-10-01" in odp.content  # zamrożona data wytworzenia
    WalidatorXSD(ustawienia.cfg.sciezka("xsd") / "JPK_V7M(3)_schemat.xsd").waliduj_lub_wyjatek(odp.content)
    # Ponowne generowanie to UPSERT jednego wiersza okresu, nie drugi wiersz.
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja") == przed + 1


@pokrywa_mutacje("generuj_jpk_v7k")
def test_v7k_z_strony_to_bajty_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie):
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    # Kwartalnik czynny od początku roku: bramka metody (art. 99 ust. 3
    # ustawy o VAT) przepuszcza generację JPK_V7K tylko przy profilu
    # kwartalnym obejmującym cały okres.
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7k_deklaracja")
    odp = klient.post("/vat-jpk/generuj-v7k", data=_dane(csrf, okres=OKRES))
    assert odp.status_code == 200, odp.text[:300]
    assert odp.headers["content-disposition"].startswith("attachment")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7k_deklaracja") == przed + 1
    bezposrednio = polecenia.generuj_jpk_v7k(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=_kontekst(ustawienia))
    assert odp.content == Path(bezposrednio.sciezka_xml).read_bytes()
    assert b"2026-10-01" in odp.content  # zamrożona data wytworzenia
    WalidatorXSD(ustawienia.cfg.sciezka("xsd") / "JPK_V7K(3)_schemat.xsd").waliduj_lub_wyjatek(odp.content)
    # Ponowne generowanie to UPSERT jednego wiersza okresu, nie drugi wiersz.
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7k_deklaracja") == przed + 1


def test_v7m_bez_pliku_na_dysku_to_odmowa_na_ekranie_a_nie_500(
    klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie, firma_czynna
):
    """Wiersz `jpk_v7m_deklaracja` wskazuje plik, którego nie ma: ekran okresu ma się otworzyć i pokazać odmowę
    z instrukcją ponownej generacji. Wcześniej `OSError` z odczytu pliku nie był odmową domenową i kończył się 500."""
    csrf = zaloguj(klient, zegar)
    assert klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES)).status_code == 200
    sciezka = baza_ksiegowa.execute(
        "SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (OKRES,)
    ).fetchone()[0]
    Path(sciezka).unlink()
    odp = klient.get(f"/vat-jpk?okres={OKRES}")
    assert odp.status_code == 200, odp.text[:300]
    assert "nie jest na dysku" in odp.text
    assert f"Wygeneruj JPK_V7M za {OKRES} ponownie" in odp.text


@pytest.mark.parametrize(("od", "widac"), [(date(2026, 1, 1), True), (date(2025, 1, 1), False)])
def test_strona_v7k_ostrzega_o_12_miesiacach_od_rejestracji(
    klient, konto, zegar, ustawienia, baza_ksiegowa, od, widac
):
    """Rejestracja czynna mniej niż 12 miesięcy przed kwartałem wyłącza kwartalne
    okresy (art. 99 ust. 3a pkt 1 ustawy o VAT): ekran ma to powiedzieć przed
    pobraniem pliku. Rejestracja dawniejsza nie daje ostrzeżenia."""
    zaloguj(klient, zegar)
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=od,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    strona = klient.get(f"/vat-jpk?okres={OKRES}")
    assert strona.status_code == 200
    assert ("art. 99 ust. 3a pkt 1" in strona.text) is widac


def test_strona_v7k_pokazuje_wykluczenia_z_art_99_dla_kwartalnika(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Naruszenia art. 19a Prawa przedsiębiorców (wyłączenie z metody kwartalnej) program nie sprawdzi:
    ekran podatnika kwartalnego ma to powiedzieć, jak okno."""
    zaloguj(klient, zegar)
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    strona = klient.get(f"/vat-jpk?okres={OKRES}")
    assert strona.status_code == 200
    assert "NIE sprawdza naruszenia obowiązku umożliwiania zapłaty instrumentem płatniczym" in strona.text


def test_strona_v7k_pokazuje_przed_wysylka_kwoty_kwartalu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Sprzedaż 1000 zł netto i 230 zł VAT w lipcu. Plik za wrzesień niesie deklarację całego kwartału, więc
    P_38 wynosi 230 zł, choć we wrześniu sprzedaży nie ma. Plik za lipiec deklaracji nie ma."""
    zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    rejestr_vat.zasilanie_sprzedaz(
        baza_ksiegowa, faktura_z_vatem(baza_ksiegowa, numer="FV/2026/7", data="2026-07-10")
    )
    baza_ksiegowa.commit()

    wrzesien = html.unescape(klient.get("/vat-jpk?okres=2026-09").text)
    assert re.search(r"P_38 \(należny\): <strong>230[ ,]", wrzesien), wrzesien
    lipiec = html.unescape(klient.get("/vat-jpk?okres=2026-07").text)
    assert "Plik za ten miesiąc nie zawiera deklaracji" in lipiec


@pokrywa_mutacje("generuj_jpk_st")
def test_st_z_strony_to_bajty_adaptera_i_wpis_w_dzienniku(klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie):
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_st'")
    odp = klient.post("/vat-jpk/generuj-st", data=_dane(csrf, rok=str(ROK)))
    assert odp.status_code == 200, odp.text[:300]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_st'") == przed + 1
    bezposrednio = polecenia.generuj_jpk_st(ustawienia.cfg, baza_ksiegowa, ROK, kontekst=_kontekst(ustawienia))
    assert odp.content == Path(bezposrednio.sciezka_xml).read_bytes()
    assert b"JPK_ST" in odp.content


@pokrywa_mutacje("generuj_jpk_pkpir")
def test_pkpir_z_strony_to_bajty_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie):
    rok_gotowy_do_zamkniecia(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_pkpir'")
    odp = klient.post("/vat-jpk/generuj-pkpir", data=_dane(csrf, rok=str(ROK)))
    assert odp.status_code == 200, odp.text[:300]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_pkpir'") == przed + 1
    bezposrednio = polecenia.generuj_jpk_pkpir(ustawienia.cfg, baza_ksiegowa, ROK, kontekst=_kontekst(ustawienia))
    assert odp.content == Path(bezposrednio.sciezka_xml).read_bytes()
    WalidatorXSD(ustawienia.cfg.sciezka("xsd") / "JPK_PKPiR(3).xsd").waliduj_lub_wyjatek(odp.content)


def test_pkpir_bez_remanentow_to_409_a_nie_plik(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post("/vat-jpk/generuj-pkpir", data=_dane(csrf, rok=str(ROK)))
    assert odp.status_code == 409
    # Odmowa jako zdanie po polsku, bez nazwy wyjątku na ekranie.
    assert "Rok nie jest jeszcze kompletny" in odp.text
    assert "kpir.rok_niekompletny" not in odp.text
    assert "attachment" not in odp.headers.get("content-disposition", "")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_pkpir'") == 0


def test_generowanie_wymaga_csrf_i_tokenu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    assert klient.post("/vat-jpk/generuj-st", data={"token_operacji": TOKEN, "rok": str(ROK)}).status_code == 403
    odp = klient.post("/vat-jpk/generuj-st", data={"csrf": csrf, "token_operacji": "", "rok": str(ROK)})
    assert odp.status_code in (400, 409, 422)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_st'") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_pkpir_nie_dotyczy_spolki(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    assert klient.post("/vat-jpk/generuj-pkpir", data=_dane(csrf, rok=str(ROK))).status_code == 404
    strona = klient.get("/vat-jpk")
    assert strona.status_code == 200
    assert "/vat-jpk/generuj-pkpir" not in strona.text


@pytest.fixture
def firma_czynna(baza_ksiegowa, ustawienia):
    """Podatnik czynny, metoda MIESIĘCZNA — realny profil w kartotece,
    nie łatka odczytu: ekran rozstrzyga po nim i rodzaj JPK (V7M/V7K),
    i status „czynny” (art. 99 ust. 2 i 3 ustawy o VAT). Nadwyżka z poprzedniego okresu jest jawnym zerem."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    _nadwyzka_zero(baza_ksiegowa, ustawienia)


@pytest.fixture
def firma_niezarejestrowana(baza_ksiegowa):
    """Profil niezarejestrowanego podatnika VAT: okres dostaje „VAT nie dotyczy”, nie „metodę nieznaną”."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _zadania(conn):
    return conn.execute("SELECT rodzaj, parametry, stan FROM kolejka_zadan").fetchall()


def test_wysylka_nie_dotyczy_firmy_niebedacej_czynnym_podatnikiem(klient, konto, zegar, ustawienia, baza_ksiegowa, firma_niezarejestrowana):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-jpk/wyslij", data=_dane(csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK {OKRES}", tryb="dane_autoryzujace")
    )
    assert odp.status_code == 409
    assert podatki_profil.TEKST_VAT_NIE_DOTYCZY in odp.text
    assert _zadania(baza_ksiegowa) == []  # nic nie zlecono, nic nie wyszło


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_spolka_czynna_nie_dostaje_formularza_wysylki_z_danymi_osoby_fizycznej(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Spółka czynna w VAT dostaje zdanie o podpisie kwalifikowanym zamiast formularza z danymi autoryzującymi
    osoby fizycznej: takie zlecenie zawsze padłoby w kolejce z KonfiguracjaError (C256#9)."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    kartoteka = klient.post(
        "/vat-jpk/spolka/ustal",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "obowiazuje_od": "2026-01-01",
            "status_vat": "czynny",
            "podstawa": "VAT-R przyjęty 20.02.2027",
            "czestotliwosc_jpk": "miesieczna",
            "metoda_kasowa": "nie",
        },
    )
    assert kartoteka.status_code == 200, kartoteka.text[:300]
    strona = klient.get(f"/vat-jpk?okres={OKRES}")
    assert strona.status_code == 200
    assert 'action="/vat-jpk/wyslij"' not in strona.text
    assert 'id="wysylka-bez-danych-autoryzujacych"' in strona.text


def _ustaw_srodowisko_jpk_w_pliku(cfg, wartosc: str) -> None:
    """Zapisuje `[jpk] srodowisko_domyslne` do `config.toml`. Główna firma czyta ten plik przy każdym żądaniu,
    więc zmiana w pamięci (`dane_surowe`) do trasy nie dociera."""
    sciezka = cfg.plik_config
    tekst = sciezka.read_text(encoding="utf-8")
    poczatek = tekst.index("\n[jpk]\n") + 1
    koniec = tekst.find("\n[", poczatek + 1)
    if koniec == -1:
        koniec = len(tekst)
    sekcja, n = re.subn(
        r'(?m)^srodowisko_domyslne = "[^"]*"', f'srodowisko_domyslne = "{wartosc}"', tekst[poczatek:koniec], count=1
    )
    assert n == 1, "w [jpk] nie ma srodowisko_domyslne"
    sciezka.write_text(tekst[:poczatek] + sekcja + tekst[koniec:], encoding="utf-8")


@pokrywa_mutacje("wyslij_jpk_v7m")
def test_wysylka_czynnego_to_wiersz_w_kolejce_ze_srodowiskiem_z_jpk(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna
):
    """Bramka zlecenia to `[jpk] srodowisko_domyslne`, a nie `[ksef]`. Test ustawia je na różne wartości:
    gdyby trasa wzięła środowisko KSeF, zlecenie dostałoby `ksef`, a asercja na `jpk` padnie."""
    ksef = srodowisko_domyslne(ustawienia.cfg)
    jpk = "prod" if ksef == "test" else "test"
    _ustaw_srodowisko_jpk_w_pliku(ustawienia.cfg, jpk)
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/vat-jpk?okres={OKRES}")
    assert f"WYSLIJ JPK {OKRES}" in strona.text and "/vat-jpk/wyslij" in strona.text
    dane = _dane(csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK {OKRES}", tryb="dane_autoryzujace", sha256=SKROT_PLIKU)
    odp = klient.post("/vat-jpk/wyslij", data=dane)
    assert odp.status_code == 200, odp.text[:300]
    (wiersz,) = _zadania(baza_ksiegowa)
    assert wiersz[0] == "jpk_wyslij_v7m"
    parametry = json.loads(wiersz[1])
    assert parametry["okres"] == OKRES and parametry["tryb_autoryzacji"] == "dane_autoryzujace"
    assert parametry["oczekiwany_sha256"] == SKROT_PLIKU
    assert parametry["srodowisko"] == jpk != ksef
    #: ten sam token = to samo zadanie, bez drugiego wiersza.
    klient.post("/vat-jpk/wyslij", data=dane)
    assert len(_zadania(baza_ksiegowa)) == 1
    # Ten sam token z innym okresem: konflikt, nie nowe zadanie.
    inny = klient.post("/vat-jpk/wyslij", data={**dane, "okres": "2026-08", "potwierdzenie": "WYSLIJ JPK 2026-08"})
    assert inny.status_code == 409
    assert len(_zadania(baza_ksiegowa)) == 1
    # Pusty skrót to odmowa przed kolejką: wysyłka bez pokazanego skrótu nie powstaje.
    assert klient.post("/vat-jpk/wyslij", data={**dane, "sha256": ""}).status_code == 400
    assert len(_zadania(baza_ksiegowa)) == 1


@pokrywa_mutacje("wyslij_jpk_v7k")
def test_wysylka_v7k_czynnego_to_wiersz_w_kolejce(klient, konto, zegar, ustawienia, baza_ksiegowa):
    ksef = srodowisko_domyslne(ustawienia.cfg)
    jpk = "prod" if ksef == "test" else "test"
    _ustaw_srodowisko_jpk_w_pliku(ustawienia.cfg, jpk)
    csrf = zaloguj(klient, zegar)
    # Kwartalnik czynny — V7K wysyła tylko podatnik na metodzie kwartalnej
    # (art. 99 ust. 3 ustawy o VAT), więc kolejka dostaje realny przypadek.
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    dane = _dane(csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK_V7K {OKRES}", tryb="dane_autoryzujace", sha256=SKROT_PLIKU)
    odp = klient.post("/vat-jpk/wyslij-v7k", data=dane)
    assert odp.status_code == 200, odp.text[:300]
    (wiersz,) = _zadania(baza_ksiegowa)
    assert wiersz[0] == "jpk_wyslij_v7k"
    parametry = json.loads(wiersz[1])
    assert parametry["okres"] == OKRES and parametry["tryb_autoryzacji"] == "dane_autoryzujace"
    assert parametry["oczekiwany_sha256"] == SKROT_PLIKU
    assert parametry["srodowisko"] == jpk != ksef
    #: ten sam token = to samo zadanie, bez drugiego wiersza.
    klient.post("/vat-jpk/wyslij-v7k", data=dane)
    assert len(_zadania(baza_ksiegowa)) == 1
    # Ten sam token z innym okresem: konflikt, nie nowe zadanie.
    inny = klient.post(
        "/vat-jpk/wyslij-v7k", data={**dane, "okres": "2026-08", "potwierdzenie": "WYSLIJ JPK_V7K 2026-08"}
    )
    assert inny.status_code == 409
    assert len(_zadania(baza_ksiegowa)) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_spolka_kwartalna_nie_dostaje_formularza_wysylki_v7k_z_danymi_osoby(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Spółka czynna w metodzie kwartalnej dostaje zdanie o podpisie zamiast formularza z danymi autoryzującymi
    osoby fizycznej, jak przy V7M. Formularz dopytania i wysyłki nie stoją na stronie. Kwartalność i metodę
    spółka podaje w kartotece statusu VAT, a nie w profilu JDG."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    kartoteka = klient.post(
        "/vat-jpk/spolka/ustal",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "obowiazuje_od": "2026-01-01",
            "status_vat": "czynny",
            "podstawa": "VAT-R przyjęty 20.02.2027",
            "czestotliwosc_jpk": "kwartalna",
            "metoda_kasowa": "nie",
        },
    )
    assert kartoteka.status_code == 200, kartoteka.text[:300]

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert strona.status_code == 200
    assert 'action="/vat-jpk/wyslij-v7k"' not in strona.text
    assert 'action="/vat-jpk/dopytaj-status"' not in strona.text
    assert 'id="wysylka-v7k-bez-danych-autoryzujacych"' in strona.text


def test_wysylka_v7k_nie_dotyczy_firmy_niebedacej_czynnym_podatnikiem(klient, konto, zegar, ustawienia, baza_ksiegowa, firma_niezarejestrowana):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-jpk/wyslij-v7k", data=_dane(csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK_V7K {OKRES}", tryb="dane_autoryzujace")
    )
    assert odp.status_code == 409
    assert podatki_profil.TEKST_VAT_NIE_DOTYCZY in odp.text
    assert _zadania(baza_ksiegowa) == []  # nic nie zlecono, nic nie wyszło


@pytest.mark.parametrize(
    "zle",
    [{"potwierdzenie": ""}, {"potwierdzenie": "wyslij jpk 2026-09"}, {"potwierdzenie": "WYSLIJ JPK 2026-08"}, {"tryb": "inny"}, {"okres": "2026-13"}],
)
def test_wysylka_zle_dane_to_400_bez_zadania(klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna, zle):
    csrf = zaloguj(klient, zegar)
    dane = _dane(csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK {OKRES}", tryb="dane_autoryzujace", sha256=SKROT_PLIKU)
    assert klient.post("/vat-jpk/wyslij", data={**dane, **zle}).status_code == 400
    assert _zadania(baza_ksiegowa) == []

def test_podglad_jpk_z_strony_to_tekst_adaptera(
    klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie, firma_czynna
):
    """Podgląd za okres czyta plik zapisany przez generowanie: tekst na
    stronie jest bajt w bajt tym, co zwraca ten sam adapter (`podglad_jpk
    _wygenerowanego`), razem z werdyktem kontroli."""
    csrf = zaloguj(klient, zegar)
    odp_gen = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))
    assert odp_gen.status_code == 200, odp_gen.text[:300]

    odp = klient.get(f"/vat-jpk/podglad?okres={OKRES}&typ=jpk")
    assert odp.status_code == 200
    bezposrednio = polecenia.podglad_jpk_wygenerowanego(
        ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=_kontekst(ustawienia)
    )
    assert bezposrednio.zgodne is True
    assert html.escape(bezposrednio.tekst()) in odp.text
    assert "zgadzają się z ewidencją" in odp.text


def test_podglad_jpk_bez_okresu_to_wskazowka(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    odp = klient.get("/vat-jpk/podglad")
    assert odp.status_code == 200
    assert "Wybierz okres" in odp.text


def test_podglad_upo_bez_wysylki_to_komunikat(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    odp = klient.get(f"/vat-jpk/podglad?okres={OKRES}&typ=upo")
    assert odp.status_code == 200
    assert "nie ma jeszcze UPO" in odp.text


def test_podglad_pliku_z_strony_pokazuje_rozbieznosc(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Wgrany plik idzie przez tę samą funkcję co okno i CLI
    (`podglad_jpk_z_bajtow`): jedna zła suma zamyka stronę z listą
    rozbieżności, bez zapisu czegokolwiek."""
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja")
    zly_plik = _jpk_reczny(
        pola={**_pola_rekeczne(), "P_38": "9999"},
        sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW],
        zakup=[_ZAKUP],
        podatek_nalezny="2300.00",
        podatek_naliczony="230.00",
    )
    odp = klient.post(
        "/vat-jpk/podglad-plik",
        data=_dane(csrf, typ="jpk"),
        files={"plik": ("cudzy.xml", zly_plik, "application/xml")},
    )
    assert odp.status_code == 200
    assert "P_38" in odp.text and "9999" in odp.text
    assert "ROZBIEŻNOŚCI" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja") == przed


def test_podglad_pliku_nie_xml_to_odmowa(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-jpk/podglad-plik",
        data=_dane(csrf, typ="jpk"),
        files={"plik": ("to-nie-jpk.txt", b"to nie jest xml", "text/plain")},
    )
    assert odp.status_code == 409
    assert "nie jest dozwolone" in odp.text


def test_podglad_pliku_wymaga_csrf_i_tokenu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Pusty token odmawia 400, zanim trasa przeczyta plik. Wgrany plik ma strukturę JPK, którą parser
    czyta (ten sam szablon co w `test_podglad_pliku_z_strony_pokazuje_rozbieznosc`). `<JPK/>` bez
    Ewidencji dostaje 409 z parsera, więc przy nim zielony test nie zauważyłby usuniętego sprawdzenia tokenu."""
    csrf = zaloguj(klient, zegar)
    pliki = {"plik": ("cudzy.xml", b"<JPK/>", "application/xml")}
    assert (
        klient.post("/vat-jpk/podglad-plik", data={"token_operacji": TOKEN, "typ": "jpk"}, files=pliki).status_code
        == 403
    )
    poprawny = _jpk_reczny(
        pola=_pola_rekeczne(),
        sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW],
        zakup=[_ZAKUP],
        podatek_nalezny="2300.00",
        podatek_naliczony="230.00",
    )
    odp = klient.post(
        "/vat-jpk/podglad-plik",
        data={"csrf": csrf, "token_operacji": "", "typ": "jpk"},
        files={"plik": ("cudzy.xml", poprawny, "application/xml")},
    )
    assert odp.status_code == 400


def _zasiej_sprzedaz_23(conn, nr_w_roku: int, data: str, netto: str, vat: str) -> None:
    """Faktura sprzedaży 23 % do rejestru VAT (ta sama forma co `_zasiej_sprzedaz` w testach eksportu)."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef
        ) VALUES (?, 2026, ?, ?, ?, ?, '1112223344', 'Odbiorca Testowy', 'ul. Testowa 1', 'vat', ?, ?, ?,
                  'przyjeta', ?)
        """,
        (
            f"FV/2026/{nr_w_roku}", nr_w_roku, data, data, NIP_TESTOWY, netto, vat,
            str(Decimal(netto) + Decimal(vat)), f"1234567890-{data.replace('-', '')}-ABCDEF123456-A1",
        ),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', ?, ?, '23', ?, ?)
        """,
        (faktura_id, netto, netto, vat, str(Decimal(netto) + Decimal(vat))),
    )
    rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)
    conn.commit()


def test_sumy_podatnika_kwartalnego_sa_za_miesiac_i_tak_sie_nazywaja(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Podatnik kwartalny ogląda wrzesień (miesiąc 3 kwartału). Sprzedaż VAT: lipiec 230,00 zł, sierpień
    460,00 zł, wrzesień 690,00 zł. Sekcja sum pokazuje P_38 = 690,00 zł za sam wrzesień i mówi, że to nie kwota
    za kwartał (ta byłaby 1 380,00 zł). Przed poprawką sekcja nie mówiła, czyja to kwota."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    _zasiej_sprzedaz_23(baza_ksiegowa, 1, "2026-07-10", "1000.00", "230.00")
    _zasiej_sprzedaz_23(baza_ksiegowa, 2, "2026-08-10", "2000.00", "460.00")
    _zasiej_sprzedaz_23(baza_ksiegowa, 3, "2026-09-10", "3000.00", "690.00")
    zaloguj(klient, zegar)

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert strona.status_code == 200
    assert "Sumy za miesiąc 2026-09 z rejestrów VAT" in strona.text
    assert "nie za kwartał" in strona.text
    p_38 = re.search(r'P_38 \(należny\)</div>\s*<div class="wartosc">([^<]*)</div>', strona.text)
    assert p_38 is not None and "690,00" in p_38.group(1)


def test_kwartalnik_widzi_naliczony_miesiaca_bez_p39_i_bez_kwot_kwartalu(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Kwartalnik ogląda wrzesień bez wpisu nadwyżki z poprzedniego kwartału. Sekcja sum ma podatek naliczony
    miesiąca i nie ma w niej P_48, P_51, P_53 ani P_62 (kwoty kwartału i nadwyżki z poprzedniego kwartału), ani
    powodu o nieznanym P_39. Ręcznie: sprzedaż wrzesień 3000,00 zł netto z VAT 690,00 zł daje P_38 690,00 zł;
    zakup wrzesień 1000,00 zł netto z VAT 230,00 zł z pełnym prawem do odliczenia daje naliczony miesiąca 230,00 zł."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    _zasiej_sprzedaz_23(baza_ksiegowa, 1, "2026-09-10", "3000.00", "690.00")
    faktura_zakupu_id = _dodaj_fakture_zakupu(baza_ksiegowa, netto="1000.00", vat="230.00", data="2026-09-10")
    rejestr_vat.zasilanie_zakup(baza_ksiegowa, faktura_zakupu_id, prawo_do_odliczenia="pelne")
    baza_ksiegowa.commit()
    zaloguj(klient, zegar)

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert strona.status_code == 200
    sekcja = strona.text[strona.text.index('id="sumy-jpk"'):]
    sekcja = sekcja[: sekcja.index("</section>")]
    assert "nieznane" not in sekcja
    assert "P_48" not in sekcja
    assert "P_51" not in sekcja
    assert "P_53" not in sekcja
    assert "P_62" not in sekcja
    naliczony = re.search(
        r'Podatek naliczony miesiąca \(bez nadwyżki z poprzedniego kwartału\)</div>\s*<div class="wartosc">([^<]*)</div>',
        sekcja,
    )
    assert naliczony is not None and "230,00" in naliczony.group(1)
    p_38 = re.search(r'P_38 \(należny\)</div>\s*<div class="wartosc">([^<]*)</div>', sekcja)
    assert p_38 is not None and "690,00" in p_38.group(1)


def _pola_ukryte(html_strony: str) -> dict[str, str]:
    """Ukryte pola formularza z wyrenderowanej strony: nazwa -> wartość."""
    return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', html_strony))


def test_podglad_v7m_pokazuje_kwoty_raz_zl_cel_i_pola_zapisu(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna
):
    """Podgląd JPK_V7M na stronie: kwoty z jedną jednostką „zł”, cel złożenia po nazwie i ukryte pola zapisu
    (data wytworzenia, oczekiwany_sha256). Nic nie zapisuje."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    _zasiej_sprzedaz_23(baza_ksiegowa, 1, f"{OKRES}-05", "1000.00", "230.00")

    odp = klient.post("/vat-jpk/podglad-v7m", data=_dane(csrf, okres=OKRES))

    assert odp.status_code == 200, odp.text[:300]
    assert "230,00" in odp.text
    assert not re.search(r"zł\s+zł", odp.text)
    assert "pierwsze złożenie" in odp.text
    pola = _pola_ukryte(odp.text)
    assert len(pola["oczekiwany_sha256"]) == 64
    assert pola["data_wytworzenia"]
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0


def test_zapis_z_podgladu_pokazuje_sciezke_i_pobranie(klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna):
    """Zapis z podglądu nie oddaje załącznika, tylko stronę z ścieżką zapisu i odnośnikiem do pobrania,
    także gdy zapis nie ma żadnych uwag."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    _zasiej_sprzedaz_23(baza_ksiegowa, 1, f"{OKRES}-05", "1000.00", "230.00")
    pola = _pola_ukryte(klient.post("/vat-jpk/podglad-v7m", data=_dane(csrf, okres=OKRES)).text)

    zapis = klient.post(
        "/vat-jpk/generuj-v7m",
        data=_dane(
            csrf,
            okres=OKRES,
            data_wytworzenia=pola["data_wytworzenia"],
            oczekiwany_sha256=pola["oczekiwany_sha256"],
        ),
    )

    assert zapis.status_code == 200, zapis.text[:300]
    assert not zapis.headers.get("content-disposition", "").startswith("attachment")
    assert "Plik JPK zapisano" in zapis.text
    assert f"/vat-jpk/pobierz?okres={OKRES}&amp;rodzaj=JPK_V7M" in zapis.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 1


def test_zapis_z_podgladu_po_zmianie_danych_odmawia_409(klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna):
    """Dane zmienione po podglądzie: zapis ze starym skrótem odmawia komunikatem (409), bez pliku i wiersza."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    _zasiej_sprzedaz_23(baza_ksiegowa, 1, f"{OKRES}-05", "1000.00", "230.00")
    pola = _pola_ukryte(klient.post("/vat-jpk/podglad-v7m", data=_dane(csrf, okres=OKRES)).text)
    _zasiej_sprzedaz_23(baza_ksiegowa, 2, f"{OKRES}-06", "100.00", "23.00")

    zapis = klient.post(
        "/vat-jpk/generuj-v7m",
        data=_dane(
            csrf,
            okres=OKRES,
            data_wytworzenia=pola["data_wytworzenia"],
            oczekiwany_sha256=pola["oczekiwany_sha256"],
        ),
    )

    assert zapis.status_code == 409, zapis.text[:300]
    assert "zmieniły się od podglądu" in zapis.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0


def test_data_wytworzenia_bez_skrotu_odmawia_409(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Data wytworzenia wysłana bez skrótu z podglądu jest odmową (409), a nie zapisem z dowolnej daty."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)

    zapis = klient.post(
        "/vat-jpk/generuj-v7m",
        data=_dane(csrf, okres=OKRES, data_wytworzenia="2026-10-01T12:00:00+02:00"),
    )

    assert zapis.status_code == 409, zapis.text[:300]
    assert "razem z SHA-256 z podglądu" in zapis.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0


def test_podglad_v7k_z_strony_pokazuje_kwoty_kwartalu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Podgląd JPK_V7K na stronie: kwoty kwartału z pliku za ostatni miesiąc i pola zapisu. Nic nie zapisuje."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    _zasiej_sprzedaz_23(baza_ksiegowa, 1, "2026-09-10", "3000.00", "690.00")
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)

    odp = klient.post("/vat-jpk/podglad-v7k", data=_dane(csrf, okres=OKRES))

    assert odp.status_code == 200, odp.text[:300]
    assert "JPK_V7K" in odp.text
    assert "690,00" in odp.text
    assert len(_pola_ukryte(odp.text)["oczekiwany_sha256"]) == 64
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM jpk_v7k_deklaracja").fetchone()[0] == 0


def test_formularz_podgladu_wysyla_plik_pod_nazwa_z_trasy(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna
):
    """Formularz „Podgląd JPK z pliku” na stronie wysyła plik pod nazwą, której czeka trasa (`plik`).
    Nazwę pola bierzemy z wyrenderowanego formularza, nie z testu: stara nazwa `plik-podglad-jpk`
    dawała 422 i martwy przycisk, a test z ręcznie podaną nazwą tego nie widział."""
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/vat-jpk?okres={OKRES}").text
    formularze = re.findall(r'<form method="post" action="/vat-jpk/podglad-plik".*?</form>', strona, re.S)
    jpk = [f for f in formularze if 'value="jpk"' in f]
    assert len(jpk) == 1
    nazwy = re.findall(r'<input type="file" id="[^"]*" name="([^"]+)"', jpk[0])
    assert len(nazwy) == 1
    zly_plik = _jpk_reczny(
        pola={**_pola_rekeczne(), "P_38": "9999"},
        sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW],
        zakup=[_ZAKUP],
        podatek_nalezny="2300.00",
        podatek_naliczony="230.00",
    )
    odp = klient.post(
        "/vat-jpk/podglad-plik",
        data=_dane(csrf, typ="jpk"),
        files={nazwy[0]: ("cudzy.xml", zly_plik, "application/xml")},
    )
    assert odp.status_code == 200, odp.text[:300]
    assert "ROZBIEŻNOŚCI" in odp.text


def test_strona_ma_podglad_i_wgrywanie(klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna):
    csrf = zaloguj(klient, zegar)
    odp = klient.get(f"/vat-jpk?okres={OKRES}")
    assert odp.status_code == 200
    assert "/vat-jpk/podglad?okres=2026-09&amp;typ=jpk" in odp.text
    assert "/vat-jpk/podglad-plik" in odp.text
    # Czynny podatnik miesięczny ma też sekcję wysyłki z podglądem UPO.
    assert "/vat-jpk/podglad?okres=2026-09&amp;typ=upo" in odp.text


def test_strona_pisze_prog_uzasadnienia_z_uslugi(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna, monkeypatch
):
    """Przycisk JPK_V7M niesie próg z usługi w etykiecie pola uzasadnienia."""
    monkeypatch.setattr(
        polecenia, "pobierz_prog_uzasadnienia_korekty", lambda cfg, conn, *, kontekst: Decimal("12345.67")
    )
    zaloguj(klient, zegar)

    odp = klient.get(f"/vat-jpk?okres={OKRES}")

    assert odp.status_code == 200
    assert "ponad 12\u202f345,67 zł, art. 81 § 2b OP; puste" in odp.text


def test_v7m_uzasadnienie_bez_korekty_odmawia_i_strona_ma_pole_uzasadnienia(
    klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie, firma_czynna
):
    """Pierwsze złożenie (brak JPK za okres, CelZlozenia 1) z uzasadnieniem to błąd:
    odmowa 409 przed plikiem i bez wiersza. Strona odmowy ma pole uzasadnienia dla korekty."""
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja")

    odp = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES, uzasadnienie="Pomyłka"))

    assert odp.status_code == 409
    assert "Uzasadnienie dotyczy tylko korekty" in odp.text
    assert 'name="uzasadnienie"' in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja") == przed


def test_v7m_odmowa_pozycji_jest_bledem_strony_bez_zapisu(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna, monkeypatch
):
    """SD5: pozycja bez stawki krajowej nie wchodzi do pliku, bo generator odmawia przed zapisem (`jpk.brak_stawki_krajowej`).
    Strona pokazuje odmowę jako błąd, bez ścieżki zapisanego pliku i bez pobrania. Nie ma już gałęzi „Pozycje poza JPK”."""
    from eliczydlo.bledy import VatJpkError
    from eliczydlo.klienci import polecenia as polecenia_klienta

    csrf = zaloguj(klient, zegar)

    def _odmowa(*a, **k):
        raise VatJpkError(
            "Za 2026-09 nie można złożyć JPK: dostawy bez stawki krajowej należą do tego pliku.",
            kod="jpk.brak_stawki_krajowej",
        )

    monkeypatch.setattr(polecenia_klienta, "generuj_jpk_v7m", _odmowa)

    odp = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))

    assert odp.status_code == 409
    assert "nie można złożyć JPK" in odp.text
    assert "Plik JPK zapisano" not in odp.text
    assert "Content-Disposition" not in odp.headers


def test_v7m_uwagi_bez_odmowy_oddaja_strone_z_plikiem_zamiast_pobrania(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna, monkeypatch
):
    """Uwaga o dowodzie po terminie nie odmawia pozycji, ale plik jest już zapisany: strona pokazuje uwagę i ścieżkę
    zapisu zamiast pobrania, tak jak przy odmowie."""
    from types import SimpleNamespace

    from eliczydlo.klienci import polecenia as polecenia_klienta

    csrf = zaloguj(klient, zegar)
    uwaga = "WDT WEW/2027/0001 (1000,00 zł) z 2026-09: dowód wywozu przyszedł po terminie (art. 42 ust. 12a)."
    monkeypatch.setattr(
        polecenia_klienta,
        "generuj_jpk_v7m",
        lambda *a, **k: SimpleNamespace(
            sciezka_xml="/tmp/JPK_V7M_2026-09.xml", dane=SimpleNamespace(uwagi_pozycji=(uwaga,))
        ),
    )

    odp = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))

    assert odp.status_code == 200
    assert "Uwagi o pozycjach" in odp.text
    assert "art. 42 ust. 12a" in odp.text
    assert 'href="/vat-jpk/pobierz?okres=2026-09&amp;rodzaj=JPK_V7M"' in odp.text
    assert "Content-Disposition" not in odp.headers


def test_v7m_odmowa_pozycji_pokazuje_sciezke_i_podglad_zapisanego_pliku(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna, monkeypatch
):
    """Po zapisie z uwagą o pozycji strona pokazuje ścieżkę pliku i podgląd tego pliku naraz.
    Ścieżka (napis) i podgląd (`PodgladJPK`) to dwa różne obiekty w dwóch kluczach widoku:
    podgląd nie może przykryć ścieżki w komunikacie o zapisie."""
    from types import SimpleNamespace

    from eliczydlo.klienci import polecenia as polecenia_klienta

    csrf = zaloguj(klient, zegar)
    uwaga = "WDT WEW/2027/0001 (1000,00 zł) z 2026-09: dowód wywozu przyszedł po terminie (art. 42 ust. 12a)."
    monkeypatch.setattr(
        polecenia_klienta,
        "generuj_jpk_v7m",
        lambda *a, **k: SimpleNamespace(
            sciezka_xml="/tmp/JPK_V7M_2026-09.xml", dane=SimpleNamespace(uwagi_pozycji=(uwaga,))
        ),
    )
    monkeypatch.setattr(
        polecenia_klienta,
        "podglad_jpk_wygenerowanego",
        lambda *a, **k: SimpleNamespace(
            naglowek=(("Data wytworzenia JPK", "2026-10-02T10:00:00"),),
            deklaracja=(SimpleNamespace(kod="P_51", wartosc="115.00"),),
        ),
    )

    odp = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))

    assert odp.status_code == 200
    assert "Plik JPK zapisano: /tmp/JPK_V7M_2026-09.xml" in odp.text
    assert 'id="zapisany-plik-v7m"' in odp.text
    assert "2026-10-02T10:00:00" in odp.text
    assert "P_51: <strong>115.00 zł</strong>" in odp.text


def test_v7k_zwrot_z_formularza_strony_trafia_do_zapisanej_deklaracji(
    klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie
):
    """Pole `zwrot_termin` na stronie idzie do generatora JPK_V7K: zwrot wybrany na stronie zostaje
    w zapisanej deklaracji kwartalnej (wiersz `jpk_v7k_deklaracja`), jak w oknie i w CLI. Profil kwartalny,
    bo JPK_V7K za miesięczny profil jest odmawiany (art. 99 ust. 3 ustawy o VAT)."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )

    odp = klient.post(
        "/vat-jpk/generuj-v7k",
        data=_dane(csrf, okres="2026-09", zwrot_termin="rozliczeniowy-25"),
    )

    assert odp.status_code < 400, odp.text[:300]
    zapisany = baza_ksiegowa.execute(
        "SELECT zwrot_termin FROM jpk_v7k_deklaracja WHERE okres = '2026-09'"
    ).fetchone()
    assert zapisany[0] == "rozliczeniowy-25"


def test_v7m_zwrot_z_formularza_strony_trafia_do_zapisanej_deklaracji(
    klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie, firma_czynna
):
    """Zwykla ścieżka JPK_V7M (czynny miesięczny): pole `zwrot_termin` na stronie idzie przez trasy
    `generuj-v7m` do generatora, więc zwrot wybrany na stronie zostaje w zapisanej deklaracji (`jpk_v7m_deklaracja`)
    i półka P_54 jest wypełniona. Sprzedaż 1000,00 zł netto + 230,00 zł VAT, zakup 2000,00 zł netto + 460,00 zł VAT
    z pełnym odliczeniem: P_48 = 460, P_38 = 230, nadwyżka P_53 = 230,00 zł. Zwrot na rachunek idzie cały w P_54
    (230,00 zł), P_62 = 0. Bez przekazania `zwrot_termin` w trasie zapisana deklaracja ma NULL i P_54 = 0 (R208#4)."""
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu

    _zasiej_sprzedaz_23(baza_ksiegowa, 1, "2026-09-10", "1000.00", "230.00")
    zakup = _dodaj_fakture_zakupu(baza_ksiegowa, netto="2000.00", vat="460.00", data="2026-09-12")
    rejestr_vat.zasilanie_zakup(baza_ksiegowa, zakup, prawo_do_odliczenia="pelne")
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/vat-jpk/generuj-v7m",
        data=_dane(csrf, okres=OKRES, zwrot_termin="rozliczeniowy-25"),
    )

    assert odp.status_code == 200, odp.text[:300]
    zwrot_termin, p_54, p_62 = baza_ksiegowa.execute(
        "SELECT zwrot_termin, p_54_zwrot, p_62_do_przeniesienia FROM jpk_v7m_deklaracja WHERE okres = ?",
        (OKRES,),
    ).fetchone()
    assert zwrot_termin == "rozliczeniowy-25"
    assert Decimal(p_54) == Decimal("230.00")
    assert Decimal(p_62) == Decimal("0")


def _wartosc_sumy(html_strony: str, etykieta: str) -> str:
    """Kwota kafelka sum przy jego etykiecie, bez spacji (także U+202F w tysiącach)."""
    dopasowanie = re.search(
        rf'{re.escape(etykieta)}</div>\s*<div class="wartosc">([^<]*)</div>', html_strony
    )
    assert dopasowanie is not None, etykieta
    return re.sub(r"\s", "", dopasowanie.group(1))


def test_rejestry_i_sumy_maja_reczne_kwoty_przy_etykietach(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna
):
    """Ewidencja za wrzesień 2026, kwoty policzone ręcznie: sprzedaż 1000,00 zł netto + 230,00 zł VAT (K_19, K_20),
    zakup 500,00 zł netto + 115,00 zł VAT z pełnym odliczeniem (K_42, K_43). Wtedy P_37 = 1000,00, P_38 = 230,00,
    P_48 = 115,00, P_51 = 230,00 - 115,00 = 115,00 zł. Strona ma pokazać każdą sumę przy jej etykiecie i wiersze obu
    rejestrów z tymi kwotami. Test zamieniałby np. P_38 z P_48 albo gubił kwoty wierszy bez zmiany tych asercji (R208#5)."""
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu

    _zasiej_sprzedaz_23(baza_ksiegowa, 1, "2026-09-10", "1000.00", "230.00")
    zakup = _dodaj_fakture_zakupu(baza_ksiegowa, netto="500.00", vat="115.00", data="2026-09-12")
    rejestr_vat.zasilanie_zakup(baza_ksiegowa, zakup, prawo_do_odliczenia="pelne")
    zaloguj(klient, zegar)

    odp = klient.get(f"/vat-jpk?okres={OKRES}")

    assert odp.status_code == 200
    html_strony = odp.text
    assert _wartosc_sumy(html_strony, "P_37 (podstawa)") == "1000,00zł"
    assert _wartosc_sumy(html_strony, "P_38 (należny)") == "230,00zł"
    assert _wartosc_sumy(html_strony, "P_48 (naliczony)") == "115,00zł"
    assert _wartosc_sumy(html_strony, "P_51 (do zapłaty)") == "115,00zł"
    bez_spacji = re.sub(r"\s", "", html_strony)
    assert "FV/2026/1" in html_strony and "Odbiorca Testowy" in html_strony
    assert "K_19=1000,00zł" in bez_spacji and "K_20=230,00zł" in bez_spacji
    assert "Dostawca Sp. z o.o." in html_strony
    assert "K_42=500,00zł" in bez_spacji and "K_43=115,00zł" in bez_spacji


@pokrywa_mutacje("zamknij_probe_jpk")
def test_zamkniecie_probe_bez_pisemnego_potwierdzenia_nie_rusza_bazy(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'jpk_proba_zamknieta_recznie'")
    odp = klient.post(
        "/vat-jpk/zamknij-probe",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres": "2026-08", "potwierdzenie": "tak"},
    )
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'jpk_proba_zamknieta_recznie'") == przed


@pokrywa_mutacje("zamknij_probe_jpk")
def test_zamkniecie_bez_otwartej_proby_to_odmowa_z_powodem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-jpk/zamknij-probe",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres": "2026-08",
            "potwierdzenie": "ZAMKNIJ PROBE JPK 2026-08",
            "potwierdzam_odrzucenie": "tak",
        },
    )
    assert odp.status_code == 409
    assert "nierozstrzygniętej próby" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM proba_wysylki_jpk") == 0


@pokrywa_mutacje("zamknij_probe_jpk")
def test_proba_v7k_zamykana_z_formularza_strony(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Nierozstrzygnięta próba JPK_V7K ma na stronie własny formularz zamknięcia. Jego POST zamyka
    wiersz w `proba_wysylki_jpk_v7k` (tabela V7K), a nie w V7M. Bez formularza nie ma drogi wyjścia."""
    from eliczydlo.uslugi.jpk import srodowisko_wysylki_jpk

    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    baza_ksiegowa.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2026-09', 1, 'v7k.xml')"
    )
    baza_ksiegowa.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES ('2026-09', ?, 'dane_autoryzujace', 'ConnectError')",
        (srodowisko_wysylki_jpk(ustawienia.cfg),),
    )
    baza_ksiegowa.commit()
    csrf = zaloguj(klient, zegar)

    strona = klient.get("/vat-jpk?okres=2026-09")
    assert 'action="/vat-jpk/zamknij-probe"' in strona.text

    odp = klient.post(
        "/vat-jpk/zamknij-probe",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres": "2026-09",
            "potwierdzenie": "ZAMKNIJ PROBE JPK 2026-09",
            "potwierdzam_odrzucenie": "tak",
        },
    )

    assert odp.status_code == 200, odp.text[:300]
    assert "jako odrzuconą" in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT wynik, zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk_v7k"
    ).fetchone()
    assert tuple(wiersz) == ("odrzucone", 1)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'jpk_proba_zamknieta_recznie'") == 1


def _otworz_probe_v7k(baza_ksiegowa, ustawienia) -> None:
    """Kwartalny podatnik z jedną nierozstrzygniętą próbą JPK_V7K za wrzesień 2026."""
    from eliczydlo.uslugi.jpk import srodowisko_wysylki_jpk

    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    baza_ksiegowa.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2026-09', 1, 'v7k.xml')"
    )
    baza_ksiegowa.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES ('2026-09', ?, 'dane_autoryzujace', 'ConnectError')",
        (srodowisko_wysylki_jpk(ustawienia.cfg),),
    )
    baza_ksiegowa.commit()


@pokrywa_mutacje("zamknij_probe_jpk")
@pytest.mark.parametrize("numer", ["", "   "])
def test_zamkniecie_bez_numeru_bez_zgody_odmawia_i_proba_zostaje_otwarta(
    klient, konto, zegar, ustawienia, baza_ksiegowa, numer
):
    """Pusty numer referencyjny znaczy, że deklaracji nie ma w urzędzie, więc zamknięcie bez zaznaczonego
    potwierdzenia odmawia (409) przed usługą, a próba zostaje otwarta. Same spacje to brak numeru, jak w usłudze."""
    _otworz_probe_v7k(baza_ksiegowa, ustawienia)
    csrf = zaloguj(klient, zegar)
    strona = klient.get("/vat-jpk?okres=2026-09")
    assert 'name="potwierdzam_odrzucenie"' in strona.text

    odp = klient.post(
        "/vat-jpk/zamknij-probe",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres": "2026-09",
            "potwierdzenie": "ZAMKNIJ PROBE JPK 2026-09",
            "numer_referencyjny": numer,
        },
    )

    assert odp.status_code == 409, odp.text[:300]
    assert "znaczy odrzucenie deklaracji" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM proba_wysylki_jpk_v7k WHERE zakonczono_ts IS NULL") == 1


@pokrywa_mutacje("zamknij_probe_jpk")
def test_numer_i_odrzucenie_naraz_odmawia_i_proba_zostaje_otwarta(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Numer 1234567890 i zaznaczone „deklaracji nie ma” wykluczają się: CLI ma je w jednej grupie flag, więc strona
    odmawia (409) przed usługą. Bez tej odmowy próba zamknęłaby się jako przyjęta, a zgoda na odrzucenie zostałaby
    zignorowana bez komunikatu. Próba zostaje otwarta, bo odmowa nie dociera do usługi."""
    _otworz_probe_v7k(baza_ksiegowa, ustawienia)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/vat-jpk/zamknij-probe",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres": "2026-09",
            "potwierdzenie": "ZAMKNIJ PROBE JPK 2026-09",
            "numer_referencyjny": "1234567890",
            "potwierdzam_odrzucenie": "tak",
        },
    )

    assert odp.status_code == 409, odp.text[:300]
    assert "jedno" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM proba_wysylki_jpk_v7k WHERE zakonczono_ts IS NULL") == 1


@pokrywa_mutacje("zamknij_probe_jpk")
def test_proba_v7m_zamykana_z_formularza_strony_zapisuje_dziennik(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna
):
    """Nierozstrzygnięta próba JPK_V7M zamyka się z formularza strony: poprawna fraza i numer z e-US
    zamykają wiersz w `proba_wysylki_jpk` jako `wyslane` i dopisują jeden wpis do dziennika. Dotąd żaden
    test strony nie zamykał otwartej próby V7M, a test V7K nie sprawdzał dziennika."""
    from eliczydlo.uslugi.jpk import srodowisko_wysylki_jpk

    baza_ksiegowa.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-09', 'v7m.xml', '0', '0', '0', '0', '0', '0')"
    )
    baza_ksiegowa.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES ('2026-09', ?, 'dane_autoryzujace', 'ConnectError')",
        (srodowisko_wysylki_jpk(ustawienia.cfg),),
    )
    baza_ksiegowa.commit()
    csrf = zaloguj(klient, zegar)
    przed = liczba(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'jpk_proba_zamknieta_recznie'"
    )

    odp = klient.post(
        "/vat-jpk/zamknij-probe",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres": "2026-09",
            "potwierdzenie": "ZAMKNIJ PROBE JPK 2026-09",
            "numer_referencyjny": "1234567890",
        },
    )

    assert odp.status_code == 200, odp.text[:300]
    assert odp.status_code == 200, odp.text[:300]
    assert "jako przyjętą pod numerem 1234567890" in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT wynik, numer_referencyjny, zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk"
    ).fetchone()
    assert tuple(wiersz) == ("wyslane", "1234567890", 1)
    assert (
        liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'jpk_proba_zamknieta_recznie'")
        == przed + 1
    )


def test_wysylka_v7m_za_okres_czynny_nie_zalezy_od_dzisiejszego_statusu_vat(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna, monkeypatch
):
    """Okres 2026-09 jest czynny (profil `firma_czynna`), a dzisiejszy status VAT podatnika to zwolniony.
    Dzisiejszy status podmieniamy, bo `pobierz_status_vat_biezacy` bierze prawdziwą datę dnia i test byłby
    zależny od kalendarza. Stan metody jest z okresu (art. 99 ust. 1 ustawy o VAT), więc zadanie wysyłki
    powstaje (200). Przed poprawką trasa odmawiała 409 „VAT nie dotyczy” na podstawie dzisiejszego statusu."""
    monkeypatch.setattr(polecenia, "pobierz_status_vat_biezacy", lambda *_, **__: "zwolniony")
    csrf = zaloguj(klient, zegar)
    dane = _dane(csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK {OKRES}", tryb="dane_autoryzujace", sha256=SKROT_PLIKU)
    odp = klient.post("/vat-jpk/wyslij", data=dane)
    assert odp.status_code == 200, odp.text[:300]
    (wiersz,) = _zadania(baza_ksiegowa)
    assert wiersz[0] == "jpk_wyslij_v7m"
    assert json.loads(wiersz[1])["okres"] == OKRES


def test_zakupy_przed_utrata_na_stronie_biora_rok_okresu_a_nie_roku_z_zegara(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Scenariusz z `test_vat_utrata_cd`: utrata 05.08.2026, zakup Z1 (wpływ 03.08, VAT 920,00) sprzed utraty.
    Strona za sierpień 2026, otwarta 15.01.2027 (zegar 1.10.2026 + 106 dni), ma w sekcji zakupów pokazać Z1,
    bo korekta z art. 91 ust. 7d idzie w deklaracji za okres zmiany. Przed poprawką lista brała rok z zegara
    (2027) i była pusta."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy W Bolęslawcu",
        adres_urzedu="ul. Testowa 1",
    )
    _scenariusz_utraty(baza_ksiegowa)
    zegar.przesun(days=106)
    zaloguj(klient, zegar)

    strona = klient.get("/vat-jpk?okres=2026-08")

    assert strona.status_code == 200
    sekcja = re.search(r'id="zakupy-przed-utrata".*?</section>', strona.text, re.S)
    assert sekcja is not None, "brak sekcji zakupów sprzed utraty"
    assert "F/Z1" in sekcja.group(0)
    assert "920,00 zł" in sekcja.group(0)


def test_formularz_wysylki_pokazuje_date_i_sumy_zapisanego_pliku(
    klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie, firma_czynna
):
    """Sprzedaż za wrzesień 2026: 1000,00 zł netto i 230,00 zł VAT (23 %), bez zakupów. Plik za wrzesień
    zapisany z zamrożonym zegarem (1.10.2026) niesie P_37 = 1000, P_38 = 230, P_48 = 0 i P_51 = 230 (do zapłaty:
    należny 230 minus naliczony 0). Formularz wysyłki ma pokazać datę powstania pliku i te kwoty z pliku.
    Przed poprawką sekcji nie było."""
    _zasiej_sprzedaz_23(baza_ksiegowa, 1, "2026-09-10", "1000.00", "230.00")
    csrf = zaloguj(klient, zegar)
    assert klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES)).status_code == 200

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert strona.status_code == 200
    sekcja = re.search(r'id="zapisany-plik-v7m".*?</section>', strona.text, re.S)
    assert sekcja is not None, strona.text[:300]
    assert "wygenerowano 2026-10-01" in sekcja.group(0)
    assert "P_37: <strong>1000 zł</strong>" in sekcja.group(0)
    assert "P_51: <strong>230 zł</strong>" in sekcja.group(0)


def test_formularz_wysylki_v7m_niesie_skrot_zapisanego_pliku(
    klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie, firma_czynna
):
    """Ukryte pole `sha256` formularza V7M niesie pełny SHA-256 pliku, który program zapisał, a ekran pokazuje jego
    pierwsze 12 znaków. Wysyłka porówna ten skrót z bajtami na dysku, więc pole nie może być stałą ani pustym
    napisem."""
    _zasiej_sprzedaz_23(baza_ksiegowa, 1, "2026-09-10", "1000.00", "230.00")
    csrf = zaloguj(klient, zegar)
    assert klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES)).status_code == 200
    sciezka = baza_ksiegowa.execute(
        "SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (OKRES,)
    ).fetchone()[0]
    skrot = hashlib.sha256(Path(sciezka).read_bytes()).hexdigest()

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert strona.status_code == 200
    assert f'name="sha256" value="{skrot}"' in strona.text
    assert f"<code>{skrot[:12]}</code>" in strona.text


def test_formularz_wysylki_v7k_niesie_skrot_zapisanego_pliku(
    klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie
):
    """Ukryte pole `sha256` formularza V7K niesie pełny SHA-256 pliku kwartalnego, który program zapisał, a ekran
    pokazuje jego pierwsze 12 znaków. Wysyłka porówna ten skrót z bajtami na dysku, więc pole nie może być stałą."""
    _kwartalnik_czynny(baza_ksiegowa)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    csrf = zaloguj(klient, zegar)
    assert klient.post("/vat-jpk/generuj-v7k", data=_dane(csrf, okres=OKRES)).status_code == 200
    sciezka = baza_ksiegowa.execute(
        "SELECT sciezka_xml FROM jpk_v7k_deklaracja WHERE okres = ?", (OKRES,)
    ).fetchone()[0]
    skrot = hashlib.sha256(Path(sciezka).read_bytes()).hexdigest()

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert strona.status_code == 200
    assert f'name="sha256" value="{skrot}"' in strona.text
    assert f"<code>{skrot[:12]}</code>" in strona.text


def _kwartalnik_czynny(baza_ksiegowa) -> None:
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_wysylka_v7k_bez_skrotu_to_400_bez_zadania(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Formularz V7K z pustym polem `sha256` to odmowa przed kolejką: wysyłka bez pokazanego skrótu nie powstaje."""
    _kwartalnik_czynny(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    dane = _dane(
        csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK_V7K {OKRES}", tryb="dane_autoryzujace", sha256=""
    )

    assert klient.post("/vat-jpk/wyslij-v7k", data=dane).status_code == 400
    assert _zadania(baza_ksiegowa) == []


def test_strona_v7k_bez_pliku_nie_daje_formularza_wysylki(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Kwartalnik bez wygenerowanego pliku za okres: strona mówi, że pliku nie ma, a przycisk wysyłki nie
    pojawia się, bo kliknięcie odmawiałoby bez skrótu do potwierdzenia."""
    _kwartalnik_czynny(baza_ksiegowa)
    zaloguj(klient, zegar)

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert strona.status_code == 200
    assert "Za okres 2026-09 nie ma wygenerowanego JPK_V7K" in strona.text
    assert 'action="/vat-jpk/wyslij-v7k"' not in strona.text


@pytest.mark.parametrize(
    "zle",
    [
        {"potwierdzenie": ""},
        {"potwierdzenie": "WYSLIJ JPK 2026-09"},
        {"potwierdzenie": "WYSLIJ JPK_V7K 2026-08"},
        {"potwierdzenie": "wyslij jpk_v7k 2026-09"},
    ],
)
def test_wysylka_v7k_zle_potwierdzenie_to_400_bez_zadania(klient, konto, zegar, ustawienia, baza_ksiegowa, zle):
    """Nieodwracalna wysyłka JPK_V7K wymaga dokładnie frazy `WYSLIJ JPK_V7K 2026-09`. Pusta, fraza V7M,
    fraza innego okresu i fraza z innymi literami mają dać 400 przed kolejką. Bez tej kontroli zlecenie
    poszłoby do workera i wysłało deklarację."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    csrf = zaloguj(klient, zegar)
    dane = _dane(csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK_V7K {OKRES}", tryb="dane_autoryzujace", sha256=SKROT_PLIKU)
    assert klient.post("/vat-jpk/wyslij-v7k", data={**dane, **zle}).status_code == 400
    assert _zadania(baza_ksiegowa) == []


def test_strona_v7k_ma_podglad_upo_z_wysylki_i_z_pliku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Kwartalnik ma na stronie to samo co miesięcznik: podgląd UPO z wysyłki i wgranie UPO z pliku. Bez nich
    po wysyłce JPK_V7K nie ma na ekranie żadnego potwierdzenia złożenia. Usługa `podglad_upo_wysylki` czyta
    obie tabele wysyłek, więc link działa dla V7K bez zmian."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    zaloguj(klient, zegar)

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert strona.status_code == 200
    assert f'href="/vat-jpk/podglad?okres={OKRES}&amp;typ=upo"' in strona.text
    assert 'id="plik-podglad-upo"' in strona.text


def _formularze_generowania(html_strony: str, trasa: str) -> list[str]:
    return re.findall(rf'<form method="post" action="{re.escape(trasa)}".*?</form>', html_strony, re.S)


def test_jpk_v7m_ma_jeden_formularz_generowania_z_wyborem_zwrotu(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna
):
    """Na stronie jest jeden formularz „Wygeneruj JPK_V7M” i to on niesie wybór zwrotu nadwyżki, jak w oknie.
    Dawniej obok był drugi formularz z wyborem zwrotu, a główny przycisk wysyłał bez niego: zapisana
    deklaracja traciła `zwrot_termin` (ON CONFLICT w `jpk/v7m.py`), a plik szedł do urzędu bez zwrotu."""
    zaloguj(klient, zegar)

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    formularze = _formularze_generowania(strona.text, "/vat-jpk/podglad-v7m")
    assert len(formularze) == 1, len(formularze)
    assert 'name="zwrot_termin"' in formularze[0]
    assert 'name="uzasadnienie"' in formularze[0]


@pytest.mark.parametrize(("okres", "z_wyborem"), [("2026-08", False), ("2026-09", True)])
def test_jpk_v7k_zwrot_tylko_w_ostatnim_miesiacu_kwartalu_i_jeden_formularz(
    klient, konto, zegar, ustawienia, baza_ksiegowa, okres, z_wyborem
):
    """JPK_V7K: zwrot dotyczy deklaracji kwartalnej, czyli pliku za ostatni miesiąc kwartału (wrzesień).
    Za sierpień formularz nie pokazuje wyboru, a za wrzesień wybór jest w tym samym formularzu co przycisk."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    zaloguj(klient, zegar)

    strona = klient.get(f"/vat-jpk?okres={okres}")

    formularze = _formularze_generowania(strona.text, "/vat-jpk/podglad-v7k")
    assert len(formularze) == 1, len(formularze)
    assert ('name="zwrot_termin"' in formularze[0]) is z_wyborem


def test_odmowa_danych_okresu_to_komunikat_a_nie_500(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna, monkeypatch
):
    """Odmowa danych okresu (np. import usług sprzed migracji 0216 bez wybranego prawa do odliczenia) wraca na stronę
    jako komunikat z instrukcją naprawy. Dawniej odczyt nie był przechwycony: GET dawał 500, a nieudana generacja
    wołała ten sam odczyt drugi raz i komunikat z generacji ginął. Treść ma być na stronie dokładnie raz."""
    from eliczydlo.bledy import NieprawidloweDaneError

    komunikat = "Uzupełnij: rejestr-vat import-uslug-odliczenie za 2026-09."

    def odmowa(*_argumenty, **_slowa):
        raise NieprawidloweDaneError(komunikat, kod="rejestr_vat.test_odmowy")

    monkeypatch.setattr(polecenia, "pobierz_dane_okresu_jpk", odmowa)
    monkeypatch.setattr(polecenia, "generuj_jpk_v7m", odmowa)
    csrf = zaloguj(klient, zegar)

    strona = klient.get(f"/vat-jpk?okres={OKRES}")
    assert strona.status_code == 200
    assert strona.text.count(komunikat) == 1

    odp = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))
    assert odp.status_code == 409
    assert odp.text.count(komunikat) == 1


def test_zapisany_plik_pobiera_sie_z_trasy_i_jest_bajt_w_bajt_z_generacji(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna
):
    """Po odmowie generatora strona pokazuje link do zapisanego pliku. Link oddaje dokładnie ten plik, który wyszedł
    z generacji (ścieżka z wiersza `jpk_v7m_deklaracja`). Bez tej trasy użytkownik strony dostawał tylko ścieżkę
    na dysku serwera. Sprzedaż 1000,00 zł netto i 230,00 zł VAT w 2026-09, bez zakupów."""
    _zasiej_sprzedaz_23(baza_ksiegowa, 1, "2026-09-10", "1000.00", "230.00")
    csrf = zaloguj(klient, zegar)
    assert klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES)).status_code == 200
    sciezka = baza_ksiegowa.execute("SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (OKRES,)).fetchone()[0]

    odp = klient.get(f"/vat-jpk/pobierz?okres={OKRES}&rodzaj=JPK_V7M")

    assert odp.status_code == 200
    assert "Content-Disposition" in odp.headers
    assert odp.content == Path(sciezka).read_bytes()
    # Brak deklaracji V7K za ten okres: trasa odmawia komunikatem, nie plikiem.
    assert klient.get(f"/vat-jpk/pobierz?okres={OKRES}&rodzaj=JPK_V7K").status_code == 409


@pytest.mark.parametrize(("okres", "z_deklaracja", "pobranie"), [("2026-07", False, True), ("2026-09", True, False)])
def test_odmowa_z_innego_miesiaca_kwartalu_nie_blokuje_pliku_bez_deklaracji(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch, okres, z_deklaracja, pobranie
):
    """Kwartalnik ma WDT z odmową w sierpniu. Plik za lipiec (nie ostatni miesiąc kwartału) niesie tylko ewidencję
    lipca, więc odmowa sierpnia do niego nie należy i strona oddaje plik. Plik za wrzesień niesie deklarację całego
    kwartału, więc odmowa należy do tego pliku: generator odmawia przed zapisem, a strona pokazuje odmowę bez pobrania."""
    from types import SimpleNamespace

    from eliczydlo.bledy import VatJpkError
    from eliczydlo.jpk.dane import DaneKwartaluV7K
    from eliczydlo.klienci import polecenia as polecenia_klienta

    katalog = ustawienia.cfg.sciezka("biezace")
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / f"JPK_V7K_{okres}_test.xml"
    plik.write_bytes(b"<JPK_V7K/>")
    odmowa_sierpnia = "WDT z sierpnia 2026 bez stawki krajowej, poza JPK."

    def generuj(*_a, **_k):
        if not pobranie:
            # Generator odmawia przed zapisem, gdy odmowa należy do pliku (`uslugi.jpk._wymagaj_stawek_krajowych`).
            raise VatJpkError(
                f"Za {okres} nie można złożyć JPK: dostawy bez stawki krajowej albo z niepotwierdzoną stawką należą do "
                f"tego pliku. Nic nie zapisano. Uzupełnij:\n- {odmowa_sierpnia}",
                kod="jpk.brak_stawki_krajowej",
            )
        return SimpleNamespace(
            sciezka_xml=plik,
            dane=DaneKwartaluV7K(
                okres=okres,
                kwartal=3,
                z_deklaracja=z_deklaracja,
                miesiac=SimpleNamespace(odmowy_pozycji=(), uwagi_pozycji=()),
                kwartal_dane=SimpleNamespace(odmowy_pozycji=(odmowa_sierpnia,), uwagi_pozycji=()),
            ),
            ostrzezenie_po_deklaracji="",
            ostrzezenie_kasowe="",
        )

    monkeypatch.setattr(polecenia_klienta, "generuj_jpk_v7k", generuj)
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/vat-jpk/generuj-v7k", data=_dane(csrf, okres=okres))

    if pobranie:
        assert odp.status_code == 200
        assert "Content-Disposition" in odp.headers
        assert odp.content == b"<JPK_V7K/>"
    else:
        assert odp.status_code == 409
        assert "Content-Disposition" not in odp.headers
        assert odmowa_sierpnia in odp.text


@pokrywa_mutacje("dopytaj_status_jpk")
def test_dopytanie_statusu_v7m_zleca_zadanie_z_okresem_i_bramka_z_jpk(
    klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna
):
    """Przycisk „Dopytaj bramkę o status wysyłki” zleca `jpk_dopytaj_status` do kolejki workera z okresem
    i bramką z `[jpk]`. To ta sama usługa co `jpk dopytaj-status` i okno. Nic nie idzie do urzędu,
    więc bez potwierdzenia. Test zapisu pokrywa tę trasę w mapie pokrycia strony."""
    from eliczydlo.uslugi.jpk import srodowisko_wysylki_jpk

    csrf = zaloguj(klient, zegar)
    odp = klient.post("/vat-jpk/dopytaj-status", data={"csrf": csrf, "token_operacji": TOKEN, "okres": OKRES})

    assert odp.status_code == 200, odp.text[:300]
    (wiersz,) = _zadania(baza_ksiegowa)
    assert wiersz[0] == "jpk_dopytaj_status"
    assert json.loads(wiersz[1]) == {"okres": OKRES, "srodowisko": srodowisko_wysylki_jpk(ustawienia.cfg)}


@pokrywa_mutacje("dopytaj_status_jpk")
def test_dopytanie_statusu_v7k_ma_formularz_na_stronie_i_zleca_to_samo_zadanie(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Podatnik kwartalny ma przycisk dopytania na stronie, a nie tylko w CLI i oknie. Formularz celuje w swój
    kontener wysyłki (`#zadanie-wysylki-v7k`), a POST zleca to samo zadanie `jpk_dopytaj_status` co V7M."""
    from eliczydlo.uslugi.jpk import srodowisko_wysylki_jpk

    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    csrf = zaloguj(klient, zegar)

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert 'action="/vat-jpk/dopytaj-status"' in strona.text
    assert 'hx-target="#zadanie-wysylki-v7k"' in strona.text
    odp = klient.post("/vat-jpk/dopytaj-status", data={"csrf": csrf, "token_operacji": TOKEN, "okres": OKRES})
    assert odp.status_code == 200, odp.text[:300]
    (wiersz,) = _zadania(baza_ksiegowa)
    assert wiersz[0] == "jpk_dopytaj_status"
    assert json.loads(wiersz[1])["srodowisko"] == srodowisko_wysylki_jpk(ustawienia.cfg)


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dopytanie_na_stronie_tylko_dla_osoby_fizycznej(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Formularz dopytania stoi w bloku osoby fizycznej przy wysyłce. Spółka czynna nie wysyła z programu,
    więc nie ma czego dopytywać i formularza nie dostaje. Przycisk dla osoby fizycznej sprawdza test niżej.

    Scena nie zakłada profilu podatkowego JDG (`firma_czynna`): spółka ma tylko kartotekę statusu VAT spółki,
    a dwa statusy VAT naraz to odmowa (`podatki.status_vat`)."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    assert 'id="przycisk-dopytaj-status"' not in klient.get(f"/vat-jpk?okres={OKRES}").text

    kartoteka = klient.post(
        "/vat-jpk/spolka/ustal",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "obowiazuje_od": "2026-01-01",
            "status_vat": "czynny",
            "podstawa": "VAT-R przyjęty 20.02.2027",
            "czestotliwosc_jpk": "miesieczna",
            "metoda_kasowa": "nie",
        },
    )
    assert kartoteka.status_code == 200, kartoteka.text[:300]

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert 'id="wysylka-bez-danych-autoryzujacych"' in strona.text
    assert 'id="przycisk-dopytaj-status"' not in strona.text


def test_naglowek_sum_v7k_mowi_o_biezacej_ewidencji_a_nie_o_pliku():
    """Sumy pod nagłówkiem wysyłki V7K są z bieżącej ewidencji, nie z zapisanego pliku, więc nagłówek nie
    mówi o „tym pliku”. Szablon renderuje się sam, z samymi sumami, bez bazy."""
    html = SZABLONY.env.get_template("vat_jpk/_wysylka_v7k.html").render(
        csrf="token-csrf-sesji", srodowisko="test", sumy_v7k=[("P_38 (należny)", "0,00")]
    )

    assert "Deklaracja kwartalna według bieżącej ewidencji:" in html
    assert "w tym pliku" not in html


def test_dopytanie_na_stronie_dla_osoby_fizycznej(klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna):
    """Osoba fizyczna (JDG) wysyła z programu, więc przy wysyłce stoi formularz dopytania z przyciskiem, a bloku
    danych spółki bez autoryzacji nie ma."""
    zaloguj(klient, zegar)

    strona = klient.get(f"/vat-jpk?okres={OKRES}")

    assert strona.status_code == 200
    assert 'id="przycisk-dopytaj-status"' in strona.text
    assert 'id="wysylka-bez-danych-autoryzujacych"' not in strona.text


@pokrywa_mutacje("zamknij_probe_jpk")
def test_zamkniecie_na_stronie_przy_dwoch_probach_wymaga_rodzaju(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Za okres i bramkę wiszą próby V7M i V7K. Zamknięcie bez wskazanego rodzaju odmawia (409) i nic nie zamyka.
    Z polem `rodzaj` zamyka tylko próbę V7K. Ta sama usługa co `jpk zamknij-probe --rodzaj`. Bez profilu w kartotece:
    profil czynnego czytałby zapisany plik V7M, a test wstawia wiersze deklaracji bez plików."""
    from eliczydlo.uslugi.jpk import srodowisko_wysylki_jpk

    srodowisko = srodowisko_wysylki_jpk(ustawienia.cfg)
    baza_ksiegowa.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'v7m.xml', '0', '0', '0', '0', '0', '0')",
        (OKRES,),
    )
    baza_ksiegowa.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES (?, 1, 'v7k.xml')", (OKRES,)
    )
    baza_ksiegowa.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) VALUES (?, ?, 'dane_autoryzujace')",
        (OKRES, srodowisko),
    )
    baza_ksiegowa.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji) VALUES (?, ?, 'dane_autoryzujace')",
        (OKRES, srodowisko),
    )
    baza_ksiegowa.commit()
    csrf = zaloguj(klient, zegar)
    dane = {
        "csrf": csrf,
        "token_operacji": TOKEN,
        "okres": OKRES,
        "potwierdzenie": f"ZAMKNIJ PROBE JPK {OKRES}",
        "numer_referencyjny": "",
        "potwierdzam_odrzucenie": "tak",
    }

    bez_rodzaju = klient.post("/vat-jpk/zamknij-probe", data=dane)

    assert bez_rodzaju.status_code == 409
    assert "nierozstrzygnięte próby JPK_V7M i JPK_V7K" in bez_rodzaju.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM proba_wysylki_jpk WHERE zakonczono_ts IS NULL") == 1

    z_rodzajem = klient.post("/vat-jpk/zamknij-probe", data={**dane, "rodzaj": "JPK_V7K"})

    assert z_rodzajem.status_code == 200, z_rodzajem.text[:300]
    zamknieta = baza_ksiegowa.execute("SELECT wynik, zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk_v7k").fetchone()
    assert tuple(zamknieta) == ("odrzucone", 1)
    assert baza_ksiegowa.execute("SELECT zakonczono_ts FROM proba_wysylki_jpk").fetchone()[0] is None


@pokrywa_mutacje("ustaw_nadwyzke_otwarcia_jpk")
def test_nadwyzka_otwarcia_ze_strony_zapisuje_wiersz_i_dziennik_a_zla_kwota_odmawia(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Skutek w bazie: P_39 wpisany z deklaracji poza programem trafia do `jpk_nadwyzka_otwarcia` z kwotą zaokrągloną
    do grosza i zostawia wpis `jpk_nadwyzka_otwarcia_ustawiona` w dzienniku. Kwota, której nie da się odczytać, to
    odmowa (409): wiersz i dziennik bez zmian."""
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'jpk_nadwyzka_otwarcia_ustawiona'")

    odp = klient.post(
        "/vat-jpk/nadwyzka-otwarcia",
        data=_dane(csrf, okres=OKRES, kwota="1234,5"),
    )

    assert odp.status_code == 200, odp.text
    assert baza_ksiegowa.execute("SELECT okres, kwota FROM jpk_nadwyzka_otwarcia").fetchall() == [(OKRES, "1234.50")]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'jpk_nadwyzka_otwarcia_ustawiona'") == przed + 1

    odmowa = klient.post(
        "/vat-jpk/nadwyzka-otwarcia",
        data={"csrf": csrf, "token_operacji": TOKEN + "x", "okres": OKRES, "kwota": "dużo"},
    )

    assert odmowa.status_code == 409, odmowa.text
    assert baza_ksiegowa.execute("SELECT okres, kwota FROM jpk_nadwyzka_otwarcia").fetchall() == [(OKRES, "1234.50")]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'jpk_nadwyzka_otwarcia_ustawiona'") == przed + 1


def test_zakladki_miesiecy_po_post_prowadza_na_ekran_a_nie_na_post(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Po POST strona wraca pod adresem `/vat-jpk/nadwyzka-otwarcia`. Odsyłacz względny `?okres=` szedłby pod ten
    adres i dawał 405, więc zakładki miesięcy idą do `/vat-jpk?okres=`, jak na ekranie banku."""
    csrf = zaloguj(klient, zegar)
    odp = klient.post("/vat-jpk/nadwyzka-otwarcia", data=_dane(csrf, okres=OKRES, kwota="1234,5"))
    assert odp.status_code == 200, odp.text
    assert 'href="?okres=' not in odp.text
    assert f'href="/vat-jpk?okres={OKRES}"' in odp.text
    assert klient.get(f"/vat-jpk?okres={OKRES}").status_code == 200


@pokrywa_mutacje("generuj_jpk_st")
def test_st_luka_w_zamknietym_miesiacu_pokazuje_ostrzezenie_i_sciezke_zamiast_pobrania(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Laptop przyjęty 20.07.2026 (pierwsza rata planu za sierpień), remanent 2026 i zamknięty sierpień: odpisu za sierpień nie da się już
    zaksięgować, więc plik powstaje bez niego. Strona nie oddaje go pobraniem, tylko pokazuje ostrzeżenie z
    miesiącem, ścieżkę zapisu i odsyłacz do pobrania. Odpisy wrzesień–grudzień są zaksięgowane:
    4 x 150,00 zł = 600,00 zł. Przed poprawką
    strona oddawała ten plik jako załącznik, a ostrzeżenie z wyniku nie trafiało na ekran."""
    kpir_model.zapisz_remanent_poczatkowy(baza_ksiegowa, rok=ROK, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    srodek_id = _przyjmij_laptop(baza_ksiegowa)
    _dopisz_odpisy(baza_ksiegowa, srodek_id, {f"2026-{m:02d}": "150.00" for m in range(9, 13)})
    baza_ksiegowa.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-08')")
    baza_ksiegowa.commit()
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/vat-jpk/generuj-st", data=_dane(csrf, rok=str(ROK)))

    assert odp.status_code == 200
    assert "Content-Disposition" not in odp.headers
    assert "nie da się już zaksięgować" in odp.text
    assert "2026-08" in odp.text
    sciezka = ustawienia.cfg.sciezka("biezace") / str(ROK) / "jpk" / f"JPK_ST_{ROK}.xml"
    assert str(sciezka) in odp.text
    assert f'href="/vat-jpk/pobierz-st?rok={ROK}"' in odp.text
    assert sciezka.is_file()


@pokrywa_mutacje("generuj_jpk_st")
def test_pobranie_st_po_ostrzezeniu_oddaje_zapisany_plik_a_rok_bez_pliku_odmawia(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Po ostrzeżeniu o odpisie strona podaje odsyłacz `/vat-jpk/pobierz-st?rok=`. Odsyłacz oddaje bajt w bajt plik
    zapisany przez generację. Ścieżkę bierze usługa z roku, nie z zapytania, a rok bez zapisanego pliku odmawia (409).
    Ręcznie: odpisy od września do grudnia po 150,00 zł, wszystkie zaksięgowane; sierpień zamknięty, więc odpisu za
    sierpień nie ma."""
    kpir_model.zapisz_remanent_poczatkowy(baza_ksiegowa, rok=ROK, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    srodek_id = _przyjmij_laptop(baza_ksiegowa)
    _dopisz_odpisy(baza_ksiegowa, srodek_id, {f"2026-{m:02d}": "150.00" for m in range(9, 13)})
    baza_ksiegowa.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-08')")
    baza_ksiegowa.commit()
    csrf = zaloguj(klient, zegar)
    assert klient.post("/vat-jpk/generuj-st", data=_dane(csrf, rok=str(ROK))).status_code == 200
    sciezka = ustawienia.cfg.sciezka("biezace") / str(ROK) / "jpk" / f"JPK_ST_{ROK}.xml"

    odp = klient.get(f"/vat-jpk/pobierz-st?rok={ROK}")

    assert odp.status_code == 200
    assert "Content-Disposition" in odp.headers
    assert odp.content == sciezka.read_bytes()
    assert klient.get(f"/vat-jpk/pobierz-st?rok={ROK - 1}").status_code == 409


def test_ostrzezenie_po_deklaracji_pokazuje_strone_ze_sciezka_zamiast_pobrania(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    """Plik za październik został zapisany, a deklaracja za grudzień wymaga korekty (ostrzeżenie po deklaracji).
    Strona pokazuje ścieżkę zapisu, ostrzeżenie i link do pliku, zamiast oddawać plik jako załącznik. Przed poprawką
    ostrzeżenie z wyniku nie trafiało na stronę w ogóle (tylko do CLI i okna), a plik szedł pobraniem."""
    from types import SimpleNamespace

    from eliczydlo.jpk.dane import DaneKwartaluV7K
    from eliczydlo.klienci import polecenia as polecenia_klienta

    katalog = ustawienia.cfg.sciezka("biezace")
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / "JPK_V7K_2026-10_test.xml"
    plik.write_bytes(b"<JPK_V7K/>")
    uwaga = "UWAGA: deklaracja kwartalna za 2026-12 została już złożona z innymi kwotami."
    monkeypatch.setattr(
        polecenia_klienta,
        "generuj_jpk_v7k",
        lambda *_a, **_k: SimpleNamespace(
            sciezka_xml=plik,
            dane=DaneKwartaluV7K(
                okres="2026-10",
                kwartal=4,
                z_deklaracja=False,
                miesiac=SimpleNamespace(odmowy_pozycji=(), uwagi_pozycji=()),
                kwartal_dane=SimpleNamespace(odmowy_pozycji=(), uwagi_pozycji=()),
            ),
            ostrzezenie=uwaga,
            ostrzezenie_po_deklaracji=uwaga,
            ostrzezenie_kasowe="",
        ),
    )
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/vat-jpk/generuj-v7k", data=_dane(csrf, okres="2026-10"))

    assert odp.status_code == 200
    assert "Content-Disposition" not in odp.headers
    assert uwaga in odp.text
    assert str(plik) in odp.text
    assert 'href="/vat-jpk/pobierz?okres=2026-10&amp;rodzaj=JPK_V7K"' in odp.text


def test_strona_v7k_pokazuje_numer_wnt_bez_daty_zaplaty_na_metodzie_kasowej(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Kwartalnik: WNT z 10.09.2026 zapisany bez daty, gdy metoda kasowa była wyłączona, a potem ją włączono. Strona
    POST-a JPK_V7K za wrzesień pokazuje numer dokumentu w ostrzeżeniu zamiast pobrania. Ręcznie: 1 000,00 zł netto, VAT 230,00 zł."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    rv_nabycie.zapisz_wnt(
        baza_ksiegowa,
        dowod="DE-FV/2026/9",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2026, 9, 10),
        data_wystawienia=date(2026, 9, 10),
        waluta="PLN",
        kwota=Decimal("1000"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        srodek_trwaly=False,
    )
    (profil_id,) = baza_ksiegowa.execute("SELECT id FROM profil_podatkowy ORDER BY id").fetchone()
    podatki_profil.ustaw_metode_kasowa(baza_ksiegowa, profil_id=profil_id, metoda_kasowa=True)
    baza_ksiegowa.commit()
    csrf = zaloguj(klient, zegar)

    odp = klient.post("/vat-jpk/generuj-v7k", data=_dane(csrf, okres=OKRES))

    assert odp.status_code == 200, odp.text[:300]
    assert "Content-Disposition" not in odp.headers
    assert "DE-FV/2026/9 (nabycie) od Muster GmbH" in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_spolka_po_ustaleniu_kartoteki_dostaje_jpk_v7m(
    klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie, forma_prawna
):
    """Kartoteka statusu VAT spółki z odpowiedzią o częstotliwość i metodę (zapisana formularzem, jak
    robi to właściciel) wystarcza bramie JPK_V7M: plik powstaje bez wpisu wprost do bazy."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    kartoteka = klient.post(
        "/vat-jpk/spolka/ustal",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "obowiazuje_od": "2026-01-01",
            "status_vat": "czynny",
            "podstawa": "VAT-R przyjęty 20.02.2027",
            "czestotliwosc_jpk": "miesieczna",
            "metoda_kasowa": "nie",
        },
    )
    assert kartoteka.status_code == 200, kartoteka.text[:300]

    odp = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))

    assert odp.status_code == 200, odp.text[:300]
    assert odp.headers["content-disposition"].startswith("attachment")
    sciezka = baza_ksiegowa.execute(
        "SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (OKRES,)
    ).fetchone()
    assert sciezka is not None and Path(sciezka[0]).is_file()


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_spolka_bez_odpowiedzi_o_metode_odmawia_i_wskazuje_kartoteke_spolki(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Kartoteka spółki bez odpowiedzi o metodę kasową: generacja V7M odmawia, a komunikat mówi,
    gdzie ją uzupełnić: kartoteka statusu VAT spółki, nie ekran „Profile podatkowe”, którego spółka nie ma."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    # Odpowiedź o metodę jest wymagana tylko przy kwartalnym JPK (art. 99 ust. 2 ustawy o VAT), więc
    # brak odpowiedzi odmawia dopiero przy kwartalnej częstotliwości. Przy miesięcznej V7M powstaje bez niej.
    baza_ksiegowa.execute(
        "INSERT INTO profil_vat_spolki (obowiazuje_od, obowiazuje_do, status_vat, podstawa, czestotliwosc_jpk, metoda_kasowa) "
        "VALUES ('2026-01-01', NULL, 'czynny', 'zgłoszenie VAT-R', 'kwartalna', NULL)"
    )
    baza_ksiegowa.commit()

    odp = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))

    assert odp.status_code == 409, odp.text[:300]
    assert "kartoteka statusu VAT spółki" in odp.text
    assert "Profile podatkowe" not in odp.text
    assert _zadania(baza_ksiegowa) == []


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_spolki_bez_metody_nieznanej_wskazuje_kartoteke_spolki(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Wiersz spółki bez częstotliwości JPK (metoda nieznana): strona mówi, gdzie ją uzupełnić, czyli ekran „VAT i JPK”
    i `vat-spolki popraw`. Słowo „Profile podatkowe” zostaje tylko dla JDG, bo spółka profilu nie ma."""
    zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    baza_ksiegowa.execute(
        "INSERT INTO profil_vat_spolki (obowiazuje_od, obowiazuje_do, status_vat, podstawa) "
        "VALUES ('2026-01-01', NULL, 'czynny', 'zgłoszenie VAT-R')"
    )
    baza_ksiegowa.commit()

    tekst = html.unescape(klient.get(f"/vat-jpk?okres={OKRES}").text)

    assert "metoda rozliczenia VAT nieznana" in tekst
    assert "vat-spolki popraw" in tekst
    assert "VAT i JPK" in tekst
    assert "Profile podatkowe" not in tekst


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_jdg_bez_metody_nieznanej_wskazuje_profil_podatkowy(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """JDG z profilem czynnym dopiero od 15 września: za wrzesień metoda jest nieznana, bo 1-14 września nie ma
    profilu. Strona wskazuje profil podatkowy, nie kartotekę spółki. Bez żadnego profilu status bierze się
    z configu, a tam firma jest niezarejestrowana, więc strona mówi „VAT nie dotyczy”, a nie „metoda nieznana”."""
    zaloguj(klient, zegar)
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 9, 15),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    _nadwyzka_zero(baza_ksiegowa, ustawienia)

    tekst = html.unescape(klient.get(f"/vat-jpk?okres={OKRES}").text)

    assert "metoda rozliczenia VAT nieznana" in tekst
    assert "Profile podatkowe" in tekst
    assert "vat-spolki popraw" not in tekst


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_spolka_stary_wiersz_bez_odpowiedzi_daje_sie_poprawic_na_stronie(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Wiersz sprzed migracji 0480 (NULL w nowych polach) odmawia, a `popraw` z formularza go uzupełnia."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    baza_ksiegowa.execute(
        "INSERT INTO profil_vat_spolki (obowiazuje_od, obowiazuje_do, status_vat, podstawa) "
        "VALUES ('2026-01-01', NULL, 'czynny', 'zgłoszenie VAT-R')"
    )
    baza_ksiegowa.commit()

    odmowa = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))
    assert odmowa.status_code == 409, odmowa.text[:300]

    poprawka = klient.post(
        "/vat-jpk/spolka/popraw",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "obowiazuje_od": "2026-01-01",
            "status_vat": "czynny",
            "podstawa": "zgłoszenie VAT-R",
            "czestotliwosc_jpk": "miesieczna",
            "metoda_kasowa": "nie",
            "powod": "uzupełnienie odpowiedzi sprzed migracji 0480",
            "nowy_od": "",
        },
    )
    assert poprawka.status_code == 200, poprawka.text[:300]
    assert baza_ksiegowa.execute(
        "SELECT czestotliwosc_jpk, metoda_kasowa FROM profil_vat_spolki"
    ).fetchall() == [("miesieczna", 0)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_spolka_kwartalna_dostaje_v7k_a_nie_v7m(
    klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie, forma_prawna
):
    """Kartoteka spółki z kwartalną częstotliwością: V7K przechodzi bramę, a V7M odmawia z wskazaniem tego toru."""
    csrf = zaloguj(klient, zegar)
    _nadwyzka_zero(baza_ksiegowa, ustawienia)
    kartoteka = klient.post(
        "/vat-jpk/spolka/ustal",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "obowiazuje_od": "2026-01-01",
            "status_vat": "czynny",
            "podstawa": "VAT-R przyjęty 20.02.2027",
            "czestotliwosc_jpk": "kwartalna",
            "metoda_kasowa": "nie",
        },
    )
    assert kartoteka.status_code == 200, kartoteka.text[:300]

    v7m = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))
    v7k = klient.post("/vat-jpk/generuj-v7k", data=_dane(csrf, okres=OKRES))

    assert v7m.status_code == 409, v7m.text[:300]
    assert "kwartalna" in v7m.text
    assert v7k.status_code == 200, v7k.text[:300]
    assert v7k.headers["content-disposition"].startswith("attachment")

@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
@pokrywa_mutacje("potwierdz_kurs_malego_podatnika")
def test_kurs_malego_podatnika_zleca_kolejke_a_worker_zapisuje_kurs(forma_prawna, 
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Strona nie ma sieci: POST zleca zadanie `maly_podatnik_kurs`, a kurs zapisuje worker tą samą
    funkcją co CLI. Dowodem jest wiersz kursu i wpis dziennika po obsłudze kolejki, nie odpowiedź HTTP."""
    from decimal import Decimal

    from eliczydlo.kursy import nbp
    from eliczydlo.kursy.nbp import WynikKursu
    from eliczydlo.podatki.maly_podatnik import OPERACJA_KURS_MALEGO
    from eliczydlo.worker import petla

    def kurs_dnia(waluta, dzien, client=None):
        return WynikKursu(
            waluta="EUR",
            na_dzien=dzien,
            kurs=Decimal("4.3770"),
            tabela="193/A/NBP/2026",
            data_publikacji=dzien,
        )

    monkeypatch.setattr(nbp, "kurs_dnia", kurs_dnia)
    przed = liczba_dziennika(ustawienia, OPERACJA_KURS_MALEGO)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN_EKRANU + "k", "rok": "2027"}

    odp = klient.post("/vat-jpk/kurs", data=dane)

    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, parametry FROM kolejka_zadan")
    assert [(rodzaj, json.loads(parametry)) for rodzaj, parametry in zadania] == [
        ("maly_podatnik_kurs", {"rok": 2027})
    ]
    assert wiersze(ustawienia, "SELECT rok FROM maly_podatnik_kurs WHERE rok = 2027") == []

    # Ten sam token drugi raz to to samo zadanie, bez drugiego wiersza.
    assert klient.post("/vat-jpk/kurs", data=dane).status_code == 200
    assert len(wiersze(ustawienia, "SELECT id FROM kolejka_zadan")) == 1

    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa) is not None
    assert wiersze(ustawienia, "SELECT stan FROM kolejka_zadan") == [("zakonczone",)]
    assert wiersze(ustawienia, "SELECT kurs, tabela FROM maly_podatnik_kurs WHERE rok = 2027") == [
        ("4.3770", "193/A/NBP/2026")
    ]
    assert liczba_dziennika(ustawienia, OPERACJA_KURS_MALEGO) == przed + 1


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
@pokrywa_mutacje("potwierdz_zerowa_sprzedaz_vat")
def test_zerowa_sprzedaz_ze_strony_zapisuje_potwierdzenie_i_dziennik(forma_prawna, klient, konto, csrf_sesji, ustawienia):
    """Przycisk na stronie zapisuje zerową sprzedaż za rok bez sieci. Dowodem są wiersz i wpis dziennika."""
    przed = liczba_dziennika(ustawienia, "zerowa_sprzedaz_vat_potwierdzona")
    odp = klient.post(
        "/vat-jpk/zerowa-sprzedaz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_EKRANU + "z", "rok": "2026"},
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT rok FROM zerowa_sprzedaz_vat") == [(2026,)]
    assert liczba_dziennika(ustawienia, "zerowa_sprzedaz_vat_potwierdzona") == przed + 1


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
@pokrywa_mutacje("potwierdz_zerowa_sprzedaz_vat")
def test_zerowa_sprzedaz_z_wpisem_sprzedazy_odmawia_bez_zapisu(forma_prawna, 
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Raport kasy za 2026 r. (brutto 1230,00 zł) to wpis sprzedaży, więc zero za ten rok nie zostaje potwierdzone."""
    baza_ksiegowa.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2026-05', 'RO/2026/0001', '2026-05-31', '23', '1230.00', '1000.00', "
        "'230.00', '1000.00', '230.00')"
    )
    baza_ksiegowa.commit()
    odp = klient.post(
        "/vat-jpk/zerowa-sprzedaz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_EKRANU + "o", "rok": "2026"},
    )
    assert "komunikat-blad" in odp.text
    assert "wpisy sprzedaży" in odp.text
    assert wiersze(ustawienia, "SELECT rok FROM zerowa_sprzedaz_vat") == []


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
@pokrywa_mutacje("cofnij_zerowa_sprzedaz_vat")
def test_cofnij_zerowa_sprzedaz_ze_strony_usuwa_wiersz_i_zostawia_wpis(forma_prawna, klient, konto, csrf_sesji, ustawienia):
    klient.post(
        "/vat-jpk/zerowa-sprzedaz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_EKRANU + "z", "rok": "2026"},
    )
    przed = liczba_dziennika(ustawienia, "zerowa_sprzedaz_vat_cofnieta")
    odp = klient.post(
        "/vat-jpk/zerowa-sprzedaz/cofnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_EKRANU + "c", "rok": "2026"},
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT rok FROM zerowa_sprzedaz_vat") == []
    assert liczba_dziennika(ustawienia, "zerowa_sprzedaz_vat_cofnieta") == przed + 1


def test_kurs_z_nieczytelnym_rokiem_to_400_i_nic_nie_jest_zlecane(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        "/vat-jpk/kurs",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_EKRANU + "x", "rok": "dwa tysiące"},
    )
    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT id FROM kolejka_zadan") == []


@pokrywa_mutacje("potwierdz_kurs_malego_podatnika")
def test_zakonczony_kurs_na_stronie_vat_odnawia_token_formularza(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Kurs 2027 zlecony z formularza, worker zapisuje 4,3770. Odpytanie `/zadania/{token}?odnow=tok-wynik-kurs` po
    zakończeniu niesie nowy token w polu `tok-wynik-kurs` (hx-swap-oob), więc kolejne pobranie to nowe zadanie.
    Przed poprawką odpowiedź nie niosła tego tokenu: formularz został z tym samym i wracał na 409."""
    from decimal import Decimal

    from eliczydlo.kursy import nbp
    from eliczydlo.kursy.nbp import WynikKursu
    from eliczydlo.worker import petla

    def kurs_dnia(waluta, dzien, client=None):
        return WynikKursu(
            waluta="EUR",
            na_dzien=dzien,
            kurs=Decimal("4.3770"),
            tabela="193/A/NBP/2026",
            data_publikacji=dzien,
        )

    monkeypatch.setattr(nbp, "kurs_dnia", kurs_dnia)
    token = TOKEN_EKRANU + "k-odnow"
    odp = klient.post("/vat-jpk/kurs", data={"csrf": csrf_sesji, "token_operacji": token, "rok": "2027"})
    assert odp.status_code == 200, odp.text
    assert f"/zadania/{token}?odnow=tok-wynik-kurs" in odp.text
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa) is not None

    stan = klient.get(f"/zadania/{token}", params={"odnow": "tok-wynik-kurs"})

    assert stan.status_code == 200, stan.text
    nowy = re.search(r'id="tok-wynik-kurs" name="token_operacji" value="([^"]+)" hx-swap-oob', stan.text)
    assert nowy is not None and nowy.group(1) != token


def test_konflikt_tokenu_kursu_daje_nowy_token_i_poprawione_wyslanie_zleca(klient, konto, csrf_sesji, ustawienia):
    """Ten sam token z innym rokiem to konflikt kolejki (409). Odpowiedź niesie nowy token (hx-swap-oob), więc
    poprawione wysłanie zleca drugie zadanie. Przed poprawką formularz został z tym samym tokenem i każde
    kolejne wysłanie wracało ten sam konflikt."""
    token = TOKEN_EKRANU + "k"
    odp = klient.post("/vat-jpk/kurs", data={"csrf": csrf_sesji, "token_operacji": token, "rok": "2027"})
    assert odp.status_code == 200
    odp = klient.post("/vat-jpk/kurs", data={"csrf": csrf_sesji, "token_operacji": token, "rok": "2026"})
    assert odp.status_code == 409
    nowy = re.search(r'id="tok-wynik-kurs" name="token_operacji" value="([^"]+)" hx-swap-oob', odp.text)
    assert nowy is not None and nowy.group(1) != token

    odp = klient.post(
        "/vat-jpk/kurs", data={"csrf": csrf_sesji, "token_operacji": nowy.group(1), "rok": "2026"}
    )
    assert odp.status_code == 200
    assert [json.loads(p) for (p,) in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan ORDER BY id")] == [
        {"rok": 2027}, {"rok": 2026},
    ]


def test_strona_vat_i_jpk_ma_cele_odczytu_kursu_i_formularze_zerowej(klient, konto, csrf_sesji):
    """Kurs euro i zerowa sprzedaż są na stronie VAT i JPK: formularze wołają trasy, a odczyt kursu ma cel odmowy."""
    tekst = klient.get("/vat-jpk").text

    assert 'id="wynik-kurs-odczyt" aria-live="polite"' in tekst
    assert "/vat-jpk/zerowa-sprzedaz" in tekst
    assert '/vat-jpk/kurs"' in tekst
    # Zerowa sprzedaż dotyczy roku poprzedniego, tak jak okno. Rok kursu to rok podatkowy strony.
    rok_kursu = re.search(r'id="kurs-rok" name="rok" value="(\d{4})"', tekst)
    rok_zerowej = re.search(r'id="zerowa-rok" name="rok" value="(\d{4})"', tekst)
    rok_cofniecia = re.search(r'id="zerowa-cofnij-rok" name="rok" value="(\d{4})"', tekst)
    assert rok_kursu and rok_zerowej and rok_cofniecia
    assert int(rok_zerowej.group(1)) == int(rok_kursu.group(1)) - 1
    assert int(rok_cofniecia.group(1)) == int(rok_kursu.group(1)) - 1
