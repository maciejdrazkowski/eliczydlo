"""Kreator wystawienia faktury sprzedaży na stronie: formularz z
jawnym wznowieniem szkicu, podsumowanie z adaptera (sumy, P_18A, art. 9a)
i wysłanie WYŁĄCZNIE przez kolejkę workera, z pisemnym potwierdzeniem.

Dowodem jest wiersz w `kolejka_zadan` z parametrami z formularza i
ze środowiskiem z SESJI (nie z formularza), a dowodem całej drogi —
worker wołający `wystaw_fakture` z `zbuduj_dane` zbudowanym z napisów
formularza (DaneFaktury ma pola z formularza). Samo wystawienie z XML-em,
wierszem i wpisem KPiR dowodzi `tests/test_polecenia_faktura_z_formularza.py`,
a wysyłkę na KSeF-test `test_web_ksef_test.py` (marker `ksef_test`,
uruchamiany na serwerze).

MUTACJA-DOWOD: w `trasy/faktury_sprzedaz.py::kreator_wystaw`
wiersz `"srodowisko": srodowisko` zamieniony na stałą `"prod"` →
czerwony `test_srodowisko_idzie_z_sesji_a_nie_z_formularza`; usunięcie
wiersza `sprawdz_potwierdzenie` → czerwony
`test_wysylka_wymaga_pisemnego_potwierdzenia_srodowiska_i_nip`; po
cofnięciu zielono.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import podsumuj_pozycje
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.klienci import formularze_faktury, polecenia
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.oss.model import OssPozycja
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.web.formaty import kwota
from eliczydlo.worker import petla
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy, oznacz_profil_vat, wstaw_rachunek_wlasny_domyslny
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy
from tests.web import dane_testowe
from tests.web.dane_faktur import TOKEN, liczba, wiersze
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tekst_widoczny

DWA_TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
JDG = pytest.mark.parametrize("forma_prawna", ["jdg"])
SPOLKA = pytest.mark.parametrize("forma_prawna", ["sp_zoo"])

NIP = "1111111111"


def _formularz(csrf: str, **zmiany) -> dict:
    """Dane formularza kreatora (słownik; listy dla pól `poz_*`)."""
    dane = {
        "csrf": csrf,
        "tryb": "online",
        "rok": "2026",
        "nabywca_nip": NIP,
        "termin": "2026-10-15",
        "nabywca_nazwa": "Gmina Testowa",
        "nabywca_adres_l1": "ul. Urzędowa 5",
        "nabywca_adres_l2": "00-002 Testowo",
        "miejsce_wystawienia": "Warszawa",
        "data_wystawienia": "2026-10-01",
        "data_sprzedazy": "2026-10-01",
        "tryb_vat": "zwolniony_113",
        "usluga_budowlana": "nie",
        "sprzedawca_adres_l1": "ul. Testowa 1",
        "sprzedawca_adres_l2": "00-001 Warszawa",
        "waluta": "PLN",
        "nabywca_kod_kraju": "PL",
        "nabywca_rodzaj_id": "nip",
        "kurs_vat": "",
        "tabela_vat": "",
        "data_publikacji_vat": "",
        "kurs_pit": "",
        "tabela_pit": "",
        "data_publikacji_pit": "",
        "poz_nazwa": ["Usługa testowa", ""],
        "poz_ilosc": ["2", "1"],
        "poz_jm": ["szt", "szt"],
        "poz_cena_netto": ["500,00", ""],
        "poz_stawka_vat": ["zw", "zw"],
        "poz_zalacznik_15": ["nie", "nie"],
        "jst": "nie",
        "gv": "nie",
    }
    dane.update(zmiany)
    return dane


def _srodowisko_na_stronie(html: str) -> str:
    return re.search(r"WYSLIJ (TEST|PROD) \d+", html).group(1)  # type: ignore[union-attr]


# --- formularz ----------------------------------------------------------


@DWA_TORY
def test_formularz_ma_wartosci_startowe_okna_a_termin_zalezy_od_toru(klient, csrf_sesji, forma_prawna):
    odp = klient.get("/faktury-sprzedaz/nowa?rok=2026")
    assert odp.status_code == 200, odp.text
    html = odp.text
    assert 'name="data_wystawienia" value="2026-10-01"' in html  # dziś wg zegara strony
    # jeden pusty wiersz na start, kolejne dokłada „Dodaj pozycję” (zamiast 5 pustych)
    assert html.count('name="poz_nazwa"') == 1
    assert "Dodaj pozycję" in html
    if forma_prawna == "jdg":
        assert 'name="termin" value="2026-10-01"' in html and "wymagany" not in html
    else:
        assert 'name="termin" value=""' in html and "wymagany: dekret" in html
    assert "baner-wznowienia" not in html


@DWA_TORY
def test_formularz_jawnie_wznawia_przerwany_szkic_trescia_z_bazy(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    # Pola nagłówka niedomyślne jak w teście okna: data sprzedaży, EUR, kraj DE, rodzaj vat_ue, usługa
    # budowlana, FP, pośrednik WDT (pozycja 0 WDT, bo okno i strona wypełniają pośrednika tylko przy WDT).
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET data_sprzedazy = '2026-08-18', waluta = 'EUR', nabywca_kod_kraju = 'DE', "
        "nabywca_rodzaj_id = 'vat_ue', usluga_budowlana = 1, vat_ue_posrednik = 1, faktura_do_paragonu = 1 "
        "WHERE status = 'robocza'"
    )
    baza_ksiegowa.execute(
        "UPDATE pozycja_faktury_sprzedazy SET stawka_vat = '0 WDT' WHERE faktura_id IN "
        "(SELECT id FROM faktura_sprzedazy WHERE status = 'robocza')"
    )
    baza_ksiegowa.commit()
    szkic = polecenia.pobierz_szkic_do_wznowienia(
        ustawienia.cfg, baza_ksiegowa, 2026, kontekst=kontekst_testowy()
    )
    assert szkic is not None

    html = klient.get("/faktury-sprzedaz/nowa?rok=2026").text

    assert f"WZNOWIENIE: istnieje przerwana faktura {szkic.numer}" in tekst_widoczny(html)
    assert f'value="{szkic.nabywca_nip}"' in html and "Gmina Testowa" in html
    assert "Laptop" in html
    # znacznik załącznika 15 z szkicu jest odtworzony, nie domyślny
    assert re.search(r'name="zal15_[^"]+" value="tak" checked', html) #: przełącznik zamiast <select>
    # pola nagłówka wracają ze szkicu z wartościami innymi niż domyślne
    assert 'name="data_sprzedazy" value="2026-08-18"' in html
    assert 'name="waluta" maxlength="3" value="EUR"' in html
    assert 'name="nabywca_kod_kraju" maxlength="2" value="DE"' in html
    assert re.search(r'name="nabywca_rodzaj_id" value="vat_ue" checked', html)
    assert re.search(r'name="usluga_budowlana" value="tak" checked', html)
    assert re.search(r'name="faktura_do_paragonu" value="tak" checked', html)
    assert re.search(r'name="vat_ue_posrednik">\s*<option value="">\(wybierz\)</option>\s*<option value="tak" selected>', html)


@DWA_TORY
def test_wznowienie_wstawia_date_wystawienia_ze_szkicu_a_nie_dzis(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """C228#4: szkic niesie datę wystawienia. Formularz wznowienia ma ją wstawić, a nie dzisiejszą datę zegara
    strony (2026-10-01). Asercja na różność z dzisiejszą sprawia, że test jest czerwony bez poprawki."""
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    szkic = polecenia.pobierz_szkic_do_wznowienia(
        ustawienia.cfg, baza_ksiegowa, 2026, kontekst=kontekst_testowy()
    )
    assert szkic is not None and szkic.data_wystawienia is not None
    assert szkic.data_wystawienia != "2026-10-01"

    html = klient.get("/faktury-sprzedaz/nowa?rok=2026").text

    assert f'name="data_wystawienia" value="{szkic.data_wystawienia}"' in html


@DWA_TORY
def test_wznowiony_szkic_offline_otwiera_kreator_z_trybem_offline24(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Szkic przerwanej faktury offline24 wraca w kreatorze z zaznaczonym trybem offline. Zaznaczone „online” przy
    wznowieniu oznaczałoby, że „Dalej” i potwierdzenie wysyłają fakturę do KSeF zamiast trybem offline, a tego nie da
    się cofnąć. Bez poprawki wznowienie zawsze zaznaczało „online”."""
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE faktura_sprzedazy SET tryb_wystawienia = 'offline' WHERE status = 'robocza'")
    baza_ksiegowa.commit()

    html = klient.get("/faktury-sprzedaz/nowa?rok=2026").text

    assert re.search(r'name="tryb" value="offline" checked', html)
    assert not re.search(r'name="tryb" value="online" checked', html)


# --- podsumowanie -------------------------------------------------------


@DWA_TORY
def test_podsumowanie_pokazuje_sumy_z_modelu_faktury_i_nie_zostawia_sladu(
    klient, csrf_sesji, ustawienia, forma_prawna
):
    oczekiwane = podsumuj_pozycje(
        formularze_faktury.pozycje_z_wierszy(
            [formularze_faktury.WierszPozycji("Usługa testowa", "2", "szt", "500,00", "zw", False)]
        ),
        date(2026, 8, 25),
        nabywca_podatnik=True,
    )
    odp = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji))

    assert odp.status_code == 200, odp.text
    tekst = tekst_widoczny(odp.text)
    assert "1\u202f000,00" in tekst  # separator tysięcy strony (web.formaty.kwota)
    assert oczekiwane.mpp_obowiazkowy_opis in tekst
    assert re.search(r"WYSLIJ (TEST|PROD) 1111111111", odp.text)
    assert "ostrzezenie-9a" not in odp.text
    # żadnej rezerwacji numeru ani zlecenia
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@DWA_TORY
def test_przelaczniki_wierszy_skladaja_sie_w_listy_przez_poz_id(klient, csrf_sesji, forma_prawna):
    """ stawka VAT i „Zał. 15” to radio z nazwami per wiersz
    (`stawka_<id>`, `zal15_<id>`); zależność składa je w listy w kolejności
    `poz_id`, więc sumy równają się sumom z listowego żądania."""
    oczekiwane = podsumuj_pozycje(
        formularze_faktury.pozycje_z_wierszy(
            [formularze_faktury.WierszPozycji("Usługa testowa", "2", "szt", "500,00", "23", True)]
        ),
        date(2026, 8, 25),
        nabywca_podatnik=True,
    )
    dane = _formularz(csrf_sesji)
    for klucz in ("poz_stawka_vat", "poz_zalacznik_15"):
        del dane[klucz]
    dane.update(tryb_vat="vat", poz_id=["a", "b"], stawka_a="23", zal15_a="tak", stawka_b="zw", zal15_b="nie")

    odp = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=dane)

    assert odp.status_code == 200, odp.text
    assert kwota(oczekiwane.brutto) in tekst_widoczny(odp.text)
    assert 'name="poz_stawka_vat" value="23"' in odp.text and 'name="poz_zalacznik_15" value="tak"' in odp.text


@DWA_TORY
def test_brak_zal15_wiersza_przy_poz_id_to_400_a_nie_domyslne_nie(klient, csrf_sesji, forma_prawna):
    """Zwinięty (pominięty) przełącznik „Zał. 15” nie może po cichu stać się
    „nie”: brak pola to 400, jak przy listowym żądaniu."""
    dane = _formularz(csrf_sesji)
    for klucz in ("poz_stawka_vat", "poz_zalacznik_15"):
        del dane[klucz]
    dane.update(tryb_vat="vat", poz_id=["a", "b"], stawka_a="23", zal15_a="tak", stawka_b="zw")  # bez zal15_b

    odp = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=dane)

    assert odp.status_code == 400
    assert "załącznik 15" in odp.text


def test_kreator_opisuje_prace_w_tle_zamiast_nazwy_procesu():
    """Dwa zdania pomocnicze kreatora mówią, że sprawdzenie NIP i pobranie kursu idą w tle. Słowo
    „worker”, czyli nazwa procesu, nie pojawia się w tekście dla właściciela."""
    from pathlib import Path

    import eliczydlo.web as pakiet_web

    kreator = (Path(pakiet_web.__file__).parent / "szablony" / "faktury" / "kreator.html").read_text(
        encoding="utf-8"
    )
    assert "worker" not in kreator
    assert "Sprawdzenie wykonuje się w tle; nie blokuje wystawienia faktury" in kreator
    assert "Pobranie wykonuje się w tle, bo strona nie ma łączności z NBP." in kreator


#: Szablony strony, w których tekst dla właściciela nie nazywa procesu „worker”. Komentarze Jinja zostają w plikach,
#: więc test zdejmuje je przed szukaniem.
@pytest.mark.parametrize(
    "szablon",
    [
        "faktury/kreator.html",
        "faktury/kreator_podsumowanie.html",
        "faktury/zakup.html",
        "faktury/zakup_szczegoly.html",
        "faktury/proby.html",
        "faktury/plany.html",
        "faktury/sprzedaz_szczegoly.html",
        "kontrahenci/lista.html",
        "vat_jpk/_wysylka.html",
        "vat_jpk/_wysylka_v7k.html",
        "centrum/backup.html",
        "zamkniecia/strona.html",
        "podsumowanie_miesiaca/podsumowanie.html",
    ],
)
def test_szablony_nie_nazywaja_procesu_worker_w_tekscie(szablon):
    import re
    from pathlib import Path

    import eliczydlo.web as pakiet_web

    tekst = (Path(pakiet_web.__file__).parent / "szablony" / szablon).read_text(encoding="utf-8")
    bez_komentarzy = re.sub(r"\{#.*?#\}", "", tekst, flags=re.DOTALL)
    assert "worker" not in bez_komentarzy.lower(), szablon


@DWA_TORY
def test_kurs_nbp_przyciski_odswiezaja_token_po_odpowiedzi(klient, csrf_sesji, forma_prawna):
    """Oba przyciski kursu NBP idą z jednym polem `token_kurs_nbp`. Po odpowiedzi ui.js daje nowy token
    (`data-nowy-token-kurs`), bo kolejka odmawia tego samego tokenu przy innych danych (409). Bez tego drugie
    pobranie (KPiR po VAT, inny dzień) dostawało odmowę. Oczekiwane: dwa przyciski z atrybutem i jedno pole tokenu."""
    from pathlib import Path

    import eliczydlo.web as pakiet_web

    html = klient.get("/faktury-sprzedaz/nowa?rok=2026").text
    assert html.count("data-nowy-token-kurs") == 2
    assert len(re.findall(r'<input type="hidden" name="token_kurs_nbp" value="[^"]+">', html)) == 1
    ui_js = (Path(pakiet_web.__file__).parent / "static" / "ui.js").read_text(encoding="utf-8")
    assert 'hasAttribute("data-nowy-token-kurs")' in ui_js


def test_zmiana_nip_w_kreatorze_wymienia_nazwe_dopisana_przez_skrypt():
    """C253#7: nazwa dopisana przez ui.js po wyborze NIP-u jest zapamiętana w `data-wpisana-przez-skrypt` i idzie za
    zmianą NIP-u. Stary warunek `!docelowe.value` zostawiał nazwę poprzedniego kontrahenta. Ręcznie: wybór A daje
    nazwę „Alfa”, wybór B bez nazwy na liście czyści ją, ręcznie wpisanej nazwy skrypt nie rusza. Uruchomienia JS
    w testach nie ma, więc test sprawdza źródło skryptu i pole, do którego się odwołuje."""
    from pathlib import Path

    import eliczydlo.web as pakiet_web

    ui_js = (Path(pakiet_web.__file__).parent / "static" / "ui.js").read_text(encoding="utf-8")
    assert 'setAttribute("data-wpisana-przez-skrypt", nazwa)' in ui_js
    assert "!docelowe.value &&" not in ui_js
    kreator = (Path(pakiet_web.__file__).parent / "szablony" / "faktury" / "kreator.html").read_text(
        encoding="utf-8"
    )
    assert 'name="nabywca_nip"' in kreator and 'data-wypelnij="nabywca_nazwa"' in kreator


def test_kwota_w_walucie_faktury_pokazuje_kod_a_nie_zlote():
    """Faktura w EUR na 1000,00: napis przy kwocie to „EUR”, nie „zł”. Ręcznie: 1000 → 1 000,00 (separator
    U+202F); w złotych zostaje „zł”."""
    assert kwota(Decimal("1000"), "EUR") == "1\u202f000,00 EUR"
    assert kwota(Decimal("1000")) == "1\u202f000,00 zł"


@DWA_TORY
def test_podsumowanie_pokazuje_status_vat_sprzedawcy(klient, csrf_sesji, forma_prawna):
    """Podsumowanie przed wysyłką nazywa status VAT, który wybrał człowiek. Bez wiersza „Status VAT sprzedawcy”
    faktura zwolniona albo opodatkowana wyglądała tak samo na ekranie potwierdzenia."""
    dane = _formularz(csrf_sesji)
    for klucz in ("poz_stawka_vat", "poz_zalacznik_15"):
        del dane[klucz]
    dane.update(tryb_vat="vat", poz_id=["a", "b"], stawka_a="23", zal15_a="tak", stawka_b="zw", zal15_b="nie")

    odp = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=dane)

    assert odp.status_code == 200, odp.text
    assert "Status VAT sprzedawcy" in tekst_widoczny(odp.text)


@DWA_TORY
def test_dodaj_pozycje_zwraca_pusty_wiersz_z_nowym_identyfikatorem(klient, csrf_sesji, forma_prawna):
    pierwszy = klient.get("/faktury-sprzedaz/nowa/pozycja", params={"poz_id": ["r1"]})
    drugi = klient.get("/faktury-sprzedaz/nowa/pozycja", params={"poz_id": ["r1"]})

    assert pierwszy.status_code == 200
    assert pierwszy.text.count('name="poz_nazwa"') == 1 and 'name="poz_id"' in pierwszy.text
    assert "Nazwa pozycji 2" in pierwszy.text
    assert not re.search(r'value="zw" checked', pierwszy.text)  # stawka VAT nie ma wartości startowej
    assert re.search(r'name="poz_id" value="(n\w+)"', pierwszy.text).group(1) != re.search(  # type: ignore[union-attr]
        r'name="poz_id" value="(n\w+)"', drugi.text
    ).group(1)
    assert klient.get("/faktury-sprzedaz/nowa/pozycja/usun").text == ""


@DWA_TORY
def test_nowy_wiersz_dostaje_najwiekszy_numer_plus_jeden_a_nie_liczbe_wierszy(klient, csrf_sesji, forma_prawna):
    """Po usunięciu środkowego wiersza (zostały r1 i r3) nowy to „4”, nie „3”."""
    odp = klient.get("/faktury-sprzedaz/nowa/pozycja", params={"poz_id": ["r1", "r3"]})
    assert "Nazwa pozycji 4" in odp.text and "Nazwa pozycji 3" not in odp.text
    assert re.search(r'name="poz_id" value="n4x\w+"', odp.text)


def _bez_js(csrf: str, **zmiany) -> dict:
    """Formularz kreatora w postaci przeglądarki (przełączniki per wiersz, `poz_id`)."""
    dane = _formularz(csrf)
    for klucz in ("poz_stawka_vat", "poz_zalacznik_15"):
        del dane[klucz]
    dane.update(
        poz_nazwa=["Pierwsza usługa", "Druga usługa"],
        poz_id=["a", "b"],
        stawka_a="zw",
        zal15_a="nie",
        stawka_b="zw",
        zal15_b="tak",
    )
    dane.update(zmiany)
    return dane


@DWA_TORY
def test_dodaj_pozycje_bez_js_odtwarza_formularz_z_jednym_pustym_wierszem_wiecej(klient, csrf_sesji, forma_prawna):
    odp = klient.post("/faktury-sprzedaz/nowa/dodaj-pozycje", data=_bez_js(csrf_sesji))

    assert odp.status_code == 200, odp.text
    assert odp.text.count('name="poz_nazwa"') == 3
    assert 'value="Pierwsza usługa"' in odp.text and 'value="Druga usługa"' in odp.text
    assert 'value="Gmina Testowa"' in odp.text and "Nazwa pozycji 3" in odp.text  # nic nie przepadło
    assert re.search(r'name="zal15_r2" value="tak" checked', odp.text)  # znacznik Zał. 15 wiersza zachowany
    assert re.search(r'name="zal15_r3" value="nie" checked', odp.text)  # nowy wiersz: bez zaznaczenia Zał. 15


@DWA_TORY
def test_przyciski_wierszy_dzialaja_bez_js_a_enter_w_polu_wysyla_dalej(klient, csrf_sesji, forma_prawna):
    """„Dodaj pozycję” i „Usuń” to przyciski wysyłające formularz do tras bez JS
    (z htmx dalej przejmuje je `hx-get`); pierwszy przycisk formularza — ten,
    który wciska Enter w polu — to „Dalej”, nie przycisk wiersza."""
    html = klient.get("/faktury-sprzedaz/nowa").text
    przyciski = re.findall(r'<button type="submit"[^>]*>', html)
    assert 'formaction' not in przyciski[0] and 'name="usun"' not in przyciski[0]
    dodaj = next(p for p in przyciski if "dodaj-pozycje" in p)
    assert 'formaction="/faktury-sprzedaz/nowa/dodaj-pozycje"' in dodaj and "formnovalidate" in dodaj
    assert 'hx-get="/faktury-sprzedaz/nowa/pozycja"' in dodaj
    usun = next(p for p in przyciski if "usun-pozycje" in p)
    assert 'formaction="/faktury-sprzedaz/nowa/usun-pozycje"' in usun and 'name="usun"' in usun
    assert 'hx-get="/faktury-sprzedaz/nowa/pozycja/usun"' in usun


@DWA_TORY
def test_usun_pozycje_bez_js_zostawia_pozostale_wiersze_z_wpisanymi_danymi(klient, csrf_sesji, forma_prawna):
    odp = klient.post("/faktury-sprzedaz/nowa/usun-pozycje", data=_bez_js(csrf_sesji, usun="a"))

    assert odp.status_code == 200, odp.text
    assert odp.text.count('name="poz_nazwa"') == 1
    assert 'value="Druga usługa"' in odp.text and 'value="Pierwsza usługa"' not in odp.text
    assert re.search(r'name="zal15_r1" value="tak" checked', odp.text)  # to był wiersz „b”


@DWA_TORY
def test_usuniecie_ostatniego_wiersza_bez_js_zostawia_jeden_pusty(klient, csrf_sesji, forma_prawna):
    dane = _bez_js(csrf_sesji, usun="a")
    dane.update(poz_nazwa=["Jedyna"], poz_ilosc=["1"], poz_jm=["szt"], poz_cena_netto=["1,00"], poz_id=["a"])
    odp = klient.post("/faktury-sprzedaz/nowa/usun-pozycje", data=dane)
    assert odp.status_code == 200 and odp.text.count('name="poz_nazwa"') == 1
    assert 'value="Jedyna"' not in odp.text


@DWA_TORY
def test_usun_pozycje_bez_js_nieznany_wiersz_i_zepsuty_formularz_to_400(klient, csrf_sesji, forma_prawna):
    assert klient.post("/faktury-sprzedaz/nowa/usun-pozycje", data=_bez_js(csrf_sesji, usun="zzz")).status_code == 400
    assert klient.post("/faktury-sprzedaz/nowa/usun-pozycje", data=_bez_js(csrf_sesji)).status_code == 400
    zly = _bez_js(csrf_sesji, usun="a")
    del zly["zal15_b"]
    assert klient.post("/faktury-sprzedaz/nowa/usun-pozycje", data=zly).status_code == 400
    assert klient.post("/faktury-sprzedaz/nowa/dodaj-pozycje", data=zly).status_code == 400


@DWA_TORY
def test_podsumowanie_zlego_formularza_to_400_z_formularzem_i_wpisanymi_danymi(
    klient, csrf_sesji, ustawienia, forma_prawna
):
    odp = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji, miejsce_wystawienia=" "))

    assert odp.status_code == 400
    assert "miejsce_wystawienia" in odp.text
    assert 'value="Gmina Testowa"' in odp.text and 'value="Usługa testowa"' in odp.text  # nic nie przepadło
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@SPOLKA
def test_ksiegi_handlowe_wymagaja_terminu_platnosci_bez_wartosci_domyslnej(klient, csrf_sesji, forma_prawna):
    odp = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji, termin=""))
    assert odp.status_code == 400 and "wymaga terminu płatności" in odp.text


@JDG
def test_kpir_przyjmuje_pusty_termin(klient, csrf_sesji, forma_prawna):
    assert klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji, termin="")).status_code == 200


def test_podsumowanie_odrzuca_zepsute_zadanie(klient, csrf_sesji):
    za_malo = _formularz(csrf_sesji, poz_cena_netto=["500,00"])
    assert klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=za_malo).status_code == 400
    zly_znacznik = _formularz(csrf_sesji, poz_zalacznik_15=["moze", "nie"])
    assert klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=zly_znacznik).status_code == 400


def _z_9a(monkeypatch) -> None:
    """Nabywca na liście pracodawców (`[podatki].nip_pracodawcow`). Strona czyta `config.toml` z dysku przy
    każdym żądaniu (`zaleznosci.cfg_podmiotu`), więc zapis w pamięci by zginął. Podmieniamy właściwość klasy,
    jak w pozostałych testach z pracodawcą."""
    monkeypatch.setattr(Konfiguracja, "nip_pracodawcow", property(lambda _self: [NIP]))


@JDG
def test_art_9a_pokazuje_ostrzezenie_a_wysylka_bez_zaznaczenia_to_400(
    klient, csrf_sesji, ustawienia, forma_prawna, monkeypatch
):
    _z_9a(monkeypatch)
    podsumowanie = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji))
    assert podsumowanie.status_code == 200 and "ostrzezenie-9a" in podsumowanie.text
    assert 'name="potwierdzam_9a"' in podsumowanie.text

    fraza = f"WYSLIJ {_srodowisko_na_stronie(podsumowanie.text)} {NIP}"
    dane = {**_formularz(csrf_sesji), "token_operacji": TOKEN, "potwierdzenie": fraza}
    bez = klient.post("/faktury-sprzedaz/nowa/wystaw", data=dane)
    assert bez.status_code == 400 and "9a" in bez.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0

    z = klient.post("/faktury-sprzedaz/nowa/wystaw", data={**dane, "potwierdzam_9a": "tak"})
    assert z.status_code == 200, z.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["potwierdzono_9a"] is True


# --- wysłanie przez kolejkę ---------------------------------------------


def _dane_wystawienia(csrf: str, html_podsumowania: str, **zmiany) -> dict:
    dane = {
        **_formularz(csrf),
        "token_operacji": TOKEN,
    }
    dane.update(zmiany)
    # Fraza potwierdzenia niesie NIP, który faktycznie idzie w żądaniu (może być
    # zmieniony przez test), inaczej serwer słusznie odrzuca wysyłkę.
    if "potwierdzenie" not in zmiany:
        dane["potwierdzenie"] = f"WYSLIJ {_srodowisko_na_stronie(html_podsumowania)} {dane['nabywca_nip']}"
    return dane


def _podsumowanie(klient, csrf: str) -> str:
    return klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf)).text


@pokrywa_mutacje("wystaw_fakture", "wystaw_fakture_z_formularza")
@DWA_TORY
def test_wystawienie_zleca_zadanie_z_napisami_formularza_jeden_raz_na_token(
    klient, csrf_sesji, ustawienia, forma_prawna
):
    dane = _dane_wystawienia(csrf_sesji, _podsumowanie(klient, csrf_sesji))

    pierwszy = klient.post("/faktury-sprzedaz/nowa/wystaw", data=dane)
    drugi = klient.post("/faktury-sprzedaz/nowa/wystaw", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("faktura_wystaw", "oczekuje")]
    parametry = json.loads(zadania[0][2])
    assert parametry["rok"] == 2026 and parametry["nabywca_nip"] == NIP
    assert parametry["termin"] == "2026-10-15" and parametry["potwierdzono_9a"] is False
    assert parametry["pola"]["nabywca_nazwa"] == "Gmina Testowa" and parametry["pola"]["usluga_budowlana"] is False
    assert parametry["pozycje"][0] == {
        "nazwa": "Usługa testowa",
        "ilosc": "2",
        "jm": "szt",
        "cena_netto": "500,00",
        "stawka_vat": "zw",
        "zalacznik_15": False,
        "towar_zal15": "",
        "oss_rodzaj": "",
        "oss_stawka_panstwa": "",
        "oss_zrodlo_stawki": "",
    }
    # strona niczego nie wystawiła: numer rezerwuje dopiero worker
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("wystaw_fakture_z_formularza")
@JDG
def test_zastepowanie_odrzuconej_niesie_jej_id_i_potwierdzenie_daty_do_zadania(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Faktura FV/2026/5 wystawiona offline i odrzucona przez KSeF: 1000,00 zł netto, VAT 230,00 zł, brutto
    1230,00 zł, data 2026-05-20. Lista „zastępuje odrzuconą” na stronie pokazuje ją, a wybrana w formularzu
    trafia do zadania jako `zastepuje_fakture_id` z jej id, razem z potwierdzeniem innej daty sprzedaży."""
    odrzucona_id = _dodaj_fakture_sprzedazy(
        baza_ksiegowa, numer="FV/2026/5", data="2026-05-20", pozycje=(("23", "1000.00", "230.00"),)
    )
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET status = 'odrzucona', tryb_wystawienia = 'offline', "
        "powod_odrzucenia = 'test' WHERE id = ?",
        (odrzucona_id,),
    )
    baza_ksiegowa.commit()
    assert "FV/2026/5" in klient.get("/faktury-sprzedaz/nowa").text

    html = _podsumowanie(klient, csrf_sesji)
    dane = _dane_wystawienia(
        csrf_sesji, html, zastepuje_fakture_id=str(odrzucona_id), potwierdzono_zmiane_daty="tak"
    )
    odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=dane)
    assert odp.status_code == 200, odp.text

    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["zastepuje_fakture_id"] == odrzucona_id
    assert parametry["potwierdzono_zmiane_daty"] is True


@DWA_TORY
def test_srodowisko_idzie_z_sesji_a_nie_z_formularza(klient, csrf_sesji, ustawienia, forma_prawna):
    html = _podsumowanie(klient, csrf_sesji)
    dane = _dane_wystawienia(csrf_sesji, html, srodowisko="prod")  # próba podrobienia
    assert klient.post("/faktury-sprzedaz/nowa/wystaw", data=dane).status_code == 200
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["srodowisko"] == _srodowisko_na_stronie(html).lower()


@DWA_TORY
def test_wysylka_wymaga_pisemnego_potwierdzenia_srodowiska_i_nip(klient, csrf_sesji, ustawienia, forma_prawna):
    html = _podsumowanie(klient, csrf_sesji)
    srodowisko = _srodowisko_na_stronie(html)
    for potwierdzenie in ("", "wyslij", f"WYSLIJ {srodowisko}", f"WYSLIJ {srodowisko} 2222222222"):
        odp = klient.post(
            "/faktury-sprzedaz/nowa/wystaw", data=_dane_wystawienia(csrf_sesji, html, potwierdzenie=potwierdzenie)
        )
        assert odp.status_code == 400, (potwierdzenie, odp.text)
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0
    # poprawna fraza przechodzi: odmowy wynikały z frazy
    assert klient.post("/faktury-sprzedaz/nowa/wystaw", data=_dane_wystawienia(csrf_sesji, html)).status_code == 200


@DWA_TORY
def test_wysylka_zlego_formularza_i_brak_tokenu_to_400_bez_zlecenia(klient, csrf_sesji, ustawienia, forma_prawna):
    html = _podsumowanie(klient, csrf_sesji)
    zly = _dane_wystawienia(csrf_sesji, html, miejsce_wystawienia="")
    assert klient.post("/faktury-sprzedaz/nowa/wystaw", data=zly).status_code == 400
    bez_tokenu = {k: v for k, v in _dane_wystawienia(csrf_sesji, html).items() if k != "token_operacji"}
    assert klient.post("/faktury-sprzedaz/nowa/wystaw", data=bez_tokenu).status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@dataclass
class _Wystawienie:
    numer: str = "FV/2026/1"
    status: str = "przyjeta"
    nr_ksef: str = "KSEF-TEST-1"
    ostrzezenia_bialej_listy: list = field(default_factory=list)
    ostrzezenia_bezpieczenstwa: list = field(default_factory=list)


@dataclass
class _WynikWystawienia:
    wystawienie: _Wystawienie
    kpir_wpis_id: int | None = 7


def test_cala_droga_formularz_kolejka_worker_i_dane_faktury_z_napisow(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    wywolania: list[dict] = []

    def wystaw(cfg, conn, zbuduj_dane, **kwargs):
        wywolania.append({"dane": zbuduj_dane("FV/TEST/1"), **kwargs})
        return _WynikWystawienia(_Wystawienie())

    monkeypatch.setattr(polecenia, "wystaw_fakture", wystaw)
    html = _podsumowanie(klient, csrf_sesji)
    odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=_dane_wystawienia(csrf_sesji, html))
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie

    (wywolanie,) = wywolania
    dane = wywolanie["dane"]
    assert (dane.numer, dane.miejsce_wystawienia, dane.nabywca.nip, dane.nabywca.nazwa) == (
        "FV/TEST/1",
        "Warszawa",
        NIP,
        "Gmina Testowa",
    )
    assert [(p.nazwa, str(p.ilosc), str(p.cena_netto), p.stawka_vat) for p in dane.pozycje] == [
        ("Usługa testowa", "2", "500.00", "zw")
    ]
    assert wywolanie["rok"] == 2026 and wywolanie["nabywca_nip"] == NIP
    assert wywolanie["srodowisko"] == _srodowisko_na_stronie(html).lower()

    token = odp.text.split("/zadania/")[1].split('"')[0]
    tekst = tekst_widoczny(klient.get(f"/zadania/{token}").text)
    assert "Faktura FV/2026/1: status przyjeta, numer KSeF: KSEF-TEST-1." in tekst


_IBAN_WLASNY = "PL61109010140000071219812874"


@JDG
def test_odmowa_limitu_vat_zadanie_konczy_sie_bledem_z_powodem_na_stronie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Odmowa zwolnionej faktury po przekroczeniu limitu (art. 113 ust. 5 ustawy o VAT)
    idzie kanałem webowym: zadanie kończy się stanem `blad`, powód widać na stronie zadania,
    a numer nie zostaje zarezerwowany. Liczby liczone ręcznie: rejestr 239 000,00 zł netto
    (sprzedaż 5 sierpnia 2026), faktura 2 × 1 000,00 zł = 2 000,00 zł netto, razem
    241 000,00 zł ponad limit roku 240 000,00 zł (start 1 stycznia 2026, limit pełny)."""
    polecenia.dodaj_rachunek(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        waluta="PLN", wlasciciel_nazwa="Firma Testowa",
        iban=_IBAN_WLASNY,
        domyslny=True,
    )
    # Remanent początkowy z pustym spisem: ten sam zapis co `kpir remanent --spis-pusty`.
    polecenia.zapisz_remanent_poczatkowy(
        ustawienia.cfg,
        baza_ksiegowa,
        2026,
        date(2026, 1, 1),
        Decimal("0.00"),
        pozycje=[],
        kontekst=kontekst_testowy(),
    )
    faktura_id = _dodaj_fakture_sprzedazy(
        baza_ksiegowa,
        numer="FV/2026/1",
        data="2026-08-05",
        pozycje=(("23", "239000.00", "0.00"),),
    )
    rv.zasilanie_sprzedaz(baza_ksiegowa, faktura_id)

    netto = ["1000,00", ""]
    html = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji, poz_cena_netto=netto)).text
    odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=_dane_wystawienia(csrf_sesji, html, poz_cena_netto=netto))
    assert odp.status_code == 200, odp.text

    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "blad", zadanie
    token = odp.text.split("/zadania/")[1].split('"')[0]
    tekst = tekst_widoczny(klient.get(f"/zadania/{token}").text)
    assert "Ta sprzedaż przekroczyłaby limit zwolnienia z VAT" in tekst
    assert "241000,00 z 240000,00 zł" in tekst
    # Odmowa padła przed rezerwacją numeru: w rejestrze została tylko faktura zasiewu.
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 1


def _ukryte_pola(html: str) -> list[tuple[str, str]]:
    return re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', html)


@DWA_TORY
def test_tp_i_gtu_ida_z_formularza_przez_podsumowanie_do_kolejki_i_workera(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Kreator na stronie gubił TP i GTU, które CLI przekazuje (`--tp`,
    `--gtu`): FV/2026/1 do podmiotu powiązanego trzeba było wystawić z
    wiersza poleceń. Teraz oba znaczniki idą formularz -> pola ukryte
    podsumowania -> kolejka -> worker -> `wystaw_fakture`."""
    wywolania: list[dict] = []

    def wystaw(cfg, conn, zbuduj_dane, **kwargs):
        wywolania.append(kwargs)
        return _WynikWystawienia(_Wystawienie())

    monkeypatch.setattr(polecenia, "wystaw_fakture", wystaw)
    html = klient.post(
        "/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji, tp="tak", gtu=["12", "6"])
    ).text
    tekst = tekst_widoczny(html)
    assert "TP (podmiot powiązany)" in tekst and "GTU_06, GTU_12" in tekst
    ukryte = _ukryte_pola(html)
    assert ("tp", "tak") in ukryte and ("gtu", "06") in ukryte and ("gtu", "12") in ukryte

    dane: dict[str, list[str]] = {}
    for nazwa, wartosc in ukryte:
        dane.setdefault(nazwa, []).append(wartosc)
    dane["potwierdzenie"] = [f"WYSLIJ {_srodowisko_na_stronie(html)} {NIP}"]
    odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=dane)
    assert odp.status_code == 200, odp.text

    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["tp"] is True and parametry["gtu"] == "06,12"

    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    (wywolanie,) = wywolania
    assert wywolanie["tp"] is True and wywolanie["gtu"] == frozenset({"06", "12"})


@DWA_TORY
def test_bez_wyboru_tp_i_gtu_zlecenie_ma_tp_false_i_bez_gtu(klient, csrf_sesji, ustawienia, forma_prawna):
    dane = _dane_wystawienia(csrf_sesji, _podsumowanie(klient, csrf_sesji))
    assert klient.post("/faktury-sprzedaz/nowa/wystaw", data=dane).status_code == 200
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["tp"] is False and "gtu" not in parametry


@DWA_TORY
def test_nieznany_kod_gtu_albo_tp_bez_tak_nie_to_400_bez_zlecenia(klient, csrf_sesji, ustawienia, forma_prawna):
    html = _podsumowanie(klient, csrf_sesji)
    for zle in ({"gtu": ["14"]}, {"tp": "moze"}):
        odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=_dane_wystawienia(csrf_sesji, html, **zle))
        assert odp.status_code == 400, zle
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@pokrywa_mutacje("wystaw_fakture", "wystaw_fakture_z_formularza")
@DWA_TORY
def test_faktura_w_walucie_idzie_do_zlecenia_z_dziewiecioma_polami_walutowymi(
    klient, csrf_sesji, ustawienia, forma_prawna
):
    # Kurs i tabela wpisane tak, jak przepisuje je użytkownik po pobraniu z NBP.
    # Zlecenie ma nieść wszystkie dziewięć pól, bo okno i strona nie zakładają
    # wartości domyślnych po stronie serwera.
    # Waluta obca przyjmuje tylko tryb VAT i stawki zagraniczne (domena, `_sprawdz_walute`).
    dane = _dane_wystawienia(
        csrf_sesji,
        _podsumowanie(klient, csrf_sesji),
        waluta="EUR",
        tryb_vat="vat",
        poz_stawka_vat=["0 WDT", "zw"],
        nabywca_kod_kraju="DE",
        nabywca_rodzaj_id="vat_ue",
        vat_ue_posrednik="nie",
        nabywca_nip="123456789",
        kurs_vat="4,2500",
        tabela_vat="172/A/NBP/2026",
        data_publikacji_vat="2026-09-30",
        kurs_pit="4,2600",
        tabela_pit="172/A/NBP/2026",
        data_publikacji_pit="2026-09-30",
    )
    odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=dane)
    assert odp.status_code == 200, odp.text
    (zadanie,) = wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")
    pola = json.loads(zadanie[0])["pola"]
    assert pola["waluta"] == "EUR"
    assert pola["nabywca_kod_kraju"] == "DE"
    assert pola["nabywca_rodzaj_id"] == "vat_ue"
    assert pola["kurs_vat"] == "4,2500" and pola["tabela_vat"] == "172/A/NBP/2026"
    assert pola["data_publikacji_vat"] == "2026-09-30"
    assert pola["kurs_pit"] == "4,2600" and pola["tabela_pit"] == "172/A/NBP/2026"
    assert pola["data_publikacji_pit"] == "2026-09-30"


@DWA_TORY
def test_brak_waluty_albo_rodzaju_identyfikatora_to_400_bez_zlecenia(klient, csrf_sesji, ustawienia, forma_prawna):
    # Brak pola to odmowa, nie cicha faktura w PLN (reguła 5 w AGENTS).
    html = _podsumowanie(klient, csrf_sesji)
    for zle in ({"waluta": ""}, {"nabywca_rodzaj_id": "cokolwiek"}):
        odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=_dane_wystawienia(csrf_sesji, html, **zle))
        assert odp.status_code == 400, zle
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@DWA_TORY
def test_podsumowanie_faktury_walutowej_pokazuje_walute_kurs_i_daty(klient, csrf_sesji, ustawienia, forma_prawna):
    """Faktura WDT w EUR: 2 × 500,00 EUR netto, VAT 0,00 EUR, brutto 1 000,00 EUR (liczone ręcznie). Przed
    poprawką kwoty dostały napis zł, a ekran nie pokazywał waluty, kursu VAT ani dat."""
    odp = klient.post(
        "/faktury-sprzedaz/nowa/podsumowanie",
        data=_formularz(
            csrf_sesji,
            waluta="EUR",
            tryb_vat="vat",
            poz_stawka_vat=["0 WDT", "zw"],
            nabywca_kod_kraju="DE",
            nabywca_rodzaj_id="vat_ue",
            vat_ue_posrednik="nie",
            nabywca_nip="123456789",
            kurs_vat="4,2500",
            tabela_vat="172/A/NBP/2026",
            data_publikacji_vat="2026-09-30",
            kurs_pit="4,2600",
            tabela_pit="172/A/NBP/2026",
            data_publikacji_pit="2026-09-30",
        ),
    )

    assert odp.status_code == 200, odp.text
    tekst = tekst_widoczny(odp.text)
    assert "Waluta faktury" in tekst and "EUR" in tekst
    assert "4,2500, tabela 172/A/NBP/2026, publikacja 2026-09-30" in tekst
    assert "1\u202f000,00 EUR" in tekst
    assert "1\u202f000,00 zł" not in tekst
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@JDG
def test_fp_dla_nabywcy_z_zagranicznym_identyfikatorem_przechodzi_do_podsumowania(
    klient, csrf_sesji, ustawienia, forma_prawna
):
    """Art. 106b ust. 5 ustawy o VAT: paragon niesie numer nabywcy (tu identyfikator spoza UE, `nr_id`), więc faktura
    do paragonu przechodzi do podsumowania. Przed poprawką podsumowanie odmawiało z 400 przed zadaniem."""
    dane = _formularz(
        csrf_sesji, nabywca_rodzaj_id="nr_id", nabywca_nip="123456789", nabywca_kod_kraju="US",
        faktura_do_paragonu="tak",
    )

    odp = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=dane)

    assert odp.status_code == 200, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@JDG
def test_fp_z_wdt_dla_nabywcy_z_vat_ue_to_odmowa_przed_zadaniem(klient, csrf_sesji, ustawienia, forma_prawna):
    """Raport kasy nie niesie 0 WDT: FP z tą stawką odmawia podsumowanie (400), a kolejka pozostaje pusta."""
    dane = _formularz(
        csrf_sesji, tryb_vat="vat", poz_stawka_vat=["0 WDT", "zw"], nabywca_kod_kraju="DE",
        nabywca_rodzaj_id="vat_ue", vat_ue_posrednik="nie", nabywca_nip="123456789",
        faktura_do_paragonu="tak",
    )

    odp = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=dane)

    assert odp.status_code == 400 and "raport kasy nie niesie takiej sprzedaży" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@JDG
def test_nabywca_bez_nip_wystawia_sie_z_brakid(klient, csrf_sesji, ustawienia, forma_prawna):
    dane = _formularz(csrf_sesji, nabywca_rodzaj_id="brak_id", nabywca_nip="")
    html = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=dane).text

    # Fraza bez NIP to „WYSLIJ TEST”; `_srodowisko_na_stronie` szuka cyfr NIP, więc podajemy ją wprost.
    odp = klient.post(
        "/faktury-sprzedaz/nowa/wystaw",
        data=_dane_wystawienia(
            csrf_sesji, html, nabywca_rodzaj_id="brak_id", nabywca_nip="", potwierdzenie="WYSLIJ TEST"
        ),
    )

    assert odp.status_code == 200, odp.text
    parametry = json.loads(wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")[0][0])
    assert "nabywca_nip" not in parametry
    assert parametry["pola"]["nabywca_rodzaj_id"] == "brak_id"


@JDG
def test_tryb_offline24_przechodzi_przez_podsumowanie_do_zadania(klient, csrf_sesji, ustawienia, forma_prawna):
    """Wybór trybu z kroku 2 idzie polem ukrytym podsumowania (krok 3) i trafia do zadania wystawienia."""
    html = klient.post(
        "/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji, tryb="offline")
    ).text
    assert ("tryb", "offline") in _ukryte_pola(html)
    assert "offline24" in html

    odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=_dane_wystawienia(csrf_sesji, html, tryb="offline"))

    assert odp.status_code == 200, odp.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["tryb"] == "offline"


@JDG
def test_wystawienie_bez_pola_tryb_to_odmowa_przed_kolejka(klient, csrf_sesji, ustawienia, forma_prawna):
    """Brak pola `tryb` nie znaczy „online”: wystawienie odmawia (400) i nie zostawia zadania."""
    html = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji)).text
    dane = _dane_wystawienia(csrf_sesji, html)
    del dane["tryb"]

    odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=dane)

    assert odp.status_code == 400, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@JDG
def test_nowa_faktura_nie_zaznacza_trybu_vat_z_gory(klient, csrf_sesji, ustawienia, forma_prawna):
    """C228#3: kreator nie wybiera trybu VAT za człowieka. Bez poprawki zwolniony_113 jest zaznaczony
    i trafia do KSeF jako zwolnienie bez wyboru. Powinny być dwa przyciski trybu, żaden nie zaznaczony."""
    html = klient.get("/faktury-sprzedaz/nowa").text

    przyciski = html.split('name="tryb_vat"')[1:]
    assert len(przyciski) == 2
    assert all(" checked" not in przycisk.split(">", 1)[0] for przycisk in przyciski)


def _formularz_oss(csrf: str, **zmiany) -> dict:
    """Kreator z pozycją WSTO do konsumenta z UE bez numeru VAT UE (brak_id); druga pozycja pusta."""
    dane = {
        "tryb_vat": "vat",
        "nabywca_kod_kraju": "DE",
        "nabywca_rodzaj_id": "brak_id",
        "nabywca_nip": "",
        "nabywca_rozlicza_podatek": "nie",
        "poz_stawka_vat": ["np I", "zw"],
        "poz_oss_rodzaj": ["wsto", ""],
        "poz_oss_stawka_panstwa": ["19", ""],
        "poz_oss_zrodlo_stawki": ["DE: 19 %", ""],
    }
    dane.update(zmiany)
    return _formularz(csrf, **dane)


def _dane_z_ukrytych(html: str, potwierdzenie: str) -> dict[str, list[str]]:
    dane: dict[str, list[str]] = {}
    for nazwa, wartosc in _ukryte_pola(html):
        dane.setdefault(nazwa, []).append(wartosc)
    dane["potwierdzenie"] = [potwierdzenie]
    return dane


@JDG
def test_pozycje_oss_ida_przez_podsumowanie_i_kolejke_do_wystawienia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Rodzaj, stawka państwa i źródło z pozycji kreatora wracają jako pola ukryte podsumowania,
    idą w zleceniu i w workerze trafiają do `wystaw_fakture` jako `OssPozycja`. Sprzedaż WSTO po
    zgłoszeniu do OSS (od 1.01.2026) idzie w kraju konsumenta, więc stawka jest wymagana i podana."""
    polecenia.zarejestruj_oss(
        ustawienia.cfg, baza_ksiegowa, data_rejestracji="2026-01-01", kontekst=kontekst_testowy(reason="test OSS")
    )
    wywolania: list[dict] = []

    def wystaw(cfg, conn, zbuduj_dane, **kwargs):
        wywolania.append({"dane": zbuduj_dane("FV/TEST/1"), **kwargs})
        return _WynikWystawienia(_Wystawienie())

    monkeypatch.setattr(polecenia, "wystaw_fakture", wystaw)
    html = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=_formularz_oss(csrf_sesji)).text
    ukryte = _ukryte_pola(html)
    assert ("poz_oss_rodzaj", "wsto") in ukryte
    assert ("poz_oss_stawka_panstwa", "19") in ukryte
    assert ("poz_oss_zrodlo_stawki", "DE: 19 %") in ukryte

    odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=_dane_z_ukrytych(html, "WYSLIJ TEST"))
    assert odp.status_code == 200, odp.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["pozycje"][0]["oss_rodzaj"] == "wsto"

    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    (wywolanie,) = wywolania
    (pozycja,) = wywolanie["dane"].pozycje
    assert pozycja.oss == OssPozycja("wsto", Decimal("19"), "DE: 19 %")


@JDG
def test_wsto_bez_stawki_panstwa_odmawia_w_wystawieniu_przed_numerem(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Sprzedaż WSTO po zgłoszeniu bez stawki państwa to odmowa, zanim cokolwiek zostanie wysłane
    albo zarezerwowane: zadanie kończy się błędem z kodem OSS, a faktury w bazie nie ma."""
    polecenia.zarejestruj_oss(
        ustawienia.cfg, baza_ksiegowa, data_rejestracji="2026-01-01", kontekst=kontekst_testowy(reason="test OSS")
    )
    wstaw_rachunek_wlasny_domyslny(baza_ksiegowa)
    # Brak remanentu odmawia wcześniej, a ten test sprawdza odmowę stawki OSS.
    polecenia.zapisz_remanent_poczatkowy(
        ustawienia.cfg,
        baza_ksiegowa,
        2026,
        date(2026, 1, 1),
        Decimal("0.00"),
        pozycje=[],
        kontekst=kontekst_testowy(),
    )
    html = klient.post(
        "/faktury-sprzedaz/nowa/podsumowanie",
        data=_formularz_oss(csrf_sesji, poz_oss_stawka_panstwa=["", ""], poz_oss_zrodlo_stawki=["", ""]),
    ).text
    odp = klient.post("/faktury-sprzedaz/nowa/wystaw", data=_dane_z_ukrytych(html, "WYSLIJ TEST"))
    assert odp.status_code == 200, odp.text

    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "blad", zadanie
    assert "brak stawki VAT państwa konsumenta (DE)" in zadanie.wynik["blad"]
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@DWA_TORY
def test_kurs_vat_przy_wdt_szuka_dnia_wystawienia_a_nie_dostawy(klient, csrf_sesji, ustawienia, forma_prawna):
    """WDT (stawka „0 WDT” na wierszu `stawka_<id>`): dostawa 30.10.2026, faktura 05.11.2026 w EUR. Obowiązek VAT
    powstaje z chwilą wystawienia (art. 20 ust. 1 ustawy o VAT), więc kurs VAT jest z 05.11.2026 (art. 31a ust. 1 i 2),
    a zlecenie niesie `na_dzien` 2026-11-05. Bez poprawki trasa czytała listę `poz_stawka_vat`, której kreator nie
    wysyła, więc WDT nie było i zlecenie miało 2026-10-30."""
    dane = {
        "csrf": csrf_sesji,
        "token_kurs_nbp": "token-kurs-nbp-0123456789",
        "rodzaj": "vat",
        "waluta": "EUR",
        "data_wystawienia": "2026-11-05",
        "data_sprzedazy": "2026-10-30",
        "usluga_budowlana": "nie",
        "nabywca_rodzaj_id": "vat_ue",
        "poz_id": ["a"],
        "stawka_a": "0 WDT",
    }
    odp = klient.post("/faktury-sprzedaz/kurs-nbp", data=dane)
    assert odp.status_code == 200, odp.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry == {"waluta": "EUR", "na_dzien": "2026-11-05"}


@DWA_TORY
def test_kurs_vat_bez_rodzaju_nabywcy_odmawia_bez_zlecenia(klient, csrf_sesji, ustawienia, forma_prawna):
    """Kurs VAT zależy od rodzaju nabywcy (budowlana na rzecz podatnika, art. 19a ust. 5 pkt 3 lit. a). Bez wyboru
    trasa odmawia 400 i nie zleca pobrania kursu. Pobranie kursu KPiR tego pola nie wymaga."""
    dane = {
        "csrf": csrf_sesji,
        "token_kurs_nbp": "token-kurs-nbp-0123456789",
        "rodzaj": "vat",
        "waluta": "EUR",
        "data_wystawienia": "2026-11-05",
        "data_sprzedazy": "2026-10-30",
        "usluga_budowlana": "nie",
    }
    odp = klient.post("/faktury-sprzedaz/kurs-nbp", data=dane)
    assert odp.status_code == 400, odp.text
    assert wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan") == []


@DWA_TORY
def test_kurs_vat_i_kurs_pit_z_jednego_ekranu_nie_koliduja(klient, csrf_sesji, ustawienia, forma_prawna):
    """C228#7: kurs KPiR pobrany po kursie VAT (inne rodzaj i parametry) z tym samym tokenem dawał
    `kolejka.konflikt_tokenu` 409. Kreator wydaje token w polu `token_kurs_nbp`, a po każdej odpowiedzi `ui.js`
    wstawia tam nowy (tu drugi `POST` dostaje inny token, jak po tej podmianie), więc powstają dwa zlecenia."""
    html = klient.get("/faktury-sprzedaz/nowa?rok=2026").text
    token = re.search(r'name="token_kurs_nbp" value="([^"]+)"', html).group(1)  # type: ignore[union-attr]

    wspolne = {"csrf": csrf_sesji, "waluta": "EUR", "data_wystawienia": "2026-11-05", "data_sprzedazy": "2026-10-30",
               "usluga_budowlana": "nie", "nabywca_rodzaj_id": "nip", "poz_id": ["a"], "stawka_a": "zw"}
    odp_vat = klient.post("/faktury-sprzedaz/kurs-nbp", data={**wspolne, "token_kurs_nbp": token, "rodzaj": "vat"})
    odp_pit = klient.post(
        "/faktury-sprzedaz/kurs-nbp", data={**wspolne, "token_kurs_nbp": "token-po-podmianie-0123456789", "rodzaj": "pit"}
    )

    assert odp_vat.status_code == 200, odp_vat.text
    assert odp_pit.status_code == 200, odp_pit.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 2


@pokrywa_mutacje("odepnij_zastepowana_od_szkicu")
def test_odpiecie_szkicu_na_stronie_zdejmuje_wskazanie_i_baner_nazywa_fakture(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Szkic FV/2026/2 zastępuje odrzuconą FV/2026/1. Baner kreatora nazywa FV/2026/1, a odpięcie (ta sama usługa co
    `faktury odepnij-zastepowana`) zdejmuje wskazanie i zostawia ślad w dzienniku."""
    baza_ksiegowa.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, sprzedawca_nip, nabywca_nip,
            nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, status
        ) VALUES ('FV/2026/1', 2026, 1, '2026-08-25', '2026-08-25', '1122003017', '1111111111',
                  'Gmina Testowa', 'ul. Urzędowa 5, 00-002 Testowo', 'vat', '100.00', '23.00', '123.00', 'odrzucona')
        """
    )
    baza_ksiegowa.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, sprzedawca_nip, nabywca_nip,
            nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, status, zastepuje_fakture_id
        ) VALUES ('FV/2026/2', 2026, 2, '2026-08-25', '2026-08-25', '1122003017', '1111111111',
                  'Gmina Testowa', 'ul. Urzędowa 5, 00-002 Testowo', 'vat', '100.00', '23.00', '123.00', 'robocza',
                  (SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'))
        """
    )
    baza_ksiegowa.commit()

    pokaz = klient.get("/faktury-sprzedaz/nowa?rok=2026")
    assert pokaz.status_code == 200, pokaz.text
    assert "Szkic zastępuje fakturę FV/2026/1" in pokaz.text
    assert "Odepnij od zastępowanej faktury" in pokaz.text

    odp = klient.post(
        "/faktury-sprzedaz/nowa/odepnij-zastepowana",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "o", "rok": "2026"},
    )
    assert odp.status_code == 200, odp.text
    assert liczba(
        ustawienia, "SELECT count(*) FROM faktura_sprzedazy WHERE numer = 'FV/2026/2' AND zastepuje_fakture_id IS NULL"
    ) == 1
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_odpieto_zastepowana'") == 1
    assert "Szkic zastępuje fakturę" not in klient.get("/faktury-sprzedaz/nowa?rok=2026").text


@DWA_TORY
def test_sprawdzenie_nip_na_kreatorze_odswieza_token_po_odpowiedzi(klient, csrf_sesji, forma_prawna):
    """Drugie sprawdzenie NIP na tym samym ekranie idzie z nowym tokenem. Kolejka odmawia tego samego tokenu przy
    innych danych (`kolejka.konflikt_tokenu`, 409), więc bez odswieżenia drugi NIP dostawał odmowę. Formularz niesie
    `data-nowy-token`, a `ui.js` podstawia nowy token po odpowiedzi htmx."""
    from pathlib import Path

    import eliczydlo.web as pakiet_web

    html = klient.get("/faktury-sprzedaz/nowa?rok=2026").text
    formularz = re.search(r'<form method="post" action="/kontrahenci/sprawdz-nip"[^>]*>', html)
    assert formularz is not None and "data-nowy-token" in formularz.group(0)
    ui_js = (Path(pakiet_web.__file__).parent / "static" / "ui.js").read_text(encoding="utf-8")
    assert 'addEventListener("htmx:afterRequest"' in ui_js


@DWA_TORY
def test_podsumowanie_waluty_pokazuje_rownowartosc_w_zlotych_po_kursie_vat(klient, csrf_sesji, forma_prawna):
    """C259#3: podsumowanie faktury w EUR podaje równowartość w zł po kursie VAT z formularza. Ręcznie: 2 szt. po
    500,00 EUR to 1000,00 EUR netto przy stawce 0 % WDT, czyli VAT 0,00; kurs 4,2500 daje 4250,00 zł netto."""
    dane = _formularz(
        csrf_sesji,
        waluta="EUR",
        tryb_vat="vat",
        poz_stawka_vat=["0 WDT", "zw"],
        nabywca_kod_kraju="DE",
        nabywca_rodzaj_id="vat_ue",
        vat_ue_posrednik="nie",
        nabywca_nip="123456789",
        kurs_vat="4,2500",
        tabela_vat="172/A/NBP/2026",
        data_publikacji_vat="2026-09-30",
        kurs_pit="4,2600",
        tabela_pit="172/A/NBP/2026",
        data_publikacji_pit="2026-09-30",
    )
    odp = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=dane)

    assert odp.status_code == 200, odp.text
    assert 'id="rownowartosc-zl"' in odp.text
    assert "netto 4\u202f250,00 zł, VAT 0,00 zł, brutto 4\u202f250,00 zł" in odp.text


@DWA_TORY
def test_usluga_okresowa_bez_daty_sprzedazy_odmawia_na_podsumowaniu(klient, csrf_sesji, forma_prawna):
    """Usługa okresowa bez jawnej daty sprzedaży: strona odmawia przed wysyłką tak jak CLI. Przychód idzie na
    koniec okresu, więc dzisiejsza data nie może wejść za właściciela."""
    odp = klient.post(
        "/faktury-sprzedaz/nowa/podsumowanie",
        data=_formularz(csrf_sesji, usluga_okresowa="tak", data_sprzedazy=""),
    )

    assert odp.status_code == 400, odp.text
    assert "wymaga jawnej daty sprzedaży" in odp.text


@DWA_TORY
@pytest.mark.parametrize("wartosc, zaznaczony", [(1, "tak"), (0, "nie"), (None, "")])
def test_wznowiony_szkic_zaznacza_odpowiedz_o_dostawie_srodka(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna, wartosc, zaznaczony
):
    """Szkic z odpowiedzią na dostawę własnego środka wraca z tą samą odpowiedzią zaznaczoną w kreatorze. Przed poprawką
    wznowienie pokazywało zawsze „brak odpowiedzi”, a zapis wznowionego szkicu zerował flagę. Brak odpowiedzi w bazie
    zostaje brakiem i nie jest zamieniany na „nie”."""
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET dostawa_srodka_trwalego = ? WHERE status = 'robocza'", (wartosc,)
    )
    baza_ksiegowa.commit()

    html = klient.get("/faktury-sprzedaz/nowa?rok=2026").text

    assert re.search(rf'name="dostawa_srodka_trwalego" value="{zaznaczony}" checked', html)
    for inna in {"tak", "nie", ""} - {zaznaczony}:
        assert not re.search(rf'name="dostawa_srodka_trwalego" value="{inna}" checked', html)


@JDG
def test_blad_podsumowania_zachowuje_odpowiedz_o_dostawie_srodka(klient, csrf_sesji, forma_prawna):
    """Kreator po błędzie formularza (400) renderuje się z wpisanymi danymi. Odpowiedź „tak” na dostawę środka ma wrócić
    zaznaczona: przed poprawką szablon czytał ją z pustego słownika znaczników, więc po każdym błędzie znikała."""
    odp = klient.post(
        "/faktury-sprzedaz/nowa/podsumowanie",
        data=_formularz(csrf_sesji, miejsce_wystawienia=" ", dostawa_srodka_trwalego="tak"),
    )

    assert odp.status_code == 400
    assert re.search(r'name="dostawa_srodka_trwalego" value="tak" checked', odp.text)


@DWA_TORY
def test_tak_o_dostawie_srodka_przechodzi_przez_podsumowanie_do_zadania(
    klient, csrf_sesji, ustawienia, forma_prawna
):
    """Odpowiedź „tak” z kreatora wraca w ukrytym polu podsumowania i z niego idzie do wystawienia. Zadanie kolejki
    niesie ją jako napis „tak”, a adapter zapisuje 1 (zob. test_polecenia_faktura_z_formularza). Bez tego faktura
    z dostawą środka weszłaby do limitu zwolnienia."""
    html = klient.post(
        "/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji, dostawa_srodka_trwalego="tak")
    ).text
    ukryte = dict(_ukryte_pola(html))
    assert ukryte.get("dostawa_srodka_trwalego") == "tak"

    odp = klient.post(
        "/faktury-sprzedaz/nowa/wystaw",
        data=_dane_wystawienia(csrf_sesji, html, dostawa_srodka_trwalego=ukryte["dostawa_srodka_trwalego"]),
    )

    assert odp.status_code == 200, odp.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert parametry["pola"]["dostawa_srodka_trwalego"] == "tak"


@pokrywa_mutacje("wystaw_fakture_z_formularza")
@JDG
def test_zastepcza_z_formularza_przechodzi_przez_kolejke_worker_i_v7m_za_maj(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Pełna droga zastępowania: odrzucona FV/2026/5 za maj w rejestrze, zastępcza z listy strony idzie do kolejki,
    worker ją wykonuje, zastępcza zostaje przyjęta, a V7M za maj przechodzi. Ręcznie: odrzucona FV/2026/5 z 2026-05-20
    netto 1000,00 zł, VAT 230,00 zł; zastępcza wystawiona przez worker na tę samą kwotę. Przed poprawką brama
    odmawia JPK za maj, bo odrzucona nie ma zastępstwa, a formularz nie zna pola `zastepuje_fakture_id`."""
    from eliczydlo.uslugi import jpk as uslugi_jpk

    oznacz_profil_vat(baza_ksiegowa)
    # Bez deklaracji za kwiecień program nie zna nadwyżki do przeniesienia (P_39) za maj. Zero to kwota podana
    # wprost, tak samo jak w pozostałych testach V7M.
    jpk_dane.zapisz_nadwyzke_otwarcia(baza_ksiegowa, "2026-04", Decimal("0.00"))
    polecenia.zapisz_remanent_poczatkowy(
        ustawienia.cfg, baza_ksiegowa, 2026, date(2026, 1, 1), Decimal("0.00"),
        pozycje=[], kontekst=kontekst_testowy(),
    )
    wstaw_rachunek_wlasny_domyslny(baza_ksiegowa)
    odrzucona_id = _dodaj_fakture_sprzedazy(
        baza_ksiegowa, numer="FV/2026/5", data="2026-05-20", pozycje=(("23", "1000.00", "230.00"),),
    )
    # Wysyłka online idzie do KSeF, a w testach sieć jest zablokowana. KSeF zastępuje atrapa, tak jak w
    # `test_web_faktury_sprzedaz_ponow.py`. Bez niej worker kończył zadanie błędem połączenia (`KsefError`), zanim
    # doszło do wystawienia zastępczej.
    monkeypatch.setattr(
        ksef_auth, "uwierzytelnij", lambda *_a, **_k: SimpleNamespace(ostrzezenia_bezpieczenstwa=())
    )

    def _wyslij(_base_url, _sesja, xml_bytes, client=None, conn=None):
        return ksef_wyslij.WynikWysylki(
            session_ref="ZAST-SESJA", nr_ksef="ZAST-KSEF-0001", upo_ref=None, upo_xml=None,
            status_kod=200, status_opis="OK",
        )

    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij))
    # Faktura najpierw wystawiona offline i wpisana do rejestru, dopiero potem odrzucona przez KSeF. Rejestr VAT
    # nie przyjmuje faktur w stanie odrzuconym, więc odwrotna kolejność zgłasza VatJpkError.
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET status = 'offline', tryb_wystawienia = 'offline', "
        "offline_przypadek = 'awaria' WHERE id = ?",
        (odrzucona_id,),
    )
    rv.zasilanie_sprzedaz(baza_ksiegowa, odrzucona_id)
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = 'test' WHERE id = ?",
        (odrzucona_id,),
    )
    baza_ksiegowa.commit()

    html = _podsumowanie(klient, csrf_sesji)
    # Zastępcza ma datę sprzedaży odrzuconej (2026-05-20). Inna data przenosi sprzedaż między okresami i bez
    # potwierdzenia odmawia przed numerem (`faktury.zastepcza_inna_data_sprzedazy`), a ten test sprawdza przepływ
    # do V7M za maj, nie zmianę okresu.
    dane = _dane_wystawienia(
        csrf_sesji, html, zastepuje_fakture_id=str(odrzucona_id), data_sprzedazy="2026-05-20"
    )
    assert klient.post("/faktury-sprzedaz/nowa/wystaw", data=dane).status_code == 200
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    # Kolejka kończy zadanie stanem `zakonczone` albo `blad`; przy sukcesie zastępcza ma wiersz z id odrzuconej.
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    zastepcza = baza_ksiegowa.execute(
        "SELECT id FROM faktura_sprzedazy WHERE zastepuje_fakture_id = ?", (odrzucona_id,)
    ).fetchone()
    assert zastepcza is not None, "zastępcza nie powstała w kolejce"
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE zastepuje_fakture_id = ?", (odrzucona_id,)
    )
    baza_ksiegowa.commit()

    # Brama przepuszcza maj: zastępcza przyjęta, więc odrzucona nie blokuje, a plik powstaje na dysku.
    wynik = uslugi_jpk.generuj_v7m(ustawienia.cfg, baza_ksiegowa, "2026-05", kontekst=kontekst_testowy())
    assert wynik.sciezka_xml.is_file()
    assert wynik.okres == "2026-05"


@pokrywa_mutacje("wystaw_fakture_z_formularza")
@JDG
def test_podsumowanie_pokazuje_numer_zastepowanej_faktury(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Podsumowanie przed wysyłką mówi, którą odrzuconą fakturę zastępuje ta faktura. Ręcznie: odrzucona FV/2026/5,
    wybrana w formularzu, więc numer ma być w wierszu „Zastępuje odrzuconą fakturę”. Bez wyboru tego wiersza nie ma.
    Przed poprawką podsumowanie nie zna wybranej faktury i wiersza nie pokazuje."""
    odrzucona_id = _dodaj_fakture_sprzedazy(
        baza_ksiegowa, numer="FV/2026/5", data="2026-05-20", pozycje=(("23", "1000.00", "230.00"),),
    )
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET status = 'odrzucona', tryb_wystawienia = 'offline', "
        "powod_odrzucenia = 'test' WHERE id = ?",
        (odrzucona_id,),
    )
    baza_ksiegowa.commit()

    z_wyborem = klient.post(
        "/faktury-sprzedaz/nowa/podsumowanie",
        data=_formularz(csrf_sesji, zastepuje_fakture_id=str(odrzucona_id)),
    )
    assert z_wyborem.status_code == 200, z_wyborem.text
    assert "Zastępuje odrzuconą fakturę" in z_wyborem.text
    assert "FV/2026/5" in z_wyborem.text

    bez_wyboru = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=_formularz(csrf_sesji))
    assert bez_wyboru.status_code == 200, bez_wyboru.text
    assert "Zastępuje odrzuconą fakturę" not in bez_wyboru.text
